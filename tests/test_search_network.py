"""search_network: a search that is stopped leaves nothing open."""

import asyncio

import pytest
from zeroconf import NotRunningException
from zeroconf.asyncio import AsyncServiceInfo

from ledfx import mdns_manager
from ledfx.errors import Unavailable
from ledfx.mdns_manager import search_network
from tests.test_utilities.fake_mdns import FakeMdns


async def ignore(info: AsyncServiceInfo) -> None:
    """Nothing is advertised."""


@pytest.mark.parametrize("steps", range(6))
async def test_a_search_that_is_stopped_soon_after_it_started_closes_all(
    monkeypatch: pytest.MonkeyPatch, steps: int
) -> None:
    """Whatever it was at, so many steps of the loop after its start."""
    mdns = FakeMdns()
    mdns.install(monkeypatch, mdns_manager)
    search = asyncio.create_task(search_network("_x._tcp.local.", 5, ignore))
    await asyncio.sleep(0)
    for _ in range(steps):
        await asyncio.sleep(0)
    search.cancel()
    with pytest.raises(asyncio.CancelledError):
        await search
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


async def test_a_search_that_cannot_start_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mdns = FakeMdns()
    mdns.install(monkeypatch, mdns_manager)

    async def never_ready(zeroconf: object) -> None:
        raise NotRunningException

    monkeypatch.setattr(
        mdns_manager.AsyncZeroconf, "async_wait_for_start", never_ready, raising=False
    )
    with pytest.raises(Unavailable, match="mDNS did not start"):
        await search_network("_x._tcp.local.", 5, ignore)
