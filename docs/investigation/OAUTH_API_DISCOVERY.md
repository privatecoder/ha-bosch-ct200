# OAuth2 REST API Discovery for CT200

## Summary

The CT200 / EasyControl path in this repository uses Bosch SingleKey OAuth2 plus the PointT REST API.

## Key Findings

### Authentication

- OAuth2 with PKCE
- Redirect URI: `com.bosch.tt.dashtt.pointt://app/login`
- Working browser login flow uses the wrapped `https://singlekey-id.com/de-de/login?ReturnUrl=...` form

### API

- Base URL: `https://pointt-api.bosch-thermotechnology.com`
- Resource path format: `GET /pointt-api/api/v1/gateways/{deviceId}/resource{path}`,
  where `{path}` starts with `/` (e.g. `/zones/zn1/temperatureActual`). Only resources
  the gateway grants access to can be read.
- Bulk endpoint:
  `POST /pointt-api/api/v1/bulk`

### Device Identification

- CT200 / EasyControl device type: `rrc2`

### Endpoint Shape

- Parent resources often return `refEnum` containers with `references`
- Live values are typically returned by leaf endpoints
- Leaf payloads may carry `writeable`, `used`, `available`, `minValue`, `maxValue` and
  `stepSize`. The flags are incomplete and sometimes contradict the device's behaviour,
  so the integration does not filter entities by them. Example: the zone's effective
  setpoint `temperatureHeatingSetpoint` is read-only (`writeable: 0`). Setpoints are
  written to `manualTemperatureHeating` (manual mode) or
  `clockOverride/temperatureHeating` (automatic mode).

### Bulk Polling

The CT200 modeled read set is suitable for bulk polling. The repository validates bulk reads for representative paths across:

- zones
- system sensors and settings
- heating circuits
- DHW circuits
- heat source (temperatures, burner, modulation, status) and notifications

### Known Unsupported / Unauthorized Endpoint

- `/zones/zn1/humidity`

This path appears in discovery but returned `403 Forbidden` in direct testing and should not be treated as a modeled sensor. The indoor humidity entity uses a different, accessible source: `/system/sensors/humidity/indoor_h1`.

## Related Tools

The token refresh, endpoint scan and bulk probe tools used for this discovery are not
part of this repository. Inside Home Assistant, `bosch.send_custom_get` reads any
PointT path with the integration's own session.
