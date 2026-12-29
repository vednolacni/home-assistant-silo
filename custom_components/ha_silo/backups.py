"""Read the server's report on its backups.

What counts as a problem and how often to look are decided here, without Home
Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from .models import parse_datetime

#: Seconds between two readings.
BACKUP_INTERVAL: Final = 1800
#: Seconds between two readings while the server is at work on a backup.
BACKUP_BUSY_INTERVAL: Final = 60
#: Work that takes longer than this is no longer followed closely.
BACKUP_BUSY_LIMIT: Final = 3600

WARNING_DISABLED: Final = "disabled"
#: Warnings while which the server refuses to start any backup.
BLOCKING_WARNINGS: Final = frozenset({"key_not_confirmed", "sqlite_user_store"})
_BAD_RUNS: Final = frozenset({"failed", "interrupted"})


def _timestamp(value: Any) -> datetime | None:
    parsed = parse_datetime(value)
    # The server writes a time that was never set as year 1.
    if parsed is None or parsed.year <= 1:
        return None
    try:
        return parsed.astimezone(UTC)
    except OverflowError:
        return None


def _last_run(report: Mapping[str, Any]) -> Mapping[str, Any]:
    run = report.get("last_run")
    return run if isinstance(run, dict) else {}


def last_success(report: Mapping[str, Any]) -> datetime | None:
    """When the last backup that succeeded was finished."""
    return _timestamp(report.get("last_success_at"))


def warning_codes(report: Mapping[str, Any]) -> list[str]:
    """Codes of the warnings the server gives, without their texts."""
    warnings = report.get("warnings")
    if not isinstance(warnings, list):
        return []
    return [
        warning["code"]
        for warning in warnings
        if isinstance(warning, dict) and isinstance(warning.get("code"), str)
    ]


def has_problem(report: Mapping[str, Any]) -> bool | None:
    """Whether somebody should look at the backups. None for an empty report.

    Nightly backups that an administrator switched off are a decision, not a
    problem, and so is everything that follows from it: the server goes on to
    warn, for example that there is no recent backup. Only a backup somebody
    started by hand can then still go wrong.
    """
    if not report:
        return None
    codes = warning_codes(report)
    run = _last_run(report)
    failed = run.get("status") in _BAD_RUNS
    if report.get("enabled") is False or WARNING_DISABLED in codes:
        return failed and run.get("kind") != "nightly"
    return failed or bool(codes)


def problem_details(report: Mapping[str, Any]) -> dict[str, Any]:
    """What the server says about the state of the backups."""
    run = _last_run(report)
    details: dict[str, Any] = {"warnings": warning_codes(report)}
    status, finished = run.get("status"), _timestamp(run.get("finished_at"))
    if isinstance(status, str) and status:
        details["last_run_status"] = status
    if finished is not None:
        details["last_run_finished"] = finished
    return details


def refused_as_busy(code: str | None, report: Mapping[str, Any]) -> bool:
    """Whether a refused start means that a backup or a restore is running.

    The server uses the same problem for backups that are paused, and only the
    warnings of its report tell the two apart.
    """
    return code == "conflict" and not BLOCKING_WARNINGS.intersection(warning_codes(report))


class BackupPace:
    """Decide how long to wait until the report is read again."""

    def __init__(self) -> None:
        """Start with a server that is at rest."""
        self._busy_since: float | None = None
        self._started = False

    def started(self) -> None:
        """Note that a backup was started, whatever the next report says."""
        self._started = True

    def next_interval(self, report: Mapping[str, Any], now: float) -> int:
        """Seconds until the next reading. ``now`` is on a monotonic clock."""
        # The report right after a start may be older than the backup.
        busy = report.get("busy") is True or self._started
        self._started = False
        if not busy:
            self._busy_since = None
            return BACKUP_INTERVAL
        if self._busy_since is None:
            self._busy_since = now
        if now - self._busy_since < BACKUP_BUSY_LIMIT:
            return BACKUP_BUSY_INTERVAL
        return BACKUP_INTERVAL
