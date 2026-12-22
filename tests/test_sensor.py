"""Tests for the NMEA2000Sensor entity."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import pytest
from homeassistant.components.sensor import SensorStateClass
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nmea2000.const import DOMAIN
from custom_components.nmea2000.device_registry import via_device_info
from custom_components.nmea2000.NMEA2000Sensor import NMEA2000Sensor


async def test_sensor_init_numeric(hass):
    """Test sensor initialization with numeric state."""
    sensor = NMEA2000Sensor(
        sensor_id="test_sensor",
        friendly_name="Temperature",
        initial_state=25.5,
        unit_of_measurement="°C",
        device_name="Test Device",
    )
    assert sensor.native_value == 25.5
    assert sensor._attr_name == "Temperature"
    assert sensor._attr_unique_id == "test_sensor"
    assert sensor.available is True


async def test_sensor_init_string(hass):
    """Test sensor initialization with string state."""
    sensor = NMEA2000Sensor(
        sensor_id="test_state",
        friendly_name="Status",
        initial_state="Running",
        device_name="Test Device",
    )
    assert sensor.native_value == "Running"
    assert sensor.available is True


async def test_sensor_init_none_unavailable(hass):
    """Test sensor with None initial state is unavailable."""
    sensor = NMEA2000Sensor(
        sensor_id="test_null",
        friendly_name="Empty",
        initial_state=None,
        device_name="Test Device",
    )
    assert sensor.available is False


async def test_sensor_str_repr(hass):
    """Test sensor string representation."""
    sensor = NMEA2000Sensor(
        sensor_id="test_repr",
        friendly_name="Wind Speed",
        initial_state=12.3,
        unit_of_measurement="kts",
        device_name="Gateway",
    )
    s = str(sensor)
    assert "Wind Speed" in s
    assert "12.3" in s


async def test_sensor_set_state_not_ready(hass):
    """Test set_state does nothing when sensor is not ready."""
    sensor = NMEA2000Sensor(
        sensor_id="test_not_ready",
        friendly_name="Test",
        initial_state=0,
        device_name="Device",
    )
    sensor.set_state(42)
    # Should not update because _ready is False (never added to hass)
    assert sensor.native_value == 0


async def test_sensor_set_state_ready(hass):
    """Test set_state updates value when sensor is ready."""
    sensor = NMEA2000Sensor(
        sensor_id="test_ready",
        friendly_name="Test",
        initial_state=0,
        device_name="Device",
    )
    sensor._ready = True
    sensor.async_schedule_update_ha_state = MagicMock()
    sensor.set_state(42)
    assert sensor.native_value == 42


async def test_sensor_update_availability_not_ready(hass):
    """Test update_availability does nothing when not ready."""
    sensor = NMEA2000Sensor(
        sensor_id="test_avail",
        friendly_name="Test",
        initial_state=0,
        device_name="Device",
    )
    # Should not crash
    sensor.update_availability()


async def test_sensor_via_device(hass):
    """Test sensor with via_device creates proper device info."""
    sensor = NMEA2000Sensor(
        sensor_id="test_via",
        friendly_name="Test",
        initial_state=0,
        device_name="SubDevice",
        via_device="MainGateway",
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    parent = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "MainGateway")},
        name="MainGateway",
    )
    sensor.hass = hass
    sensor.platform = SimpleNamespace(config_entry=entry)
    if create := getattr(devices, "async_get_or_create_from_info", None):
        device = create(config_entry_id=entry.entry_id, device_info=sensor.device_info)
    else:
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id, **sensor.device_info,
        )
    assert device.via_device_id == parent.id


async def test_scoped_parent_lookup_never_uses_deprecated_via_device(hass):
    """New registries must resolve the parent within the entity's own entry."""
    sensor = NMEA2000Sensor(
        sensor_id="latitude", friendly_name="Latitude", initial_state=1,
        device_name="Position", via_device="Gateway",
    )
    sensor.hass = hass
    sensor.platform = SimpleNamespace(config_entry=SimpleNamespace(entry_id="network"))
    parent = SimpleNamespace(id="parent-device")
    with (
        patch.object(dr.DeviceRegistry, "async_get_device_by_identifier", create=True) as lookup,
        patch.object(dr.DeviceRegistry, "async_get_device", side_effect=AssertionError("Unscoped lookup")),
    ):
        lookup.return_value = parent
        assert via_device_info(sensor, "Gateway") == {"via_device_id": "parent-device"}
        lookup.assert_called_once_with((DOMAIN, "Gateway"), "network")
        lookup.return_value = None
        with pytest.raises(HomeAssistantError, match="gateway device is not registered"):
            via_device_info(sensor, "Gateway")


async def test_sensor_custom_update_frequency(hass):
    """Test sensor with custom update frequency."""
    freq = timedelta(seconds=10)
    sensor = NMEA2000Sensor(
        sensor_id="test_freq",
        friendly_name="Test",
        initial_state=0,
        device_name="Device",
        update_frequncy=freq,
    )
    assert sensor.update_frequncy == freq


async def test_sensor_custom_ttl(hass):
    """Test sensor with custom TTL."""
    ttl = timedelta(seconds=30)
    sensor = NMEA2000Sensor(
        sensor_id="test_ttl",
        friendly_name="Test",
        initial_state=0,
        device_name="Device",
        ttl=ttl,
    )
    # TTL is multiplied by UNAVAILABLE_FACTOR (10)
    assert sensor.ttl == ttl * 10


async def test_sensor_hyphenated_id_sanitized(hass):
    """Test that hyphens in sensor_id are replaced with underscores in unique_id."""
    sensor = NMEA2000Sensor(
        sensor_id="yden-02_126993_heartbeat",
        friendly_name="Heartbeat",
        initial_state=0,
        device_name="Test Device",
    )
    assert "-" not in sensor._attr_unique_id
    assert sensor._attr_unique_id == "yden_02_126993_heartbeat"


async def test_sensor_multiple_special_chars_sanitized(hass):
    """Test that both spaces and hyphens are sanitized in unique_id."""
    sensor = NMEA2000Sensor(
        sensor_id="MY-DEVICE name-test",
        friendly_name="Test",
        initial_state=0,
        device_name="Test Device",
    )
    assert "-" not in sensor._attr_unique_id
    assert " " not in sensor._attr_unique_id
    assert sensor._attr_unique_id == "my_device_name_test"


async def test_sensor_is_numeric_overrides_isinstance(hass):
    """Test that is_numeric parameter overrides isinstance check."""
    # String value but is_numeric=True should get state_class
    sensor = NMEA2000Sensor(
        sensor_id="test_numeric_override",
        friendly_name="Numeric Override",
        initial_state="42",
        unit_of_measurement="°C",
        device_name="Test Device",
        is_numeric=True,
    )
    assert sensor._attr_state_class == SensorStateClass.MEASUREMENT
    assert sensor._attr_native_unit_of_measurement == "°C"


async def test_sensor_is_numeric_false_overrides_isinstance(hass):
    """Test that is_numeric=False prevents state_class even for numeric values."""
    sensor = NMEA2000Sensor(
        sensor_id="test_not_numeric",
        friendly_name="Not Numeric",
        initial_state=42,
        unit_of_measurement="°C",
        device_name="Test Device",
        is_numeric=False,
    )
    assert not hasattr(sensor, "_attr_state_class")
    assert not hasattr(sensor, "_attr_native_unit_of_measurement")
