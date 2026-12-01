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
| View | Full / System profile | System profile hides entities that cannot apply to the equipment below. Full shows again what the profile hid (entities you hid or disabled yourself stay as they are). |
| Domestic hot water | Automatic (from CT200) / Instantaneous (combi) / DHW storage tank / No hot water | Instantaneous hides extra DHW, its duration, the storage temperature level and thermal disinfection. *No hot water* hides all DHW entities. Automatic uses the type the CT200 reports (`hotWaterSystem`); only `instant` is recognized, storage is never inferred. A heating buffer tank is not a DHW storage tank. |
| Who drives the room valves? | Unknown / External controller / Bosch thermostatic valves / Mixed | External (another controller, e.g. Homematic IP, drives the room valves) hides the zone valve position. |
| Bosch open window detection | From system profile / Supported / Not supported | Not supported hides the zone and system window detection entities. *From system profile* means not supported for external valves and shown for Bosch, mixed or unknown valves. A third-party window contact does not count. |

How entities are hidden:

- Hidden entities are marked *hidden by integration* in the entity registry. They keep
  their state, history and statistics, stay reachable under **Settings → Entities** and
  can still be used by their entity ID.
- **Automations:** actions that target a device, area or label skip hidden entities. Check
  such automations before switching to the profile view.
- The profile only reverts what it hid itself. Entities you hid yourself are never
  touched, and an entity you show again stays visible as long as the profile decision for
  it does not change.
- The options dialog lists the entities the profile currently hides. Before saving a
  selection that changes visibility, a confirmation step lists the entities that will be
  hidden (with the reason) or shown again.
- If the CT200 does not report its DHW type at startup, DHW entities keep their current
  visibility; the profile is applied as soon as the type is reported.
- Operating modes (manual/automatic, boost, night or summer/winter switching) are not
  part of the profile: they can change at any time and never hide entities.

New installations start with the profile view; existing installations keep the full
view until you switch.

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

Some values only mean something in a certain mode. They are never hidden; instead:

- **Shown as unknown** while not applicable (instead of placeholders like 0 °C or 0 min):
  next setpoint, time to next setpoint and optimum start outside the zone's automatic
  mode, the clock override setpoint when no override is active, the remaining boost time
  while boost is off.
- **Settings keep their value** and get the attributes `applies` and `inactive_reason`:
  manual setpoint (manual mode), clock program and heat-up rate (automatic mode), night
  threshold (night switch off), summer/winter threshold (switch not automatic), window
  detection duration and temperature (window detection off).

If the mode itself is unknown or stale, the values are shown unchanged.

## Upgrade notes

### v0.5.0

- **Device layout.** The CT200 and the former *Thermostat* device are one root device
  (*EasyControl CT200*); zone, heating circuit, hot water and heat source are its
  sub-devices with translated names. Existing devices are migrated in place: device IDs,
  areas, your own names, entity IDs and history are kept.
- **Entity names** are now short and prefixed by the device name (e.g. *Heizkreis 1
  Heating Curve Min*). Only the displayed names change; entity IDs stay the same. The
  zone climate entity is named after its zone device.
- **Mode-dependent values** show *unknown* when they do not apply (see *Configuration*).
  Automations that compared e.g. the next setpoint with 0 should check for `unknown`.
- The system profile dialog previews visibility changes before saving.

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
