"""Comprehensive integration & unit tests for the FDB Docker Web UI & Scheduler."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.config import AppStorage
from app.scheduler import (
    describe_schedule,
    preview_next_runs,
    validate_and_normalize_schedule,
)
from app.server import create_app


def _find_test_upstream() -> Path:
    candidates = [
        Path(os.environ.get("FDB_UPSTREAM_DIR", "")) if os.environ.get("FDB_UPSTREAM_DIR") else None,
        Path(__file__).resolve().parent.parent / "upstream",
    ]
    for c in candidates:
        if c and (c / "fuck_data_brokers.py").is_file():
            return c
    raise RuntimeError("Set FDB_UPSTREAM_DIR to a clone of f-ck_data_brokers before running tests.")


class TestScheduleValidation(unittest.TestCase):
    def test_daily_schedule_and_preview(self):
        cfg = validate_and_normalize_schedule({
            "enabled": True,
            "mode": "daily",
            "time": "08:30",
            "timezone": "America/Chicago",
        })
        self.assertEqual(cfg["time"], "08:30")
        self.assertIn("Every day at 08:30", describe_schedule(cfg))
        upcoming = preview_next_runs(cfg, count=3)
        self.assertEqual(len(upcoming), 3)

    def test_weekly_schedule_validation(self):
        cfg = validate_and_normalize_schedule({
            "enabled": True,
            "mode": "weekly",
            "time": "14:15",
            "days_of_week": ["fri", "mon", "mon"],
            "timezone": "UTC",
        })
        self.assertEqual(cfg["days_of_week"], ["mon", "fri"])
        self.assertIn("Mon, Fri", describe_schedule(cfg))

        with self.assertRaises(Exception):
            validate_and_normalize_schedule({
                "enabled": True,
                "mode": "weekly",
                "time": "09:00",
                "days_of_week": [],
                "timezone": "UTC",
            })

    def test_monthly_interval_and_cron(self):
        m = validate_and_normalize_schedule({
            "enabled": True,
            "mode": "monthly",
            "time": "07:00",
            "day_of_month": 15,
            "timezone": "Europe/London",
        })
        self.assertEqual(len(preview_next_runs(m, count=2)), 2)

        iv = validate_and_normalize_schedule({
            "enabled": True,
            "mode": "interval",
            "interval_hours": 48,
            "timezone": "UTC",
        })
        self.assertIn("Every 2 days", describe_schedule(iv))

        cr = validate_and_normalize_schedule({
            "enabled": True,
            "mode": "cron",
            "cron": "15 10 * * 1,4",
            "timezone": "UTC",
        })
        self.assertEqual(len(preview_next_runs(cr, count=4)), 4)

        with self.assertRaises(Exception):
            validate_and_normalize_schedule({
                "enabled": True,
                "mode": "cron",
                "cron": "invalid cron",
                "timezone": "UTC",
            })


class TestWebAPIAndRunner(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmpdir.name) / "data"
        self.upstream_dir = _find_test_upstream()

        # Clear auth and SMTP env vars during test isolation
        self._old_env = {}
        for key in ("WEB_AUTH_PASS", "WEB_AUTH_USER", "FDB_SMTP_PASS", "FDB_SMTP_HOST", "FDB_HOME"):
            self._old_env[key] = os.environ.pop(key, None)

        self.app = create_app(
            data_dir=self.data_dir,
            upstream_dir=self.upstream_dir,
            start_scheduler=True,
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.app.extensions["fdb_scheduler"].shutdown()
        for key, val in self._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self.tmpdir.cleanup()

    def test_health_and_meta(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"status": "ok"})

        meta = self.client.get("/api/meta").get_json()
        self.assertTrue(len(meta["places"]) >= 10)
        self.assertIn("UTC", meta["timezones"])

        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"f*ck_data_brokers", page.data)

    def test_additional_addresses_round_trip(self):
        profile = {
            "name": "Ada Lovelace", "email": "ada@example.org",
            "email2": "old@example.org,other@example.org", "place": "california",
            "city": "San Francisco", "region": "CA", "country": "USA",
        }
        self.assertEqual(self.client.put("/api/profile", json=profile).status_code, 200)
        saved = self.client.get("/api/dashboard").get_json()["profile"]
        self.assertEqual(saved["email"], profile["email"])
        self.assertEqual(saved["email2"], "old@example.org, other@example.org")
        profile["email2"] = "old@example.org,invalid"
        self.assertEqual(self.client.put("/api/profile", json=profile).status_code, 400)
        self.assertEqual(self.client.get("/api/dashboard").get_json()["profile"], saved)

    def test_full_profile_schedule_brokers_outbox_reply_flow(self):
        # Dashboard starts unconfigured
        dash = self.client.get("/api/dashboard").get_json()
        self.assertFalse(dash["profile_configured"])

        # Reject an empty name (upstream accepts mononyms)
        bad = self.client.put("/api/profile", json={
            "name": "",
            "email": "test.user@example.com",
            "place": "california",
        })
        self.assertEqual(bad.status_code, 400)

        # Save valid profile
        ok = self.client.put("/api/profile", json={
            "name": "Ada Lovelace",
            "email": "ada.lovelace@gmail.com",
            "email2": "ada.old@example.org",
            "city": "San Francisco",
            "region": "CA",
            "country": "USA",
            "place": "california",
        })
        self.assertEqual(ok.status_code, 200)

        dash = self.client.get("/api/dashboard").get_json()
        self.assertTrue(dash["profile_configured"])
        self.assertEqual(dash["detected_smtp_host"], "smtp.gmail.com")
        self.assertEqual(dash["detected_imap_host"], "imap.gmail.com")

        # Configure and enable schedule
        sched_resp = self.client.put("/api/settings/schedule", json={
            "enabled": True,
            "mode": "weekly",
            "time": "10:15",
            "days_of_week": ["mon", "thu"],
            "timezone": "America/Los_Angeles",
        })
        self.assertEqual(sched_resp.status_code, 200)
        sched_data = sched_resp.get_json()
        self.assertTrue(sched_data["schedule_status"]["enabled"])
        self.assertIsNotNone(sched_data["schedule_status"]["next_run_iso"])

        # Configure automation options
        auto_resp = self.client.put("/api/settings/automation", json={
            "limit": 5,
            "send": False,
            "inbox": False,
        })
        self.assertEqual(auto_resp.status_code, 200)

        # Save mail password and verify it is never returned by API
        mail_resp = self.client.put("/api/settings/mail", json={
            "smtp_host": "",
            "smtp_port": 587,
            "smtp_ssl": False,
            "smtp_user": "",
            "imap_host": "",
            "smtp_pass": "super-secret-app-pass",
        })
        self.assertEqual(mail_resp.status_code, 200)
        mail_json = mail_resp.get_json()["mail"]
        self.assertTrue(mail_json["has_smtp_pass"])
        self.assertEqual(mail_json["smtp_pass_source"], "config")
        self.assertNotIn("super-secret-app-pass", json.dumps(mail_json))

        # Add synthetic brokers (avoid hitting live network during unit test)
        add1 = self.client.post("/api/brokers/add", json={
            "name": "Example Data Corp",
            "email": "privacy@example-broker.invalid",
            "website": "https://example-broker.invalid",
        })
        self.assertEqual(add1.status_code, 200)
        add2 = self.client.post("/api/brokers/add", json={
            "name": "SkipMe Marketing LLC",
            "email": "optout@skipme.invalid",
            "website": "https://skipme.invalid",
        })
        self.assertEqual(add2.status_code, 200)
        skip_key = add2.get_json()["key"]

        # Skip second broker by key
        sk = self.client.post("/api/brokers/skip", json={"key": skip_key, "skip": True})
        self.assertEqual(sk.status_code, 200)

        # Draft letters
        wr = self.client.post("/api/letters/write", json={"limit": 10})
        self.assertEqual(wr.status_code, 200)
        self.assertEqual(wr.get_json()["written"], 1)
        ref = wr.get_json()["refs"][0]

        # Inspect outbox and raw send.html
        ob = self.client.get("/api/outbox").get_json()
        self.assertEqual(len(ob["emails"]), 1)
        self.assertEqual(ob["emails"][0]["ref"], ref)

        raw_send = self.client.get("/outbox/send.html")
        self.assertEqual(raw_send.status_code, 200)
        self.assertIn(b"Example Data Corp", raw_send.data)

        # Mark as sent
        ms = self.client.post("/api/outbox/mark-sent", json={"refs": [ref]})
        self.assertEqual(ms.status_code, 200)
        self.assertEqual(ms.get_json()["marked_sent"], [ref])

        # Analyze a broker reply demanding photo ID -> should draft refusal answer!
        rep = self.client.post("/api/replies", json={
            "ref": ref,
            "text": "Please provide a copy of your government-issued photo ID to verify your request.",
        })
        self.assertEqual(rep.status_code, 200)
        rep_json = rep.get_json()
        self.assertEqual(rep_json["kind"], "wants_id")
        self.assertIsNotNone(rep_json["answer"])

        # Verify request list reflects answered state
        reqs = self.client.get("/api/requests").get_json()
        self.assertEqual(reqs["total"], 1)
        self.assertEqual(reqs["requests"][0]["state"], "answered")

    def test_real_subprocess_auto_run_without_sending(self):
        # Set up profile first
        self.client.put("/api/profile", json={
            "name": "Grace Hopper",
            "email": "grace.hopper@example.com",
            "city": "New York",
            "region": "NY",
            "country": "USA",
            "place": "us_other",
        })

        # Trigger real subprocess `fuck_data_brokers.py auto --limit 3` (no --send, no --inbox)
        # Note: if offline, fuck_data_brokers.py seamlessly falls back to bundled brokers.json!
        resp = self.client.post("/api/runs/now", json={"limit": 3, "send": False, "inbox": False})
        self.assertEqual(resp.status_code, 202)
        run_id = resp.get_json()["run"]["id"]

        # Wait up to 30 seconds for background subprocess to finish
        deadline = time.time() + 30
        final_run = None
        while time.time() < deadline:
            runs_data = self.client.get("/api/runs").get_json()
            for r in runs_data["runs"]:
                if r["id"] == run_id and r["status"] != "running":
                    final_run = r
                    break
            if final_run:
                break
            time.sleep(0.25)

        self.assertIsNotNone(final_run, "Background auto run did not finish in time")
        self.assertEqual(final_run["status"], "success", f"Run failed: {final_run['output']}")
        self.assertEqual(final_run["exit_code"], 0)
        self.assertEqual(final_run["summary"].get("letters_written"), 3)
        self.assertGreaterEqual(final_run["summary"].get("waiting_to_send", 0), 3)

    def test_optional_basic_auth_protection(self):
        os.environ["WEB_AUTH_USER"] = "tester"
        os.environ["WEB_AUTH_PASS"] = "s3cr3t!"

        # /health stays open for Docker HEALTHCHECK
        self.assertEqual(self.client.get("/health").status_code, 200)

        # UI and API require Basic Auth
        self.assertEqual(self.client.get("/").status_code, 401)
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)

        creds = base64.b64encode(b"tester:s3cr3t!").decode("ascii")
        ok = self.client.get("/api/dashboard", headers={"Authorization": f"Basic {creds}"})
        self.assertEqual(ok.status_code, 200)

    def test_env_smtp_pass_overrides_config(self):
        os.environ["FDB_SMTP_PASS"] = "from-environment"
        dash = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dash["config"]["mail"]["smtp_pass_source"], "env")
        self.assertTrue(dash["config"]["mail"]["has_smtp_pass"])

    def test_scheduled_job_execution_and_teach_chase(self):
        # Set up profile and trigger scheduled job directly
        self.client.put("/api/profile", json={
            "name": "Alan Turing",
            "email": "alan.turing@example.com",
            "city": "London",
            "region": "",
            "country": "UK",
            "place": "uk",
        })
        self.client.put("/api/settings/automation", json={"limit": 2, "send": False, "inbox": False})

        sched = self.app.extensions["fdb_scheduler"]
        sched._run_scheduled_job()

        runs = self.client.get("/api/runs").get_json()["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["trigger"], "scheduled")
        self.assertEqual(runs[0]["status"], "success")
        self.assertEqual(runs[0]["summary"].get("letters_written"), 2)

        # Teach a custom classification phrase
        teach_resp = self.client.post("/api/teach", json={
            "kind": "done",
            "phrase": "all records purged from our database",
        })
        self.assertEqual(teach_resp.status_code, 200)
        self.assertEqual(teach_resp.get_json()["rules_you_taught"], 1)

        # Run chase endpoint
        chase_resp = self.client.post("/api/chase")
        self.assertEqual(chase_resp.status_code, 200)
        self.assertIn("reminders", chase_resp.get_json())
        self.assertIn("complaints", chase_resp.get_json())


if __name__ == "__main__":
    unittest.main()
