# computeruse and ghost-mac

Compared at ghost-mac `b4f519f`. Both run a model against a real screen, stop for approvals, keep
schedules and let a person take over. They differ in what they are strong at: ghost-mac in the native
Mac and phone experience, computeruse in the harness.

| | computeruse | ghost-mac |
|---|---|---|
| Computers | Linux browser, GNOME, Docker, remote VM, simulator; now Macs, Proxmox VMs, Android phones, terminals | macOS |
| Models | Claude, Gemini, Antigravity | Gemini |
| Live view | JPEG previews, up to 24 fps (30 in control) | H.264, 20 fps |
| Manual control | Pauses the agent, then briefs it on what you did | Input goes straight in |
| Guardrails | Key, domain, text, command and per-operation rules | Approval prompts |
| Budgets, stuck detection, replay, evals | Yes | Step limit |
| Model tools | One `computer` tool | Screen, shell, memory, skills, secrets |
| Follow up on a finished task | Yes, in chats | Yes |

## Brought into the iPhone app

| From ghost-mac | Changed here |
|---|---|
| QR pairing, several machines | `computeruse pair` prints the code; tokens live in the keychain, not UserDefaults |
| Live keyboard with one-shot modifiers | Linux keys; ordered over the session socket |
| Quick Fill with a Face ID vault | The keychain item itself requires Face ID or the passcode |
| Voice prompts | On-device when the phone supports it |

## Driving a Mac

computeruse drives a Mac through GhostMacAgent's own API: `GET /screen` for frames and `POST /input` for
actions (`computeruse/computer/ghostmac.py`), so Macs get every model, the guardrails, chats, replay and the
iPhone app. Setup is in [REMOTE.md](REMOTE.md). Two things needed a change in ghost-mac: `drag` and
`triple_click` inputs. Middle click still has no counterpart.

The ideas behind ghost-mac's follow-ups and memory are here too, as chats.

## Worth doing next, in this order

1. **30 fps from the Mac.** computeruse decodes the stream ghost-mac makes for its own app, which is set to 20 fps,
   960 pixels wide and 1.8 Mbit/s in `H264StreamService.swift`. Raising those is all it takes.
2. **Secrets the model never sees.** Let `type` accept a placeholder such as `{{secret:bank_pass}}`,
   replaced just before `computer.execute()`, after the action has been recorded. No new tool is
   needed, so every provider works. ghost-mac types a secret into whatever has focus. Here each secret
   should be tied to the domains it may be typed on, or a hostile page could ask for it.
3. **Notifications.** An approval request does not reach a locked phone.

Not recommended: ghost-mac's shell tool. computeruse's terminals do that job, with every command visible,
recorded and open to approval.
