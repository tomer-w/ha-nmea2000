# 🚢 Home Assistant NMEA 2000 Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/custom-components/hacs)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](http://www.apache.org/licenses/LICENSE-2.0)
[![Validate](https://github.com/tomer-w/ha-victron-mqtt/actions/workflows/validate.yaml/badge.svg)](https://github.com/tomer-w/ha-victron-mqtt/actions/workflows/validate.yaml)

> Transform your boat's NMEA 2000 network into powerful Home Assistant sensors instantly!

A Home Assistant integration that brings marine data to your smart home. Automatically detect and convert NMEA 2000 messages into Home Assistant sensors with zero configuration. Works with USB, TCP, and python-can CAN bus gateways. Based on pure Python NMEA 2000 [package](https://pypi.org/project/nmea2000/) built over [canboat](https://github.com/canboat/canboat) database.

## ✨ Features

- **Plug & Play** - Automatic sensor creation from detected messages
- **USB gateways**: CANBUS USB devices like [Waveshare USB-CAN-A](https://www.waveshare.com/wiki/USB-CAN-A)
- **CAN adapter gateways**: Any generic USB or SocketCAN device supported by [python-can](https://python-can.readthedocs.io/) (e.g. Canable, Seeedstudio, CSS Electronics CANsub, SocketCAN on Linux/Raspberry Pi)
- **TCP gateways**: CANBUS TCP devices like:
     - [EBYTE ECAN-W01S](https://www.cdebyte.com/products/ECAN-W01S)
     - [EBYTE ECAN-E01](https://www.cdebyte.com/products/ECAN-E01)
     - [Actisense W2K-1](https://actisense.com/products/w2k-1-nmea-2000-wifi-gateway/)
     - [Yacht Devices YDEN-02](https://yachtdevicesus.com/products/nmea-2000-ethernet-gateway-yden-02)
- **Real-time Data** - Instant marine metrics in your Home Assistant dashboard
- **Low Resource Usage** - Optimized performance with minimal overhead
- **Marine-focused** - Specially designed for boating enthusiasts

## ⚓ Is your boat just swinging, or is it dragging?

[Smart Anchor Alarm](https://github.com/tomer-w/ha-anchor-alarm) puts your NMEA 2000
GPS to work: see your boat's live position, track and swing zone on a ready-made
**Anchor Watch** dashboard. Choose a circular or wind-shaped safe zone and get
alerts when your boat strays. Critical alerts keep coming while the alarm is
active, with snooze when you need it — not just one notification you might miss.

Bring the anchorage into view, too: nearby AIS boats from ha-nmea2000, estimated
swing circles, 12-hour history tracks and heatmaps, plus advisory warnings when
a boat comes too close or a neighbour drags toward you.

![Anchor Watch preview showing Demo Boat, four simulated AIS neighbours, swing circles, tracks, heatmaps and nearby-vessel warnings](docs/images/anchor-alarm/ais-dashboard.jpg)

*Simulated demo. AIS features shown are coming in Smart Anchor Alarm
**v2026.12.4**, not yet released.*

Requires **Home Assistant 2026.12+**. For AIS, use **Smart Anchor Alarm
v2026.12.4+** (upcoming) and **ha-nmea2000 v2026.12.3+**; enable **Create AIS
target trackers** in ha-nmea2000's options, then enable **AIS nearby vessels**
in Smart Anchor Alarm. Own-boat anchor watch works with
**ha-nmea2000 v2026.12.1+**.

[![Get Smart Anchor Alarm in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=tomer-w&repository=ha-anchor-alarm&category=integration)

**Safety aid only:** keep a proper anchor watch and an independent backup alarm.
AIS shows only transmitting boats; estimated swing circles and warnings are not
a collision-avoidance system.

## 🔧 Installation

### Prerequisites
- A working Home Assistant installation
- NMEA 2000 network with compatible gateway (USB, CAN adapter, or TCP)


### 🛠 Option 1: Installation via HACS

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=tomer-w&repository=ha-nmea2000)

Restart Home Assistant when prompted.  

### 🛠 Option 2: Manual Installation

1. Download the latest release ZIP file:  
   📦 [ha-nmea2000.zip](https://github.com/tomer-w/ha-nmea2000/releases/latest/download/ha-nmea2000.zip)
2. Extract the contents into your Home Assistant `custom_components` directory:

   ```bash
   mkdir -p /config/custom_components/nmea2000
   unzip ha-nmea2000.zip -d /config/custom_components/nmea2000
   ```
3. Restart Home Assistant.

## 🛠 Add the integration
1. Go to Settings → Devices & Services → + Add Integration and search for NMEA 2000. Or, press the link below:  
[![Open your Home Assistant instance and show an integration.](https://my.home-assistant.io/badges/integration.svg)](https://my.home-assistant.io/redirect/integration/?domain=nmea2000)
2. Click the **ADD HUB** button
3. Choose a name and select the gateway type: USB, TCP, or CAN.
4. Based on the gateway type, configure connection parameters (USB port, TCP IP/port, or CAN interface/channel/bitrate)
2. **Customize**: Choose what PGNs to monitor and in what cadance you want the updates

### 🛠 Script-Based Update (For Limited Bandwidth Environments)
If you prefer not to use HACS due to bandwidth constraints, especially in marine environments, you can use the provided update script to manually update the integration after it was installed for the first time.

1. Open the HA Terminal window.
2. For the first time only, you need to give the script execution permissions:
   ```bash
   chmod +x /config/custom_components/nmea2000/update_integration.sh
   ```
2. Run the script using a terminal:
   ```bash
   /config/custom_components/nmea2000/update_integration.sh
   ```
3. Optionally, use the `--restart` flag to restart Home Assistant after the update:
   ```bash
   /config/custom_components/nmea2000/update_integration.sh --restart
   ```
   This will validate the Home Assistant configuration and issue a restart command if the configuration is valid.

4. Restart Home Assistant manually if you did not use the `--restart` flag.

This script will fetch the latest version of the integration directly from the repository and replace the existing files.

# Acknowledgements

- This library leverages the [canboat](https://github.com/canboat/canboat) via [nmea2000](https://github.com/tomer-w/nmea2000) as the source for all PGN data.
- Special thanks to Rob from [Smart Boat Innovations](https://github.com/SmartBoatInnovations/). His code was the initial inspiration for this project. Some the code here might still be based on his latest OSS version.
 - To all the incredible contributors to the [canboat](https://github.com/canboat/canboat) project — your relentless innovation keeps the lights on. Without your continuous hacking, we'd be adrift in the dark. Thank you!

## Own-ship position trackers

GPS `device_tracker` entities are discovered automatically when supported
position PGNs arrive. No separate setting is needed; existing sensors and
PGN/manufacturer filters are unchanged. PGNs 129025 (Position, Rapid Update) and
129029 (GNSS Position Data) each create an independent tracker per source ISO
NAME and PGN. A verified ISO NAME is required; CAN source-address changes do not
change tracker identity. No source identity is hardcoded.
Each tracker belongs to the same PGN device as that message's field sensors,
with the same gateway parent; it does not create a separate receiver device.

There is no cross-PGN aggregation: 129026 SOG/COG and AIS messages never create
or enrich these trackers. Speed, course and metre accuracy are not provided;
HDOP is not converted to metres. 129025 freshness means message receipt only:
it cannot establish receiver fix quality/time or detect cached/replayed data.
129029 uses its own valid GNSS method/integrity and advancing receiver date/time,
exposed as UTC `last_fix_at`; this is not universal replay detection.

Valid stationary samples report even when coordinates are unchanged. Invalid
coordinates, explicit invalid 129029 fixes, gateway disconnect and 30 seconds
without an accepted sample clear position/make the tracker unavailable. Timers
never refresh cached positions. A reconnect alone does not restore position.
The first discovery sample registers the entity; subsequent samples update it.

Trackers expose `vessel_role: own_ship`, `position_pgn`, `source_iso_name` and
`position_freshness`. Consumers such as Anchor Alarm should require explicit
selection when several trackers qualify, including two PGNs from one device;
never silently select or fail over. Entity IDs remain user-renamable. Consumers
must handle unknown accuracy and absent speed without treating either as zero.
