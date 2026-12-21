"""What a search for MQTT brokers and Home Assistant says of those that answer."""

from dataclasses import replace
from ipaddress import IPv4Address

import pytest

from ledfx import mdns_manager
from ledfx.errors import Unavailable
from ledfx.mqtt_discovery import (
    BROKER_SERVICE,
    HOME_ASSISTANT_SERVICE,
    FoundBroker,
    FoundHomeAssistant,
    find_mqtt,
)
from tests.test_utilities.fake_mdns import Advertised, FakeMdns

BROKER = Advertised(
    f"Mosquitto on nas.{BROKER_SERVICE}",
    "nas.local.",
    IPv4Address("192.0.2.5"),
    port=1884,
)
# As Home Assistant's own code fills it in.
HOME_ASSISTANT = Advertised(
    f"Our house.{HOME_ASSISTANT_SERVICE}",
    "0123abcd.local.",
    IPv4Address("192.0.2.6"),
    port=8123,
    properties={
        "location_name": "Our house",
        "uuid": "0123abcd",
        "version": "2026.12.1",
        "external_url": "https://secret.example.com",
        "internal_url": "http://192.0.2.6:8123",
        "base_url": "https://secret.example.com",
    },
)


async def search(
    monkeypatch: pytest.MonkeyPatch, *services: Advertised
) -> list[FoundBroker | FoundHomeAssistant]:
    mdns = FakeMdns(*services)
    mdns.install(monkeypatch, mdns_manager)
    found: list[FoundBroker | FoundHomeAssistant] = []
    await find_mqtt(found, seconds=0.05)
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)
    return sorted(found, key=lambda one: one.address)


async def test_it_reports_brokers_and_home_assistant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await search(monkeypatch, HOME_ASSISTANT, BROKER) == [
        FoundBroker("broker", "Mosquitto on nas", "192.0.2.5", 1884),
        FoundHomeAssistant(
            "home_assistant", "Our house", "192.0.2.6", "http://192.0.2.6:8123"
        ),
    ]


async def test_a_broker_that_says_little_has_the_usual_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bare = replace(BROKER, address=None, port=None)
    assert await search(monkeypatch, bare) == [
        FoundBroker("broker", "Mosquitto on nas", "nas.local", 1883)
    ]


@pytest.mark.parametrize(
    "sent",
    [
        None,
        "",
        "javascript:alert(1)",
        "http://",
        "http://[broken",
        "http://home.local/\n",
    ],
)
async def test_it_offers_no_link_that_a_browser_should_not_open(
    monkeypatch: pytest.MonkeyPatch, sent: str | None
) -> None:
    odd = replace(HOME_ASSISTANT, properties={"internal_url": sent})
    assert await search(monkeypatch, odd) == [
        FoundHomeAssistant("home_assistant", "Our house", "192.0.2.6", None)
    ]


async def test_it_says_when_the_network_can_not_be_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_network() -> None:
        raise OSError(101, "Network is unreachable")

    monkeypatch.setattr(mdns_manager, "AsyncZeroconf", no_network)
    with pytest.raises(Unavailable, match="Network is unreachable"):
        await find_mqtt([], seconds=0.05)
