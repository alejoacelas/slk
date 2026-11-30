"""You: profile, status, presence, Do Not Disturb, preferences (notifications), photo, custom profile fields."""
import argparse, json, mimetypes, os
from datetime import datetime
from ..resolve import Resolver
from .reminders import due


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    p = _p(sub, "me", "your profile, status, presence and Do Not Disturb at a glance", "slk me")
    p.set_defaults(func=_me)

    g = sub.add_parser("status", help="your status: show, set (emoji + expiry), clear, recent")
    s = g.add_subparsers(dest="action", metavar="ACTION")
    g.set_defaults(func=_status_show)
    p = _p(s, "show", "your current status", "slk status show")
    p.set_defaults(func=_status_show)
    p = _p(s, "set", "set your status",
           "slk status set 'In a meeting' --emoji :calendar: --for 1h\n"
           "  slk status set 'Out sick' --emoji :face_with_thermometer: --until 'tomorrow 9:00'")
    p.add_argument("text")
    p.add_argument("--emoji", default="", help="e.g. :palm_tree:")
    p.add_argument("--for", dest="duration", help="clear after 30m, 2h, 3d…")
    p.add_argument("--until", help="clear at this time (17:30, 'tomorrow 9:00', '2026-12-15 10:00')")
    p.set_defaults(func=_status_set)
    p = _p(s, "clear", "clear your status", "slk status clear")
    p.set_defaults(func=_status_clear)
    p = _p(s, "recent", "your recent and scheduled statuses", "slk status recent")
    p.set_defaults(func=_status_recent)

    p = _p(sub, "presence", "show or set your presence (auto = active when you are, away = always away)",
           "slk presence\n  slk presence away\n  slk presence auto")
    p.add_argument("state", nargs="?", choices=["auto", "away"])
    p.set_defaults(func=_presence)

    g = sub.add_parser("dnd", help="Do Not Disturb: show, snooze, end, schedule")
    s = g.add_subparsers(dest="action", metavar="ACTION")
    g.set_defaults(func=_dnd_show)
    p = _p(s, "show", "your Do Not Disturb state and schedule", "slk dnd show")
    p.set_defaults(func=_dnd_show)
    p = _p(s, "snooze", "pause notifications for a while", "slk dnd snooze 30m\n  slk dnd snooze 2h")
    p.add_argument("duration", help="30m, 2h, 90 (minutes)")
    p.set_defaults(func=_dnd_snooze)
    p = _p(s, "end", "end the snooze (and today's scheduled DND, with --schedule-too)", "slk dnd end")
    p.add_argument("--schedule-too", action="store_true", help="also end the scheduled DND that is on right now")
    p.set_defaults(func=_dnd_end)
    p = _p(s, "schedule", "set (or turn off) your daily notification schedule",
           "slk dnd schedule 22:00 8:00\n  slk dnd schedule 18:00 9:00 --days weekdays\n  slk dnd schedule --off")
    p.add_argument("start", nargs="?", help="pause notifications from (HH:MM)")
    p.add_argument("end", nargs="?", help="resume at (HH:MM)")
    p.add_argument("--days", choices=["every_day", "weekdays"], help="which days the schedule applies")
    p.add_argument("--off", action="store_true", help="turn the schedule off")
    p.set_defaults(func=_dnd_schedule)

    g = sub.add_parser("prefs", help="your preferences: get, set, notifications")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)
    p = _p(s, "get", "preferences (all, or the ones named; substring match with --grep)",
           "slk prefs get dnd_start_hour dnd_end_hour\n  slk prefs get --grep notification")
    p.add_argument("names", nargs="*")
    p.add_argument("--grep", help="only prefs whose name contains this")
    p.set_defaults(func=_prefs_get)
    p = _p(s, "set", "set one preference (users.prefs.set)", "slk prefs set display_real_names_override 1")
    p.add_argument("name")
    p.add_argument("value")
    p.set_defaults(func=_prefs_set)
    p = _p(s, "notifications", "show notification settings, or change them globally or for one channel",
           "slk prefs notifications\n  slk prefs notifications --desktop nothing --channel '#noisy'\n"
           "  slk prefs notifications --mobile everything\n  slk prefs notifications --keywords 'deploy,outage'\n"
           "  slk prefs notifications --muted --channel '#noisy'")
    p.add_argument("--channel", help="change this channel's override instead of the global setting")
    p.add_argument("--desktop", choices=["everything", "nothing"],
                   help="desktop notifications (Slack refuses 'mentions' from this route; set it in Slack)")
    p.add_argument("--mobile", choices=["everything", "nothing"])
    p.add_argument("--keywords", help="global: comma-separated keywords that notify you")
    p.add_argument("--muted", action=argparse.BooleanOptionalAction, help="channel: mute or unmute")
    p.set_defaults(func=_prefs_notify)

    g = sub.add_parser("profile", help="your profile: show, set fields (standard and custom), photo")
    s = g.add_subparsers(dest="action", metavar="ACTION")
    g.set_defaults(func=_profile_show)
    p = _p(s, "show", "your profile (or someone else's) including the workspace's custom fields",
           "slk profile show\n  slk profile show @alice")
    p.add_argument("user", nargs="?")
    p.set_defaults(func=_profile_show)
    p = _p(s, "set", "set profile fields: display_name, first_name, last_name, phone, pronouns, title, "
                     "'Start Date', 'Name Pronunciation' or any custom field by key or label (see `slk profile show`)",
           "slk profile set title='Ops lead' display_name=alejo\n  slk profile set 'Start Date=2026-01-15'")
    p.add_argument("fields", nargs="+", metavar="FIELD=VALUE")
    p.set_defaults(func=_profile_set)
    p = _p(s, "photo", "set your profile photo from an image file (or --remove it)",
           "slk profile photo ~/me.jpg\n  slk profile photo --remove")
    p.add_argument("image", nargs="?")
    p.add_argument("--remove", action="store_true")
    p.set_defaults(func=_photo)


def _js(a):
    return getattr(a, "json", False)


def _t(ts):
    return datetime.fromtimestamp(int(ts)).strftime("%a %Y-%m-%d %H:%M") if ts else "never"


def _status_line(p):
    if not (p.get("status_text") or p.get("status_emoji")):
        return "no status"
    exp = f" (until {_t(p['status_expiration'])})" if p.get("status_expiration") else ""
    return f"{p.get('status_emoji', '')} {p.get('status_text', '')}".strip() + exp


def _dnd_text(d):
    if d.get("snooze_enabled"):
        return f"snoozed until {_t(d.get('snooze_endtime'))}"
    if d.get("dnd_enabled"):
        return f"scheduled; next pause {_t(d.get('next_dnd_start_ts'))} → {_t(d.get('next_dnd_end_ts'))}"
    return "off"


def _me(c, args):
    prof = c.call("users.profile.get")["profile"]
    pres = c.call("users.getPresence")
    dnd = c.call("dnd.info")
    me = c.call("users.info", user=c.call("auth.test")["user_id"])["user"]
    tz = me.get("tz")
    if _js(args):
        return {"profile": prof, "presence": pres, "dnd": dnd,
                "tz": {k: me.get(k) for k in ("tz", "tz_label", "tz_offset")}}
    return "\n".join([f"{prof.get('real_name')} ({prof.get('display_name') or '-'}) <{prof.get('email')}>",
                      f"  title: {prof.get('title') or '-'}",
                      f"  status: {_status_line(prof)}",
                      f"  timezone: {me.get('tz_label') or tz} ({tz}), now {_local_now(tz)}" if tz else "  timezone: -",
                      f"  presence: {pres.get('presence')}{' (set to away)' if pres.get('manual_away') else ''}",
                      f"  do not disturb: {_dnd_text(dnd)}"])


def _local_now(tz: str) -> str:
    from zoneinfo import ZoneInfo
    try:
        return datetime.now(ZoneInfo(tz)).strftime("%a %H:%M")
    except Exception:
        return "?"


def _status_show(c, args):
    prof = c.call("users.profile.get")["profile"]
    return {k: prof.get(k) for k in ("status_text", "status_emoji", "status_expiration")} if _js(args) else _status_line(prof)


def _status_set(c, args):
    exp = due(args.duration) if args.duration else due(args.until) if args.until else 0
    emoji = args.emoji if not args.emoji or args.emoji.startswith(":") else f":{args.emoji}:"
    out = c.call("users.profile.set", profile={"status_text": args.text, "status_emoji": emoji, "status_expiration": exp})
    return out if _js(args) else "status: " + _status_line(out["profile"])


def _status_clear(c, args):
    out = c.call("users.profile.set", profile={"status_text": "", "status_emoji": "", "status_expiration": 0})
    return out if _js(args) else "status cleared"


def _status_recent(c, args):
    out = c.call("users.customStatus.list")
    if _js(args):
        return out
    lines = [f"recent: {s.get('emoji', '')} {s.get('text', '')}".strip() for s in out.get("statuses", [])]
    lines += [f"scheduled: {json.dumps(s, ensure_ascii=False)}" for s in out.get("scheduled_statuses", [])]
    return "\n".join(lines) or "No recent statuses."


def _presence(c, args):
    if args.state:
        c.call("users.setPresence", presence=args.state)
    out = c.call("users.getPresence")
    return out if _js(args) else f"{out.get('presence')}{' (set to away)' if out.get('manual_away') else ''}"


def _dnd_show(c, args):
    d = c.call("dnd.info")
    prefs = c.call("users.prefs.get")["prefs"]
    sched = {k: prefs.get(k) for k in ("dnd_enabled", "dnd_start_hour", "dnd_end_hour", "dnd_days")}
    if _js(args):
        return {"dnd": d, "schedule": sched}
    s = f"{sched['dnd_start_hour']}–{sched['dnd_end_hour']} ({sched['dnd_days']})" if sched["dnd_enabled"] else "off"
    return f"now: {_dnd_text(d)}\nschedule: {s}"


def _minutes(s: str) -> int:
    s = s.strip().lower()
    if s.isdigit():
        return int(s)
    n, u = int(s[:-1]), s[-1]
    return n * {"m": 1, "h": 60, "d": 1440}[u]


def _dnd_snooze(c, args):
    out = c.call("dnd.setSnooze", num_minutes=_minutes(args.duration))
    return out if _js(args) else f"snoozed until {_t(out.get('snooze_endtime'))}"


def _dnd_end(c, args):
    out = c.call("dnd.endSnooze")
    if args.schedule_too:
        out = c.call("dnd.endDnd")
    return out if _js(args) else "notifications back on" + ("" if args.schedule_too else " (schedule unchanged)")


def _dnd_schedule(c, args):
    if args.off:
        c.call("users.prefs.set", name="dnd_enabled", value="false")
    else:
        if not (args.start and args.end):
            raise SystemExit("give START and END (HH:MM), or --off")
        c.call("users.prefs.set", name="dnd_enabled", value="true")
        c.call("users.prefs.set", name="dnd_start_hour", value=args.start)
        c.call("users.prefs.set", name="dnd_end_hour", value=args.end)
        if args.days:
            c.call("users.prefs.set", name="dnd_days", value=args.days)
    return _dnd_show(c, args)


def _prefs_get(c, args):
    prefs = c.call("users.prefs.get")["prefs"]
    if args.names:
        prefs = {k: prefs.get(k) for k in args.names}
    if args.grep:
        prefs = {k: v for k, v in prefs.items() if args.grep in k}
    if _js(args):
        return prefs
    return "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}" for k, v in sorted(prefs.items()))


def _prefs_set(c, args):
    out = c.call("users.prefs.set", name=args.name, value=args.value)
    return out if _js(args) else f"{args.name} = {args.value}"


def _prefs_notify(c, args):
    def setn(**kw):
        return c.call("users.prefs.setNotifications", **kw)
    out = None
    if args.channel:
        ch = Resolver(c).channel_id(args.channel)
        for name, val in (("desktop", args.desktop), ("mobile", args.mobile)):
            if val:
                out = setn(**{"global": False, "name": name, "value": val, "channel_id": ch})
        if args.muted is not None:
            out = setn(**{"global": False, "name": "muted", "value": "true" if args.muted else "false", "channel_id": ch})
    else:
        for name, val in (("global_desktop", args.desktop), ("global_mobile", args.mobile),
                          ("global_keywords", args.keywords)):
            if val is not None:
                out = setn(**{"global": True, "name": name, "value": val})
    prefs = (out or {}).get("all_notifications_prefs") or json.loads(c.call("users.prefs.get")["prefs"]["all_notifications_prefs"])
    if _js(args):
        return prefs
    g = prefs.get("global", {})
    R = Resolver(c)
    lines = [f"global: desktop={g.get('global_desktop')} mobile={g.get('global_mobile')} "
             f"keywords={g.get('global_keywords') or '-'} threads={g.get('threads_everything')}"]
    for ch, v in (prefs.get("channels") or {}).items():
        name = R.load_channels().get(ch, {}).get("name") or ch
        lines.append(f"#{name}: " + " ".join(f"{k}={v2}" for k, v2 in v.items()))
    return "\n".join(lines)


# Set with users.profile.set; everything else (title, pronunciation, start date, custom fields) lives in profile
# sections, which the client edits with users.profile.setSections (users.profile.set silently ignores fields whose
# write permission is UI-only, like Title).
BASIC = {"display_name", "first_name", "last_name", "real_name", "phone", "pronouns"}


def _sections(c, uid):
    data = c.call("users.profile.getSections", user=uid)["result"]["data"]["user"]["profileSections"]
    return [(s["sectionId"], e) for s in data for e in s.get("profileElements", [])]


def _el_value(e) -> str:
    t = e.get("__typename", "")
    if t == "ProfileTextElement":
        return e.get("text") or ""
    if t == "ProfileDateElement":
        return e.get("date") or ""
    if t == "ProfileLinkElement":
        return e.get("uri") or e.get("text") or ""
    if t == "ProfileLongTextElement":
        from .reminders import plain
        b = e.get("blocks")
        return plain(json.loads(b) if isinstance(b, str) and b.startswith("[") else b) if b else ""
    if t == "ProfileFileElement":
        return e.get("fileId") or ""
    if t == "ProfilePersonElement":
        return ", ".join(p.get("id", "") for p in e.get("persons") or [])
    return json.dumps({k: v for k, v in e.items() if k not in ("id", "permissions")}, ensure_ascii=False)[:80]


def _profile_show(c, args):
    uid = Resolver(c).user_id(args.user) if getattr(args, "user", None) else c.call("auth.test")["user_id"]
    prof = c.call("users.profile.get", user=uid)["profile"]
    els = _sections(c, uid)
    if _js(args):
        return {"profile": prof, "sections": els}
    lines = [f"{prof.get('real_name')} ({prof.get('display_name') or '-'})"]
    for k in ("pronouns", "phone"):
        if prof.get(k):
            lines.append(f"  {k}: {prof[k]}")
    lines.append(f"  status: {_status_line(prof)}")
    for _, e in els:
        if not e.get("isHidden"):
            lines.append(f"  {e['label']}: {_el_value(e) or '-'}   [{e['elementKey']}]")
    return "\n".join(lines)


def _el_payload(e, v) -> dict:
    t = e.get("__typename", "")
    if v == "":  # clearing: the client sends the element's value key as null
        key = {"ProfileTextElement": "text", "ProfileDateElement": "date", "ProfileLinkElement": "link",
               "ProfileLongTextElement": "long_text"}.get(t)
        if key:
            return {key: None}
    if t == "ProfileTextElement":
        return {"text": {"text": v}}
    if t == "ProfileDateElement":
        return {"date": {"date": v}}
    if t == "ProfileLinkElement":
        return {"link": {"uri": v}}
    if t == "ProfileLongTextElement":
        from .reminders import rich
        return {"long_text": {"blocks": rich(v)}}
    raise SystemExit(f"slk can't set {e['label']!r} ({t}); edit it in Slack")


def _profile_set(c, args):
    uid = c.call("auth.test")["user_id"]
    els = None
    basic, by_section = {}, {}
    for kv in args.fields:
        k, sep, v = kv.partition("=")
        if not sep:
            raise SystemExit(f"need FIELD=VALUE, got {kv!r}")
        if k in BASIC:
            basic[k] = v
            continue
        els = els if els is not None else _sections(c, uid)
        hit = next(((sid, e) for sid, e in els if k.lower() in (e["elementKey"].lower(), e["label"].lower())
                    or k in (e["elementId"], e.get("legacyFieldId"))), None)
        if not hit:
            raise SystemExit(f"No profile field {k!r}; basic: {', '.join(sorted(BASIC))}; others: "
                             + ", ".join(f"{e['elementKey']} ({e['label']})" for _, e in els))
        sid, e = hit
        if not (e.get("permissions") or {}).get("ui"):
            raise SystemExit(f"{e['label']!r} is managed by the workspace and can't be edited")
        by_section.setdefault(sid, []).append({"element_id": e["elementId"], **_el_payload(e, v)})
    out = {}
    if basic:
        out["profile"] = c.call("users.profile.set", profile=basic)
    for sid, elements in by_section.items():
        out[sid] = c.call("users.profile.setSections", user=uid, section=sid, elements=elements)
    return out if _js(args) else "updated: " + ", ".join(a.partition("=")[0] for a in args.fields)


def _photo(c, args):
    if args.remove:
        out = c.call("users.deletePhoto")
        return out if _js(args) else "photo removed"
    if not args.image:
        raise SystemExit("give an image file, or --remove")
    path = os.path.expanduser(args.image)
    ctype = mimetypes.guess_type(path)[0] or "image/jpeg"
    out = c.call("users.setPhoto", files={"image": (os.path.basename(path), open(path, "rb").read(), ctype)})
    return out if _js(args) else "photo updated"
