/* Pages: Videos, Manual, Routine, Phones, Library, Playbooks (editable). */
(function () {
  "use strict";
  var h = GL.h;
  function bt(label, cls, fn) { return h("button", { type: "button", class: "btn " + (cls || ""), onclick: function (e) { GL.busy(e.currentTarget, fn).catch(function (er) { GL.toast(er.message || String(er), "bad"); }); } }, label); }
  function refreshLookups() { return GL.loadLookups().catch(function () {}); }

  // ---- Videos -------------------------------------------------------------------------------------------------------------
  GL.pages.videos = function (box) {
    var tbl;
    function setStatus(row, status) { return GL.api("PUT", "/api/table/videos/" + row.id, { status: status }).then(function () { return tbl.reload(); }); }
    tbl = GL.EditableTable({
      name: "videos", addLabel: "Add a row", addDefaults: { enabled: true, action: "like" },
      emptyTitle: "No videos yet", emptyText: "Click Add a row, choose a phone and an action, and paste a video link.",
      rowLabel: function (r) { return (r.phone || "new row") + (r.video_link ? ", " + r.video_link.slice(0, 40) : ""); },
      rowClass: function (r) { return r.status === "error" ? "row-bad" : r.status === "review_ready" ? "row-warn" : ""; },
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = this row is used. Untick to leave it out." },
        { key: "phone", label: "Phone", type: "text", list: "dl-targets", placeholder: "P01", help: "The phone (or a group of phones for a like). A comment needs one phone.", w: "110px" },
        { key: "account", label: "Account", type: "text", list: "dl-accounts", placeholder: "(active)", help: "Optional YouTube channel, @handle or Persona slot (e.g. Slot 2 - Business). Blank keeps the phone's current channel.", w: "145px" },
        { key: "action", label: "Action", type: "select", options: function () { return GL.lookups.video_actions || ["like", "comment", "like+comment"]; }, help: "like, comment, or both.", w: "140px" },
        { key: "video_link", label: "Video link", type: "area", placeholder: "https://www.youtube.com/watch?v=...", help: "The YouTube link of the video.", w: "230px" },
        { key: "comment", label: "Comment", type: "area", placeholder: "(leave empty and Gemini writes one)", help: "The comment to post. Leave empty and click Draft comments now; Gemini watches the video and drafts one. Plain text only, no emojis.", w: "260px" },
        { key: "status", label: "Status", help: "Where this row is. 'Needs your review' means check it, then click Approve.", w: "130px", sys: true,
          render: function (r) { return h("div", null, GL.badge(r.status, "Not drafted yet"), r.note ? h("div", { class: "small muted", style: { marginTop: "4px", maxWidth: "26ch" }, text: r.note }) : null); } },
        { key: "summary", label: "What Gemini understood", type: "readonly", help: "In a sentence, what Gemini thinks the video is about.", w: "200px" },
        { key: "evidence", label: "Check this", type: "readonly", help: "The moment or claim in the video the comment is based on. Check it before approving.", w: "200px" },
        { key: "alternatives", label: "Other options", help: "Other comments Gemini suggested. Click Use this to copy one into the Comment box.", w: "220px", sys: true,
          render: function (r) {
            var parts = String(r.alternatives || "").split("||").map(function (x) { return x.trim(); }).filter(Boolean);
            if (!parts.length) return h("span", { class: "muted", text: "" });
            return h("div", null, parts.map(function (p) { return h("span", { class: "alt" }, p, h("button", { type: "button", class: "btn sm ghost", onclick: function () { GL.api("PUT", "/api/table/videos/" + r.id, { comment: p }).then(function () { GL.toast("Comment replaced.", "ok"); return tbl.reload(); }, function (e) { GL.toast(e.message, "bad"); }); } }, "Use this")); }));
          } }
      ],
      rowActions: [
        { label: "Approve", kind: "primary", title: "Use this comment and allow it to be queued", show: function (r) { return r.status === "review_ready"; }, run: function (r) { return setStatus(r, "approved"); } },
        { label: "Clear", title: "Clear the status so this row can be tried again", show: function (r) { return ["error", "skipped", "held"].indexOf(r.status) >= 0; }, run: function (r) { return setStatus(r, ""); } }
      ]
    });

    function draft() {
      return GL.action("draft_videos", {}).then(function (r) {
        var d = r.result || {}, kids = [];
        kids.push(h("ul", null, [["drafted", "Comments drafted"], ["approved", "Approved automatically"], ["skipped", "Skipped (not safe or not sure)"], ["errors", "Errors"], ["waiting_for_key", "Waiting for a Gemini key"], ["retry_later", "Busy, will retry later"]].map(function (p) {
          return h("li", { text: p[1] + ": " + (d[p[0]] === undefined ? 0 : d[p[0]]) }); })));
        if (d.waiting_for_key) kids.push(h("div", { class: "banner warn", text: "Gemini is not connected. The server owner needs to set GEMINI_API_KEY." }));
        return GL.dialog({ title: "Drafting finished", body: h("div", null, kids), buttons: [{ label: "Close", kind: "primary", value: true }] }).then(function () { return tbl.reload(); });
      });
    }
    function flow(run) {
      return GL.previewFlow({ title: run ? "Queue approved rows and start the routine" : "Queue approved rows", okText: run ? "Queue and start the routine" : "Queue these rows",
        intro: "Only rows with status Approved are used.", dry: function () { return GL.action("queue_videos", { dry_run: true }); },
        real: function () { return GL.action("queue_videos", run ? { run: true } : {}); } }).then(function () { return tbl.reload(); });
    }
    box.append(GL.pageHead("Videos", "One row = one phone doing something on one video."),
      h("div", { class: "strip" }, h("b", { text: "How it works" }), h("ol", null,
        h("li", { text: "Add a row: choose the phone, like / comment / like+comment, and paste the video link." }),
        h("li", { text: "Click Draft comments now. Gemini watches each video and suggests a comment (you can write your own instead)." }),
        h("li", { text: "Read the Check this note, edit the comment if you like, then click Approve on the row." }),
        h("li", { text: "Click Preview queue, then Queue approved rows. The phones do it at the next run, or straight away with the last button." }))),
      h("div", { class: "toolbar" }, bt("Draft comments now", "", draft), bt("Preview queue", "", function () { return GL.previewFlow({ title: "Preview of the queue", intro: "Nothing is queued by a preview.", dry: function () { return GL.action("queue_videos", { dry_run: true }); } }); }),
        bt("Queue approved rows", "primary", function () { return flow(false); }), bt("Queue approved rows and start the routine", "", function () { return flow(true); })),
      tbl.el);
    tbl.reload();
  };

  // ---- Manual -------------------------------------------------------------------------------------------------------------
  GL.pages.manual = function (box) {
    var tbl = GL.EditableTable({
      name: "manual", addLabel: "Add a row", addDefaults: { queue: false },
      emptyTitle: "No manual jobs yet", emptyText: "Click Add a row, choose a phone and a task, tick Queue, then use the buttons above.",
      rowLabel: function (r) { return (r.phone || "new row") + ", " + (r.task || ""); },
      rowClass: function (r) { return String(r.status || "").indexOf("problem") === 0 ? "row-bad" : ""; },
      columns: [
        { key: "queue", label: "Queue", type: "bool", help: "Tick the rows you want to queue, then click Queue ticked rows." },
        { key: "phone", label: "Phone or group", type: "text", list: "dl-targets", placeholder: "P01", help: "One phone, or a group name to use every phone in it.", w: "120px" },
        { key: "account", label: "Account", type: "text", list: "dl-accounts", placeholder: "(active)", help: "Optional YouTube channel, @handle or Persona slot. If another channel is selected on the phone, it switches automatically.", w: "145px" },
        { key: "task", label: "Task", type: "text", list: "dl-tasks", placeholder: "pick a task or playbook", help: "A task from the Library or a playbook.", w: "180px" },
        { key: "value", label: "What it needs", type: "area", placeholder: "video link", help: "What the task needs, such as a video link. For a comment write: video link | comment text.", w: "260px" },
        { key: "duration_s", label: "Seconds", type: "text", help: "How long to wait or watch, if the task uses it. Usually blank.", w: "70px" },
        { key: "note", label: "Note", type: "text", help: "Anything you want to remember about this row.", w: "150px" },
        { key: "status", label: "Result", type: "readonly", help: "Filled in by the system after you queue the row. A problem keeps the row ticked.", w: "140px" },
        { key: "batch", label: "Batch", type: "readonly", help: "The group of tasks the row was queued in." },
        { key: "queued_at", label: "Queued at", type: "readonly", help: "When it was queued." }
      ]
    });
    function flow(run) {
      return GL.previewFlow({ title: run ? "Queue ticked rows and start the routine" : "Queue ticked rows", okText: run ? "Queue and start the routine" : "Queue these rows", intro: "Only ticked rows are used.",
        dry: function () { return GL.action("queue_manual", { dry_run: true }); }, real: function () { return GL.action("queue_manual", run ? { run: true } : {}); } }).then(function () { return tbl.reload(); });
    }
    box.append(GL.pageHead("Manual", "Run a task on chosen phones right now, without touching the daily Routine."),
      h("div", { class: "strip" }, "Pick a phone (or group) and a task, tick Queue, click Preview to check the plan, then queue. Only the ticked rows run, and other waiting tasks are put on hold."),
      h("div", { class: "toolbar" }, bt("Preview", "", function () { return GL.previewFlow({ title: "Preview of the ticked rows", intro: "Nothing is queued by a preview.", dry: function () { return GL.action("queue_manual", { dry_run: true }); } }); }),
        bt("Queue ticked rows", "primary", function () { return flow(false); }), bt("Queue ticked rows and start the routine", "", function () { return flow(true); })), tbl.el);
    tbl.reload();
  };

  // ---- Routine ------------------------------------------------------------------------------------------------------------
  GL.pages.routine = function (box) {
    var tbl = GL.EditableTable({
      name: "routine", addLabel: "Add a row", addDefaults: { enabled: true },
      emptyTitle: "The routine is empty", emptyText: "Click Add a row: choose a phone or group and a task or playbook. It will run every day.",
      rowLabel: function (r) { return (r.phone || "new row") + ", " + (r.task || ""); }, canMove: true,
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = runs every day. Untick to switch the row off without deleting it." },
        { key: "phone", label: "Phone or group", type: "text", list: "dl-targets", placeholder: "P01 or a group", help: "One phone, or a group name for every phone in it.", w: "140px" },
        { key: "account", label: "Account", type: "text", list: "dl-accounts", placeholder: "(active)", help: "Optional YouTube channel, @handle or Persona slot (e.g. Slot 2 - Business).", w: "145px" },
        { key: "task", label: "Task or playbook", type: "text", list: "dl-tasks", placeholder: "pick one", help: "A single task from the Library, or a playbook (a list of tasks).", w: "200px" },
        { key: "value", label: "What it needs", type: "area", placeholder: "e.g. a video link", help: "Optional. For example the video link a task should open. Fills in blanks in a playbook.", w: "260px" },
        { key: "duration_s", label: "Seconds", type: "text", help: "Optional. How long to watch or wait.", w: "70px" },
        { key: "note", label: "Note", type: "text", help: "Anything you want to remember.", w: "160px" }
      ]
    });
    box.append(GL.pageHead("Routine", "What every phone does automatically each day."),
      h("div", { class: "strip" }, "The routine is queued every day at the time set in ", h("a", { href: "#/settings", text: "Settings" }), ". Each row = one phone (or group) doing one task or playbook. Rows run from top to bottom."),
      h("div", { class: "toolbar" }, bt("Preview today's plan", "primary", function () { return GL.previewFlow({ title: "Today's plan", intro: "This is what the routine would queue. A preview queues nothing.", dry: function () { return GL.action("enqueue_routine", { dry_run: true }); } }); })), tbl.el);
    tbl.reload();
  };

  // ---- Phones -------------------------------------------------------------------------------------------------------------
  // The server already hides a proxy login (it sends ***@ instead); a proxy that carries one is shown read-only so a save can
  // never replace the stored value with the hidden text. A plain proxy keeps its scheme and path when edited.
  function maskProxy(v) {
    v = String(v || ""); if (!v) return { text: "", hidden: false };
    var hidden = v.indexOf("***") >= 0 || v.indexOf("@") >= 0;
    var text = v.replace(/^((?:[a-z][a-z0-9+.-]*:\/\/)?)[^@\/\s]+@/i, "$1");
    return { text: text, hidden: hidden };
  }
  GL.pages.phones = function (box) {
    var tbl = GL.EditableTable({
      name: "phones", addLabel: "Add a phone", addDefaults: { enabled: true, type: "cloud" }, selectable: true,
      emptyTitle: "No phones yet", emptyText: "Click Add a phone. Remember: account NAME only, never a password.",
      rowLabel: function (r) { return r.label || "new phone"; },
      rowClass: function (r) { return String(r.group || "").trim().toLowerCase() === "hold" ? "row-hold" : ""; },
      afterSave: function (r, c) { if (["label", "group"].indexOf(c.key) >= 0) refreshLookups(); },
      afterStructure: refreshLookups,
      columns: [
        { key: "enabled", label: "On", type: "bool", help: "Tick = this phone takes part. Untick to leave it out." },
        { key: "label", label: "Label", type: "text", placeholder: "P01", help: "The short name used everywhere else, like P01.", w: "80px" },
        { key: "type", label: "Type", type: "select", options: ["cloud", "local"], help: "cloud = a GeeLark cloud phone.", w: "92px" },
        { key: "phone_id", label: "Phone ID", type: "text", help: "The phone's ID from GeeLark.", w: "165px" },
        { key: "group", label: "Group", type: "text", list: "dl-groups", placeholder: "e.g. Watch 1", help: "Phones with the same group can be used together in Routine and Manual. The group Hold puts a phone on hold: it is skipped by checks.", w: "110px" },
        { key: "google_account", label: "Account name", type: "text", placeholder: "name only, no password", help: "The Google account's name only. NEVER type a password here.", w: "170px" },
        { key: "engage_ready", label: "Ready", type: "bool", help: "Ticked = the phone passed its readiness check and can like and comment. Check selected phones updates this." },
        { key: "engage_note", label: "Ready note", type: "area", help: "What to fix if the phone is not ready. Written by the check.", w: "180px" },
        { key: "proxy", label: "Proxy", help: "The proxy as host:port. Any login is hidden.", w: "150px",
          render: function (r, td, t) {
            var m = maskProxy(r.proxy);
            if (m.hidden) return h("div", { class: "cell-text muted", title: "This proxy contains a login, so it is hidden and cannot be edited here." }, m.text, h("div", { class: "small", text: "(login hidden)" }));
            var inp = h("input", { type: "text", "aria-label": "Proxy", value: m.text, placeholder: "host:port", onchange: function () { t.save(r, td.closest("tr"), { key: "proxy", label: "Proxy" }, inp, inp.value.trim()); } });
            return inp;
          } },
        { key: "proxy_location", label: "Proxy place", type: "text", help: "Where the proxy is, like a city or country.", w: "110px" },
        { key: "tiktok", label: "TikTok", type: "text", help: "TikTok account name, if any.", w: "100px" },
        { key: "youtube_channel", label: "YouTube channel", type: "text", help: "The phone's YouTube channel name or link.", w: "150px" },
        { key: "phone_number", label: "Phone number", type: "text", help: "The phone number used for the account, if any.", w: "120px" }
      ]
    });
    function check(labels) {
      if (labels && !labels.length) { GL.toast("Tick at least one phone first.", "bad"); return Promise.resolve(); }
      var many = labels ? labels.length + " selected phone(s)" : "every phone that is on and not in Hold";
      return GL.confirm({ title: "Check phones are ready", text: "This queues a quick readiness test for " + many + ". Each test switches a phone on briefly (billed per minute). It runs at the next run, or start the routine from the Overview.", okText: "Queue the checks" }).then(function (yes) {
        if (!yes) return; return GL.action("readiness", labels ? { labels: labels } : {}).then(function (r) { return GL.resultDialog(r, "Phone checks"); });
      });
    }
    box.append(GL.pageHead("Phones", "The list of phones. Changes save when you leave a cell."),
      h("div", { class: "banner warn" }, h("b", { text: "Only the account NAME goes here. " }), "Never type a password, a recovery code or any secret into this app."),
      h("div", { class: "toolbar" }, bt("Check selected phones", "", function () { return check(tbl.selected().map(function (r) { return r.label; }).filter(Boolean)); }),
        bt("Check all phones", "", function () { return check(null); }), h("span", { class: "muted small", text: "Rows tinted amber are in the Hold group (on hold)." })), tbl.el);
    tbl.reload();
  };

  // ---- Library ------------------------------------------------------------------------------------------------------------
  GL.pages.library = function (box) {
    var tbl = GL.EditableTable({
      name: "library", addLabel: "Add a task", addDefaults: {}, emptyTitle: "The library is empty", emptyText: "Click Add a task to create one.",
      rowLabel: function (r) { return r.name || "new task"; }, afterSave: function (r, c) { if (c.key === "name" || c.key === "category") refreshLookups(); }, afterStructure: refreshLookups,
      group: function (rows, tbody, buildRow, span) {
        var order = [], by = {};
        rows.forEach(function (r) { var k = r.category || ""; if (!by[k]) { by[k] = []; order.push(k); } by[k].push(r); });
        order.forEach(function (k) {
          tbody.appendChild(h("tr", { class: "cat" }, h("td", { colspan: span, text: k || "No category" })));
          by[k].forEach(function (r) { tbody.appendChild(buildRow(r)); });
        });
      },
      columns: [
        { key: "name", label: "Name", type: "area", help: "The task's name, as it appears in pickers. Renaming breaks Routine or Playbook rows that use the old name.", w: "190px" },
        { key: "description", label: "What it does", type: "area", help: "A plain description of the task.", w: "300px" },
        { key: "value_hint", label: "What to type in value", type: "area", help: "A hint shown for the Value box when using this task.", w: "170px" },
        { key: "category", label: "Category", type: "text", list: "dl-categories", help: "Groups the tasks on this page.", w: "150px" },
        { key: "action", label: "Technical", help: "For advanced users. Changing these can break tasks.", w: "260px", hint: "Careful: can break tasks",
          render: function (r, td, t) {
            var box = h("div", { class: "tech-box" });
            var sel = h("select", { "aria-label": "Technical action", onchange: function () { t.save(r, td.closest("tr"), { key: "action", label: "Technical action" }, sel, sel.value); } },
              (function () { var l = (GL.lookups.actions || []).slice(); if (l.indexOf(r.action) < 0) l.unshift(r.action || ""); return l.map(function (a) { return h("option", { value: a, selected: a === r.action, text: a || "(none)" }); }); })());
            var ta = h("textarea", { rows: 2, class: "mono", "aria-label": "Technical settings (JSON)", value: r.params_template || "", onchange: function () { t.save(r, td.closest("tr"), { key: "params_template", label: "Technical settings" }, ta, ta.value); }, oninput: function () { GL.autosize(ta); } });
            box.append(h("div", { class: "small muted", text: "Kind of step" }), sel, h("div", { class: "small muted", text: "Settings (changing this can break the task)" }), ta);
            var d = h("details", { class: "tech", ontoggle: function () { if (d.open) GL.autosize(ta); } }, h("summary", { text: "Show technical settings" }), box);
            return d;
          } }
      ]
    });
    box.append(GL.pageHead("Library", "The catalogue of single tasks that the Routine, Manual and Playbooks can use."),
      h("div", { class: "banner warn" }, "The Technical settings are how the robot actually does each task. Changing them can break tasks, so leave them alone unless you know what they do."), tbl.el);
    tbl.reload();
  };

  // ---- Playbooks ----------------------------------------------------------------------------------------------------------
  GL.pages.playbooks = function (box) {
    var URL = "/api/table/playbooks", rows = [], list = h("div", { class: "cards-grid" }), focusId = null;
    function put(row, key, el, stEl) {
      var old = row[key] === null || row[key] === undefined ? "" : String(row[key]);
      if (el.value === old) return Promise.resolve();
      stEl.textContent = "Saving..."; var b = {}; b[key] = el.value;
      return GL.api("PUT", URL + "/" + row.id, b).then(function () { row[key] = el.value; stEl.textContent = "Saved"; setTimeout(function () { stEl.textContent = ""; }, 1500); },
        function (e) { el.value = old; if (el.tagName === "TEXTAREA") GL.autosize(el); stEl.textContent = "Not saved"; GL.toast("Could not save. " + e.message + ' Your text was: "' + String(b[key]).slice(0, 200) + '"', "bad"); });
    }
    function cards() {
      var out = [], cur = null;
      rows.forEach(function (r) {
        if (String(r.playbook || "").trim()) { cur = { name: r.playbook, head: r, steps: [r] }; out.push(cur); }
        else { if (!cur) { cur = { name: "", head: null, steps: [] }; out.push(cur); } cur.steps.push(r); }
      });
      return out;
    }
    function reload() {
      var y = window.scrollY;
      return GL.get(URL).then(function (d) { rows = d.rows; draw(); window.scrollTo(0, y); return refreshLookups(); }, function (e) { GL.clear(list).appendChild(GL.empty("Could not load playbooks", e.message)); });
    }
    function fail(e) { GL.toast(e.message || String(e), "bad"); }
    function seq(fns) { return fns.reduce(function (p, f) { return p.then(f); }, Promise.resolve()); }

    function addStep(card) {
      var last = card.steps.length ? card.steps[card.steps.length - 1] : null;
      var body = { playbook: "", task: "", value: "", duration_s: "", note: "" };
      if (last) body.after = last.id;                  // the server puts the new step right below this one, in one request
      return GL.api("POST", URL, body).then(function (d) { focusId = d.id; }).then(reload).catch(fail);
    }
    function swap(a, b) {
      return GL.api("POST", URL + "/swap", { a: a.id, b: b.id, fields: ["task", "value", "duration_s", "note"] }).then(reload).catch(fail);
    }
    function delStep(card, step) {
      return GL.confirm({ title: "Delete this step?", text: (step.task || "(empty step)") + " will be removed from " + (card.name || "this playbook") + ".", okText: "Delete", danger: true }).then(function (yes) {
        if (!yes) return;
        var next = card.steps[1], p = Promise.resolve();
        if (step === card.head && next) p = GL.api("PUT", URL + "/" + next.id, { playbook: card.name });
        return p.then(function () { return GL.api("DELETE", URL + "/" + step.id); }).then(reload);
      }).catch(fail);
    }
    function delBook(card) {
      return GL.confirm({ title: "Delete the playbook " + (card.name || "") + "?", text: "Its " + card.steps.length + " step(s) will be deleted. Routine or Manual rows that use it will stop working.", okText: "Delete playbook", danger: true }).then(function (yes) {
        if (!yes) return;
        return seq(card.steps.map(function (s) { return function () { return GL.api("DELETE", URL + "/" + s.id); }; })).then(reload);
      }).catch(fail);
    }
    function newBook() {
      return GL.ask({ title: "New playbook", text: "Give it a short name, like Morning check.", label: "Playbook name", okText: "Create" }).then(function (name) {
        if (!name) return;
        if (cards().some(function (c) { return c.name.toLowerCase() === name.toLowerCase(); })) { GL.toast("A playbook with that name already exists.", "bad"); return; }
        return GL.api("POST", URL, { playbook: name, task: "", value: "", duration_s: "", note: "" }).then(function (d) { focusId = d.id; return reload(); });
      }).catch(fail);
    }

    function draw() {
      GL.clear(list);
      var cs = cards();
      if (!cs.length) { list.appendChild(GL.empty("No playbooks yet", "A playbook is a list of tasks that run in order. Click New playbook.")); return; }
      cs.forEach(function (card) {
        var st = h("span", { class: "small muted" });
        var nameInp = h("input", { type: "text", "aria-label": "Playbook name", value: card.name, placeholder: "(unnamed steps)", disabled: !card.head, style: { fontWeight: 650, fontSize: "1.05rem", maxWidth: "340px" },
          onchange: function () {
            var v = nameInp.value.trim();
            if (!v) { nameInp.value = card.name; GL.toast("A playbook needs a name.", "bad"); return; }
            if (cards().some(function (c) { return c !== card && c.name.toLowerCase() === v.toLowerCase(); })) { nameInp.value = card.name; GL.toast("Another playbook already has that name.", "bad"); return; }
            nameInp.value = v; put(card.head, "playbook", nameInp, st).then(function () { card.name = v; refreshLookups(); });
          } });
        var steps = h("div", null, h("div", { class: "step-head" }, h("span"), h("span", { text: "Task" }), h("span", { text: "What it needs" }), h("span", { text: "Seconds" }), h("span", { text: "Note" }), h("span")));
        card.steps.forEach(function (s, i) {
          var ss = h("span", { class: "small muted", style: { padding: "6px 4px" } });
          var task = h("input", { type: "text", list: "dl-library", "aria-label": "Task for step " + (i + 1), placeholder: "pick a task", value: s.task || "", onchange: function () { put(s, "task", task, ss); } });
          var val = h("textarea", { rows: 1, "aria-label": "Value for step " + (i + 1), placeholder: "optional", value: s.value || "", onchange: function () { put(s, "value", val, ss); }, oninput: function () { GL.autosize(val); } });
          var dur = h("input", { type: "text", "aria-label": "Seconds for step " + (i + 1), value: s.duration_s || "", onchange: function () { put(s, "duration_s", dur, ss); } });
          var note = h("textarea", { rows: 1, "aria-label": "Note for step " + (i + 1), value: s.note || "", onchange: function () { put(s, "note", note, ss); }, oninput: function () { GL.autosize(note); } });
          [task, dur].forEach(function (el) { el.addEventListener("keydown", function (e) { if (e.key === "Enter") el.blur(); }); });
          setTimeout(function () { GL.autosize(val); GL.autosize(note); }, 0);
          if (focusId === s.id) setTimeout(function () { task.focus(); task.scrollIntoView({ block: "center" }); focusId = null; }, 30);
          steps.appendChild(h("div", { class: "step" }, h("span", { class: "no", text: String(i + 1) }), task, val, dur, note,
            h("span", { class: "acts" }, ss,
              h("button", { type: "button", class: "icon-btn", disabled: i === 0, title: "Move up", "aria-label": "Move step " + (i + 1) + " up", onclick: function () { swap(s, card.steps[i - 1]); } }, GL.icon(GL.ICONS.up, 16)),
              h("button", { type: "button", class: "icon-btn", disabled: i === card.steps.length - 1, title: "Move down", "aria-label": "Move step " + (i + 1) + " down", onclick: function () { swap(s, card.steps[i + 1]); } }, GL.icon(GL.ICONS.down, 16)),
              h("button", { type: "button", class: "icon-btn del", title: "Delete step", "aria-label": "Delete step " + (i + 1), onclick: function () { delStep(card, s); } }, GL.icon(GL.ICONS.trash, 16)))));
        });
        if (!card.steps.length) steps.appendChild(h("p", { class: "muted", text: "No steps yet." }));
        list.appendChild(h("div", { class: "card" }, h("div", { class: "row spread" }, h("div", { class: "row" }, nameInp, st),
          h("div", { class: "row" }, h("button", { type: "button", class: "btn sm", onclick: function () { addStep(card); } }, "Add a step"),
            card.head ? h("button", { type: "button", class: "btn sm", onclick: function () { delBook(card); } }, "Delete playbook") : null)), steps));
      });
    }
    box.append(GL.pageHead("Playbooks", "A playbook is a named list of tasks that run in order. Use its name in Routine or Manual.", h("button", { type: "button", class: "btn primary", onclick: newBook }, "New playbook")),
      h("div", { class: "strip" }, "Each card is one playbook. Steps run from 1 downward. If a step has no value or seconds, the Routine or Manual row that uses the playbook can fill them in. A playbook cannot use another playbook."), list);
    GL.clear(list).appendChild(h("p", { class: "loading", text: "Loading..." }));
    reload();
  };
})();
