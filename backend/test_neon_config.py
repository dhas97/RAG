import traceback
import unittest

from neon_config import parse_neon_url


class NeonSettingsTests(unittest.TestCase):
    def test_complete_url(self):
        params = parse_neon_url(
            ' "postgresql://reader:demo%40test@db.example.com:5432/demo'
            '?sslmode=require&channel_binding=require" '
        )
        self.assertEqual(params["password"], "demo@test")
        self.assertEqual(params["channel_binding"], "require")
        self.assertEqual(params["dbname"], "demo")

    def test_invalid_input_never_appears_in_traceback(self):
        for value in (
            "sensitive-marker",
            "postgresql://reader:sensitive-marker@host/db?bad=sensitive-marker",
            "postgresql://reader:sensitive-marker@host",
            "postgresql://reader:sensitive-marker@host/db?bad=%XX",
        ):
            try:
                parse_neon_url(value)
            except RuntimeError:
                message = traceback.format_exc()
                self.assertIn("Invalid NEON_URL", message)
                self.assertNotIn("sensitive-marker", message)
            else:
                self.fail("Invalid setting accepted")
