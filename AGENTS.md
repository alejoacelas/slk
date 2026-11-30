# slk

A Slack command-line client that uses the browser session (an `xoxc-` token plus the `d`
cookie), so it can call the same internal methods the Slack web app does. Goal: everything
a member or admin can do in Slack, from the command line.

- Credentials: `slk auth refresh` reads every signed-in workspace's token and the `d` cookie
  from the agent Chrome on mac-air-2 (`agent-chrome`) and writes `~/.config/slk/session.json`
  (mode 600). The same JSON lives in 1Password: account my.1password.com, vault `mac-agents`,
  item "Slack browser session" (`6htpbine6xwa2axwxelyz6d644`), field `session`. Never print it.
- Code: `slk/client.py` is the only place that talks HTTP. Each file in `slk/commands/`
  registers one area's subcommands through `register(sub)`. `slk call METHOD k=v` reaches
  any method.
- `catalog/methods.json` records each method: what it does, its parameters, which token
  types Slack accepts for it, and whether it was tested live and how.
- Test only in private `zz-slk-*` channels in AI Uplift, in the sandbox workspace, and in the
  DM between Alejo's AI Uplift and Impact Ops accounts. The Impact Ops account
  (`-w impactopsworkspace`) is the second test user. Never message, react to, edit or
  invite anyone else.
- Public repository: keep tokens, captured traffic and workspace content out of it.
