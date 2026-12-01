"""huddles: list, start, join, leave, invite; play audio, speak, send video; record audio and video; listen; thread and notes.

Control (list, info, history, invite, thread, notes) is plain API calls. Media needs a real WebRTC client, so
`huddle join` starts a background headless Chrome that runs the Slack web client (see slk/media/NOTES.md); the
other media commands talk to that session until `huddle leave`.
"""
import json, os, re, subprocess, sys, time, urllib.request
from ..auth import cookie_header as _cookie_header
from pathlib import Path
from ..client import SlackError
from ..media import daemon as hd
from ..media.cdp import find_chrome

REPO = str(Path(__file__).resolve().parents[2])


# ---------- API helpers ----------
def edge(client, path: str, **body) -> dict:
    """POST to the edge cache API the web client uses for huddle state (huddles/list, huddles/info)."""
    req = urllib.request.Request(
        f"https://edgeapi.slack.com/cache/{client.team_id}/{path}",
        data=json.dumps({"token": client.team["token"], **body}).encode(),
        headers={"Cookie": _cookie_header(client.session), "Content-Type": "text/plain;charset=UTF-8",
                 "Origin": "https://app.slack.com", "User-Agent": client.session.get("user_agent", "Mozilla/5.0")})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.loads(r.read())
    if not out.get("ok"):
        raise SlackError("edge:" + path, out)
    return out


def channel_id(client, ref: str) -> str:
    """Accept a conversation id, a user id or @name (their DM), or a #channel name."""
    if re.fullmatch(r"[CDG][A-Z0-9]{6,}", ref):
        return ref
    if re.fullmatch(r"[UW][A-Z0-9]{6,}", ref):
        return client.call("conversations.open", users=ref)["channel"]["id"]
    if ref.startswith("@"):
        for u in client.paginate("users.list", "members", limit=5000):
            if ref[1:].lower() in ((u.get("name") or "").lower(), (u.get("profile", {}).get("display_name") or "").lower()):
                return client.call("conversations.open", users=u["id"])["channel"]["id"]
        raise SystemExit(f"no user {ref}")
    name = ref.lstrip("#")
    for c in client.paginate("users.conversations", "channels", types="public_channel,private_channel", exclude_archived=True, limit=5000):
        if c.get("name") == name:
            return c["id"]
    raise SystemExit(f"no conversation {ref!r} (use an id, #name, @user or a user id)")


def _names(client, ids) -> dict:
    out = {}
    for u in ids:
        try:
            p = client.call("users.info", user=u)["user"]
            # People from another workspace (Slack Connect) carry their name only in the profile.
            out[u] = p.get("real_name") or (p.get("profile") or {}).get("real_name") or p.get("name") or u
        except SlackError:
            out[u] = u
    return out


def _active(client, ref: str | None) -> dict:
    """The live huddle in a conversation, or the one this account's session is in, in the edge cache's shape."""
    if ref and re.fullmatch(r"R[A-Z0-9]{6,}", ref):
        room = client.call("screenhero.rooms.info", room=ref)["room"]
        if room.get("has_ended"):
            raise SystemExit(f"huddle {ref} has ended")
        return _from_room(room)
    ch = channel_id(client, ref) if ref else _session_channel(client)
    hs = edge(client, "huddles/info", channel_ids=[ch])["huddles"]
    if hs:
        return hs[0]
    # A huddle hosted by another workspace (Slack Connect) is not in this workspace's cache; its thread message is.
    for m in client.call("conversations.history", channel=ch, limit=30)["messages"]:
        if m.get("subtype") == "huddle_thread" and not m.get("room", {}).get("has_ended", True):
            return _from_room(client.call("screenhero.rooms.info", room=m["room"]["id"])["room"])
    raise SystemExit(f"no active huddle in {ch}")


def _from_room(room: dict) -> dict:
    return {"call_id": room["id"], "channel_id": (room.get("channels") or [None])[0], "active_members": room.get("participants", []),
            "thread_root_ts": room.get("thread_root_ts"), "start_date": room.get("date_start"), "created_by": room.get("created_by"),
            "name": room.get("name"), "pending_invitees": room.get("pending_invitees", {}), "knocks": room.get("knocks", {}),
            "recording": room.get("recording", {})}


def _session(client) -> str:
    return client.team["domain"]


def _session_channel(client) -> str:
    st = hd.session_dir(_session(client)) / "state.json"
    if not st.exists():
        raise SystemExit("this account is not in a huddle through slk; name a conversation")
    return json.loads(st.read_text())["channel"]


def _req(client, cmd: str, **args):
    return hd.request(_session(client), cmd, **args)


# ---------- control: plain API ----------
def _list(client, args):
    hs = [h for h in edge(client, "huddles/list")["huddles"] if h["active_members"] or args.all]
    names = _names(client, {u for h in hs for u in h["active_members"]})
    return [{"huddle": h["call_id"], "channel": h["channel_id"], "started": h["start_date"],
             "members": [names[u] + f" ({u})" for u in h["active_members"]], "name": h.get("name") or None,
             "notes_on": h["recording"]["summary"], "thread_ts": h["thread_root_ts"]} for h in hs]


def _info(client, args):
    ref = args.conversation
    if ref and re.fullmatch(r"R[A-Z0-9]{6,}", ref):
        return client.call("screenhero.rooms.info", room=ref)["room"]
    h = _active(client, ref)
    room = client.call("screenhero.rooms.info", room=h["call_id"])["room"]
    return {"huddle": h["call_id"], "channel": h["channel_id"], "name": h.get("name") or None, "started": h["start_date"],
            "created_by": h["created_by"], "members": _names(client, set(h["active_members"])),
            "camera_on": room.get("participants_camera_on"), "screenshare_on": room.get("participants_screenshare_on"),
            "pending_invitees": h["pending_invitees"], "knocks": h["knocks"], "recording": h["recording"],
            "thread_ts": h["thread_root_ts"], "link": f"https://app.slack.com/huddle/{client.team_id}/{h['channel_id']}"}


def _history(client, args):
    hs = list(client.paginate("huddles.history", "huddles", limit=args.limit))
    return [{"huddle": h["id"], "channel": h["channels"][0] if h["channels"] else None, "start": h["date_start"],
             "minutes": round((h["date_end"] - h["date_start"]) / 60, 1) if h["date_end"] else None,
             "participants": h["participant_history"], "thread_ts": h["thread_root_ts"],
             "files": h.get("attached_file_ids") or [], "ended": h["has_ended"]} for h in hs]


def _link(client, args):
    return client.call("rooms.getLink", channel_id=channel_id(client, args.conversation))["link"]


def _invite(client, args):
    h = _active(client, args.conversation)
    out = {}
    for u in args.users:
        try:
            client.call("rooms.notifyMember", channel_id=h["channel_id"], user_id=u)
            out[u] = "invited"
        except SlackError as e:
            out[u] = e.payload.get("error")
    return {"huddle": h["call_id"], "channel": h["channel_id"], "invites": out}


def _decline(client, args):
    client.call("rooms.inviteResponse", channel_id=channel_id(client, args.conversation), response="decline")
    return {"declined": args.conversation}


def _topic(client, args):
    h = _active(client, args.conversation)
    r = client.call("huddles.update", huddle_id=h["call_id"], topic=" ".join(args.topic))
    return {"huddle": h["call_id"], "topic": r["huddle"].get("name")}


def _thread(client, args):
    h = _active(client, args.conversation)
    ch, ts = h["channel_id"], h["thread_root_ts"]
    if args.text:
        m = client.call("chat.postMessage", channel=ch, thread_ts=ts, text=" ".join(args.text))
        return {"posted": m["ts"], "channel": ch, "thread_ts": ts}
    msgs = client.call("conversations.replies", channel=ch, ts=ts, limit=200)["messages"]
    return [{"ts": m["ts"], "user": m.get("user"), "text": m.get("text"), "files": [f.get("id") for f in m.get("files", [])] or None}
            for m in msgs if m["ts"] != ts]


NOTE_TYPES = {"both": "ai_notes_and_transcription", "notes": "ai_notes_only", "transcript": "transcription_only"}


def _notes(client, args):
    """Turn Slack's AI notes and transcription on or off, or fetch the notes canvas and transcript of a huddle."""
    if args.action in ("on", "pause", "discard"):
        h = _active(client, args.conversation)
        if args.action == "on":     # also resumes after a pause
            client.call("huddles.recording.start", huddle_id=h["call_id"], summarize=True, recording_type=NOTE_TYPES[args.type])
        else:                       # without should_pause Slack deletes what was recorded so far
            client.call("huddles.recording.cancel", huddle_id=h["call_id"], should_pause=True if args.action == "pause" else None)
        time.sleep(1)
        return {"huddle": h["call_id"], "recording": _active(client, h["call_id"])["recording"]}
    hud = _past(client, args.conversation)
    out = {"huddle": hud["id"], "channel": (hud.get("channels") or [None])[0], "start": hud["date_start"], "end": hud["date_end"]}
    fid = hud.get("transcript_file_id")
    if not fid:
        return {**out, "notes": None, "reason": "no AI notes were recorded for this huddle" if hud["has_ended"] else "the huddle has not ended yet"}
    canvas = client.call("files.info", file=fid)["file"]
    html = client.get(canvas["url_private_download"]).decode("utf-8", "replace")
    out.update(canvas=fid, permalink=canvas.get("permalink"), notes=html if args.html else _with_names(client, _canvas_text(html)))
    tid = canvas.get("huddle_transcript_file_id")
    if tid:
        out.update(transcript_file=tid, transcript=_transcript_lines(client, tid))
    return out


def _past(client, ref: str | None) -> dict:
    """A huddle record by R… id; else the latest huddle with notes, in the named conversation or in your history."""
    if ref and re.fullmatch(r"R[A-Z0-9]{6,}", ref):
        return client.call("huddles.get", huddle_id=ref)["huddle"]
    if ref:   # huddles.history leaves out huddles nobody else joined, so read the conversation's huddle messages
        ch = channel_id(client, ref)
        ids = [m["room"]["id"] for m in client.call("conversations.history", channel=ch, limit=200)["messages"]
               if m.get("subtype") == "huddle_thread" and m.get("room")]
    else:
        ids = [h["id"] for h in client.paginate("huddles.history", "huddles", limit=50)]
    first = None
    for i in ids:
        full = client.call("huddles.get", huddle_id=i)["huddle"]
        first = first or full
        if full.get("transcript_file_id"):
            return full
    if first and ref:
        return first
    raise SystemExit("no huddle with AI notes found" + (f" in {ref}" if ref else "; name a conversation or an R… huddle id"))


def _transcript_lines(client, file_id: str) -> list:
    t = client.call("files.info", file=file_id, include_transcription=True)["file"].get("huddle_transcription") or {}
    lines = t.get("lines", [])
    names = _names(client, {l["user_id"] for l in lines if l.get("user_id")})
    return [{"at_seconds": round(l["start_time_ms"] / 1000), "user": l.get("user_id"), "name": names.get(l.get("user_id")),
             "text": l["contents"]} for l in lines]


def _with_names(client, text: str) -> str:
    """Slack writes people and channels into the notes as @U… and #C… ids; put their names there."""
    names = _names(client, set(re.findall(r"@([UW][A-Z0-9]{8,})", text)))
    text = re.sub(r"@([UW][A-Z0-9]{8,})", lambda m: "@" + names[m.group(1)], text)

    def channel(m):
        try:
            return "#" + client.call("conversations.info", channel=m.group(1))["channel"]["name"]
        except (SlackError, KeyError):
            return m.group(0)
    return re.sub(r"#([CG][A-Z0-9]{8,})", channel, text)


def _canvas_text(html: str) -> str:
    """Canvas HTML to plain text with markdown headings and bullets."""
    import html as htmllib
    t = re.sub(r"<img[^>]*>|</img>", "", html)
    t = re.sub(r"<h([1-3])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", t)
    t = re.sub(r"<li[^>]*>", "\n- ", t)
    t = re.sub(r"<lnk href=\"([^\"]+)\">(.*?)</lnk>", r"\2 (\1)", t)
    t = re.sub(r"</(h[1-3]|p|div|ul|ol)>|<br[^>]*>|<hr[^>]*>", "\n", t)
    t = htmllib.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------- session: a headless Chrome in the huddle ----------
def _spawn(client) -> str:
    name = _session(client)
    d = hd.session_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    if (d / "sock").exists():
        try:
            hd.request(name, "status", timeout=10)
            return name
        except SystemExit:
            (d / "sock").unlink(missing_ok=True)
    find_chrome()   # fail here with the install hint, not inside the background session
    log = open(d / "daemon.log", "ab")
    subprocess.Popen([sys.executable, "-m", "slk.media.daemon", name, client.team_id], stdin=subprocess.DEVNULL,
                     stdout=log, stderr=log, start_new_session=True, env={**os.environ, "PYTHONPATH": REPO, "PYTHONUNBUFFERED": "1"})
    for _ in range(100):
        if (d / "sock").exists():
            return name
        time.sleep(0.2)
    raise SystemExit(f"huddle session did not start; see {d / 'daemon.log'}")


def _join(client, args):
    ch = channel_id(client, args.conversation)
    name = _spawn(client)
    try:
        st = hd.request(name, "join", channel=ch, muted=args.muted, camera=args.camera)
    except SystemExit:
        try:
            hd.request(name, "quit", timeout=10)
        except SystemExit:
            pass
        raise
    h = _active(client, ch)
    return {"joined": ch, "huddle": h["call_id"], "members": h["active_members"], "thread_ts": h["thread_root_ts"],
            "mic": st["mic"], "camera": st["camera"], "session": name}


def _leave(client, args):
    return _req(client, "leave")


def _status(client, args):
    st = _req(client, "status")
    if st.get("channel") and st.get("in_huddle"):
        h = _active(client, st["channel"])
        st.update(huddle=h["call_id"], members=_names(client, h["active_members"]), notes=h.get("recording"))
    return st


def _switch(cmd):
    def run(client, args):
        return _req(client, cmd, on=args.state == "on")
    return run


def _play(client, args):
    r = _req(client, "play", path=os.path.abspath(args.file), target="mic", loop=args.loop)
    return _wait_played(client, r, args)


def _say(client, args):
    r = _req(client, "play", text=" ".join(args.text), voice=args.voice, target="mic")
    return _wait_played(client, r, args)


def _video(client, args):
    r = _req(client, "play", path=os.path.abspath(args.file), target="share" if args.share else "camera", loop=args.loop,
             replace=args.replace)
    return _wait_played(client, r, args)


def _wait_played(client, r, args):
    """Block until the file has finished playing, unless --no-wait or it loops."""
    if getattr(args, "no_wait", False) or getattr(args, "loop", False) or "id" not in r:
        return r
    time.sleep(max(0, (r.get("duration") or 0) - 0.5))
    for _ in range(120):
        if not any(p["id"] == r["id"] for p in _req(client, "status")["playing"]):
            break
        time.sleep(0.5)
    return {**r, "finished": True}


def _stop(client, args):
    return _req(client, "stop_playing")


def _record(kind):
    def run(client, args):
        r = _req(client, "record_start", kind=kind, out=os.path.abspath(args.out), mix=args.with_self if kind == "audio" else args.audio)
        if not args.seconds:
            return {**r, "note": "recording until `slk huddle stop-recording` or `slk huddle leave`"}
        time.sleep(args.seconds)
        return _req(client, "record_stop", id=r["id"])
    return run


def _listen(client, args):
    """Write a WAV per utterance into a folder. With --follow, print one JSON line per utterance as it ends."""
    if args.dir == "off":
        return _req(client, "listen_stop")
    r = _req(client, "listen_start", dir=os.path.abspath(args.dir), threshold=args.threshold, silence=args.silence,
             min=args.min_speech, max=args.max_seconds, events=args.events)
    if not args.follow:
        return {**r, "note": "listening until `slk huddle listen off` or `slk huddle leave`"}
    seen = 0
    try:
        while True:
            got = _req(client, "listen_next", after=seen, wait=20)
            for u in got["utterances"]:
                print(json.dumps(u), flush=True)
            seen += len(got["utterances"])
            if not got["active"]:
                break
    except KeyboardInterrupt:
        _req(client, "listen_stop")
    except SystemExit:      # the session ended (the huddle is over)
        pass
    return None


def _stop_recording(client, args):
    return _req(client, "record_stop", id=args.id)


def _screenshot(client, args):
    return _req(client, "screenshot", path=os.path.abspath(args.out), main=args.main)


def register(sub):
    h = sub.add_parser("huddle", help="huddles: list, join, leave, invite, play/say, video, record, listen, thread, notes",
                       description=__doc__)
    hs = h.add_subparsers(dest="huddle_cmd", metavar="ACTION", required=True)

    def add(name, func, help, *arguments, aliases=()):
        p = hs.add_parser(name, help=help, aliases=list(aliases))
        for flags, kw in arguments:
            p.add_argument(*flags, **kw)
        p.set_defaults(func=func)
        return p

    conv = (["conversation"], {"help": "conversation id, #channel, @user or user id"})
    opt_conv = (["conversation"], {"nargs": "?", "help": "conversation (default: the huddle this account's session is in)"})
    state = (["state"], {"choices": ["on", "off"]})
    no_wait = (["--no-wait"], {"action": "store_true", "help": "return at once instead of when playback ends"})
    loop = (["--loop"], {"action": "store_true", "help": "repeat until `slk huddle stop`"})
    seconds = (["--seconds", "-s"], {"type": float, "help": "record this long, then stop and write the file"})

    add("list", _list, "active huddles you can see, with who is in them",
        (["--all"], {"action": "store_true", "help": "include huddles that just emptied"}))
    add("info", _info, "the active huddle in a conversation (or any huddle by its R… id)", opt_conv)
    add("history", _history, "your past huddles", (["--limit"], {"type": int, "default": 20}))
    add("link", _link, "the join link of a conversation's huddle", conv)
    in_conv = (["--in"], {"dest": "conversation", "help": "conversation (default: the huddle this account's session is in)"})
    add("invite", _invite, "ring people into the active huddle", (["users"], {"nargs": "+", "help": "user ids"}), in_conv)
    add("decline", _decline, "decline a huddle invitation in a conversation", conv)
    add("topic", _topic, "set the huddle's topic", (["topic"], {"nargs": "+"}), in_conv)
    add("thread", _thread, "read the huddle's thread, or post TEXT in it", (["text"], {"nargs": "*"}), in_conv)
    add("notes", _notes, "Slack AI notes: `notes on|pause|discard` during a huddle (everyone is told; Slack writes them when "
        "the huddle ends); `notes [get]` fetches the notes canvas and transcript",
        (["action"], {"nargs": "?", "choices": ["get", "on", "pause", "discard"], "default": "get"}),
        (["conversation"], {"nargs": "?", "help": "conversation or R… huddle id (default: the current huddle for on/pause/discard, the latest huddle with notes for get)"}),
        (["--type"], {"choices": list(NOTE_TYPES), "default": "both", "help": "what `on` records (default both notes and transcript)"}),
        (["--html"], {"action": "store_true", "help": "return the canvas HTML instead of text"}))
    add("join", _join, "start a huddle in a conversation, or join the one in progress (rings the other person in a DM)", conv,
        (["--muted"], {"action": "store_true", "help": "join with the microphone muted"}),
        (["--camera"], {"action": "store_true", "help": "join with the camera on"}), aliases=["start"])
    add("leave", _leave, "leave the huddle (the last person leaving ends it) and stop the session")
    add("status", _status, "what this account's huddle session is doing")
    add("mic", _switch("mic"), "unmute or mute", state)
    add("camera", _switch("camera"), "camera on or off (sends a dark frame until `huddle video` plays something)", state)
    add("share", _switch("share"), "screen share on or off (shares what `huddle video --share` plays)", state)
    add("play", _play, "play an audio file into the huddle", (["file"], {}), loop, no_wait)
    add("say", _say, "speak text into the huddle with the system voice", (["text"], {"nargs": "+"}),
        (["--voice"], {"help": "voice name (`say -v '?'` lists them)"}), no_wait)
    add("video", _video, "send a video file (with its sound) or a still image as your camera", (["file"], {}),
        (["--share"], {"action": "store_true", "help": "send it as a screen share instead of the camera"}), loop, no_wait,
        (["--replace"], {"action": "store_true", "help": "when it starts, stop the file already playing as the camera (or share): "
                                                           "one clip follows another without a gap"}))
    add("stop", _stop, "stop whatever is playing")
    add("record", _record("audio"), "record the other participants' audio (wav, mp3, m4a, ogg, webm by extension)",
        (["out"], {"help": "output file"}), seconds,
        (["--with-self"], {"action": "store_true", "help": "also record what this session plays"}))
    add("capture", _record("video"), "record each remote camera and screen share to a video file (webm, mp4, mkv)",
        (["out"], {"help": "output file; several video streams get -1, -2 … before the extension"}), seconds,
        (["--audio"], {"action": "store_true", "help": "include the huddle's audio in each file"}))
    add("listen", _listen, "write a WAV (16 kHz mono) per utterance of the other participants into DIR, cut at pauses; "
        "`listen off` stops",
        (["dir"], {"metavar": "DIR|off", "help": "folder for utterance-0001.wav, …; `off` stops listening"}),
        (["--follow", "-f"], {"action": "store_true", "help": "stay and print one JSON line per utterance (file, start, end, seconds) "
                                                              "until the huddle ends or Ctrl-C"}),
        (["--events"], {"action": "store_true", "help": "with --follow, also print a line when someone starts speaking and when "
                                                         "they stop: {\"event\": \"speech_start\"|\"speech_end\", \"at\": …}"}),
        (["--silence"], {"type": float, "help": "seconds of quiet that end an utterance (default 0.7)"}),
        (["--min-speech"], {"type": float, "help": "drop sounds with less speech than this many seconds (default 0.25)"}),
        (["--max-seconds"], {"type": float, "help": "cut an utterance at this length (default 30)"}),
        (["--threshold"], {"type": float, "help": "loudness in dBFS that counts as speech (default -45)"}))
    add("stop-recording", _stop_recording, "stop recordings and write their files", (["id"], {"nargs": "?", "help": "recording id (default: all)"}))
    add("screenshot", _screenshot, "save a picture of the huddle window", (["out"], {}),
        (["--main"], {"action": "store_true", "help": "the Slack client window instead"}))
