"""AIS target decoding, publication and registry lifecycle."""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio

import pytest
import voluptuous as vol
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from nmea2000 import backend, State, PhysicalQuantities
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.nmea2000 import async_setup_entry
from custom_components.nmea2000.ais import AISManager, validate_ais_options
from custom_components.nmea2000.const import (
    CONF_AIS_EXPIRY,
    CONF_AIS_MAX_TARGETS,
    CONF_AIS_MOVEMENT_METRES,
    CONF_AIS_TRACKERS,
    CONF_AIS_UNAVAILABLE,
    CONF_AIS_UPDATE_SECONDS,
    CONF_EXCLUDE_AIS,
    DOMAIN,
)
from custom_components.nmea2000.config_flow import GatewayType, _build_options_schema
from custom_components.nmea2000.hub import Hub

MMSI = 123456789
PGNS = {
    129038: (1, 28), 129039: (18, 26), 129040: (19, 54),
    129794: (5, 75), 129809: (24, 27), 129810: (24, 35),
}


def report(pgn=129038, mmsi=MMSI, **values):
    """Decode synthetic wire data, then set selected decoded fields."""
    message_id, size = PGNS[pgn]
    message = backend.decode(pgn, (message_id | (mmsi << 8)).to_bytes(size, "little"))
    assert message is not None
    fields = {field.id: field for field in message.fields}
    for key, value in values.items():
        if key.endswith("_raw"):
            fields[key[:-4]].raw_value = value
        else:
            fields[key].value = value
    return message


def receive(manager, now, message):
    with patch("custom_components.nmea2000.ais.dt_util.utcnow", return_value=now):
        manager.receive(message)


@pytest.fixture
async def hub(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2,
        data={
            "name": "AIS network", "gateway_type": "waveshare",
            "serial_port": "/dev/ttyUSB0", "exclude_AIS": True,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.nmea2000.async_setup_entry", async_setup_entry),
        patch("custom_components.nmea2000.hub.WaveShareNmea2000Gateway") as gateway,
    ):
        gateway.return_value.connect = AsyncMock()
        gateway.return_value.close = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry.runtime_data
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_real_platform_identity_metadata_and_source_separation(hass, hub):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report(129809, name="VESSEL @@@"))
    assert not manager.targets
    receive(manager, now, report(129039, sog=2.5, cog=1.0, heading=2.0))
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    state = hass.states.get(target.entity_id)
    assert state.attributes["mmsi"] == str(MMSI)
    assert state.attributes["vessel_role"] == "ais_target"
    assert state.attributes["vessel_name"] == "VESSEL"
    assert state.attributes["ais_class"] == "B"
    assert state.attributes["speed"] == 2.5
    assert state.attributes["course"] == pytest.approx(57.29578)
    assert state.attributes["heading"] == pytest.approx(114.59156)
    assert state.attributes["gps_accuracy"] is None
    receive(manager, now + timedelta(seconds=1), report(129810, callsign="CALL", length=12.3, beam=4.5))
    await manager.async_tick(now + timedelta(seconds=11))
    state = hass.states.get(target.entity_id)
    assert state.attributes["callsign"] == "CALL"
    assert state.attributes["length"] == 12.3
    assert state.attributes["beam"] == 4.5
    assert state.attributes["last_seen"] == now.isoformat()
    message = report(129039)
    message.source = 42
    receive(manager, now + timedelta(seconds=12), message)
    receive(manager, now, report(129039, mmsi=MMSI + 1))
    await hass.async_block_till_done()
    assert len(manager.targets) == 2
    assert manager.targets[MMSI].unique_id == f"{hub.entry.entry_id}_ais_{MMSI}"
    assert "callsign" not in manager.targets[MMSI + 1].extra_state_attributes
    other = AISManager(hass, MockConfigEntry(domain=DOMAIN))
    assert other.key(MMSI) != manager.key(MMSI)


@pytest.mark.parametrize(("pgn", "setting"), [
    (129038, None), (129039, None), (129040, None), (129039, False),
])
async def test_fresh_defaults_dispatch_ais_frames_without_field_sensors(hass, pgn, setting):
    data = _build_options_schema(GatewayType.WAVESHARE)({})
    assert data.pop(CONF_AIS_TRACKERS) is True
    assert data[CONF_EXCLUDE_AIS] is True
    if setting is not None:
        data[CONF_AIS_TRACKERS] = setting
    entry = MockConfigEntry(
        domain=DOMAIN, version=2,
        data={"name": "Fresh AIS", "gateway_type": "waveshare", **data},
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.nmea2000.async_setup_entry", async_setup_entry),
        patch("custom_components.nmea2000.hub.WaveShareNmea2000Gateway.connect", new_callable=AsyncMock),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        hub = entry.runtime_data
        gateway = hub.gateway
        try:
            message = report(pgn)
            message.source, message.destination, message.priority = 42, 255, 4
            # The real decoder needs the receiver's address claim for its network map.
            claim = backend.decode(60928, (13902754986686620056).to_bytes(8, "little"))
            claim.source, claim.destination, claim.priority = 42, 255, 6
            gateway.reader = asyncio.StreamReader()
            gateway.reader.feed_data(b"".join(
                gateway.encoder.encode(claim) + gateway.encoder.encode(message)
            ))
            gateway.reader.feed_eof()
            gateway._buffer = bytearray()
            while not gateway.reader.at_eof():
                await gateway._receive_impl()
            await asyncio.wait_for(gateway.queue.join(), timeout=1)
            await hass.async_block_till_done()
            trackers = hass.states.async_entity_ids("device_tracker")
            if setting is False:
                assert hub.ais is None
                assert not trackers
            else:
                target = hub.ais.targets[MMSI]
                assert trackers == [target.entity_id]
                state = hass.states.get(target.entity_id)
                assert state.attributes["mmsi"] == str(MMSI)
                assert state.attributes["latitude"] == 0
                assert state.attributes["longitude"] == 0
            assert not hub.sensors
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


@pytest.mark.parametrize("pgn", [129038, 129039, 129040])
async def test_supported_positions_and_atomic_unknown_dynamics(hass, hub, pgn):
    manager = hub.ais
    now = dt_util.utcnow()
    message = report(pgn, latitude=0.0, longitude=0.0, sog=3.0)
    receive(manager, now, message)
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    assert target.available and target.latitude == 0.0
    assert target.extra_state_attributes["speed"] == 3.0
    receive(manager, now + timedelta(seconds=11), report(pgn, sog=None, cog=None))
    state = hass.states.get(target.entity_id)
    assert "speed" not in state.attributes and "course" not in state.attributes


async def test_gateway_preferred_units_and_wire_unavailable_coordinates(hass, hub):
    """Exercise the decoder's actual conversion labels used by the hub."""
    manager = hub.ais
    now = dt_util.utcnow()
    message = report(cog=1.0, heading=2.0, sog=3.0)
    message.apply_preferred_units({
        PhysicalQuantities.ANGLE: "deg", PhysicalQuantities.SPEED: "kts",
    })
    receive(manager, now, message)
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    state = hass.states.get(target.entity_id)
    # Preferred-unit conversion rounds to 0.1 knot / whole degrees upstream.
    assert state.attributes["speed"] == pytest.approx(2.98377778)
    assert state.attributes["course"] == 57.0
    assert state.attributes["heading"] == 115.0
    # NMEA 2000 unavailable signed-32 coordinate sentinels, wire order.
    payload = bytearray((1 | (MMSI << 8)).to_bytes(28, "little"))
    payload[5:13] = bytes.fromhex("ffffff7fffffff7f")
    unavailable = backend.decode(129038, payload)
    fields = {field.id: field for field in unavailable.fields}
    assert fields["latitude"].value is None and fields["longitude"].value is None
    receive(manager, now + timedelta(minutes=9), unavailable)
    assert target.last_seen == now
    await manager.async_tick(now + timedelta(minutes=10))
    assert not target.available


@pytest.mark.parametrize("values", [
    {"latitude": None}, {"latitude": float("nan")}, {"longitude": float("inf")},
    {"latitude": 91}, {"longitude": 181}, {"latitude": True},
    {"aisTransceiverInformation_raw": 2}, {"aisTransceiverInformation_raw": 3},
    {"aisTransceiverInformation_raw": 4}, {"aisTransceiverInformation_raw": 7},
    {"messageId_raw": 18},
])
async def test_invalid_or_own_transmitter_reports_never_renew(hass, hub, values):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report())
    await hass.async_block_till_done()
    receive(manager, now + timedelta(minutes=9), report(**values))
    assert manager.targets[MMSI].last_seen == now
    await manager.async_tick(now + timedelta(minutes=10))
    target = manager.targets[MMSI]
    assert not target.available and target.latitude is None and target.longitude is None
    assert "latitude" not in hass.states.get(target.entity_id).attributes


@pytest.mark.parametrize("mmsi", [0, 1000000000])
async def test_invalid_mmsi_never_discovers(hass, hub, mmsi):
    hub.ais.receive(report(mmsi=mmsi))
    assert not hub.ais.targets


async def test_throttle_coalesces_stationary_and_movement_reports(hass, hub):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report())
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    with patch.object(target, "async_write_ha_state") as write:
        receive(manager, now, report())
        await manager.async_tick(now)
        write.assert_not_called()
        receive(manager, now + timedelta(seconds=1), report(sog=2.0))
        receive(manager, now + timedelta(seconds=2), report(sog=3.0))
        await manager.async_tick(now + timedelta(seconds=9))
        write.assert_not_called()
        await manager.async_tick(now + timedelta(seconds=10))
        write.assert_called_once()
        assert target.extra_state_attributes["last_seen"] == (now + timedelta(seconds=2)).isoformat()
        write.reset_mock()
        receive(manager, now + timedelta(seconds=11), report(latitude=0.001))
        write.assert_called_once()
        write.reset_mock()
        await manager.async_tick(now + timedelta(seconds=30))
        write.assert_not_called()
        receive(manager, now + timedelta(seconds=31), report(latitude=0.001))
        write.assert_called_once()


async def test_expiry_removes_only_owned_registry_objects_and_reappears(hass, hub):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report())
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    registry = er.async_get(hass)
    entry = registry.async_get(target.entity_id)
    old_device = entry.device_id
    # A different entity attached to this AIS device must protect the device.
    unrelated = registry.async_get_or_create(
        "sensor", DOMAIN, "unrelated", config_entry=hub.entry, device_id=old_device,
    )
    await manager.async_tick(now + timedelta(minutes=59))
    assert registry.async_get(target.entity_id) is not None
    receive(manager, now + timedelta(minutes=59), report(129794, name="STATIC ONLY"))
    await manager.async_tick(now + timedelta(minutes=60))
    await hass.async_block_till_done()
    assert not manager.targets
    assert registry.async_get(target.entity_id) is None
    assert registry.async_get(unrelated.entity_id) is not None
    assert dr.async_get(hass).async_get(old_device) is not None
    registry.async_remove(unrelated.entity_id)
    receive(manager, now + timedelta(minutes=61), report())
    await hass.async_block_till_done()
    assert manager.targets[MMSI].unique_id == target.unique_id
    new = manager.targets[MMSI]
    await manager.async_tick(now + timedelta(minutes=121))
    await hass.async_block_till_done()
    assert registry.async_get(new.entity_id) is None
    assert dr.async_get(hass).async_get(old_device) is None


async def test_disconnect_pending_update_and_unload_cleanup(hass, hub):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report())
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    receive(manager, now + timedelta(seconds=1), report(latitude=0.00001))
    await hub.status_callback(State.DISCONNECTED)
    await hub.status_callback(State.CONNECTED)
    await manager.async_tick(now + timedelta(seconds=20))
    assert not target.available and target.latitude is None
    await hass.config_entries.async_unload(hub.entry.entry_id)
    assert manager._cancel_tick is None and manager._closed
    manager.receive(report())
    assert not target.available


async def test_registered_timer_clears_stale_coordinates(hass, hub, freezer):
    now = dt_util.utcnow()
    receive(hub.ais, now, report())
    await hass.async_block_till_done()
    target = hub.ais.targets[MMSI]
    assert target.available
    later = now + timedelta(minutes=10, seconds=1)
    freezer.move_to(later)
    async_fire_time_changed(hass, later)
    await hass.async_block_till_done()
    assert not target.available
    assert target.latitude is None and target.longitude is None


async def test_actual_entry_reload_waits_for_new_position(hass, hub):
    now = dt_util.utcnow()
    receive(hub.ais, now, report(latitude=1.0, longitude=2.0))
    await hass.async_block_till_done()
    target = hub.ais.targets[MMSI]
    entity_id = target.entity_id
    assert await hass.config_entries.async_unload(hub.entry.entry_id)
    assert await hass.config_entries.async_setup(hub.entry.entry_id)
    await hass.async_block_till_done()
    new_hub = hub.entry.runtime_data
    restored = new_hub.ais.targets[MMSI]
    assert restored.entity_id == entity_id
    assert not restored.available and restored.latitude is None
    assert restored.last_seen == now
    receive(new_hub.ais, now + timedelta(seconds=1), report())
    assert restored.available


async def test_reload_restores_retention_not_position_and_disabled_targets_expire(hass, hub, freezer):
    manager = hub.ais
    now = dt_util.utcnow()
    receive(manager, now, report())
    await hass.async_block_till_done()
    target = manager.targets[MMSI]
    registry = er.async_get(hass)
    device_id = registry.async_get(target.entity_id).device_id
    registry.async_update_entity(target.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert not target.ready
    latest = now + timedelta(seconds=1)
    with patch.object(target, "async_write_ha_state") as write:
        receive(manager, latest, report())
        write.assert_not_called()
    freezer.move_to(latest)
    await manager.async_close()
    restored = AISManager(hass, hub.entry)
    added = MagicMock()
    await restored.async_setup(added)
    assert restored.targets[MMSI].last_seen == latest
    assert not restored.targets[MMSI].available
    assert restored.targets[MMSI].latitude is None
    await restored.async_tick(latest + timedelta(minutes=60))
    assert registry.async_get(target.entity_id) is None
    assert dr.async_get(hass).async_get(device_id) is None
    await restored.async_close()


async def test_cap_and_static_cache_are_bounded_and_do_not_evict_live_targets(hass, hub):
    manager = hub.ais
    manager.limit = 2
    now = dt_util.utcnow()
    for offset in range(10):
        receive(manager, now, report(129809, mmsi=MMSI + offset, name=f"Target {offset}"))
    assert list(manager.metadata) == [MMSI + 8, MMSI + 9]
    for offset in range(3):
        receive(manager, now, report(mmsi=MMSI + offset))
    await hass.async_block_till_done()
    assert list(manager.targets) == [MMSI, MMSI + 1]
    await manager.async_tick(now + timedelta(minutes=60))
    assert not manager.targets and not manager.metadata
    receive(manager, now + timedelta(minutes=61), report(mmsi=MMSI + 2))
    assert list(manager.targets) == [MMSI + 2]


@pytest.mark.parametrize(("configured", "limit"), [(None, 50), (200, 200)])
async def test_default_target_cap_and_explicit_limit(hass, configured, limit):
    entry = MockConfigEntry(
        domain=DOMAIN, data={} if configured is None else {CONF_AIS_MAX_TARGETS: configured},
    )
    manager = AISManager(hass, entry)
    await manager.async_setup(MagicMock())
    try:
        now = dt_util.utcnow()
        for offset in range(limit + 1):
            receive(manager, now, report(mmsi=MMSI + offset))
        assert list(manager.targets) == list(range(MMSI, MMSI + limit))
    finally:
        await manager.async_close()


async def test_checkpoint_not_postponed_by_continuous_positions(hass, hub):
    manager = hub.ais
    now = dt_util.utcnow()
    with patch.object(manager._store, "async_save", new_callable=AsyncMock) as save:
        for second in range(32):
            receive(manager, now + timedelta(seconds=second), report())
            await manager.async_tick(now + timedelta(seconds=second))
        save.assert_awaited_once()
        assert save.call_args.args[0][str(MMSI)] == (now + timedelta(seconds=30)).isoformat()


@patch("custom_components.nmea2000.hub.WaveShareNmea2000Gateway")
@pytest.mark.parametrize("setting", [None, True, False])
async def test_hub_filters_allow_trackers_without_ais_sensors(gateway, hass, setting):
    gateway.return_value.close = AsyncMock()
    entry = MockConfigEntry(domain=DOMAIN, data={
        "name": "Test", "gateway_type": "waveshare", "serial_port": "port",
        "exclude_AIS": True, "pgn_exclude": "129039",
        "manufacturer_codes_include": ["Garmin"],
    } | ({} if setting is None else {CONF_AIS_TRACKERS: setting}))
    hub = Hub(hass, entry)
    kwargs = gateway.call_args.kwargs
    assert (129038 in kwargs["exclude_pgns"]) is (setting is False)
    assert 129039 in kwargs["exclude_pgns"]
    assert kwargs["include_manufacturer_code"] == ["Garmin"]
    hub.async_add_entities = MagicMock()
    if setting is not False:
        await hub.ais.async_setup(MagicMock())
        assert not hub.ais.targets
    else:
        assert hub.ais is None
    await hub.receive_callback(report())
    if setting is not False:
        assert MMSI in hub.ais.targets
    else:
        assert hub.ais is None
        assert not hass.states.async_entity_ids("device_tracker")
    assert not hub.sensors
    hub.async_add_entities.assert_not_called()
    await hub.stop(None)
    entry2 = MockConfigEntry(domain=DOMAIN, data={
        **entry.data, CONF_AIS_TRACKERS: False, "pgn_include": "129025",
    })
    hub2 = Hub(hass, entry2)
    assert hub2.ais is None
    assert gateway.call_args.kwargs["include_pgns"] == [129025]
    await hub2.stop(None)


@pytest.mark.parametrize("data", [
    {CONF_AIS_UNAVAILABLE: 11, CONF_AIS_EXPIRY: 10},
    {CONF_AIS_MAX_TARGETS: 0}, {CONF_AIS_MAX_TARGETS: 2001},
    {CONF_AIS_UPDATE_SECONDS: 0}, {CONF_AIS_MOVEMENT_METRES: 0},
])
def test_invalid_ais_settings(data):
    with pytest.raises(vol.Invalid):
        validate_ais_options(data)
