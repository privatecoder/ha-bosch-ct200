# ha-bosch-ct200

Standalone Home Assistant custom integration for the Bosch CT200 / EasyControl thermostat.

Repository: `https://github.com/privatecoder/ha-bosch-ct200`

## Scope

This repository state is focused on:

- Bosch CT200 / EasyControl
- Bosch SingleKey OAuth2 authentication
- PointT REST API

The integration is modeled-only and uses a coordinator-based, bulk-first refresh path.

## Requirements

- Home Assistant 2024.12+ (as declared in `hacs.json`)
- Python 3.12+
- A Bosch account that can access the CT200 through SingleKey ID / PointT

## Installation

Install as a custom component in Home Assistant, for example via HACS or by copying `custom_components/bosch` into your Home Assistant config directory.

## Configuration

1. Add the Bosch integration in Home Assistant.
2. Follow the manual browser authorization flow.
3. Paste the redirect URL or extracted authorization code into the config flow.
4. The integration will exchange the code and discover your CT200 gateway(s). If your account has multiple CT200 devices, you'll be asked to select one.

### System profile (options)

Open the integration and choose **Configure** to describe the installed equipment.
Saving the options only changes which entities are visible; nothing is written to the
CT200.

| Option | Values | Effect in the profile view |
|---|---|---|
| View | Full (all entities) / System profile | Full shows everything. System profile hides entities that cannot apply to the equipment below. |
| Domestic hot water | Automatic (from CT200) / Instantaneous (combi) / DHW storage tank / No hot water | Instantaneous hides extra DHW, its duration, the storage temperature level and thermal disinfection. *No hot water* hides all DHW entities. Automatic uses the type the CT200 reports (`hotWaterSystem`); only `instant` is recognized, storage is never inferred. A heating buffer tank is not a DHW storage tank. |
| Who drives the room valves? | Unknown / External controller / Bosch thermostatic valves / Mixed | External hides the zone valve position (the CT200 then only controls the boiler, e.g. with Homematic IP room control). |
| Bosch open window detection | From system profile / Supported / Not supported | Not supported hides the zone and system window detection entities. *From system profile* means not supported for external valves, supported for Bosch or mixed valves, unchanged when unknown. A third-party window contact does not count. |

How entities are hidden:

- Hidden entities are marked *hidden by integration* in the entity registry. They keep
  their state, history and statistics, and stay reachable under **Settings → Entities**.
- Entities you hid yourself are never touched. Switching back to the full view shows
  again only what the integration hid.
- If the CT200 does not report its DHW type at startup, DHW entities keep their current
  visibility instead of flipping.
- Operating modes (manual/automatic, boost, night or summer/winter switching) are not
  part of the profile: they can change at any time and never hide entities.

New installations start with the profile view; existing installations keep the full
view until you switch.

## Upgrade notes

### v0.4.0

- New **system profile** options (see *Configuration*). Existing installations keep the
  full view, so nothing changes until you opt in.

### v0.3.2

- **Thermal disinfection start time is now a time entity.** The former number entity
  (minutes after midnight, e.g. `number.thermal_disinfect_time`) is replaced by a time
  entity (e.g. `time.thermal_disinfect_time`; HA appends `_2` if that ID is taken). Its
  name, icon, area, aliases and enabled/visible state are carried over. Automations and
  dashboards are not updated automatically: `number.set_value` with `value: 60` becomes
  `time.set_value` with `time: "01:00:00"`. The history of the old number entity is not
  carried over.
- **Zone target temperature.** The climate entity now writes the manual setpoint in manual
  mode and the clock override setpoint in automatic mode (the effective setpoint is
  read-only). The current mode is read from Bosch right before the write; in mode `off`
  the action is rejected. `climate.set_temperature` with `hvac_mode` switches the mode
  first.
- **DHW limits** follow the CT200: extra DHW duration 15–2880 min in 15-min steps,
  high temperature level 10–80 °C in 1 °C steps.

## Debugging

- **Diagnostics:** *Settings → Devices & Services → Bosch CT200 → Download diagnostics*
  (tokens and identifiers are redacted).
- **Read/write any PointT path:** actions `bosch.send_custom_get`,
  `bosch.send_custom_put_string` and `bosch.send_custom_put_float`.

The standalone PointT tools used during development (token refresh, endpoint scan, bulk
probe) are not part of this repository.

## Development

Run the tests from the repository root:

```bash
python3 -m venv venv
./venv/bin/pip install homeassistant pytest pytest-asyncio
./venv/bin/python -m pytest -q tests
```
