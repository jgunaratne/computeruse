# Computer Use for iPhone

A native SwiftUI client for a `computeruse` server: chat with the agent about one of your computers,
watch the screen live, approve or reject actions, and take over with touch and the iOS keyboard.
iOS 17 or later.

**Chats** keep their own history and memory. **Tasks** lists everything the agent ran, from any chat,
schedule or the web console.

## Run it

1. Start the server so the phone can reach it, and show the pairing code:

   ```bash
   uv run computeruse serve --host 0.0.0.0
   uv run computeruse pair                       # in a second terminal
   uv run computeruse pair --address <tailscale name or IP>   # to use it away from home
   ```

2. On a Mac with Xcode 16 or later:

   ```bash
   brew install xcodegen
   cd ios && xcodegen generate && open ComputerUse.xcodeproj
   ```

   Choose your team under *Signing & Capabilities* and run it on your iPhone.

3. Tap **Scan the code it shows**.

**Behind a tunnel or proxy** (Cloudflare Tunnel, `tailscale serve`): set `COMPUTERUSE_ACCESS_TOKEN`
yourself and pair with `--url https://…`. A server bound to loopback has *no* token by default, and a
tunnel on the same machine would then let anyone in. A sign-in page in front of it (Cloudflare
Access) blocks the app.

**Through agentd:** paste `https://<node>/computer` as the link and an agentd token with scope `exec` as
the access token. See [docs/REMOTE.md](../docs/REMOTE.md).

## Taking control

| Touch | Computer |
|---|---|
| Tap | Click (two quick taps double-click) |
| Swipe | Scroll |
| Hold | Right-click |
| Hold, then move | Drag |
| Pinch, or two fingers | Zoom and move your own view |

In a terminal there is no pointer: tap the screen to type.

Ctrl, Alt, Shift and Super apply to the next key. **Sign in** fills a login from iOS Passwords, a texted
code, or a vault on the phone that only Face ID or your passcode opens. **I'm done** hands the computer
back, and asks whether the agent should continue or stay paused.

## Limits

- iOS suspends the app in the background, so an approval request does not reach a locked phone. An
  unanswered request is rejected after `COMPUTERUSE_APPROVAL_TIMEOUT_S` (10 minutes).
- Not in the app: agent flows, evals, metrics, the Antigravity assistant, and editing permissions. Use the web console.
- The live keyboard sends characters as you type, so input methods that compose text (Pinyin, for
  example) work only under **More → Write text, then send it**.

## Code

- `ComputerUse/Core`: wire types, HTTP and WebSocket client, timeline, input mapping, keychain
- `ComputerUse/Remote`: the touch screen, keyboard capture, QR scanner, dictation
- `ComputerUse/Views`: SwiftUI screens
- `ComputerUseTests`: decodes responses captured from a real server (`Fixtures/`), tests input mapping

The app says *task* where the server and web console say *session*. Outcomes, actions and errors are
put into words in `Core/Copy.swift` and `APIError`; keep server jargon out of the views.

`Models.swift` mirrors `telemetry/events.py` and `server/schemas.py` by hand, like `web/src/types.ts`.
The project file is generated from `project.yml` and not committed. The QR scanner, keyboard capture,
dictation and Quick Fill come from [ghost-mac](https://github.com/jgunaratne/ghost-mac); see
[docs/GHOSTMAC.md](../docs/GHOSTMAC.md).
