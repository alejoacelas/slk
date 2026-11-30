"""Prepare media for the huddle browser and finish recordings: text to speech, ffmpeg conversion, duration."""
import mimetypes, os, shutil, subprocess, tempfile

AUDIO_OK = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
            ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac", ".weba": "audio/webm"}
VIDEO_OK = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm"}   # mp4 needs Google Chrome, not Chromium
IMAGE_OK = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
AUDIO_OUT = (".wav", ".mp3", ".m4a", ".ogg", ".opus", ".flac", ".weba")


def ffmpeg(*args: str) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("this needs ffmpeg: install it (macOS `brew install ffmpeg`, Debian/Ubuntu `apt install ffmpeg`)")
    r = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + r.stderr.strip()[-400:])


def duration(path: str) -> float | None:
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        return round(float(r.stdout.strip()), 2)
    except ValueError:
        return None


def speak(text: str, tmp: str, voice: str | None = None) -> str:
    """Synthesize text to a WAV file with the system voice (macOS `say`, else espeak-ng)."""
    out = os.path.join(tmp, "say.wav")
    if shutil.which("say"):
        cmd = ["say", "-o", out, "--data-format=LEI16@48000", *(["-v", voice] if voice else []), "--", text]
    elif shutil.which("espeak-ng") or shutil.which("espeak"):
        cmd = [shutil.which("espeak-ng") or shutil.which("espeak"), "-w", out, *(["-v", voice] if voice else []), "--", text]
    else:
        raise RuntimeError("no text-to-speech program found (macOS `say` or `espeak-ng`)")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not os.path.exists(out):
        raise RuntimeError("text to speech failed: " + r.stderr.strip()[-300:])
    return out


def for_browser(path: str, kind: str, tmp: str) -> tuple[str, str]:
    """Return (path, mime) of a file Chrome can play; converts other formats with ffmpeg. kind: audio|video|image."""
    ext = os.path.splitext(path)[1].lower()
    ok = {"audio": AUDIO_OK, "video": VIDEO_OK, "image": IMAGE_OK}[kind]
    if ext in ok:
        return path, ok[ext]
    if kind == "image":
        raise RuntimeError(f"unsupported image type {ext}")
    out = os.path.join(tmp, "in.wav" if kind == "audio" else "in.webm")
    if kind == "audio":
        ffmpeg("-i", path, "-vn", "-ac", "1", "-ar", "48000", out)
        return out, "audio/wav"
    ffmpeg("-i", path, "-c:v", "libvpx", "-b:v", "2M", "-deadline", "realtime", "-c:a", "libopus", out)
    return out, "video/webm"


def kind_of(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_OK:
        return "image"
    if ext in AUDIO_OK:
        return "audio"
    if ext in VIDEO_OK:
        return "video"
    t = mimetypes.guess_type(path)[0] or ""
    return t.split("/")[0] if t.split("/")[0] in ("audio", "video", "image") else "video"


def finish(raw: str, out: str) -> str:
    """Turn a MediaRecorder WebM stream into the requested file. WebM is rewritten so it has a duration and seeks."""
    ext = os.path.splitext(out)[1].lower()
    if not shutil.which("ffmpeg"):
        final = out if ext in (".webm", ".weba") else out + ".webm"
        shutil.move(raw, final)
        return final
    if ext in (".webm", ".weba", ".mkv"):
        ffmpeg("-i", raw, "-c", "copy", out)
    elif ext == ".wav":
        ffmpeg("-i", raw, "-vn", "-ar", "48000", "-ac", "1", out)
    elif ext in AUDIO_OUT:
        ffmpeg("-i", raw, "-vn", out)
    else:  # mp4, mov and anything else ffmpeg knows
        ffmpeg("-i", raw, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", out)
    os.unlink(raw)
    return out
