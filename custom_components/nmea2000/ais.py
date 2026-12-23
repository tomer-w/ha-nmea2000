"""Bounded AIS target discovery, publication and registry retention."""

from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta
import asyncio
import logging
import math

from nmea2000 import NMEA2000Field, NMEA2000Message
import voluptuous as vol

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AIS_EXPIRY,
    CONF_AIS_MAX_TARGETS,
    CONF_AIS_MOVEMENT_METRES,
    CONF_AIS_UNAVAILABLE,
    CONF_AIS_UPDATE_SECONDS,
    CONF_AIS_TRACKERS,
    DEFAULT_AIS_TRACKERS,
    DEFAULT_AIS_EXPIRY,
    DEFAULT_AIS_MAX_TARGETS,
    DEFAULT_AIS_MOVEMENT_METRES,
    DEFAULT_AIS_UNAVAILABLE,
    DEFAULT_AIS_UPDATE_SECONDS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
AIS_POSITION_PGNS = {129038: (1, 2, 3), 129039: (18,), 129040: (19,)}
AIS_STATIC_PGNS = {129794: (5,), 129809: (24,), 129810: (24,)}
AIS_MESSAGE_IDS = AIS_POSITION_PGNS | AIS_STATIC_PGNS
AIS_PGNS = set(AIS_MESSAGE_IDS)
AIS_OPTIONS = {
    vol.Optional(CONF_AIS_TRACKERS, default=DEFAULT_AIS_TRACKERS): bool,
    vol.Optional(CONF_AIS_UNAVAILABLE, default=DEFAULT_AIS_UNAVAILABLE): vol.All(int, vol.Range(min=1, max=1440)),
    vol.Optional(CONF_AIS_EXPIRY, default=DEFAULT_AIS_EXPIRY): vol.All(int, vol.Range(min=1, max=10080)),
    vol.Optional(CONF_AIS_MAX_TARGETS, default=DEFAULT_AIS_MAX_TARGETS): vol.All(int, vol.Range(min=1, max=2000)),
    vol.Optional(CONF_AIS_UPDATE_SECONDS, default=DEFAULT_AIS_UPDATE_SECONDS): vol.All(int, vol.Range(min=1, max=300)),
    vol.Optional(CONF_AIS_MOVEMENT_METRES, default=DEFAULT_AIS_MOVEMENT_METRES): vol.All(
        int, vol.Range(min=1, max=1000)
    ),
}


def validate_ais_options(data: dict) -> dict:
    """Validate stored settings too, not only values submitted through the UI."""
    data = vol.Schema(AIS_OPTIONS, extra=vol.ALLOW_EXTRA)(data)
    if data[CONF_AIS_EXPIRY] < data[CONF_AIS_UNAVAILABLE]:
        raise vol.Invalid("AIS expiry must not precede unavailability")
    return data


def _number(field: NMEA2000Field | None, unit: str) -> float | None:
    if field is None or field.unit_of_measurement != unit:
        return None
    value = field.value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _angle(field: NMEA2000Field | None) -> float | None:
    value = _number(field, "deg")
    if value is None:
        # nmea2000's preferred-unit conversion labels angles "Deg".
        value = _number(field, "Deg")
    if value is None:
        radians = _number(field, "rad")
        value = math.degrees(radians) if radians is not None else None
    return value if value is not None and 0 <= value < 360 else None


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat = lat2 - lat1
    dlon = math.radians(b[1] - a[1])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371000 * 2 * math.asin(min(1, math.sqrt(max(0, h))))


class AISTracker(TrackerEntity):
    """One received vessel MMSI in one configured network."""

    _attr_should_poll = False
    _attr_force_update = False
    _attr_available = False

    def __init__(self, manager: "AISManager", mmsi: int, last_seen: datetime) -> None:
        self.manager = manager
        self.mmsi = mmsi
        self.last_seen = last_seen
        self._attr_unique_id = manager.key(mmsi)
        self._attr_name = f"AIS {mmsi:09d}"
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, manager.key(mmsi))},
            name=self._attr_name,
            model="AIS vessel",
        )
        self._attributes: dict = {}
        self._latitude: float | None = None
        self._longitude: float | None = None
        self._published_position: tuple[float, float] | None = None
        self._published_at: datetime | None = None
        self._published_snapshot: tuple | None = None
        self.pending = False
        self.ready = False

    @property
    def source_type(self) -> SourceType:
        return SourceType.GPS

    @property
    def latitude(self) -> float | None:
        return self._latitude

    @property
    def longitude(self) -> float | None:
        return self._longitude

    @property
    def extra_state_attributes(self) -> dict:
        return {
            **self._attributes,
            "vessel_role": "ais_target",
            "mmsi": f"{self.mmsi:09d}",
            "last_seen": self.last_seen.isoformat(),
            # AIS accuracy is a binary bound, not a measured radius in metres.
            "gps_accuracy": None,
        }

    @callback
    def publish(self, now: datetime, *, immediate: bool = False) -> None:
        if not self.ready or not self.pending:
            return
        position = (
            (self._latitude, self._longitude)
            if self._latitude is not None and self._longitude is not None
            else None
        )
        moved = (
            position is not None and self._published_position is not None
            and _distance(position, self._published_position) > self.manager.movement
        )
        if (
            not immediate and not moved and self._published_at is not None
            and (now - self._published_at).total_seconds() < self.manager.update_seconds
        ):
            return
        snapshot = (self.available, position, self.extra_state_attributes)
        self.pending = False
        if snapshot == self._published_snapshot:
            return
        self._published_snapshot = snapshot
        self._published_at = now
        self._published_position = position
        self.async_write_ha_state()

    @callback
    def invalidate(self, now: datetime) -> None:
        if not self._attr_available:
            return
        self._attr_available = False
        self._latitude = self._longitude = None
        self.pending = True
        self.publish(now, immediate=True)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.ready = True
        # The entity platform writes the initial state after this hook.
        self.pending = False
        self._published_at = dt_util.utcnow()
        self._published_position = (
            (self._latitude, self._longitude)
            if self._latitude is not None and self._longitude is not None
            else None
        )
        self._published_snapshot = (
            self.available, self._published_position, self.extra_state_attributes,
        )

    async def async_will_remove_from_hass(self) -> None:
        self.ready = False
        await super().async_will_remove_from_hass()


class AISManager:
    """Keep live state bounded and persist retention clocks, never positions."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        options = validate_ais_options(dict(entry.data))
        self.unavailable = timedelta(minutes=options[CONF_AIS_UNAVAILABLE])
        self.expiry = timedelta(minutes=options[CONF_AIS_EXPIRY])
        self.limit = options[CONF_AIS_MAX_TARGETS]
        self.update_seconds = options[CONF_AIS_UPDATE_SECONDS]
        self.movement = options[CONF_AIS_MOVEMENT_METRES]
        self.targets: dict[int, AISTracker] = {}
        self.metadata: OrderedDict[int, tuple[datetime, dict]] = OrderedDict()
        self._store: Store = Store(hass, 1, f"{DOMAIN}_ais_{entry.entry_id}")
        self._cancel_tick: Callable[[], None] | None = None
        self._add_entities: AddEntitiesCallback | None = None
        self._closed = False
        self._cap_logged = False
        self._removing: set[int] = set()
        self._tick_lock = asyncio.Lock()
        self._save_due: datetime | None = None

    def key(self, mmsi: int) -> str:
        return f"{self.entry.entry_id}_ais_{mmsi:09d}"

    async def async_setup(self, add_entities: AddEntitiesCallback) -> None:
        self._add_entities = add_entities
        now = dt_util.utcnow()
        saved = await self._store.async_load() or {}
        registry = er.async_get(self.hass)
        # Only reconcile this feature's exact IDs in this config entry.
        owned = {
            item.unique_id: item
            for item in er.async_entries_for_config_entry(registry, self.entry.entry_id)
            if item.domain == "device_tracker" and item.platform == DOMAIN
        }
        prefix = f"{self.entry.entry_id}_ais_"
        for unique_id in sorted(owned):
            suffix = unique_id.removeprefix(prefix)
            if not unique_id.startswith(prefix) or len(suffix) != 9 or not suffix.isdecimal():
                continue
            mmsi = int(suffix)
            seen = dt_util.parse_datetime(saved.get(suffix, ""))
            if seen is None or seen.tzinfo is None or seen > now:
                # Missing clocks cannot safely justify restoring a position.
                seen = now - self.expiry
            if now - seen >= self.expiry or len(self.targets) >= self.limit:
                await self._async_remove(mmsi)
                continue
            self.targets[mmsi] = AISTracker(self, mmsi, seen)
        if self.targets:
            add_entities(list(self.targets.values()))
        self._cancel_tick = async_track_time_interval(
            self.hass, self.async_tick, timedelta(seconds=1)
        )

    def _save(self) -> dict:
        return {f"{mmsi:09d}": target.last_seen.isoformat() for mmsi, target in self.targets.items()}

    def _schedule_save(self, now: datetime) -> None:
        if self._save_due is None:
            self._save_due = now + timedelta(seconds=30)

    @callback
    def receive(self, message: NMEA2000Message) -> None:
        if self._closed or self._add_entities is None or message.PGN not in AIS_PGNS:
            return
        fields = {field.id: field for field in message.fields}
        transceiver = fields.get("aisTransceiverInformation")
        message_id = fields.get("messageId")
        allowed = AIS_MESSAGE_IDS[message.PGN]
        # 0/1 are channel A/B VDL reception. 2/3 are transmissions, 4 own data.
        if (
            transceiver is None or transceiver.raw_value not in (0, 1)
            or message_id is None or message_id.raw_value not in allowed
        ):
            return
        user_id = fields.get("userId")
        mmsi = user_id.value if user_id is not None else None
        if isinstance(mmsi, bool) or not isinstance(mmsi, int) or not 1 <= mmsi <= 999999999:
            return
        if mmsi in self._removing:
            return
        now = dt_util.utcnow()
        target = self.targets.get(mmsi)
        attributes = self._static_attributes(message.PGN, fields)
        if message.PGN not in AIS_POSITION_PGNS:
            if target is not None:
                target._attributes.update(attributes)
                target.pending = True
                target.publish(now)
            else:
                old = self.metadata.pop(mmsi, (now, {}))[1]
                self.metadata[mmsi] = (now, old | attributes)
                while len(self.metadata) > self.limit:
                    self.metadata.popitem(last=False)
            return
        lat, lon = _number(fields.get("latitude"), "deg"), _number(fields.get("longitude"), "deg")
        if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            _LOGGER.debug("Ignoring AIS PGN %s with invalid position", message.PGN)
            return
        if target is None:
            if len(self.targets) >= self.limit:
                if not self._cap_logged:
                    _LOGGER.warning("AIS target cap (%s) reached; ignoring new MMSIs until a slot expires", self.limit)
                    self._cap_logged = True
                return
            target = AISTracker(self, mmsi, now)
            self.targets[mmsi] = target
            cached = self.metadata.pop(mmsi, None)
            if cached is not None and now - cached[0] < self.expiry:
                target._attributes.update(cached[1])
            self._add_entities([target])
        target._attributes.update(attributes)
        # Dynamic values are atomic with this report, not carried across PGNs.
        for key in ("speed", "course", "heading", "navigation_status", "navigation_status_code", "position_accuracy"):
            target._attributes.pop(key, None)
        target._attributes["ais_class"] = "A" if message.PGN == 129038 else "B"
        target._attributes["position_pgn"] = message.PGN
        speed = _number(fields.get("sog"), "m/s")
        if speed is None:
            knots = _number(fields.get("sog"), "kts")
            speed = knots * 1852 / 3600 if knots is not None else None
        if speed is not None and speed >= 0:
            target._attributes["speed"] = speed
        for source, dest in (("cog", "course"), ("heading", "heading"), ("trueHeading", "heading")):
            angle = _angle(fields.get(source))
            if angle is not None:
                target._attributes[dest] = angle
        status = fields.get("navStatus")
        if status is not None and status.raw_value in range(15) and isinstance(status.value, str):
            target._attributes.update(navigation_status=status.value, navigation_status_code=status.raw_value)
        accuracy = fields.get("positionAccuracy")
        if accuracy is not None and accuracy.raw_value in (0, 1):
            target._attributes["position_accuracy"] = "high" if accuracy.raw_value == 1 else "low"
        was_available = target._attr_available
        target.last_seen = now
        target._latitude, target._longitude = lat, lon
        target._attr_available = True
        target.pending = True
        target.publish(now, immediate=not was_available)
        self._schedule_save(now)

    @staticmethod
    def _static_attributes(pgn: int, fields: dict[str, NMEA2000Field]) -> dict:
        if pgn not in AIS_STATIC_PGNS and pgn != 129040:
            return {}
        result = {}
        for source, dest in (("name", "vessel_name"), ("callsign", "callsign")):
            field = fields.get(source)
            if field is not None and isinstance(field.value, str):
                text = field.value.strip(" @\x00")
                if text:
                    result[dest] = text[:64]
        ship_type = fields.get("typeOfShip")
        if (
            ship_type is not None
            and isinstance(ship_type.raw_value, int)
            and 1 <= ship_type.raw_value <= 99
            and isinstance(ship_type.value, str)
        ):
            result.update(ship_type=ship_type.value, ship_type_code=ship_type.raw_value)
        for key in ("length", "beam"):
            value = _number(fields.get(key), "m")
            if value is not None and value > 0:
                result[key] = value
        return result

    async def async_tick(self, now: datetime) -> None:
        if self._closed or self._tick_lock.locked():
            return
        async with self._tick_lock:
            await self._async_tick(now)

    async def _async_tick(self, now: datetime) -> None:
        for mmsi, target in list(self.targets.items()):
            age = now - target.last_seen
            if age >= self.expiry:
                self._removing.add(mmsi)
                try:
                    await self._async_remove(mmsi)
                finally:
                    self._removing.discard(mmsi)
                self._schedule_save(now)
                self._cap_logged = False
            elif age >= self.unavailable:
                target.invalidate(now)
            else:
                target.publish(now)
        for mmsi, (seen, _) in list(self.metadata.items()):
            if now - seen >= self.expiry:
                del self.metadata[mmsi]
        if self._save_due is not None and now >= self._save_due:
            self._save_due = None
            await self._store.async_save(self._save())

    async def _async_remove(self, mmsi: int) -> None:
        target = self.targets.pop(mmsi, None)
        if target is not None and target.ready:
            await target.async_remove()
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id("device_tracker", DOMAIN, self.key(mmsi))
        if entity_id is not None:
            entry = registry.async_get(entity_id)
            if entry is not None and entry.config_entry_id == self.entry.entry_id:
                registry.async_remove(entity_id)
        devices = dr.async_get(self.hass)
        device = devices.async_get_device_by_identifier(
            (DOMAIN, self.key(mmsi)), self.entry.entry_id
        )
        if (
            device is not None
            and device.identifiers == {(DOMAIN, self.key(mmsi))}
            and device.config_entry_id == self.entry.entry_id
            and not er.async_entries_for_device(registry, device.id, include_disabled_entities=True)
        ):
            devices.async_remove_device(device.id)

    @callback
    def disconnect(self) -> None:
        now = dt_util.utcnow()
        for target in self.targets.values():
            target.invalidate(now)

    async def async_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._cancel_tick is not None:
            self._cancel_tick()
            self._cancel_tick = None
        self.disconnect()
        async with self._tick_lock:
            await self._store.async_save(self._save())
        self.metadata.clear()
