"""Tests for NMEA 2000 integration setup."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.nmea2000 import (
    async_migrate_entry,
    async_remove_config_entry_device,
    async_setup_entry,
)
from custom_components.nmea2000.const import CONF_AIS_MAX_TARGETS, CONF_AIS_TRACKERS, DOMAIN


async def test_remove_config_entry_device(hass):
    """Integration devices can be removed."""
    assert await async_remove_config_entry_device(hass, MagicMock(), MagicMock())


@pytest.mark.parametrize("old_choice", [None, False, True])
async def test_migration_enables_ais_once_and_preserves_other_settings(hass, old_choice):
    data = {
        "name": "AIS", "gateway_type": "waveshare", "serial_port": "/dev/ttyUSB0",
        CONF_AIS_MAX_TARGETS: 200, "exclude_AIS": True,
    }
    if old_choice is not None:
        data[CONF_AIS_TRACKERS] = old_choice
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, data=data,
        options={CONF_AIS_TRACKERS: False, "unrelated": "keep"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.version == 3
    assert entry.data == {**data, CONF_AIS_TRACKERS: True}
    assert entry.options == {"unrelated": "keep"}


async def test_post_migration_opt_out_survives_reload_and_restart(hass):
    entry = MockConfigEntry(
        domain=DOMAIN, version=2,
        data={"name": "AIS", "gateway_type": "waveshare", "serial_port": "/dev/ttyUSB0",
              CONF_AIS_TRACKERS: False},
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
        assert entry.version == 3
        assert entry.runtime_data.ais is not None
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"], {"serial_port": "/dev/ttyUSB0", CONF_AIS_TRACKERS: False},
        )
        await hass.async_block_till_done()
        assert entry.data[CONF_AIS_TRACKERS] is False
        assert entry.runtime_data.ais is None
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.data[CONF_AIS_TRACKERS] is False
        assert entry.runtime_data.ais is None
        saved = entry.as_dict()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await hass.config_entries.async_remove(entry.entry_id)
        restored = MockConfigEntry(
            domain=DOMAIN, entry_id=saved["entry_id"], version=saved["version"],
            minor_version=saved["minor_version"], data=saved["data"], options=saved["options"],
        )
        restored.add_to_hass(hass)
        assert await async_migrate_entry(hass, restored)
        assert await hass.config_entries.async_setup(restored.entry_id)
        await hass.async_block_till_done()
        assert restored.version == 3
        assert restored.data[CONF_AIS_TRACKERS] is False
        assert restored.runtime_data.ais is None
        assert await hass.config_entries.async_unload(restored.entry_id)
        await hass.async_block_till_done()
