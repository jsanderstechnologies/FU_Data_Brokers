"""Flask web application and REST API for f-ck_data_brokers Docker controller."""

from __future__ import annotations

import atexit
import hmac
import logging
import os
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from app.config import AppStorage
from app.fdb_service import FDBService, ServiceError
from app.scheduler import (
    ScheduleManager,
    describe_schedule,
    get_timezone_list,
    preview_next_runs,
    validate_and_normalize_schedule,
)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _check_basic_auth() -> Response | None:
    """Enforce optional HTTP Basic Auth when WEB_AUTH_PASS is configured."""
    expected_pass = os.environ.get("WEB_AUTH_PASS") or ""
    if not expected_pass:
        return None
    if request.path == "/health":
        return None
    expected_user = os.environ.get("WEB_AUTH_USER") or "admin"
    auth = request.authorization
    if (
        auth
        and auth.username is not None
        and auth.password is not None
        and hmac.compare_digest(auth.username, expected_user)
        and hmac.compare_digest(auth.password, expected_pass)
    ):
        return None
    return Response(
        "Authentication required.",
        401,
        {"WWW-Authenticate": 'Basic realm="f-ck_data_brokers"'},
    )


def create_app(
    data_dir: Path | str | None = None,
    upstream_dir: Path | str | None = None,
    start_scheduler: bool = True,
) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["JSON_SORT_KEYS"] = False

    storage = AppStorage(data_dir=data_dir)
    service = FDBService(storage=storage, upstream_dir=upstream_dir)
    scheduler = ScheduleManager(storage=storage, service=service)
    if start_scheduler:
        scheduler.start()
        atexit.register(scheduler.shutdown)

    app.extensions["fdb_storage"] = storage
    app.extensions["fdb_service"] = service
    app.extensions["fdb_scheduler"] = scheduler

    @app.before_request
    def _auth_guard():
        return _check_basic_auth()

    @app.errorhandler(ServiceError)
    def _handle_service_error(err: ServiceError):
        return jsonify({"error": str(err)}), err.status_code

    @app.errorhandler(Exception)
    def _handle_unexpected(err: Exception):
        logger.exception("Unhandled exception in request %s %s", request.method, request.path)
        return jsonify({"error": f"Internal error: {err}"}), 500

    # ------------------------------------------------------------ pages & health

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/outbox/<filename>")
    def serve_outbox(filename: str):
        path = service.read_outbox_page(filename)
        return Response(path.read_text(encoding="utf-8"), mimetype="text/html; charset=utf-8")

    # ------------------------------------------------------------ metadata & dashboard

    @app.get("/api/meta")
    def api_meta():
        meta = service.get_metadata()
        meta["timezones"] = get_timezone_list()
        meta["auth_enabled"] = bool(os.environ.get("WEB_AUTH_PASS"))
        return jsonify(meta)

    @app.get("/api/dashboard")
    def api_dashboard():
        data = service.get_dashboard()
        data["config"] = storage.public_config()
        data["schedule_status"] = scheduler.get_status()
        return jsonify(data)

    # ------------------------------------------------------------ profile

    @app.put("/api/profile")
    def api_save_profile():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        profile = service.save_profile(payload)
        return jsonify({"profile": profile, "message": "Profile saved."})

    # ------------------------------------------------------------ settings & schedule

    @app.get("/api/settings")
    def api_get_settings():
        return jsonify({
            "config": storage.public_config(),
            "schedule_status": scheduler.get_status(),
        })

    @app.put("/api/settings/schedule")
    def api_save_schedule():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        normalized = validate_and_normalize_schedule(payload)
        storage.save_config({"schedule": normalized})
        sched_status = scheduler.apply_from_config()
        return jsonify({
            "schedule": normalized,
            "schedule_status": sched_status,
            "message": "Schedule saved." if normalized["enabled"] else "Schedule saved (currently paused).",
        })

    @app.post("/api/settings/schedule/preview")
    def api_preview_schedule():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        normalized = validate_and_normalize_schedule(payload)
        return jsonify({
            "description": describe_schedule(normalized),
            "upcoming": preview_next_runs(normalized, count=5),
        })

    @app.put("/api/settings/automation")
    def api_save_automation():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        try:
            limit = int(payload.get("limit", 20))
        except (TypeError, ValueError) as exc:
            raise ServiceError("Batch limit must be a whole number between 1 and 200.") from exc
        if not 1 <= limit <= 200:
            raise ServiceError("Batch limit must be between 1 and 200.")

        auto_update = {
            "limit": limit,
            "send": bool(payload.get("send", False)),
            "inbox": bool(payload.get("inbox", False)),
        }
        storage.save_config({"automation": auto_update})
        return jsonify({"automation": auto_update, "message": "Automation settings saved."})

    @app.put("/api/settings/mail")
    def api_save_mail():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        current = storage.load_config()["mail"]

        raw_port = payload.get("smtp_port", 587)
        if str(raw_port).strip() == "":
            smtp_port = 587
        else:
            try:
                smtp_port = int(raw_port)
            except (TypeError, ValueError) as exc:
                raise ServiceError("SMTP port must be a valid port number (1-65535).") from exc
            if not 1 <= smtp_port <= 65535:
                raise ServiceError("SMTP port must be between 1 and 65535.")

        updated_mail = {
            "smtp_host": str(payload.get("smtp_host", "")).strip(),
            "smtp_port": smtp_port,
            "smtp_ssl": bool(payload.get("smtp_ssl", False)),
            "smtp_user": str(payload.get("smtp_user", "")).strip(),
            "imap_host": str(payload.get("imap_host", "")).strip(),
            "smtp_pass": current.get("smtp_pass", ""),
        }

        if payload.get("clear_smtp_pass"):
            updated_mail["smtp_pass"] = ""
        elif payload.get("smtp_pass"):
            updated_mail["smtp_pass"] = str(payload["smtp_pass"])

        storage.save_config({"mail": updated_mail})
        return jsonify({
            "mail": storage.public_config()["mail"],
            "message": "Mail settings saved.",
        })

    @app.post("/api/settings/mail/test")
    def api_test_mail():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        protocol = str(payload.get("protocol", "smtp")).strip().lower()
        result = service.test_mail_connection(protocol=protocol)
        return jsonify(result)

    # ------------------------------------------------------------ runs

    @app.get("/api/runs")
    def api_list_runs():
        return jsonify({
            "run_status": service.get_run_status(),
            "runs": storage.load_runs(),
        })

    @app.post("/api/runs/now")
    def api_run_now():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        limit = payload.get("limit")
        if limit is not None:
            try:
                limit = int(limit)
            except (TypeError, ValueError) as exc:
                raise ServiceError("Limit must be an integer.") from exc
        send = payload.get("send") if "send" in payload else None
        inbox = payload.get("inbox") if "inbox" in payload else None
        run = service.start_auto_run(trigger="manual", limit=limit, send=send, inbox=inbox, blocking=False)
        return jsonify({"run": run, "message": "Run started."}), 202

    @app.post("/api/actions/send-queued")
    def api_send_queued():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        limit = int(payload.get("limit", 20))
        eff = storage.get_effective_mail_settings()
        if not eff["has_smtp_pass"]:
            raise ServiceError("Set an app password in Mail Settings (or FDB_SMTP_PASS) before sending directly.")
        run = service.start_custom_command("manual-send", ["send", "--limit", str(max(1, min(limit, 200)))], blocking=False)
        return jsonify({"run": run, "message": "Sending queued letters in background."}), 202

    @app.post("/api/actions/check-inbox")
    def api_check_inbox():
        eff = storage.get_effective_mail_settings()
        if not eff["has_smtp_pass"]:
            raise ServiceError("Set an app password in Mail Settings (or FDB_SMTP_PASS) before checking your inbox.")
        run = service.start_custom_command("manual-inbox", ["inbox"], blocking=False)
        return jsonify({"run": run, "message": "Checking inbox in background."}), 202

    # ------------------------------------------------------------ outbox, requests, replies, brokers

    @app.get("/api/outbox")
    def api_outbox():
        return jsonify(service.get_outbox())

    @app.post("/api/outbox/mark-sent")
    def api_mark_sent():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        refs = payload.get("refs")
        if isinstance(refs, str):
            refs = [r.strip() for r in refs.split(",") if r.strip()]
        if not isinstance(refs, list):
            raise ServiceError("Expected 'refs' as a list of references or 'all'.")
        result = service.mark_sent([str(r).strip() for r in refs if str(r).strip()])
        return jsonify(result)

    @app.post("/api/outbox/noid")
    def api_noid():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        ref = str(payload.get("ref", "")).strip()
        return jsonify(service.form_demands_id(ref))

    @app.get("/api/requests")
    def api_requests():
        q = request.args.get("q", "")
        state_filter = request.args.get("state", "")
        return jsonify(service.get_requests(query=q, state_filter=state_filter))

    @app.post("/api/replies")
    def api_read_reply():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        ref = str(payload.get("ref", "")).strip()
        text = str(payload.get("text", ""))
        return jsonify(service.read_reply(ref=ref, text=text))

    @app.post("/api/teach")
    def api_teach():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        kind = str(payload.get("kind", "")).strip()
        phrase = str(payload.get("phrase", "")).strip()
        return jsonify(service.teach_rule(kind=kind, phrase=phrase))

    @app.post("/api/chase")
    def api_chase():
        return jsonify(service.run_chase())

    @app.get("/api/brokers")
    def api_brokers():
        q = request.args.get("q", "")
        status_filter = request.args.get("status", "")
        kind_filter = request.args.get("kind", "")
        limit = int(request.args.get("limit", 100))
        offset = int(request.args.get("offset", 0))
        return jsonify(
            service.get_brokers(
                query=q,
                status_filter=status_filter,
                kind_filter=kind_filter,
                limit=limit,
                offset=offset,
            )
        )

    @app.post("/api/brokers/refresh")
    def api_refresh_brokers():
        return jsonify(service.refresh_brokers())

    @app.post("/api/brokers/add")
    def api_add_broker():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        return jsonify(
            service.add_broker(
                name=str(payload.get("name", "")),
                email_addr=str(payload.get("email", "")),
                website=str(payload.get("website", "")),
            )
        )

    @app.post("/api/brokers/skip")
    def api_skip_brokers():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        if "key" in payload:
            return jsonify(
                service.toggle_skip_broker_key(
                    key=str(payload["key"]),
                    skip=bool(payload.get("skip", True)),
                )
            )
        return jsonify(
            service.skip_brokers(
                text=str(payload.get("text", "")),
                undo=bool(payload.get("undo", False)),
            )
        )

    @app.post("/api/letters/write")
    def api_write_letters():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        return jsonify(
            service.write_letters(
                limit=int(payload.get("limit", 20)),
                match=str(payload.get("match", "")),
                everything=bool(payload.get("everything", False)),
            )
        )

    @app.post("/api/forms/write")
    def api_write_forms():
        payload: dict[str, Any] = request.get_json(silent=True) or {}
        return jsonify(
            service.write_forms(
                limit=int(payload.get("limit", 10)),
                match=str(payload.get("match", "")),
            )
        )

    return app


def main() -> None:
    from waitress import serve

    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    app = create_app(start_scheduler=True)
    logger.info("Starting f-ck_data_brokers web controller on http://%s:%s", host, port)
    serve(app, host=host, port=port, threads=6)


if __name__ == "__main__":
    main()
