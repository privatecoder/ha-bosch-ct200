# ha-bosch-ct200

Home Assistant custom integration for the Bosch CT200 / EasyControl thermostat, using
Bosch SingleKey ID sign-in and the Bosch PointT cloud API.

Repository: `https://github.com/privatecoder/ha-bosch-ct200`

## Scope

- One Home Assistant entry per CT200; all data comes from the Bosch cloud (no local API).
- The integration models one zone (`zn1`), one heating circuit (`hc1`), one hot water
  circuit (`dhw1`) and one heat source (`hs1`). Values depend on what the gateway
  provides; resources it does not provide stay unavailable.
- Values are polled in bulk requests: live values and most system settings every minute,
  four groups of rarely changing settings every 15 minutes.

## Requirements

- Home Assistant 2025.7 or newer.
- A Bosch account (SingleKey ID) with access to the CT200.
- A desktop browser for the one-time sign-in (developer tools are needed, see below).

## Installation

- **HACS:** add this repository as a custom repository of type *Integration* (if it is
  not listed), then download *Bosch CT200*.
- **Manual:** copy the folder so that `<config>/custom_components/bosch/manifest.json`
  exists.

Restart Home Assistant, then add the integration under *Settings → Devices & services →
Add integration → Bosch CT200*.

## Sign-in

Bosch only redirects the sign-in to the EasyControl app, so the authorization code has
to be copied from the browser:

1. Keep the Home Assistant dialog open. Open a new browser tab for the Bosch sign-in, open
   the developer tools there (F12), switch to their *Network* panel and enable
   *Preserve log*.
2. Copy the authorization link from the Home Assistant dialog into that tab and sign in
   with your Bosch ID.
3. The page may stay blank or on a redirection page afterwards; this is expected.
4. In the *Network* panel, find the request starting with
   `com.bosch.tt.dashtt.pointt://app/login?code=...` and copy its full URL.
5. Paste it into the same Home Assistant dialog. Paste it nowhere else: it grants access
   to your account.

If the account has several CT200 that are not set up yet, you choose one; a single one is
added directly; without any, the dialog reports that no CT200 was found.

**Re-authentication:** if Bosch rejects the stored token (for example after signing in
again elsewhere with the same account, a password change or token expiry), Home
Assistant shows a re-authentication prompt for the existing entry. Repeat the sign-in
with an account that has access to the same CT200. The entry is reloaded once; regular
token renewal runs in the background without a reload.

## Configuration

### Entities (options)

Open the integration and choose **Configure** to decide which optional entities are
created. Pick a preset, adjust the feature groups and confirm; the confirmation lists
the entities that will be removed. Changing the selection reloads the integration;
nothing is written to the CT200.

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

Core entities do not depend on the selection: zone thermostat and temperatures, manual
setpoint, heating curve, supply limits and setpoint, DHW mode, state and temperature,
boiler data, outdoor and indoor temperature and humidity.

- Entities of unselected groups are not created and their values are not polled
  (resources shared with a selected group are still polled).
- Their registry entries are removed; their history stays in the recorder under its
  normal retention. Selecting the group again in the same entry brings them back with
  the same entity ID and your settings (name, area, labels, visibility), provided that
  entity ID has not been taken by another entity meanwhile.
- The first page shows the DHW type the CT200 reports (`instant` = combi boiler) as a
  hint; the choice is yours.

### Devices

| Device | Contents |
|---|---|
| EasyControl CT200 | Control unit: display, child lock, away mode, window detection settings, indoor and outdoor temperature |
| Zone *name* | Thermostat (climate entity), manual setpoint, clock program and override |
| Heating circuit *n* | Heating curve, supply limits and setpoint, boost, night and summer/winter switching |
| Hot water *n* | DHW mode, temperature and settings |
| Heat source | Boiler temperatures, burner, modulation, heating circuit power request, starts, errors |

Device names are translated (e.g. German: *Bedienteil EasyControl CT200*, *Heizzone …*,
*Heizkreis 1*, *Warmwasser 1*, *Wärmeerzeuger*). Entity names are short and prefixed by
the device name, e.g. *Heizzone Wohnzimmer Thermostat*. Names you set yourself are kept.

### Thermostat

- **Heat** (manual) writes the manual setpoint; **Auto** (clock program) writes the clock
  override setpoint; in **Off** a setpoint change is rejected. Unless the call sets a
  mode, the mode is read from Bosch right before the write; `climate.set_temperature`
  with `hvac_mode` switches the mode first.
- Setpoints use 0.5 °C steps (0.9 °F); other values are rejected before anything is sent.

### Values that depend on the operating mode

Some values only mean something in a certain mode. They are never removed for that;
instead, based on the freshly polled mode:

- **Derived values are shown as unknown** while not applicable (instead of placeholders
  like 0 °C or 0 min): next setpoint, time to next setpoint and optimum start while the
  zone is in manual mode or off; the clock override setpoint outside automatic mode; the
  remaining boost time while boost is off.
- **Settings keep their value** and get the attributes `applies` and `inactive_reason`.
  They do not apply: the manual setpoint outside manual mode; clock program and heat-up
  rate outside automatic mode; the night threshold while the night switch is off; the
  summer/winter threshold while that switch is off; window detection duration and
  temperature while window detection is off.
- A clock override setpoint of 0 °C is shown as unknown (the CT200 reports 0 when no
  override is set).

If the mode is unknown, stale or reports a value the integration does not know, the
values are shown unchanged without these attributes.

### Availability

Entities become unavailable when their value is older than 10 minutes (values of the
four slow groups: 30 minutes). A poll that returns no valid value at all fails, and all
entities become unavailable until the next successful poll.

## Gas energy statistics

With the recorder enabled, the integration imports the CT200 energy history as
long-term statistics: completed local calendar days are backfilled from the history the
CT200 provides, then updated every 6 hours. There are no `sensor.*` entities for this.

| Statistic | Unit |
|---|---|
| Gas heating (CT200) | kWh per day |
| Gas hot water (CT200) | kWh per day |
| Outdoor temperature daily (CT200) | °C (daily mean) |

Add the two gas statistics in the Energy dashboard as gas sources. If they are missing,
check `recorder_available`, `last_success`, `last_imported_day` and `last_error` in the
diagnostics download. All other entities work without the recorder.

## Actions

| Action | Purpose |
|---|---|
| `bosch.update_thermostat` | Request an immediate refresh (the slow groups keep their 15-minute interval). |
| `bosch.send_custom_get` | Read a PointT resource; `path` starts with `/`, e.g. `/zones/zn1/temperatureActual`. Returns `data`, a list with one payload per selected CT200. |
| `bosch.send_custom_put_float` | Write a number (`path`, `value`). |
| `bosch.send_custom_put_string` | Write a text (`path`, `value`). |

The write actions change the device. Bosch accepts only writable resources and valid
values. All selected devices are checked before the first write; writes to several
devices are not a transaction.

## Languages

Setup and options are available in English and German. Device names and some entity
names are translated; other entity names and action descriptions are in English. French, Italian, Dutch, Polish and Slovak are incomplete
(among others options, presets, feature groups and boiler entities are missing); missing
texts fall back to English.

## Troubleshooting and support

- **Boiler status:** the heat source's status code sensor explains every cause code of
  the Bosch Condens 6000 W manual in its attributes: `description` (German or English,
  following the Home Assistant language), `display_code` as listed in the manual for
  that cause code (e.g. `CE`, `EA`; empty where the manual lists none or is ambiguous,
  as for 213 and 237) and `category`. The category is a static classification from the
  manual, not the boiler's current state: `operation` (normal state or sequence),
  `locking` (lock-out fault table; 224, 227, 240 and 241 are also in the blocking
  table), `blocking` (blocking table only) and `warning` (remaining conditions listed in neither fault table). What the
  boiler actually shows is in the display code sensor; follow the boiler's display and
  the manual for what to do. Other boiler models may use codes differently.
- **Heating circuit power request:** this heat source sensor shows the power (0–100 %)
  the CT200 reports as requested for heating circuit `hc1`. It is the controller's
  value; what the boiler itself uses (e.g. its flow setpoint in the info menu) is not
  available via the cloud. If the request stays above 0 while the boiler reports
  standby (204) or anti-cycle delay (202), the pause most likely comes from the boiler's
  own restart logic (anti-cycle time and restart temperature drop) rather than from a
  missing heat demand.
- **Diagnostics:** *Settings → Devices & services → Bosch CT200 → Download diagnostics*.
  Tokens and identifiers are redacted; prefer it over logs. Log messages of the
  integration show only the last three characters of the gateway ID and UUID; Home
  Assistant's own messages (e.g. the entry title) may contain the full ID.
- Before sharing logs, screenshots or statistic IDs, remove gateway IDs, room names and
  sign-in URLs.

## Removal

- To stop using a feature group, deselect it in the options (see above).
- To remove the integration: update automations and dashboards that use its entities,
  delete the Bosch CT200 entry under *Settings → Devices & services*, then remove the
  integration in HACS (or delete `<config>/custom_components/bosch`) and restart Home
  Assistant. Imported energy statistics are not deleted automatically; remove them under
  *Developer tools → Statistics* if wanted.

## Changelog

Changes and upgrade steps per version: [CHANGELOG.md](CHANGELOG.md). Release process:
[RELEASING.md](RELEASING.md).
