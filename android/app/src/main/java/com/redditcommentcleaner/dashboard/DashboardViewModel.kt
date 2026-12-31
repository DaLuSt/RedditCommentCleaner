package com.redditcommentcleaner.dashboard

import android.content.Context
import androidx.lifecycle.LiveData
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.redditcommentcleaner.api.RedditApiClient
import com.redditcommentcleaner.model.CommentData
import com.redditcommentcleaner.model.PostData
import com.redditcommentcleaner.model.RedditItem
import com.redditcommentcleaner.util.TokenStorage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import retrofit2.HttpException

sealed class UiState {
    object Loading : UiState()
    object Idle    : UiState()
    data class Error(val message: String) : UiState()
    data class DeleteProgress(val done: Int, val total: Int) : UiState()
    object DeleteDone : UiState()
}

class DashboardViewModel(private val context: Context) : ViewModel() {

    private val api     by lazy { RedditApiClient.apiService(context) }
    private val storage by lazy { TokenStorage(context) }

    private val _comments  = MutableLiveData<List<RedditItem.Comment>>(emptyList())
    val comments: LiveData<List<RedditItem.Comment>> = _comments

    private val _posts     = MutableLiveData<List<RedditItem.Post>>(emptyList())
    val posts: LiveData<List<RedditItem.Post>> = _posts

    private val _uiState   = MutableLiveData<UiState>(UiState.Idle)
    val uiState: LiveData<UiState> = _uiState

    val username: String? get() = storage.username

    // ── Load all items ────────────────────────────────────────────────────────

    fun loadAll() {
        _uiState.value = UiState.Loading
        viewModelScope.launch {
            runCatching {
                val username = storage.username ?: error("Not logged in")
                val (fetchedComments, commentsTruncated) = fetchAllComments(username)
                // Post whatever was fetched even if a later page failed, so a
                // single flaky page doesn't discard everything already retrieved.
                _comments.postValue(fetchedComments)
                val (fetchedPosts, postsTruncated) = fetchAllPosts(username)
                _posts.postValue(fetchedPosts)

                if (commentsTruncated || postsTruncated) {
                    _uiState.postValue(UiState.Error(
                        "Some items could not be loaded after repeated rate limits — showing partial results. Tap Load again to retry."
                    ))
                } else {
                    _uiState.postValue(UiState.Idle)
                }
            }.onFailure {
                _uiState.postValue(UiState.Error(it.message ?: "Unknown error"))
            }
        }
    }

    /**
     * Retries [fn] on HTTP 429 (rate limit), honoring a Retry-After header
     * when present, up to [maxAttempts] times — mirrors the Python side's
     * `_with_retry()`. Any other failure is rethrown immediately.
     */
    private suspend fun <T> withRetry(maxAttempts: Int = 3, fn: suspend () -> T): T {
        var attempt = 0
        while (true) {
            try {
                return fn()
            } catch (e: HttpException) {
                attempt++
                if (e.code() != 429 || attempt >= maxAttempts) throw e
                val retryAfterSeconds = e.response()?.headers()?.get("Retry-After")?.toLongOrNull() ?: (attempt * 2L)
                delay(retryAfterSeconds * 1000)
            }
        }
    }

    /**
     * Fetches every page, retrying rate limits per-page. If a page still
     * fails after retries, pagination stops but the pages already fetched
     * are kept (returned, not discarded) and the caller is told the result
     * is truncated.
     */
    private suspend fun fetchAllComments(username: String): Pair<List<RedditItem.Comment>, Boolean> {
        val result = mutableListOf<CommentData>()
        var after: String? = null
        var truncated = false
        do {
            val page = try {
                withRetry { api.getComments(username, after = after) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // Retries on rate limits are exhausted, or some other failure
                // (network blip, non-429 HTTP error) — stop here but keep
                // whatever pages were already fetched instead of discarding them.
                truncated = true
                break
            }
            result.addAll(page.data.children.map { it.data })
            after = page.data.after
        } while (after != null)
        return result.map { RedditItem.Comment(it) } to truncated
    }

    private suspend fun fetchAllPosts(username: String): Pair<List<RedditItem.Post>, Boolean> {
        val result = mutableListOf<PostData>()
        var after: String? = null
        var truncated = false
        do {
            val page = try {
                withRetry { api.getPosts(username, after = after) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                truncated = true
                break
            }
            result.addAll(page.data.children.map { it.data })
            after = page.data.after
        } while (after != null)
        return result.map { RedditItem.Post(it) } to truncated
    }

    // ── Delete selected ───────────────────────────────────────────────────────

    /**
     * Reddit's api/editusertext and api/del endpoints can return HTTP 200 with
     * a non-empty `json.errors` array to report an API-level failure. Retrofit
     * only throws on transport/HTTP errors, so a "successful" call still needs
     * its body checked for this.
     */
    @Suppress("UNCHECKED_CAST")
    private fun hasApiErrors(response: Any?): Boolean {
        val json = (response as? Map<String, Any?>)?.get("json") as? Map<String, Any?>
        val errors = json?.get("errors") as? List<*>
        return errors?.isNotEmpty() == true
    }

    fun deleteSelected() {
        val selectedComments = _comments.value.orEmpty().filter { it.selected }
        val selectedPosts    = _posts.value.orEmpty().filter { it.selected }
        val total            = selectedComments.size + selectedPosts.size
        if (total == 0) return

        _uiState.value = UiState.DeleteProgress(0, total)
        viewModelScope.launch {
            var done = 0
            runCatching {
                for (item in selectedComments) {
                    runCatching { api.editItem(item.data.name) }
                    val response = api.deleteItem(item.data.name)
                    if (hasApiErrors(response)) {
                        error("Reddit API reported an error deleting comment ${item.data.name}")
                    }
                    done++
                    _uiState.postValue(UiState.DeleteProgress(done, total))
                    // Remove this item now, not after the whole batch — if a later
                    // item throws, everything deleted so far must stay gone from the UI.
                    _comments.postValue(_comments.value.orEmpty().filterNot { it.data.name == item.data.name })
                }
                for (item in selectedPosts) {
                    // Only self-posts can be edited; link posts can still be deleted
                    if (item.data.isSelf) runCatching { api.editItem(item.data.name) }
                    val response = api.deleteItem(item.data.name)
                    if (hasApiErrors(response)) {
                        error("Reddit API reported an error deleting post ${item.data.name}")
                    }
                    done++
                    _uiState.postValue(UiState.DeleteProgress(done, total))
                    _posts.postValue(_posts.value.orEmpty().filterNot { it.data.name == item.data.name })
                }
                _uiState.postValue(UiState.DeleteDone)
            }.onFailure {
                _uiState.postValue(UiState.Error("Delete failed: ${it.message}"))
            }
        }
    }

    // ── Selection helpers ─────────────────────────────────────────────────────

    fun selectAll(type: ItemType, selected: Boolean) {
        when (type) {
            ItemType.COMMENT -> _comments.value = _comments.value.orEmpty().map { it.copy(selected = selected) }
            ItemType.POST    -> _posts.value    = _posts.value.orEmpty().map { it.copy(selected = selected) }
        }
    }

    fun selectMatching(type: ItemType, maxScore: Int, minAgeDays: Long) {
        when (type) {
            ItemType.COMMENT -> _comments.value = _comments.value.orEmpty().map {
                it.copy(selected = it.score <= maxScore && it.ageDays >= minAgeDays)
            }
            ItemType.POST -> _posts.value = _posts.value.orEmpty().map {
                it.copy(selected = it.score <= maxScore && it.ageDays >= minAgeDays)
            }
        }
    }

    fun logout() {
        storage.clear()
    }

    enum class ItemType { COMMENT, POST }
}
