"""Workspace administration as far as an owner/admin can go from the web client: members and roles, invitations,
settings, access logs, installed apps, Slack Connect. Plan-dependent features (guests, analytics) fail with
Slack's own error on plans that lack them."""
import argparse, json
from datetime import datetime
from ..resolve import Resolver


def _p(sub, name, help, example):
    p = sub.add_parser(name, help=help, description=help, epilog="example:\n  " + example,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="raw JSON output")
    return p


ROLE_METHODS = {"member": "users.admin.setRegular", "admin": "users.admin.setAdmin", "owner": "users.admin.setOwner",
                "guest": "users.admin.setRestricted", "single-channel-guest": "users.admin.setUltraRestricted"}


def register(sub):
    g = sub.add_parser("admin", help="workspace admin: info, members, invite, invites, revoke-invite, resend-invite, "
                                     "deactivate, reactivate, role, settings, set, access-logs, apps, connect, analytics")
    s = g.add_subparsers(dest="action", metavar="ACTION", required=True)

    p = _p(s, "info", "workspace name, plan, member counts, owners and admins", "slk admin info")
    p.set_defaults(func=_info)

    p = _p(s, "members", "members with their role (owner, admin, member, guest, bot, deactivated)",
           "slk admin members\n  slk admin members --role guest\n  slk admin members --role deactivated")
    p.add_argument("--role", choices=["owner", "admin", "member", "guest", "single-channel-guest", "bot", "deactivated"])
    p.set_defaults(func=_members)

    p = _p(s, "invite", "invite people by email as members or guests",
           "slk admin invite ana@example.org\n  slk admin invite ana@example.org bo@example.org --channels '#general,#proj'\n"
           "  slk admin invite ana@example.org --guest --channels '#proj'\n"
           "  slk admin invite ana@example.org --single-channel-guest --channels '#proj'")
    p.add_argument("emails", nargs="+")
    p.add_argument("--channels", help="channels to add them to, comma-separated (required for guests)")
    kind = p.add_mutually_exclusive_group()
    kind.add_argument("--guest", action="store_true", help="multi-channel guest (paid plans)")
    kind.add_argument("--single-channel-guest", action="store_true", help="single-channel guest (paid plans)")
    p.add_argument("--message", help="custom message in the invitation email")
    p.set_defaults(func=_invite)

    p = _p(s, "invites", "pending invitations (or --accepted)", "slk admin invites\n  slk admin invites --accepted")
    p.add_argument("--accepted", action="store_true")
    p.set_defaults(func=_invites)

    p = _p(s, "revoke-invite", "cancel a pending invitation", "slk admin revoke-invite 12780176299728")
    p.add_argument("invite_id", help="id from `slk admin invites`")
    p.set_defaults(func=_revoke)

    p = _p(s, "resend-invite", "send a pending invitation again", "slk admin resend-invite 12780176299728")
    p.add_argument("invite_id")
    p.set_defaults(func=_resend)

    p = _p(s, "deactivate", "deactivate a member's account", "slk admin deactivate @ana")
    p.add_argument("user")
    p.set_defaults(func=_deactivate)

    p = _p(s, "reactivate", "reactivate a deactivated account as a full member", "slk admin reactivate @ana")
    p.add_argument("user")
    p.set_defaults(func=_reactivate)

    p = _p(s, "role", "change someone's role", "slk admin role @ana admin\n  slk admin role @ana member\n"
                                               "  slk admin role @ana single-channel-guest --channel '#proj'")
    p.add_argument("user")
    p.add_argument("role", choices=list(ROLE_METHODS))
    p.add_argument("--channel", help="the channel a single-channel guest keeps")
    p.set_defaults(func=_role)

    p = _p(s, "settings", "workspace settings (team prefs); --grep filters by name",
           "slk admin settings --grep who_can\n  slk admin settings --grep channel")
    p.add_argument("--grep")
    p.set_defaults(func=_settings)

    p = _p(s, "set", "change one workspace setting (team.prefs.set); VALUE is parsed as JSON when it looks like JSON",
           "slk admin set display_real_names true\n  slk admin set who_can_post_general admin")
    p.add_argument("name")
    p.add_argument("value")
    p.set_defaults(func=_set)

    p = _p(s, "access-logs", "recent sign-ins (user, IP, device)", "slk admin access-logs -n 50")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.set_defaults(func=_access_logs)

    p = _p(s, "apps", "apps installed in the workspace", "slk admin apps")
    p.set_defaults(func=_apps)

    p = _p(s, "analytics", "a channel's analytics (paid plans)", "slk admin analytics '#general'")
    p.add_argument("channel")
    p.set_defaults(func=_analytics)

    c = s.add_parser("connect", help="Slack Connect: invitations, connected organizations, accept, decline")
    cs = c.add_subparsers(dest="connect_action", metavar="ACTION", required=True)
    p = _p(cs, "invites", "Slack Connect invitations, incoming and outgoing",
           "slk admin connect invites\n  slk admin connect invites --incoming")
    p.add_argument("--incoming", action="store_true", help="only invitations to you")
    p.add_argument("--all", action="store_true", help="include expired and accepted ones")
    p.set_defaults(func=_connect_invites)
    p = _p(cs, "orgs", "organizations you share channels or DMs with", "slk admin connect orgs")
    p.set_defaults(func=_connect_orgs)
    p = _p(cs, "accept", "accept an incoming channel invitation",
           "slk admin connect accept I0123ABCD --channel-name partner-proj")
    p.add_argument("invite_id")
    p.add_argument("--channel-name", help="name for the channel on your side (default: the inviter's name)")
    p.add_argument("--private", action="store_true", help="make it private on your side")
    p.set_defaults(func=_connect_accept)
    p = _p(cs, "decline", "decline an incoming channel invitation", "slk admin connect decline I0123ABCD")
    p.add_argument("invite_id")
    p.set_defaults(func=_connect_decline)


def _js(a):
    return getattr(a, "json", False)


def _d(ts):
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M") if ts else "-"


def role_of(u):
    if u.get("deleted"):
        return "deactivated"
    if u.get("is_bot") or u.get("id") == "USLACKBOT":
        return "bot"
    if u.get("is_primary_owner") or u.get("is_owner"):
        return "owner"
    if u.get("is_admin"):
        return "admin"
    if u.get("is_ultra_restricted"):
        return "single-channel-guest"
    if u.get("is_restricted"):
        return "guest"
    return "member"


def _info(c, args):
    t = c.call("team.info")["team"]
    counts = c.call("team.counts").get("users", {})
    adm = c.call("team.admins.list")
    if _js(args):
        return {"team": t, "counts": counts, "admins": adm}
    R = Resolver(c)
    return "\n".join([f"{t['name']} ({t['domain']}.slack.com, {t['id']})",
                      "  members: " + ", ".join(f"{k}={v}" for k, v in counts.items()),
                      f"  primary owner: {R.user_name(adm['primary_owner']) if adm.get('primary_owner') else '-'}",
                      "  owners: " + (", ".join(R.user_name(u) for u in adm.get("owners", [])) or "-"),
                      "  admins: " + (", ".join(R.user_name(u) for u in adm.get("admins", [])) or "-")])


def _members(c, args):
    users = list(c.paginate("users.list", "members", limit=None))
    if args.role:
        users = [u for u in users if role_of(u) == args.role]
    if _js(args):
        return users
    return "\n".join(f"{u['id']}  {role_of(u):<20} {u.get('real_name') or u.get('name')}  "
                     f"{(u.get('profile') or {}).get('email') or ''}".rstrip() for u in users) or "Nobody."


def _invite(c, args):
    kind = "ultra_restricted" if args.single_channel_guest else "restricted" if args.guest else "regular"
    if kind != "regular" and not args.channels:
        raise SystemExit("guests need --channels")
    R = Resolver(c)
    chans = ",".join(R.channel_id(x.strip()) for x in args.channels.split(",")) if args.channels else None
    out = c.call("users.admin.inviteBulk", invites=[{"email": e, "type": kind, "mode": "manual"} for e in args.emails],
                 channels=chans, custom_message=args.message)
    if _js(args):
        return out
    lines = [f"{i['email']}: {'invited' if i.get('ok') else i.get('error')}" for i in out.get("invites", [])]
    if kind != "regular":
        lines.append("(check `slk admin invites`: on plans without guests Slack sends a full-member invitation)")
    return "\n".join(lines)


def _invites(c, args):
    out = c.call("users.admin.fetchInvitesHistory", type="accepted" if args.accepted else "pending")
    if _js(args):
        return out
    R = Resolver(c)
    return "\n".join(f"{i['id']}  {i['email']}  {i.get('invite_type')}  sent {_d(i['date_create'])} by "
                     f"{R.user_name(i['inviter']['id']) if i.get('inviter') else '?'}"
                     + (f"  accepted {_d(i['date_accepted'])}" if i.get("date_accepted") else "")
                     for i in out.get("invites", [])) or "No invitations."


def _revoke(c, args):
    out = c.call("users.admin.revokeInvitation", invite_id=args.invite_id)
    return out if _js(args) else "revoked"


def _resend(c, args):
    out = c.call("users.admin.resendInvitation", invite_id=args.invite_id)
    return out if _js(args) else "resent"


def _deactivate(c, args):
    out = c.call("users.admin.setInactive", user=Resolver(c).user_id(args.user))
    return out if _js(args) else f"deactivated {args.user}"


def _reactivate(c, args):
    out = c.call("users.admin.setRegular", user=Resolver(c).user_id(args.user))
    return out if _js(args) else f"reactivated {args.user} as a member"


def _role(c, args):
    uid = Resolver(c).user_id(args.user)
    params = {"user": uid}
    if args.role == "single-channel-guest":
        if not args.channel:
            raise SystemExit("--channel is required for a single-channel guest")
        params["channel"] = Resolver(c).channel_id(args.channel)
    out = c.call(ROLE_METHODS[args.role], **params)
    return out if _js(args) else f"{args.user} is now {args.role}"


def _settings(c, args):
    prefs = c.call("team.prefs.get")["prefs"]
    if args.grep:
        prefs = {k: v for k, v in prefs.items() if args.grep in k}
    if _js(args):
        return prefs
    return "\n".join(f"{k} = {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in sorted(prefs.items()))


def _set(c, args):
    v = args.value
    if v[:1] in "[{" or v in ("true", "false", "null") or v.lstrip("-").isdigit():
        v = json.loads(v)
    v = json.dumps(v) if isinstance(v, (dict, list)) else ("true" if v is True else "false" if v is False else str(v))
    out = c.call("team.prefs.set", name=args.name, value=v)
    if _js(args):
        return out
    now = (out.get("prefs") or c.call("team.prefs.get")["prefs"]).get(args.name)
    return f"{args.name} = {now if isinstance(now, str) else json.dumps(now)}"


def _access_logs(c, args):
    out = c.call("team.accessLogs", count=min(args.limit, 1000))
    if _js(args):
        return out
    return "\n".join(f"{_d(l['date_last'])}  {l.get('username')}  {l.get('ip')}  {l.get('count')}x  "
                     f"{(l.get('user_agent') or '')[:60]}" for l in out.get("logins", [])[:args.limit])


def _apps(c, args):
    out = c.call("admin.apps.installed.list")
    if _js(args):
        return out
    return "\n".join(f"{a['id']}  {a.get('name')}" + (f"  — {a['description']}" if a.get("description") else "")
                     for a in out.get("apps", [])) or "No apps installed."


def _analytics(c, args):
    out = c.call("admin.analytics.channels.modal", channel_id=Resolver(c).channel_id(args.channel))
    return out if _js(args) else json.dumps({k: v for k, v in out.items() if k != "ok"}, indent=1, ensure_ascii=False)


def _connect_invites(c, args):
    out = c.call("connectInvites.list")
    inv = out.get("connect_invites", [])
    if args.incoming:
        inv = [i for i in inv if i.get("direction") == "incoming"]
    for i in inv:   # Slack leaves an accepted invitation at "sent"; the acceptance is in its own list
        acc = i.get("acceptances") or []
        if acc:
            state = acc[-1].get("approval_status")
            i["status"] = "accepted" if state == "approved" else f"accepted ({state})"
    if not args.all:
        inv = [i for i in inv if i.get("status") not in ("expired", "accepted", "revoked", "approved")]
    if _js(args):
        return inv
    lines = []
    for i in inv:
        ch = (i.get("channel") or {}).get("name")
        team = (i.get("inviting_team") or (i.get("invite") or {}).get("inviting_team") or {}).get("name")
        email = (i.get("invite") or {}).get("recipient_email") or i.get("recipient_email")
        # An incoming invitation is told apart by who sent it; an outgoing one by who it went to.
        who = (team and f"from {team}") or email if i.get("direction") == "incoming" else (email and f"to {email}") or team
        lines.append(f"{(i.get('invite') or {}).get('id') or i.get('id')}  {i.get('direction')}  {i.get('status')}  "
                     f"{i.get('invite_type')}  {'#' + ch if ch else ''}  {who or ''}  {_d(i.get('date_last_updated'))}")
    return "\n".join(lines) or "No open Slack Connect invitations."


def _connect_orgs(c, args):
    out = c.call("team.connectedOrgs.list")
    if _js(args):
        return out
    return "\n".join(f"{o['team_id']}  {o.get('team_name')}  public={o.get('public_channel_count')} "
                     f"private={o.get('private_channel_count')} dms={o.get('im_channel_count')} "
                     f"group-dms={o.get('mpim_channel_count')}" for o in out.get("organizations", [])) or "None."


def _connect_invite(c, invite_id):
    return next((i for i in c.call("connectInvites.list").get("connect_invites", [])
                 if invite_id in ((i.get("invite") or {}).get("id"), i.get("id"))), {})


def _connect_accept(c, args):
    inv = _connect_invite(c, args.invite_id)
    name = args.channel_name or (inv.get("channel") or {}).get("name")
    if not name:
        raise SystemExit("give --channel-name")
    # The browser session accepts by the invitation's signature; with invite_id alone Slack answers invite_not_found.
    sig = (inv.get("invite") or {}).get("sig")
    out = c.call("conversations.acceptSharedInvite", channel_name=name, is_private=args.private, free_trial_accepted=True,
                 **({"sig": sig} if sig else {"invite_id": args.invite_id}))
    return out if _js(args) else f"accepted; channel #{name}"


def _connect_decline(c, args):
    # Like accepting, this goes by the invitation's signature: with invite_id Slack answers missing_argument.
    sig = (_connect_invite(c, args.invite_id).get("invite") or {}).get("sig")
    if not sig:
        raise SystemExit(f"no open invitation {args.invite_id} (see slk admin connect invites --incoming)")
    out = c.call("conversations.ignoreInvite", sig=sig)
    return out if _js(args) else "declined"
