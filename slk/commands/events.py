"""Live events through the web client's websocket (client.getWebSocketURL -> wss-primary.slack.com with the
same query the web client builds), printed as they arrive. Stdlib-only websocket client."""
import base64, json, os, socket, ssl, struct, sys, time, urllib.parse
from ..auth import cookie_header as _cookie_header
from ..resolve import Resolver
from .read import parser, local, chan_name, text, author, who

SHOWN = {"message", "reaction_added", "reaction_removed", "channel_marked", "im_marked", "group_marked",
         "member_joined_channel", "member_left_channel", "pin_added", "pin_removed", "file_shared",
         "user_typing", "channel_created", "channel_rename", "channel_archive", "channel_unarchive", "thread_marked",
         "update_thread_state", "dnd_updated_user", "presence_change", "user_huddle_changed", "sh_room_join",
         "sh_room_leave", "sh_room_update"}
QUIET = {"user_typing", "presence_change", "channel_marked", "im_marked", "group_marked", "thread_marked",
         "update_thread_state", "dnd_updated_user", "user_huddle_changed", "sh_room_update"}


def register(sub):
    p = parser(sub, "tail", "print new messages, edits, reactions and other events live as they arrive",
               "slk tail\n  slk tail --channel '#general' --channel @alice\n  slk tail --all-events --json | jq .type\n"
               "  slk tail --for 60 --count 5")
    p.add_argument("--channel", action="append", help="only these conversations (repeatable)")
    p.add_argument("--all-events", action="store_true", help="also typing, presence, read markers and every other event")
    p.add_argument("--for", dest="seconds", type=float, help="stop after this many seconds")
    p.add_argument("--count", type=int, help="stop after this many printed events")
    p.set_defaults(func=_tail)


# ---------- minimal websocket (RFC 6455) ----------

class WS:
    def __init__(self, url, headers):
        u = urllib.parse.urlsplit(url)
        raw = socket.create_connection((u.hostname, u.port or 443), timeout=30)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {u.path or '/'}?{u.query} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
               + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake: connection closed")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        status = head.split(b"\r\n")[0].decode()
        if " 101 " not in status:
            raise ConnectionError(f"websocket handshake refused: {status}")

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, data: str, opcode=1):
        payload = data.encode() if isinstance(data, str) else data
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 \
            else bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self):
        """Next text message, or None on timeout. Answers pings; raises ConnectionError on close."""
        msg, first_op = b"", None
        while True:
            try:
                b1, b2 = self._read(2)
            except socket.timeout:
                if msg:
                    continue
                return None
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 9:
                self.send(data, opcode=10)
                continue
            if op == 10:
                continue
            if op == 8:
                code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else None
                raise ConnectionError(f"websocket closed by Slack (code {code}) {data[2:].decode(errors='replace')}")
            if op in (1, 2):
                first_op = op
            msg += data
            if fin:
                return msg.decode(errors="replace") if first_op == 1 else msg

    def close(self):
        try:
            self.send(struct.pack(">H", 1000), opcode=8)
            self.sock.close()
        except OSError:
            pass


def socket_url(c):
    """The URL the web client opens: getWebSocketURL's primary URL plus token and the flannel params."""
    info = c.call("client.getWebSocketURL")
    q = {"token": c.team["token"], "sync_desync": "1", "slack_client": "desktop", "start_args": "?agent=client",
         "no_query_on_subscribe": "1", "flannel": "3", "lazy_channels": "1", "batch_presence_aware": "1"}
    if info.get("routing_context"):
        q["gateway_server"] = info["routing_context"]
    return info["primary_websocket_url"].rstrip("/") + "/?" + urllib.parse.urlencode(q)


def connect(c):
    return WS(socket_url(c), {"Origin": "https://app.slack.com", "Cookie": _cookie_header(c.session),
                              "User-Agent": c.session.get("user_agent", "Mozilla/5.0")})


# ---------- tail ----------

def describe(R, e) -> str | None:
    t = e.get("type")
    ch = e.get("channel") or (e.get("item") or {}).get("channel")
    if isinstance(ch, dict):
        ch = ch.get("id")
    where = ""
    if ch:
        nm = chan_name(R, ch)
        where = nm if nm.startswith("@") else "#" + nm
    ts = e.get("event_ts") or e.get("ts") or str(time.time())
    when = local(ts, "%H:%M:%S")
    if t == "message":
        st = e.get("subtype")
        if st == "message_changed":
            m = e.get("message", {})
            if m.get("text") == (e.get("previous_message") or {}).get("text"):
                return None  # thread/reply metadata updates, not an edit
            return f"{when}  {where}  {author(R, m)} edited [{m.get('ts')}]: {text(R, m.get('text') or '')}"
        if st == "message_deleted":
            return f"{when}  {where}  message deleted [{e.get('deleted_ts')}]"
        if st == "message_replied":
            return None
        thread = f" (thread {e['thread_ts']})" if e.get("thread_ts") and e.get("thread_ts") != e.get("ts") else ""
        files = "".join(f"  [file: {f.get('name')} {f.get('id')}]" for f in e.get("files", []))
        return f"{when}  {where}{thread}  {author(R, e)}: {text(R, e.get('text') or '')}{files}  [{e.get('ts')}]"
    if t in ("reaction_added", "reaction_removed"):
        verb = "reacted" if t == "reaction_added" else "removed reaction"
        return f"{when}  {where}  {who(R, e.get('user'))} {verb} :{e.get('reaction')}: on [{(e.get('item') or {}).get('ts')}]"
    if t in ("member_joined_channel", "member_left_channel"):
        return f"{when}  {where}  {who(R, e.get('user'))} {'joined' if t.endswith('joined_channel') else 'left'}"
    if t in ("pin_added", "pin_removed"):
        return f"{when}  {where}  {who(R, e.get('user'))} {'pinned' if t == 'pin_added' else 'unpinned'} a message"
    if t == "user_typing":
        return f"{when}  {where}  {who(R, e.get('user'))} is typing…"
    if t == "presence_change":
        return f"{when}  {who(R, e.get('user'))} is {e.get('presence')}"
    return f"{when}  {t} {where}".rstrip()


def _tail(c, args):
    R = Resolver(c)
    js = getattr(args, "json", False)
    only = {R.channel_id(x) for x in args.channel} if args.channel else None
    stop_at = time.time() + args.seconds if args.seconds else None
    printed, ping_id, backoff = 0, 0, 1
    while True:
        try:
            ws = connect(c)
            ws.sock.settimeout(5)
            backoff = 1
            last_ping = time.time()
            print(f"connected, listening{' to ' + ', '.join(sorted(only)) if only else ''} (Ctrl-C to stop)",
                  file=sys.stderr, flush=True)
            while True:
                if stop_at and time.time() > stop_at:
                    ws.close()
                    return None
                if time.time() - last_ping > 25:
                    ping_id += 1
                    ws.send(json.dumps({"type": "ping", "id": ping_id}))
                    last_ping = time.time()
                raw = ws.recv()
                if raw is None:
                    continue
                e = json.loads(raw)
                t = e.get("type")
                if t in ("hello", "pong", "reconnect_url") or (not args.all_events and (t not in SHOWN or t in QUIET)):
                    if t == "goodbye":
                        raise ConnectionError("Slack asked to reconnect (goodbye)")
                    continue
                ch = e.get("channel") or (e.get("item") or {}).get("channel")
                if only and (isinstance(ch, dict) and ch.get("id") or ch) not in only:
                    continue
                line = json.dumps(e, ensure_ascii=False) if js else describe(R, e)
                if line:
                    print(line, flush=True)
                    printed += 1
                if args.count and printed >= args.count:
                    ws.close()
                    return None
        except KeyboardInterrupt:
            return None
        except (ConnectionError, OSError) as err:
            if stop_at and time.time() > stop_at:
                return None
            print(f"disconnected ({err}); reconnecting in {backoff}s", file=sys.stderr, flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
