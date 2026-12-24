import threading

from app.ors import BusyError, RateLimiter


def test_shared_limiter_blocks_calls_over_the_cap():
    limiter = RateLimiter(calls_per_minute=3)
    for _ in range(3):
        limiter.wait(timeout_s=0.1)

    blocked = []

    def worker():
        try:
            limiter.wait(timeout_s=0.2)
            blocked.append(False)
        except BusyError:
            blocked.append(True)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert blocked == [True]
    assert len(limiter._timestamps) == 3
