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

## AIS target trackers

Enable **Create AIS target trackers** in the gateway's configuration to expose
nearby AIS vessels as GPS `device_tracker` entities. This is off by default and
independent of **Exclude AIS field sensors**, which remains enabled by default:
tracking vessels does not require creating a field sensor for every AIS message.
Explicit PGN include/exclude and manufacturer filters still apply. As before,
an explicit PGN include list takes precedence over the AIS sensor exclusion.

Position reports 129038 (Class A), 129039 (Class B) and 129040 (extended Class B)
create one target per MMSI **within this gateway config entry**. Static reports
129794, 129809 and 129810 enrich the same MMSI with vessel metadata; they never
create a tracker or refresh its position. Received channel A/B reports only are
accepted; own-transmitter/own-information reports are ignored. These targets
have `vessel_role: ais_target`, never `own_ship`, and are separate from own-ship
trackers and their PGN sensor devices. Two configured gateways remain separate,
even if they receive the same vessel.

| Attribute | Meaning |
| --- | --- |
| `mmsi` | Nine-digit string; the target's identity, scoped to this config entry. |
| `vessel_name`, `callsign`, `ship_type`, `ship_type_code` | Known static metadata; unknown fields are omitted. Entity/device names initially use `AIS <MMSI>` and can be renamed in HA. |
| `ais_class`, `position_pgn` | `A`/`B` and the PGN of the last accepted position report. |
| `navigation_status`, `navigation_status_code` | Class A navigation status label and code, when known. |
| `speed`, `course`, `heading` | SOG in **m/s**, COG and true heading in **degrees**. Unknown fields are omitted, not zero; dynamic values come only from the latest accepted position report. |
| `length`, `beam` | Known dimensions in **metres**. |
| `last_seen` | UTC ISO timestamp of the last accepted valid position's **receipt**, not receiver fix time. Static updates and timers cannot advance it. AIS timestamps do not establish replay-safe freshness. |
| `position_accuracy`, `gps_accuracy` | AIS `high`/`low` accuracy flag where known; `gps_accuracy` is `null`, not an invented measured radius. |

Coordinates must be finite and in range. Invalid/unavailable position reports
are ignored and do not renew `last_seen`. Stationary valid reports do renew it.
State updates coalesce to the latest report; a delayed write uses that report's
original `last_seen`, never the timer's time. Identical state is not rewritten.
Speed and angles inherit the decoder's preferred-unit rounding before conversion
to the units above.

| Setting | Default | Allowed range / behavior |
| --- | --- | --- |
| AIS unavailable timeout | 10 minutes | 1–1440 minutes; clears coordinates and marks the tracker unavailable. |
| AIS entity and device expiry | 60 minutes | 1–10080 minutes; must be at least the unavailable timeout. Removes the target entity and its device only if no other entities or integration entries use that device. |
| Maximum retained AIS targets | 200 | 1–2000; first accepted MMSIs retain their slots, including unavailable/disabled targets, until expiry. New MMSIs are ignored at the cap, with a warning; live targets are not evicted. |
| AIS state update interval | 10 seconds | 1–300 seconds; bounds stationary reporting latency while reports arrive. |
| AIS early-update movement threshold | 10 metres | 1–1000 metres; movement greater than this from the last published position bypasses the update interval. Fast-moving targets can therefore report more often. |

Cleanup and pending publications run on one timer per gateway, with up to one
second of scheduling delay. Static-only metadata has a separate cache bounded
to the same target count: least-recently-received metadata is evicted first,
and entries expire after the configured expiry without another static report.
No static-only entities/devices are created.

Disconnect clears coordinates immediately; reconnect alone does not restore
them. Unload stops the timer and saves retention clocks. Reload/restart restores
only those clocks, **not coordinates or metadata**: a new valid report is
required before a target becomes available. Clocks are checkpointed every
30 seconds while changing; an unclean shutdown can shorten retention. Entries
without a usable saved clock are expired conservatively. Expiry is reconciled
when AIS tracking is enabled again after downtime; reducing the cap retains
unexpired registered MMSIs in ascending MMSI order up to the new cap.

Disabling an individual entity suppresses HA state publication, but its bounded
bookkeeping and retention continue. Expiry removes even disabled AIS entities,
including their customizations; a later position recreates the same unique ID
with registry defaults. Other entities, devices and own-ship trackers are never
removed by AIS expiry. Treat AIS as unauthenticated, receipt-based traffic, not
proof that a vessel is present or that a position is current.

## Maintainers: publishing a release

**Release Drafter** refreshes one pending release on main pushes and after a
release is published. It chooses the next CalVer patch (for example
`v2026.12.2` after `v2026.12.1`), prepares a version-only commit on main, and
pins the draft to that commit. The draft includes integration PRs, direct
commits, contributors, and published library notes for dependency changes since
the previous integration release. Review the draft, then press **Publish**.
HACS uses the normal source archive; no extra ZIP asset or tag rewrite is needed.

For recovery, use **Actions > Release Drafter > Run workflow** on **main**.
The optional `version` input accepts `YYYY.M.PATCH` for an intentional month or
year change. An existing valid ahead-of-release draft version and custom title
are retained. Never change the tag and immediately publish in GitHub's release
editor: refresh first so the committed manifest version matches the chosen tag.

Put reviewed text **outside** the generated-notes comment markers. Refresh
preserves that text verbatim; edits inside the generated section stop the run
rather than being overwritten. Multiple stable drafts, reused/invalid tags, or
concurrent source/draft changes also stop with an error. Re-run after resolving
them. The workflow never publishes a release or moves an existing tag. A user
can bypass these checks by manually changing the release after preparation;
GitHub provides no pre-publish hook for such edits.

Repository Actions must allow `GITHUB_TOKEN` Contents write access to main
(including any applicable branch rules). The version-only preparation commit
uses that token, so it does not recursively trigger push workflows. Source
changes continue through normal PR validation. A failed refresh can leave the
version-only commit on main; re-running safely resumes draft preparation.
