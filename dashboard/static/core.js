/* Core helpers: DOM builder, API calls, dialogs, toasts, badges, lookups. Shared through window.GL. */
(function () {
  "use strict";
  var GL = window.GL = { pages: {}, state: {} };

  // ---- DOM builder: h("div", {class:"x", onclick: fn}, child, "text", [more]) ---------------------------------------------
  GL.h = function h(tag, attrs) {
    var el = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === undefined || v === null || v === false) return;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = v;
        else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
        else if (k === "dataset") Object.assign(el.dataset, v);
        else if (k.slice(0, 2) === "on" && typeof v === "function") el.addEventListener(k.slice(2), v);
        else if (k === "value" || k === "checked" || k === "disabled" || k === "selected") el[k] = v;
        else el.setAttribute(k, v === true ? "" : v);
      });
    }
    for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  };
  function add(el, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) { c.forEach(function (x) { add(el, x); }); return; }
    el.appendChild(typeof c === "object" ? c : document.createTextNode(String(c)));
  }
  GL.clear = function (el) { while (el.firstChild) el.removeChild(el.firstChild); return el; };
  GL.debounce = function (fn, ms) {
    var t; return function () { var a = arguments, s = this; clearTimeout(t); t = setTimeout(function () { fn.apply(s, a); }, ms); };
  };
  GL.autosize = function (ta) { ta.style.height = "auto"; ta.style.height = Math.max(ta.scrollHeight + 2, 32) + "px"; };

  var svgNS = "http://www.w3.org/2000/svg";
  GL.icon = function (path, size) {
    var s = document.createElementNS(svgNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", size || 18); s.setAttribute("height", size || 18);
    s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2");
    s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true");
    var p = document.createElementNS(svgNS, "path"); p.setAttribute("d", path); s.appendChild(p); return s;
  };
  GL.ICONS = { phone: "M7 2h10a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1zM11 18h2",
    up: "M6 15l6-6 6 6", down: "M6 9l6 6 6-6", trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" };

  // ---- time ---------------------------------------------------------------------------------------------------------------
  GL.fmtTime = function (v) {
    if (!v) return "";
    var s = String(v);
    if (/^\d{4}-\d\d-\d\dT[\d:.]+(Z|[+-]\d\d:?\d\d)$/.test(s)) {
      var d = new Date(s);
      if (!isNaN(d)) {
        try {
          return d.toLocaleString("sv-SE", { timeZone: GL.state.timezone || undefined, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
        } catch (e) { return s.replace("T", " ").slice(0, 16); }
      }
    }
    return s;
  };

  // ---- errors in plain words ----------------------------------------------------------------------------------------------
  GL.explain = function (code, data) {
    data = data || {};
    var map = {
      paused: "Everything is paused right now. Turn the pause off (Overview > Resume) and try again.",
      no_rows_ticked: "No rows are ticked. Tick the Queue box on at least one row first.",
      nothing_approved: "No rows are approved. Review the comments, then set a row's status to Approved.",
      nothing_queued: "Nothing could be queued. Check the problems listed below.",
      not_configured: "The Run now button is not connected yet. The server owner needs to set RUN_URL and RUN_TOKEN (environment variables on the server) and restart it.",
      bad_url: "The RUN_URL on the server does not look right. It should be the routine's trigger address from claude.ai.",
      cooldown: "The routine was started a moment ago. Please wait " + (data.wait_min || "a few") + " minute(s) before starting it again.",
      request_failed: "The server could not reach the routine service. Try again in a minute.",
      login_required: "Please sign in again.",
      wrong_password: "That password is not right. Please try again.",
      too_many_tries: "Too many wrong tries. Wait one minute, then try again.",
      network: "Cannot reach the server. Check your connection and try again.",
      server_error: "The server had a problem. Try again; if it keeps happening, tell the person who runs the server.",
      missing_header: "The browser request was rejected. Reload the page and try again.",
      unknown_action: "The server does not know that action. The page may be out of date; reload it.",
      bad_json: "The server could not read that request. Reload the page and try again.",
      geelark_token_not_set: "GEELARK_API_TOKEN is not set on the server yet. Add it to the server's environment and restart.",
      no_enabled_rows: "No enabled rows are ready to run. Check that rows are ticked On and have a Phone ID (or click Sync from Phones).",
      nothing_planned: "No tasks were planned (either all phones rolled a rest day or no phones are enabled).",
      nothing_to_queue: "No enabled rows are ready to queue. Check the row statuses and offer links.",
      trial_claim_disabled: "Trial queueing is turned off in Settings (trial_claim_enabled).",
      no_qa_targets: "No enabled QA targets were found on the QA targets page.",
      no_ready_phones: "No enabled phones outside the Hold group were found.",
      no_mailbox: "No temporary email inbox exists on this row yet. Click Prep phone first."
    };
    if (map[code]) return map[code];
    if (/^http_/.test(String(code))) return "The service answered with an error (" + String(code).slice(5) + ")." + (data.detail ? " " + data.detail : "");
    return String(code || "Something went wrong.").replace(/_/g, " ");
  };

  // ---- API ----------------------------------------------------------------------------------------------------------------
  function ApiError(status, code, data) { this.status = status; this.code = code; this.data = data || {}; this.message = GL.explain(code, data); }
  ApiError.prototype = Object.create(Error.prototype);
  GL.ApiError = ApiError;
  GL.api = function (method, path, body) {
    var opts = { method: method, credentials: "same-origin", headers: {} };
    if (method !== "GET") { opts.headers["X-Requested-With"] = "geelark"; if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); } }   // DELETE and logout: the server does not read a body, so send none
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (r.status === 401 && path !== "/api/login") { if (GL.onLoggedOut) GL.onLoggedOut(); throw new ApiError(401, "login_required", data); }
        if (!r.ok) throw new ApiError(r.status, data.error || ("http_" + r.status), data);
        return data;
      });
    }, function () { throw new ApiError(0, "network"); });
  };
  GL.get = function (p) { return GL.api("GET", p); };
  // actions return 200 with ok:false for expected problems; turn them into thrown errors only when asked
  GL.action = function (name, body) { return GL.api("POST", "/api/action/" + name, body || {}); };

  // ---- toasts -------------------------------------------------------------------------------------------------------------
  GL.toast = function (msg, kind, ms) {
    var box = document.getElementById("toasts");
    var t = GL.h("div", { class: "toast " + (kind || "") }, msg);
    box.appendChild(t);
    setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, ms || (kind === "bad" ? 9000 : 3500));
  };

  // ---- dialogs (native <dialog>: focus trap and Escape come with it) ------------------------------------------------------
  GL.dialog = function (o) {
    return new Promise(function (resolve) {
      var dlg = GL.h("dialog", { "aria-labelledby": "dlg-title" });
      var result = null;
      var foot = GL.h("div", { class: "dlg-foot" });
      (o.buttons || [{ label: "Close", value: true }]).forEach(function (b) {
        foot.appendChild(GL.h("button", { type: "button", class: "btn " + (b.kind || ""), autofocus: b.focus ? true : null, onclick: function () { result = b.value; dlg.close(); } }, b.label));
      });
      dlg.appendChild(GL.h("div", { class: "dlg-head" }, GL.h("h2", { id: "dlg-title", text: o.title || "" })));
      dlg.appendChild(GL.h("div", { class: "dlg-body" }, o.body));
      dlg.appendChild(foot);
      dlg.addEventListener("close", function () { dlg.remove(); resolve(result); });
      document.body.appendChild(dlg);
      dlg.showModal();
    });
  };
  GL.confirm = function (o) {
    return GL.dialog({ title: o.title, body: typeof o.text === "string" ? GL.h("p", { text: o.text }) : o.text,
      buttons: [{ label: o.cancelText || "Cancel", value: false, focus: !!o.danger }, { label: o.okText || "OK", value: true, kind: o.danger ? "danger" : "primary", focus: !o.danger }] })
      .then(function (v) { return v === true; });
  };
  GL.ask = function (o) {
    var input = GL.h("input", { type: "text", value: o.value || "", "aria-label": o.label || o.title, placeholder: o.placeholder || "" });
    var res = null;
    var form = GL.h("form", { onsubmit: function (e) { e.preventDefault(); res = input.value.trim(); form.closest("dialog").close(); } },
      o.text ? GL.h("p", { text: o.text }) : null, input);
    return GL.dialog({ title: o.title, body: form, buttons: [{ label: "Cancel", value: null }, { label: o.okText || "OK", kind: "primary", value: "__submit__" }] })
      .then(function (v) { return v === "__submit__" ? input.value.trim() : res; });
  };

  // ---- badges -------------------------------------------------------------------------------------------------------------
  var BADGE = {
    success: ["b-ok", "Done"], done: ["b-ok", "Done"], completed: ["b-ok", "Completed"], active: ["b-ok", "Active"], claimed: ["b-ok", "Claimed"], ok: ["b-ok", "OK"], ready: ["b-ok", "Ready"], closed: ["b-ok", "Closed"],
    failed: ["b-bad", "Failed"], error: ["b-bad", "Error"], bad: ["b-bad", "Problem"], offline: ["b-bad", "Offline"],
    pending: ["b-grey", "Waiting"], waiting: ["b-grey", "Waiting"],
    running: ["b-info", "Running"], "in progress": ["b-info", "In progress"], queued: ["b-info", "Queued"], open: ["b-info", "Open"], info: ["b-info", "Info"],
    skipped: ["b-warn", "Skipped"], expired: ["b-warn", "Expired"], cancelled: ["b-warn", "Cancelled"], held: ["b-warn", "Held"], warning: ["b-warn", "Warning"], warn: ["b-warn", "Warning"],
    recovered: ["b-warn", "Recovered"], estimated: ["b-warn", "Estimated"], review_ready: ["b-warn", "Needs your review"], approved: ["b-teal", "Approved"]
  };
  GL.badge = function (status, emptyLabel) {
    var raw = String(status === null || status === undefined ? "" : status).trim();
    var key = raw.toLowerCase();
    if (!key) return GL.h("span", { class: "badge b-grey", text: emptyLabel || "Waiting" });
    if (key.indexOf("problem") === 0) return GL.h("span", { class: "badge b-bad", title: raw, text: "Problem" });
    var m = BADGE[key];
    return GL.h("span", { class: "badge " + (m ? m[0] : "b-grey"), title: raw, text: m ? m[1] : raw });
  };

  // ---- lookups and shared datalists ---------------------------------------------------------------------------------------
  GL.lookups = { phones: [], groups: [], targets: [], tasks: [], playbooks: [], actions: [], categories: [], video_actions: ["like", "comment", "like+comment"], video_statuses: [] };
  function fillList(id, values) {
    var dl = document.getElementById(id);
    if (!dl) { dl = GL.h("datalist", { id: id }); document.getElementById("lists").appendChild(dl); }
    GL.clear(dl);
    values.forEach(function (v) { dl.appendChild(GL.h("option", { value: v })); });
  }
  GL.loadLookups = function () {
    return GL.get("/api/lookups").then(function (d) {
      GL.lookups = d;
      fillList("dl-phones", d.phones || []); fillList("dl-groups", d.groups || []); fillList("dl-targets", d.targets || []);
      fillList("dl-tasks", (d.tasks || []).concat(d.playbooks || [])); fillList("dl-library", d.tasks || []);
      fillList("dl-categories", d.categories || []);
      fillList("dl-accounts", d.accounts || []); fillList("dl-slots", d.persona_slots || []);
      return d;
    });
  };
  GL.loadConfig = function () {
    return GL.get("/api/config").then(function (d) { GL.state.config = d; GL.state.timezone = d.timezone; return d; });
  };

  // ---- small shared pieces --------------------------------------------------------------------------------------------------
  GL.pageHead = function (title, sub, right) {
    return GL.h("div", { class: "page-head row spread" }, GL.h("div", null, GL.h("h1", { text: title }), sub ? GL.h("p", { class: "sub", text: sub }) : null), right || null);
  };
  GL.empty = function (title, text) { return GL.h("div", { class: "empty" }, GL.h("b", { text: title }), text || ""); };
  GL.busy = function (btn, fn) {          // disable a button while an async job runs
    if (btn.disabled) return Promise.resolve();
    btn.disabled = true;
    var label = btn.textContent;
    return Promise.resolve().then(fn).then(function (v) { btn.disabled = false; return v; }, function (e) { btn.disabled = false; throw e; });
  };
  GL.problemList = function (problems) {
    if (!problems || !problems.length) return null;
    return GL.h("div", { class: "banner warn", role: "alert" }, GL.h("div", null, GL.h("b", { text: problems.length + (problems.length === 1 ? " thing needs fixing:" : " things need fixing:") }),
      GL.h("ul", { style: { margin: "4px 0 0 1.2em", padding: 0 } }, problems.map(function (p) { return GL.h("li", { text: String(p) }); }))));
  };
  // table of a queue plan: phone, task, value, action
  GL.planTable = function (plan) {
    if (!plan || !plan.length) return GL.h("p", { class: "muted", text: "Nothing would be queued." });
    var showAcc = plan.some(function (p) { return !!p.account; });
    var heads = showAcc ? ["Phone", "Account", "Task", "What it needs", "Kind of step"] : ["Phone", "Task", "What it needs", "Kind of step"];
    var t = GL.h("table", { class: "t" }, GL.h("thead", null, GL.h("tr", null, heads.map(function (x) { return GL.h("th", { text: x }); }))));
    var tb = GL.h("tbody"); t.appendChild(tb);
    plan.forEach(function (p) {
      tb.appendChild(GL.h("tr", null, GL.h("td", { text: p.phone }), showAcc ? GL.h("td", { class: "muted", text: p.account || "(active)" }) : null,
        GL.h("td", { text: p.task }), GL.h("td", null, GL.h("div", { class: "clip", text: p.value || "" })), GL.h("td", { class: "muted", text: p.action || "" })));
    });
    return GL.h("div", { class: "table-wrap", style: { maxHeight: "36vh" } }, t);
  };
  GL.countBy = function (arr, key) { var o = {}; arr.forEach(function (x) { o[x[key]] = (o[x[key]] || 0) + 1; }); return o; };
})();
