# FU_Data_Brokers

[![Build and Publish Docker Image](https://github.com/jsanderstechnologies/FU_Data_Brokers/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/jsanderstechnologies/FU_Data_Brokers/actions/workflows/docker-publish.yml)
[![CI](https://github.com/jsanderstechnologies/FU_Data_Brokers/actions/workflows/ci.yml/badge.svg)](https://github.com/jsanderstechnologies/FU_Data_Brokers/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Container Registry](https://img.shields.io/badge/GHCR-ghcr.io%2Fjsanderstechnologies%2Ffu__data__brokers-2496ED?logo=docker&logoColor=white)](https://github.com/jsanderstechnologies/FU_Data_Brokers/pkgs/container/fu_data_brokers)

A self-hosted Docker container with a web interface and built-in scheduler for running **[f\*ck_data_brokers.py](https://github.com/gary23w/f-ck_data_brokers)** automatically on your own schedule.

Everything runs locally on your own server, NAS, Raspberry Pi, or workstation — your personal details, request history, and optional mail credentials stay strictly on your local Docker volume and are never uploaded to any third-party service.

---

## Contributors & Attribution

See [CONTRIBUTORS.md](CONTRIBUTORS.md) for the full list of project contributors:

| Contributor | Role |
|---|---|
| **[@jsanderstechnologies](https://github.com/jsanderstechnologies)** | Project Creator & Maintainer |
| **[Garrett Stimpson](https://garrettstimpson.ca) ([@gary23w](https://github.com/gary23w))** | Original Author of [`f*ck_data_brokers.py`](https://github.com/gary23w/f-ck_data_brokers) |
| **Antigravity** | AI Development Assistant (Google DeepMind) — Docker container, web UI, scheduler, tests, and CI/CD workflows |
| **Gemini 4 Neon** | AI Model (Google DeepMind) — Architecture, code generation, testing, and documentation |

### Upstream Credits

This project is a Dockerized web wrapper and scheduler built around the original open-source script **`f*ck_data_brokers.py`**:

- **Original Script Author**: **[Garrett Stimpson](https://garrettstimpson.ca)** ([@gary23w](https://github.com/gary23w))
- **Original Repository**: **[gary23w/f-ck_data_brokers](https://github.com/gary23w/f-ck_data_brokers)** (MIT License)
- **Managed Service Option**: If you prefer a fully managed "set it and forget it" service instead of self-hosting, check out Garrett's service at **[Agent Garrett](https://agent.garrettstimpson.ca/remove)**.
- **Public Data Broker Registries**: The underlying broker registry data bundled and fetched by `f*ck_data_brokers.py` comes from official public government records:
  - [California Privacy Protection Agency (CPPA) Data Broker Registry](https://cppa.ca.gov/data_broker_registry/)
  - [Oregon Division of Financial Regulation Data Broker Registry](https://dfr.oregon.gov/business/licensing/data-broker-registry)
  - [Texas Secretary of State Data Broker Registry](https://www.sos.state.tx.us/statdoc/data-brokers.shtml)

If you find this tool useful, please consider starring the [original upstream repository](https://github.com/gary23w/f-ck_data_brokers) as well!

---

## About the Project

Data brokers buy, aggregate, and resell personal data — names, addresses, phone numbers, relatives, and browsing profiles — often without your knowledge. Over 700 companies have registered with US state governments admitting that selling personal data is their business.

`f*ck_data_brokers.py` turns that public registry into automated legal deletion and opt-out letters tailored to the privacy law where you live (CCPA, US state privacy laws, PIPEDA, Quebec Law 25, GDPR, UK GDPR, LGPD, Australian Privacy Act, Swiss FADP, Mexico LFPDPPP, South Africa POPIA, Japan APPI, and more).

**FU_Data_Brokers** wraps `f*ck_data_brokers.py` inside a lightweight multi-architecture Docker container (`linux/amd64` and `linux/arm64`) and adds:

- **Web-Based Profile & Mail Setup**: Configure your full legal name, email address(es), city/region, jurisdiction, and optional SMTP/IMAP app password from your browser without touching the CLI or editing JSON files.
- **Flexible Built-in Scheduler**: Run `fuck_data_brokers.py auto` on a **Daily**, **Weekly** (choose specific weekdays), **Monthly**, **Interval** (every *N* hours/days), or **Custom 5-field Cron** schedule in any IANA timezone — complete with a live preview of the next 5 upcoming runs.
- **Full Automation Control**: Toggle batch size (`--limit`), automatic SMTP sending (`--send`), and read-only IMAP reply checking (`--inbox`), or trigger on-demand runs anytime.
- **Interactive Outbox & Web Forms Manager**:
  - Review drafted deletion letters, open them directly in your mail app or Gmail, copy fields with one click, mark them sent, or dispatch them via SMTP.
  - Handle form-only brokers directly from the UI — including one-click **"Form Demands ID (`noid`)"** escalation when a broker refuses to process a request without a photo ID.
- **Reply Analyzer & Broker Directory**:
  - Paste broker replies to classify excuses, automatically draft legal rebuttals or final notices, and teach new classification phrases.
  - Search all 700+ brokers and platforms, skip/unskip specific companies before letters are drafted, add custom brokers, and refresh the live registry.
- **Request Tracking, Escalations & Console Logs**: Track every request's timeline, generate overdue reminders (`chase`), view regulator complaint instructions, and inspect full stdout/stderr logs from every scheduled or manual run.

### What This Tool Will Never Do

Inherited directly from `f*ck_data_brokers.py`:

- Never requests or sends your street address, birthday, phone number, or government ID.
- Never clicks links inside broker emails.
- Never attempts to bypass CAPTCHAs.
- Never sends duplicate requests to the same broker.
- Never uploads your profile or state anywhere outside your container volume.

---

## Requirements

- [Docker Engine](https://docs.docker.com/engine/install/) and [Docker Compose v2](https://docs.docker.com/compose/install/) (`docker compose`)
- An email address (a dedicated free Gmail, Outlook, Yahoo, or iCloud mailbox is recommended so broker replies stay out of your primary inbox)

---

## Installation with Docker Compose

Pre-built multi-architecture images (`linux/amd64` and `linux/arm64`) are automatically built and published to GitHub Container Registry:

```
ghcr.io/jsanderstechnologies/fu_data_brokers:latest
```

### Option 1: Quick Install from GHCR (Recommended — No Clone Needed)

Create a directory for the stack, download `docker-compose.yml` and `.env.example`, and start the container:

```bash
mkdir -p fu-data-brokers && cd fu-data-brokers
curl -fsSLO https://raw.githubusercontent.com/jsanderstechnologies/FU_Data_Brokers/main/docker-compose.yml
curl -fsSLO https://raw.githubusercontent.com/jsanderstechnologies/FU_Data_Brokers/main/.env.example
cp .env.example .env
```

*(Optional)* Edit `.env` to set your timezone (`TZ`), host port (`PORT`), network binding (`BIND_HOST`), or optional web UI password (`WEB_AUTH_PASS`).

Start the container:

```bash
docker compose up -d
```

Open the web interface in your browser:

```
http://127.0.0.1:8080
```

### Option 2: Clone Repository & Build Locally

If you prefer to inspect the source code and build the image yourself:

```bash
git clone https://github.com/jsanderstechnologies/FU_Data_Brokers.git
cd FU_Data_Brokers
cp .env.example .env
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

### Option 3: Inline `docker-compose.yml` (Portainer / Dockge / NAS)

You can also paste the compose file directly into Portainer, Dockge, Unraid, or Synology Container Manager:

```yaml
services:
  fu-data-brokers:
    image: ghcr.io/jsanderstechnologies/fu_data_brokers:latest
    container_name: fu-data-brokers
    restart: unless-stopped
    ports:
      - "127.0.0.1:8080:8080" # Change to "8080:8080" for LAN access (enable WEB_AUTH_PASS!)
    environment:
      TZ: "America/Chicago"   # Set to your IANA timezone
      WEB_AUTH_USER: "admin"
      WEB_AUTH_PASS: ""       # Recommended if accessible over LAN
      FDB_SMTP_PASS: ""       # Optional: email App Password (can also be entered in the Web UI)
    volumes:
      - ./data:/data
```

---

## First-Time Setup Guide

Once the container is running at `http://127.0.0.1:8080`:

### 1. Enter Your Profile (`Profile & Mail` tab)

1. Enter your **Full Legal Name** (first and last), **Primary Email Address**, optional **Additional Email Addresses** (comma-separated on current upstream versions, shared with request recipients), and your **City / State / Country**.
2. Select **Where You Live** to choose the privacy law quoted in your deletion letters (the UI shows the exact statute, response deadline, and regulator for your jurisdiction).
3. Click **Save Profile**.

### 2. Optional: Configure Email Credentials (`Profile & Mail` tab)

You have two ways to send letters:

- **Manual Sending (Zero Mail Setup)**: Leave the App Password blank. When the script runs, drafted letters appear in the **Outbox & Forms** tab with one-click *Open in Mail App*, *Open in Gmail*, and copy buttons. Click **Mark Sent** once you've sent them.
- **Automated Sending & Reply Reading (`--send` / `--inbox`)**:
  1. Enable **2-Step Verification** on your email account (a dedicated free mailbox is recommended).
  2. Create an **App Password** in your email provider's security settings:
     - **Gmail**: Google Account -> Security -> 2-Step Verification -> App passwords
     - **Outlook / Hotmail / Live**: Microsoft Account -> Security -> Advanced security options -> App passwords
     - **Yahoo**: Account Security -> Generate app password
     - **iCloud**: Apple Account -> Sign-In and Security -> App-Specific Passwords
     - **Custom provider**: Expand *Custom SMTP / IMAP Server Overrides* to specify your SMTP host, port (`587` STARTTLS or `465` SMTPS), username, and IMAP host.
  3. Enter the App Password in the Web UI (stored locally in `/data/app_config.json` with `0600` permissions and never returned to the browser) **or** pass it via `FDB_SMTP_PASS` in `.env`.
  4. Click **Test SMTP** and **Test IMAP** to verify connectivity before enabling automated runs.

### 3. Configure Your Schedule (`Schedule & Run` tab)

1. Toggle the schedule switch to **Enabled**.
2. Pick your frequency (**Daily**, **Weekly**, **Monthly**, **Interval**, or **Custom Cron**), time of day, and **Timezone** (or click **Use Browser TZ**).
3. Check the **Next 5 Scheduled Runs Preview** and click **Save Schedule**.
4. Under **What Each Scheduled Run Does**, set your batch limit (`--limit`, default `20` letters per run) and choose whether scheduled runs should also pass `--send` and/or `--inbox`, then click **Save Automation Options**.
5. Click **Run Script Now** to test a run immediately and inspect the output in **Requests & Logs**.

---

## Configuration Reference

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `IMAGE_TAG` | `latest` | Docker image tag to pull from GHCR (e.g. `latest` or `1.0.0`). |
| `BIND_HOST` | `127.0.0.1` | Host interface to bind. Set to `0.0.0.0` to expose on your LAN. |
| `PORT` | `8080` | Host port mapped to the container's web interface. |
| `TZ` | `UTC` | Default container and scheduler timezone (IANA format, e.g. `America/New_York`). |
| `WEB_AUTH_USER` | `admin` | Username when HTTP Basic Auth is enabled. |
| `WEB_AUTH_PASS` | *(empty)* | Set a strong password to protect the entire web UI and API with HTTP Basic Auth. `/health` remains accessible for Docker healthchecks. |
| `FDB_SMTP_PASS` | *(empty)* | Optional email App Password. Overrides any password saved in the Web UI and keeps it out of `app_config.json`. |
| `FDB_SMTP_HOST` | *(auto)* | Custom SMTP server hostname (auto-detected for Gmail, Outlook, Yahoo, iCloud). |
| `FDB_SMTP_PORT` | `587` | Custom SMTP port (`465` automatically enables implicit SSL/SMTPS). |
| `FDB_SMTP_SSL` | *(empty)* | Set to `1` to force implicit SSL/SMTPS on any port. |
| `FDB_SMTP_USER` | *(profile email)* | Custom SMTP/IMAP login username if different from your profile email. |
| `FDB_IMAP_HOST` | *(auto)* | Custom IMAP server hostname (defaults to SMTP host with `smtp` -> `imap`). |
| `LOG_LEVEL` | `INFO` | Python log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

### Persistent Data Layout (`/data`)

All container state lives inside the mounted `./data:/data` volume:

```text
data/
├── app_config.json     # Schedule, automation flags, and optional mail settings (chmod 600)
├── runs.json           # Recent scheduled and manual execution history & logs (chmod 600)
└── fdb/                # FDB_HOME managed directly by fuck_data_brokers.py
    ├── state.json      # Your profile, broker list, skip list, and deletion requests (chmod 600)
    └── outbox/
        ├── send.html   # Upstream clickable send page (also served at /outbox/send.html)
        ├── forms.html  # Upstream web-forms helper page (also served at /outbox/forms.html)
        └── *.eml       # Draft email files
```

### Updating the Container

Because GitHub Actions automatically rebuilds the GHCR image weekly with the latest upstream `gary23w/f-ck_data_brokers` script and broker registries, updating is just:

```bash
docker compose pull
docker compose up -d
```

If you built locally from source:

```bash
git pull
docker compose -f docker-compose.yml -f docker-compose.build.yml build --no-cache
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d
```

All your data in `./data` is preserved across updates.

### Security & Privacy Notes

- **Localhost by default**: `docker-compose.yml` binds to `127.0.0.1:8080` so the UI is only reachable from the host machine unless you explicitly change `BIND_HOST=0.0.0.0`.
- **Protect LAN / remote deployments**: If exposing the web UI on your local network or behind a reverse proxy (Caddy, Nginx Proxy Manager, Traefik), set `WEB_AUTH_PASS` in `.env` and terminate TLS/HTTPS at your reverse proxy.
- **Non-root execution**: The container starts briefly to ensure `/data` permissions match, then drops privileges via `gosu` to unprivileged `appuser` (UID `1000`).
- **Password redaction**: Configured SMTP passwords are never returned by any API endpoint and are automatically scrubbed from captured script run logs.

---

## Automated Builds & Repository Workflows

This repository includes two GitHub Actions workflows under `.github/workflows/`:

1. **[CI (`.github/workflows/ci.yml`)](.github/workflows/ci.yml)** — Runs on pull requests and feature branches:
   - Clones `gary23w/f-ck_data_brokers` and runs the Python unit & integration test suite.
   - Verifies frontend JavaScript syntax and validates both Docker Compose files.
   - Builds the Docker image and runs a live container smoke test (`/health`, `/`, `/api/meta`, and non-root UID check).
2. **[Build and Publish Docker Image (`.github/workflows/docker-publish.yml`)](.github/workflows/docker-publish.yml)** — Runs on pushes to `main`, version tags (`v*.*.*`), a weekly Monday `04:00 UTC` schedule (to automatically pull the latest upstream script and broker registries), and manual `workflow_dispatch`:
   - Runs all unit/integration tests and the container smoke test first.
   - Builds and pushes multi-architecture (`linux/amd64`, `linux/arm64`) images to `ghcr.io/jsanderstechnologies/fu_data_brokers`.

### First-Time Repository Maintainer Checklist

After pushing this repository to GitHub for the first time:

1. **Wait for the `Build and Publish Docker Image` workflow** to complete under the **Actions** tab.
2. **Make the GHCR package public** (GitHub defaults new container packages to private even on public repositories):
   - Go to **GitHub Profile -> Packages -> `fu_data_brokers` -> Package settings -> Danger Zone -> Change visibility -> Public**.
   - Once public, anyone can run `docker compose up -d` directly without needing `docker login ghcr.io`.
3. *(Optional)* **Tag versioned releases**:
   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```
   This automatically publishes `:1.0.0`, `:1.0`, `:1`, and `:latest` tags to GHCR.

---

## Local Development & Testing

```bash
git clone https://github.com/jsanderstechnologies/FU_Data_Brokers.git
cd FU_Data_Brokers
git clone --depth 1 https://github.com/gary23w/f-ck_data_brokers.git upstream

python -m venv .venv
# Linux / macOS:
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
DATA_DIR=./data .venv/bin/python -m app.server

# Windows (PowerShell):
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
$env:DATA_DIR = ".\data"; .\.venv\Scripts\python -m app.server
```

---

## License

This project is licensed under the **MIT License** — see [LICENSE](LICENSE) for details.

The underlying script [f\*ck_data_brokers.py](https://github.com/gary23w/f-ck_data_brokers) by **Garrett Stimpson ([@gary23w](https://github.com/gary23w))** is also licensed under the **MIT License**. Data broker registry lists originate from official public government records published by California, Oregon, and Texas and are not covered by the MIT License.
