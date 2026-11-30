"""auth, workspaces and the raw `call` escape hatch."""
import json, sys
from .. import auth


def register(sub):
    a = sub.add_parser("auth", help="show who you are, or refresh tokens from the agent Chrome")
    a.add_argument("action", nargs="?", choices=["test", "refresh", "workspaces"], default="test")
    a.set_defaults(func=_auth, no_client=False)
    c = sub.add_parser("call", help="call any Slack method: slk call conversations.history channel=C123 limit=5")
    c.add_argument("method")
    c.add_argument("params", nargs="*", help="key=value; value parsed as JSON when it looks like JSON; key=@file reads a file")
    c.set_defaults(func=_call)


def _auth(client, args):
    if args.action == "refresh":
        return auth.refresh()
    if args.action == "workspaces":
        return {k: {"name": v["name"], "domain": v["domain"], "user": v.get("user_id")} for k, v in auth.load()["teams"].items()}
    t = client.call("auth.test")
    return {k: t.get(k) for k in ("team", "team_id", "user", "user_id", "url")}


def _call(client, args):
    params, files = {}, {}
    for kv in args.params:
        k, _, v = kv.partition("=")
        if v.startswith("@"):
            path = v[1:]
            if k == "file":
                files[k] = (path.rsplit("/", 1)[-1], open(path, "rb").read(), "application/octet-stream")
                continue
            v = open(path).read()
        elif v[:1] in "[{" or v in ("true", "false", "null"):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        params[k] = v
    return client.call(args.method, files=files or None, **params)
