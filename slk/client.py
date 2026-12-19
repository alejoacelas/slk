"""Call any Slack web-client API method with the browser session (xoxc token + d cookie)."""
import json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, uuid
from .auth import cookie_header as _cookie_header
from . import auth

API = "https://{domain}.slack.com/api/"
TRACE = os.environ.get("SLK_TRACE")  # path: append every call (method, params without token, ok/error, ms)

# Public reads used by search, history, thread display and name resolution.
API_READS = {
    "search.messages", "search.files", "conversations.replies", "conversations.history",
    "conversations.info", "conversations.list", "conversations.members",
    "users.info", "users.list", "team.info", "usergroups.list",
}
EXPIRED_SESSION = {"invalid_auth", "not_authed", "token_expired", "token_revoked", "http_401"}


class SlackError(RuntimeError):
    def __init__(self, method, payload):
        self.method, self.payload = method, payload
        super().__init__(f"{method}: {payload.get('error', 'unknown_error')}"
                         + (f" ({payload['needed']})" if payload.get("needed") else ""))


class Client:
    def __init__(self, team: str | None = None, session: dict | None = None):
        s = session or auth.load()
        self.session = s
        teams = s["teams"]
        team = team or os.environ.get("SLK_TEAM") or _default_team(teams)
        match = [k for k, v in teams.items()
                 if team in (k, v.get("domain"), v.get("name")) or team.lower() == (v.get("name") or "").lower()]
        if not match:
            raise SystemExit(f"Unknown workspace {team!r}; signed in: " +
                             ", ".join(f"{v['domain']} ({v['name']})" for v in teams.values()))
        self.api_token = None
        self.team_id = match[0]
        self.team = teams[self.team_id]
        self.session = auth.team_session(s, self.team_id)
        self.base = API.format(domain=self.team["domain"])

    def call(self, method: str, files: dict | None = None, raw: bool = False, **params):
        """POST a method. params are sent as form fields; dict/list values are JSON-encoded."""
        if os.environ.get("SLK_READONLY") and not _is_read(method):
            raise SlackError(method, {"ok": False, "error": "refused_by_SLK_READONLY"})
        if files is not None and not isinstance(files, dict):
            params["files"], files = files, None  # a Slack param named `files` (e.g. files.completeUploadExternal)
        fields = {}
        for k, v in params.items():
            if v is None:
                continue
            fields[k] = json.dumps(v) if isinstance(v, (dict, list)) else ("true" if v is True else "false" if v is False else str(v))
        eligible = method in API_READS and not (raw or files or "token" in fields)
        if eligible and self.api_token:
            return self._api_call(method, fields, self.api_token)

        browser_fields = {"token": self.team["token"], "_x_reason": "slk", "_x_mode": "online",
                          "_x_sonic": "true", "_x_app_name": "client", **fields}
        if files:
            body, ctype = _multipart(browser_fields, files)
        else:
            body, ctype = urllib.parse.urlencode(browser_fields).encode(), "application/x-www-form-urlencoded"
        req = urllib.request.Request(self.base + method, data=body, headers={
            "Cookie": _cookie_header(self.session), "User-Agent": self.session.get("user_agent", "Mozilla/5.0"),
            "Content-Type": ctype, "Origin": "https://app.slack.com"})
        try:
            return self._send(method, req, params, raw)
        except SlackError as error:
            if not eligible or error.payload.get("error") not in EXPIRED_SESSION:
                raise
            reference = self._api_reference(method)
            if not reference:
                raise
            print(f"slk: {self.team['domain']} browser session returned {error.payload['error']}. "
                  f"Trying the official API user token for {method}.", file=sys.stderr)
            token = self._load_api_token(method, reference)
            identity = self._api_call("auth.test", {}, token)
            if (identity.get("team_id") != self.team_id or identity.get("bot_id")
                    or (self.team.get("user_id") and self.team["user_id"] != identity.get("user_id"))):
                raise SlackError(method, {"error": "api_fallback_identity_mismatch"})
            self.api_token = token
            return self._api_call(method, fields, token)

    def _api_reference(self, method):
        path = auth.SESSION.with_name("api-fallback.json")
        try:
            references = json.loads(path.read_text())
            reference = references.get(self.team_id)
            if reference is not None and not (isinstance(reference, str) and reference.startswith("op://")):
                raise ValueError()
            return reference
        except FileNotFoundError:
            return None
        except (OSError, ValueError, AttributeError):
            raise SlackError(method, {"error": "invalid_api_fallback_config"}) from None

    def _load_api_token(self, method, reference):
        try:
            token = subprocess.run(["op-agent", "read", reference], capture_output=True,
                                   text=True, check=True, timeout=15).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            token = ""
        if not token:
            raise SlackError(method, {"error": "api_fallback_token_unavailable"})
        return token

    def _api_call(self, method, fields, token):
        req = urllib.request.Request("https://slack.com/api/" + method,
                                     data=urllib.parse.urlencode(fields).encode())
        req.add_unredirected_header("Authorization", f"Bearer {token}")
        try:
            return self._send(method, req, fields)
        except SlackError as error:
            raise SlackError(method, {**error.payload, "source": "official_api_user_token"}) from None

    def _send(self, method, req, params, raw=False):
        t0 = time.time()
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = r.read()
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(int(e.headers.get("Retry-After", "2")) + 0.5)
                    continue
                data = e.read() or json.dumps({"ok": False, "error": f"http_{e.code}"}).encode()
                break
        if raw:
            return data
        out = json.loads(data)
        if TRACE:
            with open(TRACE, "a") as f:
                f.write(json.dumps({"t": round(t0, 3), "team": self.team_id, "method": method,
                                    "params": sorted(params), "ok": out.get("ok"), "error": out.get("error"),
                                    "ms": round((time.time() - t0) * 1000)}) + "\n")
        if not out.get("ok"):
            raise SlackError(method, out)
        return out

    def paginate(self, method: str, key: str, limit: int | None = None, **params):
        """Yield items across cursor pages (response_metadata.next_cursor)."""
        cursor, n = None, 0
        while True:
            out = self.call(method, cursor=cursor, **params)
            for item in out.get(key, []):
                yield item
                n += 1
                if limit and n >= limit:
                    return
            cursor = (out.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                return

    def get(self, url: str) -> bytes:
        """Download a private Slack URL (files, avatars) with the session cookie."""
        req = urllib.request.Request(url, headers={"Cookie": _cookie_header(self.session),
                                                   "Authorization": f"Bearer {self.team['token']}",
                                                   "User-Agent": self.session.get("user_agent", "Mozilla/5.0")})
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()


READ_VERBS = ("list", "info", "history", "replies", "get", "view", "counts", "search", "members", "lookup",
              "test", "feed", "read", "messages", "query", "suggestions", "fetch",
              "boot", "getWebSocketURL", "userBoot", "shares", "conversations")


def _is_read(method: str) -> bool:
    last = method.rsplit(".", 1)[-1]
    return last.startswith(READ_VERBS) or method.startswith("search.")


def _default_team(teams: dict) -> str:
    cfg = os.path.expanduser("~/.config/slk/default")
    if os.path.exists(cfg):
        return open(cfg).read().strip()
    return next(iter(teams))


def _multipart(fields: dict, files: dict):
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, (name, content, ctype) in files.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                     f'Content-Type: {ctype}\r\n\r\n'.encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
