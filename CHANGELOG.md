# Changelog

All notable changes to this integration. Versions follow the GitHub releases;
each entry lists what changed and what to do when upgrading.

## v0.5.7 – 2026-12-10

### Added

- Heat source sensor **Heating circuit power request** (German *Leistungsanforderung
  Heizkreis*): the power (0–100 %) the CT200 reports as requested for heating circuit
  `hc1` (`/heatingCircuits/hc1/powerSetpoint`). Together with the status code it helps
  to tell whether a burner pause comes from the boiler (e.g. 204 standby or 202
  anti-cycle delay while power is requested) or from the controller.

### Upgrading

No action needed; the sensor is created automatically with the other heat source
entities.

## v0.5.6 – 2026-12-02

### Changed

- Clearer status texts for operating states: 202 "Anti-cycle delay active" / "Taktsperre
  aktiv", 305 "… (hot water)" / "… (Warmwasser)", 208 test mode active, 268 component
  test mode active, 270 ignition in progress, 283 burner starting, 321 self-test running.

### Upgrading

If a template or automation matches one of these descriptions, switch it to the numeric
status code before updating.

## v0.5.5 – 2026-12-02

### Added

- All 140 cause codes of the Bosch Condens 6000 W manual (operating states and faults)
  are described. The status code sensor has the attributes `description` (German when
  Home Assistant runs in German, otherwise English), `display_code` (as listed in the
  manual, e.g. `CE`, `EA`) and `category` (static classification from the manual:
  `operation`, `locking`, `blocking` or `warning`).

### Fixed

- Status code 308 means "pump running with air", not "pump running".

### Changed

- Several English status descriptions were reworded (e.g. 201 "Hot water active"), and
  with Home Assistant in German the description is German.

### Upgrading

If a template or automation compares the description text, switch it to the numeric
status code before updating (e.g. 201 for hot water operation).

## v0.5.4 – 2026-12-02

### Changed

- Sign-in and re-authentication instructions: open the browser developer tools with
  *Preserve log* before signing in; German texts translated; the cause of a rejected
  token is described as a possibility, not a fact.
- The action forms now mark required fields, show unquoted resource paths in the
  examples, and allow numeric input outside the former UI range of 0–70.
- Log messages of the integration, including error texts and tracebacks, show only the
  last three characters of the gateway ID and UUID, also inside PointT URLs.
- German translation of the remaining setup texts; the error for a sign-in without
  access to the configured CT200 matches the actual check.
- README: installation, sign-in, thermostat, availability, gas energy statistics,
  actions, languages, support and removal are documented; upgrade notes moved to this
  changelog.

### Upgrading

No action required. Update and restart.

## v0.5.3 – 2026-12-02

**Install before updating Home Assistant to 2026.12.**

### Fixed

- Renaming a Bosch entity ID on Home Assistant 2026.11 no longer makes the entity
  disappear until the next reload. Sub-devices now link to the CT200 control unit by its
  device ID (`via_device_id`) instead of the deprecated identifier.
- Re-authentication no longer uses the reload helper that Home Assistant 2026.11 marks
  for change in 2026.12: a successful sign-in schedules one reload; automatic token
  renewal still runs without a reload.
- Removed further usage that Home Assistant 2026.11 reports as deprecated: thermostat
  temperature properties, the config flow connection class, and the device lookup of the
  `bosch.send_custom_*` actions.

### Upgrading

No action required. Update and restart. The minimum version stays Home Assistant 2025.7.

## v0.5.2 – 2026-12-02

### Changed

- The zone climate entity is named *Thermostat* (translated) instead of repeating the
  zone device name, which was cut off on the device page. Existing entity IDs and
  custom names are kept.

### Fixed

- Options saved while the integration is still loading: polling, created entities and
  the registry cleanup follow one consistent selection; if the options changed
  meanwhile, the integration reloads exactly once.

## v0.5.1 – 2026-12-02

### Fixed

- Outdoor/indoor temperature, humidity, chip/PCB temperature, temperature offset, away
  temperature, PIR sensitivity and splash screen show their already polled value right
  after Home Assistant starts or the integration is reloaded, instead of *unknown* for
  about a minute.

## v0.5.0 – 2026-12-02

Requires Home Assistant 2025.7 or newer.

### Added

- **Entities (options):** choose a preset and adjust nine feature groups (see README →
  *Entities (options)*). Entities of unselected groups are not created and their values
  are not polled. The confirm step lists the entities that will be removed; selecting a
  group again restores them with their entity ID, if it is still free.
- **Mode-dependent values:** inactive derived values show *unknown*; settings keep their
  values. Where the controlling mode is known, `applies` tells whether a setting is
  relevant and `inactive_reason` explains why not (see README → *Values that depend on
  the operating mode*).

### Changed

- **Device layout:** one root device *EasyControl CT200* (the former *Bosch CT200* hub
  and *Thermostat* device) with the sub-devices zone, heating circuit, hot water and heat
  source, all with translated names.
- **Entity names** are short and prefixed by the device name (e.g. *Heizkreis 1 Heating
  Curve Min*); only displayed names change.
- The v0.4.0 system profile is replaced by the entity options.

### Fixed

- The open window detection switch reads and writes the CT200's `on`/`off` values.

### Upgrading

- Root, zone, heating circuit and hot water get new device identifiers (the heat source
  keeps its device). Entities move to the new devices automatically; entity IDs and
  history are kept. The old devices stay empty and can be deleted under *Settings →
  Devices* once no entity of the integration is left on them.
- There is no automatic migration of device settings: areas or names set on the old
  devices, and automations that target them by device, have to be moved to the new
  devices.
- Recommended order: upgrade and keep all groups selected (default) → move areas, names
  and device-based automations to the new devices and delete the old ones → show
  entities hidden by the v0.4.0 profile again (*hidden by integration*) → choose a preset.
- When upgrading directly from before v0.3.2, copy the old thermal disinfection number's
  settings and update automations and dashboards to use the new time entity before
  deleting the old number under *Settings → Entities*.

## v0.4.0 – 2026-12-01

### Added

- System profile in the options that hid entities which cannot apply to the equipment
  (replaced by the entity options in v0.5.0). Hidden entities kept their entity IDs and
  history; existing entries kept the full view until the profile was switched on.

## v0.3.2 – 2026-12-01

### Fixed

- **Zone target temperature now reaches the CT200.** The climate entity writes the
  manual setpoint in manual mode and the clock override setpoint in automatic mode (the
  effective setpoint is read-only). Unless the call sets a mode, the mode is read from
  Bosch right before the write; in mode `off` the action is rejected. `climate.set_temperature` with `hvac_mode`
  switches the mode first. Values off the 0.5 °C grid are rejected; °F installations
  use a 0.9 °F step.
- **DHW limits** follow the CT200: extra DHW duration 15–2880 min in 15-min steps, high
  temperature level 10–80 °C in 1 °C steps; placeholder values such as 0 °C on combi
  boilers show as unknown.

### Changed

- The thermal disinfection start time is a **time entity** (e.g.
  `time.thermal_disinfect_time`) instead of a number in minutes after midnight.

### Upgrading

- v0.3.2 to v0.4.0 carried name, icon, area, aliases, labels and visibility over from
  the old number entity to the new time entity (Home Assistant appends `_2` if the
  entity ID is taken). This migration was removed in v0.5.0: when upgrading directly
  from an older version to v0.5.x, copy these settings and update automations before
  deleting the orphaned number entity.
- Automations and dashboards are not updated automatically: `number.set_value` with
  `value: 60` becomes `time.set_value` with `time: "01:00:00"`. The history of the old
  number entity is not carried over.

## v0.3.1 – 2026-11-30

### Changed

- An empty boiler display code is shown as *No code* (de: *Kein Code*) instead of
  *unknown*. A value never received stays unavailable.

## v0.3.0 – 2026-11-30

### Added

- **Heat source device:** supply/return temperature, spread, burner and pump modulation,
  burner mode, burner start counter, status code with description, display code, active
  notifications, anti-cycle time; binary sensors for flame, blocking error, locking
  error and maintenance request.
- **Gas energy statistics** (kWh, daily) for heating and hot water plus the daily
  outdoor mean, imported from the CT200 energy history as long-term statistics
  (backfilled, then updated every 6 h); selectable as a gas source in the Energy
  dashboard.
- **Diagnostics download** (credentials and identifiers redacted).

### Changed

- Entities become unavailable when their data is older than 10 minutes (settings polled
  every 15 minutes: 30 minutes); a poll without any valid value fails visibly.
- Re-authentication starts only on a confirmed credential rejection; temporary network
  or server errors are retried.
- Failed writes are reported as errors in Home Assistant.
- Live values are polled every minute, four groups of rarely changing settings every 15
  minutes.

## v0.2.0 – 2026-05-17

### Added

- **Re-authentication:** when Bosch SingleKey ID rejects the stored refresh token, Home
  Assistant opens a re-authentication prompt for the existing Bosch CT200 entry;
  repeating the browser sign-in recovers the entry in place.

### Fixed

- Setup no longer retries endlessly on authentication failures.

## v0.1.0 – 2026-05-17

Initial CT200 cloud integration with manual SingleKey ID sign-in and PointT polling.
