"""Reminders. The current client keeps reminders as Saved-for-later items of type `reminder` (saved.add with a
`date_due`); reminders.add still works but creates the same kind of item, which reminders.list/delete no
longer see. So these commands use saved.* throughout."""
import argparse, json, re
from datetime import datetime, timedelta


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("reminder", help="reminders (kept by Slack as Saved items): add, list, complete, snooze, delete")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "add", "remind yourself about something at a time",
           "slk reminder add 'send the invoice' --at 'tomorrow 9:00'\n"
           "  slk reminder add 'stand up' --at 30m\n  slk reminder add 'renew' --at '2026-12-15 10:00'")
    p.add_argument("text")
    p.add_argument("--at", required=True, help="when: 30m, 2h, 3d, 17:30, 'tomorrow 9:00', '2026-12-15 10:00', or epoch")
    p.set_defaults(func=_add)

    p = _p(s, "list", "your reminders (open ones by default)", "slk reminder list\n  slk reminder list --completed")
    p.add_argument("--completed", action="store_true", help="show completed reminders instead")
    p.add_argument("--all-saved", action="store_true", help="include every Saved item, not only reminders")
    p.set_defaults(func=_list)

    p = _p(s, "complete", "mark a reminder done", "slk reminder complete Sa0123ABCD")
    p.add_argument("id")
    p.add_argument("--undo", action="store_true", help="mark it not done again")
    p.set_defaults(func=_complete)

    p = _p(s, "snooze", "move a reminder to a new time", "slk reminder snooze Sa0123ABCD --at 1h")
    p.add_argument("id")
    p.add_argument("--at", required=True, help="new time (same formats as add)")
    p.set_defaults(func=_snooze)

    p = _p(s, "delete", "delete a reminder", "slk reminder delete Sa0123ABCD")
    p.add_argument("id")
    p.set_defaults(func=_delete)


def due(s: str) -> int:
    """Future time -> epoch seconds."""
    s = s.strip().lower().removeprefix("in ").strip()
    now = datetime.now().astimezone()
    if re.fullmatch(r"\d{9,10}", s):
        return int(s)
    m = re.fullmatch(r"(\d+)\s*(m|min|mins|minutes?|h|hours?|d|days?|w|weeks?)", s)
    if m:
        unit = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[m.group(2)[0]]
        return int((now + timedelta(**{unit: int(m.group(1))})).timestamp())
    day, rest = now, s
    for word, delta in (("today", 0), ("tomorrow", 1)):
        if s.startswith(word):
            day, rest = now + timedelta(days=delta), s[len(word):].strip() or "9:00"
            break
    else:
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                d = datetime.strptime(s, fmt).astimezone()
                return int((d.replace(hour=9) if fmt == "%Y-%m-%d" else d).timestamp())
            except ValueError:
                pass
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))?\s*(am|pm)?", rest)
    if not m:
        raise SystemExit(f"Can't read the time {s!r}; try 30m, 2h, 17:30, 'tomorrow 9:00' or '2026-12-15 10:00'")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and h < 12:
        h += 12
    if m.group(3) == "am" and h == 12:
        h = 0
    t = day.replace(hour=h, minute=mi, second=0, microsecond=0)
    if t <= now and day.date() == now.date() and not s.startswith("today"):
        t += timedelta(days=1)
    return int(t.timestamp())


def rich(text: str) -> list:
    return [{"type": "rich_text", "elements": [{"type": "rich_text_section", "elements": [{"type": "text", "text": text}]}]}]


def plain(blocks) -> str:
    out = []

    def walk(e):
        if isinstance(e, dict):
            if e.get("type") == "text":
                out.append(e.get("text", ""))
            elif e.get("type") in ("user", "channel", "usergroup"):
                out.append("@" + (e.get("user_id") or e.get("channel_id") or e.get("usergroup_id") or ""))
            elif e.get("type") == "link":
                out.append(e.get("text") or e.get("url", ""))
            elif e.get("type") == "emoji":
                out.append(f":{e.get('name')}:")
            for v in e.get("elements", []):
                walk(v)
        elif isinstance(e, list):
            for v in e:
                walk(v)
    walk(blocks or [])
    return "".join(out).strip()


def _when(ts) -> str:
    return datetime.fromtimestamp(int(ts)).strftime("%a %Y-%m-%d %H:%M") if ts else "no time"


def _add(c, args):
    out = c.call("saved.add", item_type="reminder", description=rich(args.text), date_due=due(args.at))
    if getattr(args, "json", False):
        return out
    it = out["item"]
    return f"reminder {it['item_id']} set for {_when(it.get('date_due'))}: {args.text}"


def _list(c, args):
    items, cursor = [], None
    while True:
        out = c.call("saved.list", filter="completed" if args.completed else "saved", cursor=cursor, limit=49)
        items += out.get("saved_items", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break
    if not args.all_saved:
        items = [i for i in items if i.get("item_type") == "reminder"]
    if getattr(args, "json", False):
        return items
    if not items:
        return "No reminders."
    items.sort(key=lambda i: i.get("date_due") or 1e12)
    lines = []
    for i in items:
        what = plain(i.get("description")) if i.get("item_type") == "reminder" else \
            f"[{i.get('item_type')}] {i.get('item_id')} {i.get('ts') or ''}".strip()
        lines.append(f"{i['item_id']}  {_when(i.get('date_due'))}  {what}")
    return "\n".join(lines)


def _complete(c, args):
    out = c.call("saved.update", item_type="reminder", item_id=args.id, mark="uncompleted" if args.undo else "completed")
    return out if getattr(args, "json", False) else ("reopened" if args.undo else "done")


def _snooze(c, args):
    out = c.call("saved.update", item_type="reminder", item_id=args.id, date_due=due(args.at))
    return out if getattr(args, "json", False) else f"moved to {_when(out['item'].get('date_due'))}"


def _delete(c, args):
    out = c.call("saved.delete", item_type="reminder", item_id=args.id)
    return out if getattr(args, "json", False) else "deleted"
