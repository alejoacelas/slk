# slk

Slack from the command line, through your own browser session.

`slk` calls the same internal methods the Slack web app calls, so it reaches what the app
reaches: unreads, drafts, saved items, scheduled messages, canvases (including editing
them), lists, workflows, huddles with audio and video recording, and Slack AI. Most of
that is closed to official API tokens. It is made for AI agents such as Claude Code and
Codex, and for people who would rather stay in the terminal. It is plain Python with no
dependencies.

## Install

```bash
uv tool install git+https://github.com/alejoacelas/slk
# or
pipx install git+https://github.com/alejoacelas/slk
```

Needs Python 3.10 or newer. Two optional extras:

- **Google Chrome**, for the sign-in window, huddles and canvas editing.
- **ffmpeg**, for huddle audio and video files.

Developed and tested on macOS. Huddles are untested on Linux.

## Sign in

```bash
slk auth login
```

A Chrome window opens on Slack's sign-in page. It uses a separate Chrome profile that slk
keeps in `~/.config/slk/chrome-profile`, so your everyday browser is not touched. Sign in
as you usually do, to one workspace or several. If Slack offers to open the desktop app,
choose to use Slack in the browser.

<img src="docs/img/auth-login-window.png" width="720" alt="The Chrome window slk opens, on Slack's sign-in page">

Once Slack has loaded, slk saves the session to `~/.config/slk/session.json` (readable
only by you), prints the workspaces it found and closes the window:

```console
$ slk auth login
Sign in to Slack in the Chrome window that just opened (sign in to as many workspaces as you like).
If Slack offers to open the desktop app, choose to use Slack in your browser; slk continues once
Slack has loaded there.
{
 "T0CN1G56NUE": {
  "name": "Alejo sandbox",
  "domain": "alejosandbox"
 }
}
```

Check it worked:

```console
$ slk auth
{
 "team": "Alejo sandbox",
 "team_id": "T0CN1G56NUE",
 "user": "alejoacelas",
 "user_id": "U0CMX8EAR27",
 "url": "https://alejosandbox.slack.com/"
}
```

Later on:

- `slk auth refresh` rereads the tokens without opening a window. Run it if Slack starts
  answering `invalid_auth`.
- `slk auth login --workspace https://myteam.slack.com` adds another workspace.
- `slk auth logout` deletes the saved session.

### Use an API user token when a browser session expires

To opt a workspace in, add its team ID (from `slk auth workspaces`) and a 1Password
secret reference to `~/.config/slk/api-fallback.json`:

```json
{"T0123456789": "op://My Vault/Slack API/user_token"}
```

When Slack rejects the browser session, slk prints a notice on stderr and runs
`op-agent read` on that reference. It checks the token's workspace and, when known,
the signed-in user before retrying. This works for message and file search,
conversation history, replies, info, listing and members, and user, group and team
lookups, subject to the token's scopes. Auth checks, writes and internal methods
still require the browser session. Remove a workspace's entry to disable the fallback.

### Without the sign-in window: `slk auth paste`

Use this on a machine with no Chrome, or over SSH. You copy two values out of a browser
where you already use Slack. Chrome is shown; other browsers have the same panels.

Open <https://app.slack.com> signed in, then open DevTools (Cmd+Opt+I on macOS,
Ctrl+Shift+I elsewhere).

**1. The token.** Go to **Application** (1), then **Local storage** >
**https://app.slack.com** (2). Type `localConfig` in the filter and click the
`localConfig_v2` row (3). In the tree below, open `teams`, then your workspace's ID (4).
Copy the `token` value (5) without its quotes. It starts with `xoxc-`.

![DevTools: Application, Local storage, localConfig_v2, teams, token](docs/img/auth-paste-token.png)

**2. The cookie.** Still in **Application** (1), go to **Cookies** >
**https://app.slack.com** (2) and click the row named `d` (3). Copy its value. It starts
with `xoxd-`. If there is also a row named `dbd`, copy that value too: newer sign-ins need
both, and Slack answers HTTP 403 without it.

![DevTools: Application, Cookies, the d cookie](docs/img/auth-paste-cookie.png)

**3. Paste both.** What you type stays hidden.

```console
$ slk auth paste
xoxc token (input hidden):
d cookie (input hidden):
dbd cookie, if your browser has one (input hidden, Enter to skip):
{
 "T0CN1G56NUE": {
  "name": "Alejo sandbox",
  "domain": "alejosandbox"
 }
}
```

For another workspace, run `slk auth paste` again with that workspace's token. The cookie
is the same. A pasted token stops working when you sign out of Slack in that browser.

### More than one workspace

`slk auth workspaces` lists the workspaces you are signed in to. Pick one per command with
`slk -w myteam ...` (subdomain, name or team ID), with `SLK_TEAM=myteam`, or for good
with `echo myteam > ~/.config/slk/default`.

## Tour

`slk --help` lists every command. `slk COMMAND --help` shows its options with examples.
Add `--json` to any command for Slack's raw JSON.

A conversation can be written as `#name`, `@person`, an ID or a message permalink.
The number in brackets after each message is its timestamp, which is how you point at
that message in other commands.

### Catch up

```console
$ slk catchup
== Mentions (0 unread)
  none

== Threads (0 unread replies)

== Unread conversations (1)
  #launch
    19:05  Alejo Acelas: Kickoff for the docs site launch. Target: *Friday 4 Dec, 10:00*.   [1796065529.760689]
    19:05  Alejo Acelas: Staging is up at https://staging.example.com. Please click through the pricing page before Thursday.   [1796065531.299629]
           2 replies (last 30 Nov 19:05)
    19:05  Alejo Acelas: Decision: we ship Friday at 10:00. The rollback steps are in the launch plan canvas.   [1796065539.262179]
           :white_check_mark: Alejo Acelas
    19:11  Slackbot: Alejo Acelas made updates to a canvas tab:   [1796065889.951279]

== Saved items due within a day (0)
```

Each part also has its own command: `slk unreads`, `slk mentions`, `slk threads`,
`slk activity`, `slk later`. Reading does not mark anything read; `slk mark '#launch'` does.

### Read

```console
$ slk history '#launch' -n 5 --threads
── Mon 30 Nov 2026
19:05  Alejo Acelas: Kickoff for the docs site launch. Target: *Friday 4 Dec, 10:00*.   [1796065529.760689]
19:05  Alejo Acelas: Staging is up at https://staging.example.com. Please click through the pricing page before Thursday.   [1796065531.299629]
       3 replies (last 30 Nov 19:20)
    │ 19:05  Alejo Acelas: Pricing page: the annual toggle still shows monthly prices.   [1796065535.967039]
    │ 19:05  Alejo Acelas: Fixed in the last deploy. Can you check again?   [1796065537.619859]
    │ 19:20  Alejo Acelas: Checked again, the annual toggle is right now.   [1796066446.945439]
19:05  Alejo Acelas: Decision: we ship Friday at 10:00. The rollback steps are in the launch plan canvas.   [1796065539.262179]
       :white_check_mark: Alejo Acelas
19:11  Slackbot: Alejo Acelas made updates to a canvas tab:   [1796065889.951279]
19:20  Alejo Acelas: Redirects are tested: all 212 old URLs land on the new pages.   [1796066445.379949]
```

```bash
slk history @alice --since 3d              # a DM, the last three days
slk history '#launch' --since 2026-11-01 --limit 0   # everything since a date
slk thread '#launch' 1796065531.299629     # one thread; a permalink works too
slk tail --channel '#launch'               # new messages live, as they arrive
```

### Search

Slack's own search modifiers work: `in:`, `from:`, `after:`, `has:link`, `is:thread`.

```console
$ slk search 'pricing in:#launch'
2 of 2 messages for: pricing in:#launch
2026-11-30 19:05  #launch  Alejo Acelas: Pricing page: the annual toggle still shows monthly prices.
    https://alejosandbox.slack.com/archives/C0CN6EN0B5X/p1796065535967039?thread_ts=1796065531.299629
2026-11-30 19:05  #launch  Alejo Acelas: Staging is up at https://staging.example.com. Please click through the pricing page before Thursday.
    https://alejosandbox.slack.com/archives/C0CN6EN0B5X/p1796065531299629?thread_ts=1796065531.299629
```

`slk search files report`, `slk search people alice` and `slk search channels launch`
search the other kinds.

### Post and schedule

```console
$ slk post '#launch' 'Redirects are tested: all 212 old URLs land on the new pages.'
posted https://alejosandbox.slack.com/archives/C0CN6EN0B5X/p1796066445379949

$ slk post '#launch' 'Checked again, the annual toggle is right now.' --thread 1796065531.299629
posted https://alejosandbox.slack.com/archives/C0CN6EN0B5X/p1796066446945439?thread_ts=1796065531.299629&cid=C0CN6EN0B5X

$ slk schedule '#launch' 'tomorrow 9:00' 'Launch is on Friday. Reply here with anything that blocks it.'
scheduled Dr0CMPB9HRU7  send 2026-12-01 09:00  #launch: Launch is on Friday. Reply here with anything that blocks it.

$ slk scheduled cancel Dr0CMPB9HRU7
cancelled Dr0CMPB9HRU7
```

Scheduled messages show up in Slack's own Scheduled view, because slk schedules them the
way the app does. Also here: `slk edit`, `slk delete`, `slk react`, `slk pin`,
`slk forward`, `slk upload`, `slk drafts create` and `slk later add`.

### Canvases

Create a canvas from markdown and add it to a channel as a tab:

```console
$ slk canvas create 'Launch runbook' --markdown '## Before\n- [ ] Freeze the old site\n- [ ] Test redirects\n\n## Rollback\nPoint DNS back to the old host.' --tab '#launch'
created canvas F0CNZ412S0G 'Launch runbook' https://alejosandbox.slack.com/docs/T0CN1G56NUE/F0CNZ412S0G; added as a tab in #launch
```

Edit part of it and leave the rest alone. Editing runs Slack's own editor in a hidden
Chrome, so it needs Chrome installed.

```console
$ slk canvas edit F0CNZ412S0G --replace-section 'Rollback' --with 'Point DNS back to the old host, then post in #launch.' --quiet
replace section done (F0CNZ412S0G)

$ slk canvas edit F0CNZ412S0G --find 'Test redirects' --replace 'Test redirects (done, 212 URLs)' --quiet
replaced 1 occurrence (F0CNZ412S0G)

$ slk canvas edit F0CNZ412S0G --append '## Owners\n- Redirects: Alejo'
append done; F0CNZ412S0G now reads:

# Launch runbook

## Before

- [ ] Freeze the old site
- [ ] Test redirects (done, 212 URLs)

## Rollback

Point DNS back to the old host, then post in #launch.

## Owners

- Redirects: Alejo
```

`slk canvas read F0CNZ412S0G` prints a canvas as markdown. `slk canvas list` lists them.

### Huddles

Join a huddle, or start one, then speak into it and record it. Joining starts a hidden
Chrome that runs the Slack web client, so this needs Chrome, and ffmpeg for the files.

```console
$ slk huddle join '#launch'
{
 "joined": "C0CN6EN0B5X",
 "huddle": "R0CN2PVLBHC",
 "members": [
  "U0CMX8EAR27"
 ],
 "thread_ts": "1796066536.489729",
 "mic": true,
 "camera": false,
 "session": "alejosandbox"
}

$ slk huddle record standup.m4a --with-self
{
 "id": "r1",
 "kind": "audio",
 "out": "/Users/you/standup.m4a",
 "tracks": 1,
 "note": "recording until `slk huddle stop-recording` or `slk huddle leave`"
}

$ slk huddle say 'Redirects are tested. We ship on Friday at ten.'
{
 "id": "f2",
 "duration": 2.873896,
 "width": 0,
 "height": 0,
 "target": "mic",
 "finished": true
}

$ slk huddle leave
{
 "left": true,
 "channel": "C0CN6EN0B5X",
 "recordings": [
  {
   "id": "r1",
   "kind": "audio",
   "files": [
    {
     "path": "/Users/you/standup.m4a",
     "seconds": 14.4,
     "bytes": 236316
    }
   ]
  }
 ]
}
```

**Tell everyone in the huddle before you record or capture it.** Recording people without
their consent is illegal in many places, including most of Europe and several US states,
and slk shows them no recording indicator.

`huddle record` saves what the other people say; `--with-self` adds what you play.
`slk huddle capture call.mp4` saves each camera and screen share as video.
`slk huddle play` and `slk huddle video` send an audio or video file into the huddle.
`slk huddle listen DIR` writes a WAV file per sentence the others say, which is what a
program needs to answer them.
`slk huddle notes on` turns on Slack's AI notes, and `slk huddle notes` fetches them
afterwards. Starting a huddle in a DM rings the other person.

### Local archive

Copy channels into a local SQLite database, then search them offline or query them with SQL.

```console
$ slk archive sync '#launch'
#launch: 3 new, 1 updated, 0 deleted, 1 threads read (1.4s)
archive: ~/.local/share/slk/T0CN1G56NUE.db

$ slk archive search 'redirects OR rollback'
2026-11-30 19:20  #launch  Alejo Acelas: [Redirects] are tested: all 212 old URLs land on the new pages.   [1796066445.379949]
2026-11-30 19:05  #launch  Alejo Acelas: Decision: we ship Friday at 10:00. The [rollback] steps are in the launch plan canvas.   [1796065539.262179]

$ slk archive sql 'SELECT user_name, count(*) n FROM messages GROUP BY 1 ORDER BY n DESC LIMIT 10'
user_name	n
Alejo Acelas	9
Slackbot	1
```

Run `slk archive sync` again to fetch what is new. `--all --dms` takes every conversation
you are in.

### Anything else: `slk call`

Every method the web app can call is one command away:

```console
$ slk call rooms.getLink channel_id=C0CN6EN0B5X
{
 "ok": true,
 "link": "https://app.slack.com/huddle/T0CN1G56NUE/C0CN6EN0B5X"
}
```

[`catalog/methods.json`](catalog/methods.json) lists 1,689 methods with what each does,
its parameters and which kind of token Slack accepts for it. Of the 648 that were probed,
513 accept only the browser session. To look one area up:

```bash
jq -r '.[] | select(.area=="huddles") | "\(.name)\t\(.tokens.acceptance)"' catalog/methods.json
```

### Read-only mode

Set `SLK_READONLY=1` and slk refuses every call that would change something:

```console
$ SLK_READONLY=1 slk post '#launch' 'this is refused'
{"ok": false, "method": "chat.postMessage", "error": "refused_by_SLK_READONLY"}
```

### The rest

| Area | Commands |
| --- | --- |
| Channels and people | `channels`, `channel`, `dm`, `users`, `lookup`, `usergroup` |
| Files | `upload`, `download`, `files` |
| You | `me`, `status`, `presence`, `dnd`, `prefs`, `profile`, `reminder`, `remind-me` |
| Lists and workflows | `lists`, `workflow` |
| Slack AI | `ai summarize`, `ai thread`, `ai ask` (needs a plan with Slack AI) |
| Workspace admin | `admin`, `emoji` |
| Pins and bookmarks | `pin`, `unpin`, `pins`, `bookmark` |

## Use it from an AI agent

Install slk and sign in on the machine where the agent runs. Then tell the agent it
exists. Put this in `AGENTS.md` or `CLAUDE.md`, or turn it into a skill:

```markdown
## Slack

Use the `slk` command for anything in Slack. `slk --help` lists the commands and
`slk COMMAND --help` shows options and examples. Add `--json` for raw output.

- Start with `slk catchup` to see what is new.
- Conversations are written as `#name`, `@person`, an ID or a permalink.
- For anything without a command, use `slk call METHOD key=value`.
- Before you post, react, edit or delete, show me where and the exact text, and wait for my yes.
- If Slack answers `invalid_auth`, run `slk auth refresh` and try again.
```

For an agent that should only read, set `SLK_READONLY=1` in its environment. Then no
prompt can make it post.

## How it works

When you sign in to Slack in a browser, Slack gives the page two things: a session token
that starts with `xoxc-`, one per workspace, and a cookie named `d` (plus `dbd` on newer sign-ins). The web app sends both
with every request. slk saves them at sign-in and sends them the same way, to the same
methods, so Slack treats it as the web app.

Huddles and canvas editing go further. They need Slack's own code running, so slk starts
a hidden Chrome with the Slack web client and drives it. [`slk/media/NOTES.md`](slk/media/NOTES.md)
describes how huddles work.

## When something fails

Errors go to stderr as one line of JSON with Slack's error code and a `hint` that says
what to do next. The exit code is 3 when the saved session no longer works, 1 for
anything else.

| Error | What to do |
|---|---|
| `invalid_auth`, `token_revoked` (exit 3) | `slk auth refresh`, then retry. If that fails, `slk auth login`. |
| `http_403` (exit 3) | A device-bound session expired. `slk auth refresh`; if it recurs, `slk auth login`. |
| `account_inactive`, `user_removed_from_team` | You lost access to that workspace: `slk auth forget WORKSPACE`. |
| `not_allowed_token_type` | That public method needs an official app token. Use the slk command for it, or the web client's method from `catalog/methods.json`. |
| `channel_not_found`, `not_in_channel` | Check the name, or join first. |
| `refused_by_SLK_READONLY` | `SLK_READONLY=1` is set. |

## Caveats

- **Unofficial.** These are Slack's internal methods, with no promise of stability.
  A Slack release can break a command without notice.
- **Device-bound sessions.** Since 16 November 2026, Slack binds new Chrome and Edge
  sign-ins to the device: it adds a cookie (`dbd`) that lasts 30 minutes and that only
  that browser can renew, so a copied session stops working within the hour.
  `slk auth login` signs in with that Chrome feature turned off, so Slack issues its
  ordinary long-lived session. If your workspace admin enforces device binding, or Slack
  stops accepting unbound sessions, slk sessions will expire quickly. On Enterprise Grid,
  admins can see and sign out unofficial clients.
- **It acts as you.** Everything slk does shows up in Slack as done by you. A huddle
  session shows you as active and marks the conversation it opens as read.
- **The session is as sensitive as your password.** Anyone with
  `~/.config/slk/session.json` can use Slack as you until you sign out. Keep it off shared
  machines and out of repositories. slk's Chrome profile in
  `~/.config/slk/chrome-profile` stays signed in as well.
- **Use it only on workspaces where you are allowed to.** The organisation that owns a
  workspace decides which apps may reach its data, and Slack's terms bind you to its
  policies. slk skips that app approval and its admins cannot see it, and `archive sync`
  copies their messages onto your machine. On a workspace you do not own, such as an
  employer's or a client's, ask an admin first.
