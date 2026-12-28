"""Bridge between the Web UI / Scheduler and upstream fuck_data_brokers.py."""

from __future__ import annotations

import importlib
import importlib.util
import imaplib
import os
import re
import smtplib
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from app.config import AppStorage


class ServiceError(Exception):
    """User-facing error with an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class BusyError(ServiceError):
    """Raised when a mutation or new run is attempted while a run is active."""

    def __init__(self, message: str = "A script run is currently in progress. Please wait for it to finish.") -> None:
        super().__init__(message, status_code=409)


def resolve_upstream_dir(explicit: Path | str | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_dir = os.environ.get("FDB_UPSTREAM_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend([
        Path("/app/upstream"),
        Path(__file__).resolve().parent.parent / "upstream",
    ])
    for candidate in candidates:
        if (candidate / "fuck_data_brokers.py").is_file():
            return candidate.resolve()
    searched = ", ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        f"Could not locate fuck_data_brokers.py. Searched: {searched}. "
        "Set FDB_UPSTREAM_DIR or clone https://github.com/gary23w/f-ck_data_brokers into upstream/."
    )


def load_fdb_module(upstream_dir: Path) -> ModuleType:
    # Newer checkouts ship a CLI launcher and a package. The launcher no
    # longer exports the API used by the dashboard.
    package = upstream_dir / "src" / "fuck_data_brokers" / "__init__.py"
    if package.is_file():
        name = "_fdb_upstream_" + upstream_dir.as_posix().encode().hex()
        spec = importlib.util.spec_from_file_location(name, package)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load {package}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        api = ModuleType("fdb")
        api.VERSION = module.VERSION
        exports = {
            "addresses": "form_url",
            "clock": "DAY day",
            "errors": "Oops",
            "laws": "PLACES REGULATOR LAW_NAME DEADLINE_DAYS",
            "mailsettings": "FREE_MAIL",
            "outbound": "SMTP_HELP",
            "pages": "gmail_link mail_link write_forms_page write_send_page",
            "person": "DROP_TIP more set_profile",
            "records": "form_waiting unsent",
            "registry": "REGISTRY_CREDIT",
            "replies": "MEANING read_reply share teach",
            "roster": "add_broker load_brokers skip_brokers",
            "storage": "load save",
            "templates": "where",
            "tracker": "SILENCE_DAYS STATE_WORDS WALL_WHY chase form_demands_id prepare prepare_forms record_sent",
        }
        for source, symbols in exports.items():
            part = importlib.import_module(f"{name}.{source}")
            for symbol in symbols.split():
                setattr(api, symbol, getattr(part, symbol))
        return api

    script_path = upstream_dir / "fuck_data_brokers.py"
    spec = importlib.util.spec_from_file_location("fuck_data_brokers_upstream", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec from {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _parse_auto_output(output: str) -> dict[str, Any]:
    """Extract numeric summary counters from `fuck_data_brokers.py auto` stdout."""
    patterns = {
        "new_brokers": r"Brokers new to the list:\s+(\d+)",
        "letters_written": r"Letters written:\s+(\d+)",
        "reminders_written": r"Reminders written:\s+(\d+)",
        "sent": r"Sent:\s+(\d+)",
        "waiting_to_send": r"Waiting for you to send:\s+(\d+)",
        "forms_waiting": r"Forms waiting for you:\s+(\d+)",
        "complaints_ready": r"Brokers to complain about:\s+(\d+)",
    }
    summary: dict[str, Any] = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, output)
        if match:
            summary[key] = int(match.group(1))
    return summary


class FDBService:
    """Thread-safe controller for fuck_data_brokers state and subprocess runs."""

    def __init__(
        self,
        storage: AppStorage,
        upstream_dir: Path | str | None = None,
        fdb_home: Path | str | None = None,
    ) -> None:
        self.storage = storage
        self.upstream_dir = resolve_upstream_dir(upstream_dir)
        self.script_path = self.upstream_dir / "fuck_data_brokers.py"
        self.fdb_home = Path(fdb_home or os.environ.get("FDB_HOME") or (storage.data_dir / "fdb")).resolve()
        self.fdb_home.mkdir(parents=True, exist_ok=True)
        os.environ["FDB_HOME"] = str(self.fdb_home)

        self.fdb = load_fdb_module(self.upstream_dir)
        self._lock = threading.RLock()
        self._active_run_id: str | None = None
        self._active_trigger: str | None = None
        self._active_started_at: int | None = None

        self.storage.mark_interrupted_runs()

    # ------------------------------------------------------------ lock helpers

    def is_running(self) -> bool:
        with self._lock:
            return self._active_run_id is not None

    def get_run_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "is_running": self._active_run_id is not None,
                "active_run_id": self._active_run_id,
                "active_trigger": self._active_trigger,
                "active_started_at": self._active_started_at,
            }

    def _ensure_not_running(self) -> None:
        if self._active_run_id is not None:
            raise BusyError()

    def _load_state_readonly(self) -> dict[str, Any]:
        os.environ["FDB_HOME"] = str(self.fdb_home)
        return self.fdb.load()

    def _mutate(self, fn):
        with self._lock:
            self._ensure_not_running()
            os.environ["FDB_HOME"] = str(self.fdb_home)
            state = self.fdb.load()
            try:
                result = fn(state)
            except self.fdb.Oops as exc:
                raise ServiceError(str(exc), 400) from exc
            self.fdb.save(state)
            return result

    # ------------------------------------------------------------ metadata

    def get_metadata(self) -> dict[str, Any]:
        places = []
        for key, (label, law_code) in self.fdb.PLACES.items():
            regulator_name, regulator_how = self.fdb.REGULATOR.get(law_code, ("", ""))
            places.append({
                "key": key,
                "label": label,
                "law_code": law_code,
                "law_name": self.fdb.LAW_NAME.get(law_code, ""),
                "deadline_days": self.fdb.DEADLINE_DAYS.get(law_code, 30),
                "regulator": regulator_name,
                "regulator_how": regulator_how,
            })

        return {
            "version": getattr(self.fdb, "VERSION", "unknown"),
            "upstream_repo": "https://github.com/gary23w/f-ck_data_brokers",
            "places": places,
            "free_mail": dict(self.fdb.FREE_MAIL),
            "state_words": dict(self.fdb.STATE_WORDS),
            "reply_kinds": {k: v for k, v in self.fdb.MEANING.items() if k != "unclear"},
            "drop_tip": self.fdb.DROP_TIP,
            "smtp_help": self.fdb.SMTP_HELP,
        }

    # ------------------------------------------------------------ read-only views

    def _compute_complaints_readonly(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """Mirror fdb.chase() complaint detection without mutating state."""
        complaints: list[dict[str, Any]] = []
        now_ts = int(time.time())
        day_sec = self.fdb.DAY
        silence_days = self.fdb.SILENCE_DAYS
        wall_why = self.fdb.WALL_WHY

        for request in state.get("requests", {}).values():
            broker = state.get("brokers", {}).get(request.get("broker", ""), {})
            waiting = request.get("state") in ("sent", "acknowledged", "answered")
            law = request.get("law", "policy")
            regulator, how = self.fdb.REGULATOR.get(law, ("", ""))

            why = ""
            if (
                "final_notice" in request.get("answers", [])
                and request.get("notice_due", 0) < now_ts
                and request.get("state") not in ("done", "no_record")
            ):
                why = "refused twice and ignored the final notice"
            elif (
                waiting
                and request.get("reminded")
                and request["reminded"] + silence_days * day_sec < now_ts
            ):
                why = (
                    "never answered" if request.get("state") == "sent" else "did not carry it out"
                ) + ", even after a reminder"
            elif request.get("state") == "id_wall":
                why = wall_why

            if why and regulator:
                include = (
                    "A screenshot of the form demanding the document, and the address of that page."
                    if why == wall_why
                    else f"Your original request ({self.fdb.day(request['sent_at'])}), anything the broker wrote back, and your reminder or final notice."
                )
                complaints.append({
                    "ref": request["ref"],
                    "broker": broker.get("name", request.get("broker", "")),
                    "why": why,
                    "regulator": regulator,
                    "how": how,
                    "include": include,
                })
        return complaints

    def _compute_overdue_reminders_needed(self, state: dict[str, Any]) -> int:
        now_ts = int(time.time())
        count = 0
        for request in state.get("requests", {}).values():
            if (
                request.get("state") in ("sent", "acknowledged", "answered")
                and request.get("due_at")
                and request["due_at"] < now_ts
                and not request.get("reminded")
            ):
                count += 1
        return count

    def get_dashboard(self) -> dict[str, Any]:
        state = self._load_state_readonly()
        profile = state.get("profile")
        brokers = state.get("brokers", {})
        requests_map = state.get("requests", {})
        skipped = state.get("skip", [])

        counts_by_key: dict[str, int] = {}
        for req in requests_map.values():
            st = req.get("state", "unknown")
            counts_by_key[st] = counts_by_key.get(st, 0) + 1

        unsent_items = self.fdb.unsent(state) if brokers else []
        forms_waiting = [r for r in requests_map.values() if self.fdb.form_waiting(r)]
        complaints = self._compute_complaints_readonly(state)
        reminders_due = self._compute_overdue_reminders_needed(state)
        now_ts = int(time.time())
        overdue = sum(
            1
            for r in requests_map.values()
            if r.get("state") in ("sent", "acknowledged", "answered")
            and r.get("due_at")
            and r["due_at"] < now_ts
        )

        extra_steps = []
        detected_smtp = ""
        detected_imap = ""
        if profile:
            try:
                extra_steps = self.fdb.more(state)
            except Exception:
                extra_steps = []
            domain = profile.get("email", "").rsplit("@", 1)[-1].lower()
            detected_smtp = self.fdb.FREE_MAIL.get(domain, "")
            detected_imap = detected_smtp.replace("smtp", "imap", 1) if detected_smtp else ""

        outbox_dir = self.fdb_home / "outbox"
        return {
            "profile": profile,
            "profile_configured": bool(profile),
            "detected_smtp_host": detected_smtp,
            "detected_imap_host": detected_imap,
            "stats": {
                "brokers_known": len(brokers),
                "brokers_with_email": sum(1 for b in brokers.values() if b.get("email")),
                "brokers_form_only": sum(
                    1 for b in brokers.values() if not b.get("email") and self.fdb.form_url(b)
                ),
                "brokers_skipped": len(skipped),
                "requests_total": len(requests_map),
                "waiting_to_send": len(unsent_items),
                "forms_waiting": len(forms_waiting),
                "overdue": overdue,
                "reminders_due": reminders_due,
                "complaints_ready": len(complaints),
                "by_state": counts_by_key,
                "by_state_labels": {
                    self.fdb.STATE_WORDS.get(k, k): v for k, v in sorted(counts_by_key.items())
                },
            },
            "complaints": complaints,
            "more_steps": extra_steps,
            "learned_rules": self.fdb.share(state),
            "outbox_pages": {
                "send_exists": (outbox_dir / "send.html").is_file(),
                "forms_exists": (outbox_dir / "forms.html").is_file(),
            },
            "run_status": self.get_run_status(),
            "recent_runs": self.storage.load_runs()[:10],
        }

    def get_outbox(self) -> dict[str, Any]:
        state = self._load_state_readonly()
        profile = state.get("profile")
        brokers = state.get("brokers", {})
        emails = []
        for item in self.fdb.unsent(state):
            link, too_long = self.fdb.mail_link(item["to"], item["subject"], item["body"])
            emails.append({
                "ref": item["ref"],
                "label": item["label"],
                "broker": item["broker"],
                "to": item["to"],
                "subject": item["subject"],
                "body": item["body"],
                "mailto": link,
                "mailto_truncated": too_long,
                "gmail_url": self.fdb.gmail_link(item["to"], item["subject"], item["body"]),
            })

        forms = []
        for req in state.get("requests", {}).values():
            if not self.fdb.form_waiting(req):
                continue
            broker = brokers.get(req["broker"], {})
            forms.append({
                "ref": req["ref"],
                "broker": broker.get("name", req["broker"]),
                "broker_email": broker.get("email", ""),
                "form_url": self.fdb.form_url(broker),
                "body": req.get("body", ""),
                "state": req.get("state"),
                "enter": {
                    "name": profile.get("name", "") if profile else "",
                    "email": profile.get("email", "") if profile else "",
                    "email2": profile.get("email2", "") if profile else "",
                    "location": self.fdb.where(profile) if profile else "",
                },
            })

        return {"emails": emails, "forms": forms}

    def get_requests(self, query: str = "", state_filter: str = "") -> dict[str, Any]:
        state = self._load_state_readonly()
        brokers = state.get("brokers", {})
        q = query.strip().lower()
        now_ts = int(time.time())
        rows = []
        for req in state.get("requests", {}).values():
            broker = brokers.get(req["broker"], {})
            broker_name = broker.get("name", req["broker"])
            broker_email = broker.get("email", "")
            req_state = req.get("state", "")
            is_overdue = bool(
                req_state in ("sent", "acknowledged", "answered")
                and req.get("due_at")
                and req["due_at"] < now_ts
            )

            if state_filter == "overdue":
                if not is_overdue:
                    continue
            elif state_filter and req_state != state_filter:
                continue

            if q and q not in broker_name.lower() and q not in req["ref"].lower() and q not in broker_email.lower():
                continue

            rows.append({
                "ref": req["ref"],
                "broker_key": req["broker"],
                "broker": broker_name,
                "email": broker_email,
                "form_url": self.fdb.form_url(broker),
                "law": req.get("law", ""),
                "state": req_state,
                "state_label": self.fdb.STATE_WORDS.get(req_state, req_state),
                "via": req.get("via", "email"),
                "subject": req.get("subject", ""),
                "body": req.get("body", ""),
                "sent_at": req.get("sent_at", 0),
                "due_at": req.get("due_at", 0),
                "reminded": req.get("reminded", 0),
                "overdue": is_overdue,
                "answers": req.get("answers", []),
                "log": req.get("log", []),
            })

        rows.sort(key=lambda r: (r["sent_at"] or 0, r["broker"].lower()), reverse=True)
        return {"total": len(rows), "requests": rows}

    def get_brokers(
        self,
        query: str = "",
        status_filter: str = "",
        kind_filter: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        state = self._load_state_readonly()
        brokers = state.get("brokers", {})
        asked = {r["broker"] for r in state.get("requests", {}).values()}
        skipped = set(state.get("skip", []))
        q = query.strip().lower()

        items = []
        for key, b in sorted(brokers.items(), key=lambda pair: pair[1].get("name", "").lower()):
            is_app = key.startswith("app-")
            has_email = bool(b.get("email"))
            if kind_filter == "broker" and is_app:
                continue
            if kind_filter == "platform" and not is_app:
                continue
            if kind_filter == "email" and not has_email:
                continue
            if kind_filter == "form" and (has_email or not self.fdb.form_url(b)):
                continue

            st = "skipped" if key in skipped else "asked" if key in asked else "pending"
            if status_filter and st != status_filter:
                continue

            name = b.get("name", "")
            email_addr = b.get("email", "")
            source = b.get("source", "")
            if q and q not in name.lower() and q not in email_addr.lower() and q not in source.lower():
                continue

            items.append({
                "key": key,
                "name": name,
                "email": email_addr,
                "website": b.get("website", ""),
                "rights_url": self.fdb.form_url(b),
                "delete_url": b.get("delete_url", ""),
                "export_url": b.get("export_url", ""),
                "source": source,
                "is_platform": is_app,
                "status": st,
            })

        total = len(items)
        sliced = items[offset : offset + max(1, min(limit, 500))]
        return {"total": total, "offset": offset, "limit": limit, "brokers": sliced}

    # ------------------------------------------------------------ mutations

    def save_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        def _op(state):
            profile = self.fdb.set_profile(
                state,
                data.get("name", ""),
                data.get("email", ""),
                data.get("city", ""),
                data.get("region", ""),
                data.get("country", ""),
                data.get("place", ""),
                data.get("email2", ""),
            )
            return dict(profile)

        return self._mutate(_op)

    def refresh_brokers(self) -> dict[str, Any]:
        return self._mutate(lambda state: {**self.fdb.load_brokers(state), "credit": self.fdb.REGISTRY_CREDIT})

    def add_broker(self, name: str, email_addr: str, website: str = "") -> dict[str, Any]:
        def _op(state):
            key = self.fdb.add_broker(state, name, email_addr, website)
            return {"key": key, "broker": state["brokers"][key]}

        return self._mutate(_op)

    def skip_brokers(self, text: str, undo: bool = False) -> dict[str, Any]:
        return self._mutate(lambda state: self.fdb.skip_brokers(state, text, undo=undo))

    def toggle_skip_broker_key(self, key: str, skip: bool) -> dict[str, Any]:
        def _op(state):
            if key not in state.get("brokers", {}):
                raise self.fdb.Oops(f"Broker {key} was not found.")
            skipped = set(state.get("skip", []))
            if skip:
                skipped.add(key)
                for ref in [
                    ref
                    for ref, req in state.get("requests", {}).items()
                    if req["broker"] == key and req["state"] == "draft" and not req.get("sent_at")
                ]:
                    del state["requests"][ref]
            else:
                skipped.discard(key)
            state["skip"] = sorted(skipped)
            return {"key": key, "name": state["brokers"][key]["name"], "skipped": skip}

        return self._mutate(_op)

    def write_letters(self, limit: int = 20, match: str = "", everything: bool = False) -> dict[str, Any]:
        def _op(state):
            made = self.fdb.prepare(state, max(1, min(int(limit), 200)), match, everything=everything)
            send_page = self.fdb.write_send_page(state)
            return {
                "written": len(made),
                "send_page": send_page,
                "refs": [r["ref"] for r in made],
            }

        return self._mutate(_op)

    def write_forms(self, limit: int = 10, match: str = "") -> dict[str, Any]:
        def _op(state):
            made = self.fdb.prepare_forms(state, max(1, min(int(limit), 200)), match)
            forms_page = self.fdb.write_forms_page(state)
            return {
                "written": len(made),
                "forms_page": forms_page,
                "refs": [r["ref"] for r in made],
            }

        return self._mutate(_op)

    def mark_sent(self, refs: list[str]) -> dict[str, Any]:
        if not refs:
            raise ServiceError("Provide at least one reference or 'all'.")
        return self._mutate(lambda state: {"marked_sent": self.fdb.record_sent(state, refs)})

    def read_reply(self, ref: str, text: str) -> dict[str, Any]:
        def _op(state):
            result = self.fdb.read_reply(state, ref, text)
            self.fdb.write_send_page(state)
            self.fdb.write_forms_page(state)
            return result

        return self._mutate(_op)

    def form_demands_id(self, ref: str) -> dict[str, Any]:
        def _op(state):
            result = self.fdb.form_demands_id(state, ref)
            self.fdb.write_send_page(state)
            self.fdb.write_forms_page(state)
            return result

        return self._mutate(_op)

    def run_chase(self) -> dict[str, Any]:
        def _op(state):
            result = self.fdb.chase(state)
            self.fdb.write_send_page(state)
            return result

        return self._mutate(_op)

    def teach_rule(self, kind: str, phrase: str) -> dict[str, Any]:
        return self._mutate(lambda state: self.fdb.teach(state, kind, phrase))

    # ------------------------------------------------------------ mail testing

    def _build_subprocess_env(self) -> tuple[dict[str, str], str]:
        env = os.environ.copy()
        env["FDB_HOME"] = str(self.fdb_home)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        eff = self.storage.get_effective_mail_settings()
        mapping = {
            "FDB_SMTP_HOST": eff["smtp_host"],
            "FDB_SMTP_PORT": str(eff["smtp_port"]) if eff["smtp_port"] else "",
            "FDB_SMTP_SSL": "1" if eff["smtp_ssl"] else "",
            "FDB_SMTP_USER": eff["smtp_user"],
            "FDB_SMTP_PASS": eff["smtp_pass"],
            "FDB_IMAP_HOST": eff["imap_host"],
        }
        for key, value in mapping.items():
            if value:
                env[key] = value
            else:
                env.pop(key, None)
        return env, eff["smtp_pass"]

    def test_mail_connection(self, protocol: str = "smtp") -> dict[str, Any]:
        state = self._load_state_readonly()
        profile = state.get("profile")
        if not profile:
            raise ServiceError("Set up your profile first so we know which email address to test.")

        eff = self.storage.get_effective_mail_settings()
        domain = profile["email"].rsplit("@", 1)[-1].lower()
        smtp_host = eff["smtp_host"] or self.fdb.FREE_MAIL.get(domain, "")
        username = eff["smtp_user"] or profile["email"]
        password = eff["smtp_pass"]

        if not password:
            raise ServiceError("No app password configured. Enter an app password in Mail Settings or set FDB_SMTP_PASS.")

        context = ssl.create_default_context()

        if protocol == "smtp":
            if not smtp_host:
                raise ServiceError(
                    "Could not auto-detect an SMTP server for your email domain. Enter a custom SMTP Host in Mail Settings."
                )
            port = int(eff["smtp_port"] or 587)
            implicit = port == 465 or eff["smtp_ssl"]
            try:
                if implicit:
                    with smtplib.SMTP_SSL(smtp_host, port, local_hostname="localhost", timeout=20, context=context) as srv:
                        srv.login(username, password)
                        srv.noop()
                else:
                    with smtplib.SMTP(smtp_host, port, local_hostname="localhost", timeout=20) as srv:
                        srv.starttls(context=context)
                        srv.login(username, password)
                        srv.noop()
            except smtplib.SMTPAuthenticationError as exc:
                raise ServiceError(
                    "SMTP authentication failed. Your provider usually requires an App Password (with 2-step verification enabled), not your normal login password."
                ) from exc
            except (OSError, smtplib.SMTPException) as exc:
                raise ServiceError(f"SMTP connection failed ({smtp_host}:{port}): {exc}") from exc
            return {
                "ok": True,
                "protocol": "smtp",
                "host": smtp_host,
                "port": port,
                "mode": "SMTPS (implicit SSL)" if implicit else "STARTTLS",
                "user": username,
                "message": f"Successfully authenticated to {smtp_host}:{port} as {username}.",
            }

        if protocol == "imap":
            imap_host = eff["imap_host"] or (smtp_host.replace("smtp", "imap", 1) if smtp_host else "")
            if not imap_host:
                raise ServiceError(
                    "Could not auto-detect an IMAP server for your email domain. Enter a custom IMAP Host in Mail Settings."
                )
            try:
                with imaplib.IMAP4_SSL(imap_host, ssl_context=context, timeout=20) as box:
                    box.login(username, password)
                    box.select("INBOX", readonly=True)
            except imaplib.IMAP4.error as exc:
                raise ServiceError(
                    f"IMAP authentication failed on {imap_host}: {exc}. Ensure IMAP is enabled and you are using an App Password."
                ) from exc
            except OSError as exc:
                raise ServiceError(f"IMAP connection failed ({imap_host}): {exc}") from exc
            return {
                "ok": True,
                "protocol": "imap",
                "host": imap_host,
                "user": username,
                "message": f"Successfully opened INBOX (read-only) on {imap_host} as {username}.",
            }

        raise ServiceError("Protocol must be 'smtp' or 'imap'.")

    # ------------------------------------------------------------ subprocess runs

    def start_auto_run(
        self,
        trigger: str = "manual",
        limit: int | None = None,
        send: bool | None = None,
        inbox: bool | None = None,
        blocking: bool = False,
    ) -> dict[str, Any]:
        """Run `fuck_data_brokers.py auto` in a subprocess (async by default)."""
        cfg = self.storage.load_config()
        auto_cfg = cfg.get("automation", {})
        eff_limit = max(1, min(int(limit if limit is not None else auto_cfg.get("limit", 20)), 200))
        eff_send = bool(send if send is not None else auto_cfg.get("send", False))
        eff_inbox = bool(inbox if inbox is not None else auto_cfg.get("inbox", False))

        args = ["auto", "--limit", str(eff_limit)]
        if eff_send:
            args.append("--send")
        if eff_inbox:
            args.append("--inbox")

        return self._start_script_command(trigger=trigger, args=args, blocking=blocking)

    def start_custom_command(self, trigger: str, args: list[str], blocking: bool = False) -> dict[str, Any]:
        """Run a controlled subcommand such as `send` or `inbox`."""
        return self._start_script_command(trigger=trigger, args=args, blocking=blocking)

    def _start_script_command(self, trigger: str, args: list[str], blocking: bool = False) -> dict[str, Any]:
        state = self._load_state_readonly()
        if not state.get("profile"):
            raise ServiceError("Set up your profile in the Profile tab before running the script.")

        with self._lock:
            self._ensure_not_running()
            run_record = self.storage.create_run(trigger=trigger, args=args)
            self._active_run_id = run_record["id"]
            self._active_trigger = trigger
            self._active_started_at = run_record["started_at"]

        def _worker() -> dict[str, Any] | None:
            env, secret_pass = self._build_subprocess_env()
            output = ""
            exit_code = 1
            status_str = "error"
            summary: dict[str, Any] = {}
            try:
                proc = subprocess.run(
                    [sys.executable, str(self.script_path), *args],
                    cwd=str(self.upstream_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=1800,
                    check=False,
                )
                exit_code = proc.returncode
                combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
                output = combined.strip()
                if secret_pass:
                    output = output.replace(secret_pass, "[REDACTED]")
                summary = _parse_auto_output(output)
                status_str = "success" if exit_code == 0 else "error"
            except subprocess.TimeoutExpired as exc:
                exit_code = 124
                output = f"Script timed out after 30 minutes.\n{(exc.stdout or '')}\n{(exc.stderr or '')}".strip()
                if secret_pass:
                    output = output.replace(secret_pass, "[REDACTED]")
                status_str = "error"
            except Exception as exc:
                exit_code = 1
                output = f"Failed to execute script: {exc}"
                if secret_pass:
                    output = output.replace(secret_pass, "[REDACTED]")
                status_str = "error"
            finally:
                finished = self.storage.finish_run(
                    run_id=run_record["id"],
                    status=status_str,
                    exit_code=exit_code,
                    output=output,
                    summary=summary,
                )
                with self._lock:
                    self._active_run_id = None
                    self._active_trigger = None
                    self._active_started_at = None
            return finished

        if blocking:
            finished = _worker()
            return finished or run_record

        thread = threading.Thread(target=_worker, name=f"fdb-run-{run_record['id']}", daemon=True)
        thread.start()
        return run_record

    def read_outbox_page(self, filename: str) -> Path:
        if filename not in ("send.html", "forms.html"):
            raise ServiceError("Unsupported outbox page.", 404)
        path = self.fdb_home / "outbox" / filename
        if not path.is_file():
            state = self._load_state_readonly()
            if not state.get("profile"):
                raise ServiceError("Set up your profile first before viewing outbox pages.", 404)
            # Generate fresh page safely if none exists yet
            def _gen(st):
                if filename == "send.html":
                    self.fdb.write_send_page(st)
                else:
                    self.fdb.write_forms_page(st)
            self._mutate(_gen)
        return path
