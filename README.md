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

- Home Assistant 2025.7+
- Python 3.12+
- A Bosch account that can access the CT200 through SingleKey ID / PointT

## Installation

Install as a custom component in Home Assistant, for example via HACS or by copying `custom_components/bosch` into your Home Assistant config directory.

## Configuration

1. Add the Bosch integration in Home Assistant.
2. Follow the manual browser authorization flow.
3. Paste the redirect URL or extracted authorization code into the config flow.
4. The integration will exchange the code and discover your CT200 gateway(s). If your account has multiple CT200 devices, you'll be asked to select one.

## Upgrade notes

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

Useful local tools live in:

- [`../debug/refresh_pointt_token.py`](../debug/refresh_pointt_token.py)
- [`../debug/scan_all_endpoints.py`](../debug/scan_all_endpoints.py)
- [`../debug/probe_pointt_bulk.py`](../debug/probe_pointt_bulk.py)

See [`../debug/README.md`](../debug/README.md) for usage and execution order.

## Development

Run tests from the component directory:

```bash
./venv/bin/python -m pytest -q
```
