DOMAIN = "nmea2000"

CONF_MODE = "mode"
CONF_MODE_USB = "USB"
CONF_MODE_TCP = "TCP"
CONF_MODE_CAN = "CAN"
CONF_BAUDRATE = "baudrate"
CONF_SERIAL_PORT = "serial_port"
CONF_IP = "ip"
CONF_PORT = "port"
CONF_PGN_INCLUDE = "pgn_include"
CONF_PGN_EXCLUDE = "pgn_exclude"
CONF_MS_BETWEEN_UPDATES = "ms_between_updates"
CONF_EXCLUDE_AIS = "exclude_AIS"
CONF_DEVICE_TYPE = "device_type"
CONF_EXPERIMENTAL = "experimental"
CONF_MANUFACTURER_CODES_INCLUDE = "manufacturer_codes_include"
CONF_MANUFACTURER_CODES_EXCLUDE = "manufacturer_codes_exclude"
CONF_CAN_INTERFACE = "can_interface"
CONF_CAN_CHANNEL = "can_channel"
CONF_CAN_BITRATE = "can_bitrate"

CONF_AIS_TRACKERS = "ais_trackers"
CONF_AIS_UNAVAILABLE = "ais_unavailable_minutes"
CONF_AIS_EXPIRY = "ais_expiry_minutes"
CONF_AIS_MAX_TARGETS = "ais_max_targets"
CONF_AIS_UPDATE_SECONDS = "ais_update_seconds"
CONF_AIS_MOVEMENT_METRES = "ais_movement_metres"

DEFAULT_AIS_TRACKERS = True
DEFAULT_AIS_UNAVAILABLE = 10
DEFAULT_AIS_EXPIRY = 60
DEFAULT_AIS_MAX_TARGETS = 200
DEFAULT_AIS_UPDATE_SECONDS = 10
DEFAULT_AIS_MOVEMENT_METRES = 10