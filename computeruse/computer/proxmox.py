"""Proxmox VE: list the virtual machines and drive one through its console.

Uses the API with a token. `vncproxy` opens a one-time console and `vncwebsocket` carries VNC over it,
which is what the Proxmox web interface does. Nothing is installed in the VM, so any system works,
including its BIOS and installer screens. The token needs VM.Audit and VM.Console.
"""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
import websockets

from computeruse.computer.base import ComputerError
from computeruse.computer.vnc import ByteStream, VncComputer, WebSocketStream


@dataclass(frozen=True)
class Vm:
    vmid: int
    name: str
    node: str
    running: bool


class Proxmox:
    def __init__(self, url: str, token_id: str, token_secret: str, *, ca_file: str | None = None,
                 verify_tls: bool = True) -> None:
        self.url = url.rstrip("/")
        self._headers = {"Authorization": f"PVEAPIToken={token_id}={token_secret}"}
        self._tls: ssl.SSLContext | None = None
        if self.url.startswith("https://"):
            try:
                self._tls = ssl.create_default_context(cafile=ca_file)
            except OSError as e:
                raise ComputerError(f"can't read ca_file {ca_file}: {e}") from e
            if not verify_tls:
                self._tls.check_hostname = False
                self._tls.verify_mode = ssl.CERT_NONE

    async def _call(self, method: str, path: str, data: dict[str, Any] | None = None, timeout: float = 10) -> Any:
        host = urlsplit(self.url).netloc
        try:
            async with httpx.AsyncClient(verify=self._tls or True, headers=self._headers, timeout=timeout) as c:
                r = await c.request(method, f"{self.url}/api2/json{path}", data=data)
        except httpx.HTTPError as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e):
                raise ComputerError(f"{host} uses a certificate this server does not trust. Set ca_file to a copy of "
                                    "/etc/pve/pve-root-ca.pem from the host") from e
            raise ComputerError(f"can't reach Proxmox at {host} ({type(e).__name__})") from e
        if r.status_code == 401:
            raise ComputerError(f"Proxmox at {host} rejected the API token")
        if r.status_code == 403:
            raise ComputerError(f"the Proxmox API token lacks permission: {r.reason_phrase or 'VM.Console and VM.Audit are needed'}")
        if r.status_code >= 400:
            raise ComputerError(f"Proxmox answered {r.status_code}: {r.reason_phrase or r.text[:200]}")
        return r.json().get("data")

    async def vms(self) -> list[Vm]:
        rows = await self._call("GET", "/cluster/resources?type=vm", timeout=5)
        return sorted((Vm(int(r["vmid"]), str(r.get("name") or r["vmid"]), str(r["node"]), r.get("status") == "running")
                       for r in rows or [] if r.get("type") == "qemu" and not r.get("template")),
                      key=lambda v: (not v.running, v.vmid))

    async def console(self, vmid: int) -> tuple[ByteStream, str | None]:
        vm = next((v for v in await self.vms() if v.vmid == vmid), None)  # it may have moved to another node
        if vm is None:
            raise ComputerError(f"Proxmox has no VM {vmid}, or the token can't see it")
        if not vm.running:
            raise ComputerError(f"{vm.name} (VM {vmid}) is turned off. Start it in Proxmox first")
        path = f"/nodes/{quote(vm.node)}/qemu/{vmid}"
        proxy = await self._call("POST", f"{path}/vncproxy", {"websocket": 1, "generate-password": 1})
        url = (f"{self.url.replace('http', 'ws', 1)}/api2/json{path}/vncwebsocket"
               f"?port={int(proxy['port'])}&vncticket={quote(proxy['ticket'], safe='')}")
        try:
            ws = await websockets.connect(url, additional_headers=self._headers, ssl=self._tls, max_size=None,
                                          subprotocols=[websockets.Subprotocol("binary")], open_timeout=10,
                                          ping_interval=None)
        except Exception as e:  # noqa: BLE001 - the URL holds the ticket, so report only the kind of failure
            raise ComputerError(f"could not open the console of {vm.name}: {type(e).__name__}") from None
        return WebSocketStream(ws), proxy.get("password") or proxy["ticket"]


class ProxmoxComputer(VncComputer):
    def __init__(self, proxmox: Proxmox, vmid: int) -> None:
        super().__init__()
        self.proxmox = proxmox
        self.vmid = vmid

    async def _connect(self) -> tuple[ByteStream, str | None]:
        return await self.proxmox.console(self.vmid)
