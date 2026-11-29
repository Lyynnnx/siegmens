"""The thread helpers must run real, overlapping threads, and say so when they did not."""

import threading
import time

from threading_helpers import peak_concurrency, run_threads, windows_overlap


class TestOverlapMeasurement:

    def test_windows_that_share_an_instant_overlap(self):
        assert windows_overlap([(0, 10), (5, 15), (9, 20)])

    def test_windows_that_do_not_share_an_instant_do_not_overlap(self):
        assert not windows_overlap([(0, 10), (10, 20)])
        assert not windows_overlap([(0, 5), (6, 10), (4, 7)])
        assert not windows_overlap([])

    def test_peak_concurrency_counts_the_most_windows_open_at_once(self):
        assert peak_concurrency([(0, 10), (5, 15), (12, 20)]) == 2
        assert peak_concurrency([(0, 10), (10, 20)]) == 1
        assert peak_concurrency([(0, 10), (1, 9), (2, 8), (3, 7)]) == 4


class TestRunThreadsReallyRunsConcurrently:

    def test_sleeping_threads_finish_in_the_time_of_one_not_of_all(self):
        pause, count = 0.2, 5
        started = time.perf_counter()

        errors = run_threads([lambda: time.sleep(pause)] * count, require_overlap=True)

        elapsed = time.perf_counter() - started
        assert errors == []
        assert elapsed < pause * 2, f"{count} threads took {elapsed:.2f}s; they ran one after another"

    def test_every_target_runs_on_its_own_thread(self):
        seen = set()
        lock = threading.Lock()

        def record():
            with lock:
                seen.add(threading.get_ident())
            time.sleep(0.05)

        errors = run_threads([record] * 6, require_overlap=True)

        assert errors == []
        assert len(seen) == 6
        assert threading.get_ident() not in seen

    def test_all_threads_are_released_by_the_barrier_before_any_target_finishes(self):
        arrived = []
        gate = threading.Event()

        def target():
            arrived.append(threading.get_ident())
            if len(arrived) == 4:
                gate.set()
            # No thread can finish before all four have started running.
            assert gate.wait(timeout=5)

        errors = run_threads([target] * 4, require_overlap=True)

        assert errors == []
        assert len(arrived) == 4

    def test_a_failing_target_is_reported_not_swallowed(self):
        def boom():
            raise ValueError("expected")

        errors = run_threads([boom, lambda: time.sleep(0.01)])

        assert [type(error) for error in errors] == [ValueError]
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=2542f382c101e75fbd25c84561fa8fbe2dd488145073a0c5a35047797eec9bdd52f4a4523a6221425c4cf72d789c1a0151e1c1469c926cff15ccdbc962603632 sig=LtMosLIsJNM98/yays9coMevkNrD6GI7xpyJ6TOu3swLbchu0EkexaArxE2P04jOvhahGGfgv3Q8flTO6sYQc1G9fF4N662eEBWhTU4ncqxp6qmKDvEjkwtE/UZW24Z8y0D0xX18hI/KbxieMyx9poX6vAmpBti6iAldLsv55VL3S9utSzn+xwHxKAaoASakRdZ2J6KV98ePBtEDgmG6jyqPVf9X4NOutDvZs/+2009HYmbosTzJXETEuzEfW4okN2zkuiciUqz1i5wIr7ELODFhxLkvVW0n9uubHzZ0DLEOzUNtAl0bChCmSuEBfo0DJL6A6XbKNgmBXHB6Dsfgl6C1cojrqsfL6PYazU/y+kFfIigdk/Wy2O/vT+WSS2UvjvAd6XqRJt/tciKwZPbeqo+q+a7XRX6N+LqR3lvJtF+NxbKlk2nZpTnA9dSDuezsnVXe8EVjbTgTfsXAH0pp0zqL6J/ZEGBehj3BbR2DZtAyvCBLc5e8J+A6pAvqQ1lMiwn9jkyLOTVJy5/xys9/YkglMP7zeA/RUm/eDQ9mX1ZjPxHswCiY7FMcmgk9AFY6yE0/Adw2FYF+soYiyx0YR8DPRYGeXZeL3JjbOVdg+HOKC8f0pd21kV/ISlOU8MpYhvnf7Rtq8DcfLTPg7Fm9UHimQZfhISgXvmq8HvP177Zwwe0XVO0v4mondzoZahCjOBdCRhBcN9nfRC98xrb+bGqvNv3zO1HmfRpgZcUITMRiLSlcZAxej/Wv4ZbguztPay/PMtLriyRwSYhhfUzlxSPeRqgYTRIb8i8zbFyInduF/2A6b0boajsvCWIrQvm3zDdjEnH+EaHei720c1hz5Ut4farC+nkHe0UJs044OW9SNe/SZROUe30c5MBjE83AiBStz42Yc8KgO2J0+PVn5CA4GtUZ6DeNZCKPlkbUBBTnPc2ophm0Z/Bg6uvkypooJPHPgbGuL3b3m26F7V3itRUJnCHc9c5r7VsHRsb47Ja6lBj+/NB0SODIclcASHmTmm6Mr6FdzyP9FhJzmfe9Bt332jr5R8dBJs65bQ1eHzhgdRuO23uqdcDVTHNjoOd8ovYdaj4fWJojEhf0kY8jAzWaNNvQzkHN6pAjH5T5dtP7E0Ewx6+vD+bquv7d35JTATJX0sOUAD01FpOqkTClKgoF2biYsl3YOgkb4AjyqcACK2exjwHDw+J/H0RxcCJaVbpkccA+D9CAEx4LtInn9OHXNttOK1cMhOD0u4HMEX/qokVc3vOGRzrBuMnUGmzXgYGATVvoYrFhca68K353G1h1qWmZUEnq7WfcIM+w4G0pgobCbk2QtwnHKfwHeXNtzMzJGZCDe0Au9Ws12bVqNQ==
