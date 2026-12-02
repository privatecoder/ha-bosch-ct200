"""Import the CT200 energy history as Home Assistant external statistics (A4).

PointT exposes daily values under ``/energy/history?entry=N`` (pages of 20
days, oldest first; total count in ``/energy/historyEntries``)::

    {"d": "DD-MM-YYYY", "T": <outdoor °C>, "gCh": <kWh heating>, "gHw": <kWh hot water>}

The unit is kWh (cross-checked against the app, STATUS.md §3.12). Each
complete day becomes one hourly-aligned statistic row starting at local
midnight; the running day is never imported because it is incomplete.

Runs at setup (background task) and every ENERGY_IMPORT_INTERVAL, outside the
60-s coordinator poll. Errors are logged and retried on the next run; they
never affect the coordinator.

The recorder is *not* a manifest dependency (a failing recorder must not take
the heating entities down). The import starts once the recorder component is
loaded - immediately, or when it finishes loading later - and every run first
waits for the recorder database. All recorder imports are lazy.
"""
from __future__ import annotations

import asyncio
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import EnergyConverter, TemperatureConverter

from .const import DOMAIN, ENERGY_IMPORT_INTERVAL

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

from .const import get_logger, register_redaction  # noqa: E402

_LOGGER = get_logger(__name__)

HISTORY_PATH = "/energy/history"
HISTORY_COUNT_PATH = "/energy/historyEntries"
PAGE_SIZE = 20
RECORDER = "recorder"


def _metadata_keys() -> frozenset[str]:
    """Keys the installed HA's StatisticMetaData knows (lazy recorder import).

    mean_type / unit_class are newer; older versions use has_mean and have no
    unit_class.
    """
    from homeassistant.components.recorder.models import StatisticMetaData

    return frozenset(getattr(StatisticMetaData, "__annotations__", {}))


def _mean_type(mean: bool):
    try:
        from homeassistant.components.recorder.models import StatisticMeanType
    except ImportError:  # pragma: no cover - older HA without mean_type
        return None
    return StatisticMeanType.ARITHMETIC if mean else StatisticMeanType.NONE


class EnergyHistoryError(Exception):
    """The energy history could not be read or imported."""

    def __init__(self, message: str, *, phase: str, status: int | None = None) -> None:
        """Initialize with the failing phase (count/page/recorder/write)."""
        super().__init__(message)
        self.phase = phase
        self.status = status


@dataclass(frozen=True)
class DailyEnergy:
    """One day of the PointT energy history."""

    day: date
    heating_kwh: float | None
    dhw_kwh: float | None
    outdoor_c: float | None


def _finite(value: Any, *, non_negative: bool) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or (non_negative and number < 0):
        return None
    return number


def parse_history_entries(value: Any) -> list[DailyEnergy]:
    """Parse one page; rows without a valid DD-MM-YYYY date are skipped.

    Unusable values (missing, NaN, negative kWh) become None for that field
    only, so a day can still contribute its other values.
    """
    if not isinstance(value, list):
        return []
    days: list[DailyEnergy] = []
    for row in value:
        if not isinstance(row, dict) or not isinstance(row.get("d"), str):
            continue
        try:
            day = datetime.strptime(row["d"], "%d-%m-%Y").date()
        except ValueError:
            continue
        days.append(
            DailyEnergy(
                day=day,
                heating_kwh=_finite(row.get("gCh"), non_negative=True),
                dhw_kwh=_finite(row.get("gHw"), non_negative=True),
                outdoor_c=_finite(row.get("T"), non_negative=False),
            )
        )
    return days


def merge_days(pages: Iterable[Iterable[DailyEnergy]]) -> list[DailyEnergy]:
    """Deduplicate by date (later occurrence wins) and sort ascending."""
    by_day: dict[date, DailyEnergy] = {}
    for page in pages:
        for entry in page:
            by_day[entry.day] = entry
    return [by_day[day] for day in sorted(by_day)]


def _metadata(
    statistic_id: str,
    name: str,
    unit: str,
    *,
    unit_class: str,
    has_sum: bool,
    mean: bool,
) -> dict[str, Any]:
    """Build StatisticMetaData for the installed HA version."""
    meta: dict[str, Any] = {
        "source": DOMAIN,
        "statistic_id": statistic_id,
        "name": name,
        "unit_of_measurement": unit,
        "has_sum": has_sum,
    }
    keys = _metadata_keys()
    mean_type = _mean_type(mean) if "mean_type" in keys else None
    if mean_type is not None:
        meta["mean_type"] = mean_type
    else:
        meta["has_mean"] = mean
    if "unit_class" in keys:
        meta["unit_class"] = unit_class
    return meta


def _row_day_and_sum(row: dict[str, Any]) -> tuple[date, float | None]:
    """Convert a recorder statistics row to (local day, sum)."""
    start = row["start"]
    if isinstance(start, (int, float)):
        start = dt_util.utc_from_timestamp(start)
    return dt_util.as_local(start).date(), row.get("sum")


class EnergyHistoryImporter:
    """Imports daily heating / hot-water kWh (and outdoor °C) incrementally."""

    def __init__(self, hass: HomeAssistant, client, uuid: str) -> None:
        """Initialize the importer for one CT200."""
        self.hass = hass
        self.client = client
        object_id = slugify(uuid)
        register_redaction(object_id)  # statistic IDs may appear in error texts
        self.heating_statistic_id = f"{DOMAIN}:gas_heating_{object_id}"
        self.dhw_statistic_id = f"{DOMAIN}:gas_dhw_{object_id}"
        self.outdoor_statistic_id = f"{DOMAIN}:outdoor_daily_{object_id}"
        self._lock = asyncio.Lock()
        self._phase = "start"
        self.recorder_available = False
        self.last_run: datetime | None = None
        self.last_success: datetime | None = None
        # Free text kept in memory only (never logged or exported); logs and
        # diagnostics use last_error_info.
        self.last_error: str | None = None
        # Structured, export-safe: {"phase", "type", "http_status"} or None.
        self.last_error_info: dict[str, Any] | None = None
        self.last_imported_day: date | None = None

    # -- recorder access (patched in tests) ---------------------------------

    async def _async_get_last_statistic(
        self, statistic_id: str, types: set[str]
    ) -> tuple[date | None, float | None]:
        """Return (last imported local day, its sum) or (None, None)."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import get_last_statistics

        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, statistic_id, True, types
        )
        rows = result.get(statistic_id) or []
        if not rows:
            return None, None
        return _row_day_and_sum(rows[0])

    async def _async_recorder_ready(self) -> bool:
        """Wait until the recorder database is ready; False if it failed."""
        from homeassistant.components.recorder import get_instance

        try:
            instance = get_instance(self.hass)
        except KeyError:
            return False
        return bool(await instance.async_db_ready)

    def _add_statistics(self, metadata: dict[str, Any], statistics: list[dict[str, Any]]) -> None:
        from homeassistant.components.recorder.statistics import (
            async_add_external_statistics,
        )

        async_add_external_statistics(self.hass, metadata, statistics)

    def _today(self) -> date:
        return dt_util.now().date()

    # -- fetching ------------------------------------------------------------

    async def _async_fetch_page(self, offset: int, expected_rows: int) -> list[DailyEnergy]:
        """Fetch one expected page; anything implausible aborts the run.

        Only called for offsets below the positive entry count. Accepting a
        broken page would let the imported date (and the running sum) skip
        over its days for good, so the page must have

        - a list value,
        - at least as many raw rows (counted before parsing/dedupe) as the
          announced offset range holds (the last page may have grown by a
          day since the count was read),
        - at least one usable consumption value (0 kWh counts) among its
          completed days (before today).

        Real calendar gaps inside such a page stay allowed. A structurally
        valid page whose raw rows are all unambiguously dated today or later
        (typically the running day alone on the last page) holds no complete
        day and is skipped, so it does not block the days before it.
        """
        self._phase = "page"
        payload = await self.client.get_resource(f"{HISTORY_PATH}?entry={offset}")
        value = payload.get("value") if isinstance(payload, dict) else None
        if not isinstance(value, list):
            raise EnergyHistoryError(f"Energy history page entry={offset} has no list", phase="page")
        if len(value) < expected_rows:
            raise EnergyHistoryError(
                f"Energy history page entry={offset} has {len(value)} rows, "
                f"expected {expected_rows}",
                phase="page",
            )
        days = parse_history_entries(value)
        today = self._today()
        completed = [day for day in days if day.day < today]
        if not completed and value and len(days) == len(value):
            _LOGGER.debug(
                "Energy history page entry=%s only holds today/future rows; skipped", offset
            )
            return []
        if not any(day.heating_kwh is not None or day.dhw_kwh is not None for day in completed):
            raise EnergyHistoryError(
                f"Energy history page entry={offset} has no usable consumption value",
                phase="page",
            )
        return days

    async def _async_fetch_days(self, since: date | None) -> list[DailyEnergy]:
        """Fetch all pages (since=None) or walk back from the newest page."""
        self._phase = "count"
        count = await self.client.get_resource(HISTORY_COUNT_PATH)
        total = _finite(count.get("value") if isinstance(count, dict) else None, non_negative=True)
        if total is None:
            raise EnergyHistoryError("Energy history entry count is not available", phase="count")
        total_entries = int(total)
        if total_entries <= 0:
            return []
        last_offset = ((total_entries - 1) // PAGE_SIZE) * PAGE_SIZE

        pages: dict[int, list[DailyEnergy]] = {}
        if since is None:
            for offset in range(0, last_offset + 1, PAGE_SIZE):
                pages[offset] = await self._async_fetch_page(
                    offset, min(PAGE_SIZE, total_entries - offset)
                )
        else:
            # Pages are chronological: newer days are at the end.
            for offset in range(last_offset, -1, -PAGE_SIZE):
                pages[offset] = await self._async_fetch_page(
                    offset, min(PAGE_SIZE, total_entries - offset)
                )
                if any(entry.day <= since for entry in pages[offset]):
                    break
        # Merge in ascending page order whatever the fetch direction was, so
        # a day duplicated across a page boundary always resolves to the
        # newer page (identical result for full and incremental runs).
        return merge_days(pages[offset] for offset in sorted(pages))

    # -- import ----------------------------------------------------------------

    @staticmethod
    def _sum_rows(
        days: list[DailyEnergy], field: str, last_day: date | None, last_sum: float | None
    ) -> list[dict[str, Any]]:
        total = last_sum or 0.0
        rows = []
        for entry in days:
            value = getattr(entry, field)
            if value is None or (last_day is not None and entry.day <= last_day):
                continue
            total += value
            rows.append(
                {"start": dt_util.start_of_local_day(entry.day), "state": value, "sum": total}
            )
        return rows

    @staticmethod
    def _mean_rows(days: list[DailyEnergy], last_day: date | None) -> list[dict[str, Any]]:
        # Bosch delivers a daily mean only; min/max are deliberately omitted
        # so no extremes are fabricated.
        return [
            {"start": dt_util.start_of_local_day(entry.day), "mean": entry.outdoor_c}
            for entry in days
            if entry.outdoor_c is not None and (last_day is None or entry.day > last_day)
        ]

    async def async_import(self) -> int:
        """Import all complete days newer than the last statistics. Raises on errors.

        All pages are fetched and validated before the first hand-over to the
        recorder, so a failure while reading the count or a page writes
        nothing. The three series are then handed over one by one: if a later
        hand-over fails, earlier series may already be queued. Each series
        keeps its own last day/sum, so the next run continues per series.
        """
        self._phase = "recorder"
        if not await self._async_recorder_ready():
            raise EnergyHistoryError("Recorder database is not available", phase="recorder")
        today = self._today()
        series = (
            (self.heating_statistic_id, "Gas heating (CT200)", "heating_kwh"),
            (self.dhw_statistic_id, "Gas hot water (CT200)", "dhw_kwh"),
        )
        last: dict[str, tuple[date | None, float | None]] = {}
        for statistic_id, _name, _field in series:
            last[statistic_id] = await self._async_get_last_statistic(statistic_id, {"sum"})
        last[self.outdoor_statistic_id] = await self._async_get_last_statistic(
            self.outdoor_statistic_id, {"mean"}
        )

        known_days = [day for day, _sum in last.values()]
        since = None if any(day is None for day in known_days) else min(known_days)
        # The running day is incomplete; future dates are ignored.
        days = [entry for entry in await self._async_fetch_days(since) if entry.day < today]

        self._phase = "write"
        imported = 0
        newest: date | None = None
        for statistic_id, name, field in series:
            last_day, last_sum = last[statistic_id]
            rows = self._sum_rows(days, field, last_day, last_sum)
            if rows:
                self._add_statistics(
                    _metadata(statistic_id, name, "kWh", unit_class=EnergyConverter.UNIT_CLASS,
                              has_sum=True, mean=False),
                    rows,
                )
                imported += len(rows)
                row_day = dt_util.as_local(rows[-1]["start"]).date()
                newest = row_day if newest is None else max(newest, row_day)

        outdoor_rows = self._mean_rows(days, last[self.outdoor_statistic_id][0])
        if outdoor_rows:
            self._add_statistics(
                _metadata(self.outdoor_statistic_id, "Outdoor temperature daily (CT200)", "°C",
                          unit_class=TemperatureConverter.UNIT_CLASS, has_sum=False, mean=True),
                outdoor_rows,
            )

        if newest is not None:
            self.last_imported_day = newest
        return imported

    def _error_info(self, err: Exception) -> dict[str, Any]:
        """Export-safe error category: phase, exception type, HTTP status."""
        status = getattr(err, "status", None)
        return {
            "phase": getattr(err, "phase", self._phase),
            "type": type(err).__name__,
            "http_status": status if isinstance(status, int) else None,
        }

    async def async_run(self) -> None:
        """Run one import; never raises (errors are logged and recorded)."""
        if self._lock.locked():
            _LOGGER.debug("Energy history import already running; skipping")
            return
        async with self._lock:
            self.last_run = dt_util.utcnow()
            try:
                imported = await self.async_import()
            except Exception as err:  # pylint: disable=broad-except
                self.last_error = f"{type(err).__name__}: {err}"
                self.last_error_info = self._error_info(err)
                # Structured fields only: error texts can carry SQL parameters
                # or URLs with identifiers.
                info = self.last_error_info
                _LOGGER.warning(
                    "Energy history import failed in phase %s (%s%s); retrying later",
                    info["phase"],
                    info["type"],
                    f", HTTP {info['http_status']}" if info["http_status"] else "",
                )
                return
            self.last_error = None
            self.last_error_info = None
            self.last_success = self.last_run
            _LOGGER.debug("Energy history import added %d statistic rows", imported)


@callback
def async_setup_energy_import(
    hass: HomeAssistant, entry: ConfigEntry, client, uuid: str
) -> EnergyHistoryImporter:
    """Set up the energy import, coupled to the recorder's availability.

    Recorder loaded: start now (background) and every ENERGY_IMPORT_INTERVAL.
    Otherwise wait for its component_loaded event; if it is omitted or its
    setup fails, nothing is imported and the coordinator is unaffected.
    """
    importer = EnergyHistoryImporter(hass, client, uuid)

    @callback
    def _schedule(_now=None) -> None:
        entry.async_create_background_task(
            hass, importer.async_run(), f"bosch_energy_history_{uuid}"
        )

    @callback
    def _start() -> None:
        if importer.recorder_available:
            return
        importer.recorder_available = True
        _schedule()
        entry.async_on_unload(async_track_time_interval(hass, _schedule, ENERGY_IMPORT_INTERVAL))

    if RECORDER in hass.config.components:
        _start()
        return importer

    _LOGGER.info("Recorder not loaded (yet); Bosch energy history import waits for it")

    @callback
    def _component_loaded(event: Event) -> None:
        if event.data.get("component") == RECORDER:
            _start()

    entry.async_on_unload(hass.bus.async_listen(EVENT_COMPONENT_LOADED, _component_loaded))
    return importer
