"""Browser-session credentials (an xoxc token per workspace plus the shared `d` cookie), kept in
~/.config/slk/session.json (mode 600).

Ways to get them:
- login:   a visible Chrome on slk's own profile (~/.config/slk/chrome-profile); the user signs in there.
- refresh: reread the tokens from that profile headlessly, or from Alejo's agent Chrome (`agent-chrome`).
- paste:   the user copies the token and cookie out of their own browser's DevTools.
"""
import getpass, json, os, shutil, subprocess, sys, time, urllib.parse
from pathlib import Path

SESSION = Path(os.environ.get("SLK_SESSION", Path.home() / ".config/slk/session.json"))
PROFILE = Path(os.environ.get("SLK_CHROME_PROFILE", Path.home() / ".config/slk/chrome-profile"))
CHROME_SESSION = "slk-auth"
SIGNIN = "https://app.slack.com/signin"
# Sent by `auth paste`, which has no browser to read a user agent from.
PASTE_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36")

# Every workspace the web client knows in this browser, from app.slack.com's localStorage.
TEAMS_JS = ('(() => { const c = JSON.parse(localStorage.getItem("localConfig_v2") || "null"); if (!c || !c.teams) return null;'
            ' return Object.fromEntries(Object.entries(c.teams).filter(([k, v]) => (v.token || "").startsWith("xoxc-"))'
            '.map(([k, v]) => [k, {token: v.token, name: v.name, url: v.url, domain: v.domain, user_id: v.user_id,'
            ' enterprise_id: v.enterprise_id || null}])); })()')


def has_agent_chrome() -> bool:
    return shutil.which("agent-chrome") is not None


# ---------- agent Chrome (Alejo's setup) ----------
def _chrome(*args):
    r = subprocess.run(["agent-chrome", CHROME_SESSION, *args], capture_output=True, text=True, timeout=90)
    if r.returncode:
        raise SystemExit(f"agent-chrome {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def refresh_agent_chrome(team_hint: str = "") -> dict:
    """Open Slack in the agent Chrome, read every signed-in workspace's xoxc token and the d cookie."""
    if not has_agent_chrome():
        raise SystemExit("agent-chrome is not on PATH; use `slk auth refresh` (slk's own Chrome profile) instead.")
    _chrome("tab", "new", "https://app.slack.com/client/" + team_hint)
    try:
        time.sleep(8)
        teams = json.loads(_chrome("eval", f"JSON.stringify({TEAMS_JS})"))
        teams = json.loads(teams) if isinstance(teams, str) else teams
        cookies = json.loads(_chrome("--json", "cookies"))
        cookies = cookies.get("data", {}).get("cookies", cookies) if isinstance(cookies, dict) else cookies
        jar = _jar(cookies)
        ua = json.loads(_chrome("eval", "navigator.userAgent"))
    finally:
        _chrome("tab", "close")
    return _finish(jar, teams, ua)


# ---------- slk's own Chrome profile ----------
# Chrome's device-bound session cookies: when Chrome offers them at sign-in, Slack ties the session to a key only
# that Chrome holds and issues a `dbd` cookie that lasts 30 minutes, so a session copied out of the browser stops
# working. With the feature off, Slack falls back to its ordinary long-lived `d` cookie.
NO_DBSC = "--disable-features=DeviceBoundSessions"


def _profile_in_use() -> bool:
    """Chrome leaves a SingletonLock symlink (host-pid) in a profile it has open."""
    try:
        pid = int(os.readlink(PROFILE / "SingletonLock").rsplit("-", 1)[1])
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, IndexError):
        return False


def _open_profile(headless: bool):
    from .media.cdp import Chrome
    if _profile_in_use():
        raise SystemExit(f"slk's Chrome profile is open in another window ({PROFILE}); close that window first.")
    PROFILE.mkdir(parents=True, exist_ok=True)
    os.chmod(PROFILE, 0o700)   # the profile holds the Slack session cookie
    # Always the same flags, so the cookie store written by a visible window can be read by a headless one.
    return Chrome(str(PROFILE), headless=headless, args=["--use-mock-keychain", NO_DBSC, "--window-size=1200,900"])


def _first_page(chrome):
    from .media.cdp import Page
    for t in chrome.send("Target.getTargets")["targetInfos"]:
        if t["type"] == "page":
            s = chrome.send("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
            return Page(chrome, t["targetId"], s)
    return chrome.new_page()


# Slack's session cookies. `d` is the session; sessions bound to the device (Chrome's DBSC, Slack since
# 16 Nov 2026) also need `dbd`, a 30-minute cookie (Slack answers HTTP 403 without it).
SESSION_COOKIES = ("d", "dbd")   # not d-s: replaying it got sessions revoked on an Enterprise Grid org (msga #139)


def cookie_header(session: dict) -> str:
    jar = session.get("cookies") or {"d": session["d"]}
    return "; ".join(f"{k}={v}" for k, v in jar.items() if v and k in SESSION_COOKIES)


def browser_cookies(session: dict, days: int = 365) -> list:
    """The session's cookies in the shape CDP's Storage.setCookies takes."""
    jar = session.get("cookies") or {"d": session["d"]}
    return [{"name": k, "value": v, "domain": ".slack.com", "path": "/", "secure": True, "httpOnly": True,
             "sameSite": "Lax", "expires": time.time() + 86400 * days} for k, v in jar.items() if v and k in SESSION_COOKIES]


def _jar(cookies: list) -> dict:
    return {c["name"]: c["value"] for c in cookies
            if c["name"] in SESSION_COOKIES and c["domain"].endswith("slack.com") and c["value"]}


def _session_cookies(chrome) -> dict:
    return _jar(chrome.send("Storage.getCookies").get("cookies", []))


def _d_cookie(chrome) -> str | None:
    for c in chrome.send("Storage.getCookies").get("cookies", []):
        if c["name"] == "d" and c["domain"].endswith("slack.com") and c["value"]:
            return c["value"]
    return None


class _Watcher:
    """Reads the workspaces from every tab that has the Slack web client open."""

    def __init__(self, chrome):
        self.chrome, self.pages = chrome, {}

    def teams(self) -> dict:
        from .media.cdp import Page, CDPError
        found = {}
        try:
            targets = self.chrome.send("Target.getTargets", timeout=10)["targetInfos"]
        except CDPError:
            return found
        for t in targets:
            if t["type"] != "page" or not t["url"].startswith("https://app.slack.com/client"):
                continue
            try:
                if t["targetId"] not in self.pages:
                    s = self.chrome.send("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
                    self.pages[t["targetId"]] = Page(self.chrome, t["targetId"], s)
                found.update(self.pages[t["targetId"]].eval(TEAMS_JS, 10) or {})
            except CDPError:
                self.pages.pop(t["targetId"], None)
        return found

    def user_agent(self) -> str:
        page = next(iter(self.pages.values()), None)
        ua = page.eval("navigator.userAgent", 10) if page else self.chrome.send("Browser.getVersion")["userAgent"]
        return ua.replace("HeadlessChrome", "Chrome")


def _wait_signed_in(chrome, want: str = "", timeout: float = 600, settle: float = 4, on_tick=None,
                    open_client: bool = False):
    """Poll until the d cookie is set and the web client lists at least one workspace (the one matching `want`,
    if given), then wait until the list stops changing for `settle` seconds. Returns (d, teams, watcher).

    open_client: once the d cookie exists (Slack sets it only on sign-in), load the web client in a background
    tab, and reload it every 15 s until ready, so the workspaces can be read even if the user's own tab stays
    on the sign-in page's workspace list or the "open the desktop app" page."""
    w, last, stable_since, end = _Watcher(chrome), None, 0.0, time.time() + timeout
    client_tab, loaded = None, None
    while time.time() < end:
        if chrome.closed.is_set():
            raise SystemExit("The Chrome window was closed before sign-in finished.")
        if on_tick:
            on_tick()
        d, teams = _d_cookie(chrome), w.teams()
        ready = d and teams and (not want or any(_matches(v, want) for v in teams.values()))
        if ready:
            key = (d, tuple(sorted((k, v["token"]) for k, v in teams.items())))
            if key != last:
                last, stable_since = key, time.time()
            elif time.time() - stable_since >= settle:
                return _session_cookies(chrome), teams, w
        else:
            last = None
            if open_client and d and loaded is None:
                loaded = time.time() - 10   # give the user's own tab 5 s to reach the client first
            if open_client and d and time.time() - loaded > 15:
                if client_tab:
                    chrome.send("Target.closeTarget", {"targetId": client_tab})
                client_tab = chrome.send("Target.createTarget", {"url": "https://app.slack.com/client",
                                                                 "background": True})["targetId"]
                loaded = time.time()
        time.sleep(1)
    raise SystemExit(f"Not signed in after {int(timeout)}s; run `slk auth login` again.")


def _matches(team: dict, want: str) -> bool:
    host = urllib.parse.urlparse(want if "//" in want else "https://" + want).hostname or want
    return want in (team.get("domain"), team.get("name")) or host == urllib.parse.urlparse(team.get("url") or "").hostname \
        or host.split(".")[0] == team.get("domain")


def _finish(jar: dict, teams: dict, ua: str, workspace: str = "") -> dict:
    from .client import Client, SlackError
    if not jar.get("d") or not teams:
        raise SystemExit("No signed-in Slack workspace found in this browser. Sign in there and try again.")
    fresh = {"d": jar["d"], "cookies": jar, "user_agent": ua, "teams": teams, "refreshed": int(time.time())}
    old = load(missing_ok=True)
    verified, failed = {}, {}
    # A refresh can retain entries from another browser. Check those with their saved cookies.
    sources = [(fresh, teams)]
    if old:
        sources.append((old, {k: v for k, v in old["teams"].items() if k not in teams}))
    for session, entries in sources:
        for tid, team in entries.items():
            label = team.get("domain") or tid
            try:
                Client(tid, session=session).call("auth.test")
            except SlackError as e:
                failed[label] = e.payload.get("error") or "unknown_error"
            except (OSError, ValueError):
                failed[label] = "could_not_verify"
            else:
                verified[tid] = team
    accepted = {tid: team for tid, team in teams.items() if tid in verified}
    if accepted:
        merge_save({**fresh, "teams": accepted})
    if workspace and not any(_matches(team, workspace) for team in teams.values()):
        failed[workspace] = "not_in_browser_session"
    if failed:
        raise SlackError("auth.test", {"error": next(iter(failed.values())), "failed_workspaces": failed,
                                       "verified_workspaces": _summary({"teams": verified})})
    return _summary({"teams": verified})


def _d_cookie_on_disk() -> bool:
    """True once the profile's cookie database holds Slack's d cookie (names are stored in clear text)."""
    import shutil, sqlite3, tempfile
    db = PROFILE / "Default" / "Cookies"
    if not db.exists():
        return False
    with tempfile.TemporaryDirectory() as tmp:
        for suffix in ("", "-wal", "-journal"):
            if (db.parent / (db.name + suffix)).exists():
                shutil.copy(db.parent / (db.name + suffix), Path(tmp) / ("Cookies" + suffix))
        try:
            con = sqlite3.connect(Path(tmp) / "Cookies")
            n = con.execute("select count(*) from cookies where name='d' and host_key like '%slack.com'").fetchone()[0]
            con.close()
            return n > 0
        except sqlite3.Error:
            return False


def login(workspace: str = "", keep_open: bool = False, timeout: float = 600, seed_from_session: bool = False) -> dict:
    """Sign in through a plain Chrome window, then read the session headlessly.

    The window is an ordinary Chrome with no remote control attached: Google (and some SSO providers) refuse to
    sign in inside a browser driven over the DevTools protocol, which breaks "Sign in with Google" on Slack.
    slk watches the profile's cookie file for Slack's d cookie, closes the window, and reads the tokens the
    same way `slk auth refresh` does."""
    if seed_from_session:
        return _login_cdp(workspace, keep_open, timeout, seed_from_session)
    import signal, subprocess
    from .media.cdp import find_chrome
    if _profile_in_use():
        raise SystemExit(f"slk's Chrome profile is open in another window ({PROFILE}); close that window first.")
    PROFILE.mkdir(parents=True, exist_ok=True)
    os.chmod(PROFILE, 0o700)
    url = SIGNIN
    if workspace:
        url = (workspace if "//" in workspace else "https://" + workspace).rstrip("/")
        url = url if "." in urllib.parse.urlparse(url).hostname else url + ".slack.com"
        url += "/signin" if urllib.parse.urlparse(url).path in ("", "/") else ""
    had_cookie = _d_cookie_on_disk()
    if had_cookie and not workspace and not keep_open:
        print("slk's Chrome profile has a saved session. Checking it with Slack. To add another workspace:\n"
              "  slk auth login --workspace NAME.slack.com", file=sys.stderr)
        return refresh_profile()
    proc = subprocess.Popen([find_chrome(), f"--user-data-dir={PROFILE}", "--use-mock-keychain", NO_DBSC, "--no-first-run",
                             "--no-default-browser-check", "--window-size=1200,900", url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Sign in to Slack in the Chrome window that just opened. If Slack offers to open the desktop app,\n"
          "choose to use Slack in your browser. slk closes the window by itself once you're signed in\n"
          "(this can take up to 30 seconds after Slack loads). Run `slk auth login` again to add more workspaces.",
          file=sys.stderr)
    if had_cookie:
        print("This profile was already signed in: when you're done, quit that Chrome (Cmd+Q / close all windows).",
              file=sys.stderr)
    end = time.time() + timeout
    try:
        while time.time() < end:
            if proc.poll() is not None and not _d_cookie_on_disk():
                raise SystemExit("The Chrome window was closed before sign-in finished.")
            if _d_cookie_on_disk() and (not had_cookie or proc.poll() is not None or keep_open):
                break
            if had_cookie and not keep_open:
                # Already signed in before: wait for the user to add a workspace and close the window.
                if proc.poll() is not None:
                    break
            time.sleep(2)
        else:
            raise SystemExit(f"Not signed in after {int(timeout)}s; run `slk auth login` again.")
        if keep_open:
            proc.wait()
        else:
            time.sleep(5)   # let Slack finish loading and Chrome write its cookie store
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
    for _ in range(10):   # Chrome releases the profile lock a moment after exiting
        if not _profile_in_use():
            break
        time.sleep(0.5)
    return refresh_profile(workspace=workspace)


def _login_cdp(workspace: str = "", keep_open: bool = False, timeout: float = 600, seed_from_session: bool = False) -> dict:
    """Open a visible Chrome on slk's profile at the Slack sign-in page and save the session once signed in."""
    seed = load() if seed_from_session else None   # testing only: start with an existing session's cookie
    chrome = _open_profile(headless=False)
    try:
        if seed:
            chrome.send("Storage.setCookies", {"cookies": browser_cookies(seed)})
        url = SIGNIN
        if workspace:
            url = (workspace if "//" in workspace else "https://" + workspace).rstrip("/")
            url = url if "." in urllib.parse.urlparse(url).hostname else url + ".slack.com"
            url += "/signin" if urllib.parse.urlparse(url).path in ("", "/") else ""
        _first_page(chrome).navigate(url)
        print("Sign in to Slack in the Chrome window that just opened (sign in to as many workspaces as you like).\n"
              "If Slack offers to open the desktop app, choose to use Slack in your browser; slk continues once\n"
              "Slack has loaded there.", file=sys.stderr)
        d, teams, w = _wait_signed_in(chrome, want=workspace, timeout=timeout, open_client=True)
        result = _finish(d, teams, w.user_agent(), workspace)
        if keep_open:
            print(json.dumps(result, indent=1, ensure_ascii=False), flush=True)
            print("Saved. The window stays open; slk exits when you close it.", file=sys.stderr)
            chrome.closed.wait()
            return None
        return result
    finally:
        chrome.close()


def refresh_profile(timeout: float = 90, workspace: str = "") -> dict:
    """Reread the tokens from slk's Chrome profile without a window (the d cookie lasts; tokens rotate)."""
    if not (PROFILE / "Default").exists():
        raise SystemExit("slk's Chrome profile has never been signed in; run `slk auth login` first.")
    from .media.cdp import CDPError
    chrome = _open_profile(headless=True)
    try:
        page = _first_page(chrome)
        ua = chrome.send("Browser.getVersion")["userAgent"].replace("HeadlessChrome", "Chrome")
        page.send("Network.setUserAgentOverride", {"userAgent": ua})
        if not _d_cookie(chrome):
            raise SystemExit("slk's Chrome profile is signed out; run `slk auth login`.")
        page.navigate("https://app.slack.com/client")

        def signed_out():
            try:
                href = page.eval("location.href", 10) or ""
            except CDPError:   # mid-navigation
                return
            if "/signin" in href:
                raise SystemExit("slk's Chrome profile is signed out of Slack; run `slk auth login`.")

        d, teams, _ = _wait_signed_in(chrome, timeout=timeout, settle=3, on_tick=signed_out)
        return _finish(d, teams, ua, workspace)
    finally:
        chrome.close()


def _set_d(chrome, d: str) -> None:
    chrome.send("Storage.setCookies", {"cookies": [{
        "name": "d", "value": d, "domain": ".slack.com", "path": "/", "secure": True, "httpOnly": True,
        "sameSite": "Lax", "expires": time.time() + 86400 * 365}]})


# ---------- manual ----------
def paste() -> dict:
    """Prompt for a token and the d cookie (hidden input), check them with auth.test, and save."""
    token = getpass.getpass("xoxc token (input hidden): ").strip()
    d = getpass.getpass("d cookie (input hidden): ").strip()
    dbd = getpass.getpass("dbd cookie, if your browser has one (input hidden, Enter to skip): ").strip()
    dbd = dbd[4:] if dbd.startswith("dbd=") else dbd
    if not token.startswith("xoxc-"):
        raise SystemExit("That token does not start with xoxc-; copy the `token` value from localConfig_v2.")
    if d.startswith("d="):
        d = d[2:]
    if not d.startswith("xoxd-"):
        raise SystemExit("That cookie does not start with xoxd-; copy the value of the cookie named d.")
    if "%" not in d:   # DevTools can show the cookie decoded; Slack expects it URL-encoded
        d = urllib.parse.quote(d, safe="")
    from .client import Client, SlackError
    jar = {"d": d, **({"dbd": dbd} if dbd else {})}
    probe = Client("_", session={"d": d, "cookies": jar, "user_agent": PASTE_UA,
                                 "teams": {"_": {"token": token, "domain": "", "name": "?"}}})
    probe.base = "https://slack.com/api/"   # the workspace is unknown until auth.test answers
    try:
        t = probe.call("auth.test")
    except SlackError as e:
        hint = " If your browser has a cookie named dbd, paste it too." if not dbd else ""
        raise SystemExit(f"Slack rejected the token and cookie ({e.payload.get('error')}); copy them again.{hint}")
    team = {"token": token, "name": t.get("team"), "url": t.get("url"),
            "domain": urllib.parse.urlparse(t.get("url") or "").hostname.split(".")[0],
            "user_id": t.get("user_id"), "enterprise_id": t.get("enterprise_id")}
    session = load(missing_ok=True) or {}
    if session.get("d") != d:   # tokens belong to one cookie; a new cookie starts a new session
        session = {"d": d, "user_agent": PASTE_UA, "teams": {}}
    session["cookies"] = jar
    session["teams"][t["team_id"]] = team
    session["refreshed"] = int(time.time())
    return _summary(merge_save(session))


def logout() -> str:
    if not SESSION.exists():
        return "No session saved."
    SESSION.unlink()
    note = f"\nslk's Chrome profile is still signed in; delete {PROFILE} to sign it out too." if PROFILE.exists() else ""
    return f"Deleted {SESSION}.{note}"


# ---------- storage ----------
def _summary(session: dict) -> dict:
    return {k: {"name": v.get("name"), "domain": v.get("domain")} for k, v in session["teams"].items()}


def team_session(session: dict, team_id: str | None) -> dict:
    """The session as seen by one workspace: its own cookies when it has them (sign-ins from different
    browsers each bring their own cookie jar), otherwise the shared ones."""
    jar = (session["teams"].get(team_id) or {}).get("cookies") if team_id else None
    return {**session, "d": jar["d"], "cookies": jar} if jar else session


def merge_save(new: dict) -> dict:
    """Save a fresh sign-in without dropping workspaces signed in elsewhere: every workspace keeps the cookies
    it was signed in with, and a workspace in the new sign-in takes the new ones."""
    old = load(missing_ok=True) or {"teams": {}}
    old_jar = old.get("cookies") or ({"d": old["d"]} if old.get("d") else None)
    new_jar = new.get("cookies") or {"d": new["d"]}
    teams = {}
    for tid, t in old.get("teams", {}).items():
        t = dict(t)
        if not t.get("cookies") and old_jar:
            t["cookies"] = old_jar
        teams[tid] = t
    for tid, t in new["teams"].items():
        teams[tid] = {**t, "cookies": new_jar}
    session = {**new, "teams": teams}
    save(session)
    return session


def forget(team: str) -> str:
    s = load()
    hits = [k for k, v in s["teams"].items() if team in (k, v.get("domain"), v.get("name"))]
    if not hits:
        raise SystemExit(f"No saved workspace matches {team!r}.")
    for k in hits:
        del s["teams"][k]
    save(s)
    return f"Removed {', '.join(hits)} from the saved session."


def save(session: dict) -> None:
    SESSION.parent.mkdir(parents=True, exist_ok=True)
    tmp = SESSION.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(json.dumps(session))
    tmp.replace(SESSION)


def load(missing_ok: bool = False) -> dict | None:
    if not SESSION.exists():
        if missing_ok:
            return None
        raise SystemExit("No Slack session yet: run `slk auth login` (or `slk auth paste`).")
    return json.loads(SESSION.read_text())
