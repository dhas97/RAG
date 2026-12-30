import os
import subprocess
import sys
import traceback
import unittest

from neon_config import parse_neon_url


class NeonSettingsTests(unittest.TestCase):
    def test_pooler_connect_args(self):
        # Isolate import-time engine settings from SQLite and CI's direct database.
        subprocess.run(
            [
                sys.executable,
                "-c",
                """
from database import engine, async_engine, options, set_query_timeout
from sqlalchemy import event
assert "options" not in options
assert options["sslmode"] == "verify-full"
assert options["channel_binding"] == "require"
for target in (engine, async_engine.sync_engine):
    assert event.contains(target, "begin", set_query_timeout)
""",
            ],
            cwd=os.path.dirname(__file__),
            env=dict(
                os.environ,
                LOCAL_SQLITE="",
                NEON_URL=(
                    "postgresql://reader:fixture@ep-test-pooler.example.com/demo"
                    "?sslmode=require&channel_binding=require"
                ),
            ),
            check=True,
        )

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
