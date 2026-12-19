/* Core helpers: DOM builder, API calls, role helpers, live validators, dialogs, drawers, toasts, badges, lookups. */
(function () {
  "use strict";
  var GL = window.GL = { pages: {}, state: {} };

  GL.isAdmin = function () {
    return !GL.state.user || GL.state.user.role === "admin";
  };
  GL.currentUsername = function () {
    return (GL.state.user && GL.state.user.username) || "admin";
  };

  // ---- DOM builder ---------------------------------------------------------------------------------------------------------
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
  GL.append = function (el) {
    for (var i = 1; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  };
  GL.debounce = function (fn, ms) {
    var t; return function () { var a = arguments, s = this; clearTimeout(t); t = setTimeout(function () { fn.apply(s, a); }, ms); };
  };
  GL.autosize = function (ta) { ta.style.height = "auto"; ta.style.height = Math.max(ta.scrollHeight + 2, 34) + "px"; };
  GL.canAutoRefresh = function (scope) {
    if (document.visibilityState !== "visible") return false;
    if (document.querySelector("dialog[open], .copilot-drawer-backdrop, .cmdk-backdrop")) return false;
    var ae = document.activeElement;
    if (ae && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA" || ae.tagName === "SELECT" || ae.isContentEditable)) {
      if (!scope || scope.contains(ae)) return false;
    }
    return true;
  };

  var svgNS = "http://www.w3.org/2000/svg";
  GL.icon = function (path, size) {
    var s = document.createElementNS(svgNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("width", size || 18); s.setAttribute("height", size || 18);
    s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor"); s.setAttribute("stroke-width", "2");
    s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round"); s.setAttribute("aria-hidden", "true");
    var p = document.createElementNS(svgNS, "path"); p.setAttribute("d", path); s.appendChild(p); return s;
  };
  GL.ICONS = {
    phone: "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zM11 18h2",
    home: "M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6h-5v6H4a1 1 0 0 1-1-1z",
    terminal: "M4 6l6 6-6 6M12 18h8",
    bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
    grid: "M4 4h6.5v6.5H4zM13.5 4H20v6.5h-6.5zM4 13.5h6.5V20H4zM13.5 13.5H20V20h-6.5z",
    pulse: "M3 12h4l2.5-6 5 12 2.5-6H21",
    bell: "M18 8a6 6 0 1 0-12 0c0 7-3 8.5-3 8.5h18S18 15 18 8M10.3 20a2 2 0 0 0 3.4 0",
    video: "M3 6.5A2.5 2.5 0 0 1 5.5 4h8A2.5 2.5 0 0 1 16 6.5v11a2.5 2.5 0 0 1-2.5 2.5h-8A2.5 2.5 0 0 1 3 17.5zM16 10l5-3v10l-5-3",
    play: "M6 4.5l13 7.5-13 7.5z",
    flame: "M12 3c2.5 3.2 5.5 5.4 5.5 9.5a5.5 5.5 0 0 1-11 0c0-2.4 1.3-4.3 2.7-5.8.2 1.7 1.1 2.7 2.2 2.9-.4-2.3.7-4.8 2.6-6.6z",
    key: "M15.5 7.5a4 4 0 1 0-3.1 6.5L7 19.4V21h2.5v-2h2v-2h1.6l1.3-1.3a4 4 0 0 0 1.1-8.2z",
    clock: "M12 3a9 9 0 1 0 9 9 9 9 0 0 0-9-9zm0 4.5V12l3.2 2",
    users: "M16 20v-1.5A3.5 3.5 0 0 0 12.5 15h-5A3.5 3.5 0 0 0 4 18.5V20M10 11.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM19.5 20v-1.5a3.5 3.5 0 0 0-2.5-3.3M15.5 4.2a3.5 3.5 0 0 1 0 6.8",
    shield: "M12 2l8 3.5v6c0 5.3-3.4 9.8-8 11-4.6-1.2-8-5.7-8-11v-6z",
    target: "M12 3a9 9 0 1 0 9 9 9 9 0 0 0-9-9zm0 5a4 4 0 1 0 4 4 4 4 0 0 0-4-4z",
    folder: "M3 6.5A2 2 0 0 1 5 4.5h4.2l2 2H19a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
    layers: "M12 3l9 4.5-9 4.5-9-4.5zM3 12l9 4.5 9-4.5M3 16.5L12 21l9-4.5",
    gear: "M12 8.5a3.5 3.5 0 1 0 3.5 3.5A3.5 3.5 0 0 0 12 8.5zM19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.2a1.7 1.7 0 0 0-1.4 1z",
    list: "M8 6h13M8 12h13M8 18h13M3.5 6h.5M3.5 12h.5M3.5 18h.5",
    chart: "M4 19h16M7 15v-4M12 15V7M17 15v-6",
    coin: "M12 3a9 9 0 1 0 9 9 9 9 0 0 0-9-9zm0 4v10M9.5 9.5c0-1.1 1.1-2 2.5-2s2.5.9 2.5 2-1.1 1.8-2.5 2-2.5.9-2.5 2 1.1 2 2.5 2 2.5-.9 2.5-2",
    book: "M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 0 4 22zM4 5.5V20",
    help: "M12 3a9 9 0 1 0 9 9 9 9 0 0 0-9-9zm-.2 13.5h.4M9.5 9.5a2.5 2.5 0 0 1 4.8.8c0 1.6-2.3 2.1-2.3 3.4",
    search: "M11 4a7 7 0 1 0 4.9 12l4.1 4.1",
    send: "M12 19V5M6 11l6-6 6 6",
    plus: "M12 5v14M5 12h14",
    clip: "M21.4 11.1l-8.5 8.5a5.5 5.5 0 0 1-7.8-7.8l8.5-8.5a3.7 3.7 0 0 1 5.2 5.2l-8.5 8.5a1.8 1.8 0 0 1-2.6-2.6l7.8-7.8",
    sliders: "M4 7h9M17 7h3M14 5v4M4 17h3M11 17h9M8 15v4",
    copy: "M9 9h10v11H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1",
    check: "M5 12.5l4.5 4.5L19 7.5",
    inbox: "M4 6h16v12H4zM4 7l8 6 8-6",
    refresh: "M20 11a8 8 0 1 0 2 5.3M20 4v7h-7",
    logout: "M10 17l5-5-5-5M15 12H3M15 4h4a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-4",
    close: "M6 6l12 12M18 6L6 18",
    up: "M6 15l6-6 6 6",
    down: "M6 9l6 6 6-6",
    trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
    sun: "M12 8a4 4 0 1 0 4 4 4 4 0 0 0-4-4zM12 2v2.2M12 19.8V22M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2 12h2.2M19.8 12H22M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6",
    moon: "M20.8 13.3A8.5 8.5 0 1 1 10.7 3.2a6.7 6.7 0 0 0 10.1 10.1z"
  };

  GL.brandMarkSvg = function (size) {
    var s = document.createElementNS(svgNS, "svg");
    s.setAttribute("viewBox", "0 0 28 28"); s.setAttribute("width", size || 24); s.setAttribute("height", size || 24);
    s.setAttribute("aria-hidden", "true");
    ["M13 2A11 11 0 0 0 2 13h11z", "M15 2v11h11A11 11 0 0 0 15 2z", "M2 15a11 11 0 0 0 11 11V15z", "M15 15v11a11 11 0 0 0 11-11z"].forEach(function (d) {
      var p = document.createElementNS(svgNS, "path"); p.setAttribute("d", d); p.setAttribute("fill", "currentColor"); s.appendChild(p);
    });
    var c = document.createElementNS(svgNS, "circle");
    c.setAttribute("cx", "14"); c.setAttribute("cy", "14"); c.setAttribute("r", "4.2"); c.setAttribute("fill", "var(--side-bg)");
    s.appendChild(c);
    return s;
  };
  GL.setoBrandSvg = GL.brandMarkSvg;

  // ---- Theme Switcher Controls (Light / Dark) ------------------------------------------------------------------------------
  GL.getTheme = function () {
    return (window.GLTheme && window.GLTheme.get()) || "light";
  };
  GL.setTheme = function (theme) {
    return window.GLTheme ? window.GLTheme.set(theme) : theme;
  };
  GL.toggleTheme = function () {
    return window.GLTheme ? window.GLTheme.toggle() : "light";
  };

  GL.themeSwitcher = function () {
    var lightBtn = GL.h("button", {
      type: "button",
      class: "theme-seg-btn",
      onclick: function () { GL.setTheme("light"); }
    }, GL.icon(GL.ICONS.sun, 14), "Light");
    var darkBtn = GL.h("button", {
      type: "button",
      class: "theme-seg-btn",
      onclick: function () { GL.setTheme("dark"); }
    }, GL.icon(GL.ICONS.moon, 14), "Dark");
    var wrap = GL.h("div", { class: "theme-seg", role: "group", "aria-label": "Color theme" }, lightBtn, darkBtn);
    var seenConnected = false;
    var unsub = null;

    function sync(theme) {
      if (wrap.isConnected) seenConnected = true;
      else if (seenConnected && unsub) { unsub(); return; }
      var isDark = theme === "dark";
      lightBtn.classList.toggle("active", !isDark);
      darkBtn.classList.toggle("active", isDark);
      lightBtn.setAttribute("aria-pressed", isDark ? "false" : "true");
      darkBtn.setAttribute("aria-pressed", isDark ? "true" : "false");
    }
    sync(GL.getTheme());
    if (window.GLTheme && window.GLTheme.subscribe) unsub = window.GLTheme.subscribe(sync);
    return wrap;
  };

  GL.themeToggleBtn = function (extraClass) {
    var btn = GL.h("button", {
      type: "button",
      class: "theme-icon-btn" + (extraClass ? (" " + extraClass) : ""),
      onclick: function () { GL.toggleTheme(); }
    });
    var seenConnected = false;
    var unsub = null;

    function sync(theme) {
      if (btn.isConnected) seenConnected = true;
      else if (seenConnected && unsub) { unsub(); return; }
      var isDark = theme === "dark";
      var label = isDark ? "Switch to light mode" : "Switch to dark mode";
      btn.title = label;
      btn.setAttribute("aria-label", label);
      btn.setAttribute("aria-pressed", isDark ? "true" : "false");
      GL.clear(btn).appendChild(GL.icon(isDark ? GL.ICONS.sun : GL.ICONS.moon, 16));
    }
    sync(GL.getTheme());
    if (window.GLTheme && window.GLTheme.subscribe) unsub = window.GLTheme.subscribe(sync);
    return btn;
  };

  GL.copyText = function (text, label) {
    var val = String(text || "");
    if (!val) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(val).then(function () {
        GL.toast("Copied " + (label || "to clipboard") + ".", "ok", 2200);
      }).catch(function () { GL.toast(val, "ok"); });
    } else {
      GL.toast(val, "ok");
    }
  };

  // Live comment rule checker matching dashboard/drafting.py
  GL.validateCommentText = function (raw, maxLen) {
    var max = maxLen || ((GL.state.config && GL.state.config.comment_max_chars) || 150);
    var s = String(raw || "").trim();
    if (!s) return { ok: true, empty: true, count: 0, max: max, message: "Leave blank to let AI draft a grounded comment, or write 20-" + max + " plain ASCII characters." };
    if (/https?:\/\/|www\./i.test(s)) return { ok: false, count: s.length, max: max, message: "Remove links or URLs from comments." };
    if (/[@#]/.test(s)) return { ok: false, count: s.length, max: max, message: "Remove @mentions and #hashtags." };
    if (/[^\x20-\x7E]/.test(s)) return { ok: false, count: s.length, max: max, message: "Use plain English ASCII characters only (no emojis or special symbols)." };
    if (s.length < 20) return { ok: false, count: s.length, max: max, message: "Too short (" + s.length + "/20 minimum characters)." };
    if (s.length > max) return { ok: false, count: s.length, max: max, message: "Too long (" + s.length + "/" + max + " maximum characters)." };
    if (/^\s*(great|nice|good|awesome|amazing|love|loved|thanks|thank you|wow|excellent|fantastic|brilliant|super|perfect)\b|\b(great|awesome|amazing|excellent|fantastic|brilliant) (video|content|job|work|channel|explanation|breakdown|walkthrough|review|comparison)\b/i.test(s)) {
      return { ok: false, count: s.length, max: max, message: "Skip generic praise openers like 'great video' or 'awesome breakdown'. Mention a specific moment or detail instead." };
    }
    if (/\b(subscribe|sub4sub|check out|my channel|link in bio|dm me|follow me|giveaway|promo code|discount code|use code)\b/i.test(s)) {
      return { ok: false, count: s.length, max: max, message: "Remove promotional phrases." };
    }
    return { ok: true, empty: false, count: s.length, max: max, message: "Ready (" + s.length + "/" + max + " chars)." };
  };

  // ---- time ---------------------------------------------------------------------------------------------------------------
  GL.relTime = function (isoStr) {
    if (!isoStr) return "";
    var d = new Date(isoStr);
    if (isNaN(d)) return String(isoStr).slice(0, 10);
    var sec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (sec < 45) return "Just now";
    if (sec < 3600) return Math.floor(sec / 60) + "m ago";
    if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
    return Math.floor(sec / 86400) + "d ago";
  };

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
    if (data.detail) return String(data.detail);
    var map = {
      paused: "Everything is paused right now. An Admin must resume automation on Overview first.",
      forbidden_role: "This page or action requires an Admin account.",
      daily_budget_reached: "Today's cloud phone-minute limit has been reached. Wait for tomorrow's reset or ask an Admin to raise daily_phone_minutes.",
      daily_like_limit: "This phone/channel has reached its daily like limit.",
      daily_comment_limit: "This phone/channel has reached its daily comment limit.",
      already_claimed: "Another team member already claimed this Handoff check.",
      already_done: "This Handoff check is already completed.",
      invalid_phone: "This Handoff card does not reference a valid configured phone.",
      screenshot_failed: "Could not capture the phone screen (the cloud phone may already be powered off).",
      screenshot_timeout: "Timed out waiting for GeeLark to return the live screenshot. Try again.",
      not_pending: "That task is already running or finished and can no longer be cancelled.",
      forbidden_owner: "Operators can only cancel pending tasks they queued themselves.",
      too_many_running_chats: "You already have 2 commands running. Wait a moment for one to finish.",
      daily_chat_quota_reached: "Daily plain-text command limit reached. Use the 1-Click workflow pages or ask an Admin.",
      no_rows_ticked: "No rows are selected to queue.",
      nothing_approved: "No videos are marked Approved yet. Review a draft and click Approve first.",
      nothing_queued: "Nothing could be queued. Check the validation details below.",
      not_configured: "Background runner is not connected yet. Set GEELARK_API_TOKEN on the server for integrated execution.",
      bad_url: "The RUN_URL on the server is invalid.",
      cooldown: "The remote trigger ran recently. Wait " + (data.wait_min || "a few") + " minute(s) before starting it again.",
      request_failed: "The server could not reach the external service. Try again shortly.",
      login_required: "Please sign in again.",
      wrong_password: "Username or password was not recognized.",
      too_many_tries: "Too many failed sign-in attempts. Wait one minute and try again.",
      network: "Cannot reach the dashboard server. Check your connection.",
      server_error: "The server hit an unexpected error. Try again or notify an Admin.",
      missing_header: "Request header missing. Reload the page and try again.",
      unknown_action: "Unknown action. Reload the browser tab.",
      bad_json: "Malformed request payload. Reload the page.",
      geelark_token_not_set: "GEELARK_API_TOKEN is not set on the server yet.",
      no_enabled_rows: "No enabled phones are ready. Click Sync Phones & Keywords first.",
      no_matching_phones: "None of the requested phones have a GeeLark profile configured in Warmup. Click Sync Phones & Keywords first.",
      nothing_planned: "No tasks were planned for today.",
      nothing_to_queue: "No enabled rows are waiting to be queued.",
      trial_claim_disabled: "Trial queueing is switched off in Settings (trial_claim_enabled).",
      no_qa_targets: "No enabled QA targets exist.",
      no_ready_phones: "No enabled phones outside Hold were found.",
      no_mailbox: "No temporary email inbox exists yet. Click Prep Phone first.",
      empty_message: "Type a command or question first.",
      agent_busy: "This chat is still finishing the previous command."
    };
    if (map[code]) return map[code];
    if (/^http_/.test(String(code))) return "Service returned HTTP " + String(code).slice(5) + ".";
    return String(code || "Something went wrong.").replace(/_/g, " ");
  };

  // ---- API ----------------------------------------------------------------------------------------------------------------
  function ApiError(status, code, data) { this.status = status; this.code = code; this.data = data || {}; this.message = GL.explain(code, data); }
  ApiError.prototype = Object.create(Error.prototype);
  GL.ApiError = ApiError;
  GL.api = function (method, path, body) {
    var opts = { method: method, credentials: "same-origin", headers: {} };
    if (method !== "GET") {
      opts.headers["X-Requested-With"] = "geelark";
      if (body !== undefined) {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }
    }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (r.status === 401 && path !== "/api/login") {
          if (GL.onLoggedOut) GL.onLoggedOut();
          throw new ApiError(401, "login_required", data);
        }
        if (!r.ok) throw new ApiError(r.status, data.error || ("http_" + r.status), data);
        return data;
      });
    }, function () { throw new ApiError(0, "network"); });
  };
  GL.get = function (p) { return GL.api("GET", p); };
  GL.action = function (name, body) { return GL.api("POST", "/api/action/" + name, body || {}); };

  // ---- toasts -------------------------------------------------------------------------------------------------------------
  GL.toast = function (msg, kind, ms) {
    var box = document.getElementById("toasts");
    var t = GL.h("div", { class: "toast " + (kind || "") }, msg);
    box.appendChild(t);
    setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, ms || (kind === "bad" ? 8000 : 3400));
  };

  // ---- dialogs ------------------------------------------------------------------------------------------------------------
  GL.dialog = function (o) {
    var prevFocus = document.activeElement;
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
      dlg.addEventListener("close", function () {
        dlg.remove();
        if (prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected) {
          try { prevFocus.focus(); } catch (e) {}
        }
        resolve(result);
      });
      document.body.appendChild(dlg);
      dlg.showModal();
    });
  };
  GL.confirm = function (o) {
    return GL.dialog({
      title: o.title,
      body: typeof o.text === "string" ? GL.h("p", { text: o.text }) : o.text,
      buttons: [
        { label: o.cancelText || "Cancel", value: false, focus: !!o.danger },
        { label: o.okText || "OK", value: true, kind: o.danger ? "danger" : "primary", focus: !o.danger }
      ]
    }).then(function (v) { return v === true; });
  };
  GL.ask = function (o) {
    var input = GL.h("input", { type: o.secret ? "password" : "text", value: o.value || "", "aria-label": o.label || o.title, placeholder: o.placeholder || "" });
    var res = null;
    var form = GL.h("form", { onsubmit: function (e) { e.preventDefault(); res = input.value.trim(); form.closest("dialog").close(); } },
      o.text ? GL.h("p", { text: o.text }) : null, input);
    return GL.dialog({ title: o.title, body: form, buttons: [{ label: "Cancel", value: null }, { label: o.okText || "OK", kind: "primary", value: "__submit__" }] })
      .then(function (v) { return v === "__submit__" ? input.value.trim() : res; });
  };

  // ---- badges -------------------------------------------------------------------------------------------------------------
  var BADGE = {
    success: ["b-ok", "Done"], done: ["b-ok", "Done"], completed: ["b-ok", "Completed"], active: ["b-ok", "Active"], claimed: ["b-ok", "Claimed"], healthy: ["b-ok", "Healthy"], ok: ["b-ok", "OK"], ready: ["b-ok", "Ready"], closed: ["b-ok", "Closed"],
    failed: ["b-bad", "Failed"], error: ["b-bad", "Error"], bad: ["b-bad", "Problem"], offline: ["b-bad", "Offline"], dead: ["b-bad", "Unreachable"], plan_expired: ["b-bad", "Plan expired"], handoff_expired: ["b-bad", "Timed out"],
    pending: ["b-grey", "Waiting"], waiting: ["b-grey", "Waiting"], disabled: ["b-grey", "Off"],
    running: ["b-info", "Running"], booting: ["b-info", "Booting phone..."], "in progress": ["b-info", "In progress"], resuming: ["b-info", "Resuming trial..."], queued: ["b-info", "Queued"], open: ["b-info", "Open"], info: ["b-info", "Info"], in_use: ["b-info", "In use"], handoff_open: ["b-warn", "Phone held open"], stopping: ["b-warn", "Stopping"],
    skipped: ["b-warn", "Skipped"], expired: ["b-warn", "Expired"], cancelled: ["b-warn", "Cancelled"], held: ["b-warn", "Held"], hold: ["b-warn", "Hold"], collision: ["b-warn", "IP collision"], low_balance: ["b-warn", "Low balance"], handoff_needed: ["b-warn", "Needs human check"], warning: ["b-warn", "Warning"], warn: ["b-warn", "Warning"],
    recovered: ["b-warn", "Recovered"], estimated: ["b-warn", "Estimated"], review_ready: ["b-warn", "Needs review"], approved: ["b-teal", "Approved"], swapped: ["b-teal", "Auto-swapped"], unused: ["b-teal", "Unused"]
  };
  GL.badge = function (status, emptyLabel) {
    var raw = String(status === null || status === undefined ? "" : status).trim();
    var key = raw.toLowerCase();
    if (!key) return GL.h("span", { class: "badge b-grey", text: emptyLabel || "Waiting" });
    if (key.indexOf("problem") === 0) return GL.h("span", { class: "badge b-bad", title: raw, text: "Problem" });
    var m = BADGE[key];
    return GL.h("span", { class: "badge " + (m ? m[0] : "b-grey"), title: raw, text: m ? m[1] : raw });
  };

  // ---- lookups ------------------------------------------------------------------------------------------------------------
  GL.lookups = { phones: [], groups: [], targets: [], tasks: [], library: [], playbooks: [], actions: [], categories: [], personas_by_phone: {}, video_actions: ["like", "comment", "like+comment"], video_statuses: [] };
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
    return GL.get("/api/config").then(function (d) {
      GL.state.config = d;
      GL.state.timezone = d.timezone;
      if (d.user) GL.state.user = d.user;
      return d;
    });
  };

  // ---- Contextual "?" Help Drawer, Accessible Drawer Binder, CSV Export & Quick Jump (Ctrl+K) -----------------------------
  var _fieldSeq = 0;
  GL.field = function (labelText, controlEl, wrapCls) {
    if (!controlEl.id) {
      _fieldSeq += 1;
      controlEl.id = "gl-fld-" + _fieldSeq;
    }
    return GL.h("div", wrapCls ? { class: wrapCls } : null,
      GL.h("label", { class: "field", for: controlEl.id, text: labelText }),
      controlEl
    );
  };

  // Modern Slide-Over Form Inspector Drawer (replaces wide horizontal-scroll spreadsheet row editing)
  GL.openFormDrawer = function (opts) {
    var existing = document.getElementById("inspector-drawer-backdrop");
    if (existing) existing.remove();
    var vals = Object.assign({}, opts.values || {});
    var controls = {};
    var closeDrawer = function () {};

    var formBody = GL.h("div", { class: "drawer-form" });
    if (opts.subtitle) {
      formBody.appendChild(GL.h("p", { class: "small muted", style: { marginBottom: "2px" }, text: opts.subtitle }));
    }

    var currentPair = null;
    function flushPair() {
      if (currentPair) { formBody.appendChild(currentPair); currentPair = null; }
    }

    (opts.fields || []).forEach(function (f) {
      var cur = vals[f.key];
      if (cur === null || cur === undefined) cur = f.defaultValue !== undefined ? f.defaultValue : "";
      var el;
      if (f.type === "bool") {
        flushPair();
        var cb = GL.h("input", { type: "checkbox", checked: !!cur });
        controls[f.key] = { get: function () { return cb.checked; }, el: cb };
        var row = GL.h("div", { class: "row spread well", style: { padding: "10px 14px" } },
          GL.h("div", null,
            GL.h("div", { style: { fontWeight: "640", fontSize: "0.89rem", color: "var(--ink)" }, text: f.label }),
            f.help ? GL.h("div", { class: "small muted", text: f.help }) : null
          ),
          GL.h("label", { class: "switch" }, cb, GL.h("span"), GL.h("span", { class: "sr", text: f.label }))
        );
        formBody.appendChild(row);
        return;
      }
      var extraEl = null;
      if (f.type === "select") {
        var rawOpts = typeof f.options === "function" ? f.options() : (f.options || []);
        var emptyText = f.emptyLabel || "(none)";
        el = GL.h("select");
        var seenVals = {};
        var list = [];
        rawOpts.forEach(function (x) {
          var pair = Array.isArray(x) ? [String(x[0]), String(x[1])] : [String(x), x === "" ? emptyText : String(x)];
          if (seenVals[pair[0]]) return;
          seenVals[pair[0]] = true;
          list.push(pair);
        });
        if (String(cur) && !seenVals[String(cur)]) {
          seenVals[String(cur)] = true;
          list.splice(list.length && list[0][0] === "" ? 1 : 0, 0, [String(cur), String(cur)]);
        }
        list.forEach(function (x) {
          el.appendChild(GL.h("option", { value: x[0], selected: x[0] === String(cur), text: x[1] }));
        });
        if (f.allowCustom) {
          var CUSTOM_VAL = "__gl_custom__";
          el.appendChild(GL.h("option", { value: CUSTOM_VAL, text: f.customLabel || "+ New / Custom..." }));
          var customInp = GL.h("input", {
            type: "text",
            class: "hidden",
            "aria-label": f.label + " (custom value)",
            style: { marginTop: "7px" },
            placeholder: f.customPlaceholder || f.placeholder || "Type new value...",
            autocomplete: "off"
          });
          el.addEventListener("change", function () {
            var isCust = el.value === CUSTOM_VAL;
            customInp.classList.toggle("hidden", !isCust);
            if (isCust) setTimeout(function () { customInp.focus(); }, 10);
          });
          extraEl = customInp;
          controls[f.key] = {
            get: function () { return el.value === CUSTOM_VAL ? customInp.value.trim() : el.value; },
            el: el
          };
        } else {
          controls[f.key] = { get: function () { return el.value; }, el: el };
        }
      } else if (f.type === "area") {
        el = GL.h("textarea", {
          rows: f.rows || 2,
          class: f.mono ? "mono" : "",
          placeholder: f.placeholder || "",
          value: String(cur),
          oninput: function () { GL.autosize(el); }
        });
        setTimeout(function () { GL.autosize(el); }, 15);
        controls[f.key] = { get: function () { return el.value.trim(); }, el: el };
      } else if (f.type === "secret") {
        el = GL.h("input", {
          type: "password",
          autocomplete: "new-password",
          placeholder: f.hasSaved ? "(saved, leave blank to keep)" : (f.placeholder || "(none)"),
          value: ""
        });
        controls[f.key] = { get: function () { return el.value; }, el: el, isSecret: true };
      } else {
        el = GL.h("input", {
          type: f.type === "number" ? "number" : "text",
          class: f.mono ? "mono" : "",
          list: f.list || null,
          placeholder: f.placeholder || "",
          value: String(cur),
          autocomplete: "off"
        });
        controls[f.key] = { get: function () { return el.value.trim(); }, el: el };
      }

      var wrapped = GL.field(f.label, el);
      if (extraEl) wrapped.appendChild(extraEl);
      if (f.help) wrapped.appendChild(GL.h("div", { class: "small muted", style: { marginTop: "4px" }, text: f.help }));
      if (f.half) {
        if (!currentPair) currentPair = GL.h("div", { class: "drawer-grid-2" });
        currentPair.appendChild(wrapped);
        if (currentPair.children.length >= 2) flushPair();
      } else {
        flushPair();
        formBody.appendChild(wrapped);
      }
    });
    flushPair();

    var saveBtn = GL.h("button", { type: "submit", class: "btn primary" }, opts.saveLabel || "Save Changes");
    var cancelBtn = GL.h("button", { type: "button", class: "btn", onclick: function () { closeDrawer(); } }, "Cancel");
    var delBtn = opts.onDelete ? GL.h("button", {
      type: "button",
      class: "btn danger",
      onclick: function () {
        Promise.resolve(opts.onDelete()).then(function (didDelete) {
          if (didDelete !== false) closeDrawer();
        }).catch(function (e) { GL.toast(e.message || String(e), "bad"); });
      }
    }, opts.deleteLabel || "Delete") : GL.h("span");

    var foot = GL.h("div", { class: "drawer-foot" },
      delBtn,
      GL.h("div", { class: "row" }, cancelBtn, saveBtn)
    );

    var closeBtn = GL.h("button", { type: "button", class: "seto-round-btn", onclick: function () { closeDrawer(); }, "aria-label": "Close editor" }, GL.icon(GL.ICONS.close, 15));
    var form = GL.h("form", {
      class: "copilot-drawer",
      onclick: function (e) { e.stopPropagation(); },
      onsubmit: function (ev) {
        ev.preventDefault();
        var payload = {};
        Object.keys(controls).forEach(function (k) {
          var c = controls[k];
          var v = c.get();
          if (c.isSecret && !v) return;
          payload[k] = v;
        });
        GL.busy(saveBtn, function () {
          return Promise.resolve(opts.onSave(payload)).then(function (ok) {
            if (ok !== false) closeDrawer();
          });
        }).catch(function (e) { GL.toast(e.message || String(e), "bad"); });
      }
    },
      GL.h("div", { class: "drawer-head" },
        GL.h("strong", { style: { fontSize: "1.05rem", color: "var(--ink)" }, text: opts.title || "Edit Details" }),
        closeBtn
      ),
      formBody,
      foot
    );

    var backdrop = GL.h("div", { class: "copilot-drawer-backdrop", id: "inspector-drawer-backdrop", onclick: function () { closeDrawer(); } }, form);
    document.body.appendChild(backdrop);
    var firstKey = (opts.fields || []).map(function (f) { return f.key; }).filter(function (k) { return controls[k] && controls[k].el && controls[k].el.type !== "checkbox"; })[0];
    closeDrawer = GL.bindDrawer(backdrop, form, opts.title || "Edit Details", null, firstKey ? controls[firstKey].el : closeBtn);
  };

  GL.downloadCsv = function (filename, cols, rows) {
    if (!rows || !rows.length) { GL.toast("No rows to export.", "warn"); return; }
    function esc(v) {
      var s = v === null || v === undefined ? "" : String(v);
      if (/[",\r\n]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
      return s;
    }
    var lines = [cols.map(function (c) { return esc(c.label || c.key); }).join(",")];
    rows.forEach(function (r) {
      lines.push(cols.map(function (c) { return esc(r[c.key]); }).join(","));
    });
    var blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    var url = URL.createObjectURL(blob);
    var a = GL.h("a", { href: url, download: filename });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    GL.toast("Exported " + rows.length + " row(s) to " + filename + ".", "ok");
  };

  GL.bindDrawer = function (backdrop, drawer, label, onClose, initialFocusEl) {
    var prevFocus = document.activeElement;
    var closed = false;
    drawer.setAttribute("role", "dialog");
    drawer.setAttribute("aria-modal", "true");
    drawer.setAttribute("aria-label", label);
    drawer.setAttribute("tabindex", "-1");
    function onKey(e) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        finishClose();
      }
    }
    function finishClose() {
      if (closed) return;
      closed = true;
      document.removeEventListener("keydown", onKey, true);
      if (typeof onClose === "function") onClose();
      if (backdrop.parentNode) backdrop.remove();
      if (prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected) {
        try { prevFocus.focus(); } catch (e) {}
      }
    }
    document.addEventListener("keydown", onKey, true);
    setTimeout(function () {
      var target = initialFocusEl || drawer.querySelector("textarea, input, button, a");
      if (target && typeof target.focus === "function") target.focus();
      else drawer.focus();
    }, 10);
    return finishClose;
  };

  GL.helpBtn = function (sectionQuery, label) {
    return GL.h("button", {
      type: "button",
      class: "btn sm ghost",
      title: "Open quick guide for this page",
      onclick: function () { GL.openHelpDrawer(sectionQuery); }
    }, GL.icon(GL.ICONS.help, 15), label || "How this works");
  };

  GL.openHelpDrawer = function (sectionQuery) {
    var existing = document.getElementById("help-drawer-backdrop");
    if (existing) existing.remove();
    var body = GL.h("div", { class: "seto-scroll", style: { padding: "4px 6px 20px" } }, GL.h("p", { class: "muted", text: "Loading guide..." }));
    var closeDrawer = function () {};
    var closeBtn = GL.h("button", { type: "button", class: "seto-round-btn", onclick: function () { closeDrawer(); }, "aria-label": "Close guide" }, GL.icon(GL.ICONS.close, 15));
    var drawer = GL.h("div", { class: "copilot-drawer", onclick: function (e) { e.stopPropagation(); } },
      GL.h("div", { class: "drawer-head" },
        GL.h("div", { class: "row", style: { gap: "8px" } }, GL.icon(GL.ICONS.book, 18), GL.h("strong", { text: "Operator Guide" })),
        GL.h("div", { class: "row", style: { gap: "6px" } },
          GL.h("a", { class: "btn sm", href: "#/guide", onclick: function () { closeDrawer(); }, text: "Full Guide" }),
          closeBtn
        )
      ),
      body
    );
    var backdrop = GL.h("div", { class: "copilot-drawer-backdrop", id: "help-drawer-backdrop", onclick: function () { closeDrawer(); } }, drawer);
    document.body.appendChild(backdrop);
    closeDrawer = GL.bindDrawer(backdrop, drawer, "Operator Guide", null, closeBtn);

    var p = GL.state.userDocMd ? Promise.resolve({ markdown: GL.state.userDocMd }) : GL.get("/api/docs/user");
    p.then(function (d) {
      GL.state.userDocMd = d.markdown || "";
      GL.clear(body);
      var rendered = GL.renderMarkdown ? GL.renderMarkdown(GL.state.userDocMd) : GL.h("pre", { text: GL.state.userDocMd });
      body.appendChild(rendered);
      if (sectionQuery) {
        var q = String(sectionQuery).toLowerCase();
        var headings = body.querySelectorAll("h1, h2, h3");
        for (var i = 0; i < headings.length; i++) {
          if ((headings[i].textContent || "").toLowerCase().indexOf(q) >= 0) {
            setTimeout(function (el) { el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 30, headings[i]);
            break;
          }
        }
      }
    }).catch(function (e) {
      GL.clear(body).appendChild(GL.empty("Could not load guide", e.message));
    });
  };

  GL.openActivityDrawer = function () {
    var existing = document.getElementById("activity-drawer-backdrop");
    if (existing) existing.remove();
    var listBox = GL.h("div", { class: "seto-scroll", style: { gap: "10px" } }, GL.h("p", { class: "muted", text: "Loading tasks..." }));
    var onlyMine = !GL.isAdmin();
    var closeDrawer = function () {};

    function load() {
      var mineParam = onlyMine ? ("&created_by=" + encodeURIComponent(GL.currentUsername())) : "";
      GL.get("/api/log/tasks?limit=40" + mineParam).then(function (d) {
        GL.clear(listBox);
        var rows = d.rows || [];
        if (!rows.length) {
          listBox.appendChild(GL.empty("No recent tasks", "Tasks you queue from 1-Click Tasks, Videos, Trials, or Command Studio appear here."));
          return;
        }
        rows.forEach(function (t) {
          var canCancel = (t.status === "pending" || !t.status) && (GL.isAdmin() || t.created_by === GL.currentUsername());
          listBox.appendChild(GL.h("div", { class: "wf-card", style: { padding: "13px 15px", gap: "7px" } },
            GL.h("div", { class: "wf-head" },
              GL.h("div", { class: "wf-meta" },
                GL.h("span", { class: "phone-tag", text: t.phone || t.device || "Phone" }),
                GL.h("strong", { text: t.task || t.action }),
                GL.badge(t.status)
              ),
              canCancel ? GL.h("button", {
                type: "button", class: "btn sm danger",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("cancel_my_task", { task_id: t.task_id }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast("Cancelled waiting task.", "ok");
                      load();
                    });
                  });
                }
              }, "Cancel") : null
            ),
            t.value ? GL.h("div", { class: "small muted", style: { overflowWrap: "anywhere" }, text: String(t.value).slice(0, 140) }) : null,
            t.result ? GL.h("div", { class: "small", text: t.result }) : null,
            GL.h("div", { class: "small muted row spread" },
              GL.h("span", { text: (t.created_by ? "By " + t.created_by + " · " : "") + GL.fmtTime(t.created_at || t.finished_at) }),
              GL.h("span", { class: "mono", text: t.batch || "" })
            )
          ));
        });
      }).catch(function (e) {
        GL.clear(listBox).appendChild(GL.empty("Could not load tasks", e.message));
      });
    }

    var filterBtn = GL.h("button", {
      type: "button", class: "btn sm",
      onclick: function () { onlyMine = !onlyMine; filterBtn.textContent = onlyMine ? "Showing: Mine" : "Showing: All Team"; load(); }
    }, onlyMine ? "Showing: Mine" : "Showing: All Team");
    var closeBtn = GL.h("button", { type: "button", class: "seto-round-btn", onclick: function () { closeDrawer(); }, "aria-label": "Close activity" }, GL.icon(GL.ICONS.close, 15));

    var drawer = GL.h("div", { class: "copilot-drawer", onclick: function (e) { e.stopPropagation(); } },
      GL.h("div", { class: "drawer-head" },
        GL.h("div", { class: "row", style: { gap: "8px" } }, GL.icon(GL.ICONS.list, 18), GL.h("strong", { text: "Recent Queue Activity" })),
        GL.h("div", { class: "row", style: { gap: "6px" } },
          filterBtn,
          GL.h("button", { type: "button", class: "btn sm", onclick: load }, "Refresh"),
          closeBtn
        )
      ),
      listBox
    );
    var backdrop = GL.h("div", { class: "copilot-drawer-backdrop", id: "activity-drawer-backdrop", onclick: function () { closeDrawer(); } }, drawer);
    document.body.appendChild(backdrop);
    closeDrawer = GL.bindDrawer(backdrop, drawer, "Recent Queue Activity", null, closeBtn);
    load();
  };

  GL.openCommandPalette = function () {
    if (!GL.state.user) return;
    var existing = document.getElementById("cmdk-backdrop");
    if (existing) { existing.remove(); return; }
    var prevFocus = document.activeElement;
    var isAdmin = GL.isAdmin();
    var items = [];
    (GL.NAV_ITEMS || []).forEach(function (it) {
      if (it.adminOnly && !isAdmin) return;
      items.push({
        label: "Go to " + it.label,
        sub: it.group || "Workspace",
        icon: it.icon || "grid",
        keywords: (it.label + " " + it.route + " " + (it.group || "")).toLowerCase(),
        run: function () { location.hash = "#/" + it.route; }
      });
    });
    items.push(
      { label: GL.getTheme() === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode", sub: "Appearance", icon: GL.getTheme() === "dark" ? "sun" : "moon", keywords: "theme dark light mode appearance", run: function () { GL.toggleTheme(); } },
      { label: "Open Plain-Text Command Drawer", sub: "Quick Action", icon: "terminal", keywords: "chat prompt plain text command assistant", run: function () { if (GL.openCopilotDrawer) GL.openCopilotDrawer(); else location.hash = "#/workspace"; } },
      { label: "View Recent Queue Activity", sub: "Quick Action", icon: "list", keywords: "recent queue activity tasks cancel", run: function () { GL.openActivityDrawer(); } },
      { label: "Open Operator Guide", sub: "Help", icon: "book", keywords: "help docs documentation operator guide", run: function () { GL.openHelpDrawer(); } }
    );

    var activeIdx = 0;
    var filtered = items.slice();
    var listEl = GL.h("div", { class: "cmdk-list", role: "listbox" });
    var inp = GL.h("input", {
      type: "text",
      placeholder: "Jump to a page or run an action...",
      "aria-label": "Quick jump command palette",
      autocomplete: "off"
    });

    function closePalette(restoreFocus) {
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("hashchange", onHashClose);
      if (backdrop.parentNode) backdrop.remove();
      if (restoreFocus !== false && prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected) {
        try { prevFocus.focus(); } catch (e) {}
      }
    }
    function onHashClose() { closePalette(false); }

    function renderList() {
      GL.clear(listEl);
      if (!filtered.length) {
        listEl.appendChild(GL.h("div", { class: "small muted", style: { padding: "16px 14px", textAlign: "center" }, text: "No matching pages or actions." }));
        return;
      }
      if (activeIdx >= filtered.length) activeIdx = 0;
      filtered.forEach(function (it, idx) {
        var btn = GL.h("button", {
          type: "button",
          role: "option",
          "aria-selected": idx === activeIdx ? "true" : "false",
          class: "cmdk-item" + (idx === activeIdx ? " active" : ""),
          onmouseenter: function () {
            activeIdx = idx;
            Array.prototype.forEach.call(listEl.children, function (c, ci) {
              c.classList.toggle("active", ci === activeIdx);
              c.setAttribute("aria-selected", ci === activeIdx ? "true" : "false");
            });
          },
          onclick: function () {
            closePalette(false);
            it.run();
          }
        },
          GL.icon(GL.ICONS[it.icon] || GL.ICONS.grid, 17),
          GL.h("div", { class: "cmdk-item-main", text: it.label }),
          GL.h("span", { class: "cmdk-item-sub", text: it.sub })
        );
        listEl.appendChild(btn);
      });
      var activeNode = listEl.children[activeIdx];
      if (activeNode && activeNode.scrollIntoView) activeNode.scrollIntoView({ block: "nearest" });
    }

    inp.addEventListener("input", function () {
      var q = inp.value.trim().toLowerCase();
      filtered = !q ? items.slice() : items.filter(function (it) { return it.keywords.indexOf(q) >= 0; });
      activeIdx = 0;
      renderList();
    });

    function onKey(e) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePalette(true); return; }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (filtered.length) { activeIdx = (activeIdx + 1) % filtered.length; renderList(); }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (filtered.length) { activeIdx = (activeIdx - 1 + filtered.length) % filtered.length; renderList(); }
      } else if (e.key === "Enter" && filtered[activeIdx]) {
        e.preventDefault();
        e.stopPropagation();
        var chosen = filtered[activeIdx];
        closePalette(false);
        chosen.run();
      }
    }

    var box = GL.h("div", { class: "cmdk-box", role: "dialog", "aria-modal": "true", "aria-label": "Quick jump", onclick: function (e) { e.stopPropagation(); } },
      GL.h("div", { class: "cmdk-head" },
        GL.icon(GL.ICONS.search, 17),
        inp,
        GL.h("span", { class: "cmdk-kbd", text: "ESC" })
      ),
      listEl
    );
    var backdrop = GL.h("div", { class: "cmdk-backdrop", id: "cmdk-backdrop", onclick: function () { closePalette(true); } }, box);
    document.body.appendChild(backdrop);
    document.addEventListener("keydown", onKey, true);
    window.addEventListener("hashchange", onHashClose);
    renderList();
    setTimeout(function () { inp.focus(); }, 0);
  };

  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && String(e.key || "").toLowerCase() === "k") {
      if (!GL.state.user) return;
      e.preventDefault();
      GL.openCommandPalette();
    }
  });

  // ---- small shared pieces --------------------------------------------------------------------------------------------------
  GL.pageHead = function (title, sub, right) {
    return GL.h("div", { class: "page-head row spread" },
      GL.h("div", null, GL.h("h1", { text: title }), sub ? GL.h("p", { class: "sub", text: sub }) : null),
      right || null
    );
  };
  GL.empty = function (title, text) { return GL.h("div", { class: "empty" }, GL.h("b", { text: title }), text || ""); };
  GL.busy = function (btn, fn) {
    if (btn.disabled) return Promise.resolve();
    btn.disabled = true;
    return Promise.resolve().then(fn).then(function (v) { btn.disabled = false; return v; }, function (e) { btn.disabled = false; throw e; });
  };
  GL.problemList = function (problems) {
    if (!problems || !problems.length) return null;
    return GL.h("div", { class: "banner warn", role: "alert" }, GL.h("div", null, GL.h("b", { text: problems.length + (problems.length === 1 ? " issue needs attention:" : " issues need attention:") }),
      GL.h("ul", { style: { margin: "4px 0 0 1.2em", padding: 0 } }, problems.map(function (p) { return GL.h("li", { text: String(p) }); }))));
  };
  GL.planTable = function (plan) {
    if (!plan || !plan.length) return GL.h("p", { class: "muted", text: "Nothing would be queued." });
    var showAcc = plan.some(function (p) { return !!p.account; });
    var heads = showAcc ? ["Phone", "Channel", "Task", "Target / value", "Step"] : ["Phone", "Task", "Target / value", "Step"];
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
