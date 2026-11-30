(() => {
  "use strict";

  const state = {
    meta: null,
    dashboard: null,
    activeTab: "overview",
    outboxSubtab: "emails",
    schedMode: "weekly",
    brokerOffset: 0,
    brokerLimit: 50,
    pollTimer: null,
    wasRunning: false,
    cachedRequests: [],
  };

  const TAB_TITLES = {
    overview: ["Overview", "Status of your privacy requests, schedule, and recent script runs."],
    schedule: ["Schedule & Run", "Configure when fuck_data_brokers.py runs automatically or trigger a manual run."],
    setup: ["Profile & Mail", "Enter your personal details and optional SMTP/IMAP credentials."],
    outbox: ["Outbox & Forms", "Review drafted letters, send them, or fill out broker web forms."],
    replies: ["Replies & Brokers", "Paste broker email replies and search or filter the broker registry."],
    requests: ["Requests & Logs", "Track every deletion request, regulator complaint, and script run log."],
  };

  // ---------------------------------------------------------------- helpers

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url, allowMailto = false) {
    const u = String(url || "").trim();
    if (/^https?:\/\//i.test(u)) return u;
    if (allowMailto && /^mailto:/i.test(u)) return u;
    return "";
  }

  function linkifyText(text) {
    const escaped = esc(text);
    return escaped.replace(
      /(https?:\/\/[^\s<]+)/g,
      '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
    );
  }

  function formatUnix(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return d.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatDateOnly(ts) {
    if (!ts) return "—";
    return new Date(ts * 1000).toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  }

  function toast(message, kind = "") {
    const wrap = $("toasts");
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = message;
    wrap.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4200);
  }

  async function api(path, options = {}) {
    const opts = { ...options };
    opts.headers = { Accept: "application/json", ...(options.headers || {}) };
    if (opts.body && typeof opts.body === "object") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = {};
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  async function copyText(text, btn) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      if (btn) {
        const orig = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => (btn.textContent = orig), 1400);
      } else {
        toast("Copied to clipboard.", "ok");
      }
    } catch (_) {
      toast("Clipboard copy blocked by browser.", "err");
    }
  }

  // ---------------------------------------------------------------- tabs

  function switchTab(tab) {
    if (!TAB_TITLES[tab]) return;
    state.activeTab = tab;

    document.querySelectorAll("#main-nav .nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === "tab-" + tab);
    });

    const [title, subtitle] = TAB_TITLES[tab];
    $("page-title").textContent = title;
    $("page-subtitle").textContent = subtitle;
    updateSetupBanner();

    if (tab === "outbox") loadOutbox();
    if (tab === "replies") loadBrokers();
    if (tab === "requests") {
      loadRequests();
      loadRuns();
    }
    if (tab === "schedule") updateSchedulePreview();
  }

  // ---------------------------------------------------------------- init & metadata

  async function loadMeta() {
    const meta = await api("/api/meta");
    state.meta = meta;
    $("meta-version").textContent = "script v" + meta.version;

    // Populate places dropdown
    const placeSel = $("prof-place");
    placeSel.innerHTML = meta.places
      .map((p) => `<option value="${esc(p.key)}">${esc(p.label)}</option>`)
      .join("");

    // Populate timezones dropdown
    const tzSel = $("sched-tz");
    tzSel.innerHTML = meta.timezones
      .map((tz) => `<option value="${esc(tz)}">${esc(tz)}</option>`)
      .join("");

    // Populate teach kinds
    const teachSel = $("teach-kind");
    teachSel.innerHTML = Object.entries(meta.reply_kinds)
      .map(([k, v]) => `<option value="${esc(k)}">${esc(k)} — ${esc(v.slice(0, 68))}</option>`)
      .join("");
  }

  function renderPlaceLawInfo() {
    if (!state.meta) return;
    const key = $("prof-place").value;
    const p = state.meta.places.find((item) => item.key === key);
    const box = $("place-law-info");
    if (!p) {
      box.innerHTML = "";
      return;
    }
    let html = `<strong>Law quoted:</strong> ${esc(p.law_name)}<br><strong>Response deadline:</strong> ${p.deadline_days} days`;
    if (p.regulator) {
      html += `<br><strong>Regulator:</strong> ${esc(p.regulator)}`;
    }
    if (p.key === "california") {
      html += `<br><br><strong>California tip:</strong> ${linkifyText(state.meta.drop_tip)}`;
    }
    box.innerHTML = html;
  }

  // ---------------------------------------------------------------- dashboard

  async function refreshDashboard(hydrateForms = false) {
    const data = await api("/api/dashboard");
    state.dashboard = data;
    renderDashboard(data, hydrateForms);

    const running = Boolean(data.run_status && data.run_status.is_running);
    $("running-banner").classList.toggle("hidden", !running);
    if (running) {
      $("running-banner-text").textContent =
        `Running fuck_data_brokers.py (${data.run_status.active_trigger || "manual"}) — please wait...`;
      startPolling();
    } else {
      if (state.wasRunning) {
        toast("Script run finished.", "ok");
        if (state.activeTab === "outbox") loadOutbox();
        if (state.activeTab === "requests") {
          loadRequests();
          loadRuns();
        }
        if (state.activeTab === "replies") loadBrokers();
      }
      stopPolling();
    }
    state.wasRunning = running;
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(() => {
      refreshDashboard(false).catch(() => {});
    }, 2200);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function updateSetupBanner() {
    const configured = Boolean(state.dashboard && state.dashboard.profile_configured);
    $("setup-needed-banner").classList.toggle("hidden", configured || state.activeTab === "setup");
  }

  function renderDashboard(data, hydrateForms) {
    const stats = data.stats;
    const sched = data.schedule_status;
    const cfg = data.config;

    // Banners & sidebar pills
    updateSetupBanner();
    $("nav-setup-pill").classList.toggle("hidden", data.profile_configured);

    const schedPill = $("nav-sched-pill");
    schedPill.textContent = sched.enabled ? "On" : "Off";
    schedPill.classList.toggle("on", sched.enabled);

    const sideStatus = $("sidebar-sched-status");
    sideStatus.classList.toggle("active", sched.enabled);
    $("sidebar-sched-text").textContent = sched.enabled
      ? `Next: ${sched.next_run_formatted || "Scheduled"}`
      : "Schedule paused";

    const outboxTotal = stats.waiting_to_send + stats.forms_waiting;
    const obPill = $("nav-outbox-pill");
    obPill.textContent = String(outboxTotal);
    obPill.classList.toggle("hidden", outboxTotal === 0);

    const compPill = $("nav-complaints-pill");
    compPill.textContent = String(stats.complaints_ready);
    compPill.classList.toggle("hidden", stats.complaints_ready === 0);

    // Overview Hero
    $("ov-sched-desc").textContent = sched.description;
    $("ov-next-run").textContent = sched.enabled && sched.next_run_formatted
      ? `Next scheduled run: ${sched.next_run_formatted} (batch limit: ${cfg.automation.limit}, send: ${cfg.automation.send ? "yes" : "no"}, inbox: ${cfg.automation.inbox ? "yes" : "no"})`
      : "Automatic runs are currently paused. Enable a schedule in Schedule & Run or click Run Routine Now.";

    // KPI Cards
    $("st-brokers").textContent = String(stats.brokers_known);
    $("st-brokers-sub").textContent = `${stats.brokers_with_email} email · ${stats.brokers_form_only} form-only`;

    const doneCount = (stats.by_state.done || 0) + (stats.by_state.no_record || 0);
    $("st-requests").textContent = String(stats.requests_total);
    $("st-done-sub").textContent = `${doneCount} deleted / no record`;

    $("st-unsent").textContent = String(stats.waiting_to_send);
    $("st-forms").textContent = String(stats.forms_waiting);
    $("st-overdue").textContent = String(stats.overdue);
    $("st-complaints-sub").textContent = `${stats.complaints_ready} ready to complain`;

    // State breakdown
    const breakdown = $("ov-state-breakdown");
    const entries = Object.entries(stats.by_state || {});
    if (entries.length === 0) {
      breakdown.innerHTML = '<p class="muted">No requests yet. Configure your profile and run the script.</p>';
    } else {
      breakdown.innerHTML = entries
        .map(([k, count]) => {
          const label = (state.meta && state.meta.state_words[k]) || k;
          return `<div class="breakdown-row">
            <span><span class="badge ${esc(k)}">${esc(label)}</span></span>
            <strong>${count}</strong>
          </div>`;
        })
        .join("");
    }

    // Recent runs
    const runsEl = $("ov-recent-runs");
    if (!data.recent_runs || data.recent_runs.length === 0) {
      runsEl.innerHTML = '<p class="muted">No runs recorded yet.</p>';
    } else {
      runsEl.innerHTML = data.recent_runs.slice(0, 5).map((r) => {
        const s = r.summary || {};
        const detail = r.status === "running"
          ? "Running..."
          : s.letters_written !== undefined
            ? `Letters: ${s.letters_written}, Sent: ${s.sent || 0}, Waiting: ${s.waiting_to_send || 0}`
            : `Exit code ${r.exit_code ?? "—"}`;
        return `<div class="run-mini-item">
          <div>
            <strong>${esc(r.trigger)}</strong> · <span class="muted">${formatUnix(r.started_at)}</span>
            <div class="hint">${esc(detail)}</div>
          </div>
          <span class="badge ${esc(r.status)}">${esc(r.status)}</span>
        </div>`;
      }).join("");
    }

    // More steps
    const moreEl = $("ov-more-steps");
    if (!data.more_steps || data.more_steps.length === 0) {
      moreEl.innerHTML = '<p class="muted">Set up your profile to see official free privacy steps for your region.</p>';
    } else {
      moreEl.innerHTML = data.more_steps
        .map((step) => `<div class="more-step">${linkifyText(step)}</div>`)
        .join("");
    }

    // Complaints card in Requests tab
    renderComplaints(data.complaints || []);

    // Mail auto-detect info & badge
    renderMailStatus(data);

    // Hydrate forms on initial load or explicit refresh
    if (hydrateForms) {
      hydrateAllForms(data);
    }
  }

  function renderMailStatus(data) {
    const mail = data.config.mail;
    const badge = $("mail-pass-badge");
    const clearBtn = $("btn-clear-pass");
    if (mail.smtp_pass_source === "env") {
      badge.textContent = "Using FDB_SMTP_PASS env var";
      badge.className = "badge ok";
      clearBtn.classList.add("hidden");
    } else if (mail.smtp_pass_source === "config") {
      badge.textContent = "App password saved";
      badge.className = "badge ok";
      clearBtn.classList.remove("hidden");
    } else {
      badge.textContent = "No password set";
      badge.className = "badge warn";
      clearBtn.classList.add("hidden");
    }

    const info = $("mail-autodetect-info");
    if (!data.profile) {
      info.innerHTML = "Save your profile email first so we can auto-detect your SMTP/IMAP servers.";
    } else if (data.detected_smtp_host) {
      info.innerHTML = `Auto-detected for <strong>${esc(data.profile.email)}</strong>: SMTP <code>${esc(data.detected_smtp_host)}</code> · IMAP <code>${esc(data.detected_imap_host)}</code>`;
    } else {
      info.innerHTML = `No built-in preset for <strong>${esc(data.profile.email)}</strong>. Expand <em>Custom SMTP / IMAP Server Overrides</em> below to enter your mail server.`;
    }

    const needWarn = (data.config.automation.send || data.config.automation.inbox) && !mail.has_smtp_pass;
    $("auto-mail-warning").classList.toggle("hidden", !needWarn);
  }

  function hydrateAllForms(data) {
    const prof = data.profile || {};
    $("prof-name").value = prof.name || "";
    $("prof-email").value = prof.email || "";
    $("prof-email2").value = prof.email2 || "";
    $("prof-city").value = prof.city || "";
    $("prof-region").value = prof.region || "";
    $("prof-country").value = prof.country || "";
    if (prof.place) {
      $("prof-place").value = prof.place;
    } else {
      $("prof-place").value = "us_other";
    }
    renderPlaceLawInfo();

    const sched = data.config.schedule;
    $("sched-enabled").checked = Boolean(sched.enabled);
    $("sched-enabled-label").textContent = sched.enabled ? "Enabled" : "Disabled";
    setScheduleMode(sched.mode || "weekly", false);
    $("sched-time").value = sched.time || "09:00";
    $("sched-dom").value = sched.day_of_month || 1;
    $("sched-interval").value = sched.interval_hours || 168;
    updateIntervalHuman();
    $("sched-cron").value = sched.cron || "0 9 * * 1";

    const tzSel = $("sched-tz");
    if (sched.timezone && [...tzSel.options].some((o) => o.value === sched.timezone)) {
      tzSel.value = sched.timezone;
    }

    const days = new Set(sched.days_of_week || ["mon"]);
    document.querySelectorAll("#sched-days input[type=checkbox]").forEach((cb) => {
      cb.checked = days.has(cb.value);
    });

    const auto = data.config.automation;
    $("auto-limit").value = auto.limit ?? 20;
    $("auto-send").checked = Boolean(auto.send);
    $("auto-inbox").checked = Boolean(auto.inbox);

    $("manual-limit").value = auto.limit ?? 20;
    $("manual-send").checked = Boolean(auto.send);
    $("manual-inbox").checked = Boolean(auto.inbox);

    const mail = data.config.mail;
    $("mail-smtp-host").value = mail.smtp_host || "";
    $("mail-smtp-port").value = mail.smtp_port || 587;
    $("mail-smtp-ssl").checked = Boolean(mail.smtp_ssl);
    $("mail-smtp-user").value = mail.smtp_user || "";
    $("mail-imap-host").value = mail.imap_host || "";
    $("mail-pass").value = "";
  }

  // ---------------------------------------------------------------- schedule UI

  function setScheduleMode(mode, refreshPreview = true) {
    state.schedMode = mode;
    document.querySelectorAll("#sched-mode-group .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.mode === mode);
    });
    $("field-time").classList.toggle("hidden", mode === "interval" || mode === "cron");
    $("field-days").classList.toggle("hidden", mode !== "weekly");
    $("field-dom").classList.toggle("hidden", mode !== "monthly");
    $("field-interval").classList.toggle("hidden", mode !== "interval");
    $("field-cron").classList.toggle("hidden", mode !== "cron");
    if (refreshPreview) updateSchedulePreview();
  }

  function updateIntervalHuman() {
    const hrs = Number($("sched-interval").value) || 0;
    const el = $("interval-human");
    if (hrs >= 24 && hrs % 24 === 0) {
      const d = hrs / 24;
      el.textContent = `= ${d} day${d === 1 ? "" : "s"}`;
    } else if (hrs > 24) {
      el.textContent = `≈ ${(hrs / 24).toFixed(1)} days`;
    } else {
      el.textContent = `hour${hrs === 1 ? "" : "s"}`;
    }
  }

  function readScheduleForm() {
    const days = [...document.querySelectorAll("#sched-days input[type=checkbox]:checked")].map((cb) => cb.value);
    return {
      enabled: $("sched-enabled").checked,
      mode: state.schedMode,
      time: $("sched-time").value || "09:00",
      days_of_week: days,
      day_of_month: Number($("sched-dom").value || 1),
      interval_hours: Number($("sched-interval").value || 168),
      cron: $("sched-cron").value.trim(),
      timezone: $("sched-tz").value || "UTC",
    };
  }

  let previewDebounce = null;
  function updateSchedulePreview() {
    clearTimeout(previewDebounce);
    previewDebounce = setTimeout(async () => {
      const list = $("sched-preview-list");
      try {
        const res = await api("/api/settings/schedule/preview", {
          method: "POST",
          body: readScheduleForm(),
        });
        if (!res.upcoming || res.upcoming.length === 0) {
          list.innerHTML = '<li class="muted">No upcoming runs found.</li>';
        } else {
          list.innerHTML = res.upcoming.map((u) => `<li>${esc(u.formatted)}</li>`).join("");
        }
      } catch (err) {
        list.innerHTML = `<li style="color:var(--red)">${esc(err.message)}</li>`;
      }
    }, 180);
  }

  // ---------------------------------------------------------------- outbox & forms

  async function loadOutbox() {
    try {
      const data = await api("/api/outbox");
      $("ob-email-count").textContent = String(data.emails.length);
      $("ob-form-count").textContent = String(data.forms.length);

      const emailList = $("outbox-emails-list");
      if (data.emails.length === 0) {
        emailList.innerHTML = '<div class="card"><p class="muted">No unsent letters waiting right now. Click "Draft 20 More" or run the routine.</p></div>';
      } else {
        emailList.innerHTML = data.emails.map((item, idx) => {
          const mailto = safeUrl(item.mailto, true);
          const gmail = safeUrl(item.gmail_url, false);
          const kindBadge = item.label !== "request"
            ? `<span class="badge warn">${esc(item.label.replace(/[-_]/g, " "))}</span>`
            : `<span class="badge info">first request</span>`;
          return `<div class="letter-card">
            <div class="letter-head">
              <div>
                <div class="letter-title">${esc(item.broker)} ${kindBadge}</div>
                <div class="muted">${esc(item.ref)} · To: <code>${esc(item.to)}</code></div>
              </div>
              <button class="btn btn-secondary btn-sm" data-mark-sent="${esc(item.ref)}">Mark Sent</button>
            </div>
            <div class="letter-actions">
              ${mailto ? `<a class="btn btn-primary btn-sm" href="${esc(mailto)}">Open in Mail App</a>` : ""}
              ${gmail ? `<a class="btn btn-secondary btn-sm" href="${esc(gmail)}" target="_blank" rel="noopener noreferrer">Open in Gmail</a>` : ""}
              <button class="btn btn-ghost btn-sm" data-copy-idx="e-to-${idx}">Copy Address</button>
              <button class="btn btn-ghost btn-sm" data-copy-idx="e-sub-${idx}">Copy Subject</button>
              <button class="btn btn-ghost btn-sm" data-copy-idx="e-body-${idx}">Copy Letter</button>
            </div>
            ${item.mailto_truncated ? '<div class="hint">Note: Letter is long for some mail apps; if it opens empty, use Copy Letter.</div>' : ""}
            <details>
              <summary class="hint" style="cursor:pointer">Preview letter text</summary>
              <pre class="letter-pre">${esc(item.body)}</pre>
            </details>
          </div>`;
        }).join("");

        // Wire copy handlers with exact unescaped data
        data.emails.forEach((item, idx) => {
          const bind = (key, val) => {
            const btn = emailList.querySelector(`[data-copy-idx="${key}"]`);
            if (btn) btn.addEventListener("click", () => copyText(val, btn));
          };
          bind(`e-to-${idx}`, item.to);
          bind(`e-sub-${idx}`, item.subject);
          bind(`e-body-${idx}`, item.body);
        });

        emailList.querySelectorAll("[data-mark-sent]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            try {
              await api("/api/outbox/mark-sent", { method: "POST", body: { refs: [btn.dataset.markSent] } });
              toast(`Marked ${btn.dataset.markSent} as sent.`, "ok");
              await Promise.all([loadOutbox(), refreshDashboard(false)]);
            } catch (err) {
              toast(err.message, "err");
            }
          });
        });
      }

      const formList = $("outbox-forms-list");
      if (data.forms.length === 0) {
        formList.innerHTML = '<div class="card"><p class="muted">No form-only brokers waiting right now.</p></div>';
      } else {
        formList.innerHTML = data.forms.map((item, idx) => {
          const formUrl = safeUrl(item.form_url, false);
          return `<div class="letter-card">
            <div class="letter-head">
              <div>
                <div class="letter-title">${esc(item.broker)}</div>
                <div class="muted">${esc(item.ref)}</div>
              </div>
              <div class="inline-group">
                <button class="btn btn-danger-ghost btn-sm" data-noid="${esc(item.ref)}">Form Demands ID</button>
                <button class="btn btn-secondary btn-sm" data-mark-form-sent="${esc(item.ref)}">Mark Submitted</button>
              </div>
            </div>
            <div class="letter-actions">
              ${formUrl ? `<a class="btn btn-primary btn-sm" href="${esc(formUrl)}" target="_blank" rel="noopener noreferrer">Open Broker Form</a>` : ""}
              <button class="btn btn-ghost btn-sm" data-fcopy="name-${idx}">Copy Name</button>
              <button class="btn btn-ghost btn-sm" data-fcopy="email-${idx}">Copy Email</button>
              ${item.enter.email2 ? `<button class="btn btn-ghost btn-sm" data-fcopy="email2-${idx}">Copy Email 2</button>` : ""}
              ${item.enter.location ? `<button class="btn btn-ghost btn-sm" data-fcopy="loc-${idx}">Copy City/Region</button>` : ""}
              <button class="btn btn-ghost btn-sm" data-fcopy="body-${idx}">Copy Request Text</button>
            </div>
            <pre class="letter-pre">${esc(item.body)}</pre>
          </div>`;
        }).join("");

        data.forms.forEach((item, idx) => {
          const bind = (key, val) => {
            const btn = formList.querySelector(`[data-fcopy="${key}"]`);
            if (btn) btn.addEventListener("click", () => copyText(val, btn));
          };
          bind(`name-${idx}`, item.enter.name);
          bind(`email-${idx}`, item.enter.email);
          bind(`email2-${idx}`, item.enter.email2);
          bind(`loc-${idx}`, item.enter.location);
          bind(`body-${idx}`, item.body);
        });

        formList.querySelectorAll("[data-mark-form-sent]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            try {
              await api("/api/outbox/mark-sent", { method: "POST", body: { refs: [btn.dataset.markFormSent] } });
              toast(`Marked ${btn.dataset.markFormSent} as submitted.`, "ok");
              await Promise.all([loadOutbox(), refreshDashboard(false)]);
            } catch (err) {
              toast(err.message, "err");
            }
          });
        });

        formList.querySelectorAll("[data-noid]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            try {
              const res = await api("/api/outbox/noid", { method: "POST", body: { ref: btn.dataset.noid } });
              toast(`${res.broker}: ${res.meaning}`, "ok");
              await Promise.all([loadOutbox(), refreshDashboard(false)]);
            } catch (err) {
              toast(err.message, "err");
            }
          });
        });
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------------------------------------------------------------- brokers

  async function loadBrokers() {
    try {
      const q = encodeURIComponent($("broker-search").value.trim());
      const status = encodeURIComponent($("broker-status-filter").value);
      const kind = encodeURIComponent($("broker-kind-filter").value);
      const data = await api(`/api/brokers?q=${q}&status=${status}&kind=${kind}&limit=${state.brokerLimit}&offset=${state.brokerOffset}`);
      $("brokers-total").textContent = String(data.total);

      const tbody = $("brokers-tbody");
      if (data.brokers.length === 0) {
        tbody.innerHTML = '<tr><td colspan="5" class="muted center">No brokers match your filter. Click "Refresh Live Registry" to import the broker list.</td></tr>';
      } else {
        tbody.innerHTML = data.brokers.map((b) => {
          const contact = b.email
            ? `<code>${esc(b.email)}</code>`
            : b.rights_url
              ? `<a href="${esc(safeUrl(b.rights_url))}" target="_blank" rel="noopener noreferrer">Web form only</a>`
              : '<span class="muted">—</span>';
          const badgeClass = b.status === "asked" ? "info" : b.status === "skipped" ? "neutral" : "ok";
          const label = b.status === "asked" ? "Already asked" : b.status === "skipped" ? "Skipped" : "Not asked";
          const appTag = b.is_platform ? ' <span class="badge warn">platform</span>' : "";
          return `<tr>
            <td><strong>${esc(b.name)}</strong>${appTag}</td>
            <td>${contact}</td>
            <td class="muted">${esc(b.source)}</td>
            <td><span class="badge ${badgeClass}">${label}</span></td>
            <td class="right">
              <button class="btn btn-ghost btn-sm" data-toggle-skip="${esc(b.key)}" data-skip-next="${b.status !== "skipped"}">
                ${b.status === "skipped" ? "Unskip" : "Skip"}
              </button>
            </td>
          </tr>`;
        }).join("");

        tbody.querySelectorAll("[data-toggle-skip]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const skip = btn.dataset.skipNext === "true";
            try {
              const res = await api("/api/brokers/skip", {
                method: "POST",
                body: { key: btn.dataset.toggleSkip, skip },
              });
              toast(`${res.skipped ? "Skipped" : "Unskipped"} ${res.name}.`, "ok");
              await Promise.all([loadBrokers(), refreshDashboard(false)]);
            } catch (err) {
              toast(err.message, "err");
            }
          });
        });
      }

      const pager = $("brokers-pager");
      const start = data.total === 0 ? 0 : data.offset + 1;
      const end = Math.min(data.total, data.offset + data.brokers.length);
      pager.innerHTML = `
        <span class="muted">Showing ${start}–${end} of ${data.total}</span>
        <div class="inline-group">
          <button class="btn btn-secondary btn-sm" id="pg-prev" ${data.offset === 0 ? "disabled" : ""}>Previous</button>
          <button class="btn btn-secondary btn-sm" id="pg-next" ${end >= data.total ? "disabled" : ""}>Next</button>
        </div>`;
      const prev = $("pg-prev");
      const next = $("pg-next");
      if (prev) prev.addEventListener("click", () => { state.brokerOffset = Math.max(0, state.brokerOffset - state.brokerLimit); loadBrokers(); });
      if (next) next.addEventListener("click", () => { state.brokerOffset += state.brokerLimit; loadBrokers(); });
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------------------------------------------------------------- requests, complaints & runs

  function renderComplaints(complaints) {
    const el = $("complaints-list");
    if (!complaints || complaints.length === 0) {
      el.innerHTML = '<p class="muted">No brokers ready for regulatory complaints right now.</p>';
      return;
    }
    el.innerHTML = complaints.map((c) => `<div class="complaint-item">
      <strong>${esc(c.broker)}</strong> <span class="muted">(${esc(c.ref)})</span> — ${esc(c.why)}.<br>
      <strong>Complain to ${esc(c.regulator)}:</strong> ${linkifyText(c.how)}<br>
      <span class="hint">Include: ${esc(c.include)}</span>
    </div>`).join("");
  }

  async function loadRequests() {
    try {
      const q = encodeURIComponent($("req-search").value.trim());
      const st = encodeURIComponent($("req-state-filter").value);
      const data = await api(`/api/requests?q=${q}&state=${st}`);
      state.cachedRequests = data.requests;
      $("requests-total").textContent = String(data.total);

      const tbody = $("requests-tbody");
      if (data.requests.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" class="muted center">No requests match this filter.</td></tr>';
        return;
      }
      tbody.innerHTML = data.requests.map((r, idx) => {
        const overdueTag = r.overdue ? ' <span class="badge overdue">overdue</span>' : "";
        return `<tr>
          <td><code>${esc(r.ref)}</code></td>
          <td><strong>${esc(r.broker)}</strong><div class="hint">${esc(r.email || "web form")}</div></td>
          <td><span class="badge ${esc(r.state)}">${esc(r.state_label)}</span>${overdueTag}</td>
          <td>${formatDateOnly(r.sent_at)}</td>
          <td>${formatDateOnly(r.due_at)}</td>
          <td class="right"><button class="btn btn-ghost btn-sm" data-open-req="${idx}">Inspect</button></td>
        </tr>`;
      }).join("");

      tbody.querySelectorAll("[data-open-req]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const req = state.cachedRequests[Number(btn.dataset.openReq)];
          if (req) openRequestModal(req);
        });
      });
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function openRequestModal(req) {
    $("modal-title").textContent = `${req.broker} (${req.ref})`;
    const logHtml = (req.log || []).map((line) => `<li><code>${esc(line)}</code></li>`).join("");
    $("modal-body").innerHTML = `
      <p><strong>Status:</strong> <span class="badge ${esc(req.state)}">${esc(req.state_label)}</span> · <strong>Law:</strong> ${esc(req.law)}</p>
      <p><strong>Contact:</strong> ${esc(req.email || req.form_url || "—")}</p>
      <h4>Timeline</h4>
      <ul class="preview-list">${logHtml || "<li class='muted'>No log entries.</li>"}</ul>
      <h4>Subject</h4>
      <p><code>${esc(req.subject)}</code></p>
      <h4>Request Body</h4>
      <pre class="letter-pre">${esc(req.body)}</pre>
    `;
    $("req-modal").classList.remove("hidden");
  }

  async function loadRuns() {
    try {
      const data = await api("/api/runs");
      const wrap = $("runs-history-list");
      if (!data.runs || data.runs.length === 0) {
        wrap.innerHTML = '<p class="muted">No script runs recorded yet.</p>';
        return;
      }
      wrap.innerHTML = data.runs.map((r, idx) => {
        const s = r.summary || {};
        const badges = [];
        if (s.new_brokers !== undefined) badges.push(`New brokers: ${s.new_brokers}`);
        if (s.letters_written !== undefined) badges.push(`Letters: ${s.letters_written}`);
        if (s.sent !== undefined) badges.push(`Sent: ${s.sent}`);
        if (s.reminders_written !== undefined) badges.push(`Reminders: ${s.reminders_written}`);
        if (s.waiting_to_send !== undefined) badges.push(`Waiting: ${s.waiting_to_send}`);
        if (s.forms_waiting !== undefined) badges.push(`Forms: ${s.forms_waiting}`);

        return `<div class="letter-card">
          <div class="letter-head">
            <div>
              <div class="letter-title">
                <span class="badge ${esc(r.status)}">${esc(r.status)}</span>
                <span class="badge neutral">${esc(r.trigger)}</span>
                <code>${esc(r.command)}</code>
              </div>
              <div class="hint">Started ${formatUnix(r.started_at)}${r.duration_sec !== null ? ` · Duration: ${r.duration_sec}s` : ""}${r.exit_code !== null ? ` · Exit: ${r.exit_code}` : ""}</div>
            </div>
          </div>
          ${badges.length ? `<div class="letter-actions">${badges.map((b) => `<span class="badge neutral">${esc(b)}</span>`).join("")}</div>` : ""}
          <details ${idx === 0 ? "open" : ""}>
            <summary class="hint" style="cursor:pointer">Console output</summary>
            <pre class="log-pre">${esc(r.output || "(no output)")}</pre>
          </details>
        </div>`;
      }).join("");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // ---------------------------------------------------------------- actions & form handlers

  async function triggerAutoRun(overrides = null) {
    try {
      const body = overrides || {};
      await api("/api/runs/now", { method: "POST", body });
      toast("Started fuck_data_brokers.py auto in background.", "ok");
      await refreshDashboard(false);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function wireEvents() {
    // Sidebar nav
    document.querySelectorAll("#main-nav .nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Cross-links
    document.addEventListener("click", (e) => {
      const goto = e.target.closest("[data-goto]");
      if (goto) {
        e.preventDefault();
        switchTab(goto.dataset.goto);
      }
    });

    // Topbar actions
    $("btn-refresh-all").addEventListener("click", async () => {
      await refreshDashboard(true);
      if (state.activeTab === "outbox") await loadOutbox();
      if (state.activeTab === "replies") await loadBrokers();
      if (state.activeTab === "requests") await Promise.all([loadRequests(), loadRuns()]);
      toast("Refreshed.", "ok");
    });

    $("btn-quick-run").addEventListener("click", () => triggerAutoRun());
    $("btn-ov-run").addEventListener("click", () => triggerAutoRun());

    // Modal close
    $("modal-close").addEventListener("click", () => $("req-modal").classList.add("hidden"));
    $("req-modal").addEventListener("click", (e) => {
      if (e.target.id === "req-modal") $("req-modal").classList.add("hidden");
    });

    // Schedule controls
    $("sched-enabled").addEventListener("change", () => {
      $("sched-enabled-label").textContent = $("sched-enabled").checked ? "Enabled" : "Disabled";
    });
    document.querySelectorAll("#sched-mode-group .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => setScheduleMode(btn.dataset.mode, true));
    });
    $("sched-interval").addEventListener("input", () => {
      updateIntervalHuman();
      updateSchedulePreview();
    });
    ["sched-time", "sched-dom", "sched-cron", "sched-tz"].forEach((id) => {
      $(id).addEventListener("change", updateSchedulePreview);
      $(id).addEventListener("input", updateSchedulePreview);
    });
    document.querySelectorAll("#sched-days input[type=checkbox]").forEach((cb) => {
      cb.addEventListener("change", updateSchedulePreview);
    });

    $("btn-detect-tz").addEventListener("click", () => {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      const sel = $("sched-tz");
      if (tz && [...sel.options].some((o) => o.value === tz)) {
        sel.value = tz;
        updateSchedulePreview();
        toast(`Selected timezone ${tz}.`, "ok");
      } else {
        toast(`Browser timezone (${tz || "unknown"}) not in list.`, "err");
      }
    });

    $("schedule-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/settings/schedule", { method: "PUT", body: readScheduleForm() });
        toast(res.message || "Schedule saved.", "ok");
        await refreshDashboard(false);
        updateSchedulePreview();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("automation-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/settings/automation", {
          method: "PUT",
          body: {
            limit: Number($("auto-limit").value || 20),
            send: $("auto-send").checked,
            inbox: $("auto-inbox").checked,
          },
        });
        toast(res.message || "Automation options saved.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("manual-run-form").addEventListener("submit", (e) => {
      e.preventDefault();
      triggerAutoRun({
        limit: Number($("manual-limit").value || 20),
        send: $("manual-send").checked,
        inbox: $("manual-inbox").checked,
      });
    });

    $("btn-manual-inbox-only").addEventListener("click", async () => {
      try {
        await api("/api/actions/check-inbox", { method: "POST" });
        toast("Checking inbox in background.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("btn-manual-send-only").addEventListener("click", async () => {
      try {
        const limit = Number($("manual-limit").value || 20);
        await api("/api/actions/send-queued", { method: "POST", body: { limit } });
        toast("Sending queued letters in background.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Profile form
    $("prof-place").addEventListener("change", renderPlaceLawInfo);
    $("profile-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/profile", {
          method: "PUT",
          body: {
            name: $("prof-name").value,
            email: $("prof-email").value,
            email2: $("prof-email2").value,
            city: $("prof-city").value,
            region: $("prof-region").value,
            country: $("prof-country").value,
            place: $("prof-place").value,
          },
        });
        toast("Profile saved.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Mail form
    $("mail-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const payload = {
          smtp_host: $("mail-smtp-host").value,
          smtp_port: $("mail-smtp-port").value,
          smtp_ssl: $("mail-smtp-ssl").checked,
          smtp_user: $("mail-smtp-user").value,
          imap_host: $("mail-imap-host").value,
        };
        const pass = $("mail-pass").value;
        if (pass) payload.smtp_pass = pass;
        await api("/api/settings/mail", { method: "PUT", body: payload });
        $("mail-pass").value = "";
        toast("Mail settings saved.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("btn-clear-pass").addEventListener("click", async () => {
      try {
        await api("/api/settings/mail", {
          method: "PUT",
          body: {
            smtp_host: $("mail-smtp-host").value,
            smtp_port: $("mail-smtp-port").value,
            smtp_ssl: $("mail-smtp-ssl").checked,
            smtp_user: $("mail-smtp-user").value,
            imap_host: $("mail-imap-host").value,
            clear_smtp_pass: true,
          },
        });
        toast("Saved app password cleared.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    async function runMailTest(protocol) {
      const box = $("mail-test-result");
      box.className = "test-result";
      box.textContent = `Testing ${protocol.toUpperCase()} connection...`;
      box.classList.remove("hidden");
      try {
        const res = await api("/api/settings/mail/test", { method: "POST", body: { protocol } });
        box.className = "test-result ok";
        box.textContent = res.message;
      } catch (err) {
        box.className = "test-result err";
        box.textContent = err.message;
      }
    }

    $("btn-test-smtp").addEventListener("click", () => runMailTest("smtp"));
    $("btn-test-imap").addEventListener("click", () => runMailTest("imap"));

    // Outbox subtabs & actions
    document.querySelectorAll("#outbox-subtabs .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.outboxSubtab = btn.dataset.subtab;
        document.querySelectorAll("#outbox-subtabs .seg-btn").forEach((b) =>
          b.classList.toggle("active", b === btn)
        );
        $("outbox-emails-panel").classList.toggle("hidden", state.outboxSubtab !== "emails");
        $("outbox-forms-panel").classList.toggle("hidden", state.outboxSubtab !== "forms");
      });
    });

    $("btn-write-more-letters").addEventListener("click", async () => {
      try {
        const res = await api("/api/letters/write", { method: "POST", body: { limit: 20 } });
        toast(`Drafted ${res.written} new letter(s).`, "ok");
        await Promise.all([loadOutbox(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("btn-write-more-forms").addEventListener("click", async () => {
      try {
        const res = await api("/api/forms/write", { method: "POST", body: { limit: 10 } });
        toast(`Prepared ${res.written} form sheet(s).`, "ok");
        await Promise.all([loadOutbox(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("btn-mark-all-sent").addEventListener("click", async () => {
      try {
        const res = await api("/api/outbox/mark-sent", { method: "POST", body: { refs: ["all"] } });
        toast(`Marked ${res.marked_sent.length} letter(s) as sent.`, "ok");
        await Promise.all([loadOutbox(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("btn-ob-send-smtp").addEventListener("click", async () => {
      try {
        const limit = (state.dashboard && state.dashboard.config.automation.limit) || 20;
        await api("/api/actions/send-queued", { method: "POST", body: { limit } });
        toast("Sending queued letters via SMTP...", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Replies & Teach
    $("btn-reply-check-inbox").addEventListener("click", async () => {
      try {
        await api("/api/actions/check-inbox", { method: "POST" });
        toast("Checking inbox in background.", "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("reply-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/replies", {
          method: "POST",
          body: { ref: $("reply-ref").value, text: $("reply-text").value },
        });
        const box = $("reply-result");
        box.classList.remove("hidden");
        let html = `<strong>${esc(res.broker)}</strong> <span class="badge ${esc(res.kind)}">${esc(res.kind)}</span><p>${linkifyText(res.meaning)}</p>`;
        if (res.answer) {
          html += `<h4>Drafted Follow-Up Answer (added to Outbox)</h4><pre class="letter-pre">${esc(res.answer.body)}</pre>`;
        }
        box.innerHTML = html;
        $("teach-box").classList.toggle("hidden", res.kind !== "unclear");
        toast(`Classified reply from ${res.broker} as "${res.kind}".`, "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("teach-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/teach", {
          method: "POST",
          body: { kind: $("teach-kind").value, phrase: $("teach-phrase").value },
        });
        toast(`Rule learned! Total taught: ${res.rules_you_taught}. Click Classify again to re-read.`, "ok");
        $("teach-phrase").value = "";
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Brokers
    $("btn-refresh-brokers").addEventListener("click", async () => {
      try {
        const res = await api("/api/brokers/refresh", { method: "POST" });
        toast(`Loaded ${res.in_registry} brokers (${res.new} new) from ${res.from}.`, "ok");
        await Promise.all([loadBrokers(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("add-broker-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/brokers/add", {
          method: "POST",
          body: { name: $("ab-name").value, email: $("ab-email").value, website: $("ab-site").value },
        });
        toast(`Added ${res.broker.name}.`, "ok");
        $("ab-name").value = "";
        $("ab-email").value = "";
        $("ab-site").value = "";
        await Promise.all([loadBrokers(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    $("targeted-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/letters/write", {
          method: "POST",
          body: {
            match: $("target-match").value.trim(),
            limit: Number($("target-limit").value || 20),
          },
        });
        toast(`Drafted ${res.written} matching letter(s).`, "ok");
        await refreshDashboard(false);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    async function bulkSkip(undo) {
      const text = $("target-match").value.trim();
      if (!text) {
        toast("Enter text to match broker names first.", "err");
        return;
      }
      try {
        const res = await api("/api/brokers/skip", { method: "POST", body: { text, undo } });
        toast(`${undo ? "Unskipped" : "Skipped"} ${res.brokers.length} matching broker(s).`, "ok");
        await Promise.all([loadBrokers(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    }

    $("btn-bulk-skip").addEventListener("click", () => bulkSkip(false));
    $("btn-bulk-unskip").addEventListener("click", () => bulkSkip(true));

    let brokerSearchTimer = null;
    $("broker-search").addEventListener("input", () => {
      clearTimeout(brokerSearchTimer);
      brokerSearchTimer = setTimeout(() => {
        state.brokerOffset = 0;
        loadBrokers();
      }, 220);
    });
    $("broker-status-filter").addEventListener("change", () => { state.brokerOffset = 0; loadBrokers(); });
    $("broker-kind-filter").addEventListener("change", () => { state.brokerOffset = 0; loadBrokers(); });

    // Requests & Chase
    $("btn-run-chase").addEventListener("click", async () => {
      try {
        const res = await api("/api/chase", { method: "POST" });
        toast(`Chase complete: ${res.reminders.length} reminder(s) written, ${res.complaints.length} complaint(s) ready.`, "ok");
        await Promise.all([loadRequests(), refreshDashboard(false)]);
      } catch (err) {
        toast(err.message, "err");
      }
    });

    let reqSearchTimer = null;
    $("req-search").addEventListener("input", () => {
      clearTimeout(reqSearchTimer);
      reqSearchTimer = setTimeout(loadRequests, 200);
    });
    $("req-state-filter").addEventListener("change", loadRequests);
    $("btn-reload-runs").addEventListener("click", loadRuns);
  }

  async function boot() {
    wireEvents();
    try {
      await loadMeta();
      await refreshDashboard(true);
    } catch (err) {
      toast("Failed to load controller: " + err.message, "err");
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
