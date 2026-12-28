import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from reponaut.advisor import review
from reponaut.config import Settings
from reponaut.store import Store, encode


class GatewayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.facts = {"threshold": 1, "original": "<", "candidate": "<=", "cases": []}
        env = patch.dict(os.environ, {"GROQ_API_KEY": "fixture"})
        env.start()
        self.addCleanup(env.stop)

    def open(self, config):
        file = self.home / "user.toml"
        file.write_text(config)
        store = Store(self.home, settings=Settings.load(file, {}))
        self.addCleanup(store.db.close)
        return store

    def test_local_only(self):
        with self.assertRaises(ValueError):
            self.open('local_only="true"')
        store = self.open("local_only=true")
        with (
            patch("urllib.request.build_opener") as client,
            self.assertRaisesRegex(ValueError, "local_only"),
        ):
            review(self.facts, "groq", "fixture", store)
        client.assert_not_called()

    def test_atomic_budget(self):
        config = "daily_budget_microusd=9\nhosted_request_microusd=5"
        a, b = self.open(config), self.open(config)
        a.reserve_request(hosted=True)
        with self.assertRaisesRegex(ValueError, "Hosted budget"):
            b.reserve_request(hosted=True)
        b.reserve_request()
        self.assertEqual(a.budget()["attempts"], 2)
        self.assertEqual(a.budget()["reserved_microusd"], 5)
        with self.assertRaises(ValueError):
            self.open("daily_budget_microusd=50").reserve_request(hosted=True)

    def test_offline_fallback(self):
        store = self.open('local_fallback_model="offline"\nresponse_tokens=128')
        local = encode({"message": {"content": '{"verdict":"unsure","reason":"unavailable"}'}})
        with patch("urllib.request.build_opener") as client:
            client.return_value.open.side_effect = [URLError("offline"), io.BytesIO(local)]
            reply = review(self.facts, "groq", "sample", store)
            req = client.return_value.open.call_args.args[0]
            self.assertIsNone(req.get_header("Authorization"))
            self.assertIn(b'"num_predict":128', req.data)
            self.assertEqual(reply["fallback_provider"], "ollama")
            self.assertEqual(reply["verdict"], "unsure")
        self.assertEqual(store.budget()["attempts"], 2)

    def test_rejects_newer_state(self):
        db = sqlite3.connect(self.home / "state.db")
        db.execute("PRAGMA user_version=20")
        db.close()
        with self.assertRaisesRegex(ValueError, "newer"):
            self.open("")
