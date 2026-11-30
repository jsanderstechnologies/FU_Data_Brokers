"""Thread-safe persistent configuration and run history storage."""

from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "schedule": {
        "enabled": False,
        "mode": "weekly",  # daily | weekly | monthly | interval | cron
        "time": "09:00",
        "days_of_week": ["mon"],
        "day_of_month": 1,
        "interval_hours": 168,
        "cron": "0 9 * * 1",
        "timezone": os.environ.get("TZ") or "UTC",
    },
    "automation": {
        "limit": 20,
        "send": False,
        "inbox": False,
    },
    "mail": {
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_ssl": False,
        "smtp_user": "",
        "smtp_pass": "",
        "imap_host": "",
    },
}

VALID_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
VALID_MODES = ("daily", "weekly", "monthly", "interval", "cron")
MAX_RUN_HISTORY = 100


def _atomic_write_json(path: Path, payload: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class AppStorage:
    """Manages /data/app_config.json and /data/runs.json safely across threads."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = Path(data_dir or os.environ.get("DATA_DIR") or "/data").resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "app_config.json"
        self.runs_path = self.data_dir / "runs.json"
        self._lock = threading.RLock()

    def load_config(self) -> dict[str, Any]:
        with self._lock:
            defaults = copy.deepcopy(DEFAULT_CONFIG)
            defaults["schedule"]["timezone"] = os.environ.get("TZ") or "UTC"
            if not self.config_path.exists():
                return defaults
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return defaults
            return _deep_merge(defaults, raw)

    def save_config(self, config: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged = _deep_merge(self.load_config(), config)
            _atomic_write_json(self.config_path, merged, mode=0o600)
            return merged

    def get_effective_mail_settings(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """Resolve mail settings, giving container environment variables priority when set."""
        cfg = config if config is not None else self.load_config()
        mail = cfg.get("mail", {})

        env_pass = os.environ.get("FDB_SMTP_PASS") or ""
        cfg_pass = mail.get("smtp_pass") or ""
        if env_pass:
            password = env_pass
            pass_source = "env"
        elif cfg_pass:
            password = cfg_pass
            pass_source = "config"
        else:
            password = ""
            pass_source = "none"

        env_host = os.environ.get("FDB_SMTP_HOST") or ""
        env_port = os.environ.get("FDB_SMTP_PORT") or ""
        env_ssl = os.environ.get("FDB_SMTP_SSL") or ""
        env_user = os.environ.get("FDB_SMTP_USER") or ""
        env_imap = os.environ.get("FDB_IMAP_HOST") or ""

        smtp_port = int(env_port) if env_port.isdigit() else int(mail.get("smtp_port") or 587)
        smtp_ssl = (env_ssl == "1") if env_ssl else bool(mail.get("smtp_ssl", False))

        return {
            "smtp_host": env_host or str(mail.get("smtp_host") or "").strip(),
            "smtp_host_from_env": bool(env_host),
            "smtp_port": smtp_port,
            "smtp_port_from_env": bool(env_port),
            "smtp_ssl": smtp_ssl,
            "smtp_ssl_from_env": bool(env_ssl),
            "smtp_user": env_user or str(mail.get("smtp_user") or "").strip(),
            "smtp_user_from_env": bool(env_user),
            "imap_host": env_imap or str(mail.get("imap_host") or "").strip(),
            "imap_host_from_env": bool(env_imap),
            "smtp_pass": password,
            "has_smtp_pass": bool(password),
            "smtp_pass_source": pass_source,
        }

    def public_config(self) -> dict[str, Any]:
        """Return config safe to send to browser (never includes raw SMTP password)."""
        cfg = self.load_config()
        eff = self.get_effective_mail_settings(cfg)
        return {
            "schedule": cfg["schedule"],
            "automation": cfg["automation"],
            "mail": {
                "smtp_host": eff["smtp_host"],
                "smtp_host_from_env": eff["smtp_host_from_env"],
                "smtp_port": eff["smtp_port"],
                "smtp_port_from_env": eff["smtp_port_from_env"],
                "smtp_ssl": eff["smtp_ssl"],
                "smtp_ssl_from_env": eff["smtp_ssl_from_env"],
                "smtp_user": eff["smtp_user"],
                "smtp_user_from_env": eff["smtp_user_from_env"],
                "imap_host": eff["imap_host"],
                "imap_host_from_env": eff["imap_host_from_env"],
                "has_smtp_pass": eff["has_smtp_pass"],
                "smtp_pass_source": eff["smtp_pass_source"],
            },
        }

    def load_runs(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.runs_path.exists():
                return []
            try:
                data = json.loads(self.runs_path.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except (OSError, json.JSONDecodeError):
                return []

    def _save_runs(self, runs: list[dict[str, Any]]) -> None:
        _atomic_write_json(self.runs_path, runs[:MAX_RUN_HISTORY], mode=0o600)

    def create_run(self, trigger: str, args: list[str]) -> dict[str, Any]:
        with self._lock:
            run = {
                "id": uuid.uuid4().hex[:12],
                "trigger": trigger,
                "command": "fuck_data_brokers.py " + " ".join(args),
                "started_at": int(time.time()),
                "finished_at": None,
                "duration_sec": None,
                "status": "running",
                "exit_code": None,
                "summary": {},
                "output": "",
            }
            runs = self.load_runs()
            runs.insert(0, run)
            self._save_runs(runs)
            return copy.deepcopy(run)

    def finish_run(
        self,
        run_id: str,
        status: str,
        exit_code: int,
        output: str,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            runs = self.load_runs()
            finished = int(time.time())
            target = None
            for run in runs:
                if run["id"] == run_id:
                    run["finished_at"] = finished
                    run["duration_sec"] = max(0, finished - int(run["started_at"]))
                    run["status"] = status
                    run["exit_code"] = exit_code
                    run["output"] = output
                    run["summary"] = summary or {}
                    target = copy.deepcopy(run)
                    break
            self._save_runs(runs)
            return target

    def mark_interrupted_runs(self) -> None:
        """If the container restarted mid-run, mark stale 'running' records as interrupted."""
        with self._lock:
            runs = self.load_runs()
            changed = False
            for run in runs:
                if run.get("status") == "running":
                    run["status"] = "interrupted"
                    run["finished_at"] = int(time.time())
                    run["output"] = (run.get("output") or "") + "\n[Run interrupted by container restart]"
                    changed = True
            if changed:
                self._save_runs(runs)
