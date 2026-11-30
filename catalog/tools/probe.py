"""Probe which token types Slack accepts for each method, without side effects.

Usage: PYTHONPATH=<slk repo> python3 probe.py NAMES.json PARAMS.json OUT.jsonl [--dry-run]
  NAMES.json   list of method names
  PARAMS.json  {method: [param names seen]} used to pick invalid-target params
  OUT.jsonl    appended; methods already in it are skipped (resumable)

Rules:
  - unsafe families/names (see UNSAFE) are never called: probe = "skipped (unsafe)".
  - read verbs (list*, info, get*, history, replies, counts, view, members, test, search*, lookup*)
    are called with no params.
  - anything else is called with ONLY obviously invalid targets (channel=C00000000, ts=0, ...).
    When no target parameter is known, it is skipped: "skipped (no target param)".
Each method is called with the browser session (slk Client, xoxc + d cookie) and with the
official user token (xoxp, Authorization: Bearer). Results keep only the error code and Slack's
validation messages, never response content. Tokens are never printed.
"""
import fnmatch, json, os, re, sys, time, tomllib, urllib.error, urllib.parse, urllib.request

from slk.client import Client, SlackError

READ_EXACT = {"list", "info", "get", "history", "replies", "counts", "view", "members", "test"}
READ_PREFIX = ("search", "lookup", "get", "list")  # get*, list* (getInfo, listHeaders) are read-only by convention

# A get*/list* name that also contains one of these words (getOrCreate...) is not treated as a read.
MUTATING_WORD = re.compile(r"(?i)create|update|set(?!tings)|add|delete|remove|mark|generate|refresh|start|send|"
                           r"save|write|clear|reset|join|leave|invite|post|share|publish|upload|import|token")

# Families from the task brief, matched case-insensitively; never called.
UNSAFE = ["auth.revoke", "auth.signout*", "*.delete*", "*.leave", "*.archive", "*.kick", "*.remove*",
          "users.deletePhoto", "users.setPresence", "users.profile.set", "team.*.set*", "admin.*",
          "*.invite*", "*.create*", "chat.postMessage", "*.mark*", "*.close", "dnd.*", "apps.uninstall",
          "migration.*", "signup.*", "*.reset*", "*.revoke*", "*.disable*", "*.deactivate*",
          "users.emailtoken.*"]  # may email a sign-in token
# Extra caution for non-read methods: whole families touching sign-in, billing, calls and apps.
UNSAFE_EXTRA = ["auth.*", "payments.*", "billing.*", "enterprise.*", "huddles.*", "rooms.*", "screenhero.*",
          "calls.*", "promo.*", "developer.*", "oauth.*", "openid.*", "apps.permissions.*"]
# Extra caution, matched on the last segment: verbs that may act on the caller or team when no
# target is given, or that send, share or answer something to other people.
UNSAFE_LAST = ("set", "clear", "end", "cancel", "signout", "signOut", "logout", "disconnect", "uninstall",
               "purge", "wipe", "destroy", "trash", "erase", "transfer", "upgrade", "downgrade", "pay",
               "purchase", "charge", "send", "post", "share", "publish", "unpublish", "notify", "ring",
               "knock", "subscribe", "unsubscribe", "redeem", "approve", "deny", "decline", "accept",
               "request", "snooze", "mute", "convert", "migrate", "enable", "dismiss", "confirm", "submit",
               "trigger", "run", "execute", "invoke", "dispatch", "broadcast", "email", "sms", "upload", "import",
               "bulk", "resend")

# Invalid targets by parameter name.
TARGETS = {
    "channel": "C00000000", "channel_id": "C00000000", "conversation_id": "C00000000", "conversation": "C00000000",
    "ts": "0", "thread_ts": "0", "message_ts": "0", "timestamp": "0",
    "file": "F00000000", "file_id": "F00000000", "canvas_id": "F00000000", "list_id": "F00000000",
    "id": "X000", "item_id": "X000", "record_id": "X000",
    "user": "U00000000", "user_id": "U00000000", "users": "U00000000",
    "team": "T00000000", "team_id": "T00000000",
    "app_id": "A00000000", "app": "A00000000", "bot_id": "B00000000", "bot": "B00000000",
    "usergroup": "S00000000", "usergroup_id": "S00000000",
    "workflow_id": "Wf00000000", "trigger_id": "Ft00000000", "bookmark_id": "Bk00000000",
    "reminder": "Rm00000000", "call_id": "R00000000", "view_id": "V00000000", "section_id": "L00000000",
    "channel_section_id": "L00000000", "draft_id": "Dr00000000", "function_id": "Fn00000000",
}


def classify(name):
    low = name.lower()
    for pat in UNSAFE:
        if fnmatch.fnmatchcase(low, pat.lower()):
            return "unsafe", pat
    last = name.split(".")[-1]
    if last in READ_EXACT or (last.startswith(READ_PREFIX) and not MUTATING_WORD.search(last)):
        return "read", None
    for pat in UNSAFE_EXTRA:
        if fnmatch.fnmatchcase(low, pat.lower()):
            return "unsafe", pat
    for v in UNSAFE_LAST:
        if last.lower().startswith(v.lower()):
            return "unsafe", "last segment " + v + "*"
    return "target", None


def targets_for(params):
    """Invalid values for every target param; empty unless an ID param other than team/team_id is
    present (Slack ignores team_id on a single workspace, and a timestamp alone names nothing)."""
    t = {p: TARGETS[p] for p in params if p in TARGETS}
    return t if set(t) - {"team", "team_id", "ts", "thread_ts", "message_ts", "timestamp"} else {}


def outcome(err):
    if err is None:
        return "accepted"
    if err == "not_allowed_token_type":
        return "refused_token_type"
    if err in ("invalid_auth", "not_authed", "missing_scope", "unknown_method", "method_deprecated",
               "token_revoked", "account_inactive", "no_permission", "not_allowed", "access_denied",
               "ekm_access_denied", "team_access_not_granted", "feature_not_enabled", "not_an_admin",
               "not_an_enterprise", "restricted_action", "user_is_restricted", "enterprise_is_restricted"):
        return err
    if err.startswith("http_"):
        return err
    return "accepted"  # argument/validation errors mean the token got past auth


def call_official(tok, method, params):
    body = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request("https://slack.com/api/" + method, data=body,
                                 headers={"Authorization": "Bearer " + tok,
                                          "Content-Type": "application/x-www-form-urlencoded"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(int(e.headers.get("Retry-After", "2")) + 0.5)
                continue
            try:
                return json.loads(e.read())
            except Exception:
                return {"ok": False, "error": f"http_{e.code}"}
        except Exception as e:
            return {"ok": False, "error": "transport_" + type(e).__name__}


def call_browser(c, method, params):
    try:
        return c.call(method, **params)
    except SlackError as e:
        return e.payload
    except Exception as e:
        return {"ok": False, "error": "transport_" + type(e).__name__}


def summarize(resp):
    err = None if resp.get("ok") else resp.get("error", "unknown_error")
    out = {"error": err, "outcome": outcome(err)}
    msgs = (resp.get("response_metadata") or {}).get("messages")
    if msgs and not resp.get("ok"):
        out["messages"] = [m for m in msgs if isinstance(m, str)][:5]
    for k in ("needed", "provided", "arg"):
        if resp.get(k) and not resp.get("ok"):
            out[k] = resp[k]
    return out


def main():
    names = json.load(open(sys.argv[1]))
    params = json.load(open(sys.argv[2]))
    out_path = sys.argv[3]
    dry = "--dry-run" in sys.argv
    done = set()
    if os.path.exists(out_path):
        for line in open(out_path):
            done.add(json.loads(line)["name"])
    tok = tomllib.load(open(os.path.expanduser("~/.local/share/slack-pp-cli/credentials.toml"), "rb"))["access_token"]
    c = Client()
    counts = {}
    with open(out_path, "a") as f:
        for name in names:
            if name in done:
                continue
            kind, pat = classify(name)
            rec = {"name": name, "mode": kind}
            if kind == "unsafe":
                rec["probe"] = f"skipped (unsafe: {pat})"
            else:
                args = {} if kind == "read" else targets_for(params.get(name, []))
                if kind == "target" and not args:
                    rec["probe"] = "skipped (no target param)"
                else:
                    rec["args"] = args
                    if not dry:
                        rec["browser"] = summarize(call_browser(c, name, args))
                        time.sleep(0.17)
                        rec["official"] = summarize(call_official(tok, name, args))
                        time.sleep(0.17)
                    rec["probe"] = "called"
            counts[rec["probe"].split(":")[0]] = counts.get(rec["probe"].split(":")[0], 0) + 1
            if not dry:
                f.write(json.dumps(rec) + "\n"); f.flush()
    print(counts)


if __name__ == "__main__":
    main()
