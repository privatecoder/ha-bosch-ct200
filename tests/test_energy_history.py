"""Energy history (daily kWh) import into HA long-term statistics (A4)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.components.recorder.statistics import valid_statistic_id
from homeassistant.util import dt as dt_util

try:  # HA >= 2025.x; 2024.12 has no mean_type (has_mean instead)
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # pragma: no cover - exercised on old HA only
    StatisticMeanType = None

from custom_components.bosch import energy_history
from custom_components.bosch.energy_history import (
    DailyEnergy,
    EnergyHistoryImporter,
    async_setup_energy_import,
    merge_days,
    parse_history_entries,
)

UUID = "AbC-123"
TZ = "Europe/Madrid"


@pytest.fixture(autouse=True)
def _timezone():
    # get_default_time_zone() is newer than 2024.12; DEFAULT_TIME_ZONE exists in both.
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(dt_util.get_time_zone(TZ))
    yield
    dt_util.set_default_time_zone(previous)


def _assert_mean_kind(meta: dict, *, mean: bool) -> None:
    """Check the mean flag in the form the installed HA uses."""
    if "mean_type" in energy_history._metadata_keys():
        assert meta["mean_type"] == (StatisticMeanType.ARITHMETIC if mean else StatisticMeanType.NONE)
        assert "has_mean" not in meta
    else:
        assert meta["has_mean"] is mean
        assert "mean_type" not in meta


def _assert_unit_class(meta: dict, unit_class: str) -> None:
    if "unit_class" in energy_history._metadata_keys():
        assert meta["unit_class"] == unit_class
    else:
        assert "unit_class" not in meta


def _day(d: date, gch=None, ghw=None, t=None) -> dict:
    return {"d": d.strftime("%d-%m-%Y"), "T": t, "gCh": gch, "gHw": ghw}


def _history(start: date, count: int) -> list[dict]:
    """`count` consecutive days with gCh = day index + 1, gHw = 0.5, T = 10."""
    return [_day(start + timedelta(days=i), gch=float(i + 1), ghw=0.5, t=10.0) for i in range(count)]


class FakeClient:
    """PointT client stand-in paging through /energy/history like the CT200."""

    def __init__(self, entries: list[dict], total: int | None = None) -> None:
        self.entries = entries
        self.total = len(entries) if total is None else total
        self.calls: list[str] = []

    async def get_resource(self, path: str):
        self.calls.append(path)
        if path == "/energy/historyEntries":
            return {"id": path, "type": "floatValue", "value": float(self.total)}
        if path.startswith("/energy/history?entry="):
            offset = int(path.split("=", 1)[1])
            return {"id": "/energy/history", "type": "energyRecordings", "value": self.entries[offset:offset + 20]}
        raise AssertionError(path)

    @property
    def page_offsets(self) -> list[int]:
        return [int(c.split("=", 1)[1]) for c in self.calls if "?entry=" in c]


def _importer(client, *, last=None, today=date(2026, 11, 30)):
    """Importer with recorder access mocked: `last` maps statistic_id -> (day, sum)."""
    hass = MagicMock()
    importer = EnergyHistoryImporter(hass, client, UUID)
    last = last or {}

    async def _get_last(statistic_id, types):
        return last.get(statistic_id, (None, None))

    importer._async_get_last_statistic = AsyncMock(side_effect=_get_last)
    importer._add_statistics = MagicMock()
    importer._async_recorder_ready = AsyncMock(return_value=True)
    importer._today = lambda: today
    return importer


def _added(importer) -> dict[str, tuple[dict, list[dict]]]:
    return {call.args[0]["statistic_id"]: (call.args[0], call.args[1]) for call in importer._add_statistics.call_args_list}


# ---------------------------------------------------------------------------
# Parsing / dedupe
# ---------------------------------------------------------------------------


def test_parse_history_entries_skips_malformed_rows():
    rows = [
        {"d": "19-02-2026", "T": 7.9, "gCh": 15.71, "gHw": 2.98},
        {"d": "2026-02-20", "gCh": 1.0},  # wrong date format
        {"T": 1.0},  # no date
        "junk",
        {"d": "21-02-2026", "T": "nan", "gCh": -3.0, "gHw": None},  # unusable values
        {"d": "22-02-2026", "T": 0, "gCh": 0, "gHw": 0},  # zeros are valid
    ]

    days = parse_history_entries(rows)

    assert [d.day for d in days] == [date(2026, 2, 19), date(2026, 2, 21), date(2026, 2, 22)]
    assert days[0] == DailyEnergy(date(2026, 2, 19), 15.71, 2.98, 7.9)
    assert days[1] == DailyEnergy(date(2026, 2, 21), None, None, None)
    assert days[2] == DailyEnergy(date(2026, 2, 22), 0.0, 0.0, 0.0)
    assert parse_history_entries(None) == []
    assert parse_history_entries({"oops": 1}) == []


def test_merge_days_dedupes_by_date_and_sorts():
    a = DailyEnergy(date(2026, 3, 2), 2.0, 1.0, 5.0)
    b = DailyEnergy(date(2026, 3, 1), 1.0, 1.0, 5.0)
    a_again = DailyEnergy(date(2026, 3, 2), 2.5, 1.0, 5.0)

    merged = merge_days([[a, b], [a_again]])

    assert merged == [b, a_again]


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_first_run_pages_through_everything_and_builds_sums():
    start = date(2026, 2, 19)
    client = FakeClient(_history(start, 45))  # 19.02. .. 04.04.
    importer = _importer(client, today=date(2026, 4, 4))  # last day is "today"

    await importer.async_import()

    assert client.page_offsets == [0, 20, 40]
    added = _added(importer)
    heating_meta, heating = added[f"bosch:gas_heating_{'abc_123'}"]
    dhw_meta, dhw = added["bosch:gas_dhw_abc_123"]

    assert len(heating) == 44  # today's (incomplete) day is not imported
    assert heating[0]["state"] == 1.0 and heating[0]["sum"] == 1.0
    assert heating[1]["state"] == 2.0 and heating[1]["sum"] == 3.0
    assert heating[-1]["sum"] == sum(range(1, 45))
    assert dhw[-1]["sum"] == pytest.approx(0.5 * 44)

    first_start = heating[0]["start"]
    assert first_start == datetime(2026, 2, 19, tzinfo=dt_util.get_time_zone(TZ))
    assert first_start.tzinfo is not None
    assert (first_start.minute, first_start.second, first_start.microsecond) == (0, 0, 0)
    assert dt_util.as_local(heating[-1]["start"]).date() == date(2026, 4, 3)

    assert heating_meta["source"] == "bosch"
    assert heating_meta["name"] == "Gas heating (CT200)"
    assert dhw_meta["name"] == "Gas hot water (CT200)"
    for meta in (heating_meta, dhw_meta):
        assert valid_statistic_id(meta["statistic_id"])
        assert meta["unit_of_measurement"] == "kWh"
        assert meta["has_sum"] is True
        _assert_mean_kind(meta, mean=False)
        _assert_unit_class(meta, "energy")


@pytest.mark.asyncio
async def test_incremental_run_appends_only_newer_days_to_last_sum():
    start = date(2026, 2, 19)
    client = FakeClient(_history(start, 284))  # .. 29.11.
    last_day = date(2026, 11, 27)
    importer = _importer(
        client,
        last={
            "bosch:gas_heating_abc_123": (last_day, 1000.0),
            "bosch:gas_dhw_abc_123": (last_day, 200.0),
            "bosch:outdoor_daily_abc_123": (last_day, None),
        },
    )

    await importer.async_import()

    # Only the last page (entries 280..283 = 26.–29.11.) is needed.
    assert client.page_offsets == [280]
    heating = _added(importer)["bosch:gas_heating_abc_123"][1]
    assert [dt_util.as_local(r["start"]).date() for r in heating] == [date(2026, 11, 28), date(2026, 11, 29)]
    assert heating[0]["sum"] == 1000.0 + 283.0
    assert heating[1]["sum"] == 1000.0 + 283.0 + 284.0
    assert _added(importer)["bosch:gas_dhw_abc_123"][1][-1]["sum"] == pytest.approx(201.0)


@pytest.mark.asyncio
async def test_incremental_run_walks_back_over_pages_until_last_day():
    client = FakeClient(_history(date(2026, 2, 19), 284))
    last_day = date(2026, 11, 1)  # entry 255 -> on page 240 (17.10.-05.11.)
    importer = _importer(
        client,
        last={sid: (last_day, 0.0) for sid in ("bosch:gas_heating_abc_123", "bosch:gas_dhw_abc_123", "bosch:outdoor_daily_abc_123")},
    )

    await importer.async_import()

    assert client.page_offsets == [280, 260, 240]
    days = [dt_util.as_local(r["start"]).date() for r in _added(importer)["bosch:gas_heating_abc_123"][1]]
    assert days[0] == date(2026, 11, 2) and days[-1] == date(2026, 11, 29)
    assert len(days) == len(set(days)) == 28


@pytest.mark.asyncio
async def test_nothing_new_adds_nothing():
    client = FakeClient(_history(date(2026, 11, 1), 29))  # .. 29.11.
    last_day = date(2026, 11, 29)
    importer = _importer(client, last={sid: (last_day, 5.0) for sid in (
        "bosch:gas_heating_abc_123", "bosch:gas_dhw_abc_123", "bosch:outdoor_daily_abc_123")})

    await importer.async_import()

    importer._add_statistics.assert_not_called()


@pytest.mark.asyncio
async def test_gaps_duplicates_and_today_are_handled():
    rows = [
        _day(date(2026, 11, 25), gch=1.0, ghw=1.0, t=5.0),
        _day(date(2026, 11, 27), gch=2.0, ghw=1.0, t=5.0),  # 26. missing
        _day(date(2026, 11, 27), gch=2.0, ghw=1.0, t=5.0),  # duplicate
        _day(date(2026, 11, 28), gch=None, ghw=1.0, t=5.0),  # no heating value
        _day(date(2026, 11, 29), gch=4.0, ghw=1.0, t=5.0),
        _day(date(2026, 11, 30), gch=9.0, ghw=9.0, t=5.0),  # today: incomplete
        _day(date(2026, 12, 1), gch=9.0, ghw=9.0, t=5.0),  # future: ignored
    ]
    importer = _importer(FakeClient(rows), today=date(2026, 11, 30))

    await importer.async_import()

    heating = _added(importer)["bosch:gas_heating_abc_123"][1]
    assert [(dt_util.as_local(r["start"]).date().day, r["state"], r["sum"]) for r in heating] == [
        (25, 1.0, 1.0),
        (27, 2.0, 3.0),
        (29, 4.0, 7.0),
    ]
    dhw = _added(importer)["bosch:gas_dhw_abc_123"][1]
    assert len(dhw) == 4 and dhw[-1]["sum"] == 4.0


@pytest.mark.asyncio
async def test_outdoor_daily_mean_statistic():
    rows = [_day(date(2026, 11, 28), gch=1.0, ghw=1.0, t=4.5), _day(date(2026, 11, 29), gch=1.0, ghw=1.0, t=None)]
    importer = _importer(FakeClient(rows))

    await importer.async_import()

    meta, stats = _added(importer)["bosch:outdoor_daily_abc_123"]
    assert meta["has_sum"] is False
    _assert_mean_kind(meta, mean=True)
    assert meta["unit_of_measurement"] == "°C"
    _assert_unit_class(meta, "temperature")
    assert len(stats) == 1
    assert stats[0]["mean"] == 4.5
    # S4: Bosch only delivers a daily mean; no fabricated extremes.
    assert "min" not in stats[0] and "max" not in stats[0]
    assert "sum" not in stats[0]


def test_metadata_falls_back_to_has_mean_on_older_ha(monkeypatch):
    monkeypatch.setattr(
        energy_history,
        "_metadata_keys",
        lambda: frozenset({"has_mean", "has_sum", "name", "source", "statistic_id", "unit_of_measurement"}),
    )
    meta = energy_history._metadata("bosch:x", "X", "kWh", unit_class="energy", has_sum=True, mean=False)
    assert meta["has_mean"] is False
    assert "mean_type" not in meta and "unit_class" not in meta


def test_last_statistic_row_conversion():
    ts = datetime(2026, 11, 27, tzinfo=dt_util.get_time_zone(TZ)).timestamp()
    assert energy_history._row_day_and_sum({"start": ts, "sum": 12.5}) == (date(2026, 11, 27), 12.5)
    as_dt = dt_util.as_utc(datetime(2026, 11, 27, tzinfo=dt_util.get_time_zone(TZ)))
    assert energy_history._row_day_and_sum({"start": as_dt, "sum": None}) == (date(2026, 11, 27), None)


# ---------------------------------------------------------------------------
# Error isolation and scheduling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("cloud down"), TimeoutError()])
async def test_run_isolates_errors_and_records_status(failure):
    client = FakeClient([])
    client.get_resource = AsyncMock(side_effect=failure)
    importer = _importer(client)

    await importer.async_run()  # must not raise

    assert importer.last_run is not None
    assert importer.last_success is None
    assert importer.last_error is not None
    importer._add_statistics.assert_not_called()


@pytest.mark.asyncio
async def test_run_records_success():
    importer = _importer(FakeClient(_history(date(2026, 11, 20), 9)))

    await importer.async_run()

    assert importer.last_success is not None and importer.last_error is None
    assert importer.last_imported_day == date(2026, 11, 28)


@pytest.mark.asyncio
async def test_missing_history_count_is_an_error():
    client = FakeClient([])

    async def _none(path):
        return None

    client.get_resource = _none
    importer = _importer(client)

    await importer.async_run()

    assert importer.last_error is not None


def _setup_hass(components):
    hass = MagicMock()
    hass.config.components = set(components)
    listeners = []

    def _listen(event_type, listener):
        listeners.append((event_type, listener))
        return MagicMock(name="unsub_listen")

    hass.bus.async_listen = MagicMock(side_effect=_listen)
    return hass, listeners


def _close_scheduled(entry):
    for call in entry.async_create_background_task.call_args_list:
        call.args[1].close()  # avoid "coroutine never awaited"


def test_setup_with_recorder_ready_schedules_run_and_interval(monkeypatch):
    hass, listeners = _setup_hass({"recorder"})
    entry = MagicMock()
    unsub = MagicMock()
    tracked = {}

    def _track(hass_arg, action, interval):
        tracked["action"] = action
        tracked["interval"] = interval
        return unsub

    monkeypatch.setattr(energy_history, "async_track_time_interval", _track)

    importer = async_setup_energy_import(hass, entry, MagicMock(), UUID)

    assert isinstance(importer, EnergyHistoryImporter)
    assert importer.recorder_available is True
    assert entry.async_create_background_task.call_count == 1
    assert tracked["interval"] == timedelta(hours=6)
    entry.async_on_unload.assert_any_call(unsub)
    assert listeners == []

    tracked["action"](dt_util.utcnow())
    assert entry.async_create_background_task.call_count == 2
    _close_scheduled(entry)


def test_setup_without_recorder_waits_and_starts_when_recorder_loads(monkeypatch):
    """Recorder omitted/not yet loaded: no import now, start on component_loaded."""
    hass, listeners = _setup_hass(set())
    entry = MagicMock()
    monkeypatch.setattr(energy_history, "async_track_time_interval", lambda *a: MagicMock())

    importer = async_setup_energy_import(hass, entry, MagicMock(), UUID)

    assert importer is not None and importer.recorder_available is False
    entry.async_create_background_task.assert_not_called()
    assert len(listeners) == 1 and listeners[0][0] == "component_loaded"
    entry.async_on_unload.assert_called()  # listener removed on unload

    listener = listeners[0][1]
    listener(SimpleNamespace(data={"component": "sensor"}))
    entry.async_create_background_task.assert_not_called()

    hass.config.components.add("recorder")
    listener(SimpleNamespace(data={"component": "recorder"}))
    assert importer.recorder_available is True
    assert entry.async_create_background_task.call_count == 1

    listener(SimpleNamespace(data={"component": "recorder"}))  # only once
    assert entry.async_create_background_task.call_count == 1
    _close_scheduled(entry)


def test_setup_with_failed_recorder_never_starts(monkeypatch):
    """Recorder setup failed: it never appears in components, nothing is started."""
    hass, listeners = _setup_hass({"sensor"})
    entry = MagicMock()

    importer = async_setup_energy_import(hass, entry, MagicMock(), UUID)

    entry.async_create_background_task.assert_not_called()
    assert importer.recorder_available is False
    assert importer.last_error is None


@pytest.mark.asyncio
async def test_run_fails_cleanly_when_recorder_database_not_ready():
    importer = _importer(FakeClient(_history(date(2026, 11, 20), 9)))
    importer._async_recorder_ready = AsyncMock(return_value=False)

    await importer.async_run()

    importer._add_statistics.assert_not_called()
    assert importer.last_error_info == {"phase": "recorder", "type": "EnergyHistoryError", "http_status": None}


# ---------------------------------------------------------------------------
# Review round 1 – M2: an expected but broken page aborts before any write
# ---------------------------------------------------------------------------


class FakeRecorder:
    """Keeps added statistics so the next run continues from them."""

    def __init__(self):
        self.rows: dict[str, list[dict]] = {}

    def add(self, metadata, statistics):
        self.rows.setdefault(metadata["statistic_id"], []).extend(statistics)

    async def get_last(self, statistic_id, types):
        rows = self.rows.get(statistic_id)
        if not rows:
            return None, None
        return dt_util.as_local(rows[-1]["start"]).date(), rows[-1].get("sum")


def _recording_importer(client, recorder, today=date(2026, 11, 30)):
    importer = _importer(client, today=today)
    importer._async_get_last_statistic = AsyncMock(side_effect=recorder.get_last)
    importer._add_statistics = MagicMock(side_effect=recorder.add)
    return importer


@pytest.mark.parametrize(
    "broken_page",
    [
        {"id": "/energy/history", "value": None},
        {"id": "/energy/history"},
        {"id": "/energy/history", "value": {"oops": 1}},
        {"id": "/energy/history", "value": []},
        {"id": "/energy/history", "value": [{"d": "bad"}, "junk"]},
        None,
    ],
    ids=["value-null", "no-value", "value-dict", "empty-list", "only-unusable-rows", "no-payload"],
)
@pytest.mark.asyncio
async def test_broken_expected_page_aborts_run_then_repaired_source_gives_full_sum(broken_page):
    """21 days with 1..21 kWh; page 0 broken -> nothing written; repaired -> 231 kWh."""
    entries = _history(date(2026, 11, 1), 21)  # 01.-21.11., gCh = 1..21
    client = FakeClient(entries)
    real_get = client.get_resource
    state = {"broken": True}

    async def _get(path):
        if state["broken"] and path == "/energy/history?entry=0":
            client.calls.append(path)
            return broken_page
        return await real_get(path)

    client.get_resource = _get
    recorder = FakeRecorder()
    importer = _recording_importer(client, recorder)

    await importer.async_run()
    assert importer.last_error_info["phase"] == "page"
    assert recorder.rows == {}  # aborted before the first recorder hand-over

    state["broken"] = False
    await importer.async_run()
    heating = recorder.rows["bosch:gas_heating_abc_123"]
    assert len(heating) == 21
    assert heating[-1]["sum"] == 231.0
    assert importer.last_error_info is None


@pytest.mark.asyncio
async def test_real_date_gap_inside_valid_page_is_allowed():
    rows = [_day(date(2026, 11, 1), gch=1.0, ghw=1.0, t=5.0), _day(date(2026, 11, 5), gch=2.0, ghw=1.0, t=5.0)]
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(rows), recorder)

    await importer.async_run()

    assert importer.last_error_info is None
    assert recorder.rows["bosch:gas_heating_abc_123"][-1]["sum"] == 3.0


@pytest.mark.asyncio
async def test_broken_page_in_incremental_run_also_aborts():
    entries = _history(date(2026, 2, 19), 284)
    client = FakeClient(entries)
    real_get = client.get_resource

    async def _get(path):
        if path == "/energy/history?entry=280":
            return {"value": None}
        return await real_get(path)

    client.get_resource = _get
    last_day = date(2026, 11, 27)
    importer = _importer(client, last={sid: (last_day, 1.0) for sid in (
        "bosch:gas_heating_abc_123", "bosch:gas_dhw_abc_123", "bosch:outdoor_daily_abc_123")})

    await importer.async_run()

    importer._add_statistics.assert_not_called()
    assert importer.last_error_info["phase"] == "page"


# ---------------------------------------------------------------------------
# Review round 1 – S1: duplicates across pages resolve the same in both directions
# ---------------------------------------------------------------------------


def _boundary_duplicate_entries():
    entries = _history(date(2026, 11, 1), 40)  # pages 0 and 20
    boundary = entries[19]["d"]  # last day of page 0 (20.11.)
    entries[19] = {"d": boundary, "T": 5.0, "gCh": 20.0, "gHw": 1.0}
    entries[20] = {"d": boundary, "T": 5.0, "gCh": 99.0, "gHw": 1.0}  # corrected on page 20
    return entries, datetime.strptime(boundary, "%d-%m-%Y").date()


@pytest.mark.asyncio
async def test_cross_page_duplicate_full_run_uses_newer_page():
    entries, boundary = _boundary_duplicate_entries()
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(entries), recorder, today=date(2026, 12, 31))

    await importer.async_run()

    values = {dt_util.as_local(r["start"]).date(): r["state"] for r in recorder.rows["bosch:gas_heating_abc_123"]}
    assert values[boundary] == 99.0


@pytest.mark.asyncio
async def test_cross_page_duplicate_incremental_run_uses_newer_page():
    entries, boundary = _boundary_duplicate_entries()
    client = FakeClient(entries)
    last_day = boundary - timedelta(days=1)
    importer = _importer(client, last={sid: (last_day, 0.0) for sid in (
        "bosch:gas_heating_abc_123", "bosch:gas_dhw_abc_123", "bosch:outdoor_daily_abc_123")},
        today=date(2026, 12, 31))

    await importer.async_run()

    assert client.page_offsets == [20, 0]  # walked backwards ...
    heating = _added(importer)["bosch:gas_heating_abc_123"][1]
    values = {dt_util.as_local(r["start"]).date(): r["state"] for r in heating}
    assert values[boundary] == 99.0  # ... but merged in ascending page order


# ---------------------------------------------------------------------------
# Review round 1 – S3: structured error category instead of free text
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_error_info_is_structured_without_message():
    import aiohttp

    client = FakeClient(_history(date(2026, 11, 1), 5))

    async def _fail(path):
        raise aiohttp.ClientResponseError(
            request_info=MagicMock(), history=(), status=503,
            message="token=SECRET-MARKER bosch:gas_heating_abc_123",
        )

    client.get_resource = _fail
    importer = _importer(client)

    await importer.async_run()

    assert importer.last_error_info == {"phase": "count", "type": "ClientResponseError", "http_status": 503}


# ---------------------------------------------------------------------------
# Review round 1 – M1: recorder omitted / failed / ready, real HA bus + coordinator
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["omitted", "failed", "ready_later", "ready_at_setup"])
async def test_recorder_availability_at_ha_level(scenario, monkeypatch):
    """The coordinator runs regardless; the import starts only with a loaded recorder."""
    import logging

    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import EVENT_COMPONENT_LOADED
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    hass = HomeAssistant("/tmp")  # not started; real bus and config
    monkeypatch.setattr(energy_history, "async_track_time_interval", lambda *a: MagicMock())
    if scenario == "ready_at_setup":
        hass.config.components.add("recorder")
    entry = MagicMock()
    entry.state = ConfigEntryState.SETUP_IN_PROGRESS
    poll = AsyncMock(return_value=None)
    coordinator = DataUpdateCoordinator(
        hass, logging.getLogger(__name__), config_entry=entry, name="t",
        update_method=poll, update_interval=None,
    )

    await coordinator.async_config_entry_first_refresh()
    importer = async_setup_energy_import(hass, entry, MagicMock(), UUID)
    assert coordinator.last_update_success is True

    if scenario == "failed":
        # A failed recorder setup never adds the component nor fires the event;
        # other components loading must not start the import.
        hass.bus.async_fire(EVENT_COMPONENT_LOADED, {"component": "http"})
    if scenario == "ready_later":
        hass.config.components.add("recorder")
        hass.bus.async_fire(EVENT_COMPONENT_LOADED, {"component": "recorder"})
    await hass.async_block_till_done()

    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert poll.await_count == 2

    started = scenario in ("ready_later", "ready_at_setup")
    assert importer.recorder_available is started
    assert entry.async_create_background_task.call_count == (1 if started else 0)
    _close_scheduled(entry)
    await coordinator.async_shutdown()


# ---------------------------------------------------------------------------
# Review round 2 – F1: plausible-looking page without measurements / too short
# ---------------------------------------------------------------------------


def _page_without_measurements(entries):
    """20 valid dates, every measurement null."""
    return {"id": "/energy/history", "value": [
        {"d": row["d"], "T": None, "gCh": None, "gHw": None} for row in entries[0:20]
    ]}


def _page_with_only_first_row(entries):
    """Only the first raw row although the count announces 21 (offset 0 -> 20 rows)."""
    return {"id": "/energy/history", "value": [entries[0]]}


@pytest.mark.parametrize(
    "build_broken_page",
    [_page_without_measurements, _page_with_only_first_row],
    ids=["no-measurements", "too-few-rows"],
)
@pytest.mark.asyncio
async def test_page_without_measurements_or_too_few_rows_aborts_before_any_write(build_broken_page):
    """First run: zero hand-overs (phase page). Repaired source: 21 rows, 231 kWh."""
    entries = _history(date(2026, 11, 1), 21)  # 01.-21.11., gCh = 1..21
    client = FakeClient(entries)
    real_get = client.get_resource
    state = {"broken": True}

    async def _get(path):
        if state["broken"] and path == "/energy/history?entry=0":
            client.calls.append(path)
            return build_broken_page(entries)
        return await real_get(path)

    client.get_resource = _get
    recorder = FakeRecorder()
    importer = _recording_importer(client, recorder)

    await importer.async_run()
    assert importer._add_statistics.call_count == 0
    assert recorder.rows == {}
    assert importer.last_error_info["phase"] == "page"

    state["broken"] = False
    await importer.async_run()
    heating = recorder.rows["bosch:gas_heating_abc_123"]
    assert len(heating) == 21
    assert heating[-1]["sum"] == 231.0
    assert sum(row["state"] for row in heating) == 231.0
    assert importer.last_error_info is None


@pytest.mark.asyncio
async def test_zero_consumption_page_is_valid():
    """Zero kWh is a real measurement, not a missing one."""
    rows = [_day(date(2026, 7, 1) + timedelta(days=i), gch=0.0, ghw=0.0, t=25.0) for i in range(20)]
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(rows), recorder)

    await importer.async_run()

    assert importer.last_error_info is None
    heating = recorder.rows["bosch:gas_heating_abc_123"]
    assert len(heating) == 20 and heating[-1]["sum"] == 0.0


@pytest.mark.asyncio
async def test_calendar_gap_with_full_row_count_is_valid():
    """20 rows for 20 announced entries, with a calendar gap between them."""
    rows = [_day(date(2026, 11, 1) + timedelta(days=i if i < 10 else i + 3), gch=1.0, ghw=1.0, t=5.0)
            for i in range(20)]
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(rows), recorder, today=date(2026, 12, 31))

    await importer.async_run()

    assert importer.last_error_info is None
    assert recorder.rows["bosch:gas_heating_abc_123"][-1]["sum"] == 20.0


@pytest.mark.asyncio
async def test_last_page_may_grow_by_a_new_day():
    """A day can be added between reading the count and the last page."""
    entries = _history(date(2026, 11, 1), 22)
    client = FakeClient(entries, total=21)  # count says 21, last page already has 2 rows
    recorder = FakeRecorder()
    importer = _recording_importer(client, recorder, today=date(2026, 12, 31))

    await importer.async_run()

    assert importer.last_error_info is None
    assert len(recorder.rows["bosch:gas_heating_abc_123"]) == 22


# ---------------------------------------------------------------------------
# Review round 3 – Should: a last page holding only today is skipped
# ---------------------------------------------------------------------------

TODAY = date(2026, 11, 21)


def _twenty_days_plus_today(today_row):
    entries = _history(date(2026, 11, 1), 20)  # 01.-20.11., gCh = 1..20 -> 210 kWh
    return entries + [today_row]


@pytest.mark.asyncio
async def test_page_with_only_todays_incomplete_row_is_skipped():
    """20 complete days + own page with only today (T, empty gas): 20 rows, 210 kWh, no error."""
    entries = _twenty_days_plus_today(_day(TODAY, gch=None, ghw=None, t=6.5))
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(entries), recorder, today=TODAY)

    await importer.async_run()

    assert importer.last_error_info is None
    heating = recorder.rows["bosch:gas_heating_abc_123"]
    assert len(heating) == 20
    assert heating[-1]["sum"] == 210.0
    imported_days = {
        dt_util.as_local(row["start"]).date()
        for rows in recorder.rows.values()
        for row in rows
    }
    assert TODAY not in imported_days
    assert max(imported_days) == TODAY - timedelta(days=1)


@pytest.mark.asyncio
async def test_page_with_only_today_is_skipped_in_incremental_run():
    entries = _twenty_days_plus_today(_day(TODAY, gch=None, ghw=None, t=6.5))
    client = FakeClient(entries)
    last_day = date(2026, 11, 19)
    importer = _importer(client, last={sid: (last_day, 190.0) for sid in (
        "bosch:gas_heating_abc_123", "bosch:gas_dhw_abc_123", "bosch:outdoor_daily_abc_123")},
        today=TODAY)

    await importer.async_run()

    assert importer.last_error_info is None
    assert client.page_offsets == [20, 0]  # skipped page does not stop the walk back
    heating = _added(importer)["bosch:gas_heating_abc_123"][1]
    assert [(dt_util.as_local(r["start"]).date(), r["sum"]) for r in heating] == [(date(2026, 11, 20), 210.0)]


@pytest.mark.parametrize(
    "last_page_rows",
    [
        [_day(TODAY, t=6.5), {"d": "garbage"}],  # not unambiguously dated
        [_day(TODAY, t=6.5), "junk"],
        [_day(TODAY - timedelta(days=1)), _day(TODAY, t=6.5)],  # completed day without values
    ],
    ids=["undated-row", "junk-row", "completed-day-without-values"],
)
@pytest.mark.asyncio
async def test_today_page_with_other_rows_keeps_f1_check(last_page_rows):
    entries = _history(date(2026, 10, 31), 20) + last_page_rows  # page 0: 31.10.-19.11.
    # 22 announced -> page 20 holds exactly the two rows under test
    recorder = FakeRecorder()
    importer = _recording_importer(FakeClient(entries, total=22), recorder, today=TODAY)

    await importer.async_run()

    assert importer.last_error_info["phase"] == "page"
    assert recorder.rows == {}


@pytest.mark.asyncio
async def test_today_page_still_needs_its_announced_rows():
    """The raw-row check stays: a short page is an error even if it is 'today only'."""
    entries = _twenty_days_plus_today(_day(TODAY, t=6.5))
    client = FakeClient(entries, total=22)  # page 20 announces 2 rows, delivers 1
    recorder = FakeRecorder()
    importer = _recording_importer(client, recorder, today=TODAY)

    await importer.async_run()

    assert importer.last_error_info["phase"] == "page"
    assert recorder.rows == {}


@pytest.mark.asyncio
async def test_recorder_error_log_does_not_contain_the_uuid(caplog):
    """A database error text can carry the statistic ID (slug of the UUID)."""
    import logging

    uuid = "AB12CD34-EF56-4A1B-9C0D-112233445566"
    client = FakeClient(_history(date(2026, 11, 20), 9))
    hass = MagicMock()
    importer = EnergyHistoryImporter(hass, client, uuid)
    statistic_id = importer.heating_statistic_id

    async def _db_error(statistic_id_arg, types):
        raise RuntimeError(f"(sqlite3.OperationalError) no such table [parameters: ('{statistic_id}',)]")

    importer._async_get_last_statistic = AsyncMock(side_effect=_db_error)
    importer._async_recorder_ready = AsyncMock(return_value=True)
    caplog.set_level(logging.DEBUG)

    await importer.async_run()

    assert "Energy history import failed" in caplog.text
    slug = statistic_id.split("gas_heating_", 1)[1]
    assert uuid not in caplog.text and slug not in caplog.text
    assert importer.last_error_info["type"] == "RuntimeError"
