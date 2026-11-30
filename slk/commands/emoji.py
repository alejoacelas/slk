"""Custom emoji: list, add (upload an image), alias, remove."""
import argparse, mimetypes, os
from datetime import datetime


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("emoji", help="custom emoji: list, add (upload), alias, remove")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "list", "the workspace's custom emoji, with who added them",
           "slk emoji list\n  slk emoji list --grep party")
    p.add_argument("--grep", help="only names containing this")
    p.set_defaults(func=_list)

    p = _p(s, "add", "upload an image as a new emoji (square PNG/GIF/JPG, ideally 128px, under 128KB)",
           "slk emoji add partyparrot ~/parrot.gif")
    p.add_argument("name")
    p.add_argument("image")
    p.set_defaults(func=_add)

    p = _p(s, "alias", "make a new name for an existing emoji", "slk emoji alias thumbs thumbsup")
    p.add_argument("name", help="the new name")
    p.add_argument("target", help="the existing emoji")
    p.set_defaults(func=_alias)

    p = _p(s, "remove", "remove a custom emoji or alias", "slk emoji remove partyparrot")
    p.add_argument("name")
    p.set_defaults(func=_remove)


def _js(a):
    return getattr(a, "json", False)


def _n(name):
    return name.strip(":")


def _list(c, args):
    items, page = [], 1
    while True:
        out = c.call("emoji.adminList", page=page, count=500, query=args.grep or None)
        items += out.get("emoji", [])
        if page >= (out.get("paging") or {}).get("pages", 1):
            break
        page += 1
    if _js(args):
        return items
    if not items:
        return "No custom emoji."
    return "\n".join(f":{e['name']}:  " + (f"alias of :{e['alias_for']}:" if e.get("is_alias") else e.get("url", ""))
                     + f"  by {e.get('user_display_name') or e.get('user_id', '?')}"
                     + (f" {datetime.fromtimestamp(e['created']).strftime('%Y-%m-%d')}" if e.get("created") else "")
                     for e in items)


def _add(c, args):
    path = os.path.expanduser(args.image)
    ctype = mimetypes.guess_type(path)[0] or "image/png"
    out = c.call("emoji.add", name=_n(args.name), mode="data",
                 files={"image": (os.path.basename(path), open(path, "rb").read(), ctype)})
    return out if _js(args) else f"added :{_n(args.name)}:"


def _alias(c, args):
    out = c.call("emoji.add", name=_n(args.name), mode="alias", alias_for=_n(args.target))
    return out if _js(args) else f":{_n(args.name)}: is now an alias of :{_n(args.target)}:"


def _remove(c, args):
    out = c.call("emoji.remove", name=_n(args.name))
    return out if _js(args) else f"removed :{_n(args.name)}:"
