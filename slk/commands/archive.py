"""Local archive: mirror channels into SQLite (~/.local/share/slk/<team id>.db) and search it offline.

Sync is incremental per channel: it fetches messages newer than the last sync, and re-reads a recent window
(default 7 days) to pick up edits, deletions, reactions and new thread replies there. Threads are fetched whole
when they are new or their latest reply changed."""
import json, os, sqlite3, sys, time
from pathlib import Path
from ..client import SlackError
from ..resolve import Resolver
from .read import parser, history_range, replies, parse_when, local, author, text, message_text, chan_name

DIR = Path(os.environ.get("SLK_ARCHIVE_DIR") or Path.home() / ".local/share/slk")

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels (id TEXT PRIMARY KEY, name TEXT, kind TEXT, last_ts TEXT, synced_at REAL);
CREATE TABLE IF NOT EXISTS messages (
  channel TEXT NOT NULL, ts TEXT NOT NULL, thread_ts TEXT, top INTEGER NOT NULL DEFAULT 0,
  user TEXT, user_name TEXT, subtype TEXT, text TEXT, plain TEXT,
  reply_count INTEGER, latest_reply TEXT, edited_ts TEXT, deleted INTEGER NOT NULL DEFAULT 0,
  raw TEXT, synced_at REAL, PRIMARY KEY (channel, ts));
CREATE INDEX IF NOT EXISTS messages_thread ON messages (channel, thread_ts);
CREATE INDEX IF NOT EXISTS messages_user ON messages (user);
CREATE TABLE IF NOT EXISTS reactions (channel TEXT, ts TEXT, name TEXT, user TEXT, PRIMARY KEY (channel, ts, name, user));
CREATE TABLE IF NOT EXISTS files (id TEXT, channel TEXT, ts TEXT, name TEXT, title TEXT, filetype TEXT, size INTEGER,
  user TEXT, created REAL, permalink TEXT, PRIMARY KEY (id, channel, ts));
CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT, real_name TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(plain, user_name, content='messages', content_rowid='rowid',
  tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, plain, user_name) VALUES (new.rowid, new.plain, new.user_name); END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, plain, user_name) VALUES ('delete', old.rowid, old.plain, old.user_name); END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF plain, user_name ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, plain, user_name) VALUES ('delete', old.rowid, old.plain, old.user_name);
  INSERT INTO messages_fts(rowid, plain, user_name) VALUES (new.rowid, new.plain, new.user_name); END;
"""


def db_path(c) -> Path:
    return DIR / f"{c.team_id}.db"


def connect(c, readonly=False) -> sqlite3.Connection:
    path = db_path(c)
    if readonly:
        if not path.exists():
            raise SystemExit(f"No archive yet at {path}: run slk archive sync '#channel' first")
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        DIR.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    return db


def register(sub):
    g = sub.add_parser("archive", help="local SQLite archive of channels: sync, search, sql, stats, export",
                       description=__doc__ + f"\n\ndatabase: {DIR}/<team id>.db (one per workspace)",
                       formatter_class=__import__("argparse").RawDescriptionHelpFormatter)
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = parser(s, "sync", "mirror channels (messages, thread replies, reactions, file metadata) into the archive",
               "slk archive sync '#general' '#random'\n  slk archive sync            # every channel already archived\n"
               "  slk archive sync --all --dms\n  slk archive sync '#general' --full   # re-read everything")
    p.add_argument("channels", nargs="*", help="#name, @user, id; none = re-sync the channels already in the archive")
    p.add_argument("--all", action="store_true", help="every public and private channel you are a member of")
    p.add_argument("--dms", action="store_true", help="also your DMs and group DMs")
    p.add_argument("--window", type=float, default=7, help="days re-read for edits, deletions, reactions, replies (default 7)")
    p.add_argument("--full", action="store_true", help="re-read each channel's whole history and every thread")
    p.add_argument("--since", help="first sync of a channel: start at this date (default: its whole history)")
    p.set_defaults(func=_sync)

    p = parser(s, "search", "full-text search of the archive (SQLite FTS5 syntax: words, \"phrases\", OR, NOT, pre*)",
               "slk archive search budget\n  slk archive search '\"travel stipend\" OR per-diem' --in '#general' --after 2026-11-01\n"
               "  slk archive search deadline --from alice -n 50")
    p.add_argument("query")
    p.add_argument("--in", dest="channels", action="append", help="channel (#name or id); repeatable")
    p.add_argument("--from", dest="user", help="author: U… id, or part of their name")
    p.add_argument("--after", help="date/time (YYYY-MM-DD, ISO, 3d, Slack ts…)")
    p.add_argument("--before", help="date/time; a bare date includes that whole day")
    p.add_argument("--deleted", action="store_true", help="include messages deleted in Slack since they were archived")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.set_defaults(func=_search)

    p = parser(s, "sql", "run a read-only SQL query on the archive",
               "slk archive sql 'SELECT user_name, count(*) n FROM messages GROUP BY 1 ORDER BY n DESC LIMIT 10'\n"
               "tables: channels, messages (raw = Slack's JSON), reactions, files, users, messages_fts")
    p.add_argument("query")
    p.set_defaults(func=_sql)

    p = parser(s, "stats", "what the archive holds, per channel", "slk archive stats")
    p.set_defaults(func=_stats)

    p = parser(s, "export", "export a channel's archived messages (with thread replies) as JSON lines, oldest first",
               "slk archive export '#general' --jsonl general.jsonl\n  slk archive export '#general' --jsonl - | jq .text")
    p.add_argument("channel")
    p.add_argument("--jsonl", required=True, metavar="PATH", help="output file, or - for stdout")
    p.add_argument("--deleted", action="store_true", help="include messages deleted in Slack since they were archived")
    p.set_defaults(func=_export)


# ---------- sync ----------

def _targets(c, R, db, args):
    ids = [R.channel_id(ch) for ch in args.channels]
    types = []
    if args.all:
        types += ["public_channel", "private_channel"]
    if args.dms:
        types += ["im", "mpim"]
    if types:
        for ch in c.paginate("users.conversations", "channels", types=",".join(types), exclude_archived=True, limit=None):
            ids.append(ch["id"])
    if not ids and not types:
        ids = [r["id"] for r in db.execute("SELECT id FROM channels ORDER BY name")]
        if not ids:
            raise SystemExit("Nothing archived yet: name channels (slk archive sync '#general') or use --all / --dms")
    return list(dict.fromkeys(ids))


def _sync(c, args):
    R = Resolver(c)
    db = connect(c)
    with db:
        db.executemany("INSERT OR REPLACE INTO users (id, name, real_name) VALUES (?, ?, ?)",
                       [(u["id"], u["name"], u["real_name"]) for u in R.load_users().values()])
    report = []
    for ch in _targets(c, R, db, args):
        t0 = time.time()
        try:
            r = _sync_channel(c, R, db, ch, args)
        except SlackError as e:  # one unreadable channel (left, no access) must not stop the rest; reported below
            r = {"channel": ch, "name": chan_name(R, ch), "error": str(e)}
        r["seconds"] = round(time.time() - t0, 1)
        report.append(r)
        if not getattr(args, "json", False):
            print(_report_line(r), flush=True)
    failed = [r for r in report if r.get("error")]
    if getattr(args, "json", False):
        print(json.dumps(report, indent=1, ensure_ascii=False))
    else:
        print(f"archive: {db_path(c)}")
    if failed:
        raise SystemExit(f"{len(failed)} of {len(report)} channels failed to sync")
    return None


def _label(name):
    return name if name.startswith("@") else "#" + name


def _report_line(r):
    if r.get("error"):
        return f"{_label(r['name'])}: failed: {r['error']}"
    return (f"{_label(r['name'])}: {r['new']} new, {r['updated']} updated, {r['deleted']} deleted, "
            f"{r['threads']} threads read ({r['seconds']}s)")


def _sync_channel(c, R, db, ch, args):
    name = chan_name(R, ch)
    row = db.execute("SELECT last_ts FROM channels WHERE id = ?", (ch,)).fetchone()
    last = row["last_ts"] if row else None
    now = time.time()
    if args.full or not last:
        oldest = parse_when(args.since) if (args.since and not last) else None
    else:
        oldest = f"{min(float(last), now - args.window * 86400):.6f}"
    msgs = history_range(c, ch, 0, oldest=oldest)
    known = {r["ts"]: dict(r) for r in db.execute(
        "SELECT ts, raw IS NOT NULL AS has, latest_reply, reply_count, edited_ts, plain FROM messages WHERE channel = ?",
        (ch,))}
    stats = {"channel": ch, "name": name, "new": 0, "updated": 0, "deleted": 0, "threads": 0}
    seen = set()
    with db:
        for m in msgs:
            seen.add(m["ts"])
            k = known.get(m["ts"])
            _upsert(db, R, ch, m, top=1, known=known, stats=stats)
            if m.get("reply_count") and (args.full or not k or k["latest_reply"] != m.get("latest_reply")
                                         or k["reply_count"] != m.get("reply_count")):
                thread = replies(c, ch, m["ts"])
                stats["threads"] += 1
                got = set()
                for r in thread[1:]:
                    got.add(r["ts"])
                    _upsert(db, R, ch, r, top=0, known=known, stats=stats)
                gone = db.execute("SELECT ts FROM messages WHERE channel = ? AND thread_ts = ? AND ts != ? AND top = 0 "
                                  "AND deleted = 0", (ch, m["ts"], m["ts"])).fetchall()
                for g in gone:
                    if g["ts"] not in got:
                        db.execute("UPDATE messages SET deleted = 1 WHERE channel = ? AND ts = ?", (ch, g["ts"]))
                        stats["deleted"] += 1
        # top-level messages in the re-read range that Slack no longer returns were deleted
        lo = oldest or "0"
        for r in db.execute("SELECT ts FROM messages WHERE channel = ? AND top = 1 AND deleted = 0 AND CAST(ts AS REAL) >= ?",
                            (ch, float(lo))).fetchall():
            if r["ts"] not in seen:
                db.execute("UPDATE messages SET deleted = 1 WHERE channel = ? AND ts = ?", (ch, r["ts"]))
                stats["deleted"] += 1
        newest = max([m["ts"] for m in msgs] + ([last] if last else []), key=float, default=None)
        kind = "dm" if ch.startswith("D") else "channel"
        db.execute("INSERT INTO channels (id, name, kind, last_ts, synced_at) VALUES (?, ?, ?, ?, ?) "
                   "ON CONFLICT(id) DO UPDATE SET name = excluded.name, last_ts = excluded.last_ts, "
                   "synced_at = excluded.synced_at", (ch, name, kind, newest, now))
    return stats


def _upsert(db, R, ch, m, top, known, stats):
    raw = json.dumps(m, ensure_ascii=False)
    plain = text(R, message_text(m))
    names = " ".join(f.get("name") or f.get("title") or "" for f in m.get("files", []))
    if names:
        plain = (plain + "\n" + names).strip()
    k = known.get(m["ts"])
    edited = (m.get("edited") or {}).get("ts")
    if not k:
        stats["new"] += 1
    elif k["edited_ts"] != edited or k["plain"] != plain or k["reply_count"] != m.get("reply_count"):
        stats["updated"] += 1
    thread_ts = m.get("thread_ts")
    db.execute("""INSERT INTO messages (channel, ts, thread_ts, top, user, user_name, subtype, text, plain, reply_count,
                  latest_reply, edited_ts, deleted, raw, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)
                  ON CONFLICT(channel, ts) DO UPDATE SET thread_ts = excluded.thread_ts, top = max(top, excluded.top),
                  user = excluded.user, user_name = excluded.user_name, subtype = excluded.subtype, text = excluded.text,
                  plain = excluded.plain, reply_count = excluded.reply_count, latest_reply = excluded.latest_reply,
                  edited_ts = excluded.edited_ts, deleted = 0, raw = excluded.raw, synced_at = excluded.synced_at""",
               (ch, m["ts"], thread_ts, top, m.get("user") or m.get("bot_id"), author(R, m), m.get("subtype"),
                m.get("text"), plain, m.get("reply_count"), m.get("latest_reply"), edited, raw, time.time()))
    known[m["ts"]] = {"ts": m["ts"], "latest_reply": m.get("latest_reply"), "reply_count": m.get("reply_count"),
                      "edited_ts": edited, "plain": plain}
    db.execute("DELETE FROM reactions WHERE channel = ? AND ts = ?", (ch, m["ts"]))
    db.executemany("INSERT OR IGNORE INTO reactions (channel, ts, name, user) VALUES (?, ?, ?, ?)",
                   [(ch, m["ts"], r["name"], u) for r in m.get("reactions", []) for u in r.get("users", [])])
    db.execute("DELETE FROM files WHERE channel = ? AND ts = ?", (ch, m["ts"]))
    db.executemany("INSERT OR IGNORE INTO files (id, channel, ts, name, title, filetype, size, user, created, permalink) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?)",
                   [(f.get("id"), ch, m["ts"], f.get("name"), f.get("title"), f.get("filetype"), f.get("size"),
                     f.get("user"), f.get("created"), f.get("permalink")) for f in m.get("files", []) if f.get("id")])


# ---------- reading the archive ----------

def _channel_ids(db, refs):
    ids = []
    for ref in refs:
        if ref[:1] in "CDG" and ref.isupper() and ref.isalnum():
            ids.append(ref)
            continue
        row = db.execute("SELECT id FROM channels WHERE name = ? OR name = ?", (ref.lstrip("#"), ref)).fetchone()
        if not row:
            raise SystemExit(f"{ref!r} is not in the archive (slk archive stats lists what is)")
        ids.append(row["id"])
    return ids


def _search(c, args):
    db = connect(c, readonly=True)
    where, params = ["messages_fts MATCH ?"], [args.query]
    if args.channels:
        ids = _channel_ids(db, args.channels)
        where.append(f"m.channel IN ({','.join('?' * len(ids))})")
        params += ids
    if args.user:
        u = args.user.lstrip("@")
        if u[:1] in "UWB" and u.isupper() and u.isalnum():
            where.append("m.user = ?")
            params.append(u)
        else:
            where.append("(m.user_name LIKE ? OR m.user IN (SELECT id FROM users WHERE name LIKE ? OR real_name LIKE ?))")
            params += [f"%{u}%"] * 3
    if args.after:
        where.append("CAST(m.ts AS REAL) >= ?")
        params.append(float(parse_when(args.after)))
    if args.before:
        where.append("CAST(m.ts AS REAL) <= ?")
        params.append(float(parse_when(args.before, end=True)))
    if not args.deleted:
        where.append("m.deleted = 0")
    sql = (f"SELECT m.channel, ch.name AS channel_name, m.ts, m.thread_ts, m.user, m.user_name, m.plain, m.deleted, "
           f"snippet(messages_fts, 0, '[', ']', '…', 24) AS snippet FROM messages_fts "
           f"JOIN messages m ON m.rowid = messages_fts.rowid LEFT JOIN channels ch ON ch.id = m.channel "
           f"WHERE {' AND '.join(where)} ORDER BY CAST(m.ts AS REAL) DESC LIMIT ?")
    try:
        rows = [dict(r) for r in db.execute(sql, params + [args.limit])]
    except sqlite3.OperationalError as e:
        raise SystemExit(f"search: {e} (FTS5 syntax: quote phrases and words with punctuation, e.g. '\"per-diem\"')")
    if getattr(args, "json", False):
        return rows
    out = []
    for r in rows:
        thread = f"  (in thread {r['thread_ts']})" if r["thread_ts"] and r["thread_ts"] != r["ts"] else ""
        gone = "  [deleted]" if r["deleted"] else ""
        out.append(f"{local(r['ts'])}  #{r['channel_name'] or r['channel']}  {r['user_name']}: "
                   f"{' '.join(r['snippet'].split())}   [{r['ts']}]{thread}{gone}")
    return "\n".join(out) or "(no matches)"


def _sql(c, args):
    db = connect(c, readonly=True)
    try:
        cur = db.execute(args.query)
    except sqlite3.Error as e:
        raise SystemExit(f"sql: {e}")
    rows = cur.fetchall()
    cols = [d[0] for d in cur.description or []]
    if getattr(args, "json", False):
        return [dict(zip(cols, r)) for r in rows]
    return "\n".join(["\t".join(cols)] + ["\t".join("" if v is None else str(v).replace("\n", " ") for v in r)
                                          for r in rows])


def _stats(c, args):
    db = connect(c, readonly=True)
    rows = [dict(r) for r in db.execute("""
        SELECT ch.id, ch.name, ch.synced_at, count(m.ts) AS messages, sum(m.top) AS top_level,
               sum(CASE WHEN m.top = 0 THEN 1 ELSE 0 END) AS replies, sum(m.deleted) AS deleted,
               min(CAST(m.ts AS REAL)) AS oldest, max(CAST(m.ts AS REAL)) AS newest,
               (SELECT count(*) FROM files f WHERE f.channel = ch.id) AS files,
               (SELECT count(*) FROM reactions r WHERE r.channel = ch.id) AS reactions
        FROM channels ch LEFT JOIN messages m ON m.channel = ch.id GROUP BY ch.id ORDER BY ch.name""")]
    path = db_path(c)
    if getattr(args, "json", False):
        return {"path": str(path), "bytes": path.stat().st_size, "channels": rows}
    lines = [f"{path}  ({path.stat().st_size / 1e6:.1f} MB, {len(rows)} channels, "
             f"{sum(r['messages'] or 0 for r in rows)} messages)"]
    for r in rows:
        lines.append(f"{_label(r['name'])}  {r['messages']} messages ({r['top_level'] or 0} top-level, {r['replies'] or 0} replies, "
                     f"{r['deleted'] or 0} deleted), {r['files']} files, {r['reactions']} reactions; "
                     f"{local(r['oldest'], '%Y-%m-%d')} → {local(r['newest'], '%Y-%m-%d')}; synced {local(r['synced_at'])}")
    return "\n".join(lines)


def _export(c, args):
    db = connect(c, readonly=True)
    ch = _channel_ids(db, [args.channel])[0]
    rows = db.execute("SELECT raw, deleted FROM messages WHERE channel = ? " + ("" if args.deleted else "AND deleted = 0 ")
                      + "ORDER BY CAST(ts AS REAL)", (ch,)).fetchall()
    fh = sys.stdout if args.jsonl == "-" else open(os.path.expanduser(args.jsonl), "w")
    try:
        for r in rows:
            m = json.loads(r["raw"])
            m["channel"] = ch
            if r["deleted"]:
                m["slk_deleted"] = True
            fh.write(json.dumps(m, ensure_ascii=False) + "\n")
    finally:
        if fh is not sys.stdout:
            fh.close()
    if args.jsonl == "-":
        return None
    return {"channel": ch, "messages": len(rows), "path": args.jsonl} if getattr(args, "json", False) \
        else f"wrote {len(rows)} messages to {args.jsonl}"
