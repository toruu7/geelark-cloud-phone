/* Pages: Feed, Trials, Warmup, Personas, Handoff, QA targets (the remaining Google Sheet tabs). */
(function () {
  "use strict";
  var h = GL.h;
  function bt(label, cls, fn) {
    return h("button", { type: "button", class: "btn " + (cls || ""), onclick: function (e) {
      GL.busy(e.currentTarget, fn).catch(function (er) { GL.toast(er.message || String(er), "bad"); });
    } }, label);
  }
  function refreshLookups() { return GL.loadLookups().catch(function () {}); }

  function secretColumn(key, label, help) {
    return {
      key: key, label: label, help: help, w: "145px",
      render: function (r, td, t) {
        var has = !!r[key];
        var inp = h("input", {
          type: "password", "aria-label": label, autocomplete: "new-password",
          placeholder: has ? "(saved — type to replace)" : "(none)", value: "",
          onchange: function () {
            if (!inp.value) return;
            t.save(r, td.closest("tr"), { key: key, label: label }, inp, inp.value);
            inp.value = ""; inp.placeholder = "(saved — type to replace)";
          },
          onkeydown: function (e) { if (e.key === "Enter") { e.preventDefault(); inp.blur(); } }
        });
        return inp;
      }
    };
  }

  function safeHttpUrl(u) {
    var s = String(u || "").trim();
    return /^https?:\/\/\S+$/i.test(s) ? s : "";
  }

  // ---- Feed (video pool for the randomised daily plan) --------------------------------------------------------------------
  GL.pages.feed = function (box) {
    var tbl = GL.EditableTable({
      name: "feed", addLabel: "Add a video", addDefaults: { enabled: true }, canMove: true,
      emptyTitle: "The Feed pool is empty",
      emptyText: "Add YouTube video links here for the randomised daily plan. Leave Phone blank so any phone can watch it, or pick a phone / group.",
      rowLabel: function (r) { return (r.phone || "all phones") + (r.video_link ? ", " + r.video_link.slice(0, 40) : ""); },
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = included in the randomised daily plan." },
        { key: "phone", label: "Phone or group", type: "text", list: "dl-targets", placeholder: "(all phones)", help: "Optional phone (P01) or group (Watch 1). Leave blank so every enabled phone can draw from this link.", w: "135px" },
        { key: "video_link", label: "Video link", type: "area", placeholder: "https://www.youtube.com/watch?v=...", help: "YouTube video URL.", w: "300px" },
        { key: "note", label: "Note", type: "area", placeholder: "topic or campaign note", help: "Optional note.", w: "220px" }
      ]
    });

    function flow(run) {
      return GL.previewFlow({
        title: run ? "Queue randomised Feed plan and start now" : "Queue randomised Feed plan",
        okText: run ? "Queue and start now" : "Queue this plan",
        intro: "Built from enabled Feed links, persona search keywords, and the Randomised daily plan probabilities in Settings.",
        dry: function () { return GL.action("queue_feed", { dry_run: true }); },
        real: function () { return GL.action("queue_feed", run ? { run: true } : {}); }
      });
    }

    box.append(
      GL.pageHead("Feed", "Video pool for the randomised daily watch and browse plan."),
      h("div", { class: "strip" }, "Turn ", h("b", { text: "Use randomised Feed plan instead of fixed Routine" }), " on in ",
        h("a", { href: "#/settings", text: "Settings" }),
        " to build each day's sessions automatically from these videos (avoiding recent repeats per phone), or preview and queue a plan below at any time."),
      h("div", { class: "toolbar" },
        bt("Preview randomised plan", "", function () {
          return GL.previewFlow({ title: "Preview of today's randomised plan", intro: "Nothing is queued by a preview.", dry: function () { return GL.action("queue_feed", { dry_run: true }); } });
        }),
        bt("Queue randomised plan", "primary", function () { return flow(false); }),
        bt("Queue and start now", "", function () { return flow(true); })),
      tbl.el
    );
    tbl.reload();
  };

  // ---- Trials (free-trial tracker & standard offer-page checks) -----------------------------------------------------------
  GL.pages.trials = function (box) {
    var tbl;
    function setStatus(row, st) {
      return GL.api("PUT", "/api/table/trials/" + row.id, { status: st }).then(function () { return tbl.reload(); });
    }
    tbl = GL.EditableTable({
      name: "trials", addLabel: "Add a trial row", addDefaults: { enabled: true, expires_in_days: "14" },
      emptyTitle: "No trial rows yet",
      emptyText: "Click Add a trial row to track trial dates, accounts, and standard offer-page checks.",
      rowLabel: function (r) { return (r.phone || "new row") + (r.app ? ", " + r.app : ""); },
      rowClass: function (r) { return r.status === "error" || r.status === "failed" ? "row-bad" : r.status === "expired" ? "row-warn" : ""; },
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = eligible when queueing enabled trial rows." },
        { key: "phone", label: "Phone", type: "text", list: "dl-phones", placeholder: "P01", help: "Single phone label.", w: "95px" },
        { key: "app", label: "App / service", type: "text", placeholder: "e.g. Zoho CRM", help: "Name of the app or service.", w: "140px" },
        { key: "offer_url", label: "Offer URL", type: "area", placeholder: "https://...", help: "Direct landing or offer URL.", w: "220px" },
        { key: "account_email", label: "Account email", type: "text", placeholder: "email@example.com", help: "Email used for this trial.", w: "180px" },
        secretColumn("password", "Password", "Stored on the server and masked in the browser."),
        { key: "otp_inbox", label: "OTP inbox", type: "text", placeholder: "mail.tm or note", help: "Where verification codes arrive.", w: "130px" },
        { key: "success_text", label: "Confirm text", type: "text", placeholder: "optional text on screen", help: "Optional text the runner confirms on the landing page.", w: "150px" },
        { key: "expires_in_days", label: "Days", type: "text", placeholder: "14", help: "Trial length in days (used to stamp expires_at).", w: "65px" },
        { key: "status", label: "Status", w: "130px", sys: true, help: "Current state of this trial row.",
          render: function (r) { return h("div", null, GL.badge(r.status, "Not queued"), r.note ? h("div", { class: "small muted", style: { marginTop: "4px", maxWidth: "24ch" }, text: r.note }) : null); } },
        { key: "claimed_at", label: "Claimed", type: "readonly", help: "Date the check succeeded.", w: "100px" },
        { key: "expires_at", label: "Expires", type: "readonly", help: "Calculated trial expiry date.", w: "100px" },
        { key: "evidence", label: "Evidence", type: "readonly", help: "Screenshot or runner output.", w: "160px" },
        { key: "note", label: "Note", type: "area", help: "Notes for this trial.", w: "160px" },
        { key: "batch", label: "Batch", type: "readonly", help: "Queue batch name.", w: "130px" }
      ],
      rowActions: [
        { label: "Clear", title: "Clear status so this row can be queued again", show: function (r) { return ["error", "failed", "skipped"].indexOf(String(r.status || "").toLowerCase()) >= 0; }, run: function (r) { return setStatus(r, ""); } },
        { label: "Cancel", title: "Mark this trial cancelled", show: function (r) { return ["active", "claimed"].indexOf(String(r.status || "").toLowerCase()) >= 0; }, run: function (r) { return setStatus(r, "cancelled"); } }
      ]
    });

    function flow(run) {
      return GL.previewFlow({
        title: run ? "Queue enabled trials and start now" : "Queue enabled trials",
        okText: run ? "Queue and start now" : "Queue these rows",
        intro: "Queues standard Chrome open & confirm-text checks for enabled rows. For flows gated by a human check + disposable OTP, use Handoff.",
        dry: function () { return GL.action("queue_trials", { dry_run: true, force: true }); },
        real: function () { return GL.action("queue_trials", { force: true, run: !!run }); }
      }).then(function () { return tbl.reload(); });
    }

    box.append(
      GL.pageHead("Trials", "Track trial offers, expiry dates, and standard landing-page verification flows."),
      h("div", { class: "strip" }, "Passwords are stored on the server and never sent back to the browser. For weekly affiliate checks that need a human check and a disposable ", h("span", { class: "mono", text: "mail.tm" }), " inbox, use ", h("a", { href: "#/handoff", text: "Handoff" }), "."),
      h("div", { class: "toolbar" },
        bt("Preview queue", "", function () { return GL.previewFlow({ title: "Preview of enabled Trials rows", intro: "Nothing is queued by a preview.", dry: function () { return GL.action("queue_trials", { dry_run: true, force: true }); } }); }),
        bt("Queue enabled rows", "primary", function () { return flow(false); }),
        bt("Queue and start now", "", function () { return flow(true); })),
      tbl.el
    );
    tbl.reload();
  };

  // ---- Warmup (GeeLark OpenAPI native RPA warmup launcher & tracker) ------------------------------------------------------
  GL.pages.warmup = function (box) {
    var summaryStrip = h("div", { class: "tiles" });
    var cfg = GL.state.config || {};
    var tbl;

    function updateSummary() {
      GL.clear(summaryStrip);
      var rows = tbl.rows || [];
      var on = rows.filter(function (r) { return r.enabled; }).length;
      var done = rows.filter(function (r) { return String(r.status || "").toLowerCase() === "completed"; }).length;
      var running = rows.filter(function (r) { var s = String(r.status || "").toLowerCase(); return s === "waiting" || s === "in progress"; }).length;
      var failed = rows.filter(function (r) { var s = String(r.status || "").toLowerCase(); return s.indexOf("fail") === 0 || s.indexOf("error") === 0; }).length;
      var totalSec = 0; rows.forEach(function (r) { totalSec += Number(r.duration_s) || 0; });
      function tile(l, n, cls, sub) { return h("div", { class: "tile " + (cls || "") }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: l }), h("div", { class: "h", text: sub })); }
      summaryStrip.append(
        tile("Enabled rows", on, "", "of " + rows.length + " phone(s)"),
        tile("Completed", done, done ? "ok" : "", "finished warmup"),
        tile("Waiting / running", running, running ? "info" : "", "in GeeLark RPA"),
        tile("Failed", failed, failed ? "bad" : "", "check status column"),
        tile("Total minutes", Math.round(totalSec / 6) / 10, "", "RPA task runtime")
      );
    }

    tbl = GL.EditableTable({
      name: "warmup", addLabel: "Add a row", addDefaults: { enabled: true, videos_or_min: "5" },
      emptyTitle: "No warmup rows yet",
      emptyText: "Click Sync from Phones above to load every phone and its active persona keywords in one click.",
      rowLabel: function (r) { return r.phone || "new row"; },
      onLoaded: updateSummary, afterSave: updateSummary,
      rowClass: function (r) { var s = String(r.status || "").toLowerCase(); return (s.indexOf("fail") === 0 || s.indexOf("error") === 0) ? "row-bad" : ""; },
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = schedule a warmup task for this phone when Start warmup is clicked." },
        { key: "phone", label: "Phone", type: "text", list: "dl-phones", placeholder: "P01", help: "Phone label.", w: "80px" },
        { key: "phone_id", label: "Phone ID", type: "text", placeholder: "GeeLark ID", help: "GeeLark cloud phone profile ID.", w: "160px" },
        { key: "persona_channel", label: "Persona / channel", type: "text", list: "dl-accounts", placeholder: "(active)", help: "Persona whose keywords are loaded.", w: "180px" },
        { key: "videos_or_min", label: "Videos / min", type: "text", placeholder: "5", help: "Number of videos to browse (YouTube) or minutes (TikTok).", w: "95px" },
        { key: "keywords", label: "Search keywords", type: "area", placeholder: "keyword 1, keyword 2, keyword 3", help: "Comma-separated warmup keywords.", w: "250px" },
        { key: "scheduled_time", label: "Scheduled", type: "readonly", help: "Staggered local start time.", w: "95px" },
        { key: "status", label: "Status", w: "145px", sys: true, help: "GeeLark RPA task status.",
          render: function (r) { return r.status ? GL.badge(r.status) : h("span", { class: "muted small", text: "Idle" }); } },
        { key: "duration_s", label: "Seconds", type: "readonly", help: "Task runtime reported by GeeLark.", w: "80px" },
        { key: "phone_state", label: "Phone state", type: "readonly", help: "Cloud phone power state (Shut down / Started).", w: "115px" },
        { key: "youtube_shot", label: "Proof", w: "115px", sys: true, help: "Result screenshot captured by GeeLark RPA.",
          render: function (r) {
            var u = safeHttpUrl(r.youtube_shot) || safeHttpUrl(r.links);
            return u ? h("a", { href: u, target: "_blank", rel: "noopener noreferrer", text: "View screenshot" }) : h("span", { class: "muted small", text: r.links || "" });
          } },
        { key: "task_id", label: "Task ID", type: "readonly", help: "GeeLark RPA task ID.", w: "160px" }
      ]
    });

    var modeSel = h("select", { "aria-label": "Persona keywords mode" },
      (GL.lookups.warmup_modes || ["Active on Phone", "Rotate Created", "Slot 1 - Main", "Slot 2 - Business", "Slot 3 - AI & Tech", "Slot 4 - Fitness & Lifestyle"]).map(function (m) {
        return h("option", { value: m, text: m });
      }));
    var platSel = h("select", { "aria-label": "Warmup platform", style: { minWidth: "120px" } },
      ["YouTube", "TikTok"].map(function (p) { return h("option", { value: p, text: p }); }));

    GL.get("/api/settings").then(function (d) {
      (d.rows || []).forEach(function (r) {
        if (r.key === "warmup_persona_mode" && r.value) modeSel.value = r.value;
        if (r.key === "warmup_platform" && r.value) platSel.value = r.value;
      });
    }, function () {});

    modeSel.addEventListener("change", function () { GL.api("PUT", "/api/settings", { warmup_persona_mode: modeSel.value }).catch(function () {}); });
    platSel.addEventListener("change", function () { GL.api("PUT", "/api/settings", { warmup_platform: platSel.value }).catch(function () {}); });

    function syncPhones() {
      return GL.action("warmup_sync_phones", { persona_mode: modeSel.value }).then(function (r) {
        GL.toast("Synced phones (" + (r.added || 0) + " added, " + (r.updated || 0) + " updated).", "ok");
        return tbl.reload();
      });
    }
    function startWarmup() {
      return GL.confirm({
        title: "Start " + platSel.value + " warmup?",
        text: "Schedules native GeeLark RPA warmup tasks with staggered start times across all enabled rows. Cloud phones boot automatically inside GeeLark and bill per minute.",
        okText: "Start warmup"
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("warmup_start", { platform: platSel.value, persona_mode: modeSel.value }).then(function (r) {
          if (!r.ok) { GL.toast(GL.explain(r.error, r) + (r.detail ? " " + r.detail : ""), "bad"); return; }
          GL.toast("Scheduled " + r.scheduled + " warmup task(s)" + (r.failed ? " (" + r.failed + " error)" : "") + ".", "ok");
          return tbl.reload();
        });
      });
    }
    function refreshStatus() {
      return GL.action("warmup_refresh", {}).then(function (r) {
        if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
        GL.toast("Refreshed " + (r.updated || 0) + " task(s): " + (r.done || 0) + " completed, " + (r.running || 0) + " active.", "ok");
        return tbl.reload();
      });
    }
    function cancelWarmup() {
      return GL.confirm({
        title: "Cancel active warmups and stop phones?",
        text: "Cancels waiting/running GeeLark warmup tasks and sends a power-off stop command to all listed cloud phones.",
        okText: "Cancel & stop phones", danger: true
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("warmup_cancel", {}).then(function (r) {
          if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
          GL.toast("Cancelled " + (r.cancelled || 0) + " task(s) and stopped phones.", "ok");
          return tbl.reload();
        });
      });
    }

    box.appendChild(GL.pageHead("Warmup", "Launch and monitor native GeeLark RPA warmup tasks across your phones and personas."));
    if (!cfg.geelark_token) {
      box.appendChild(h("div", { class: "banner warn" }, h("span", null, h("b", { text: "GEELARK_API_TOKEN is not set on the server. " }), "You can edit rows and sync keywords from Phones & Personas now; set GEELARK_API_TOKEN on the server to launch or refresh live GeeLark RPA tasks.")));
    }
    box.append(
      summaryStrip,
      h("div", { class: "toolbar" },
        platSel, modeSel,
        bt("Sync from Phones", "", syncPhones),
        bt("Start warmup", "primary", startWarmup),
        bt("Refresh status", "", refreshStatus),
        bt("Cancel active & stop phones", "", cancelWarmup)),
      tbl.el
    );
    tbl.reload();
    var timer = setInterval(function () {
      if (document.visibilityState !== "visible" || document.querySelector("dialog[open]")) return;
      var activeEl = document.activeElement;
      if (activeEl && tbl.el.contains(activeEl) && /^(INPUT|TEXTAREA|SELECT)$/.test(activeEl.tagName)) return;
      var anyActive = (tbl.rows || []).some(function (r) { var s = String(r.status || "").toLowerCase(); return s === "waiting" || s === "in progress"; });
      if (anyActive) tbl.reload();
    }, 20000);
    return function () { clearInterval(timer); };
  };

  // ---- Personas (80-persona rollout & topic matrix: P01-P20 x 4 Slots) ----------------------------------------------------
  GL.pages.personas = function (box) {
    var tilesBox = h("div", { class: "tiles" });
    var q = "", slotFilter = "";
    var tbl;

    function applyFilter() {
      if (!tbl || !tbl.el) return;
      var trs = tbl.el.querySelectorAll("tbody tr");
      (tbl.rows || []).forEach(function (r, idx) {
        var tr = trs[idx]; if (!tr) return;
        var okSlot = !slotFilter || String(r.slot || "").toLowerCase().indexOf(slotFilter.toLowerCase()) === 0;
        var hay = [r.phone, r.slot, r.wave, r.region, r.channel_name, r.handle, r.warmup_keywords, r.notes].join(" ").toLowerCase();
        var okQ = !q || hay.indexOf(q) >= 0;
        tr.classList.toggle("hidden", !(okSlot && okQ));
      });
    }

    function updateTiles() {
      GL.clear(tilesBox);
      var rows = tbl.rows || [];
      function countSlot(prefix) {
        var all = rows.filter(function (r) { return String(r.slot || "").toLowerCase().indexOf(prefix) === 0; });
        var cr = all.filter(function (r) { return r.created; }).length;
        return cr + "/" + (all.length || 20);
      }
      var totalCreated = rows.filter(function (r) { return r.created; }).length;
      var active = rows.filter(function (r) { return r.created && r.active_on_phone; }).length;
      function tile(l, n, cls, sub) { return h("div", { class: "tile " + (cls || "") }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: l }), h("div", { class: "h", text: sub })); }
      tilesBox.append(
        tile("Total created", totalCreated + "/" + (rows.length || 80), totalCreated ? "ok" : "", "live YouTube channels"),
        tile("Slot 1 (Main)", countSlot("slot 1"), "", "primary channels"),
        tile("Slot 2 (Business)", countSlot("slot 2"), "", "Wave 1 sub-channels"),
        tile("Slot 3 (AI & Tech)", countSlot("slot 3"), "", "Wave 2 sub-channels"),
        tile("Slot 4 (Fitness)", countSlot("slot 4"), "", "Wave 3 sub-channels"),
        tile("Active on phones", active, active ? "info" : "", "currently selected")
      );
      applyFilter();
    }

    tbl = GL.EditableTable({
      name: "personas", addLabel: "Add a persona", addDefaults: { created: false, active_on_phone: false, slot: "Slot 2 - Business" },
      emptyTitle: "No personas yet",
      emptyText: "Import your Personas tab or click Add a persona to define channel slots, @handles and warmup keywords per phone.",
      rowLabel: function (r) { return (r.phone || "new") + " " + (r.channel_name || r.slot || ""); },
      onLoaded: updateTiles,
      afterSave: function () { updateTiles(); refreshLookups(); },
      afterStructure: function () { updateTiles(); refreshLookups(); },
      columns: [
        { key: "created", label: "Created", type: "bool", help: "Ticked = this YouTube channel has been created on the phone." },
        { key: "active_on_phone", label: "Active", type: "bool", help: "Ticked = currently selected inside the YouTube app on this phone (updated automatically when tasks report active_account)." },
        { key: "phone", label: "Phone", type: "text", list: "dl-phones", placeholder: "P01", help: "Phone label (P01-P20).", w: "80px" },
        { key: "slot", label: "Slot", type: "text", list: "dl-slots", placeholder: "Slot 2 - Business", help: "Persona slot name (used in Account pickers across Routine, Manual and Videos).", w: "165px" },
        { key: "wave", label: "Wave", type: "text", placeholder: "Wave 1", help: "Rollout wave.", w: "130px" },
        { key: "region", label: "Region", type: "text", placeholder: "USA", help: "Proxy / persona region.", w: "105px" },
        { key: "channel_name", label: "Channel name", type: "text", placeholder: "Alex River", help: "Exact YouTube channel display name.", w: "165px" },
        { key: "handle", label: "@handle", type: "text", placeholder: "@alexriver_notes", help: "YouTube @handle.", w: "165px" },
        { key: "warmup_keywords", label: "Warmup keywords", type: "area", placeholder: "topic 1, topic 2, topic 3", help: "Comma-separated YouTube search keywords for this persona.", w: "240px" },
        { key: "avatar_idea", label: "Avatar", type: "area", placeholder: "profile-pictures/...", help: "Avatar path or description.", w: "190px" },
        { key: "notes", label: "Notes", type: "area", help: "Status or rollout notes.", w: "200px" }
      ]
    });

    var search = h("input", { type: "search", "aria-label": "Search personas", placeholder: "Filter phone, channel, @handle, keyword...",
      oninput: function () { q = search.value.trim().toLowerCase(); applyFilter(); } });
    var slotSel = h("select", { "aria-label": "Filter by slot", onchange: function () { slotFilter = slotSel.value; applyFilter(); } },
      h("option", { value: "", text: "All slots" }),
      ["Slot 1", "Slot 2", "Slot 3", "Slot 4"].map(function (s) { return h("option", { value: s, text: s }); }));

    box.append(
      GL.pageHead("Personas", "YouTube main and sub-channel matrix across P01 to P20 (4 slots per phone)."),
      h("div", { class: "strip" }, "Assign any channel name, @handle, or slot (such as ", h("b", { text: "Slot 2 - Business" }), ") in the ",
        h("b", { text: "Account" }), " column on ", h("a", { href: "#/routine", text: "Routine" }), ", ",
        h("a", { href: "#/manual", text: "Manual" }), " or ", h("a", { href: "#/videos", text: "Videos" }),
        ". If another channel is active on that phone, the runner switches to the right channel before performing the task."),
      tilesBox,
      h("div", { class: "toolbar" }, search, slotSel),
      tbl.el
    );
    tbl.reload();
  };

  // ---- Handoff (human-in-the-loop weekly QA checklist + disposable mail.tm OTP) -------------------------------------------
  GL.pages.handoff = function (box) {
    var tbl = GL.EditableTable({
      name: "handoff", addLabel: "Add a handoff item", addDefaults: { done: false },
      emptyTitle: "Nothing waiting in Handoff",
      emptyText: "Click Queue weekly QA check above to rotate the next affiliate target in, or add a manual to-do row.",
      rowLabel: function (r) { return (r.phone || "handoff") + (r.channel ? " (" + r.channel + ")" : ""); },
      afterSave: function (r, col) { if (col.key === "done") tbl.reload(); },
      columns: [
        { key: "done", label: "Done", type: "bool", help: "Tick when finished (stamps Done at automatically). Use Complete & stop to also power off the cloud phone." },
        { key: "phone", label: "Phone", type: "text", list: "dl-phones", placeholder: "P01", help: "Phone used for this check.", w: "80px" },
        { key: "channel", label: "Channel / persona", type: "text", list: "dl-accounts", placeholder: "Slot 2 - Business", help: "YouTube channel or persona to use.", w: "175px" },
        { key: "video_link", label: "Video link", type: "area", placeholder: "https://www.youtube.com/watch?v=...", help: "YouTube video containing the description link.", w: "220px" },
        { key: "what_to_do", label: "What to do", type: "area", placeholder: "Checklist instructions...", help: "Step-by-step instructions for the operator.", w: "310px" },
        { key: "assigned_to", label: "Assigned to", type: "text", placeholder: "operator", help: "Who owns this check.", w: "110px" },
        { key: "qa_status", label: "QA status", type: "readonly", help: "Latest Prep phone / Fetch OTP status.", w: "175px" },
        { key: "temp_email", label: "Temp email", type: "text", placeholder: "(created by Prep phone)", help: "Disposable mail.tm address for trial sign-up.", w: "200px" },
        secretColumn("temp_password", "Inbox password", "Disposable mail.tm inbox password (stored on the server for Fetch OTP)."),
        { key: "otp_or_link", label: "OTP / link", type: "readonly", help: "Verification code or confirmation link fetched from mail.tm.", w: "210px" },
        { key: "done_at", label: "Done at", type: "readonly", help: "Stamped automatically when Done is ticked.", w: "125px" },
        { key: "notes", label: "Notes", type: "area", help: "Operator notes.", w: "180px" }
      ],
      rowActions: [
        {
          label: "Prep phone", kind: "primary",
          title: "Create a disposable mail.tm inbox and queue the phone to open this YouTube video",
          show: function (r) { return !r.done; },
          run: function (r) {
            return GL.action("handoff_prep", { id: r.id }).then(function (res) {
              if (!res.ok) { GL.toast(res.error || "Could not prepare inbox.", "bad"); return tbl.reload(); }
              GL.toast("Inbox ready: " + res.temp_email, "ok");
              return tbl.reload();
            });
          }
        },
        {
          label: "Fetch OTP",
          title: "Check the disposable mail.tm inbox for the latest verification code or link",
          show: function (r) { return !r.done && !!r.temp_email; },
          run: function (r) {
            return GL.action("handoff_otp", { id: r.id }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res) + (res.detail ? " " + res.detail : ""), "bad"); return tbl.reload(); }
              GL.toast(res.found ? res.otp_or_link : "No verification email yet — try again in 10 seconds.", res.found ? "ok" : "");
              return tbl.reload();
            });
          }
        },
        {
          label: "Complete & stop",
          title: "Mark done, stamp Done at, and stop the cloud phone if GEELARK_API_TOKEN is set",
          show: function (r) { return !r.done; },
          run: function (r) {
            return GL.action("handoff_complete", { id: r.id }).then(function (res) {
              GL.toast(res.stopped ? "Marked done and cloud phone stopped." : "Marked done.", "ok");
              return tbl.reload();
            });
          }
        }
      ]
    });

    function queueQa() {
      return GL.action("queue_weekly_qa", {}).then(function (r) {
        if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
        GL.toast("Queued " + (r.queued || 0) + " weekly QA check(s).", "ok");
        return tbl.reload();
      });
    }

    box.append(
      GL.pageHead("Handoff", "Human-in-the-loop affiliate QA checks and manual operator tasks."),
      h("div", { class: "strip" }, h("b", { text: "3-step QA flow: " }),
        "1) Click ", h("b", { text: "Prep phone" }), " to create a fresh ", h("span", { class: "mono", text: "mail.tm" }), " email and queue YouTube open. ",
        "2) In the GeeLark phone window, tap the description link, complete any human verification & sign up using ", h("b", { text: "Temp email" }), ". ",
        "3) Click ", h("b", { text: "Fetch OTP" }), " to grab the verification code/link, then click ", h("b", { text: "Complete & stop" }), "."),
      h("div", { class: "toolbar" },
        bt("Queue weekly QA check", "primary", queueQa),
        bt("Refresh", "", function () { return tbl.reload(); }),
        h("a", { href: "#/qa_targets", class: "btn", text: "Edit QA targets" })),
      tbl.el
    );
    tbl.reload();
  };

  // ---- QA targets (7-day affiliate link rotation pool) --------------------------------------------------------------------
  GL.pages.qa_targets = function (box) {
    var tbl = GL.EditableTable({
      name: "qa_targets", addLabel: "Add a QA target", addDefaults: { enabled: true, link_num: "#1", preferred_slot: "Slot 2 - Business", times_tested: "0" }, canMove: true,
      emptyTitle: "No QA targets yet",
      emptyText: "Add affiliate videos and their description link numbers (#1, #2...) to rotate weekly into Handoff.",
      rowLabel: function (r) { return (r.service || "target") + (r.link_num ? " " + r.link_num : ""); },
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = included in the 7-day weekly QA rotation." },
        { key: "service", label: "Service", type: "text", placeholder: "Zoho CRM", help: "Product or campaign name.", w: "145px" },
        { key: "video_link", label: "Video link", type: "area", placeholder: "https://www.youtube.com/watch?v=...", help: "YouTube video URL.", w: "260px" },
        { key: "link_num", label: "Link #", type: "text", placeholder: "#1", help: "Which link in the video description (#1 = first link).", w: "75px" },
        { key: "affiliate_url", label: "Affiliate URL", type: "area", placeholder: "https://geni.us/...", help: "Expected affiliate redirect link for operator reference.", w: "200px" },
        { key: "preferred_slot", label: "Preferred slot", type: "text", list: "dl-slots", placeholder: "Slot 2 - Business", help: "Persona slot preferred when picking a phone for this check.", w: "165px" },
        { key: "last_queued_at", label: "Last queued", type: "readonly", help: "Date this target was last rotated into Handoff.", w: "105px" },
        { key: "last_phone", label: "Last phone", type: "readonly", help: "Phone used last time (next rotation picks a different phone).", w: "95px" },
        { key: "times_tested", label: "Tested", type: "readonly", help: "How many times this target has been queued.", w: "75px" }
      ]
    });

    function rotateNow() {
      return GL.action("queue_weekly_qa", {}).then(function (r) {
        if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
        GL.toast("Rotated " + (r.queued || 0) + " QA target(s) into Handoff.", "ok");
        return tbl.reload();
      });
    }

    box.append(
      GL.pageHead("QA targets", "Affiliate video links rotated into Handoff every 7 days."),
      h("div", { class: "strip" }, "The least-recently-tested enabled row is picked automatically every 7 days (when ",
        h("b", { text: "weekly_qa_handoff" }), " is on in ", h("a", { href: "#/settings", text: "Settings" }),
        ") and assigned to a different ready phone than ", h("b", { text: "Last phone" }), "."),
      h("div", { class: "toolbar" },
        bt("Queue next target into Handoff", "primary", rotateNow),
        h("a", { href: "#/handoff", class: "btn", text: "Open Handoff" })),
      tbl.el
    );
    tbl.reload();
  };
})();
