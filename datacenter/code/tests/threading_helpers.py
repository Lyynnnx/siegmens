"""Helpers for tests that need real thread interleaving."""

import contextlib
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence

# Start and end of one target's run, in nanoseconds from ``time.perf_counter_ns()``.
Window = tuple[int, int]


@contextlib.contextmanager
def aggressive_thread_switching() -> Iterator[None]:
    """Make thread switches frequent so that unsynchronized code actually races."""
    previous = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        yield
    finally:
        sys.setswitchinterval(previous)


def windows_overlap(windows: Sequence[Window]) -> bool:
    """Return whether there was an instant at which every window was open."""
    return bool(windows) and max(start for start, _ in windows) < min(end for _, end in windows)


def peak_concurrency(windows: Sequence[Window]) -> int:
    """Return the largest number of windows that were open at the same instant."""
    events = sorted([(start, 1) for start, _ in windows] + [(end, -1) for _, end in windows])
    open_now = peak = 0
    for _, change in events:
        open_now += change
        peak = max(peak, open_now)
    return peak


def run_threads(targets: Sequence[Callable[[], None]], require_overlap: bool = False) -> list[Exception]:
    """Run all targets at the same time and return the exceptions they raised.

    All threads are released together by a barrier. With ``require_overlap`` the
    run also fails, with an ``AssertionError`` in the result, unless there was
    an instant at which every target was running, so a test cannot pass by
    having its threads run one after another.
    """
    errors: list[Exception] = []
    windows: list[Window] = []
    barrier = threading.Barrier(len(targets))

    def guarded(target: Callable[[], None]) -> None:
        try:
            barrier.wait()
            start = time.perf_counter_ns()
            try:
                target()
            finally:
                windows.append((start, time.perf_counter_ns()))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=guarded, args=(target,)) for target in targets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if require_overlap and not errors and not windows_overlap(windows):
        errors.append(AssertionError(
            f"the {len(targets)} threads never ran at the same time (peak {peak_concurrency(windows)}); "
            "give each target more work"
        ))
    return errors
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=6668ceaac7a97ae7e2b1b09241969020de6f55185ac4d8e4b5de5e537574ac93fdbd8f14d533ca692f33d8d6fb84e898ff1c4bad92c8e51aabf98398c26d0aca sig=wYb+wpYaljx2g0mCkJiq5FBQJh845iofGrhKK1drn19i3YCmK0oKReK2YbsO6QIT6/FxmEg8fqPQwsmHJUOoqC+LZl6ajlFLQGECprt4IP/GCwS+9192mfCb7CqsLvZ18nxAf7yF9QIocrIR+ZzDyhLTsYV7htug1IpNUqQFofwirpUY3AUhoLeXxjGoaIwVqeqnbkaYkhY4k7DwIuaUezkFFfxRAfj9tdQypZqZsPifDGZSTzcfSgnJKqjyOkzuiUaEngGXw01t2ruktI+oxa0r7iRFKXwXBgXUaY1JxdzW6OXMMeNEpeIeg10v8jMZwLLUlsaRZVgobTqcbcqjSTIezhLPvCDVhDHVrHqfsS2yIBtP8RYscR8R+5Hty6MFGFuQ3jFuFum5Yxy3YaiKsHIZ2VI3s2STwaiohylGLdBf7diAiKPNVt/bWxODvyKFAS0jkJgJX/7ts9EHEeYaOAa+LOLQ6NZU2OeYD1ae3RxqdNMKy2NqaOI034HFjLIUZKlqF/EIIPX7CwhpCz5bD+LO9Rdm72TmXk9Tevccno3aluiEGrauz9a0tqWOW5DqvAvoqQ2BLkJ+i1e2tMCR7EpuL9r53899D2zX4iQVJc9II+QCPGfMCZSKANQk7yf+lTKoS1PJuzUt2U+XnuAVkEFaX42lTFMtrHjuE1JrkgS5MV+9jRbNn2hvgh0l9dyrhG7wrmtIBT4vF8mQ1yHjFRXXkRVZWvUQTzjZ1uXNzqQDhcbNc24Yo6Y5PVxX+LX1NGYUVf75GZT8jt0hgUdQbuYXyfOAD3YJTXLfNdKihK3E8ylMHlfUHXPyXzH5KV7WvzgUU4O1lV3Gecohkwn2TFRnef3hwYDXEvqXByuheiEVTMS8m1GvXACevjnTnV/i89vQxjmJbS2YOVT8vCWMtn7/GrBhudLklw5ZWTT1K1f7vrCSH9TTJqT9J+N8pg+VO8MUJJxVUvUb871kkziQvlvZDpVqtUdjn9K6PpR9pyXXgQQOCNGrCKw3vOYKJS5P3SHWIDMYtIniwDbrx9QY+yVTLSwXys40HdGqt3EUXYKWZqyPEzw7rRvnCgbIV1wuRxpiNjwDYd4X4AjXbQR1cZAM9yx76kXdw7czQPOxDjhPDq2Yi2nKHt03KNrozw98oZO7AVYiRUobEz8RTVMx3DnK1Iv3KpS1mOHeoNKzHkg1mJUhU/gXVoSAxw2GaHFyVR3kCJKeObXOZKlQcxC6sLI7YPTjqhKvH902jjojseBQlk4yuxlBhve0IxqK2q7MWRfYSIsyGhYzwD7xao3YjyCYw8ufoGMbRq46LWKxeUqcoGKd7lhiS41PrjmId+fLfG32i/wnSyL8aK3PJzGlXg==
