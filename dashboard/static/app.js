/* App shell: named user login, role-filtered navigation rail, budget utility bar, and hash router. */
(function () {
  "use strict";
  var h = GL.h, root = document.getElementById("root");

  // [Label, routeKey, iconName, adminOnly]
  var NAV = [
    ["", [
      ["Command Studio", "workspace", "terminal", false],
      ["Overview", "overview", "grid", false],
      ["1-Click Tasks", "manual", "bolt", false],
      ["Videos", "videos", "video", false],
      ["Feed", "feed", "play", false],
      ["Warmup", "warmup", "flame", false],
      ["Trials", "trials", "key", false],
      ["Handoff", "handoff", "bell", false],
      ["Guide", "guide", "book", false]
    ]],
    ["Admin & Fleet", [
      ["Health & Proxies", "health", "pulse", true],
      ["Users & Audit", "users", "shield", true],
      ["Phones", "phones", "phone", true],
      ["Personas", "personas", "users", true],
      ["Routine", "routine", "clock", true],
      ["QA targets", "qa_targets", "target", true],
      ["Library", "library", "folder", true],
      ["Playbooks", "playbooks", "layers", true],
      ["Settings", "settings", "gear", true]
    ]],
    ["Logs & Billing", [
      ["Tasks", "tasks", "list", true],
      ["Reports", "reports", "list", true],
      ["Runs", "runs", "clock", true],
      ["Phone report", "report", "chart", true],
      ["Costs", "costs", "coin", true]
    ]]
  ];

  var TITLES = { start: "Guide" };
  var ADMIN_ONLY = {};
  GL.NAV_ITEMS = [];
  NAV.forEach(function (g) {
    g[1].forEach(function (i) {
      TITLES[i[1]] = i[0];
      if (i[3]) ADMIN_ONLY[i[1]] = true;
      GL.NAV_ITEMS.push({ label: i[0], route: i[1], icon: i[2], adminOnly: !!i[3], group: g[0] || "Operations" });
    });
  });

  var shell = null, main = null, cleanup = null, loggedIn = false;
  var badgeNodes = {}, agentSubNode = null, budgetNode = null;

  function showLogin(msg) {
    if (cleanup) { cleanup(); cleanup = null; }
    shell = null; loggedIn = false; GL.state.user = null;
    var err = h("div", { class: "err", role: "alert", text: msg || "" });
    var uname = h("input", {
      type: "text", id: "uname", autocomplete: "username",
      placeholder: "Username (blank = admin)", style: { marginBottom: "12px" }
    });
    var pw = h("input", {
      type: "password", id: "pw", autocomplete: "current-password",
      autofocus: true, placeholder: "Enter your password"
    });
    var btn = h("button", {
      type: "submit", class: "btn primary",
      style: { width: "100%", justifyContent: "center", padding: "10px 18px", marginTop: "6px" }
    }, "Sign in");
    var head = h("div", { style: { marginBottom: "20px" } },
      h("div", { class: "hero-mark", style: { width: "42px", height: "42px", marginBottom: "12px" } }, GL.brandMarkSvg(22)),
      h("h1", { text: "GeeLark Studio", style: { fontSize: "1.45rem", marginBottom: "4px" } }),
      h("p", { class: "muted small", text: "Sign in with your Operator or Admin account. Admins manage team accounts under Users & Audit." })
    );
    var form = h("form", {
      onsubmit: function (e) {
        e.preventDefault();
        if (!pw.value) { err.textContent = "Please enter your password."; return; }
        btn.disabled = true; err.textContent = "";
        GL.api("POST", "/api/login", { username: uname.value.trim() || "admin", password: pw.value }).then(function (d) {
          pw.value = "";
          if (d.user) GL.state.user = d.user;
          start();
        }, function (er) {
          err.textContent = GL.explain(er.code, er.data);
          btn.disabled = false;
          pw.select();
        });
      }
    },
      head,
      h("label", { class: "field", for: "uname", text: "Account username" }), uname,
      h("label", { class: "field", for: "pw", text: "Password" }), pw,
      err, btn
    );
    GL.clear(root).appendChild(h("div", { class: "login" },
      GL.themeSwitcher ? h("div", { class: "login-theme-bar" }, GL.themeSwitcher()) : null,
      h("div", { class: "card" }, form)
    ));
    if (location.hash && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", location.pathname + location.search);
    }
    setTimeout(function () { uname.focus(); }, 0);
  }
  GL.onLoggedOut = function () { if (loggedIn) showLogin("Your session ended. Please sign in again."); };

  GL.updateAgentStatus = function (agent) {
    if (!agentSubNode || !agent) return;
    GL.clear(agentSubNode);
    agentSubNode.appendChild(h("span", { class: "status-dot" + (agent.connected ? "" : " off") }));
    agentSubNode.appendChild(document.createTextNode(agent.label || "Ready"));
  };

  function renderBudgetPill(b) {
    if (!budgetNode) return;
    GL.clear(budgetNode);
    if (!b) return;
    var used = Number(b.used_min || 0);
    var lim = b.limit_min;
    if (lim !== null && lim !== undefined && lim > 0) {
      var pct = Math.min(100, Math.round(((used + Number(b.leased_min || 0)) / lim) * 100));
      var cls = pct >= 95 ? "bad" : (pct >= 75 ? "warn" : "");
      budgetNode.appendChild(h("div", { class: "budget-pill", title: "Daily cloud phone-minutes used today (" + (b.timezone || "UTC") + ")" },
        h("span", { text: used + " / " + lim + " min today" }),
        h("div", { class: "budget-track" }, h("div", { class: "budget-fill " + cls, style: { transform: "scaleX(" + (pct / 100) + ")" } }))
      ));
    } else {
      budgetNode.appendChild(h("div", { class: "budget-pill" }, h("span", { text: used + " phone-min today" })));
    }
  }

  GL.refreshSidebarBadges = function () {
    GL.get("/api/overview").then(function (ov) {
      var counts = (ov && ov.counts) || {};
      var map = { handoff: counts.handoff_open || 0, videos: counts.videos_waiting || 0 };
      Object.keys(map).forEach(function (k) {
        var el = badgeNodes[k];
        if (!el) return;
        if (map[k] > 0) { el.textContent = String(map[k]); el.classList.remove("hidden"); }
        else { el.textContent = ""; el.classList.add("hidden"); }
      });
      if (ov && ov.budget) {
        GL.state.lastBudget = ov.budget;
        renderBudgetPill(ov.budget);
      }
    }).catch(function () {});
  };

  function buildShell() {
    badgeNodes = {};
    var isAdmin = GL.isAdmin();
    var user = GL.state.user || { username: "admin", display_name: "Administrator", role: "admin" };
    var nav = h("nav", { class: "nav", "aria-label": "Navigation" });

    var side, menu;
    function closeMobileNav() {
      if (side) side.classList.remove("open");
      if (menu) menu.setAttribute("aria-expanded", "false");
    }

    NAV.forEach(function (g) {
      var visibleItems = g[1].filter(function (i) { return !i[3] || isAdmin; });
      if (!visibleItems.length) return;
      var itemsWrap = h("div", { class: "nav-group-items" });
      visibleItems.forEach(function (i) {
        var badge = (i[1] === "handoff" || i[1] === "videos") ? h("span", { class: "badge-count hidden" }) : null;
        if (badge) badgeNodes[i[1]] = badge;
        itemsWrap.appendChild(h("a", {
          href: "#/" + i[1],
          dataset: { page: i[1] },
          onclick: closeMobileNav
        }, GL.icon(GL.ICONS[i[2]] || GL.ICONS.grid, 17), h("span", { class: "nav-label", text: i[0] }), badge));
      });
      if (!g[0]) {
        nav.appendChild(h("div", { class: "nav-group" }, itemsWrap));
      } else {
        var startCollapsed = (g[0] === "Logs & Billing");
        var grp = h("div", { class: "nav-group" + (startCollapsed ? " collapsed" : "") });
        var hdr = h("button", {
          type: "button",
          class: "nav-group-head",
          "aria-expanded": startCollapsed ? "false" : "true",
          onclick: function () {
            var col = grp.classList.toggle("collapsed");
            hdr.setAttribute("aria-expanded", col ? "false" : "true");
          }
        }, h("span", { text: g[0] }), GL.icon(GL.ICONS.up, 13));
        grp.appendChild(hdr);
        grp.appendChild(itemsWrap);
        nav.appendChild(grp);
      }
    });

    menu = h("button", {
      type: "button",
      class: "menu-btn",
      "aria-expanded": "false",
      onclick: function () {
        var o = side.classList.toggle("open");
        menu.setAttribute("aria-expanded", o ? "true" : "false");
      }
    }, "Menu");

    var initials = String(user.display_name || user.username || "U").slice(0, 2).toUpperCase();
    agentSubNode = h("div", { class: "side-user-handle" }, h("span", { class: "status-dot" }), "@" + (user.username || "admin"));

    var profileCard = h("div", { class: "side-profile" },
      h("div", { class: "side-profile-top" },
        h("div", { class: "side-avatar", text: initials }),
        h("div", { class: "side-user" },
          h("div", { class: "side-user-row" },
            h("div", { class: "side-user-name", text: user.display_name || user.username }),
            h("span", { class: "role-chip" + (isAdmin ? " admin" : ""), text: isAdmin ? "Admin" : "Operator" })
          ),
          agentSubNode
        ),
        h("button", {
          type: "button",
          class: "side-logout",
          title: "Sign out",
          "aria-label": "Sign out",
          onclick: function () { GL.api("POST", "/api/logout").catch(function () {}).then(function () { showLogin(""); }); }
        }, GL.icon(GL.ICONS.logout, 15))
      ),
      h("div", { class: "side-actions" },
        h("button", {
          type: "button",
          class: "side-cta primary",
          onclick: function () {
            closeMobileNav();
            if ((location.hash || "").indexOf("#/workspace") === 0 && GL.startNewWorkspaceChat) {
              GL.startNewWorkspaceChat();
            } else {
              GL.state.activeChatId = null;
              location.hash = "#/workspace";
            }
          }
        }, GL.icon(GL.ICONS.terminal, 13), "Command"),
        h("button", {
          type: "button",
          class: "side-cta",
          onclick: function () { closeMobileNav(); GL.openActivityDrawer(); }
        }, GL.icon(GL.ICONS.list, 13), "Activity")
      )
    );

    side = h("aside", {
      class: "side",
      onkeydown: function (e) {
        if (e.key === "Escape" && side.classList.contains("open")) {
          closeMobileNav();
          if (menu) menu.focus();
        }
      }
    },
      h("div", { class: "brand" },
        h("div", { class: "brand-lockup" }, GL.brandMarkSvg(22), "GEELARK", h("span", { class: "brand-sub", text: isAdmin ? "ADMIN" : "STUDIO" })),
        h("div", { class: "brand-actions" },
          GL.themeToggleBtn ? GL.themeToggleBtn("mobile-only-toggle") : null,
          menu
        )
      ),
      nav,
      GL.themeSwitcher ? h("div", { class: "side-theme-wrap" }, GL.themeSwitcher()) : null,
      profileCard
    );
    main = h("main", { class: "main", id: "main", tabindex: "-1" });
    shell = h("div", { class: "app" }, side, main);
    GL.clear(root).appendChild(shell);
  }

  function route() {
    if (!loggedIn) return;
    var name = (location.hash.replace(/^#\/?/, "") || "overview").split("?")[0] || "overview";
    if (name === "start") name = "guide";
    if (ADMIN_ONLY[name] && !GL.isAdmin()) {
      GL.toast("That page is restricted to Admins.", "warn");
      location.hash = "#/overview";
      return;
    }
    if (!GL.pages[name]) name = "overview";
    if (cleanup) { try { cleanup(); } catch (e) {} cleanup = null; }
    Array.prototype.forEach.call(shell.querySelectorAll(".nav a"), function (a) {
      if (a.dataset.page === name) {
        a.setAttribute("aria-current", "page");
        var grp = a.closest(".nav-group");
        if (grp && grp.classList.contains("collapsed")) {
          grp.classList.remove("collapsed");
          var gh = grp.querySelector(".nav-group-head");
          if (gh) gh.setAttribute("aria-expanded", "true");
        }
      } else {
        a.removeAttribute("aria-current");
      }
    });
    document.title = (TITLES[name] || "Studio") + " - GeeLark Operations Studio";
    GL.clear(main);
    if (name !== "workspace") {
      budgetNode = h("div");
      renderBudgetPill(GL.state.lastBudget);
      main.appendChild(h("div", { class: "top-utility-bar tub" },
        h("div", { class: "row" },
          budgetNode,
          h("button", { type: "button", class: "btn sm ghost tub-btn", "aria-label": "Recent Queue", title: "Recent Queue", onclick: function () { GL.openActivityDrawer(); } }, GL.icon(GL.ICONS.list, 14), h("span", { class: "tub-label", text: "Recent Queue" })),
          GL.openCommandPalette ? h("button", {
            type: "button",
            class: "btn sm ghost tub-btn",
            "aria-label": "Jump to a page or action",
            title: "Jump to any page or run an action (Ctrl+K)",
            onclick: function () { GL.openCommandPalette(); }
          }, GL.icon(GL.ICONS.search, 14), h("span", { class: "tub-label", text: "Jump" }), h("span", { class: "cmdk-kbd", text: "Ctrl K" })) : null
        ),
        h("div", { class: "row" },
          GL.themeToggleBtn ? GL.themeToggleBtn() : null,
          GL.openCopilotDrawer ? h("button", {
            type: "button",
            class: "copilot-pill tub-btn",
            "aria-label": "Plain-Text Command",
            title: "Plain-Text Command",
            onclick: function () { GL.openCopilotDrawer(function () { route(); }); }
          }, h("span", { class: "copilot-pill-mark" }, GL.icon(GL.ICONS.terminal, 12)), h("span", { class: "tub-label", text: "Plain-Text Command" })) : null
        )
      ));
    }
    var pageHost = name === "workspace" ? main : h("div");
    if (name !== "workspace") main.appendChild(pageHost);
    try {
      var c = GL.pages[name](pageHost);
      if (typeof c === "function") cleanup = c;
    } catch (e) {
      pageHost.appendChild(GL.empty("This page hit a problem", String((e && e.message) || e)));
    }
    window.scrollTo(0, 0);
  }

  function start() {
    GL.get("/api/me").then(function (me) {
      if (!me.logged_in) return showLogin("");
      loggedIn = true;
      GL.state.user = me.user || { username: "admin", display_name: "Administrator", role: "admin" };
      GL.state.serverOffsetMs = (me.server_now_ms || Date.now()) - Date.now();
      buildShell();
      return Promise.all([GL.loadLookups(), GL.loadConfig()]).catch(function () {}).then(function () {
        if (GL.state.config && GL.state.config.agent) GL.updateAgentStatus(GL.state.config.agent);
        GL.refreshSidebarBadges();
        // Land on the Overview after sign-in (and for "#/" or no hash), for Admins and Operators alike.
        var hs = location.hash.replace(/^#\/?/, "");
        if (!hs || hs.charAt(0) === "?") location.hash = "#/overview"; else route();
      });
    }, function (e) { showLogin(e.message); });
  }
  window.addEventListener("hashchange", route);
  start();
})();
