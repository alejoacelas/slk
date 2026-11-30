"""Channels, DMs and people: list/filter channels, manage one channel, open DMs, list/look up users."""
from datetime import datetime
from zoneinfo import ZoneInfo
from ..resolve import Resolver
from .read import parser, edge, local

ACTIONS = ["info", "create", "rename", "archive", "unarchive", "delete", "topic", "purpose", "members", "invite",
           "kick", "join", "leave"]


def register(sub):
    p = parser(sub, "channels", "list channels (public, private, shared) and optionally DMs, with filters",
               "slk channels                # the ones you're in\n  slk channels --all --match ai   # every visible channel whose name has 'ai'\n"
               "  slk channels --shared --private\n  slk channels --dms")
    p.add_argument("--all", action="store_true", help="every channel you can see, not just the ones you're in")
    p.add_argument("--dms", action="store_true", help="include DMs and group DMs")
    p.add_argument("--only-dms", action="store_true", help="only DMs and group DMs")
    p.add_argument("--private", action="store_true", help="only private channels")
    p.add_argument("--shared", action="store_true", help="only Slack Connect (externally shared) channels")
    p.add_argument("--archived", action="store_true", help="include archived channels")
    p.add_argument("--match", help="name contains this text")
    p.set_defaults(func=_channels)

    p = parser(sub, "channel", "one channel: " + ", ".join(ACTIONS),
               "slk channel info '#general'\n  slk channel create zz-test --private\n  slk channel rename '#zz-test' zz-test2\n"
               "  slk channel topic '#zz-test' 'New topic'\n  slk channel members '#zz-test'\n"
               "  slk channel invite '#zz-test' @alice bob@example.com\n  slk channel kick '#zz-test' @alice\n"
               "  slk channel archive '#zz-test'   |  unarchive  |  delete (admins)  |  join  |  leave")
    p.add_argument("action", choices=ACTIONS)
    p.add_argument("channel", help="#name, id, or the new name for create")
    p.add_argument("rest", nargs="*", help="rename: NEW_NAME; topic/purpose: TEXT; invite/kick: USERS")
    p.add_argument("--private", action="store_true", help="create: make it private")
    p.set_defaults(func=_channel)

    p = parser(sub, "dm", "open (or find) a DM or group DM and print its id",
               "slk dm open @alice\n  slk dm open alice@example.com bob   # group DM")
    p.add_argument("action", choices=["open"])
    p.add_argument("users", nargs="+")
    p.set_defaults(func=_dm)

    p = parser(sub, "users", "people: list, info, whois (org, presence, timezone, local time, status)",
               "slk users list --match alex\n  slk users list --external\n  slk users info @alice\n"
               "  slk users whois alejo@impact-ops.org")
    p.add_argument("action", nargs="?", default="list", choices=["list", "info", "whois"])
    p.add_argument("user", nargs="?", help="@name, name, email or U… id")
    p.add_argument("--match", help="list: name/email contains this text")
    p.add_argument("--bots", action="store_true", help="list: include bots")
    p.add_argument("--deleted", action="store_true", help="list: include deactivated accounts")
    p.add_argument("--external", action="store_true", help="list: only people from other organisations")
    p.set_defaults(func=_users)

    p = parser(sub, "lookup", "find a person by email (also Slack Connect people; users.lookupByEmail refuses "
                              "browser tokens, so this uses the web client's member search)",
               "slk lookup email alice@example.com")
    p.add_argument("kind", choices=["email"])
    p.add_argument("email")
    p.set_defaults(func=_lookup)


# ---------- channels ----------

def _channels(c, args):
    types = "im,mpim" if args.only_dms else "public_channel,private_channel" + (",im,mpim" if args.dms else "")
    method = "conversations.list" if args.all else "users.conversations"
    chans = list(c.paginate(method, "channels", types=types, exclude_archived=not args.archived, limit=200))
    R = Resolver(c)
    out = []
    for ch in chans:
        name = ch.get("name") or ("@" + R.user_name(ch["user"]) if ch.get("user") else ch["id"])
        if args.private and not (ch.get("is_private") or ch.get("is_group")):
            continue
        if args.shared and not ch.get("is_ext_shared"):
            continue
        if args.match and args.match.lower() not in name.lower():
            continue
        out.append({**ch, "_name": name})
    out.sort(key=lambda x: (x.get("is_im", False) or x.get("is_mpim", False), x["_name"]))
    if getattr(args, "json", False):
        return [{k: v for k, v in x.items() if k != "_name"} for x in out]
    lines = []
    for ch in out:
        kind = "DM" if ch.get("is_im") else "group DM" if ch.get("is_mpim") else None
        flags = [f for f, on in ((kind, kind), ("private", ch.get("is_private") and not kind), ("shared", ch.get("is_ext_shared")),
                                 ("archived", ch.get("is_archived")),
                                 ("member", args.all and ch.get("is_member"))) if on]
        n = ch.get("num_members")
        topic = ((ch.get("topic") or {}).get("value") or (ch.get("purpose") or {}).get("value") or "").replace("\n", " ")[:80]
        nm = ch["_name"] if ch["_name"].startswith("@") or kind else "#" + ch["_name"]
        lines.append(f"{ch['id']}  {nm}" + (f"  [{', '.join(flags)}]" if flags else "") + (f"  {n} members" if n else "")
                     + (f"  {topic}" if topic else ""))
    return "\n".join(lines) or "(no channels)"


def _users_ids(R, refs):
    return [R.user_id(u) if "@" not in u.lstrip("@") else lookup_email(R.c, u.lstrip("@"))["id"] for u in refs]


def _channel(c, args):
    R = Resolver(c)
    a = args.action
    js = getattr(args, "json", False)
    if a == "create":
        out = c.call("conversations.create", name=args.channel.lstrip("#"), is_private=args.private)
        R.data["channels"] = {}
        R._save()
        ch = out["channel"]
        return out if js else f"created {ch['id']}  #{ch['name']}{' (private)' if ch.get('is_private') else ''}"
    ch = _channel_id_any(c, R, args.channel) if a in ("unarchive", "delete", "info") else R.channel_id(args.channel)
    text = " ".join(args.rest)
    if a == "info":
        info = c.call("conversations.info", channel=ch, include_num_members=True)["channel"]
        if js:
            return info
        teams = [R.team_name(t) for t in (info.get("shared_team_ids") or []) if t != c.team_id]
        return "\n".join(x for x in [
            f"{info['id']}  #{info.get('name')}",
            "type:     " + ", ".join(f for f, on in (("private", info.get("is_private")), ("shared", info.get("is_ext_shared")),
                                                    ("archived", info.get("is_archived")), ("general", info.get("is_general"))) if on) or "public",
            f"members:  {info.get('num_members')}",
            f"orgs:     {', '.join(t for t in teams if t)}" if teams else None,
            f"topic:    {(info.get('topic') or {}).get('value')}" if (info.get('topic') or {}).get('value') else None,
            f"purpose:  {(info.get('purpose') or {}).get('value')}" if (info.get('purpose') or {}).get('value') else None,
            f"created:  {local(info.get('created'))} by {R.user_name(info['creator']) if info.get('creator') else '?'}",
            f"you:      {'member' if info.get('is_member') else 'not a member'}"
            + (f", read up to {local(info['last_read'])}" if float(info.get("last_read") or 0) else "")] if x)
    if a == "members":
        ids = list(c.paginate("conversations.members", "members", channel=ch, limit=None))
        if js:
            return ids
        return "\n".join(f"{u}  {R.user_name(u)}" + (f" ({R.team_name(R.user(u).get('team'))})" if R.team_name(R.user(u).get("team")) else "")
                         for u in ids)
    calls = {
        "rename": lambda: c.call("conversations.rename", channel=ch, name=text.lstrip("#")),
        "archive": lambda: c.call("conversations.archive", channel=ch),
        "unarchive": lambda: c.call("conversations.unarchive", channel=ch),
        "delete": lambda: c.call("conversations.delete", channel=ch),
        "topic": lambda: c.call("conversations.setTopic", channel=ch, topic=text),
        "purpose": lambda: c.call("conversations.setPurpose", channel=ch, purpose=text),
        "join": lambda: c.call("conversations.join", channel=ch),
        "leave": lambda: c.call("conversations.leave", channel=ch),
        "invite": lambda: c.call("conversations.invite", channel=ch, users=",".join(_users_ids(R, args.rest))),
    }
    if a == "kick":
        out = {}
        for u in _users_ids(R, args.rest):
            out = c.call("conversations.kick", channel=ch, user=u)
    else:
        if a in ("rename", "topic", "purpose", "invite") and not args.rest:
            raise SystemExit(f"slk channel {a} CHANNEL needs a value")
        out = calls[a]()
    if a in ("rename", "archive", "unarchive", "delete", "join", "leave"):
        R.data["channels"] = {}
        R._save()
    return out if js else f"{a}: {args.channel}" + (f" -> {text}" if text else "")


def _channel_id_any(c, R, ref):
    """Like Resolver.channel_id, but also finds archived channels by name (the resolver cache skips them)."""
    try:
        return R.channel_id(ref)
    except SystemExit:
        name = ref.lstrip("#")
        for ch in c.paginate("conversations.list", "channels", types="public_channel,private_channel",
                             exclude_archived=False, limit=None):
            if ch.get("name") == name:
                return ch["id"]
        raise


def _dm(c, args):
    R = Resolver(c)
    ids = _users_ids(R, args.users)
    out = c.call("conversations.open", users=",".join(ids), return_im=True)
    if getattr(args, "json", False):
        return out
    return f"{out['channel']['id']}  " + ", ".join(R.user_name(u) for u in ids)


# ---------- users ----------

def lookup_email(c, email):
    """users.lookupByEmail refuses xoxc tokens; the web client's edge member search finds the address, including
    Slack Connect people."""
    out = edge(c, "users/search", query=email, count=10, fuzz=1, include_profile_only_users=True, search_email=True,
               default_workspace=c.team_id)
    for u in out.get("results", []):
        if (u.get("profile", {}).get("email") or "").lower() == email.lower():
            return u
    raise SystemExit(f"No one with the email {email} is visible to you")


def _lookup(c, args):
    u = lookup_email(c, args.email)
    if getattr(args, "json", False):
        return u
    return _whois(c, Resolver(c), u["id"], u)


def _users(c, args):
    R = Resolver(c)
    if args.action in ("info", "whois"):
        if not args.user:
            raise SystemExit(f"slk users {args.action} USER")
        ref = args.user.lstrip("@")
        uid = lookup_email(c, ref)["id"] if "@" in ref else R.user_id(ref)
        if getattr(args, "json", False):
            u = c.call("users.info", user=uid)["user"]
            if args.action == "whois":
                try:
                    u["presence"] = c.call("users.getPresence", user=uid)
                except Exception as e:
                    u["presence"] = {"error": str(e)}
            return u
        return _whois(c, R, uid, presence=args.action == "whois")
    if args.external:  # users.list leaves out Slack Connect people; the web client lists them through the edge API
        users, marker = [], None
        while True:
            res = edge(c, "users/list", count=100, filter="external", include_profile_only_users=True, marker=marker)
            users += res.get("results", [])
            marker = res.get("next_marker")
            if not marker:
                break
    else:
        users = list(c.paginate("users.list", "members", limit=None))
    out = []
    for u in users:
        p = u.get("profile", {})
        if (u.get("is_bot") or u["id"] == "USLACKBOT") and not args.bots:
            continue
        if u.get("deleted") and not args.deleted:
            continue
        if args.external and u.get("team_id") == c.team_id:
            continue
        hay = " ".join(str(x) for x in (u.get("name"), p.get("real_name"), p.get("display_name"), p.get("email"))).lower()
        if args.match and args.match.lower() not in hay:
            continue
        out.append(u)
    if getattr(args, "json", False):
        return out
    lines = []
    for u in sorted(out, key=lambda u: (u.get("profile", {}).get("real_name") or u.get("name") or "").lower()):
        p = u.get("profile", {})
        org = R.team_name(u.get("team_id"))
        bits = [p.get("title"), p.get("email"), org and f"org: {org}", u.get("tz"),
                "deactivated" if u.get("deleted") else None, "bot" if u.get("is_bot") else None]
        lines.append(f"{u['id']}  {p.get('real_name') or u.get('name')} (@{u.get('name')})  " + "  ".join(b for b in bits if b))
    return "\n".join(lines) or "(nobody)"


def _whois(c, R, uid, u=None, presence=True):
    try:
        u = c.call("users.info", user=uid)["user"]
    except Exception:
        if u is None:
            raise
    p = u.get("profile", {})
    org = R.team_name(u.get("team_id"))
    tz = u.get("tz")
    now = ""
    if tz:
        try:
            now = datetime.now(ZoneInfo(tz)).strftime("%a %H:%M")
        except Exception:
            now = ""
    pres = None
    if presence:
        try:
            pr = c.call("users.getPresence", user=uid)
            pres = pr.get("presence") + (" (on a call)" if p.get("huddle_state") == "in_a_huddle" else "")
        except Exception:
            pres = "not visible (Slack only reports presence for people in your workspace)"
    role = [r for r, on in (("primary owner", u.get("is_primary_owner")), ("owner", u.get("is_owner") and not u.get("is_primary_owner")),
                            ("admin", u.get("is_admin") and not u.get("is_owner")), ("guest", u.get("is_restricted")),
                            ("bot", u.get("is_bot")), ("deactivated", u.get("deleted"))) if on]
    status = " ".join(x for x in (p.get("status_emoji"), p.get("status_text")) if x)
    if status and p.get("status_expiration"):
        status += f" (until {local(p['status_expiration'])})"
    return "\n".join(x for x in [
        f"{uid}  {p.get('real_name') or u.get('real_name')}  (@{u.get('name')}{', display ' + p['display_name'] if p.get('display_name') else ''})",
        f"org:       {org or (R.c.team['name'] + ' (this workspace)')}",
        f"title:     {p.get('title')}" if p.get("title") else None,
        f"email:     {p.get('email')}" if p.get("email") else None,
        f"phone:     {p.get('phone')}" if p.get("phone") else None,
        f"timezone:  {u.get('tz_label') or tz}  ({tz}){', now ' + now if now else ''}" if tz else None,
        f"presence:  {pres}" if pres else None,
        f"status:    {status}" if status else None,
        f"role:      {', '.join(role)}" if role else None] if x)
