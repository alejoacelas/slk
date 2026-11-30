"""Files: upload (getUploadURLExternal + completeUploadExternal, as the web client), download, list, info, delete."""
import mimetypes, os, sys, urllib.error, urllib.request
from ..auth import cookie_header as _cookie_header
from ..resolve import Resolver
from .read import parser, local, parse_permalink


def register(sub):
    p = parser(sub, "upload", "upload files to a channel, DM or thread",
               "slk upload '#general' report.pdf notes.txt -m 'Here are the files'\n"
               "  slk upload @alice photo.png --thread 1700000000.123456\n  cat log.txt | slk upload '#general' - --name log.txt")
    p.add_argument("channel", help="#name, @user, id, or a permalink (uploads into that message's thread)")
    p.add_argument("paths", nargs="+", help="files to upload, or - for stdin (with --name)")
    p.add_argument("-m", "--message", help="comment posted with the files (mrkdwn)")
    p.add_argument("--thread", help="thread ts to upload into")
    p.add_argument("--title", help="title (single file)")
    p.add_argument("--name", help="file name for stdin")
    p.set_defaults(func=_upload)

    p = parser(sub, "download", "download a file by id, file permalink or message permalink",
               "slk download F0123ABC\n  slk download F0123ABC -o ~/Downloads/\n"
               "  slk download https://x.slack.com/archives/C1/p1700000000123456   # all files on that message")
    p.add_argument("ref", help="F… id, files.slack.com / file permalink URL, or a message permalink")
    p.add_argument("-o", "--output", default=".", help="file or directory (default .); - writes to stdout")
    p.set_defaults(func=_download)

    p = parser(sub, "files", "list files, show one, or delete one",
               "slk files list '#general' --user me -n 20\n  slk files info F0123ABC\n  slk files delete F0123ABC")
    p.add_argument("action", nargs="?", default="list", choices=["list", "info", "delete"])
    p.add_argument("file", nargs="?", help="list: channel (same as --channel); info/delete: file id or permalink")
    p.add_argument("--channel", help="list: only files shared in this channel")
    p.add_argument("--user", help="@name, id or 'me'")
    p.add_argument("--types", help="all, spaces, snippets, images, gdocs, zips, pdfs")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.set_defaults(func=_files)


def upload_files(c, channel, paths, message=None, thread_ts=None, title=None, name=None):
    ids = []
    for path in paths:
        if path == "-":
            data, fname = sys.stdin.buffer.read(), name or "stdin.txt"
        else:
            data, fname = open(os.path.expanduser(path), "rb").read(), name if len(paths) == 1 and name else os.path.basename(path)
        u = c.call("files.getUploadURLExternal", filename=fname, length=len(data))
        ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
        req = urllib.request.Request(u["upload_url"], data=data, method="POST", headers={
            "Content-Type": ctype, "Cookie": _cookie_header(c.session), "User-Agent": c.session.get("user_agent", "Mozilla/5.0")})
        with urllib.request.urlopen(req, timeout=300) as r:
            if r.status != 200:
                raise SystemExit(f"upload of {fname} failed: HTTP {r.status}")
        ids.append({"id": u["file_id"], "title": title if title and len(paths) == 1 else fname})
    return c.call("files.completeUploadExternal", files=ids, channel_id=channel, initial_comment=message,
                  thread_ts=thread_ts)


def _upload(c, args):
    R = Resolver(c)
    perm = parse_permalink(args.channel)
    ch = perm[0] if perm else R.channel_id(args.channel)
    thread = args.thread or (perm and (perm[2] or perm[1])) or None
    out = upload_files(c, ch, args.paths, args.message, thread, args.title, args.name)
    if getattr(args, "json", False):
        return out
    return "\n".join(f"uploaded {f['id']}  {f.get('title') or f.get('name')}" for f in out.get("files", []))


def _file_ids(c, ref):
    if ref.startswith("F") and ref.isalnum():
        return [ref]
    p = parse_permalink(ref)
    if p:
        from .read import fetch_message
        return [f["id"] for f in fetch_message(c, p[0], p[1]).get("files", [])]
    for part in ref.split("/"):
        if part.startswith("F") and part[1:].isalnum() and part.isupper():
            return [part]
    raise SystemExit(f"Can't find a file id in {ref!r}")


def _download(c, args):
    done = []
    for fid in _file_ids(c, args.ref):
        f = c.call("files.info", file=fid)["file"]
        url = f.get("url_private_download") or f.get("url_private")
        if not url:
            raise SystemExit(f"{fid} has no downloadable content (mode {f.get('mode')}; external or a canvas?)")
        try:
            data = c.get(url)
        except urllib.error.URLError:  # files.slack.com occasionally drops the TLS handshake (SSL EOF); retry once
            data = c.get(url)
        if data[:15].lower().startswith(b"<!doctype html") or data[:6].lower() == b"<html>":
            raise SystemExit(f"{fid}: Slack returned a web page instead of the file (session expired? run slk auth refresh)")
        if args.output == "-":
            sys.stdout.buffer.write(data)
            return None
        out = os.path.expanduser(args.output)
        if os.path.isdir(out):
            out = os.path.join(out, f.get("name") or fid)
        with open(out, "wb") as fh:
            fh.write(data)
        done.append({"id": fid, "path": out, "bytes": len(data)})
    if getattr(args, "json", False):
        return done
    return "\n".join(f"{d['id']} -> {d['path']} ({d['bytes']} bytes)" for d in done) or "(no files)"


def _files(c, args):
    R = Resolver(c)
    if args.action == "list" and args.file:
        if args.channel and R.channel_id(args.channel) != R.channel_id(args.file):
            raise SystemExit(f"slk files list: two different channels given ({args.file!r} and --channel {args.channel!r})")
        args.channel = args.file
    if args.action in ("info", "delete"):
        if args.channel or args.user or args.types:
            raise SystemExit(f"slk files {args.action} takes only a file id; --channel/--user/--types are for list")
        if not args.file:
            raise SystemExit(f"slk files {args.action} FILE_ID")
        fid = _file_ids(c, args.file)[0]
        if args.action == "delete":
            out = c.call("files.delete", file=fid)
            return out if getattr(args, "json", False) else f"deleted {fid}"
        f = c.call("files.info", file=fid)["file"]
        if getattr(args, "json", False):
            return f
        where = [("#" + R.data["channels"].get(x, {}).get("name", x)) for x in f.get("channels", []) + f.get("groups", [])] + f.get("ims", [])
        return "\n".join(x for x in [
            f"{f['id']}  {f.get('name')}  ({f.get('pretty_type') or f.get('filetype')}, {f.get('size', 0) / 1024:.0f} KB)",
            f"title:    {f.get('title')}",
            f"by:       {R.user_name(f['user']) if f.get('user') else '?'}  {local(f.get('created'))}",
            f"shared:   {', '.join(where) or '-'}",
            f"link:     {f.get('permalink')}",
            f"download: slk download {f['id']}"] if x)
    user = None
    if args.user:
        user = c.call("auth.test")["user_id"] if args.user == "me" else R.user_id(args.user)
    files, page = [], 1
    while len(files) < args.limit:
        out = c.call("files.list", channel=R.channel_id(args.channel) if args.channel else None, user=user,
                     types=args.types, count=min(100, args.limit), page=page)
        files += out.get("files", [])
        if page >= (out.get("paging") or {}).get("pages", 1):
            break
        page += 1
    files = files[:args.limit]
    if getattr(args, "json", False):
        return files
    return "\n".join(f"{local(f.get('created'))}  {f['id']}  {f.get('name') or f.get('title')}  "
                     f"[{f.get('filetype')}, {f.get('size', 0) / 1024:.0f} KB]  by {R.user_name(f['user']) if f.get('user') else '?'}"
                     for f in files) or "(no files)"
