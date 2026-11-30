"""Search messages, files, people and channels (people/channels through the web client's edge API)."""
from ..resolve import Resolver
from .read import parser, edge, local, text, author

KINDS = ("messages", "files", "people", "channels")


def register(sub):
    p = parser(sub, "search", "search messages (default), files, people or channels",
               "slk search 'budget in:#general from:@alice after:2026-11-01 has:link'\n"
               "  slk search 'is:thread deadline' --limit 300 --sort timestamp\n"
               "  slk search files 'report' --limit 20\n  slk search people alejo@impact-ops.org\n"
               "  slk search channels zz-\n"
               "modifiers in the query are Slack's own: in: from: to: has:link has:pin has::emoji: is:thread is:saved\n"
               "before: after: on: during: with: -word \"exact phrase\"")
    p.add_argument("query", nargs="+", help="[messages|files|people|channels] QUERY… (start with 'messages' to search a word like 'files')")
    p.add_argument("-n", "--limit", type=int, default=20, help="results (default 20; messages/files page past 100)")
    p.add_argument("--sort", choices=["score", "timestamp"], default="timestamp", help="messages/files order (default timestamp)")
    p.add_argument("--asc", action="store_true", help="oldest first")
    p.add_argument("--in", dest="in_", metavar="CHANNEL", help="adds in:CHANNEL")
    p.add_argument("--from", dest="from_", metavar="USER", help="adds from:USER")
    p.add_argument("--after", help="adds after:YYYY-MM-DD")
    p.add_argument("--before", help="adds before:YYYY-MM-DD")
    p.set_defaults(func=_search)


def _search(c, args):
    words = list(args.query)
    kind = words.pop(0) if words[0] in KINDS and len(words) > 1 else "messages"
    q = " ".join(words)
    for flag, mod in ((args.in_, "in:"), (args.from_, "from:"), (args.after, "after:"), (args.before, "before:")):
        if flag:
            q += f" {mod}{flag}"
    return {"messages": _messages, "files": _files, "people": _people, "channels": _channels}[kind](c, args, q)


def _paged(c, method, key, q, args):
    items, page = [], 1
    while len(items) < args.limit:
        out = c.call(method, query=q, count=min(100, args.limit - len(items)) if args.limit < 100 else 100, page=page,
                     sort=args.sort, sort_dir="asc" if args.asc else "desc", highlight=False)
        res = out.get(key, {})
        items += res.get("matches", [])
        pg = res.get("paging") or {}
        if page >= (pg.get("pages") or 1) or not res.get("matches"):
            break
        page += 1
    return items[:args.limit], (out.get(key, {}).get("total") or 0)


def _messages(c, args, q):
    items, total = _paged(c, "search.messages", "messages", q, args)
    if getattr(args, "json", False):
        return items
    R = Resolver(c)
    lines = [f"{len(items)} of {total} messages for: {q}"]
    for m in items:
        ch = m.get("channel") or {}
        name = ch.get("name") or ch.get("id")
        if ch.get("is_im"):
            name = "@" + R.user_name(ch.get("user")) if ch.get("user") else "DM"
        elif ch.get("is_mpim"):
            name = "group DM"
        else:
            name = "#" + name
        body = text(R, m.get("text") or "").replace("\n", " ")
        lines.append(f"{local(m['ts'])}  {name}  {author(R, m)}: {body[:300]}\n    {m.get('permalink')}")
    return "\n".join(lines)


def _files(c, args, q):
    items, total = _paged(c, "search.files", "files", q, args)
    if getattr(args, "json", False):
        return items
    R = Resolver(c)
    lines = [f"{len(items)} of {total} files for: {q}"]
    for f in items:
        size = f"{(f.get('size') or 0) / 1024:.0f} KB"
        who = R.user_name(f["user"]) if f.get("user") else "?"
        lines.append(f"{local(f.get('created') or f.get('timestamp'))}  {f.get('name') or f.get('title')}  "
                     f"[{f.get('filetype')}, {size}]  by {who}  {f['id']}\n    {f.get('permalink')}")
    return "\n".join(lines)


def _people(c, args, q):
    out = edge(c, "users/search", query=q, count=min(args.limit, 100), fuzz=1, include_profile_only_users=True,
               search_email=True, enable_workspace_ranking=True, default_workspace=c.team_id)
    res = out.get("results", [])[:args.limit]
    if getattr(args, "json", False):
        return res
    R = Resolver(c)
    lines = []
    for u in res:
        p = u.get("profile", {})
        org = R.team_name(u.get("team_id"))
        bits = [p.get("title"), p.get("email"), org and f"org: {org}", u.get("tz_label"),
                "deactivated" if u.get("deleted") else None, "bot" if u.get("is_bot") else None]
        lines.append(f"{u['id']}  {p.get('real_name') or u.get('real_name') or u.get('name')} (@{u.get('name')})  "
                     + "  ".join(b for b in bits if b))
    return "\n".join(lines) or "(nobody)"


def _channels(c, args, q):
    out = edge(c, "channels/search", query=q, count=min(args.limit, 100), fuzz=1, check_membership=True,
               include_record_channels=True, default_workspace=c.team_id)
    res = out.get("results", [])[:args.limit]
    member = set(out.get("member_channels") or [])
    if getattr(args, "json", False):
        return {"results": res, "member_channels": sorted(member)}
    lines = []
    for ch in res:
        flags = [w for w, on in (("private", ch.get("is_private")), ("shared", ch.get("is_ext_shared")),
                                 ("archived", ch.get("is_archived")), ("member", ch["id"] in member)) if on]
        purpose = (ch.get("purpose") or {}).get("value", "").replace("\n", " ")[:100]
        lines.append(f"{ch['id']}  #{ch.get('name')}  [{', '.join(flags)}]  {purpose}")
    return "\n".join(lines) or "(no channels)"
