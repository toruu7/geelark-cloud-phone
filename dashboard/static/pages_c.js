/* Pages: Feed, Trials, Warmup, Handoff (Operator & Admin workflow cards), plus Admin Personas, QA targets, and Health. */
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

  // ---- Feed (Visual Video Pool Cards + Randomised Daily Plan Launcher) ----------------------------------------------------
  GL.pages.feed = function (box) {
    var rows = [], feedQ = "";
    var listEl = h("div", { class: "workflow-list" });
    var countBadge = h("span", { class: "badge b-teal", text: "0 active" });
    var feedSearch = h("input", {
      type: "search",
      "aria-label": "Filter Feed pool",
      placeholder: "Filter URL, phone, or note...",
      oninput: function () { feedQ = feedSearch.value.trim().toLowerCase(); draw(); }
    });
    var targetSel = h("select", { "aria-label": "Target phone or group" });
    var urlInp = h("input", { type: "text", placeholder: "https://www.youtube.com/watch?v=...", autocomplete: "off" });
    var noteInp = h("input", { type: "text", placeholder: "Campaign or topic note (optional)", autocomplete: "off" });

    function fillTargets() {
      GL.clear(targetSel);
      targetSel.appendChild(h("option", { value: "", text: "All enabled phones" }));
      (GL.lookups.phones || []).forEach(function (p) { targetSel.appendChild(h("option", { value: p, text: p + " (Phone)" })); });
      (GL.lookups.groups || []).forEach(function (g) { targetSel.appendChild(h("option", { value: g, text: g + " (Group)" })); });
    }

    function addFeedItem(ev) {
      ev.preventDefault();
      var u = urlInp.value.trim();
      if (!u) { GL.toast("Paste a YouTube video link first.", "bad"); return; }
      GL.api("POST", "/api/table/feed", {
        enabled: true,
        phone: targetSel.value,
        video_link: u,
        note: noteInp.value.trim()
      }).then(function () {
        urlInp.value = ""; noteInp.value = "";
        GL.toast("Added video to Feed pool.", "ok");
        reload();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function draw() {
      GL.clear(listEl);
      var activeN = rows.filter(function (r) { return !!r.enabled; }).length;
      countBadge.textContent = activeN + " active of " + rows.length + " video(s)";
      var vis = !feedQ ? rows : rows.filter(function (r) {
        return [r.phone, r.video_link, r.note].join(" ").toLowerCase().indexOf(feedQ) >= 0;
      });
      if (!vis.length) {
        listEl.appendChild(GL.empty(feedQ ? "No matching Feed videos" : "Feed pool is empty",
          feedQ ? "Try clearing the filter above." : "Add YouTube video links above to build natural daily watch and browse sessions."));
        return;
      }
      vis.forEach(function (r) {
        var sw = h("input", {
          type: "checkbox", checked: !!r.enabled,
          "aria-label": "Include " + (r.video_link || "video") + " in Feed plan",
          onchange: function () {
            GL.api("PUT", "/api/table/feed/" + r.id, { enabled: sw.checked }).then(reload).catch(function (e) {
              sw.checked = !!r.enabled;
              GL.toast(e.message, "bad");
            });
          }
        });
        var editNote = h("input", {
          type: "text",
          "aria-label": "Feed note for " + (r.video_link || "video"),
          value: r.note || "",
          placeholder: "Add optional campaign or topic note...",
          style: { minHeight: "31px", fontSize: "0.84rem" },
          onchange: function () {
            GL.api("PUT", "/api/table/feed/" + r.id, { note: editNote.value.trim() }).then(function () {
              r.note = editNote.value.trim();
              GL.toast("Saved Feed note.", "ok");
            }).catch(function (e) { GL.toast(e.message, "bad"); });
          }
        });
        listEl.appendChild(h("div", { class: "wf-card" + (!r.enabled ? " muted-card" : ""), style: { padding: "14px 18px", gap: "8px" } },
          h("div", { class: "wf-head" },
            h("div", { class: "wf-meta" },
              h("label", { class: "switch", title: "Include in Feed plan" }, sw, h("span")),
              h("span", { class: r.phone ? "phone-tag" : "channel-tag", text: r.phone || "All phones" }),
              safeHttpUrl(r.video_link)
                ? h("a", { href: r.video_link, target: "_blank", rel: "noopener noreferrer", style: { fontWeight: "630", overflowWrap: "anywhere" }, text: r.video_link })
                : h("span", { text: r.video_link || "" })
            ),
            h("button", {
              type: "button", class: "icon-btn del", title: "Remove from Feed", "aria-label": "Remove from Feed",
              onclick: function () {
                GL.confirm({ title: "Remove video from Feed pool?", text: r.video_link || "", danger: true, okText: "Remove" }).then(function (yes) {
                  if (!yes) return;
                  GL.api("DELETE", "/api/table/feed/" + r.id).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
                });
              }
            }, GL.icon(GL.ICONS.trash, 15))
          ),
          editNote
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/feed").then(function (d) {
        rows = (d.rows || []).slice().reverse();
        draw();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Feed", e.message)); });
    }

    function flow(run) {
      return GL.previewFlow({
        title: run ? "Queue & start randomised Feed plan" : "Queue randomised Feed plan",
        okText: run ? "Queue & start worker" : "Queue plan",
        intro: "Builds natural watch/search/Shorts sessions per phone while avoiding recently watched videos.",
        dry: function () { return GL.action("queue_feed", { dry_run: true }); },
        real: function () { return GL.action("queue_feed", { run: !!run, hold_others: false }); }
      });
    }

    fillTargets();
    var addForm = h("form", { class: "card", onsubmit: addFeedItem },
      h("h2", { style: { marginBottom: "10px" }, text: "Add Video to Pool" }),
      h("div", { class: "form-grid" },
        GL.field("YouTube Video Link", urlInp, "span-2"),
        GL.field("Target", targetSel),
        GL.field("Note", noteInp),
        h("div", null, h("button", { type: "submit", class: "btn primary", style: { width: "100%" } }, "Add to Feed"))
      )
    );

    box.append(
      GL.pageHead("Daily Feed Pool", "Curated YouTube links drawn into randomised daily watch and browse sessions.", GL.helpBtn("Feed")),
      addForm,
      h("div", { class: "toolbar gap-top" },
        feedSearch,
        countBadge,
        h("div", { class: "grow" }),
        bt("Preview Today's Plan", "", function () { return GL.previewFlow({ title: "Preview of today's Feed plan", intro: "Dry-run preview.", dry: function () { return GL.action("queue_feed", { dry_run: true }); } }); }),
        bt("Queue Feed Plan", "", function () { return flow(false); }),
        bt("Queue & Run Now", "primary", function () { return flow(true); })
      ),
      listEl
    );
    reload();
  };

  // ---- Trials (Google Sign-In + CAPTCHA Handoff Trial QA Composer & Proof Cards) ------------------------------------------
  GL.pages.trials = function (box) {
    var rows = [];
    var viewLayout = "board"; // "board" | "cards"
    var entryMode = "youtube"; // youtube | direct
    var listEl = h("div", { class: "workflow-list" });
    var layoutSeg = h("div", { class: "theme-seg", role: "group", "aria-label": "Trials layout" });
    var isAdmin = GL.isAdmin();

    function renderTrialLayoutSeg() {
      GL.clear(layoutSeg);
      [["board", "Stage Board"], ["cards", "List Cards"]].forEach(function (m) {
        layoutSeg.appendChild(h("button", {
          type: "button",
          class: "theme-seg-btn" + (viewLayout === m[0] ? " active" : ""),
          onclick: function () { viewLayout = m[0]; renderTrialLayoutSeg(); drawCards(); }
        }, m[1]));
      });
    }

    var phoneSel = h("select", { "aria-label": "Phone" });
    var appInp = h("input", { type: "text", placeholder: "e.g. Zoho CRM", value: "Zoho CRM" });
    var urlInp = h("input", { type: "text", placeholder: "https://www.youtube.com/watch?v=...", autocomplete: "off" });
    var linkNumSel = h("select", { style: { width: "120px" } }, ["1", "2", "3", "4", "5", "6", "7", "8", "9"].map(function (n) {
      return h("option", { value: n, selected: n === "3", text: "Link #" + n });
    }));
    var authSel = h("select", { "aria-label": "Authentication mode" });
    var emailInp = h("input", { type: "text", placeholder: "(optional preferred @gmail.com or alias)", autocomplete: "off" });
    var confirmInp = h("input", {
      type: "text",
      placeholder: "Welcome | Get Started | Dashboard | Home",
      value: "Welcome | Get Started | Dashboard | Home"
    });
    var entrySeg = h("div", { class: "seg-tabs" });
    var linkNumWrap = GL.field("Description Link #", linkNumSel);
    var emailWrap = GL.field("Preferred Account / Alias (optional)", emailInp);
    var authHint = h("span", { class: "small muted" });
    var submitBtn = h("button", { type: "submit", class: "btn primary" }, "Start Google Trial Signup");

    function syncAuthUi() {
      var m = authSel.value || "google_sso";
      if (m === "google_sso") {
        submitBtn.textContent = "Start Google Trial Signup";
        authHint.textContent = "Uses the Google account signed in on the phone — zero passwords stored. Auto-stops after 5m if a CAPTCHA goes unanswered.";
      } else if (m === "mail.tm") {
        submitBtn.textContent = "Start Disposable-Email Trial";
        authHint.textContent = "Creates a disposable mail.tm inbox automatically and polls for OTP codes. Auto-stops after 5m if a CAPTCHA goes unanswered.";
      } else {
        submitBtn.textContent = "Start IMAP Trial Signup";
        authHint.textContent = "Uses your configured shared IMAP inbox / alias for OTP verification. Auto-stops after 5m if a CAPTCHA goes unanswered.";
      }
      emailWrap.classList.toggle("hidden", m === "google_sso" && !isAdmin);
    }
    authSel.addEventListener("change", syncAuthUi);

    function authLabel(mode) {
      var m = String(mode || "").toLowerCase();
      if (m === "google_sso" || m === "google") return "Sign in with Google";
      if (!m || m === "mail.tm") return "mail.tm";
      return mode;
    }

    function fillSelectors() {
      GL.clear(phoneSel);
      var phones = GL.lookups.phones || ["P01"];
      phones.forEach(function (p) { phoneSel.appendChild(h("option", { value: p, text: p })); });
      GL.clear(authSel);
      authSel.appendChild(h("option", { value: "google_sso", selected: true, text: "Sign in with Google (Phone Account)" }));
      authSel.appendChild(h("option", { value: "mail.tm", text: "Disposable Inbox (mail.tm)" }));
      if (isAdmin) {
        authSel.appendChild(h("option", { value: "outlook", text: "Outlook / IMAP Alias (Admin)" }));
        authSel.appendChild(h("option", { value: "imap", text: "Custom IMAP Alias (Admin)" }));
      }
    }

    function renderEntrySeg() {
      GL.clear(entrySeg);
      [["youtube", "Via YouTube Description Link"], ["direct", "Direct Trial URL"]].forEach(function (it) {
        entrySeg.appendChild(h("button", {
          type: "button",
          class: "seg-tab" + (entryMode === it[0] ? " active" : ""),
          onclick: function () {
            entryMode = it[0];
            renderEntrySeg();
            urlInp.placeholder = entryMode === "youtube" ? "https://www.youtube.com/watch?v=..." : "https://example.com/signup";
            linkNumWrap.classList.toggle("hidden", entryMode !== "youtube");
          }
        }, it[1]));
      });
    }

    function submitTrial(ev) {
      ev.preventDefault();
      var rawUrl = urlInp.value.trim();
      if (!rawUrl) { GL.toast("Paste the YouTube video or Trial offer URL first.", "bad"); return; }
      var offerSpec = (entryMode === "youtube" && rawUrl.indexOf("|") < 0)
        ? (rawUrl + " | #" + (linkNumSel.value || "1"))
        : rawUrl;
      var chosenAuth = authSel.value || "google_sso";
      var payload = {
        enabled: true,
        phone: phoneSel.value,
        app: appInp.value.trim() || "Trial QA",
        offer_url: offerSpec,
        otp_inbox: chosenAuth,
        account_email: emailInp.value.trim(),
        success_text: confirmInp.value.trim() || "Welcome | Get Started | Dashboard | Home",
        expires_in_days: "14"
      };
      if (isAdmin && ["google_sso", "mail.tm"].indexOf(chosenAuth) < 0) payload.approved_auth = true;
      GL.api("POST", "/api/table/trials", payload).then(function (created) {
        urlInp.value = "";
        return GL.action("queue_trials", { id: created.id, force: true, run: true, hold_others: false });
      }).then(function (q) {
        if (!q.ok) {
          var errObj = q.fire || q;
          GL.toast("Saved trial check (" + GL.explain(errObj.error || q.error, errObj) + ").", "warn");
        } else {
          GL.toast(chosenAuth === "google_sso"
            ? "Queued Google Sign-In trial check. Watch Handoff if a CAPTCHA appears."
            : "Trial check queued.", "ok");
        }
        if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
        reload();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function buildTrialCard(r, compact) {
      var st = String(r.status || "").toLowerCase();
      var evStr = String(r.evidence || "").trim();
      var shotRef = /^[A-Za-z0-9_.\-]+\/[A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg)$/i.test(evStr) ? ("/api/artifacts/shots/" + evStr) : "";
      var isGoogle = String(r.otp_inbox || "").toLowerCase() === "google_sso" || String(r.otp_inbox || "").toLowerCase() === "google";
      return h("div", { class: "wf-card" + (st === "failed" || st === "error" ? " problem" : (st === "handoff_needed" ? " urgent" : "")) + (compact ? " swimlane-card" : "") },
        h("div", { class: "wf-head" },
          h("div", { class: "wf-meta" },
            h("span", { class: "phone-tag", text: r.phone || "Phone" }),
            h("strong", { style: { fontSize: "0.96rem" }, text: r.app || "Trial QA" }),
            h("span", { class: "badge " + (isGoogle ? "b-teal" : "b-grey"), text: authLabel(r.otp_inbox) }),
            GL.badge(r.status, "Ready to queue")
          ),
          h("div", { class: "row", style: { gap: "5px" } },
            st === "handoff_needed" ? h("a", { class: "btn sm primary", href: "#/handoff" }, GL.icon(GL.ICONS.bell, 14), "Open Handoff") : null,
            shotRef ? h("a", { class: "btn sm", href: shotRef, target: "_blank", rel: "noopener noreferrer", text: "Proof" }) : null,
            (!isGoogle && !r.account_email && (!r.otp_inbox || r.otp_inbox === "mail.tm")) ? h("button", {
              type: "button", class: "btn sm",
              onclick: function (ev) {
                GL.busy(ev.currentTarget, function () {
                  return GL.action("trial_prepare_inbox", { id: r.id }).then(function (res) {
                    if (!res.ok) { GL.toast(res.error || "Could not create inbox.", "bad"); return; }
                    GL.toast("Inbox created: " + res.email, "ok");
                    return reload();
                  });
                });
              }
            }, "Create Inbox") : null,
            !st ? h("button", {
              type: "button", class: "btn sm primary",
              onclick: function (ev) {
                GL.busy(ev.currentTarget, function () {
                  return GL.action("queue_trials", { id: r.id, force: true, run: true, hold_others: false }).then(function (q) {
                    if (!q.ok) {
                      var errObj = q.fire || q;
                      GL.toast(GL.explain(errObj.error || q.error, errObj), "warn");
                    } else {
                      GL.toast("Queued trial check on " + (r.phone || "phone") + ".", "ok");
                    }
                    if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                    return reload();
                  });
                });
              }
            }, "Queue & Run") : null,
            (["error", "failed", "skipped", "handoff_expired", "active", "claimed"].indexOf(st) >= 0) ? h("button", {
              type: "button", class: "btn sm" + (st === "active" || st === "claimed" ? "" : " accent"),
              onclick: function (ev) {
                GL.busy(ev.currentTarget, function () {
                  return GL.api("PUT", "/api/table/trials/" + r.id, { status: "", note: "", claimed_at: "", expires_at: "", evidence: "" }).then(function () {
                    return GL.action("queue_trials", { id: r.id, force: true, run: true, hold_others: false });
                  }).then(function (q) {
                    if (!q.ok) {
                      var errObj = q.fire || q;
                      GL.toast(GL.explain(errObj.error || q.error, errObj), "warn");
                    } else {
                      GL.toast("Re-queued trial check on " + (r.phone || "phone") + ".", "ok");
                    }
                    if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                    return reload();
                  }).catch(function (e) { GL.toast(e.message, "bad"); });
                });
              }
            }, (st === "active" || st === "claimed") ? "Re-run" : "Retry Now") : null,
            (["error", "failed", "skipped", "handoff_needed", "handoff_expired"].indexOf(st) >= 0) ? h("button", {
              type: "button", class: "btn sm",
              onclick: function () {
                GL.api("PUT", "/api/table/trials/" + r.id, { status: "" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
              }
            }, "Reset") : null,
            h("button", {
              type: "button", class: "icon-btn del", title: "Delete trial", "aria-label": "Delete trial check",
              onclick: function () {
                GL.confirm({ title: "Delete this Trial check?", text: (r.app || "") + " on " + (r.phone || ""), danger: true, okText: "Delete" }).then(function (y) {
                  if (!y) return;
                  GL.api("DELETE", "/api/table/trials/" + r.id).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
                });
              }
            }, GL.icon(GL.ICONS.trash, 15))
          )
        ),
        h("div", { class: "small muted", style: { overflowWrap: "anywhere" }, text: "Target: " + (r.offer_url || "") }),
        shotRef ? (compact && GL.ux && GL.ux.deviceFrame
          ? h("div", { style: { display: "flex", justifyContent: "center", padding: "4px 0" } },
              GL.ux.deviceFrame(shotRef, "Trial proof on " + (r.phone || "phone"), {
                mini: true,
                clickable: true,
                onClick: function () { GL.ux.openProofLightbox([{ url: shotRef, phone: r.phone, title: (r.app || "Trial") + " Proof", timestamp: r.claimed_at }], 0); }
              })
            )
          : h("img", { class: "shot-preview", src: shotRef, alt: "Trial proof on " + (r.phone || "phone"), loading: "lazy" })) : null,
        h("div", { class: "row", style: { gap: "10px" } },
          r.account_email ? h("button", {
            type: "button", class: "copy-chip", title: "Click to copy trial email",
            onclick: function () { GL.copyText(r.account_email, "trial email"); }
          }, GL.icon(GL.ICONS.copy, 13), r.account_email) : null,
          r.claimed_at ? h("span", { class: "small muted", text: "Verified: " + r.claimed_at }) : null,
          r.expires_at ? h("span", { class: "small muted", text: "Expires: " + r.expires_at }) : null
        ),
        r.note ? h("div", { class: "small", text: r.note + (r.created_by ? " · By @" + r.created_by : "") }) : null
      );
    }

    function drawCards() {
      GL.clear(listEl);
      if (!rows.length) {
        listEl.appendChild(GL.empty("No Trial checks yet", "Use the guided form above to test an affiliate signup with Sign in with Google and automatic CAPTCHA Handoff."));
        return;
      }
      if (viewLayout === "board" && GL.ux && GL.ux.renderSwimlanes) {
        var colReady = [], colLive = [], colVerified = [], colRetry = [];
        rows.forEach(function (r) {
          var st = String(r.status || "").toLowerCase();
          if (st === "queued" || st === "handoff_needed") colLive.push(buildTrialCard(r, true));
          else if (st === "active" || st === "claimed") colVerified.push(buildTrialCard(r, true));
          else if (st === "handoff_expired" || st === "failed" || st === "error" || st === "expired") colRetry.push(buildTrialCard(r, true));
          else colReady.push(buildTrialCard(r, true));
        });
        listEl.appendChild(GL.ux.renderSwimlanes([
          { title: "Ready to Queue", tone: "neutral", items: colReady, emptyText: "No trials waiting to start" },
          { title: "Running / Handoff", tone: "warn", items: colLive, emptyText: "No trials actively running" },
          { title: "Verified Proof", tone: "ok", items: colVerified, emptyText: "Completed signups appear here" },
          { title: "Timed Out / Retry", tone: "bad", items: colRetry, emptyText: "Zero failed or timed-out runs" }
        ]));
        return;
      }
      rows.forEach(function (r) { listEl.appendChild(buildTrialCard(r, false)); });
    }

    function reload() {
      return GL.get("/api/table/trials").then(function (d) {
        rows = (d.rows || []).slice().reverse();
        drawCards();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Trials", e.message)); });
    }

    renderTrialLayoutSeg();
    fillSelectors();
    renderEntrySeg();
    syncAuthUi();

    var formCard = h("form", { class: "card", onsubmit: submitTrial },
      h("div", { class: "row spread", style: { marginBottom: "12px" } },
        h("h2", { text: "Affiliate Trial Signup (Google Login + CAPTCHA Handoff)" }),
        entrySeg
      ),
      h("div", { class: "strip", style: { marginBottom: "14px", fontSize: "0.87rem" } },
        h("b", { text: "How this works: " }),
        "The phone opens the video description link (or trial URL), taps ",
        h("b", { text: "Sign in with Google" }),
        ", selects the phone's Google account, and fills onboarding details. If a CAPTCHA appears, the phone pauses in ",
        h("a", { href: "#/handoff", text: "Handoff" }),
        " for 5 minutes so you can solve ONLY the CAPTCHA and click ",
        h("b", { text: "CAPTCHA Solved — Resume Trial" }),
        "."
      ),
      h("div", { class: "row", style: { marginBottom: "12px", gap: "6px" } },
        h("span", { class: "small muted", text: "Quick service:" }),
        ["Zoho CRM", "Zoho HelpDesk", "Zoho Accounting"].map(function (svc) {
          return h("button", {
            type: "button", class: "seto-chip",
            onclick: function () { appInp.value = svc; }
          }, svc);
        })
      ),
      h("div", { class: "form-grid" },
        GL.field("Phone", phoneSel),
        GL.field("Service Name", appInp),
        GL.field("Video or Trial Link", urlInp, "span-2"),
        linkNumWrap,
        GL.field("Login Mode", authSel),
        emailWrap,
        GL.field("Confirmation Phrases (|-separated)", confirmInp)
      ),
      h("div", { class: "row spread gap-top" },
        authHint,
        submitBtn
      )
    );

    box.append(
      GL.pageHead("Trials", "Automated Google Sign-In trial signups with instant 5-minute CAPTCHA Handoff & 1-click resume.",
        h("div", { class: "row", style: { gap: "8px" } }, layoutSeg, GL.helpBtn("Trial"))),
      formCard,
      h("div", { class: "toolbar gap-top" },
        bt("Queue Pending Trials", "", function () { return GL.action("queue_trials", { force: true, run: true, hold_others: false }).then(reload); }),
        bt("Refresh", "", reload)
      ),
      listEl
    );
    reload();
    var trialPollBusy = false;
    var pollTimer = setInterval(function () {
      if (trialPollBusy || !GL.canAutoRefresh(box)) return;
      var anyLive = rows.some(function (r) { var s = String(r.status || "").toLowerCase(); return s === "queued" || s === "handoff_needed"; });
      if (anyLive) {
        trialPollBusy = true;
        reload().then(function () { trialPollBusy = false; }, function () { trialPollBusy = false; });
      }
    }, 10000);
    return function () { clearInterval(pollTimer); };
  };

  // ---- Warmup (Visual Phone Warmup Cards + Role-Safe Launcher) ------------------------------------------------------------
  GL.pages.warmup = function (box) {
    var rows = [];
    var selectedWarmupIds = {};
    var summaryStrip = h("div", { class: "tiles" });
    var cardsEl = h("div", { class: "workflow-list" });
    var cfg = GL.state.config || {};
    var warmupTimeline = (GL.ux && GL.ux.scheduleTimelineCard) ? GL.ux.scheduleTimelineCard("warmup") : null;

    var platSel = h("select", { "aria-label": "Warmup platform", style: { minWidth: "130px" } },
      ["YouTube", "TikTok"].map(function (p) { return h("option", { value: p, text: p + " Warmup" }); }));
    var modeSel = h("select", { "aria-label": "Persona keywords mode" },
      (GL.lookups.warmup_modes || ["Active on Phone", "Rotate Created", "Slot 1 - Main", "Slot 2 - Business", "Slot 3 - AI & Tech", "Slot 4 - Fitness & Lifestyle"]).map(function (m) {
        return h("option", { value: m, text: "Keywords: " + m });
      }));

    if (GL.isAdmin()) {
      GL.get("/api/settings").then(function (d) {
        (d.rows || []).forEach(function (r) {
          if (r.key === "warmup_persona_mode" && r.value) modeSel.value = r.value;
          if (r.key === "warmup_platform" && r.value) platSel.value = r.value;
        });
      }).catch(function () {});
    }

    var warmupPreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () {
      return { kind: "warmup", platform: platSel.value };
    }) : null;
    platSel.addEventListener("change", function () { if (warmupPreflight) warmupPreflight.refresh(); draw(); });

    function selectedWarmupList() {
      return rows.filter(function (r) { return !!selectedWarmupIds[r.id]; }).map(function (r) { return r.id; });
    }
    var warmupBulkDock = (GL.ux && GL.ux.createBulkDock) ? GL.ux.createBulkDock({
      singular: "phone",
      plural: "phones",
      onClear: function () { selectedWarmupIds = {}; draw(); },
      actions: [
        {
          label: "Start Selected",
          primary: true,
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "start_selected", ids: ids, platform: platSel.value, persona_mode: modeSel.value }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Scheduled warmup on " + (res.scheduled || ids.length) + " selected phone(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Enable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: true }).then(function () {
              GL.toast("Enabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Disable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: false }).then(function () {
              GL.toast("Disabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Set Video/Min Count...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Count", text: "Enter videos/minutes count (1–60) for " + ids.length + " selected phone(s).", label: "Count", value: "5", okText: "Apply Count" }).then(function (v) {
              if (!v) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_count", ids: ids, videos_or_min: v }).then(function () {
                GL.toast("Updated warmup count across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        },
        {
          label: "Set Keywords...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Keywords", text: "Comma-separated search phrases for " + ids.length + " selected phone(s).", label: "Keywords", okText: "Save Keywords" }).then(function (kw) {
              if (kw === null) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_keywords", ids: ids, keywords: kw }).then(function () {
                GL.toast("Updated keywords across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        }
      ]
    }) : null;

    function tile(l, n, cls, sub) {
      return h("div", { class: "tile " + (cls || "") }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: l }), h("div", { class: "h", text: sub }));
    }

    function draw() {
      if (warmupBulkDock) warmupBulkDock.sync(selectedWarmupList());
      GL.clear(summaryStrip);
      var on = rows.filter(function (r) { return r.enabled; }).length;
      var done = rows.filter(function (r) { return String(r.status || "").toLowerCase() === "completed"; }).length;
      var running = rows.filter(function (r) { var s = String(r.status || "").toLowerCase(); return s === "waiting" || s === "in progress"; }).length;
      var failed = rows.filter(function (r) { var s = String(r.status || "").toLowerCase(); return s.indexOf("fail") === 0 || s.indexOf("error") === 0; }).length;
      var totalSec = 0; rows.forEach(function (r) { totalSec += Number(r.duration_s) || 0; });
      summaryStrip.append(
        tile("Enabled Phones", on, "", "of " + rows.length + " synced"),
        tile("Completed", done, done ? "ok" : "", "finished warmup"),
        tile("Active / Waiting", running, running ? "info" : "", "in GeeLark RPA"),
        tile("Failed", failed, failed ? "bad" : "", "needs check"),
        tile("Runtime Min", Math.round(totalSec / 6) / 10, "", "RPA minutes")
      );

      GL.clear(cardsEl);
      if (!rows.length) {
        cardsEl.appendChild(GL.empty("No phones synced into Warmup yet", "Click Sync Phones & Keywords above to load your fleet and active channel search phrases in one click."));
        return;
      }
      rows.forEach(function (r) {
        var shotUrl = safeHttpUrl(r.youtube_shot) || safeHttpUrl(r.links);
        var sw = h("input", {
          type: "checkbox", checked: !!r.enabled,
          "aria-label": "Include " + (r.phone || "phone") + " in next Warmup launch",
          onchange: function () {
            GL.api("PUT", "/api/table/warmup/" + r.id, { enabled: sw.checked }).then(reload).catch(function (e) {
              sw.checked = !!r.enabled;
              GL.toast(e.message, "bad");
            });
          }
        });
        var countInp = h("input", {
          type: "number",
          min: "1",
          max: "60",
          "aria-label": "Warmup count for " + (r.phone || "phone"),
          value: String(r.videos_or_min || "5"),
          style: { width: "74px", minHeight: "30px", padding: "4px 8px", fontSize: "0.84rem" },
          onchange: function () {
            var nv = countInp.value.trim() || "5";
            GL.api("PUT", "/api/table/warmup/" + r.id, { videos_or_min: nv }).then(function () {
              r.videos_or_min = nv;
              GL.toast("Updated count for " + (r.phone || "phone") + ".", "ok");
            }).catch(function (e) { GL.toast(e.message, "bad"); });
          }
        });
        var kwInp = h("input", {
          type: "text",
          "aria-label": "Search keywords for " + (r.phone || "phone"),
          value: r.keywords || "",
          placeholder: "Comma-separated search phrases...",
          style: { minHeight: "32px", fontSize: "0.85rem" },
          onchange: function () {
            var nk = kwInp.value.trim();
            GL.api("PUT", "/api/table/warmup/" + r.id, { keywords: nk }).then(function () {
              r.keywords = nk;
              GL.toast("Saved keywords for " + (r.phone || "phone") + ".", "ok");
            }).catch(function (e) { GL.toast(e.message, "bad"); });
          }
        });
        var selCb = h("input", {
          type: "checkbox",
          checked: !!selectedWarmupIds[r.id],
          "aria-label": "Select " + (r.phone || "phone") + " for bulk action",
          onchange: function () {
            selectedWarmupIds[r.id] = selCb.checked;
            wCardEl.classList.toggle("is-selected", selCb.checked);
            if (warmupBulkDock) warmupBulkDock.sync(selectedWarmupList());
          }
        });
        var wCardEl = h("div", { class: "wf-card" + (!r.enabled ? " muted-card" : "") + (selectedWarmupIds[r.id] ? " is-selected" : ""), style: { padding: "14px 18px", gap: "9px" } },
          h("div", { class: "wf-head" },
            h("div", { class: "wf-meta" },
              selCb,
              h("label", { class: "switch", title: "Include phone in next Warmup launch" }, sw, h("span")),
              h("span", { class: "phone-tag", text: r.phone || "Phone" }),
              r.persona_channel ? h("span", { class: "channel-tag", text: r.persona_channel }) : null,
              h("span", { class: "row", style: { gap: "5px" } },
                countInp,
                h("span", { class: "small muted", text: platSel.value === "TikTok" ? "min" : "videos" })
              ),
              r.status ? GL.badge(r.status) : h("span", { class: "badge b-grey", text: r.enabled ? "Ready" : "Off" })
            ),
            h("div", { class: "row small muted" },
              r.scheduled_time ? h("span", { text: "Start: " + r.scheduled_time }) : null,
              r.phone_state ? h("span", { text: r.phone_state }) : null,
              shotUrl ? h("a", { class: "btn sm", href: shotUrl, target: "_blank", rel: "noopener noreferrer", text: "Proof Screenshot" }) : null,
              r.phone ? h("button", {
                type: "button", class: "btn sm",
                title: "Start warmup on " + r.phone + " only",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("warmup_start", { platform: platSel.value, persona_mode: modeSel.value, phones: [r.phone] }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast("Scheduled warmup on " + r.phone + ".", "ok");
                      return reload();
                    });
                  });
                }
              }, "Run Phone") : null
            )
          ),
          kwInp
        );
        cardsEl.appendChild(wCardEl);
      });
    }

    function reload() {
      return GL.get("/api/table/warmup").then(function (d) {
        rows = d.rows || [];
        draw();
        if (warmupTimeline) warmupTimeline.refresh();
        if (warmupPreflight) warmupPreflight.refresh();
      }).catch(function (e) { GL.clear(cardsEl).appendChild(GL.empty("Could not load Warmup", e.message)); });
    }

    function syncPhones() {
      return GL.action("warmup_sync_phones", { persona_mode: modeSel.value }).then(function (r) {
        GL.toast("Synced phones (" + (r.added || 0) + " added, " + (r.updated || 0) + " updated).", "ok");
        return reload();
      });
    }
    function startWarmup() {
      return GL.confirm({
        title: "Start " + platSel.value + " warmup?",
        text: "Schedules staggered GeeLark RPA warmup sessions across all enabled phones (billed per minute while each phone runs).",
        okText: "Start Warmup"
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("warmup_start", { platform: platSel.value, persona_mode: modeSel.value }).then(function (r) {
          if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
          GL.toast("Scheduled " + r.scheduled + " warmup session(s).", "ok");
          if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
          return reload();
        });
      });
    }
    function refreshStatus() {
      return GL.action("warmup_refresh", {}).then(function (r) {
        if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
        GL.toast("Updated " + (r.updated || 0) + " phone(s): " + (r.done || 0) + " completed, " + (r.running || 0) + " active.", "ok");
        return reload();
      });
    }
    function cancelWarmup() {
      return GL.confirm({
        title: "Cancel active warmups & stop phones?",
        text: "Cancels waiting/running RPA warmup tasks and powers off listed cloud phones.",
        okText: "Cancel & Power Off", danger: true
      }).then(function (yes) {
        if (!yes) return;
        return GL.action("warmup_cancel", {}).then(function (r) {
          if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
          GL.toast("Cancelled " + (r.cancelled || 0) + " task(s) and powered off phones.", "ok");
          return reload();
        });
      });
    }

    box.appendChild(GL.pageHead("Channel Warmup", "Schedule staggered YouTube or TikTok browsing sessions tailored to each persona's keywords.", GL.helpBtn("Warmup")));
    if (!cfg.geelark_token) {
      box.appendChild(h("div", { class: "banner warn" }, h("b", { text: "GEELARK_API_TOKEN is not set on the server yet. " }), "Ask an Admin to configure it before launching RPA sessions."));
    }
    box.append(
      summaryStrip,
      warmupTimeline ? warmupTimeline.el : null,
      h("div", { class: "toolbar" },
        platSel, modeSel,
        warmupPreflight ? warmupPreflight.el : null,
        h("div", { class: "grow" }),
        bt("Select All", "sm", function () { rows.forEach(function (r) { selectedWarmupIds[r.id] = true; }); draw(); }),
        bt("Sync Phones & Keywords", "", syncPhones),
        bt("Start Warmup", "primary", startWarmup),
        bt("Refresh Status", "", refreshStatus),
        bt("Cancel & Power Off", "danger", cancelWarmup)
      ),
      cardsEl
    );
    reload();
    var warmupPollBusy = false;
    var timer = setInterval(function () {
      if (warmupPollBusy || !GL.canAutoRefresh(box)) return;
      var anyActive = rows.some(function (r) { var s = String(r.status || "").toLowerCase(); return s === "waiting" || s === "in progress"; });
      if (anyActive) {
        warmupPollBusy = true;
        reload().then(function () { warmupPollBusy = false; }, function () { warmupPollBusy = false; });
      }
    }, 18000);
    return function () { clearInterval(timer); if (warmupBulkDock) warmupBulkDock.destroy(); };
  };

  // ---- Handoff (Timed 5-Minute Billing Window Cards + Claim Lock + OTP Helper) --------------------------------------------
  GL.pages.handoff = function (box) {
    var rows = [];
    var tab = "open"; // open | done
    var serverOffsetMs = GL.state.serverOffsetMs || 0;
    var listEl = h("div", { class: "workflow-list" });
    var tabsBox = h("div");
    var timerNodes = [];

    function calibratedNowMs() {
      return Date.now() + serverOffsetMs;
    }

    function formatCountdown(isoExp, leaseState) {
      var st = String(leaseState || "").toLowerCase();
      if (st === "expired") return { text: "Timed out — phone powered off", cls: "bad" };
      if (!isoExp) return null;
      var expMs = new Date(isoExp).getTime();
      if (isNaN(expMs)) return null;
      var remSec = Math.max(0, Math.floor((expMs - calibratedNowMs()) / 1000));
      if (remSec <= 0) return { text: "00:00 — powering off phone...", cls: "bad" };
      if (remSec >= 3600) {
        var hh = Math.floor(remSec / 3600);
        var rm = Math.floor((remSec % 3600) / 60);
        return { text: hh + "h " + rm + "m left before auto power-off", cls: "" };
      }
      var mm = String(Math.floor(remSec / 60)).padStart(2, "0");
      var ss = String(remSec % 60).padStart(2, "0");
      var cls = remSec <= 35 ? "bad" : (remSec <= 95 ? "warn" : "");
      return { text: mm + ":" + ss + " left before auto power-off", cls: cls };
    }

    function tickTimers() {
      if (!timerNodes.length || document.visibilityState !== "visible") return;
      var shouldReload = false;
      timerNodes.forEach(function (item) {
        var info = formatCountdown(item.exp, item.state);
        if (!info) return;
        if (item.el.textContent !== info.text) item.el.textContent = info.text;
        var nextCls = "timer-pill " + info.cls;
        if (item.el.className !== nextCls) item.el.className = nextCls;
        if (info.text.indexOf("00:00") === 0 && !item.triggered) {
          item.triggered = true;
          shouldReload = true;
        }
      });
      if (shouldReload) setTimeout(reload, 3500);
    }

    function renderTabs() {
      GL.clear(tabsBox);
      var openN = rows.filter(function (r) { return !r.done; }).length;
      var doneN = rows.filter(function (r) { return !!r.done; }).length;
      tabsBox.appendChild(h("div", { class: "seg-tabs" },
        h("button", {
          type: "button", class: "seg-tab" + (tab === "open" ? " active" : ""),
          onclick: function () { tab = "open"; renderTabs(); renderCards(); }
        }, "Open Checks (" + openN + ")"),
        h("button", {
          type: "button", class: "seg-tab" + (tab === "done" ? " active" : ""),
          onclick: function () { tab = "done"; renderTabs(); renderCards(); }
        }, "Completed (" + doneN + ")")
      ));
    }

    function renderCards() {
      GL.clear(listEl);
      timerNodes = [];
      var visible = rows.filter(function (r) { return tab === "open" ? !r.done : !!r.done; });
      if (!visible.length) {
        listEl.appendChild(GL.empty(
          tab === "open" ? "No open Handoff checks" : "No completed items yet",
          tab === "open" ? "When a Trial hits a human verification screen or a weekly QA check rotates in, it appears here with a 5-minute billing safety timer." : "Completed Handoff items appear here."
        ));
        return;
      }

      visible.forEach(function (r) {
        var lState = String(r.lease_state || "").toLowerCase();
        var isResuming = !r.done && lState === "resuming";
        var isGateHandoff = Boolean(r.trial_id || r.hold_expires_at || lState);
        var isPhoneOpen = Boolean(!r.done && (r.hold_expires_at || lState === "handoff_open" || lState === "claimed"));
        var wText = String(r.what_to_do || "");
        var resumeBtnLabel = wText.indexOf("[Email OTP Handoff") === 0
          ? "OTP Entered — Resume Trial"
          : (wText.indexOf("[Onboarding Step Handoff") === 0 ? "Step Done — Resume Trial" : "CAPTCHA Solved — Resume Trial");

        var timerBadge = null;
        if (!r.done && (r.hold_expires_at || lState === "expired")) {
          var cd = formatCountdown(r.hold_expires_at, lState);
          if (cd) {
            timerBadge = h("span", { class: "timer-pill " + cd.cls, text: cd.text });
            timerNodes.push({ el: timerBadge, exp: r.hold_expires_at, state: lState });
          }
        }

        var shotImg = null;
        if (r.screenshot && r.screenshot.indexOf("/") > 0) {
          shotImg = h("a", { href: "/api/artifacts/shots/" + r.screenshot, target: "_blank", rel: "noopener noreferrer", title: "Open full screenshot" },
            h("img", {
              class: "shot-preview",
              src: "/api/artifacts/shots/" + r.screenshot,
              alt: "Phone verification screen on " + (r.phone || "cloud phone"),
              loading: "lazy"
            })
          );
        }

        listEl.appendChild(h("div", { class: "wf-card" + (!r.done && (r.hold_expires_at || isResuming) ? " urgent" : "") },
          h("div", { class: "wf-head" },
            h("div", { class: "wf-meta" },
              h("span", { class: "phone-tag", text: r.phone || "Phone" }),
              r.channel ? h("span", { class: "channel-tag", text: r.channel }) : null,
              r.claimed_by ? h("span", { class: "badge b-teal", text: "Claimed by @" + r.claimed_by }) : null,
              r.qa_status ? GL.badge(r.done ? "completed" : (lState || "open")) : null,
              timerBadge
            ),
            !r.done ? h("div", { class: "row" },
              isPhoneOpen ? h("button", {
                type: "button", class: "btn sm",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_claim", { id: r.id }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast("Claimed check and extended phone window by +5 minutes.", "ok");
                      return reload();
                    });
                  });
                }
              }, "I'm on it (+5 min)") : null,
              (isGateHandoff && !isResuming && lState !== "expired") ? h("button", {
                type: "button", class: "btn sm accent",
                title: "Click right after completing the verification step on the phone so automation finishes verification & saves proof",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_resume", { id: r.id }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast("Resuming trial automation on " + (r.phone || "phone") + " — finishing Google sign-in & verification.", "ok");
                      if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                      return reload();
                    });
                  });
                }
              }, GL.icon(GL.ICONS.play, 13), resumeBtnLabel) : null,
              isPhoneOpen ? h("button", {
                type: "button", class: "btn sm",
                title: "Pull a fresh screenshot from the open cloud phone",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_screenshot", { id: r.id }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast("Updated live phone screenshot.", "ok");
                      return reload();
                    });
                  });
                }
              }, GL.icon(GL.ICONS.refresh, 13), "Refresh Screen") : null,
              (!isGateHandoff && !r.temp_email) ? h("button", {
                type: "button", class: "btn sm",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_prep", { id: r.id }).then(function (res) {
                      if (!res.ok) { GL.toast(res.error || "Could not prepare inbox.", "bad"); return; }
                      GL.toast("Disposable inbox ready: " + res.temp_email, "ok");
                      return reload();
                    });
                  });
                }
              }, "Prep Phone & Inbox") : null,
              r.temp_email ? h("button", {
                type: "button", class: "btn sm",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_otp", { id: r.id }).then(function (res) {
                      if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                      GL.toast(res.found ? res.otp_or_link : "No verification email yet — wait 10s and try again.", res.found ? "ok" : "");
                      return reload();
                    });
                  });
                }
              }, GL.icon(GL.ICONS.inbox, 14), "Fetch OTP / Link") : null,
              h("button", {
                type: "button", class: "btn sm primary",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("handoff_complete", { id: r.id }).then(function (res) {
                      GL.toast(res.stopped ? "Completed and cloud phone powered off." : "Marked completed.", "ok");
                      if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                      return reload();
                    });
                  });
                }
              }, GL.icon(GL.ICONS.check, 14), "Complete & Power Off")
            ) : h("span", { class: "small muted", text: "Done " + (r.done_at || "") })
          ),
          isResuming ? h("div", { class: "banner info", style: { marginBottom: "0" } },
            h("b", { text: "Automation resumed: " }),
            "Finishing Google Sign-In, onboarding fields, proof screenshot, and automatic phone shutdown..."
          ) : null,
          h("div", { style: { lineHeight: "1.5" }, text: r.what_to_do || "" }),
          shotImg,
          h("div", { class: "row", style: { gap: "10px" } },
            r.temp_email ? h("button", {
              type: "button", class: "copy-chip", title: "Copy disposable email",
              onclick: function () { GL.copyText(r.temp_email, "disposable email"); }
            }, GL.icon(GL.ICONS.copy, 13), r.temp_email) : null,
            safeHttpUrl(r.video_link) ? h("a", { class: "small", href: r.video_link, target: "_blank", rel: "noopener noreferrer", text: "Open target link" }) : null,
            (lState === "expired" && r.trial_id) ? h("a", { class: "btn sm", href: "#/trials", text: "Retry in Trials" }) : null
          ),
          r.otp_or_link ? h("div", { class: "well row spread" },
            h("span", { class: "mono", style: { fontWeight: "700", overflowWrap: "anywhere" }, text: r.otp_or_link }),
            h("button", { type: "button", class: "btn sm", onclick: function () { GL.copyText(r.otp_or_link, "OTP / verification link"); } }, "Copy")
          ) : null,
          r.qa_status ? h("div", { class: "small muted", text: "Status: " + r.qa_status + (r.notes ? " · " + r.notes : "") }) : null
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/handoff").then(function (d) {
        if (d.server_now_ms) {
          serverOffsetMs = d.server_now_ms - Date.now();
          GL.state.serverOffsetMs = serverOffsetMs;
        }
        rows = (d.rows || []).slice().reverse();
        renderTabs();
        renderCards();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Handoff", e.message)); });
    }

    box.append(
      GL.pageHead("Handoff & CAPTCHA Verification", "Solve ONLY the human CAPTCHA in GeeLark within 5 minutes, then click 'CAPTCHA Solved — Resume Trial' so automation finishes the signup and powers off the phone.", GL.helpBtn("Handoff")),
      h("div", { class: "toolbar" },
        tabsBox,
        h("div", { class: "grow" }),
        GL.isAdmin() ? bt("Rotate Next Weekly QA", "", function () {
          return GL.action("queue_weekly_qa", {}).then(function (r) {
            if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
            GL.toast("Rotated " + (r.queued || 0) + " weekly QA check into Handoff.", "ok");
            return reload();
          });
        }) : null,
        bt("Refresh", "", reload)
      ),
      listEl
    );
    reload();
    var handoffPollBusy = false;
    var secTimer = setInterval(tickTimers, 1000);
    var pollTimer = setInterval(function () {
      if (handoffPollBusy || !GL.canAutoRefresh(box)) return;
      var fast = rows.some(function (r) { return !r.done && (r.lease_state === "resuming" || r.hold_expires_at); });
      if (fast || Math.random() < 0.4) {
        handoffPollBusy = true;
        reload().then(function () { handoffPollBusy = false; }, function () { handoffPollBusy = false; });
      }
    }, 6000);
    return function () { clearInterval(secTimer); clearInterval(pollTimer); };
  };

  // ---- Personas (Phone-Grouped 4-Slot Channel Matrix + Slide-Over Editor, Admin-only) --------------------------------------
  GL.pages.personas = function (box) {
    var rows = [];
    var selectedPersonaIds = {};
    var q = "", slotFilter = "";
    var tilesBox = h("div", { class: "tiles" });
    var pillsBox = h("div", { class: "filter-pills" });
    var listEl = h("div", { class: "persona-phone-list" });

    function selectedPersonaList() {
      return rows.filter(function (r) { return !!selectedPersonaIds[r.id]; }).map(function (r) { return r.id; });
    }
    var personaBulkDock = (GL.ux && GL.ux.createBulkDock) ? GL.ux.createBulkDock({
      singular: "persona",
      plural: "personas",
      onClear: function () { selectedPersonaIds = {}; renderMatrix(); },
      actions: [
        {
          label: "Set Active on Phone",
          primary: true,
          run: function (ids) {
            return GL.action("bulk_update", { table: "personas", op: "activate_on_phone", ids: ids }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Activated selected persona slot on " + (res.updated || ids.length) + " phone(s).", "ok");
              return refreshLookups().then(reload);
            });
          }
        },
        {
          label: "Mark Created",
          run: function (ids) {
            return GL.action("bulk_update", { table: "personas", op: "set_created", ids: ids, created: true }).then(function () {
              GL.toast("Marked " + ids.length + " persona(s) created.", "ok");
              return refreshLookups().then(reload);
            });
          }
        },
        {
          label: "Set Wave...",
          run: function (ids) {
            return GL.ask({ title: "Assign Rollout Wave", text: "Set wave label (e.g. Wave 1, Wave 2) across " + ids.length + " selected persona(s).", label: "Wave", value: "Wave 1", okText: "Apply Wave" }).then(function (wv) {
              if (wv === null) return;
              return GL.action("bulk_update", { table: "personas", op: "set_wave", ids: ids, wave: wv }).then(function () {
                GL.toast("Updated wave on " + ids.length + " persona(s).", "ok");
                return reload();
              });
            });
          }
        },
        {
          label: "Set Region...",
          run: function (ids) {
            return GL.ask({ title: "Assign Region", text: "Set target region (e.g. USA, UK) across " + ids.length + " selected persona(s).", label: "Region", value: "USA", okText: "Apply Region" }).then(function (rg) {
              if (rg === null) return;
              return GL.action("bulk_update", { table: "personas", op: "set_region", ids: ids, region: rg }).then(function () {
                GL.toast("Updated region on " + ids.length + " persona(s).", "ok");
                return reload();
              });
            });
          }
        },
        {
          label: "Set Keywords...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Keywords", text: "Comma-separated keywords for " + ids.length + " selected persona(s).", label: "Keywords", okText: "Save Keywords" }).then(function (kw) {
              if (kw === null) return;
              return GL.action("bulk_update", { table: "personas", op: "set_keywords", ids: ids, warmup_keywords: kw }).then(function () {
                GL.toast("Updated warmup keywords on " + ids.length + " persona(s).", "ok");
                return reload();
              });
            });
          }
        }
      ]
    }) : null;

    var warmupPreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () {
      return { kind: "warmup", platform: platSel.value };
    }) : null;
    platSel.addEventListener("change", function () { if (warmupPreflight) warmupPreflight.refresh(); draw(); });

    function selectedWarmupList() {
      return rows.filter(function (r) { return !!selectedWarmupIds[r.id]; }).map(function (r) { return r.id; });
    }
    var warmupBulkDock = (GL.ux && GL.ux.createBulkDock) ? GL.ux.createBulkDock({
      singular: "phone",
      plural: "phones",
      onClear: function () { selectedWarmupIds = {}; draw(); },
      actions: [
        {
          label: "Start Selected",
          primary: true,
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "start_selected", ids: ids, platform: platSel.value, persona_mode: modeSel.value }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Scheduled warmup on " + (res.scheduled || ids.length) + " selected phone(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Enable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: true }).then(function () {
              GL.toast("Enabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Disable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: false }).then(function () {
              GL.toast("Disabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Set Video/Min Count...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Count", text: "Enter videos/minutes count (1–60) for " + ids.length + " selected phone(s).", label: "Count", value: "5", okText: "Apply Count" }).then(function (v) {
              if (!v) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_count", ids: ids, videos_or_min: v }).then(function () {
                GL.toast("Updated warmup count across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        },
        {
          label: "Set Keywords...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Keywords", text: "Comma-separated search phrases for " + ids.length + " selected phone(s).", label: "Keywords", okText: "Save Keywords" }).then(function (kw) {
              if (kw === null) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_keywords", ids: ids, keywords: kw }).then(function () {
                GL.toast("Updated keywords across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        }
      ]
    }) : null;

    function openPersonaDrawer(row, presetPhone) {
      var isNew = !row;
      GL.openFormDrawer({
        title: isNew ? "Add Channel Persona" : ("Edit Persona · " + (row.phone || "") + " (" + (row.channel_name || row.slot || "Channel") + ")"),
        subtitle: "Each phone supports up to 4 YouTube channels (Main, Business, AI & Tech, Fitness).",
        saveLabel: isNew ? "Add Persona" : "Save Persona",
        values: row || { created: true, active_on_phone: false, phone: presetPhone || (GL.lookups.phones || ["P01"])[0], slot: "Slot 2 - Business" },
        fields: [
          { key: "created", label: "Channel Created on YouTube", type: "bool", defaultValue: true },
          { key: "active_on_phone", label: "Currently Active Channel on Phone", type: "bool", help: "Marks this persona as the selected channel on the phone." },
          {
            key: "phone",
            label: "Phone Label",
            type: "select",
            allowCustom: true,
            customLabel: "+ Custom phone label...",
            customPlaceholder: "e.g. P21",
            options: function () {
              var out = (GL.lookups.phones || []).slice();
              rows.forEach(function (r) { if (r.phone && out.indexOf(r.phone) < 0) out.push(r.phone); });
              return out.length ? out : ["P01"];
            },
            half: true
          },
          { key: "slot", label: "Persona Slot", type: "select", options: function () { return GL.lookups.persona_slots || ["Slot 1 - Main", "Slot 2 - Business", "Slot 3 - AI & Tech", "Slot 4 - Fitness & Lifestyle"]; }, half: true },
          { key: "channel_name", label: "YouTube Channel Name", type: "text", placeholder: "Alex River", half: true },
          { key: "handle", label: "YouTube @Handle", type: "text", placeholder: "@alexriver", half: true },
          { key: "wave", label: "Rollout Wave (optional)", type: "text", placeholder: "Wave 1", half: true },
          { key: "region", label: "Target Region (optional)", type: "text", placeholder: "USA", half: true },
          { key: "warmup_keywords", label: "Warmup & Search Keywords", type: "area", placeholder: "crm automation, b2b sales pipeline, ..." },
          { key: "notes", label: "Notes (optional)", type: "area", placeholder: "Brand or niche notes..." }
        ],
        onSave: function (payload) {
          if (!payload.phone) { GL.toast("Specify a phone label such as P01.", "bad"); return false; }
          var req = isNew ? GL.api("POST", "/api/table/personas", payload) : GL.api("PUT", "/api/table/personas/" + row.id, payload);
          return req.then(function (res) {
            var savedId = isNew ? res.id : row.id;
            if (payload.active_on_phone) {
              var siblings = rows.filter(function (x) { return x.phone === payload.phone && x.id !== savedId && x.active_on_phone; });
              return Promise.all(siblings.map(function (s) { return GL.api("PUT", "/api/table/personas/" + s.id, { active_on_phone: false }); }));
            }
          }).then(function () {
            GL.toast(isNew ? "Added persona." : "Saved persona.", "ok");
            return refreshLookups().then(reload);
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Delete persona?", text: (row.phone || "") + " — " + (row.channel_name || row.slot || ""), danger: true, okText: "Delete" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/personas/" + row.id).then(function () {
              GL.toast("Deleted persona.", "ok");
              return refreshLookups().then(reload);
            });
          });
        }
      });
    }

    function setActivePersona(targetRow) {
      var updates = rows.filter(function (x) { return x.phone === targetRow.phone && (x.id === targetRow.id || x.active_on_phone); }).map(function (x) {
        return GL.api("PUT", "/api/table/personas/" + x.id, { active_on_phone: x.id === targetRow.id, created: x.id === targetRow.id ? true : !!x.created });
      });
      return Promise.all(updates).then(function () {
        GL.toast("Set " + (targetRow.channel_name || targetRow.slot) + " active on " + targetRow.phone + ".", "ok");
        return refreshLookups().then(reload);
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function renderSummaryAndPills() {
      GL.clear(tilesBox);
      function countSlot(prefix) {
        var all = rows.filter(function (r) { return String(r.slot || "").toLowerCase().indexOf(prefix) === 0; });
        var cr = all.filter(function (r) { return r.created; }).length;
        return cr + "/" + (all.length || 0);
      }
      var totalCreated = rows.filter(function (r) { return r.created; }).length;
      var active = rows.filter(function (r) { return r.created && r.active_on_phone; }).length;
      tilesBox.append(
        tile("Total Created", totalCreated + "/" + rows.length, totalCreated ? "ok" : "", "live YouTube channels"),
        tile("Slot 1 (Main)", countSlot("slot 1"), "", "primary channels"),
        tile("Slot 2 (Business)", countSlot("slot 2"), "", "Wave 1 sub-channels"),
        tile("Slot 3 (AI & Tech)", countSlot("slot 3"), "", "Wave 2 sub-channels"),
        tile("Slot 4 (Fitness)", countSlot("slot 4"), "", "Wave 3 sub-channels"),
        tile("Active on Phones", active, active ? "info" : "", "currently selected")
      );

      GL.clear(pillsBox);
      [
        ["", "All Slots (" + rows.length + ")"],
        ["slot 1", "Slot 1 · Main"],
        ["slot 2", "Slot 2 · Business"],
        ["slot 3", "Slot 3 · AI & Tech"],
        ["slot 4", "Slot 4 · Fitness"],
        ["active", "Active Only (" + active + ")"],
        ["pending", "Not Created Yet (" + (rows.length - totalCreated) + ")"]
      ].forEach(function (it) {
        pillsBox.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (slotFilter === it[0] ? " active" : ""),
          onclick: function () { slotFilter = it[0]; renderSummaryAndPills(); renderMatrix(); }
        }, it[1]));
      });
    }

    function renderMatrix() {
      if (personaBulkDock) personaBulkDock.sync(selectedPersonaList());
      GL.clear(listEl);
      var filtered = rows.filter(function (r) {
        if (slotFilter === "active" && !(r.created && r.active_on_phone)) return false;
        if (slotFilter === "pending" && r.created) return false;
        if (slotFilter && slotFilter.indexOf("slot ") === 0 && String(r.slot || "").toLowerCase().indexOf(slotFilter) !== 0) return false;
        if (q) {
          var hay = [r.phone, r.slot, r.wave, r.region, r.channel_name, r.handle, r.warmup_keywords, r.notes].join(" ").toLowerCase();
          if (hay.indexOf(q) < 0) return false;
        }
        return true;
      });

      if (!filtered.length) {
        listEl.appendChild(GL.empty(rows.length ? "No matching personas" : "No personas configured yet",
          rows.length ? "Try clearing your search or slot filter above." : "Click Add Persona in the top-right to define YouTube channels per phone."));
        return;
      }

      var phoneOrder = [], byPhone = {};
      filtered.forEach(function (r) {
        var p = r.phone || "Unassigned";
        if (!byPhone[p]) { byPhone[p] = []; phoneOrder.push(p); }
        byPhone[p].push(r);
      });
      phoneOrder.sort();

      phoneOrder.forEach(function (phone) {
        var slots = byPhone[phone].slice().sort(function (a, b) { return String(a.slot || "").localeCompare(String(b.slot || "")); });
        var createdCnt = slots.filter(function (s) { return s.created; }).length;
        var region = (slots.find(function (s) { return s.region; }) || {}).region || "";
        var slotsGrid = h("div", { class: "persona-slots-grid" });

        slots.forEach(function (r) {
          var kws = String(r.warmup_keywords || "").split(",").map(function (k) { return k.trim(); }).filter(Boolean);
          var pCb = h("input", {
            type: "checkbox",
            checked: !!selectedPersonaIds[r.id],
            "aria-label": "Select persona " + (r.channel_name || r.slot || ""),
            onchange: function () {
              selectedPersonaIds[r.id] = pCb.checked;
              slotTile.classList.toggle("is-selected", pCb.checked);
              if (personaBulkDock) personaBulkDock.sync(selectedPersonaList());
            }
          });
          var slotTile = h("div", {
            class: "persona-slot-tile" + (r.active_on_phone ? " is-active" : "") + (!r.created ? " not-created" : "") + (selectedPersonaIds[r.id] ? " is-selected" : "")
          },
            h("div", { class: "row spread", style: { gap: "6px" } },
              h("div", { class: "row", style: { gap: "6px" } },
                pCb,
                h("span", { class: "badge " + (r.active_on_phone ? "b-teal" : "b-grey"), text: r.slot || "Channel" })
              ),
              h("span", { class: "badge " + (r.created ? "b-ok" : "b-warn"), text: r.active_on_phone ? "Active" : (r.created ? "Created" : "Pending") })
            ),
            h("div", null,
              h("div", { style: { fontWeight: "700", fontSize: "0.96rem", color: "var(--ink)" }, text: r.channel_name || "(Unnamed channel)" }),
              r.handle ? h("div", { class: "mono small muted", text: r.handle }) : null
            ),
            kws.length ? h("div", { class: "kw-tags" }, kws.slice(0, 4).map(function (k) { return h("span", { class: "kw-tag", text: k }); })) : null,
            r.notes ? h("div", { class: "small muted", text: r.notes }) : null,
            h("div", { class: "row", style: { marginTop: "auto", paddingTop: "4px", gap: "6px" } },
              !r.active_on_phone ? h("button", { type: "button", class: "btn sm", onclick: function (ev) { GL.busy(ev.currentTarget, function () { return setActivePersona(r); }); } }, "Set Active") : null,
              h("button", { type: "button", class: "btn sm ghost", onclick: function () { openPersonaDrawer(r); } }, "Edit")
            )
          );
          slotsGrid.appendChild(slotTile);
        });

        listEl.appendChild(h("div", { class: "card", style: { padding: "16px 19px" } },
          h("div", { class: "row spread", style: { marginBottom: "11px" } },
            h("div", { class: "row", style: { gap: "8px" } },
              h("span", { class: "phone-tag", style: { fontSize: "0.86rem" }, text: phone }),
              region ? h("span", { class: "badge b-grey", text: region }) : null,
              h("span", { class: "small muted", text: createdCnt + " of " + slots.length + " channel(s) created" })
            ),
            h("button", { type: "button", class: "btn sm", onclick: function () { openPersonaDrawer(null, phone); } }, GL.icon(GL.ICONS.plus, 13), "Add Slot")
          ),
          slotsGrid
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/personas").then(function (d) {
        rows = d.rows || [];
        renderSummaryAndPills();
        renderMatrix();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Personas", e.message)); });
    }

    var search = h("input", {
      type: "search",
      "aria-label": "Search personas",
      placeholder: "Filter phone, channel, @handle, or keyword...",
      oninput: function () { q = search.value.trim().toLowerCase(); renderMatrix(); }
    });

    box.append(
      GL.pageHead("Personas & Channels", "YouTube main and sub-channel matrix grouped by phone across P01-P20.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openPersonaDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Persona")),
      tilesBox,
      h("div", { style: { marginBottom: "12px" } }, pillsBox),
      h("div", { class: "toolbar" },
        search,
        bt("Select Visible Slot", "sm", function () {
          rows.forEach(function (r) {
            if (slotFilter && slotFilter.indexOf("slot ") === 0 && String(r.slot || "").toLowerCase().indexOf(slotFilter) !== 0) return;
            selectedPersonaIds[r.id] = true;
          });
          renderMatrix();
        }),
        bt("Refresh", "", reload)
      ),
      listEl
    );
    reload();
    return function () { if (personaBulkDock) personaBulkDock.destroy(); };
  };

  // ---- QA targets (Modern Service-Filtered Affiliate Cards + Slide-Over Editor, Admin-only) ---------------------------------
  GL.pages.qa_targets = function (box) {
    var rows = [];
    var q = "", svcFilter = "";
    var pillsBox = h("div", { class: "filter-pills" });
    var gridEl = h("div", { class: "entity-grid wide" });

    function openTargetDrawer(row) {
      var isNew = !row;
      GL.openFormDrawer({
        title: isNew ? "Add Weekly QA Target" : ("Edit QA Target · " + (row.service || "")),
        subtitle: "Affiliate video description links rotated weekly into Handoff for signup quality checks.",
        saveLabel: isNew ? "Add QA Target" : "Save Target",
        values: row || { enabled: true, service: "Zoho CRM", link_num: "#1", preferred_slot: "Slot 2 - Business", times_tested: "0" },
        fields: [
          { key: "enabled", label: "Included in Weekly Rotation", type: "bool", defaultValue: true },
          {
            key: "service",
            label: "Affiliate Service",
            type: "select",
            allowCustom: true,
            customLabel: "+ New service...",
            customPlaceholder: "e.g. HubSpot CRM",
            options: function () {
              var out = ["Zoho CRM", "Zoho HelpDesk", "Zoho Accounting"];
              rows.forEach(function (r) { if (r.service && out.indexOf(r.service) < 0) out.push(r.service); });
              return out;
            },
            half: true
          },
          {
            key: "link_num",
            label: "Description Link #",
            type: "select",
            allowCustom: true,
            customLabel: "+ Custom...",
            options: ["#1", "#2", "#3", "#4", "#5", "#6", "#7", "#8", "#9"],
            half: true
          },
          { key: "video_link", label: "YouTube Video URL", type: "text", placeholder: "https://www.youtube.com/watch?v=..." },
          { key: "affiliate_url", label: "Expected Affiliate / Redirect URL (optional)", type: "text", placeholder: "https://geni.us/..." },
          { key: "preferred_slot", label: "Preferred Persona Slot", type: "select", options: function () { return GL.lookups.persona_slots || ["Slot 2 - Business", "Slot 1 - Main", "Slot 3 - AI & Tech", "Slot 4 - Fitness & Lifestyle"]; } }
        ],
        onSave: function (payload) {
          if (!payload.service || !payload.video_link) { GL.toast("Enter both a service name and YouTube video URL.", "bad"); return false; }
          var req = isNew ? GL.api("POST", "/api/table/qa_targets", payload) : GL.api("PUT", "/api/table/qa_targets/" + row.id, payload);
          return req.then(function () {
            GL.toast(isNew ? "Added QA target." : "Saved QA target.", "ok");
            return reload();
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Delete QA target?", text: (row.service || "") + " (" + (row.video_link || "") + ")", danger: true, okText: "Delete" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/qa_targets/" + row.id).then(function () {
              GL.toast("Deleted QA target.", "ok");
              return reload();
            });
          });
        }
      });
    }

    function renderPills() {
      GL.clear(pillsBox);
      var bySvc = {};
      rows.forEach(function (r) { var s = r.service || "Other"; bySvc[s] = (bySvc[s] || 0) + 1; });
      pillsBox.appendChild(h("button", {
        type: "button",
        class: "filter-pill" + (!svcFilter ? " active" : ""),
        onclick: function () { svcFilter = ""; renderPills(); renderCards(); }
      }, "All (" + rows.length + ")"));
      Object.keys(bySvc).forEach(function (s) {
        pillsBox.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (svcFilter === s ? " active" : ""),
          onclick: function () { svcFilter = s; renderPills(); renderCards(); }
        }, s + " (" + bySvc[s] + ")"));
      });
    }

    function renderCards() {
      GL.clear(gridEl);
      var vis = rows.filter(function (r) {
        if (svcFilter && (r.service || "Other") !== svcFilter) return false;
        if (q && [r.service, r.video_link, r.link_num, r.affiliate_url, r.preferred_slot, r.last_phone].join(" ").toLowerCase().indexOf(q) < 0) return false;
        return true;
      });
      if (!vis.length) {
        gridEl.appendChild(GL.empty(rows.length ? "No matching QA targets" : "No QA targets configured",
          rows.length ? "Try clearing your filter." : "Click Add QA Target to configure weekly affiliate link checks."));
        return;
      }
      vis.forEach(function (r) {
        var idx = rows.indexOf(r);
        var sw = h("input", {
          type: "checkbox",
          checked: !!r.enabled,
          "aria-label": "Enable " + (r.service || "QA target"),
          onchange: function () {
            GL.api("PUT", "/api/table/qa_targets/" + r.id, { enabled: sw.checked }).then(function () {
              r.enabled = sw.checked;
              renderCards();
            }).catch(function (e) { sw.checked = !!r.enabled; GL.toast(e.message, "bad"); });
          }
        });
        gridEl.appendChild(h("div", { class: "entity-card" + (!r.enabled ? " is-off" : "") },
          h("div", { class: "entity-head" },
            h("div", { class: "entity-title-row" },
              h("label", { class: "switch", title: "Enable target" }, sw, h("span")),
              h("span", { class: "entity-title", text: r.service || "Affiliate QA" }),
              r.link_num ? h("span", { class: "badge b-teal", text: "Link " + r.link_num }) : null,
              r.preferred_slot ? h("span", { class: "channel-tag", text: r.preferred_slot }) : null
            ),
            h("div", { class: "row", style: { gap: "4px" } },
              h("button", { type: "button", class: "btn sm", onclick: function () { openTargetDrawer(r); } }, "Edit"),
              h("button", {
                type: "button", class: "icon-btn", disabled: idx === 0, title: "Move up", "aria-label": "Move target up",
                onclick: function () { GL.api("POST", "/api/table/qa_targets/" + r.id + "/move", { direction: "up" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); }); }
              }, GL.icon(GL.ICONS.up, 15)),
              h("button", {
                type: "button", class: "icon-btn", disabled: idx === rows.length - 1, title: "Move down", "aria-label": "Move target down",
                onclick: function () { GL.api("POST", "/api/table/qa_targets/" + r.id + "/move", { direction: "down" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); }); }
              }, GL.icon(GL.ICONS.down, 15))
            )
          ),
          h("div", { class: "meta-grid" },
            h("div", { class: "meta-item full" },
              h("div", { class: "meta-k", text: "YouTube Video" }),
              safeHttpUrl(r.video_link)
                ? h("a", { href: r.video_link, target: "_blank", rel: "noopener noreferrer", class: "meta-v", text: r.video_link })
                : h("div", { class: "meta-v muted", text: r.video_link || "Not set" })
            ),
            r.affiliate_url ? h("div", { class: "meta-item full" },
              h("div", { class: "meta-k", text: "Affiliate Destination" }),
              safeHttpUrl(r.affiliate_url)
                ? h("a", { href: r.affiliate_url, target: "_blank", rel: "noopener noreferrer", class: "meta-v", text: r.affiliate_url })
                : h("div", { class: "meta-v", text: r.affiliate_url })
            ) : null,
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Times Tested" }),
              h("div", { class: "meta-v tabular", text: String(r.times_tested || "0") })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Last Rotation" }),
              h("div", { class: "meta-v" + (r.last_queued_at ? "" : " muted"), text: r.last_queued_at ? ((r.last_phone ? r.last_phone + " · " : "") + r.last_queued_at) : "Never rotated" })
            )
          )
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/qa_targets").then(function (d) {
        rows = d.rows || [];
        renderPills();
        renderCards();
      }).catch(function (e) { GL.clear(gridEl).appendChild(GL.empty("Could not load QA Targets", e.message)); });
    }

    var search = h("input", {
      type: "search",
      "aria-label": "Filter QA targets",
      placeholder: "Filter service, video URL, or slot...",
      oninput: function () { q = search.value.trim().toLowerCase(); renderCards(); }
    });

    box.append(
      GL.pageHead("Weekly QA Targets", "Affiliate video description links rotated into Handoff every 7 days.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openTargetDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "Add QA Target")),
      h("div", { style: { marginBottom: "12px" } }, pillsBox),
      h("div", { class: "toolbar" },
        search,
        h("div", { class: "grow" }),
        bt("Rotate Next Target into Handoff", "", function () {
          return GL.action("queue_weekly_qa", {}).then(function (r) {
            if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
            GL.toast("Rotated " + (r.queued || 0) + " QA target(s) into Handoff.", "ok");
            return reload();
          });
        }),
        h("a", { href: "#/handoff", class: "btn", text: "Open Handoff" })
      ),
      gridEl
    );
    reload();
  };

  // ---- Health & Proxy Doctor (Modern Diagnosis & Spare Proxy Cards + Slide-Over Editor, Admin-only) -------------------------
  GL.pages.health = function (box) {
    var reportBox = h("div");
    var proxyRows = [];
    var proxyFilter = "all"; // all | unused | assigned | dead
    var proxyQ = "";
    var proxyPillsBox = h("div", { class: "filter-pills" });
    var proxyGridEl = h("div", { class: "entity-grid" });

    var warmupPreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () {
      return { kind: "warmup", platform: platSel.value };
    }) : null;
    platSel.addEventListener("change", function () { if (warmupPreflight) warmupPreflight.refresh(); draw(); });

    function selectedWarmupList() {
      return rows.filter(function (r) { return !!selectedWarmupIds[r.id]; }).map(function (r) { return r.id; });
    }
    var warmupBulkDock = (GL.ux && GL.ux.createBulkDock) ? GL.ux.createBulkDock({
      singular: "phone",
      plural: "phones",
      onClear: function () { selectedWarmupIds = {}; draw(); },
      actions: [
        {
          label: "Start Selected",
          primary: true,
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "start_selected", ids: ids, platform: platSel.value, persona_mode: modeSel.value }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Scheduled warmup on " + (res.scheduled || ids.length) + " selected phone(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Enable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: true }).then(function () {
              GL.toast("Enabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Disable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "warmup", op: "set_enabled", ids: ids, enabled: false }).then(function () {
              GL.toast("Disabled " + ids.length + " warmup row(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Set Video/Min Count...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Count", text: "Enter videos/minutes count (1–60) for " + ids.length + " selected phone(s).", label: "Count", value: "5", okText: "Apply Count" }).then(function (v) {
              if (!v) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_count", ids: ids, videos_or_min: v }).then(function () {
                GL.toast("Updated warmup count across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        },
        {
          label: "Set Keywords...",
          run: function (ids) {
            return GL.ask({ title: "Set Warmup Keywords", text: "Comma-separated search phrases for " + ids.length + " selected phone(s).", label: "Keywords", okText: "Save Keywords" }).then(function (kw) {
              if (kw === null) return;
              return GL.action("bulk_update", { table: "warmup", op: "set_keywords", ids: ids, keywords: kw }).then(function () {
                GL.toast("Updated keywords across " + ids.length + " phone(s).", "ok");
                return reload();
              });
            });
          }
        }
      ]
    }) : null;

    function openProxyDrawer(row) {
      var isNew = !row;
      GL.openFormDrawer({
        title: isNew ? "Add Spare Proxy" : ("Edit Proxy · " + (row.server || "") + (row.port ? ":" + row.port : "")),
        subtitle: "Spare proxies are tested and assigned automatically when Auto-Heal replaces an unreachable phone proxy.",
        saveLabel: isNew ? "Add Proxy" : "Save Proxy",
        values: row || { enabled: true, scheme: "socks5" },
        fields: [
          { key: "enabled", label: "Available for Auto-Heal Failover", type: "bool", defaultValue: true },
          { key: "scheme", label: "Protocol", type: "select", options: function () { return GL.lookups.proxy_schemes || ["socks5", "http", "https"]; }, half: true },
          { key: "location", label: "Location / Region", type: "text", placeholder: "USA", half: true },
          { key: "server", label: "Server Host or IP", type: "text", mono: true, placeholder: "198.51.100.10", half: true },
          { key: "port", label: "Port", type: "number", mono: true, placeholder: "12323", half: true },
          { key: "username", label: "Proxy Username (optional)", type: "text", placeholder: "username", half: true },
          { key: "password", label: "Proxy Password (optional)", type: "secret", hasSaved: !!(row && row.password), half: true },
          { key: "note", label: "Provider / Pool Note (optional)", type: "area", placeholder: "Residential pool A..." }
        ],
        onSave: function (payload) {
          if (!payload.server || !payload.port) { GL.toast("Enter both a proxy server IP/host and port.", "bad"); return false; }
          var req = isNew ? GL.api("POST", "/api/table/proxies", payload) : GL.api("PUT", "/api/table/proxies/" + row.id, payload);
          return req.then(function () {
            GL.toast(isNew ? "Added spare proxy." : "Saved proxy.", "ok");
            return reloadProxies();
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Remove spare proxy?", text: (row.server || "") + ":" + (row.port || ""), danger: true, okText: "Remove" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/proxies/" + row.id).then(function () {
              GL.toast("Removed spare proxy.", "ok");
              return reloadProxies();
            });
          });
        }
      });
    }

    function renderProxyPool() {
      GL.clear(proxyPillsBox);
      var unusedN = proxyRows.filter(function (r) { return r.enabled && !r.assigned_phone && r.status !== "dead"; }).length;
      var assignedN = proxyRows.filter(function (r) { return !!r.assigned_phone; }).length;
      var deadN = proxyRows.filter(function (r) { return r.status === "dead"; }).length;
      [
        ["all", "All (" + proxyRows.length + ")"],
        ["unused", "Available Spares (" + unusedN + ")"],
        ["assigned", "Assigned (" + assignedN + ")"],
        ["dead", "Unreachable (" + deadN + ")"]
      ].forEach(function (it) {
        proxyPillsBox.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (proxyFilter === it[0] ? " active" : ""),
          onclick: function () { proxyFilter = it[0]; renderProxyPool(); }
        }, it[1]));
      });

      GL.clear(proxyGridEl);
      var vis = proxyRows.filter(function (r) {
        if (proxyFilter === "unused" && !(r.enabled && !r.assigned_phone && r.status !== "dead")) return false;
        if (proxyFilter === "assigned" && !r.assigned_phone) return false;
        if (proxyFilter === "dead" && r.status !== "dead") return false;
        if (proxyQ && [r.scheme, r.server, r.port, r.location, r.outbound_ip, r.assigned_phone, r.note].join(" ").toLowerCase().indexOf(proxyQ) < 0) return false;
        return true;
      });

      if (!vis.length) {
        proxyGridEl.appendChild(GL.empty(proxyRows.length ? "No matching proxies" : "No spare proxies in pool yet",
          proxyRows.length ? "Try clearing your filter above." : "Click Sync Proxies from GeeLark or Add Spare Proxy to populate automatic failover spares."));
        return;
      }

      vis.forEach(function (r) {
        var sw = h("input", {
          type: "checkbox",
          checked: !!r.enabled,
          "aria-label": "Enable proxy " + (r.server || ""),
          onchange: function () {
            GL.api("PUT", "/api/table/proxies/" + r.id, { enabled: sw.checked }).then(function () {
              r.enabled = sw.checked;
              renderProxyPool();
            }).catch(function (e) { sw.checked = !!r.enabled; GL.toast(e.message, "bad"); });
          }
        });
        proxyGridEl.appendChild(h("div", { class: "entity-card" + (!r.enabled ? " is-off" : "") + (r.status === "dead" ? " is-bad" : "") },
          h("div", { class: "entity-head" },
            h("div", { class: "entity-title-row" },
              h("label", { class: "switch", title: "Enable proxy" }, sw, h("span")),
              h("span", { class: "tool-pill", text: String(r.scheme || "socks5").toUpperCase() }),
              h("strong", { class: "mono", style: { fontSize: "0.93rem", color: "var(--ink)" }, text: (r.server || "0.0.0.0") + (r.port ? ":" + r.port : "") }),
              r.status ? GL.badge(r.status) : h("span", { class: "badge b-grey", text: "Unchecked" })
            ),
            h("button", { type: "button", class: "btn sm", onclick: function () { openProxyDrawer(r); } }, "Edit")
          ),
          h("div", { class: "meta-grid" },
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Location" }),
              h("div", { class: "meta-v" + (r.location ? "" : " muted"), text: r.location || "Unspecified" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Assigned Phone" }),
              r.assigned_phone ? h("span", { class: "phone-tag", text: r.assigned_phone }) : h("div", { class: "meta-v muted", text: "Spare (unassigned)" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Outbound IP" }),
              h("div", { class: "meta-v mono" + (r.outbound_ip ? "" : " muted"), text: r.outbound_ip || "Not probed yet" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Auth & Checked" }),
              h("div", { class: "meta-v muted", text: (r.username ? "Auth saved" : "No auth") + (r.last_checked ? (" · " + GL.fmtTime(r.last_checked)) : "") })
            )
          ),
          r.note ? h("div", { class: "small muted", text: r.note }) : null
        ));
      });
    }

    function reloadProxies() {
      return GL.get("/api/table/proxies").then(function (d) {
        proxyRows = d.rows || [];
        renderProxyPool();
      }).catch(function (e) { GL.clear(proxyGridEl).appendChild(GL.empty("Could not load Spare Proxies", e.message)); });
    }

    function drawReport(rep) {
      GL.clear(reportBox);
      if (!rep) {
        reportBox.appendChild(h("div", { class: "card" }, GL.empty("No health check has run yet", "Click Run Health Check above to inspect GeeLark plan status, wallet balance, proxy reachability, and IP collisions.")));
        return;
      }
      var sum = rep.summary || {};
      var apiCls = rep.api_status === "ok" ? "ok" : rep.api_status === "plan_expired" || rep.api_status === "auth_error" ? "bad" : "warn";
      var apiLabel = rep.api_status === "ok" ? "OK" : rep.api_status === "plan_expired" ? "Expired" : rep.api_status === "low_balance" ? "Low" : rep.api_status;
      var balText = rep.balance === null || rep.balance === undefined ? "—" : String(Math.round(Number(rep.balance) * 100) / 100);
      var tiles = h("div", { class: "tiles" },
        tile("GeeLark API / Plan", apiLabel, apiCls, rep.api_detail || ""),
        tile("Wallet Balance", balText, rep.api_status === "low_balance" ? "warn" : "", rep.addon_minutes ? (rep.addon_minutes + " add-on min") : "account balance"),
        tile("Healthy Phones", sum.healthy_phones || 0, (sum.healthy_phones || 0) ? "ok" : "", "reachable & unique IP"),
        tile("Proxy Issues", sum.proxy_issues || 0, (sum.proxy_issues || 0) ? "bad" : "", "dead or shared IP"),
        tile("Auto-Swapped", sum.swapped || 0, (sum.swapped || 0) ? "info" : "", "replaced in last run"),
        tile("Unused Spares", sum.unused_spares || 0, (sum.unused_spares || 0) ? "ok" : "", "ready for failover")
      );
      var banners = [];
      if (rep.api_status === "plan_expired") {
        banners.push(h("div", { class: "banner bad", role: "alert" }, h("b", { text: "GeeLark subscription inactive (code 40011): " }), rep.api_detail));
      } else if (rep.api_status !== "ok") {
        banners.push(h("div", { class: "banner warn", role: "alert" }, rep.api_detail || rep.api_status));
      }
      if ((rep.swapped || []).length) {
        banners.push(h("div", { class: "banner ok" }, "Auto-healed " + rep.swapped.length + " phone(s): " + rep.swapped.map(function (s) { return s.phone + " -> " + s.new_proxy; }).join(", ")));
      }

      var diagGrid = h("div", { class: "entity-grid" });
      var phonesList = rep.phones || [];
      if (!phonesList.length) {
        diagGrid.appendChild(GL.empty("No phone diagnostics yet", "Add cloud phones and run Health Check."));
      } else {
        phonesList.forEach(function (p) {
          var isBad = p.status === "dead" || p.status === "collision";
          var isHold = p.status === "hold";
          diagGrid.appendChild(h("div", { class: "entity-card" + (isBad ? " is-bad" : (isHold ? " is-hold" : "")) },
            h("div", { class: "entity-head" },
              h("div", { class: "entity-title-row" },
                h("span", { class: "phone-tag", text: p.phone || "Phone" }),
                p.group ? h("span", { class: "channel-tag", text: p.group }) : null,
                GL.badge(p.status || "ok")
              ),
              h("span", { class: "badge " + (p.ready ? "b-ok" : "b-warn"), text: p.ready ? "Engage Ready" : "Not Ready" })
            ),
            h("div", { class: "meta-grid" },
              h("div", { class: "meta-item" },
                h("div", { class: "meta-k", text: "Configured Proxy" }),
                h("div", { class: "meta-v mono", style: { fontSize: "0.8rem" }, text: p.proxy || "None" })
              ),
              h("div", { class: "meta-item" },
                h("div", { class: "meta-k", text: "Outbound IP & Region" }),
                h("div", { class: "meta-v mono", style: { fontSize: "0.8rem" }, text: (p.outbound_ip || "—") + (p.location ? (" (" + p.location + ")") : "") })
              )
            ),
            p.note ? h("div", { class: "note-strip " + (isBad ? "bad" : (isHold ? "warn" : "ok")), text: p.note }) : null
          ));
        });
      }

      GL.append(reportBox,
        banners,
        tiles,
        h("section", { class: "gap-top" },
          h("div", { class: "row spread", style: { marginBottom: "10px" } },
            h("h2", { text: "Fleet Network Diagnosis" }),
            h("span", { class: "small muted", text: "Last checked: " + GL.fmtTime(rep.checked_at) })
          ),
          diagGrid
        )
      );
    }

    function loadSnapshot() { return GL.get("/api/health").then(function (d) { drawReport(d.report); }); }
    function runCheck(heal) {
      return GL.action(heal ? "doctor_heal" : "doctor_check", {}).then(function (r) {
        drawReport(r);
        GL.toast(heal ? ("Health check finished (" + ((r.swapped || []).length) + " proxy swapped).") : "Health check finished.", "ok");
        return reloadProxies();
      });
    }
    function syncProxies() {
      return GL.action("sync_proxies", {}).then(function (r) {
        if (!r.ok) { GL.toast((r.detail || GL.explain(r.error, r)), "bad"); return; }
        GL.toast("Synced GeeLark saved proxies (" + r.added + " added, " + r.updated + " updated).", "ok");
        return reloadProxies();
      });
    }

    var proxySearch = h("input", {
      type: "search",
      "aria-label": "Filter spare proxies",
      placeholder: "Filter host, region, outbound IP, or note...",
      oninput: function () { proxyQ = proxySearch.value.trim().toLowerCase(); renderProxyPool(); }
    });

    box.append(
      GL.pageHead("Health & Proxy Doctor", "Pre-flight diagnosis for GeeLark plan/balance, proxy reachability, IP collisions, and automatic dead-proxy failover."),
      h("div", { class: "toolbar" },
        bt("Run Health Check", "primary", function () { return runCheck(false); }),
        bt("Auto-Heal Dead Proxies", "", function () { return runCheck(true); }),
        bt("Sync Proxies from GeeLark", "", syncProxies)
      ),
      reportBox,
      h("section", { class: "gap-top", style: { marginTop: "26px" } },
        h("div", { class: "row spread", style: { marginBottom: "10px" } },
          h("div", null,
            h("h2", { text: "Spare Proxy Pool" }),
            h("p", { class: "small muted", style: { margin: "2px 0 0" }, text: "Unused proxies here are tested and assigned automatically when Auto-Heal swaps an unreachable phone proxy." })
          ),
          h("button", { type: "button", class: "btn primary", onclick: function () { openProxyDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Spare Proxy")
        ),
        h("div", { style: { marginBottom: "12px" } }, proxyPillsBox),
        h("div", { class: "toolbar" }, proxySearch),
        proxyGridEl
      )
    );
    loadSnapshot();
    reloadProxies();
  };
})();
