"""Canvases: list, create (standalone or as a channel tab), read as markdown, edit, share, access, tab, delete.

The public canvases.* methods refuse the browser token (not_allowed_token_type). The web client creates canvases
with files.createCanvas (which takes the content as `markdown`), adds channel tabs with conversations.addTab,
shares with files.share / files.unshare, opens a canvas to the workspace with
files.enableCrossWorkspaceLinkSharing, and deletes with files.delete. Editing an existing canvas goes through
Quip's binary sync protocol (/canvas/-/edit-document with Automerge changes), which slk does not speak, so
`canvas edit` drives the canvas editor of the real web client in a headless Chrome (slk/canvas_editor.py)."""
import argparse, html, re, sys
from html.parser import HTMLParser
from ..resolve import Resolver


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("canvas", help="canvases: list, create, read (markdown), edit, share, unshare, access, tab, delete",
                       description="Canvases.")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "list", "canvases you can see, newest first", "slk canvas list\n  slk canvas list --channel '#proj' -n 50")
    p.add_argument("--channel", help="only canvases shared in this channel")
    p.add_argument("--mine", action="store_true", help="only canvases you created")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.set_defaults(func=_list)

    p = _p(s, "create", "create a canvas from markdown, optionally as a channel tab",
           "slk canvas create 'Plan' --markdown '## Goals\\n- ship it'\n"
           "  slk canvas create 'Notes' --file notes.md --tab '#proj'     # adds it as a tab in #proj\n"
           "  cat notes.md | slk canvas create 'Notes' --file -")
    p.add_argument("title")
    p.add_argument("--markdown", "-m", help="content as markdown (headings, lists, checklists, tables, links)")
    p.add_argument("--file", "-f", help="read the markdown from a file ('-' for stdin)")
    p.add_argument("--tab", metavar="CHANNEL", help="add the canvas as a tab in this channel")
    p.add_argument("--share", metavar="CHANNEL", action="append", help="also share it in a channel (posts a message)")
    p.set_defaults(func=_create)

    p = _p(s, "read", "a canvas's content as markdown (or --html)",
           "slk canvas read F0123ABCD\n  slk canvas read https://x.slack.com/docs/T0../F0.. --html")
    p.add_argument("canvas", help="file id or canvas URL")
    p.add_argument("--html", action="store_true", help="print the raw HTML Slack renders")
    p.set_defaults(func=_read)

    p = _p(s, "edit", "edit a canvas: append, replace a section, find and replace, or replace everything",
           "slk canvas edit F0123ABCD --append '## Update\\n- shipped it'\n"
           "  slk canvas edit F0123ABCD --replace-section 'Goals' --with '- ship it\\n- [ ] test it'\n"
           "  slk canvas edit F0123ABCD --find 'Q3' --replace 'Q4'\n"
           "  slk canvas edit F0123ABCD --set - < plan.md        # '-' reads the markdown from stdin")
    p.add_argument("canvas", help="file id or canvas URL")
    op = p.add_mutually_exclusive_group(required=True)
    op.add_argument("--append", metavar="MARKDOWN", help="add markdown at the end")
    op.add_argument("--replace-section", metavar="HEADING",
                    help="replace what is under this heading (up to the next heading of the same or higher level); "
                         "the heading stays")
    op.add_argument("--find", metavar="TEXT", help="replace every occurrence of TEXT (within one paragraph, list "
                                                    "item or cell; the replacement is plain text)")
    op.add_argument("--set", metavar="MARKDOWN", help="replace everything below the title")
    p.add_argument("--with", dest="with_", metavar="MARKDOWN", help="new content for --replace-section ('' empties it)")
    p.add_argument("--replace", metavar="TEXT", help="replacement for --find ('' deletes)")
    p.add_argument("--quiet", "-q", action="store_true", help="print only a one-line result, not the new content")
    p.set_defaults(func=_edit)

    p = _p(s, "share", "share a canvas in a channel or DM (posts it there; members get edit access)",
           "slk canvas share F0123ABCD '#proj'\n  slk canvas share F0123ABCD @alice")
    p.add_argument("canvas")
    p.add_argument("channel")
    p.set_defaults(func=_share)

    p = _p(s, "unshare", "remove a canvas from a channel", "slk canvas unshare F0123ABCD '#proj'")
    p.add_argument("canvas")
    p.add_argument("channel")
    p.set_defaults(func=_unshare)

    p = _p(s, "access", "who can see a canvas; --link-access sets access for everyone in the workspace with the link",
           "slk canvas access F0123ABCD\n  slk canvas access F0123ABCD --link-access read\n"
           "  slk canvas access F0123ABCD --link-access none")
    p.add_argument("canvas")
    p.add_argument("--link-access", choices=["read", "comment", "write", "none"],
                   help="access for everyone in the workspace who has the link")
    p.set_defaults(func=_access)

    p = _p(s, "tab", "add an existing canvas as a channel tab (or --remove it)",
           "slk canvas tab F0123ABCD '#proj'\n  slk canvas tab F0123ABCD '#proj' --remove")
    p.add_argument("canvas")
    p.add_argument("channel")
    p.add_argument("--read-only", action="store_true", help="channel members can only read it")
    p.add_argument("--remove", action="store_true", help="remove the tab instead (the canvas stays)")
    p.set_defaults(func=_tab)

    p = _p(s, "delete", "delete a canvas", "slk canvas delete F0123ABCD")
    p.add_argument("canvas")
    p.set_defaults(func=_delete)


def canvas_id(ref: str) -> str:
    m = re.search(r"\b(F[A-Z0-9]{8,})\b", ref)
    if not m:
        raise SystemExit(f"Not a canvas id or URL: {ref!r}")
    return m.group(1)


def _json(args):
    return getattr(args, "json", False)


def _list(c, args):
    params = {"types": "canvases", "count": min(args.limit, 100)}
    if args.channel:
        params["channel"] = Resolver(c).channel_id(args.channel)
    if args.mine:
        params["user"] = c.team.get("user_id") or c.call("auth.test")["user_id"]
    out = c.call("files.list", **params)
    files = sorted(out.get("files", []), key=lambda f: f.get("updated") or f["created"], reverse=True)[:args.limit]
    if _json(args):
        return out
    if not files:
        return "No canvases."
    from datetime import datetime
    return "\n".join(f"{f['id']}  {datetime.fromtimestamp(f.get('updated') or f['created']).strftime('%Y-%m-%d %H:%M')}"
                     f"  {f.get('title') or f.get('name')}  {f.get('permalink', '')}" for f in files)


def _read_markdown(args) -> str:
    if args.file:
        return sys.stdin.read() if args.file == "-" else open(args.file).read()
    return (args.markdown or "").replace("\\n", "\n")


def _create(c, args):
    R = Resolver(c)
    md = _read_markdown(args)
    out = c.call("files.createCanvas", title=args.title, markdown=md or None)
    fid = out["file_id"]
    notes = []
    if args.tab:
        ch = R.channel_id(args.tab)
        out["tab"] = c.call("conversations.addTab", channel_id=ch, type="canvas",
                            data={"file_id": fid, "access_level": "write"})
        notes.append(f"added as a tab in {args.tab}")
    for ch in args.share or []:
        out.setdefault("shares", []).append(c.call("files.share", file=fid, channel=R.channel_id(ch)))
        notes.append(f"shared in {ch}")
    if _json(args):
        return out
    link = c.call("files.info", file=fid)["file"].get("permalink", "")
    return f"created canvas {fid} {args.title!r} {link}" + ("; " + ", ".join(notes) if notes else "")


def canvas_html(c, fid: str) -> tuple[dict, str]:
    f = c.call("files.info", file=fid)["file"]
    if f.get("filetype") != "quip":
        raise SystemExit(f"{fid} is a {f.get('pretty_type') or f.get('filetype')}, not a canvas")
    return f, c.get(f["url_private"]).decode("utf-8", "replace")


def _read(c, args):
    f, body = canvas_html(c, canvas_id(args.canvas))
    if _json(args):
        return {"file": f, "html": body, "markdown": html_to_markdown(body)}
    return body if args.html else html_to_markdown(body)


def _md_arg(v: str) -> str:
    return sys.stdin.read() if v == "-" else v.replace("\\n", "\n")


def _edit(c, args):
    from .. import canvas_editor
    fid = canvas_id(args.canvas)
    read = lambda: html_to_markdown(canvas_html(c, fid)[1])
    if args.append is not None:
        op, a = "append", (_md_arg(args.append),)
    elif args.set is not None:
        op, a = "set", (_md_arg(args.set),)
    elif args.replace_section is not None:
        if args.with_ is None:
            raise SystemExit("--replace-section needs --with MARKDOWN")
        op, a = "replace_section", (args.replace_section, _md_arg(args.with_))
    else:
        if args.replace is None:
            raise SystemExit("--find needs --replace TEXT")
        if not args.find:
            raise SystemExit("--find needs some text")
        op, a = "find_replace", (args.find, args.replace)
    before = read()
    result, synced = canvas_editor.edit(c.team_id, fid, op, a, server_html=lambda: canvas_html(c, fid)[1])
    if op == "find_replace" and result == 0:
        raise SystemExit(f"{args.find!r} is not in the canvas; nothing changed")
    after = read()
    if not synced:
        print("warning: after 90 s Slack still did not serve all of the editor's text; some of the change may be "
              "missing; read the canvas again to check", file=sys.stderr)
    note = f"replaced {result} occurrence{'s' * (result != 1)}" if op == "find_replace" else op.replace("_", " ") + " done"
    if _json(args):
        return {"file_id": fid, "operation": op, "replaced": result if op == "find_replace" else None,
                "markdown_before": before, "markdown": after}
    return f"{note}; {fid} now reads:\n\n{after}" if not args.quiet else f"{note} ({fid})"


def _share(c, args):
    out = c.call("files.share", file=canvas_id(args.canvas), channel=Resolver(c).channel_id(args.channel))
    return out if _json(args) else f"shared in {args.channel} (message {out.get('file_msg_ts')})"


def _unshare(c, args):
    out = c.call("files.unshare", file=canvas_id(args.canvas), channel=Resolver(c).channel_id(args.channel))
    return out if _json(args) else f"removed from {args.channel}"


def _access(c, args):
    fid = canvas_id(args.canvas)
    if args.link_access:
        if args.link_access == "none":
            c.call("files.disableCrossWorkspaceLinkSharing", file_id=fid, entity_id=c.team_id, entity_type="workspace")
        else:
            c.call("files.enableCrossWorkspaceLinkSharing", file_id=fid, entity_id=c.team_id, entity_type="workspace",
                   access_level=args.link_access)
    f = c.call("files.info", file=fid)["file"]
    shares = c.call("files.getShares", file_id=fid)
    if _json(args):
        return {"file": {k: f.get(k) for k in ("id", "title", "access", "org_or_workspace_access", "editors",
                                               "dm_mpdm_users_with_file_access", "channels", "groups", "ims")},
                "shares": shares}
    R = Resolver(c)
    lines = [f"{f.get('title')} ({fid})", f"  workspace with the link: {f.get('org_or_workspace_access') or 'none'}"]
    for key, label in (("conversation_shares", "shared in"), ("tab_shares", "tab in")):
        for kind in ("public", "private"):
            for ch, items in ((shares.get(key) or {}).get("shares", {}).get(kind) or {}).items():
                lines.append(f"  {label} #{items[0].get('channel_name') or ch}: {items[0].get('access')}")
    for u in f.get("dm_mpdm_users_with_file_access") or []:
        lines.append(f"  {R.user_name(u['user_id'])}: {u.get('access')}")
    return "\n".join(lines)


def _tab(c, args):
    fid, ch = canvas_id(args.canvas), Resolver(c).channel_id(args.channel)
    if args.remove:
        info = c.call("conversations.info", channel=ch)["channel"]
        tabs = [t for t in (info.get("properties") or {}).get("tabs", [])
                if t.get("type") == "canvas" and (t.get("data") or {}).get("file_id") == fid]
        if not tabs:
            raise SystemExit(f"{fid} is not a tab in {args.channel}")
        out = c.call("conversations.removeTab", channel_id=ch, id=tabs[0]["id"])
        return out if _json(args) else f"removed the tab from {args.channel}"
    out = c.call("conversations.addTab", channel_id=ch, type="canvas",
                 data={"file_id": fid, "access_level": "read" if args.read_only else "write"})
    return out if _json(args) else f"added {fid} as a tab in {args.channel}"


def _delete(c, args):
    out = c.call("files.delete", file=canvas_id(args.canvas))
    return out if _json(args) else "deleted"


# ---------- canvas HTML -> markdown ----------

class _MD(HTMLParser):
    """Turns the HTML Slack serves for a canvas into markdown. Lists come as <div data-section-style=5|6|7>
    (bullet, numbered, checklist) around nested <ul>; checked items carry class='checked'."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf = [], ""
        self.list_style, self.depth, self.counters = [], 0, []
        self.href, self.in_table, self.row, self.rows, self.cell = None, False, [], [], None
        self.quote, self.pre = False, False
        self.control, self.mention = 0, None   # inside <control>: a mention is an <a> without href holding @U… or #C…

    def _flush_block(self, prefix=""):
        text = self.buf.strip()
        self.buf = ""
        if self.cell is not None:
            self.cell += text
            return
        if text or prefix:
            self.out.append(prefix + text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div" and a.get("data-section-style"):
            self.list_style.append(a["data-section-style"])
        elif tag == "ul":
            self.depth += 1
            self.counters.append(0)
        elif tag == "li":
            self.buf = ""
            self.li_checked = "checked" in (a.get("class") or "")
        elif tag in ("b", "strong"):
            self.buf += "**"
        elif tag in ("i", "em"):
            self.buf += "_"
        elif tag in ("del", "s", "strike"):
            self.buf += "~~"
        elif tag == "code":
            self.buf += "`"
        elif tag == "a" and self.control and not a.get("href"):
            self.mention = ""
        elif tag in ("a", "lnk"):
            self.href = a.get("href")
            self.buf += "["
        elif tag == "p" and "prettyprint" in (a.get("class") or ""):
            self.pre = True
        elif tag == "blockquote":
            self.quote = True
        elif tag == "table":
            self.in_table, self.rows = True, []
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = ""
        elif tag == "br" and self.cell is None and not self.depth:
            self.buf += "\n"
        elif tag == "control":
            self.control += 1
        elif tag == "img" and "data-is-slack" not in a:   # an emoji's :name: follows as text; other images show their alt
            self.buf += a.get("alt") or ""

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3"):
            self._flush_block("#" * int(tag[1]) + " ")
            self.out.append("")
        elif tag == "p":
            if self.cell is not None:
                self.cell += self.buf.strip()
                self.buf = ""
            elif self.pre:
                self.out.append("```\n" + self.buf + "\n```\n")
                self.buf, self.pre = "", False
            else:
                self._flush_block("> " if self.quote else "")
                self.out.append("")
        elif tag == "li":
            style = self.list_style[-1] if self.list_style else "5"
            self.counters[-1] += 1
            indent = "  " * (self.depth - 1)
            mark = {"6": f"{self.counters[-1]}.", "7": "- [x]" if self.li_checked else "- [ ]"}.get(style, "-")
            self.out.append(f"{indent}{mark} {self.buf.strip()}")
            self.buf = ""
        elif tag == "ul":
            self.depth -= 1
            self.counters.pop()
        elif tag == "div" and self.list_style and not self.depth:
            self.list_style.pop()
            self.out.append("")
        elif tag in ("b", "strong"):
            self.buf += "**"
        elif tag in ("i", "em"):
            self.buf += "_"
        elif tag in ("del", "s", "strike"):
            self.buf += "~~"
        elif tag == "code":
            self.buf += "`"
        elif tag == "control":
            self.control = max(0, self.control - 1)
        elif tag == "a" and self.mention is not None:
            self.buf += f"![]({self.mention})"   # canvas markdown for a person or channel mention
            self.mention = None
        elif tag in ("a", "lnk"):
            self.buf += f"]({self.href})" if self.href else "]"
            self.href = None
        elif tag == "blockquote":
            self.quote = False
        elif tag in ("td", "th"):
            self.row.append((self.cell or "").replace("|", "\\|"))
            self.cell = None
        elif tag == "tr":
            self.rows.append(self.row)
        elif tag == "table":
            if self.rows:
                w = max(len(r) for r in self.rows)
                rows = [r + [""] * (w - len(r)) for r in self.rows]
                self.out.append("| " + " | ".join(rows[0]) + " |")
                self.out.append("|" + "---|" * w)
                self.out.extend("| " + " | ".join(r) + " |" for r in rows[1:])
                self.out.append("")
            self.in_table = False

    def handle_data(self, data):
        if self.mention is not None:
            self.mention += data
            return
        if self.cell is not None and not self.buf and data.strip() == "":
            return
        self.buf += data


def html_to_markdown(body: str) -> str:
    p = _MD()
    p.feed(body)
    p.close()
    if p.buf.strip():
        p.out.append(p.buf.strip())
    text = "\n".join(p.out)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(text)).strip() + "\n"
