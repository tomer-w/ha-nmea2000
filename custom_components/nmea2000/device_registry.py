"""Resolve gateway device links within a config entry."""

from typing import TypedDict

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


class ViaDeviceInfo(TypedDict, total=False):
    via_device_id: str


def via_device_info(entity: Entity, name: str | None) -> ViaDeviceInfo:
    """Resolve the gateway in this entity's config entry on scoped registries."""
    if name is None:
        return {}
    entry = entity.platform.config_entry
    if entry is None:
        raise HomeAssistantError("NMEA 2000 device requires a config entry")
    parent = dr.async_get(entity.hass).async_get_device_by_identifier(
        (DOMAIN, name), entry.entry_id
    )
    if parent is None:
        raise HomeAssistantError(f"NMEA 2000 gateway device is not registered: {name}")
    return {"via_device_id": parent.id}
