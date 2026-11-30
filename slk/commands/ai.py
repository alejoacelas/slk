"""Slack AI: channel recaps, thread summaries and search answers. The methods only start the job and return an id;
the text streams back over the web client's websocket (ai_summary_tokens_added, then ai_summary_completed), so each
command opens the websocket first and waits for the completed event."""
import argparse, json, re, time, uuid
from ..resolve import Resolver


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output (the completed event)")
    p.add_argument("--timeout", type=float, default=120, help="seconds to wait for the answer (default 120)")
    return p


def register(sub):
    g = sub.add_parser("ai", help="Slack AI: summarize a channel or thread, ask a question over your messages")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "summarize", "summarize a channel: unread messages (default), the last day, week, or everything",
           "slk ai summarize '#proj'\n  slk ai summarize '#proj' --range week")
    p.add_argument("channel")
    p.add_argument("--range", choices=["unreads", "day", "week", "all"], default="unreads")
    p.set_defaults(func=_summarize)

    p = _p(s, "thread", "summarize a thread", "slk ai thread https://x.slack.com/archives/C0123/p1700000000123456\n"
                                             "  slk ai thread '#proj' 1700000000.123456")
    p.add_argument("ref", help="message permalink, or a channel followed by the thread ts")
    p.add_argument("ts", nargs="?")
    p.set_defaults(func=_thread)

    p = _p(s, "ask", "ask Slack AI a question answered from your workspace's messages and files (search answers; "
                     "some plans only allow a few per period)", "slk ai ask 'what did we decide about the offsite?'")
    p.add_argument("question")
    p.set_defaults(func=_ask)


def _wait(c, start, id_key, timeout):
    """Open the websocket, run start() (returns the job id), then wait for its ai_summary_completed event."""
    from .events import connect
    ws = connect(c)
    ws.sock.settimeout(3)
    try:
        sid = start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = ws.recv()
            if raw is None:
                continue
            e = json.loads(raw)
            if e.get("type") == "ai_summary_completed" and (e.get("summary") or {}).get("id") == sid:
                return e
        raise SystemExit(f"No answer within {timeout:.0f}s (job {sid}); try --timeout")
    finally:
        ws.close()


def render(blocks, R=None) -> str:
    """Rich-text blocks to plain text with bullets, numbered citations and their links at the end."""
    out, cites = [], []

    def inline(els):
        s = ""
        for e in els or []:
            t = e.get("type")
            if t == "text":
                txt = e.get("text", "")
                st = e.get("style") or {}
                s += f"**{txt}**" if st.get("bold") and txt.strip() else txt
            elif t == "link" and not re.fullmatch(r"\[\d+\]", (e.get("text") or "").strip()):
                s += e.get("text") or e.get("url", "")
            elif t in ("citation", "link"):
                cites.append(e.get("url", ""))
                s += f"[{len(cites)}]"
            elif t == "user":
                s += "@" + (R.user_name(e["user_id"]) if R else e["user_id"])
            elif t == "channel":
                s += "#" + e.get("channel_id", "")
            elif t == "emoji":
                s += f":{e.get('name')}:"
            elif e.get("elements"):
                s += inline(e["elements"])
        return s

    def block(b, depth=0):
        t = b.get("type")
        if t == "rich_text":
            for e in b.get("elements", []):
                block(e, depth)
        elif t == "rich_text_section":
            out.append(inline(b.get("elements")))
        elif t == "rich_text_list":
            ind = "  " * (b.get("indent") or 0)
            for i, item in enumerate(b.get("elements", []), 1):
                mark = f"{i}." if b.get("style") == "ordered" else "-"
                out.append(f"\n{ind}{mark} {inline(item.get('elements')).strip()}")
            out.append("\n")
        elif t == "rich_text_quote":
            out.append("> " + inline(b.get("elements")))
        elif t == "rich_text_preformatted":
            out.append("```\n" + inline(b.get("elements")) + "\n```")
        elif t == "section":
            out.append((b.get("text") or {}).get("text", ""))
        elif t == "header":
            out.append("## " + (b.get("text") or {}).get("text", ""))

    for b in blocks or []:
        block(b)
    text = re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()
    if cites:
        text += "\n\n" + "\n".join(f"[{i}] {u}" for i, u in enumerate(cites, 1))
    return text


def _show(c, e, args):
    if getattr(args, "json", False):
        return e
    sm = e.get("summary") or {}
    if sm.get("error"):
        return f"Slack AI: {sm['error']}"
    res = sm.get("result") or {}
    R = Resolver(c)
    parts = []
    if res.get("text"):
        parts.append(res["text"])
    if res.get("blocks"):
        parts.append(render(res["blocks"], R))
    for tp in res.get("topics") or []:
        topic = re.sub(r"<@(U[A-Z0-9]+)>", lambda m: "@" + R.user_name(m.group(1)), tp.get("topic") or "")
        parts.append((f"## {topic}\n\n" if topic else "") + render(tp.get("blocks"), R))
    return "\n\n".join(p for p in parts if p.strip()) or json.dumps(res, ensure_ascii=False)[:2000]


def _summarize(c, args):
    ch = Resolver(c).channel_id(args.channel)
    e = _wait(c, lambda: c.call("ai.alpha.summarize.channelUnreads", channel=ch,
                                channel_summary_type=args.range)["summary"]["id"], "id", args.timeout)
    return _show(c, e, args)


def _thread(c, args):
    m = re.search(r"/archives/([A-Z0-9]+)/p(\d{10})(\d{6})", args.ref)
    if m:
        ch, ts = m.group(1), f"{m.group(2)}.{m.group(3)}"
        tq = re.search(r"thread_ts=([\d.]+)", args.ref)
        ts = tq.group(1) if tq else ts
    else:
        if not args.ts:
            raise SystemExit("give a permalink, or a channel and the thread ts")
        ch, ts = Resolver(c).channel_id(args.ref), args.ts
    e = _wait(c, lambda: c.call("ai.alpha.summarize.thread", channel=ch, thread_ts=ts)["summary"]["id"], "id", args.timeout)
    return _show(c, e, args)


def _ask(c, args):
    def start():
        out = c.call("search.modules.ai", query=args.question, search_session_id=f"slk-{uuid.uuid4().hex[:16]}")
        if not out.get("search_summary_id"):
            raise SystemExit(f"Slack AI did not answer ({out.get('trigger_decision')}): it only answers queries it "
                             "judges to be questions it can answer, and only while your plan's AI quota lasts")
        return out["search_summary_id"]
    return _show(c, _wait(c, start, "id", args.timeout), args)
