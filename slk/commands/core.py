"""auth, workspaces and the raw `call` escape hatch."""
import argparse, json, sys
from .. import auth


PASTE_HELP = """\
Sign in by copying the session out of a browser where you already use Slack (Chrome shown;
other browsers have the same panels). Both values are typed with hidden input.

  1. Open https://app.slack.com in Chrome, signed in, and open DevTools (Cmd+Opt+I / Ctrl+Shift+I).
  2. Token: Application > Local Storage > https://app.slack.com > localConfig_v2; expand
     teams > (your workspace) > token, and copy the value that starts with xoxc-.
  3. Cookie: Application > Cookies > https://app.slack.com > the cookie named d; copy its
     value (starts with xoxd-).
  4. Run `slk auth paste` and paste each when asked.
  5. For another workspace, repeat with its token (the d cookie is the same).

The token stops working when you sign out of Slack in that browser."""


def register(sub):
    a = sub.add_parser("auth", help="sign in (login, paste), refresh tokens, sign out, show who you are",
                       description="Without an action: show who you are in the workspace (auth.test).",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    a.set_defaults(func=_whoami, no_client=False)
    s = a.add_subparsers(dest="action", metavar="ACTION")
    s.add_parser("test", help="show who you are (the default)").set_defaults(func=_whoami, no_client=False)
    lg = s.add_parser("login", help="sign in to Slack in a Chrome window and save the session",
                      description="Open a Chrome window on slk's own profile (~/.config/slk/chrome-profile) at the "
                                  "Slack sign-in page. Sign in to one or more workspaces; slk saves the session once "
                                  "Slack has loaded, prints the workspaces and closes the window. Needs Google Chrome. "
                                  "Run it again with --workspace to add a workspace.")
    lg.add_argument("--workspace", metavar="URL", default="", help="open this workspace's sign-in page "
                    "(e.g. https://myteam.slack.com) and wait until it is signed in")
    lg.add_argument("--keep-open", action="store_true", help="leave the window open after saving; slk exits when you close it")
    lg.add_argument("--timeout", type=float, default=600, help="seconds to wait for sign-in (default 600)")
    lg.add_argument("--seed-from-session", action="store_true", help=argparse.SUPPRESS)
    lg.set_defaults(func=_login, no_client=True)
    default = "the agent Chrome (agent-chrome is on PATH)" if auth.has_agent_chrome() else "slk's Chrome profile"
    r = s.add_parser("refresh", help="reread the tokens from the signed-in browser",
                     description="Reread every workspace's token and the d cookie and save them. Default here: "
                                 f"{default}. slk's profile is read headlessly; it stays signed in after "
                                 "`slk auth login`, so this works without a window.")
    src = r.add_mutually_exclusive_group()
    src.add_argument("--profile", action="store_true", help="read slk's Chrome profile (~/.config/slk/chrome-profile)")
    src.add_argument("--agent-chrome", action="store_true", help="read the agent Chrome through `agent-chrome`")
    r.set_defaults(func=_refresh, no_client=True)
    s.add_parser("paste", help="sign in by pasting a token and cookie from your browser's DevTools",
                 description=PASTE_HELP, formatter_class=argparse.RawDescriptionHelpFormatter
                 ).set_defaults(func=lambda c, a: auth.paste(), no_client=True)
    s.add_parser("logout", help="delete the saved session (~/.config/slk/session.json)"
                 ).set_defaults(func=lambda c, a: auth.logout(), no_client=True)
    f = s.add_parser("forget", help="remove one workspace from the saved session (others stay signed in)")
    f.add_argument("workspace", help="name, subdomain or team id")
    f.set_defaults(func=lambda c, a: auth.forget(a.workspace), no_client=True)
    s.add_parser("workspaces", help="list the workspaces in the saved session").set_defaults(
        func=lambda c, a: {k: {"name": v["name"], "domain": v["domain"], "user": v.get("user_id")}
                           for k, v in auth.load()["teams"].items()}, no_client=True)
    c = sub.add_parser("call", help="call any Slack method: slk call conversations.history channel=C123 limit=5")
    c.add_argument("method")
    c.add_argument("params", nargs="*", help="key=value; value parsed as JSON when it looks like JSON; key=@file reads a file")
    c.set_defaults(func=_call)


def _whoami(client, args):
    t = client.call("auth.test")
    return {k: t.get(k) for k in ("team", "team_id", "user", "user_id", "url")}


def _login(client, args):
    return auth.login(args.workspace, keep_open=args.keep_open, timeout=args.timeout,
                      seed_from_session=args.seed_from_session)


def _refresh(client, args):
    if args.agent_chrome or (not args.profile and auth.has_agent_chrome()):
        return auth.refresh_agent_chrome()
    return auth.refresh_profile()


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
