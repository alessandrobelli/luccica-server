"""Run from the repository root with:  python -m unittest discover tests

The text of the pairing code (raccontami_sync/pairing.py) that the server's windows show as a QR code, and the
app reads. The two examples are the ones in docs/api.md; the app's tests check the same two."""

import importlib.util
import unittest

from raccontami_sync import pairing

PIN = "0123456789abcdef" * 4
TOKEN = "Zm9vYmFyYmF6cXV4cXV1eHh5enp5MTIz"
ENCRYPTED = ("luccica://pair?v=1&a=https://192.168.1.20:8765&t=Zm9vYmFyYmF6cXV4cXV1eHh5enp5MTIz"
             "&p=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
PLAIN = "luccica://pair?v=1&a=http://192.168.1.20:8765&t=my%20token%26more"
HAS_SEGNO = importlib.util.find_spec("segno") is not None


class PayloadTest(unittest.TestCase):
    def test_encrypted_server_gives_the_documented_text(self):
        self.assertEqual(ENCRYPTED, pairing.payload("https://192.168.1.20:8765", TOKEN, PIN))

    def test_plain_server_gives_the_documented_text(self):
        self.assertEqual(PLAIN, pairing.payload("http://192.168.1.20:8765", "my token&more", None))

    def test_plain_server_leaves_a_pin_out(self):
        self.assertNotIn("&p=", pairing.payload("http://192.168.1.20:8765", TOKEN, PIN))

    def test_pin_is_written_in_lower_case(self):
        self.assertTrue(pairing.payload("https://192.168.1.20:8765", TOKEN, PIN.upper()).endswith("&p=" + PIN))

    def test_a_trailing_slash_is_dropped(self):
        self.assertEqual(ENCRYPTED, pairing.payload("https://192.168.1.20:8765/", TOKEN, PIN))

    def test_no_address_gives_no_code(self):
        self.assertIsNone(pairing.payload(None, TOKEN, PIN))

    def test_no_token_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", None, PIN))

    def test_encrypted_server_without_its_pin_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", TOKEN, None))

    def test_a_pin_that_is_not_a_sha256_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", TOKEN, "0458 4939 0331 2265 6608"))

    def test_an_address_that_is_not_http_gives_no_code(self):
        self.assertIsNone(pairing.payload("ftp://192.168.1.20:8765", TOKEN, PIN))

    def test_an_address_with_a_path_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765/v1", TOKEN, PIN))

    def test_a_token_too_long_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", "x" * (pairing.MAX_TOKEN + 1), PIN))

    def test_a_token_with_a_line_break_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", "abc\ndef", PIN))

    def test_a_token_beyond_ascii_gives_no_code(self):
        self.assertIsNone(pairing.payload("https://192.168.1.20:8765", "pàssword", PIN))


@unittest.skipUnless(HAS_SEGNO, "segno is not installed")
class ModulesTest(unittest.TestCase):
    def test_the_picture_is_square(self):
        rows = pairing.modules(ENCRYPTED)
        self.assertEqual({len(rows)}, {len(r) for r in rows})

    def test_the_quiet_zone_is_light(self):
        rows = pairing.modules(ENCRYPTED)
        edge = rows[:pairing.QUIET] + rows[-pairing.QUIET:] + [r[:pairing.QUIET] + r[-pairing.QUIET:] for r in rows]
        self.assertFalse(any(any(r) for r in edge))

    def test_the_finder_corner_is_dark(self):
        self.assertTrue(pairing.modules(ENCRYPTED)[pairing.QUIET][pairing.QUIET])


if __name__ == "__main__":
    unittest.main()
