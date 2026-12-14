/* Pages: Start here, Overview, Phone report, Settings, log tables. */
(function () {
  "use strict";
  var h = GL.h;

  // ---- shared: preview + queue flow, result dialog -------------------------------------------------------------------------
  GL.resultDialog = function (r, title) {
    var kids = [];
    if (r.stage) {
      if (r.ok) {
        kids.push(h("p", null, h("b", { text: r.queued + " task(s) queued and the routine started. " }), "Batch " + r.batch + "."));
        if (r.fire && r.fire.session_url) kids.push(h("p", null, h("a", { href: r.fire.session_url, target: "_blank", rel: "noopener noreferrer", text: "Watch the routine start" })));
      } else if (r.stage === "fire") {
        kids.push(h("div", { class: "banner bad" }, GL.explain((r.fire || {}).error, r.fire)), h("p", { class: "muted", text: "Nothing was queued, so you can try again." }));
      } else {
        kids.push(h("div", { class: "banner bad" }, GL.explain(r.error, r)));
      }
      kids.push(GL.problemList(r.problems));
    } else if (!r.ok) {
      kids.push(h("div", { class: "banner bad" }, GL.explain(r.error, r)));
      if (r.marks) kids.push(GL.marksTable(r.marks));
    } else {
      var res = r.result || {};
      kids.push(h("p", null, h("b", { text: (res.enqueued || 0) + " task(s) queued. " }), res.batch ? "Batch " + res.batch + ". " : "",
        "They run when the routine next runs (use Run now on the Overview page to start it straight away)."));
      kids.push(GL.problemList(res.problems));
      if (r.marks) kids.push(GL.marksTable(r.marks));
    }
    return GL.dialog({ title: title || "Result", body: h("div", null, kids), buttons: [{ label: "Close", kind: "primary", value: true }] });
  };
  GL.marksTable = function (marks) {
    if (!marks || !marks.length) return null;
    var tb = h("tbody");
    marks.forEach(function (m) { tb.appendChild(h("tr", null, h("td", { text: "Row " + m.row }), h("td", null, GL.badge(m.status)), h("td", { text: m.note || "" }))); });
    return h("div", { class: "table-wrap", style: { maxHeight: "34vh" } }, h("table", { class: "t" }, h("thead", null, h("tr", null, ["Row", "Result", "What will happen"].map(function (x) { return h("th", { text: x }); }))), tb));
  };

  // opts: {title, dry: fn->promise, real: fn->promise, okText, intro}
  GL.previewFlow = function (o) {
    return o.dry().then(function (r) {
      var body;
      if (!r.ok) {
        return GL.dialog({ title: o.title, body: h("div", null, h("div", { class: "banner bad", text: GL.explain(r.error, r) })), buttons: [{ label: "Close", value: false }] });
      }
      var res = r.result || {};
      var plan = res.plan;
      var count = r.marks ? r.marks.filter(function (m) { return m.status === "queued"; }).length : (plan ? plan.length : 0);
      body = h("div", null, o.intro ? h("p", { class: "muted", text: o.intro }) : null,
        h("p", null, h("b", { text: plan ? plan.length + " task(s) would be queued." : (count + " row(s) would be queued.") })),
        GL.problemList(res.problems), plan ? GL.planTable(plan) : GL.marksTable(r.marks));
      return GL.dialog({ title: o.title, body: body, buttons: o.real ? [{ label: "Close", value: false }, { label: o.okText || "Queue for real", kind: "primary", value: true }] : [{ label: "Close", kind: "primary", value: false }] }).then(function (yes) {
        if (!yes || !o.real) return;
        return o.real().then(function (rr) { return GL.resultDialog(rr, "Queued"); });
      });
    }).catch(function (e) { GL.toast(e.message, "bad"); });
  };

  // ---- Start here (guide) -------------------------------------------------------------------------------------------------
  GL.pages.start = function (box) {
    var pagesList = [
      ["Overview", "overview", "What happened today: status, tiles, every phone, and the big Pause button.", "Buttons only"],
      ["Phone report", "report", "One line per phone per run: ads skipped, restarts, first problem.", "Read only"],
      ["Handoff", "handoff", "Weekly affiliate QA checklist and human to-dos, with disposable mail.tm inbox & OTP helper.", "You edit"],
      ["Videos", "videos", "Pick a phone, a video and like / comment. Gemini drafts the comment; you approve it.", "You edit"],
      ["Manual", "manual", "Run one task on chosen phones right now, outside the daily routine.", "You edit"],
      ["Warmup", "warmup", "Launch and track native GeeLark RPA warmup sessions across YouTube or TikTok personas.", "You edit"],
      ["Trials", "trials", "Track free-trial checks, dates, statuses and standard offer-page verification flows.", "You edit"],
      ["Routine", "routine", "What every phone does automatically each day (fixed schedule).", "You edit"],
      ["Feed", "feed", "Pool of videos used when the randomised daily plan is enabled in Settings.", "You edit"],
      ["Personas", "personas", "All YouTube main & sub-channels (Slots 1-4) per phone, with rollout wave and keywords.", "You edit"],
      ["QA targets", "qa_targets", "Affiliate video links rotated automatically into Handoff every 7 days.", "You edit"],
      ["Phones", "phones", "The list of phones, their groups and whether each is ready.", "You edit"],
      ["Library", "library", "The catalogue of single tasks that Routine and Manual can use.", "You edit (carefully)"],
      ["Playbooks", "playbooks", "Named lists of tasks that run in order, like a recipe.", "You edit"],
      ["Settings", "settings", "Schedule, spending limits, account safety, randomised plan, warmup and QA settings.", "You edit"],
      ["Tasks", "tasks", "Every task that was queued and how it ended.", "Read only"],
      ["Reports", "reports", "A line for each result and event, with proof and messages.", "Read only"],
      ["Runs", "runs", "One line per run of the robot: totals and notes.", "Read only"],
      ["Costs", "costs", "How many minutes each phone was on, and the cost.", "Read only"]
    ];
    var tb = h("tbody");
    pagesList.forEach(function (p) { tb.appendChild(h("tr", null, h("td", null, h("a", { href: "#/" + p[1], text: p[0] })), h("td", { text: p[2] }), h("td", { class: "nowrap muted", text: p[3] }))); });
    function job(title, steps) { return h("div", { class: "card" }, h("h3", { text: title }), h("ol", null, steps.map(function (s) { return h("li", { text: s }); }))); }
    box.appendChild(h("div", { class: "guide" },
      GL.pageHead("Start here", "A short guide. You do not need to know anything about the old spreadsheet."),
      h("div", { class: "card" }, h("h2", { text: "What this app does" }),
        h("p", { text: "It runs a set of cloud phones (P01 to P20). Each phone is a real Android phone in the cloud with its own Google account. Every day, at a time you choose, the phones open YouTube and do the jobs you set up: watch, browse, check themselves, and, when you ask, like or comment on a video." }),
        h("p", { text: "You tell it what to do on the pages below. A robot then runs the jobs while your own computer is off, and writes everything that happened back here. Open Overview any time to see the result." })),
      h("div", { class: "card" }, h("h2", { text: "Every page" }), h("p", { class: "muted", text: "Use the menu on the left. Click a page name below to open it." }),
        h("div", { class: "table-wrap", style: { maxHeight: "none" } }, h("table", { class: "t" }, h("thead", null, h("tr", null, [h("th", { text: "Page" }), h("th", { text: "What it is" }), h("th", { text: "Can I change it?" })])), tb))),
      h("h2", { text: "Common jobs" }),
      h("div", { class: "cards-grid" },
        job("Like or comment on a video", ["Open Videos and click Add a row.", "Choose the Phone, choose like, comment or like+comment, and paste the Video link.", "For a comment you can leave Comment empty: click Draft comments now and Gemini watches the video and suggests one.", "Read the suggestion and the Check this note. Fix the wording if you like, then click Approve on that row.", "Click Preview queue to see what will happen, then Queue approved rows (or the same with the routine started)."]),
        job("Run one task on chosen phones", ["Open Manual and click Add a row.", "Choose the phone (or a group), and a task or playbook. Type what it needs in Value, such as a video link.", "Tick Queue on the rows you want.", "Click Preview, check the plan, then Queue ticked rows. Use the other button to also start the run now."]),
        job("Check the phones are ready", ["Open Overview and click Check all phones are ready, or open Phones, tick some rows and click Check selected phones.", "Each phone is tested: if it is fine its Ready box becomes ticked, if not a note says what to fix."]),
        job("Change the daily routine", ["Open Routine. Each row is one phone or group doing one task or playbook every day.", "Untick On to pause a row, or add a new row at the bottom.", "Click Preview today's plan to see exactly what would be queued."]),
        job("See what happened", ["Open Overview for the quick picture: tiles, and one line per phone with its first problem.", "Open Phone report for ads skipped and restarts, Tasks or Reports for detail, and Costs for minutes and money."]),
        job("Stop everything now", ["Open Overview and click the big red Pause everything button.", "While paused nothing starts and nothing new is queued. Click Resume when you are ready.", "To also throw away tasks that are waiting, use Cancel waiting tasks on the Tasks page."]),
        job("Add a phone", ["Create the phone in the GeeLark app and sign in its Google account by hand.", "Open Phones, click Add a row, and fill in a label (like P21), the phone ID, a group, and the account name only.", "Tick Ready after Check selected phones says it is fine, then add Routine rows for it."]),
        job("Warm up channels & switch personas", ["Open Personas to view or edit the 4 channel slots per phone (Main, Business, AI & Tech, Fitness).", "In Routine, Manual or Videos, pick a channel name or slot (like Slot 2 - Business) in the Account column; the phone switches automatically if needed.", "Open Warmup, click Sync from Phones to load keywords, and click Start warmup when GEELARK_API_TOKEN is set."]),
        job("Run a weekly affiliate QA check", ["QA targets holds the affiliate video links and rotates one into Handoff every 7 days (or click Queue weekly QA check).", "In Handoff, click Prep phone to create a disposable mail.tm inbox and open the video on YouTube.", "Complete the human check and sign-up in GeeLark, click Fetch OTP to read the code, then click Complete & stop so the cloud phone powers off."])),
      h("div", { class: "card gap-top" }, h("h2", { text: "Good to know" }),
        h("ul", null, [
          "Phones are billed per minute while they are on. The robot switches them off when it finishes.",
          "Spending limits and per-day like and comment limits live in Settings. They protect your money and the accounts, so change them with care.",
          "Never type a password into this app. Phones only list the account name.",
          "Each phone's Chrome browser shows a welcome screen the first time. Accept it once by hand on every phone, or tasks that click links will fail.",
          "A ticked box means on, an empty box means off.",
          "Grey cells are written by the system and cannot be edited. Changes in white cells save by themselves when you leave the cell."
        ].map(function (t) { return h("li", { text: t }); })))));
  };

  // ---- Overview ----------------------------------------------------------------------------------------------------------
  GL.pages.overview = function (box) {
    var holder = h("div"); box.appendChild(holder);
    var timer, dead = false, last = null;

    function tile(label, n, cls, hint) { return h("div", { class: "tile " + (cls || "") }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: label }), h("div", { class: "h", text: hint })); }

    function draw(d) {
      var t = d.tiles || {}, paused = d.status === "Paused";
      var pause = h("button", { type: "button", class: "btn-stop " + (paused ? "resume" : ""), onclick: function (e) {
        GL.busy(e.currentTarget, function () {
          var go = paused ? GL.confirm({ title: "Resume?", text: "Resuming lets the daily routine queue and start phones again (and they bill per minute).", okText: "Resume" }) : Promise.resolve(true);
          return go.then(function (yes) { if (!yes) return; return GL.action("pause", { paused: !paused }).then(function () { GL.toast(paused ? "Resumed." : "Paused. Nothing will start.", "ok"); return load(); }); });
        }).catch(function (er) { GL.toast(er.message, "bad"); });
      } }, paused ? "Resume" : "Pause everything");
      var head = h("div", { class: "card" }, h("div", { class: "row spread" },
        h("div", null, h("div", { class: "row" }, h("h1", { text: "Overview" }), h("span", { class: "pill " + d.status, text: d.status })),
          h("div", { class: "facts" }, h("span", null, "Next run: ", h("b", { text: d.next_run })), h("span", null, "Batch: ", h("b", { text: d.batch })), h("span", null, "Updated: ", h("b", { text: GL.fmtTime(d.updated) })))),
        h("div", { class: "col" }, pause, h("div", { class: "small muted", style: { marginTop: "4px", textAlign: "right" }, text: "Emergency stop" }))));

      var alerts = (d.alerts || []).map(function (a) { return h("div", { class: "banner " + (a.level === "bad" ? "bad" : a.level === "warn" ? "warn" : "info"), role: "alert" }, a.text); });
      if ((d.phones_not_ready || []).length) alerts.push(h("div", { class: "banner warn" }, h("span", null, (d.phones_not_ready.length) + " phone(s) are not marked ready: " + d.phones_not_ready.join(", ") + ". "), h("a", { href: "#/phones", text: "Open Phones" })));
      if (d.counts && d.counts.videos_waiting) alerts.push(h("div", { class: "banner info" }, h("span", null, d.counts.videos_waiting + " video comment(s) are waiting for your approval. "), h("a", { href: "#/videos", text: "Open Videos" })));
      if (d.counts && d.counts.handoff_open) alerts.push(h("div", { class: "banner info" }, h("span", null, d.counts.handoff_open + " QA / handoff item(s) are open. "), h("a", { href: "#/handoff", text: "Open Handoff" })));
      if (d.counts && d.counts.trials_expiring) alerts.push(h("div", { class: "banner warn" }, h("span", null, d.counts.trials_expiring + " active trial(s) expire within 3 days. "), h("a", { href: "#/trials", text: "Open Trials" })));
      var tiles = h("div", { class: "tiles" },
        tile("Tasks", t.tasks || 0, "", "in this batch, " + (t.phones || 0) + " phone(s)"),
        tile("Done OK", t.done || 0, t.done ? "ok" : "", "finished fine"),
        tile("Failed", t.failed || 0, t.failed ? "bad" : "", "did not work"),
        tile("Skipped", t.skipped || 0, t.skipped ? "warn" : "", "skipped or expired"),
        tile("Not finished", t.unfinished || 0, t.unfinished ? "info" : "", "waiting or running"),
        tile("Phones needing attention", t.need_attention || 0, t.need_attention ? "bad" : "", "have a problem"),
        tile("Billed minutes today", t.billed_minutes_today || 0, "", "phone minutes used"));

      var tb = h("tbody");
      (d.phones || []).forEach(function (p) {
        var tot = p.tasks || 1;
        var bar = h("div", { class: "progress", role: "img", "aria-label": p.ok + " done, " + p.failed + " failed, " + p.other + " other of " + p.tasks },
          h("i", { class: "ok", style: { width: (p.ok / tot * 100) + "%" } }), h("i", { class: "bad", style: { width: (p.failed / tot * 100) + "%" } }), h("i", { class: "other", style: { width: (p.other / tot * 100) + "%" } }));
        tb.appendChild(h("tr", { class: p.first_problem ? "row-bad" : "" },
          h("td", null, h("b", { text: p.phone }), p.group ? h("div", { class: "small muted", text: p.group }) : null, p.persona ? h("div", { class: "small muted", text: p.persona }) : null),
          h("td", { style: { minWidth: "150px" } }, bar, h("div", { class: "small muted", text: p.ok + " of " + p.tasks + " done" + (p.failed ? ", " + p.failed + " failed" : "") })),
          h("td", null, GL.badge(p.last_result), p.last_task && p.last_task !== "waiting" ? h("div", { class: "small muted", text: p.last_task }) : null),
          h("td", null, p.first_problem ? h("div", { class: "cell-text", text: p.first_problem }) : h("span", { class: "muted", text: "none" })),
          h("td", { class: "num", text: String(p.billed_min) })));
      });
      var table = (d.phones || []).length ? h("div", { class: "table-wrap" }, h("table", { class: "t" },
        h("thead", null, h("tr", null, [["Phone", "The phone and its group."], ["Progress", "Green = done, red = failed, grey = waiting or skipped."], ["Last result", "How the most recent finished task ended."], ["First problem", "The first thing that went wrong on this phone today."], ["Billed minutes", "Minutes this phone was on today."]].map(function (c, i) { return h("th", { title: c[1], class: i === 4 ? "num" : "" }, c[0]); }))), tb))
        : GL.empty("No tasks in the current batch yet", "When the daily routine is queued, each phone shows up here with its progress.");

      var lr = d.last_run;
      var lastLine = lr ? h("p", { class: "muted" }, "Last run: ", h("b", { text: lr.run_id }), " finished " + GL.fmtTime(lr.finished) + ": " + lr.success + " ok, " + lr.failed + " failed, " + lr.other + " other (of " + lr.total + "). ", lr.notes ? h("span", { text: lr.notes }) : null)
        : h("p", { class: "muted", text: "No run has reported yet." });

      var btns = h("div", { class: "row" },
        h("button", { type: "button", class: "btn primary", onclick: function (e) { GL.busy(e.currentTarget, queueRoutine); } }, "Queue the daily routine now"),
        h("button", { type: "button", class: "btn", onclick: function (e) { GL.busy(e.currentTarget, runNow); } }, "Run now"),
        h("button", { type: "button", class: "btn", onclick: function (e) { GL.busy(e.currentTarget, checkAll); } }, "Check all phones are ready"));
      GL.clear(holder).append(head, h("div", { class: "gap-top" }, alerts), tiles, h("div", { class: "card" }, h("div", { class: "row spread" }, h("h2", { text: "Phones in this batch" }), btns), h("p", { class: "sub muted", text: "One line per phone. Red rows have a problem; read the first problem to see what to fix." }), table, lastLine));
    }

    function queueRoutine() {
      return GL.previewFlow({ title: "Queue the daily routine now", intro: "This is what the Routine would queue. Nothing has been queued yet.", okText: "Queue these tasks",
        dry: function () { return GL.action("enqueue_routine", { dry_run: true }); }, real: function () { return GL.action("enqueue_routine", {}); } }).then(load);
    }
    function runNow() {
      var cfg = GL.state.config || {};
      if (!cfg.run_trigger) {
        return GL.dialog({ title: "Run now is not connected", body: h("div", null, h("p", { text: "This button starts the cloud routine straight away, but the server does not know where to send the request yet." }),
          h("p", { text: "The person who runs the server needs to set two environment variables, RUN_URL and RUN_TOKEN (from the routine's trigger settings on claude.ai), and restart the server." }),
          h("p", { class: "muted", text: "Until then the routine still starts by itself on its normal schedule." })), buttons: [{ label: "OK", kind: "primary", value: true }] });
      }
      return GL.confirm({ title: "Start the routine now?", text: "Phones will switch on and bill per minute until the work is done. Tasks that are already queued will run.", okText: "Run now" }).then(function (yes) {
        if (!yes) return;
        return GL.action("run_routine", {}).then(function (r) {
          if (r.ok) return GL.dialog({ title: "Started", body: h("div", null, h("p", { text: "The routine is starting." }), r.session_url ? h("p", null, h("a", { href: r.session_url, target: "_blank", rel: "noopener noreferrer", text: "Watch it run" })) : null), buttons: [{ label: "Close", kind: "primary", value: true }] });
          return GL.dialog({ title: "Could not start it", body: h("div", { class: "banner bad", text: GL.explain(r.error, r) }), buttons: [{ label: "Close", value: true }] });
        });
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }
    function checkAll() {
      var can = (GL.state.config || {}).run_trigger;
      return GL.dialog({ title: "Check all phones are ready", body: h("p", { text: "This queues a quick 'Check phone is ready' test for every phone that is on and not in the Hold group. Each test switches a phone on for a short time (billed per minute)." }),
        buttons: [{ label: "Cancel", value: null }, { label: "Queue the checks", kind: can ? "" : "primary", value: "queue" }].concat(can ? [{ label: "Queue and start now", kind: "primary", value: "run" }] : []) }).then(function (v) {
        if (!v) return;
        return GL.action("readiness", v === "run" ? { run: true } : {}).then(function (r) { return GL.resultDialog(r.ok && r.fire ? Object.assign({}, r, { stage: r.fire.ok ? "started" : "fire", queued: (r.result || {}).enqueued, batch: (r.result || {}).batch, problems: (r.result || {}).problems }) : r, "Phone checks"); });
      }).then(load).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function load() {
      return GL.get("/api/overview").then(function (d) { last = d; if (!dead) draw(d); }, function (e) {
        if (!last) GL.clear(holder).appendChild(GL.empty("Could not load the overview", e.message));
      });
    }
    GL.clear(holder).appendChild(h("p", { class: "loading", text: "Loading..." }));
    load();
    timer = setInterval(function () { if (document.visibilityState === "visible" && !document.querySelector("dialog[open]")) load(); }, 15000);
    return function () { dead = true; clearInterval(timer); };
  };

  // ---- log tables (read only, searchable, paged) -----------------------------------------------------------------------------
  function logPage(name, cfg) {
    return function (box) {
      var PAGE = 100, offset = 0, q = "", status = "";
      var body = h("div"), pager = h("div", { class: "pager" }), summary = h("div");
      var search = h("input", { type: "search", "aria-label": "Search " + cfg.title, placeholder: cfg.searchHint || "Search...", oninput: GL.debounce(function () { q = search.value.trim(); offset = 0; load(); }, 300) });
      var tools = h("div", { class: "toolbar" }, search);
      if (cfg.statuses) {
        var sel = h("select", { "aria-label": "Filter by status", onchange: function () { status = sel.value; offset = 0; load(); } }, h("option", { value: "", text: "Any status" }),
          cfg.statuses.map(function (s) { return h("option", { value: s[0], text: s[1] }); }));
        tools.appendChild(sel);
      }
      tools.appendChild(h("button", { type: "button", class: "btn", onclick: function () { load(); } }, "Refresh"));
      if (cfg.extra) tools.appendChild(cfg.extra(load));
      box.append(GL.pageHead(cfg.title, cfg.sub), tools, summary, body, pager);
      function load() {
        var url = "/api/log/" + name + "?limit=" + PAGE + "&offset=" + offset + "&q=" + encodeURIComponent(q) + "&status=" + encodeURIComponent(status);
        GL.get(url).then(function (d) {
          GL.clear(body); GL.clear(pager); GL.clear(summary);
          if (!d.rows.length) { body.appendChild(GL.empty(q || status ? "No matches" : cfg.emptyTitle, q || status ? "Try a different search or filter." : cfg.emptyText)); }
          else { d.rows.forEach(function (r) { if (cfg.rowClass) r._cls = cfg.rowClass(r); }); body.appendChild(GL.dataTable(cfg.columns, d.rows)); }
          if (cfg.summary) { var s = cfg.summary(d.rows); if (s) summary.appendChild(s); }
          var from = d.total ? offset + 1 : 0, to = Math.min(offset + PAGE, d.total);
          pager.append(h("button", { type: "button", class: "btn sm", disabled: offset <= 0, onclick: function () { offset = Math.max(0, offset - PAGE); load(); } }, "Previous"),
            h("span", { text: "Showing " + from + " to " + to + " of " + d.total + " (newest first)" }),
            h("button", { type: "button", class: "btn sm", disabled: offset + PAGE >= d.total, onclick: function () { offset += PAGE; load(); } }, "Next"));
        }, function (e) { GL.clear(body).appendChild(GL.empty("Could not load", e.message)); });
      }
      load();
    };
  }
  var TASK_ST = [["pending", "Waiting"], ["running", "Running"], ["success", "Done"], ["failed", "Failed"], ["skipped", "Skipped"], ["expired", "Expired"]];
  GL.pages.tasks = logPage("tasks", {
    title: "Tasks", sub: "Every task that was queued, and how it ended. Read only.", searchHint: "Search phone, task, result...", statuses: TASK_ST,
    emptyTitle: "No tasks yet", emptyText: "Tasks appear here when the routine or a manual batch is queued.", rowClass: function (r) { return r.status === "failed" || r.status === "error" ? "row-bad" : ""; },
    columns: [{ key: "created_at", label: "Queued", kind: "time", help: "When the task was queued." }, { key: "phone", label: "Phone", help: "Which phone does it." }, { key: "account", label: "Account", help: "Assigned YouTube channel or persona." }, { key: "task", label: "Task", help: "The task or playbook step." },
      { key: "value", label: "What it needs", kind: "clip", help: "The video link or text the task uses." }, { key: "status", label: "Status", kind: "badge", help: "Waiting, running, done, failed, skipped or expired." },
      { key: "attempts", label: "Tries", kind: "num", help: "How many attempts were made." }, { key: "finished_at", label: "Finished", kind: "time", help: "When it ended." },
      { key: "result", label: "Result", kind: "clip", help: "What happened." }, { key: "batch", label: "Batch", kind: "nowrap", help: "The group of tasks it was queued with." }, { key: "task_id", label: "Task ID", kind: "nowrap", help: "Unique name of the task." }],
    extra: function (reload) {
      return h("button", { type: "button", class: "btn", onclick: function () {
        GL.confirm({ title: "Cancel every waiting task?", text: "All tasks that have not started yet will be marked expired and will not run. Tasks already running are not stopped.", okText: "Cancel waiting tasks", danger: true }).then(function (yes) {
          if (!yes) return; return GL.action("cancel_pending", {}).then(function (r) { GL.toast(r.cancelled + " waiting task(s) cancelled.", "ok"); reload(); });
        }).catch(function (e) { GL.toast(e.message, "bad"); });
      } }, "Cancel waiting tasks");
    } });
  GL.pages.reports = logPage("reports", {
    title: "Reports", sub: "A line for every task result and every event, with messages and proof. Read only.", searchHint: "Search message, phone, task...",
    statuses: [["success", "Done"], ["failed", "Failed"], ["skipped", "Skipped"], ["info", "Info"], ["warning", "Warning"], ["error", "Error"]],
    emptyTitle: "No reports yet", emptyText: "Results show up here as the robot works.", rowClass: function (r) { return r.status === "failed" || r.status === "error" ? "row-bad" : ""; },
    columns: [{ key: "timestamp", label: "When", kind: "time", help: "Time of the result." }, { key: "phone", label: "Phone", help: "Which phone." }, { key: "task", label: "Task", help: "Which task." },
      { key: "action", label: "Step", help: "The kind of step that ran." }, { key: "status", label: "Status", kind: "badge", help: "How it ended." }, { key: "attempts", label: "Tries", kind: "num", help: "Attempts made." },
      { key: "duration_s", label: "Seconds", kind: "num", help: "How long it took." }, { key: "message", label: "Message", kind: "clip", help: "What happened, in the robot's words." },
      { key: "output", label: "Proof / output", kind: "clip", help: "Screenshot names or other output." }, { key: "run_id", label: "Run", help: "The run it belongs to." }] });
  GL.pages.runs = logPage("runs", {
    title: "Runs", sub: "One line each time the robot ran. Read only.", searchHint: "Search run or notes...", emptyTitle: "No runs yet", emptyText: "A line appears after each run.",
    columns: [{ key: "started", label: "Started", kind: "time", help: "When the run began." }, { key: "finished", label: "Finished", kind: "time", help: "When it ended." }, { key: "run_id", label: "Run", help: "The run's name." },
      { key: "total", label: "Tasks", kind: "num", help: "How many tasks it handled." }, { key: "success", label: "Done", kind: "num", help: "Finished fine." }, { key: "failed", label: "Failed", kind: "num", help: "Did not work." },
      { key: "other", label: "Other", kind: "num", help: "Skipped or unfinished." }, { key: "workers", label: "Phones", kind: "clip", help: "Which phones took part." }, { key: "notes", label: "Notes", kind: "clip", help: "Extra notes, including phone minutes." }] });
  GL.pages.costs = logPage("costs", {
    title: "Costs", sub: "How long each phone was on, and what it cost (an estimate: minutes times your rate). Read only.", searchHint: "Search run, device, note...",
    statuses: [["open", "Open (still on)"], ["closed", "Closed"], ["recovered", "Recovered"], ["estimated", "Estimated"]], emptyTitle: "No costs yet", emptyText: "A line appears each time a phone is switched on.",
    summary: function (rows) {
      var m = 0, c = 0, cur = ""; rows.forEach(function (r) { m += Number(r.minutes) || 0; c += Number(r.cost) || 0; cur = cur || r.currency; });
      return h("div", { class: "strip" }, h("b", { text: "On this screen: " }), Math.round(m * 10) / 10 + " phone-minutes, cost " + (Math.round(c * 1000) / 1000) + " " + (cur || "") + " (" + rows.length + " lines).");
    },
    columns: [{ key: "date", label: "Day", kind: "nowrap", help: "The day the phone was used." }, { key: "device", label: "Phone", kind: "nowrap", help: "The cloud phone." }, { key: "minutes", label: "Minutes", kind: "num", help: "Minutes it was switched on." },
      { key: "cost", label: "Cost", kind: "num", help: "Minutes times your price per minute." }, { key: "currency", label: "Currency", help: "Currency label." }, { key: "status", label: "Status", kind: "badge", help: "Open = still on. Closed = finished. Recovered / estimated = a run died and the number is a best guess." },
      { key: "started", label: "Started", kind: "time", help: "When it switched on." }, { key: "ended", label: "Ended", kind: "time", help: "When it switched off." }, { key: "run_id", label: "Run", help: "Which run." }, { key: "note", label: "Note", kind: "clip", help: "Extra information." }] });

  GL.pages.report = logPage("phone_report", {
    title: "Phone report", sub: "One line per phone per run: how it went, ads skipped, restarts and the first problem. Read only. Red = something failed, amber = the phone had to be restarted.",
    searchHint: "Search phone or problem...", emptyTitle: "No phone reports yet", emptyText: "Reports appear after a run finishes.",
    rowClass: function (r) { return r.failed > 0 ? "row-bad" : r.restarts > 0 ? "row-warn" : ""; },
    columns: [{ key: "date", label: "Day", kind: "nowrap", help: "Day of the run." }, { key: "phone", label: "Phone", kind: "nowrap", help: "The phone." }, { key: "tasks", label: "Tasks", kind: "num", help: "Tasks given to the phone." },
      { key: "done", label: "Done", kind: "num", help: "Finished fine." }, { key: "failed", label: "Failed", kind: "num", help: "Did not work." }, { key: "skipped", label: "Skipped", kind: "num", help: "Skipped on purpose." },
      { key: "ads_skipped", label: "Ads skipped", kind: "num", help: "How many ads were skipped." }, { key: "ads_wait_s", label: "Ad wait (s)", kind: "num", help: "Seconds spent waiting for ads." },
      { key: "restarts", label: "Restarts", kind: "num", help: "Times a stuck YouTube had to be restarted." }, { key: "first_problem", label: "First problem", kind: "clip", help: "The first thing that went wrong." },
      { key: "problems", label: "All problems", kind: "clip", help: "Every problem on this phone." }, { key: "run_id", label: "Run", help: "Which run." }] });

  // ---- Settings -----------------------------------------------------------------------------------------------------------
  var SET_DEF = {
    enabled: { s: "Schedule", label: "Run the routine every day", t: "toggle" }, run_time: { s: "Schedule", label: "Daily start time", t: "time" },
    timezone: { s: "Schedule", label: "Time zone", t: "text", ph: "e.g. Asia/Dhaka (blank = the server's default)" }, paused: { s: "Schedule", label: "Pause everything (emergency stop)", t: "toggle" },
    max_cloud_phones: { s: "Spending limits", label: "Phones on at the same time", t: "number" }, max_phone_minutes: { s: "Spending limits", label: "Most minutes per phone, per run", t: "number" },
    daily_phone_minutes: { s: "Spending limits", label: "Most phone-minutes per day", t: "number" }, max_runtime_min: { s: "Spending limits", label: "Longest a run may last (minutes)", t: "number" },
    cost_per_phone_minute: { s: "Spending limits", label: "Price of one phone-minute", t: "number" }, currency: { s: "Spending limits", label: "Currency", t: "text" },
    on_failure: { s: "Run behaviour", label: "When a task fails", t: "select", opts: [["continue", "Keep going"], ["stop", "Skip that phone's remaining tasks"]] }, retries: { s: "Run behaviour", label: "Extra tries for a failed task", t: "number" },
    task_timeout_s: { s: "Run behaviour", label: "Longest one task may take (seconds)", t: "number" }, task_delay_s: { s: "Run behaviour", label: "Pause between tasks (seconds)", t: "number" },
    keep_days: { s: "Run behaviour", label: "Days to keep finished tasks", t: "number" }, report_email: { s: "Run behaviour", label: "Email the daily report to", t: "text" },
    max_likes_per_day: { s: "Account safety", label: "Most likes per phone per day", t: "number" }, max_comments_per_day: { s: "Account safety", label: "Most comments per phone per day", t: "number" },
    wait_jitter_pct: { s: "Account safety", label: "Random variation in waits (%)", t: "number" }, tap_jitter_pct: { s: "Account safety", label: "Random variation in taps (%)", t: "number" },
    phone_start_stagger_s: { s: "Account safety", label: "Spread phone start times (seconds)", t: "number" },
    comment_review: { s: "Comments and Gemini", label: "I approve comments before they are used", t: "toggle" }, gemini_model: { s: "Comments and Gemini", label: "Gemini model", t: "text" },
    comment_min_confidence: { s: "Comments and Gemini", label: "How sure Gemini must be (0 to 1)", t: "number" },
    warmup_platform: { s: "Warmup", label: "Warmup platform", t: "select", opts: [["YouTube", "YouTube"], ["TikTok", "TikTok"]] },
    warmup_persona_mode: { s: "Warmup", label: "Persona keywords mode", t: "select", opts: [["Active on Phone", "Active on Phone"], ["Rotate Created", "Rotate Created"], ["Slot 1 - Main", "Slot 1 - Main"], ["Slot 2 - Business", "Slot 2 - Business"], ["Slot 3 - AI & Tech", "Slot 3 - AI & Tech"], ["Slot 4 - Fitness & Lifestyle", "Slot 4 - Fitness & Lifestyle"]] },
    warmup_stagger_min_s: { s: "Warmup", label: "Minimum stagger between phones (seconds)", t: "number" },
    warmup_stagger_max_s: { s: "Warmup", label: "Maximum stagger between phones (seconds)", t: "number" },
    warmup_first_delay_s: { s: "Warmup", label: "First phone lead time (seconds)", t: "number" },
    randomize_plan: { s: "Randomised daily plan", label: "Use randomised Feed plan instead of fixed Routine", t: "toggle" },
    run_probability_pct: { s: "Randomised daily plan", label: "Phone daily run probability (%)", t: "number" },
    sessions_min: { s: "Randomised daily plan", label: "Minimum sessions per phone", t: "number" },
    sessions_max: { s: "Randomised daily plan", label: "Maximum sessions per phone", t: "number" },
    videos_min: { s: "Randomised daily plan", label: "Minimum videos per session", t: "number" },
    videos_max: { s: "Randomised daily plan", label: "Maximum videos per session", t: "number" },
    dwell_min_s: { s: "Randomised daily plan", label: "Minimum watch time (seconds)", t: "number" },
    dwell_max_s: { s: "Randomised daily plan", label: "Maximum watch time (seconds)", t: "number" },
    like_prob_pct: { s: "Randomised daily plan", label: "Chance to like a watched Feed video (%)", t: "number" },
    comment_prob_pct: { s: "Randomised daily plan", label: "Chance to comment on a Feed video (%)", t: "number" },
    search_prob_pct: { s: "Randomised daily plan", label: "Chance to run a YouTube search (%)", t: "number" },
    repeat_window_days: { s: "Randomised daily plan", label: "Days before repeating a video on the same phone", t: "number" },
    min_account_age_days: { s: "Randomised daily plan", label: "Warmup days before a new persona engages", t: "number" },
    search_terms: { s: "Randomised daily plan", label: "Fallback search phrases (comma-separated)", t: "text" },
    weekly_qa_handoff: { s: "Weekly QA Handoff", label: "Rotate weekly QA targets into Handoff automatically", t: "toggle" },
    weekly_qa_count: { s: "Weekly QA Handoff", label: "QA targets queued per week", t: "number" },
    weekly_qa_assignee: { s: "Weekly QA Handoff", label: "Default operator assigned in Handoff", t: "text" },
    trial_claim_enabled: { s: "Trials", label: "Allow queueing trial rows from the Trials page", t: "toggle" },
    trial_days_default: { s: "Trials", label: "Default trial duration (days)", t: "number" }
  };
  var SET_ORDER = ["Schedule", "Spending limits", "Run behaviour", "Account safety", "Comments and Gemini", "Warmup", "Randomised daily plan", "Weekly QA Handoff", "Trials", "Other"];

  GL.pages.settings = function (box) {
    var main = h("div"), serverBox = h("div");
    box.append(GL.pageHead("Settings", "Changes save by themselves as soon as you finish editing a field."), main, serverBox);

    function field(row, def) {
      var saved = h("span", { class: "saved", "aria-live": "polite" });
      var cur = row.value === null || row.value === undefined ? "" : String(row.value);
      function put(v, el) {
        GL.api("PUT", "/api/settings", (function () { var o = {}; o[row.key] = v; return o; })()).then(function () {
          cur = v; saved.textContent = "Saved"; saved.className = "saved show"; setTimeout(function () { saved.className = "saved"; }, 2000);
        }, function (e) { if (el.type === "checkbox") el.checked = cur === "TRUE"; else el.value = cur; saved.textContent = "Not saved"; saved.className = "saved show err"; GL.toast("Could not save " + def.label + ". " + e.message, "bad"); });
      }
      var el, id = "set-" + row.key;
      if (def.t === "toggle") {
        el = h("input", { type: "checkbox", id: id, checked: cur.toUpperCase() === "TRUE", onchange: function () { put(el.checked ? "TRUE" : "FALSE", el); } });
        var sw = h("label", { class: "switch" }, el, h("span"), h("span", { class: "sr", text: def.label }));
        return h("div", null, sw, saved);
      }
      if (def.t === "select") {
        el = h("select", { id: id, onchange: function () { put(el.value, el); } }, def.opts.map(function (o) { return h("option", { value: o[0], selected: o[0] === cur, text: o[1] }); }));
        return h("div", null, el, saved);
      }
      el = h("input", { type: def.t === "time" ? "time" : "text", id: id, value: cur, placeholder: def.ph || "", inputmode: def.t === "number" ? "decimal" : null, autocomplete: "off",
        onchange: function () { put(el.value.trim(), el); }, onkeydown: function (e) { if (e.key === "Enter") el.blur(); } });
      return h("div", null, el, saved);
    }

    GL.get("/api/settings").then(function (d) {
      var secs = {}; d.rows.forEach(function (r) { var def = SET_DEF[r.key] || { s: "Other", label: r.key.replace(/_/g, " "), t: "text" }; (secs[def.s] = secs[def.s] || []).push([r, def]); });
      SET_ORDER.forEach(function (s) {
        if (!secs[s]) return;
        var grid = h("div", { class: "set-grid" });
        secs[s].forEach(function (p) {
          var r = p[0], def = p[1];
          grid.appendChild(h("div", { class: "set-row" }, h("label", { class: "lab", for: "set-" + r.key, text: def.label }), field(r, def), h("div", { class: "help", text: r.help || "" })));
        });
        main.appendChild(h("div", { class: "card" }, h("h2", { text: s }), grid));
      });
      if (!d.rows.length) main.appendChild(GL.empty("No settings found", "The server has not created its settings yet."));
    }, function (e) { main.appendChild(GL.empty("Could not load settings", e.message)); });

    GL.loadConfig().then(function (c) {
      function row(label, on, good, bad) { return [h("div", { class: "lab" }, h("b", { text: label })), h("div", null, h("span", { class: "badge " + (on ? "b-ok" : "b-warn"), text: on ? "Set" : "Not set" })), h("div", { class: "help muted", text: on ? good : bad })]; }
      serverBox.appendChild(h("div", { class: "card" }, h("h2", { text: "This server" }),
        h("p", { class: "sub muted", text: "These are set outside the app, as environment variables on the server. Ask the person who runs the server to change them. Secret values are never shown here." }),
        h("div", { class: "kv" }, [
          row("Gemini key", c.gemini_key, "Gemini can draft comments.", "Comments cannot be drafted yet. Set GEMINI_API_KEY."),
          row("YouTube key", c.youtube_key, "Video details can be looked up.", "Set YOUTUBE_API_KEY to enable video lookups."),
          row("GeeLark API token", c.geelark_token, "Warmup RPA tasks and Handoff phone stop are connected.", "Set GEELARK_API_TOKEN for native Warmup and cloud phone stop."),
          row("Run trigger", c.run_trigger, "The Run now button can start the cloud routine.", "Run now will not work. Set RUN_URL and RUN_TOKEN."),
          row("Runner secret", c.runner_secret, "The phone robot can connect.", "The robot cannot connect. Set GEELARK_SHEETS_SECRET.")]),
        h("p", { class: "small muted gap-top", text: "App version " + c.version + ", time zone " + c.timezone + "." })));
    }, function () {});
  };
})();
