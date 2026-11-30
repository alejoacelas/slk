"""Browser-session credentials: read from the agent Chrome, kept in ~/.config/slk/session.json and 1Password."""
import json, os, subprocess, sys, time
from pathlib import Path

SESSION = Path(os.environ.get("SLK_SESSION", Path.home() / ".config/slk/session.json"))
OP_ITEM = os.environ.get("SLK_OP_ITEM", "op://mac-agents/Slack browser session/session")
CHROME_SESSION = "slk-auth"


def _chrome(*args):
    r = subprocess.run(["agent-chrome", CHROME_SESSION, *args], capture_output=True, text=True, timeout=90)
    if r.returncode:
        raise SystemExit(f"agent-chrome {args[0]} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def refresh(team_hint: str = "") -> dict:
    """Open Slack in the agent Chrome, read every signed-in workspace's xoxc token and the d cookie."""
    _chrome("tab", "new", "https://app.slack.com/client/" + team_hint)
    try:
        time.sleep(8)
        teams = json.loads(json.loads(_chrome("eval",
            'JSON.stringify(Object.fromEntries(Object.entries(JSON.parse(localStorage.getItem("localConfig_v2")).teams)'
            '.map(([k,v])=>[k,{token:v.token,name:v.name,url:v.url,domain:v.domain,user_id:v.user_id,enterprise_id:v.enterprise_id||null}])))')))
        cookies = json.loads(_chrome("--json", "cookies"))
        cookies = cookies.get("data", {}).get("cookies", cookies) if isinstance(cookies, dict) else cookies
        d = next(c["value"] for c in cookies if c["name"] == "d" and c["domain"].endswith("slack.com"))
        ua = json.loads(_chrome("eval", "navigator.userAgent"))
    finally:
        _chrome("tab", "close")
    session = {"d": d, "user_agent": ua, "teams": teams, "refreshed": int(time.time())}
    save(session)
    return {k: v["name"] for k, v in teams.items()}


def save(session: dict) -> None:
    SESSION.parent.mkdir(parents=True, exist_ok=True)
    tmp = SESSION.with_suffix(".tmp")
    tmp.write_text(json.dumps(session))
    os.chmod(tmp, 0o600)
    tmp.replace(SESSION)


def load() -> dict:
    if not SESSION.exists():
        raise SystemExit("No Slack session yet: run `slk auth refresh` (on the Mac, needs agent-chrome).")
    return json.loads(SESSION.read_text())
