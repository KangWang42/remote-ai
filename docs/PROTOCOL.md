# Protocol

## Multi-route discovery and automatic selection (Stage 1)

Each computer persists a stable 32-hex `environment_id` (`environment-id.txt`) across restarts and line changes.
The relay exposes an unauthenticated identity probe at `GET /.well-known/remote-ai` (and `/c/<space>/.well-known/remote-ai`
on public relays), returning `{"service":"remote-ai","version":"x.y.z","environment_id":"<32-hex>","online":bool,"capabilities":["routes","ws"]}`
with `Cache-Control: no-store`.

Computers running the multi-route agent advertise the `"routes"` feature, `device.environment_id`, and an ordered
`device.routes` array (`[{"kind":"lan"|"tailscale"|"tunnel"|"own","url":"https?://...","priority":int,"local_auth":bool}]`).
Public relay origins are never advertised in `device.routes`. Tailscale detection requires an adapter named `tailscale`,
an adapter carrying Tailscale's unique IPv6 ULA prefix (`fd7a:115c:a1e0::/48`), or `tailscale status --json` with
`BackendState: "Running"`, avoiding CGNAT collisions (such as Cloudflare WARP on `100.64.0.0/10`).

Authenticated viewers may call `POST /api/computer` with `{"id":"<op>","action":"routes_read"}` to retrieve
`{"environment_id","routes","local_password"}` so learned LAN/Tailscale routes can authenticate directly while
keeping credentials encrypted in Android Keystore AES-GCM (`RouteStore`). Clients verify `environment_id` on
`/.well-known/remote-ai` before sending credentials, reject loopback URLs in remote route tables, probe higher-priority
routes in parallel with a shared 500 ms head start, back off silent routes exponentially (`60s * 2^n`, capped at 30 min),
and apply a 5-minute cooldown to failed route switches.

## Pond appearance (1.7.4)

The existing Android appearance bridge accepts `pond` in `look-skin` and `look-termskin`. Native screens use the matching palette; the computer's embedded pages lazily load the local ASCII pond assets. Older computer pages fall back to their default palette for this unknown name. No relay message or terminal input contract changes. Animation pause is local to the page origin (`rcli-pond-paused`), and does not affect terminal execution. The vendored `Pond`, `PondRenderer` and `koi` API and pinned source are documented in `web/themes/README.md`.

## Android bundled pages (1.7.5)

Android packages `web/` and its licenses as APK assets. `EmbeddedPages` intercepts GET requests for manifest-listed page files at the selected connection's exact scheme, host, port and `/c/<id>/` prefix, and serves the APK copy with `no-store` and the same CSP as the relay. Relative module, font and viewer paths retain the original HTTP(S) URL. API, downloads, WebSockets, POST requests, other origins and other computer spaces remain network requests; no credentials are copied to a new origin. Unknown files are not intercepted, while a missing listed asset fails instead of mixing server and APK versions. `PageAssets` rejects encoded paths and dot segments. Updating the App therefore updates its terminal theme menu even when a public relay serves older pages. Browsers outside the App continue to use server pages.

## Optional UU desktop access (Android 1.6.6)

This adapter opens the installed `com.netease.uuremote` app (4.42.0 or newer). It does not route video through
the relay and sends no UU identifiers, accounts or bindings to the computer or relay. Windows/macOS targets
must be selected by the owner in UU; Linux, Android and iOS targets are outside the external protocol.
The reference contract is <https://github.com/netease-uuyc/uuremote-integration-guide>.

`ComputerIdentity` matches an exact saved address or an explicitly selected re-pairing record, never a name.
Each saved Android computer receives a random persistent `id`. A confirmed line change retains it; an address
collision keeps the existing destination record and removes the discarded source record's desktop binding.
Ordinary re-pairing preserves an existing record; a new address without an explicit selection creates a new one.

`DesktopStore` encrypts each opaque binding with Android Keystore AES-GCM and the record ID as associated data.
Backup is disabled. Removing a computer removes its binding and any pending request for it. Device identifiers
and callback URLs must not be logged, displayed or copied. Native screens alone initiate remote control.

`UuRemote` serializes binding and PiP requests, persisting the record, operation, random 32-hex request ID and
creation time before launching UU. Binding passes both `nonce` and a `request` query parameter in the callback;
PiP uses the preserved `request` parameter. `DesktopProtocol` validates exact scheme, authority and path,
request identity, a 15-minute maximum age, duplicate query keys and mutually exclusive success/error fields.
Pending state is consumed before applying a valid result. Unknown/malformed callbacks cannot alter bindings.
Fifteen minutes is only a local acceptance limit, not evidence of device failure: some UU dialogs wait for the user.
The user can end waiting without disconnecting UU. Late callbacks are then ignored. A cold callback restores the
corresponding computer management page; a warm callback leaves the current screen intact and shows a short result.

Callbacks: `remoteai-uu://result/bind?request=<id>` and `remoteai-uu://result/control?request=<id>`.
Full screen requests have no callback and are reported only as handed to UU. PiP success confirms its initial
start, never ongoing connectivity. `device_not_found` invalidates the binding. Unsupported PiP offers full screen
through the existing menu rather than launching another connection automatically. External links never perform
remote control or pairing without a native user action.

The native menu can copy `remoteai://computer?id=<saved-record-id>` for another app on the same phone.
Only a single `id` parameter and a known local record are accepted. The link opens computer management, does not
log in or execute anything, and contains neither credentials nor UU identifiers. Other phones cannot resolve it.
The old `remotecli://connect` QR endpoint is dispatched separately and now checks its exact host.

Compatibility: the feature works with the existing 1.6.5 computer and relay. The Windows 1.6.6 bundle is released
alongside Android for version consistency; updating a running terminal host is not required for desktop access.

Three parties: the **viewer** (the phone app's pages), the **relay** (`relay/server.py`) and the **computer**
(`agent-windows/`). The viewer and the computer both make requests to the relay; the relay never connects to
either and never runs a command. Anything that speaks this protocol can replace one of the three: another
client, or a computer-side program for macOS or Linux.

All bodies are JSON in UTF-8. Errors are `{"error": "text for the person"}` with status 400, 401, 403, 429 or 500.

## Signing in

| Request | Result |
| --- | --- |
| `POST /api/login` `{"password": "..."}` | `{"ok": true, "token": "..."}` and a cookie `rcli`. Six wrong passwords from one address, or forty in total, lock sign-in for 15 minutes (429) |
| `GET /api/session` | `{"signed_in": bool, "version": "x.y.z"}` |
| `POST /api/logout` | forgets the token |
| `POST /api/ticket` (signed in) | `{"ticket": "..."}`: a sign-in that works once, within a minute, as `POST /api/login` `{"ticket": "..."}` |

Later requests carry the cookie or `Authorization: Bearer <token>`. A token is good for 90 days from its last
use. `POST` requests must have `Content-Type: application/json`; when an `Origin` header is present it must be
the relay itself. The computer signs in the same way as the viewer.

Optional `POST` request compression: a relay that accepts `Content-Encoding: gzip` on `POST` bodies (bounded by the
same decompressed size limit as uncompressed JSON) advertises `X-RemoteCli-Accept-Encoding: gzip` on responses to
`POST /api/terminal/agent`. Older relays omit that header and continue receiving plain UTF-8 JSON.

The app passes the password to its page once as `/#p=<password>`; the page signs in and removes it.
The program on the computer opens its own window on `/?open=<terminal>#t=<ticket>` (or `/#t=<ticket>` for the list):
the page signs in with the ticket, so the password is never part of an address. A terminal shown there is the one
the phone shows; output goes to every reader and input is taken from any of them.
The code shown on the computer is `remotecli://connect?u=<address>&p=<password>&n=<computer name>`; the name is optional and lets a phone that knows several computers tell them apart (the same name with a new address replaces the old address).

## Viewer

### Overview

`GET /api/terminal` →

```json
{"device": {"online": true, "enabled": true, "workspaces": ["demo"], "tools": ["claude", "codex", "agy", "shell"], "agy_external": [1700000000000],
            "projects": [{"name": "demo", "path": "D:\\demo", "fixed": true, "exists": true, "tools": ["codex"], "kinds": ["Codex 桌面版", "终端"]}],
            "candidates": [{"name": "notes", "path": "D:\\notes", "updated": 1700000000000, "live": false, "tools": ["claude"], "kinds": ["Claude 桌面版", "终端"]}]},
 "terminals": [{"id": "...", "tool": "shell", "dir": "demo", "title": "PowerShell", "state": "running", "status": "idle", "seq": 12, "cols": 80, "rows": 24, "session": ""}],
 "sessions": [{"id": "<uuid>", "tool": "claude", "dir": "demo", "folder": "", "kind": "终端", "title": "...", "updated": 1700000000000, "live": false, "now": false, "status": "",
               "pinned": false, "hidden": false, "terminal": ""}]}
```

`quotas` (Windows program, with remote access on) say how much of each tool's usage limits its owner's account has
used, as the tools tell it (`Quotas.cs`): `[{"tool": "claude", "at": <ms>, "why": "", "windows": [{"name": "five_hour",
"used": 38.0, "resets": <seconds>}, ...]}]`. `used` is a share in percent, `resets` when the window starts anew; an
optional `group` names a secondary model pool (empty or omitted for the primary pool shown by default, so the phone can
keep secondary pools behind an expand toggle). `why` explains why a reading is unavailable. For Claude Code, the computer reads the
subscription's `/usage` windows at most every five minutes with `claude --print --output-format json /usage`.
If unavailable, it can use the chat's `rate_limit_event` or its status line. The owner's status line runs after
the computer's status line and is restored when the computer removes its hook. Every ten minutes at most, the computer
asks the Codex app-server for `account/read` and `account/rateLimits/read`. Where the selected provider does not use
OpenAI login, it inspects `config/read` locally to distinguish an external API from a local runtime. A Codex reading
may include `billing`. `{"type":"api","balance":"12.5","unit":"USD"}` reports the balance and unit from a compatible
provider. Windows makes a read-only HTTPS `GET` to `<base_url>/usage` with the selected provider's configured bearer
credential and parses `balance` (or `remaining`) and `unit`. The query discards redirects. `{"type":"api"}` alone
identifies API billing when a numeric balance is unavailable. `{"type":"credits","balance":"12.5"}` or
`{"type":"credits","unlimited":true}` describes extra Codex credits reported with the ChatGPT rate limits.
A running Codex conversation also sends `account/rateLimits/updated`; with an API-key provider every turn carries
`primary`, `secondary` and `credits` as null. Such an update is ignored so it does not replace the balance read above.
The `/usage` convention is also used by [Cockpit Tools 1.4.2](https://github.com/jlcodes99/cockpit-tools/blob/v1.4.2/src-tauri/src/commands/codex_model_provider_commands.rs).
Antigravity CLI is asked by
`agy -p /usage --output-format json` (with `AGY_CLI_DISABLE_AUTO_UPDATE=true`) at most every ten minutes, reporting the
Gemini/Neon group as the primary pool (`five_hour`, `seven_day`) and other model groups with `group`. The relay keeps
at most four entries of eight windows and accepts only the listed Codex billing fields. Account identities and credentials stay on the computer.

`workspaces` are the project names a terminal may be started in. `candidates` are folders that are no projects and
have conversations of Claude Code or Codex, for a project to be made of (`project_add` with the `path`): at most 40,
the ones in use (`live`) first, then by when they were last used. `kinds` says by what a folder is used, in the
computer's own words for the phone to show and search: a desktop app (`Codex 桌面版`, `Claude 桌面版`), an editor
(`编辑器`), a terminal (`终端`); a computer of an earlier version says none. The Windows computer leaves out a folder
that only a desktop app uses while that app does not run. `projects` say the same of each project's folder (`tools`,
`kinds`; a closed app is not left out there), and each of the `sessions` says by what it is used in `kind`: by the
program that has it open, else by what started it. A command line that runs in an editor's own terminal is the
terminal's (`终端`), an editor's extension the editor's. The phone tells apart two: the terminal's word, and every
other (an app). `sessions` are conversations the tools saved on
the computer; `live` means a program on the computer has it open, `terminal` is set when one of the relay's
terminals already shows it. `state` is `starting`, `running` or `closed`; `status` is `busy`, `idle` or empty.

`origin` describes the user-facing host, independently of `host` (writer ownership and takeover protection).
Windows checks the nearest recognized ancestor, verifies parent start times, and supports Positron, VS Code
(including Insiders), RStudio/rsession, Cursor, Windsurf and JetBrains hosts. A more distant ancestor cannot replace
that host; Remote AI ancestry still protects its child processes. Codex's explicit `originator: codex-tui` denotes
a terminal even with `source: vscode`. When a detached daemon has lost the foreground ancestry, that pair only
identifies an editor terminal (`origin: 编辑器`, `kind: 终端`), not a specific editor. No other project's running
process is used to guess the host. The writer remains `host: shared` and cannot be terminated by a display hint.

A conversation belongs to a project, named in `dir`. One that a program has open in a folder that is no project is
listed too: its `dir` is empty and `folder` is the full path of that folder. It can be looked at, answered and told
things where its tool lets it be reached, and taken on by a terminal like any other: `start` with an empty `dir` and
its `session` (and `takeover` or `fork` as for a conversation of a project). That terminal runs in the
conversation's folder and belongs to no project: its own `dir` is empty and it says the same `folder`; which folder
is what the computer listed, never what the viewer sends. While the terminal runs, the computer goes on listing the
conversation (not `live` any more), so that the terminal keeps its name and marks. Nothing else is started where
there is no project: not a new terminal, and not a conversation the computer did not list there. Saved
conversations of folders that are no projects, which nothing has open, are not listed. Once the folder is made a
project (`project_add` with that path) the computer lists its conversations under that project.
An idle conversation still held by an application remains listed outside projects too, in the opened group.
This does not expose closed history from unlisted folders.

`now` says of a `live` conversation whether it is in use: at work, asking or kept waiting for the phone; or in a
window of its own (a command line, open for as long as its program runs); or used in the last ten minutes. A desktop
app keeps every conversation it has loaded held by a process, shown or not, so `live` alone does not say that
anybody is at it. One that is held and not in use has the `activity` `locked`: it is kept out of what is going on,
and can still be looked at and taken on. A computer that does not send `now` is taken to mean that every held
conversation is in use. The phone uses distinct presentation groups: confirmation requests (`confirm`), executing
tasks (`busy`, or a terminal in `starting`), and opened but waiting tasks. Every other live session, including a
retained lock or `now: false` session, remains in opened with its actual status label. Closed records belong in
recent/history. A live pinned session stays in its state group, sorted first; only closed pinned records use the
separate pinned group. These presentation groups do not change `activity`, ownership or action capabilities.

`pinned` and `hidden` are what the owner said of a conversation from a phone (see "A conversation that is open on
the computer", the action `mark`). The computer keeps them, so every phone and every line shows the same; they are
a matter for the lists only, which put a pinned conversation first and leave a hidden one that is not open out
unless it is searched for. A computer that keeps them has the `marks` capability. At most 120 conversations are
listed, those that are open or pinned first, then the ones used last.

A live conversation whose tool tells of it through its hooks (the `reach` capability, see "A conversation that is
open on the computer") carries more: `status` may also be `confirm` (it asks for permission) or `waiting` (it has
stopped and is kept waiting for a message from the phone); `reach` lists what the phone can do to it now, of `say`
and `answer`; `ask` is the request it waits on, `{"id", "text"}`, or null; `last` is what it said last;
`wake` says that a message is handed to it where it sits idle (see there) instead of waiting for its next stop. Where the
tool tells nothing, `reach` and `ask` are null and `last` is empty. Every live conversation also carries `ways`
and `why` (see "The ways into a conversation, and stopping one"): by which way each thing is done to it, and the
computer's words for what cannot be done. `activity` is `active` for a conversation in a
command-line window of its own or one with `reach`, `locked` for another that a program holds, `history` otherwise.

Agents may advertise `info.features`: `codex-fork`, `codex-takeover`, `terminal-exit`, `files`, `file-upload`, `file-manage`, `attachments`, `file-attachments`, `update`, `peek`, `organize`, `settings`, `work`, `chains`, `brief`, `schedule-days`, `robots`, `chat`, `chat-agy`, `chat-params`, `teams`, `teams-v2`, `teams-models`, `teams-grouped`, `teams-roster`, `teams-effort`, `teams-flex-rounds`, `teams-panel`, `teams-promote`, `chat-model`, `chat-empty`, `handover`, `reopen`, `<tool>-team` (one per tool that can join a collaboration task on this computer, such as `opencode-team`, `qoder-team`, `cline-team`, `pi-team`), and `<tool>-desktop-open` for desktop hand-off. Agents with `chat-params` also report `info.max_mode` (`full`, `edit`, or `read`) and each terminal's effective `model`, `effort`, and `mode`.
(the work capabilities are described in "The owner's work", below; `organize` is described in "Conversation organization"). These are forwarded
under `device.features`. Sessions may include `can_takeover`, `ownership_known`, and `takeover_reason`.
Every session and every terminal carries `team`: the id of the collaboration task it is or was a member of, `""` for
none (see "Multi-AI collaboration tasks"); `device.team_cards` lists those tasks in short.
An agent verifies Codex's actual writer lock and process ownership before advertising takeover, then checks
again before terminating the selected independent CLI. Shared app servers and phone descendants are protected.
Process identifiers and command lines are never sent to the viewer. A closed terminal may include `exit_code`;
a nonzero value produces a visible error while preserving the output.

Each terminal also says what it is doing:

| `phase` | Meaning |
| --- | --- |
| `starting` | not running yet |
| `busy` | the program is working: reported by structured mode, CLI hooks, OSC 7501, OSC 0/2 window title glyphs (Claude Braille/quarter-circle spinners, Gemini `✦`/`⏲`), or output written in the last 4 seconds |
| `confirm` | reported directly by structured mode, CLI hooks, OSC 7501 (`blocked`), or OSC 0/2 title (`✋`/permission keywords), or quiet for 1.5 seconds with a yes/no prompt at the bottom of the screen |
| `idle` | waiting for the next message; `done: true` only when a turn genuinely finished (never set on intentional `outcome: "stopped"`, `session_boundary: true`, or `stale: true` decay) |
| `ended`, `failed` | it has ended; `failed` with an exit code other than 0 |

PTY status adjudication (`StatusAdjudicator`) follows authority precedence **Structured Chat > CLI Hook > OSC 7501 > OSC 0/2 Window Title > 4s output silence**, with a 2-minute hook silence fallback to OSC 7501 (immediate `confirm` override for `agy`), settled-turn anti-reopen protection (earlier OSC `working` cannot reopen a hook-settled `idle`), and 30-minute staleness decay (`stale: true`, surfacing as `idle` without claiming `done: true`). Structured chats may also report optional `outcome` (`"done"`, `"stopped"`, `"failed"`) and, while busy, `working_mode` in terminal listings and `state` events.

`monitoring` means the main turn ended while background commands are still running. `compacting` begins on Codex `item/started` for `contextCompaction` or on Windows Claude Code `system/status` with `status: "compacting"`, possibly before the user message appears. Display elapsed time from the state event's `at`. Codex `item/completed`, Claude `compact_boundary`, cleared status or `requesting` restores ordinary busy status. A turn ending or being interrupted clears the mode. Time awaiting a message echo is measured separately from submission. Neither the busy state nor the compression event acknowledges a message.

`asks` is given for a terminal whose phase is `confirm`: up to 14 lines from the bottom of its screen, the question
it waits on, so that a viewer can show it where it offers to answer (`input` with `\r` for yes, `\x1b` for no).

`device.shell` is what the computer calls its plain terminal ("PowerShell", "bash"); a terminal of the tool `shell`
is titled with it. It is empty from a computer that does not say.

`said` is one line of what a running terminal's program last said or did, read from the screen the relay keeps for it; it is empty for a terminal that is not running and is only part of the list of all terminals.

`phase_at` is when the phase last changed (milliseconds since 1970). `seen_at` (optional, milliseconds since 1970) records the latest `phase_at` (or creation time) acknowledged by any viewer through `action: "seen"` or new user input. A viewer compares its monotonic read timestamp (`max(local_seen, seen_at) < phase_at`) to tell "finished, not looked at yet" from "waiting". Leaving `idle` clears `done` to `false`.

### Output

Session records carry optional `host`: `cli` is a verified standalone CLI, `shared` is a Codex desktop/editor backend retaining the writer lock, `remote` is a CLI under another terminal host, and `unknown` means the lock is held without verified ownership. `live` only describes a held writer/session; it does not prove that a visible window displays the conversation. Shared/unknown/other-remote sessions appear separately from active CLI terminals. An absent `host` on old agents must not be interpreted as a visible Codex window. Takeover rechecks ownership and refuses other terminal hosts as well as shared backends.

- `GET /api/terminal/ws?terminal=<id>&after=<seq>`: preferred WebSocket transport. Upgrade with
  version 13, a valid `Sec-WebSocket-Key`, the login cookie (or bearer token), and an `Origin` matching
  the relay. Output messages have `t: "out"` plus the same fields below. A state message arrives
  immediately, followed by output as it arrives and idle heartbeats. Ping frames keep an idle connection
  alive. Reconnect from the last `after` if the connection closes; connections renew after about an hour.
- `GET /api/terminal?terminal=<id>&after=<seq>&wait=<seconds>`: output after sequence number `after`. With
  `wait` (at most 25) the answer is held until there is something new.
- `GET /api/terminal/stream?terminal=<id>&after=<seq>`: one response that stays open (`text/event-stream`).
  Each line `data: {...}` is one piece; a line without output is sent when the state changes and every 15
  seconds. The relay ends the response after about 55 seconds; ask again with the latest `after`.

All three give

```json
{"device": {"online": true, "enabled": true}, "terminal": {...}, "chunks": [{"seq": 13, "data": "..."}], "reset": false, "after": 13}
```

`data` is what the program wrote to its terminal, escape sequences included. Sequence numbers are consecutive.
`reset: true` means the answer does not continue from `after`: clear the screen and continue from what is returned.
That is the case when earlier output is no longer kept, and when a reader with nothing (`after=0`) asks for a
Claude Code or Codex terminal that draws on the alternate screen: it is given the last output only (about 120,000
characters). In both cases the first piece begins with the terminal modes in force at that point (alternate screen,
mouse reporting, bracketed paste and the like), so the reader's terminal is in the state the program expects. A
fullscreen program draws only what changed; a reader that began this way asks it for a full picture by changing the
terminal's size and changing it back.
A reply to `GET` is gzip-compressed when the request accepts it. API answers are sent with `no-store`. The pages
are served with an `ETag` and `Cache-Control: no-cache`; an HTML page names its scripts, styles and fonts with a
mark of their content (`app.js?v=<12 hex>`), and a file asked for by its current mark is sent with
`Cache-Control: public, max-age=31536000, immutable`.
The WebSocket answers an offer of `permessage-deflate` (RFC 7692) with `client_no_context_takeover`: the relay's
messages are compressed as one stream for the whole connection, each of the reader's on its own. A reader that
does not offer it is sent plain text.
One answer carries at most about 180,000 characters; `after < terminal.seq` means more is waiting.

### Operations

`POST /api/terminal` `{"action": "...", "id": "<16 to 32 hex digits>", ...}` → `{"id", "terminal", "state", "error"}`.
`id` is chosen by the caller; sending the same operation again returns its current state instead of doing it
twice. `state` is `queued` until the computer has done it, then `done` or `error`.

On an upgraded viewer connection, send the same operation object as a text message (`input`, `resize`,
`rename`, `close`, and for a chat `say`, `stop` and `answer`, for the connection's terminal). The relay replies with
`{"t": "ack", "status": 200, "id": "...", "terminal": "...", "state": "queued", "error": ""}`.
Validation errors return an acknowledgment with status 400; storage failures return 500. A queued
acknowledgment means accepted by the relay, not yet executed by the computer. Inputs can be sent in
order without waiting for each acknowledgment. If an acknowledgment is lost, retry the identical
operation ID and payload over either transport. Text messages are limited to 128,000 UTF-8 bytes.
Cross-origin upgrades and operations for another terminal are refused. Logout invalidates input on an
open connection immediately and stops its output on the next update or heartbeat.

The viewer falls back to HTTP if WebSocket is unavailable. Quick tunnels skip SSE because their edge
buffers it. On other hosts, an SSE connection without its first event within four seconds falls back
to held requests. Switching to the background cancels the active reader; returning resumes from `after`.

| `action` | Fields |
| --- | --- |
| `start` | `tool` (`claude`, `codex`, `agy`, `opencode`, `qoder`, `cline`, `pi`, `shell`), `dir` (a workspace name); optional `session` (continue that conversation), `takeover` (end the owning computer CLI first), `fork` (Codex only: new conversation with the source history), `history` (let the tool show its own list), `form: "chat"` (a conversation run through its tool's structured mode, see "Chats"; `claude` and `codex` need `chat`, `agy` needs `chat` and `chat-agy`, not with `history` or `fork`) with optional `text` (the first thing to say, at most 8,000 characters), `model`, `effort` (what the tool runs with, as `team_models` lists them; applies to both structured chats and CLI terminals), and `mode` (`full`, `edit`, or `read`, clamped to the computer's `RemoteMaxMode`). A chat that goes on with `session` and names no `model` keeps the model, effort and read-only mode its last chat of that conversation had on the computer; a conversation that was a collaboration member becomes that member again (see "The owner's work"). With `reopen` (the id of a running `claude` or `codex` terminal; the agent advertises `reopen`) the same conversation is shown the other way: `form: "chat"` reopens a terminal that runs the tool's own screen as a chat, no `form` reopens a chat on the tool's own screen. Only `tool`, `dir` (both the terminal's) and `form` may come with it; the session, model, effort, mode and worktree are the terminal's. The computer refuses a terminal whose tool has not named or saved the conversation yet, one that is at work or asking, and a collaboration member; otherwise it ends that terminal's whole process tree, waits until no program of its own holds the conversation, and starts the new terminal. The relay then lists the conversation once, as the new terminal; a viewer that had the old one open finds the new one by `tool` and `session` |
| `input` | `terminal`, `data` (at most 16,000 characters) |
| `say` | `terminal`, `text` (at most 8,000 characters, no control characters but line breaks and tabs), optional `attachments` (1–4 reserved attachment paths as specified under Uploads). A chat may send attachments with empty `text`. The computer appends a blank line and one absolute-path reference per attachment (`附图：` for an image, `附件：` for a document or other file). Claude Code, Codex app-server and ACP use native image input only where that channel has been verified to accept it. A message for a running terminal from where the terminal is not on the screen (a list, the app's workbench): what the box of the terminal's page sends, the text and then Enter. The relay knows from the program's output whether it takes pasted text in brackets (`ESC [ ? 2004 h`): it then gives the computer `input` with the text between `ESC [ 200 ~` and `ESC [ 201 ~` and `\r`, and otherwise the text on one line and `\r`. Refused while the terminal's phase is `confirm`: Enter would answer its question |
| `resize` | `terminal`, `cols` (20–240), `rows` (6–100). Not for a chat |
| `stop` | `terminal` of a chat: stop what it is at now (see "Chats"). Refused while its phase is not `busy` or `confirm` |
| `answer` | `terminal` of a chat, `ask` (the id of what it asks), `decision`: `allow`, `always`, `deny`, or `choice:<n>` for a question with choices |
| `rename` | `terminal`, `title` |
| `seen` | `terminal` (32-hex) and/or `terminals` (list of up to 200 32-hex IDs), optional `at` (non-negative integer ms). Handled directly by the relay without requiring the computer to be online: for each matching terminal where `phase_at <= at` (when `at > 0`), clears `done` to `false`, advances `seen_at` monotonically, persists state and wakes overview readers |
| `close` | `terminal` |
| `project_add` | `path`, optional `name`, `create` |
| `project_rename` | `name`, `to` |
| `project_remove` | `name`. The folder and what is in it stay. A project that stands in the computer's own settings (`fixed`) is renamed or removed from the phone only where the computer says it does that (the `projects` capability: the Windows program, for the projects added in its window); else the relay refuses |
| `update` | none. The program on the computer looks for a newer release of itself and installs it; needs the `update` capability |

Each computer can run up to 16 Remote AI terminals and structured chats at a time. New starts, saved-session
resumes and Windows collaboration members share the limit. The relay counts pending starts as well as running
terminals. Closing one frees a slot when the computer reports it closed.

Windows agents offer `agy` (Antigravity CLI) when installed, launching fresh terminals with no mode override so the user's own CLI default applies, and resuming or taking over conversations with `--conversation <id>`. Active `agy` conversations are discovered from `~/.gemini/antigravity-cli` (`conversation_summaries.db`, `presence/<id>.lock`, `annotations/<id>.pbtxt`, `brain/<id>/.system_generated/logs/transcript.jsonl`), reporting host origin (such as Positron, VS Code, or command line), transcript reads, and verified process takeover/end just like Claude Code and Codex. Unbound independent `agy` processes with no active conversation yet are still reported via the optional agent `info.agy_external` field (`device.agy_external`, up to 16 Unix epoch millisecond start times, newest first, refreshed every 30 seconds for the current Windows session, excluding managed terminals and processes already matched to live `agy` sessions). A missing list is empty. Clients show `agy_external` only while the computer is online and enabled.

Linux Python agents also offer OpenCode, Qoder, Cline and Pi when installed. Conversation IDs are validated by tool: UUID for Claude Code/Codex/Qoder/Pi, `ses_` plus 10–40 alphanumeric characters for OpenCode, and 10–16 digits plus `_` and 4–10 alphanumeric characters for Cline. The same shapes apply to conversation reads and marks, terminal resumes and agent reports. The relay resolves the tool and workspace from its reported session list, not from client-supplied values.

Linux `RemoteMaxMode=read` starts Qoder with `--permission-mode plan` and Cline with `--plan`; Qoder `edit` uses `--permission-mode accept_edits`. OpenCode uses its own default permissions for `read` and `--auto` for `edit`; it does not provide a separate read-only flag. Pi has no permission modes of its own: it is started the same way whichever `RemoteMaxMode` says, and every step runs as asked. These modes remain the tools' own interactive permission modes. Qoder startup parameters follow its [CLI reference](https://docs.qoder.com/cli/cli-reference) and [Plan mode](https://docs.qoder.com/cli/plan-mode) documentation.

### Files

`POST /api/files` `{"id": "<16 to 32 hex digits>", "action": "file_list" | "file_read" | "file_find", "dir": "<workspace>", "path": "sub/folder", "offset": 0}`
is held until the computer has answered, at most 25 seconds; it needs the `files` capability. `path` is relative
to the project folder, with `/`.

- `file_list` → `{"path", "entries": [{"name", "dir", "size", "modified" (ms), "hidden"}], "more"}`; at most 3,000 entries.
- `file_read` → `{"path", "size", "modified", "offset", "data" (base64), "end"}`; one piece is at most 737,280 bytes,
  the next is asked for with `offset` advanced by the bytes received.
- `file_find` (capability `file-find`; Windows program and Linux Python agent) → `{"found": ["a/b/Peers.cs", ...], "more"}`:
  the project's files whose path ends with `path` (a bare name such as `Peers.cs`, or a tail such as `chat/chat.js`;
  case-insensitive, `\` read as `/`), nearest to the project folder first, at most 20. The folder is walked breadth first
  without following links and without entering `node_modules`, `bin`, `obj`, `dist`, `build`, `target`, `__pycache__`,
  `venv` or hidden folders (unless `path` names one), and stops after 200,000 entries or 3 seconds (`more` is then
  true). The files page asks it when a file opened by a link is not where the link says: an answer naming one file
  opens it in place (`history.replaceState`), several are listed to choose from. A computer without the capability is
  refused by the relay and the page shows the original error.

A refusal is `400 {"error": "..."}`. The computer answers only for paths inside the project folder and refuses a
path whose real location, after links and junctions, is outside it. The relay keeps nothing of an answer.

Windows agents with `file-manage` include a `manage` boolean in `file_list` replies. When false or absent the
client omits file management commands. A separate `upload: false` disables project uploads even with
`file-upload`. Windows checks permission on each chunk and before publication. Changing to read-only
discards the pending file on its next request. Validated chat attachments keep their existing separate rules.
The relay requires both `files`
and `file-manage`, a connected, enabled computer and a listed workspace. The agent rechecks the workspace
and refuses changes under `RemoteMaxMode=read`. These actions use the same authenticated `POST /api/files`
and request ID as `file_list`. They return `{"path": "<resulting relative path>"}` (original path for removal).

- `file_mkdir` creates exactly one new directory at `path`. Its parent must exist.
- `file_copy` and `file_move` take `path` and `to`, both nonempty, slash-separated paths within the same
  workspace, including the final name. `file_move` also handles rename. Copies are staged alongside the target
  and published only on completion, with a 20-second budget checked between chunks and entries.
- `file_recycle` requires `confirmed: true` after user confirmation and asks Windows to recycle `path`.
  Locations without Recycle Bin support may remove the item permanently.

Existing names are never replaced. Absolute paths, empty components, traversal, alternate streams,
reserved names, reparse points on the path or in a copy, and placing a folder inside itself are refused.
The client submits one operation per selected item and reports partial results. The Windows shell's local
`project-files:` message supports `copy` for up to 3000 validated project-relative `paths` in `dir`,
`reveal` for one item and `open` for one directory. Only `open` accepts `[""]` for the project root.
The host resolves the workspace locally and refuses missing paths, junctions or a file passed to `open`.
Only the desktop console connected to its own loopback relay can invoke it. No remote clipboard API is exposed.

Uploads use the same authenticated endpoint and require both `files` and `file-upload` capabilities (the
Windows program and the Linux Python agent). Every request has a fresh operation `id`, the fixed workspace `dir`, destination `path` including the
filename, and a client-generated 32-character lowercase hex `upload` ID. Only these operations are accepted:

- `file_upload_start` adds integer `size` (0 through 314,572,800 bytes), returning `{"offset": 0}`.
- `file_upload_chunk` adds integer `offset` and base64 `data` (1 through 737,280 decoded bytes). The offset must
  equal the bytes already written; the reply's `offset` is the new byte count. Chunks cannot exceed the declared size.
- `file_upload_finish` publishes the complete file, returning `{"offset": <size>}`. It refuses incomplete files.
- `file_upload_cancel` removes this upload's temporary file. Cancelling an unknown ID is harmless.

An agent advertising `attachments` accepts screenshot uploads at `.remote-ai/attachments/<name>`, where `<name>` is
`YYYYMMDD-HHMMSS-<six lowercase hexadecimal digits>.(png|jpg|jpeg|webp|gif)`, up to 20 MiB. The computer creates
`.remote-ai/attachments/` when needed and writes `.remote-ai/.gitignore` with `*` if that file is absent. Other upload
paths keep the ordinary upload limits and checks.

An agent also advertising `file-attachments` accepts other file types in the same directory.
Their stored names use the same timestamp and six-digit hexadecimal ID followed by `-` and a display
name up to 60 characters. The display name excludes path separators, Windows filename delimiters,
control characters and line separators, and cannot end with a space or dot. The client keeps a short
extension when shortening a name. Each attachment is limited to 20 MiB. A single `say` or `team_say`
can mix files and images. Non-image files are available to the tool by absolute path.

The Windows agent owns at most four uploads per instance. Each holds its destination directory and ancestors
against rename, rejects reparse-point subdirectories, absolute/traversal paths, alternate streams and reserved
Windows names. It writes a temporary file in the destination directory and atomically renames it after flushing.
Existing files and folders are never replaced, including a name created while uploading. Cancellation and sessions
idle for ten minutes remove temporary files; forcibly terminating the computer process can leave hidden
`.remoteai-upload-*.tmp` files that may be removed when no upload is active. Uploads are not resumable after restart.
The relay validates size, offset and base64 bounds and forwards only operation-specific fields; it does not persist
file contents. An older relay or agent refuses upload operations without affecting file reads.

The Linux Python agent keeps the same limits and refusals. It opens the destination directory once its real
location is checked and writes and publishes through that descriptor, so the directory swapped for a link
mid-upload changes nothing. The temporary file (mode 600) is published with a hard link, which fails rather than
replaces an existing name; on a filesystem without hard links it checks the name and renames. Temporary files
are removed after ten idle minutes and when the agent stops.

Android implements `WebChromeClient.onShowFileChooser` with `ACTION_OPEN_DOCUMENT`, `CATEGORY_OPENABLE`, local
files and optional multiple selection. Only granted `content:` URIs from external providers are returned to the
requesting WebView; cancellation, replacement of the page or Activity destruction clears the callback. No broad
storage permission is requested. See the [Android file chooser API](https://developer.android.com/reference/android/webkit/WebChromeClient#onShowFileChooser(android.webkit.WebView,%20android.webkit.ValueCallback%3Candroid.net.Uri[]%3E,%20android.webkit.WebChromeClient.FileChooserParams)).
Downloads continue using `file_read` and the native Saver bridge, with size, offset and modification-time checks
across chunks. The browser fallback uses an ordinary download; the Android app saves through its existing Saver.

### A conversation that is open on the computer

`POST /api/conversation` `{"id": "<16 to 32 hex digits>", "session": "<uuid>"}` is held like `/api/files` and needs the
`peek` capability. It gives the last things said in a conversation the computer listed, without touching the program
that has it open:

```json
{"title": "...", "updated": 1700000000000, "more": false,
 "messages": [{"role": "user", "text": "..."}, {"role": "thought", "text": "..."}, {"role": "tool", "text": "Bash：run the tests", "detail": "npm test", "result": "12 passed"}, {"role": "assistant", "text": "..."}]}
```

The last 40 things the user and the tool said to each other, with complete text up to 131,072 UTF-16 code units per message, oldest first, with what
the tool did between them (`tool`; of one unbroken run of those the last 30, and a line that says how many came
before); `more` says that earlier ones exist. Total text is bounded to 262,144 UTF-16 code units by dropping older entries. Exceptionally large blocks carry `truncated: true`, shown explicitly on the phone. `tool` names
something the tool did. What a tool writes into a conversation for itself (reminders, results of commands) is left
out. The tool and the folder asked of the computer are the ones it reported for that conversation.

With `"action": "say"` or `"action": "answer"` the same request acts on a conversation that has that way in its
`reach` (the computer needs the `reach` capability). Neither takes the conversation from the program that has it:
it stays open on the computer and is used there as before.

The Windows agent sets both tools' `SessionEnd` command hooks to `3` seconds, within
[Codex's supported limit](https://learn.chatgpt.com/docs/hooks) and
[Claude Code's shutdown budget](https://code.claude.com/docs/en/hooks#sessionend).
Hooks that only report state use `10` seconds; only `PermissionRequest` and `Stop` retain `2000` seconds for
phone interaction. Checking the installed hooks replaces Remote AI's previous timeouts, preserving other
hooks and the configuration backup. Codex may require reviewing the changed definitions in `/hooks` again.

- `messages[].role` is `user`, `assistant`, `tool` (one step of the tool's: for Claude Code its name and what it is
  for, or else its command or file; for Codex the command that ran, or the files read or changed, as Codex notes
  them for its own window; with `detail`, the command itself where the step is told by something else, and
  `result`, the first lines of what came back, six at most, where there are any) or `thought` (what the tool said of its work between its steps: the summary Claude Code
  keeps of its thinking, where it keeps one, and Codex's of its reasoning). A page that knows no `thought` shows it
  as it shows `assistant`.
- With `"action": "end"` (feature `end`) the computer ends the program that has the conversation: it stops at
  once, whatever it was at, and is open no more; its record stays. Only for one listed as `live`; the computer
  refuses, in words for the person, where it does not know the conversation's program for certain
  (`can_takeover`). The answer is `{}`.
- What a `read` answers carries `asked`, the time (ms) its user said the last thing, 0 where the record does not
  say: a conversation at work has been at it since then.
- Without an action (or with `"read"`) the answer is what was last said in it: `{"messages": [...], "more": false,
  "title": "...", "stamp": "<the computer's word for how its file was>", "status": "busy"}`. A page that follows a
  conversation asks again every moment and says what it has, `"since": "<that stamp>"`: the computer then answers
  `{"same": true, "stamp": "...", "status": "..."}` unless the file has changed. `status` is how the conversation
  stands now, as in the list. The console keeps the messages and `asked` when `same` is true. It pauses
  polling in a hidden tab and refreshes on return. The relay accepts numeric stamps with dots, Linux
  `u<updated>` stamps and handover stamps with up to 32 comma-separated parts followed by `.h<turns>`.
  A computer of an earlier version gives no stamp and answers in full every time.
- `{"action": "answer", "ask": "<id of the request>", "allow": true|false}` answers the request for permission the
  conversation waits on. → `{}`. A request that was answered meanwhile, on the computer or the phone, is refused.
- `{"action": "say", "text": "<1 to 8000 characters>"}` leaves a message for it. → `{"now": true}` when the tool
  takes it at once (it had stopped and was waiting for it), `{"now": false}` when it will take it once it has done
  what it is doing. A conversation that has stopped without waiting can be told only where it says `wake`: one that
  sits idle in the program that has it, and whose tool has a way of its own to hand it a message there. For Codex
  the computer runs `codex queue --thread <id> --message <text>`: the conversation takes the message as what its
  user says next. For Claude Code the computer uses Claude Code's own cross-session messages, sent through a Claude
  Code session started for that one message (one tool, `SendMessage`; no hooks; no conversation kept; whether the
  message was carried is read from what that tool answered, and a session that did not call it is started again, three
  times at most) and addressed
  to where Claude Code notes that the conversation takes such messages. A conversation takes such a message as
  another session's, not as its user's, so the user's words are not sent that way where it can be avoided: while
  Claude Code runs this program's hooks, the words are left for the conversation, the message only wakes it (it
  carries none of the user's words), and the conversation's own Stop hook hands
  it the words when that turn ends, as its user's next instruction. Where the words are not taken within 40 seconds,
  or the hooks are not installed, they are sent as the cross-session message itself, framed as the user's words from
  the phone. Either way takes some seconds, so the relay holds the request for up to 85 seconds.
  → `{"now": true, "woke": true}`. In what `read` gives of such a conversation the user's words stand as what the
  user said; the message that woke it and the answer to that are left out. Either way the conversation is not
  taken from its program. Without `wake` (a Codex without the command, a Claude Code that notes no such address) an
  idle conversation says that it cannot be told.

- `{"action": "delete"}` puts a saved conversation of a project away. → `{}`. It needs the `delete` capability instead
  of `reach`, and is refused for a conversation that a program has open or a terminal runs. The computer is asked with
  the operation `session_delete` and destroys nothing: a conversation of Claude Code's goes into the recycle bin (on
  Linux the user's trash), with the folder that belongs to it; one of Codex's is archived by Codex itself
  (`codex archive <id>`; `codex unarchive <id>` brings it back). The overview no longer lists it from then on.
- `{"action": "mark", "pinned": true|false, "hidden": true|false}` (one of the two, or both) says of any listed
  conversation, open or not, that it is pinned or hidden, or no longer is. → `{}`. It needs the `marks` capability
  instead of `reach`. The computer is asked with the operation `session_mark` and keeps the marks by tool and
  conversation in its data folder (`conversation-marks.json`, at most 300 of each kind); the overview says the new
  state at once.

What a Stop hook answers to hand its tool the phone's words hangs on the tool: Claude Code from 2.1.283 on is given
them as added context (`hookSpecificOutput.additionalContext`), with which the conversation goes on and which its
screen shows as feedback; an earlier Claude Code, and Codex, are told by a blocked stop (`decision: "block"`, the words
as the `reason`), which Claude Code shows as an error of the hook although nothing failed. Either way the words stand
in what `read` gives as what the user said.

How this reaches the tools: Claude Code, Codex and Antigravity CLI run hooks of the computer's program (it puts them
into the tools' own settings when its owner switches that on; for Antigravity CLI one hook named `remote-ai` in
`~/.gemini/config/hooks.json`, run through cmd.exe). Antigravity CLI is told the phone's words before its model's
next call (`PreInvocation`, `injectSteps` with a `userMessage`), so they join the turn that runs; told to stop, its
next step is refused (`PreToolUse` `decision: deny`) and it ends after the model's call (`PostInvocation`
`terminationBehavior: terminate`; the same given at `PreInvocation` is not heeded by agy 1.5.12); a message that
waits when it stops makes it go on (`Stop` `decision: continue`). It asks for permission through no hook, so its
questions are answered at the computer only. A hook for a request for permission is answered with the phone's
answer; a hook that runs as the tool stops is answered with the message, as something to go on with. Claude Code
shows its question on the computer while the hook runs and takes whichever answer comes first. Codex asks its hooks
first and shows a running hook meanwhile, so its request is kept for the phone only while nobody has touched the
computer's keyboard or mouse for a minute: it is let go the moment somebody does; while it is kept, the program
says at the corner of the computer's screen what waits and how to have it there. A request of either tool that
nobody has answered after half an hour, with still nobody at the computer, is not left at the tool's own question,
which only somebody at the computer could answer: the hook answers that it is not allowed for now, and the tool
stops and says what it needs. The conversation is then one that has stopped, to be told from the phone (`say`)
whenever its owner reads it; it asks again, and that request is the phone's to answer. A request that is kept
outlives the program being started again (an update): its hook waits up to a minute and a half for the program to
listen again and hands the request over anew. Where
the program's owner switched that off (the setting `ask`, below), the hook ends at once, Codex shows its own
question, and the conversation is listed as asking, without `answer` among what the phone can do. A tool that
stops is not kept waiting unless the program's owner chose a time for that (the setting `wait`, below): then, while
nobody is at the computer, it waits that long for a message, which it takes at once, and the tool shows its hook as
running all that while. A conversation that has stopped is idle, and is told where it says `wake` (see `say` above).
Nothing is kept for a conversation that runs in one of the program's own terminals (its hook was started, however
many steps down, by the program, or tells of the conversation a terminal runs): the phone is at that terminal, where
the tool shows its own question and takes what is typed.

### Conversation organization

The computer advertises the optional `organize` capability in `info.features`. A signed-in viewer calls
`POST /api/organize`; the relay validates the request, holds it on the same asynchronous operation path as
`/api/conversation`, and sends `session_organize` to the computer. The computer owns the conversation catalog, queue,
source and model selection, daily usage counts and generated metadata. A request keeps its `id` when retried, and the
relay returns the computer's result or its error.

Organization starts disabled (`source: "off"`) and makes no model calls until the owner chooses either a local tool
(`source: "tool"`, with `source_tool` in `codex`, `claude` or `agy`) or an OpenAI-compatible HTTP endpoint
(`source: "api"`, with `api_url`, `model` and optional `api_key`). API keys are stored protected on the computer and
are never returned; `status` and `settings` report only `api_key_set`.

The identity of one conversation is always the pair `tool` and `session`. Windows organization currently accepts
`claude`, `codex` and `agy` UUID sessions. `start` and `retry` can target that pair or use `scope: "all"`; `count`
uses `scope: "all"` to preview how many conversations would be queued or skipped before starting a batch. A `list`
request is independently paged with `offset` and `limit`, up to 120 rows per response. This paging is not the
overview's historical-session limit, so a computer with more than 120 saved conversations is read page by page.

The request verbs and representative responses are:

```json
POST /api/organize
{"id":"a1b2c3d4e5f60718293a4b5c6d7e8f90","verb":"status"}

{"source":"tool","source_tool":"codex","api_url":"","api_key_set":false,"auto":false,"auto_follow_up":false,
 "tools":[{"id":"codex","label":"Codex"},{"id":"claude","label":"Claude Code"}],
 "model":"gpt-6-luna","default_model":"gpt-6-luna",
 "models":[{"id":"gpt-6-luna","label":"GPT-6 Luna","is_default":true}],
 "model_available":true,"calls_today":2,"tokens_today":3724,
 "queued":0,"running":0,"done":12,"failed":1}
```

```json
{"id":"...","verb":"settings","source":"tool","source_tool":"codex","model":"gpt-6-luna","auto":true,"auto_follow_up":false}
{"id":"...","verb":"settings","source":"api","api_url":"https://api.example.com/v1","model":"small-chat","api_key":"sk-..."}
{"id":"...","verb":"settings","source":"off"}

{"source":"tool","source_tool":"codex","api_url":"","api_key_set":false,"auto":true,
 "tools":[{"id":"codex","label":"Codex"}],
 "model":"gpt-6-luna","default_model":"gpt-6-luna",
 "models":[{"id":"gpt-6-luna","label":"GPT-6 Luna","is_default":true}],
 "model_available":true,"calls_today":2,"queued":0,"running":1,"done":12,"failed":1}
```

```json
{"id":"...","verb":"count","scope":"all"}
{"needed":5,"skipped":168,"total":173}
```

```json
{"id":"...","verb":"list","offset":120,"limit":50}

{"items":[
  {"id":"11111111-2222-3333-4444-555555555555","tool":"codex","dir":"demo","folder":"",
   "title":"修复登录","original_title":"Untitled","manual_title":"",
   "summary":"修复登录流程并补充测试","tags":["登录","测试"],"follow_up":true,
   "updated":1700000000000,"state":"done","error":"","model":"gpt-6-luna"}
 ],"total":173,"more":true}
```

```json
{"id":"...","verb":"start","tool":"codex","session":"11111111-2222-3333-4444-555555555555"}
{"queued":1,"skipped":0}

{"id":"...","verb":"retry","scope":"all"}
{"queued":3,"skipped":170}
```

```json
{"id":"...","verb":"edit","tool":"codex",
 "session":"11111111-2222-3333-4444-555555555555","title":"登录流程"}

{"item":{"id":"11111111-2222-3333-4444-555555555555","tool":"codex","dir":"demo","folder":"",
 "title":"登录流程","original_title":"Untitled","manual_title":"登录流程",
 "summary":"修复登录流程并补充测试","tags":["登录","测试"],"follow_up":true,
 "updated":1700000000000,"state":"done","error":"","model":"gpt-6-luna"}}
```

`edit` requires `tool`, `session` and at least one of `title` or `follow_up`, or `scope: "all"` with `follow_up: false` to clear all follow-up marks (returning `{"cleared": <count>}`). Omitted fields retain their values.
Send the JSON boolean `true` to add a conversation to follow-up and `false` to remove it. Both choices are saved
on the computer and take precedence over model results, including when a run is in progress. The effective
`follow_up` value is returned in `item`, `list` and `session.organize` after a restart or a relay change. Model-generated
follow-up is off by default (`auto_follow_up: false`), so existing records without a manual choice report `follow_up: false`
until `auto_follow_up` is enabled in `settings`.

```json
{"id":"...","verb":"edit","tool":"codex",
 "session":"11111111-2222-3333-4444-555555555555","follow_up":false}
{"id":"...","verb":"edit","scope":"all","follow_up":false}
```

An organization item has the stable identity fields `id`, `tool`, `dir` and `folder`, display fields
`title`, `original_title` and `manual_title`, generated fields `summary` and `tags`, the effective `follow_up`, and queue fields
`updated`, `state`, `error` and `model`. The overview keeps the existing session title and list behavior. When the
computer includes organization metadata in a session report, the relay forwards it under `session.organize`, so old
clients continue to use `session.title` and terminal `rename` unchanged.

The computer can report `state` as `pending`, `queued`, `running`, `done` or `failed`. A failed item keeps its
`error` text and can be sent again with `retry`. While a batch is running, `status` reports `running: 1`; the counts
in `queued`, `done` and `failed` are queue progress, and `list` can be polled for each item's state and error.
Missing `organize` capability, an unknown identity, an invalid page, model or title, an offline computer, and a
malformed verb are relay errors with the usual `400` response. A space in a public relay has its own `Relay`, sign-in
token and operation queue, so organization requests and results from two computers cannot cross.

### The program itself

`POST /api/computer` `{"id": "<16 to 32 hex digits>", "action": "..."}` is held like `/api/files` and needs the
`settings` capability, which the Windows program has. It is for a phone that is away from the computer: the program
tells a few of its settings and the lines it can be reached by, changes one of those settings, and turns to another
line. The program answers and decides everything; the relay checks the shape of the question and keeps nothing.

| `action` | Fields | Answer |
| --- | --- | --- |
| `settings_read` | none | what the program tells about itself, below |
| `settings_change` | `name`, `value` | the same, after the change. `rights`: `full`, `edit` or `read` (the mode Claude Code and Codex are started in from the phone); `tunnel`: `auto` or `http2` (used by the next tunnel); `channel`: `release` or `pre` (which GitHub releases the computer's program looks for and installs: the latest full release, or also pre-releases; `release` unless chosen); `autostart`, `update`, `reach`, `ask`: `true` or `false` (`reach`: the program's hooks are in the settings of Claude Code and Codex, see "A conversation that is open on the computer"; `ask`: a request for permission of Codex's is kept for the phone while nobody is at the computer, `true` unless switched off); `wait`: `"0"`, `"60"`, `"300"`, `"900"` or `"1800"`, the seconds a tool that stops is kept waiting for the phone's message while nobody is at the computer, as a word (`"0"`, not at all, unless chosen) |
| `line_switch` | `to`: the `id` of a line | the same; `change.state` is now `preparing` |
| `line_take` | none | `{"address", "ticket", "key", "seconds"}`, when `change.state` is `ready` |
| `line_keep` | `key` | the same as `settings_read`; sent through the new line |

```json
{"name": "my-computer", "version": "1.2.0",
 "lines": [{"id": "lan", "kind": "lan", "current": false, "ready": true},
           {"id": "cloud", "kind": "cloud", "current": true, "ready": true},
           {"id": "r3f9a0c1d2e4b", "kind": "own", "name": "home", "ms": 42, "current": false, "ready": true}],
 "settings": {"rights": "full", "tunnel": "auto", "autostart": true, "update": false, "channel": "release", "reach": true, "ask": true, "wait": "0"},
 "reach": [{"tool": "claude", "name": "Claude Code", "state": "good"}],
 "change": {"state": "", "to": "", "note": "", "left": 0}}
```

`reach` says, while that setting is on, how each tool that is used on the computer stands: `good` (its hooks are the
program's and it has told of a conversation through them), `ready` (they are, and it has yet to) or `failed` (they
could not be written).

`kind` is `lan`, `cloud` (the tunnel; `ready: false` when the tunnel program has to be fetched first), `own` or
`public` (relays, with `name` and `ms`, how long the relay took to answer the computer: -1 none, -2 not asked yet).
A relay's `id` is a word made from a hash: no address of a relay is told. Relays are added, and passwords and the
port changed, at the computer only.

Turning to another line is done so that a phone far from the computer is not shut out by a line it cannot reach:

1. `line_switch`: the program makes the new line ready beside the one in use (checks the relay, or starts its own
   relay and the tunnel) and says how far it is in `change`: `state` `preparing` with a `note`, then `ready`, or
   `failed` with why. Nothing of the line in use is touched. A relay that does not know `/api/computer` is not turned
   to, since the phone could not say there that it arrived.
2. `line_take`, within 45 seconds: the answer is the new line's `address`, a `ticket` that signs in there once (see
   "Signing in"; the password of the new line does not travel through the old one) and a `key`. The agent then
   reports to the new line; the old one is left as it was.
3. The viewer opens `<address>/computer/#t=<ticket>&keep=<key>`. That page signs in with the ticket and sends
   `line_keep` with the key. The program then keeps the line: it is the one it starts with from now on, and what the
   old line needed is ended. `change.state` is `trial` in between, with `left`, the seconds remaining.
4. Without `line_keep` within `seconds` (120), the program goes back to the line it had, and `change` says `failed`
   with why, for five minutes.

Inside the app the page calls `RemoteCliNative.moved(address, ticket, key)` instead of leaving, and
`RemoteCliNative.kept()` after `line_keep` was answered: the app opens the page at the new address, and lists the
computer under that address once the line is kept. While a line is being changed from the phone, it is not changed
at the computer.

#### 工具状态和使用方式

支持 `tool-policy` 的电脑在 `info.tool_policy`、`settings_read` 和 `settings_change` 的结果中返回按工具名索引的对象。例如 `{"opencode":{"mode":"manual","state":"signed_out"}}`。中转只保留已知工具和合法的 `mode`、`state` 组合，向界面提供 `device.tool_policy`。未上报时沿用 `tools` 和 `features`。`tools` 排除停用及缺失的工具，已安装且启用的工具按电脑端支持的对话类型上报相应特性。Linux 的 `chat` 仍指 Claude Code 和 Codex，其他已装工具按能力提供终端和 `<tool>-team`。

`/api/computer` 的 `settings_change` 接受 `name=tool_<工具名>` 和字符串 `value`，取值为 `auto`、`manual` 或 `off`。`missing` 表示找不到启动文件或 npm 垫片目标，`signed_out` 表示工具在失败的对话中明确要求登录，成功一轮后清除，最长保留五分钟。其余为 `ready`。额度查询失败不改变登录状态。只有 `auto` 且 `ready` 可供后台调用。用户可直接重试 `signed_out`，也可明确指定 `manual` 成员。旧中转拒绝更改或返回结果缺少新值时，界面保留原选择并提示更新。

### The owner's work

#### 按需读取模型

`/api/work` 的 `team_models` 不带 `tool` 时只读自动可用工具。用户选中仅手动或未登录的工具时，界面带上 `tool`。中转校验该工具在设备支持的协作工具中，将 `tool` 和 `refresh` 转发给 `work_team_models`。`refresh=true` 强制重读指定范围。结果仍是 `models` 映射，界面合并各次读取的目录，也接受旧电脑端返回的完整映射。Linux 当前不声明 `teams-models`。

The Android collaboration overview links stored items to `/?tab=together&do=team&item=<id>`,
`/?tab=together&do=chain&item=<id>`, `do=schedule&item=<id>` or `do=robot&item=<id>`. The page waits for that list to load before opening its existing
item; a missing id is reported and never treated as a request to create a new one. Omitting
`item` opens the creation form. `do=handoff` and `do=many` open immediate actions.
Chains and schedules are loaded independently, with failures and explicit retry shown per
kind; a failed refresh retains previously read data. New-rule forms retain the same rule id
when a save is retried, preventing duplicate rules after a lost acknowledgement. Schedule
switches ignore repeated taps while saving; a requested refresh is queued if one is underway.

`POST /api/work` `{"id": "<16 to 32 hex digits>", "action": "..."}` is held like `/api/files` and needs the `work`
capability, which the Windows program and the Linux agent have. The three actions that begin with `chain` need
`chains` besides; the actions that begin with `team` need `teams`; those that begin with `robot` need `robots`. The Windows program hears that a conversation has stopped from the tools' own hooks; the Linux
agent has none, and sees a finished turn by watching the source conversation's record grow and then stay quiet
for a little while (45 seconds, measured against real opencode turns: 11% of in-turn record-write gaps exceed it —
the longest a tool thought without writing its record was 24 minutes — so a chain may pass on while the source is
still at it; the next record write re-arms the chain and it passes again. The turn-end silence itself is short,
median 20 seconds, so real completions fire promptly. The structural fix is the leader's acceptance the Windows
program has in its verify phase). The computer keeps and does all of it; the relay checks the shape of the question, passes it
on as the operation `work_<action>` and keeps nothing.

| `action` | Fields | Answer |
| --- | --- | --- |
| `stats` | `days` (1 to 90, 14 without it) | the numbers of the last `days` days, below |
| `schedules` | none | `{"schedules": [...]}`: the questions set to be asked at a time |
| `schedule_set` | `item`: `id` (16 to 32 hex digits; a known one is set anew), `session`, `text` (1 to 2,000 characters), `kind`, and for `once` `at` (milliseconds since 1970, later than now, within a year), for `daily` `time` (`"09:30"`, the computer's own time) and optional `days` (the days of the week it is asked on, 1 Monday to 7 Sunday, each once; none or all seven for every day; needs `schedule-days`), for `every` `minutes` (5 to 10,080); optional `on` | `{"schedule": {...}}` |
| `schedule_remove` | `schedule`: its `id` | `{}` |
| `robots` | none; needs `robots` | `{"robots": [...]}`: the standing work an AI does by itself, below |
| `robot_set` | `item`: `id` (16 to 32 hex digits; a known one is set anew), `name` (1 to 40 characters), `text` (what it does, 1 to 4,000 characters), `tool` (one the computer can hold a chat with), `dir` (a workspace name) and optional `dirs` (1 to 8 distinct workspace names; `len > 1` needs `robots-v2` and `teams-multi-dir`; omitted on updates preserves existing `dirs`), optional `auto_dir` (boolean: needs `robots-v2` and `teams-auto-dir`; when `true`, `dir` and `dirs` may be omitted and the computer matches workspaces from `text` and exposes all workspaces to the run), the timing of `schedule_set` (`kind`, `at`, `time`, `days`, `minutes`, `on`), optional `model` and `effort` (need `teams-models`), optional `crew` (the tools it may give work to; not with `read`), optional `check` (precheck shell command, up to 400 characters; not with `read`; non-empty needs `robots-v2`), optional `failover` (boolean, default `true`; `false` needs `robots-v2`), optional `autonomy` (`auto`, `semi`, or `manual`, default `auto`; non-default needs `robots-v2`), and the booleans `read`, `quiet`, `keep`. Omitted `check`/`failover`/`autonomy`/`dirs`/`auto_dir` keys on updates preserve the existing robot's values (providing explicit `dir`/`dirs` without `auto_dir` sets `auto_dir` to `false`). | `{"robot": {...}}` |
| `robot_run` | `robot`: its `id` (not while it is at work) | `{"robot": {...}}`: begun now, whatever its time says |
| `robot_stop` | `robot`: its `id` (at work) | `{}` |
| `robot_runs` | `robot`: its `id` | `{"runs": [...]}`: its last 20 runs, the newest first, each with its `result` |
| `robot_remove` | `robot`: its `id` (not while it is at work) | `{}` |
| `chains` | none | `{"chains": [...]}`: what is passed on when a conversation stops |
| `chain_set` | `item`: `id`, `from`, `to` (two different conversations the computer lists), `text` (1 to 1,000 characters), `rounds` (1 to 10) | `{"chain": {...}}` |
| `chain_remove` | `chain`: its `id` | `{}` |
| `handoff` | `from`, `to` (two different conversations; `to` is open), optional `note` (at most 1,000 characters) | `{"status": "accepted", "note": "...", "length": n}`; held for up to 85 seconds, as a message for an idle conversation is |
| `brief` | `from` (a conversation the computer lists), optional `note` (at most 1,000 characters); needs `brief` | `{"text": "...", "tool", "dir", "title"}`: what `handoff` would say, said to nobody |
| `teams` | none; needs `teams` | `{"teams": [...]}`: multi-AI collaboration tasks kept on this computer |
| `team_start` | `item`: `id` (16 to 32 hex digits; repeated id returns the existing task), optional `duplicate` (`ask` or `separate` with `teams-status`), `mode` (`review`, `panel`, `lead` or `compare`), `dir` (a workspace name) and optional `dirs` (1 to 8 distinct workspace names, `lead` only when `len > 1`, needs `teams-multi-dir`; `dir` defaults to `dirs[0]`), optional `auto_dir` (boolean, `lead` only, needs `teams-auto-dir`: when `true`, `dir` and `dirs` may be omitted; the computer finds the one workspace `goal` names, by the rules under “Finding the project” below, grants dynamic access to all registered workspaces, and records matched/dispatched projects into `dirs`; where the project stays open the action is refused with the candidates and the reason, nothing is begun, and the client keeps the words for its owner to choose), `goal` (1 to 4,000 characters), optional `autonomy` (`auto`, `semi`, or `manual`, default `auto`; non-default needs `teams-autonomy`), optional `discuss` (boolean: `review` runs a read-only planning round before writing, the leader of a `lead` task is told to ask for proposals first), optional `rules` (at most 1,000 characters of custom delegation preference), `tools` (2 chat-capable tools for `review`: `[writer, reviewer]`; `[editor, ...reviewers]` with 2 or 3 distinct reviewers for `panel` (requires `teams-panel`); 2 to 4 distinct chat-capable tools for legacy `lead`: `[leader, ...members]`; 2 to 3 distinct chat-capable tools for `compare`), optional `roster` (for `lead` with `teams-roster`: `[{role, tool, model, effort?}]`, first entry `leader`, optional `member-1`..`member-3`; `auto_roster: true` supplies only `leader`), `rounds` (`review`, `panel`: 1 to 10, default 3; a `lead` task has none, whatever is sent: `team.rounds` is 0), optional `models` (`{tool: model}` for tools of `tools`; a non-empty model needs `teams-models`), optional `efforts` (`{tool: effort}` or `roster[*].effort`; a non-empty effort needs `teams-effort`), optional `from_terminal` (32 hex digits: promote an idle live structured chat in `dir` in-place as `leader`/`writer` for `lead`/`review`/`panel` without `discuss`; needs `teams-promote`), optional `context` (at most 6,000 characters of agreed pre-collaboration background synced to members; needs `teams-promote`) | `{"team": {...}}` or `{"duplicate": {"id", "title", "status"}}` for a match with `ask` |
| `team_models` | optional `tool` and `refresh` (boolean: bypass the cache for the requested tools); needs `teams-models` | `{"models": {"codex": [{"id", "label", "efforts"?, "default_effort"?, "is_default"?}], "claude": [...], "agy": [...]}}`: for each requested chat tool, the models and reasoning effort tiers it lists itself (empty lists where it lists none: only its default is offered). For Codex, `model/list` is reconciled with `config/read` (and `<base_url>/models` for custom API providers without `model_catalog_json` / `model_catalog_url`), and the cache invalidates automatically when local tool config or catalog files change |
| `team_say` | `team`: its `id`, `text` (up to 4,000 characters, may be empty when attachments are present), optional `target` (role or tool name, or in a `lead` task a `task_id`; max 32 chars), optional `attachments` (1–4 reserved attachment paths as specified under Uploads). Requires `teams-v2`. | `{"team": {...}}`: interjects while `running`, resumes with guidance while `paused`, refines candidates while `choose`, or goes on after `done`/`stopped` (a further round for `review`, a turn of the leader for `lead`) |
| `team_answer` | `team`: its `id`, `task`: waiting subtask `task_id` (max 64 chars), `answer`: 1-based choice index string (recommended, e.g. `"1"`) or choice text (1 to 400 chars), optional `ask_id` (max 80 chars, verified against the subtask's active question ID to prevent answering stale prompts); needs `teams-answer` | `{"team": {...}}`: delivers the owner's choice directly to the waiting subtask in a `lead` task and records the chosen option text in the task log |
| `team_pick` | `team`: its `id`, `tool`: winning tool name (from `CHAT_TOOLS`) or `""` to discard all; needs `teams-v2` | `{"team": {...}}`: checks and applies the chosen `compare` worktree patch to the main project folder (or discards all) and removes all temporary worktrees |
| `team_swap` | `team`: its `id`, optional `role` (role or tool name, or in a `lead` task a `task_id`; max 32 chars), `tool`: replacement chat-capable tool, optional `note` (max 1,000 chars), optional `model` (that role/tool's model from now on; needs `teams-models`), optional `effort` (that role/tool's reasoning effort tier, `""` to reset to tool default; non-empty needs `teams-effort`); needs `teams-v2` | `{"team": {...}}`: swaps a role's AI, model or reasoning effort, or reassigns an execution member's task to another installed AI mid-run or while paused |
| `team_archive` | `team` (task id) and `on` (boolean), requires `teams-status`. A running task cannot be archived. | `{}` |
| `team_stop` | `team`: its `id` | `{}` |
| `team_resume` | `team`: its `id` (must be `paused`) | `{}` |
| `team_remove` | `team`: its `id` (must not be `running`) | `{}`: every terminal the task began (its leader's, members', and those it replaced) is closed; their conversations stay in the tools' history, listed by themselves |

**Finding the project** (`team_start` with `auto_dir`, `TaskProjects.Choose` in `agent-windows/Teams.cs`). A goal names a workspace by its name or the name of its folder, either also without a leading number (`05-探针` is also `探针`). Latin names count only as whole words, and a longer name takes its words from a shorter one. Two weaker clues also count: the Chinese part of a mixed name (`反代` for every workspace with it in its name), and a folder directly inside a workspace (common names such as `src` or `docs` do not count).

- One workspace found: the task begins there, and its record says which words decided (`项目：05-探针（写到“探针”）`). `X 项目` outweighs the weaker clues of other workspaces.
- If no project is named, Windows can corroborate a topic from visible ordinary conversation titles with a matching component under `services/`, a distinct project folder, or another topic in a different title. It uses the local index, up to 256 distinct titles per project, without reading message bodies. Hidden sessions, known team members, leaders, delegated tasks and scheduled runs are excluded. Only matching words from the goal appear in the reason. A corroborated topic can outweigh a name fragment, but conflicting component ownership or multiple supported projects require a choice.
- Insufficient or conflicting evidence on a multi-project computer leaves the task unstarted. A weak clue alone cannot select a project for deployment, domains or servers. Matching a project does not grant approval to act on it.
- A goal that asks for a new project and names no workspace begins with empty `dirs`; its leader works in an existing folder only to create the project (`create_project`).
- With `from_terminal`, the goal has to name the workspace of that conversation. Where a conversation is never answers for a goal that leaves its project open.

`dir` and `dirs` given by the owner are used as they are. The console previews project names only. The computer decides using its local index. Scheduled runs with `auto_dir` require one existing project and never default to the first entry. With several projects a shell precheck requires an explicit selection or a unique project name in the goal. A title cannot choose the working directory of a shell command. Linux has no `teams-auto-dir` and refuses `auto_dir: true`.

For a saved project chat, the client waits for confirmation before sending terminal `start` with `form: "chat"`,
the existing `session`, `tool` and `dir`, and no `text`. It uses the returned terminal ID as `item.from_terminal`
in `team_start`. An open chat skips `start`. The Windows agent checks remote control, write access, the configured
project path and the actual chat folder. The UI path requires an idle chat. The first tool must match the chat.
If `context` is omitted, the agent extracts up to 6,000 characters of available requests, recent reply and tool activity.
When logs are unavailable it can use the last accepted request, attachment paths and reply held by the live chat.
This is background for verification, not confirmation of earlier answers. Draft text is only included if explicitly
selected as the goal. Unsent attachments are not included.

Claude Code receives `team_say` screenshots as native image blocks. ACP members receive image blocks when the initialize
result advertises `agentCapabilities.promptCapabilities.image`. Codex app-server and ACP members without that capability
receive absolute-path references. The task history keeps `附图` and `附件` lines linking to the original files. When the leader receives
several queued messages together, at most four images from the latest messages are attached. Other images remain file
references. Queued image paths are stored with the task and checked again when the leader receives them.

The tool of each conversation named is the one the computer listed it with, whatever the phone says. A conversation
counts as open when a program on the computer has it (`live`) or one of the phone's own terminals runs it.

**The numbers** (`stats`) are read from the tools' own records on the computer (Claude Code's
`projects/*/*.jsonl`, Codex's `sessions/**/rollout-*.jsonl`, and Antigravity CLI's
`brain/*/.system_generated/logs/transcript.jsonl`), each record anew only when it has changed, and persisted in a
local ledger (`<dataDir>/stats-ledger.json`) so updates, restarts, and tool log cleanups do not reset historical days.
Nothing that was said leaves the computer: numbers, dates, and the names of folders.

```json
{"ready": true,
 "days": [{"date": "2026-10-13", "prompts": 11, "sessions": 3, "active": 2280, "in": 51200, "out": 23900, "cached": 1100000, "wait": 2.6,
           "tools": {"claude": {"prompts": 7, "active": 1620, "tokens": 48000, "cached": 920000}, "codex": {"prompts": 4, "active": 660, "tokens": 27100, "cached": 180000}}}],
 "tools": [{"name": "claude", "prompts": 58, "active": 18000, "tokens": 310000, "cached": 6200000}],
 "projects": [{"name": "web-shop", "prompts": 45, "active": 13920, "tokens": 250000, "cached": 4800000}],
 "hours": [0, 0, 0, 0, 0, 0, 0, 0, 3, 9, 12, 8, 4, 6, 14, 9, 7, 5, 2, 1, 0, 0, 0, 0], "wait": 3.4,
 "streak": 5, "best_streak": 12, "first_date": "2026-09-20", "ledger_days": 21, "sources": ["claude", "codex", "agy"],
 "updated": 1791892800000}
```

- `days`: one for each day, today the last, by the computer's own calendar. `prompts`: what the owner asked (not
  what a tool gave back, not a helper's own conversation). `sessions`: the conversations something was asked in.
  `active`: seconds the tools worked on it, from each prompt through its active steps (each inter-step gap capped at
  ten minutes and a turn at three hours; Codex notes turn length via `duration_ms`). `in`, `out`, `cached`: tokens
  the tools note for their answers: fresh input, output, and cached input read/created. `wait`: the middle value of
  the seconds from a prompt to the first thing that came back (null on a day with none; an answer later than ten
  minutes is not counted). `tools`: optional per-tool daily breakdown (`prompts`, `active`, `tokens`, `cached`).
- `tools`, `projects`: the same summed over the whole span, the most worked on first (at most four and six), each
  with `prompts`, `active`, `tokens` (`in + out`), and `cached`. A project goes by its name where the conversation's
  folder is one or lies in one, else by the folder's own name.
- `hours`: prompts by the hour of the day, strictly within the requested span. `wait`: the middle value over the whole span.
- `streak`, `best_streak`, `first_date`, `ledger_days`, `sources`: continuous active-day streak, longest historical streak,
  earliest active date in the ledger, total active days preserved in the ledger, and configured tool sources.

**A question asked at a time** as it is answered: what was set, with `tool`, `title` (the conversation's, as it was
then), `next` (milliseconds; 0 when nothing is due), `runs`, and `last` (`{"at", "ok", "note"}`, or null), the note
in words for the person ("已交给对话", or why not). `kind` is `once`, `daily` or `every`. The computer looks every
15 seconds for what is due, moves each on to its next time before it asks (a single one is switched off), and asks
only while remote access is allowed. At most 30 are kept.

**What is passed on** (`chains`) as it is answered: `from`, `to`, their tools and titles, `text`, `rounds`, `left`
(how often it may still run), `runs`, and `last`. When the conversation `from` has done what it was at and stopped
by itself (its tool's Stop hook says so; not when it was told to stop, and not while a message of the phone's waits
for it), every rule that begins there and has runs left runs once: `left` goes down by one, and `to` is told what
`from` said last (at most 3,000 characters) and the rule's words. Setting a rule again gives it its rounds anew. Two
rules, one each way, let two conversations go back and forth until their rounds are used up. At most 20 are kept.

**A conversation handed over** (`handoff`): the computer reads `from` as the conversation's window does and writes
`to` one message, in its owner's words: what was asked first and last (800 characters each), what was answered
last (2,000), the source session ID, the last eight steps (160 characters per operation, followed by up to 160 characters
of the output already shown in the transcript), and the note. Each excerpt stays with the operation that produced it.
Steps with no recorded output are marked explicitly. Excerpts may be partial and do not imply that an operation succeeded.

**What a hand-over says** (`brief`, Windows program and Linux agent since 1.7.16): the same
message, given back to the phone instead of to a conversation so the client can preview what `handoff` will send.
`from` is left as it was. A relay without `brief` refuses the action as unsupported, a computer without it is
refused by the relay ("请更新电脑端"). (In-place cross-AI continuation uses `handover` below rather than starting an unlinked chat.)

**Days of the week** (`schedule-days`, the same versions): a daily question with `days` is asked at its time on
those days only; `next` is the first of them from now on. The phone offers the days only where the computer says
`schedule-days`; the relay refuses `days` for a computer without it rather than let it ask every day. `days` is
given back as set (an empty list for every day), for `daily` only.

**Robots** (`robots`, `agent-windows/Robots.cs` and `Timing.cs`, `agent-linux/robots.py` and `timing.py`): a robot is a
piece of work one AI does by itself in a project, at its time or when its owner starts it. Each run is a chat of the
phone's the computer begins for it (`read`: with the permission `read`, otherwise the computer's own), named after the robot.
With `keep` a run goes on in the conversation of the last one. Otherwise it begins a new one, and is told what the last
run came to.

- A listed robot has the fields it was set with and `next` (0: not due), `state` (`idle`, `running`, `confirm`: its
  conversation waits for the owner), `runs` (how often it was begun) and `last` (its newest run without `result`, or null).
- A run is `{at, ended, state, trigger, tool, session, terminal, note, times, result}`. `state` is `running`, `done`,
  `quiet` (nothing to tell), `failed`, `stopped` or `skipped`; `trigger` is `time` or `hand`; `note` is one line for a
  list; `result` is the last answer, at most 4,000 characters; `times` counts what was skipped again for the same reason.
- `crew` names whom the run may give work to with `delegate_task` ("Tasks a conversation gives out"). The run ends with
  the answer that follows the last result, not with the turn that gave the work out.
- With `quiet` the AI is told to answer only `NO_REPLY` where its owner needs to know nothing. Such a run is `quiet`:
  its conversation is closed at once, so the phone is not told that an answer came.
- After any other run its conversation stays open for 30 minutes, or until the next run, so that it can be answered. One
  the owner has written into is left alone.
- With `robots-v2` (Windows), a robot may also carry `check` (precheck shell command run in the project directory with a 30-second timeout; not allowed with `read`: non-zero exit records a `quiet` run without launching an AI, exit `0` passes up to 2,000 characters of output into the prompt), `failover` (default `true`: on quota exhaustion, automatically hands the run to a healthy backup AI while preserving any delegated subtasks), and `autonomy` (`auto`, `semi`, or `manual`, default `auto`). Stopping a robot while precheck is running cancels the precheck process tree and prevents AI launch.
- At most 20 robots are kept and 3 work at the same time; another that is due waits. One due while its last run is still
  at work is `skipped`. One with an hour (`once`, `daily`) that the computer slept through is begun up to 12 hours late,
  once; later it is `skipped`. A run the program was ended in is `failed` when it starts anew.

The Windows program keeps them in `robots.dat`, encrypted for the Windows account; the Linux agent in `robots.json`,
readable by its user only. The Linux agent has no `teams-models`, so a robot there uses the default model (see "Default model" below).

**How a conversation is told** any of this: one that runs in a terminal of the phone's has it typed there, as the
operation `say` puts a message (pasted text, then Enter; not while its tool says that it asks a question). Any
other is told by the way that is there now, as the action `say` of `/api/conversation` is ("The ways into a
conversation", below). The Linux agent knows the first way only.

The computer keeps the questions and rules in `schedules.json` and `chains.json` of its data folder; the Windows
program encrypts their words for the Windows account.

**Multi-AI collaboration tasks** (`teams`, Windows program since 1.8.0, `agent-windows/Teams.cs`): each member runs as
an ordinary phone chat (`Chats.cs`) in the task's project folder so the owner can open, watch, stop or answer any
member from the phone. Up to three tasks run at once. Paused work, including a task waiting only for a quota reset,
leaves a slot free. The Windows account's encrypted `teams.dat` keeps up to 60 tasks.

**Task identity and history** (`teams-status`). The relay forwards `item.duplicate` only with this capability,
passes the computer's `duplicate` response through unchanged and refuses `team_archive` on older computers.
Clients should use the existing state and phase if status is missing and omit these controls without the capability.
The computer resolves the project, including `auto_dir`, and checks and registers new tasks under one lock.
Repeated IDs always return the original team. For new IDs, disjoint known project lists and archived tasks are excluded.

- With `ask`, an unfinished match or one that ended less than 24 hours ago returns only `duplicate`. Goals match
  after lowercasing and keeping letters and numbers if the result is identical and nonempty, or if both have at least
  12 Unicode code points and their bigram multiset Dice score is at least 0.8.
- With `separate`, the computer creates a distinct task. Without the option, only an exact, unfinished goal returns
  the original `team`. Explicit in-place promotions retain their source conversation.
- The first load of legacy records groups exact goals in compatible projects. A running task takes precedence,
  then the most recently updated one. Other idle records remain readable as archives, listed under `merged` and
  in the main log. Concurrent runs remain separate and the older one gets a warning.
- `done` and `stopped` tasks archive after 24 hours. Running or waiting members block both automatic and manual
  archival. New activity or resuming removes the archive flag. At capacity only the oldest
  archived task can be evicted. With no archive to evict, a new start is refused.
- `device.team_cards` and `work_teams.teams` include all unarchived tasks and up to 30 recent archives. Each entry
  adds `title` (at most 24 code points), `status`, optional `retry_at` (Unix seconds), `archived` (boolean) and
  `merged` (array of `{id,title,state}`). A lead task also has `leader` (`{tool,session,terminal}`) and `former`
  (array of `{tool,session}`). Confirmation, `waiting_question`, a waiting child, `choose` and a pending decision
  take precedence as `waiting`. The other values are `running`, `paused`, `failed` and `done` (including stopped).

**Task modes**

- `panel` (会审, Windows, `teams-panel`, `agent-windows/Panel.cs`) takes `tools` in the order `[editor, ...reviewers]`.
  Pick two or three distinct reviewer tools. The editor can use one of those tools in a separate conversation.
  `writer` is the editor role. Reviewer roles are tool names. No `roster`, `discuss`, `team_swap` or targeted `team_say`.
  On in-turn promotion, `brief` waits for the caller to finish. Otherwise `inspect` starts immediately.
  All reviewers get the same read-only request. Each rereads the current project. The host collects their answers
  in tool order (head and tail up to 8,000 characters each) before sending a single `edit` turn to the editor.
  The editor's first line drives the transition. `PANEL: REVISED` starts another review. At `rounds` the task pauses
  with an unverified revision. `team_resume` adds one round, up to 20 total. `PANEL: WAIT` pauses in `decision` until
  the owner replies via `team_say`. A bare resume cannot approve choices. `PANEL: DONE` ends the task, with unanimous
  approval reported only for all `REVIEW: PASS` answers. An unknown editor status pauses for clarification.
  Interruptions preserve collected reviews. Owner guidance takes effect at the next step and follows subsequent rounds.
- `review` (写审): optionally runs a read-only `discuss` round first; then the writer makes changes; when its turn ends, the computer runs `git status`/`git diff` in the
  project folder and passes the changes plus the writer's summary to a read-only reviewer, which starts its reply with
  `REVIEW: PASS` or `REVIEW: CHANGES`. Findings loop back to the writer until it passes or `rounds` are exhausted.
- `lead` (分工协作): the leader is an ordinary conversation that gives work out with the task tools of `remote_ai`
  (`delegate_task`, `task_send`, …; "Tasks a conversation gives out", below) and hears each result as it comes. There are
  no rounds, no lines to be read out of its answers and no separate acceptance: `phase` is `""` while the leader is at
  work and `"members"` while only its tasks are. The task is `done` when the leader's turn ends with nothing it gave out
  still open or untold; `note` is the beginning of that last answer, which the leader is told to write for the owner.
  - `team.tasks` lists the work given out, oldest first (at most 60): the fields of the `task` event below, without `t`
    and `id`, and `session` once the member's conversation is known in its tool. The record (`log`) says under `成员`
    when a task began, waited, asked, ended, or was taken over.
  - Whom the leader may give work to: the members set by the owner (each with its `model` and `effort`), or every
    installed AI with `auto_roster`. Which AI does which kind of work is decided by `agent-windows/Crew.cs`.
  - A leader that fails, or that the owner replaces (`team_swap` with `role: "leader"`), leaves its tasks at work; what
    they hand in is kept and told to the next leader, whose first words list the tasks. A leader's conversation closed
    on the phone pauses the task in the same way.
  - `team_stop` cancels open subtasks. A restart cancels interrupted child turns and preserves timed quota retries
    with verified session bindings. The next leader message lists the interrupted work once.
  - The leader's words are fixed by `tests/LeadCheck.cs`; `tests/delegations_live.py <leader> <member> lead` runs a whole
    task on the real tools.
- `review` likewise pauses with the reviewer's findings kept when the `rounds` are spent without `REVIEW: PASS`; going on
  hands them to the writer in the round added.
- `compare` (并行比稿, `agent-windows/Worktrees.cs`): creates one detached Git worktree per candidate under `<dataDir>/worktrees/<teamId>/<tool>` and runs 2–3 distinct AIs in parallel; when finished, the task enters `choose` with per-candidate summaries, file stats and diffs. `team_say` can refine one or all candidates before picking; `team_pick` verifies and applies the chosen candidate's binary-safe patch (`git apply --check` then `git apply`) to the main project folder (leaving the main folder untouched on conflict) and removes all temporary worktrees (or discards all when `tool: ""`).
- `team_say` lets the owner interject mid-run, resume a paused task with guidance, refine `compare` candidates, or go on with a `review`/`lead` task after `done`/`stopped`.
  In a `lead` task a message without `target` goes to the leader at once; one with a `task_id` goes to that member alone
  (`task_send`), which takes it up in its own conversation also after it had handed in.
  The phone and desktop quick composers recognize one leading address such as `team_id=abc`, `task_id=def`,
  `继续协作「原有协作」` or `修改子任务“补回归”` followed by the new instructions. Both read `teams` again and
  require one exact ID or title match. A subtask must belong to the selected `lead` team and is sent as `target`.
  Only the instructions go in `team_say.text`. A malformed or ambiguous address, unsupported device, pending
  confirmation or question, missing target, rejected request or paused response leaves the draft with an explanation.
  The phone directs `session` addresses to the original chat. The desktop also supports addressed conversations.
  Addressed drafts never fall through to `team_start`. Similar topics and IDs in the body of an independent request
  do not affect normal dispatch.
- `team_swap` lets the owner switch a role's AI, or in a `lead` task give a member's work (`role`: its `task_id`) to another installed AI, at any time; the new one is told what was asked and that part of it may be done. Automatic failover in fully managed teams follows the quota rules below.
- Agents supporting `team_say`, `team_pick`, `team_swap`, `discuss` and `compare` advertise `teams-v2`; relays reject those actions with an upgrade prompt when talking to older `teams`-only agents.

**Selecting members** (`teams-roster`). `team_start.item.roster` is an ordered array of `{role, tool, model, effort?}` entries for `lead` (分工协作).
The first role is `leader` (领队). Preselected teams have one to three additional roles named `member-1`, `member-2` and `member-3` (执行成员).
Each role has its own model and optional reasoning effort (`effort`, omitted when empty for the tool's default). Roles may share a tool and its account quota. `model` can be empty or omitted for
the tool's default. The relay derives `tools` from the roster and includes the roster in `team` and `device.team_cards`.
Every task given to a member is a conversation of its own, begun with that member's model and effort. `team_swap` with
`role: "leader"` can also change the leader's model or reasoning effort while keeping the same tool. An explicit empty `model` or `effort` selects the tool's default.

**Restarting a member** (重启成员). A `team_swap` whose `tool` is the role's own tool restarts that member: the computer
ends the program of the member's chat and starts its tool again on the same conversation in the same terminal (Claude
Code `--resume`, Codex `thread/resume`, ACP `session/load`), with `model` and `effort` where given, so that what the
tool reads when it starts (the account signed in, a renewed quota, its settings) is read again. The chat's readers see
a `note` and the new program's events; nothing the ended program still writes is passed on. Linux supports restarting
an awaited member with a closed terminal and refuses a same-tool replacement while its session is in use.
Where the task waited for that member (running, or paused with rounds left), it goes on: the member
is told `继续完成上面的任务。`. When the phone itself ends a member's chat and goes on with the conversation (`start`
with its `session`, `form: "chat"`), the new terminal takes the member's place in the same way (resuming a paused task
even when the phone opened it with a message). Closing an awaited member's chat pauses the task cleanly rather than
waiting on a closed terminal; when a later dispatch or resume finds a member's terminal closed, the task reopens that
member's known `session` with the same tool and role. If that ID is missing, invalid or busy, or the tool rejects
the restore, the request fails or the task pauses with an explanation. The role and any saved session remain available
for retry. A driver failure on the first restored turn pauses the task unless the leader has exhausted its quota.
There is no retry without `session`. A new role's first turn, an explicit switch to another tool and ordinary
failover after quota exhaustion can still start independent conversations. Resuming a paused task,
sending follow-up guidance to a paused task, quota window reset, or a member completing a turn clears stale failure
marks. Sending a message directly in a leader's chat sets its task `running` again, whatever its state, and sending
directly in the chat of a paused awaited `review` member resumes the task.

A member whose whole answer is only its tool saying that its account ran out (at most 600 characters, words such as
`quota reached`, `usage limit reached`, `upgrade your plan`, `额度已用完`, and no `REVIEW` line; Antigravity CLI 1.5 ends such a turn as done) is taken as a failed turn for quota, as a tool error is.

On Linux the roster chooses tools only: each runs with the default model (see "Default model" below) and its tool's own reasoning effort.

With `item.auto_roster: true` (自动组队), the request supplies only a `leader` entry (including its chosen `model` and
`effort`). The leader names the kind of work and the computer picks the AI. Without `roster`, a lead task keeps its
`tools`, `models` and optional `efforts` maps; its members are the tools after the first.

**Default model.** Where a new conversation is begun and no model was named (an omitted or empty `model`), the computer
uses its own default for the tool: Opus for `claude`, the tool's own for every other (`agent-windows/Models.cs` `Favoured`,
`agent-linux/crew.py` `DEFAULT_MODELS`). On Windows this is the `opus` alias if Claude Code lists it, else the newest Opus
in its list, and `team_models` and `list_models` mark that entry as `is_default`; where the list has no Opus no model is
passed. Before the list is known, and on Linux, the alias `opus` is passed. It applies to `delegate_task`, `ask_ai`, the
roles of a collaboration, robots, and `start` with `form: "chat"` for a new conversation or a handover. The chosen model is
written to `team.models` or the role's `roster` entry, the task card and the terminal, so that going on with it, also after a
restart, uses the same one. A conversation that is resumed keeps its model. `start` with `reopen` and an empty
`model`, and `team_swap` to the same tool with an empty `model`, ask for the tool's own default. Terminals
(`start` without `form`) are begun without a model.

**Models and reasoning effort** (`teams-models`, `teams-effort`, `agent-windows/Models.cs`). Tasks without a roster keep one model and optional effort per tool (`team.models`, `team.efforts`, with the tool's default for an omitted choice). Roster tasks keep `model` and optional `effort` on each role (persisted in `teams.dat` and `restart.json` across restarts and subsequent rounds). The agent uses the model and effort for the
first turn, subsequent rounds (both continuing turns on an active conversation and sessions reopened after close/restart/`team_resume`), `team_swap` or failover, `discuss` and `review` readers, and `compare` candidates. They reach the tools as:
Claude Code `--model <id>` and `--effort <level>`; Codex `model` and `config.model_reasoning_effort` in `thread/start` / `thread/resume`, plus `model` and `effort` on every `turn/start`; an ACP server (`agy acp`) by
`session/set_config_option` (`configId` of the session's `configOptions` entry of category `model`) or else the
earlier `session/set_model`, and the effort by `session/set_config_option` of the entry of category `thought_level`
(agy 1.5.13: `low`, `medium`, `high`, `xhigh`), in that order after `session/new` and before the first prompt. An ACP
server without a `thought_level` entry runs at its own level, which the conversation notes. A model or effort the tool does not offer or
refuses is not replaced by another: the member's turn fails with the tool's words, which the
team treats as any failed member (failover, or `paused`). `team_models` reads the lists from the tools themselves, each
started for a moment in `<dataDir>/models`: Claude Code's `initialize` answer (`models`: `value`, `displayName`, `supportedEffortLevels` when `supportsEffort` is not false, and `default`'s `resolvedModel` marking `is_default`), Codex's `model/list` (`id`, `displayName`, `supportedReasoningEfforts[].reasoningEffort` as `efforts`, `defaultReasoningEffort` as `default_effort`, `isDefault` as `is_default`; `hidden` ones left
out), and an ACP server's `session/new` (the `model` config option's values, or `models.availableModels`, each with the
values of the `thought_level` option as `efforts` and its current value as `default_effort`). A list is
kept 10 minutes (a tool that said nothing is asked again after a minute); at most 40 models a tool and 16 effort tiers a model. Model names are
`[A-Za-z0-9][A-Za-z0-9._:/[\]-]{0,79}` (`gpt-5.1-codex`, `sonnet[1m]`, `models/gemini-3-pro`) and effort tiers are `[a-z0-9][a-z0-9_-]{0,31}` (`low`, `medium`, `high`, `xhigh`, `max`, `ultra`): the computer and the
relay refuse anything else, since the values go onto a command line or RPC request as-is. A team's detail (`team`) carries
`models`, optional `efforts`, and `roster` (including each role's `effort` when set); the relay passes `models` of `team_start` and `model` of `team_swap` only to a computer with
`teams-models`, and non-empty `effort`/`efforts` only to a computer with `teams-effort`, refusing them otherwise.

**Tasks in the lists** (`teams-grouped`). `device.team_cards` (newest first within each group, up to 60 with `teams-status`, `[]` while remote access is
off) gives each task as `{"id", "dir", "dirs" (workspace list), "goal" (cut to 200), "mode", "state", "phase" ("", "discuss", "members", "decision", "inspect", "edit", "brief"; "verify" from computers before this),
"note" (cut to 200), "updated" (Unix seconds of its last step), "awaited" (roles), "tools", "models"}`, with optional
`auto_dir` (`true` with `teams-auto-dir`), `autonomy` (`auto`/`semi`/`manual`, with `teams-autonomy`), `efforts`, `roster` (carrying `effort` when set), `auto_roster`, `task_counts` (`{running, waiting, failed, done, total}`), `waiting_question` (`{task_id, title, tool, question, choices, ask_id?}`), and
`"confirm": true` where a member whose turn it waits for asks for a confirmation. In `lead` mode, a leader reply starting with `TEAM: WAIT` pauses the task in `phase: "decision"` for owner confirmation rather than marking it `done`. With `teams-multi-dir`, `delegate_task` accepts optional `dir` within the parent task's authorized `dirs`, scoping `files` conflict detection per `(dir, file)` so different projects run in parallel without blocking each other. With `teams-auto-dir`, `auto_dir: true` tasks dynamically authorize all registered workspaces (and newly created projects via `create_project`) and merge matched/dispatched projects into `dirs` as work progresses. Delegated subtasks track activity timestamps and trigger a silent-stall check-in (default 10 minutes) before alerting the leader. Each terminal and session carries
`team`. A team's detail keeps `members` (role → terminal) and adds `member_sessions` (role → `{"id", "tool"}`): each
role's conversation in its tool, learnt from the terminal that runs it and kept when the terminal is gone, so its
history can be opened. A conversation stays listed under its task when its member was replaced or begun anew (up to 60
a task); tasks kept from before this learn their members' conversations from the terminals the computer still lists.
Once a task is removed nothing carries its id any more and its conversations are listed by themselves; a viewer shows a
`team` that is not among `team_cards` (an older terminal the relay still keeps) as no task.

**Leader turns on Windows.** The first MCP tool list uses the selected roster and workspace scope even while
the leader's driver is starting. A failed bridge lookup is retried within a fixed time budget. A failed
`tools/list` returns a protocol error. The bridge never retries a tool invocation. Only `delegate_task`
creates a member card. Codex notifications for another thread cannot end the parent turn or supply its answer.
On a shared server, a request naming a thread goes only to its registered owner. A request arriving before
registration waits up to five seconds. If still unclaimed, it receives an error. An independently opened
thread retains its own route when the parent closes.
If a closing turn refuses an interjection, the queued follow-up carries the conversation forward.
When Codex reports a completed turn with interjections still unacknowledged, the Windows driver allows
30 seconds for the replies. This limit starts after completion and does not limit execution time. If
delivery remains uncertain, the team pauses for the owner to check the conversation. The agent does
not replay the uncertain input or switch leaders. Separately queued input can still start a turn.
Member reports remain attached to the live leader so an owner reply in the original chat can resume delivery.

With no outstanding member work, a leader may put `TEAM: CONTINUE` alone on the first line and describe
the remaining work below. In `auto`, the computer sends a continuation to the same idle leader. An empty
answer or a short progress report without a result may prompt up to two consecutive follow-ups. A repeated
marked report or an exhausted continuation limit gives one other available leader a final attempt. If there is no
replacement or the attempt also stalls, `phase=decision`, `status=waiting` and `note` explain the blocker and the
owner's choices. An owner reply or explicit resume resets the limits. `semi` and `manual` pause for the owner.
`TEAM: WAIT` blocks automatic leader turns. Children can finish, ask questions and receive answers. Results remain
on the task cards and in the encrypted task record through restart. While waiting they consume no delivery attempts.
The next owner reply or resume carries pending results once, ordered by `task_id`. A child result cannot answer the
leader's question. Stopping cancels active children. A member failure is reported to the leader and does not trigger
leader replacement or pause the team. An automatic turn never
confirms spending, linking cards, deletion, external communication or deployment. Only existing grants apply.

**Automatic recovery on Windows** (`teams-status`). Only fully managed, interrupted work without an outstanding
confirmation or decision is eligible. After startup settles (15 seconds), the computer attempts one continuation
of the original conversation with its current online grant. Failed restoration pauses the task. A claimed turn
with uncertain delivery after a crash requires an owner decision. An exhausted leader hands off the project,
current progress and delegated tasks to an available AI. Without a replacement the task waits until the last
exhausted primary quota window resets, or 30 minutes when no reset is known. A newly available backup can take
over earlier. The retry time and counters survive restarts. After three unsuccessful retries the owner decides.
Stopping, resuming, adding instructions or changing the assigned AI supersedes the scheduled retry.
A named child in an `auto` team is also eligible for reassignment within the allowed roster. The new tool uses
its own model and effort choices. The computer records the change and informs the leader. Without a replacement,
the child queues for a timed retry under the original `task_id` and session.

Member reports stay queued until the leader has handed control to the members, even if the chat is
already idle. If a result or question cannot reach its parent conversation, the Windows agent keeps it pending
and retries while the parent is idle. After the first failure it waits 2, 4, 8, 16 and 30 seconds between
attempts. Busy conversations and pending owner decisions consume no attempts. After six failed attempts
a team waiting for member reports pauses with a delivery notice. Resuming the leader allows delivery
to run again when its turn ends. Stopping the parent cancels automatic delivery.

**Older relays and computers.** A relay from before these filters `info.features` to what it knows and rebuilds each
question field by field: it drops `organize`, `teams-models`, `teams-grouped`, `teams-roster`, `teams-effort` and `teams-flex-rounds` from `device.features`, gives no `team_cards` and
no `team` fields, refuses `team_models` as unsupported, and passes `team_start` and `team_swap` without `models`, `model`, `efforts` or `effort`. A viewer therefore offers models, grouping, roster and reasoning effort only where `device.features` has those words (degrading unsupported reasoning effort to tool default with an upgrade note), which only a
relay and a computer that both have them give. A computer without `teams-models` or `teams-effort` is refused non-empty model/effort choices by the relay, so a team never starts silently with defaults the owner did not choose. A computer from before `team.tasks` runs a
lead task in rounds of `ASSIGN` lines (3, as none are sent); the viewer then shows its leader and its record only.

## Chats

With `chat-empty`, the computer reports a boolean `empty` on each live chat. A fresh chat is empty until
the driver accepts a message (including a queued message or an attachment). Resumed chats report false.
A tool may allocate an ID or create a file before the first turn. Neither is evidence of a message.
The relay exposes the flag only for capable agents. An absent flag means unknown. A viewer waiting for
the first report refreshes the terminal list before choosing how to switch.

With `chat-empty` and `reopen`, switch an empty chat immediately using
`{id, action:"start", form:"chat", reopen:<terminal id>, replace_empty:true, dir, tool, model, effort?, mode?}`.
`model` may be empty for the tool default. Both relay and computer check that the source is a running
standalone project chat in the same directory, empty, starting or idle, outside a team or delegated task.
The target must support structured chat. Extra options including `session`, `from`, `text`, `restart`,
`worktree` and `branch` are invalid. The computer rechecks emptiness when executing the request. It uses
the same terminal slot, workspace, branch and effective permissions (unless an allowed mode was requested).
The old terminal keeps its slot while a worker starts the driver and waits up to 15 seconds for its
handshake. Other operations and reports continue. A second switch on the same source is rejected.
Delivery of the same operation ID joins the existing operation or returns its retained receipt.
Before publishing the new terminal the computer rechecks source identity, project, permissions,
team/task membership, state and emptiness under the operation lock. A message accepted by the old
chat cancels replacement. The losing driver is shut down outside the lock.
On failure the old chat remains available. Success returns the new `terminal` and `result.replaced_empty:true`.
After success the new terminal also reports `replaces:<old terminal id>`. Windows keeps this relationship,
the operation ID, draft state, mode and workspace over a managed restart. A draft starts a fresh driver
instead of resuming an unpersisted session. A pending switch at shutdown leaves the source in the restart list.
When a replacement times out, the relay removes the provisional terminal, marks the error with
`result.unconfirmed:true` and keeps the request ID for reconciliation. A late success receipt or a
matching terminal report can still complete it. A late success restores the provisional record only
for the same computer instance and a running target in the same terminal list. If the list is absent,
success remains unconfirmed until a `replaces` report. A definite failure clears `unconfirmed`.
Viewers follow the confirmed `replaces` relationship
even when their own wait ended earlier.
There is no handover prompt or entry in `handovers.json`. Viewers carry the draft and uploaded attachment
references to the new terminal. Linux supports this for Claude Code and Codex, with manual model and effort
entry when there is no model catalog.

An older relay may strip the capability and terminal flag. Viewers can still read `empty` on the driver's
idle `state` event. With a complete event stream and no evidence of a turn, viewers ask for confirmation
if the computer predates the flag. A truncated or malformed event stream cannot establish emptiness.
They open a new chat first. Computers predating `chat-empty` never emit a readiness event, so a
confirmed legacy switch accepts a running, idle target. If the overview advertises `chat-empty` or
the original driver's events verified emptiness, viewers require idle plus a driver handshake.
The driver emits `{t:"ready"}` after successful initialization of a fresh chat. For Codex an idle
thread with an ID returned by `thread/start` also suffices. An early idle from Claude or Pi does not.
If readiness cannot be confirmed, the old chat stays open. If the driver identified the original as
empty, the viewer sends `close` with `if_empty:true`.
The relay and computer reject a guarded close if the chat has received a turn, is no longer idle, or belongs to a
team or delegated task. The fallback requires a spare slot. A legacy cross-tool start cannot transfer an isolated worktree.
Viewers ask before using the main project folder and leave the existing branch and files intact.
The agents exclude replaced session IDs from later scans using a private `replaced` list in
`conversation-marks.json` (up to 300 entries). Recent IDs also travel in `info.superseded` for other relays.
The tools' own history files are left untouched.

For a normal `from` handover, an omitted or empty `mode` inherits the live source's effective mode,
subject to the current computer permission limit.

With the `chat-model` and `reopen` capabilities, a viewer may also send `start` with `reopen`, the original
`dir` and `tool`, `form: "chat"`, `model` (empty for the tool default), optional `effort` and optional `mode`.
This reopens an idle standalone chat in its original workspace and continues its saved session. The permission
mode carries over unless the viewer specifies another mode within the computer's permission limit. If the chat
has never received a message, the computer opens a fresh chat with the requested
parameters. Its acknowledgment includes `result.replaced_empty: true` so the viewer can follow the returned
terminal ID even when the tool assigns a new session ID. Passing `restart: true` with `reopen` (keeping the same `form` on any idle standalone session tool,
even before a brand-new chat has received a saved session ID) cold-restarts the underlying CLI process in place, retires
any warm pooled shared server for that tool (`SharedServerPool.Retire`), reloads cold-loaded configs (MCP servers, skills,
rules, environment variables, credentials), preserves `model`, `effort`, `mode` and `worktree`, and emits a confirmation
`note` item in structured chats. A view switch still takes no model parameters. Team members use `team_swap` on their own role.

With the `handover` capability, a viewer may switch a standalone project conversation to another chat AI in place by
sending `start` with `form: "chat"`, the target `tool`, the same `dir`, `from_tool`, `from` (source session id),
required `text` (the owner's next message), and optional `model`/`effort`/`mode` (without `session`, `reopen`,
`history`, `fork`, `takeover`, or `worktree`). The relay and computer accept a listed source or a live chat
with `empty:false` matching the source tool, session ID and project. Until the first scan lists the conversation,
the computer uses recent user and assistant messages held by the driver for the summary and displayed history.
Both reject team members. If a phone terminal is running the source, the relay refuses while `busy` or `confirm` and
counts that terminal's slot as freed for `MAX_TERMINALS`. The computer looks up `<data>/handovers.json`: if `tool`
already participated earlier in the same handover thread and its most recent session still exists in the workspace,
is not running in another terminal, and is not held externally, the computer resumes that prior session instead of
opening a new one (otherwise starting a fresh session). The computer reads the source/thread turns, closes any idle
phone terminal running the source, starts or resumes the target tool, emits one `history` event containing the full
handover timeline in chronological order separated by `{role: "switch", tool, text}` rows and ending with a `switch`
row for the new tool (`more: true` if the earliest visit was truncated), and sends a delta summary covering only
the intermediate turns since `tool` paused (`ResumeBrief` / `resume_handover`) when resuming an earlier participant—or
`Brief(source)` when joining fresh—followed by `"\n\n【现在的要求】\n" + text` (clients display only the owner's text after
`【现在的要求】`). `<data>/handovers.json` stores `{threads: [{title, turns: [{tool, session, model?}, ...]}]}` (up to 500
threads and 50 turns per thread, automatically migrating v1 `links` entries on load). Reading or recalling a thread
with repeated sessions splits transcripts at `【对话交接】...【现在的要求】\n` markers (`SplitVisits`) to preserve
chronological order across all switches and includes optional `model` markers on `{role: "switch", tool, model?, text}` rows.
Session listings hide superseded turns (`GoneOn`, any turn before the active tail, plus any active pending `HandedFrom`
source before the new tool emits its session ID) and title the active session with the first turn's title.

To keep one logical conversation represented as a single list item across model switches (`reopen`) and cross-AI switches
(`handover`) in both the relay and all viewers:
- Agents attach optional `thread_id` (canonical lowercase root `<tool>:<session>` of a handover chain) and `chain`
  (ordered `[{tool, model?}]` transitions, up to 16 entries) to both `terminals[]` and `sessions[]`, and report
  `info.superseded` (up to 400 lowercase `<tool>:<session>` keys of superseded/handing-over source turns).
- When `start` with `reopen` is acknowledged without error, the relay immediately removes the superseded `reopen`
  terminal from `threads` (whether empty or saved), and `_single()` deduplicates closed terminals by both
  `(tool, session)` (case-insensitive) and `thread_id`. On `agent()` reports, the relay also prunes closed terminals
  matching `info.superseded` so historical split entries self-heal cleanly.
- On workspace scans, the Windows agent non-destructively recovers legacy unlinked split conversations whose transcript
  opening user message contains `【对话交接】...原对话 ID：<id>`, merging them oldest-to-newest into `handovers.json`
  without modifying or deleting any transcript files. Viewers (`web/app.js`, `web-app/src/runtime/threads.ts`) key and
  deduplicate rows by canonical `thread_id` (falling back to `<tool>:<session>`), retaining the active/latest segment's
  status and displaying compact AI/model transition markers.

Client delivery presentation distinguishes queueing/retry, acceptance, rejection, and unknown outcome.
An HTTP 5xx or a lost response may retry the existing operation ID and unchanged payload; it is not a
definitive rejection. A successful terminal-operation acknowledgment may only mean the relay queued the
operation, not that the computer or tool received it. The UI labels this as submitted, awaiting the
conversation. The echoed user item reconciles by `op` (and `ops` when multiple queued operations were merged into one turn). When the
retry deadline expires after an attempted send, the outcome is unknown. The UI must not invite an
unqualified new send. Page recreation retains that uncertainty and never automatically replays attempted
operations. Acknowledgments clear only the matching draft, preserving edits made while delivery was pending.
These presentation rules do not change the wire format or the existing operation deduplication contract.

On Windows each Claude Code chat writes its `stream-json` frames in order on a separate worker.
While Claude is reading a large attachment, the agent continues consuming stdout and reporting
heartbeats. For a prompt sent directly by `start` or `say`, the agent reserves the operation ID
until the write finishes. A broken pipe fails outstanding writes. Only Claude's echoed `user`
item confirms receipt. Prompts held for a turn after an interrupt retain the batching rules below.
If a resumed chat's initial attachment is still queued when polling times out, the embedded chat
page carries the original operation ID, text and attachment names into the running terminal.
It shows an unknown outcome until the corresponding echo arrives and never resends on reload.

The console sends `say` immediately for running Codex, Claude Code and Pi chats. Explicit next-turn
drafts and prompts for sequential ACP drivers wait locally. Only never-submitted `waiting` drafts can
auto-flush on idle. The live stream and overview share a single dispatcher keyed by terminal and ordered
by sequence. A stop reserves that terminal before the request goes out. A plain stop pauses drafts,
while stop-and-merge submits the selected batch once. Drafts are scoped to the connection and computer.
Reopening the same tool session under a different terminal restores them paused. The computer-owned
hook outbox uses `withdraw` and `release` separately. Its truncated preview is never used as a prompt.

On Windows a duplicate interrupt during cancellation preserves input for the next turn. Codex buffers
input while `turn/start` has no ID yet and ignores a completion for a different turn. A merged user
echo carries the first operation ID in `op` and the complete ordered list in `ops`.

A chat is a terminal whose program is not drawn on a screen: the computer runs Claude Code or Codex through the
tool's own structured mode, and the terminal's output is the conversation's events, one JSON object a line. It is
what the phone shows as a conversation (`web/chat/`; the terminal page hands such a terminal over to it), begun by
`start` with `form: "chat"`. Everything a terminal has applies: numbered output, `after`, `reset`, several readers,
the list, `close`, `rename`, keeping it across an update of the computer's program. The computer offers it with the
capability `chat` (Windows program 1.7.0, Linux agent 0.7.0; the Rust agent does not).

| Tool | Run as | Said | Stopped | Asks |
| --- | --- | --- | --- | --- |
| Claude Code | `claude -p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --replay-user-messages --permission-prompt-tool stdio --session-id <new id>` (or `--resume <id>`), with `--permission-mode plan` or `acceptEdits` for the computer's `read` and `edit` | a `user` message on its standard input; one sent while it works is taken when it gets to it | the control request `interrupt` | a `can_use_tool` control request, answered `allow` (with the input), `allow` with one validated and displayed `updatedPermissions` suggestion for `always`, or `deny` |
| Codex | `codex app-server`; `thread/start` with the project folder (`sandbox` for `read` and `edit`) or `thread/resume` | `turn/start`, or `turn/steer` while a turn runs | `turn/interrupt` of the running turn | `item/commandExecution/requestApproval` and `item/fileChange/requestApproval`, answered `accept`, `acceptForSession`, `decline`; `item/tool/requestUserInput` with one question and its choices |
| Antigravity CLI | `agy acp` (Agent Client Protocol, JSON-RPC 2.0): `initialize` offering no file system and no terminal, then `session/new` with the project folder or `session/load` (its replayed history is passed over; the phone is shown the transcript instead). Its own way of working stays: `read` and `edit` are not passed | `session/prompt`; messages sent while a turn runs wait and are merged into one prompt when the turn ends (ACP has no way to add to a running turn) | the notification `session/cancel`; the prompt is answered `stopReason: cancelled` | `session/request_permission`, answered with the option of kind `allow_once`, `allow_always` or `reject_once` |

Run on Claude Code 2.1.283, Codex 0.163.0 and Antigravity CLI 1.5.12 (`AcpChat.cs`; any other tool serving ACP
is driven by the same class). The computer offers chats of Antigravity CLI with the capability `chat-agy` beside
`chat`; the relay refuses `form: "chat"` for `agy` without it. The conversation is the tool's own and saved where its other
windows find it: it is listed with the others, and can be gone on with in a terminal or a desktop app once the chat
is closed. While a chat has it, the computer lists it as held by the phone's own program. Requests of the tools that
this protocol does not answer are refused, so that the tool does not wait.

A command the model sends to the background ends the turn before the command does. Claude Code 2.1.322 lists such
commands in `system` / `background_tasks_changed` (`tasks`, the whole list each time); when one ends it sends
`task_notification`, an empty list, and goes on by itself in a turn of its own (`result` with `origin`). Codex
0.163.0 waits for its command within the same turn. The phone is shown every turn as it ends; a collaboration task
(Teams.cs) takes a member's turn as over only when nothing it started still runs in the background, and passes on
what it said at the end of the turn that follows. Entries marked `ambient` (for example, live-update watchers)
do not hold a member's result. A subagent marked `awaited` reports to its waiting tool call and does not start
a follow-up turn, so it does not hold the result either. The chat stays `busy` between the intermediate
`result` and the result of the follow-up turn. A requested Windows chat closure reports a normal exit,
while an independent process exit retains the tool's exit code.

Structured `ask` events may include optional metadata fields computed by `ApprovalDetail.Inspect`:
- `risk`: `"high"` when the command requests disabling sandbox protection or matches high-risk shell patterns (recursive force delete, force Git push/reset, remote-script pipe execution, privileged/disk operations, or `DROP TABLE`/`DROP DATABASE`);
- `risk_reason`: concise Chinese explanation shown alongside the high-risk badge;
- `command`: extracted command text when the tool input is structured JSON;
- `preview`: surrogate-safe bounded preview (at most 4 lines / 512 characters) when the full `text` is longer, allowing clients to collapse verbose prompts behind an expand toggle.

Failed `turn` events (`end: "failed"`) sanitize ANSI escape sequences and redact leaked bearer/API tokens via `TurnFailures.FormatTurnError`, and may carry optional `failure_kind` (`auth`, `quota`, `rate_limit`, `context_limit`, `model_unavailable`, `network`, `not_found`, `process_crash`) alongside an actionable Chinese recovery hint in `error`.

On Windows (`agent-windows/Peers.cs`), a chat can consult another installed chat-capable AI in the same project
mid-turn through a per-conversation local MCP server (`remote_ai`, tool `ask_ai(tool, question, fresh?, model?, effort?)`) bridged by
`RemoteCliAgent.exe --mcp <pipe> <token>` over a named pipe (`RemoteCli.peers.<hash>`). For standalone project chats
not yet inside a collaboration task, `remote_ai` also exposes `start_collaboration(goal, mode?, context?, members?, reviewer?, rounds?, rules?)`
(default `mode: "lead"`, `auto_roster: true`): calling it displays a phone confirmation card via the chat's
`ask` event (without `always`), and upon user approval promotes the current conversation in-place as the task's `leader`
or `writer`, returning the collaboration prompt inside the active turn, so that a leader gives work out in that same turn.
For `mode: "panel"`, `members` lists two or three distinct reviewer tools (defaults to two, preferring tools other
than the caller). The caller becomes the editor and yields the current turn before reviews start. The server is attached only
for that session without modifying global tool settings: Claude Code receives `--mcp-config <temp.json>` (with
`MCP_TOOL_TIMEOUT=300000`), Codex receives `-c mcp_servers.remote_ai.{command,args,tool_timeout_sec,startup_timeout_sec}`
on `codex app-server`, and Antigravity CLI receives `mcpServers` in ACP `session/new` / `session/load`. The stdio
bridge accepts both newline-delimited JSON and `Content-Length` framed JSON-RPC messages. Because Antigravity CLI
aborts MCP tool calls at 180 seconds and spills outputs above ~10 KB UTF-8 to disk, calls from `agy` wait
at most 168 seconds (`ask_ai`, `ask_result`, and the `start_collaboration` confirmation), and one reply stays within 8,600 UTF-8 bytes
so responses return inline cleanly. `tools/list`
omits the caller itself in `ask_ai` and embeds each peer's current quota and tight (>=80%) warning from `Quotas.cs`.
CLI-level tool permission prompts for `ask_ai` and `start_collaboration` are auto-approved (the latter uses Remote AI's
own phone confirmation card) and shown as `step` items (`请教 <工具>：...` / `发起协作 · ...`). The consulted
peer runs in `read` mode without MCP (preventing recursion), receives a compact read-only workspace snapshot on its first
turn, automatically denies write/command permission prompts
(allowing only read/search inspection on ACP), reuses its read-only session for the same tool, resolved model and effort unless `fresh: true`, and is
disposed together with any temporary config file when the caller chat closes.

A consultation is not bound to the call that began it (`agent-windows/Consultations.cs`). One call waits 168 seconds
for `agy` and 240 seconds for other callers. When the peer has not finished by then, `ask_ai` returns a normal
(non-error) result that says it is still at work and gives `ask_id`, the time spent, the latest step and the text
written so far; the peer goes on. `ask_result(ask_id, offset?, stop?)` waits for the same question again, for as long
as one call may, and returns the answer. An answer longer than one reply is given in pages: the result ends with the
`offset` to continue from. The last 20 ended questions of a conversation can be fetched again. `stop: true` ends the
question and returns what had been written. Questions to the same peer session are answered in the order asked.
A question ends early when it is stopped this way, when the caller's turn is stopped, when the caller chat closes,
when the first `ask_ai` call is cancelled before its `ask_id` was returned, or when the peer gives no event for 30
minutes. Cancelling an `ask_result` call only ends the wait. A failure is returned with `isError: true`, its cause,
and the text written before it.

On Windows the caller receives `task` events with `kind: "consult"`, `id: "consult-<ask_id>"`, `task_id: "<ask_id>"`, `terminal: ""`, `tool`, `title`, `question`, `started` (Unix milliseconds) and `state`. The same card updates in place from `queued` or `running` with a progress `note` to `completed` with `said`, or `failed` / `cancelled` with `error` and a final `ended` timestamp. The question and answer previews are limited to 500 characters each. A single MCP wait expiring does not end the card. It expands inline and never opens a writable terminal. Delegated work retains a separate child terminal that can be opened from its parent even while omitted from the top-level list.

On Windows, `ask_ai` and `delegate_task` advertise cached default and representative models in `tools/list`.
Both accept a model ID, display name or family alias. For example, `astra` selects the newest Astra version
in the tool's catalogue. An omitted model uses the default model described under "Default model". An unknown or ambiguous selection returns
an error with candidate IDs. If the tool supplies no catalogue, a syntactically valid ID passes through.
An explicit `effort` must match an advertised tier when the selected model lists its tiers.

The read-only `list_models(tool?, offset?)` tool returns JSON text with a `models` object keyed by available
tool. Each entry includes `id`, `label`, `is_default`, `efforts` and `default_effort`. An empty array means
the tool has no known entries. For Antigravity callers a long catalogue is paginated within 8,600 UTF-8 bytes.
Pass `next_offset` as `offset` with the same tool filter to read the next page.

#### Work online in a collaboration (`live_check`)

A team keeps what its owner allowed to be done online (`agent-windows/LiveGrant.cs`, `agent-linux/live_grant.py`). Without
it the leader and the members stay with local changes, tests and read-only checks, and stop before changing files online,
restarting a service or publishing. With it nobody asks again for what it covers.

- `team.live` (absent where nothing is allowed): `{"projects": [...], "services": [...], "actions": [...], "quote", "at"}`.
  `services` is empty for the services the task is about. `actions` are of `backup`, `modify`, `restart`, `verify` and
  `release`. `quote` is the sentence it rests on, `at` Unix milliseconds. It is saved with the team, so a restart, 继续
  or a new leader keeps it. Each change is a line of `team.log` under `切换` (`线上授权：项目…；服务…；可执行…（依据：…）`).
- It is read from the owner's words only: `goal` and `rules` of `team_start`, `team_say`, and what the owner writes into the
  leader's or a member's own conversation. “核查通过即可上线”, “修好后直接部署” and “可以上线” allow the four standard
  actions. `release` (publishing a version with the push that belongs to it) needs 发布, 发版 or 推送 in those words. A plain
  “可以” counts where the leader's last words asked to go online. Questions, quoted text, “用户已授权…” as another AI
  writes it, `context`, attachments and `team_resume` allow nothing. Words an ordinary conversation sends with
  `send_to_conversation` count once the owner confirmed that very text. Of a goal an AI writes for `start_collaboration`
  only what the confirmation shows counts (400 characters, 200 of `rules`).
- It holds in the projects those words name, else in the projects the task is in at that time. A project that joins
  later is not covered. “只重启影院面板” limits `services`. “论文先不要上线” removes that project, “不要推送” the action, and
  “先不要上线” or “上线前先让我确认” takes all of it back: members at work are told at once.
- `delegate_task` takes `live: {"service", "actions"?}` (without `actions`: all but `release`) from the leader of a team. It
  is refused where the grant does not cover the task's project, the service or an action, or the task reads only. A
  queued task is checked again when it begins. Members that may change files are told the grant with their first words,
  and again when it changed. The task card (`team.tasks`, the `task` event, `task_status`) carries `live: {"service",
  "actions", "state"?, "reason"?}`, where `state` is `checked`, `done`, `refused` or `failed` after the last `live_check`.
- `live_check(stage, service, actions?, preflight?, backup?, rollback?, files?, health?, note?, project?)` is offered to the
  leader of a team and its members (`project` to the leader). `stage: "before"` passes with the grant,
  `preflight: "passed"` and, for `modify`, `backup`, `rollback` and `files: [{"path", "expected_sha256",
  "actual_sha256"}]` whose two hashes agree (`absent` for a file that is not there yet). `stage: "after"` records
  `health: "passed"` or `"failed"`. The tool connects to no server: it judges what the AI found and keeps the outcome on
  the card and in the log.
- A refusal begins with its reason: `缺少授权`, `缺少目标服务`, `缺少预检结果`, `预检未通过`, `缺少备份`, `缺少回滚办法`,
  `缺少哈希核对`, `哈希无效`, `哈希不一致`, `缺少健康检查结果` or `健康检查失败`, followed by the project, file or finding.
- The grant changes no permission of a conversation on this computer: read mode, folders, `RemoteMaxMode` and the tools' own
  approvals stay as they are. Other projects, deleting or overwriting data and spending money need the owner each time, and
  credentials are read only through the project's own tools. Ordinary conversations and robots have no `live_check`.

`tests/live_grant_cases.json` holds the sentences both programs read alike (`tests/lead_check.py`,
`agent-linux/test_live_grant.py`).

#### Tasks a conversation gives out (`delegate_task`)

A conversation the phone runs (a chat with a terminal id, not one in read mode) is also offered five task tools by the
same `remote_ai` server (`agent-windows/Delegations.cs`, `agent-linux/delegations.py`; capability `tasks`). A
conversation that is itself such a task can consult peers (`ask_ai`, plus `list_models` on Windows), so work is given out one level deep.

- `delegate_task(task, task_id?, session?, kind?, tool?, files?, references?, after?, read_only?, title?, model?, effort?, isolation?, live?)`
  with `task_id` or `session` resolves exactly one task owned by the caller and passes `task` to `task_send`.
  An optional `tool` must match. Only `title` is also accepted. Unknown or ambiguous targets and conflicting options
  fail without dispatching. An ended task needs a recoverable session to continue. Without a target this starts a new
  conversation in the caller's folder, or with `isolation: "worktree"` in a new Git worktree of the project
  (`Worktrees.CreateSessionWorktree` on Windows, a detached worktree on Linux). Its permission mode is the caller's,
  never wider than `RemoteMaxMode`. Its first words are `【子任务】<caller> 在另一段对话里把这项工作派给你…` followed by
  `task`, the results it waited for, what others are doing in the same folder, and how to report. The call returns at
  once: `已派出子任务 <id>（<tool> · <title>）` and the instruction not to wait or poll. `effort` is Windows only; on Linux `model` is for `claude` and `codex` and is passed on as it is given.
  - `kind` (`build`, `debug`, `ui`, `write`, `review`, `research`) lets the computer pick the AI (`agent-windows/Crew.cs`,
    `agent-linux/crew.py`): by what each is good at, how much of its account is used and what it has at hand; a review goes
    to another AI than the giver where there is one. `review` and `research` read only unless `read_only` says otherwise.
    An AI picked this way whose account runs out is replaced by the next (told what was asked and to look at the changes
    made so far) and is passed over for 20 minutes. See automatic recovery above for named Windows team members.
  - Without `model` a Claude Code task is begun with Opus. Where its turn fails because Opus alone is out (its own limit, or
    the account does not have it), the task goes on once with the tool's own default, before another tool is considered;
    `model_note` says so on the card, in `task_status` and with the result. A model that was named is not replaced.
  - `files`: what it will change, relative to the folder. A task that would change the same files as one at work in the
    same folder waits for it. `after`: ids of tasks it needs; it begins when they have completed, with their results in
    its first words, and is given up (and told) where one of them did not complete.
  - `references` is an optional array of read-only project-relative file paths for a new task, e.g.
    `["refs/首页.png", "refs/page.html", "refs/reference.json"]`. The leader checks that these files are
    available in the member's project or worktree. Pass only paths, never credentials, URLs or chat text.
    Windows and Linux put the paths in the member's first prompt (including `read_only` reviews), task
    cards and `task_status`. The member opens them locally and reports missing files. This does not copy
    files, grant access, enforce a new filesystem permission or reserve paths in the `files` write queue.
    Use up to 40 paths with file extensions, each at most 512 characters. Absolute paths, traversal and
    control characters are rejected before dispatch. For follow-ups, give new paths in `task_send.message`.
  - At most 6 tasks of a conversation are at work at once, the others wait (`queued`, with the reason in `note`); at most
    16 may be open.
- `task_send(task_id, message)`: says something to a task. At work, it hears it now; waiting, it begins with it; ended,
  it goes on in the same conversation (the tool's own session) and hands in again. After a computer restart,
  Windows and Linux restore an ended lead task only when its durable task id, parent leader session, child session,
  tool, project folder, effective read/write mode, model or effort, files, references, dependencies and worktree
  evidence all match the saved task card. The restored record is registered without opening a terminal or replaying
  the old result. A `task_send` or `team_say(target=<task_id>)` then opens the original child session with the same
  scope. Missing, stale, conflicting or narrowed evidence is refused and the task remains available for review.
  Repeating the request keeps the original task id and does not create another task. Pending questions and approvals
  are not restored.
- `task_status(task_id)`: state and, once ended, the result (folded to 24,000 characters); marks it delivered.
- `task_cancel(task_id, reason?)`: stops the task and closes its conversation where that can be opened again (below); an ended task keeps its result.
- `task_answer(task_id, answer)`: answers the question with choices a task asks, by the choice's number (from 1) or
  words. Approvals (commands, edits) are not answerable here: they stay on the phone.
- `read_parent_context(turns?, query?)` (Windows, delegated subtasks only, read-only): returns excerpts from the parent
  conversation (`user` and `assistant` messages only, 1–20 turns, default 6, optional case-insensitive keyword filter,
  capped at 8,000 characters total) so a child task can verify missing paths or decisions on demand without stuffing the
  entire parent transcript into its opening prompt.
- `create_project(name, parent?)` (Windows, `auto_dir` leaders outside `read` mode): creates a new project folder under
  an existing workspace's parent directory (rejecting path separators, traversal, invalid names, and the 30-project cap),
  registers it in `terminal-projects.json`, and immediately makes it available to `delegate_task(dir=...)`. If `parent`
  is omitted and multiple parent directories tie for highest frequency, returns candidate roots instead of guessing.
- `list_conversations(project?, team_id?, active_only?, limit?)` and `read_conversation(tool, session, turns?, query?)` (Windows,
  read-only) let standalone project chats, Agent leaders and active robots inspect other visible conversations.
  Rows include `team_id`, `team_role`, `task_id` and `can_send`. Use the current `leader` row for an existing Agent task.
  A delegated child can only inspect its own parent via `read_parent_context`. The read operation returns
  bounded `user`/`assistant` excerpts (up to 8,000 characters) strictly for sessions present in the computer's inventory.
- `send_to_conversation(tool, session, text)` on Windows delivers a `【Agent 代理跟进】` message to a reachable
  conversation or resumes the exact saved session in its registered project. No takeover or fork is requested.
  For a current or former team leader, Windows uses `Teams.Say` on the original team with the current leader.
  For a team member it uses the original `task_id` as `target`. `note` names the recipient. An independent child
  still needs its own parent's `task_send`. Self, hidden, unknown and pending-confirmation targets are refused.
  Read-only callers cannot send. A failed lookup never creates a new conversation. Approval binds the original
  address, the resolved recipient and the exact text. A forwarded AI message cannot create an online grant.
  Each standalone send requires an owner confirmation for that session and text, followed by another permission
  and target check. A caller cannot grant approval through tool arguments. Leaders log dispatches in the team timeline.
  `auto` leaders and robots can send directly. `semi`/`manual` leaders receive `requires_confirmation`
  until the owner approves that specific target and message via `TEAM: WAIT` confirmation.

When a task's turn ends (`done` → completed, `stopped` → cancelled, `failed`), its
result is told to the giver with `say`: at once where the giver is `idle`, else when the giver's turn ends; results of
several tasks that ended meanwhile go in one message. The message begins `【子任务结果】…由 Remote AI 送回，不是用户的新要求`,
gives each task as `## 子任务 <id>（<tool> · <title>）已完成，用时 N 秒` and its result (12,000 characters in all; a
longer one is folded where it is alone, else pointed to `task_status`), says how many are still open, and asks to go on with
the work. A question with choices from a task is told the same way, beginning `【子任务提问】`. The giver stopped
(`turn` `stopped`) or ended stops its open tasks. A task whose conversation ends by itself fails and is told.
On Windows, if the leader answers before the delivery call returns, its reply is processed after the receipt so the
team can finish or wait for a decision without waiting again for a result it already received.

**When the conversations close** (Windows and Linux). A task's conversation is closed by itself once the task completed and its
result reached the giver (the message above was taken, or `task_status` gave it), while it is idle and its number in its
tool is known. It stays open where the task failed or was stopped on the phone, where its result asks for a decision
(blocked, ends with a question, `TEAM: WAIT`, "需要用户决定…"), where it waits for an answer or approval, where the giver
was stopped before it heard the result, and where the owner wrote into it after it ended. `task_send` goes on with the
same conversation of the tool in a new terminal; one still open is closed first, and the send is refused while it is in
use. A conversation counts as closed only once its program is seen gone: the task's card then has `"closed": true`.
Otherwise closing is tried three times and the card has `close_error` (why it is open), which the lists and the team's
record show; it is removed once the conversation is gone. In a team that is `done` the members' conversations
(`review`, `compare`, a `panel` that agreed) are closed at once and a leader's after 30 minutes idle; a conversation the
owner began, opened again or wrote into stays, and so do all those of a team that is paused, stopped, failed or has open
points. A later word to the team or to one of a leader's tasks opens them again by their numbers. Nothing is closed
because the program began again.

An answer that only says work is still under way ("测试还在跑") is sent back to the same conversation, at most twice, instead
of being told as a result.

What the phone sees:

- The giver's stream carries a `task` event per change: `{"t": "task", "id": "task-<id>", "task_id", "tool", "title",
  "state": "queued" | "running" | "waiting" | "completed" | "failed" | "cancelled", "terminal" (the task's conversation),
  "started", "ended"?, "kind"?, "note"? (why it waits, or who took it over), "after"?, "files"?, "read"?, "turns"? (how often it was given more), "model"?, "effort"?, "default_model"? (Windows, when the tool's own default is used and is known) and "model_note"? (why the default model was not used), "error"?, "worktree"?, "branch"?, "question"? and "choices"? (while waiting),
  "said"? (first line of the result)}`. The same `id` again updates the card in place.
- The task's terminal in the list carries `parent` (the giver's terminal id) and `task` (the 8-hex id); the relay keeps
  both. With `task-links`, terminal and session entries can also carry `child`. Its `task_id` is the 8-hex id or,
  for historical work without a receipt, the worker session id. `state` accepts the event states above plus `history`
  and `interrupted`. Optional fields are `parent_tool` and `parent_session` together (current handover segment),
  `title` (80 characters), `said` (200), `started` and `ended` (Unix milliseconds). The outer tool identifies the worker.
  The relay validates the fields and keeps separate budgets of 200 main and 200 worker records. A worker does not
  consume a project's allowance of 15 saved conversations.
- Lists, tabs and counts include main conversations only. The parent shows running tasks and links directly to a
  pending confirmation. Search includes workers and their parent titles. Unresolved tasks stay under 历史子任务.
  An initially collapsed task card combines events with `【子任务结果】` from the transcript, expands to the result
  and links to the original conversation. A `【子任务提问】` remains folded. Internal messages never supply a title.
- The computer atomically saves up to 2,000 local index entries in `task-links.json`. It recognizes a dispatched
  prompt before listing, then matches the request against unique `delegate_task` calls in the background. It resumes
  from complete lines and preserves corrupt files as `.bad`. Deleting a parent does not delete child transcripts.
  An older computer ignores the file and only reports live parent ids. An older relay can drop `child` and retain
  `kind: "子任务"`, so a new page groups those records without claiming an owner. Old pages may still list workers.
- Windows and Python Linux also correlate a Claude Code `Bash` or `PowerShell` `tool_use` running `codex exec`
  with its matching `tool_result` by call id. A `session id:` line or a JSON `thread.started` event names each
  worker. Its local Codex `session_meta` must identify the same UUID, `source=exec`, `originator=codex_exec`,
  and a start within the invocation interval. A resumed UUID retains its original launch interval.
  If a successful shell result has no UUID, a redirected, quoted prompt can also match by a digest of
  the absolute working directory and first user message. Only literal arguments and simple Bash loop
  substitutions are recognized. The index never opens a redirect target or executes the command.
  Allow up to 10 seconds after the shell result for background startup, capped at 120 seconds from invocation.
  Require one worker and one owner. Ambiguous matches stay unlinked. UUID receipts take precedence over
  inferred matches, and explicit delegation takes priority over both.
  The existing `child` field carries the worker UUID as `task_id`. A live worker can report `running`, a
  `task_complete` or `turn_aborted` event produces `completed` or `interrupted`, and an unconfirmed exit stays
  `history`. This association confers no process control, cancellation or automatic delivery rights.
- Windows also matches a literal quoted `agy --print`, `-p` or `--prompt` invocation in a Claude Code
  shell call or a Codex `exec_command` with its paired successful or background result. It requires an
  explicit working directory or a resolvable literal `cd`, a unique match to the first `USER_EXPLICIT`
  input in the AGY CLI workspace, and the same bounded launch window with second precision. A held
  presence lock indicates a running task. A final `DONE` planner response without tool calls indicates
  completion after exit. Intermediate steps alone do not prove completion. `child.parent_tool` identifies
  the actual caller. An external worker never replaces its parent's session id.
- The `remote_ai` MCP bridge provides `initialize.result.instructions` according to the tools offered to the
  caller. Prefer `delegate_task` for named or automatically assigned work, `files` and `after` for parallel
  and dependent tasks, `task_send` for follow-ups and `ask_ai` for consultation. Only eligible Windows
  project chats are prompted about `start_collaboration`, which requires explicit intent and confirmation.
  Claude Code also receives a startup reminder for deferred tool discovery. Child seats cannot delegate.
  Instructions are advisory. Current seat permissions and roster are enforced at invocation time.
  `working_mode=monitoring` is unchanged on the wire. Clients derive the count and common tool from active children.

Claude permission suggestions are validated by the computer before offering `always`, both for chats
(Windows and Python Linux) and Windows `PermissionRequest` hooks. Only a complete `addRules` / `allow`
suggestion for `localSettings` is accepted; chats also accept `session`. Changes to user/shared settings,
permission modes, directories and replacement rules are not offered. Each suggestion contains 1–4 rules
and its complete scope must fit within 600 characters. For `Bash` and `PowerShell`, a nonempty command
is required: either no `*`, or one trailing ` *` / `:*`. Embedded stars, including quoted file globs
and regex stars, multiple stars and multiline commands cannot be saved from the phone. This deliberately
also excludes some otherwise valid patterns such as `git log * main`. A rejected suggestion leaves
single-use allow and deny available; a forged `always` answer is rejected. If several suggestions arrive,
only the first eligible one is displayed and returned unchanged, never the entire suggestion list.
The program does not rewrite or broaden rejected rules, edit existing permission lists or suppress
Claude's startup warnings. See Claude Code's [permission updates](https://code.claude.com/docs/en/hooks#permission-update-entries)
and [wildcard matching](https://code.claude.com/docs/en/permissions#wildcard-patterns).

The events (`t` names the kind; `at` is the computer's time in milliseconds):

| `t` | Fields | Means |
| --- | --- | --- |
| `state` | `state`: `starting`, `busy`, `confirm`, `idle`, `ended`; `at`, optional `working_mode` | Busy sub-modes include `monitoring` for background tasks and `compacting` for Codex or Windows Claude Code context compaction. A new state without a mode clears the previous mode. |
| `session` | `session` | the conversation's id in its tool, once known |
| `history` | `messages` (as `/api/conversation` gives them: `role` including `switch` with `tool` and label `text`, plus `detail`, `result`), `more` | what was said before, where a saved or handed-over conversation is gone on with; it comes before what follows |
| `item` | `id`, `kind` (`user`, `text`, `thought`, `step`, `note`), `text`, `at`; a `user` item may have `op` and `ops` (merged operation IDs); a `step` has `name`, `detail` (the command, or the file), `state: "run"` | something said or done begins |
| `more` | `id`, `text` | more of a text or thought, as it is written |
| `set` | `id`, `text` | the whole text, once its tool says it; replaces what came in pieces |
| `out` | `id`, `text` | more of what a step prints; at most 60,000 characters a step |
| `done` | `id`, `ok`, optional `result` (its last lines, where nothing was printed as it ran) | a step ended |
| `ask` | `id` (16 hex), `kind` (`tool`, `plan`, `command`, `edit`, `question`), `title`, `text`, `options` (`id`, `label`) | it asks before it goes on; answered by `answer` |
| `answered` | `id`, `decision` (or `gone`: it no longer asks, after a stop or when it ended) | what it asked is settled |
| `turn` | `end` (`done`, `stopped`, `failed`), optional `error`, `at` | a turn ended |
| `note` | `text`, `at` | something said of the conversation (the computer's program was updated, the tool exited) |

A reader that begins later is given what the relay keeps (as for a terminal): an event about an item whose `item`
was before that is shown as a new one. The computer reports a chat in `terminals` with `form: "chat"`, `status`
(`starting`, `busy`, `confirm`, `idle`), `said` (one line of what it said last) and `ask` (what it asks, or ""); the
relay lists its phase from `status`, `said` from the computer and `asks` from `ask`, not from a screen.

## Computer

Android computer management reads `GET /api/terminal` and displays `device.version`, `newer`,
`online`, `enabled` and the `update` capability. An empty `newer` means no advertised update;
it does not prove the current version is the latest. After user confirmation it sends
`POST /api/terminal` with `{"action":"update","id":"<32 hex>"}`. This asks the computer to
check **and install**, not merely check. Retries while queued or after a lost response reuse
the same id. `done` only acknowledges invoking the updater; it is not an installation result.
The management page polls the overview every five seconds while visible, including after
reconnection, and confirms completion only from an online computer reporting a higher version.
After three minutes without confirmation it shows an inconclusive result rather than success.
Leaving the page stops polling; returning resumes the same pending request within this app instance.
Unsupported, disabled, offline and signed-out computers show guidance instead of an active update button.

`fork` requires a session UUID, the `codex-fork` capability, and `takeover=false`. The new terminal starts with
an empty session association; the source remains untouched. The agent only associates a new Codex conversation
when its verified writer belongs to that terminal's process tree, never by picking the first conversation in
the same folder. A locked source cannot be resumed concurrently; choose fork or first release its writer.

On Windows, multiple live Claude Code processes may report the same `sessionId` (for example,
a Positron terminal and a resumed phone terminal). Each process is verified separately. The
external conversation entry prefers a local owner over another remote host, then an active owner
over an idle copy; enumeration order does not determine its origin or status. The desktop activity
list retains that external entry alongside this agent's phone terminal. A phone-only conversation
still appears once. With multiple owners, an idle session-level hook cannot override a verified
busy process; permission requests retain priority. Takeover or process termination is refused
before killing any process when multiple verified owners exist. The wire schema is unchanged.

`POST /api/terminal/agent`, a few times a second while something happens, every 2.5 seconds otherwise, and every
6 seconds while the relay says nobody looks:

```json
{"info": {"instance": "<32 hex, new at each start>", "enabled": true, "tools": ["claude", "shell"], "workspaces": ["demo"],
          "features": ["files", "update", "reach", "marks"], "version": "0.7.0", "newer": "", "shell": "PowerShell", "projects": [...], "candidates": [...]},
 "terminals": [{"id": "...", "state": "running", "status": "idle", "tool": "shell", "dir": "demo", "created": 1700000000000, "title": ""}],
 "output": [{"terminal": "...", "seq": 13, "data": "..."}],
 "acks": [{"id": "<operation id>", "error": ""}],
 "sessions": [...]}
```

→ `{"operations": [{"id", "terminal", "action", ...}], "output_ack": {"<terminal>": 13}, "titles": {"<terminal>": "<name the owner gave>"}, "watching": true}`

The computer keeps each piece of output until `output_ack` covers its `seq`, and reports each finished
operation in `acks` until the relay stops sending it. It checks every operation itself: new tasks and file
operations require a project; control of an already open conversation uses its verified owner and discovered
working directory, including folders outside the project list. A conversation must exist on disk.

`POST /api/terminal/agent/pull` `{"instance": "...", "wait": 12}` is held by the relay until an operation is
waiting and returns it at once, so a key press does not wait for the next report.
→ `{"operations": [...], "watching": true}`

`watching` (optional) says whether a phone, page or console looks at this computer's space: one has a terminal
stream (`/api/terminal/stream`), terminal WebSocket (`/api/terminal/ws`) or RPC WebSocket (`/api/rpc/ws`) open, or
sent a request to `/api/terminal`, `/api/files`, `/api/conversation`, `/api/organize`, `/api/computer`, `/api/work`
or `/api/git` in the last 45 seconds (after a stream closes, too). The computer's own `/api/terminal/agent` and
`/api/terminal/agent/pull` never count. When someone begins to look after nobody did, a held pull is answered at
once with `{"operations": [], "watching": true}`, once for that moment: a pull that began after it waits as before.
The Windows program then reads its conversation lists anew at once. While no relay it reaches says anyone looks,
no terminal of the phone's runs and no outbox message, collaboration task or schedule due within two minutes waits,
it reads the conversation lists of the tools once in five minutes instead of every 18 seconds, looks for the tools
and their quotas once in five minutes instead of every 30 seconds, and reports every 6 seconds; a hook, an operation
or someone looking wakes it at once. A relay that sends no `watching` (an earlier version) counts as looked at, and
a computer that ignores the field works as before.

An answer to `file_list`, `file_read`, `session_read` (the operation behind `/api/conversation`, with `session`,
`tool` and `dir`) or one of the operations of `/api/computer` travels in `acks` as `{"id", "error", "result": {...}}`.
It is handed over once and not kept: when a relay asks for the same operation again (the computer had turned to
another relay with the answer), the Windows program answers with an error, and the viewer asks anew.

### A computer that turns to another relay

The terminals belong to the computer, not to the relay that passed on the request to start them. `terminals` names
every terminal the computer has, and the relay keeps its list in step with it:

- A terminal the relay lists as running under this `instance` and that a report no longer names has ended; it is
  listed as ended. A report without `terminals` says nothing about them.
- A terminal the relay does not know is listed when the report says what it is: `tool`, `dir` and `created`
  (milliseconds since 1970), with `session`, `title` (a name the owner gave it), `cols`, `rows` and `exit_code`
  where they apply. A running one is always taken. An ended one (`state: "closed"`) is taken where it would be
  kept: not beside a terminal of the same conversation, and not when the list is full of newer ones. A computer
  that sends none of these fields is treated as before.
- `output_ack` then names the terminal with the last piece the relay has (`0` for one it just listed). A computer
  that kept the output it had given goes back to the piece after that one and sends it again, marked `"old": true`
  so that it does not count as the program working. When what it kept begins later than that, the first piece is
  marked `"restart": true` and begins with the terminal modes in force: the relay drops the output it kept before,
  and readers get `reset`.
- `titles` are the names given with `rename`; the computer reports them back as `title` to a relay that lists the
  terminal for the first time.

The Windows program does all of this, keeping about 600,000 characters of each running terminal and the last
screens of the twelve terminals that ended last. So the way of connecting can be changed between the local relay
and a relay of one's own while terminals run, and a relay that lost its list is given it again.

A conversation is listed once among the terminals: a running terminal replaces the ended ones that showed the same
conversation (`tool` and `session`), and of several ended ones the last that printed anything is kept.

The Windows program keeps its `instance` across a restart for an update: it notes its open terminals, and after
the restart reports the same instance and the same terminal ids, with output numbered on from where it was.
The relay and the viewer then see the same terminals continue.

## A relay for everyone

Started with `--public` (or `RCLI_PUBLIC=1`), a relay has no password of its own and serves many computers, each in
a space of its own:

| Request | Result |
| --- | --- |
| `GET /api/session` | `{"signed_in": false, "public": true, "key": bool}`; `key` says that a word is needed to have a space made. Nothing else about the relay is told outside a space, not its version either |
| `POST /api/space` `{"key": "..."}` | `{"space": "/c/<20 hex digits>", "password": "..."}`. The password is told once; the relay keeps its SHA-256. 403 without the right word (`RCLI_JOIN_KEY`), 429 after six spaces in a day from one address, 503 when the relay has as many as it allows |

Everything in this document then holds under the space's address: `https://relay/c/<id>/api/login`,
`https://relay/c/<id>/api/terminal`, the pages at `https://relay/c/<id>/`. That address is what the computer's
program uses as its relay and what the code for the phone carries. The sign-in cookie is set for the space's path,
so a phone can know several computers at one relay. The pages ask for `api/...` relative to where they are, which is
why they work at the top of a relay and in a space alike.

A space has its own sign-ins, tickets, terminals and operations; a token of one is not valid in another, and the
relay offers no list of spaces. A space whose files were not written for 30 days (nobody signed in, no terminal
changed) is removed. Outside the spaces such a relay answers only the two requests above.

The Windows program learns of relays for everyone from a published list, `public-relays.json` at the top of the
repository (`{"relays": [{"name", "url", "key"}]}`), read at start and every six hours; `REMOTECLI_RELAYS` names
another list. An entry may carry `hidden` in place of `url` and `key`: the JSON `{"url", "key"}`, each byte combined
(exclusive or) with the SHA-256 of the text `remote-cli public relays`, repeated, and written as base64 for URLs
without padding. It keeps an address out of plain sight in a public file and is no encryption; `tools/relay_list.py`
writes and reads it. It asks for a space once and keeps what it was given; when the relay no longer has the space, it asks
again.

## Desktop application adapter (Windows)

An agent advertises `<tool>-desktop-open` for each tool whose desktop application it can open a project in:

- `codex-desktop-open` when it finds the current user's installed `OpenAI.Codex` Windows x64 package
  (26.1007.2314.0 or later) and its desktop executable;
- `claude-desktop-open` when it finds the installed `Claude` Windows x64 package (2.31226.1.0 or later), the
  package declares the `claude:` scheme as its own, and its owner has not given that scheme to another program.

The Windows agent discovers these two link handlers at startup. It also advertises
`agy-desktop-open` when the local Antigravity Desktop service answers its discovery probe.
`agy-desktop-control` identifies support for controlling a listed desktop conversation.
It does not depend on a CLI installation. Linux and older agents do not advertise it. The relay passes
on the names it knows (`DESKTOP_TOOLS`) and refuses `app_open` for a tool the computer did not name.

Use the existing authenticated `POST /api/terminal` operation queue:

```json
{"id":"0123456789abcdef0123456789abcdef","action":"app_open","tool":"codex","dir":"demo","draft":"Optional unsent text"}
```

Only these fields are allowed. `dir` is an existing Remote AI project name, not a caller-provided path.
Both relay and computer validate it; the computer resolves its allowed absolute directory and verifies
that it still exists. `draft` defaults to empty, accepts line breaks and tabs and is limited to 1000
UTF-16 code units for Codex and Claude, or 8000 for Antigravity. Remote control must be enabled. No terminal is created (`terminal` is empty).

The queued operation eventually returns `state: "done"` with a `result`:

```json
{"status":"handed_off","tool":"codex","sent":false,"message":"已交给 Codex 桌面应用。请在电脑上确认项目和草稿，内容尚未发送。"}
```

`handed_off` means the desktop executable accepted the launch request, not that the application
confirmed a project/thread was created. It may change the visible page/focus. The text is only prefilled;
the user sends it on the computer. There is no returned conversation ID or automatic inference.
`status: "unknown", sent: false` means an earlier attempt may have reached the app and is not replayed.
An error or timeout must not be displayed as successful creation or proof that nothing happened.

The draft is sent on the computer, and only then is there a conversation. The computer tells the phone which
one it is: a live conversation carries `opened`, the `id` of the `app_open` operation it came of, where it is
the first that began in that folder, in that application, after the application was opened for it (looked
for during 30 minutes; kept in memory only). The page that handed the draft over offers to enter it.

Codex and Claude are opened by a link of their own scheme
(`LinkedDesktopApp` in `DesktopAdapters.cs`; one class per application says where it is installed, what its
link is and how the link is given). Claude's is `claude://code/new?folder=...&q=...`: a new conversation of
Claude Code in that folder with the draft standing in its box, the link the app's own `ccd <folder>` command
builds (inspected in Claude Windows 2.31226.1.0). It is handed to Windows, which gives it to the application
that registered the scheme. The application refuses a folder on a network path, so the adapter does before
anything is reserved.

Codex's adapter invokes the installed desktop executable with a single quoted, percent-encoded
`codex://threads/new?path=...&prompt=...` argument. This route and its project-selection/creation behavior
were inspected in Codex Windows 26.1007.2314.0 (`bootstrap` and `main` packaged modules). This is a desktop
entry point, not an app-server API. The app handles its existing-instance dispatch. The adapter never
starts a separate app-server, edits the app database, removes locks or sends keyboard input.
Future desktop versions may change this entry point; launch success alone is deliberately not a native
UI completion check. This entry does not provide list/rename projects or close. Existing-conversation control
uses the separate capability below. A conversation already open and verified by the computer can be read, sent to
and stopped even when its folder is not in the phone's project list. Projects still control file browsing, new tasks
and project management. The computer uses the folder found during its scan; a path from the phone never grants
access to another folder.

Repeat the identical payload and `id` to query; using the same ID with different parameters is rejected.
The relay retains answers in its existing 10-minute operation cache. The computer reserves each operation
on disk before dispatch, then atomically replaces the reservation with its receipt. After a crash or lost
response it returns the receipt or `unknown` without dispatching again, including across relay restarts.
Records live in the computer data directory at `desktop-operations/<id>.json` and contain only a request
fingerprint and outcome, not the path or draft. They are retained with the computer's data; deleting them
removes replay protection for those IDs. A corrupt record fails closed. The phone disables duplicate clicks
and queries the same operation after a network failure; leaving the form does not cancel dispatch.

Checks: `tests/desktop_adapter_check.py` (isolated adapter/journal and real agent dispatch, both links),
`relay/test_relay.py` (capability per tool, validation, replay and timeout), `tests/desktop_ui_check.py` and
`tests/ways_ui_check.py` (real embedded page and relay, simulated app receipts). The tests do not create real
desktop conversations.

## The ways into a conversation, and stopping one

A conversation that a program on the computer has open is reached by the best way that is there, each tool by
what is its own:

| way | name | what it does | where |
| --- | --- | --- | --- |
| the application's own channel | `codex-desktop` | `say` by direct input or desktop queue and wake, `stop` only with a named turn on the direct channel | Codex's Windows desktop app, a supported version, a verified open conversation |
| the tool's hooks | `hook` | `answer` to a request for permission; `say` left for a conversation at work, handed over when it stops; `stop` before its next step | Claude Code and Codex in any program, for the hooks they run |
| the tool's own way to a conversation that sits idle | `wake` | `say`: the conversation is woken where it is | Claude Code by its messages between conversations (the desktop app's conversations too), Codex CLI by `codex queue` |
| closing its program | `process` | `end` | where the computer knows for certain which program has it (`can_takeover`) |

One place on the computer decides this (`Ways.cs`), for the list the phone is shown and for carrying out what
it asks, the same for every tool. For each thing the best way that is there is used, and the next where it is
not: Codex's desktop app takes a message through its channel while it is ready and while it works (it goes
into the turn that runs), but not while it waits for an answer to a question of its own; what is said then is
left for the conversation through its hooks, as for any other conversation at work. A live conversation is
listed with

```json
"ways": {"say": "hook", "stop": "codex-desktop", "answer": "", "end": ""},
"why": {"end": "这段对话由电脑上的应用管理，请在那里关闭它"}
```

`ways` names the way of each thing, `""` where there is none; `why` gives, for what cannot be done now, the
computer's words for the person (for `say` and `end` always, for `stop` while it works, for `answer` while it
asks). `reach`, `transport`, `turn` and `wake` say the same for a page or relay that knows one way for a
conversation only: `transport` is `codex-desktop` where the application's channel is there, else `hook` where
the hooks stop it. A relay passes `ways` on only for what it lets through in `reach`; one of an earlier
version passes neither on, and the page then takes the one way `transport` names.

The phone names the way it was told of (`transport` with `say` and `stop` for the application's channel, with
`stop` for the hooks); which way is used is decided on the computer as things stand then. Every `say` is
answered in one shape, whatever carried it: `{"status": "accepted", "sent": true, "now": <bool>, "way": ...}`,
`now` false when it was left for the conversation to take after what it is doing.

A request submitted with `transport: "codex-desktop"` retains its durable operation identity even if
its first dispatch selects a hook because the conversation became busy. Receipt lookup and payload
fingerprint checks precede route selection; retries never enqueue again or become a new native turn.
The accepted hook receipt confirms admission to the computer's outbox (see "Messages that wait"), which is
kept on disk: the message is handed over after an agent restart too, and the same `id` is answered by how
it stands.

The embedded reader stores native send recovery records in session storage, scoped by relay path,
computer instance, tool and session. Reopening after a reload restores records less than 24 hours old;
an interrupted in-flight request becomes unknown and is queried with `receipt: true`, never replayed
automatically. This does not preserve unsent drafts, hook/wake requests or guarantee recovery after
the tab or Android WebView is recreated.

What has no way: the answer of Codex's command line cannot be stopped from outside. Codex 0.162.1 refuses a
hook before a step that answers `continue: false` ("unsupported"), and the conversation of its window is not
one of its shared background service's, so no other client of that service can interrupt its turn. It is
ended (`end`), or taken into a terminal of the phone's.

`stop` with `transport: "hook"` names no turn: Claude Code runs a hook before each step it takes (`PreToolUse`),
and the computer answers the next one with `continue: false`. The turn ends there; the conversation and its
program stay. The answer to the request is `{"status": "asked", "transport": "hook"}` at once. A conversation
offers it (`stop` in `reach`) only while it is at work and has been heard before a step, which one opened
before that hook was in its settings is not.

The step need not run out first. Where it runs a command in a shell (Claude Code's `Bash` or `PowerShell`
tool, not one sent off with `run_in_background`), the computer ends that command as Esc would at the
keyboard: the shells that the conversation's own process started since the step began, with what runs below
them (`Running.cs`; the process is the one Claude Code notes for the session). Claude Code notes the step as
failed and comes to its next one, where it is stopped: 4.9 s from the request with a 90 s command running, on
Claude Code 2.1.283. What Claude Code started before the step, and what is no shell, is left alone. While it
only writes text there is no step and no hook: it stops when it next takes one, or not before its turn is over.

### Messages that wait

What the phone says to a conversation that cannot take it at once is kept by the computer, one item for each
message under the `id` of the request that carried it (`Outbox.cs`): in a file of its own, the words
encrypted for the Windows account and dropped as soon as the item is settled. A computer that keeps them
advertises `outbox`. Every `say` answers with `state` and `message` (the item's number) beside `status`,
`sent`, `now` and `way`; a `say` repeated under the same `id` is answered by how the item stands and sends
nothing again, also after the computer's program started anew. A number used for other words is refused.

| `state` | meaning |
| --- | --- |
| `queued` | it waits: the tool's hooks hand it over when they next run, or the conversation is woken for it |
| `paused` | stopped, failed, or interrupted delivery: it waits for its owner to review |
| `sending` | reserved by a courier; hooks cannot take it, and withdrawal waits until delivery finishes |
| `handed` | the tool has it |
| `withdrawn` | its owner took it back |

A conversation is listed with `queued`: the items that wait or are held, in the order they were said,
`[{"id", "text" (200 characters at most), "state", "at"}]`. `POST /api/conversation` with
`"action": "withdraw", "message": <id>` takes one back while it is `queued` or `paused` (answer
`{"state": "withdrawn", "message": <id>}`; refused once it was handed over). `"action": "release"` lets
what is `paused` wait again; the computer hands it over by the way that is there then (it wakes an idle
conversation for it), and answers `{"released": <count>, "way": ...}`. The computer is asked with
`session_withdraw` and `session_release`.

Where they are handed over: at the conversation's stop, joined in order, as before. Claude Code (2.1.283 or
later) is given them earlier, before its next step, as added context of its `PreToolUse` hook, so that what
is said while it works need not wait until its turn is over. Any stop (`hook` or `codex-desktop`) turns
what is `queued` for that conversation into `paused`. What still waits for an idle conversation when the
computer's program starts again is handed over by it once it has looked at the conversations (one try for
each item; after that it stays listed for its owner).

Claude courier delivery is acknowledged only by a successful `SendMessage` tool result matching its call ID. A failed delivery is never marked `handed`; an interrupted `sending` item is restored as `paused` on restart, without automatic resend. Hook wait timeouts leave the message queued until the courier reserves it.

Claude `StopFailure` ends busy/permission state, reports the API error in `last`, and pauses queued messages. It does not signal successful completion to collaboration workflows. A new user prompt clears the error. Stop attachments accept both string and array content and identify the event by `hookEvent` or `hookName`, including `Stop:*`.

Background completion reminders use an explicit completion token from a Claude stop or Codex `task_complete` record. Idle time, transcript file changes, intermediate assistant text, and a transient read result never create a completion notification. A candidate completion must remain stable across the watcher confirmation interval; if a new turn starts, it is discarded.

## Codex desktop conversation control (Windows)

`codex-desktop-control` identifies the Windows agent's native-control protocol support. The direct channel advertises
`transport: "codex-desktop"` after a fresh owner discovery and snapshot from the supported application,
with its working directory matching the folder discovered by the computer (whether or not it is a Remote AI
project). `reach` contains `say` while ready and while it
works (both by the channel: `thread-follower-start-turn` to one that is ready; to one at work the
application's own message for a turn in progress, `thread-follower-steer-turn` version 1, with the words and
the message as its box would restore it, `{"text", "context": {"workspaceRoots", "commentAttachments",
"collaborationMode"}}`; its answer names the running turn), and `stop` when one active turn is identified. While the
conversation shows a request of its own (`requests` in its state, or flags on its runtime status) the channel
takes no message, and `say` goes by the hooks where they tell of it (`ways.say: "hook"`). `turn` names that execution. Cached capabilities expire after 15 seconds;
each direct mutation opens a fresh connection and checks ownership and the discovered working folder again.
When the channel is unavailable, a hook that can take a message has priority over desktop queue delivery.
No failed dispatch is replayed on a second channel.

The embedded reader sends `POST /api/conversation`:

```json
{"id":"0123456789abcdef0123456789abcdef","session":"11111111-2222-3333-4444-555555555555","action":"say","text":"下一句","transport":"codex-desktop"}
```

For `action: "stop"`, replace `text` with `turn` from the latest session report. The relay forwards
`session_say` / `session_stop` with the tool and project from its saved session, never a caller-supplied
filesystem path. Stop interrupts that turn, not the application process. Desktop goal tasks are excluded
from stop because this interface's expected-turn variant does not pause the goal. Hooks that already
provide a permission request continue to use `session_answer`; native approvals are not implemented.

### Windows desktop conversation discovery and control

Windows Codex `26.1117.4957.0` and `26.1218.5643.0` did not expose the legacy `codex-ipc` pipe.
Starting with package `26.1218.5643.0`, a live desktop session can additionally advertise
`ways.say` and `transport` as `codex-desktop` for queue delivery. This alone grants no stop or
approval capability. The agent checks that the single writer belongs to the registered desktop
package, rechecks it at dispatch, and validates the working directory and remote permission.
It runs that package's `resources\codex.exe queue --thread <uuid> --message <text>` without `--resume`.
Only a queue receipt naming the same thread and a message UUID triggers `codex://threads/wake/<uuid>`
via the package's `ChatGPT.exe`. Only the thread ID appears in the link. The desktop app reads its
queue and resumes the thread. No second writer is started. The durable `accepted` receipt with
`now: false` confirms queue acceptance and a wake request, not a new turn or a model response.
An ambiguous dispatch stays `unknown`. Opening the composer remains a separate capability.

Claude Code can publish a live owner record before writing its first transcript. The Windows
agent uses `ClaudeSessions.LiveSessions` for both registered projects and eligible external
folders. It uses the owner record's `name` when the transcript has no title, then falls back
to the session start time. Reading a verified live conversation with no transcript returns
`messages: []`, `more: false` and `stamp: "0.0"` until the transcript appears.

Windows treats Claude Code `kind: "bg"` sessions as native hook clients, including when
`CLAUDE_JOB_DIR` is set. A wake request leaves the text in the outbox for `Stop` or
`PreToolUse`. SDK chats receive input on stdin and do not consume the CLI queue. Multiple
live owners disable external controls for that session. While a message is `queued` or
`sending`, the agent rejects ending or taking over the session. For a managed worker,
the session record's `jobId` must match the supervisor's live `daemon/roster.json` entry
for the same session. The agent uses `claude stop <jobId>` and verifies release before
resuming. A supervisor with a live PTY still owns the session between worker processes.

For Antigravity Desktop, the Windows adapter discovers a local Hub from
`~/.gemini/antigravity/daemon/hub_*.json`. The record names `pid`, `httpPort`, `httpsPort`,
`lsVersion` and `csrfToken`. The adapter checks the recorded language-server process and probes the
loopback ConnectRPC service with `GetStatus`. Loopback requests carry the Hub's CSRF credential.
The phone and relay receive neither the credential nor the Hub registry record.
An authenticated phone receives conversation capabilities and operation results.

| Phone operation | Desktop service operation and result |
| --- | --- |
| `app_open`, `tool: "agy"` | `StartCascade` in the registered workspace. A nonblank draft also calls `SendUserCascadeMessage`. A successful receipt carries `status: "created"`, `session`, and `sent`. |
| List and `read` | `GetAllCascadeTrajectories`, `GetCascadeTrajectory` and `GetCascadeTrajectorySteps` supply summaries, state and messages. The response includes `stamp` and the current `ask`, including on an unchanged read. An offline desktop transcript can supply history. CLI records take precedence for duplicate IDs. |
| `say` | `SendUserCascadeMessage` targets the listed conversation, carries the operation ID as `clientMessageId`, and attaches `cascadeConfig.plannerConfig.requestedModel` (inheriting the conversation's existing `planModel`/`requestedModel` or falling back to `GetCascadeModelConfigData`). Live Antigravity Desktop conversations remain controllable even when their recorded external workspace folder is empty or no longer exists on disk. |
| `stop` | `CancelCascadeInvocation` targets the busy conversation. The application stays open. |
| `answer` | `HandleCascadeUserInteraction` targets the pending interaction. The agent checks the question and offered option again before dispatch. |

`/api/conversation` uses `transport: "agy-desktop"` for these desktop writes. Omitting it
uses the desktop route when the session advertises that transport. `ask` contains `id`,
`kind`, `text` and `options`. A choice question takes one displayed option per answer,
for example `{"action":"answer","ask":"aabbccdd","allow":true,"choice":"choice:1"}` plus
the operation and session IDs. Indices start at zero. `allow: false` declines or cancels.
Permission scope `always` requires that the current question offers it. A client querying
an uncertain write repeats the original ID and arguments with `receipt: true`. The agent
returns the saved result, or `unknown` if missing, without dispatching another operation.

### Remote approval scope (1.6.3)

Hook based approval requests include a stable `ask.id` and an optional `ask.options` list. The list contains `once`
(`允许一次`) and, for Claude Code only when the tool supplies a valid `permission_suggestions` entry, `always`
(`始终允许此规则`). A client sends `scope` with `action: "answer"`; omitting it means `once`. `always` is rejected
unless that request actually supplied a persistable suggestion, and it is never offered for Codex hooks. The first
answer wins; an answer for an old request is rejected after the desktop or another phone has resolved it. Claude's
`PostToolUse` and `PostToolUseFailure` hooks also clear a request resolved in the desktop application.

Only `addRules` / `allow` suggestions destined for `localSettings` are offered as persistent choices; the full rule
is shown before submission. Other persistence modes remain in the original tool. Terminal cards open the original
terminal for scope selection instead of sending an unguarded Enter key to whatever choice happens to be selected.
Codex desktop probes retire a released hook request when the application becomes idle, or transitions from its
observed question to accepting input. An active held hook is never retired by a native snapshot.

Android reminders use an opt-in `remoteMessaging` foreground service with a persistent low-priority connection
notification and serialized overview checks about ten seconds apart. Task alerts use the separate `tasks` channel.
The service keeps a baseline while the Activity is visible, suppresses task popups there, and preserves request
identities across service recreation. New questions are reported on the first background check; resolved question
notifications are cancelled. Tapping a task notification routes only to a computer already in the saved list.
Notification, battery optimization and data-saver settings are exposed in the App; there is no exact-alarm permission.
Android may still defer execution or networking during deep sleep or after a force stop.

Responses are `status: "accepted", sent: true, turn: ...` for an acknowledged native start and
`status: "confirmed", turn: ...` for an acknowledged interrupt. These are execution receipts, not completed
AI answers. A native error, malformed reply, timeout or disconnect after possible dispatch yields
`status: "unknown", sent: null`. Unknown means the action may have occurred.

The computer journals a fingerprint of action/tool/session/project/text/expected turn before dispatch.
An identical ID returns its persisted outcome across restarts; changed content is rejected. The phone's
retry uses the same payload and ID plus `receipt: true`. This is strictly a query: a missing receipt never
executes an operation, even if the relay lost the original request. Queries may run while the conversation
is busy or its native connection is unavailable. The computer still requires remote control and a verified live
conversation. Project membership is required for file operations and new tasks, but not for an already open
conversation. Native pending operations are kept in the current tab's session storage for up to one day,
including their payload for receipt queries after a reload; closing the tab or recreating the App page can
discard them. The computer's native journal contains fingerprints and results, not prompts. Hook-queued
messages are persisted separately on the computer until handed over, withdrawn or released after a stop.

Implementation: `CodexDesktopControl.cs` uses the installed package's `codex-ipc` named pipe, verifies the
server process and package path, and exchanges length-prefixed UTF-8 JSON (4-byte little-endian size,
16 MiB maximum). This channel was inspected on **26.1007.2314.0** and requires a compatible handshake. This private
desktop protocol is distinct from app-server JSON-RPC and is not a public compatibility guarantee.
Handshake and `thread-owner-discovery` version 1 identify the owner. Snapshot broadcasts are version 11;
start uses `thread-follower-start-turn` version 2 with inherited thread settings, and interrupt uses
version 4 with `expectedTurnId`. No app database, writer lock, hidden security setting or keyboard input
is modified. The adapter does not expose the snapshot's settings or full history to the relay.

Claude Windows 2.31226.1.0 contains internal session-management tools, but this adapter has no supported
external transport for them: Claude Code's conversations, its desktop app's too, are told through its hooks
and its own messages between conversations (see "The ways into a conversation"), not through a channel of
the application. Neither app has a confirmed create-and-send or close-conversation adapter here.

Validation: `tests/desktop_adapter_check.py` covers framed native transport, ownership/version checks,
permission revocation, exact-turn stop, unknown outcomes and restart replay. `relay/test_relay.py` covers
capabilities and receipt-only routing. `tests/desktop_ui_check.py` uses the real embedded page and relay
with simulated app receipts, including busy drafts, lost-response queries and stop without leaving the
reader. Those fixture checks do not substitute for real desktop send/interrupt acceptance.

## Storage

The relay keeps `terminals.json` (the list of terminals), `terminals-output/<terminal>.jsonl` (the recent output of
each, one piece per line, up to about 2,000,000 characters for a running terminal; new pieces are added to the
file rather than the file written again), `sessions.json` (hashes of sign-in tokens) and, when it made the password itself,
`password.txt`, all in its data folder with owner-only permissions where the system supports them. It writes
no terminal input or output to any log. A relay for everyone keeps the same files once per space, in
`spaces/<id>/`, with `space.json` (the hash of the space's password and when it was made) instead of a password.

## ask_ai — a conversation consults another AI here (agent 0.7.1 on Linux)

A conversation the agent runs in the chat mode is offered a local MCP server named `remote_ai` with `ask_ai` (`tool`, `question`, and an optional `fresh` that starts a new context instead of continuing the seat's cached peer chat). It asks another AI tool of this machine, in the same project folder, for a read-only opinion: the agent opens a peer conversation of that tool in read-only mode, with no MCP server of its own (a consultation never recurses) and its permission asks answered on the spot — reads and searches allowed, everything else denied. The answer is the peer's turn text; a follow-up question continues the same peer context, and every peer chat and temporary config file is disposed when the caller ends.

An answer that takes longer than one call waits (240 seconds) is fetched with `ask_result` (`ask_id`, `offset`, `stop`), as described for Windows above; the peer is not interrupted. The Linux bridge does not forward the cancelling of a single call; stopping the caller's turn or closing it ends its open questions.

The tool is handed a config file that launches this same agent as `agent.py --mcp <socket> <token>` — a stdio MCP bridge that forwards `initialize`, `tools/list` and `tools/call` to the agent's Unix-domain socket (one length-prefixed frame per call, the same framing the Windows named pipe uses). The socket's file name is derived from the data folder's path, and the socket is owner-only. The tool list the caller sees names the machine's other chat-capable tools with the same quota hints the leader prompts use.

## 额度用尽后的转交

带 `limit-handover` 能力的电脑端在单聊额度用尽时上报终端字段 `limit`。协作成员、子任务和短时限流 `rate_limit` 不进入这个流程。未声明能力时沿用原界面。

- `tool` 为原工具，`run` 标识这次暂停，`state` 取 `paused`、`waiting`、`switching` 或 `failed`。`resets` 为 Unix 秒，0 表示未知。`suggest` 和 `remaining` 是推荐工具与剩余百分比。`target` 和 `error` 用于显示转交目标及失败原因。`auto` 表示自动转交设置。检查点和交接内容只保留在电脑端。
- `action=limit` 携带 `id`、`terminal`、`run` 和 `choice`。`switch` 需提供 `tool`，可选 `model` 和 `effort`，不能提高权限。`wait` 要求已知重置时间。`cancel` 取消已安排的继续。电脑端拒绝过期的 `run`。
- `waiting` 保留预约时的重置时间。会话握手中、目录正在转交或对话尚未空闲时，电脑端稍后再试。超过重置时间 24 小时、会话已更换、工具停用或缺失、对话加入协作时，电脑端取消预约并以 `failed` 和 `error` 说明原因。用户发言或关闭对话会清除预约。发送前先记录本次续发，重启后不重复发送。预约和续发失败时 `target` 为空。
- 带 `limit` 的单终端查询和事件流同时返回 `device.tool_policy`，策略变化时即使没有新消息也更新。客户端仅推荐当前允许自动使用的工具，电脑离线时禁用额度操作。
- `switching` 期间，`action=stop` 携带 `terminal`、`id` 和当前 `run` 可取消本次转交，`close` 同时关闭原对话。接手后保留终端编号，电脑端用 `limit_from` 标记来源，更新工具和会话。若首个事件是审批请求，客户端仍用 `answer` 回答。
- `settings_read`、设备上报和 `settings_change` 使用布尔字段 `limit_auto`。Windows 未保存过设置时默认开启，已有的关闭设置保持不变。用户可在设置中关闭，取消自动预约，手动预约仍有效。
- 开启后优先转交给策略为 `auto`、已就绪且主额度已知有余量的工具。每轮最多自动转交一次。没有备选且知道重置时间时进入 `waiting`，到点在原会话续发一次。两者都没有时保持 `paused`。用户停止会取消预约，待确认或提问期间不会自动转交。续发结果未知时保留失败提示，不自动重放。
- 转交沿用原终端和 `thread_id`，`chain` 列出接手顺序，`superseded` 标明已被接替的旧会话。列表只计当前会话，打开对话可沿原交接记录查看此前的消息。

## Usage limits as the tools tell them (agent 0.7.1 on Linux)

The Linux agent reads the same three quota sources the Windows program does, and keeps what each said in `quotas/<tool>.json` (0600) in its data folder; a report carries `quotas` in its info, projected by the relay to per-tool windows (`name`, `used` 0..100, `resets`, and a `group` label for Antigravity CLI's secondary pools; a window whose time is over is left out). Only the share used and when it starts anew leave the machine, never anything of the account.

- Claude Code: a `rate_limit_event` in the structured chat's stream-json (`rate_limit_info.unifiedWindows`, each with `utilization` 0..1 and `resetsAt`); heard by every conversation run in the chat mode. On exhaustion the agent requests a fresh `/usage` reading unless one is already in flight.
- Codex: `account/rateLimits/read` of its app-server, polled every ten minutes and refreshed immediately on quota exhaustion, and the `account/rateLimits/updated` push; `primary` and `secondary` are named by their window length (`five_hour`, `seven_day`, or `<minutes>m`).
- Antigravity CLI: `agy -p /usage --output-format json`, asked at most once in ten minutes where the CLI is installed; the primary Gemini/Neon pool's windows are named `five_hour`/`seven_day`, and every other model pool keeps a short group label so the phone folds them behind a toggle.

The descriptions of the task tools carry these numbers, an AI whose windows are exhausted is not picked for work, and a failure that looks like a quota or rate-limit error fails over by the same patterns as on Windows. Missing usage is unknown. Automatic handover requires a known positive balance.

## Teams on the Linux agent (agent 0.7.1)

The Linux agent carries the same collaboration ways as the Windows program (agent-windows/Teams.cs): a team is `review` (one member writes, another reviews read-only), `lead` (a leader gives work out with the task tools and hears each result as it comes; the leader is Claude Code or Codex, the tools offered them here, while a member may be any of the tools below), or `compare` (candidates each work in their own Git worktree and the owner merges one). It reports `teams` and `teams-v2` in its features, plus one `<tool>-team` feature per tool that can be a member, so the phone offers exactly those tools in the picker. The operations are the same eight (`work_teams`, `work_team_start/stop/resume/remove`, and under `teams-v2` `work_team_say/pick/swap`); state is kept in `teams.json` (0600) in the data folder.

Two things differ from the Windows program, and both are about how a member's turn is known to have ended:

- A member whose tool runs in the structured chat mode (Claude Code, Codex) reports the end of its turn itself, with the turn's whole text, the way the Windows program's chats do.
- Any other member runs in a plain terminal. Its turn is over when its conversation record has gone quiet after growing — quiet for the same span a chain waits (`CHAIN_QUIET`, 45 seconds) — and what it said is the last answer in that record. A member of a `lead` task is such a conversation or terminal begun by `delegate_task` (`agent-linux/delegations.py`).

Work online is allowed and checked as on Windows (`team.live`, `live_check`, above). A team here has one project, and the grant holds there alone.

Members are conversations the agent begins in an allowed folder, shown on the phone like any other. `compare` needs Git worktrees and is refused where they cannot be made.

## App-wide navigation and optional Windows tools

Android opens its aggregate lists even with one saved computer: four tabs over every computer (`tasks`, `projects`, `together`, `me`), the same four a computer's page draws at its foot. Its native `AppPages` reads `stats`, `teams`, `robots`, `chains` and `schedules` from each computer’s existing `/api/work`, with that computer’s cookie only. Failures remain local to each computer; partial totals state their coverage and sum per-computer active time. Collaboration remains scoped to one computer. No new relay operation is introduced.

Between a computer's page and the app that shows it (`window.RemoteCliNative`):

- `appTabs()` returns the tabs the app has lists for, by the page's names and separated by commas (`tasks,projects,together,me`). A press on one of those tabs in the page calls `appPage(<name>)` instead of changing the page: the app shows its own list of that name. An app without `appTabs` has lists for `together` and `me` only (1.6.1); a page in a browser has no app and keeps all four tabs to itself.
- `computer()` returns the name the phone gave this computer; the page says it in the line under its heading.
- `home()` returns to the list the app was left at. A page that the app opened for one thing calls it when that thing is left without going on to a terminal: `?new=1` (the sheet of a new conversation), `?take=<conversation>` (one conversation's window). A terminal started from there is opened with `&from=bench` and leads back the same way.
- `forgetCurrent()` confirms and removes the currently opened computer from the phone's saved list without requiring the computer to be online or asking for its password (offered directly on the login screen when a saved computer's session has expired or is no longer used).
- `copy(text)` puts text on the phone's clipboard and returns whether it did (a promise of it on iOS). It is refused without a recent touch in the app (Android: 8 seconds) and above 300,000 characters. The page asks for it through `window.RemoteCopy(text)` (`web/ui/copy.js`), which falls back on `navigator.clipboard`, and then on a selection copied by the document, as plain-http pages have no `navigator.clipboard`. Nothing reads the clipboard for a page.
- `pref(name)` / `setPref(name, value)` keep what is the same for every computer: the look, and `newkind` (`app` or `term`), the kind of conversation the owner begins.
- The app opens a computer's page by links: `?tab=<name>` (that computer's part of a tab), `?project=<name>`, and `?tab=together&do=team|handoff|many|chain|schedule|robot`, which opens that sheet of 协作 at once (`?tab=together&newchain=1` is the same as `do=chain`, from the app of 1.6.1).

Windows offers optional Claude Code and Codex CLI installation on first visible startup, and from settings. Only locally accepted, selected tools are installed. It downloads the official Windows PowerShell installers from `https://claude.ai/install.ps1` and `https://chatgpt.com/codex/install.ps1` (redirecting to `downloads.claude.ai` and `releases.openai.com`, respectively), then executes a saved script without elevation. There is no remote install API. Installed tools are detected again; native executables must pass `--version`. Logs are in the computer data folder’s `tool-install` directory. Official instructions: <https://code.claude.com/docs/en/setup> and <https://learn.chatgpt.com/docs/codex/cli>.

## Incremental Overview Sync, Git Review and Session Worktrees

### Overview `rev` long-poll cursor

- `GET /api/terminal` includes a monotonically increasing integer `rev` in every full overview snapshot.
- Viewers may pass `?rev=<n>&wait=<seconds>` (`wait` clamped to `0..25`). When the relay's current state revision still equals `<n>`, the request is held until a device, terminal or session change increments `rev` or `wait` expires.
- On timeout with no state change, the relay returns `{"unchanged": true, "rev": <n>, "online": <bool>}` instead of re-serializing the full overview payload.

### First-class Session Worktrees

- Agents advertising `worktree` in `device.features` accept optional `worktree` (`true`, a worktree id, or a branch name), `branch`, and `base_branch` fields on `POST /api/terminal` with `action: "start"`.
- The computer creates or reuses a dedicated Git worktree for that session (isolated from the main working tree) and reports `worktree` and `branch` on the terminal metadata in overview snapshots.
- Windows worktree removal (`SafeRemoveWorktree`) unlinks NTFS directory junctions and reparse points before recursive cleanup so shared junction targets (e.g. `node_modules`) are never traversed or deleted.

### Git Review & Checkpoint API (`/api/git`)

Authenticated endpoint `POST /api/git` (requires agent feature `git`) dispatches one-shot held operations (up to 25 seconds) with a caller-generated `id` (`16..32` hex characters), project `dir`, and optional `worktree` id:

| `action` | Request fields | Response |
| --- | --- | --- |
| `git_status` | `dir`, optional `worktree` | Lightweight file list without diff bodies: `is_repo`, `branch`, `ahead`, `behind`, `staged`, `unstaged`, `untracked`, `files` (`[{path, status, staged, additions, deletions, binary}]`), `total_additions`, `total_deletions`, `worktrees` |
| `git_file_diff` | `dir`, `path`, optional `worktree`, `staged`, `context` (`0..20`) | On-demand unified diff bounded to 256 KiB (`patch`, `truncated`, `binary`, `untracked`) |
| `git_commit` | `dir`, `message`, optional `worktree`, `all`, `files` | Stages requested files (or all) and commits via `git commit -F -` with retry backoff on `.git/index.lock`; returns `commit`, `summary` |
| `git_push` | `dir`, optional `worktree`, `remote`, `branch` | Pushes current or named branch; returns `output` |
| `git_worktree_list` | `dir` | Active worktrees for the repository (`[{id, path, branch, head, main}]`) |
| `git_worktree_apply` | `dir`, `worktree`, optional `squash` | Merges the session worktree branch into the main repository worktree |
| `git_worktree_remove` | `dir`, `worktree`, optional `force` | Safely removes the session worktree and its branch |
| `git_checkpoint` | `dir`, optional `worktree`, `label` | Captures the current working tree into a hidden Git ref `refs/remote-ai/checkpoints/<id>` via a scratch `GIT_INDEX_FILE` without modifying the real Git index or stash |
| `git_branches` | `dir`, optional `worktree` | Lists local Git branches sorted by committer date (`current`, `branches: [{name, head, updated, subject, current}]`) |
| `git_checkout` | `dir`, `branch`, optional `create`, `worktree` | Switches to an existing branch or creates a new branch (`create: true`) |
| `git_checkpoints_list` | `dir`, optional `worktree` | Lists saved hidden-ref checkpoints (`checkpoints: [{ref, commit, at, label}]`) |
| `git_checkpoint_restore` | `dir`, `ref`, optional `worktree` | Restores working tree files from a saved `refs/remote-ai/checkpoints/*` ref |
| `project_scripts` | `dir`, optional `worktree` | Read-only discovery of runnable scripts from `package.json`, `Makefile`, `Cargo.toml` and `pyproject.toml` |

Windows agents auto-detect installed CLI tools across `claude`, `codex`, `agy`, `gemini`, `opencode`, `cursor` (`cursor-agent` / `agent`), `qoder`, `cline`, `pi`, `kiro` (`kiro-cli` / `kiro`), `copilot`, and `shell`.

### Embedded Console Framing

- Both `relay/server.py` and Android `EmbeddedPages.java` set `X-Frame-Options: SAMEORIGIN` and `Content-Security-Policy: ... frame-ancestors 'self'` so the unified console (`/console/`) can embed same-origin `/terminal/?id=<id>&embed=1` frames inside its persistent LRU terminal drawer while continuing to block cross-origin framing.

## Linux agent collaboration, usage limits, and `ask_ai`

- **Collaboration (`teams`, `teams-v2`, `teams-grouped`, `<tool>-team`)**: `agent-linux/teams.py` and `agent-linux/worktrees.py` run `review`, `lead`, and `compare` tasks on Linux (`teams.json`, mode `0600`), report `device.team_cards` and per-terminal / per-session `team` links, refuse `reopen` for active collaboration members, and close task-owned terminals when a task is removed. Claude Code and Codex members run in structured chat mode and report turn completion directly; OpenCode, Qoder, Cline and Pi members run in PTY terminals and complete a turn when their conversation record goes quiet after growing (`45` seconds), including inside temporary `compare` worktrees. Viewers fall back to the chat trio when no `<tool>-team` flag is advertised.
- **Usage limits (`quotas`)**: `agent-linux/quotas.py` persists readings in `quotas/<tool>.json` (mode `0600`) from Claude Code `rate_limit_event`, Codex `account/rateLimits/read` and `account/rateLimits/updated` (ignoring empty API-key updates), and `agy -p /usage --output-format json` (with `AGY_CLI_DISABLE_AUTO_UPDATE=true`), forwarding them in `info.quotas` and feeding primary-pool headroom into leader prompts and failover.
- **Read-only peer consultation (`ask_ai`)**: `agent-linux/peers.py` offers a local `remote_ai` MCP server to structured chats (`ClaudeChat` via `--mcp-config --strict-mcp-config`, `CodexChat` via `mcp_servers.remote_ai.*` overrides) over an owner-only Unix-domain socket bridged by `python3 agent.py --mcp <socket> <token>`. Peer consultations open a read-only structured chat with no MCP server of its own, automatically allow read/search inspection while denying edits/commands, serialize follow-ups per peer, and clean up all peer chats, config files and sockets on exit.

## Multi-client structured adapters, OSC 7501 and Windows TUI adaptation

### Expanded structured chat features (`chat-<tool>`)

In addition to `chat` (Claude Code `stream-json` and Codex `app-server`) and `chat-agy`, Windows agents advertise per-tool structured chat features for every chat-capable tool, including `chat-omp` for OMP (`omp acp`). Viewers and relays gate `form: "chat"` on both `chat` and the tool's `chat-<tool>` feature flag.

- **ACP dialect engine (`agent-windows/AcpDialects.cs`, `AcpChat.cs`)**: shares one JSON-RPC 2.0 ACP lifecycle across `agy`, `gemini` (`--acp --approval-mode default`, `NO_BROWSER=true`), `opencode` (`acp`, `OPENCODE_CLIENT=acp`, `OPENCODE_ENABLE_QUESTION_TOOL=false`), `cursor` (`--disable-auto-update acp`), `cline` (`--acp`, `CLINE_SESSION_BACKEND_MODE=local`), `kiro` (`acp --agent-engine v3 --auth-method cli`), and `copilot` (`--acp`, scrubbing `COPILOT_ALLOW_ALL` and `COPILOT_ASSISTED_APPROVAL`).
  - Dialects selectively advertise `elicitation.form` (`agy`, `opencode`, `copilot`) and `_meta.kiro.hooks` (`kiro`), translate `elicitation/create` forms and custom requests (`cursor/ask_question`, `cursor/create_plan`, `agy` `interaction_*` questions, `agy.security.warning`) into Remote AI confirmation/choice cards, normalize tool inputs/outputs/exit codes, and map permission config options (`copilot` `allow_all`: `off`/`auto`/`on`).
  - Model discovery follows per-tool policy: read-only CLI command (`opencode models`), isolated temporary `--gemini-dir` session (`agy`, removed after exit so user history is not polluted), or live-session observation (`gemini`, `cursor`, `cline`, `kiro`, `copilot`, calling `Models.RecordLive` without spawning throwaway sessions).
- **Pi JSONL-RPC (`agent-windows/PiChat.cs`)**: drives `pi --mode rpc`, supporting streaming text/thinking deltas, tool execution lifecycle, in-turn `steer`, `abort`, `extension_ui_request` (`confirm`/`select`) dialogs, and prefix-based lifecycle recovery on oversized JSONL frames.
- **Session IDs & resume arguments (`agent-windows/Tools.cs`, `Transcripts.cs`, `Reach.cs`)**: each `Tool` validates its native session ID format (including `ses_...` for OpenCode, `<ts>_<id>` for Cline, `sess_...` for Kiro, and safe alphanumeric IDs for Gemini, Cursor, Pi, and Copilot, matching `relay/relay.py` `SESSION_TOOLS` and `session_id_ok`) and supplies tool-specific resume flags (`--session`, `--id`, `--resume=`, `chat --tui --resume-id`, `--resume`). `qoder` reuses Claude-compatible hooks (`~/.qoder/settings.json`) and transcript parsing; `pi`, `copilot` (`events.jsonl`), `gemini` (JSON/JSONL), `cursor` (`agent-transcripts`), and `opencode` (SQLite `message`/`part` tables via `ForeignSqlite`) transcripts are parsed natively.
- **Multi-tool external session discovery & verified takeover (`agent-windows/ExternalSessions.cs`, `CodexSessions.cs`)**: extends `ScanAll`, `session_end`, and `takeover` beyond `claude`/`codex`/`agy` to `qoder`, `opencode`, `pi`, `copilot`, `gemini`, `cursor`, `cline`, and `kiro`, and recognizes `Orca`/`orcad` in `SessionOrigin.HostOf`. Ownership is verified without name-based kills: Qoder `~/.qoder/sessions/*.json` (`pid` + exact UTC `procStart`), Copilot `inuse.<pid>.lock`, Restart Manager single-holder probes on locked transcripts, and single-owner CLI command-line session flags (collapsing wrapper parent-child pairs while refusing multiple independent owners, shared `acp`/`app-server`/`mcp-server`/`--mode rpc` daemons, and Remote AI descendants). Takeover double-checks PID, exact UTC `FILETIME`, and single-owner status immediately before `Process.Kill()` and waits for process exit and lock release.
- **Shared JSON-RPC server pool (`agent-windows/SharedServerPool.cs`)**: multi-instance launch-keyed pool multiplexing JSON-RPC requests/notifications over a reusable stdio server process with reference-counted leases, idle eviction and graceful retirement.

### Program Status Protocol (`osc-7501`)

Agents advertising `osc-7501` (`agent-windows/ProgramStatus.cs`, `agent-linux/agent.py`) scan PTY output for bounded `OSC 7501` sequences (`ESC ] 7501 ; ... ST`, max 4,087 body bytes) and answer `?` probes with `\x1b]7501;?:states=idle,working,done,blocked,error:kinds=permission,question,auth\x1b\\`. Root reports map `working` → `busy`, `blocked` → `confirm` (carrying decoded `msg`/`title` in `ask`), and `idle`/`done`/`error` → `idle`; child `id` records do not overwrite root status. `relay/relay.py` promotes PTY `status: "confirm"` directly to phase `confirm`.

### Windows TUI preflight trust & ConPTY adaptation

- `agent-windows/WorkspaceTrust.cs`: atomically pre-writes workspace trust records (`agy`, `cursor`, `copilot`, `kimi`, `codex`, `claude`) for user-authorized project folders before PTY launch without altering approval or sandbox policies.
- `agent-windows/TuiAdaptation.cs`: declarative per-tool Windows ConPTY input adaptation (Codex `alt-enter` newline substitution and input-record pacing, Claude bracketed paste and 50 ms post-paste submit separation, Antigravity 45 ms/line settle and OSC 10/11 color-reply stripping, anchored composer-readiness scanners).

### Expanded usage quotas

`Quotas.cs` and `relay/relay.py` accept up to 8 tool readings across `claude`, `codex`, `agy`, `gemini`, `copilot`, `cursor`, and `opencode`, normalizing all providers into the existing `windows: [{name, used, resets, group?}]` contract. Account identities and credentials remain strictly on the computer.

## Wire Protocol v2: Multiplexed WS RPC, Incremental Sidebar Feed, Command Output Hub & E2EE v2

Remote AI v2.0 introduces an additive, forward-compatible wire layer (`packages/contracts/`, feature flags `rpc-v2`, `sidebar-feed-v2`, `command-output-hub`, `e2ee-v2`, `review-notes`) while retaining backward compatibility with v1 HTTP/WS endpoints.

### Multiplexed WebSocket RPC (`GET /api/rpc/ws`)

Authenticated viewers and local desktop shells open a single WebSocket at `/api/rpc/ws` (or `/c/<space>/api/rpc/ws` on public relays) instead of polling `POST /api/terminal` 62 times or opening separate long-poll loops per conversation:

- **Frame envelope**: JSON UTF-8 objects tagged by `t`:
  - `{"t":"req","id":"<op>","method":"<name>","params":{...}}` → `{"t":"res","id":"<op>","ok":true,"result":...}` or `{"t":"res","id":"<op>","ok":false,"error":{"code","message","retryable"}}`;
  - `{"t":"push","sub":"<sub-id>","seq":<int>,"event":"<name>","data":...}` for durable subscriptions (`sidebar.subscribe`, `thread.subscribe`, `commandOutput.subscribe`, `terminal.subscribe`);
  - `{"t":"cancel","id"|"sub"}` to cancel an in-flight RPC or release a subscription;
  - `{"t":"ping","ts":<ms>}` / `{"t":"pong","ts":<ms>,"virtual"?:true}`.
- **48 KiB surrogate-safe frame splitting**: Any text frame exceeding `49,152` UTF-8 bytes is split at UTF-16 codepoint/surrogate boundaries; every non-final part starts with ASCII RS (`\u001e`). Receivers emit a virtual `pong` per part so 15 s idle watchdogs never trip on slow cellular links.
- **Forward-compatible decoding**: Clients validate known tags strictly and ignore/preserve unknown tags from newer servers without throwing.

### 10-Domain Incremental `SidebarFeed`

High-churn activity state is decoupled from heavy project/session payloads across 10 keyed domains: `host`, `routes`, `projects`, `terminals`, `sessions`, `activity`, `review`, `teams`, `quotas`, and `automations`.

- The server coalesces dirty marks over a `50 ms` window, compares canonical serialized domain entries, and emits a zero-payload doorbell `{"generation","revision","domains":[...]}`.
- Clients pull bounded delta pages (`16 KiB..256 KiB`, `sidebar.read`) from a `256`-revision / `2 MiB` ring log (automatically falling back to a paginated `snapshot` when out of window) and install each complete batch atomically while preserving object identity for unchanged rows.

### Out-of-Band `CommandOutputHub` & Wire Budgets

Raw command execution output bypasses durable chat transcripts and default thread snapshots so busy builds cannot flood storage or stall every viewer:

- With `recentTurns: true`, a cold `thread.subscribe` or a reset can start at a complete user turn within the latest 75 chat chunks and up to 10 recent turn boundaries. Sequence numbers identify whole chunks. If multiple turns share the boundary chunk, all of them are replayed together. A pending confirmation or a missing safe boundary keeps the full retained stream. The relay sets `reset` when it skips earlier chunks. `first_seq` reports the oldest retained sequence, so only a first chunk later than that sequence offers history paging. Reconnects with a valid `after` continue from that cursor. Other subscribers retain the existing stream behavior. Large command bodies are omitted by default (`output_omitted: true`).
- `commandOutput.subscribe(terminal, item_id)` streams live output **only while a command row is expanded**, throttled to `100 ms` per frame. Slow subscribers accumulating more than `16 KiB` degrade to a `replace` tail frame and back off to `500 ms`; memory is strictly bounded (`64` active + `16` finished LRU entries).
- Live thread events coalesce streaming text/thought/step updates over a `50 ms` window with an `8 MiB` / `1,000`-item backpressure cap.
- `thread.history(terminal, anchor, detach: true)` returns a window around an older ordinal and records skipped rows as a `{"kind":"gap","afterOrdinal","beforeOrdinal","omittedCount"}` seam instead of downloading thousands of intermediate items.
- `thread.history(terminal, beforeSeq, limit)` reads the retained chunks immediately preceding the exclusive sequence cursor. `beforeSeq` takes precedence over the ordinal `anchor`. The response contains ascending `items` (`seq`, `data`), `has_more` for earlier retained chunks, and `after` for the live tail. Use the first returned `seq` as the next history cursor. The byte limit is applied from the cursor backwards so consecutive pages meet even when output is large.

### Zero-Trust 0-RTT E2EE v2 (Public & Self-Hosted Relays)

Public relay spaces (`/c/<20-hex>/`) and optional self-hosted relays support end-to-end encryption so relays forward opaque ciphertext frames without reading prompts, terminal output, or code:

- **Pairing & anti-downgrade**: QR pairing pins the computer's static X25519 public key (`hostPubB64`). Once a host completes an E2EE v2 handshake, clients persistently latch that host key and fail closed (`E2eeDowngradeError`) on any plaintext/v1 fallback attempt (including before latch storage finishes hydrating).
- **0-RTT upgrade handshake**: Clients attach Base64URL-encoded `E2eeHelloV2` (`x-rcli-e2ee-hello`, ≤ 4 KiB) to the WebSocket upgrade request; the computer responds with `E2eeReadyV2` (`x-rcli-e2ee-ready`). Both sides derive directional keys (`clientToHostKey`, `hostToClientKey`), `sessionId` (32 B), and `transcriptHash` via HKDF-SHA256 over the length-prefixed transcript binding transport (`direct` vs `relay`) and `relaySpaceId`. Public spaces (`/c/<20-hex>/`) advertise `e2ee_default: true` on `/.well-known/remote-ai`; once a host agent latches `host_pub_b64` via `/api/terminal/agent`, the relay rejects plaintext `/api/rpc/ws` upgrades with HTTP `426` (`{"error":"e2ee_downgrade_blocked","host_pub_b64":"..."}`).
- **Framing**: Each encrypted frame binds a 42-byte logical header `[32B sessionId][1B direction][1B payloadKind][8B BE u64 counter]` as AES-256-GCM AAD with deterministic 12-byte IV `[sessionId[0..2]][v=2][(dir<<1)|kind][8B BE counter]`. Directional counters must strictly increment by 1 to defeat replay, reordering, and direction/type confusion.

### Host-Persisted Review Notes, `pty-bridge-v1` & Declarative Shell Grants

- `POST /api/git` (and WS RPC `review.*`) adds `review_notes_list`, `review_note_upsert`, `review_note_mark_sent`, and `review_note_delete` scoped by `(project, worktree)` so line/range/whole-file diff and Markdown annotations survive file switches and sync across devices. Editing a sent note clears `sentAt`.
- Standalone PTY bridge hosts (`agent-linux/pty_host.py`, `remoted/crates/pty-host`) speak `pty-bridge-v1` (`8B` header `[u32be length][u16be opcode][u16be flags]`) with a bounded `4 MiB` UTF-8-safe circular replay buffer, monotonic `CMD_FENCED_WRITE` input barriers, and `CMD_HANDOVER` zero-downtime controller swaps so daemon restarts preserve live PTYs.
- Native shells (Android, iOS, Windows WebView2) inject `window.RemoteCliShellDescriptor` with declarative `grants` (`native.clipboard`, `native.haptics`, `native.speech.dictation`, `native.fold.hinge`, `native.terminal.keyrail`, etc.) and coordinate double-rAF first-paint splash dismissal (`RemoteCliNative.pagePainted`) plus safe hot-swap gating (`shell.isSwapSafe` / `window.RemoteAiConsoleSwapSafe`).

### Windows desktop console lifecycle

Windows hides the WebView2 control on minimize or close to tray. After 750 ms in the background it calls the page's synchronous `window.RemoteAiConsoleIdle()` function. The return value covers both panes and the entire outgoing message queue.

| Return value | Host action |
| --- | --- |
| `busy` | Keep the page running during sign-in, upload, sending or queued delivery. |
| `keep` | Allow suspension but retain the page, including drafts, attachments and other temporary state. |
| `home` | Allow suspension and restore the overview after disposal. |
| A terminal ID matching `^[0-9a-f]{32}$` | Allow suspension and restore that live chat after disposal. |

Only closing to the tray starts the two-minute disposal timer. At the deadline the host resumes a suspended page and checks again. It disposes the control only for `home` or a terminal ID, and schedules another check in two minutes for `busy`. A missing function or an unknown result leaves the page running. Bringing the window back cancels pending disposal and refreshes a retained page. A disposed page opens with a fresh login ticket. The saved terminal ID applies only to the same origin when no explicit destination was requested.
