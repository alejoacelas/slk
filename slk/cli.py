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
help:        slk COMMAND --help shows each command's options and examples"""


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
        print(json.dumps({"ok": False, "method": e.method, **e.payload}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
