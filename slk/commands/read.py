"""Reading: history, thread, message, permalink. Also the shared helpers the other everyday modules use
(time parsing, message rendering, permalink parsing, the edge API)."""
import argparse, html, json, re, time, urllib.request
from ..auth import cookie_header as _cookie_header
from datetime import datetime, timedelta
from ..resolve import Resolver

EDGE = "https://edgeapi.slack.com/cache/{team}/{path}"


# ---------- shared helpers ----------

def add_json(p):
    """Let `--json` also follow the subcommand (`slk history #x --json`) without clobbering the global flag."""
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def parser(sub, name, help, example, **kw):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter, **kw)
    return add_json(p)


def edge(client, path, **body):
    """POST the web client's edge API (edgeapi.slack.com/cache/<team>/<path>): JSON body with the token."""
    body = {"token": client.team["token"], **body}
    req = urllib.request.Request(EDGE.format(team=client.team_id, path=path), data=json.dumps(body).encode(), headers={
        "Cookie": _cookie_header(client.session), "Content-Type": "text/plain;charset=UTF-8",
        "User-Agent": client.session.get("user_agent", "Mozilla/5.0"), "Origin": "https://app.slack.com"})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.loads(r.read())
    if out.get("ok") is False:
        from ..client import SlackError
        raise SlackError("edge:" + path, out)
    return out


def parse_when(s: str | None, end: bool = False) -> str | None:
    """'2026-11-30', '2026-11-30 14:00', an ISO time ('2026-11-30T14:00:05+01:00'), 'today', 'yesterday', '3d', '12h',
    '30m', or a Slack ts/epoch -> epoch string.
    With end=True a bare date means the end of that day."""
    if not s:
        return None
    s = s.strip().lower()
    now = datetime.now().astimezone()
    if re.fullmatch(r"\d{9,10}(\.\d+)?", s):
        return s
    m = re.fullmatch(r"(\d+)\s*([mhdw])", s)
    if m:
        n, u = int(m.group(1)), m.group(2)
        return _ts((now - timedelta(**{{"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[u]: n})).timestamp())
    day = None
    if s in ("today", "yesterday"):
        day = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=s == "yesterday")
    else:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                day = datetime.strptime(s, fmt).astimezone()
                if fmt != "%Y-%m-%d":
                    return _ts(day.timestamp())
                break
            except ValueError:
                continue
    if day is None:
        try:  # full ISO 8601, with seconds and/or a UTC offset or Z
            return _ts(datetime.fromisoformat(s.upper()).astimezone().timestamp())
        except ValueError:
            pass
        raise SystemExit(f"Can't read the date {s!r}: use YYYY-MM-DD, 'YYYY-MM-DD HH:MM', an ISO time, today, "
                         "yesterday, 3d, 12h, or a Slack ts/epoch")
    return _ts((day + timedelta(days=1)).timestamp() - 0.000001 if end else day.timestamp())


def _ts(epoch: float) -> str:
    """Slack ts format: Slack ignores `oldest`/`latest` with more than 6 decimals (str(float) can give 7)."""
    return f"{epoch:.6f}"


def local(ts, fmt="%Y-%m-%d %H:%M") -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime(fmt)
    except (TypeError, ValueError):
        return str(ts)


def parse_permalink(url: str):
    """https://x.slack.com/archives/C123/p1700000000123456?thread_ts=1700000000.000100 -> (C123, ts, thread_ts)."""
    m = re.search(r"/archives/([A-Z0-9]+)/p(\d{10})(\d{6})", url)
    if not m:
        return None
    t = re.search(r"thread_ts=(\d+\.\d+)", url)
    return m.group(1), f"{m.group(2)}.{m.group(3)}", t.group(1) if t else None


def msg_ref(R, ref: str, ts: str | None = None):
    """Permalink, or channel ref + ts -> (channel_id, ts, thread_ts or None)."""
    p = parse_permalink(ref)
    if p:
        return p
    if not ts:
        raise SystemExit("Give a permalink, or a channel and a message ts")
    return R.channel_id(ref), ts, None


def fetch_message(c, channel, ts, thread_ts=None) -> dict:
    """One message, including thread replies (the web client's messages.list)."""
    out = c.call("messages.list", message_ids=[{"channel": channel, "timestamps": [ts]}], org_wide_aware=True)
    msgs = (out.get("messages") or {}).get(channel) or []
    if not msgs:
        raise SystemExit(f"No message {ts} in {channel}")
    m = msgs[0]
    m.setdefault("channel", channel)
    return m


def author(R, m) -> str:
    """Display name of a message's author, with the organisation for Slack Connect users."""
    uid = m.get("user")
    prof = m.get("user_profile")
    if prof:
        name = prof.get("real_name") or prof.get("display_name") or prof.get("name")
        team = prof.get("team") or m.get("user_team")
    elif uid:
        u = R.user(uid)
        name, team = u["real_name"] or u["name"], u.get("team")
    else:
        name = m.get("username") or (m.get("bot_profile") or {}).get("name") or m.get("bot_id") or "?"
        team = None
    org = R.team_name(team) if team else None
    return f"{name} ({org})" if org else name


def who(R, uid) -> str:
    """Name of a user id, with the organisation for Slack Connect users."""
    if not uid:
        return "?"
    u = R.user(uid)
    org = R.team_name(u.get("team"))
    name = u["real_name"] or u["name"]
    return f"{name} ({org})" if org else name


_TOKEN = re.compile(r"<([^>|]+)(?:\|([^>]*))?>")


def text(R, s: str) -> str:
    """Slack mrkdwn markup -> readable text: <@U1> -> @Name, <#C1|x> -> #x, <url|label> -> label (url)."""
    def sub(m):
        target, label = m.group(1), m.group(2)
        if target.startswith("@S") and not label:   # search results write a user group as <@S…>
            return "@" + (R.group_handle(target[1:]) or target[1:])
        if target.startswith("@"):
            return "@" + (label or _safe_name(R, target[1:]))
        if target.startswith("#"):
            if label:
                return "#" + label
            ch = R.data["channels"].get(target[1:])
            return "#" + (ch["name"] if ch else target[1:])
        if target.startswith("!subteam"):
            handle = None if label else R.group_handle(target.partition("^")[2])
            return label or ("@" + handle if handle else "@group")
        if target.startswith("!"):
            return "@" + (label or target[1:].split("^")[0])
        return f"{label} ({target})" if label and label != target else target
    return html.unescape(_TOKEN.sub(sub, s or ""))


def _safe_name(R, uid):
    try:
        return R.user_name(uid)
    except Exception:
        return uid


def render(R, msgs, channel_names: bool = False, show_day: bool = True, indent: str = "", children=None,
           brief: bool = False) -> str:
    """Oldest-first readable lines: a day header, then `HH:MM  Author: text` and a details line.
    children: {parent ts: [replies]} printed indented under each parent."""
    lines, day = [], None
    in_thread = bool(indent)
    for m in msgs:
        d = local(m.get("ts"), "%a %d %b %Y")
        if show_day and d != day:
            lines.append(f"{indent}── {d}")
            day = d
        where = ""
        if channel_names and m.get("channel"):
            where = chan_label(R, m["channel"]) + "  "
        body = text(R, message_text(m))
        if m.get("subtype") in ("channel_join", "channel_leave", "group_join"):
            body = f"[{body}]"
        if brief:
            body = " ".join(body.split())[:200] + ("…" if len(" ".join(body.split())) > 200 else "")
        first, *rest = (body or "").split("\n") or [""]
        head = f"{indent}{local(m.get('ts'), '%H:%M')}  {where}{author(R, m)}: {first}"
        lines.append(f"{head}   [{m.get('ts')}]")
        for r in rest:
            lines.append(f"{indent}       {r}")
        extra = []
        if m.get("reply_count"):
            extra.append(f"{m['reply_count']} repl{'y' if m['reply_count'] == 1 else 'ies'}"
                         + (f" (last {local(m['latest_reply'], '%d %b %H:%M')})" if m.get("latest_reply") else ""))
        if not in_thread and m.get("thread_ts") and m.get("thread_ts") != m.get("ts") and not m.get("reply_count"):
            extra.append(f"in thread {m['thread_ts']}")
        for r in m.get("reactions", []):
            extra.append(reaction_text(R, r))
        for f in m.get("files", []):
            extra.append(f"file: {f.get('name') or f.get('title') or f.get('id')} ({f.get('id')})")
        for a in m.get("attachments", []):
            if a.get("is_share") or a.get("is_msg_unfurl"):
                extra.append("forwarded: " + text(R, a.get("text") or a.get("fallback") or "")[:120].replace("\n", " "))
        if m.get("edited"):
            extra.append("edited")
        if m.get("is_starred") or m.get("pinned_to"):
            extra.append("pinned" if m.get("pinned_to") else "starred")
        if extra:
            lines.append(f"{indent}       " + " · ".join(extra))
        if children and children.get(m.get("ts")):
            lines.append(render(R, children[m["ts"]], show_day=False, indent=indent + "    │ "))
    return "\n".join(lines) if lines else f"{indent}(no messages)"


def reaction_text(R, r) -> str:
    """':+1: Alice, Bob' (and '+N' when Slack lists fewer users than the count)."""
    users = r.get("users") or []
    count = r.get("count", len(users))
    names = ", ".join(_safe_name(R, u) for u in users)
    more = count - len(users)
    return f":{r['name']}: " + (names + (f" +{more}" if more > 0 else "") if names else str(count))


_LAYOUT = ("section", "header", "context", "image", "actions", "input", "markdown", "table")


def message_text(m) -> str:
    """The message's text. Messages built from layout blocks (section, header, context…, usually from apps) carry
    only a fallback in `text`, so their blocks are rendered instead; rich_text blocks mirror `text`."""
    blocks = m.get("blocks") or []
    if any(b.get("type") in _LAYOUT for b in blocks):
        bt = _blocks_text(m)
        if bt:
            return bt
    return m.get("text") or _blocks_text(m) or ""


def _blocks_text(m):
    out = []

    def walk(el):
        if isinstance(el, dict):
            t = el.get("type")
            if t in ("header", "section", "context", "markdown") and out and not out[-1].endswith("\n"):
                out.append("\n")
            if t == "text" and "text" in el:
                out.append(el["text"])
            elif t in ("mrkdwn", "plain_text") and isinstance(el.get("text"), str):
                out.append(el["text"] + "\n")
                return
            elif t == "markdown" and isinstance(el.get("text"), str):
                out.append(el["text"] + "\n")
                return
            elif t == "image" and el.get("alt_text"):
                out.append(f"[image: {el['alt_text']}]\n")
            elif t == "user":
                out.append(f"<@{el.get('user_id')}>")
            elif t == "link":
                out.append(el.get("text") or el.get("url", ""))
            if t == "actions":
                return
            for k, v in el.items():
                if isinstance(v, (list, dict)) and k != "accessory":
                    walk(v)
            if t in ("rich_text_section", "rich_text_preformatted", "rich_text_quote") and out:
                out.append("\n")
        elif isinstance(el, list):
            for e in el:
                walk(e)
    walk(m.get("blocks") or [])
    return "".join(out).strip()


def chan_label(R, cid: str) -> str:
    """The name as people write it: #channel, or @person for a direct message."""
    nm = chan_name(R, cid)
    return nm if nm.startswith("@") else "#" + nm


def chan_name(R, cid: str) -> str:
    ch = R.load_channels().get(cid)
    if ch:
        if ch.get("is_im") and ch.get("user"):
            return "@" + _safe_name(R, ch["user"])
        return ch["name"] or cid
    try:
        info = R.c.call("conversations.info", channel=cid)["channel"]
        name = info.get("name") or ("@" + _safe_name(R, info["user"]) if info.get("user") else cid)
    except Exception:
        name = cid
    R.data["channels"][cid] = {"name": name, "is_im": False, "is_private": True, "user": None}
    return name


def history_range(c, channel, limit, oldest=None, latest=None):
    """Newest-first pages of conversations.history until limit (0 = everything in range); returns oldest-first."""
    msgs, cursor = [], None
    if oldest and not latest:
        latest = _ts(time.time() + 60)  # with only `oldest`, Slack returns the oldest window instead of the newest
    while True:
        page = 200 if not limit else min(200, limit - len(msgs))
        out = c.call("conversations.history", channel=channel, limit=page, cursor=cursor, oldest=oldest,
                     latest=latest, inclusive=True if (oldest or latest) else None)
        msgs += out.get("messages", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not out.get("has_more") or not cursor or (limit and len(msgs) >= limit):
            break
    msgs = msgs[:limit] if limit else msgs
    return list(reversed(msgs))


def replies(c, channel, ts):
    msgs, cursor = [], None
    while True:
        out = c.call("conversations.replies", channel=channel, ts=ts, limit=200, cursor=cursor)
        msgs += out.get("messages", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not out.get("has_more") or not cursor:
            return msgs


# ---------- commands ----------

def register(sub):
    p = parser(sub, "history", "messages in a channel or DM, oldest first",
               "slk history '#general' --since 2026-11-01 --limit 0\n  slk history @alice --limit 20\n"
               "  slk history https://x.slack.com/archives/C123/p1700000000123456")
    p.add_argument("channel", help="#name, name, @user (DM), C…/D…/G… id or a permalink")
    p.add_argument("-n", "--limit", type=int, default=30, help="messages to show, newest N (default 30; 0 = all in range)")
    p.add_argument("--since", help="oldest time: YYYY-MM-DD, 'YYYY-MM-DD HH:MM', ISO 8601 (2026-11-30T14:00:00Z), "
                   "today, yesterday, 3d, 12h, 30m, or a Slack ts / epoch (1700000000.123456)")
    p.add_argument("--until", help="newest time (same formats; a bare date includes that whole day)")
    p.add_argument("--threads", action="store_true",
                   help="also fetch every thread's replies: printed under the parent, or as each parent's "
                        "\"replies\" list with --json")
    p.set_defaults(func=_history)

    p = parser(sub, "thread", "a thread: the parent message and every reply",
               "slk thread https://x.slack.com/archives/C123/p1700000000123456\n  slk thread '#general' 1700000000.123456")
    p.add_argument("ref", help="permalink of any message in the thread, or a channel")
    p.add_argument("ts", nargs="?", help="thread ts when REF is a channel")
    p.set_defaults(func=_thread)

    p = parser(sub, "message", "one message (also a thread reply) by permalink or channel + ts",
               "slk message https://x.slack.com/archives/C123/p1700000000123456\n  slk message '#general' 1700000000.123456 --json")
    p.add_argument("ref")
    p.add_argument("ts", nargs="?")
    p.set_defaults(func=_message)

    p = parser(sub, "permalink", "the permalink of a message", "slk permalink '#general' 1700000000.123456")
    p.add_argument("channel")
    p.add_argument("ts")
    p.set_defaults(func=_permalink)


def _history(c, args):
    R = Resolver(c)
    ch = R.channel_id(args.channel)
    msgs = history_range(c, ch, args.limit, parse_when(args.since), parse_when(args.until, end=True))
    kids = {m["ts"]: replies(c, ch, m["ts"])[1:] for m in msgs if m.get("reply_count")} if args.threads else {}
    if getattr(args, "json", False):
        if args.threads:
            for m in msgs:
                if m["ts"] in kids:
                    m["replies"] = kids[m["ts"]]
        return msgs
    return render(R, msgs, children=kids or None)


def _thread(c, args):
    R = Resolver(c)
    ch, ts, thread_ts = msg_ref(R, args.ref, args.ts)
    if args.ts is None and not thread_ts:
        m = fetch_message(c, ch, ts)
        thread_ts = m.get("thread_ts") or ts
    msgs = replies(c, ch, thread_ts or ts)
    if getattr(args, "json", False):
        return msgs
    return render(R, msgs[:1], children={msgs[0]["ts"]: msgs[1:]})


def _message(c, args):
    R = Resolver(c)
    ch, ts, thread_ts = msg_ref(R, args.ref, args.ts)
    m = fetch_message(c, ch, ts, thread_ts)
    if getattr(args, "json", False):
        return m
    link = c.call("chat.getPermalink", channel=ch, message_ts=ts).get("permalink")
    return f"{chan_label(R, ch)}  {link}\n" + render(R, [m])


def _permalink(c, args):
    R = Resolver(c)
    out = c.call("chat.getPermalink", channel=R.channel_id(args.channel), message_ts=args.ts)
    return out if getattr(args, "json", False) else out["permalink"]
