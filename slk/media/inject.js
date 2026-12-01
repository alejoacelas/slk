// Runs in every Slack document before its own scripts. Replaces the microphone and camera with
// sources slk controls, and keeps every remote WebRTC track so it can be recorded.
(() => {
  if (window.__slk || !/(^|\.)slack\.com$/.test(location.hostname)) return;
  const S = (window.__slk = { pcs: [], remote: [], recs: {}, blobs: {}, playing: {}, events: [], sockets: [] });
  const emit = (name, data) => { try { window.__slkEvent && window.__slkEvent(JSON.stringify({ name, data })); } catch (e) {} };
  S.emit = emit;

  // Slack keeps microphone processing settings per browser, in localStorage. Its noise suppression (Amazon Voice
  // Focus) removes music and tones, and when joining a huddle in progress it left our synthetic microphone silent.
  // This profile is thrown away with the session, so the account's real devices keep their settings.
  try {
    if (location.hostname === "app.slack.com") {
      const prefs = JSON.parse(localStorage.getItem("devicePrefs") || "{}");
      localStorage.setItem("devicePrefs", JSON.stringify({ ...prefs, version: "0.1", audio: { enableAGC: false, enableNoiseSuppression: false } }));
    }
  } catch (e) {}

  // Every AudioContext the client makes is kept, so a suspended one (no audio leaves the machine) can be seen and resumed.
  S.ctxs = [];
  if (window.AudioContext) {
    window.AudioContext = new Proxy(window.AudioContext, { construct(t, a) { const c = new t(...a); S.ctxs.push(c); return c; } });
  }

  // ---------- outgoing audio: everything played goes into one WebAudio destination ----------
  let ctx, micDest, recDest, selfTap;
  function audio() {
    if (!ctx) {
      ctx = new AudioContext({ sampleRate: 48000 });
      micDest = ctx.createMediaStreamDestination();
      recDest = ctx.createMediaStreamDestination();
      selfTap = ctx.createGain(); selfTap.gain.value = 0; selfTap.connect(recDest);
      const keep = ctx.createConstantSource(); keep.offset.value = 0; keep.connect(micDest); keep.connect(recDest); keep.start();
      S.ctx = ctx;
    }
    if (ctx.state !== "running") ctx.resume();
    return ctx;
  }

  // ---------- outgoing video: one canvas is the camera; files and images are drawn onto it ----------
  let canvas, g, camStream, shareCanvas, sg, shareStream;
  function makeCanvas(w, h) {
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const x = c.getContext("2d"); x.fillStyle = "#101418"; x.fillRect(0, 0, w, h);
    return [c, x];
  }
  function camera() {
    if (!canvas) {
      [canvas, g] = makeCanvas(1280, 720);
      camStream = canvas.captureStream(30);
      let n = 0; // repaint one pixel so the encoder keeps getting frames from a still picture
      setInterval(() => { g.fillStyle = n++ % 2 ? "#101418" : "#101419"; g.fillRect(0, 0, 2, 2); }, 200);
    }
    return camStream;
  }
  function share() {
    if (!shareCanvas) {
      [shareCanvas, sg] = makeCanvas(1920, 1080);
      shareStream = shareCanvas.captureStream(15);
      let n = 0;
      setInterval(() => { sg.fillStyle = n++ % 2 ? "#101418" : "#101419"; sg.fillRect(0, 0, 2, 2); }, 200);
    }
    return shareStream;
  }
  function fit(x, c, src, sw, sh) {
    const r = Math.min(c.width / sw, c.height / sh), w = sw * r, h = sh * r;
    x.fillStyle = "#000"; x.fillRect(0, 0, c.width, c.height);
    x.drawImage(src, (c.width - w) / 2, (c.height - h) / 2, w, h);
  }

  const md = navigator.mediaDevices;
  if (md) {
    const realGUM = md.getUserMedia.bind(md);
    S.realGUM = realGUM;
    md.getUserMedia = async (c) => {
      const tracks = [];
      if (c && c.audio) { audio(); tracks.push(micDest.stream.getAudioTracks()[0].clone()); }
      if (c && c.video) tracks.push(camera().getVideoTracks()[0].clone());
      emit("gum", { audio: !!(c && c.audio), video: !!(c && c.video) });
      return new MediaStream(tracks);
    };
    md.getDisplayMedia = async () => {
      emit("gdm", {});
      return new MediaStream([share().getVideoTracks()[0].clone()]);
    };
  }

  // ---------- the huddle runs in a pop-up window opened by the client: keep it reachable and hooked ----------
  S.popups = [];
  const realOpen = window.open;
  window.open = function (...a) {
    const w = realOpen.apply(this, a);
    if (w) {
      S.popups.push(w);
      try {
        if (w.navigator.mediaDevices && md) { w.navigator.mediaDevices.getUserMedia = md.getUserMedia; w.navigator.mediaDevices.getDisplayMedia = md.getDisplayMedia; }
        w.RTCPeerConnection = window.RTCPeerConnection;
        w.AudioContext = window.AudioContext;
      } catch (e) {}
      emit("popup", {});
    }
    return w;
  };
  S.docs = () => {
    const out = [];
    S.popups.forEach((w) => { try { if (!w.closed && w.document) out.push(w.document); } catch (e) {} });
    out.reverse(); out.push(document);
    return out;
  };
  S.q = (sel) => { for (const d of S.docs()) { const e = d.querySelector(sel); if (e) return e; } return null; };
  S.qa = (sel) => S.docs().flatMap((d) => [...d.querySelectorAll(sel)]);
  S.click = (sel) => { const e = S.q(sel); if (!e || e.disabled) return false; e.click(); return true; };
  // State is read from data-qa names and aria-pressed, never from labels: those follow the account's language.
  const has = (btn, inner) => { const e = S.q("[data-qa=" + btn + "]"); return e ? !!e.querySelector("[data-qa=" + inner + "]") : null; };
  const pressed = (btn) => { const e = S.q("[data-qa=" + btn + "]"); return e ? e.getAttribute("aria-pressed") === "true" : null; };
  S.ui = () => ({
    url: location.href,
    in_huddle: !!S.q("[data-qa=huddle_toolbar__leave_button]"),
    preview: !!S.q("[data-qa=huddle_invite_window_with_preview_content_join_button]"),
    mic: has("segmented-mute-button-main", "huddle_mic_icon_mute"),
    camera: has("huddle_camera_huddle_toolbar", "huddle_video_icon_camera_on"),
    share: pressed("huddle_toolbar_screenshare_button"),
    audio_contexts: S.ctxs.map((c) => c.state).filter((s) => s !== "closed"),
    peer: S.pcs.map((p) => p.connectionState).filter((s) => s !== "closed"),
    playing: Object.keys(S.playing).map((i) => ({ id: i, target: S.playing[i].target, at: S.playing[i].el.currentTime })),
    recording: Object.keys(S.recs).map((i) => ({ id: i, kind: S.recs[i].kind, tracks: S.recs[i].tracks() })),
    listening: S.listener ? { ...S.listener.cfg, tracks: S.listener.tracks() } : null,
    remote: S.tracks().filter((t) => t.state === "live").map((t) => t.kind + (t.muted ? ":muted" : "")),
  });

  // ---------- files pushed in from the CLI ----------
  S.put = (id, b64) => {
    const bin = atob(b64), u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    (S.blobs[id] = S.blobs[id] || []).push(u);
    return u.length;
  };
  const blobUrl = (id, mime) => { const b = new Blob(S.blobs[id], { type: mime }); delete S.blobs[id]; return URL.createObjectURL(b); };

  // Play an audio or video file into the huddle. target: "mic" (audio only), "camera" or "share".
  // replace: when this file starts, stop whatever else is playing to the same target, so one clip follows another
  // on the camera without a gap or two files drawing over each other.
  S.play = (id, mime, target, loop, replace) => new Promise((resolve, reject) => {
    const isVideo = target !== "mic";
    const el = document.createElement(isVideo ? "video" : "audio");
    el.src = blobUrl(id, mime); el.loop = !!loop; el.playsInline = true; el.preload = "auto";
    const a = audio(), node = a.createMediaElementSource(el);
    node.connect(micDest); node.connect(selfTap);
    const done = (why) => { if (!S.playing[id]) return; delete S.playing[id]; try { node.disconnect(); } catch (e) {} URL.revokeObjectURL(el.src); emit("played", { id, why, target }); };
    S.playing[id] = { el, target, stop: () => { el.pause(); done("stopped"); } };
    el.onended = () => done("ended");
    el.onerror = () => { done("error"); reject(new Error("media error " + (el.error && el.error.message))); };
    if (isVideo) {
      const [c, x] = target === "share" ? (share(), [shareCanvas, sg]) : (camera(), [canvas, g]);
      const draw = () => { if (!S.playing[id]) return; if (el.videoWidth) fit(x, c, el, el.videoWidth, el.videoHeight); el.requestVideoFrameCallback(draw); };
      el.requestVideoFrameCallback(draw);
    }
    el.onloadedmetadata = () => el.play().then(() => {
      if (replace) Object.keys(S.playing).forEach((i) => { if (i !== id && S.playing[i].target === target) S.playing[i].stop(); });
      resolve({ id, duration: isFinite(el.duration) ? el.duration : null, width: el.videoWidth || 0, height: el.videoHeight || 0, started: Date.now() });
    }, reject);
  });
  S.image = async (id, mime, target) => {
    const img = new Image(); img.src = blobUrl(id, mime); await img.decode();
    const [c, x] = target === "share" ? (share(), [shareCanvas, sg]) : (camera(), [canvas, g]);
    fit(x, c, img, img.naturalWidth, img.naturalHeight);
    return { width: img.naturalWidth, height: img.naturalHeight };
  };
  S.stopPlaying = () => { const ids = Object.keys(S.playing); ids.forEach((i) => S.playing[i].stop()); return ids.length; };

  // ---------- incoming media: remember every remote track ----------
  const RealPC = window.RTCPeerConnection;
  if (RealPC) {
    window.RTCPeerConnection = new Proxy(RealPC, {
      construct(target, args) {
        const pc = new target(...args);
        S.pcs.push(pc);
        pc.addEventListener("track", (e) => {
          const r = { track: e.track, stream: e.streams[0] || null, pc, at: Date.now() };
          S.remote.push(r);
          emit("track", { kind: e.track.kind, id: e.track.id, stream: r.stream && r.stream.id });
          Object.values(S.recs).forEach((rec) => rec.onTrack && rec.onTrack(r));
          if (S.listener) S.listener.onTrack(r);
        });
        pc.addEventListener("connectionstatechange", () => emit("pc", { state: pc.connectionState }));
        return pc;
      },
    });
  }
  // Slack sends video as VP9 with three temporal layers (L1T3), and the huddle server may pass a receiver only the
  // base layer: a quarter of the frames (5 a second instead of 20, measured), which ruins a played video. With one
  // layer (L1T1) every receiver gets every frame.
  if (window.RTCRtpSender) {
    const realSet = RTCRtpSender.prototype.setParameters;
    RTCRtpSender.prototype.setParameters = function (p, ...rest) {
      try {
        if (this.track && this.track.kind === "video" && p && p.encodings) {
          p.encodings.forEach((e) => { if (/T[23]/.test(e.scalabilityMode || "")) e.scalabilityMode = e.scalabilityMode.replace(/T[23]/, "T1"); });
        }
      } catch (e) {}
      return realSet.call(this, p, ...rest);
    };
  }
  const live = (kind) => S.remote.filter((r) => r.track.kind === kind && r.track.readyState === "live");
  S.tracks = () => S.remote.map((r) => ({ kind: r.track.kind, id: r.track.id, state: r.track.readyState, muted: r.track.muted, stream: r.stream && r.stream.id, settings: r.track.kind === "video" ? r.track.getSettings() : undefined }));

  const send = (id, blob) => blob.arrayBuffer().then((buf) => {
    const u = new Uint8Array(buf); let s = "";
    for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    window.__slkChunk(id + ":" + btoa(s));
  });
  function recorder(id, stream, mime) {
    const mr = new MediaRecorder(stream, { mimeType: mime, audioBitsPerSecond: 128000, videoBitsPerSecond: 2500000 });
    let chain = Promise.resolve();
    mr.ondataavailable = (e) => { if (e.data.size) chain = chain.then(() => send(id, e.data)); };
    mr.start(1000);
    return { mr, stop: () => new Promise((res) => { if (mr.state === "inactive") return res(); mr.onstop = () => chain.then(res); mr.stop(); }) };
  }

  // Record the mix of everyone else's audio (and, with self, what slk itself plays) to one stream.
  S.recordAudio = (id, withSelf) => {
    audio();
    const mix = ctx.createMediaStreamDestination(), seen = new Set(), nodes = [];
    const add = (r) => {
      if (r.track.kind !== "audio" || seen.has(r.track.id) || r.track.readyState !== "live") return;
      seen.add(r.track.id);
      const n = ctx.createMediaStreamSource(new MediaStream([r.track])); n.connect(mix); nodes.push(n);
    };
    S.remote.forEach(add);
    let selfNode = null;
    if (withSelf) { selfNode = ctx.createMediaStreamSource(micDest.stream); selfNode.connect(mix); }
    const keep = ctx.createConstantSource(); keep.offset.value = 0; keep.connect(mix); keep.start();
    const rec = recorder(id, mix.stream, "audio/webm;codecs=opus");
    S.recs[id] = { kind: "audio", onTrack: add, tracks: () => seen.size,
      stop: async () => { await rec.stop(); nodes.forEach((n) => n.disconnect()); selfNode && selfNode.disconnect(); keep.stop(); delete S.recs[id]; return { tracks: seen.size }; } };
    return { tracks: seen.size };
  };

  // Record each remote video track (cameras and screen shares) to its own stream id "<id>.<n>".
  S.recordVideo = (id, withAudio) => {
    const parts = [], seen = new Set();
    const add = (r) => {
      if (r.track.kind !== "video" || seen.has(r.track.id) || r.track.readyState !== "live") return;
      seen.add(r.track.id);
      const n = parts.length, tracks = [r.track];
      if (withAudio) { const a = live("audio")[0]; if (a) tracks.push(a.track); }
      const sub = id + "." + n;
      const start = () => { if (parts[n].rec || parts[n].dead) return; parts[n].rec = recorder(sub, new MediaStream(tracks), "video/webm;codecs=vp8" + (tracks.length > 1 ? ",opus" : "")); emit("recvideo", { id: sub, track: r.track.id }); };
      parts.push({ track: r.track, sub, rec: null, dead: false });
      // A muted track has no frames yet; MediaRecorder would write an empty file.
      if (r.track.muted) r.track.addEventListener("unmute", start, { once: true }); else start();
    };
    S.remote.forEach(add);
    // With audio, also record the sound on its own ("<id>.audio"): it is what is left when no camera or screen share sends frames.
    let sound = null;
    if (withAudio) { const a = live("audio")[0]; if (a) sound = recorder(id + ".audio", new MediaStream([a.track]), "audio/webm;codecs=opus"); }
    S.recs[id] = { kind: "video", onTrack: add, tracks: () => parts.filter((p) => p.rec).length,
      stop: async () => { const out = []; for (const p of parts) { p.dead = true; if (p.rec) { await p.rec.stop(); out.push({ id: p.sub, track: p.track.id, ...p.track.getSettings() }); } } if (sound) await sound.stop(); delete S.recs[id]; return { parts: out }; } };
    return { tracks: parts.length, started: parts.filter((p) => p.rec).length };
  };
  S.stopRecording = async (id) => (S.recs[id] ? S.recs[id].stop() : null);

  // ---------- listening: cut everyone else's audio into utterances ----------
  // Simple voice-activity detection on loudness: an utterance starts when the sound stays above `threshold` dBFS
  // for `onset` seconds and ends after `silence` seconds below it. Each one goes to the CLI as 16 kHz mono PCM
  // with the wall-clock times of its first and last loud block. Sound shorter than `min` seconds is dropped;
  // one longer than `max` seconds is cut there.
  S.listen = (o) => {
    if (S.listener) S.stopListening();
    audio();
    const cfg = { threshold: -45, silence: 0.7, min: 0.25, max: 30, onset: 0.08, preroll: 0.3, ...o };
    const level = Math.pow(10, cfg.threshold / 20), rate = ctx.sampleRate, RATIO = 3, BLOCK = 2048, blockS = BLOCK / rate;
    const mix = ctx.createGain(), proc = ctx.createScriptProcessor(BLOCK, 1, 1), mute = ctx.createGain(), seen = new Set(), nodes = [];
    mute.gain.value = 0; mix.connect(proc); proc.connect(mute); mute.connect(ctx.destination);
    const add = (r) => {
      if (r.track.kind !== "audio" || seen.has(r.track.id) || r.track.readyState !== "live") return;
      seen.add(r.track.id);
      const n = ctx.createMediaStreamSource(new MediaStream([r.track])); n.connect(mix); nodes.push(n);
    };
    S.remote.forEach(add);
    let pre = [], cur = null, loud = 0, count = 0;
    const finish = () => {
      const u = cur; cur = null; loud = 0;
      emit("speech", { on: false, kept: u.voiced >= cfg.min });
      if (u.voiced < cfg.min) return;
      // keep a short tail of the closing silence, then go from 48 kHz floats to 16 kHz 16-bit by averaging threes
      const keep = Math.max(1, u.blocks.length - Math.max(0, Math.floor((u.quiet - 0.15) / blockS)));
      const out = new Int16Array(Math.floor((keep * BLOCK) / RATIO));
      let k = 0;
      for (let b = 0; b < keep; b++) {
        const f = u.blocks[b];
        for (let i = 0; i + RATIO <= f.length; i += RATIO) out[k++] = Math.max(-32768, Math.min(32767, Math.round(((f[i] + f[i + 1] + f[i + 2]) / 3) * 32767)));
      }
      const bytes = new Uint8Array(out.buffer, 0, k * 2); let str = "";
      for (let i = 0; i < bytes.length; i += 0x8000) str += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      const meta = { n: ++count, rate: rate / RATIO, start: u.start, end: u.end, seconds: +((k * RATIO) / rate).toFixed(2), voiced: +u.voiced.toFixed(2), peak_db: +(20 * Math.log10(u.peak || 1e-9)).toFixed(1), cut: !!u.cut };
      try { window.__slkUtterance(JSON.stringify(meta) + "\n" + btoa(str)); } catch (e) {}
    };
    proc.onaudioprocess = (e) => {
      const f = new Float32Array(e.inputBuffer.getChannelData(0));
      let sum = 0; for (let i = 0; i < f.length; i++) sum += f[i] * f[i];
      const rms = Math.sqrt(sum / f.length), isLoud = rms >= level, now = Date.now();
      if (!cur) {
        pre.push(f); if (pre.length * blockS > cfg.preroll) pre.shift();
        loud = isLoud ? loud + blockS : 0;
        if (loud >= cfg.onset) {
          cur = { blocks: pre, start: now - Math.round(loud * 1000), end: now, voiced: loud, quiet: 0, peak: rms };
          pre = [];
          emit("speech", { on: true });
        }
        return;
      }
      cur.blocks.push(f);
      if (isLoud) { cur.voiced += blockS; cur.quiet = 0; cur.end = now; cur.peak = Math.max(cur.peak, rms); } else cur.quiet += blockS;
      const tooLong = cur.blocks.length * blockS >= cfg.max;
      if (cur.quiet >= cfg.silence || tooLong) { cur.cut = tooLong && cur.quiet < cfg.silence; finish(); }
    };
    S.listener = { cfg, onTrack: add, tracks: () => seen.size,
      stop: () => { if (cur) finish(); proc.onaudioprocess = null; nodes.forEach((n) => n.disconnect()); mix.disconnect(); proc.disconnect(); mute.disconnect(); S.listener = null; return { utterances: count }; } };
    return { ...cfg, tracks: seen.size };
  };
  S.stopListening = () => (S.listener ? S.listener.stop() : null);
})();
