import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.live import CONFIRM, live_allowed, place_order


class LiveGuardTests(unittest.TestCase):
    def test_blocked_in_paper_and_ci(self):
        secrets = {
            "live": True,
            "confirmed": True,
            "confirmText": CONFIRM,
            "apiKey": "k",
            "secret": "s",
            "passphrase": "p",
        }
        os.environ["PAPER_ONLY"] = "1"
        self.assertFalse(live_allowed(secrets)[0])
        os.environ["GITHUB_ACTIONS"] = "true"
        os.environ["PAPER_ONLY"] = "0"
        self.assertFalse(live_allowed(secrets)[0])
        os.environ["GITHUB_ACTIONS"] = ""
        os.environ["CI"] = "1"
        self.assertFalse(live_allowed(secrets)[0])
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("不应联网")):
            res = place_order(secrets, "BTC-USDT-SWAP", "buy", "1")
        self.assertFalse(res["ok"])
        os.environ.pop("CI", None)
        os.environ["PAPER_ONLY"] = "1"

    def test_default_off(self):
        os.environ.pop("CI", None)
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ["PAPER_ONLY"] = "0"
        self.assertFalse(live_allowed({})[0])
        self.assertFalse(live_allowed({"live": True, "confirmed": True, "confirmText": "nope", "apiKey": "a", "secret": "b", "passphrase": "c"})[0])
        os.environ["PAPER_ONLY"] = "1"


if __name__ == "__main__":
    unittest.main()
