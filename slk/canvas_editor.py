"""Edit a canvas by driving the canvas editor of the real Slack web client.

The public canvases.edit refuses the browser token, and the web client saves edits through Quip's binary sync
protocol (/canvas/-/edit-document), so slk opens the canvas in a headless Chrome (slk/webclient.py), selects
with the DOM selection, deletes with Backspace and inserts markdown as a plain-text paste, which the editor
converts the same way it does when a person pastes markdown (headings, lists, checklists, tables, links, bold).
The canvas title is its first heading; edits keep it.
"""
import json, re, time
from html.parser import HTMLParser
from pathlib import Path
from . import webclient

JS = (Path(__file__).parent / "canvas_editor.js").read_text()
KEYS = {"Enter": (13, "\r"), "Backspace": (8, ""), "Escape": (27, "")}


class Editor:
    def __init__(self, page):
        self.page = page

    def js(self, fn: str, *args):
        return self.page.call(f"window.__slkCanvas.{fn}", *args)

    def key(self, name: str, times: int = 1):
        code, text = KEYS[name]
        for _ in range(times):
            down = {"type": "keyDown" if text else "rawKeyDown", "key": name, "code": name,
                    "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
            if text:
                down.update(text=text, unmodifiedText=text)
            self.page.send("Input.dispatchKeyEvent", down)
            self.page.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": name, "code": name,
                                                      "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code})
        time.sleep(0.3)

    def settle(self):
        time.sleep(0.4)   # the editor picks up the DOM selection on selectionchange

    def open(self, team_id: str, fid: str):
        if not webclient.open_in_client(self.page, team_id, f"unified-files/doc/{fid}",
                                        "!!document.querySelector('article.document-content .section')", 45):
            raise SystemExit(f"the Slack client did not open canvas {fid}")
        self.page.eval(JS)
        if not webclient.wait(self.page, "window.__slkCanvas.ready() || window.__slkCanvas.readOnly()", 30):
            raise SystemExit("the canvas editor did not load")
        if self.js("readOnly"):
            raise SystemExit(f"you can read canvas {fid} but not edit it")
        time.sleep(1)

    def outline(self) -> list[dict]:
        return self.js("outline")

    def body_start(self) -> int:
        """Index of the block the body starts after: the title heading, or -1 when there is none."""
        o = self.outline()
        return 0 if o and o[0]["style"] == "48" else -1

    def insert_after(self, i: int, md: str):
        """Insert markdown as new blocks after block i (or at the start of an empty document when i is -1)."""
        if i >= 0:
            self.js("caretEnd", i)
            self.settle()
            if self.js("isObject", i):
                self.key("Escape", 2)   # from the cell to the cell, then to the whole table; Enter then adds a paragraph after it
            self.key("Enter")
            for _ in range(3):   # Enter in a list makes a new item; Enter on the empty item leaves the list
                if not self.js("inList"):
                    break
                self.key("Enter")
        self.js("paste", paste_text(md))
        time.sleep(1)

    def delete_after(self, i: int, j: int):
        """Delete everything from the end of block i to the end of block j."""
        self.js("selectAfter", i, j)
        self.settle()
        self.key("Backspace")

    # ---------- operations ----------
    def append(self, md: str):
        self.insert_after(len(self.outline()) - 1, md)

    def set(self, md: str):
        start, n = self.body_start(), len(self.outline())
        if n - 1 > start:
            self.delete_after(start, n - 1)
        self.insert_after(start, md) if start >= 0 else self.js("paste", paste_text(md))

    def replace_section(self, heading: str, md: str):
        s = self.js("section", re.sub(r"^#+\s*", "", heading))
        if s.get("error"):
            raise SystemExit(s["error"] + (f"; headings: {s['headings']}" if s.get("headings") else ""))
        if s["last"] > s["heading"]:
            self.delete_after(s["heading"], s["last"])
        if md.strip():
            self.insert_after(s["heading"], md)

    def find_replace(self, find: str, repl: str) -> int:
        n = self.js("count", find)
        for k in reversed(range(n)):   # from the last, so earlier matches keep their place
            for attempt in range(3):
                m = self.js("selectMatch", find, k)
                want = m["text"][:m["at"]] + repl + m["text"][m["at"] + len(find):]
                self.settle()
                if repl:
                    self.page.send("Input.insertText", {"text": repl})
                else:
                    self.key("Backspace")
                now = webclient.wait(self.page, f"(t => t === {json.dumps(want)} ? 'done' : t === {json.dumps(m['text'])} "
                                                f"? '' : 'other')(window.__slkCanvas.targetText())", 5, 0.25)
                if now == "done":
                    break
                if now == "other":
                    raise SystemExit(f"replacing occurrence {k + 1} of {n} gave unexpected text; stopped")
            else:
                raise SystemExit(f"the editor did not take replacement {k + 1} of {n}; stopped")
        return n


def paste_text(md: str) -> str:
    """The editor turns each pasted line into a block, so blank lines would become empty paragraphs.
    Drop them, except inside fenced code."""
    out, fence = [], False
    # Canvas markdown writes a mention as ![](@U123) or ![](#C123); pasted, the editor only takes <@U123> and <#C123>.
    md = re.sub(r"!\[\]\(([@#][A-Z0-9]+)\)", r"<\1>", md)
    for line in md.replace("\r\n", "\n").split("\n"):
        if line.lstrip().startswith("```"):
            fence = not fence
        if line.strip() or fence:
            out.append(line)
    return "\n".join(out)


def signature(text: str) -> str:
    """Letters and digits only, so the editor's text and Slack's HTML compare despite markup and list marks."""
    return "".join(ch for ch in text if ch.isalnum())


class _Text(HTMLParser):
    """The text of Slack's canvas HTML without its inline controls (mentions, emoji): Slack serves a mention as
    the person's id and the editor shows the name, so they are left out of both sides of the comparison."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.control = [], 0

    def handle_starttag(self, tag, attrs):
        if tag == "control":
            self.control += 1

    def handle_endtag(self, tag):
        if tag == "control" and self.control:
            self.control -= 1

    def handle_data(self, data):
        if not self.control:
            self.parts.append(data)


def html_text(body: str) -> str:
    p = _Text()
    p.feed(body)
    return "".join(p.parts)


def edit(team_id: str, fid: str, op: str, args: tuple, server_html, timeout: float = 90):
    """Run one operation on the canvas, then keep the editor open until Slack serves the same text the editor
    shows: the editor syncs in batches over several seconds and closing early loses changes.
    Returns (operation result, whether the server caught up)."""
    with webclient.session(team=team_id) as page:
        ed = Editor(page)
        ed.open(team_id, fid)
        result = getattr(ed, op)(*args)
        if result == 0:
            return result, True
        time.sleep(1)
        end = time.time() + timeout
        while True:
            want = signature(ed.js("leafText"))
            if signature(html_text(server_html())) == want:
                time.sleep(1)
                return result, True
            if time.time() > end:
                return result, False
            time.sleep(2)
