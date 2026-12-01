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

- Home Assistant 2025.7+ (as declared in `hacs.json`; needed to restore entity IDs and
  settings when a feature group is selected again)
- Python 3.12+
- A Bosch account that can access the CT200 through SingleKey ID / PointT

## Installation

Install as a custom component in Home Assistant, for example via HACS or by copying `custom_components/bosch` into your Home Assistant config directory.

## Configuration

1. Add the Bosch integration in Home Assistant.
2. Follow the manual browser authorization flow.
3. Paste the redirect URL or extracted authorization code into the config flow.
4. The integration will exchange the code and discover your CT200 gateway(s). If your account has multiple CT200 devices, you'll be asked to select one.

### Entities (options)

Open the integration and choose **Configure** to decide which optional entities are
created. Pick a preset, adjust the feature groups and confirm; the confirmation lists
the entities that will be removed. Saving reloads the integration; nothing is written
to the CT200.

| Preset | Feature groups |
|---|---|
| Combi boiler, room valves driven by another system | Clock program, boost, night and summer/winter switching, away mode, control unit settings |
| DHW storage tank, Bosch thermostatic valves | Everything except diagnostics |
| Everything (default) | All groups |
| Custom | Your own selection |

| Feature group | Entities |
|---|---|
| DHW storage | Extra DHW and its duration, storage temperature level, thermal disinfection (state, weekday, time, last result) |
| Bosch valves | Zone valve position |
| Bosch open window detection | Zone and system window detection switches, window status, duration, temperature |
| Clock program | Program, override setpoint, next setpoint, time to next setpoint, optimum start, heat-up rate, setpoint optimization |
| Boost | Boost mode, remaining time, duration, temperature |
| Night and summer/winter switching | Switch modes, thresholds, operating season |
| Away mode | Away mode, auto away, away temperature |
| Control unit settings | Child lock, notification light, PIR sensitivity, splash screen, temperature offset |
| Diagnostics | Chip and PCB temperature |

Core entities (zone climate and temperatures, manual setpoint, heating curve, supply
limits and setpoint, DHW mode, state and temperature, boiler data, outdoor and indoor
temperature and humidity) are always created.

- Entities of unselected groups are not created and their values are not polled.
- Their registry entries are removed; history stays in the recorder. Selecting the group
  again brings them back with the same entity ID and your settings (name, area, labels,
  visibility), provided that entity ID has not been taken by another entity meanwhile.
- The confirmation lists the entities that will be removed, also while the integration
  is not loaded.
- The first page shows the DHW type the CT200 reports (`instant` = combi boiler).

### Devices

| Device | Contents |
|---|---|
| EasyControl CT200 | Control unit: display, child lock, away mode, window detection settings, indoor and outdoor temperature |
| Zone *name* | Room climate entity, manual setpoint, clock program and override |
| Heating circuit *n* | Heating curve, supply limits and setpoint, boost, night and summer/winter switching |
| Hot water *n* | DHW mode, temperature and settings |
| Heat source | Boiler temperatures, burner, modulation, starts, errors |

Device names are translated (e.g. German: *Bedienteil EasyControl CT200*, *Heizzone …*,
*Heizkreis 1*, *Warmwasser 1*, *Wärmeerzeuger*). Names you set yourself are kept.

### Values that depend on the operating mode

Some values only mean something in a certain mode. They are never removed for that;
instead, based on the freshly polled mode:

- **Shown as unknown** while not applicable (instead of placeholders like 0 °C or 0 min):
  next setpoint, time to next setpoint and optimum start while the zone is in manual mode
  or off; the clock override setpoint outside automatic mode; the remaining boost time
  while boost is off.
- **Settings keep their value** and get the attributes `applies` and `inactive_reason`.
  They do not apply: the manual setpoint outside manual mode; clock program and heat-up
  rate outside automatic mode; the night threshold while the night switch is off; the
  summer/winter threshold while that switch is off; window detection duration and
  temperature while window detection is off.
- A clock override setpoint of 0 °C is shown as unknown (display rule: the CT200 reports
  0 when no override is set).

If the mode is unknown, stale or reports a value the integration does not know, the
values are shown unchanged without these attributes.

## Upgrade notes

### v0.5.0

- **Entities (options)** replace the v0.4.0 system profile: instead of hiding entities,
  unselected feature groups are not created at all (see *Configuration*). After the
  upgrade all groups are selected until you choose a preset.
- **Device layout.** One root device *EasyControl CT200* (the former *Bosch CT200* hub
  and *Thermostat* device) with the sub-devices zone, heating circuit, hot water and heat
  source, all with translated names. Root, zone, heating circuit and hot water get new
  device identifiers (the heat source keeps its device). Entities move to the new devices
  automatically; entity IDs and history are kept. The old devices stay empty and can be
  deleted under *Settings → Devices* (only once no entity of the integration is left on
  them). There is no automatic migration: areas or names you set on the old devices, and
  automations that target them by device, have to be moved to the new devices.
- **Recommended order:** upgrade and keep all groups selected (default) → move areas,
  names and device-based automations to the new devices and delete the old ones → show
  entities hidden by the v0.4.0 profile again (*hidden by integration*) → choose a preset.
- **Entity names** are short and prefixed by the device name (e.g. *Heizkreis 1 Heating
  Curve Min*); only displayed names change. The zone climate entity is named after its
  zone device.
- **Mode-dependent values** show *unknown* when they do not apply (see *Configuration*).
- The open window detection switch now reads and writes the CT200's `on`/`off` values.
- Upgrading from a version before v0.3.2 leaves the former thermal disinfection number
  entity behind; delete it under *Settings → Entities*.

### v0.4.0

- System profile options that hid entities (replaced by *Entities* in v0.5.0).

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
