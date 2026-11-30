"""User groups (@handles): list, show, create, update, members, add/remove members, disable, enable."""
import argparse
from ..resolve import Resolver


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("usergroup", help="user groups: list, show, create, update, members, add, remove, set-members, "
                                         "disable, enable")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "list", "user groups in the workspace", "slk usergroup list\n  slk usergroup list --disabled")
    p.add_argument("--disabled", action="store_true", help="include disabled groups")
    p.set_defaults(func=_list)

    p = _p(s, "show", "one group: description, default channels, members", "slk usergroup show @design")
    p.add_argument("group", help="@handle, name or S… id")
    p.set_defaults(func=_show)

    p = _p(s, "create", "create a group", "slk usergroup create 'Design team' design --members @alice,@bob "
                                         "--channels '#design' --description 'Product designers'")
    p.add_argument("name")
    p.add_argument("handle")
    p.add_argument("--description")
    p.add_argument("--channels", help="default channels, comma-separated")
    p.add_argument("--members", help="members, comma-separated (@name, email or U…)")
    p.set_defaults(func=_create)

    p = _p(s, "update", "rename a group or change its handle, description or default channels",
           "slk usergroup update @design --description 'Designers and researchers' --handle design-research")
    p.add_argument("group")
    p.add_argument("--name")
    p.add_argument("--handle")
    p.add_argument("--description")
    p.add_argument("--channels", help="default channels, comma-separated (replaces the list)")
    p.set_defaults(func=_update)

    p = _p(s, "members", "a group's members", "slk usergroup members @design")
    p.add_argument("group")
    p.set_defaults(func=_members)

    for name, help in (("add", "add people to a group"), ("remove", "remove people from a group"),
                       ("set-members", "replace a group's members")):
        p = _p(s, name, help, f"slk usergroup {name} @design @alice,@bob")
        p.add_argument("group")
        p.add_argument("users", help="comma-separated @name, email or U… ids")
        p.set_defaults(func=lambda c, a, mode=name: _change_members(c, a, mode))

    for name, method in (("disable", "usergroups.disable"), ("enable", "usergroups.enable")):
        p = _p(s, name, f"{name} a group", f"slk usergroup {name} @design")
        p.add_argument("group")
        p.set_defaults(func=lambda c, a, m=method, n=name: _toggle(c, a, m, n))


def _js(a):
    return getattr(a, "json", False)


def _all(c, disabled=True):
    return c.call("usergroups.list", include_disabled=disabled, include_count=True, include_users=True).get("usergroups", [])


def group(c, ref: str) -> dict:
    r = ref.lstrip("@").lower()
    for g in _all(c):
        if ref == g["id"] or r in (g.get("handle", "").lower(), g.get("name", "").lower()):
            return g
    raise SystemExit(f"No user group {ref!r}")


def _users(c, csv):
    R = Resolver(c)
    return [R.user_id(u.strip()) for u in csv.split(",") if u.strip()]


def _chans(c, csv):
    R = Resolver(c)
    return ",".join(R.channel_id(x.strip()) for x in csv.split(",") if x.strip())


def _line(g):
    off = " (disabled)" if g.get("date_delete") else ""
    return f"{g['id']}  @{g.get('handle')}  {g.get('name')}  {g.get('user_count', len(g.get('users') or []))} member(s){off}" \
           + (f"  — {g['description']}" if g.get("description") else "")


def _list(c, args):
    gs = _all(c, args.disabled)
    if _js(args):
        return gs
    return "\n".join(_line(g) for g in gs) or "No user groups."


def _show(c, args):
    g = group(c, args.group)
    if _js(args):
        return g
    R = Resolver(c)
    chans = (g.get("prefs") or {}).get("channels") or []
    names = [R.load_channels().get(ch, {}).get("name") or ch for ch in chans]
    return "\n".join([_line(g), "  default channels: " + (", ".join("#" + n for n in names) or "-"),
                      "  members: " + (", ".join(R.user_name(u) for u in g.get("users") or []) or "-")])


def _create(c, args):
    out = c.call("usergroups.create", name=args.name, handle=args.handle, description=args.description,
                 channels=_chans(c, args.channels) if args.channels else None)
    gid = out["usergroup"]["id"]
    if args.members:
        out = c.call("usergroups.users.update", usergroup=gid, users=",".join(_users(c, args.members)))
    return out if _js(args) else "created " + _line(out["usergroup"])


def _update(c, args):
    g = group(c, args.group)
    out = c.call("usergroups.update", usergroup=g["id"], name=args.name, handle=args.handle,
                 description=args.description, channels=_chans(c, args.channels) if args.channels else None)
    return out if _js(args) else "updated " + _line(out["usergroup"])


def _members(c, args):
    g = group(c, args.group)
    users = c.call("usergroups.users.list", usergroup=g["id"]).get("users", [])
    if _js(args):
        return users
    R = Resolver(c)
    return "\n".join(f"{u}  {R.user_name(u)}" for u in users) or "No members."


def _change_members(c, args, mode):
    g = group(c, args.group)
    current = c.call("usergroups.users.list", usergroup=g["id"]).get("users", [])
    given = _users(c, args.users)
    if mode == "add":
        new = current + [u for u in given if u not in current]
    elif mode == "remove":
        new = [u for u in current if u not in given]
    else:
        new = given
    if not new:
        raise SystemExit("A user group needs at least one member; disable it instead")
    out = c.call("usergroups.users.update", usergroup=g["id"], users=",".join(new))
    return out if _js(args) else f"@{g['handle']} now has {len(new)} member(s)"


def _toggle(c, args, method, name):
    g = group(c, args.group)
    out = c.call(method, usergroup=g["id"])
    return out if _js(args) else f"{name}d @{g['handle']}"
