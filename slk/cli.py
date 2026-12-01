"""slk: Slack from the command line with the browser session. Each module in slk/commands registers commands."""
import argparse, importlib, json, pkgutil, sys
from . import commands
from .client import Client, SlackError


def out(obj, args):
    if getattr(args, "json", False) or not isinstance(obj, str):
        json.dump(obj, sys.stdout, indent=1, ensure_ascii=False, default=str)
        sys.stdout.write("\n")
    else:
        print(obj)


EPILOG = """\
any method:  slk call METHOD key=value ...   (e.g. slk call conversations.info channel=C0123ABC)
             reaches every Slack API method the web client can, with the same session
read-only:   SLK_READONLY=1 slk ...   refuses every method that writes (post, react, edit, delete...)
help:        slk COMMAND --help shows each command's options and examples
errors:      JSON on stderr with Slack's error and a "hint" saying what to do next; exit code 3 means
             the saved session stopped working (run `slk auth refresh`, then `slk auth login` if needed)"""


# Errors that mean the saved session no longer works (exit code 3, so scripts and agents can tell them apart).
AUTH_ERRORS = {"invalid_auth", "not_authed", "account_inactive", "token_revoked", "token_expired",
               "user_removed_from_team", "team_disabled", "http_401", "http_403"}

HINTS = {
    "invalid_auth": "The saved session no longer works (signed out, password changed, or the workspace's session "
                    "length ran out). Run `slk auth refresh`, then retry; if that fails too, run `slk auth login`.",
    "http_403": "Slack refused the session cookie. Usually a device-bound session (cookie `dbd`, lasts 30 minutes): "
                "run `slk auth refresh`; if it keeps happening, sign in again with `slk auth login`, which signs in "
                "without device binding.",
    "account_inactive": "This account is deactivated in that workspace; drop it with `slk auth forget WORKSPACE`.",
    "user_removed_from_team": "You were removed from that workspace; drop it with `slk auth forget WORKSPACE`.",
    "not_allowed_token_type": "Slack accepts this public method only from official app tokens. Use the slk command "
                              "for the same thing (`slk --help`), or find the web client's own method in "
                              "catalog/methods.json and call it with `slk call`.",
    "ratelimited": "Slack is rate-limiting; slk already retried. Wait a minute and run it again.",
    "missing_scope": "Your role or plan doesn't allow this, or it needs an official app token.",
    "access_denied": "Your role or the workspace's settings don't allow this (an admin may need to).",
    "feature_disabled": "The workspace's plan or settings turn this feature off.",
    "paid_only": "This needs a paid Slack plan.",
    "channel_not_found": "No such conversation for this account: check the name or ID, and that you're a member "
                         "(`slk channels --all`).",
    "not_in_channel": "You're not a member of that channel: `slk channel join #name` first.",
    "refused_by_SLK_READONLY": "SLK_READONLY=1 is set, so slk refuses anything that changes Slack. Unset it to write.",
    "unknown_method": "Slack doesn't know this method name (it may have been renamed); check catalog/methods.json.",
}
HINTS.update({k: HINTS["invalid_auth"] for k in ("not_authed", "token_revoked", "token_expired", "http_401")})


def hint_for(error: str) -> str | None:
    if error in HINTS:
        return HINTS[error]
    if error.startswith("http_5"):
        return "Slack's servers answered with an error; this is usually temporary. Try again shortly."
    return None


def main(argv=None):
    p = argparse.ArgumentParser(prog="slk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=EPILOG)
    p.add_argument("-w", "--workspace", help="team id, subdomain or name (default ~/.config/slk/default)")
    p.add_argument("--json", action="store_true", help="raw JSON output")
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND")
    for m in sorted(pkgutil.iter_modules(commands.__path__), key=lambda m: m.name):
        importlib.import_module(f"{commands.__name__}.{m.name}").register(sub)
    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        p.print_help()
        return 0
    try:
        client = None if getattr(args, "no_client", False) else Client(args.workspace)
        result = args.func(client, args)
        if result is not None:
            out(result, args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except SlackError as e:
        err = e.payload.get("error", "")
        hint = hint_for(err)
        print(json.dumps({"ok": False, "method": e.method, **e.payload, **({"hint": hint} if hint else {})}),
              file=sys.stderr)
        return 3 if err in AUTH_ERRORS else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
