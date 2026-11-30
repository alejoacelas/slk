"""Slack Lists through the web client's lists.* methods (the public slackLists.* need a bot or user token)."""
import argparse, json, re
from .reminders import rich, plain


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("lists", help="Slack Lists: list, create, show items, add/update/delete items, columns, rename, delete")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "list", "lists you can see", "slk lists list")
    p.add_argument("-n", "--limit", type=int, default=50)
    p.set_defaults(func=_ls)

    p = _p(s, "create", "create a list, optionally with extra text columns",
           "slk lists create 'Bugs' --column Status --column Owner")
    p.add_argument("name")
    p.add_argument("--column", action="append", default=[], help="add a text column (repeatable)")
    p.set_defaults(func=_create)

    p = _p(s, "show", "a list's columns and items", "slk lists show F0123ABCD\n  slk lists show F0123ABCD --archived")
    p.add_argument("list")
    p.add_argument("--archived", action="store_true", help="show archived items instead")
    p.set_defaults(func=_show)

    p = _p(s, "add", "add an item; set columns by name or id",
           "slk lists add F0123ABCD 'Fix login' --set Status=open --set Owner=@alice")
    p.add_argument("list")
    p.add_argument("title", help="value of the primary (first) column")
    p.add_argument("--set", action="append", default=[], metavar="COLUMN=VALUE",
                   help="text, number, date (YYYY-MM-DD), checkbox (true/false), person (@name or U…)")
    p.set_defaults(func=_add)

    p = _p(s, "update", "change cells of an item", "slk lists update F0123ABCD Rec0123ABCD --set Status=done")
    p.add_argument("list")
    p.add_argument("item")
    p.add_argument("--set", action="append", default=[], metavar="COLUMN=VALUE", required=True)
    p.set_defaults(func=_update)

    p = _p(s, "delete-item", "delete an item", "slk lists delete-item F0123ABCD Rec0123ABCD")
    p.add_argument("list")
    p.add_argument("item")
    p.set_defaults(func=_delete_item)

    p = _p(s, "columns", "show a list's columns", "slk lists columns F0123ABCD")
    p.add_argument("list")
    p.set_defaults(func=_columns)

    p = _p(s, "add-column", "add a column",
           "slk lists add-column F0123ABCD Due --type date\n  slk lists add-column F0123ABCD Done --type checkbox\n"
           "  slk lists add-column F0123ABCD Priority --type select --options '{\"choices\":[{\"value\":\"hi\",\"label\":\"High\",\"color\":\"red\"}]}'")
    p.add_argument("list")
    p.add_argument("name")
    p.add_argument("--type", default="text",
                   help="text (default), number, date, user, checkbox, select, email, phone, link, rating, attachment")
    p.add_argument("--options", help="column options as JSON (choices for select, format, …)")
    p.set_defaults(func=_add_column)

    p = _p(s, "rename-column", "rename a column", "slk lists rename-column F0123ABCD Status State")
    p.add_argument("list")
    p.add_argument("column")
    p.add_argument("new_name")
    p.set_defaults(func=_rename_column)

    p = _p(s, "delete-column", "delete a column and its values", "slk lists delete-column F0123ABCD Status")
    p.add_argument("list")
    p.add_argument("column")
    p.set_defaults(func=_delete_column)

    p = _p(s, "rename", "rename a list", "slk lists rename F0123ABCD 'Bugs (Q1)'")
    p.add_argument("list")
    p.add_argument("name")
    p.set_defaults(func=_rename)

    p = _p(s, "delete", "delete a list", "slk lists delete F0123ABCD")
    p.add_argument("list")
    p.set_defaults(func=_delete)


def list_id(ref: str) -> str:
    m = re.search(r"\b(F[A-Z0-9]{8,})\b", ref)
    if not m:
        raise SystemExit(f"Not a list id or URL: {ref!r}")
    return m.group(1)


def _js(args):
    return getattr(args, "json", False)


def schema(c, lid):
    f = c.call("files.info", file=lid)["file"]
    return f, (f.get("list_metadata") or {}).get("schema", [])


def find_col(cols, ref):
    for col in cols:
        if ref in (col["id"], col["key"]) or col["name"].lower() == ref.lower():
            return col
    raise SystemExit(f"No column {ref!r}; columns: " + ", ".join(c["name"] for c in cols))


def cell_value(c, col, value) -> dict:
    """One field for lists.records.create (initial_fields) / lists.cells.update, typed by the column."""
    t = col["type"]
    if t in ("text", "message", "canvas") or col.get("is_primary_column"):
        return {"rich_text": rich(value)}
    if t == "number" or t == "rating":
        return {"number": [float(value)]}
    if t == "date":
        return {"date": [value]}
    if t in ("checkbox", "todo_completed"):
        return {"checkbox": value.lower() in ("1", "true", "yes", "y", "x", "done")}
    if t in ("user", "todo_assignee"):
        from ..resolve import Resolver
        R = Resolver(c)
        return {"user": [R.user_id(u.strip()) for u in value.split(",")]}
    if t == "select":
        choices = (col.get("options") or {}).get("choices", [])
        picked = [ch["value"] for v in value.split(",") for ch in choices
                  if v.strip().lower() in (ch["value"].lower(), (ch.get("label") or "").lower())]
        if not picked:
            raise SystemExit(f"{value!r} is not an option of {col['name']}: " +
                             ", ".join(ch.get("label") or ch["value"] for ch in choices))
        return {"select": picked}
    if t == "email":
        return {"email": [value]}
    if t == "phone":
        return {"phone": [value]}
    if t == "link":
        return {"link": [{"original_url": value}]}
    return {"rich_text": rich(value)}


def show_value(f: dict) -> str:
    if f.get("text") is not None:
        return f["text"]
    for k in ("user", "select", "date", "number", "email", "phone"):
        if f.get(k) is not None:
            v = f[k]
            return ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    if "checkbox" in f:
        return "yes" if f["checkbox"] else "no"
    if f.get("rich_text"):
        return plain(f["rich_text"])
    v = f.get("value")
    return "" if v is None else str(v)


def _ls(c, args):
    out = c.call("files.list", types="lists", count=min(args.limit, 100))
    if _js(args):
        return out
    files = out.get("files", [])
    return "\n".join(f"{f['id']}  {f.get('title') or f.get('name')}  {f.get('permalink', '')}" for f in files) or "No lists."


def _create(c, args):
    out = c.call("lists.create", name=args.name)
    lid = out["list"]["id"]
    for col in args.column:
        out = c.call("lists.columns.create", list_id=lid, name=col, type="text")
    if _js(args):
        return out
    return f"created list {lid} {args.name!r} {out['list'].get('permalink', '')}"


def _records(c, lid, archived=False):
    out, cursor, recs = None, None, []
    while True:
        out = c.call("lists.records.list", list_id=lid, cursor=cursor, archived=archived or None, limit=100)
        recs += out.get("records", [])
        cursor = (out.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            return recs


def _show(c, args):
    lid = list_id(args.list)
    f, cols = schema(c, lid)
    recs = _records(c, lid, args.archived)
    if _js(args):
        return {"list": f, "records": recs}
    lines = [f"{f.get('title')} ({lid}) — {len(recs)} item(s)", "columns: " + ", ".join(col["name"] for col in cols)]
    for r in recs:
        by_col = {fl.get("column_id"): fl for fl in r.get("fields", [])}
        vals = [f"{col['name']}={show_value(by_col[col['id']])}" for col in cols if col["id"] in by_col]
        lines.append(f"{r['id']}  " + "  ".join(vals))
    return "\n".join(lines)


def _fields(c, cols, sets):
    out = []
    for kv in sets:
        k, sep, v = kv.partition("=")
        if not sep:
            raise SystemExit(f"--set needs COLUMN=VALUE, got {kv!r}")
        col = find_col(cols, k)
        out.append({"column_id": col["id"], **cell_value(c, col, v)})
    return out


def _add(c, args):
    lid = list_id(args.list)
    _, cols = schema(c, lid)
    primary = next(col for col in cols if col.get("is_primary_column"))
    fields = [{"column_id": primary["id"], **cell_value(c, primary, args.title)}] + _fields(c, cols, args.set)
    out = c.call("lists.records.create", list_id=lid, initial_fields=fields)
    return out if _js(args) else f"added {out['record']['id']}"


def _update(c, args):
    lid = list_id(args.list)
    _, cols = schema(c, lid)
    cells = [{"row_id": args.item, **f} for f in _fields(c, cols, args.set)]
    out = c.call("lists.cells.update", list_id=lid, cells=cells)
    return out if _js(args) else f"updated {len(cells)} cell(s)"


def _delete_item(c, args):
    out = c.call("lists.records.delete", list_id=list_id(args.list), id=args.item)
    return out if _js(args) else "deleted"


def _columns(c, args):
    _, cols = schema(c, list_id(args.list))
    if _js(args):
        return cols
    return "\n".join(f"{col['id']}  {col['name']}  ({col['type']}{', primary' if col.get('is_primary_column') else ''})"
                     for col in cols)


def _add_column(c, args):
    lid = list_id(args.list)
    out = c.call("lists.columns.create", list_id=lid, name=args.name, type=args.type,
                 options=json.loads(args.options) if args.options else None)
    if _js(args):
        return out
    col = find_col(out["list"]["list_metadata"]["schema"], args.name)
    return f"added column {col['id']} {args.name!r} ({args.type})"


def _rename_column(c, args):
    lid = list_id(args.list)
    _, cols = schema(c, lid)
    col = find_col(cols, args.column)
    out = c.call("lists.columns.update", list_id=lid, key=col["key"], name=args.new_name)
    return out if _js(args) else f"renamed {col['name']!r} to {args.new_name!r}"


def _delete_column(c, args):
    lid = list_id(args.list)
    _, cols = schema(c, lid)
    col = find_col(cols, args.column)
    out = c.call("lists.columns.delete", list_id=lid, key=col["key"])
    return out if _js(args) else f"deleted column {col['name']!r}"


def _rename(c, args):
    out = c.call("lists.update", id=list_id(args.list), name=args.name)
    return out if _js(args) else "renamed"


def _delete(c, args):
    out = c.call("files.delete", file=list_id(args.list))
    return out if _js(args) else "deleted"
