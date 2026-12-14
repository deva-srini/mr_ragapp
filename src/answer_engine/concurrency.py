"""Small thread helpers for the request path: run blocking LLM calls side by side with a deadline.

The answer engine is synchronous, so concurrency comes from a shared thread pool. A call that
misses its deadline is abandoned, not killed: its thread finishes in the background, bounded by
the client's own request timeout (the Claude adapters set it to the same value).
"""

import contextvars
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

EXECUTOR = ThreadPoolExecutor(max_workers=32, thread_name_prefix="answer-engine")


def submit[T](fn: Callable[[], T]) -> Future[T]:
    """Run `fn` in the pool with the caller's context, so its trace observations nest under
    the step that started it."""
    return EXECUTOR.submit(contextvars.copy_context().run, fn)


def wait_until[T](future: Future[T], deadline: float) -> T:
    """Result of `future`, or `TimeoutError` once `time.perf_counter()` passes `deadline`."""
    try:
        return future.result(timeout=max(0.0, deadline - time.perf_counter()))
    except FutureTimeout as exc:
        future.cancel()  # only takes effect if the call hasn't started yet
        raise TimeoutError from exc


def call_with_timeout[T](fn: Callable[[], T], timeout_s: float) -> T:
    return wait_until(submit(fn), time.perf_counter() + timeout_s)
