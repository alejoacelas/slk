"""Workflows (Workflow Builder): list, show steps, run a link/shortcut trigger, run history, templates.

Runs go through workflows.triggers.trip (the call the web client makes when you click a workflow link), so a
workflow that opens a form will start and wait for that form in Slack. History comes from
workflows.activity.list / workflows.activity.get (the builder's Activity tab)."""
import argparse, json, re, time, uuid
from datetime import datetime
from ..resolve import Resolver


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


def register(sub):
    g = sub.add_parser("workflow", help="workflows: list, show, run, runs, run-detail, templates, from-template, "
                                        "publish, unpublish, delete")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "list", "workflows you own or can edit, and the triggers you can run (or those featured in a channel)",
           "slk workflow list\n  slk workflow list --channel '#team'")
    p.add_argument("--channel", help="the workflows featured in this channel's Workflows tab")
    p.set_defaults(func=_list)

    p = _p(s, "show", "a workflow's steps, inputs and triggers", "slk workflow show Wf0123ABCD")
    p.add_argument("workflow", help="workflow id (Wf…)")
    p.set_defaults(func=_show)

    p = _p(s, "run", "run a workflow from its link/shortcut trigger",
           "slk workflow run https://slack.com/shortcuts/Ft0123/abc...\n  slk workflow run Ft0123ABCD --channel '#team'\n"
           "  slk workflow run Wf0123ABCD            # uses the workflow's link trigger")
    p.add_argument("trigger", help="shortcut URL, trigger id (Ft…) or workflow id (Wf…)")
    p.add_argument("--channel", help="channel to run it from (the workflow sees it as the channel it was used in)")
    p.set_defaults(func=_run)

    p = _p(s, "runs", "a workflow's run history", "slk workflow runs Wf0123ABCD -n 20")
    p.add_argument("workflow")
    p.add_argument("-n", "--limit", type=int, default=20)
    p.set_defaults(func=_runs)

    p = _p(s, "run-detail", "one run: each step's status and outcome", "slk workflow run-detail Wf0123ABCD Wx0123ABCD")
    p.add_argument("workflow")
    p.add_argument("execution", help="Wx… id from `slk workflow runs`")
    p.set_defaults(func=_run_detail)

    p = _p(s, "templates", "Workflow Builder templates", "slk workflow templates")
    p.set_defaults(func=_templates)

    p = _p(s, "from-template", "create an (unpublished) workflow from a template", "slk workflow from-template Wt06TJV91WFJ")
    p.add_argument("template")
    p.set_defaults(func=_from_template)

    for name, method, verb in (("publish", "functions.workflows.publish", "published"),
                               ("unpublish", "functions.workflows.unpublish", "unpublished"),
                               ("delete", "functions.workflows.delete", "deleted")):
        p = _p(s, name, f"{name} a workflow you own", f"slk workflow {name} Wf0123ABCD")
        p.add_argument("workflow")
        p.set_defaults(func=lambda c, a, m=method, v=verb: _simple(c, a, m, v))


def _js(a):
    return getattr(a, "json", False)


def _when(ts):
    ts = float(ts)
    if ts > 1e12:
        ts /= 1e6
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _list(c, args):
    if args.channel:
        ch = Resolver(c).channel_id(args.channel)
        out = c.call("workflows.featured.list", channel_ids=[ch])
        if _js(args):
            return out
        trig = [t for f in out.get("featured_workflows", []) for t in f.get("triggers", [])]
        return "\n".join(f"{t.get('id')}  {t.get('name') or t.get('title')}  {t.get('shortcut_url', '')}" for t in trig) \
            or f"No workflows featured in {args.channel}."
    wfs = c.call("functions.workflows.list")
    trig = c.call("workflows.triggers.list")
    if _js(args):
        return {"workflows": wfs.get("workflows", []), "triggers": trig.get("triggers", [])}
    by_wf = {}
    for t in trig.get("triggers", []):
        by_wf.setdefault((t.get("workflow") or {}).get("workflow_id"), []).append(t)
    lines = []
    for w in wfs.get("workflows", []):
        state = "published" if w.get("is_published") else "draft"
        lines.append(f"{w['id']}  {w.get('title')}  ({state}, {len(w.get('steps', []))} step(s))")
        for t in by_wf.pop(w["id"], []):
            lines.append(f"    {t['type']} trigger {t['id']}  {t.get('shortcut_url') or ''}".rstrip())
    for wid, ts in by_wf.items():
        for t in ts:
            lines.append(f"{wid}  {(t.get('workflow') or {}).get('title')}  {t['type']} trigger {t['id']}  "
                         f"{t.get('shortcut_url') or ''}".rstrip())
    return "\n".join(lines) or "No workflows."


def _show(c, args):
    w = c.call("functions.workflows.get", workflow_id=args.workflow)["workflow"]
    trig = [t for t in c.call("workflows.triggers.list").get("triggers", [])
            if (t.get("workflow") or {}).get("workflow_id") == args.workflow]
    # functions.workflows.get returns no steps until published edits are loaded; the list has them
    if not w.get("steps"):
        for x in c.call("functions.workflows.list").get("workflows", []):
            if x["id"] == args.workflow:
                w["steps"] = x.get("steps", [])
    if _js(args):
        return {"workflow": w, "triggers": trig}
    lines = [f"{w.get('title')} ({w['id']}) — {'published' if w.get('is_published') else 'draft'}",
             f"  {w.get('description') or ''}".rstrip()]
    for t in trig:
        lines.append(f"  trigger {t['id']} ({t['type']}) {t.get('shortcut_url') or ''}".rstrip())
    for i, st in enumerate(w.get("steps", []), 1):
        fn = st.get("function") or {}
        inputs = ", ".join(f"{k}={json.dumps(v.get('value'), ensure_ascii=False)}" for k, v in (st.get("inputs") or {}).items())
        lines.append(f"  {i}. {fn.get('title') or st.get('function_id')} [{fn.get('callback_id') or ''}]  {inputs}")
    return "\n".join(l for l in lines if l.strip())


def _trigger_url(c, ref: str) -> str:
    if ref.startswith("http"):
        return ref
    for t in c.call("workflows.triggers.list").get("triggers", []):
        if ref in (t["id"], (t.get("workflow") or {}).get("workflow_id")) and t.get("shortcut_url"):
            return t["shortcut_url"]
    if ref.startswith("Ft"):
        info = c.call("workflows.triggers.info", trigger_id=ref)["trigger"]
        if info.get("shortcut_url"):
            return info["shortcut_url"]
    raise SystemExit(f"No link trigger found for {ref!r}; pass the shortcut URL")


def _run(c, args):
    url = _trigger_url(c, args.trigger)
    ctx = {"location": "slash_command"}
    if args.channel:
        ctx["channel_id"] = Resolver(c).channel_id(args.channel)
    out = c.call("workflows.triggers.trip", url=url, context=ctx, client_token=f"slk-{uuid.uuid4().hex[:12]}")
    if _js(args):
        return out
    return f"started (trigger execution {out.get('trigger_execution_id')}, function execution " \
           f"{out.get('function_execution_id')}); see `slk workflow runs <Wf…>`"


def _runs(c, args):
    out = c.call("workflows.activity.list", workflow_id=args.workflow, limit=args.limit)
    if _js(args):
        return out
    R = Resolver(c)
    ev = out.get("workflow_events", [])[:args.limit]
    return "\n".join(f"{e['workflow_execution_id']}  {_when(e['date_created'])}  {e.get('workflow_instance_status')}"
                     f"  by {R.user_name(e['actor_id']) if e.get('actor_id') else '?'}" for e in ev) or "No runs."


def _fill(tpl: str, variables: dict, R) -> str:
    def rep(m):
        v = variables.get(m.group(1)) or {}
        val, t = v.get("value"), v.get("type")
        if t == "USER":
            return R.user_name(val)
        if t == "CHANNEL":
            return "#" + (R.load_channels().get(val, {}).get("name") or val)
        return str(val)
    return re.sub(r"\{(\w+)\}", rep, tpl or "")


def _run_detail(c, args):
    out = c.call("workflows.activity.get", workflow_id=args.workflow, workflow_execution_id=args.execution)
    if _js(args):
        return out
    e, R = out["workflow_event"], Resolver(c)
    lines = [f"{e['workflow_execution_id']}  {e.get('workflow_status')}  started {_when(e['started'])}"]
    for i, st in enumerate(e.get("step_events", []), 1):
        msg = st.get("outcome_message") or {}
        lines.append(f"  {i}. {(st.get('data') or {}).get('function_name') or st.get('function_id')}: "
                     f"{st.get('step_status')}  {_fill(msg.get('template'), msg.get('variables') or {}, R)}".rstrip())
    return "\n".join(lines)


def _templates(c, args):
    out = c.call("workflows.templates.list")
    if _js(args):
        return out
    return "\n".join(f"{t['id']}  {t['name']}: {t.get('description', '')}" for t in out.get("templates", []))


def _from_template(c, args):
    out = c.call("workflows.createFromTemplate", template_id=args.template)
    return out if _js(args) else f"created workflow {out.get('workflow_id')} (trigger {out.get('trigger_id')}); " \
                                 "set its steps in Slack, then `slk workflow publish`"


def _simple(c, args, method, verb):
    out = c.call(method, workflow_id=args.workflow)
    return out if _js(args) else verb
