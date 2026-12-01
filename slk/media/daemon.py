"""One background process per signed-in account: a headless Chrome running the Slack web client in a huddle.

Started by `slk huddle join`; other `slk huddle` commands talk to it over a unix socket with one JSON line
per request and one per reply. Run as: python -m slk.media.daemon NAME TEAM_ID

Debugging: the `eval`, `cdp` and `events` commands are not in the CLI (use daemon.request from Python);
SLK_HUDDLE_CAPTURE=file appends the page's API calls and websocket frames to that file (tokens redacted, still
workspace content: keep it out of the repository); SLK_HUDDLE_HEADFUL=1 shows the Chrome window.
"""
import base64, json, os, re, shutil, signal, socket, sys, tempfile, threading, time, traceback, wave
from pathlib import Path
from .. import webclient
from . import files
from .cdp import CDPError

ROOT = Path(os.environ.get("SLK_HUDDLE_DIR", Path.home() / ".cache/slk/huddle"))
INJECT = (Path(__file__).parent / "inject.js").read_text()
CHUNK = 1 << 20


def session_dir(name: str) -> Path:
    return ROOT / name


class Daemon:
    def __init__(self, name: str, team_id: str):
        self.name, self.team_id = name, team_id
        self.dir = session_dir(name)
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self.streams: dict[str, object] = {}   # recording stream id ("r1" audio, "r1.0" video part) -> open raw file
        self.recs: dict[str, dict] = {}        # recording id -> {kind, out, started}
        self.events: list[dict] = []
        self.listening: dict | None = None     # `huddle listen`: {dir, items, cond}
        self.channel, self.joined_at = None, None
        self.tmp = tempfile.mkdtemp(prefix="slk-huddle-")
        self.capture = open(os.environ["SLK_HUDDLE_CAPTURE"], "a") if os.environ.get("SLK_HUDDLE_CAPTURE") else None
        self.stop = threading.Event()
        self.seq = 0

    # ---------- browser ----------
    def start(self):
        self.chrome = webclient.start(self.dir / "profile", team=self.team_id, headless=not os.environ.get("SLK_HUDDLE_HEADFUL"),
                                      log_path=str(self.dir / "chrome.log"), args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--mute-audio",
            "--autoplay-policy=no-user-gesture-required"])
        self.page = p = self.chrome.new_page()
        p.send("Runtime.addBinding", {"name": "__slkChunk"})
        p.send("Runtime.addBinding", {"name": "__slkEvent"})
        p.send("Runtime.addBinding", {"name": "__slkUtterance"})
        p.on("Runtime.bindingCalled", self._binding)
        p.init_script(INJECT)
        if self.capture:
            self._capture_on(p)

    def _binding(self, params):
        if params["name"] == "__slkChunk":
            sid, _, b64 = params["payload"].partition(":")
            if sid.split(".")[0] not in self.recs:
                return
            f = self.streams.get(sid)
            if f is None:
                f = self.streams[sid] = open(os.path.join(self.tmp, f"rec-{sid}.webm"), "wb")
            f.write(base64.b64decode(b64))
        elif params["name"] == "__slkUtterance":
            self._utterance(params["payload"])
        else:
            ev = json.loads(params["payload"])
            ev["t"] = round(time.time(), 2)
            self.events.append(ev)
            del self.events[:-200]
            lst = self.listening
            if ev.get("name") == "speech" and lst and lst["events"]:
                d = ev.get("data") or {}
                item = {"event": "speech_start", "at": ev["t"]} if d.get("on") else {"event": "speech_end", "at": ev["t"], "kept": bool(d.get("kept"))}
                with lst["cond"]:
                    lst["items"].append(item)
                    lst["cond"].notify_all()

    def _capture_on(self, p):
        redact = lambda s: re.sub(r"xox[a-z]-[\w-]+", "xox-REDACTED", s) if isinstance(s, str) else s
        def w(kind, d):
            self.capture.write(redact(json.dumps({"t": round(time.time(), 2), "k": kind, **d})) + "\n")
            self.capture.flush()
        p.send("Network.enable", {"maxPostDataSize": 65536})
        p.on("Network.requestWillBeSent", lambda e: w("req", {"id": e["requestId"], "url": e["request"]["url"], "m": e["request"]["method"], "post": (e["request"].get("postData") or "")[:6000]}))
        p.on("Network.webSocketCreated", lambda e: w("ws", {"id": e["requestId"], "url": e["url"]}))
        p.on("Network.webSocketFrameSent", lambda e: w("ws>", {"id": e["requestId"], "op": e["response"]["opcode"], "d": e["response"]["payloadData"][:3000]}))
        p.on("Network.webSocketFrameReceived", lambda e: w("ws<", {"id": e["requestId"], "op": e["response"]["opcode"], "d": e["response"]["payloadData"][:3000]}))
        def done(e):
            if "/api/" not in self._urls.get(e["requestId"], ""):
                return
            try:
                body = p.send("Network.getResponseBody", {"requestId": e["requestId"]}, timeout=10).get("body", "")
            except CDPError:
                body = ""
            w("res", {"id": e["requestId"], "url": self._urls[e["requestId"]], "body": body[:6000]})
        self._urls = {}
        p.on("Network.responseReceived", lambda e: self._urls.__setitem__(e["requestId"], e["response"]["url"]))
        p.on("Network.loadingFinished", lambda e: threading.Thread(target=done, args=(e,), daemon=True).start())

    # ---------- helpers ----------
    def js(self, expr, timeout=60):
        return self.page.eval(expr, timeout)

    def wait(self, expr, timeout=40, every=0.5):
        return webclient.wait(self.page, expr, timeout, every)

    def push_file(self, path: str) -> str:
        self.seq += 1
        fid = f"f{self.seq}"
        with open(path, "rb") as f:
            while chunk := f.read(CHUNK):
                self.page.call("window.__slk.put", fid, base64.b64encode(chunk).decode())
        return fid

    # ---------- commands ----------
    def ui(self):
        return self.js("window.__slk ? window.__slk.ui() : null", 20)

    def click(self, sel: str) -> bool:
        return bool(self.page.call("window.__slk.click", sel))

    def cmd_status(self, a):
        return {"session": self.name, "team": self.team_id, "channel": self.channel, "joined_at": self.joined_at,
                **(self.ui() or {}), **({"listen_dir": self.listening["dir"]} if self.listening else {}), "recordings": {k: {"kind": v["kind"], "out": v["out"], "seconds": round(time.time() - v["started"])} for k, v in self.recs.items()}}

    def cmd_join(self, a):
        """Open the conversation in the web client, press its huddle button, then the join button of the preview."""
        channel = a["channel"]
        if (self.ui() or {}).get("in_huddle"):
            raise RuntimeError(f"already in a huddle in {self.channel}; leave it first")
        header = "[data-qa=huddle_channel_header_button__start_button]"
        if not webclient.open_in_client(self.page, self.team_id, channel, f"window.__slk && !!window.__slk.q({json.dumps(header)})", 90):
            raise RuntimeError("the Slack client did not load a huddle button for this conversation (not signed in, or huddles unavailable here)")
        time.sleep(1)
        self.click(header)
        join = "[data-qa=huddle_invite_window_with_preview_content_join_button]"
        if not self.wait(f"window.__slk.ui().in_huddle || !!window.__slk.q({json.dumps(join)})", 40):
            raise RuntimeError("no huddle preview window opened")
        if not self.ui()["in_huddle"]:
            self.click(join)
        if not self.wait("(u => u.in_huddle && u.peer.includes('connected'))(window.__slk.ui())", 60):
            raise RuntimeError(f"joining did not complete: {json.dumps(self.ui())}")
        self.click("[data-qa=coachmark-close-button]")
        if a.get("muted"):      # nothing is playing yet, so the moment before this is silence
            self.cmd_mic({"on": False})
        if a.get("camera"):
            self.cmd_camera({"on": True})
        self.channel, self.joined_at = channel, int(time.time())
        (self.dir / "state.json").write_text(json.dumps({"team": self.team_id, "channel": channel, "joined_at": self.joined_at}))
        threading.Thread(target=self._watch, daemon=True).start()
        return self.cmd_status({})

    def _watch(self):
        """Stop the session when the huddle is over for us (ended, kicked, connection lost for good)."""
        misses = 0
        while not self.stop.is_set():
            time.sleep(5)
            try:
                misses = 0 if self.ui()["in_huddle"] else misses + 1
                # "AI notes are on" asks every participant to acknowledge or leave; staying is this session's answer.
                if self.click("[data-qa=slack_ai_huddles__participant_confirm_button]"):
                    self.events.append({"t": round(time.time(), 2), "name": "acknowledged_ai_notes", "data": {}})
            except Exception:
                misses += 1
            if misses >= 4:
                print("huddle is gone; stopping", flush=True)
                try:
                    self.cmd_record_stop({})
                except Exception:
                    traceback.print_exc()
                self.stop.set()

    def cmd_leave(self, a):
        done = self.cmd_record_stop({}) if self.recs else []
        if self.listening:
            self.cmd_listen_stop({})
        left = self._leave()
        self.stop.set()
        return {"left": left, "channel": self.channel, "recordings": done}

    def _leave(self) -> bool:
        """Press Leave. Closing Chrome without it leaves the account listed in the huddle until Slack times it out."""
        try:
            if not self.click("[data-qa=huddle_toolbar__leave_button]"):
                return False
            self.wait("!window.__slk.ui().in_huddle", 15)
            time.sleep(2)   # let the client tell Slack it left
            return True
        except Exception:
            return False

    def _toggle(self, sel: str, want_on: bool, is_on: str, what: str):
        """Press a huddle toolbar button until is_on (a JS expression over the ui state `u`) matches want_on."""
        state = f"(u => u.in_huddle ? !!({is_on}) : null)(window.__slk.ui())"
        for _ in range(3):
            now = self.js(state)
            if now is None:
                raise RuntimeError("not in a huddle")
            if now == want_on:
                return self.ui()
            if not self.click(sel):
                raise RuntimeError(f"no {what} button in the huddle window")
            self.wait(f"{state} === {json.dumps(want_on)}", 15)
        raise RuntimeError(f"could not switch {what} {'on' if want_on else 'off'}: {json.dumps(self.ui())}")

    def cmd_mic(self, a):
        return {"mic": self._toggle("[data-qa=segmented-mute-button-main]", bool(a["on"]), "u.mic", "microphone")["mic"]}

    def cmd_camera(self, a):
        return {"camera": self._toggle("[data-qa=huddle_camera_huddle_toolbar]", bool(a["on"]), "u.camera", "camera")["camera"]}

    def cmd_share(self, a):
        return {"share": self._toggle("[data-qa=huddle_toolbar_screenshare_button]", bool(a["on"]), "u.share", "screen share")["share"]}

    def cmd_play(self, a):
        """Play a file (or spoken text) into the huddle: target mic (audio), camera or share (video and images)."""
        target = a.get("target") or "mic"
        tmp = tempfile.mkdtemp(dir=self.tmp)
        path = files.speak(a["text"], tmp, a.get("voice")) if a.get("text") else a["path"]
        kind = "audio" if target == "mic" else files.kind_of(path)
        path, mime = files.for_browser(path, kind, tmp)
        if target == "camera":
            self.cmd_camera({"on": True})
        elif target == "share":
            self.cmd_share({"on": True})
        if kind != "image":
            self.cmd_mic({"on": True})
        fid = self.push_file(path)
        shutil.rmtree(tmp, ignore_errors=True)
        if kind == "image":
            return {"shown": self.page.call("window.__slk.image", fid, mime, target), "target": target}
        return {**self.page.call("window.__slk.play", fid, mime, target, bool(a.get("loop")), bool(a.get("replace"))), "target": target}

    def cmd_stop_playing(self, a):
        return {"stopped": self.js("window.__slk.stopPlaying()")}

    def cmd_record_start(self, a):
        if not (self.ui() or {}).get("in_huddle"):
            raise RuntimeError("not in a huddle")
        self.seq += 1
        rid = f"r{self.seq}"
        self.recs[rid] = {"kind": a["kind"], "out": a["out"], "started": time.time()}
        fn = "recordAudio" if a["kind"] == "audio" else "recordVideo"
        info = self.page.call(f"window.__slk.{fn}", rid, bool(a.get("mix")))
        return {"id": rid, "kind": a["kind"], "out": a["out"], **info}

    def cmd_record_stop(self, a):
        out = []
        for rid in ([a["id"]] if a.get("id") else list(self.recs)):
            rec = self.recs.get(rid)
            if not rec:
                raise RuntimeError(f"no recording {rid}")
            try:
                info = self.page.call("window.__slk.stopRecording", rid, timeout=30) or {}
            except CDPError as e:
                info = {"error": str(e)}
            time.sleep(0.3)   # last chunks arrive as binding calls
            del self.recs[rid]
            parts = sorted(k for k in self.streams if k.split(".")[0] == rid)
            sound = f"{rid}.audio"   # a video capture with --audio also records the sound on its own
            has_sound = sound in parts
            parts = [k for k in parts if k != sound]
            base, ext = os.path.splitext(rec["out"])
            written = []
            for n, sid in enumerate(parts):
                f = self.streams.pop(sid)
                f.close()
                dest = rec["out"] if len(parts) == 1 else f"{base}-{n + 1}{ext}"
                try:
                    dest = files.finish(f.name, dest)
                    written.append({"path": dest, "seconds": files.duration(dest), "bytes": os.path.getsize(dest)})
                except Exception as e:
                    if rec["kind"] == "video" and "received no packets" in str(e):
                        # A stream with no video frames (a camera that is on but still); reported once below.
                        for leftover in (f.name, dest):   # ffmpeg leaves an empty output file behind
                            if os.path.exists(leftover) and (leftover == f.name or not os.path.getsize(leftover)):
                                os.unlink(leftover)
                    else:
                        written.append({"path": f.name, "error": str(e)})
            sound_file = self.streams.pop(sound) if has_sound else None
            if sound_file:
                sound_file.close()
            if rec["kind"] == "video" and not written:
                # No camera or screen share sent a frame (none on, or the tracks stayed muted).
                item = {"error": "no video arrived: nobody else had their camera or screen share on"}
                if sound_file:
                    try:   # keep the sound
                        audio = files.finish(sound_file.name, base + ".m4a")
                        item["audio_only"] = {"path": audio, "seconds": files.duration(audio), "bytes": os.path.getsize(audio)}
                    except Exception as e:
                        item["audio_error"] = str(e)
                written.append(item)
            elif sound_file:
                os.unlink(sound_file.name)
            out.append({"id": rid, "kind": rec["kind"], "files": written, **({"page": info} if info.get("error") else {})})
        return out

    # ---------- listening: a WAV file per utterance ----------
    def cmd_listen_start(self, a):
        """Cut the other participants' audio into utterances (see S.listen in inject.js); each becomes a WAV in a["dir"]."""
        if not (self.ui() or {}).get("in_huddle"):
            raise RuntimeError("not in a huddle")
        os.makedirs(a["dir"], exist_ok=True)
        opts = {k: a[k] for k in ("threshold", "silence", "min", "max") if a.get(k) is not None}
        self.listening = {"dir": a["dir"], "items": [], "cond": threading.Condition(), "events": bool(a.get("events"))}
        return {"dir": a["dir"], **self.page.call("window.__slk.listen", opts)}

    def _utterance(self, payload: str):
        lst = self.listening
        if not lst:
            return
        head, _, b64 = payload.partition("\n")
        meta = json.loads(head)
        path = os.path.join(lst["dir"], f"utterance-{meta['n']:04d}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(int(meta.pop("rate")))
            w.writeframes(base64.b64decode(b64))
        # start and end: wall-clock seconds of the first and last loud moment, as heard by this session
        item = {**meta, "file": path, "start": meta["start"] / 1000, "end": meta["end"] / 1000}
        with lst["cond"]:
            lst["items"].append(item)
            lst["cond"].notify_all()

    def cmd_listen_next(self, a):
        """Items after the first a["after"]; waits up to a["wait"] seconds for one. active is false once listening stopped.
        An item is an utterance (it has "file") or, when listening started with events, a speech_start or speech_end."""
        lst, after = self.listening, int(a.get("after") or 0)
        if not lst:
            return {"active": False, "utterances": []}
        with lst["cond"]:
            lst["cond"].wait_for(lambda: len(lst["items"]) > after or self.listening is not lst or self.stop.is_set(), timeout=float(a.get("wait") or 0))
            return {"active": self.listening is lst and not self.stop.is_set(), "utterances": lst["items"][after:]}

    def cmd_listen_stop(self, a):
        lst = self.listening
        if not lst:
            return {"listening": False}
        try:
            info = self.page.call("window.__slk.stopListening", timeout=20) or {}
        except CDPError as e:
            info = {"error": str(e)}
        time.sleep(0.2)   # an utterance cut off by stopping arrives as a binding call
        self.listening = None
        with lst["cond"]:
            lst["cond"].notify_all()
        return {"listening": False, "dir": lst["dir"], "written": sum("file" in i for i in lst["items"]), **info}

    def cmd_eval(self, a):
        return self.js(a["expr"], a.get("timeout", 60))

    def cmd_cdp(self, a):
        params = a.get("params") or {}
        if isinstance(params, str):
            params = json.loads(params)
        return self.chrome.send(a["method"], params, a.get("session") or (None if a.get("browser") else self.page.session))

    def cmd_screenshot(self, a):
        """Screenshot the huddle window when there is one, else the main client window."""
        page = self.page
        for t in self.chrome.send("Target.getTargets")["targetInfos"]:
            if t["type"] == "page" and t.get("openerId") == self.page.target and not a.get("main"):
                sid = self.chrome.send("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True})["sessionId"]
                try:
                    d = self.chrome.send("Page.captureScreenshot", {"format": "png"}, sid, 20)["data"]
                finally:
                    self.chrome.send("Target.detachFromTarget", {"sessionId": sid})
                break
        else:
            d = page.send("Page.captureScreenshot", {"format": "png"}, 20)["data"]
        Path(a["path"]).write_bytes(base64.b64decode(d))
        return {"path": a["path"]}

    def cmd_events(self, a):
        return self.events[-int(a.get("n", 50)):]

    def cmd_quit(self, a):
        self.stop.set()
        return {"ok": True}

    def handle(self, req: dict):
        fn = getattr(self, "cmd_" + req.get("cmd", ""), None)
        if not fn:
            return {"ok": False, "error": f"unknown command {req.get('cmd')!r}"}
        try:
            return {"ok": True, "result": fn(req.get("args") or {})}
        except Exception as e:
            traceback.print_exc()
            return {"ok": False, "error": str(e) if type(e) is RuntimeError else f"{type(e).__name__}: {e}"}

    def serve(self):
        path = self.dir / "sock"
        path.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(path))
        os.chmod(path, 0o600)
        srv.listen(8)
        srv.settimeout(1)
        (self.dir / "pid").write_text(str(os.getpid()))
        while not self.stop.is_set() and not self.chrome.closed.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            threading.Thread(target=self._conn, args=(conn,), daemon=True).start()
        srv.close()
        path.unlink(missing_ok=True)

    def _conn(self, conn):
        with conn, conn.makefile("rwb") as f:
            line = f.readline()
            if line:
                f.write(json.dumps(self.handle(json.loads(line)), default=str).encode() + b"\n")
                f.flush()

    def shutdown(self):
        if self.recs and not self.chrome.closed.is_set():
            try:
                self.cmd_record_stop({})
            except Exception:
                traceback.print_exc()
        for f in self.streams.values():
            f.close()
        if not self.chrome.closed.is_set():
            self._leave()
        self.chrome.close()
        shutil.rmtree(self.tmp, ignore_errors=True)
        (self.dir / "state.json").unlink(missing_ok=True)
        shutil.rmtree(self.dir / "profile", ignore_errors=True)   # the profile holds the session cookie
        for n in ("pid", "sock"):
            (self.dir / n).unlink(missing_ok=True)


def request(name: str, cmd: str, timeout: float = 600, **args):
    """Client side: send one command to a running daemon."""
    path = session_dir(name) / "sock"
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
    except (FileNotFoundError, ConnectionRefusedError):
        raise SystemExit(f"No huddle session {name!r} is running; start one with `slk huddle join`.")
    with s, s.makefile("rwb") as f:
        f.write(json.dumps({"cmd": cmd, "args": args}).encode() + b"\n")
        f.flush()
        out = json.loads(f.readline() or b'{"ok": false, "error": "session closed"}')
    if not out.get("ok"):
        raise SystemExit(f"huddle {cmd}: {out.get('error')}")
    return out.get("result")


def main():
    d = Daemon(sys.argv[1], sys.argv[2])
    signal.signal(signal.SIGTERM, lambda *_: d.stop.set())
    try:
        d.start()
        d.serve()
    finally:
        d.shutdown()


if __name__ == "__main__":
    main()
