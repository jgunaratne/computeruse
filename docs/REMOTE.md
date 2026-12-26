# Your machines: Mac, Proxmox and terminals

One server controls all of them. The machines are listed in `machines.toml`; each shows up as a
computer in the console, the iPhone app and the CLI.

| Entry | Computer | How | Runs on the machine |
|---|---|---|---|
| `[mac.NAME]` | `mac:NAME` | screen, mouse, keyboard | [GhostMacAgent](https://github.com/jgunaratne/ghost-mac) |
| `[proxmox.NAME]` | `vm:NAME/VMID`, one per VM | the VM's display, as in the Proxmox console | nothing; works for any guest, even during boot |
| `[terminal.NAME]` | `terminal:NAME` | a shell over SSH | an SSH server |
| `[agentd.NAME]` | `terminal:NAME` | commands over HTTPS, from anywhere | [agentd](https://github.com/jgunaratne/agentd) |
| none needed | `android:SERIAL` | an Android phone or tablet: screen, touch, keys | nothing; USB debugging must be on |

A terminal suits administration: exact text instead of screenshots, and cheaper. Use the display for
desktop apps, installers and guests with no network.

## Set it up on Proxmox

Run the server in a small Debian container on one host (2 GB of memory is plenty), not on the host
itself, so that neither a bug nor the agent runs next to the hypervisor's root account. In the container:

```bash
apt install -y git curl npm openssh-client
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
useradd --system --create-home --shell /bin/bash computeruse
git clone https://github.com/jgunaratne/computeruse /opt/computeruse && cd /opt/computeruse
export UV_PYTHON_INSTALL_DIR=/opt/python        # not in /root, which the service user cannot read
uv sync && (cd web && npm ci && npm run build)
cp machines.example.toml machines.toml          # then fill it in
mkdir -p data && chown -R computeruse data machines.toml && chmod 600 machines.toml
install -m 600 /dev/null /etc/computeruse.env   # then add GEMINI_API_KEY=…
cp deploy/computeruse.service /etc/systemd/system/ && systemctl enable --now computeruse
```

**VM displays.** On a Proxmox host, make a token that can only see and use consoles:

```bash
pveum role add ComputerUse -privs "VM.Audit VM.Console"
pveum user add computeruse@pve
pveum acl modify /vms -user computeruse@pve -role ComputerUse   # or /vms/101 for a single VM
pveum user token add computeruse@pve agent --privsep 0          # prints the token secret once
```

Copy `/etc/pve/pve-root-ca.pem` into the container and name it as `ca_file`. One `[proxmox.*]` entry covers
a cluster; standalone hosts need one each. A VM must be running, with an ordinary display (not
*Serial terminal* or a passed-through GPU as its only output).

**Terminals.** Log in once by hand, so that the host key is known, and use a key without a passphrase:

```bash
sudo -u computeruse ssh-keygen -t ed25519
sudo -u computeruse ssh-copy-id user@192.168.1.10 && sudo -u computeruse ssh user@192.168.1.10 true
```

Prefer an ordinary user over root. By default the agent asks before commands that look destructive
(`rm -r`, `qm stop`, `sudo`, …). That list catches accidents; it is not a security boundary. For a
hypervisor set `approve = "all"`, which asks before every command.

**Mac.** Install GhostMacAgent, allow it Screen Recording and Accessibility, and copy its token from
`~/.ghostmac-token`. Dragging needs a current version of GhostMacAgent.

**Android phones.** Install adb on the server (`apt install adb`). On the phone, tap *Build number* seven times
under Settings > About phone, then turn on *USB debugging* under Developer options. Some makers add *USB debugging
(Security settings)*, which is needed too. Then connect it:

- **By cable** to the machine the server runs on. Unlock the phone and allow the computer when it asks. For a server in
  a virtual machine, pass the USB port through in Proxmox; for a container, Wi-Fi is simpler.
- **Over Wi-Fi** (Android 11 or later): under Developer options > Wireless debugging choose *Pair device with pairing
  code*, then as the user the server runs as:

  ```bash
  sudo -u computeruse adb pair PHONE_IP:PAIRING_PORT      # asks for the code
  sudo -u computeruse adb connect PHONE_IP:PORT           # the port on the main Wireless debugging page
  ```

The phone then appears by itself. Its screen stays on while a task runs, and the old setting returns afterwards. Good to
know: only plain English characters can be typed, banking and other protected apps show black, and a phone locked with a
PIN needs you to unlock it.

Check everything with `uv run computeruse doctor`.

## Over the internet with agentd

agentd already has HTTPS, scoped tokens and a public address. Let it carry computeruse too, so that
computeruse itself never faces the internet. On the machine that runs computeruse:

```bash
AGENTD_COMPUTER_PORT=8787 bin/agentd serve …
bin/agentd token create --name iphone --scope exec
```

- **iPhone app:** link `https://<node>/computer`, access token = the agentd token.
- **Web console:** needs a host name of its own, or a VPN such as Tailscale; agentd passes on only the API.
- **Other agents:** register computeruse in the node's `~/.agentd/agents.json`, and any agentd client or MCP
  host can hand it a task:

  ```json
  {"agents": {"mac-mini": {
    "description": "Uses the Mac mini's screen, mouse and keyboard. Give it one task in plain words.",
    "command": ["/opt/computeruse/.venv/bin/computeruse", "ask", "--on", "mac:mini", "--", "{prompt}"]
  }}}
  ```

  `ask` prints each step and then the answer. The task is an ordinary chat: watch it, approve its risky
  steps or stop it from the app. Killing the agentd task stops only the printing.

### An outside agent at the controls

`ask` hands over a whole task, and the model configured here does the work. An agent with a good model of its own, such as one
built with the Antigravity SDK, can instead make every decision itself. Connect it to the node's MCP server, and next to
agentd's own tools it finds these:

| Tool | |
|---|---|
| `computer_list` | the computers that can be used now |
| `computer_open` | start using one; returns a session id and a screenshot |
| `computer_act` | one click, key, text, scroll, wait or zoom; returns a fresh screenshot |
| `computer_wait` | the result of an action that a person had to approve first |
| `computer_close` | finish, with a summary |

```python
from google.antigravity import LocalAgentConfig, types

tools = ["computer_list", "computer_open", "computer_act", "computer_wait", "computer_close"]
config = LocalAgentConfig(mcp_servers=[types.McpStreamableHttpServer(
    name="node", url="https://<node>/mcp", headers={"Authorization": "Bearer TOKEN"}, enabled_tools=tools)])
```

Leave `enabled_tools` out to give it the node's files and shell as well. Without agentd, the address is
`http://<host>:8787/api/mcp` with computeruse's own access token.

- It is an ordinary session: approvals, limits, the live screen, taking control and the recording all apply.
- Antigravity saves each screenshot to a file and shows its model only the path. The tools tell the model to open that file,
  which costs it one extra call per step.
- A session without an action for ten minutes is closed, so that the computer is free again.

A token with scope `exec` can use every computer in `machines.toml`. Treat it like an SSH key: one per
device, and revoke it with `agentd token revoke` when the device is gone.

## Live view

| | Frames per second while the picture moves |
|---|---|
| VM display, SSH terminal | 24, and 30 while you are in control |
| Android phone | 24, from the phone's own screen recording |
| agentd terminal | about 5: output is polled over HTTPS |
| Mac | up to 20, from GhostMacAgent's own video stream; each still picture is replaced by a sharp screenshot |

Nothing is sent while the screen stands still. `COMPUTERUSE_PREVIEW_FPS` and
`COMPUTERUSE_CONTROL_PREVIEW_FPS` change the limits.
