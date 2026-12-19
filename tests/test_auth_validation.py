import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from slk import auth, cli
from slk.client import Client, SlackError


class WorkspaceValidation(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.enter = stack.enter_context
        tmp = self.enter(tempfile.TemporaryDirectory())
        self.enter(patch.object(auth, "SESSION", Path(tmp) / "session.json"))
        self.teams = {domain: {"domain": domain, "name": domain, "token": "test-token"}
                      for domain in ("healthy", "expired")}
        self.errors = {"expired": "invalid_auth", "retained": "token_revoked"}
        self.checked = {}

        def check(client, method):
            self.assertEqual(method, "auth.test")
            self.checked[client.team_id] = client.session["d"]
            if client.team_id in self.errors:
                raise SlackError(method, {"error": self.errors[client.team_id]})
            return {"ok": True}

        self.enter(patch.object(Client, "call", check))

    def agent_browser(self):
        commands = iter(["", json.dumps(self.teams),
                         json.dumps([{"name": "d", "domain": ".slack.com", "value": "new-cookie"}]),
                         json.dumps("test-agent"), ""])
        self.enter(patch.object(auth, "_chrome", side_effect=commands))
        self.enter(patch.object(auth, "has_agent_chrome", return_value=True))
        self.enter(patch.object(auth.time, "sleep"))

    def run_cli(self, action):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli.main(["auth", action])
        return code, out.getvalue(), err.getvalue()

    def test_refresh_saves_only_verified_updates(self):
        self.agent_browser()
        auth.save({"d": "old-cookie", "teams": {"retained": {"domain": "retained", "name": "Retained"},
                                               "expired": {**self.teams["expired"], "token": "previous"}}})
        code, out, err = self.run_cli("refresh")
        self.assertEqual(code, 3)
        self.assertFalse(out)
        report = json.loads(err)
        self.assertEqual(report["failed_workspaces"], self.errors)
        self.assertEqual(set(report["verified_workspaces"]), {"healthy"})
        self.assertEqual(self.checked, {"healthy": "new-cookie", "expired": "new-cookie", "retained": "old-cookie"})
        self.assertEqual(auth.load()["teams"]["expired"]["token"], "previous")
        self.assertEqual(auth.load()["teams"]["healthy"]["cookies"]["d"], "new-cookie")

    def test_login_rejects_every_expired_workspace(self):
        self.errors["healthy"] = "invalid_auth"
        profile = auth.SESSION.parent
        (profile / "Default").mkdir()
        self.enter(patch.object(auth, "PROFILE", profile))
        self.enter(patch.object(auth, "_profile_in_use", return_value=False))
        self.enter(patch.object(auth, "_d_cookie_on_disk", return_value=True))
        chrome = Mock()
        chrome.send.return_value = {"userAgent": "test-agent"}
        self.enter(patch.object(auth, "_open_profile", return_value=chrome))
        self.enter(patch.object(auth, "_first_page"))
        self.enter(patch.object(auth, "_d_cookie", return_value="new-cookie"))
        self.enter(patch.object(auth, "_wait_signed_in", return_value=({"d": "new-cookie"}, self.teams, None)))
        code, out, err = self.run_cli("login")
        self.assertEqual(code, 3)
        self.assertFalse(out)
        self.assertEqual(set(json.loads(err.splitlines()[-1])["failed_workspaces"]), set(self.teams))
        self.assertFalse(auth.SESSION.exists())

    def test_success_preserves_existing_output(self):
        self.errors.clear()
        self.agent_browser()
        code, out, err = self.run_cli("refresh")
        self.assertEqual(code, 0)
        self.assertFalse(err)
        self.assertEqual(json.loads(out), auth._summary({"teams": self.teams}))
