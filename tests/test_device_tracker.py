"""Independent position streams and HA freshness behavior."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import Event, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from nmea2000 import NMEA2000Field, NMEA2000Message, State, backend
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.nmea2000.const import DOMAIN
from custom_components.nmea2000 import async_setup_entry
from custom_components.nmea2000.device_tracker import NMEA2000Tracker
from custom_components.nmea2000.hub import Hub
from custom_components.nmea2000.NMEA2000Sensor import NMEA2000Sensor


def position(pgn=129025, latitude=1.0, longitude=2.0):
    message = NMEA2000Message(
        PGN=pgn,
        fields=[
            NMEA2000Field("latitude", value=latitude, unit_of_measurement="deg"),
            NMEA2000Field("longitude", value=longitude, unit_of_measurement="deg"),
        ],
    )
    message.source_iso_name = SimpleNamespace(
        name=13902754986686620056,
        manufacturer_code="Garmin",
        device_function="Display",
        unique_number=2040216,
    )
    message.source = 12
    return message


def tracker(hass, pgn=129025):
    entity = NMEA2000Tracker(
        "entry", position().source_iso_name, pgn, "Position device", "Gateway",
    )
    entity.hass = hass
    entity.entity_id = f"device_tracker.position_{pgn}"
    entity.ready = True
    return entity


async def test_stationary_samples_report_without_fake_optional_fields(hass):
    entity = tracker(hass)
    reports = []

    @callback
    def reported(event: Event):
        reports.append(event)

    @callback
    def report_filter(data):
        return data["entity_id"] == entity.entity_id

    cancel = hass.bus.async_listen(
        "state_reported", reported, event_filter=report_filter,
    )
    cancel_changed = hass.bus.async_listen(
        "state_changed", reported, event_filter=report_filter,
    )
    entity.receive(position())
    entity.receive(position())
    await hass.async_block_till_done()
    state = hass.states.get(entity.entity_id)
    assert len(reports) == 2
    assert state.attributes["latitude"] == 1.0
    assert state.attributes["vessel_role"] == "own_ship"
    assert state.attributes.get("gps_accuracy") is None
    for key in ("last_fix_at", "speed", "course"):
        assert key not in state.attributes
    cancel()
    cancel_changed()
    entity.invalidate()


@pytest.mark.parametrize("lat,lon", [(None, 2), (float("nan"), 2), (91, 2), (1, 181), (True, 2)])
async def test_invalid_coordinates_clear_position(hass, lat, lon):
    entity = tracker(hass)
    entity.receive(position())
    entity.receive(position(latitude=lat, longitude=lon))
    assert not entity.available
    assert entity.latitude is None and entity.longitude is None
    assert hass.states.get(entity.entity_id).state == "unavailable"


async def test_timeout_clears_stationary_position(hass):
    entity = tracker(hass)
    now = dt_util.utcnow()
    entity.receive(position(latitude=0, longitude=0))
    assert entity.available
    async_fire_time_changed(hass, now + timedelta(seconds=29))
    await hass.async_block_till_done()
    assert entity.available
    async_fire_time_changed(hass, now + timedelta(seconds=31))
    await hass.async_block_till_done()
    assert not entity.available
    assert entity.latitude is None


async def test_decoded_unavailable_position_clears_fix(hass):
    entity = tracker(hass)
    entity.receive(position())
    entity.receive(backend.decode(129025, bytes.fromhex("ffffff7fffffff7f")))
    assert not entity.available
    assert entity.latitude is None and entity.longitude is None


async def test_remove_cancels_position_timeout(hass):
    entity = tracker(hass)
    entity.receive(position())
    await entity.async_will_remove_from_hass()
    assert entity._cancel_timeout is None


async def test_gnss_own_time_and_no_fix(hass):
    entity = tracker(hass, 129029)
    message = backend.decode(129029, bytes(43))
    fields = {field.id: field for field in message.fields}
    fields["method"].raw_value = 1
    entity.receive(message)
    assert entity.available
    first = entity.extra_state_attributes["last_fix_at"]
    with patch.object(entity, "async_write_ha_state") as write:
        entity.receive(message)
        write.assert_not_called()
    assert entity.extra_state_attributes["last_fix_at"] == first
    fields["method"].raw_value = 0
    entity.receive(message)
    assert not entity.available
    assert "last_fix_at" not in entity.extra_state_attributes


@patch("custom_components.nmea2000.hub.WaveShareNmea2000Gateway")
async def test_discovery_is_source_plus_pgn_and_disconnect_invalidates(gateway, hass):
    gateway.return_value.close = AsyncMock()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"name": "Test", "gateway_type": "waveshare",
              "serial_port": "/dev/ttyUSB0"},
    )
    hub = Hub(hass, entry)
    hub.async_add_trackers = MagicMock()
    message = position()
    hub._receive_tracker(message)
    first = next(iter(hub.trackers.values()))
    sensor = NMEA2000Sensor(
        sensor_id="latitude", friendly_name="Latitude", initial_state=1,
        device_name=hub._message_device_name(message), via_device=hub.device_name,
        manufacturer=str(message.source_iso_name),
    )
    first.hass = sensor.hass = hass
    first.platform = sensor.platform = SimpleNamespace(config_entry=entry)
    entry.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, hub.device_name)},
    )
    assert first.device_info == sensor.device_info
    first.hass = hass
    first.entity_id = "device_tracker.first"
    first.ready = True
    hub._receive_tracker(message)
    assert first.available
    first_id = first.unique_id
    message.source = 13
    hub._receive_tracker(message)
    assert first.unique_id == first_id
    message.PGN = 129029
    hub._receive_tracker(message)
    message.source_iso_name.name += 1
    hub._receive_tracker(message)
    assert len(hub.trackers) == 3
    message.PGN = 129026
    hub._receive_tracker(message)
    message.PGN = 129038
    hub._receive_tracker(message)
    assert len(hub.trackers) == 3
    message.PGN = 129025
    message.source_iso_name.name = 13902754986686620056
    hub._receive_tracker(message)
    assert first.available
    await hub.status_callback(State.DISCONNECTED)
    assert not first.available
    await hub.status_callback(State.CONNECTED)
    assert not first.available


@patch("custom_components.nmea2000.hub.WaveShareNmea2000Gateway")
@pytest.mark.parametrize("pgn", [129025, 129029])
async def test_existing_entries_automatically_discover_trackers(gateway, hass, pgn):
    gateway.return_value.close = AsyncMock()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"name": "Test", "gateway_type": "waveshare", "serial_port": "/dev/ttyUSB0"},
    )
    hub = Hub(hass, entry)
    hub.async_add_trackers = MagicMock()
    hub._receive_tracker(position(pgn))
    hub.async_add_trackers.assert_called_once()
    assert len(hub.trackers) == 1
    await hub.stop(None)
    gateway.return_value.close.assert_awaited_once()


async def test_registered_tracker_and_sensors_keep_same_gateway_topology(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2,
        data={"name": "Test", "gateway_type": "waveshare", "serial_port": "/dev/ttyUSB0"},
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
        hub = entry.runtime_data
        message = position()
        await hub.receive_callback(message)
        await hass.async_block_till_done()
        entity = next(iter(hub.trackers.values()))
        sensors = [
            sensor for sensor in hub.sensors.values()
            if sensor._device_name == hub._message_device_name(message)
        ]
        assert sensors
        assert entity.registry_entry.device_id == sensors[0].registry_entry.device_id
        device = dr.async_get(hass).async_get(entity.registry_entry.device_id)
        assert device.identifiers == {(DOMAIN, hub._message_device_name(message))}
        assert device.via_device_id == hub.state_sensor.registry_entry.device_id
        assert entity.unique_id == f"{entry.entry_id}_{message.source_iso_name.name}_129025"
        assert await hass.config_entries.async_unload(entry.entry_id)
