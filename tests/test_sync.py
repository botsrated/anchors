"""Tests for the bounded retry in scripts/sync.py. Standard library only, no network.

  python3 -m unittest discover -s tests
"""
import io, os, socket, sys, unittest, urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import sync  # noqa: E402

URL = "https://example.invalid/v1/anchor"


class Body:
    def __init__(self, data): self.data = data
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return self.data


def http_error(code):
    return urllib.error.HTTPError(URL, code, "status %d" % code, {}, io.BytesIO(b""))


def opener_for(steps):
    """A fake urlopen that plays `steps` in order: an exception is raised, bytes are returned as the body."""
    calls = []
    def opener(req, timeout=None):
        calls.append((req.full_url, timeout))
        step = steps[len(calls) - 1]
        if isinstance(step, BaseException): raise step
        return Body(step)
    return opener, calls


class Retry(unittest.TestCase):
    def fetch(self, steps):
        opener, calls = opener_for(steps)
        waits = []
        try:
            return sync.raw(URL, opener=opener, sleep=waits.append), calls, waits
        except BaseException as e:  # returned so each test can check the calls and waits too
            return e, calls, waits

    def test_503_then_200_recovers(self):
        got, calls, waits = self.fetch([http_error(503), b'{"days":[]}'])
        self.assertEqual(got, b'{"days":[]}')
        self.assertEqual(len(calls), 2)
        self.assertEqual(waits, [2])

    def test_502_and_504_are_retried_too_and_the_third_attempt_can_succeed(self):
        got, calls, waits = self.fetch([http_error(502), http_error(504), b"ok"])
        self.assertEqual(got, b"ok")
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [2, 5])

    def test_404_fails_at_once(self):
        got, calls, waits = self.fetch([http_error(404), b"never read"])
        self.assertIsInstance(got, urllib.error.HTTPError)
        self.assertEqual(got.code, 404)
        self.assertEqual(len(calls), 1)
        self.assertEqual(waits, [])

    def test_no_4xx_is_ever_retried(self):
        for code in (400, 401, 403, 404, 410, 429):
            got, calls, waits = self.fetch([http_error(code), b"never read"])
            self.assertEqual((getattr(got, "code", None), len(calls), waits), (code, 1, []), code)

    def test_other_5xx_is_not_retried(self):
        got, calls, waits = self.fetch([http_error(500), b"never read"])
        self.assertEqual((got.code, len(calls), waits), (500, 1, []))

    def test_gives_up_after_three_attempts_and_raises_the_last_error(self):
        got, calls, waits = self.fetch([http_error(503), http_error(503), http_error(503), b"never read"])
        self.assertIsInstance(got, urllib.error.HTTPError)
        self.assertEqual(got.code, 503)
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [2, 5])

    def test_a_timeout_is_retried_whether_raised_directly_or_wrapped(self):
        for first in (TimeoutError("timed out"), socket.timeout("timed out"), urllib.error.URLError(TimeoutError("timed out"))):
            got, calls, waits = self.fetch([first, b"ok"])
            self.assertEqual((got, len(calls), waits), (b"ok", 2, [2]), repr(first))

    def test_a_network_error_that_is_not_a_timeout_fails_at_once(self):
        got, calls, waits = self.fetch([urllib.error.URLError(OSError("name or service not known")), b"never read"])
        self.assertIsInstance(got, urllib.error.URLError)
        self.assertEqual((len(calls), waits), (1, []))

    def test_a_good_answer_is_fetched_once_with_the_same_timeout_and_no_wait(self):
        got, calls, waits = self.fetch([b"first"])
        self.assertEqual((got, calls, waits), (b"first", [(URL, 60)], []))

    def test_the_bounds_are_three_attempts_and_seven_seconds(self):
        self.assertEqual(sync.RETRY_STATUS, (502, 503, 504))
        self.assertEqual(sync.BACKOFF_S, (2, 5))


if __name__ == "__main__":
    unittest.main()
