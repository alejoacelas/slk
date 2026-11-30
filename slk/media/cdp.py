"""Minimal Chrome DevTools client over --remote-debugging-pipe (no open port, stdlib only)."""
import fcntl, json, os, queue, shutil, subprocess, sys, threading

CHROME_PATHS = [
    os.environ.get("SLK_CHROME", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    shutil.which("google-chrome") or "", shutil.which("chromium") or "", shutil.which("chromium-browser") or "",
]


def find_chrome() -> str:
    for p in CHROME_PATHS:
        if p and os.path.exists(p):
            return p
    raise SystemExit("This command needs Google Chrome: install it from https://www.google.com/chrome/ "
                     "(or set SLK_CHROME to a Chrome or Chromium binary).")


class CDPError(RuntimeError):
    pass


class Chrome:
    """One Chrome process. send() is synchronous; events go to handlers registered with on()."""

    def __init__(self, user_data_dir: str, args: list[str] = (), headless: bool = True, log_path: str | None = None):
        to_r, to_w = os.pipe()      # we write, Chrome reads on fd 3
        from_r, from_w = os.pipe()  # Chrome writes on fd 4, we read
        # Chrome reads on fd 3 and writes on fd 4. A small Python launcher moves the pipe ends there and execs
        # Chrome, because in this process fds 3 and 4 may be macOS guarded descriptors (network policy, after an
        # HTTPS call) that pass_fds cannot take and dup2 must not touch.
        c_in, c_out = fcntl.fcntl(to_r, fcntl.F_DUPFD, 20), fcntl.fcntl(from_w, fcntl.F_DUPFD, 20)
        os.close(to_r), os.close(from_w)

        cmd = [find_chrome(), "--remote-debugging-pipe", f"--user-data-dir={user_data_dir}",
               "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-search-engine-choice-screen",
               "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
               "--disable-backgrounding-occluded-windows", "--disable-features=CalculateNativeWinOcclusion",
               *(["--headless=new"] if headless else []), *args, "about:blank"]
        log = open(log_path, "ab") if log_path else subprocess.DEVNULL
        launch = "import os,sys; a,b=map(int,sys.argv[1:3]); os.dup2(a,3); os.dup2(b,4); os.close(a); os.close(b); os.execv(sys.argv[3], sys.argv[3:])"
        self.proc = subprocess.Popen([sys.executable, "-I", "-S", "-c", launch, str(c_in), str(c_out), *cmd],
                                     pass_fds=(c_in, c_out), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     start_new_session=True)
        os.close(c_in), os.close(c_out)
        self._w, self._r = os.fdopen(to_w, "wb", buffering=0), os.fdopen(from_r, "rb", buffering=0)
        self._id, self._lock = 0, threading.Lock()
        self._pending: dict[int, queue.Queue] = {}
        self._handlers: dict[str, list] = {}
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        buf = b""
        while True:
            try:
                chunk = self._r.read(1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf += chunk
            *msgs, buf = buf.split(b"\0")
            for raw in msgs:
                msg = json.loads(raw)
                if "id" in msg:
                    q = self._pending.pop(msg["id"], None)
                    if q:
                        q.put(msg)
                else:
                    for h in self._handlers.get(msg.get("method"), []) + self._handlers.get("*", []):
                        try:
                            h(msg.get("params", {}), msg.get("sessionId"), msg.get("method"))
                        except Exception as e:  # a handler must never kill the reader
                            print(f"cdp handler error in {msg.get('method')}: {e!r}", flush=True)
        self.closed.set()
        for q in self._pending.values():
            q.put({"error": {"message": "Chrome closed"}})

    def on(self, method: str, handler):
        """handler(params, session_id, method); method '*' receives every event."""
        self._handlers.setdefault(method, []).append(handler)

    def send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 60):
        with self._lock:
            self._id += 1
            i = self._id
            q = self._pending[i] = queue.Queue()
            msg = {"id": i, "method": method, "params": params or {}}
            if session:
                msg["sessionId"] = session
            self._w.write(json.dumps(msg).encode() + b"\0")
        try:
            r = q.get(timeout=timeout)
        except queue.Empty:
            self._pending.pop(i, None)
            raise CDPError(f"{method}: no reply in {timeout}s")
        if "error" in r:
            raise CDPError(f"{method}: {r['error'].get('message')}")
        return r.get("result", {})

    def new_page(self, url: str = "about:blank") -> "Page":
        t = self.send("Target.createTarget", {"url": url})["targetId"]
        s = self.send("Target.attachToTarget", {"targetId": t, "flatten": True})["sessionId"]
        return Page(self, t, s)

    def close(self):
        try:
            self.send("Browser.close", timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


class Page:
    def __init__(self, chrome: Chrome, target: str, session: str):
        self.chrome, self.target, self.session = chrome, target, session
        self.send("Page.enable")
        self.send("Runtime.enable")

    def send(self, method, params=None, timeout: float = 60):
        return self.chrome.send(method, params, self.session, timeout)

    def on(self, method, handler):
        self.chrome.on(method, lambda p, s, m: handler(p) if s == self.session else None)

    def eval(self, expr: str, timeout: float = 60, await_promise: bool = True):
        """Evaluate JS and return its JSON value; raises on a thrown exception."""
        r = self.send("Runtime.evaluate", {"expression": expr, "awaitPromise": await_promise, "returnByValue": True,
                                           "userGesture": True}, timeout)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            raise CDPError((d.get("exception") or {}).get("description") or d.get("text") or "JS exception")
        return r["result"].get("value")

    def call(self, fn: str, *args, timeout: float = 60):
        """Call a JS function expression with JSON arguments."""
        return self.eval(f"({fn})(...{json.dumps(list(args))})", timeout)

    def init_script(self, source: str):
        self.send("Page.addScriptToEvaluateOnNewDocument", {"source": source})

    def navigate(self, url: str):
        self.send("Page.navigate", {"url": url})
