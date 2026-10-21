"""USB link rig: client hub, cover-art HTTP stand-in, sysfs stand-in and pseudo-terminals.

The Linux-only helpers (pseudo-terminals, `LinuxSerialPorts`) are imported only on Linux, so that
`test_frames.py` also runs on Windows; the other files in this directory are `linux_only`.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from tests.helpers.clock import FakeClock
from zerknij.api.clients import ClientHub
from zerknij.api.media_art import MediaArt
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionRegistry
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.privacy import PrivacyGate
from zerknij.core.store import StateStore
from zerknij.sources.session_logic import SessionData, SessionStateName
from zerknij.usblink.link import UsbDisplayLink, UsbTiming

if sys.platform == "linux":
    from tests.helpers.serial import FakeSysfs, PtyPair, make_pty_pair
    from zerknij.platform.linux.serial import LinuxSerialPorts

FAST = UsbTiming(
    scan_interval_s=0.02,
    handshake_timeout_s=0.15,
    ping_interval_s=0.05,
    pong_timeout_s=0.15,
    write_stall_s=0.2,
    bad_frames_max=5,
    bad_frames_window_s=1.0,
    probe_retry_s=(0.05, 0.05, 0.05, 0.05),
    close_flush_s=0.2,
)
SECRET = "Faktura-tajna"


class Mail(BaseModel):
    subject: str


@dataclass
class ArtSource:
    """Cover server stand-in: response and an optional gate (the fetch waits for `release`)."""

    url: str | None = None
    status: int = 200
    content_type: str = "image/jpeg"
    body: bytes = b"\xff\xd8\xff"
    gate: asyncio.Event | None = None
    started: asyncio.Event = field(default_factory=asyncio.Event)
    requests: int = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        return httpx.Response(
            self.status, headers={"Content-Type": self.content_type}, content=self.body
        )


@dataclass
class UsbRig:
    clock: FakeClock
    store: StateStore
    hub: ClientHub
    art: ArtSource
    media_art: MediaArt
    sysfs: FakeSysfs
    pairs: list[PtyPair] = field(default_factory=list)
    links: list[UsbDisplayLink] = field(default_factory=list)

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))

    def link(self, timing: UsbTiming = FAST) -> UsbDisplayLink:
        link = UsbDisplayLink(
            self.hub,
            self.media_art,
            serial=LinuxSerialPorts(sysfs_root=self.sysfs.sysfs_root, dev_root=self.sysfs.dev_root),
            timing=timing,
            clock=self.clock,
        )
        self.links.append(link)
        return link

    def plug(self, name: str = "ttyACM0", *, devnum: int = 2, usb_path: str = "1-2") -> PtyPair:
        pair = make_pty_pair()
        self.pairs.append(pair)
        self.sysfs.add_device(name, devnum=devnum, usb_path=usb_path, target=pair.path)
        return pair


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[UsbRig]:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    for name in ("session", "clock", "mail"):
        store.register(name)
    hub = ClientHub(
        store,
        EventBus(clock),
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()),
        ActionRegistry(),
        version="test",
    )
    art = ArtSource()
    http = httpx.AsyncClient(transport=httpx.MockTransport(art.handler))
    media_art = MediaArt(http, lambda: art.url)
    setup = UsbRig(clock, store, hub, art, media_art, FakeSysfs(tmp_path))
    setup.session(SessionStateName.ACTIVE)
    setup.store.publish("mail", Mail(subject=SECRET))
    try:
        yield setup
    finally:
        await asyncio.gather(*(link.close() for link in setup.links))
        for pair in setup.pairs:
            pair.close()
        await http.aclose()
