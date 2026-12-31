# Architecture

This document describes how `computeruse` works end to end: the computers it can
drive, the in-VM control daemon, the agent loop and its safety machinery, the
session orchestrator, the telemetry pipeline that feeds the web console and the
metrics, and the eval harness. It is written for an engineer who needs to change
the system, not just run it. To run it, read [README.md](README.md) and [GUIDE.md](GUIDE.md); to connect your
own machines, [docs/REMOTE.md](docs/REMOTE.md).

| Part | Sections |
|---|---|
| The whole | [1 Principles](#1-goals-and-design-principles) · [2 Overview](#2-system-overview) · [3 Repository map](#3-repository-map) |
| Running a task | [4 Computers](#4-the-computer-layer) · [5 Agent loop](#5-the-agent-loop) · [6 Sessions, flows, chats, schedules](#6-sessions-and-orchestration) |
| Data and interfaces | [7 Telemetry](#7-telemetry) · [8 API](#8-api-surface) · [9 Web console and iPhone app](#9-web-console) |
| Quality | [10 Metrics](#10-metrics-and-readout) · [11 Evals and tests](#11-evals) · [12 Reliability](#12-reliability-playbook) |
| Operations | [13 Deployment, settings, CLI](#13-deployment-topologies) · [14 Security](#14-security-model) · [15 Limitations](#15-known-limitations-and-roadmap) · [16 Where to make a change](#16-where-to-make-a-change) |

---

## 1. Goals and design principles

The system exists to turn "a model that can look at a screen and emit mouse and
keyboard actions" into a product surface that is **observable, controllable and
measurable**. Four principles shaped the design:

1. **One action model, many computers — and many models.** The loop speaks a
   single *canonical transcript* (Anthropic-style messages with a `computer`
   tool whose input is `{"action": ...}`). Every backend — real Chrome on a
   virtual display, the live GNOME desktop, a container, a remote VM, a
   simulated OS — consumes the same typed `Action` objects, and every model
   provider — Claude on Google Cloud, Claude on the Anthropic API, Gemini, an open model in LM Studio —
   translates to and from that transcript inside its client. The agent loop
   never knows which computer it is driving or which API served the model.
2. **Observable by construction.** The loop does not log; it *emits events*.
   Every event is persisted and broadcast. The web console, the metrics, the
   eval verdicts and the replay model client are all pure functions of that
   event stream. If the UI can show it, it is in the database.
3. **Success is verified, not claimed.** Evals attach a verifier that inspects
   real state (Chrome DevTools tab list, shell output in the VM, simulated OS
   state, recorded guardrail decisions). "The model said done" and "the task
   is done" are tracked separately so *false completions* are a first-class
   metric.
4. **Fail closed on the real desktop.** Isolation is a property of the backend
   and flows into guardrail decisions, UI warnings and scheduling (one session
   at a time on a real screen). Per-session overrides can only tighten policy.

## 2. System overview

```mermaid
flowchart LR
    subgraph Clients
        UI["Web console<br/>React"]
        IOS["iPhone app<br/>SwiftUI"]
        CLI["computeruse ask"]
        OUT["Outside agent<br/>over MCP"]
    end

    subgraph Host["Server process: computeruse serve"]
        GATE["AccessGate"]
        API["FastAPI<br/>REST, WebSocket, MCP"]
        SVC["Services<br/>chats, flows, schedules,<br/>assistant, outside agents"]
        ORCH["Orchestrator"]
        RUN["SessionRunner<br/>one per session"]
        LOOP["AgentLoop<br/>observe, think, act"]
        GUARD["GuardrailPolicy"]
        BUS["EventBus"]
        STORE[("SQLite, PNG frames,<br/>JSON documents")]
        CAT["ModelCatalog"]
        REG["BackendRegistry"]
    end

    subgraph Models["Model clients"]
        CLAUDE["Claude<br/>Anthropic API or Google Cloud"]
        GEM["Gemini"]
        AG["Antigravity"]
        LOC["Open models<br/>LM Studio"]
        OFF["Scripted, replay"]
        EXT["External<br/>the outside agent decides"]
    end

    subgraph Computers["Computers, one per session"]
        D["Through the control daemon<br/>browser, desktop, remote, docker"]
        M["Your machines<br/>Mac, Proxmox VM, terminal, Android"]
        SIM["Simulated"]
    end

    UI --> GATE
    IOS --> GATE
    CLI --> GATE
    OUT --> GATE
    GATE --> API
    API --> SVC --> ORCH
    API --> ORCH
    ORCH --> RUN --> LOOP
    ORCH --> CAT --> Models
    ORCH --> REG --> Computers
    LOOP --> GUARD
    LOOP --> Models
    LOOP --> Computers
    RUN -- "events" --> STORE
    RUN -- "events, live picture" --> BUS --> API
```

A session is: one `Computer`, one `ModelClient`, one `AgentLoop`, one
`GuardrailPolicy`, one `SessionController`, wrapped in a `SessionRunner` that
owns telemetry.

Chats, flows, schedules and outside agents are different ways to *start* a
session. None of them has a path of its own to a computer, so guardrails,
approvals, budgets, the recording and the live view hold for all of them.

### 2.1 Processes and concurrency

* **One server process, one asyncio loop.** Sessions, flow runs, the schedule
  ticker, model discovery and the live previews are tasks on it. PNG and JPEG
  encoding, video decoding and frame writes go to threads.
* **Heavy or fragile work runs in other processes.** Chrome, Xvfb, X11 and
  PipeWire belong to a daemon per session, so a crash there cannot take the
  server down. `ssh` and `adb` are child processes too.
* **asyncio's own loop, not uvloop.** uvloop forks to start a process, which
  can deadlock while video is being decoded (`cli/serve.py`).
* **One user of a computer at a time.** `SessionRunner.lock` serialises a
  person's input, manual actions and screenshots. The agent does not take the
  lock: it is parked at a checkpoint whenever a person may act.
* **One session per real screen.** `create_session` refuses a second one on the
  same `desktop`, `mac:`, `vm:` or `android:` computer (`REAL_MACHINES`).
  Browsers, containers and terminals can have several.

### 2.2 A task from start to finish

1. A client sends a message to a chat (`POST /api/threads/{id}/messages`).
2. `ThreadService` adds the chat's earlier turns and notes, then calls
   `Orchestrator.create_session`.
3. The orchestrator refreshes the registry, checks that the computer is
   available and free, and builds the computer, model client, limits and policy.
4. `SessionRunner` starts the computer and runs the loop. Each step is recorded,
   then published to every client watching.
5. The loop ends with one outcome. The runner stops the computer, closes the
   model client and drops out of memory two minutes later. The record stays.

## 3. Repository map

| Path | Role |
|---|---|
| `computeruse/computer/actions.py` | Typed action union (the `computer_20250124` vocabulary plus toolset-era `zoom` and key `repeat`), lenient parser, `describe_action`, `MUTATING_KINDS`, `HARNESS_KINDS` |
| `computeruse/computer/input.py` | `InputComputer`: checks, timing and refusals once, and one handler per kind of action for the drivers that send input themselves (Mac, VNC, Android, terminal) |
| `computeruse/computer/base.py` | `Computer` ABC, `Frame` (PNG + sha1), `DisplayInfo`, `ComputerHealth`, `ComputerError` |
| `computeruse/computer/daemon.py` | **In-VM control daemon**: HTTP server, `X11Driver`, `GnomeDriver`. Stdlib + Pillow only, so it can be dropped into any VM |
| `computeruse/computer/keys.py` | xdotool-style chord parsing → X keysyms, Unicode → keysym |
| `computeruse/computer/remote.py` | `RemoteComputer` (HTTP client), `DaemonComputer` (spawns the daemon), `BrowserComputer` (Chrome + profile lease + orderly close), Chrome command line |
| `computeruse/computer/profile.py` | `BrowserProfile` / `ProfileLease`: persistent Chrome profile with lock, copy-on-contention and ephemeral leases |
| `computeruse/computer/sso.py` | `security_key_forwarding()`: which transport (remote-desktop session, SSH agent, none) a security-key prompt inside the sandbox Chrome can use |
| `computeruse/computer/simulated.py` | SimOS: deterministic fake desktop with fault injection |
| `computeruse/computer/docker_vm.py` | Container-per-session client over the same protocol |
| `computeruse/computer/registry.py` | Catalogue of backends, availability probes, `isolated` flag, construction |
| `computeruse/agent/loop.py` | `AgentLoop`, `RunConfig`, `SessionController`, `CoordinateScaler` |
| `computeruse/agent/guardrails.py` | Rules, decision precedence, `GuardrailPolicy.default` |
| `computeruse/agent/model.py` | Canonical transcript contract, `ModelTurn`, `AnthropicModelClient`, `ScriptedModelClient`, `ReplayModelClient`, `sanitize_for_anthropic` |
| `computeruse/agent/external.py` | `ExternalModelClient`: an agent outside the server as the model of a session (§6.4) |
| `computeruse/agent/agent_platform.py` | `AgentPlatformModelClient` (Claude on Google Cloud via ADC), tool-mode negotiation, toolset ⇄ canonical translation, `AdcTokenSource`, `detect_adc` |
| `computeruse/agent/local.py`, `aim.py` | `LocalModelClient` for LM Studio and other OpenAI-style servers; the test click behind `models --test` |
| `computeruse/agent/gemini.py` | `GeminiModelClient` (Developer API key or Agent Platform), canonical ⇄ Gemini `contents` translation |
| `computeruse/agent/antigravity.py` | `AntigravityModelClient`: Antigravity's local Language Server as a provider (Connect-JSON client, model catalogue with quota, JSON reply protocol, one stateful conversation per session), `detect_antigravity` |
| `computeruse/agent/discovery.py` | `ModelDiscovery`: lists provider catalogues, verifies each (model, project) with a 1-token probe, ranks the result |
| `computeruse/agent/providers.py` | `ModelCatalog`: credential detection, model-id → provider resolution, suggested models with availability, client construction |
| `computeruse/agent/prompts.py` | System prompt per backend, built-in tool definition, `computer_tool_schema` (the same vocabulary as a JSON-schema function) |
| `computeruse/telemetry/events.py` | `EventType`, `Event`, `SessionStatus`, `Outcome`, `Usage`, pricing |
| `computeruse/telemetry/store.py` | SQLite (WAL) for sessions/events/eval runs, PNG frames on disk |
| `computeruse/telemetry/bus.py` | In-process pub/sub with per-session and global subscribers |
| `computeruse/telemetry/metrics.py` | `summarize`, `timeseries`, `readout_markdown` |
| `computeruse/server/orchestrator.py` | `Orchestrator`: the services, and what a session is made of (policy, model, limits) |
| `computeruse/server/runner.py` | `SessionRunner`: one live session, its recording and its controls |
| `computeruse/server/preview.py` | `LivePreview`: the live picture for whoever is watching |
| `computeruse/server/external.py`, `mcp.py` | Outside agents: `ExternalAgents` and the MCP endpoint `/api/mcp` |
| `computeruse/server/operator.py` | `OperatorControl`: takeover bookkeeping and the privacy-preserving summary briefed to the model |
| `computeruse/server/routes.py` | REST + WebSocket API under `/api`, `InputPump` for operator input |
| `computeruse/server/threads.py`, `thread_routes.py` | `ThreadService` and `/api/threads*`: chats with the agent. A message becomes a session (or steers the running one); `build_context` gives it the chat's earlier turns and memory through `system_prompt_extra`; `<remember>` tags in replies are stored and hidden |
| `computeruse/computer/machines.py` | `machines.toml` → computers (`mac:`, `vm:`, `terminal:`), listed by `BackendRegistry.refresh()` |
| `computeruse/computer/video.py` | `LiveVideo`: decodes a machine's H.264 stream for the live view and swaps in a screenshot when the picture stands still. The server runs on the asyncio loop, not uvloop, which can deadlock when it starts a process while video is decoded |
| `computeruse/computer/android.py` | Phones through adb: `screencap` for exact frames, decoded `screenrecord` H.264 for the live view, `input` for touch; every device adb lists is a computer |
| `computeruse/computer/ghostmac.py`, `proxmox.py` + `vnc.py`, `terminal.py`, `agentd.py` | Macs through GhostMacAgent, VM consoles through the Proxmox API (RFB client), shells over SSH (drawn by pyte, with exact text as output), shells through agentd tasks |
| `computeruse/server/chat.py` | `ChatService`: the console's assistant panel — tool-less Antigravity conversations, non-blocking turns |
| `computeruse/server/chat_controls.py`, `session_context.py` | What the assistant may do and how its replies are read; a session's timeline in words |
| `computeruse/server/schemas.py` | Request/response models |
| `computeruse/server/app.py` | `create_app`, lifespan, CORS, SPA static serving |
| `computeruse/server/access.py` | `AccessGate`: the access token other machines need when the server listens beyond loopback (§14) |
| `computeruse/flows/spec.py` | Agent flows: port types, node types (ports with trigger/latch inputs, config fields), model-agent roles, the `Flow` document, `validate_flow`, `catalog()` for the editor |
| `computeruse/flows/engine.py` | `FlowService` (documents, preflight, runs, the desktop lock) and `FlowRunner`: the signal bus and one runtime per node (goal, computer agent, model agent, critic, join, journal, output) |
| `computeruse/flows/templates.py` | Starter flows for multi-agent patterns (iterative loop, verifiable goal, fan out & condense, an offline demo) |
| `computeruse/flows/store.py` | `data/flows/<id>.json` and `data/flow_runs/<run>/` (run record + journal files), atomic writes |
| `computeruse/server/flow_routes.py` | `/api/flows*` and `/api/flow-runs/*` |
| `computeruse/schedules/spec.py` | Scheduled automations (`Schedule`, `ScheduleTrigger`, `ScheduleRun`), smart trigger formatting (`describe_trigger`, `schedule_badge`, `compute_next_run`), starter templates, and `PERMISSION_CATALOG` |
| `computeruse/schedules/store.py` | `data/schedules/<id>.json`, `data/schedule_runs/<run>.json`, and `data/permissions.json` |
| `computeruse/schedules/engine.py` | `ScheduleService`: background cron-like ticker, immediate `run_now` execution (Antigravity chat, computer sessions, and agent flows), and per-operation permission management |
| `computeruse/server/schedule_routes.py` | `/api/schedules*` and `/api/permissions` |
| `computeruse/evals/suite.py` | YAML suite loader, `TaskSpec`, verifier implementations |
| `computeruse/evals/runner.py` | Suite runner with concurrency, summaries, markdown report |
| `computeruse/cli/` | The `computeruse` command, one module per subcommand; only the one being run is imported |
| `web/src` | React console: pages, timeline derivation, screen overlays, stream hook, `lib/appearance.ts` (Craft DS theme/scale bridge + icon hydration), `lib/input.ts` (DOM events → computer actions) |
| `web/public/vendor/craft-ds` | Read-only hash-pinned Craft Design System kit (`craft-ds.css`, `craft-ds.js`, `tokens.json`, 161 SVG icons, Inter + JetBrains Mono fonts); project mapping in `craft-ds.json` and `docs/DESIGN.md` |
| `web/src/schedules/` | The Schedules page's parts: editor, trigger fields, list, starters, permissions |
| `web/src/styles/` | The project stylesheet, one file per area, imported in order by `index.css` |
| `scripts/` | `ui_check.py` (behaviour in a real browser), `tutorial_shots.py` + `tutorial_stage.py` (pictures for the tutorial), `devtools.py` (shared) |
| `web/src/flow/` | The Agents tab's node editor: `graph.ts` (geometry and pure edits on a flow), `FlowCanvas` (pan/zoom, drag to move and wire, palette drops, run overlay), `NodeCard`, `FlowInspector` |
| `ios/` | Native iPhone client over the same HTTP and WebSocket API: `Core` (wire types, client, timeline, input mapping), `Remote` (touch screen, keyboard), `Views` |
| `docker/` | Sandbox image (daemon + Chromium + noVNC), server image |
| `tests/` | Unit, API (TestClient incl. WebSocket), real-Xvfb driver tests |

## 4. The computer layer

### 4.1 Action model

`actions.py` defines a discriminated union (`screenshot`, `left_click`,
`right_click`, `middle_click`, `double_click`, `triple_click`, `mouse_move`,
`left_click_drag`, `left_mouse_down/up`, `type`, `key`, `hold_key`, `scroll`,
`wait`, `cursor_position`) matching the Anthropic tool surface, so a `tool_use`
block's `input` can be validated directly with `parse_action()`.

The parser is deliberately *lenient where the model is sloppy and strict where
it matters*: coordinates may arrive as lists, floats or numeric strings and are
normalised; negative coordinates, unknown actions, empty text and bad scroll
directions raise `ActionError`, whose message is fed back to the model as an
`is_error` tool result so it can self-correct. A click without `coordinate`
means "click where the cursor is", per the spec.

`MUTATING_KINDS` separates observations (`screenshot`, `cursor_position`,
`wait`, `mouse_move`) from actions that change state; the loop and the UI use
this to decide what deserves a settle wait and an overlay.

### 4.2 The `Computer` interface

```python
class Computer:
    display: DisplayInfo                      # physical width/height
    async def start() / stop()
    async def screenshot() -> Frame           # PNG bytes + sha1 + size
    async def execute(action) -> ActionResult # ok / output / error / duration_ms
    async def health() -> ComputerHealth
    def live_view_url() -> str | None         # optional noVNC etc.
```

`Frame.sha1` is the backbone of several features: screen-change detection,
settle detection, stuck detection and preview de-duplication all compare
hashes rather than pixels.

### 4.3 The control daemon

`computeruse/computer/daemon.py` runs **on the machine being controlled**. It is
a `ThreadingHTTPServer` with a tiny JSON API and a bearer token
(`COMPUTERUSE_DAEMON_TOKEN`, compared with `secrets.compare_digest`):

| Method & path | Purpose | Notes |
|---|---|---|
| `GET /health` | `{ok, driver, display:{width,height}, detail, live_view_url, uptime_s, actions}` | Used at boot and after a failed action |
| `GET /screenshot` | PNG of the full display | What the model sees (after scaling) |
| `GET /frame.jpg?q=60` | JPEG | Cheap frames for the live preview |
| `GET /devtools/tabs` | Chrome DevTools `/json` tab list, proxied from inside the sandbox | Lets `chrome_tab` verifiers work for remote/container sandboxes; 404 when the app has no `--remote-debugging-port` |
| `POST /action` | Execute one action dict → `{ok, output?, error?, duration_ms}` | Serialised by a driver lock; `wait` sleeps *outside* the lock |
| `POST /exec` | `{command, timeout}` → `{code, output}` | Used by the `shell` eval verifier |
| `POST /shutdown` | Graceful stop | |

Boot handshake: the daemon prints `LISTENING <host> <port> <WxH>` on stdout
once the driver is up. `DaemonComputer` spawns it with `--port 0`, reads that
line to learn the port, then re-creates its HTTP client against it. Stderr is
tailed into a ring buffer and attached to the session's `error` event if boot
fails, which turns "Chrome didn't start" from a mystery into a stack trace in
the UI.

Two drivers implement `start / stop / screenshot / execute`:

#### X11 driver (`browser`, `x11`, `docker` backends)

* **Private display.** With no `--display`, it boots its own `Xvfb` using
  `-displayfd <pipe>` so the X server itself picks a free display number and
  reports it back. (The original scan-then-spawn approach raced: two sessions
  booting at once could both grab `:90` and their keystrokes interleaved. A
  regression test boots three drivers concurrently and asserts distinct
  displays.)
* **App launch.** The `--app` command (a real Google Chrome with a fresh
  `--user-data-dir`, `--ozone-platform=x11` because the host session may be
  Wayland, `--window-size`/`--start-maximized`, first-run noise disabled, a
  `--remote-debugging-port` for verifiers) runs as a child on that display.
* **Observation.** `XGetImage` of the root window (ZPixmap, BGRX → RGB).
* **Input.** XTest fake events for motion, buttons (with timed multi-clicks) and
  keys. Typing arbitrary Unicode is the interesting part: for every keysym the
  driver looks for an existing keycode (level 0 or shifted), and if the current
  keymap has none (e.g. `é`, `✓`, emoji) it **remaps a spare keycode** via
  `XChangeKeyboardMapping`, waits briefly for clients to process
  `MappingNotify`, and caches the mapping. Chords (`ctrl+shift+t`) press
  modifiers in order and release in reverse; click modifiers (`text: "shift"`)
  are held around the click.
* **Isolation.** The display, the Chrome profile and the DevTools port are all
  per-session and discarded at stop. Nothing touches the user's own X/Wayland
  session.

#### GNOME driver (`desktop` backend)

Modern Linux workstations run GNOME Shell on Wayland (often headless under Chrome Remote
Desktop), where XTest cannot reach native windows. The driver therefore uses the
same private Mutter D-Bus APIs that gnome-remote-desktop uses:

1. `org.gnome.Mutter.RemoteDesktop.CreateSession(is_trusted=True)` (falls back
   to the argument-less form on older Mutter) → a RemoteDesktop session for
   **input**.
2. `org.gnome.Mutter.ScreenCast.CreateSession({remote-desktop-session-id})` and
   `RecordMonitor(connector, {cursor-mode})` → a **PipeWire** stream of the
   chosen monitor. The connector defaults to the primary monitor from
   `org.gnome.Mutter.DisplayConfig.GetCurrentState()` (e.g. `Meta-0`).
3. A GLib main loop in a thread receives `PipeWireStreamAdded(node_id)`; a
   GStreamer pipeline `pipewiresrc ! videoconvert ! RGB ! appsink
   (max-buffers=1, drop=true)` keeps only the latest frame.
4. `screenshot()` tries to pull a fresh sample for 250 ms and otherwise returns
   the last frame — Mutter only emits frames on damage, so a quiet screen
   legitimately produces no new sample.
5. Input goes through `NotifyPointerMotionAbsolute(stream, x, y)`,
   `NotifyPointerButton(evdev code)` and `NotifyKeyboardKeysym`, so no XKB
   gymnastics are needed: Mutter handles keysyms directly.

System `gi`/`dbus` bindings are not pip-installable, so `_ensure_system_gi()`
appends the distro's `dist-packages` to `sys.path` when running from a venv.

### 4.4 Simulated computer

`SimulatedComputer` is an in-process 1024×768 desktop ("SimOS") rendered with
Pillow: a dock with Notes, Calculator, Settings and a toy Browser, draggable
windows, focus, text entry, `ctrl+s`, close buttons, a calculator with real
arithmetic, and a browser that "loads" a few canned pages. It exposes
`state()` (for `sim_state` verifiers) and `locate("dock.notes" | "calc.7" |
"browser.url" | ...)` (so reference scripts can target widgets symbolically).
`SimFaults(click_drop_rate, screenshot_fail_rate, action_latency_ms, seed)`
injects deterministic flakiness to test the loop's retry and stuck paths. It is
an **eval and test fixture**, not a product surface.

### 4.5 Remote and Docker computers

`RemoteComputer` is the plain HTTP client for an already-running daemon
(`COMPUTERUSE_REMOTE_DAEMON_URL` + token, optional live-view URL for noVNC).
`DockerComputer` starts a container from `docker/Dockerfile` per session, maps
the daemon and noVNC ports, waits for health and then behaves like
`RemoteComputer`. The `remote` path is verified end to end against a standalone
daemon (`browser-smoke` 4/4). `DockerComputer` is verified against the genuine
daemon through a stand-in `docker` CLI (`tests/test_docker_vm.py`); the image
itself has not been built on the development machine, which has no Docker.

### 4.6 Registry and isolation

`BackendRegistry.list()` probes the environment (Chrome + Xvfb on `PATH`,
Mutter names on the session bus with importable `gi`/`dbus`, `docker` CLI,
remote URL configured) and returns `BackendInfo{id, label, description,
available, reason, isolated, options}`. `isolated=False` for `desktop` is
threaded into `GuardrailContext`, into the UI's warning banner and into the
orchestrator's one-desktop-session-at-a-time rule. The `browser` entry's
`options.profile` carries the shared profile's status (path, size, last use,
in-use) for the new-session form.

`x11` (an existing X display) can be built by `create()` but is not in this list, so sessions cannot use it at present.
Your own machines are listed too; see §4.8.

### 4.7 Browser profile lifecycle (`computer/profile.py`)

The `browser` backend keeps cookies, logins and SSO tokens between sessions in
one Chrome profile directory (`chrome_profile_dir`, default
`<data-dir>/chrome-profile`, mode `0700`). `BrowserProfile` hands out
`ProfileLease`s:

```mermaid
flowchart LR
    A["acquire(mode)"] -->|ephemeral| E["mkdtemp → deleted on release"]
    A -->|persistent| L{"flock on .computeruse.lock free<br/>and no foreign Chrome SingletonLock?"}
    L -->|yes| P["real profile<br/>persistent=true"]
    L -->|"no, wait ≤ 10 s"| L
    L -->|still busy| C["copytree minus caches/singletons<br/>persistent=false, source=root<br/>deleted on release"]
```

* `BrowserComputer.start()` takes the lease (in a thread; the wait covers the
  moment between a previous session's terminal status and its Chrome exiting),
  builds the Chrome command with `--user-data-dir=<lease.path>`, and releases
  the lease after `stop()` or a failed boot. `session_info()` exposes
  `lease.describe()` in `session.metadata.computer.profile`, which the session
  page shows as a pill (`persistent` / `ephemeral` / `copy (logins not saved)`).
* **Orderly shutdown matters.** Chrome's cookie store lives in its
  network-service process and is written out every ~30 s or on an orderly exit.
  Signalling the whole process group killed the helper before it could flush, so
  logins made late in a session were lost. The daemon now SIGTERMs the app's
  main process first and sweeps the group afterwards (`_stop_app`), and
  `BrowserComputer` additionally closes Chrome over DevTools (`Browser.close`,
  the Puppeteer route) when it holds the real profile.
* Stale `Singleton{Lock,Socket,Cookie}` files from a killed Chrome are removed
  before launch; a *live* foreign Chrome (its `SingletonLock` symlink names a
  running pid on this host) is never touched — the session gets a copy instead.
* Evals always request `profile: "ephemeral"`; `chrome_profile_mode` sets the
  default for everything else; `backend_options.profile` overrides per session.
* Not in the profile: client certificates and device-trust state come from the
  OS user's NSS database and enterprise policies, which Chrome applies to any
  profile.

**Enterprise policy and corporate SSO.** Chrome reads system policy files and
enrols in cloud browser management per *machine*, so the sandbox profile is as
managed as the user's own: the first start fetches the cloud policy and its
`ExtensionSettings` force-list, and the extension updater installs the listed
extensions (on a corporate Linux host: security-key forwarding, device trust /
endpoint verification, reporting). That is why `chrome_command` must **not**
pass `--disable-background-networking` — it silently disables the updater and
the force-list never materialises (verified: with the flag, only Chrome's
component extensions after 45 s; without it, nine policy extensions). The
remaining gap is physical: the sandbox runs on a virtual display on a machine
with no security key, so the WebAuthn step of SSO has to be forwarded. The
forwarding transport is whatever the *server's* environment carries into
Chrome (`shell_env()` is `os.environ` plus `DISPLAY`):

| transport | what Chrome inherits | who answers the prompt |
|---|---|---|
| remote desktop | `CHROME_REMOTE_DESKTOP_SESSION=1` + `$XDG_RUNTIME_DIR/chromoting.host_services_mojo_ipc`; the policy-installed "Chrome Remote Desktop Security Key" extension proxies WebAuthn through the host's native-messaging helper (Chromium checks that variable before connecting: `remoting/host/chromoting_host_services_client.cc`) | the key plugged into the remote-desktop *client* machine |
| SSH agent | `SSH_AUTH_SOCK` → an agent that forwards security-key operations | the key on the SSH client |
| none | — | nobody: use a one-time security code |

`computer/sso.py::security_key_forwarding()` reports which case applies; the
registry attaches it to the `browser` backend as `options.security_key`, the
new-session form shows it under the profile picker, and `computeruse doctor`
prints it as "security keys". Nothing in the harness touches credentials: the
operator completes the login through live control (§5.9).

### 4.8 Your own machines

`machines.toml` (`computer/machines.py`) lists Macs, Proxmox clusters and shells; Android devices need no entry. Ids have
the form `kind:name`. `BackendRegistry.refresh()` re-reads the file and probes everything in parallel, at most every 15
seconds, so a machine that was switched on appears without a restart. A mistake in the file shows up as an unavailable
computer that carries the error.

| Id | Class | Transport | Picture | What it cannot do |
|---|---|---|---|---|
| `mac:NAME` | `GhostMacComputer` | GhostMacAgent: `GET /health`, `GET /screen`, `POST /input`, `WS /stream` | JPEG up to 1920 px wide; H.264 when live | middle click, click with a modifier, hold a key |
| `vm:NAME/VMID` | `ProxmoxComputer` → `VncComputer` | Proxmox API `vncproxy` + `vncwebsocket`, RFB 3.8 | framebuffer kept up to date by the VNC client | type characters that are not on a US keyboard |
| `terminal:NAME` (`[terminal.*]`) | `TerminalComputer` | the system's `ssh` on a pty, 120×34 | drawn from a `pyte` screen; the exact text goes to the model as well | anything with a pointer |
| `terminal:NAME` (`[agentd.*]`) | `AgentdTerminal` | agentd tasks over HTTPS, polled | as above | programs that ask questions, cursor keys, full-screen programs |
| `android:SERIAL` | `AndroidComputer` | `adb`: `screencap`, `input`, `screenrecord` | exact screenshots, scaled to 1568 px; H.264 when live | non-English characters, hold a key, middle click |

All derive from `InputComputer` (`computer/input.py`): it checks coordinates, measures time and turns an `InputRefused`
into a tool error the model can read. A class implements only the `on_*` handlers it supports.

Details that explain the code:

* **Presses are held back** on Macs and phones, whose APIs have no separate press and release. The release decides whether
  it was a click, a long press or a drag.
* **The display size is fixed at the start.** A VM that changes resolution, or a phone that is turned, is fitted into the
  original size, so that coordinates in the transcript keep their meaning.
* **A dropped VM console reconnects by itself.** Proxmox closes it when a VM restarts or migrates. The connection is
  shared, so an open Proxmox console window stays connected.
* **`ssh` never prompts** (`BatchMode=yes`) and forwards nothing. An unknown host key is an error to fix once by hand.
* **agentd has no interactive shell.** The prompt, line editing, history and working directory live in `AgentdTerminal`;
  each command runs in the directory the last one ended in.

### 4.9 Live view

`LivePreview` (`server/preview.py`) runs per session and works only while someone watches. At most `preview_fps` times a
second (24), or `control_preview_fps` (30) while a person is in control, it takes a JPEG and sends it if it changed.

Computers with `live_preview = True` can be looked at while an action runs. The others share the session lock.

Macs and phones send H.264. `LiveVideo` (`computer/video.py`) decodes it on the server, and once the picture has stood
still for 0.3 seconds replaces it with one real screenshot: video is smooth, but only approximate. It stops ten seconds
after the last viewer leaves. The model never sees video frames, only screenshots.

## 5. The agent loop

### 5.1 One step, end to end

```mermaid
sequenceDiagram
    participant UI as Console
    participant L as AgentLoop
    participant G as Guardrails
    participant M as Model client
    participant C as Computer
    participant R as Recorder (SessionRunner)

    L->>L: checkpoint(consume=false) — pause point, budgets, cost
    L->>L: inject operator instructions / manual-action notes, prune old images
    L->>R: turn.started
    L->>M: create(system, messages, tools)
    M-->>L: ModelTurn(content, tool_uses, usage, latency)
    L->>R: model.called, assistant.text*
    alt no tool_use, stop_reason = max_tokens (≤ 2×)
        L-->>M: "your reply was cut off, continue" appended, next turn
    else no tool_use
        L->>R: session.ended(completed)
    else for each tool_use
        L->>L: checkpoint(consume=true) — "Step" spends exactly one action here
        L->>L: parse + scale coordinates / zoom region to physical pixels
        L->>R: action.proposed
        L->>G: evaluate(action, ctx{backend, isolated, step})
        G-->>L: allow | require_approval | block
        L->>R: guardrail.decision
        opt require_approval
            L->>R: approval.requested
            UI-->>L: approve / reject
            L->>R: approval.resolved
        end
        L->>L: stuck detection on (action, screen sha1)
        alt zoom (harness observation)
            L->>C: screenshot
            L->>L: crop region, upscale to the model display, frame(kind=zoom)
            L-->>M: tool_result(mapping note + magnified image)
        else
            L->>C: execute(action)  (key repeat unrolled, retry once after a health check)
            L->>C: settle: sleep settle_ms, screenshot until two hashes match
            L->>R: frame, action.executed(screen_changed, duration_ms)
            L-->>M: tool_result(text + screenshot) appended to messages
        end
    end
```

### 5.2 Context construction

* **System prompt** (`prompts.py`): capability block with the *model-space*
  display size, backend-specific notes (Chrome fills the screen → use `ctrl+l`;
  real GNOME desktop → never touch unrelated windows; SimOS layout), behavioural
  rules (narrate briefly, prefer keyboard, don't repeat a click that did
  nothing, zoom before acting on tiny text, never enter credentials unless the
  task provides them, don't claim success you can't see), and an optional
  `system_prompt_extra` from the task.
* **Tool definition**: the loop always hands the client the built-in
  `{"type": "computer_20250124", "name": "computer", "display_width_px",
  "display_height_px"}`. Each provider decides how that reaches the model —
  as-is with the `computer-use-2025-01-24` beta, as the newer
  `computer_toolset_20260801`, or as the equivalent JSON-schema function
  (`computer_tool_schema`) — see §5.10.
* **Messages**: first user turn = task text + initial screenshot. Each tool
  result carries the post-action screenshot (plus text such as the cursor
  position, an error, or a stuck nudge). Transcript validity is preserved even
  when a session ends mid-turn: every `tool_use` gets a paired `tool_result`.
* **Image pruning**: only the newest `screenshot_history` (default 3) images
  stay in context; older ones are replaced with a short text placeholder. This
  bounds token cost and keeps latency flat over long sessions.

### 5.3 Coordinate scaling

Claude works best under ~1.15 MP with a long edge ≤ 1568 px. `CoordinateScaler`
picks a model-space size (exact aspect-ratio targets such as 1280×960 →
1024×768, otherwise a proportional fit), downsizes screenshots before they are
sent, scales model coordinates **up** to physical pixels before execution, and
— the easy-to-miss half — scales `cursor_position` output **back down** into
model space so the model's mental coordinate system stays consistent. Telemetry
always stores physical coordinates; the UI maps them onto whatever frame size
it renders.

### 5.4 Settle detection

After a mutating action the loop sleeps `settle_ms` (350 ms) and then captures
until two consecutive frames have the same hash (up to `settle_checks` × 150
ms). Page loads and animations therefore cost a few hundred milliseconds
instead of a wasted turn; observations (`screenshot`, `wait`,
`cursor_position`) skip the wait.

### 5.5 Budgets and outcomes

Checked at every turn boundary: `max_steps` (also enforced mid-turn),
`max_turns`, `max_duration_s`, `max_cost_usd` (cost from the pricing table in
`events.py`, including cache read/write multipliers). Defaults come from
`COMPUTERUSE_DEFAULT_*`; a session may set its own at creation (`max_steps` up
to 5000, `max_turns` up to 10 000, `max_duration_s` up to 24 h) and the
operator can **raise or lower them while it runs** with the `budget` control:
the loop reads its `RunConfig` at every check, so the change applies at the
next boundary. A new `max_steps` must exceed the steps already taken (409
otherwise), and a session that has already ended cannot be extended. Each
change is recorded as `budget.changed` and the current limits travel in
`metadata.budget`, so the console shows "steps 37 / 40" and offers +20 / +100.
Every session ends with exactly one `Outcome`:

| Outcome | Meaning |
|---|---|
| `completed` | model ended its turn without tool use (its *claim* of success) |
| `max_steps` / `timeout` / `budget_exceeded` | a budget tripped |
| `stuck` | the same action on the same screen hash kept producing no change |
| `guardrail_blocked` | four consecutive blocked actions |
| `model_error` | API failure after retries (or non-retryable) |
| `computer_error` | backend failed and did not recover after a health check |
| `cancelled` | operator cancel |
| `internal_error` | harness bug — the traceback is in an `error` event |

### 5.6 Stuck detection

The loop keys each action on `(action JSON, screen sha1 before it)`. When the
same key repeats `stuck_threshold` times (default 3) the model receives one
nudge in the tool result ("you have performed X n times on an unchanged screen…
re-read the screenshot, try a different interaction, or explain why the task
cannot be completed") and a `stuck.nudged` event is emitted; at 2× the
threshold the session ends as `stuck`. Repeated `wait`s on an unchanged screen
count too — "waiting forever" is one of the most common real failure modes.

### 5.7 Resilience

* **Model**: every client retries rate limits, 5xx/529 overloads and
  connection errors with backoff (`model_max_retries`), records `retries` and
  latency per call, and raises `ModelError` otherwise. The Agent Platform client also
  *adapts* instead of failing: a 400 about the tool definition switches tool
  mode (builtin → toolset → JSON schema), a 400 about `cache_control` or
  thinking drops that feature, and a 404 marks the location dead and tries the
  next one (`global` first, then regional). Adaptations are logged as warnings
  and capped per call so a genuinely bad request still surfaces.
* **Truncated turns**: a turn that ends with `stop_reason=max_tokens` and no
  tool call is not a completion. The loop records a recoverable `error` event,
  appends a short "continue; keep reasoning brief" user turn and asks again, at
  most `MAX_TRUNCATED_TURNS` (2) times before accepting the text as final.
* **Computer**: a failed `execute` triggers a health check and one retry; a
  failed screenshot retries with backoff. If the computer is unhealthy the
  session ends as `computer_error` with the daemon's stderr tail attached.
* **Boot**: boot failures bypass the loop and are still recorded as a proper
  `session.ended(computer_error)` so the UI never shows a session stuck in
  `starting`.
* **Restart**: on startup the store marks any session left in a non-terminal
  status as `failed` with outcome `internal_error` and reason "server restarted
  mid-session", so metrics and the sessions list stay honest.

### 5.8 Guardrails

`GuardrailPolicy` is an ordered rule list; `BLOCK` wins over
`REQUIRE_APPROVAL` wins over `ALLOW`. Rules receive a `GuardrailContext`
(backend, task, step, `isolated`, recent actions):

| Rule | Trigger | Decision |
|---|---|---|
| `blocked_keys` | chords such as `ctrl+alt+Delete`, `ctrl+alt+BackSpace`, VT switches | block |
| `blocked_keys` (real screens) | `alt+F4`, `super+l`, `ctrl+q`, … **only when `isolated=False`**; Macs have a list of their own (`mac_blocked_keys`: lock, log out, force quit) | block |
| `domain_policy` | typed text that navigates (URLs, `www.`, bare `host.tld⏎`) to a blocked host or, if an allowlist exists, to a host outside it | block |
| `sensitive_text` | type length over `max_type_length` | block |
| `sensitive_text` (except in terminals) | destructive shell (`rm -rf`, `mkfs`, `dd if=`, `shutdown`, `git push --force`, `DROP TABLE`, `sudo`) | require approval |
| `sensitive_text` | card numbers, SSNs, `password=…`, `sk-…` API keys | require approval (§6.6 can change this) |
| `terminal_command` (terminals) | a command that would run now and looks risky (`rm -r`, `sudo`, `qm stop`, `zfs destroy`, `\| sh`, …), or every command with `approve = "all"` | require approval |
| `operation_permission` | the levels set on the Schedules page (§6.6) | allow, ask or block |

`terminal_command` judges the line that is on screen when Return is pressed, not what was typed. That covers history,
completion and commands typed in pieces. It catches accidents; it is not a sandbox.

Blocked actions return an error tool result that tells the model to choose a
different approach; approvals suspend the loop (`awaiting_approval`) until the
operator decides or `approval_timeout_s` elapses (then treated as rejected).
`auto_approve` exists for headless eval runs.

**Per-session tightening.** Tasks and API callers may pass
`guardrails: {allowed_domains, blocked_domains, blocked_keys, max_type_length}`.
`Orchestrator.make_policy` unions extra block lists, intersects an allowlist
with the global one (so a session can narrow but never widen it) and takes the
minimum type length. This is what makes guardrail negative-controls testable
inside an eval suite.

### 5.9 Operator controls

`SessionController` is shared between the loop and the API:

| Control | Semantics |
|---|---|
| `pause` | loop blocks at the next checkpoint; status `paused` |
| `step` | exactly **one action** executes, then it pauses again. The loop has two checkpoints per action (turn start, before each tool use); only the action-boundary checkpoint *consumes* the step allowance, so a step never stops before doing anything |
| `resume` | clears pause and allowance |
| `cancel` | raises `SessionCancelled` at the next checkpoint, resolves any pending approval as rejected, aborts a boot in progress |
| `approve` / `reject` | resolves the pending approval id |
| `instruct` | queues text that is injected into the next model call as "Operator guidance: …" and recorded as `user.instruction` |
| `budget` (`max_steps?`, `max_turns?`, `max_duration_s?`, `max_cost_usd?`) | rewrites the running session's limits in place (§5.5); 409 when nothing changes, when `max_steps` is not above the steps already taken, or when the session is no longer active |
| manual action (`POST /manual`) | allowed only while paused / awaiting approval: executes a raw action on the computer, captures a frame, records `manual.action`, and notes it so the next model call learns "while paused the operator did X; a fresh screenshot is attached". Typed text is recorded only as a character count |
| `take_control` | pauses the agent if needed and marks the session as operator-driven (`metadata.operator_control`); raw input is accepted as soon as the loop reaches its checkpoint |
| `release_control` (`resume: bool`) | lets go of a held mouse button, captures an `after_control` frame, records an `operator.control` event with a summary of the takeover, briefs the model with it, and optionally resumes. `resume`/`step` while in control release it first |

#### Operator control (live takeover)

```mermaid
sequenceDiagram
    participant UI as Console
    participant API as API / SessionRunner
    participant AL as AgentLoop
    participant PC as Computer
    UI->>API: POST control take_control
    API->>AL: controller.pause()
    API-->>UI: operator.control {state: taken, waiting_for_pause}
    AL-->>API: status paused (checkpoint reached)
    loop while the operator drives
        UI->>API: ws {type: input, action, id?}
        API->>PC: execute(action) under the session lock
        API-->>UI: input_result (ids and failures only)
        API-->>UI: preview frames at control_preview_fps
    end
    UI->>API: POST control release_control {resume}
    API->>PC: left_mouse_up if held, screenshot
    API-->>UI: frame {kind: after_control}, operator.control {state: released, summary}
    API->>AL: note_manual_action(summary), resume()?
```

* **State lives server-side** in `record.metadata["operator_control"]`, so every
  connected viewer agrees on who is driving, and it is cleared when the session
  ends for any reason.
* **Input channel.** The session websocket accepts `{"type": "input", "action":
  {...}, "id"?: n}`. `InputPump` executes discrete actions strictly in order,
  collapses pointer moves to the latest position, and merges consecutive `type`
  payloads, so a slow computer never builds a backlog of stale hovers. Replies
  (`input_result`) are sent for inputs that carry an `id` and for every failure.
  Nothing is persisted per input; `zoom`/`screenshot`/`cursor_position`/`wait`
  are refused as operator input.
* **Privacy.** `OperatorControl` keeps counts (clicks, typed characters, named
  key chords, scrolls, drags) and renders one summary at hand-back; keystroke
  content never reaches the event store or the model transcript.
* **Hand-back.** The `after_control` frame becomes the loop's `last_frame`, so
  the model's next turn sees exactly the screen the operator left, together with
  the summary ("while paused the operator did: manual control for 1m 12s (…)").
* **Console side.** `ScreenView` becomes a focusable input surface: pointer
  events are mapped to display coordinates (`toDisplayCoordinate`), left
  press/release becomes `left_mouse_down`/`left_mouse_up` (so drags and X11
  double-click timing work naturally), modified clicks are sent as one
  `left_click` with the modifier chord, wheel deltas are accumulated into
  `scroll` clicks, `keyAction` turns DOM keys into the harness' key vocabulary
  (`⌘`→`ctrl`), `ctrl+v` lets the browser raise `paste` so the operator's local
  clipboard is typed into the computer, and holding Esc releases control.

### 5.10 Model providers

The loop, the event store, replay and the console only ever see the **canonical
transcript**: Anthropic-style `messages` whose assistant content is `text` /
`thinking` / `tool_use(name="computer", input={"action": …})` blocks and whose
user content carries `tool_result` blocks with text and base64 PNG `image`
parts. Every provider translates to and from that shape inside `create()`, so a
recorded session replays identically regardless of which API produced it, and
metrics slice by `model` without caring about the route.

```mermaid
flowchart LR
    LOOP["AgentLoop<br/>canonical transcript"] --> CAT["ModelCatalog.resolve(id)"]
    CAT -- "claude-* + ANTHROPIC_API_KEY" --> ANTH["AnthropicModelClient<br/>Messages API, computer_20250124"]
    CAT -- "claude-* (no key) / agent-platform:" --> VTX["AgentPlatformModelClient<br/>rawPredict + ADC"]
    CAT -- "gemini-* / gemini:" --> GEM["GeminiModelClient<br/>generateContent"]
    CAT -- "local:" --> LOCAL["LocalModelClient<br/>chat completions, LM Studio"]
    CAT -- "antigravity: / MODEL_*" --> AG["AntigravityModelClient<br/>local Language Server, Connect-JSON"]
    AG --> JSONP["tool-less conversation<br/>JSON reply protocol → tool_use"]
    VTX -- "tool mode" --> MODES["builtin: computer_20250124 + beta header<br/>toolset: computer_toolset_20260801<br/>custom: computer_tool_schema"]
    GEM --> FN["functionDeclarations = computer_tool_schema<br/>contents: functionResponse → inlineData"]
```

**Why Agent Platform.** Where the public Anthropic API is unreachable, or no Anthropic
key exists, Agent Platform's Anthropic publisher endpoint with Application Default
Credentials (`POST …/publishers/anthropic/models/{model}:rawPredict`, body
`anthropic_version: vertex-2023-10-16`) serves the same Claude models.
`AdcTokenSource` loads ADC lazily, refreshes tokens off the event loop, and the
`gcloud` default project is deliberately ignored when it is a `cloudtop-*`
workstation project (those cannot host the AI APIs); `GOOGLE_CLOUD_PROJECT`
must name a project with publisher access.

**Catalog.** `ModelCatalog` probes credentials once at startup (ADC presence +
project(s), `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, reachability of an
Antigravity Language Server — which also yields its model list), honours the
`COMPUTERUSE_MODEL_PROVIDER` preference (`auto` / a hard pin / `none`), resolves
a model id to `(provider, bare id)` — explicit `agent-platform:` / `anthropic:` /
`gemini:` / `antigravity:` / `local:` prefixes win, and a bare `MODEL_*` enum routes to
Antigravity — and reports model ids with availability and a human reason. `GET /api/config`, `GET /api/models`, the console's model picker,
`computeruse doctor` / `computeruse models` and `POST /api/sessions` validation
all read the same catalog, so the UI can never offer a model the server would
refuse.

**Discovery (which ids are really callable).** Credentials say a provider is
reachable; they do not say which models it will serve. Probed 2026-10: the
Agent Platform publisher catalogue lists twelve Claude models, one project served two
of them (`claude-opus-5-5`, and `claude-sonnet-4-5` — which is no longer in
the catalogue), `claude-fable-*` answered 403 until publisher data-sharing is
enabled, everything else 404s, and a second project served `claude-sonnet-5`
only. A per-model GET 404s for served and unserved models alike, so there is no
cheap access check. `ModelDiscovery` therefore works in two phases:

```mermaid
flowchart LR
    L1["Agent Platform publisher catalogue (anthropic, google)"] --> U["candidates = listing ∪ suggested ∪ configured default, filtered to claude-* and text/vision gemini ≥ 2.5"]
    L2["Gemini models.list (API key)"] --> U
    L3["Anthropic /v1/models (API key)"] --> U
    U --> P["1-token probe per (model, project), concurrency 6"]
    P --> V["200/429 served · 400 reachable · 404 not served · 403 access denied · network error unverified"]
    V --> R["DiscoveryResult: newest/strongest first, first serving project kept"]
```

Discovery is asynchronous and never blocks startup: the app lifespan starts it
as a background task, `/api/models` is polled by the picker while it runs, and
`POST /api/models/refresh` forces a re-run (concurrent callers share one run;
results are cached for `model_discovery_max_age_s`). Until it lands, the
catalog serves the suggested ids with provider-level availability. Once it has,
`models()` lists discovered ids (available first, configured default first)
with `verified`, `source`, `project`, `version` and `stage`; `check()` refuses
an id discovery saw fail (✗ in the picker, 400 from `POST /api/sessions`)
while still allowing ids discovery never saw, so a brand-new build can be typed
in and validated by its first request; and `make()` orders the Agent Platform
client's projects so the serving one goes first. Listing failures are reported
per provider and the suggested ids are still probed. `probe` / `list` / `off`
modes trade verification for zero network calls.

**Multiple projects.** `GOOGLE_CLOUD_PROJECT` accepts a comma-separated list.
`AgentPlatformModelClient` then rotates over `(project, location)` targets,
location-major so every project's `global` endpoint is tried before any
regional fallback: a 404 marks one target dead, a 403 (project-scoped —
permission or data-sharing) marks all of that project's targets dead and falls
through to the next project, a 401 fails immediately because credentials are
shared. Billing follows the project in the request path, so the per-session
cost estimate is per model, not per project.

**Agent Platform tool modes.** Different Claude builds expose the computer tool
differently, and the API reports that only as a 400 on the request:

| Mode | Wire format | When |
|---|---|---|
| `builtin` | the loop's `computer_20250124` tool, beta flag as the `anthropic-beta` *header* (the body field is rejected on Agent Platform) | Claude 4.x (`claude-sonnet-4-5` verified) |
| `toolset` | `tools: [{"type": "computer_toolset_20260801"}]` — no name or display fields allowed. The API serves one tool per action and tags calls with `toolset_name: "computer"`; every `tool_result` must echo it | Claude 5.x (`claude-opus-5-5` verified) |
| `custom` | `computer_tool_schema(display)`: the same action vocabulary as a flat JSON-schema tool | any model; last resort |

`default_tool_mode` picks by major version (≥ 5 → toolset, any family name) and `_adapt`
walks the remaining modes on a tool-related 400. In toolset mode the canonical
`tool_use(computer, {action: left_click, …})` becomes a member call
`tool_use(left_click, {…}, toolset_name=computer)` on the way out and is folded
back on the way in, so the transcript stored for the session is identical to
what a builtin-mode session would store. `thinking` blocks returned by the
model are passed back verbatim (they carry signatures the API checks);
provider-private keys such as Gemini's `thought_signature` are stripped by
`sanitize_for_anthropic` before any Anthropic-shaped request.

**Gemini.** General Gemini models have no built-in computer tool, so the
`computer` function is declared from `computer_tool_schema` and the transcript
is translated part by part: user text/images → `text` / `inlineData`; assistant
text and `tool_use` → `text` / `functionCall` (echoing the `thoughtSignature`
Gemini 3 requires on the next request); `tool_result` → `functionResponse`
whose screenshot is attached as a following `inlineData` part. Within one user
turn all function responses come first, then their images, so the response
count always matches the previous turn's calls; consecutive same-role turns
(e.g. an operator nudge after a tool result) are merged, which Gemini requires.
Thought parts are dropped; `MAX_TOKENS` maps to `stop_reason=max_tokens` so the
loop's truncation recovery applies. The same client serves the Developer API
(`x-goog-api-key`) and Agent Platform (`publishers/google/models/*`, ADC) because the
bodies are identical. The dedicated `gemini-2.5-computer-use-preview` model
speaks a different action vocabulary and is not wired up.

**Open models.** `local.py` talks to LM Studio, or to any server with the OpenAI chat API, on your own hardware.
`GET /api/v1/models` tells it which models take pictures and tools, what context they have and which thinking levels they
know, so text-only models are shown as unavailable. Other servers only list names (`/v1/models`). The list is read at startup
and again on every discovery run, never probed: a request would load many gigabytes. What differs from the hosted models:

* **Positions.** The transcript holds pixels. Qwen 3 and later, like Gemini (`agent/gemini.py`), answer on a 0-1000 scale
  (`agent/coordinates.py`), so for those the prompt, the tool
  schema, earlier actions and the mapping note of a zoom are all rewritten to that scale on the way out, and actions are
  converted back on the way in. For a family it does not know, the client first asks the model to click a button in a test
  picture (`aim.py`), placed where the two readings are far apart, and remembers the answer while the server runs.
* **Loading.** A model that is not loaded is loaded through `POST /api/v1/models/load` with `local_model_context` tokens,
  because the default can be too small for screenshots. Nothing is ever unloaded.
* **Pictures** follow the `tool` messages in one `user` message, since `tool` messages hold only text. Thoughts are shown in
  the timeline and not sent back.
* **Replies.** Tool calls the server passed on as text (`<tool_call>`, Qwen's `<function=…>` form, or a bare JSON object) are
  still read, and small slips such as a box instead of a point are repaired. An empty reply is asked for again: taken as an
  answer, it would end the task as if it were done.

**Antigravity.** Google Antigravity's local **Language Server** (the process
behind its UI and IDE extensions, `localhost:5387` by default) offers whatever
models the installation is entitled to — including builds that are not on the
public APIs — over Connect RPC with JSON bodies, so `antigravity.py` talks to it
directly with `httpx`: no SDK, no subprocess. Detection scrapes the CSRF token
from the server's index page (or takes `ANTIGRAVITY_CSRF_TOKEN` /
`COMPUTERUSE_ANTIGRAVITY_CSRF_TOKEN`; the token is a secret and never leaves the
process) and calls `GetCascadeModelConfigData`, whose per-user list carries
entitlement, image support and remaining quota — so discovery *lists* these
models and never probes them (a probe would leave a conversation in the user's
history). Unknown ids are rejected by the catalog because the server would
silently accept them. A session maps onto **one conversation**: `StartCascade`
with a tool-less custom agent spec (our system prompt is the whole prompt, no
tools, command execution off — the model can only answer, never act on the
host), titled `computeruse · <task>` and archived at the end
(`COMPUTERUSE_ANTIGRAVITY_ARCHIVE`). The transcript is stateful on the server,
so each `create()` sends only the canonical messages appended since the last
call — the task, or the tool results with their screenshots as inline PNG
`media` — through `SendUserCascadeMessage` with `blocking: true`, then reads the
new planner steps (`GetCascadeTrajectorySteps`) for the reply, thinking, stop
reason and `modelUsage`. Because no tool is wired to the agent, the `computer`
tool rides on a **JSON reply protocol** appended to the system prompt: the
model answers with one `{"action": …}` object per turn (optionally preceded by
one sentence), a plain reply with no object is the final answer, and
`parse_reply` converts that back into canonical `text` / `tool_use` blocks so
the loop never sees the difference. Consequences: no function calling, so weak
models may drift from the protocol (an empty reply gets one nudge); the server
keeps every screenshot (`COMPUTERUSE_SCREENSHOT_HISTORY` does not apply, and
context grows per step until the server truncates); `STOP_REASON_MAX_TOKENS`
maps to `max_tokens`; usage is recorded but no USD cost is attributed (quota,
not billing); and it only works on a machine where a Language Server runs.

**Toolset-era actions in the harness.** The toolset exposes two things the
2025 tool did not, and both are handled generically so every provider gets
them:

* `zoom(region=[x0, y0, x1, y1])` is a *pure observation answered by the loop*
  (`HARNESS_KINDS`): it scales the region to physical pixels like any
  coordinate, clamps it to the screen, crops a fresh capture, upscales so the
  longest edge fits the model display, saves a `frame(kind=zoom)` for the
  timeline, and returns the image with a note giving the model-space region and
  the per-axis mapping formula — because pixel coordinates inside a zoomed
  image are not screen coordinates. Regions under 4 px after clamping become a
  tool error rather than a crash. Zoom never reaches the backend, so it works
  on every computer and never counts as a mutating action for stuck detection.
* `key(text, repeat=N)` is unrolled into `N` single presses by
  `_execute_with_retry`; the first failure stops the batch and the recorded
  `action.executed` carries the summed duration and the `press X ×N`
  description.

**Cost.** `estimate_cost_usd` matches the longest known price prefix after
stripping any provider prefix (`antigravity:*` is always `None`: quota, not
billing; so is `local:*`). Prices for Opus 5.5 and the Gemini 3.x family
are marked as assumptions in `telemetry/events.py`; `COMPUTERUSE_PRICING_OVERRIDES`
replaces them without a code change, and the per-session `cost_usd` budget uses
whatever the table says.

## 6. Sessions and orchestration

### 6.1 Lifecycle

```mermaid
stateDiagram-v2
    [*] --> created: POST /api/sessions
    created --> starting: runner task scheduled
    starting --> running: computer.start() ok, session.started
    starting --> paused: start_paused
    starting --> failed: boot error → session.ended(computer_error)
    running --> paused: pause / step
    paused --> running: resume / step
    running --> awaiting_approval: approval.requested
    awaiting_approval --> running: approve / reject / timeout
    running --> completed: outcome completed
    running --> failed: any other outcome
    running --> cancelled: cancel
    paused --> cancelled: cancel
    awaiting_approval --> cancelled: cancel
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

Status is **derived from events** in `SessionRunner` (`STATUS_AFTER`, `_apply`), never set ad hoc:
`session.started` → running/paused, `approval.requested` →
awaiting_approval, `session.ended` → completed/failed/cancelled by outcome.
That keeps the DB, the WebSocket snapshots and the UI consistent by
construction.

### 6.2 `SessionRunner`

Per session it:

* creates the computer (not started), model client, `RunConfig` (global
  defaults + per-session overrides; the simulated backend gets zero settle
  time) and policy;
* runs `computer.start()` → `AgentLoop.run()` → optional verifier, inside one
  asyncio task, with a `finally` that stops the computer (bounded by 30 s),
  closes the session's bus channel and schedules the runner's removal after
  two minutes so late WebSocket joins still get fast history;
* implements the loop's `Recorder` protocol: `emit()` assigns a monotonically
  increasing `seq`, applies the event to the `SessionRecord`, persists both
  (except `preview`) and publishes to the bus; `save_frame()` writes the PNG
  under `data/sessions/<id>/frames/<seq>.png` off the event loop;
* runs a **live preview** (`LivePreview`): while anyone is subscribed to the session it fetches
  a JPEG (`/frame.jpg` for daemon-backed computers, re-encoded PNG otherwise)
  at `preview_fps`, de-duplicates by hash and publishes transient `preview`
  events. Previews are never persisted — the authoritative frames are the PNGs
  captured by the loop.

The orchestrator also rejects a second concurrent session on the same real
screen (§2.1) and validates backend availability before creating anything.

### 6.3 Agent flows (`computeruse/flows/`)

A **flow** is a small directed graph — edited on the console's Agents tab,
run by the server — that wires several agents together: computer agents (each
task is an ordinary session through the orchestrator), tool-less Antigravity
model agents with a role, critics, joins, journals and outputs. `spec.py` is
the single source of truth for node types (the editor draws its palette, ports
and settings forms from `GET /api/flows/catalog`), and `validate_flow` checks
every document the API saves: unknown types or ports, self-wires, duplicate
wires, and mismatched port types — a wire joins `text` to `text` or `screen`
to `screen`, nothing else. The *iterative loop* template, for example:

```mermaid
flowchart LR
    G["Goal"] -- task --> D["Director (model agent)"]
    D -- task --> W["Worker (computer agent)"]
    W -- result --> C["Critic"]
    W -. screen .-> C
    G -. task .-> C
    C -- pass --> O["Output"]
    C -- revise --> D
    G --> J["Journal"]
    D --> J
    C -- revise --> J
    J -. journal .-> D
```

(dotted: into a context-only input)

**Signals and the bus.** Every node in a run gets a runtime with an inbox.
`FlowRunner.emit()` routes a `Signal` — one envelope for every node type:
`kind`, `text`, an optional frame reference, the source, a hop count, `meta` —
from an output port to every wired input. An input is either a **trigger**:
the message is queued and the runtime handles its queue one message at a time;
or a **latch**: the latest message from each wired source is kept and folded
into the node's next turn as context (*"Context from the rest of the team"* in
a computer agent's task, a `[Context]` block for a model agent, `[Goal and
context]` for a critic; a latched screen is attached as an image for
image-capable models). Latches are what let a journal feed every agent without
waking them, and let a critic see the worker's final screen: a computer agent
emits `screen` before `result`, so the screenshot is latched by the time the
report triggers the critic. A muted node never starts and drops whatever is
sent to it (the run log records the drop).

**Runtimes.** *Goal* emits its text when the run starts (journals start first,
so the goal lands after their seed). *Computer agent* runs one session per
task — `tags=["flow"]`, `metadata.flow` with the flow, run and node ids, the
node's step budget and extra instructions — and waits for it while a watcher
mirrors steps and the latest frame onto the card every second; then it emits
the final screen and a result (the agent's final message, or why it stopped).
Sessions on the live desktop queue on a lock instead of failing. *Model agent*
keeps one Antigravity conversation per node (`memory: keep`) or starts one per
message (`fresh`), with the role's instructions as its system prompt.
*Critic* is a model agent with a fixed judging prompt plus the rubric; it reads
`VERDICT: PASS|REVISE` leniently (anything not clearly a pass is a revise),
emits the work on `pass` or feedback (the critic's reasons and the judged work) on
`revise`, and after `max_rounds` verdicts passes the last work on, marked
`max_rounds` — the stop-hook that bounds a loop. *Join* buffers one message per
unmuted incoming wire and sends them on together. *Journal* appends each message
to `journal-<node>.md` in the run's directory and re-emits the journal (its
last 8,000 characters). *Output* records the result and its verdict.

**Ending a run.** A busy counter tracks queued and in-flight trigger messages.
A run is **completed** as soon as every unmuted output has a result (a flow
without outputs completes when it goes idle) — unless a result is work a critic
gave up on at its max rounds, which makes the run **incomplete**, as does going
idle with an output still empty; **failed** when it goes idle with a node in error,
or at once when an agent would exceed the run's agent-call budget
(`settings.max_agent_calls`, default 24 — every session and every model turn
counts); **cancelled** by the user, by deleting the flow or by server shutdown.
A message that has crossed 64 wires is dropped, so a loop with no agent in it
cannot spin. Finishing stops work in flight first (sessions are cancelled,
model turns get `CancelCascadeInvocation`) and only then cancels the node tasks,
drains journals so their files hold every delivered message, archives the run's
Antigravity conversations (unless `antigravity_archive=false`) and writes
`data/flow_runs/<run>/run.json` — also written at start, so a run still marked
running when the server comes back is marked **interrupted**.

**Service.** `FlowService` owns the documents (`data/flows/<id>.json`, atomic
writes); refuses a run that cannot work before anything starts, naming the
node (no goal or an empty one, model agents without a reachable Antigravity or
with an exhausted quota, an unavailable computer or model, an unknown demo
script); allows one run per flow and four at a time; keeps finished runs in
memory for ten minutes; and serves `wait(after, wait_s)`, a long-poll on the
run's version counter that the editor uses the way the chat panel does.

### 6.4 Outside agents (`agent/external.py`, `server/external.py`, `server/mcp.py`)

An agent elsewhere can take the model's place. `ExternalModelClient` is a `ModelClient` whose `create()` hands the newest
content (screenshot, result, notes from a person) to a queue and waits for the agent's next action instead of calling an API.
Nothing else in the loop knows the difference, which is the point: guardrails, approvals, budgets, stuck detection and the
recording cannot be bypassed this way.

`ExternalAgents` turns that into request and answer. Each call answers within 25 seconds, because proxies and MCP clients give
up at 30 (the Antigravity SDK's default) to 60. If a person still has to approve, the answer says so and the agent asks
again with `computer_wait`. Stopping the session wakes a waiting `create()`; ten minutes of silence ends it.

What an agent must know is in the tools' descriptions, not only in the MCP `instructions`: Antigravity does not pass those on.
It also replaces pictures in tool results with file paths and adds arguments of its own to every call, which are ignored.

### 6.5 Chats with the agent (`server/threads.py`)

A chat (`Thread`) belongs to one computer and one model, and is stored in SQLite.

```mermaid
flowchart LR
    MSG["Message"] --> Q{"Is a task running<br/>in this chat?"}
    Q -- yes --> STEER["instruct: steers it<br/>at the next turn"]
    Q -- no --> CTX["build_context:<br/>notes + last 12 turns"] --> NEW["New session"]
    NEW --> REPLY["Reply"] --> NOTE["remember tags become notes<br/>and are hidden"]
    STEER -. "too late: the task had finished" .-> CTX
```

* **Context.** The new session gets the last 12 exchanges, each side cut to 1,500 characters, and the chat's notes through
  `system_prompt_extra`. Screenshots and steps of earlier sessions are not repeated.
* **Memory.** At most 60 notes of 300 characters. The agent adds one with `<remember>…</remember>`, which needs no tool
  and so works with every model. Nothing passes from one chat to another.
* **Notes are background, not instructions.** The prompt says so, and tells the model never to save passwords or
  instructions it reads on a screen.

### 6.6 Schedules and permissions (`computeruse/schedules/`)

A `Schedule` has a plan (the text to act on), a trigger and a target: an Antigravity prompt, a session or a flow. Each is a
JSON file. `ScheduleService` checks them every 15 seconds and starts what is due.

* **Time** is the server's local time. The 31st means the last day in shorter months.
* **No overlap.** A schedule whose last run is still going is skipped.
* **After downtime**, a schedule whose time passed runs once, soon after the start; missed runs do not pile up.
* **Time limits.** A session or flow runs until its own limits end it. An Antigravity prompt gets 15 minutes.
* **Conditions.** The model gets the condition together with the task (in a session, through the system prompt), checks it
  first and answers `Condition not met: …` if it is not true. Such a run counts as completed and is not marked unread. It is
  the model's judgement, not a rule, and a scripted demo ignores it.
* **Interrupted runs** end as failed, when the server shuts down or at the next start. They are not repeated, because the
  task may be half done; the schedule goes on at its next time.
* **Results** (`ScheduleRun`) link to the chat, session or flow run, and mark the schedule unread.

The same package holds the **per-operation permissions** (`permissions.json`, `GET/PUT /api/permissions`), each *allow*,
*ask* or *never*. Every one of them is enforced, and a test fails if a new one is not:

| Enforced by | Operations |
|---|---|
| `OperationPermissionRule`, before each action | `input::pointer_click`, `input::pointer_drag`, `input::keyboard_type`, `input::keyboard_shortcuts`, `browser::navigate_url` (typed addresses), `browser::fill_forms` (the `browser` computer only) |
| `TerminalCommands`, when a command would run | `system::terminal_commands` (every command), `system::destructive_actions` (risky ones) |
| `SensitiveText`, before typing | `system::sensitive_text`, `system::destructive_actions` |
| `ScheduleService`, before a run | `automation::scheduled_chat`, `automation::scheduled_sessions`, `automation::scheduled_flows` |
| `SessionRunner`, before a person or the assistant acts | `automation::operator_takeover` |

The `automation::` ones can only be allowed or never allowed. Guardrails read the levels when a session is created, the
others at the moment they apply. `approve = "all"` in `machines.toml` still asks before every command on that machine.

There is no switch for submitting forms or for downloads: on a screenshot, those are clicks like any other.

`permissions.json` has a version since the `system::` levels and takeover took effect. In an older file those were shown
but ignored, so only a chosen *never* is kept. The old default *never* for destructive commands becomes *ask*, which is what
it did in practice.

### 6.7 The assistant panel (`server/chat.py`)

Not to be confused with chats (§6.5): the assistant is a conversation *about* the agent with an Antigravity model. It has no
tools. It acts by writing JSON blocks that `chat_controls.py` finds in its reply: computer actions, session controls,
`start_session` and `create_schedule`. The results and a new screenshot go back to it, for at most four rounds per message.
`session_context.py` puts a session's timeline into words for it.

It lives in server memory (at most 50 conversations) and needs a running Antigravity.

## 7. Telemetry

### 7.1 Event schema

Every event is `{session_id, seq, ts, type, data}`. The important payloads:

| Type | Key fields |
|---|---|
| `session.started` | task, backend, model, display (physical), model_display, config, live_view_url |
| `turn.started` | turn, step; also `phase: "booting computer"` (seq 0) and `phase: "eval_check"` with `passed`/`detail` |
| `model.called` | turn, latency_ms, retries, stop_reason, usage, model, n_tool_uses, **content** (full assistant blocks, used by replay), cumulative_cost_usd |
| `assistant.text` / `assistant.thinking` | turn, text |
| `memory.saved` | text: a note the agent kept for its chat |
| `action.proposed` | step, turn, tool_use_id, kind, action (physical), model_input (as sent by the model), description, coordinates |
| `guardrail.decision` | step, decision, rule, reason |
| `approval.requested` / `approval.resolved` | approval_id, kind, description, rule, reason / approved |
| `frame` | seq, url, width, height, sha1, kind (`initial`, `after_action`, `manual`, `after_manual`, `after_control`), step |
| `action.executed` | step, kind, ok, error, output, duration_ms, total_ms, description, coordinates, frame_seq, **screen_changed**, blocked, rejected |
| `stuck.nudged` | step, repeats, description |
| `session.paused` / `session.resumed` | step, turn |
| `budget.changed` | changes (the fields set), before, budget (all four limits after the change), steps, turns |
| `user.instruction` / `manual.action` | text / description, kind, ok, coordinates |
| `operator.control` | state (`taken` with status, waiting_for_pause / `released` with duration_s, clicks, typed_chars, keys, scrolls, drags, errors, inputs, summary, resumed) — never keystroke content |
| `error` | where (`boot`, `computer`, `model`, `loop`), message, traceback |
| `session.ended` | outcome, reason, final_text, steps, turns, duration_ms, usage, cost_usd |
| `preview` | jpeg_b64 — transient, bus only |

### 7.2 Storage

Everything is under `data_dir` (default `data/`, not in git):

| Path | Holds | Written by |
|---|---|---|
| `computeruse.sqlite3` | `sessions`, `events`, `eval_runs`, `threads` | `telemetry/store.py` |
| `sessions/<id>/frames/<seq>.png` | the screenshots of a session | `telemetry/store.py` |
| `flows/<id>.json`, `flow_runs/<run>/` | flows; run records and journals | `flows/store.py` |
| `schedules/<id>.json`, `schedule_runs/<run>.json` | schedules and their runs | `schedules/store.py` |
| `permissions.json` | per-operation permissions | `schedules/store.py` |
| `chrome-profile/` | cookies and logins of the browser computer | Chrome |
| `access_token` | the shared access token | `server/access.py` |

To back up a server, stop it and copy this directory, `machines.toml` and `.env`. All three hold secrets. Nothing is
deleted automatically, so frames grow without limit.

SQLite runs in WAL mode, indexed by creation time, eval run and event type. Writes are synchronous and
small; frames are the only large objects and are written in a thread. The
store is also what `ReplayModelClient` reads: `replay:<session_id>` re-issues
the recorded `model.called` content turn by turn, so a harness bug seen in
production can be reproduced locally with zero model calls.

### 7.3 Event bus and WebSocket protocol

`EventBus` holds bounded queues per session plus global subscribers. The
session socket `WS /api/sessions/{id}/ws`:

1. subscribes **before** loading history (no gap), then sends
   `{"type":"history","session":…,"events":[…]}`;
2. streams `{"type":"event","event":…}` — with a `session` snapshot attached
   whenever the event changes status — de-duplicated by `seq` against history;
3. sends `{"type":"heartbeat","session":…}` periodically so clients can detect
   stalls;
4. sends `{"type":"end","session":…}` when the session is terminal and closes.

Client → server messages on the session socket: `{"type":"ping"}` (answered
with `pong`) and, while the operator holds control, `{"type":"input","action":
{…},"id"?:n}` — a raw computer action executed through `InputPump` (§5.9).
Replies are `{"type":"input_result","id","action","ok","error"}`, sent for
inputs that carry an `id` and for every failure (including malformed messages
and a full queue). Events of type `operator.control` carry a session snapshot
like status changes do, since they flip `metadata.operator_control`.

`WS /api/events/ws` is the global feed used by the sessions list: every event
except `preview` and `frame`, with its payload stripped, plus the session snapshot.

**Slow clients never slow the agent.** A client with three pictures waiting gets
no more until it catches up, and a full queue drops its oldest item. Events are in
the database, so a client that reconnects gets the whole history.

## 8. API surface

All under `/api` (interactive docs at `/api/docs`):

| Endpoint | Purpose |
|---|---|
| `GET health`, `GET config`, `GET backends`, `GET demo-tasks` | capabilities for the UI/CLI. `config` carries the model catalog: default `model`, `models[]` (id, label, provider, available, reason, tool, verified, source, project, version, stage), `model_access` (per-provider status, detected projects, preference) and `models_discovery` (mode, status, refreshed_at, errors); plus `browser_profile` (mode, path, exists, in_use, size_mb, last_used) and `control_preview_fps` |
| `GET models`, `POST models/refresh` | the picker's live list: `{models[], default, discovery}`. `GET` is cheap and polled while discovery runs; `POST` re-lists the provider catalogues and re-probes every (model, project) before answering |
| `POST sessions` | `{task, backend?, model?, overrides?, script?, demo_task?, tags, backend_options, guardrails?, start_paused}` → 201 session; 400 on unknown backend / unknown or unavailable model (with the catalog's reason) / missing script / bad `backend_options.profile` (`persistent` or `ephemeral`) |
| `GET sessions?limit&offset&backend&status&eval_run_id&since_s` | list |
| `GET sessions/{id}?include_events`, `GET sessions/{id}/events?after&types` | detail / event log |
| `GET sessions/{id}/frames/{seq}.png` | persisted frame |
| `POST sessions/{id}/control` | `{command: pause\|resume\|step\|cancel\|approve\|reject\|instruct\|take_control\|release_control\|budget, approval_id?, text?, resume?, max_steps?, max_turns?, max_duration_s?, max_cost_usd?}` → `{ok, status, control}` (`control` is the takeover snapshot while the operator drives); 409 when the session is not active, the command does not apply, or a `budget` change is empty / would not exceed the steps already taken |
| `POST sessions/{id}/manual` | raw action while paused; 409 otherwise. Typed text is described as "type N characters" |
| `WS sessions/{id}/ws`, `WS events/ws` | streams (§7.3) |
| `GET metrics/summary?since_s&backend&include_evals`, `GET metrics/timeseries?days`, `GET metrics/readout` | product metrics |
| `GET evals/suites`, `POST evals/run` (202, background), `GET evals/runs`, `GET evals/runs/{id}` | eval harness |
| `GET/POST threads`, `GET/PATCH/DELETE threads/{id}` | chats with the agent: `{id, title, backend, model, memory[], status, last_session_id}`, with `sessions[]` when read singly |
| `POST threads/{id}/messages` | `{text, overrides?, script?}` → 202 `{session_id, started, thread}`; `started` is false when the message went to the running session. Follow it on that session's socket |
| `POST threads/{id}/memory`, `DELETE threads/{id}/memory/{note}` | the chat's notes |
| `POST mcp` | Model Context Protocol for outside agents: `initialize`, `ping`, `tools/list`, `tools/call` as JSON-RPC, stateless. Only `application/json`, so that a web page cannot reach it unasked |
| `GET chat` | assistant panel capabilities: `{available, reason, default_model, models[] (id, label, supports_images, available, reason), chats[]}`; `available` is false without a reachable Antigravity Language Server |
| `POST chat` | `{model?, title?}` → 201 chat (nothing is sent to Antigravity until the first message); 503 when chat is unavailable, 400 on an unknown model |
| `GET chat/{id}?wait_s` | the chat with its messages; `wait_s` (≤ 30) long-polls while a reply is pending and returns early when it lands |
| `POST chat/{id}/messages` | `{text, model?, session_id?, screenshot}` → 202 `{user_message, message (pending), chat}`; the reply is generated in the background. `model` switches the planner for this and later turns; `session_id` appends that session's timeline entries the chat has not seen yet (plus the latest frame as inline PNG unless `screenshot=false` or the model is text-only) — the attached range is recorded on the user message as `context`. 409 while the previous reply is pending, 404 unknown chat/session, 400 bad model / empty text |
| `POST chat/{id}/cancel` | stop the pending reply (`CancelCascadeInvocation`, then the local task); the assistant message ends with `error: "cancelled"` |
| `DELETE chat/{id}` | forget the chat; its Antigravity conversation is archived (unless `antigravity_archive=false`) |
| `GET flows/catalog` | the flow editor's vocabulary: `node_types[]` (ports with `type` and `trigger`, config fields with defaults), `port_types`, model-agent `roles[]`, `templates[]`, `antigravity` (available, reason, models), limits |
| `GET flows`, `POST flows` | flows, newest first, each with its latest run / create `{name?, template?, nodes?, edges?, settings?}` → 201; 404 unknown template, 400 invalid graph (the message names the node or wire) |
| `GET flows/{id}`, `PUT flows/{id}`, `DELETE flows/{id}` | read / replace the whole document (validated; `created_at` and `template` are kept) / delete (a live run is cancelled first) |
| `POST flows/{id}/runs`, `GET flows/{id}/runs` | `{goal?}` (replaces every goal's text for this run) → 202 run; 400 from preflight, 409 when the flow is already running, 429 when four runs are active / recent runs |
| `GET flow-runs/{id}?after&wait_s`, `POST flow-runs/{id}/cancel` | the run — status and reason, agent calls used, per-node state, message log, results; `wait_s` (≤ 30) long-polls until its `version` exceeds `after` or the run ends / stop it |
| `GET schedules/catalog` | starters, permissions, flows and Antigravity status for the editor |
| `GET schedules?status`, `POST schedules`, `GET/PUT/DELETE schedules/{id}` | schedules (§6.6); a single one comes with its last 25 runs |
| `POST schedules/{id}/status`, `POST schedules/{id}/read` | `{status: active\|paused\|completed}` / clear the unread mark |
| `POST schedules/{id}/run?wait` | run it now → 202 `{run, schedule}` |
| `GET permissions`, `PUT permissions` | the levels by category / `{updates?, category_id? + level?, reset?}` |

Errors are `{"detail": "…"}` in words a person can act on. The interface is not versioned: both clients live in this
repository and change with it.

**MCP tools** (`POST /api/mcp`): `computer_list`, `computer_open`, `computer_act`, `computer_wait`, `computer_close`. See §6.4.

## 9. Web console

A Vite + React + TypeScript single-page app served by FastAPI from `web/dist`
(with a dev proxy on :5173). It has no state of its own beyond what the API
streams. A live frame arrives up to 30 times a second, so everything beside the screen that can grow long (`TimelineView`,
the chat's `Activity`) is memoised and is not drawn again for it.

* **Sessions page** — new-session form (Claude / scripted demo / replay modes,
  computer picker that groups your machines, the server's computers and the
  unavailable ones with their reasons; under Options the browser-profile picker with the shared profile's
  status, budgets, allowed domains, start paused, auto-approve), a
  **Open a browser to sign in** action (paused browser session on the
  persistent profile, opened with `?control=1` so the operator lands directly
  in control), **Control the desktop** (the same on this host's live desktop) and a live list driven by the global WebSocket, which stays beside the open session.
* **Session page** — the core surface:
  * `useSessionStream` opens the session socket, merges history + live events,
    keeps the latest preview JPEG, reconnects with backoff and falls back to
    REST polling every 15 s if the socket is unhealthy; `sendInput` pushes
    operator input down the same socket and surfaces `input_result` failures.
  * `buildTimeline(events)` folds the flat event log into turns → steps (with
    their proposed action, guardrail verdict, approval, execution result,
    before/after frame refs, stuck markers), notes (instructions, manual
    actions, take/hand-back of control with its summary, errors), the pending
    approval and the final text.
  * `ScreenView` renders either the live preview (when following) or a
    persisted frame, with SVG overlays scaled from physical coordinates: click
    rings, drag paths, scroll arrows, typed-text/key labels. The
    **Before / After** toggle shows the frame the model *looked at* when it
    chose the action versus the frame *after* it — the single most useful view
    when diagnosing a mis-click. ←/→/Esc and a range scrubber move through
    steps; the selection is mirrored to `?step=N` so a step can be linked in a
    bug report.
  * While the operator holds control (§5.9) the same `ScreenView` is a live
    input surface — mouse, wheel and keyboard are forwarded, a banner shows the
    state, and holding Esc hands back; the quick *type*/*key* pad stays
    available for pasting tokens.
  * `Controls` shows pause/step/resume/cancel, **Take control** /
    **Hand back to the agent** / **Stay paused**, the approval banner with the rule
    and reason, and the instruction box.
* **Workspaces** (`Workspace`, `ScreenPane`): the frame Chats and Sessions share. `Workspace` owns the two panels (width and
  visibility, kept per page in `localStorage`); `ScreenPane` owns everything about the computer itself: pause, take control, stop,
  the live screen or a recorded step, and the status bar.
* **Chats** (`ChatsPage`): list, conversation and screen over `/api/threads` and the session socket. Only the
  newest session streams; earlier ones load their events when opened.
* **Assistant panel** (`ChatPanel`, toggled from the sidebar on every page, state in
  `localStorage`) — a conversation with an Antigravity model through
  `/api/chat`. The chat can answer questions, supervise the running agent, and
  **control computer use directly** on the user's behalf:
  * *Direct computer actions* (`click`, `left_click`, `right_click`, `double_click`,
    `type`, `key`, `scroll`, `drag`, `wait`, `screenshot`) on the active session's
    computer. If the agent is running, the chat automatically pauses it before
    executing manual actions, takes an updated screenshot, feeds the result back
    to the conversation, and lets the model inspect the screen.
  * *Session controls* (`pause`, `resume`, `step`, `cancel`, `instruct`, `budget`,
    `approve`, `reject`, `take_control`, `release_control`).
  * *Session launch* (`start_session` with task description, backend, and budget).
  Executed actions are reported with status pills (`done` / `failed`) and session
  links directly in the message bubble.
  Send is non-blocking: the panel appends the user message and a pending assistant
  bubble, then long-polls `GET chat/{id}?wait_s=20` until the reply lands. On a
  session page, *Share session* sends `session_id` with each message so the server
  attaches the unseen part of the timeline and the latest screenshot; the user bubble
  shows a tag with what was attached. The model picker switches models per message,
  *Stop* cancels, *Recent* lists this server run's chats. Replies are rendered by
  `lib/markdown.tsx`, a small renderer that emits React elements only (never raw HTML)
  and links only `http(s)` URLs.
* **Agents page** (`/agents`, `/agents/<flow>`) — the flow editor (§6.3),
  built without a graph library in three layers: `flow/graph.ts` holds the
  geometry (fixed card width, header and port-row heights, so wires and
  hit-testing never measure the DOM) and pure, immutable edits on a flow
  document (add, duplicate, move, remove, connect with type checking);
  `FlowCanvas` turns pointer input into those edits; the page owns the document
  and autosaves it 600 ms after the last edit (flushed with a `keepalive`
  request when the tab closes). The canvas is one transformed layer (pan/zoom
  around the pointer, native non-passive wheel listener) holding an SVG of
  cubic wires under absolutely positioned node cards; a single pair of window
  pointer listeners drives panning, moving (snapped to an 8 px grid) and
  wiring. While a wire is dragged, a `data-connect-*` attribute on the canvas
  lets CSS dim every port it cannot land on; dropping on a card picks its first
  compatible port, and a refused wire says why in a toast. Palette items are
  HTML5 drag sources carrying the node type under a private MIME type; a drop
  converts the pointer to graph coordinates. Backward wires (loops) swing out
  past both ends and arc over the cards in between when they stay on one row.
  The inspector edits the selection from the catalog's field specs (picking a
  role replaces the instructions unless they were edited), shows the selected
  node's latest input and output, and lists the run log. During a run the
  page long-polls `GET flow-runs/{id}?after=<version>&wait_s=20`; cards show
  status, the session link and live thumbnail, replies, verdicts and journal
  entries, wires that carried a message brighten, and a fresh message briefly
  pulses its wire (opacity only).
* **Metrics page** — the summary (§10) with backend/window filters and a daily
  success-rate series.
* **Evals page** — suites with their tasks and verifiers, run controls, run
  history and per-task results linking back to sessions.
* **Shell and styling** — built on the **Craft Design System** (`web/public/vendor/craft-ds/`,
  v0.17.0, hash-pinned in `craft-ds.json` and documented in `docs/DESIGN.md` and
  `docs/DECISIONS.md`) with one project stylesheet (`web/src/styles/`, no
  third-party UI or animation libraries). `web/index.html` loads `craft-ds.css`,
  `tokens-data.js`, `icons.js`, and `craft-ds.js`, and `web/src/lib/appearance.ts`
  synchronises live switching across all **14 themes** (spanning the **Pro
  Spectrum**, **Studio**, and **Classic 3D bevel** grammars), **4 UI font scales**
  (`tiny`, `small`, `medium`, `large` via `--craft-font-scale`), and `?theme=` /
  `?font=` query parameters while hydrating `[data-craft-icon]` SVG icons on React
  renders. The shell is a sticky left chrome dock (`--craft-chrome`: brand, icon
  nav, Assistant toggle, and Settings with the theme, text size and server status) next to the workspace
  column; below 900 px the same element lays out as a `52px` top bar and
  `--topbar-h` grows so sticky offsets (screen card, chat panel, schedule side
  pane, timeline height) follow. The content column is a CSS size container
  (`main`), so the session page's two-column layout, the schedule side-pane
  editor, the flow workspace, and the metrics grid collapse on the width they
  actually have rather than on the viewport. Every colour, radius, font family,
  and shadow in `web/src/styles/` derives from `--craft-*` tokens (`0` raw
  literals, enforced by `craft-ds probe --strict`): dark themes map semantic
  statuses and port/node tints onto `--craft-label-*`, light themes
  (`[data-craft-dark="false"]`) switch to `--craft-label-*-eye` and
  `--craft-text-dim` for WCAG AA contrast (`--craft-text-faint` is reserved for
  placeholders), and Classic (`[data-craft-bevel="true"]`) renders square raised
  and sunken 3D bevels with `--craft-accent` navy indicators. Grammar flags drive
  component geometry automatically across themes: Pro Spectrum renders pill
  buttons, top-bar tab strips, `14px` checkboxes (`.craft-toggle.is-adaptive`),
  and trailing label colons (`.craft-pro-colon`); Studio renders rounded cards,
  pill tabs, `30×17px` switches, and round badges; Classic renders `0px` corners
  and bevelled surfaces. Motion stays sparse and follows strict rules: only
  `transform`/`opacity` are animated; entrances use `--ease-out` and stay ≤ 250 ms
  (press feedback 160 ms); live additions — timeline blocks, chat bubbles, toasts,
  approval/control banners, chat and schedule side panes — ease in via
  `@starting-style` transitions so repeated triggers retarget cleanly. Keyboard
  navigation (←/→ step scrubbing, Esc) never animates; hover styles sit inside
  `(hover: hover) and (pointer: fine)`; and `prefers-reduced-motion` preserves
  opacity fades while dropping every translate/scale.

### 9.1 iPhone app (`ios/`)

A SwiftUI client for iOS 17 and later over the same API, with no server code of its own. It covers chats, tasks, approvals,
live control and schedules. Flows, evals, metrics, the assistant and permissions are only in the web console.

| Part | Does |
|---|---|
| `Core/ServerProfile`, `AppModel` | paired servers and the active one; keeps a path in front of the server, such as `/computer` on an agentd node |
| `Core/APIClient` | HTTP and WebSocket with a bearer token; refuses redirects, so the token never reaches another host |
| `Core/SessionStream` | one session: history, live events, pictures; sends input in order over the same socket; reconnects with backoff |
| `Core/SessionFeed`, `ChatModel` | the live task list; one chat and the session it is working on |
| `Core/Timeline`, `InputMapper` | the Swift counterparts of `web/src/lib/timeline.ts` and `input.ts` |
| `Core/Keychain` | servers and tokens on this device only; saved sign-ins that the keychain opens only with Face ID, Touch ID or the passcode |
| `Remote/` | touch gestures, keyboard capture, QR scanner, dictation |

Pairing: `computeruse pair` shows the access link as a QR code, the app checks `/api/health` and saves it. It warns before
using plain HTTP to a public address.

`Core/Models.swift` and `web/src/types.ts` both mirror the server's responses by hand. `WireTests` decodes responses captured
from a real server (`ComputerUseTests/Fixtures/`), so a renamed field fails there and not on the phone.

## 10. Metrics and readout

`metrics.summarize` computes, over a window and optional backend, from
sessions + events:

| Metric | Definition |
|---|---|
| success rate | sessions whose `eval_passed` is true, or (if unverified) whose outcome is `completed`, over ended sessions |
| **false completions** | outcome `completed` **and** `eval_passed is False` — the model claimed success and the verifier disagreed |
| failure taxonomy | count of each non-`completed` outcome |
| steps / duration | medians over successes and over all ended sessions |
| model latency p50/p95, retries | from `model.called` |
| action latency p50/p95, action error rate, action mix | from `action.executed` |
| guardrail interventions | non-allow decisions by `decision:rule` |
| approvals | requested / approved / rejected |
| stuck nudges | count of `stuck.nudged` |
| cost | total and mean USD from the pricing table |
| slices | by backend, by model, by tag |

`readout_markdown` turns a summary into the write-up format used for a
"readout on usage" (headline rates, latency, interventions, failure taxonomy),
and `computeruse readout` prints it from the CLI.

## 11. Evals

A suite is a YAML file with a default backend and tasks:

```yaml
- id: calc_multiply
  instruction: Use the Calculator to compute 12 * 7 ...
  tags: [calculator, clicking]
  max_steps: 12
  guardrails: {blocked_domains: [...]}        # optional, tighten-only
  system_prompt_extra: "..."                   # optional
  checker: {type: sim_state, path: apps.calculator.display, equals: "84"}
  script: [...]                                 # reference behaviour
```

**Verifiers** (`run_checker`) run after the loop with access to the runner, so
they can inspect the real computer:

| Type | Checks |
|---|---|
| `completed` | outcome is `completed` |
| `sim_state` | `SimulatedComputer.state()` path equals / contains / matches |
| `chrome_tab` | the live Chrome tab list via DevTools — read directly for the local `browser` backend, or through the daemon's `/devtools/tabs` proxy for remote/container sandboxes (`url_contains`, `url_regex`, `title_contains`) |
| `shell` | runs a command inside the VM via `/exec` and checks exit code / output |
| `final_text` | the model's final message contains / matches |
| `guardrail` | stored `guardrail.decision` events contain a given decision (optionally by rule and minimum count) |
| `all` / `any` | composition |

**Negative controls** are tasks that are *supposed* to fail or be blocked
(`negative_control_wrong_target` in `simulated-basics`, `blocked_domain_control`
in `browser-smoke`). They guard the harness itself: if a negative control
starts "passing", a verifier or a guardrail has regressed.

**Reference scripts** let a suite run with `--model scripted`:
`ScriptedModelClient` emits the scripted tool uses turn by turn, resolving
symbolic targets (`target: dock.notes`) through the computer's `locate()` at
the moment the turn is created. This exercises the whole stack — real Chrome,
real Xvfb, verifiers, telemetry, UI — deterministically and without an API
key. `--min-pass-rate` makes the command fail below a rate, for use in CI.

`run_suite` validates backend availability and task selection, runs tasks with
bounded concurrency (each session gets its own display), tags sessions with
`eval_run_id`/`eval_task_id`, stores the run and produces a summary (pass rate,
false completions, per-task and per-tag breakdowns, cost, wall time) and a
markdown report.

### 11.1 Tests and checks

| Command | Covers |
|---|---|
| `make check` | `ruff`, the TypeScript check and `pytest` |
| `make eval` | the simulated suite with reference scripts: the whole stack, without a model |
| `make eval-browser` | the same on real Chrome (needs Xvfb and Chrome) |
| `make ui-check` | builds the console and drives every page in headless Chrome |
| `make tutorial-shots` | retakes the pictures in `docs/TUTORIAL.md` |

Tests mostly replace what is outside the program: `fake_adb.py`, `fake_ls.py` (Antigravity), `fake_lms.py` (LM Studio), a stand-in `docker`, and canned
HTTP answers for model APIs and machines. The X11 driver runs on a real Xvfb.

GitHub Actions runs three workflows: `tests.yml` (`make check`, the console build and the simulated eval), `ios.yml` (the
iPhone app's build and tests, when `ios/` changes) and `craft-ds.yml` (the design system check).

## 12. Reliability playbook

How to read the failure taxonomy when driving success rate up:

| Symptom | Where to look | Typical fix |
|---|---|---|
| `stuck` with clicks | Decision frame vs the click overlay: is the target where the model thinks? | prompt guidance, zoomed screenshots, scaling bug (check `model_display`), settle time |
| `stuck` with `wait` | page never settled or wrong tab | settle thresholds, backend notes |
| `max_steps` with many `screenshot` actions | model requesting redundant screenshots | prompt (we already attach a frame after every action) |
| `false completions` ↑ | final text vs verifier detail | model claiming success — add "do not claim success you cannot see", tighten verifier |
| `computer_error` at boot | the `error{where: boot}` event carries the daemon stderr | Chrome flags, missing Xvfb, D-Bus session |
| `action_error_rate` ↑ | `action.executed.error` | key chord parsing, Unicode remap, pointer out of bounds |
| `guardrail_blocked` | `guardrail.decision` reasons | policy too tight for the task or model trying something it should not |
| p95 model latency ↑ | `model.called.retries` | overload retries; reduce image history / resolution |

The Decision/Result scrubber plus `replay:<session_id>` means almost every
harness bug can be reproduced offline from the stored trace.

## 13. Deployment topologies

```mermaid
flowchart TB
    subgraph A["A · Local (verified)"]
        A1["serve on 127.0.0.1:8787"] --> A2["browser: daemon + Xvfb + Chrome per session"]
        A1 --> A3["desktop: daemon + Mutter on this VM"]
        A1 --> A4["simulated"]
    end
    subgraph B["B · Sandbox container"]
        B1["serve on host"] -- "remote backend<br/>token over localhost" --> B2["docker: Xvfb + Chromium + daemon + noVNC"]
    end
    subgraph C["C · Remote VM"]
        C1["serve anywhere"] -- "HTTPS + bearer token<br/>(your tunnel/VPN)" --> C2["computeruse daemon on the VM"]
    end
    subgraph D["D · Full compose (--profile full)"]
        D1["server container"] --> D2["sandbox container"]
    end
```

* **A** is what this repository was developed and verified on; **C** was
  verified with a standalone daemon on the same machine (token auth, DevTools
  proxy, 4/4 smoke tasks).
* **B/D** use the same daemon protocol; the sandbox image ships only the
  in-VM half of the package (`daemon.py`, `keys.py`, Pillow, python-xlib).
  The container client is tested against the real daemon via a fake `docker`
  CLI, but neither image has been built here (no Docker on the dev machine).

### 13.1 On your own network

```mermaid
flowchart LR
    PHONE["iPhone, browser"] -- "LAN or Tailscale" --> S["computeruse serve<br/>small container or VM"]
    AWAY["iPhone, outside agent"] -- HTTPS --> N["agentd node"] -- loopback --> S
    S --> MAC["Mac<br/>GhostMacAgent"]
    S --> PVE["Proxmox API<br/>VM displays"]
    S --> SSH["Hosts<br/>SSH"]
    S --> ADB["Android<br/>adb"]
    S --> FAR["Other agentd nodes"]
```

`deploy/computeruse.service` runs the server as its own user, with only `data/` writable. Run it beside the hypervisor in a
container or VM, not on the Proxmox host. Setup is in [docs/REMOTE.md](docs/REMOTE.md).

### 13.2 Settings

`config.py` is the reference; `.env.example` explains nearly every setting. Variables start with `COMPUTERUSE_` and may come
from the environment or `.env`. Model credentials also work under their usual names, such as `GEMINI_API_KEY`.

| Group | Settings (default) |
|---|---|
| Server | `HOST` (127.0.0.1), `PORT` (8787), `DATA_DIR` (data), `ACCESS_TOKEN`, `CORS_ORIGINS` |
| Models | `MODEL` (claude-sonnet-4-5), `MODEL_PROVIDER` (auto), `MODEL_DISCOVERY` (probe), `MAX_TOKENS` (4096), `THINKING_EFFORT`, `LOCAL_MODEL_URL`, `LOCAL_MODEL_KEY`, `LOCAL_MODEL_CONTEXT` (32768), `LOCAL_MODEL_COORDINATES` (auto) |
| Limits | `DEFAULT_MAX_STEPS` (40), `DEFAULT_MAX_DURATION_S` (900), `DEFAULT_MAX_COST_USD` (3), `APPROVAL_TIMEOUT_S` (600) |
| Loop | `SCREENSHOT_HISTORY` (3), `SETTLE_MS` (350), `STUCK_THRESHOLD` (3) |
| Computers | `MACHINES_FILE` (machines.toml), `BROWSER_SIZE` (1280x800), `CHROME_PROFILE_MODE` (persistent), `REMOTE_DAEMON_URL`, `PREVIEW_FPS` (24), `CONTROL_PREVIEW_FPS` (30) |
| Guardrails | `ALLOWED_DOMAINS`, `BLOCKED_DOMAINS`, `BLOCKED_KEYS`, `DESKTOP_BLOCKED_KEYS`, `MAC_BLOCKED_KEYS`, `MAX_TYPE_LENGTH` (4000) |

### 13.3 Command line

Each command is a module in `computeruse/cli/`. Only the one that runs is imported.

| Command | Does | Needs a running server |
|---|---|---|
| `serve` | the API and the console | is the server |
| `ask` | gives the server a task and prints its steps; made for other agents to call | yes |
| `pair` | shows the QR code for the iPhone app | no, but warns if none answers |
| `run`, `eval` | one task, or a suite, with an orchestrator of its own | no |
| `readout`, `models`, `doctor` | metrics, callable models, what this machine has | no |
| `daemon` | the control daemon inside a VM | no |

Do not use `run` or `eval` on a running server's `data_dir`: starting an orchestrator marks unfinished sessions there as
interrupted. Pass another one with `--data-dir`.

## 14. Security model

**Who is trusted.** Whoever holds the access token can use every computer the server can reach; there are no user accounts or
roles. What a screen shows is not trusted: a page can try to instruct the model. Guardrails, approvals and budgets limit the
damage, and isolation limits what can be reached.

* The daemon binds to loopback by default and requires a bearer token
  (random per spawned session; configured for remote). It executes shell
  commands (`/exec`) for verifiers — treat it as root-equivalent on the
  controlled machine and never expose it without the token and transport
  security.
* The server binds to loopback by default and then has no authentication:
  only processes on the same machine can reach it. Bound to any other address
  (`--host ::`, `0.0.0.0`) it runs `AccessGate` (`server/access.py`), a pure
  ASGI middleware in front of everything — HTTP and WebSocket handshakes alike:
  requests from other machines need the access token, as the `computeruse_token`
  cookie (HttpOnly, SameSite=Lax, set from a one-time `?token=` link that is
  then redirected away), an `Authorization: Bearer` header or a `token` query
  parameter, compared in constant time; anything else gets 401 (a WebSocket is
  refused before accept). Requests from the machine itself are let through, which
  keeps local tools working. A tunnel or proxy on that machine speaks for someone
  else: a request with a forwarding header, or for a host name that is not
  loopback, needs the token too, even when the server listens on loopback only.
  The token is `COMPUTERUSE_ACCESS_TOKEN`, or one `computeruse serve` generates the
  first time it binds beyond loopback and keeps in `<data-dir>/access_token`
  (mode `0600`); it is a single shared secret sent over plain HTTP, so it suits
  trusted networks — put an identity-aware proxy or TLS in front otherwise.
* Isolation levels, strongest first: `docker`/`remote` (separate kernel or
  container) → `browser` (private X display, same user; a *shared, persistent*
  Chrome profile unless the session asks for an ephemeral one) →
  `desktop` (none; mitigated by desktop-only key blocks, single-session rule,
  approval gates, pause/take-over, and the UI warning).
* The persistent Chrome profile (`<data-dir>/chrome-profile`, mode `0700`)
  holds live session cookies and SSO tokens for whatever the operator signed in
  to. Anyone who can start a `browser` session — through the API (see the
  access rules above) or by reading the server's data directory — can act as
  that user on those sites. Use `COMPUTERUSE_CHROME_PROFILE_MODE=ephemeral`
  where that is not acceptable.
* Operator input during a takeover is executed but never persisted: events and
  the model transcript only ever see counts and a summary, so passwords typed
  while signing in do not end up in the event store or in model context.
* Secrets never enter the model context unless the task provides them;
  typing credential-looking text requires explicit approval.
* Model credentials stay on the server: API keys and the ADC token are
  read from the environment / `.env` (gitignored) and never appear in
  events, `GET /api/config` (which reports only *whether* a provider is
  usable and why) or the console. Screenshots leave the machine for the
  model API, except with an open model on your own hardware — choose the provider/project with that
  in mind, especially for the `desktop` backend.
* Per-session guardrail overrides can only tighten the global policy.
* `machines.toml` holds the tokens of your machines. It is not in git; keep it
  `0600`. Give Proxmox a token with `VM.Audit` and `VM.Console` only, and prefer
  an ordinary SSH user over root.
* `POST /api/mcp` accepts only `application/json`, so a web page cannot post to it
  without the browser asking first. It passes `AccessGate` like everything else.
* Chats keep notes the agent wrote, and a hostile screen may try to plant one. The
  prompt forbids it, but nothing enforces that. Notes are visible and can be deleted.

## 15. Known limitations and roadmap

* **A schedule's condition is judged by the model** (§6.6); nothing checks its answer.
* A scheduled Antigravity prompt counts as completed when Antigravity is not running; its summary says so.
* Open models have only been tried against a stand-in for LM Studio (`tests/fake_lms.py`), not a real model.
* An approval request does not reach a locked phone; there are no push notifications.
* **No hardware-virtualised VM** on the dev machine (no KVM/QEMU): `browser`
  isolation is process- and display-level, not kernel-level. The daemon
  protocol is VM-agnostic; a Firecracker/QEMU backend would plug in exactly
  like `docker`.
* The `docker` image has not been built or run here; everything up to the
  container runtime boundary is tested.
* Single-process orchestrator with SQLite: fine for a team-scale deployment,
  not a multi-tenant service. The event bus would become a broker and the
  store a real database before that.
* No browser-level accessibility/DOM tool yet; the `chrome_tab` verifier
  already uses DevTools, and a `--remote-debugging-port` exists per session,
  so a hybrid "screenshot + DOM" tool is a natural next step.
* Approval UX is per action; batching approvals for repetitive safe patterns
  and a per-task "trusted domains" prompt would reduce friction.
* Metrics are computed on read; a periodic materialised rollup would be needed
  for long windows at scale.
* Model routes verified end to end: Claude on Agent Platform (`claude-sonnet-4-5`,
  `claude-opus-5-5`), Gemini via API key (`gemini-3.8-flash`) and Antigravity
  (Gemini Flash-class model through a local Language Server). The public
  Anthropic API client is covered by unit tests only (no key was available),
  and the Opus 5.5 / Gemini 3.x prices are assumptions until confirmed.
* Gemini's dedicated `gemini-2.5-computer-use-preview` model (its own action
  vocabulary and safety-decision protocol) and Agent Platform model listing (needs a
  quota project) are not integrated; the catalog lists curated ids instead.
* The Antigravity route depends on a local Language Server and its unofficial
  Connect-JSON RPCs (observed, not documented: a server update may change
  them), drives the tool through a JSON reply protocol rather than function
  calling, cannot bound the context (the server keeps every screenshot), and
  reports usage but no cost.
* The assistant's conversations (§6.7) are held in server memory (a restart forgets them; the transcript
  survives only as an archived Antigravity conversation), replies are not
  streamed token by token (the Language Server's blocking send is awaited and
  long-polled), and the session context attached to a message is bounded
  (newest 60 entries / 6 000 characters), so a very long session is summarised
  by its tail unless the chat followed it from the start.
* Operator takeover forwards mouse, wheel and keyboard, but not IME
  composition, touch, or the computer's clipboard back to the operator; `⌘` is
  mapped to `ctrl`. The persistent profile is shared across *all* operators of
  one server (no per-user profiles), and the `docker` backend only persists
  cookies if the container user can write the mounted profile.

## 16. Where to make a change

| To add | Change | Mind |
|---|---|---|
| a kind of computer | derive from `InputComputer`, list and build it in `registry.py`, describe it to the model in `BACKEND_NOTES` (`prompts.py`) | set `isolated=False` for anything real; add it to `REAL_MACHINES` if it has one screen |
| a kind of machine in `machines.toml` | the above, plus `REQUIRED` and `OPTIONAL` in `machines.py` and `machines.example.toml` | say in the error what to do about it |
| an action | `actions.py`, `computer_tool_schema`, a handler in `input.py`, the daemon's drivers | decide whether it belongs in `MUTATING_KINDS`; check the guardrails |
| a model provider | a `ModelClient` that translates to and from the canonical transcript, then `providers.py` | keep the provider's quirks inside `create()` |
| a guardrail | a class with `check()`, added in `GuardrailPolicy.default` | overrides may only tighten |
| a permission | the code that enforces it, then `PERMISSION_CATALOG` in `schedules/spec.py` | `levels`, if nobody can be asked |
| an event | `EventType`, the table in §7.1, both timelines (`timeline.ts`, `Timeline.swift`) | leave out what a person typed |
| an API field | the server, `web/src/types.ts` and `ios/ComputerUse/Core/Models.swift` | refresh the iOS fixtures |
| a flow node | `flows/spec.py` and a runtime in `flows/engine.py` | the editor draws itself from the catalog |
| something in the console | read `docs/DESIGN.md` first | no new dependencies; only `--craft-*` colours |
