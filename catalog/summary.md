# slk method catalog summary

1689 methods: 1434 referenced in the web-client bundle, 361 in Slack's public Web API list (255 public methods the client never references; 1328 internal-only).

Token acceptance comes from one probe per token on AI Uplift (see tools/probe.py for the safety rules): browser = xoxc session token + d cookie, official = the xoxp user token slack-pp-cli uses. A validation error (invalid_arguments, channel_not_found, ...) or a plan/role gate (access_denied, feature_disabled, not_allowed, ...) counts as accepted: the token type got through. Refused means not_allowed_token_type, invalid_auth, missing_scope or unknown_method. "unknown method" = the browser token got unknown_method (the official token answers not_allowed_token_type before checking the name).

## By acceptance

| acceptance | methods |
|---|---|
| not probed | 1041 |
| browser only | 513 |
| both | 69 |
| official only | 28 |
| unknown method | 20 |
| neither | 18 |

Not probed (skipped, by reason): unsafe 703, no target param 338.

Errors behind "neither" (browser, official):

- not_allowed_token_type / not_allowed_token_type: 12
- not_allowed_token_type / missing_scope: 6

## By area

| area | methods | public | both | browser only | official only | neither or unknown method | not probed |
|---|---|---|---|---|---|---|---|
| admin | 177 | 133 | 0 | 0 | 0 | 0 | 177 |
| ai | 146 | 0 | 0 | 60 | 0 | 2 | 84 |
| sfdc | 101 | 0 | 1 | 47 | 0 | 2 | 51 |
| conversations | 92 | 28 | 9 | 18 | 0 | 1 | 64 |
| apps | 85 | 25 | 1 | 31 | 1 | 7 | 45 |
| files | 85 | 15 | 3 | 33 | 2 | 2 | 45 |
| users | 80 | 13 | 5 | 21 | 1 | 0 | 53 |
| client | 56 | 0 | 0 | 24 | 0 | 2 | 30 |
| workflows | 54 | 8 | 3 | 23 | 0 | 2 | 26 |
| slackbot | 50 | 7 | 0 | 19 | 0 | 2 | 29 |
| lists | 46 | 0 | 0 | 27 | 0 | 0 | 19 |
| functions | 43 | 8 | 8 | 16 | 0 | 1 | 18 |
| enterprise | 40 | 0 | 2 | 11 | 0 | 0 | 27 |
| salesHome | 31 | 0 | 0 | 15 | 0 | 3 | 13 |
| agents | 30 | 11 | 0 | 6 | 0 | 3 | 21 |
| chat | 27 | 13 | 3 | 3 | 3 | 4 | 14 |
| search | 27 | 3 | 0 | 1 | 0 | 0 | 26 |
| huddles | 24 | 0 | 0 | 6 | 0 | 0 | 18 |
| team | 24 | 9 | 2 | 9 | 4 | 0 | 9 |
| activity | 20 | 0 | 0 | 1 | 0 | 0 | 19 |
| calendar | 17 | 0 | 0 | 10 | 0 | 0 | 7 |
| quip | 15 | 0 | 1 | 11 | 0 | 0 | 3 |
| canvases | 14 | 7 | 3 | 3 | 3 | 0 | 5 |
| megaphone | 13 | 0 | 0 | 5 | 0 | 0 | 8 |
| auth | 12 | 3 | 1 | 1 | 1 | 0 | 9 |
| slackLists | 12 | 12 | 0 | 0 | 6 | 0 | 6 |
| recordChannels | 11 | 0 | 0 | 6 | 0 | 1 | 4 |
| screenhero | 10 | 0 | 0 | 1 | 0 | 0 | 9 |
| today | 10 | 0 | 0 | 1 | 0 | 1 | 8 |
| meetings | 9 | 0 | 0 | 3 | 0 | 1 | 5 |
| rooms | 9 | 0 | 0 | 2 | 0 | 0 | 7 |
| saved | 9 | 0 | 0 | 3 | 0 | 0 | 6 |
| solutions | 9 | 0 | 0 | 4 | 0 | 0 | 5 |
| usergroups | 9 | 7 | 4 | 1 | 0 | 0 | 4 |
| assistant | 8 | 5 | 0 | 1 | 1 | 0 | 6 |
| calls | 8 | 6 | 0 | 0 | 1 | 0 | 7 |
| feedback | 8 | 0 | 0 | 0 | 0 | 0 | 8 |
| sharedInvites | 8 | 0 | 1 | 1 | 0 | 0 | 6 |
| developer | 7 | 0 | 0 | 1 | 0 | 0 | 6 |
| drafts | 7 | 0 | 0 | 4 | 0 | 0 | 3 |
| subscriptions | 7 | 0 | 0 | 3 | 0 | 0 | 4 |
| views | 7 | 4 | 0 | 1 | 3 | 0 | 3 |
| workObjects | 7 | 0 | 0 | 4 | 0 | 0 | 3 |
| bookmarks | 6 | 4 | 3 | 2 | 0 | 0 | 1 |
| emailConnectorSelfServe | 6 | 0 | 0 | 3 | 0 | 0 | 3 |
| emoji | 6 | 1 | 1 | 2 | 0 | 0 | 3 |
| enterpriseSearch | 6 | 0 | 0 | 5 | 0 | 1 | 0 |
| moderation | 6 | 0 | 0 | 1 | 0 | 0 | 5 |
| oauth | 6 | 6 | 0 | 0 | 0 | 0 | 6 |
| reminders | 6 | 5 | 4 | 0 | 0 | 0 | 2 |
| teams | 6 | 0 | 1 | 3 | 0 | 0 | 2 |
| aiApps | 5 | 0 | 0 | 3 | 0 | 0 | 2 |
| blocks | 5 | 1 | 0 | 1 | 0 | 0 | 4 |
| channelSections | 5 | 0 | 0 | 0 | 0 | 0 | 5 |
| dialog | 5 | 1 | 0 | 1 | 1 | 0 | 3 |
| dnd | 5 | 5 | 0 | 0 | 0 | 0 | 5 |
| entities | 5 | 0 | 0 | 2 | 0 | 0 | 3 |
| folders | 5 | 0 | 0 | 0 | 0 | 0 | 5 |
| agentSandboxes | 4 | 0 | 0 | 1 | 0 | 0 | 3 |
| helpdesk | 4 | 0 | 2 | 1 | 0 | 0 | 1 |
| links | 4 | 0 | 0 | 3 | 0 | 0 | 1 |
| media | 4 | 0 | 0 | 3 | 0 | 0 | 1 |
| payments | 4 | 0 | 0 | 3 | 0 | 0 | 1 |
| promo | 4 | 0 | 0 | 0 | 0 | 0 | 4 |
| reactions | 4 | 4 | 2 | 0 | 1 | 0 | 1 |
| share | 4 | 0 | 0 | 2 | 0 | 0 | 2 |
| stocks | 4 | 0 | 0 | 4 | 0 | 0 | 0 |
| api | 3 | 1 | 1 | 0 | 0 | 0 | 2 |
| channels | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| directory | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| email | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| entity | 3 | 3 | 0 | 0 | 0 | 3 | 0 |
| experiments | 3 | 0 | 1 | 1 | 0 | 0 | 1 |
| helpcenter | 3 | 0 | 1 | 0 | 0 | 0 | 2 |
| onboarding | 3 | 0 | 0 | 0 | 0 | 0 | 3 |
| pins | 3 | 3 | 2 | 0 | 0 | 0 | 1 |
| records | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| retail | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| signup | 3 | 0 | 0 | 0 | 0 | 0 | 3 |
| stars | 3 | 3 | 2 | 0 | 0 | 0 | 1 |
| subteams | 3 | 0 | 0 | 1 | 0 | 0 | 2 |
| templates | 3 | 0 | 0 | 3 | 0 | 0 | 0 |
| unread | 3 | 0 | 0 | 0 | 0 | 0 | 3 |
| avatars | 2 | 0 | 0 | 0 | 0 | 0 | 2 |
| dataResidency | 2 | 0 | 0 | 0 | 0 | 0 | 2 |
| gif | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| help | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| im | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| insights | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| messages | 2 | 0 | 0 | 2 | 0 | 0 | 0 |
| mpim | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| openid | 2 | 2 | 0 | 0 | 0 | 0 | 2 |
| rtm | 2 | 2 | 0 | 0 | 0 | 0 | 2 |
| sidebar | 2 | 0 | 0 | 0 | 0 | 0 | 2 |
| signin | 2 | 0 | 0 | 0 | 0 | 0 | 2 |
| slides | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| visits | 2 | 0 | 0 | 1 | 0 | 0 | 1 |
| analytics | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| bots | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| calbootstrap | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| channelSuggestions | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| connectInvites | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| connectableContacts | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| contacts | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| dotcom | 1 | 0 | 1 | 0 | 0 | 0 | 0 |
| emails | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| feature | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| featureEligibility | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| features | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| google | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| i18n | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| inprodsurveys | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| instantSlack | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| lab | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| migration | 1 | 1 | 0 | 0 | 0 | 0 | 1 |
| platform | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| presence | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| profiling | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| schemaless | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| slackAi | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| tableau | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| threads | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| tooling | 1 | 1 | 0 | 0 | 0 | 0 | 1 |
| tractorChannelSetupTour | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| transcripts | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| ublockworkaround | 1 | 0 | 0 | 1 | 0 | 0 | 0 |
| userAlerts | 1 | 0 | 0 | 0 | 0 | 0 | 1 |

## Accepted only by the official token

- `apps.user.connection.update`: browser not_allowed_token_type (public)
- `assistant.search.info`: browser not_allowed_token_type (public)
- `auth.teams.list`: browser not_allowed_token_type (public)
- `calls.info`: browser not_allowed_token_type (public)
- `canvases.edit`: browser not_allowed_token_type (public)
- `canvases.getContent`: browser not_allowed_token_type (public)
- `canvases.sections.lookup`: browser not_allowed_token_type (public)
- `chat.scheduleMessage`: browser not_allowed_token_type (public)
- `chat.scheduledMessages.list`: browser not_allowed_token_type (public)
- `chat.unfurl`: browser not_allowed_token_type (public)
- `dialog.open`: browser not_allowed_token_type (public)
- `files.remote.info`: browser not_allowed_token_type (public)
- `files.remote.list`: browser not_allowed_token_type (public)
- `reactions.list`: browser not_allowed_token_type (public)
- `slackLists.download.get`: browser not_allowed_token_type (public)
- `slackLists.download.start`: browser not_allowed_token_type (public)
- `slackLists.items.info`: browser not_allowed_token_type (public)
- `slackLists.items.list`: browser not_allowed_token_type (public)
- `slackLists.items.update`: browser not_allowed_token_type (public)
- `slackLists.update`: browser not_allowed_token_type (public)
- `team.billableInfo`: browser not_allowed_token_type (public)
- `team.billing.info`: browser not_allowed_token_type (public)
- `team.integrationLogs`: browser not_allowed_token_type (public)
- `team.preferences.list`: browser not_allowed_token_type (public)
- `users.lookupByEmail`: browser not_allowed_token_type (public)
- `views.open`: browser not_allowed_token_type (public)
- `views.push`: browser not_allowed_token_type (public)
- `views.update`: browser not_allowed_token_type (public)
