/* Pages: Guide (User + Developer docs), Overview, Users & Audit, Settings, and Admin log tables. */
(function () {
  "use strict";
  var h = GL.h;

  // ---- shared: preview + queue flow, result dialog -------------------------------------------------------------------------
  GL.resultDialog = function (r, title) {
    var kids = [];
    if (r.stage) {
      if (r.ok) {
        kids.push(h("p", null, h("b", { text: r.queued + " task(s) queued and started. " }), "Batch " + r.batch + "."));
        if (r.fire && r.fire.session_url) kids.push(h("p", null, h("a", { href: r.fire.session_url, target: "_blank", rel: "noopener noreferrer", text: "Open remote runner session" })));
      } else if (r.stage === "fire") {
        kids.push(h("div", { class: "banner bad" }, GL.explain((r.fire || {}).error, r.fire)), h("p", { class: "muted", text: "Nothing was queued yet." }));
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
        "The background worker picks up queued tasks automatically."));
      kids.push(GL.problemList(res.problems));
      if (r.marks) kids.push(GL.marksTable(r.marks));
    }
    return GL.dialog({ title: title || "Result", body: h("div", null, kids), buttons: [{ label: "Close", kind: "primary", value: true }] });
  };

  GL.marksTable = function (marks) {
    if (!marks || !marks.length) return null;
    var tb = h("tbody");
    marks.forEach(function (m) { tb.appendChild(h("tr", null, h("td", { text: "Item " + m.row }), h("td", null, GL.badge(m.status)), h("td", { text: m.note || "" }))); });
    return h("div", { class: "table-wrap", style: { maxHeight: "34vh" } }, h("table", { class: "t" }, h("thead", null, h("tr", null, ["Item", "Status", "Details"].map(function (x) { return h("th", { text: x }); }))), tb));
  };

  GL.previewFlow = function (o) {
    return o.dry().then(function (r) {
      if (!r.ok) {
        return GL.dialog({ title: o.title, body: h("div", null, h("div", { class: "banner bad", text: GL.explain(r.error, r) })), buttons: [{ label: "Close", value: false }] });
      }
      var res = r.result || {};
      var plan = res.plan;
      var count = r.marks ? r.marks.filter(function (m) { return m.status === "queued"; }).length : (plan ? plan.length : 0);
      var body = h("div", null, o.intro ? h("p", { class: "muted", text: o.intro }) : null,
        h("p", null, h("b", { text: plan ? plan.length + " task(s) ready to queue." : (count + " item(s) ready to queue.") })),
        GL.problemList(res.problems), plan ? GL.planTable(plan) : GL.marksTable(r.marks));
      return GL.dialog({
        title: o.title,
        body: body,
        buttons: o.real ? [{ label: "Cancel", value: false }, { label: o.okText || "Queue now", kind: "primary", value: true }] : [{ label: "Close", kind: "primary", value: false }]
      }).then(function (yes) {
        if (!yes || !o.real) return;
        return o.real().then(function (rr) {
          if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
          return GL.resultDialog(rr, "Queued");
        });
      });
    }).catch(function (e) { GL.toast(e.message, "bad"); });
  };

  // ---- Dual-Audience Documentation Guide (#/guide & #/start) ---------------------------------------------------------------
  GL.pages.guide = function (box) {
    var activeAudience = "user";
    var tocEl = h("nav", { class: "doc-toc", "aria-label": "Sections" });
    var articleEl = h("article", { class: "doc-article" }, h("p", { class: "muted", text: "Loading guide..." }));
    var tabsBox = h("div");

    function renderTabs() {
      GL.clear(tabsBox);
      if (!GL.isAdmin()) return;
      var seg = h("div", { class: "seg-tabs" },
        h("button", {
          type: "button",
          class: "seg-tab" + (activeAudience === "user" ? " active" : ""),
          onclick: function () { activeAudience = "user"; renderTabs(); loadDoc(); }
        }, "Operator Guide (Non-Technical)"),
        h("button", {
          type: "button",
          class: "seg-tab" + (activeAudience === "developer" ? " active" : ""),
          onclick: function () { activeAudience = "developer"; renderTabs(); loadDoc(); }
        }, "Developer & Admin Guide")
      );
      tabsBox.appendChild(seg);
    }

    function loadDoc() {
      GL.clear(articleEl).appendChild(h("p", { class: "muted", text: "Loading documentation..." }));
      GL.get("/api/docs/" + activeAudience).then(function (d) {
        if (activeAudience === "user") GL.state.userDocMd = d.markdown || "";
        GL.clear(articleEl);
        GL.clear(tocEl);
        var rendered = GL.renderMarkdown(d.markdown || "", {
          onToc: function (items) {
            tocEl.appendChild(h("div", { class: "small muted", style: { fontWeight: "700", padding: "4px 10px 6px", textTransform: "uppercase", letterSpacing: "0.04em" }, text: "On this page" }));
            items.forEach(function (it) {
              tocEl.appendChild(h("a", {
                href: "#" + it.id,
                text: it.title,
                onclick: function (ev) {
                  ev.preventDefault();
                  var target = document.getElementById(it.id);
                  if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
                }
              }));
            });
          }
        });
        articleEl.appendChild(rendered);
      }).catch(function (e) {
        GL.clear(articleEl).appendChild(GL.empty("Could not load documentation", e.message));
      });
    }

    renderTabs();
    box.append(
      GL.pageHead("Documentation & Guide", "Step-by-step instructions for daily team operations" + (GL.isAdmin() ? " and VPS administration." : "."), tabsBox),
      h("div", { class: "doc-layout" }, tocEl, articleEl)
    );
    loadDoc();
  };
  GL.pages.start = GL.pages.guide;

  // ---- Overview ----------------------------------------------------------------------------------------------------------
  GL.pages.overview = function (box) {
    var holder = h("div");
    box.appendChild(holder);
    var timer, dead = false, last = null;
    var proofStrip = (GL.ux && GL.ux.proofGalleryView) ? GL.ux.proofGalleryView({ mode: "filmstrip" }) : null;
    var ovPreflight = (GL.isAdmin() && GL.ux && GL.ux.preflightPill)
      ? GL.ux.preflightPill(function () { return { kind: "routine" }; })
      : null;

    function tile(label, n, cls, hint) {
      return h("div", { class: "tile " + (cls || "") },
        h("div", { class: "n", text: String(n) }),
        h("div", { class: "l", text: label }),
        h("div", { class: "h", text: hint })
      );
    }

    function runnerLabel(r) {
      if (!r) return "Idle";
      if (r.mode === "integrated") return r.running ? "VPS Worker Running" : "VPS Worker Ready";
      if (r.mode === "remote_trigger") return "Remote Trigger Ready";
      if (r.mode === "disabled") return "Runner Disabled";
      return "Standby";
    }

    function draw(d) {
      var isAdmin = GL.isAdmin();
      var t = d.tiles || {}, paused = d.status === "Paused";
      var b = d.budget || {};
      if (d.budget) GL.state.lastBudget = d.budget;

      var rightControls;
      if (isAdmin) {
        var pauseBtn = h("button", {
          type: "button",
          class: "btn-stop " + (paused ? "resume" : ""),
          onclick: function (e) {
            GL.busy(e.currentTarget, function () {
              var go = paused ? GL.confirm({ title: "Resume automation?", text: "Resuming allows queued tasks and daily schedules to start cloud phones again.", okText: "Resume" }) : Promise.resolve(true);
              return go.then(function (yes) {
                if (!yes) return;
                return GL.action("pause", { paused: !paused }).then(function () {
                  GL.toast(paused ? "Automation resumed." : "Paused. No new phones will start.", "ok");
                  return load();
                });
              });
            }).catch(function (er) { GL.toast(er.message, "bad"); });
          }
        }, paused ? "Resume Automation" : "Emergency Pause");
        rightControls = h("div", { class: "row" }, GL.helpBtn("Overview"), pauseBtn);
      } else {
        rightControls = h("div", { class: "row" },
          GL.helpBtn("Overview"),
          h("a", { class: "btn primary", href: "#/manual" }, GL.icon(GL.ICONS.bolt, 15), "1-Click Tasks"),
          h("a", { class: "btn", href: "#/workspace" }, GL.icon(GL.ICONS.terminal, 15), "Plain-Text Command")
        );
      }

      var head = h("div", { class: "card" },
        h("div", { class: "row spread" },
          h("div", null,
            h("div", { class: "row" },
              h("h1", { text: "Operations Overview" }),
              h("span", { class: "pill " + d.status, text: d.status }),
              h("span", { class: "badge b-teal", text: runnerLabel(d.runner) })
            ),
            h("div", { class: "facts" },
              h("span", null, "Next daily schedule: ", h("b", { text: d.next_run })),
              h("span", null, "Latest batch: ", h("b", { text: d.batch })),
              b.limit_min !== null && b.limit_min !== undefined
                ? h("span", null, "Daily phone budget: ", h("b", { text: (b.used_min || 0) + " / " + b.limit_min + " min used" }))
                : h("span", null, "Phone minutes today: ", h("b", { text: (b.used_min || 0) + " min" })),
              h("span", null, "Updated: ", h("b", { text: GL.fmtTime(d.updated) }))
            )
          ),
          rightControls
        )
      );

      var alerts = (d.alerts || []).map(function (a) {
        return h("div", { class: "banner " + (a.level === "bad" ? "bad" : a.level === "warn" ? "warn" : "info"), role: "alert" }, a.text);
      });
      if (d.runner && d.runner.running && t.unfinished > 0) {
        alerts.unshift(h("div", { class: "banner info" },
          h("b", { text: "Background worker active — " }),
          "booting cloud phone in GeeLark (~30–45s Android startup) and executing queued task(s) automatically."
        ));
      }
      if ((d.active_leases || []).length) {
        alerts.unshift(h("div", { class: "banner warn", role: "alert" },
          h("span", null, h("b", { text: d.active_leases.length + " cloud phone(s) currently held open for human verification! " }),
            "Open Handoff before the 5-minute countdown expires. "),
          h("a", { href: "#/handoff", text: "Open Handoff now" })
        ));
      }
      if (isAdmin && (d.phones_not_ready || []).length) {
        alerts.push(h("div", { class: "banner warn" },
          h("span", null, d.phones_not_ready.length + " phone(s) are not marked ready: " + d.phones_not_ready.join(", ") + ". "),
          h("a", { href: "#/phones", text: "Open Phones" })));
      }
      if (d.counts && d.counts.videos_waiting) {
        alerts.push(h("div", { class: "banner info" },
          h("span", null, d.counts.videos_waiting + " drafted video comment(s) are waiting for review. "),
          h("a", { href: "#/videos", text: "Review in Videos" })));
      }
      if (d.counts && d.counts.handoff_open && !(d.active_leases || []).length) {
        alerts.push(h("div", { class: "banner info" },
          h("span", null, d.counts.handoff_open + " Handoff QA item(s) are open. "),
          h("a", { href: "#/handoff", text: "Open Handoff" })));
      }
      if (d.counts && d.counts.trials_expiring) {
        alerts.push(h("div", { class: "banner warn" },
          h("span", null, d.counts.trials_expiring + " active trial(s) expire within 3 days. "),
          h("a", { href: "#/trials", text: "Open Trials" })));
      }

      var tiles = h("div", { class: "tiles" },
        tile("Tasks in Batch", t.tasks || 0, "", (t.phones || 0) + " phone(s) active"),
        tile("Completed", t.done || 0, t.done ? "ok" : "", "finished cleanly"),
        tile("In Queue", t.unfinished || 0, t.unfinished ? "info" : "", "waiting or running"),
        tile("Failed", t.failed || 0, t.failed ? "bad" : "", "needs check"),
        tile("Skipped / Held", t.skipped || 0, t.skipped ? "warn" : "", "safety cap or expired"),
        tile("Minutes Today", t.billed_minutes_today || 0, "", b.remaining_min !== null && b.remaining_min !== undefined ? (b.remaining_min + " min remaining") : "cloud phone runtime")
      );

      var phoneCards;
      if ((d.phones || []).length) {
        phoneCards = h("div", { class: "phone-cards" }, d.phones.map(function (p) {
          var tot = p.tasks || 1;
          var bar = h("div", { class: "progress", role: "img", "aria-label": p.ok + " done of " + p.tasks },
            h("i", { class: "ok", style: { width: (p.ok / tot * 100) + "%" } }),
            h("i", { class: "bad", style: { width: (p.failed / tot * 100) + "%" } }),
            h("i", { class: "other", style: { width: (p.other / tot * 100) + "%" } })
          );
          return h("div", { class: "phone-card" + (p.first_problem ? " problem" : "") },
            h("div", { class: "row spread" },
              h("div", { class: "row", style: { gap: "7px" } },
                h("span", { class: "phone-tag", text: p.phone }),
                p.group ? h("span", { class: "small muted", text: p.group }) : null
              ),
              GL.badge(p.last_result)
            ),
            p.persona ? h("div", { class: "small", style: { fontWeight: "600" }, text: p.persona }) : null,
            bar,
            h("div", { class: "row spread small muted" },
              h("span", { text: p.ok + "/" + p.tasks + " done" + (p.last_task ? " · " + p.last_task : "") }),
              h("span", { class: "tabular", text: p.billed_min + "m" })
            ),
            p.first_problem ? h("div", { class: "small", style: { color: "var(--bad)" }, text: p.first_problem }) : null
          );
        }));
      } else {
        phoneCards = GL.empty("No tasks in the current batch yet", "Queue a 1-Click Task, approve a Video, or run the daily Routine to see live per-phone progress cards here.");
      }

      var actionBtns = isAdmin ? h("div", { class: "row", style: { flexWrap: "wrap", gap: "8px" } },
        ovPreflight ? ovPreflight.el : null,
        h("button", { type: "button", class: "btn primary", onclick: function (e) { GL.busy(e.currentTarget, queueRoutine); } }, "Queue Daily Routine"),
        h("button", { type: "button", class: "btn", onclick: function (e) { GL.busy(e.currentTarget, runNow); } }, "Wake Worker Now"),
        h("button", { type: "button", class: "btn", onclick: function (e) { GL.busy(e.currentTarget, checkAll); } }, "Check Phones Ready")
      ) : h("div", { class: "row" },
        h("a", { class: "btn", href: "#/videos", text: "Open Videos" }),
        h("a", { class: "btn", href: "#/warmup", text: "Open Warmup" }),
        h("a", { class: "btn", href: "#/handoff", text: "Open Handoff" })
      );

      var lr = d.last_run;
      var lastLine = lr ? h("p", { class: "muted small gap-top" }, "Last worker summary (", h("b", { text: lr.run_id }), "): ",
        lr.success + " completed, " + lr.failed + " failed, " + lr.other + " other · finished " + GL.fmtTime(lr.finished) + (lr.notes ? " · " + lr.notes : "")) : null;

      GL.append(GL.clear(holder),
        head,
        alerts.length ? h("div", { class: "gap-top" }, alerts) : null,
        tiles,
        h("div", { class: "card" },
          h("div", { class: "row spread", style: { gap: "10px", flexWrap: "wrap" } }, h("h2", { text: "Phone Activity in Current Batch" }), actionBtns),
          phoneCards,
          lastLine
        ),
        proofStrip ? proofStrip.el : null
      );
    }

    function queueRoutine() {
      return GL.previewFlow({
        title: "Queue the daily routine now",
        intro: "Preview of tasks that will be queued for today's routine.",
        okText: "Queue tasks",
        dry: function () { return GL.action("enqueue_routine", { dry_run: true }); },
        real: function () { return GL.action("enqueue_routine", {}); }
      }).then(load);
    }
    function runNow() {
      var cfg = GL.state.config || {};
      if (!cfg.run_trigger && cfg.runner_mode !== "integrated") {
        return GL.dialog({
          title: "Background worker not configured",
          body: h("p", { text: "Set GEELARK_API_TOKEN in dashboard/.env on the server to enable the integrated VPS cloud-phone worker (or set RUN_URL + RUN_TOKEN for an external trigger)." }),
          buttons: [{ label: "OK", kind: "primary", value: true }]
        });
      }
      return GL.confirm({
        title: "Wake cloud-phone worker now?",
        text: "Waiting tasks in the queue will start executing on their assigned GeeLark cloud phones (billed per minute while powered on).",
        okText: "Start worker"
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("run_routine", {}).then(function (r) {
          if (r.ok) { GL.toast("Worker started.", "ok"); return load(); }
          return GL.dialog({ title: "Could not start worker", body: h("div", { class: "banner bad", text: GL.explain(r.error, r) }), buttons: [{ label: "Close", value: true }] });
        });
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }
    function checkAll() {
      return GL.confirm({
        title: "Check all phones are ready?",
        text: "Queues a short readiness test (YouTube, Chrome, Google login, English Gboard) across every enabled phone outside Hold.",
        okText: "Queue readiness checks"
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("readiness", { run: true }).then(function (r) { return GL.resultDialog(r, "Readiness checks"); });
      }).then(load).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    var loadBusy = false, lastSig = "";
    function load(force) {
      if (loadBusy) return Promise.resolve();
      loadBusy = true;
      return GL.get("/api/overview").then(function (d) {
        loadBusy = false;
        last = d;
        if (dead) return;
        var sig = JSON.stringify([d.status, d.batch, d.next_run, d.tiles, d.budget, d.runner, d.active_leases, d.alerts, d.counts, d.phones]);
        if (force !== false && sig === lastSig) return;
        lastSig = sig;
        draw(d);
      }, function (e) {
        loadBusy = false;
        if (!last) GL.clear(holder).appendChild(GL.empty("Could not load overview", e.message));
      });
    }
    GL.clear(holder).appendChild(h("p", { class: "loading", text: "Loading overview..." }));
    load(false);
    timer = setInterval(function () {
      if (!GL.canAutoRefresh(box)) return;
      load(true);
    }, 5000);
    return function () { dead = true; clearInterval(timer); };
  };

  // ---- Users & Security Audit (#/users, Admin-only) ------------------------------------------------------------------------
  GL.pages.users = function (box) {
    var usersList = h("div", { class: "workflow-list" });
    var auditBox = h("div");
    var unameInp = h("input", { type: "text", placeholder: "e.g. sarah", autocomplete: "off" });
    var dispInp = h("input", { type: "text", placeholder: "Sarah (Morning Shift)", autocomplete: "off" });
    var roleSel = h("select", null,
      h("option", { value: "operator", text: "Operator (Tasks & Handoff)" }),
      h("option", { value: "admin", text: "Admin (Full Access)" })
    );
    var pwInp = h("input", { type: "password", placeholder: "Minimum 8 characters", autocomplete: "new-password" });

    function createUser(ev) {
      ev.preventDefault();
      var u = unameInp.value.trim().toLowerCase();
      var p = pwInp.value;
      if (!u || !p) { GL.toast("Enter both a username and an initial password (8+ chars).", "bad"); return; }
      GL.api("POST", "/api/users", {
        username: u,
        display_name: dispInp.value.trim() || u,
        role: roleSel.value,
        password: p,
        enabled: true
      }).then(function () {
        unameInp.value = ""; dispInp.value = ""; pwInp.value = "";
        GL.toast("Saved account @" + u + ".", "ok");
        loadAll();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function loadUsers() {
      return GL.get("/api/users").then(function (d) {
        GL.clear(usersList);
        var list = d.users || [];
        if (!list.length) {
          usersList.appendChild(GL.empty("No accounts yet", "Create an Operator account above."));
          return;
        }
        list.forEach(function (u) {
          var isSelf = (GL.state.user && GL.state.user.username === u.username);
          usersList.appendChild(h("div", { class: "wf-card" },
            h("div", { class: "wf-head" },
              h("div", { class: "wf-meta" },
                h("strong", { style: { fontSize: "1rem" }, text: u.display_name || u.username }),
                h("span", { class: "mono small muted", text: "@" + u.username }),
                h("span", { class: "badge " + (u.role === "admin" ? "b-teal" : "b-info"), text: u.role === "admin" ? "Admin" : "Operator" }),
                u.enabled ? GL.badge("active") : GL.badge("disabled"),
                isSelf ? h("span", { class: "small muted", text: "(you)" }) : null
              ),
              h("div", { class: "row" },
                h("button", {
                  type: "button", class: "btn sm",
                  onclick: function () {
                    GL.ask({ title: "Reset password for @" + u.username, text: "Enter a new password (8+ characters). Their active browser sessions will be signed out immediately.", secret: true, okText: "Update password" })
                      .then(function (npw) {
                        if (!npw) return;
                        return GL.api("POST", "/api/users", { username: u.username, display_name: u.display_name, role: u.role, enabled: u.enabled, password: npw })
                          .then(function () { GL.toast("Password updated and sessions refreshed.", "ok"); loadAll(); });
                      }).catch(function (e) { GL.toast(e.message, "bad"); });
                  }
                }, "Reset Password"),
                !isSelf ? h("button", {
                  type: "button", class: "btn sm",
                  onclick: function () {
                    var nextRole = u.role === "admin" ? "operator" : "admin";
                    GL.api("POST", "/api/users", { username: u.username, display_name: u.display_name, role: nextRole, enabled: u.enabled })
                      .then(function () { GL.toast("Role changed to " + nextRole + ".", "ok"); loadAll(); })
                      .catch(function (e) { GL.toast(e.message, "bad"); });
                  }
                }, u.role === "admin" ? "Make Operator" : "Make Admin") : null,
                !isSelf ? h("button", {
                  type: "button", class: "btn sm " + (u.enabled ? "" : "primary"),
                  onclick: function () {
                    GL.api("POST", "/api/users", { username: u.username, display_name: u.display_name, role: u.role, enabled: !u.enabled })
                      .then(function () { GL.toast(u.enabled ? "Account disabled and session revoked." : "Account enabled.", "ok"); loadAll(); })
                      .catch(function (e) { GL.toast(e.message, "bad"); });
                  }
                }, u.enabled ? "Disable" : "Enable") : null,
                !isSelf ? h("button", {
                  type: "button", class: "btn sm danger",
                  onclick: function () {
                    GL.confirm({ title: "Delete @" + u.username + "?", text: "Removes this account and revokes any open session.", danger: true, okText: "Delete" })
                      .then(function (yes) {
                        if (!yes) return;
                        return GL.api("DELETE", "/api/users/" + u.id).then(function () { GL.toast("Deleted @" + u.username + ".", "ok"); loadAll(); });
                      }).catch(function (e) { GL.toast(e.message, "bad"); });
                  }
                }, "Delete") : null
              )
            ),
            h("div", { class: "small muted" }, "Last sign-in: " + (u.last_login_at ? GL.fmtTime(u.last_login_at) : "Never") + (u.created_at ? " · Created: " + GL.fmtTime(u.created_at) : ""))
          ));
        });
      });
    }

    var AUDIT_PAGE = 50, auditOffset = 0, auditQ = "", lastAuditRows = [];
    var auditPager = h("div", { class: "pager" });
    var AUDIT_COLS = [
      { key: "timestamp", label: "When", kind: "time" },
      { key: "username", label: "User", kind: "nowrap" },
      { key: "role", label: "Role", kind: "nowrap" },
      { key: "event_type", label: "Event", kind: "nowrap" },
      { key: "resource", label: "Target", kind: "nowrap" },
      { key: "detail", label: "Detail", kind: "clip" },
      { key: "client_ip", label: "IP", kind: "nowrap" }
    ];
    var auditSearch = h("input", {
      type: "search",
      "aria-label": "Filter security audit log",
      placeholder: "Filter user, event, target, IP...",
      style: { maxWidth: "250px" },
      oninput: GL.debounce(function () { auditQ = auditSearch.value.trim(); auditOffset = 0; loadAudit(); }, 250)
    });

    function loadAudit() {
      return GL.get("/api/audit?limit=" + AUDIT_PAGE + "&offset=" + auditOffset + "&q=" + encodeURIComponent(auditQ)).then(function (d) {
        GL.clear(auditBox);
        GL.clear(auditPager);
        var rows = d.rows || [];
        lastAuditRows = rows;
        if (!rows.length) {
          auditBox.appendChild(GL.empty(auditQ ? "No matching audit events" : "No audit events yet",
            auditQ ? "Try a different filter keyword." : "Logins, role checks, settings updates, and task actions are recorded here."));
          return;
        }
        auditBox.appendChild(GL.telemetryList({
          titleFn: function (r) { return (r.event_type || "event") + (r.resource ? (" → " + r.resource) : ""); },
          pills: [
            function (r) { return r.username ? ("@" + r.username) : ""; },
            function (r) { return r.role ? String(r.role).toUpperCase() : ""; }
          ],
          metrics: [
            { key: "client_ip", label: "IP" },
            { key: "timestamp", kind: "time" }
          ],
          details: [{ key: "detail", label: "Detail" }]
        }, rows));
        var total = d.total || rows.length;
        var from = total ? auditOffset + 1 : 0, to = Math.min(auditOffset + AUDIT_PAGE, total);
        auditPager.append(
          h("button", { type: "button", class: "btn sm", disabled: auditOffset <= 0, onclick: function () { auditOffset = Math.max(0, auditOffset - AUDIT_PAGE); loadAudit(); } }, "Previous"),
          h("span", { class: "small", text: "Showing " + from + " to " + to + " of " + total }),
          h("button", { type: "button", class: "btn sm", disabled: auditOffset + AUDIT_PAGE >= total, onclick: function () { auditOffset += AUDIT_PAGE; loadAudit(); } }, "Next")
        );
      });
    }

    function loadAll() {
      loadUsers().catch(function (e) { GL.toast(e.message, "bad"); });
      loadAudit().catch(function () {});
    }

    var form = h("form", { class: "card", onsubmit: createUser },
      h("h2", { text: "Add Team Account" }),
      h("p", { class: "sub", text: "Operators can queue 1-Click Tasks, plain-text commands, Videos, Feed, Warmup, Trials (Sign in with Google & mail.tm), and Handoff checks without accessing proxies, billing, or fleet settings." }),
      h("div", { class: "form-grid" },
        GL.field("Username", unameInp),
        GL.field("Display name", dispInp),
        GL.field("Role", roleSel),
        GL.field("Password", pwInp),
        h("div", null, h("button", { type: "submit", class: "btn primary", style: { width: "100%" } }, "Create Account"))
      )
    );

    box.append(
      GL.pageHead("Users & Security Audit", "Manage named Operator and Admin logins, revoke sessions immediately, and audit activity."),
      form,
      h("div", { class: "gap-top" }, h("h2", { style: { marginBottom: "10px" }, text: "Team Accounts" }), usersList),
      h("div", { class: "card gap-top" },
        h("div", { class: "row spread", style: { marginBottom: "10px" } },
          h("h2", { text: "Recent Security & Action Audit Log" }),
          h("div", { class: "row" },
            auditSearch,
            h("button", { type: "button", class: "btn sm", onclick: function () { GL.downloadCsv("audit_log.csv", AUDIT_COLS, lastAuditRows); } }, "Export CSV"),
            h("button", { type: "button", class: "btn sm", onclick: loadAll }, "Refresh")
          )
        ),
        auditBox,
        auditPager
      )
    );
    loadAll();
  };

  // ---- Telemetry & Activity Logs (Structured Activity Cards by default + optional Compact Table view, Admin-only) -----------
  function logPage(name, cfg) {
    return function (box) {
      var PAGE = 100, offset = 0, q = "", status = "", lastRows = [];
      var viewMode = (cfg.hasProofs && location.hash.indexOf("proofs") >= 0) ? "proofs" : (cfg.defaultView || "feed");
      var proofView = (cfg.hasProofs && GL.ux && GL.ux.proofGalleryView) ? GL.ux.proofGalleryView({ mode: "gallery" }) : null;
      var body = h("div"), pager = h("div", { class: "pager" }), summary = h("div");
      var search = h("input", { type: "search", "aria-label": "Search " + cfg.title, placeholder: cfg.searchHint || "Search...", oninput: GL.debounce(function () { q = search.value.trim(); offset = 0; load(); }, 300) });
      var tools = h("div", { class: "toolbar" }, search);
      var statusSel = null;
      if (cfg.statuses) {
        statusSel = h("select", { "aria-label": "Filter by status", onchange: function () { status = statusSel.value; offset = 0; load(); } }, h("option", { value: "", text: "Any status" }),
          cfg.statuses.map(function (s) { return h("option", { value: s[0], text: s[1] }); }));
        tools.appendChild(statusSel);
      }
      var viewSeg = h("div", { class: "seg-tabs" });
      function renderViewSeg() {
        GL.clear(viewSeg);
        var modes = [["feed", "Activity Cards"], ["table", "Compact Table"]];
        if (proofView) modes.unshift(["proofs", "Proof Gallery"]);
        modes.forEach(function (it) {
          viewSeg.appendChild(h("button", {
            type: "button",
            class: "seg-tab" + (viewMode === it[0] ? " active" : ""),
            onclick: function () { viewMode = it[0]; renderViewSeg(); drawRows(); }
          }, it[1]));
        });
      }
      renderViewSeg();
      tools.appendChild(viewSeg);
      tools.appendChild(h("div", { class: "grow" }));
      tools.appendChild(h("button", { type: "button", class: "btn", onclick: function () { if (viewMode === "proofs" && proofView) proofView.reload(); else load(); } }, "Refresh"));
      tools.appendChild(h("button", { type: "button", class: "btn", onclick: function () { GL.downloadCsv(name + ".csv", cfg.columns, lastRows); } }, "Export CSV"));
      if (cfg.extra) tools.appendChild(cfg.extra(load));
      box.append(GL.pageHead(cfg.title, cfg.sub), tools, summary, body, pager);

      function drawRows() {
        GL.clear(body);
        var isProofs = viewMode === "proofs" && proofView;
        search.classList.toggle("hidden", !!isProofs);
        if (statusSel) statusSel.classList.toggle("hidden", !!isProofs);
        pager.classList.toggle("hidden", !!isProofs);
        summary.classList.toggle("hidden", !!isProofs);
        if (isProofs) {
          body.appendChild(proofView.el);
          return;
        }
        if (!lastRows.length) {
          body.appendChild(GL.empty(q || status ? "No matches" : cfg.emptyTitle, q || status ? "Try a different search or filter." : cfg.emptyText));
          return;
        }
        if (viewMode === "feed" && cfg.feed && GL.telemetryList) {
          body.appendChild(GL.telemetryList(cfg.feed, lastRows));
        } else {
          body.appendChild(GL.dataTable(cfg.columns, lastRows));
        }
      }

      function load() {
        var url = "/api/log/" + name + "?limit=" + PAGE + "&offset=" + offset + "&q=" + encodeURIComponent(q) + "&status=" + encodeURIComponent(status);
        GL.get(url).then(function (d) {
          GL.clear(pager); GL.clear(summary);
          lastRows = d.rows || [];
          lastRows.forEach(function (r) { if (cfg.rowClass) r._cls = cfg.rowClass(r); });
          drawRows();
          if (cfg.summary) { var s = cfg.summary(lastRows); if (s) summary.appendChild(s); }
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
    title: "Tasks Log", sub: "Complete queue history with operator attribution and execution outcomes.", searchHint: "Search phone, task, user, result...", statuses: TASK_ST,
    emptyTitle: "No tasks yet", emptyText: "Tasks appear here when queued.", rowClass: function (r) { return r.status === "failed" || r.status === "error" ? "row-bad" : ""; },
    feed: {
      statusKey: "status",
      phoneKey: "phone",
      channelKey: "account",
      titleFn: function (r) { return r.task || r.action || "Task"; },
      pills: [function (r) { return r.created_by ? ("@" + r.created_by) : ""; }],
      metrics: [
        { key: "attempts", label: "Tries", kind: "num", chip: true },
        { key: "batch", label: "Batch" },
        { key: "created_at", label: "Queued", kind: "time" },
        { key: "finished_at", label: "Done", kind: "time" }
      ],
      details: [
        { key: "value", label: "Target" },
        { key: "result", label: "Outcome" }
      ]
    },
    columns: [
      { key: "created_at", label: "Queued", kind: "time" },
      { key: "created_by", label: "By", kind: "nowrap" },
      { key: "phone", label: "Phone", kind: "nowrap" },
      { key: "account", label: "Channel" },
      { key: "task", label: "Task" },
      { key: "value", label: "Target / value", kind: "clip" },
      { key: "status", label: "Status", kind: "badge" },
      { key: "attempts", label: "Tries", kind: "num" },
      { key: "finished_at", label: "Finished", kind: "time" },
      { key: "result", label: "Result", kind: "clip" },
      { key: "batch", label: "Batch", kind: "nowrap" }
    ],
    extra: function (reload) {
      return h("button", { type: "button", class: "btn danger", onclick: function () {
        GL.confirm({ title: "Cancel every waiting task?", text: "All pending tasks across all users will be marked expired. Tasks already running are unaffected.", okText: "Cancel all waiting", danger: true }).then(function (yes) {
          if (!yes) return; return GL.action("cancel_pending", {}).then(function (r) { GL.toast(r.cancelled + " waiting task(s) cancelled.", "ok"); reload(); });
        }).catch(function (e) { GL.toast(e.message, "bad"); });
      } }, "Cancel All Waiting");
    }
  });
  GL.pages.reports = logPage("reports", {
    title: "Reports & Proof Gallery", sub: "Device-framed visual proof filmstrip, per-step task results, and runtime durations.", searchHint: "Search message, phone, task...",
    hasProofs: true,
    defaultView: "proofs",
    statuses: [["success", "Done"], ["failed", "Failed"], ["skipped", "Skipped"], ["info", "Info"], ["warning", "Warning"], ["error", "Error"]],
    emptyTitle: "No reports yet", emptyText: "Runner events appear here during execution.", rowClass: function (r) { return r.status === "failed" || r.status === "error" ? "row-bad" : ""; },
    feed: {
      statusKey: "status",
      phoneKey: "phone",
      titleFn: function (r) { return (r.task ? (r.task + " · ") : "") + (r.action || "event"); },
      metrics: [
        { key: "duration_s", kind: "num", unit: "s", chip: true, bold: true },
        { key: "attempts", label: "Tries", kind: "num" },
        { key: "run_id", label: "Run" },
        { key: "timestamp", kind: "time" }
      ],
      details: [
        { key: "message", label: "Message" },
        { key: "output", label: "Proof / Output" }
      ]
    },
    columns: [{ key: "timestamp", label: "When", kind: "time" }, { key: "phone", label: "Phone" }, { key: "task", label: "Task" },
      { key: "action", label: "Step" }, { key: "status", label: "Status", kind: "badge" }, { key: "attempts", label: "Tries", kind: "num" },
      { key: "duration_s", label: "Seconds", kind: "num" }, { key: "message", label: "Message", kind: "clip" },
      { key: "output", label: "Proof / output", kind: "clip" }, { key: "run_id", label: "Run" }]
  });
  GL.pages.runs = logPage("runs", {
    title: "Runs", sub: "One summary card per background worker execution pass.", searchHint: "Search run or notes...", emptyTitle: "No runs yet", emptyText: "Summaries appear when a run finishes.",
    feed: {
      titleFn: function (r) { return "Run " + (r.run_id || "pass"); },
      pills: [
        function (r) { return (r.success || 0) + "/" + (r.total || 0) + " succeeded"; },
        function (r) { return r.failed ? (r.failed + " failed") : ""; }
      ],
      metrics: [
        { key: "started", label: "Started", kind: "time" },
        { key: "finished", label: "Finished", kind: "time" }
      ],
      details: [
        { key: "workers", label: "Phones" },
        { key: "notes", label: "Summary" }
      ]
    },
    columns: [{ key: "started", label: "Started", kind: "time" }, { key: "finished", label: "Finished", kind: "time" }, { key: "run_id", label: "Run" },
      { key: "total", label: "Tasks", kind: "num" }, { key: "success", label: "Done", kind: "num" }, { key: "failed", label: "Failed", kind: "num" },
      { key: "other", label: "Other", kind: "num" }, { key: "workers", label: "Phones", kind: "clip" }, { key: "notes", label: "Notes", kind: "clip" }]
  });
  GL.pages.costs = logPage("costs", {
    title: "Costs & Billing Minutes", sub: "Cloud phone runtime minutes and estimated spend per phone session.", searchHint: "Search run, device, note...",
    statuses: [["open", "Open (still on)"], ["closed", "Closed"], ["recovered", "Recovered"], ["estimated", "Estimated"]], emptyTitle: "No billing rows yet", emptyText: "Recorded whenever a cloud phone boots.",
    summary: function (rows) {
      var m = 0, c = 0, cur = ""; rows.forEach(function (r) { m += Number(r.minutes) || 0; c += Number(r.cost) || 0; cur = cur || r.currency; });
      return h("div", { class: "strip" }, h("b", { text: "Displayed sessions: " }), Math.round(m * 10) / 10 + " phone-minutes" + (c ? (", estimated cost " + (Math.round(c * 1000) / 1000) + " " + (cur || "USD")) : "") + " (" + rows.length + " sessions).");
    },
    feed: {
      statusKey: "status",
      phoneKey: "device",
      titleFn: function (r) { return (Math.round((Number(r.minutes) || 0) * 10) / 10) + " min session"; },
      pills: [
        function (r) { return (r.cost !== null && r.cost !== undefined && r.cost !== "") ? ((Math.round(Number(r.cost) * 1000) / 1000) + " " + (r.currency || "USD")) : ""; }
      ],
      metrics: [
        { key: "date", label: "Day" },
        { key: "started", label: "On", kind: "time" },
        { key: "ended", label: "Off", kind: "time" },
        { key: "run_id", label: "Run" }
      ],
      details: [{ key: "note", label: "Note" }]
    },
    columns: [{ key: "date", label: "Day", kind: "nowrap" }, { key: "device", label: "Phone", kind: "nowrap" }, { key: "minutes", label: "Minutes", kind: "num" },
      { key: "cost", label: "Cost", kind: "num" }, { key: "currency", label: "Currency" }, { key: "status", label: "Status", kind: "badge" },
      { key: "started", label: "Started", kind: "time" }, { key: "ended", label: "Ended", kind: "time" }, { key: "run_id", label: "Run" }, { key: "note", label: "Note", kind: "clip" }]
  });
  GL.pages.report = logPage("phone_report", {
    title: "Phone Report", sub: "Per-phone run metrics: ads skipped, app restarts, and first problem.",
    searchHint: "Search phone or problem...", emptyTitle: "No phone reports yet", emptyText: "Appears after worker runs.",
    rowClass: function (r) { return r.failed > 0 ? "row-bad" : r.restarts > 0 ? "row-warn" : ""; },
    feed: {
      phoneKey: "phone",
      titleFn: function (r) { return (r.done || 0) + "/" + (r.tasks || 0) + " tasks completed"; },
      pills: [
        function (r) { return r.failed ? (r.failed + " failed") : ""; },
        function (r) { return r.ads_skipped ? (r.ads_skipped + " ads skipped (" + (r.ads_wait_s || 0) + "s)") : ""; },
        function (r) { return r.restarts ? (r.restarts + " restart(s)") : ""; }
      ],
      metrics: [
        { key: "date", label: "Day" },
        { key: "run_id", label: "Run" }
      ],
      details: [
        { key: "first_problem", label: "First Problem" },
        { key: "problems", label: "All Problems" }
      ]
    },
    columns: [{ key: "date", label: "Day", kind: "nowrap" }, { key: "phone", label: "Phone", kind: "nowrap" }, { key: "tasks", label: "Tasks", kind: "num" },
      { key: "done", label: "Done", kind: "num" }, { key: "failed", label: "Failed", kind: "num" }, { key: "skipped", label: "Skipped", kind: "num" },
      { key: "ads_skipped", label: "Ads skipped", kind: "num" }, { key: "ads_wait_s", label: "Ad wait (s)", kind: "num" },
      { key: "restarts", label: "Restarts", kind: "num" }, { key: "first_problem", label: "First problem", kind: "clip" },
      { key: "problems", label: "All problems", kind: "clip" }, { key: "run_id", label: "Run" }]
  });

  // ---- Settings (Admin-only) -----------------------------------------------------------------------------------------------
  var SET_DEF = {
    enabled: { s: "Schedule", label: "Run the routine every day", t: "toggle" }, run_time: { s: "Schedule", label: "Daily start time", t: "time" },
    timezone: { s: "Schedule", label: "Time zone", t: "text", ph: "e.g. Asia/Dhaka (blank = server default)" }, paused: { s: "Schedule", label: "Pause everything (emergency stop)", t: "toggle" },
    max_cloud_phones: { s: "Spending limits", label: "Phones on at the same time", t: "number" }, max_phone_minutes: { s: "Spending limits", label: "Most minutes per phone, per run", t: "number" },
    daily_phone_minutes: { s: "Spending limits", label: "Most phone-minutes per day", t: "number" }, max_runtime_min: { s: "Spending limits", label: "Longest a run may last (minutes)", t: "number" },
    cost_per_phone_minute: { s: "Spending limits", label: "Price of one phone-minute", t: "number" }, currency: { s: "Spending limits", label: "Currency", t: "text" },
    on_failure: { s: "Run behaviour", label: "When a task fails", t: "select", opts: [["continue", "Keep going"], ["stop", "Skip that phone's remaining tasks"]] }, retries: { s: "Run behaviour", label: "Extra tries for a failed task", t: "number" },
    task_timeout_s: { s: "Run behaviour", label: "Longest one task may take (seconds)", t: "number" }, task_delay_s: { s: "Run behaviour", label: "Pause between tasks (seconds)", t: "number" },
    keep_days: { s: "Run behaviour", label: "Days to keep finished tasks & screenshots", t: "number" }, report_email: { s: "Run behaviour", label: "Email the daily report to", t: "text" },
    max_likes_per_day: { s: "Account safety", label: "Most likes per phone/channel per day", t: "number" }, max_comments_per_day: { s: "Account safety", label: "Most comments per phone/channel per day", t: "number" },
    wait_jitter_pct: { s: "Account safety", label: "Random variation in waits (%)", t: "number" }, tap_jitter_pct: { s: "Account safety", label: "Random variation in taps (%)", t: "number" },
    phone_start_stagger_s: { s: "Account safety", label: "Spread phone start times (seconds)", t: "number" },
    comment_review: { s: "Comments and Gemini", label: "Require human approval before queuing drafted comments", t: "toggle" }, gemini_model: { s: "Comments and Gemini", label: "Gemini model", t: "text" },
    comment_min_confidence: { s: "Comments and Gemini", label: "Minimum Gemini confidence (0 to 1)", t: "number" },
    warmup_platform: { s: "Warmup", label: "Default warmup platform", t: "select", opts: [["YouTube", "YouTube"], ["TikTok", "TikTok"]] },
    warmup_persona_mode: { s: "Warmup", label: "Default persona keywords mode", t: "select", opts: [["Active on Phone", "Active on Phone"], ["Rotate Created", "Rotate Created"], ["Slot 1 - Main", "Slot 1 - Main"], ["Slot 2 - Business", "Slot 2 - Business"], ["Slot 3 - AI & Tech", "Slot 3 - AI & Tech"], ["Slot 4 - Fitness & Lifestyle", "Slot 4 - Fitness & Lifestyle"]] },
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
    handoff_hold_minutes: { s: "Weekly QA Handoff", label: "Handoff billing window before auto power-off (minutes)", t: "number" },
    trial_claim_enabled: { s: "Trials", label: "Allow queueing trial rows without force flag", t: "toggle" },
    trial_days_default: { s: "Trials", label: "Default trial duration (days)", t: "number" },
    doctor_enabled: { s: "Health Doctor & Alerts", label: "Run scheduled Fleet Health Doctor checks", t: "toggle" },
    doctor_auto_heal: { s: "Health Doctor & Alerts", label: "Auto-swap dead phone proxies from spare pool", t: "toggle" },
    doctor_interval_min: { s: "Health Doctor & Alerts", label: "Minutes between health checks", t: "number" },
    doctor_min_balance: { s: "Health Doctor & Alerts", label: "Low-balance alert threshold", t: "number" },
    alert_webhook_url: { s: "Health Doctor & Alerts", label: "Alert webhook URL (Slack / Discord / n8n)", t: "text", ph: "https://hooks.slack.com/services/..." }
  };
  var SET_ORDER = ["Schedule", "Spending limits", "Run behaviour", "Account safety", "Comments and Gemini", "Warmup", "Randomised daily plan", "Weekly QA Handoff", "Trials", "Health Doctor & Alerts", "Other"];

  GL.pages.settings = function (box) {
    var main = h("div"), serverBox = h("div"), sectionCards = [];
    var filterInp = h("input", {
      type: "search",
      "aria-label": "Filter settings",
      placeholder: "Filter settings by name, section, or description...",
      oninput: function () {
        var q = filterInp.value.trim().toLowerCase();
        sectionCards.forEach(function (sc) {
          var vis = 0;
          sc.rows.forEach(function (it) {
            var show = !q || it.hay.indexOf(q) >= 0;
            it.el.classList.toggle("hidden", !show);
            if (show) vis += 1;
          });
          sc.card.classList.toggle("hidden", vis === 0);
        });
      }
    });
    box.append(
      GL.pageHead("Settings", "Changes save automatically when you finish editing a field."),
      h("div", { class: "toolbar" }, filterInp),
      main,
      serverBox
    );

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
        var items = [];
        secs[s].forEach(function (p) {
          var r = p[0], def = p[1];
          var rowEl = h("div", { class: "set-row" }, h("label", { class: "lab", for: "set-" + r.key, text: def.label }), field(r, def), h("div", { class: "help", text: r.help || "" }));
          items.push({ el: rowEl, hay: (s + " " + r.key + " " + def.label + " " + (r.help || "")).toLowerCase() });
          grid.appendChild(rowEl);
        });
        var cardEl = h("div", { class: "card" }, h("h2", { text: s }), grid);
        sectionCards.push({ card: cardEl, rows: items });
        main.appendChild(cardEl);
      });
    }, function (e) { main.appendChild(GL.empty("Could not load settings", e.message)); });

    GL.loadConfig().then(function (c) {
      function row(label, on, good, bad) { return [h("div", { class: "lab" }, h("b", { text: label })), h("div", null, h("span", { class: "badge " + (on ? "b-ok" : "b-warn"), text: on ? "Connected" : "Not set" })), h("div", { class: "help muted", text: on ? good : bad })]; }
      serverBox.appendChild(h("div", { class: "card" }, h("h2", { text: "Server Environment" }),
        h("p", { class: "sub muted", text: "Configured via dashboard/.env or systemd environment variables on the VPS. Secret values are never sent to the browser." }),
        h("div", { class: "kv" }, [
          row("Execution Runner", c.runner_mode === "integrated" || c.run_trigger, "Mode: " + c.runner_mode + " (tasks execute automatically).", "Set GEELARK_API_TOKEN for integrated VPS execution."),
          row("GeeLark API Token", c.geelark_token, "Cloud phone API transport, RPA Warmup, Health Doctor, and Handoff auto-stop enabled.", "Set GEELARK_API_TOKEN in dashboard/.env."),
          row("Gemini API Key", c.gemini_key, "Grounded YouTube comment drafting enabled.", "Set GEMINI_API_KEY for AI comment drafting."),
          row("YouTube Data Key", c.youtube_key, "Existing video comments fetched for duplicate avoidance.", "Optional: set YOUTUBE_API_KEY."),
          row("Alert Webhook", c.alert_webhook, "Slack / Discord / webhook alerts active for health and Handoff gates.", "Optional: set ALERT_WEBHOOK_URL.")
        ]),
        h("p", { class: "small muted gap-top", text: "Studio version " + c.version + " · Time zone: " + c.timezone + "." })));
    }, function () {});
  };
})();
