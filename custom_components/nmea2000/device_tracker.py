"""Independent own-ship position trackers for each source and PGN."""

from collections.abc import Callable
from datetime import date, datetime, time, timezone
import logging
import math
from typing import TypeGuard
from nmea2000 import IsoName, NMEA2000Message

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN
from .device_registry import via_device_info

_LOGGER = logging.getLogger(__name__)
POSITION_TIMEOUT = 30
POSITION_PGNS = {129025, 129029}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Register tracker discovery before the gateway starts."""
    entry.runtime_data.async_add_trackers = async_add_entities
    if entry.runtime_data.ais is not None:
        await entry.runtime_data.ais.async_setup(async_add_entities)


class NMEA2000Tracker(TrackerEntity):
    """A position stream, never enriched with fields from another PGN."""

    _attr_should_poll = False
    _attr_available = False

    def __init__(
        self, entry_id: str, iso_name: IsoName, pgn: int,
        device_name: str, via_device: str,
    ) -> None:
        source_name = (
            f"{iso_name.manufacturer_code} {iso_name.device_function} "
            f"{iso_name.unique_number}"
        )
        self._attr_unique_id = f"{entry_id}_{iso_name.name}_{pgn}"
        self._attr_name = f"{source_name} PGN {pgn}"
        self._device_name = device_name
        self._manufacturer = str(iso_name)
        self._via_device = via_device
        self._attr_extra_state_attributes = {
            "vessel_role": "own_ship",
            "position_pgn": pgn,
            "source_iso_name": str(iso_name.name),
            "position_freshness": "receiver_time" if pgn == 129029 else "receipt",
            # HA needs a numeric radius internally for zones, but no measured
            # accuracy is available; override its public default of zero.
            "gps_accuracy": None,
        }
        self._pgn = pgn
        self._latitude: float | None = None
        self._longitude: float | None = None
        self._last_fix: datetime | None = None
        self._cancel_timeout: Callable[[], None] | None = None
        self.ready = False

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_name)},
            name=self._device_name,
            model=self._device_name,
            manufacturer=self._manufacturer,
            **via_device_info(self, self._via_device),
        )

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        return self._latitude

    @property
    def longitude(self) -> float | None:
        return self._longitude

    @callback
    def invalidate(self, _now: datetime | None = None) -> None:
        """Clear position without rewriting cached coordinates as fresh."""
        if self._cancel_timeout is not None:
            self._cancel_timeout()
            self._cancel_timeout = None
        self._latitude = self._longitude = None
        self._attr_extra_state_attributes.pop("last_fix_at", None)
        was_available = self._attr_available
        self._attr_available = False
        if was_available and self.ready and self.hass is not None:
            self.async_write_ha_state()

    @callback
    def receive(self, message: NMEA2000Message) -> None:
        """Accept one atomic position sample from this stream."""
        if message.PGN != self._pgn:
            return
        fields = {field.id: field for field in message.fields}
        latitude = fields.get("latitude")
        longitude = fields.get("longitude")
        lat = latitude.value if latitude is not None else None
        lon = longitude.value if longitude is not None else None
        if (
            not self._coordinate(lat, 90)
            or not self._coordinate(lon, 180)
            or latitude is None
            or latitude.unit_of_measurement != "deg"
            or longitude is None
            or longitude.unit_of_measurement != "deg"
        ):
            _LOGGER.debug("Invalid coordinates for %s", self.unique_id)
            self.invalidate()
            return

        if self._pgn == 129029:
            method = fields.get("method")
            integrity = fields.get("integrity")
            # PGN 129029 methods: 1 GNSS fix, 2 DGNSS fix, 3 Precise GNSS,
            # 4 RTK Fixed Integer, 5 RTK float. Exclude no GNSS, estimated
            # (dead reckoning), manual input, simulation and unknown methods.
            # Integrity: 0 No integrity checking, 1 Safe.
            if (
                method is None
                or method.raw_value not in (1, 2, 3, 4, 5)
                or integrity is None
                or integrity.raw_value not in (0, 1)
            ):
                self.invalidate()
                return
            date_field = fields.get("date")
            time_field = fields.get("time")
            if (
                date_field is None or time_field is None
                or not isinstance(date_field.value, date)
                or not isinstance(time_field.value, time)
            ):
                _LOGGER.debug("Missing receiver time for %s", self.unique_id)
                self.invalidate()
                return
            fix = datetime.combine(date_field.value, time_field.value, timezone.utc)
            if self._last_fix is not None and fix <= self._last_fix:
                return
            self._last_fix = fix
            self._attr_extra_state_attributes["last_fix_at"] = fix.isoformat()

        self._latitude, self._longitude = lat, lon
        self._attr_available = True
        if self._cancel_timeout is not None:
            self._cancel_timeout()
        self._cancel_timeout = async_call_later(self.hass, POSITION_TIMEOUT, self.invalidate)
        self.async_write_ha_state()

    @staticmethod
    def _coordinate(value: object, limit: int) -> TypeGuard[int | float]:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and -limit <= value <= limit
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.ready = True

    async def async_will_remove_from_hass(self) -> None:
        self.ready = False
        if self._cancel_timeout is not None:
            self._cancel_timeout()
            self._cancel_timeout = None
        await super().async_will_remove_from_hass()
