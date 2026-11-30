"""The real Slack web client in a background Chrome, signed in with the session's `d` cookie.

Used for what only the web client can do: huddle media (slk/media/daemon.py) and canvas editing
(slk/canvas_editor.py). Chrome is driven over the DevTools pipe (slk/media/cdp.py); its profile holds the
session cookie, so it lives in a mode-700 directory that the caller deletes when done.
"""
import contextlib, json, os, shutil, tempfile, time
from pathlib import Path
from . import auth
from .media.cdp import Chrome, CDPError

BASE_ARGS = ["--use-mock-keychain", "--window-size=1440,900"]


def start(profile: str | Path, headless: bool = True, log_path: str | None = None, args: list[str] = (),
          team: str | None = None) -> Chrome:
    """Start Chrome on a fresh profile and give it the Slack session cookies (the workspace's own, if it has them)."""
    s = auth.team_session(auth.load(), team)
    shutil.rmtree(profile, ignore_errors=True)
    os.makedirs(profile, mode=0o700)
    chrome = Chrome(str(profile), headless=headless, log_path=log_path, args=[
        *BASE_ARGS, *([f"--user-agent={s['user_agent']}"] if s.get("user_agent") else []), *args])
    from .auth import browser_cookies
    chrome.send("Storage.setCookies", {"cookies": browser_cookies(s, days=30)})
    return chrome


@contextlib.contextmanager
def session(headless: bool = True, team: str | None = None):
    """A one-shot Chrome with the Slack cookie; yields its first page and deletes the profile afterwards."""
    root = tempfile.mkdtemp(prefix="slk-web-")
    chrome = None
    try:
        chrome = start(os.path.join(root, "profile"), headless=headless, log_path=os.path.join(root, "chrome.log"), team=team)
        yield chrome.new_page()
    finally:
        if chrome:
            chrome.close()
        shutil.rmtree(root, ignore_errors=True)


def wait(page, expr: str, timeout: float = 40, every: float = 0.5):
    """Poll a JS expression until it returns something truthy; None on timeout."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = page.eval(expr, 15)
            if v:
                return v
        except CDPError:
            pass
        time.sleep(every)
    return None


def client_url(team_id: str, path: str = "") -> str:
    """A URL inside the web client for this workspace. /docs/ links open the browser's last workspace instead."""
    return f"https://app.slack.com/client/{team_id}/{path}".rstrip("/")


def open_in_client(page, team_id: str, path: str, ready: str, timeout: float = 60) -> bool:
    """Open a client URL and wait until the JS expression `ready` is true there. A fresh profile's first load
    can land on the workspace's default channel instead; then the URL is loaded again."""
    key = json.dumps(path.rstrip("/").split("/")[-1])
    for _ in range(3):
        page.eval("window.__slkOld = 1")   # tells the previous document apart from the new one
        page.navigate(client_url(team_id, path))
        where = wait(page, f"""window.__slkOld ? '' : location.href.includes({key}) ? (({ready}) ? 'here' : '')
                               : (/[/]client[/]T[A-Z0-9]+[/][CDG][A-Z0-9]+/.test(location.href) ? 'elsewhere' : '')""", timeout)
        if where != "elsewhere":
            return where == "here"
    return False
