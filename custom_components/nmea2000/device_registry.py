"""Device registry compatibility without changing device identifiers."""

from typing import TypedDict

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


class ViaDeviceInfo(TypedDict, total=False):
    via_device: tuple[str, str]
    via_device_id: str


def via_device_info(entity: Entity, name: str | None) -> ViaDeviceInfo:
    """Resolve the gateway in this entity's config entry on scoped registries."""
    if name is None:
        return {}
    if not hasattr(dr.DeviceRegistry, "async_get_device_by_identifier"):
        return {"via_device": (DOMAIN, name)}
    entry = entity.platform.config_entry
    if entry is None:
        raise HomeAssistantError("NMEA 2000 device requires a config entry")
    parent = dr.async_get(entity.hass).async_get_device_by_identifier(
        (DOMAIN, name), entry.entry_id
    )
    if parent is None:
        raise HomeAssistantError(f"NMEA 2000 gateway device is not registered: {name}")
    return {"via_device_id": parent.id}


def get_owned_device(
    registry: dr.DeviceRegistry, identifier: tuple[str, str], entry_id: str
) -> dr.DeviceEntry | None:
    """Find only this entry's device, retaining the legacy shared-device guard."""
    if lookup := getattr(registry, "async_get_device_by_identifier", None):
        device = lookup(identifier, entry_id)
        if device is not None and device.config_entry_id == entry_id:
            return device
    else:
        device = registry.async_get_device(identifiers={identifier})
        if device is not None and device.config_entries == {entry_id}:
            return device
    return None
