"""Writing: post, edit, delete, react, pin, bookmarks, schedule (the web client's scheduled drafts), mark read,
remind-me, forward."""
import json, re, sys, time
from ..resolve import Resolver
from .read import parser, parse_permalink, local, chan_label


# ---------- mrkdwn -> rich_text (what the composer sends; scheduled messages and drafts need blocks) ----------

_INLINE = re.compile(r"(?P<code>`[^`\n]+`)|(?P<link><[^>\s][^>]*>)|(?P<bold>(?<![\w*])\*[^*\n]+\*(?![\w*]))"
                     r"|(?P<italic>(?<![\w_])_[^_\n]+_(?![\w_]))|(?P<strike>(?<![\w~])~[^~\n]+~(?![\w~]))"
                     r"|(?P<emoji>:[a-z0-9_+\-']+:)")


def _inline(s: str, style=None) -> list:
    out, pos = [], 0

    def txt(t, st=None):
        if t:
            el = {"type": "text", "text": t}
            if st or style:
                el["style"] = {**(style or {}), **(st or {})}
            out.append(el)
    for m in _INLINE.finditer(s):
        txt(s[pos:m.start()])
        pos = m.end()
        g, v = m.lastgroup, m.group()
        if g == "code":
            txt(v[1:-1], {"code": True})
        elif g in ("bold", "italic", "strike"):
            for el in _inline(v[1:-1], {**(style or {}), g: True}):
                out.append(el)
        elif g == "emoji":
            out.append({"type": "emoji", "name": v.strip(":")})
        else:
            target, _, label = v[1:-1].partition("|")
            if target.startswith("@U") or target.startswith("@W"):
                out.append({"type": "user", "user_id": target[1:]})
            elif target.startswith("#C") or target.startswith("#G"):
                out.append({"type": "channel", "channel_id": target[1:]})
            elif target.startswith("!subteam^"):
                out.append({"type": "usergroup", "usergroup_id": target.split("^")[1]})
            elif target.startswith("!"):
                out.append({"type": "broadcast", "range": target[1:]})
            else:
                el = {"type": "link", "url": target}
                if label:
                    el["text"] = label
                out.append(el)
    txt(s[pos:])
    return out


def mrkdwn_blocks(s: str) -> list:
    """Slack mrkdwn text -> one rich_text block: *bold* _italic_ ~strike~ `code` ```pre``` > quote, - bullets,
    <@U…> <#C…> <!here> <url|label> :emoji:."""
    els = []
    parts = re.split(r"```\n?(.*?)\n?```", s, flags=re.S)
    for i, part in enumerate(parts):
        if i % 2:
            els.append({"type": "rich_text_preformatted", "elements": [{"type": "text", "text": part}]})
            continue
        buf, bullets = [], []

        def flush():
            if buf:
                text = "\n".join(buf)
                if text:
                    els.append({"type": "rich_text_section", "elements": _inline(text)})
                buf.clear()

        def flush_bullets():
            if bullets:
                els.append({"type": "rich_text_list", "style": "bullet", "elements": [
                    {"type": "rich_text_section", "elements": _inline(b)} for b in bullets]})
                bullets.clear()
        for line in part.split("\n"):
            if re.match(r"^\s*[-•*] ", line):
                flush()
                bullets.append(re.sub(r"^\s*[-•*] ", "", line))
            elif line.startswith("> ") or line.startswith("&gt; "):
                flush(), flush_bullets()
                els.append({"type": "rich_text_quote", "elements": _inline(line.split(" ", 1)[1])})
            else:
                flush_bullets()
                buf.append(line)
        flush(), flush_bullets()
    return [{"type": "rich_text", "elements": els or [{"type": "rich_text_section", "elements": []}]}]


# ---------- helpers ----------

def _read_text(t):
    return sys.stdin.read().rstrip("\n") if t == "-" else t


def split_ref(R, items, need_rest=0):
    """[permalink, *rest] or [channel, ts, *rest] -> (channel, ts, thread_ts, rest)."""
    if not items:
        raise SystemExit("Give a permalink, or a channel and a message ts")
    p = parse_permalink(items[0])
    if p:
        return (*p, items[1:])
    if len(items) < 2 or not re.fullmatch(r"\d+\.\d+", items[1]):
        raise SystemExit("Give a permalink, or a channel and a message ts (like 1700000000.123456)")
    return R.channel_id(items[0]), items[1], None, items[2:]


def _thread_ts(R, ref):
    if not ref:
        return None
    p = parse_permalink(ref)
    if p:
        return p[2] or p[1]
    return ref


def _link(c, ch, ts):
    try:
        return c.call("chat.getPermalink", channel=ch, message_ts=ts)["permalink"]
    except Exception:
        return f"{ch} {ts}"


def register(sub):
    p = parser(sub, "post", "send a message (Slack mrkdwn: *bold* _italic_ `code` <@U123> <https://x|label>)",
               "slk post '#general' 'Hello *team*'\n  slk post @alice 'hi' \n"
               "  slk post '#general' 'reply' --thread 1700000000.123456 --broadcast\n"
               "  echo 'from stdin' | slk post '#general' -\n  slk post '#general' 'fallback' --blocks blocks.json\n"
               "  slk post '#general' 'later' --as-draft")
    p.add_argument("channel", help="#name, @user, id, or a permalink (posts in that message's thread)")
    p.add_argument("text", help="message text, or - for stdin")
    p.add_argument("--thread", help="thread ts or permalink to reply in")
    p.add_argument("--broadcast", action="store_true", help="also send a thread reply to the channel")
    p.add_argument("--blocks", help="JSON file with a Block Kit blocks array (text becomes the notification fallback)")
    p.add_argument("--as-draft", action="store_true", help="save as a draft instead of sending")
    p.add_argument("--no-unfurl", action="store_true", help="don't expand link previews")
    p.set_defaults(func=_post)

    p = parser(sub, "edit", "edit one of your messages", "slk edit https://x.slack.com/archives/C1/p1700000000123456 'new text'\n"
               "  slk edit '#general' 1700000000.123456 'new text'")
    p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS  TEXT")
    p.set_defaults(func=_edit)

    p = parser(sub, "delete", "delete one of your messages", "slk delete '#general' 1700000000.123456")
    p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS")
    p.set_defaults(func=_delete)

    for name, hlp in (("react", "add an emoji reaction"), ("unreact", "remove your emoji reaction")):
        p = parser(sub, name, hlp, f"slk {name} '#general' 1700000000.123456 thumbsup\n"
                                   f"  slk {name} https://x.slack.com/archives/C1/p1700000000123456 :eyes:")
        p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS  EMOJI")
        p.set_defaults(func=_react, remove=name == "unreact")

    for name in ("pin", "unpin"):
        p = parser(sub, name, f"{name} a message in its channel", f"slk {name} '#general' 1700000000.123456")
        p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS")
        p.set_defaults(func=_pin, remove=name == "unpin")
    p = parser(sub, "pins", "list pinned messages in a channel", "slk pins '#general'")
    p.add_argument("channel")
    p.set_defaults(func=_pins)

    p = parser(sub, "bookmark", "channel bookmarks (the links under the channel name)",
               "slk bookmark list '#general'\n  slk bookmark add '#general' 'Team doc' https://docs.google.com/…\n"
               "  slk bookmark remove '#general' Bk0123ABC")
    p.add_argument("action", choices=["list", "add", "remove"])
    p.add_argument("channel")
    p.add_argument("rest", nargs="*", help="add: TITLE URL [EMOJI]; remove: BOOKMARK_ID")
    p.set_defaults(func=_bookmark)

    p = parser(sub, "schedule", "schedule a message (the web client's route: a draft with a send time)",
               "slk schedule '#general' 'tomorrow 9:00' 'Good morning'\n  slk schedule @alice 2h 'ping'\n"
               "  slk schedule '#general' '2026-12-01 14:30' 'reply' --thread 1700000000.123456")
    p.add_argument("channel")
    p.add_argument("when", help="'YYYY-MM-DD HH:MM', 'tomorrow 9:00', 'today 17:00', 30m, 2h, 1d or epoch")
    p.add_argument("text", help="mrkdwn text, or - for stdin")
    p.add_argument("--thread", help="thread ts or permalink")
    p.add_argument("--broadcast", action="store_true")
    p.set_defaults(func=_schedule)

    p = parser(sub, "scheduled", "scheduled messages: list, cancel",
               "slk scheduled\n  slk scheduled cancel Dr0123ABC\n" + _SCHEDULED_NOTE)
    p.add_argument("action", nargs="?", default="list", choices=["list", "cancel"])
    p.add_argument("id", nargs="?", help="draft id of the scheduled message")
    p.set_defaults(func=_scheduled)

    p = parser(sub, "mark", "mark a channel (or a thread) read up to a message; default: the latest message",
               "slk mark '#general'\n  slk mark '#general' 1700000000.123456\n"
               "  slk mark https://x.slack.com/archives/C1/p1700000000123456?thread_ts=1700000000.000100")
    p.add_argument("channel", help="channel, or a permalink")
    p.add_argument("ts", nargs="?")
    p.add_argument("--unread", action="store_true", help="mark unread from TS on (sets read up to just before it)")
    p.set_defaults(func=_mark)

    p = parser(sub, "remind-me", "remind me about a message (saved for later with a due time)",
               "slk remind-me https://x.slack.com/archives/C1/p1700000000123456 'tomorrow 9:00'\n"
               "  slk remind-me '#general' 1700000000.123456 2h")
    p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS  WHEN")
    p.set_defaults(func=_remind_me)

    for name in ("forward", "share"):
        p = parser(sub, name, "forward (share) a message to another conversation, with an optional comment",
                   f"slk {name} https://x.slack.com/archives/C1/p1700000000123456 '#other' 'FYI'\n"
                   f"  slk {name} '#general' 1700000000.123456 @alice")
        p.add_argument("args", nargs="+", metavar="PERMALINK|CHANNEL TS  TO [COMMENT]")
        p.set_defaults(func=_forward)


def _post(c, args):
    R = Resolver(c)
    perm = parse_permalink(args.channel)
    ch = perm[0] if perm else R.channel_id(args.channel)
    thread = _thread_ts(R, args.thread) or (perm and (perm[2] or perm[1]))
    s = _read_text(args.text)
    blocks = json.load(open(args.blocks)) if args.blocks else None
    if isinstance(blocks, dict):
        blocks = blocks.get("blocks", blocks)
    if args.as_draft:
        from .catchup import create_draft, draft_line
        out = create_draft(c, ch, s, thread, blocks=blocks, broadcast=args.broadcast)
        return out if getattr(args, "json", False) else "draft " + draft_line(R, out["draft"])
    out = c.call("chat.postMessage", channel=ch, text=s, thread_ts=thread, reply_broadcast=True if args.broadcast else None,
                 blocks=blocks, unfurl_links=False if args.no_unfurl else None,
                 unfurl_media=False if args.no_unfurl else None)
    return out if getattr(args, "json", False) else f"posted {_link(c, out['channel'], out['ts'])}"


def _edit(c, args):
    R = Resolver(c)
    ch, ts, _, rest = split_ref(R, args.args)
    if not rest:
        raise SystemExit("slk edit … needs the new text")
    out = c.call("chat.update", channel=ch, ts=ts, text=_read_text(" ".join(rest)))
    return out if getattr(args, "json", False) else f"edited {_link(c, ch, ts)}"


def _delete(c, args):
    R = Resolver(c)
    ch, ts, _, _ = split_ref(R, args.args)
    out = c.call("chat.delete", channel=ch, ts=ts)
    return out if getattr(args, "json", False) else f"deleted {ch} {ts}"


def _react(c, args):
    R = Resolver(c)
    ch, ts, _, rest = split_ref(R, args.args)
    if not rest:
        raise SystemExit("which emoji? e.g. thumbsup or :eyes:")
    out = {}
    for e in rest:
        out = c.call("reactions.remove" if args.remove else "reactions.add", channel=ch, timestamp=ts, name=e.strip(":"))
    return out if getattr(args, "json", False) else f"{'removed' if args.remove else 'added'} {' '.join(rest)} on {ch} {ts}"


def _pin(c, args):
    R = Resolver(c)
    ch, ts, _, _ = split_ref(R, args.args)
    out = c.call("pins.remove" if args.remove else "pins.add", channel=ch, timestamp=ts)
    return out if getattr(args, "json", False) else f"{'unpinned' if args.remove else 'pinned'} {ch} {ts}"


def _pins(c, args):
    R = Resolver(c)
    ch = R.channel_id(args.channel)
    out = c.call("pins.list", channel=ch)
    if getattr(args, "json", False):
        return out
    from .read import render
    msgs = [i["message"] for i in out.get("items", []) if i.get("message")]
    return render(R, sorted(msgs, key=lambda m: m["ts"])) if msgs else "(no pins)"


def _bookmark_line(b) -> str:
    """id, title (or the bookmark's kind when it has none, e.g. '(pinned message)'), link if any."""
    kind = (b.get("type") or "bookmark").replace("_", " ")
    title = b.get("title") or f"({kind})"
    return "  ".join(x for x in (b["id"], (b.get("emoji") or "") + title, b.get("link") or "") if x)


def _bookmark(c, args):
    R = Resolver(c)
    ch = R.channel_id(args.channel)
    if args.action == "list":
        out = c.call("bookmarks.list", channel_id=ch)
        if getattr(args, "json", False):
            return out
        return "\n".join(_bookmark_line(b) for b in out.get("bookmarks", [])) or "(no bookmarks)"
    if args.action == "add":
        if len(args.rest) < 2:
            raise SystemExit("slk bookmark add CHANNEL TITLE URL [EMOJI]")
        out = c.call("bookmarks.add", channel_id=ch, title=args.rest[0], type="link", link=args.rest[1],
                     emoji=args.rest[2] if len(args.rest) > 2 else None)
        b = out.get("bookmark", {})
        return out if getattr(args, "json", False) else f"added {b.get('id')}  {b.get('title')}  {b.get('link')}"
    if not args.rest:
        raise SystemExit("slk bookmark remove CHANNEL BOOKMARK_ID (see slk bookmark list)")
    out = c.call("bookmarks.remove", channel_id=ch, bookmark_id=args.rest[0])
    return out if getattr(args, "json", False) else f"removed {args.rest[0]}"


def _schedule(c, args):
    """chat.scheduleMessage refuses xoxc tokens (not_allowed_token_type). The web client instead creates a
    draft with date_scheduled and is_from_composer=true; Slack sends it at that time."""
    from .catchup import create_draft, draft_line, _future
    R = Resolver(c)
    ch = R.channel_id(args.channel)
    when = int(float(_future(args.when)))
    if when <= time.time():
        raise SystemExit(f"{local(when)} is in the past")
    out = create_draft(c, ch, _read_text(args.text), _thread_ts(R, args.thread), date_scheduled=when,
                       broadcast=args.broadcast)
    return out if getattr(args, "json", False) else "scheduled " + draft_line(R, out["draft"])


_SCHEDULED_NOTE = ("note: this lists messages scheduled in Slack itself (app or slk). Messages an app or bot token "
                   "scheduled through the public chat.scheduleMessage API are not visible here: Slack's own "
                   "Scheduled view doesn't show them either, and chat.scheduledMessages.list refuses the browser "
                   "token. List or cancel those with the token that scheduled them.")


def _scheduled(c, args):
    from .catchup import list_drafts, draft_line, delete_draft
    R = Resolver(c)
    drafts = list_drafts(c, scheduled=True)
    if args.action == "list":
        if getattr(args, "json", False):
            return drafts
        lines = "\n".join(draft_line(R, d) for d in sorted(drafts, key=lambda d: d["date_scheduled"]))
        return (lines or "(nothing scheduled)") + "\n" + _SCHEDULED_NOTE
    if not args.id:
        raise SystemExit("slk scheduled cancel DRAFT_ID (see slk scheduled)")
    out = delete_draft(c, args.id, drafts)
    return out if getattr(args, "json", False) else f"cancelled {args.id}"


def _mark(c, args):
    R = Resolver(c)
    perm = parse_permalink(args.channel)
    if perm:
        ch, ts, thread = perm
    else:
        ch, ts, thread = R.channel_id(args.channel), args.ts, None
    if not ts:
        h = c.call("conversations.history", channel=ch, limit=1).get("messages") or []
        if not h:
            return "nothing to mark"
        ts = h[0]["ts"]
    args_ts = ts
    if args.unread:
        s, us = ts.split(".")
        ts = f"{s}.{int(us) - 1:06d}" if int(us) else f"{int(s) - 1}.999999"
    if thread and thread != ts:
        out = c.call("subscriptions.thread.mark", channel=ch, thread_ts=thread, ts=ts, read=0 if args.unread else 1)
        if getattr(args, "json", False):
            return out
        return f"marked thread {thread} unread from {args_ts} on" if args.unread else f"marked thread {thread} read up to {ts}"
    out = c.call("conversations.mark", channel=ch, ts=ts)
    if getattr(args, "json", False):
        return out
    if args.unread:
        return f"marked {chan_label(R, ch)} unread from {local(args_ts)} ({args_ts}) on"
    return f"marked {chan_label(R, ch)} read up to {local(ts)} ({ts})"


def _remind_me(c, args):
    from .catchup import _future
    R = Resolver(c)
    ch, ts, _, rest = split_ref(R, args.args)
    if not rest:
        raise SystemExit("when? e.g. 'tomorrow 9:00', 2h, '2026-12-01 14:00'")
    due = int(float(_future(" ".join(rest))))
    item = {"item_type": "message", "item_id": ch, "ts": ts}
    c.call("saved.add", **item)  # idempotent: re-adding an already saved message returns ok
    out = c.call("saved.update", **item, date_due=due)
    return out if getattr(args, "json", False) else f"will remind you {local(due)} about {_link(c, ch, ts)}"


def _forward(c, args):
    R = Resolver(c)
    ch, ts, _, rest = split_ref(R, args.args)
    if not rest:
        raise SystemExit("forward to where? e.g. '#other' or @alice")
    to = R.channel_id(rest[0])
    out = c.call("chat.shareMessage", channel=ch, timestamp=ts, share_channel=to, text=" ".join(rest[1:]))
    return out if getattr(args, "json", False) else f"forwarded to {_link(c, out.get('channel', to), out['ts'])}"
