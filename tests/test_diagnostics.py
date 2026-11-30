"""Diagnostics download (brief-implementer-heatsource.md §3)."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.bosch.const import COORDINATOR, DOMAIN, ENERGY, GATEWAY
from custom_components.bosch.diagnostics import async_get_config_entry_diagnostics
from custom_components.bosch.rest_gateway_wrapper import RestGatewayWrapper

UUID = "7f3a-uuid-SERIAL-0042"
DEVICE_ID = "123456789"
ACCESS = "ACCESS-TOKEN-VALUE"
REFRESH = "REFRESH-TOKEN-VALUE"


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


async def _gateway():
    client = MagicMock()
    client.device_id = DEVICE_ID
    client.get_device_info = AsyncMock(return_value={"uuid": UUID, "firmware": "05.04.00", "product_id": "x"})
    values = {
        "/zones/zn1/temperatureActual": 19.5,
        "/heatSources/actualSupplyTemperature": 24.2,
        "/heatSources/antiFastCycleTime": 15.0,
    }

    async def _post_bulk(paths):
        entries = [
            {"resourcePath": p, "serverStatus": 200,
             "gatewayResponse": {"status": 200, "payload": {"id": p, "value": values[p]}}}
            for p in paths if p in values
        ]
        entries += [
            {"resourcePath": "/heatSources/returnTemperature", "serverStatus": 403, "gatewayResponse": None}
        ] if "/heatSources/returnTemperature" in paths else []
        return [{"gatewayId": DEVICE_ID, "resourcePaths": entries}]

    client.post_bulk_resources = AsyncMock(side_effect=_post_bulk)
    entry = MagicMock()
    entry.data = {"device_id": DEVICE_ID, "uuid": UUID}
    gateway = RestGatewayWrapper(client=client, entry=entry, hass=MagicMock())
    clock = FakeClock()
    gateway._clock = clock
    await gateway.initialize()
    await gateway.update()
    clock.now += 30
    # Make the supply temperature stale.
    gateway._last_valid["/heatSources/actualSupplyTemperature"] -= 3600
    return gateway


def _entry():
    return SimpleNamespace(
        entry_id="entry-1",
        title=f"Bosch CT200 ({DEVICE_ID})",
        unique_id=UUID,
        data={"device_id": DEVICE_ID, "uuid": UUID, "access_token": ACCESS, "refresh_token": REFRESH},
    )


def _importer():
    return SimpleNamespace(
        last_run=datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc),
        last_success=datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc),
        last_error=None,
        last_error_info=None,
        last_imported_day=date(2026, 11, 29),
        recorder_available=True,
    )


async def _diagnostics(gateway, importer):
    coordinator = SimpleNamespace(last_update_success=True, update_interval=None)
    hass = SimpleNamespace(data={DOMAIN: {UUID: {GATEWAY: gateway, COORDINATOR: coordinator, ENERGY: importer}}})
    with patch("custom_components.bosch.diagnostics.er") as er:
        er.async_entries_for_config_entry.return_value = [object()] * 59
        return await async_get_config_entry_diagnostics(hass, _entry())


@pytest.mark.asyncio
async def test_diagnostics_content():
    gateway = await _gateway()

    diag = await _diagnostics(gateway, _importer())

    assert diag["firmware"] == "05.04.00"
    assert diag["entity_count"] == 59
    assert diag["coordinator"]["last_update_success"] is True
    groups = diag["polling"]["groups"]
    assert groups["heat_source"]["interval_s"] == 60.0
    assert groups["heat_source_config"]["interval_s"] == 900.0
    assert groups["zone_core"]["last_success_age_s"] == 30.0
    assert "/heatSources/actualSupplyTemperature" in diag["polling"]["stale_paths"]
    assert "/heatSources/returnTemperature" in diag["polling"]["blacklisted_paths"]
    assert "/heatSources/returnTemperature" not in diag["polling"]["never_received_paths"]
    assert "/system/appliance/causeCode" in diag["polling"]["never_received_paths"]
    assert diag["energy_import"] == {
        "recorder_available": True,
        "last_run": "2026-11-30T21:00:00+00:00",
        "last_success": "2026-11-30T21:00:00+00:00",
        "last_error": None,
        "last_imported_day": "2026-11-29",
    }


@pytest.mark.asyncio
async def test_diagnostics_contain_no_secrets_or_identifiers():
    gateway = await _gateway()
    importer = _importer()
    slug = "7f3a_uuid_serial_0042"  # normalized UUID as used in statistic IDs
    importer.last_error = (
        f"ClientResponseError: token={ACCESS} refresh={REFRESH} "
        f"bosch:gas_heating_{slug} {UUID} / {DEVICE_ID}"
    )
    importer.last_error_info = {"phase": "page", "type": "ClientResponseError", "http_status": 503}

    diag = await _diagnostics(gateway, importer)
    text = json.dumps(diag, default=str)

    for secret in (ACCESS, REFRESH, UUID, DEVICE_ID, slug, "SECRET"):
        assert secret not in text
    # S3: only the structured category is exported, never the message.
    assert diag["energy_import"]["last_error"] == {
        "phase": "page", "type": "ClientResponseError", "http_status": 503,
    }
    assert "/heatSources/info" not in text
    json.loads(text)  # serialisable


@pytest.mark.asyncio
async def test_diagnostics_without_energy_import():
    gateway = await _gateway()

    diag = await _diagnostics(gateway, None)

    assert diag["energy_import"] is None
