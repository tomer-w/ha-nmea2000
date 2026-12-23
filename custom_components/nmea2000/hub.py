"""
NMEA 2000 Hub Component for Home Assistant.

This module handles communication with NMEA 2000 networks via USB or TCP gateways
and creates/updates Home Assistant sensors based on received data.
"""

from __future__ import annotations
from datetime import timedelta
import logging
import asyncio
import hashlib
import contextlib
import time
from nmea2000 import PhysicalQuantities

# Local imports
from .const import (
    CONF_CAN_BITRATE,
    CONF_CAN_CHANNEL,
    CONF_CAN_INTERFACE,
    CONF_DEVICE_TYPE,
    CONF_EXCLUDE_AIS,
    CONF_EXPERIMENTAL,
    CONF_MANUFACTURER_CODES_EXCLUDE,
    CONF_MANUFACTURER_CODES_INCLUDE,
    CONF_MODE,
    CONF_PGN_INCLUDE,
    CONF_PGN_EXCLUDE,
    CONF_SERIAL_PORT,
    CONF_IP,
    CONF_PORT,
    CONF_MS_BETWEEN_UPDATES,
    CONF_AIS_TRACKERS,
    DEFAULT_AIS_TRACKERS,
)
from .config_flow import (
    GatewayType,
    _resolve_gateway_type,
    parse_and_validate_comma_separated_integers,
)
from .NMEA2000Sensor import NMEA2000Sensor
from .device_tracker import NMEA2000Tracker, POSITION_PGNS
from .ais import AISManager, AIS_PGNS

# Home Assistant imports
from homeassistant.core import HomeAssistant, callback, Event
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.helpers.entity_platform import AddEntitiesCallback

# NMEA 2000 package imports
from nmea2000 import (
    NMEA2000Message,
    NMEA2000Field,
    EByteNmea2000Gateway,
    WaveShareNmea2000Gateway,
    TextNmea2000Gateway,
    ActisenseBstNmea2000Gateway,
    PythonCanAsyncIOClient,
    FieldTypes,
    State,
)

_LOGGER = logging.getLogger(__name__)


async def event_wait(evt, timeout):
    """
    Wait for an event with timeout without raising TimeoutError.

    Args:
        evt: Event to wait for
        timeout: Maximum time to wait in seconds

    Returns:
        True if event is set, False if timeout occurred
    """
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(evt.wait(), timeout)
    return evt.is_set()


class Hub:
    """NMEA 2000 Hub for managing communication and sensors."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """
        Initialize NMEA2000 Hub.

        Sets up the NMEA2000 sensor platform from a config entry.

        Args:
            hass: Home Assistant instance
            entry: ConfigEntry containing configuration
        """
        self.hass = hass
        self.entry = entry
        self.stop_event = asyncio.Event()
        self.state = "Initializing"
        self.async_add_entities = None
        self.sensors = {}
        self.trackers: dict[tuple[int, int], NMEA2000Tracker] = {}
        self.async_add_trackers: AddEntitiesCallback | None = None
        self._tracker_sources: dict[int, int] = {}
        self.ais = AISManager(hass, entry) if entry.data.get(CONF_AIS_TRACKERS, DEFAULT_AIS_TRACKERS) else None

        # Initialize message counting variables
        self.message_count_per_interval = 0
        self.last_count_time = time.time()
        self.messages_per_minute = 0

        # Retrieve configuration from entry
        self.name = entry.data[CONF_NAME]
        self.time_between_updates = timedelta(
            milliseconds=entry.data.get(CONF_MS_BETWEEN_UPDATES, 5000)
        )
        self.device_name = f"NMEA 2000 Gateway"
        self.experimental = entry.data.get(CONF_EXPERIMENTAL)

        # Parse PGN include/exclude lists
        pgn_include = parse_and_validate_comma_separated_integers(
            entry.data.get(CONF_PGN_INCLUDE, "")
        )
        pgn_exclude = parse_and_validate_comma_separated_integers(
            entry.data.get(CONF_PGN_EXCLUDE, "")
        )
        explicit_exclude = set(pgn_exclude)

        dump_to_file = None
        dump_pgns = []
        build_network_map = True

        if len(pgn_include) == 0:
            # remove the AIS PGNs if needed.
            if entry.data.get(CONF_EXCLUDE_AIS):
                pgn_exclude.extend(
                    [
                        129038,
                        129039,
                        129040,
                        129041,
                        129792,
                        129793,
                        129794,
                        129795,
                        129795,
                        129797,
                        129798,
                        129800,
                        129801,
                        129802,
                        129803,
                        129804,
                        129805,
                        129806,
                        129807,
                        129808,
                        129809,
                        129810,
                        129811,
                        129812,
                        129813,
                        129814,
                        129815,
                        129816,
                        129816,
                        130842,
                        130842,
                        129793,
                        129797,
                    ]
                )

            # Exclude other PGNs that are not needed for the sensor.
            if not self.experimental:
                # We dont want to create sensors for ISO claim messages. We also dont want PGNs which we dont know yet.
                pgn_exclude.extend(
                    [
                        60928,
                        "0x1ef00ManufacturerProprietaryFastPacketAddressed",
                        "0xef00ManufacturerProprietarySingleFrameAddressed",
                        "victronBatteryRegister",
                    ]
                )

        if self.experimental:
            # build_network_map = False
            # pass
            # Dump settings
            dump_to_file = "./dump/dump.jsonl"
            dump_pgns = [129025]

        # remove duplicates
        pgn_include = list(set(pgn_include))
        pgn_exclude = list(set(pgn_exclude))
        self._ais_sensor_excluded = set(pgn_exclude) & AIS_PGNS
        if self.ais is not None:
            # Decode tracker traffic, but keep the original sensor policy.
            # Explicit PGN and manufacturer filters still apply to both.
            pgn_exclude = [
                pgn for pgn in pgn_exclude
                if pgn not in AIS_PGNS or pgn in explicit_exclude
            ]
        include_manufacturer_code = entry.data.get(CONF_MANUFACTURER_CODES_INCLUDE, [])
        exclude_manufacturer_code = entry.data.get(CONF_MANUFACTURER_CODES_EXCLUDE, [])

        preferred_units = {
            PhysicalQuantities.TEMPERATURE: "C",
            PhysicalQuantities.ANGLE: "deg",
            PhysicalQuantities.SPEED: "kts",
        }

        _LOGGER.info(
            "Configuring sensor with name: %s, PGN Include: %s, PGN Exclude: %s, preferred_units: %s, dump_to_file: %s, dump_pgns: %s, include_manufacturer_code: %s, exclude_manufacturer_code: %s",
            self.name,
            pgn_include,
            pgn_exclude,
            preferred_units,
            dump_to_file,
            dump_pgns,
            include_manufacturer_code,
            exclude_manufacturer_code,
        )

        # Create system sensors
        self.state_sensor = NMEA2000Sensor(
            sensor_id=self.name + "_state",
            friendly_name="State",
            initial_state=self.state,
            device_name=self.device_name,
            update_frequncy=timedelta(0),
        )
        self.total_messages_sensor = NMEA2000Sensor(
            sensor_id=self.name + "_total_messages",
            friendly_name="Total message count",
            initial_state=0,
            unit_of_measurement="messages",
            device_name=self.device_name,
            update_frequncy=self.time_between_updates,
        )
        self.msg_per_minute_sensor = NMEA2000Sensor(
            sensor_id=self.name + "_messages_per_minute",
            friendly_name="Messages per minute",
            initial_state=0,
            unit_of_measurement="msg/min",
            device_name=self.device_name,
        )

        # Common kwargs shared by all gateway constructors
        common_kwargs = dict(
            exclude_pgns=pgn_exclude,
            include_pgns=pgn_include,
            preferred_units=preferred_units,
            dump_to_file=dump_to_file,
            dump_pgns=dump_pgns,
            build_network_map=build_network_map,
            include_manufacturer_code=include_manufacturer_code,
            exclude_manufacturer_code=exclude_manufacturer_code,
        )

        # Resolve the gateway type (handles both new and legacy config formats)
        gateway_type = _resolve_gateway_type(entry.data)
        _LOGGER.info("Configuring gateway type: %s", gateway_type)

        if gateway_type == GatewayType.WAVESHARE:
            serial_port = entry.data[CONF_SERIAL_PORT]
            _LOGGER.info("Waveshare USB-CAN with serial_port: %s", serial_port)
            self.gateway = WaveShareNmea2000Gateway(port=serial_port, **common_kwargs)

        elif gateway_type == GatewayType.EBYTE:
            ip, port = entry.data[CONF_IP], entry.data[CONF_PORT]
            _LOGGER.info("EByte TCP with IP: %s, port: %s", ip, port)
            self.gateway = EByteNmea2000Gateway(host=ip, port=port, **common_kwargs)

        elif gateway_type == GatewayType.TEXT:
            ip, port = entry.data[CONF_IP], entry.data[CONF_PORT]
            _LOGGER.info("Text TCP (auto-detect) with IP: %s, port: %s", ip, port)
            self.gateway = TextNmea2000Gateway(host=ip, port=port, **common_kwargs)

        elif gateway_type == GatewayType.ACTISENSE_BST:
            ip, port = entry.data[CONF_IP], entry.data[CONF_PORT]
            _LOGGER.info("Actisense BST D0 with IP: %s, port: %s", ip, port)
            self.gateway = ActisenseBstNmea2000Gateway(
                host=ip, port=port, **common_kwargs
            )

        elif gateway_type == GatewayType.PYTHON_CAN:
            can_interface = entry.data[CONF_CAN_INTERFACE]
            can_channel = entry.data[CONF_CAN_CHANNEL]
            can_bitrate = entry.data[CONF_CAN_BITRATE]
            _LOGGER.info(
                "python-can with interface: %s, channel: %s, bitrate: %s",
                can_interface,
                can_channel,
                can_bitrate,
            )
            self.gateway = PythonCanAsyncIOClient(
                interface=can_interface,
                channel=can_channel,
                bitrate=can_bitrate,
                **common_kwargs,
            )

        else:
            raise ValueError(f"Unsupported gateway type: {gateway_type}")

        # Set up callbacks for gateway events
        self.gateway.set_receive_callback(self.receive_callback)
        self.gateway.set_status_callback(self.status_callback)

        self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self.stop)

    async def register_async_add_entities(
        self, async_add_entities: AddEntitiesCallback
    ) -> None:
        """
        Register the callback for adding entities to Home Assistant.

        Args:
            async_add_entities: Callback to add entities to Home Assistant
        """
        _LOGGER.debug("async_add_entities registered for %s", self.name)
        self.async_add_entities = async_add_entities

        # Add the system sensors
        self.async_add_entities(
            [self.state_sensor, self.total_messages_sensor, self.msg_per_minute_sensor]
        )

    async def update_tasks(self) -> None:
        """
        Combined background task for periodic updates.

        Handles:
        1. Message rate calculation (every 10 seconds)
        2. Sensor availability updates (every 5 minutes)
        """
        availability_interval = 300  # 5 minutes in seconds
        message_rate_interval = 10  # 10 seconds

        last_availability_update = time.time()

        while not await event_wait(self.stop_event, message_rate_interval):
            current_time = time.time()

            # Update message rate (every 10 seconds)
            elapsed_time = current_time - self.last_count_time
            if elapsed_time > 0:
                # Calculate messages per minute based on count and elapsed time
                self.messages_per_minute = int(
                    self.message_count_per_interval * (60 / elapsed_time)
                )
                _LOGGER.debug(
                    "Updating messages per minute: %d messages in %.2f seconds = %d msg/min",
                    self.message_count_per_interval,
                    elapsed_time,
                    self.messages_per_minute,
                )

                # Update the sensor
                self.msg_per_minute_sensor.set_state(self.messages_per_minute)

                # Reset for next interval
                self.message_count_per_interval = 0
                self.last_count_time = current_time

            # Update sensor availability (every 5 minutes)
            if current_time - last_availability_update >= availability_interval:
                _LOGGER.debug("Running update_sensor_availability for %s", self.name)
                for sensor in self.sensors.values():
                    sensor.update_availability()
                last_availability_update = current_time

        _LOGGER.debug("Stopping update tasks for %s", self.name)

    async def status_callback(self, state: State) -> None:
        """
        Process changes in gateway connection status.

        Args:
            state: New gateway connection state
        """
        if state == State.CONNECTED:
            self.state = "Running"
        elif state == State.DISCONNECTED:
            self.state = "Disconnected"
        else:
            self.state = "Unknown"

        _LOGGER.debug("Got new state: %s. sensor state will be: %s", state, self.state)
        self.state_sensor.set_state(self.state)
        if state != State.CONNECTED:
            for tracker in self.trackers.values():
                tracker.invalidate()
            if self.ais is not None:
                self.ais.disconnect()

    def _receive_tracker(self, message: NMEA2000Message) -> None:
        """Discover independent source/PGN streams without changing sensors."""
        if (
            self.async_add_trackers is None
            or message.PGN not in POSITION_PGNS
        ):
            return
        iso_name = message.source_iso_name
        if iso_name is None or iso_name.name is None:
            _LOGGER.debug("Skipping position tracker without ISO NAME: source %s", message.source)
            return
        old_name = self._tracker_sources.get(message.source)
        if old_name is not None and old_name != iso_name.name:
            for (name, _pgn), tracker in self.trackers.items():
                if name == old_name:
                    tracker.invalidate()
        for address, name in list(self._tracker_sources.items()):
            if name == iso_name.name and address != message.source:
                del self._tracker_sources[address]
        self._tracker_sources[message.source] = iso_name.name
        key = (iso_name.name, message.PGN)
        tracker = self.trackers.get(key)
        if tracker is None:
            tracker = NMEA2000Tracker(
                self.entry.entry_id, iso_name, message.PGN,
                self._message_device_name(message), self.device_name,
            )
            self.trackers[key] = tracker
            self.async_add_trackers([tracker])
        # Discovery is asynchronous; the next received sample supplies position.
        if tracker.ready:
            tracker.receive(message)

    @staticmethod
    def _message_device_name(message: NMEA2000Message) -> str:
        """Preserve the existing PGN field-sensor device identity."""
        return (
            f"{message.description} ({message.source_iso_name.manufacturer_code} - {message.source_iso_name.device_function} - {message.source_iso_name.unique_number}) (PK: {message.hash})"
            if message.source_iso_name is not None
            else f"{message.description} (PK: {message.hash})"
        )

    def _update_or_create_sensor(
        self,
        sensor_id: str,
        friendly_name: str,
        value,
        unit_of_measurement,
        device_name: str,
        message: NMEA2000Message,
        is_numeric: bool | None = None,
    ) -> None:
        """Create a new sensor or update an existing one."""
        sensor = self.sensors.get(sensor_id)
        if sensor is None:
            sensor = NMEA2000Sensor(
                sensor_id=sensor_id,
                friendly_name=friendly_name,
                initial_state=value,
                unit_of_measurement=unit_of_measurement,
                device_name=device_name,
                via_device=self.device_name,
                update_frequncy=self.time_between_updates,
                ttl=message.ttl,
                manufacturer=str(message.source_iso_name),
                is_numeric=is_numeric,
            )
            _LOGGER.info(
                "Created new sensor for %s: %s, source: %d, destination: %d, source_iso_name: %s, hash: %s",
                sensor_id,
                sensor,
                message.source,
                message.destination,
                message.source_iso_name,
                message.hash,
            )
            self.async_add_entities([sensor])
            self.sensors[sensor_id] = sensor
        else:
            _LOGGER.debug(
                "Updating existing sensor %s with new value: %s",
                sensor.name,
                value,
            )
            sensor.set_state(value)

    async def receive_callback(self, message: NMEA2000Message) -> None:
        """
        Process a received NMEA 2000 message.

        Handles:
        1. Message counting and statistics
        2. Creating/updating PGN message count sensors
        3. Creating/updating individual field sensors

        Args:
            message: Received NMEA 2000 message
        """
        _LOGGER.debug("Processing message: %s", message)
        if self.stop_event.is_set():
            return
        self._receive_tracker(message)
        if self.ais is not None:
            self.ais.receive(message)
        if message.PGN in self._ais_sensor_excluded:
            return

        if self.async_add_entities is None:
            _LOGGER.debug(
                "Can't handle messages as async_add_entities is not registered yet"
            )
            return

        # Increment message counters
        self.message_count_per_interval += 1
        self.total_messages_sensor.set_state(
            self.total_messages_sensor.native_value + 1
        )

        # Create or update PGN message count sensors
        pgn_sensor = self.sensors.get(message.id)
        if pgn_sensor is None:
            _LOGGER.info("Creating new sensor for PGN %d", message.PGN)
            sensor = NMEA2000Sensor(
                sensor_id=self.name + "_" + message.id,
                friendly_name=f"PGN {message.PGN} message count",
                initial_state=1,
                unit_of_measurement="count",
                device_name=self.device_name,
                update_frequncy=self.time_between_updates,
            )
            self.async_add_entities([sensor])
            self.sensors[message.id] = sensor
        else:
            # If sensor exists, increment counter
            new_value = pgn_sensor.native_value + 1
            _LOGGER.debug(
                "Updating existing PGN message count sensor %s with new value: %d",
                pgn_sensor.name,
                new_value,
            )
            pgn_sensor.set_state(new_value, ignore_tracing=True)

        sensor_name_prefix = f"{self.name}_{message.PGN}_{message.id}_{message.hash}_"

        device_name = self._message_device_name(message)

        # Process individual fields in the message
        for field in message.fields:
            # Expand repeating field lists into individual sensors
            if field.type == FieldTypes.VARIABLE and isinstance(field.value, list):
                for entry_idx, entry in enumerate(field.value):
                    assert isinstance(entry, dict), (
                        f"Expected list of dicts for variable field, got {type(entry)}"
                    )
                    for sub_field_id, sub_field in entry.items():
                        assert isinstance(sub_field, NMEA2000Field), (
                            f"Expected NMEA2000Field, got {type(sub_field)}"
                        )
                        # Skip reserved/spare fields
                        if sub_field.type in (FieldTypes.RESERVED, FieldTypes.SPARE):
                            continue

                        # Omit index suffix for first entry for backwards compatibility
                        if entry_idx == 0:
                            sub_sensor_id = f"{sensor_name_prefix}{sub_field_id}"
                        else:
                            sub_sensor_id = (
                                f"{sensor_name_prefix}{sub_field_id}_{entry_idx}"
                            )
                        self._update_or_create_sensor(
                            sub_sensor_id,
                            sub_field.name,
                            sub_field.value,
                            sub_field.unit_of_measurement,
                            device_name,
                            message,
                            is_numeric=sub_field.is_numeric,
                        )
                continue

            # Skip undefined or unusable field types
            if field.type in [
                FieldTypes.RESERVED,
                FieldTypes.SPARE,
                FieldTypes.BINARY,
                FieldTypes.VARIABLE,
                FieldTypes.FIELD_INDEX,
            ]:
                _LOGGER.debug(
                    "Skipping field types. Name: %s and type: %s",
                    field.name,
                    field.type,
                )
                continue

            if field.id == "sid":
                _LOGGER.debug(
                    "Skipping field ids. Name: %s and type: %s", field.name, field.type
                )
                continue

            # Construct unique sensor name
            sensor_id = sensor_name_prefix + field.id
            self._update_or_create_sensor(
                sensor_id,
                field.name,
                field.value,
                field.unit_of_measurement,
                device_name,
                message,
                is_numeric=getattr(field, "is_numeric", None),
            )

    async def start(self, _event=None) -> None:
        """
        Connect to the NMEA2000 gateway and start background tasks.
        """
        _LOGGER.debug("NMEA2000 %s starting", self.name)
        await self.gateway.connect()

        # Start the periodic update task for message rates and sensor availability
        self.entry.async_create_background_task(
            self.hass, self.update_tasks(), "update_tasks"
        )

        _LOGGER.debug("NMEA2000 %s connected", self.name)

    @callback
    async def stop(self, event: Event) -> None:
        """
        Close resources and disconnect from the gateway.

        Args:
            event: HomeAssistant stop event
        """
        _LOGGER.debug("NMEA2000 Hub %s closing", self.name)
        self.stop_event.set()
        for tracker in self.trackers.values():
            tracker.invalidate()
        if self.ais is not None:
            await self.ais.async_close()
        await self.gateway.close()
        _LOGGER.info("NMEA2000 Hub %s closed", self.name)
