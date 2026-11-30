"""APScheduler-backed dynamic scheduler for periodic f-ck_data_brokers runs."""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.config import AppStorage, VALID_DAYS, VALID_MODES
from app.fdb_service import BusyError, FDBService, ServiceError

logger = logging.getLogger(__name__)

JOB_ID = "fdb_scheduled_auto"
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

COMMON_TIMEZONES = [
    "UTC",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Anchorage",
    "Pacific/Honolulu",
    "America/Toronto",
    "America/Vancouver",
    "America/Mexico_City",
    "America/Sao_Paulo",
    "Europe/London",
    "Europe/Dublin",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Zurich",
    "Europe/Amsterdam",
    "Europe/Stockholm",
    "Africa/Johannesburg",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Asia/Singapore",
    "Australia/Sydney",
    "Australia/Melbourne",
    "Pacific/Auckland",
]


def validate_timezone(tz_name: str) -> ZoneInfo:
    name = str(tz_name or "UTC").strip() or "UTC"
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        raise ServiceError(f"Unknown timezone '{name}'. Use an IANA timezone like America/Chicago or UTC.") from exc


def validate_and_normalize_schedule(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate user-supplied schedule configuration and return normalized values."""
    enabled = bool(raw.get("enabled", False))
    mode = str(raw.get("mode", "weekly")).strip().lower()
    if mode not in VALID_MODES:
        raise ServiceError(f"Invalid schedule mode '{mode}'. Choose from: {', '.join(VALID_MODES)}.")

    tz_name = str(raw.get("timezone") or "UTC").strip() or "UTC"
    validate_timezone(tz_name)

    time_str = str(raw.get("time") or "09:00").strip()
    match = TIME_RE.match(time_str)
    if not match:
        raise ServiceError("Time must be in 24-hour HH:MM format (for example, 09:00 or 21:30).")
    hour, minute = int(match.group(1)), int(match.group(2))
    normalized_time = f"{hour:02d}:{minute:02d}"

    raw_days = raw.get("days_of_week")
    if raw_days is None:
        raw_days = ["mon"]
    if isinstance(raw_days, str):
        raw_days = [d.strip().lower() for d in raw_days.split(",") if d.strip()]
    days = [str(d).strip().lower()[:3] for d in raw_days if str(d).strip().lower()[:3] in VALID_DAYS]
    # Preserve canonical weekday order without duplicates
    days = [d for d in VALID_DAYS if d in days]
    if mode == "weekly" and not days:
        raise ServiceError("Select at least one day of the week for a weekly schedule.")
    if not days:
        days = ["mon"]

    try:
        day_of_month = int(raw.get("day_of_month", 1))
    except (TypeError, ValueError) as exc:
        raise ServiceError("Day of month must be a number between 1 and 28.") from exc
    if not 1 <= day_of_month <= 28:
        raise ServiceError("Day of month must be between 1 and 28 (so it runs every month).")

    try:
        interval_hours = int(raw.get("interval_hours", 168))
    except (TypeError, ValueError) as exc:
        raise ServiceError("Interval hours must be a positive whole number.") from exc
    if not 1 <= interval_hours <= 720:
        raise ServiceError("Interval must be between 1 and 720 hours (30 days).")

    cron_expr = " ".join(str(raw.get("cron") or "0 9 * * 1").strip().split())
    normalized = {
        "enabled": enabled,
        "mode": mode,
        "time": normalized_time,
        "days_of_week": days,
        "day_of_month": day_of_month,
        "interval_hours": interval_hours,
        "cron": cron_expr,
        "timezone": tz_name,
    }
    # Ensure trigger can actually be built without error (catches invalid cron syntax)
    build_trigger(normalized)
    return normalized


def build_trigger(schedule_cfg: dict[str, Any]):
    tz = validate_timezone(schedule_cfg.get("timezone", "UTC"))
    mode = schedule_cfg.get("mode", "weekly")
    match = TIME_RE.match(str(schedule_cfg.get("time", "09:00")))
    hour, minute = (int(match.group(1)), int(match.group(2))) if match else (9, 0)

    if mode == "daily":
        return CronTrigger(hour=hour, minute=minute, timezone=tz)
    if mode == "weekly":
        days = schedule_cfg.get("days_of_week") or ["mon"]
        return CronTrigger(day_of_week=",".join(days), hour=hour, minute=minute, timezone=tz)
    if mode == "monthly":
        day = int(schedule_cfg.get("day_of_month", 1))
        return CronTrigger(day=day, hour=hour, minute=minute, timezone=tz)
    if mode == "interval":
        hours = int(schedule_cfg.get("interval_hours", 168))
        return IntervalTrigger(hours=hours, timezone=tz)
    if mode == "cron":
        expr = str(schedule_cfg.get("cron") or "").strip()
        try:
            return CronTrigger.from_crontab(expr, timezone=tz)
        except ValueError as exc:
            raise ServiceError(
                f"Invalid 5-field cron expression '{expr}': {exc}. Example: '0 9 * * 1' (Mondays at 09:00)."
            ) from exc
    raise ServiceError(f"Unsupported schedule mode: {mode}")


def describe_schedule(schedule_cfg: dict[str, Any]) -> str:
    if not schedule_cfg.get("enabled"):
        return "Schedule paused (manual runs only)"
    mode = schedule_cfg.get("mode", "weekly")
    t = schedule_cfg.get("time", "09:00")
    tz = schedule_cfg.get("timezone", "UTC")
    if mode == "daily":
        return f"Every day at {t} ({tz})"
    if mode == "weekly":
        day_names = {"mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat", "sun": "Sun"}
        days = ", ".join(day_names.get(d, d) for d in schedule_cfg.get("days_of_week", ["mon"]))
        return f"Every {days} at {t} ({tz})"
    if mode == "monthly":
        return f"Monthly on day {schedule_cfg.get('day_of_month', 1)} at {t} ({tz})"
    if mode == "interval":
        hrs = int(schedule_cfg.get("interval_hours", 168))
        if hrs % 24 == 0:
            days = hrs // 24
            return f"Every {days} day{'s' if days != 1 else ''} ({tz})"
        return f"Every {hrs} hour{'s' if hrs != 1 else ''} ({tz})"
    if mode == "cron":
        return f"Cron `{schedule_cfg.get('cron', '')}` ({tz})"
    return "Custom schedule"


def preview_next_runs(schedule_cfg: dict[str, Any], count: int = 5) -> list[dict[str, str]]:
    """Compute the next N scheduled timestamps for preview in the UI."""
    tz = validate_timezone(schedule_cfg.get("timezone", "UTC"))
    trigger = build_trigger(schedule_cfg)
    now_dt = datetime.now(tz)
    previous = None
    upcoming: list[dict[str, str]] = []
    for _ in range(max(1, min(count, 10))):
        nxt = trigger.get_next_fire_time(previous, now_dt)
        if nxt is None:
            break
        nxt_local = nxt.astimezone(tz)
        upcoming.append({
            "iso": nxt_local.isoformat(),
            "formatted": nxt_local.strftime("%a, %b %d, %Y at %H:%M %Z"),
            "utc_iso": nxt.astimezone(ZoneInfo("UTC")).isoformat(),
        })
        previous = nxt
        now_dt = nxt
    return upcoming


def get_timezone_list() -> list[str]:
    all_tzs = sorted(available_timezones())
    prioritized = [tz for tz in COMMON_TIMEZONES if tz in all_tzs]
    remaining = [tz for tz in all_tzs if tz not in prioritized and "/" in tz and not tz.startswith("Etc/")]
    return prioritized + remaining


class ScheduleManager:
    """Owns the APScheduler instance and syncs it with persisted config."""

    def __init__(self, storage: AppStorage, service: FDBService) -> None:
        self.storage = storage
        self.service = service
        self._lock = threading.RLock()
        self._scheduler = BackgroundScheduler(
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": 3600,
            }
        )
        self._started = False

    def start(self) -> None:
        with self._lock:
            if not self._started:
                self._scheduler.start()
                self._started = True
            self.apply_from_config()

    def shutdown(self) -> None:
        with self._lock:
            if self._started:
                self._scheduler.shutdown(wait=False)
                self._started = False

    def _run_scheduled_job(self) -> None:
        logger.info("Scheduled job triggered: running fuck_data_brokers.py auto")
        try:
            self.service.start_auto_run(trigger="scheduled", blocking=True)
        except BusyError as exc:
            logger.warning("Scheduled run skipped because another run is active: %s", exc)
            rec = self.storage.create_run("scheduled", ["auto", "(skipped - busy)"])
            self.storage.finish_run(rec["id"], "error", 1, str(exc), {})
        except ServiceError as exc:
            logger.warning("Scheduled run failed pre-check: %s", exc)
            rec = self.storage.create_run("scheduled", ["auto", "(pre-check failed)"])
            self.storage.finish_run(rec["id"], "error", 1, str(exc), {})
        except Exception as exc:
            logger.exception("Unexpected error during scheduled run")
            rec = self.storage.create_run("scheduled", ["auto"])
            self.storage.finish_run(rec["id"], "error", 1, f"Unexpected scheduler error: {exc}", {})

    def apply_from_config(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.storage.load_config()
            sched = cfg["schedule"]
            existing = self._scheduler.get_job(JOB_ID)
            if existing is not None:
                self._scheduler.remove_job(JOB_ID)

            if sched.get("enabled"):
                trigger = build_trigger(sched)
                self._scheduler.add_job(
                    self._run_scheduled_job,
                    trigger=trigger,
                    id=JOB_ID,
                    name="f-ck_data_brokers scheduled auto run",
                    replace_existing=True,
                )
            return self.get_status()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.storage.load_config()
            sched = cfg["schedule"]
            tz = validate_timezone(sched.get("timezone", "UTC"))
            job = self._scheduler.get_job(JOB_ID) if self._started else None
            next_run_iso = None
            next_run_formatted = None
            if job and job.next_run_time:
                local_dt = job.next_run_time.astimezone(tz)
                next_run_iso = local_dt.isoformat()
                next_run_formatted = local_dt.strftime("%a, %b %d, %Y at %H:%M %Z")

            upcoming = preview_next_runs(sched, count=4) if sched.get("enabled") else []
            return {
                "enabled": bool(sched.get("enabled")),
                "description": describe_schedule(sched),
                "next_run_iso": next_run_iso,
                "next_run_formatted": next_run_formatted,
                "upcoming": upcoming,
                "server_time_utc": datetime.now(ZoneInfo("UTC")).isoformat(),
                "timezone": sched.get("timezone", "UTC"),
            }
