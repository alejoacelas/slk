"""Catching up: unreads, mentions, threads, activity, saved-for-later, drafts, and `catchup` combining them."""
import time, uuid
from ..resolve import Resolver
from .read import parser, local, render, chan_name, history_range, msg_ref, parse_when, text, author, who

ACTIVITY_TYPES = ("at_user,at_user_group,at_channel,at_everyone,keyword,list_record_assigned,list_user_mentioned,"
                  "list_todo_notification,list_approval_request,list_approval_reviewed,unjoined_channel_mention,thread_v2,"
                  "message_reaction,bot_dm_bundle,dm,prejoin_dm_welcome_party_alert,internal_channel_invite,"
                  "external_channel_invite,external_dm_invite,quietly_added_to_channel,channel,saved_reminder,list_record_edited")
MENTION_TYPES = "at_user,at_user_group,at_channel,at_everyone,keyword,unjoined_channel_mention"


def bulk_messages(c, pairs) -> dict:
    """{(channel, ts): message} for many messages at once (web client's messages.list; works for thread replies)."""
    by_ch = {}
    for ch, ts in pairs:
        if ch and ts:
            by_ch.setdefault(ch, set()).add(ts)
    out = {}
    ids = [{"channel": ch, "timestamps": sorted(t)} for ch, t in by_ch.items()]
    for i in range(0, len(ids), 20):
        res = c.call("messages.list", message_ids=ids[i:i + 20], org_wide_aware=True)
        for ch, msgs in (res.get("messages") or {}).items():
            for m in msgs:
                m.setdefault("channel", ch)
                out[(ch, m["ts"])] = m
    return out


def register(sub):
    p = parser(sub, "unreads", "channels and DMs with unread messages, and the unread messages themselves",
               "slk unreads\n  slk unreads --counts      # names and counts only\n  slk unreads --max 5")
    p.add_argument("--counts", action="store_true", help="only list conversations and counts")
    p.add_argument("--max", type=int, default=15, help="messages per conversation (default 15)")
    p.set_defaults(func=_unreads)

    p = parser(sub, "mentions", "messages that mention you (@you, @here/@channel, your groups, keywords)",
               "slk mentions --unread\n  slk mentions -n 50")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.add_argument("--unread", action="store_true", help="only unread ones")
    p.set_defaults(func=_mentions)

    p = parser(sub, "threads", "threads you follow that have new replies (the Threads view)",
               "slk threads\n  slk threads -n 20 --json")
    p.add_argument("-n", "--limit", type=int, default=10, help="threads (default 10)")
    p.add_argument("--all", action="store_true", help="also followed threads without new replies")
    p.set_defaults(func=_threads)

    p = parser(sub, "activity", "the Activity feed: mentions, thread replies, reactions, DMs, invites",
               "slk activity --unread\n  slk activity --types at_user,message_reaction -n 40")
    p.add_argument("-n", "--limit", type=int, default=25)
    p.add_argument("--unread", action="store_true", help="only unread items")
    p.add_argument("--types", default=ACTIVITY_TYPES, help="comma-separated item types (default: all)")
    p.set_defaults(func=_activity)

    for name in ("later", "saved"):
        p = parser(sub, name, "Saved for later: list, add (with a reminder), complete, remove",
                   f"slk {name}\n  slk {name} add https://x.slack.com/archives/C1/p1700000000123456 --due 'tomorrow 9:00'\n"
                   f"  slk {name} complete '#general' 1700000000.123456\n  slk {name} list --completed")
        p.add_argument("action", nargs="?", default="list", choices=["list", "add", "complete", "uncomplete", "remove"])
        p.add_argument("ref", nargs="?", help="permalink, or channel (then TS)")
        p.add_argument("ts", nargs="?")
        p.add_argument("--due", help="reminder time for add: 'YYYY-MM-DD HH:MM', 2h, 1d, or epoch")
        p.add_argument("--completed", action="store_true", help="list completed items")
        p.add_argument("--archived", action="store_true", help="list archived items")
        p.add_argument("-n", "--limit", type=int, default=50)
        p.set_defaults(func=_later)

    p = parser(sub, "drafts", "drafts: list, create, delete (scheduled messages: `slk scheduled`)",
               "slk drafts\n  slk drafts create '#general' 'text to finish later'\n  slk drafts delete Dr0123ABC")
    p.add_argument("action", nargs="?", default="list", choices=["list", "create", "delete"])
    p.add_argument("target", nargs="?", help="create: channel/@user; delete: draft id")
    p.add_argument("text", nargs="?")
    p.add_argument("--thread", help="create: reply draft in this thread ts")
    p.set_defaults(func=_drafts)

    p = parser(sub, "catchup", "everything new: unread conversations, mentions, threads with new replies, saved items due",
               "slk catchup\n  slk catchup --max 5")
    p.add_argument("--max", type=int, default=5, help="messages per conversation (default 5)")
    p.set_defaults(func=_catchup)


# ---------- unreads ----------

def unread_convs(c):
    counts = c.call("client.counts")
    convs = [x for k in ("channels", "mpims", "ims") for x in counts.get(k, []) if x.get("has_unreads")]
    convs.sort(key=lambda x: x.get("latest", "0"), reverse=True)
    return counts, convs


def _unreads(c, args):
    R = Resolver(c)
    counts, convs = unread_convs(c)
    data = []
    for x in convs:
        msgs = [] if args.counts else history_range(c, x["id"], args.max, oldest=(x["last_read"] if float(x.get("last_read") or 0) > 0 else None))
        msgs = [m for m in msgs if m["ts"] != x["last_read"]]
        data.append({**x, "name": chan_name(R, x["id"]), "messages": msgs})
    if getattr(args, "json", False):
        return {"threads": counts.get("threads"), "conversations": data}
    out = []
    th = counts.get("threads") or {}
    if th.get("has_unreads"):
        out.append(f"Threads have new replies ({th.get('mention_count', 0)} mentions): slk threads")
    if not data:
        out.append("No unread conversations.")
    for d in data:
        nm = d["name"] if d["name"].startswith("@") else "#" + d["name"]
        head = f"{nm} ({d['id']})" + (f"  {d['mention_count']} mention(s)" if d.get("mention_count") else "")
        if args.counts:
            out.append(f"{head}  latest {local(d['latest'])}")
            continue
        out.append(f"\n{head}: {len(d['messages'])}{'+' if len(d['messages']) >= args.max else ''} unread")
        out.append(render(R, d["messages"], indent="  "))
    return "\n".join(out).strip()


# ---------- activity / mentions ----------

def feed(c, types, limit, unread=False):
    items, cursor = [], None
    while len(items) < limit:
        out = c.call("activity.feed", limit=min(50, limit - len(items)), types=types, mode="chrono_v1",
                     archive_only=False, unread_only=unread, priority_only=False, is_activity_inbox=True, cursor=cursor)
        items += out.get("items", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not cursor or not out.get("items"):
            break
    return items[:limit]


def _item_ref(it):
    """(channel, ts) of the message an activity item points at."""
    i = it["item"]
    if i.get("message"):
        return i["message"].get("channel"), i["message"].get("ts")
    p = (i.get("bundle_info") or {}).get("payload") or {}
    if "thread_entry" in p:
        return p["thread_entry"]["channel_id"], p["thread_entry"].get("min_unread_ts") or p["thread_entry"]["latest_ts"]
    for k in ("channel_entry", "dm_entry"):
        if k in p:
            return p[k]["latest_message"]["channel"], p[k]["latest_message"]["ts"]
    if "message" in p:
        return p["message"]["channel"], p["message"]["ts"]
    return i.get("channel") or (i.get("channel_entry") or {}).get("channel"), None


def _describe(R, it, msgs):
    i = it["item"]
    t = i["type"]
    ch, ts = _item_ref(it)
    m = msgs.get((ch, ts))
    where = chan_name(R, ch) if ch else ""
    where = where if where.startswith("@") else "#" + where
    snippet = (text(R, m.get("text") or "")[:200].replace("\n", " ") if m else "")
    by = author(R, m) if m else ""
    label = {"at_user": "mention", "at_channel": "@channel", "at_everyone": "@everyone", "at_user_group": "group mention",
             "keyword": "keyword", "thread_v2": "thread reply", "dm": "DM", "channel": "channel", "bot_dm_bundle": "app DM",
             "unjoined_channel_mention": "mention (not a member)"}.get(t, t.replace("_", " "))
    if t == "message_reaction":
        r = i.get("reaction", {})
        return f"reaction :{r.get('name')}: by {who(R, r.get('user'))} on your message in {where}: {snippet}"
    if t == "thread_v2":
        e = i["bundle_info"]["payload"]["thread_entry"]
        n = e.get("unread_msg_count")
        return f"thread reply in {where}{f' ({n} new)' if n else ''}  {by}: {snippet}  [thread {e['thread_ts']}]"
    if t in ("channel", "dm", "bot_dm_bundle"):
        n = (i.get("bundle_info") or {}).get("unread_count") or \
            ((i.get("bundle_info") or {}).get("payload", {}).get("channel_entry") or {}).get("unread_msg_count")
        return f"{label} {where}{f' ({n} new)' if n else ''}  {by}: {snippet}"
    if m:
        return f"{label} in {where}  {by}: {snippet}  [{ts}]"
    return f"{label} {where}".strip()


def _activity_out(c, args, types):
    items = feed(c, types, args.limit, args.unread)
    R = Resolver(c)
    msgs = bulk_messages(c, [_item_ref(it) for it in items])
    if getattr(args, "json", False):
        return [{**it, "message_data": msgs.get(_item_ref(it))} for it in items]
    lines = [f"{'●' if it.get('is_unread') else ' '} {local(it['feed_ts'], '%d %b %H:%M')}  {_describe(R, it, msgs)}"
             for it in items]
    return "\n".join(lines) or "(nothing)"


def _activity(c, args):
    return _activity_out(c, args, args.types)


def _mentions(c, args):
    return _activity_out(c, args, MENTION_TYPES)


# ---------- threads ----------

def _threads(c, args):
    out = c.call("subscriptions.thread.getView", limit=args.limit)
    if getattr(args, "json", False):
        return out
    R = Resolver(c)
    lines = [f"{out.get('total_unread_replies', 0)} unread replies in {out.get('new_threads_count', 0)} threads"]
    for t in out.get("threads", [])[:args.limit]:
        if not args.all and not t.get("unread_replies"):
            continue
        root = t["root_msg"]
        ch = root.get("channel")
        nm = chan_name(R, ch)
        lines.append(f"\n{nm if nm.startswith('@') else '#' + nm}  thread {root['ts']}")
        lines.append(render(R, [root], children={root["ts"]: t.get("unread_replies") or t.get("latest_replies") or []},
                            indent="  ", brief=True))
    return "\n".join(lines)


# ---------- saved for later ----------

def _later(c, args):
    R = Resolver(c)
    if args.action == "list":
        flt = "completed" if args.completed else "archived" if args.archived else "saved"
        items, cursor = [], None
        while len(items) < args.limit:
            out = c.call("saved.list", limit=min(50, args.limit - len(items)), filter=flt, include_tombstones=True,
                         cursor=cursor)
            items += out.get("saved_items", [])
            cursor = (out.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        msgs = bulk_messages(c, [(i["item_id"], i.get("ts")) for i in items if i.get("item_type") == "message"])
        if getattr(args, "json", False):
            return [{**i, "message_data": msgs.get((i["item_id"], i.get("ts")))} for i in items]
        lines = []
        for i in items:
            m = msgs.get((i["item_id"], i.get("ts")))
            due = f"  due {local(i['date_due'])}" if i.get("date_due") else ""
            state = "" if i.get("state") == "in_progress" else f"  [{i.get('state')}]"
            if m:
                nm = chan_name(R, i["item_id"])
                body = text(R, m.get("text") or "")[:200].replace("\n", " ")
                lines.append(f"{local(i['date_created'], '%d %b')}{due}{state}  {nm if nm.startswith('@') else '#' + nm}"
                             f"  {author(R, m)}: {body}  [{i['item_id']} {i['ts']}]")
            else:
                lines.append(f"{local(i['date_created'], '%d %b')}{due}{state}  {i.get('item_type')} {i['item_id']} {i.get('ts', '')}")
        return "\n".join(lines) or "(nothing saved)"
    if not args.ref:
        raise SystemExit(f"slk later {args.action} needs a permalink or channel + ts")
    ch, ts, _ = msg_ref(R, args.ref, args.ts)
    item = {"item_type": "message", "item_id": ch, "ts": ts}
    if args.action == "add":
        out = c.call("saved.add", **item)
        if args.due:
            out = c.call("saved.update", **item, date_due=int(float(_future(args.due))))
    elif args.action in ("complete", "uncomplete"):
        out = c.call("saved.update", **item, mark="completed" if args.action == "complete" else "uncompleted")
    else:
        out = c.call("saved.delete", **item)
    if getattr(args, "json", False):
        return out
    it = out.get("item") or {}
    return f"{args.action}: {ch} {ts}" + (f"  due {local(it['date_due'])}" if it.get("date_due") else "")


def _future(s: str) -> str:
    """Like parse_when but relative times count forward: 2h = in two hours; 'tomorrow 9:00' works too."""
    import re
    from datetime import datetime, timedelta
    s2 = s.strip().lower()
    m = re.fullmatch(r"(\d+)\s*([mhdw])", s2)
    if m:
        return str(time.time() + int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[m.group(2)])
    m = re.fullmatch(r"(today|tomorrow)(?:\s+(\d{1,2}):(\d{2}))?", s2)
    if m:
        d = datetime.now().astimezone().replace(hour=int(m.group(2) or 9), minute=int(m.group(3) or 0), second=0,
                                                microsecond=0) + timedelta(days=m.group(1) == "tomorrow")
        return str(d.timestamp())
    return parse_when(s)


# ---------- drafts ----------

def list_drafts(c, scheduled: bool | None):
    out, cursor, drafts = None, None, []
    while True:
        out = c.call("drafts.list", is_active=True, limit=50, cursor=cursor)
        drafts += out.get("drafts", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break
    drafts = [d for d in drafts if not d.get("is_deleted") and not d.get("is_sent")]
    if scheduled is not None:
        drafts = [d for d in drafts if bool(d.get("date_scheduled")) == scheduled]
    return drafts


def draft_line(R, d):
    dest = d.get("destinations") or [{}]
    ch = dest[0].get("channel_id")
    nm = chan_name(R, ch) if ch else ",".join(dest[0].get("user_ids") or []) or ""
    nm = (nm if nm.startswith("@") else "#" + nm) if nm else "(no destination)"
    from .read import _blocks_text
    body = text(R, _blocks_text(d))[:200].replace("\n", " ")
    when = f"send {local(d['date_scheduled'])}  " if d.get("date_scheduled") else f"{local(d.get('date_created'))}  "
    thread = f" (thread {dest[0]['thread_ts']})" if dest[0].get("thread_ts") else ""
    return f"{d['id']}  {when}{nm}{thread}: {body}"


def delete_draft(c, draft_id: str, drafts=None):
    """drafts.delete needs the draft's last_updated_ts as client_last_updated_ts in milliseconds (else
    draft_delete_invalid); the web client sends it that way."""
    drafts = drafts if drafts is not None else list_drafts(c, None)
    d = next((x for x in drafts if x["id"] == draft_id), None)
    if not d:
        raise SystemExit(f"No active draft {draft_id}")
    ms = f"{float(d['last_updated_ts']) * 1000:.4f}"
    return c.call("drafts.delete", draft_id=draft_id, client_last_updated_ts=ms, skip_file_deletion=False)


def create_draft(c, channel, s, thread_ts=None, date_scheduled=None, blocks=None, broadcast=False):
    dest = {"channel_id": channel}
    if thread_ts:
        dest["thread_ts"] = thread_ts
        if broadcast:
            dest["broadcast"] = True
    from .post import mrkdwn_blocks
    return c.call("drafts.create", blocks=blocks or mrkdwn_blocks(s), client_msg_id=str(uuid.uuid4()), attachments=[],
                  destinations=[dest], file_ids=[], is_from_composer=bool(date_scheduled), date_scheduled=date_scheduled)


def _drafts(c, args):
    R = Resolver(c)
    if args.action == "list":
        drafts = list_drafts(c, scheduled=False)
        if getattr(args, "json", False):
            return drafts
        return "\n".join(draft_line(R, d) for d in drafts) or "(no drafts)"
    if args.action == "create":
        if not (args.target and args.text):
            raise SystemExit("slk drafts create CHANNEL TEXT")
        out = create_draft(c, R.channel_id(args.target), args.text, args.thread)
        return out if getattr(args, "json", False) else "created " + draft_line(R, out["draft"])
    out = delete_draft(c, args.target)
    return out if getattr(args, "json", False) else f"deleted {args.target}"


# ---------- catchup ----------

def _catchup(c, args):
    R = Resolver(c)
    parts = []
    counts, convs = unread_convs(c)
    if getattr(args, "json", False):
        return {"counts": counts, "mentions": feed(c, MENTION_TYPES, 30, unread=True),
                "threads": c.call("subscriptions.thread.getView", limit=10),
                "saved": c.call("saved.list", limit=50, filter="saved").get("saved_items")}
    ment = feed(c, MENTION_TYPES, 30, unread=True)
    msgs = bulk_messages(c, [_item_ref(it) for it in ment])
    parts.append(f"== Mentions ({len(ment)} unread)")
    parts += [f"  {local(it['feed_ts'], '%d %b %H:%M')}  {_describe(R, it, msgs)}" for it in ment] or ["  none"]
    tv = c.call("subscriptions.thread.getView", limit=10)
    parts.append(f"\n== Threads ({tv.get('total_unread_replies', 0)} unread replies)")
    for t in tv.get("threads", []):
        root = t["root_msg"]
        nm = chan_name(R, root.get("channel"))
        if not t.get("unread_replies"):
            continue
        parts.append(f"  {nm if nm.startswith('@') else '#' + nm}  thread {root['ts']}: "
                     f"{text(R, root.get('text') or '')[:80].replace(chr(10), ' ')}")
        parts.append(render(R, t["unread_replies"][-args.max:], show_day=False, indent="    │ ", brief=True))
    parts.append(f"\n== Unread conversations ({len(convs)})")
    for x in convs:
        nm = chan_name(R, x["id"])
        msgs = [m for m in history_range(c, x["id"], args.max, oldest=(x["last_read"] if float(x.get("last_read") or 0) > 0 else None)) if m["ts"] != x["last_read"]]
        parts.append(f"  {nm if nm.startswith('@') else '#' + nm}" + (f"  {x['mention_count']} mention(s)" if x.get("mention_count") else ""))
        parts.append(render(R, msgs, show_day=False, indent="    ", brief=True))
    now = time.time()
    due = [i for i in c.call("saved.list", limit=50, filter="saved").get("saved_items", [])
           if i.get("date_due") and i["date_due"] <= now + 86400 and i.get("state") == "in_progress"]
    parts.append(f"\n== Saved items due within a day ({len(due)})")
    sm = bulk_messages(c, [(i["item_id"], i.get("ts")) for i in due])
    for i in due:
        m = sm.get((i["item_id"], i.get("ts")))
        parts.append(f"  due {local(i['date_due'])}  {author(R, m) + ': ' + text(R, m.get('text') or '')[:120] if m else i['item_id']}")
    return "\n".join(parts)
