"""Run from the repository root with:  python -m unittest discover tests"""

import asyncio
import unittest

from raccontami_sync.gate import Gate, Guesses


class Inner:
    """Stands in for the server: reads the whole body, then answers 200."""

    def __init__(self):
        self.reached = False
        self.received = 0

    async def __call__(self, scope, receive, send):
        self.reached = True
        while True:
            message = await receive()
            self.received += len(message.get("body", b""))
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


def call(path="/v1/jobs", token="secret", length=None, chunks=(b"",)):
    """Sends one request through the gate; returns (status, the inner app)."""
    inner = Inner()
    gate = Gate(inner, token="secret", open_paths=("/v1/hello",), default_limit=100, limits={"/v1/jobs": 1000})
    headers = []
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    pending = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
    sent = []

    async def receive():
        return pending.pop(0)

    async def send(message):
        sent.append(message)

    asyncio.run(gate({"type": "http", "path": path, "headers": headers}, receive, send))
    return sent[0]["status"], inner


class GateTest(unittest.TestCase):
    def test_the_right_token_reaches_the_server(self):
        self.assertEqual(200, call()[0])

    def test_without_a_token_the_answer_is_401(self):
        self.assertEqual(401, call(token=None)[0])

    def test_without_a_token_the_body_is_never_read(self):
        self.assertFalse(call(token=None, chunks=(b"x" * 50,))[1].reached)

    def test_a_wrong_token_is_401(self):
        self.assertEqual(401, call(token="other")[0])

    def test_a_token_with_odd_characters_is_401_not_an_error(self):
        self.assertEqual(401, call(token="sécret")[0])

    def test_the_open_path_needs_no_token(self):
        self.assertEqual(200, call(path="/v1/hello", token=None)[0])

    def test_a_declared_size_over_the_limit_is_413(self):
        self.assertEqual(413, call(length=1001)[0])

    def test_a_declared_size_over_the_limit_is_refused_before_the_body(self):
        self.assertFalse(call(length=1001)[1].reached)

    def test_a_body_without_a_declared_size_is_cut_off_at_the_limit(self):
        self.assertEqual(413, call(chunks=(b"x" * 600, b"x" * 600))[0])

    def test_other_paths_use_the_default_limit(self):
        self.assertEqual(413, call(path="/v1/narrations", length=101)[0])

    def test_a_size_that_is_not_a_number_is_413(self):
        self.assertEqual(413, call(length="lots")[0])


LIMITS = {"/v1/jobs": 1000, "/v1/notes/": 50}


def ask(gate, path="/v1/health", headers=(), chunks=(b"",), client=("10.0.0.1", 5000)):
    """One request with exactly these headers; returns (status, the answer's headers, its body)."""
    pending = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]
    sent = []

    async def receive():
        return pending.pop(0)

    async def send(message):
        sent.append(message)

    asyncio.run(gate({"type": "http", "path": path, "headers": list(headers), "client": client}, receive, send))
    return sent[0]["status"], dict(sent[0]["headers"]), b"".join(m.get("body", b"") for m in sent[1:])


def gate(inner=None, **options):
    return Gate(inner or Inner(), token="secret", open_paths=("/v1/hello", "/"), default_limit=100, limits=LIMITS, **options)


GOOD = (b"authorization", b"Bearer secret")


def wrong(n):
    return [(b"authorization", f"Bearer wrong{n}".encode())]


class PathTricksTest(unittest.TestCase):
    def test_nothing_that_looks_like_an_open_path_is_open(self):
        tricks = ["//", "//v1/hello", "/v1/hello/", "/v1//hello", "/v1/hello/../health", "/./", "/v1/HELLO", "/v1/hello\0", "/v1/hello%2f", ""]
        self.assertEqual([401] * len(tricks), [ask(gate(), path)[0] for path in tricks])


class SizeTest(unittest.TestCase):
    def size(self, *lengths, path="/v1/narrations"):
        return ask(gate(), path, [GOOD, *((b"content-length", n) for n in lengths)])[0]

    def test_what_is_no_size_is_413(self):
        odd = [b"-1", b"+5", b" 5", b"5 ", b"", b"0x10", b"5.0", b"5,5", "٥".encode(), b"9" * 5000]
        self.assertEqual([413] * len(odd), [self.size(n) for n in odd])

    def test_two_sizes_that_differ_are_413(self):
        self.assertEqual(413, self.size(b"5", b"6"))

    def test_the_same_size_twice_is_taken(self):
        self.assertEqual(200, self.size(b"5", b"5"))

    def test_the_name_of_the_header_is_read_in_any_case(self):
        self.assertEqual(413, ask(gate(), "/v1/narrations", [GOOD, (b"Content-LENGTH", b"101")])[0])

    def test_a_folder_of_paths_has_its_own_limit(self):
        self.assertEqual([200, 413], [self.size(n, path="/v1/notes/abc") for n in (b"50", b"51")])

    def test_a_body_that_grows_too_large_is_413_also_when_the_app_took_it_for_a_mistake(self):
        async def fastapi_like(scope, receive, send):
            status = 200
            try:
                while (await receive()).get("more_body"):
                    pass
            except Exception:  # noqa: BLE001  as FastAPI does around reading a body
                status = 400
            await send({"type": "http.response.start", "status": status, "headers": []})
            await send({"type": "http.response.body", "body": b"There was an error parsing the body"})

        status, _headers, body = ask(gate(fastapi_like), "/v1/narrations", [GOOD], [b"x" * 60] * 3)
        self.assertEqual((413, b'{"detail": "too large"}'), (status, body))


class TwoTokensTest(unittest.TestCase):
    def test_two_tokens_in_one_request_are_none(self):
        self.assertEqual([401, 401], [ask(gate(), headers=pair)[0] for pair in ([GOOD, *wrong(1)], [*wrong(1), GOOD])])


class HeadersTest(unittest.TestCase):
    def answer(self, path, headers=()):
        async def inner(_scope, _receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": list(headers)})
            await send({"type": "http.response.body", "body": b""})

        return ask(gate(inner), path, [GOOD])[1]

    def test_every_answer_is_guarded(self):
        found = [self.answer("/v1/notes"), self.answer("/"), self.answer("/v1/hello"), ask(gate())[1], ask(gate(), headers=wrong(1))[1]]
        self.assertEqual([(b"nosniff", b"no-referrer")] * 5, [(h[b"x-content-type-options"], h[b"referrer-policy"]) for h in found])

    def test_an_answer_is_not_kept(self):
        self.assertEqual([b"no-store"] * 2, [h[b"cache-control"] for h in (self.answer("/v1/readers"), ask(gate())[1])])

    def test_a_file_sent_in_ranges_can_go_on_from_where_it_stopped(self):
        self.assertEqual(b"private, no-cache", self.answer("/v1/library/a/files/b", [(b"accept-ranges", b"bytes")])[b"cache-control"])

    def test_an_answer_that_says_how_it_is_kept_is_left_so(self):
        self.assertEqual(b"no-cache", self.answer("/", [(b"Cache-Control", b"no-cache")]).get(b"Cache-Control"))


class GuessesTest(unittest.TestCase):
    def setUp(self):
        self.now, self.said = 0.0, []
        self.guesses = Guesses(burst=5, every=2.0, most=50, clock=lambda: self.now, log=self.said.append)
        self.gate = gate(guesses=self.guesses)

    def guess(self, n, ip="10.0.0.1", more=()):
        return ask(self.gate, headers=[*wrong(n), *more], client=(ip, 1))[0]

    def right(self, ip="10.0.0.1"):
        return ask(self.gate, headers=[GOOD], client=(ip, 1))[0]

    def test_after_a_few_different_wrong_tokens_the_address_has_to_wait(self):
        self.assertEqual([401] * 5 + [429] * 2, [self.guess(n) for n in range(7)])

    def test_the_answer_says_how_long(self):
        [self.guess(n) for n in range(5)]
        self.assertEqual(b"2", ask(self.gate, headers=wrong(9))[1][b"retry-after"])

    def test_who_guesses_right_while_waiting_is_not_told(self):
        [self.guess(n) for n in range(5)]
        self.assertEqual(429, self.right())

    def test_a_token_that_worked_from_there_before_goes_on_working(self):
        before = self.right()
        [self.guess(n) for n in range(9)]
        self.assertEqual((200, 200), (before, self.right()))

    def test_an_app_with_an_old_token_never_waits(self):
        self.assertEqual({401}, {self.guess("old") for _ in range(100)})

    def test_several_apps_with_old_tokens_in_one_house_never_wait(self):
        self.assertEqual({401}, {self.guess(n % 4) for n in range(100)})

    def test_eight_apps_with_old_tokens_in_one_house_never_wait(self):
        guesses = Guesses(burst=10, every=2.0, most=50, clock=lambda: self.now, log=self.said.append)
        g = gate(guesses=guesses)
        self.assertEqual({401}, {ask(g, headers=wrong(n % 8), client=("10.0.0.1", 1))[0] for n in range(100)})

    def test_a_request_without_a_token_is_no_guess(self):
        [ask(self.gate) for _ in range(100)]
        self.assertEqual(200, self.right())

    def test_other_addresses_do_not_wait(self):
        [self.guess(n) for n in range(9)]
        self.assertEqual([200, 401], [self.right("10.0.0.2"), self.guess(1, "10.0.0.2")])

    def test_after_a_while_it_may_try_once_more(self):
        [self.guess(n) for n in range(5)]
        self.now += 2.0
        self.assertEqual([401, 429], [self.guess(20), self.guess(21)])

    def test_what_a_request_says_of_its_address_is_not_believed(self):
        found = [self.guess(n, more=[(b"x-forwarded-for", f"1.2.3.{n}".encode())]) for n in range(6)]
        self.assertEqual(429, found[-1])

    def test_the_addresses_of_one_ipv6_user_are_one(self):
        self.assertEqual(429, [self.guess(n, f"2001:db8:1:2::{n + 1}") for n in range(6)][-1])

    def test_an_ipv4_address_written_as_ipv6_is_the_same(self):
        self.assertEqual(429, [self.guess(n, ("::ffff:10.0.0.7", "10.0.0.7")[n % 2]) for n in range(6)][-1])

    def test_only_so_many_addresses_are_remembered(self):
        [self.guess(1, f"10.1.{n // 250}.{n % 250}") for n in range(500)]
        self.assertLessEqual(len(self.guesses._wrong), 50)

    def test_only_so_many_right_ones_are_remembered(self):
        [self.right(f"10.1.{n // 250}.{n % 250}") for n in range(500)]
        self.assertLessEqual(len(self.guesses._right), 50)

    def test_an_address_that_was_wrong_long_ago_is_forgotten(self):
        [self.guess(1, f"10.0.1.{n}") for n in range(20)]
        self.now += 60
        self.guess(1)
        self.assertEqual(["10.0.0.1"], list(self.guesses._wrong))

    def test_the_log_says_so_once_and_without_the_token(self):
        [self.guess(n) for n in range(40)]
        self.assertEqual((1, False), (len(self.said), "wrong3" in self.said[0]))


if __name__ == "__main__":
    unittest.main()
