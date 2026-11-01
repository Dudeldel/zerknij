"""Bitbucket actions in the assembled daemon (spec §9)."""

from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import CREDENTIALS, bitbucket_config
from tests.helpers.config import make_secrets
from tests.test_app import NO_BUS, make_daemon

pytestmark = pytest.mark.linux_only

BITBUCKET_ACTIONS = ["bitbucket.open", "branch.open_pr"]


async def test_bitbucket_section_registers_actions(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        bitbucket=bitbucket_config(),
        secrets=make_secrets(bitbucket=CREDENTIALS),
    )
    try:
        names = daemon.registry.names()
        assert all(name in names for name in BITBUCKET_ACTIONS)
    finally:
        await daemon.stop()


async def test_without_bitbucket_section_no_bitbucket_actions(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        assert not set(BITBUCKET_ACTIONS) & set(daemon.registry.names())
    finally:
        await daemon.stop()
