# Tutorial

computeruse lets an AI agent use a real computer for you: it looks at the screen, then clicks and types. You ask in plain
words, watch it work, and can step in at any moment.

This takes about 15 minutes. The pictures show sample machines and sample data; yours will list your own computers.

1. [Start it](#1-start-it)
2. [Ask for something](#2-ask-for-something)
3. [Choose the computer](#3-choose-the-computer)
4. [Approve risky steps](#4-approve-risky-steps)
5. [Take over yourself](#5-take-over-yourself)
6. [Check what it did](#6-check-what-it-did)
7. [Set limits for one task](#7-set-limits-for-one-task)
8. [Repeat a task on a schedule](#8-repeat-a-task-on-a-schedule)
9. [Combine several agents](#9-combine-several-agents)
10. [Let another agent use the computers](#10-let-another-agent-use-the-computers)
11. [Use it from your iPhone](#11-use-it-from-your-iphone)
12. [See how well it works](#12-see-how-well-it-works)

## 1. Start it

You need Python 3.11 or later with [uv](https://docs.astral.sh/uv/), Node 20 or later, and for the browser also Xvfb and Chrome.

```bash
uv sync
(cd web && npm install && npm run build)
echo 'GEMINI_API_KEY=your-key' >> .env      # or ANTHROPIC_API_KEY, or see "Model access" in GUIDE.md
uv run computeruse doctor                   # what works on this machine, and what is missing
uv run computeruse serve
```

Open <http://127.0.0.1:8787>.

**No key yet?** Choose **Sessions > Play a demo**, pick one, and press the button. A demo follows a fixed script, so it needs no model.

## 2. Ask for something

1. Open **Chats** (the speech bubble) and press **New chat**.
2. Choose a computer and a model under the text box.
3. Say what you want, and press **Send**.

![The agent works on a web page while the chat shows its thinking and steps](images/chat-working.webp)

The screen is live. Beside it you see what the agent thinks and each thing it does. You don't have to wait for it to finish:
a message you send now steers the task it is working on.

When it is done, the steps fold away and the answer stays.

![The answer, with the chat's memory open above it](images/chat-answer.webp)

**Memory.** Each chat remembers what was said in it. Press **Memory** to see the lasting notes. The agent adds one when you tell
it something worth keeping, and you can add or remove notes yourself. Other chats don't see them.

## 3. Choose the computer

![The menu of computers, grouped by your machines and the server's own](images/computers.webp)

| Computer | Good for |
|---|---|
| **Browser** | Anything on the web. It can stay signed in to websites |
| **Your Mac, your VMs, an Android phone** | Apps that only run there |
| **A terminal** | Looking after servers. Exact text instead of pictures, so faster and cheaper |
| **Practice desktop** | Trying things out. Nothing on it is real |

Computers that can't be used right now are at the bottom, with the reason. To add your own machines, copy
`machines.example.toml` to `machines.toml` and fill it in: [REMOTE.md](REMOTE.md) goes through each kind.

## 4. Approve risky steps

The agent stops and asks before steps such as running a command as administrator, deleting files or typing a password.

![The agent asks before running a command with administrator rights](images/approval.webp)

- **Allow once** lets it take this one step.
- **Don't allow** makes it look for another way, or stop and explain.

To change what it asks about, open **Schedules** and scroll to **What the agent may do**. For a server you care about, set
`approve = "all"` on its terminal in `machines.toml`, and it asks before every command.

This catches mistakes. It is not a wall: give the agent only accounts and machines you would let an assistant use.

## 5. Take over yourself

Some things are yours to do, such as signing in.

1. Press **Take control**. The agent pauses after its current step.
2. Click the screen, then use your own mouse and keyboard.
3. Press **Hand back to the agent**, or hold <kbd>Esc</kbd>. The agent looks at the screen again and goes on.
   **Stay paused** gives up control without letting it continue.

![You are in control of the browser, with a sign-in page on the screen](images/take-control.webp)

What you type is not saved. The recording only says how much you typed.

To sign in before any task, choose **Sessions > New task > Sign in to websites yourself**. The browser stays signed in for later tasks.

## 6. Check what it did

Every task is recorded. Open **Sessions** and pick one.

![One step of a recording, with a ring where the agent clicked](images/session-step.webp)

- Click a step, or use <kbd>←</kbd> and <kbd>→</kbd>. A ring marks where it clicked.
- **Before** is what the agent saw when it decided. **After** is what came of it.
- The address holds the step, so you can send someone a link to that exact moment.

<kbd>[</kbd> hides the list, <kbd>]</kbd> hides the details, and the panels' edges can be dragged.

## 7. Set limits for one task

**Sessions > New task** is for a single task without a conversation. Open **Options** for its limits.

![The New task form with its options open](images/new-task.webp)

You can cap the steps, minutes and dollars, name the only websites it may type an address for, or start paused and go step by
step. While it runs, **+20** and **+100** in the details panel give it more steps.

## 8. Repeat a task on a schedule

Open **Schedules** and press **New schedule**. Choose **Computer session**, say what to do, and pick when.

![Editing a schedule that runs on weekday mornings](images/schedule.webp)

**Run now** tries it straight away. A schedule that fails pauses itself, so that it doesn't fail every day unnoticed. The server
has to be running at that time.

## 9. Combine several agents

**Agents** is a canvas where one agent's result feeds the next: research, then do, then check.

![Two agents work side by side and their results are joined](images/agents.webp)

1. Press **New flow** and start from a pattern. **Parallel workers (offline)** needs no model.
2. Drag from an output dot to an input dot to connect two cards.
3. Press **Run flow** and watch each card work.

Model agents and critics need a running Antigravity. Computer agents use any model you have.

## 10. Let another agent use the computers

An agent that runs somewhere else, for example one built with the Antigravity SDK, can use these computers itself. It makes the
decisions; computeruse shows it the screen, carries out each action, and still records everything and asks you about risky steps.

![A session driven by an outside agent](images/outside-agent.webp)

On the machine that runs computeruse, start [agentd](https://github.com/jgunaratne/agentd) and make a token:

```bash
AGENTD_COMPUTER_PORT=8787 bin/agentd serve
bin/agentd token create --name antigravity --scope exec
```

Then give the agent that address:

```python
from google.antigravity import Agent, LocalAgentConfig, types

config = LocalAgentConfig(mcp_servers=[types.McpStreamableHttpServer(
    name="node", url="https://your-node.example/mcp", headers={"Authorization": "Bearer TOKEN"})])

async with Agent(config) as agent:
    reply = await agent.chat("On the Mac mini, open Numbers and make a sheet of this week's orders.")
    print(await reply.text())
```

Its sessions appear under **Sessions**, tagged *outside agent*. You can watch, take control or stop them like any other.
[REMOTE.md](REMOTE.md#over-the-internet-with-agentd) has the details.

## 11. Use it from your iPhone

The app in [`ios/`](../ios/README.md) has the chats, the live screen, approvals and touch control.

1. Start the server so that other devices can reach it: `uv run computeruse serve --host 0.0.0.0`
2. Run `uv run computeruse pair`. It shows a QR code.
3. In the app, choose **Add a server** and scan it.

The code is a key to every computer listed. Don't share it. For use away from home, see
[REMOTE.md](REMOTE.md#over-the-internet-with-agentd).

## 12. See how well it works

**Metrics** shows how often tasks succeed, why they fail, how fast it is and what it costs.

![Success rate, failures, speed and cost](images/metrics.webp)

**False completions** is the number to watch: the agent said it was done, but a check disagreed. **Evals** runs a fixed set of
tasks with such checks, which is the way to compare two models or to try a change.

## When something goes wrong

| You see | Do this |
|---|---|
| A computer is under *Not available right now* | Read the reason beside it, then run `uv run computeruse doctor` |
| No model to choose | Add a key to `.env` and restart, or press the refresh icon beside the model |
| It repeats itself | It notices and tries something else, then stops. Send a message with a hint |
| It stopped at the step limit | Start it again with a higher limit under **Options** |
| *This console needs its access link* | Open the link that `computeruse serve` printed |

Next: [GUIDE.md](../GUIDE.md) has every setting, and [ARCHITECTURE.md](../ARCHITECTURE.md) explains how it works inside.

---

<sub>The pictures come from `make tutorial-shots`, which runs the real console with sample machines and a stand-in for the model.</sub>
