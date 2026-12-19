import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from slk import auth
from slk.client import Client, SlackError


class ApiFallback(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.object(auth, "SESSION", path / "session.json"))
        self.config = path / "api-fallback.json"
        self.config.write_text(json.dumps({"T1": "op://test/slack/user_token"}))
        self.client = Client("T1", session={"d": "cookie", "teams": {
            "T1": {"token": "browser", "user_id": "U1", "domain": "test"}
        }})
        self.op = stack.enter_context(patch("slk.client.subprocess.run", return_value=Mock(stdout="api")))
        self.http = stack.enter_context(patch("slk.client.urllib.request.urlopen"))
        self.notice = stack.enter_context(redirect_stderr(io.StringIO()))

    def responses(self, *values):
        self.http.side_effect = [io.BytesIO(json.dumps(value).encode()) for value in values]

    def test_reads_retry_and_paginate_without_browser_credentials(self):
        identity = {"ok": True, "team_id": "T1", "user_id": "U1"}
        self.responses({"ok": False, "error": "invalid_auth"}, identity, {"ok": True}, {"ok": True})
        self.client.call("search.messages", query="hello")
        self.client.call("conversations.replies", channel="C1", ts="1.2")
        browser, probe, search, replies = [call.args[0] for call in self.http.call_args_list]
        self.assertEqual(parse_qs(browser.data.decode())["token"], ["browser"])
        for request in (probe, search, replies):
            self.assertEqual(request.get_header("Authorization"), "Bearer api")
            self.assertIsNone(request.get_header("Cookie"))
            self.assertNotIn("token", parse_qs(request.data.decode()))
        self.assertEqual(probe.full_url, "https://slack.com/api/auth.test")
        self.assertEqual(parse_qs(search.data.decode()), {"query": ["hello"]})
        self.assertIn("official API user token", self.notice.getvalue())
        self.op.assert_called_once()

    def test_fallback_requires_opt_in_eligible_method_and_auth_failure(self):
        for method, reason in (("auth.test", "invalid_auth"), ("chat.postMessage", "invalid_auth"),
                               ("client.counts", "invalid_auth"), ("search.messages", "missing_scope")):
            self.responses({"ok": False, "error": reason})
            with self.assertRaises(SlackError):
                self.client.call(method)
        self.config.write_text('{"T2": "op://other/workspace/token"}')
        self.responses({"ok": False, "error": "invalid_auth"})
        with self.assertRaises(SlackError):
            self.client.call("search.messages")
        self.op.assert_not_called()

    def test_rejects_token_for_another_workspace_or_user(self):
        for team, user in (("T2", "U1"), ("T1", "U2")):
            self.responses({"ok": False, "error": "token_revoked"},
                           {"ok": True, "team_id": team, "user_id": user})
            with self.assertRaisesRegex(SlackError, "api_fallback_identity_mismatch"):
                self.client.call("search.messages")
        self.assertEqual(self.http.call_count, 4)
