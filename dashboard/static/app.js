/* App shell: login, sidebar, hash router. */
(function () {
  "use strict";
  var h = GL.h, root = document.getElementById("root");
  var NAV = [
    ["", [["Start here", "start"]]],
    ["Every day", [["Overview", "overview"], ["Phone report", "report"], ["Handoff", "handoff"]]],
    ["Do something", [["Videos", "videos"], ["Manual", "manual"], ["Warmup", "warmup"], ["Trials", "trials"]]],
    ["Set up", [["Routine", "routine"], ["Feed", "feed"], ["Personas", "personas"], ["QA targets", "qa_targets"], ["Phones", "phones"], ["Library", "library"], ["Playbooks", "playbooks"], ["Settings", "settings"]]],
    ["History", [["Tasks", "tasks"], ["Reports", "reports"], ["Runs", "runs"], ["Costs", "costs"]]]
  ];
  var TITLES = {}; NAV.forEach(function (g) { g[1].forEach(function (i) { TITLES[i[1]] = i[0]; }); });
  var shell = null, main = null, cleanup = null, loggedIn = false;

  function showLogin(msg) {
    if (cleanup) { cleanup(); cleanup = null; }
    shell = null; loggedIn = false;
    var err = h("div", { class: "err", role: "alert", text: msg || "" });
    var pw = h("input", { type: "password", id: "pw", autocomplete: "current-password", autofocus: true });
    var btn = h("button", { type: "submit", class: "btn primary", style: { width: "100%", justifyContent: "center" } }, "Sign in");
    var form = h("form", { onsubmit: function (e) {
      e.preventDefault(); if (!pw.value) { err.textContent = "Please type the password."; return; }
      btn.disabled = true; err.textContent = "";
      GL.api("POST", "/api/login", { password: pw.value }).then(function () { pw.value = ""; start(); }, function (er) { err.textContent = GL.explain(er.code, er.data); btn.disabled = false; pw.select(); });
    } }, h("h1", { text: "GeeLark dashboard", style: { fontSize: "1.3rem", marginBottom: "14px" } }), h("label", { class: "field", for: "pw", text: "Password" }), pw, err, btn);
    GL.clear(root).appendChild(h("div", { class: "login" }, h("div", { class: "card" }, form)));
    setTimeout(function () { pw.focus(); }, 0);
  }
  GL.onLoggedOut = function () { if (loggedIn) showLogin("Your session ended. Please sign in again."); };

  function buildShell() {
    var nav = h("nav", { class: "nav", "aria-label": "Pages" });
    NAV.forEach(function (g) {
      if (g[0]) nav.appendChild(h("h4", { text: g[0] }));
      g[1].forEach(function (i) { nav.appendChild(h("a", { href: "#/" + i[1], dataset: { page: i[1] }, onclick: function () { side.classList.remove("open"); } }, i[0])); });
    });
    var menu = h("button", { type: "button", class: "menu-btn", "aria-expanded": "false", onclick: function () { var o = side.classList.toggle("open"); menu.setAttribute("aria-expanded", o ? "true" : "false"); } }, "Menu");
    var side = h("aside", { class: "side" },
      h("div", { class: "brand" }, h("span", { class: "row", style: { gap: "10px", flexWrap: "nowrap" } }, GL.icon(GL.ICONS.phone, 22), "GeeLark dashboard"), menu),
      nav, h("div", { class: "side-foot" }, h("button", { type: "button", onclick: function () { GL.api("POST", "/api/logout").catch(function () {}).then(function () { showLogin(""); }); } }, "Log out")));
    main = h("main", { class: "main", id: "main", tabindex: "-1" });
    shell = h("div", { class: "app" }, side, main);
    GL.clear(root).appendChild(shell);
  }

  function route() {
    if (!loggedIn) return;
    var name = (location.hash.replace(/^#\/?/, "") || "overview").split("?")[0];
    if (!GL.pages[name]) name = "overview";
    if (cleanup) { try { cleanup(); } catch (e) { } cleanup = null; }
    Array.prototype.forEach.call(shell.querySelectorAll(".nav a"), function (a) { if (a.dataset.page === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    document.title = TITLES[name] + " - GeeLark dashboard";
    GL.clear(main);
    try { var c = GL.pages[name](main); if (typeof c === "function") cleanup = c; }
    catch (e) { main.appendChild(GL.empty("This page hit a problem", String(e && e.message || e))); }
    window.scrollTo(0, 0);
  }

  function start() {
    GL.get("/api/me").then(function (me) {
      if (!me.logged_in) return showLogin("");
      loggedIn = true; buildShell();
      return Promise.all([GL.loadLookups(), GL.loadConfig()]).catch(function () { }).then(function () {
        if (!location.hash) location.hash = "#/overview"; else route();
      });
    }, function (e) { showLogin(e.message); });
  }
  window.addEventListener("hashchange", route);
  start();
})();
