# Huddles: catalog notes

Tested 30 Nov 2026 against the web client (Chime SDK for JavaScript 3.32.0), with Google Chrome 158 on macOS.

## How huddles work

Huddle state is ordinary Slack API. Media is Amazon Chime: `rooms.join` returns a standard Chime `Meeting`
and `Attendee` (with a `JoinToken`) under `call.free_willy`, and the client then runs the Chime SDK: a
protobuf websocket to `wss://signal.*.chime.aws/control/<MeetingId>`, TURN at `ice.*.chime.aws`, and one
WebRTC peer connection. Audio arrives as a single remote track for the whole huddle; each camera and each
screen share is its own remote video track. Mute and similar state travel as Chime data messages on the
topic `awareness-sync-channel`.

A member counts as joined only once the Chime session connects: the `rooms.join` reply still lists no
participants, and `sh_room_join` follows the media connection. So joining needs a real WebRTC client.
`slk huddle join` starts one: a headless Chrome running the Slack web client, signed in with the `d` cookie,
driven over the DevTools pipe (`cdp.py`, `daemon.py`). `inject.js` runs before Slack's code and

- replaces `getUserMedia` and `getDisplayMedia`, so the microphone is a WebAudio destination and the camera
  and screen share are canvases that slk plays files into;
- wraps `RTCPeerConnection` to keep every remote track, which `MediaRecorder` records;
- hooks `window.open`, because the huddle runs in a pop-up window;
- sets `localStorage.devicePrefs` to turn off Slack's noise suppression (Amazon Voice Focus) in this
  throwaway profile. With it on, a session that joined a huddle already in progress sent no audio at all
  from the synthetic microphone, and tones and music are filtered out;
- wraps `RTCRtpSender.setParameters` so video goes out with one temporal layer (`L1T1`). Slack asks for VP9
  with three (`L1T3`), and the huddle server then passed the other side only the base layer in some huddles:
  5 frames a second received of 20 sent (1 Dec 2026, read from `getStats` on both ends). With one layer the
  receiver got all 20. The cost: a receiver on a weak link can no longer be sent fewer frames.

Buttons are found by `data-qa` name and their state by inner `data-qa` names or `aria-pressed`. Labels follow
the account's language, so nothing reads them.

## Methods

| Method | Parameters | Notes |
| --- | --- | --- |
| `rooms.join` | `channel_id`, `regions`, `multidevice` | Starts the huddle if none is active. Returns `call.free_willy.{meeting,attendee}`, `huddle`, `canvas`. Called by the browser, not by slk directly. |
| `rooms.leave` | `channel_id`, `call_id`, `attendee_id` | Not used: the web client leaves by ending the Chime session. |
| `rooms.notifyMember` | `channel_id`, `user_id` | Rings a person into the active huddle. Tested. |
| `rooms.inviteResponse` | `channel_id`, `response=decline` | Declines an invitation. `reject` is not accepted. Tested. |
| `rooms.getLink` | `channel_id` | `https://app.slack.com/huddle/<team>/<channel>`. Tested. |
| `huddles.get` | `huddle_id` | Huddle record, with `transcript_file_id` (the notes canvas) once notes exist. Tested. |
| `huddles.history` | cursor | Past huddles. Leaves out huddles nobody else joined. Tested. |
| `huddles.update` | `huddle_id` plus `topic` or `background_id` | Tested. `name` is ignored. |
| `huddles.recording.start` | `huddle_id`, `summarize=true`, `recording_type` (`ai_notes_and_transcription`, `ai_notes_only`, `transcription_only`), `locale` | Starts or resumes AI notes. Without `summarize` only the transcript flag is set. Tested. |
| `huddles.recording.cancel` | `huddle_id`, `should_pause` | With `should_pause=true` pauses. Without it, deletes what was recorded and no notes are written. Tested both. |
| `huddles.knock` | `channel_id` | Asks to join a huddle in a private conversation you are not in; the web client's "Request to join". Shows under `knocks` in the room (`pending`, then `accepted`). Tested. |
| `huddles.knockResponse` | `huddle_id`, `user_id`, `response=accept` | Answers a knock; the person then sees "Huddle request approved" and can join. The value that refuses a knock was not tried. Tested. |
| `huddles.readiness` | `regions` | Returns a prewarmed Chime meeting. Creates a room as a side effect. |
| `huddles.listBackgrounds`, `huddles.getTrackUrls` | none | Backgrounds and hold music. Tested. |
| `screenhero.rooms.info` | `room` | Room record with camera and screen share lists. Works for a huddle hosted by another workspace. Tested. |
| `files.info` | `file`, `include_transcription=true` | On a `huddle_transcript` file returns `huddle_transcription.lines` (`contents`, `start_time_ms`, `user_id`). Its download URL redirects to sign-in. Tested. |
| edge cache `huddles/list` | JSON body `{token}` | `POST https://edgeapi.slack.com/cache/<team>/huddles/list`: active huddles with `active_members`. Tested. |
| edge cache `huddles/info` | `{token, channel_ids}` | The active huddle per conversation. Empty for a Slack Connect huddle hosted by the other workspace; slk then reads the conversation's `huddle_thread` message. Tested. |

Realtime events seen: `sh_room_join`, `sh_room_leave`, `sh_room_update`, `huddle_invite_cancel`,
`user_huddle_changed`, and the `huddle_thread` message that carries the `room` object and is the huddle's
thread. While in a huddle the client repeats `users.profile.set` with `huddle_state_expiration_ts` and sends
telemetry to `screenhero.rooms.proxyMeetingEvents`, `proxyLogs` and `proxyAnalytics`.

In the client bundle, not tested: `huddles.cancelKnock`, `huddles.external.*` (guest links; they answered
`external_huddles_not_enabled` in the sandbox), `huddles.agents.*`, `huddles.addSlackbot`, `huddles.scheduled.new`,
`huddles.recording.setLanguage`, `huddles.recording.auditLog`, `rooms.startTranscription`,
`rooms.stopTranscription`, `rooms.request`, `calls.request`, `calls.reject`, `screenhero.rooms.invite`,
`screenhero.rooms.refreshToken`, `screenhero.rooms.userEvent`, `screenhero.rooms.rename` (returns ok, no
visible change).

## Proved live

Two sessions on one Mac, one per test account, in the direct message between them:

- Start, join, leave, list, info, status: both accounts listed as members; an empty list after both left.
- Audio both ways: one side ran `huddle say` with a known sentence, the other `huddle record`; transcribing
  the recording returned the sentence word for word. A sine tone played with `huddle play` arrived at
  −21 dB mean.
- Video: `huddle video pattern.mp4` (ffmpeg `testsrc2` with a tone) on one side, `huddle capture --audio`
  on the other: VP8 960x540 with sound, the test pattern visible in an extracted frame. Also to `.mp4`.
- Screen share: `huddle video --share`, captured on the other side at 1920x1080; `screenshare_on` listed
  the sender.
- Invite and decline: `pending_invitees` showed `pending`, then `last_invite_status_by_user` showed
  `declined`.
- Thread: posted from both sides and read back. Topic set with `huddle topic`.

One session alone in a private test channel:

- AI notes: `huddle notes on`, 91 seconds of `huddle say`, `huddle notes pause`, `huddle leave`. About 30
  seconds later `huddle notes get` returned Slack's canvas with a correct summary and action items, and
  the full transcript.
- `huddle record --with-self`, a still image as camera, mute, camera and share toggles, `--muted --camera`.

One session and a person in the Slack web client (a second Chrome with a real camera and microphone), in a
channel huddle:

- The person joined a huddle slk started, and slk joined one already in progress. `huddle record` and
  `huddle capture --audio` took the real microphone and camera; the person's client received `huddle say`
  (measured on its incoming audio) and showed `huddle video` as slk's camera.
- With the person's camera off the remote video track stays live but muted, so no video recorder ever starts.
  `huddle capture --audio` then records the sound on its own and reports that no video arrived.
- A shared browser tab arrived as its own 1898x1080 video track and was captured. Right after a share
  starts the camera track is renegotiated, and a capture started in those seconds can miss the camera.
- `huddle invite` showed the person a ringing invitation; `huddle topic` renamed their huddle window;
  thread messages went both ways; AI notes showed them the consent dialog and the transcript named each
  speaker.
- Three participants: two slk sessions from different workspaces and the person, in a Slack Connect channel.
  Each side listed all three, and a capture wrote one file per sender. A camera that is on but showing a
  still picture sends no frames, so it gets no file.
- Slack's room record did not list the person under `participants_camera_on` while their camera was on, so
  `huddle info`'s `camera_on` cannot be trusted; `screenshare_on` was right.

## Listening and talking back (1 Dec 2026)

`huddle listen DIR` cuts the other participants' audio into utterances and writes each as a 16 kHz mono WAV.
`S.listen` in `inject.js` reads the remote audio through a `ScriptProcessorNode` in 43 ms blocks and applies
voice-activity detection on loudness alone: an utterance starts after 80 ms above the threshold (−45 dBFS by
default) and ends after 0.7 s below it; 0.3 s before the start is kept; less than 0.25 s of speech is dropped;
30 s is the longest. Each utterance reaches the daemon through the `__slkUtterance` binding with the wall-clock
times of its first and last loud block. `--follow` prints one JSON line per utterance (a long poll on the
daemon's `listen_next`), and `--events` adds `speech_start` and `speech_end` lines, so a caller knows someone is
talking before the utterance is complete. Tested between the two accounts: three spoken sentences came out as
three files and transcribed word for word.

`huddle video FILE` sends the file's sound as well as its picture (one media element feeds both the camera
canvas and the microphone). At the receiver the sound arrives after the picture: 280 ms measured with a clip of
white flashes and beeps, about 200 ms measured by lining a talking mouth up against the voice. A clip made for
lip sync should hold its picture back by that much.

`huddle video --replace` stops whatever else is playing to the same target at the moment the new file starts,
so clips can follow each other on the camera (an idle loop, then speech, then the loop again) with no gap and
without two files drawing over each other.

## Limits

- No media without the browser. A Python Chime client (protobuf signalling plus aiortc) was not attempted.
- `huddle listen` hears whatever reaches the remote audio track, including this session's own voice when it comes
  back through someone's loudspeakers and microphone. It cannot tell speakers apart.
- Audio is one mixed track, so a recording cannot separate speakers. Video files are one per sender, not
  labelled with who sent them.
- AI notes were `unavailable` in the huddle with an external (Slack Connect) participant.
- The session is a real Slack client for the account: it shows as active, marks the conversation it opens
  as read, and starting a huddle in a direct message rings the other person.
- When someone turns AI notes on, Slack asks each participant to acknowledge or leave. The session
  acknowledges.
- If the process is killed, the account stays listed as a participant until Slack times it out; the
  abandoned huddle ended about 2.5 minutes later. `huddle leave` and SIGTERM leave cleanly.
- The Chrome profile holds the session cookie while the session runs
  (`~/.cache/slk/huddle/<workspace>/profile`, mode 700) and is deleted when it stops.
- Everything rests on Slack's `data-qa` names; a client release can break joining or the toggles.
- Needs Google Chrome (Chromium cannot play mp4) and, for format conversion, ffmpeg. `huddle say` uses
  macOS `say`, else `espeak-ng`.
- Not tested: answering an incoming ring other than by `huddle join`, the "you are in this huddle on another
  device" prompt, hours-long sessions, Linux.
