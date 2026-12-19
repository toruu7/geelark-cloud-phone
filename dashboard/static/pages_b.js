/* Pages: Videos (Guided Composer + Review Cards), 1-Click Quick Tasks (#/manual), and Admin setup tables. */
(function () {
  "use strict";
  var h = GL.h;
  function bt(label, cls, fn) {
    return h("button", { type: "button", class: "btn " + (cls || ""), onclick: function (e) {
      GL.busy(e.currentTarget, fn).catch(function (er) { GL.toast(er.message || String(er), "bad"); });
    } }, label);
  }
  function refreshLookups() { return GL.loadLookups().catch(function () {}); }

  function buildTargetOptions(includeGroups) {
    var phones = GL.lookups.phones || [];
    var groups = includeGroups ? (GL.lookups.groups || []) : [];
    var opts = [];
    phones.forEach(function (p) { opts.push({ value: p, label: p + " (Phone)" }); });
    groups.forEach(function (g) { opts.push({ value: g, label: g + " (Group)" }); });
    return opts;
  }

  function populatePersonaSelect(sel, targetPhone, currentVal) {
    GL.clear(sel);
    sel.appendChild(h("option", { value: "", text: "Active channel on phone" }));
    var byPhone = (GL.lookups.personas_by_phone || {})[targetPhone] || [];
    if (byPhone.length) {
      byPhone.forEach(function (p) {
        var val = p.channel_name || p.slot || p.handle;
        var desc = (p.channel_name || "Channel") + (p.slot ? " (" + p.slot + ")" : "") + (p.active_on_phone ? " · current" : "");
        sel.appendChild(h("option", { value: val, selected: val === currentVal, text: desc }));
      });
    } else {
      (GL.lookups.persona_slots || []).forEach(function (s) {
        sel.appendChild(h("option", { value: s, selected: s === currentVal, text: s }));
      });
    }
  }

  // ---- Videos (Guided Engagement Composer + Grounded Draft Review Cards) --------------------------------------------------
  GL.pages.videos = function (box) {
    var rows = [];
    var filterTab = "review"; // review | approved | history | all
    var actionMode = "comment";
    var cardsBox = h("div", { class: "workflow-list" });
    var tabsWrap = h("div");

    var phoneSel = h("select", { "aria-label": "Target phone or group" });
    var personaSel = h("select", { "aria-label": "YouTube channel or persona" });
    var urlInp = h("input", { type: "text", placeholder: "https://www.youtube.com/watch?v=...", autocomplete: "off" });
    var commentTa = h("textarea", { rows: "2", placeholder: "Optional: leave blank and AI watches the video to draft 3 grounded options, or type your own plain-English comment..." });
    var ruleHint = h("div", { class: "rule-hint" });
    var commentFieldWrap = h("div", { style: { marginTop: "12px" } },
      GL.field("Comment text (optional — leave blank for AI draft)", commentTa),
      ruleHint
    );

    function refreshPhonePicker() {
      var prev = phoneSel.value;
      GL.clear(phoneSel);
      var allowGroup = (actionMode === "like");
      var opts = buildTargetOptions(allowGroup);
      if (!opts.length) phoneSel.appendChild(h("option", { value: "P01", text: "P01" }));
      opts.forEach(function (o) {
        phoneSel.appendChild(h("option", { value: o.value, selected: o.value === prev, text: o.label }));
      });
      populatePersonaSelect(personaSel, phoneSel.value, "");
    }
    phoneSel.addEventListener("change", function () { populatePersonaSelect(personaSel, phoneSel.value, ""); });

    function updateLiveRule() {
      var res = GL.validateCommentText(commentTa.value);
      ruleHint.textContent = res.message;
      ruleHint.className = "rule-hint " + (res.empty ? "" : (res.ok ? "ok" : "bad"));
      return res;
    }
    commentTa.addEventListener("input", updateLiveRule);

    var actionSeg = h("div", { class: "seg-tabs" });
    function renderActionSeg() {
      GL.clear(actionSeg);
      [["like", "Like only"], ["comment", "Comment"], ["like+comment", "Like + Comment"]].forEach(function (it) {
        actionSeg.appendChild(h("button", {
          type: "button",
          class: "seg-tab" + (actionMode === it[0] ? " active" : ""),
          onclick: function () {
            actionMode = it[0];
            renderActionSeg();
            refreshPhonePicker();
            commentFieldWrap.classList.toggle("hidden", actionMode === "like");
          }
        }, it[1]));
      });
    }

    function submitNewVideo(ev) {
      ev.preventDefault();
      var link = urlInp.value.trim();
      var target = phoneSel.value.trim();
      if (!link || !target) { GL.toast("Choose a phone and paste a YouTube video link.", "bad"); return; }
      var wantsComment = actionMode !== "like";
      var typed = wantsComment ? commentTa.value.trim() : "";
      if (wantsComment && typed) {
        var check = GL.validateCommentText(typed);
        if (!check.ok) { GL.toast(check.message, "bad"); return; }
      }
      var initialStatus = (!wantsComment || typed) ? "approved" : "";
      GL.api("POST", "/api/table/videos", {
        enabled: true,
        phone: target,
        account: personaSel.value,
        action: actionMode,
        video_link: link,
        comment: typed,
        status: initialStatus,
        note: typed ? "your own comment" : (actionMode === "like" ? "like only: ready to queue" : "")
      }).then(function () {
        urlInp.value = ""; commentTa.value = ""; updateLiveRule();
        if (wantsComment && !typed) {
          filterTab = "review";
          GL.toast("Added video — drafting grounded comment options...", "ok");
          return GL.action("draft_videos", {}).then(function () { return reload(); });
        }
        filterTab = "approved";
        GL.toast("Added and marked Approved.", "ok");
        return reload();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function renderFilterTabs() {
      GL.clear(tabsWrap);
      var counts = {
        review: rows.filter(function (r) { return !r.status || r.status === "review_ready" || r.status === "error" || r.status === "skipped"; }).length,
        approved: rows.filter(function (r) { return r.status === "approved" || r.status === "held"; }).length,
        history: rows.filter(function (r) { return r.status === "queued"; }).length,
        all: rows.length
      };
      var seg = h("div", { class: "seg-tabs" });
      [
        ["review", "Needs Review (" + counts.review + ")"],
        ["approved", "Approved (" + counts.approved + ")"],
        ["history", "Queued (" + counts.history + ")"],
        ["all", "All (" + counts.all + ")"]
      ].forEach(function (t) {
        seg.appendChild(h("button", {
          type: "button",
          class: "seg-tab" + (filterTab === t[0] ? " active" : ""),
          onclick: function () { filterTab = t[0]; renderFilterTabs(); renderCards(); }
        }, t[1]));
      });
      tabsWrap.appendChild(seg);
    }

    function renderCards() {
      GL.clear(cardsBox);
      var visible = rows.filter(function (r) {
        var st = String(r.status || "");
        if (filterTab === "review") return !st || st === "review_ready" || st === "error" || st === "skipped";
        if (filterTab === "approved") return st === "approved" || st === "held";
        if (filterTab === "history") return st === "queued";
        return true;
      });
      if (!visible.length) {
        cardsBox.appendChild(GL.empty("Nothing in this view", "Add a YouTube video above or switch tabs to view approved and queued items."));
        return;
      }
      visible.forEach(function (r) {
        var wantsComment = r.action !== "like";
        var alts = String(r.alternatives || "").split("||").map(function (x) { return x.trim(); }).filter(Boolean);
        var cardRuleEl = wantsComment ? h("div", { class: "rule-hint" }) : null;
        var editTa = wantsComment ? h("textarea", {
          rows: "2",
          "aria-label": "Comment draft for " + (r.phone || "phone"),
          value: r.comment || "",
          placeholder: "(Waiting for AI draft — click Draft Waiting Comments above or type your own)",
          oninput: function () {
            if (!cardRuleEl) return;
            var chk = GL.validateCommentText(editTa.value);
            cardRuleEl.textContent = chk.empty ? "" : chk.message;
            cardRuleEl.className = "rule-hint " + (chk.empty ? "hidden" : (chk.ok ? "ok" : "bad"));
          },
          onchange: function () {
            var val = editTa.value.trim();
            if (val) {
              var chk = GL.validateCommentText(val);
              if (!chk.ok) { GL.toast(chk.message, "bad"); return; }
            }
            var patch = { comment: val };
            if (val && (r.status === "error" || r.status === "skipped")) {
              patch.status = "review_ready";
              patch.note = "your own comment";
            }
            GL.api("PUT", "/api/table/videos/" + r.id, patch).then(function () {
              GL.toast("Saved comment text.", "ok");
              reload();
            }).catch(function (e) { GL.toast(e.message, "bad"); });
          }
        }) : null;
        if (editTa && cardRuleEl) {
          var initChk = GL.validateCommentText(editTa.value);
          cardRuleEl.textContent = initChk.empty ? "" : initChk.message;
          cardRuleEl.className = "rule-hint " + (initChk.empty ? "hidden" : (initChk.ok ? "ok" : "bad"));
        }

        cardsBox.appendChild(h("div", { class: "wf-card" + (r.status === "error" ? " problem" : "") },
          h("div", { class: "wf-head" },
            h("div", { class: "wf-meta" },
              h("span", { class: "phone-tag", text: r.phone || "Phone" }),
              r.account ? h("span", { class: "channel-tag", text: r.account }) : null,
              h("span", { class: "badge b-info", text: r.action || "like" }),
              GL.badge(r.status, "Waiting for draft")
            ),
            h("div", { class: "row" },
              (r.status === "review_ready" || (!r.status && (!wantsComment || r.comment))) ? h("button", {
                type: "button", class: "btn sm primary",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.api("PUT", "/api/table/videos/" + r.id, { status: "approved" }).then(function () {
                      GL.toast("Approved for queueing.", "ok");
                      return reload();
                    });
                  });
                }
              }, GL.icon(GL.ICONS.check, 14), "Approve") : null,
              r.status === "approved" ? h("button", {
                type: "button", class: "btn sm accent",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("queue_videos", { run: true, id: r.id, hold_others: false }).then(function (res) {
                      if (!res.ok) {
                        var errObj = res.fire || res;
                        GL.toast(GL.explain(errObj.error || res.error, errObj), "bad");
                        return reload();
                      }
                      GL.toast("Queued video on " + (r.phone || "phone") + ".", "ok");
                      if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                      return reload();
                    });
                  });
                }
              }, "Queue & Run") : null,
              (["error", "skipped", "held", "approved"].indexOf(r.status) >= 0) ? h("button", {
                type: "button", class: "btn sm",
                onclick: function () {
                  GL.api("PUT", "/api/table/videos/" + r.id, { status: "" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
                }
              }, "Reset") : null,
              h("button", {
                type: "button", class: "icon-btn del", title: "Delete", "aria-label": "Delete video",
                onclick: function () {
                  GL.confirm({ title: "Remove this video?", text: r.video_link || "", danger: true, okText: "Delete" }).then(function (y) {
                    if (!y) return;
                    GL.api("DELETE", "/api/table/videos/" + r.id).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
                  });
                }
              }, GL.icon(GL.ICONS.trash, 15))
            )
          ),
          h("div", null,
            /^https?:\/\//i.test(String(r.video_link || ""))
              ? h("a", { href: r.video_link, target: "_blank", rel: "noopener noreferrer", style: { fontWeight: "620", overflowWrap: "anywhere" }, text: r.video_link })
              : h("span", { text: r.video_link || "" })
          ),
          (r.summary || r.evidence) ? h("div", { class: "well", style: { fontSize: "0.86rem" } },
            r.summary ? h("div", null, h("b", { text: "Video summary: " }), r.summary) : null,
            r.evidence ? h("div", { style: { marginTop: "4px", color: "var(--accent)", fontWeight: "600" } }, "Grounded moment: " + r.evidence) : null
          ) : null,
          editTa ? h("div", null, editTa, cardRuleEl) : null,
          alts.length ? h("div", { style: { display: "grid", gap: "6px" } },
            h("div", { class: "small muted", style: { fontWeight: "640" }, text: "Alternative drafts (click to swap):" }),
            alts.map(function (alt) {
              return h("div", { class: "row spread well", style: { padding: "8px 12px" } },
                h("span", { class: "small", text: alt }),
                h("button", {
                  type: "button", class: "btn sm",
                  onclick: function () {
                    GL.api("PUT", "/api/table/videos/" + r.id, { comment: alt }).then(function () {
                      GL.toast("Swapped comment.", "ok");
                      reload();
                    }).catch(function (e) { GL.toast(e.message, "bad"); });
                  }
                }, "Use this")
              );
            })
          ) : null,
          r.note ? h("div", { class: "small muted", text: r.note + (r.created_by ? " · Added by @" + r.created_by : "") }) : null
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/videos").then(function (d) {
        rows = (d.rows || []).slice().reverse();
        renderFilterTabs();
        renderCards();
        if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
      }).catch(function (e) {
        GL.clear(cardsBox).appendChild(GL.empty("Could not load Videos", e.message));
      });
    }

    function draftNow() {
      return GL.action("draft_videos", {}).then(function (r) {
        var d = r.result || {};
        GL.toast("Drafted: " + (d.drafted || 0) + ", auto-approved: " + (d.approved || 0) + (d.errors ? (", errors: " + d.errors) : ""), "ok");
        return reload();
      });
    }

    function queueApproved(run) {
      return GL.previewFlow({
        title: run ? "Queue & run approved videos" : "Queue approved videos",
        okText: run ? "Queue & start worker" : "Queue approved",
        intro: "Checks per-phone duplicate protection and daily like/comment safety limits before queuing.",
        dry: function () { return GL.action("queue_videos", { dry_run: true }); },
        real: function () { return GL.action("queue_videos", { run: !!run, hold_others: false }); }
      }).then(reload);
    }

    renderActionSeg();
    refreshPhonePicker();
    updateLiveRule();

    var composerCard = h("form", { class: "card", onsubmit: submitNewVideo },
      h("div", { class: "row spread", style: { marginBottom: "12px" } },
        h("h2", { text: "New Video Engagement" }),
        actionSeg
      ),
      h("div", { class: "form-grid" },
        GL.field("Phone", phoneSel),
        GL.field("YouTube Channel / Persona", personaSel),
        GL.field("YouTube Video Link", urlInp, "span-2")
      ),
      commentFieldWrap,
      h("div", { class: "row spread gap-top" },
        h("span", { class: "small muted", text: "Each phone never repeats the same video or duplicate comment text." }),
        h("button", { type: "submit", class: "btn primary" }, "Add Video Engagement")
      )
    );

    box.append(
      GL.pageHead("Videos", "Draft grounded YouTube comments, review timestamped evidence, and queue likes or comments safely.", GL.helpBtn("Videos")),
      composerCard,
      h("div", { class: "toolbar gap-top" },
        tabsWrap,
        h("div", { class: "grow" }),
        bt("Draft Waiting Comments", "", draftNow),
        bt("Queue Approved", "", function () { return queueApproved(false); }),
        bt("Queue & Run Now", "primary", function () { return queueApproved(true); })
      ),
      cardsBox
    );
    reload();
  };

  // ---- 1-Click Quick Tasks (#/manual) -------------------------------------------------------------------------------------
  GL.pages.manual = function (box) {
    var PRESET_CARDS = [
      { id: "watch", task: "Watch YouTube video", icon: "play", title: "Watch YouTube Video", desc: "Opens YouTube, clears ads, and watches for your chosen duration.", needsUrl: true, needsDur: true, allowGroup: true },
      { id: "like", task: "Like video", icon: "check", title: "Like Video", desc: "Watches, clears ads, taps Like once, and saves a proof screenshot.", needsUrl: true, allowGroup: true },
      { id: "comment", task: "Comment on video", icon: "video", title: "Comment on Video", desc: "Opens video on one phone, clears ads, and posts a validated comment.", needsUrl: true, needsComment: true, allowGroup: false },
      { id: "shorts", task: "Browse YouTube Shorts (~2 min)", icon: "flame", title: "Browse Shorts (~2 min)", desc: "Natural 2-minute Shorts feed swipe session — zero link needed.", allowGroup: true },
      { id: "desclink", task: "Click description link", icon: "clip", title: "Click Description Link", desc: "Expands video description, taps link #N, and browses in Chrome.", needsUrl: true, needsLinkNum: true, allowGroup: true },
      { id: "custom", task: "Take screenshot", icon: "bolt", title: "More Library Tasks", desc: "Pick any Library task or Playbook (Search YouTube, TikTok, Readiness).", isCustom: true, allowGroup: true }
    ];

    var selectedPreset = PRESET_CARDS[0];
    var durationSec = "90";
    var linkNum = "1";

    var presetGridEl = h("div", { class: "preset-grid" });
    var phoneSel = h("select", { "aria-label": "Target phone or group" });
    var personaSel = h("select", { "aria-label": "YouTube channel or persona" });
    var customTaskSel = h("select", { "aria-label": "Library task or playbook" });
    var urlInp = h("input", { type: "text", placeholder: "https://www.youtube.com/watch?v=...", autocomplete: "off" });
    var commentTa = h("textarea", { rows: "2", placeholder: "Type a natural 20-150 character plain-ASCII comment (no emojis, links, @ or #)..." });
    var commentRuleEl = h("div", { class: "rule-hint" });
    var durInp = h("input", { type: "number", "aria-label": "Duration in seconds", value: "90", min: "10", max: "600", style: { width: "105px" } });
    var linkNumSel = h("select", { "aria-label": "Description link index", style: { width: "120px" } }, ["1", "2", "3", "4", "5", "6", "7", "8", "9"].map(function (n) {
      return h("option", { value: n, text: "Link #" + n });
    }));
    var dynamicFields = h("div", { class: "gap-top" });
    var recentBox = h("div", { class: "workflow-list" });

    commentTa.addEventListener("input", function () {
      var chk = GL.validateCommentText(commentTa.value);
      commentRuleEl.textContent = chk.empty ? "Required: 20-" + chk.max + " plain ASCII characters." : chk.message;
      commentRuleEl.className = "rule-hint " + (!chk.empty && chk.ok ? "ok" : "bad");
    });

    function refreshTargets() {
      var prev = phoneSel.value;
      GL.clear(phoneSel);
      var opts = buildTargetOptions(selectedPreset.allowGroup);
      if (!opts.length) phoneSel.appendChild(h("option", { value: "P01", text: "P01" }));
      opts.forEach(function (o) {
        phoneSel.appendChild(h("option", { value: o.value, selected: o.value === prev, text: o.label }));
      });
      populatePersonaSelect(personaSel, phoneSel.value, "");
    }
    phoneSel.addEventListener("change", function () { populatePersonaSelect(personaSel, phoneSel.value, ""); });

    function populateCustomTasks() {
      GL.clear(customTaskSel);
      var all = (GL.lookups.tasks || []).concat(GL.lookups.playbooks || []);
      if (!all.length) all = ["Take screenshot", "Search YouTube", "Open TikTok", "Check phone is online"];
      all.forEach(function (t) {
        customTaskSel.appendChild(h("option", { value: t, selected: t === "Take screenshot", text: t }));
      });
    }

    function renderPresets() {
      GL.clear(presetGridEl);
      PRESET_CARDS.forEach(function (p) {
        var active = selectedPreset.id === p.id;
        presetGridEl.appendChild(h("button", {
          type: "button",
          class: "preset-tile" + (active ? " selected" : ""),
          onclick: function () {
            selectedPreset = p;
            renderPresets();
            refreshTargets();
            renderDynamicFields();
          }
        },
          h("div", { class: "preset-icon" }, GL.icon(GL.ICONS[p.icon] || GL.ICONS.bolt, 18)),
          h("div", { class: "preset-title", text: p.title }),
          h("div", { class: "preset-desc", text: p.desc })
        ));
      });
    }

    function renderDynamicFields() {
      GL.clear(dynamicFields);
      var p = selectedPreset;
      if (p.isCustom) {
        populateCustomTasks();
        dynamicFields.appendChild(h("div", { class: "form-grid" },
          GL.field("Task or Playbook", customTaskSel),
          GL.field("Value / Search / URL (if needed)", urlInp),
          GL.field("Seconds (optional)", durInp)
        ));
        return;
      }
      if (p.needsUrl) {
        dynamicFields.appendChild(GL.field("YouTube Video URL", urlInp));
      }
      if (p.needsDur) {
        var durChips = h("div", { class: "row", style: { marginTop: "10px" } },
          h("span", { class: "small muted", style: { fontWeight: "620" }, text: "Watch duration:" }),
          [["45", "45s"], ["90", "90s"], ["180", "3 min"]].map(function (d) {
            return h("button", {
              type: "button",
              class: "seto-chip" + (durationSec === d[0] ? " active" : ""),
              onclick: function () { durationSec = d[0]; durInp.value = d[0]; renderDynamicFields(); }
            }, d[1]);
          }),
          durInp
        );
        durInp.oninput = function () { durationSec = durInp.value.trim(); };
        dynamicFields.appendChild(durChips);
      }
      if (p.needsLinkNum) {
        linkNumSel.value = linkNum;
        linkNumSel.onchange = function () { linkNum = linkNumSel.value; };
        dynamicFields.appendChild(h("div", { class: "row", style: { marginTop: "10px" } },
          h("label", { class: "small", style: { fontWeight: "640" }, text: "Which link in the video description?" }),
          linkNumSel
        ));
      }
      if (p.needsComment) {
        dynamicFields.appendChild(h("div", { style: { marginTop: "10px" } },
          GL.field("Comment to post", commentTa),
          commentRuleEl
        ));
        commentTa.dispatchEvent(new Event("input"));
      }
    }

    function submitQuickTask(ev) {
      ev.preventDefault();
      var p = selectedPreset;
      var target = phoneSel.value.trim();
      var taskName = p.isCustom ? customTaskSel.value : p.task;
      var val = "";
      var dur = "";

      if (p.isCustom) {
        val = urlInp.value.trim();
        dur = durInp.value.trim();
      } else {
        if (p.needsUrl) {
          var rawUrl = urlInp.value.trim();
          if (!rawUrl) { GL.toast("Paste a YouTube video link first.", "bad"); urlInp.focus(); return; }
          val = rawUrl;
        }
        if (p.needsDur) dur = durInp.value.trim() || "90";
        if (p.needsLinkNum) val = val + " | #" + (linkNumSel.value || "1");
        if (p.needsComment) {
          var cText = commentTa.value.trim();
          var chk = GL.validateCommentText(cText);
          if (chk.empty || !chk.ok) { GL.toast(chk.empty ? "Type a 20-150 character comment first." : chk.message, "bad"); commentTa.focus(); return; }
          val = val + " | " + cText;
        }
      }

      GL.action("quick_task", {
        phone: target,
        account: personaSel.value,
        task: taskName,
        value: val,
        duration_s: dur,
        run: true
      }).then(function (res) {
        if (!res.ok) {
          GL.toast(GL.explain(res.error, res), "bad");
          return;
        }
        if (p.needsComment) commentTa.value = "";
        GL.toast("Queued " + res.enqueued + " task(s) on " + target + " (" + res.batch + ").", "ok");
        if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
        loadRecentTasks();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function loadRecentTasks() {
      var mineFilter = GL.isAdmin() ? "" : ("&created_by=" + encodeURIComponent(GL.currentUsername()));
      return GL.get("/api/log/tasks?limit=18" + mineFilter).then(function (d) {
        GL.clear(recentBox);
        var list = d.rows || [];
        if (!list.length) {
          recentBox.appendChild(GL.empty("No recent tasks queued yet", "Pick a 1-Click card above and click Queue & Run Now."));
          return;
        }
        list.slice(0, 12).forEach(function (t) {
          var canCancel = (t.status === "pending" || !t.status) && (GL.isAdmin() || t.created_by === GL.currentUsername());
          recentBox.appendChild(h("div", { class: "wf-card", style: { padding: "14px 17px", gap: "6px" } },
            h("div", { class: "wf-head" },
              h("div", { class: "wf-meta" },
                h("span", { class: "phone-tag", text: t.phone || "Phone" }),
                t.account ? h("span", { class: "channel-tag", text: t.account }) : null,
                h("strong", { text: t.task || t.action }),
                GL.badge(t.status)
              ),
              canCancel ? h("button", {
                type: "button", class: "btn sm danger",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("cancel_my_task", { task_id: t.task_id }).then(function (r) {
                      if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
                      GL.toast("Task cancelled.", "ok");
                      loadRecentTasks();
                    });
                  });
                }
              }, "Cancel") : null
            ),
            t.value ? h("div", { class: "small muted", style: { overflowWrap: "anywhere" }, text: t.value }) : null,
            t.result ? h("div", { class: "small", text: t.result }) : null,
            h("div", { class: "small muted row spread" },
              h("span", { text: (t.created_by ? "Queued by @" + t.created_by + " · " : "") + GL.fmtTime(t.created_at) }),
              h("span", { class: "mono", text: t.batch || "" })
            )
          ));
        });
      }).catch(function () {});
    }

    renderPresets();
    refreshTargets();
    renderDynamicFields();

    var targetFld = GL.field("Target Phone or Group", phoneSel);
    var launcherCard = h("form", { class: "card", onsubmit: submitQuickTask },
      h("h2", { style: { marginBottom: "12px" }, text: "Choose a Task" }),
      presetGridEl,
      h("h2", { style: { marginBottom: "10px" }, text: "Target & Details" }),
      h("div", { class: "form-grid" },
        targetFld,
        GL.field("YouTube Channel / Persona", personaSel)
      ),
      dynamicFields,
      h("div", { class: "row spread gap-top" },
        h("span", { class: "small muted", text: "Runs alongside other team tasks without interrupting anyone else's queue." }),
        h("button", { type: "submit", class: "btn primary", style: { padding: "10px 20px" } }, GL.icon(GL.ICONS.bolt, 16), "Queue & Run Now")
      )
    );

    box.append(
      GL.pageHead("1-Click Quick Tasks", "Queue common YouTube, TikTok, and affiliate link tasks in one step — no spreadsheet setup needed.", GL.helpBtn("1-Click")),
      launcherCard,
      h("div", { class: "gap-top" },
        h("div", { class: "row spread", style: { marginBottom: "10px" } },
          h("h2", { text: "Recent Queued Tasks" }),
          h("button", { type: "button", class: "btn sm", onclick: loadRecentTasks }, "Refresh")
        ),
        recentBox
      )
    );
    loadRecentTasks();
    var recentBusy = false;
    var timer = setInterval(function () {
      if (recentBusy || !GL.canAutoRefresh(box)) return;
      recentBusy = true;
      Promise.resolve(loadRecentTasks()).then(function () { recentBusy = false; }, function () { recentBusy = false; });
    }, 12000);
    return function () { clearInterval(timer); };
  };

  // ---- Routine (Modern Step Pipeline + Slide-Over Editor, Admin-only) -----------------------------------------------------
  GL.pages.routine = function (box) {
    var rows = [];
    var listEl = h("div", { class: "pipeline-list" });
    var countBadge = h("span", { class: "badge b-teal", text: "0 active steps" });

    function routineFields() {
      return [
        { key: "enabled", label: "Run this step daily", type: "bool", defaultValue: true },
        {
          key: "phone",
          label: "Target Phone or Group",
          type: "select",
          allowCustom: true,
          customLabel: "+ Custom target...",
          placeholder: "e.g. P01 or Watch 1",
          options: function () {
            var out = [["", "(Choose phone or group...)"]];
            (GL.lookups.groups || []).forEach(function (g) { out.push([g, "Group · " + g]); });
            (GL.lookups.phones || []).forEach(function (p) { out.push([p, "Phone · " + p]); });
            return out;
          },
          half: true
        },
        {
          key: "account",
          label: "YouTube Channel / Slot (optional)",
          type: "select",
          allowCustom: true,
          emptyLabel: "(Active channel on phone)",
          customLabel: "+ Custom channel...",
          placeholder: "Channel name or @handle",
          options: function () { return [""].concat(GL.lookups.accounts || []); },
          half: true
        },
        { key: "task", label: "Task or Playbook", type: "select", emptyLabel: "(Choose task or playbook...)", options: function () { return [""].concat(GL.lookups.tasks || [], GL.lookups.playbooks || []); } },
        { key: "value", label: "Target URL or Value (optional)", type: "area", placeholder: "https://www.youtube.com/watch?v=... or search phrase" },
        { key: "duration_s", label: "Duration in seconds (optional)", type: "number", placeholder: "90", half: true },
        { key: "note", label: "Operational Note (optional)", type: "text", placeholder: "Morning batch", half: true }
      ];
    }

    function openStepEditor(row) {
      var isNew = !row;
      GL.openFormDrawer({
        title: isNew ? "Add Daily Routine Step" : ("Edit Routine Step · " + (row.phone || "Target")),
        subtitle: "Steps execute from top to bottom at the daily schedule time configured in Settings.",
        saveLabel: isNew ? "Add Step" : "Save Step",
        values: row || { enabled: true },
        fields: routineFields(),
        onSave: function (payload) {
          if (!payload.phone || !payload.task) {
            GL.toast("Choose both a target phone/group and a task or playbook.", "bad");
            return false;
          }
          var req = isNew ? GL.api("POST", "/api/table/routine", payload) : GL.api("PUT", "/api/table/routine/" + row.id, payload);
          return req.then(function () {
            GL.toast(isNew ? "Added routine step." : "Saved routine step.", "ok");
            return reload();
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Remove routine step?", text: (row.phone || "") + " — " + (row.task || ""), danger: true, okText: "Remove" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/routine/" + row.id).then(function () {
              GL.toast("Removed routine step.", "ok");
              return reload();
            });
          });
        }
      });
    }

    function draw() {
      GL.clear(listEl);
      var activeCount = rows.filter(function (r) { return !!r.enabled; }).length;
      countBadge.textContent = activeCount + " active of " + rows.length + " step(s)";
      if (!rows.length) {
        listEl.appendChild(GL.empty("Daily Routine is empty", "Click Add Routine Step above to schedule tasks or playbooks that run automatically every day."));
        return;
      }
      rows.forEach(function (r, idx) {
        var sw = h("input", {
          type: "checkbox",
          checked: !!r.enabled,
          "aria-label": "Enable routine step " + (idx + 1),
          onchange: function () {
            GL.api("PUT", "/api/table/routine/" + r.id, { enabled: sw.checked }).then(reload).catch(function (e) {
              sw.checked = !!r.enabled;
              GL.toast(e.message, "bad");
            });
          }
        });
        listEl.appendChild(h("div", { class: "pipeline-card" + (!r.enabled ? " is-off" : "") },
          h("div", { class: "entity-title-row", style: { flex: "1", minWidth: "240px" } },
            h("span", { class: "step-num-pill", text: String(idx + 1).padStart(2, "0") }),
            h("label", { class: "switch", title: "Enable step" }, sw, h("span")),
            h("span", { class: "phone-tag", text: r.phone || "Target" }),
            r.account ? h("span", { class: "channel-tag", text: r.account }) : null,
            h("strong", { style: { color: "var(--ink)", fontSize: "0.96rem" }, text: r.task || "(pick task)" }),
            r.duration_s ? h("span", { class: "badge b-grey", text: r.duration_s + "s" }) : null,
            r.value ? h("span", { class: "small muted", style: { overflowWrap: "anywhere" }, text: String(r.value).slice(0, 90) }) : null,
            r.note ? h("span", { class: "kw-tag", text: r.note }) : null
          ),
          h("div", { class: "row", style: { gap: "5px" } },
            h("button", { type: "button", class: "btn sm", onclick: function () { openStepEditor(r); } }, "Edit"),
            h("button", {
              type: "button", class: "icon-btn", disabled: idx === 0, title: "Move up", "aria-label": "Move step up",
              onclick: function () { GL.api("POST", "/api/table/routine/" + r.id + "/move", { direction: "up" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); }); }
            }, GL.icon(GL.ICONS.up, 16)),
            h("button", {
              type: "button", class: "icon-btn", disabled: idx === rows.length - 1, title: "Move down", "aria-label": "Move step down",
              onclick: function () { GL.api("POST", "/api/table/routine/" + r.id + "/move", { direction: "down" }).then(reload).catch(function (e) { GL.toast(e.message, "bad"); }); }
            }, GL.icon(GL.ICONS.down, 16)),
            h("button", {
              type: "button", class: "icon-btn del", title: "Delete step", "aria-label": "Delete step",
              onclick: function () {
                GL.confirm({ title: "Delete routine step?", text: (r.phone || "") + " — " + (r.task || ""), danger: true, okText: "Delete" }).then(function (yes) {
                  if (!yes) return;
                  GL.api("DELETE", "/api/table/routine/" + r.id).then(reload).catch(function (e) { GL.toast(e.message, "bad"); });
                });
              }
            }, GL.icon(GL.ICONS.trash, 15))
          )
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/routine").then(function (d) {
        rows = d.rows || [];
        draw();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Daily Routine", e.message)); });
    }

    box.append(
      GL.pageHead("Daily Routine", "Fixed daily pipeline queued automatically at your scheduled run time.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openStepEditor(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Routine Step")),
      h("div", { class: "strip" }, "Configured schedule time lives in ", h("a", { href: "#/settings", text: "Settings" }), ". Steps execute sequentially per phone from top to bottom."),
      h("div", { class: "toolbar" },
        countBadge,
        h("div", { class: "grow" }),
        bt("Preview Today's Plan", "", function () {
          return GL.previewFlow({ title: "Today's plan", intro: "Dry-run preview of expanded tasks.", dry: function () { return GL.action("enqueue_routine", { dry_run: true }); } });
        }),
        bt("Refresh", "", reload)
      ),
      listEl
    );
    reload();
  };

  // ---- Phones (Modern Fleet Device Cards + Filter Pills + Slide-Over Inspector, Admin-only) -------------------------------
  function maskProxy(v) {
    v = String(v || ""); if (!v) return { text: "", hidden: false };
    var hidden = v.indexOf("***") >= 0 || v.indexOf("@") >= 0;
    var text = v.replace(/^((?:[a-z][a-z0-9+.-]*:\/\/)?)[^@\/\s]+@/i, "$1");
    return { text: text, hidden: hidden };
  }

  GL.pages.phones = function (box) {
    var rows = [];
    var selectedIds = {};
    var q = "";
    var activeFilter = "all"; // all | ready | attention | group:<name>
    var tilesBox = h("div", { class: "tiles" });
    var pillsBox = h("div", { class: "filter-pills" });
    var gridEl = h("div", { class: "entity-grid wide" });
    var selCountSpan = h("span", { class: "small muted tabular" });

    function tile(l, n, cls, sub) {
      return h("div", { class: "tile " + (cls || "") }, h("div", { class: "n", text: String(n) }), h("div", { class: "l", text: l }), h("div", { class: "h", text: sub }));
    }

    function isHoldRow(r) {
      return String(r.group || "").trim().toLowerCase() === "hold";
    }

    function matchesFilter(r) {
      if (activeFilter === "ready" && (!r.enabled || !r.engage_ready || isHoldRow(r))) return false;
      if (activeFilter === "attention" && (r.engage_ready && !isHoldRow(r) && r.enabled)) return false;
      if (activeFilter.indexOf("group:") === 0 && String(r.group || "") !== activeFilter.slice(6)) return false;
      if (q) {
        var hay = [r.label, r.phone_id, r.group, r.google_account, r.engage_note, r.proxy, r.proxy_location, r.youtube_channel, r.tiktok, r.phone_number].join(" ").toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    }

    function selectedLabels() {
      return rows.filter(function (r) { return selectedIds[r.id] && r.label; }).map(function (r) { return r.label; });
    }

    function updateSelectionLabel() {
      var n = selectedLabels().length;
      selCountSpan.textContent = n ? (n + " selected") : "";
    }

    function openPhoneDrawer(row) {
      var isNew = !row;
      var pm = maskProxy(row && row.proxy);
      GL.openFormDrawer({
        title: isNew ? "Add Cloud Phone" : ("Edit Phone · " + (row.label || "Device")),
        subtitle: "Store account display labels only — never enter Google account passwords here.",
        saveLabel: isNew ? "Add Phone" : "Save Changes",
        values: row ? Object.assign({}, row, { proxy: pm.hidden ? "" : pm.text }) : { enabled: true, type: "cloud", engage_ready: false },
        fields: [
          { key: "enabled", label: "Enabled for scheduling & tasks", type: "bool", defaultValue: true },
          { key: "label", label: "Phone Label", type: "text", placeholder: "e.g. P01", half: true },
          { key: "type", label: "Device Type", type: "select", options: [["cloud", "Cloud (GeeLark)"], ["local", "Local ADB"]], half: true },
          { key: "phone_id", label: "GeeLark Profile ID (or ADB serial)", type: "text", mono: true, placeholder: "18-digit GeeLark environment ID" },
          {
            key: "group",
            label: "Fleet Group",
            type: "select",
            allowCustom: true,
            emptyLabel: "(Unassigned)",
            customLabel: "+ New group...",
            customPlaceholder: "e.g. Watch 5",
            options: function () {
              var out = [""];
              (GL.lookups.groups || []).forEach(function (g) { if (g && out.indexOf(g) < 0) out.push(g); });
              rows.forEach(function (r) { if (r.group && out.indexOf(r.group) < 0) out.push(r.group); });
              if (out.indexOf("Hold") < 0) out.push("Hold");
              return out;
            },
            half: true
          },
          { key: "proxy_location", label: "Region / Country", type: "text", placeholder: "USA", half: true },
          {
            key: "proxy",
            label: "Proxy Endpoint",
            type: pm.hidden ? "secret" : "text",
            hasSaved: pm.hidden,
            mono: true,
            placeholder: pm.hidden ? ("Saved (" + pm.text + ") — leave blank to keep") : "host:port",
            help: pm.hidden ? ("Current endpoint: " + pm.text + " (credentials masked on server; leave blank to preserve).") : "Format: host:port (proxy credentials are masked once stored)."
          },
          { key: "youtube_channel", label: "Primary YouTube Channel", type: "text", placeholder: "Channel display name", half: true },
          { key: "tiktok", label: "TikTok Handle (optional)", type: "text", placeholder: "@handle", half: true },
          { key: "google_account", label: "Google Account Label (no passwords)", type: "text", placeholder: "Display label or identifier only", half: true },
          { key: "phone_number", label: "Contact / Onboarding Phone (optional)", type: "text", placeholder: "+1...", half: true },
          { key: "engage_ready", label: "Marked Ready for Engagement", type: "bool", help: "Automatically updated whenever a Readiness Check runs." },
          { key: "engage_note", label: "Readiness Diagnosis Note", type: "area", placeholder: "signed in, English keyboard..." }
        ],
        onSave: function (payload) {
          if (!payload.label) { GL.toast("Enter a phone label such as P01.", "bad"); return false; }
          if (!isNew && pm.hidden && !payload.proxy) delete payload.proxy;
          var req = isNew ? GL.api("POST", "/api/table/phones", payload) : GL.api("PUT", "/api/table/phones/" + row.id, payload);
          return req.then(function () {
            GL.toast(isNew ? ("Added " + payload.label + ".") : ("Saved " + payload.label + "."), "ok");
            return refreshLookups().then(reload);
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Delete phone " + (row.label || "") + "?", text: "Removes this phone profile from the dashboard table.", danger: true, okText: "Delete" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/phones/" + row.id).then(function () {
              delete selectedIds[row.id];
              GL.toast("Deleted " + (row.label || "phone") + ".", "ok");
              return refreshLookups().then(reload);
            });
          });
        }
      });
    }

    function runCheck(labels) {
      if (labels && !labels.length) { GL.toast("Tick at least one phone card first.", "bad"); return Promise.resolve(); }
      var many = labels ? (labels.length === 1 ? labels[0] : (labels.length + " selected phones")) : "every enabled phone outside Hold";
      return GL.confirm({ title: "Run readiness check?", text: "Queues a short readiness test (YouTube, Chrome, Google sign-in, English keyboard) on " + many + ".", okText: "Queue check" }).then(function (yes) {
        if (!yes) return;
        return GL.action("readiness", labels ? { labels: labels, run: true } : { run: true }).then(function (r) { return GL.resultDialog(r, "Phone readiness checks"); });
      });
    }

    function renderSummaryAndPills() {
      GL.clear(tilesBox);
      var readyN = rows.filter(function (r) { return r.enabled && r.engage_ready && !isHoldRow(r); }).length;
      var holdOrFixN = rows.filter(function (r) { return !r.engage_ready || isHoldRow(r) || !r.enabled; }).length;
      var groupCounts = {};
      rows.forEach(function (r) {
        var g = String(r.group || "").trim();
        if (g) groupCounts[g] = (groupCounts[g] || 0) + 1;
      });
      var groupNames = Object.keys(groupCounts).sort();

      tilesBox.append(
        tile("Total Fleet", rows.length, "", "configured profiles"),
        tile("Engage Ready", readyN, readyN ? "ok" : "", "signed in & verified"),
        tile("Hold / Needs Check", holdOrFixN, holdOrFixN ? "warn" : "", "paused or untested"),
        tile("Active Groups", groupNames.length, "info", "routing pools")
      );

      GL.clear(pillsBox);
      var defs = [
        ["all", "All (" + rows.length + ")"],
        ["ready", "Ready (" + readyN + ")"],
        ["attention", "Hold / Needs Fix (" + holdOrFixN + ")"]
      ];
      groupNames.forEach(function (g) { defs.push(["group:" + g, g + " (" + groupCounts[g] + ")"]); });
      defs.forEach(function (d) {
        pillsBox.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (activeFilter === d[0] ? " active" : ""),
          onclick: function () { activeFilter = d[0]; renderSummaryAndPills(); renderCards(); }
        }, d[1]));
      });
    }

    function renderCards() {
      GL.clear(gridEl);
      updateSelectionLabel();
      var visible = rows.filter(matchesFilter);
      if (!visible.length) {
        gridEl.appendChild(GL.empty(rows.length ? "No matching phones" : "No phones configured yet",
          rows.length ? "Try clearing your search or switching filter pills above." : "Click Add Phone in the top-right to register your first GeeLark profile."));
        return;
      }
      visible.forEach(function (r) {
        var hold = isHoldRow(r);
        var pm = maskProxy(r.proxy);
        var isSel = !!selectedIds[r.id];
        var selCb = h("input", {
          type: "checkbox",
          checked: isSel,
          "aria-label": "Select " + (r.label || "phone"),
          onchange: function () {
            selectedIds[r.id] = selCb.checked;
            cardEl.classList.toggle("is-selected", selCb.checked);
            updateSelectionLabel();
          }
        });
        var sw = h("input", {
          type: "checkbox",
          checked: !!r.enabled,
          "aria-label": "Enable " + (r.label || "phone"),
          onchange: function () {
            GL.api("PUT", "/api/table/phones/" + r.id, { enabled: sw.checked }).then(function () {
              r.enabled = sw.checked;
              renderSummaryAndPills();
              renderCards();
            }).catch(function (e) { sw.checked = !!r.enabled; GL.toast(e.message, "bad"); });
          }
        });

        var proxyDisplay = (r.proxy_location ? (r.proxy_location + " · ") : "") + (pm.text || "No proxy");
        var noteCls = (r.engage_ready && !hold) ? "ok" : (hold ? "warn" : "warn");

        var cardEl = h("div", {
          class: "entity-card" + (!r.enabled ? " is-off" : "") + (hold ? " is-hold" : "") + (isSel ? " is-selected" : "")
        },
          h("div", { class: "entity-head" },
            h("div", { class: "entity-title-row" },
              selCb,
              h("label", { class: "switch", title: "Enable phone" }, sw, h("span")),
              h("span", { class: "phone-tag", style: { fontSize: "0.86rem", padding: "4px 11px" }, text: r.label || "New" }),
              r.group ? h("span", { class: "badge " + (hold ? "b-warn" : "b-info"), text: r.group }) : null,
              h("span", { class: "badge " + (r.engage_ready ? "b-ok" : "b-warn"), text: r.engage_ready ? "Ready" : "Needs check" }),
              r.type === "local" ? h("span", { class: "badge b-grey", text: "Local ADB" }) : null
            ),
            h("div", { class: "row", style: { gap: "6px" } },
              r.label ? h("button", { type: "button", class: "btn sm", title: "Queue readiness check on " + r.label, onclick: function () { runCheck([r.label]); } }, "Check") : null,
              h("button", { type: "button", class: "btn sm", onclick: function () { openPhoneDrawer(r); } }, "Edit")
            )
          ),
          h("div", { class: "meta-grid" },
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "YouTube Channel" }),
              h("div", { class: "meta-v" + (r.youtube_channel ? "" : " muted"), text: r.youtube_channel || "Not set" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Account Label" }),
              h("div", { class: "meta-v" + (r.google_account ? "" : " muted"), text: r.google_account || "Not set" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Region & Proxy" }),
              h("div", { class: "meta-v mono", style: { fontSize: "0.81rem" }, text: proxyDisplay + (pm.hidden ? " (masked)" : "") })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "GeeLark Profile ID" }),
              r.phone_id ? h("button", {
                type: "button",
                class: "copy-chip",
                style: { padding: "2px 8px", fontSize: "0.77rem" },
                title: "Click to copy Profile ID",
                onclick: function () { GL.copyText(r.phone_id, (r.label || "phone") + " Profile ID"); }
              }, GL.icon(GL.ICONS.copy, 12), r.phone_id) : h("div", { class: "meta-v muted", text: "Missing ID" })
            ),
            (r.tiktok || r.phone_number) ? h("div", { class: "meta-item full" },
              h("div", { class: "meta-k", text: "Additional Handles" }),
              h("div", { class: "meta-v", text: [r.tiktok ? ("TikTok: " + r.tiktok) : "", r.phone_number ? ("Contact: " + r.phone_number) : ""].filter(Boolean).join(" · ") })
            ) : null
          ),
          r.engage_note ? h("div", { class: "note-strip " + noteCls, text: r.engage_note }) : null
        );
        gridEl.appendChild(cardEl);
      });
    }

    function reload() {
      return GL.get("/api/table/phones").then(function (d) {
        rows = d.rows || [];
        renderSummaryAndPills();
        renderCards();
      }).catch(function (e) { GL.clear(gridEl).appendChild(GL.empty("Could not load Fleet Phones", e.message)); });
    }

    var phoneSearch = h("input", {
      type: "search",
      "aria-label": "Filter phones",
      placeholder: "Filter phone, group, region, channel, or note...",
      oninput: function () { q = phoneSearch.value.trim().toLowerCase(); renderCards(); }
    });

    box.append(
      GL.pageHead("Fleet Phones", "Cloud Android profiles, group routing pools, masked proxies, and engagement readiness.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openPhoneDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Phone")),
      tilesBox,
      h("div", { style: { marginBottom: "12px" } }, pillsBox),
      h("div", { class: "toolbar" },
        phoneSearch,
        selCountSpan,
        h("div", { class: "grow" }),
        bt("Select Visible", "sm", function () {
          rows.filter(matchesFilter).forEach(function (r) { selectedIds[r.id] = true; });
          renderCards();
        }),
        bt("Clear Selection", "sm ghost", function () { selectedIds = {}; renderCards(); }),
        bt("Check Selected", "", function () { return runCheck(selectedLabels()); }),
        bt("Check All Ready", "", function () { return runCheck(null); })
      ),
      gridEl
    );
    reload();
  };

  // ---- Library (Modern Categorized Action Catalog Cards + Slide-Over Editor, Admin-only) ----------------------------------
  GL.pages.library = function (box) {
    var rows = [];
    var q = "";
    var activeCat = "";
    var pillsBox = h("div", { class: "filter-pills" });
    var hostEl = h("div", { style: { display: "grid", gap: "20px" } });

    function openTaskDrawer(row) {
      var isNew = !row;
      GL.openFormDrawer({
        title: isNew ? "New Library Task" : ("Edit Task · " + (row.name || "")),
        subtitle: "Library tasks appear in 1-Click Quick Tasks, Daily Routine, and Playbooks.",
        saveLabel: isNew ? "Create Task" : "Save Task",
        values: row || { category: "Watch and browse", action: "flow", params_template: "{}" },
        fields: [
          { key: "name", label: "Task Name", type: "text", placeholder: "e.g. Watch YouTube video" },
          {
            key: "category",
            label: "Category",
            type: "select",
            allowCustom: true,
            customLabel: "+ New category...",
            customPlaceholder: "e.g. Engagement",
            options: function () {
              var out = ["Watch and browse", "Engagement", "Account", "Apps and navigation", "Checks"];
              (GL.lookups.categories || []).forEach(function (c) { if (c && out.indexOf(c) < 0) out.push(c); });
              rows.forEach(function (r) { if (r.category && out.indexOf(r.category) < 0) out.push(r.category); });
              return out;
            },
            half: true
          },
          { key: "action", label: "Runner Action", type: "select", options: function () { return [""].concat(GL.lookups.actions || []); }, half: true },
          { key: "description", label: "Plain-English Description", type: "area", placeholder: "Explain clearly what the phone will do..." },
          { key: "value_hint", label: "Value / Input Hint (optional)", type: "text", placeholder: "e.g. YouTube video URL" },
          { key: "params_template", label: "Technical Parameters JSON Template", type: "area", rows: 5, mono: true, placeholder: '{"url":"{value}","duration_s":"{duration}"}', help: "Placeholders {value} and {duration} expand at queue time." }
        ],
        onSave: function (payload) {
          if (!payload.name || !payload.action) { GL.toast("Provide both a task name and a runner action.", "bad"); return false; }
          var req = isNew ? GL.api("POST", "/api/table/library", payload) : GL.api("PUT", "/api/table/library/" + row.id, payload);
          return req.then(function () {
            GL.toast(isNew ? "Created library task." : "Saved library task.", "ok");
            return refreshLookups().then(reload);
          });
        },
        onDelete: isNew ? null : function () {
          return GL.confirm({ title: "Delete library task?", text: (row.name || "") + " will be removed from the catalogue.", danger: true, okText: "Delete" }).then(function (yes) {
            if (!yes) return false;
            return GL.api("DELETE", "/api/table/library/" + row.id).then(function () {
              GL.toast("Deleted library task.", "ok");
              return refreshLookups().then(reload);
            });
          });
        }
      });
    }

    function renderPills() {
      GL.clear(pillsBox);
      var cats = {};
      rows.forEach(function (r) { var k = r.category || "Uncategorised"; cats[k] = (cats[k] || 0) + 1; });
      pillsBox.appendChild(h("button", {
        type: "button",
        class: "filter-pill" + (!activeCat ? " active" : ""),
        onclick: function () { activeCat = ""; renderPills(); renderCatalog(); }
      }, "All (" + rows.length + ")"));
      Object.keys(cats).forEach(function (c) {
        pillsBox.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (activeCat === c ? " active" : ""),
          onclick: function () { activeCat = c; renderPills(); renderCatalog(); }
        }, c + " (" + cats[c] + ")"));
      });
    }

    function renderCatalog() {
      GL.clear(hostEl);
      var filtered = rows.filter(function (r) {
        var cat = r.category || "Uncategorised";
        if (activeCat && cat !== activeCat) return false;
        if (q) {
          var hay = [r.name, r.description, r.value_hint, cat, r.action, r.params_template].join(" ").toLowerCase();
          if (hay.indexOf(q) < 0) return false;
        }
        return true;
      });
      if (!filtered.length) {
        hostEl.appendChild(GL.empty(rows.length ? "No matching tasks" : "Task Library is empty",
          rows.length ? "Try clearing your search or category filter." : "Click New Library Task in the top-right to add an action."));
        return;
      }

      var order = [], byCat = {};
      filtered.forEach(function (r) {
        var k = r.category || "Uncategorised";
        if (!byCat[k]) { byCat[k] = []; order.push(k); }
        byCat[k].push(r);
      });

      order.forEach(function (cat) {
        var grid = h("div", { class: "entity-grid" });
        byCat[cat].forEach(function (r) {
          grid.appendChild(h("div", { class: "entity-card" },
            h("div", { class: "entity-head" },
              h("div", { class: "entity-title-row" },
                h("span", { class: "entity-title", text: r.name || "(unnamed)" })
              ),
              h("div", { class: "row", style: { gap: "6px" } },
                r.action ? h("span", { class: "tool-pill", text: r.action }) : null,
                h("button", { type: "button", class: "btn sm", onclick: function () { openTaskDrawer(r); } }, "Edit")
              )
            ),
            h("div", { class: "small", style: { color: "var(--text)", lineHeight: "1.48", flex: "1" }, text: r.description || "No description provided." }),
            r.value_hint ? h("div", { class: "row", style: { gap: "6px" } },
              h("span", { class: "small muted", text: "Input:" }),
              h("span", { class: "kw-tag", text: r.value_hint })
            ) : null
          ));
        });
        hostEl.appendChild(h("section", null,
          h("div", { class: "row", style: { marginBottom: "10px", gap: "8px" } },
            h("h2", { text: cat }),
            h("span", { class: "badge b-grey", text: String(byCat[cat].length) })
          ),
          grid
        ));
      });
    }

    function reload() {
      return GL.get("/api/table/library").then(function (d) {
        rows = d.rows || [];
        renderPills();
        renderCatalog();
      }).catch(function (e) { GL.clear(hostEl).appendChild(GL.empty("Could not load Task Library", e.message)); });
    }

    var libSearch = h("input", {
      type: "search",
      "aria-label": "Filter library tasks",
      placeholder: "Filter task name, description, category, or runner action...",
      oninput: function () { q = libSearch.value.trim().toLowerCase(); renderCatalog(); }
    });

    box.append(
      GL.pageHead("Task Library", "Catalogue of validated cloud-phone actions available across 1-Click Tasks, Routine, and Playbooks.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openTaskDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "New Library Task")),
      h("div", { style: { marginBottom: "12px" } }, pillsBox),
      h("div", { class: "toolbar" }, libSearch),
      hostEl
    );
    reload();
  };

  // ---- Playbooks (Modern Multi-Step Sequence Cards, Admin-only) -----------------------------------------------------------
  GL.pages.playbooks = function (box) {
    var URL = "/api/table/playbooks", rows = [], list = h("div", { class: "cards-grid" }), focusId = null;
    function put(row, key, el, stEl) {
      var old = row[key] === null || row[key] === undefined ? "" : String(row[key]);
      if (el.value === old) return Promise.resolve();
      stEl.textContent = "Saving..."; var b = {}; b[key] = el.value;
      return GL.api("PUT", URL + "/" + row.id, b).then(function () { row[key] = el.value; stEl.textContent = "Saved"; setTimeout(function () { stEl.textContent = ""; }, 1500); },
        function (e) { el.value = old; if (el.tagName === "TEXTAREA") GL.autosize(el); stEl.textContent = "Not saved"; GL.toast("Could not save. " + e.message, "bad"); });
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
      if (last) body.after = last.id;
      return GL.api("POST", URL, body).then(function (d) { focusId = d.id; }).then(reload).catch(fail);
    }
    function swap(a, b) {
      return GL.api("POST", URL + "/swap", { a: a.id, b: b.id, fields: ["task", "value", "duration_s", "note"] }).then(reload).catch(fail);
    }
    function delStep(card, step) {
      return GL.confirm({ title: "Delete this step?", text: (step.task || "(empty step)") + " will be removed.", okText: "Delete", danger: true }).then(function (yes) {
        if (!yes) return;
        var next = card.steps[1], p = Promise.resolve();
        if (step === card.head && next) p = GL.api("PUT", URL + "/" + next.id, { playbook: card.name });
        return p.then(function () { return GL.api("DELETE", URL + "/" + step.id); }).then(reload);
      }).catch(fail);
    }
    function delBook(card) {
      return GL.confirm({ title: "Delete playbook " + (card.name || "") + "?", text: "Its " + card.steps.length + " step(s) will be deleted.", okText: "Delete playbook", danger: true }).then(function (yes) {
        if (!yes) return;
        return seq(card.steps.map(function (s) { return function () { return GL.api("DELETE", URL + "/" + s.id); }; })).then(reload);
      }).catch(fail);
    }
    function newBook() {
      return GL.ask({ title: "New playbook", text: "Enter a short name, such as Morning check.", label: "Playbook name", okText: "Create" }).then(function (name) {
        if (!name) return;
        if (cards().some(function (c) { return c.name.toLowerCase() === name.toLowerCase(); })) { GL.toast("A playbook with that name already exists.", "bad"); return; }
        return GL.api("POST", URL, { playbook: name, task: "", value: "", duration_s: "", note: "" }).then(function (d) { focusId = d.id; return reload(); });
      }).catch(fail);
    }

    function draw() {
      GL.clear(list);
      var cs = cards();
      if (!cs.length) { list.appendChild(GL.empty("No playbooks yet", "Click New Playbook to assemble a reusable multi-step sequence.")); return; }
      cs.forEach(function (card) {
        var st = h("span", { class: "small muted" });
        var nameInp = h("input", {
          type: "text", "aria-label": "Playbook name", value: card.name, placeholder: "(unnamed)", disabled: !card.head,
          style: { fontWeight: 700, fontSize: "1.05rem", maxWidth: "320px" },
          onchange: function () {
            var v = nameInp.value.trim();
            if (!v) { nameInp.value = card.name; GL.toast("Playbook name cannot be empty.", "bad"); return; }
            nameInp.value = v; put(card.head, "playbook", nameInp, st).then(function () { card.name = v; refreshLookups(); });
          }
        });
        var stepsWrap = h("div", { class: "pb-steps" });
        card.steps.forEach(function (s, i) {
          var ss = h("span", { class: "small muted" });
          var taskOpts = GL.lookups.tasks || [];
          var curTask = String(s.task || "");
          var task = h("select", { "aria-label": "Task for step " + (i + 1), onchange: function () { put(s, "task", task, ss); } },
            h("option", { value: "", selected: !curTask, text: "(Pick library task...)" }),
            (curTask && taskOpts.indexOf(curTask) < 0) ? h("option", { value: curTask, selected: true, text: curTask }) : null,
            taskOpts.map(function (tName) { return h("option", { value: tName, selected: tName === curTask, text: tName }); })
          );
          var val = h("input", { type: "text", class: "pb-col-val", "aria-label": "Value for step " + (i + 1), placeholder: "Target URL or value (optional)", value: s.value || "", onchange: function () { put(s, "value", val, ss); } });
          var dur = h("input", { type: "text", "aria-label": "Seconds for step " + (i + 1), placeholder: "Sec", value: s.duration_s || "", onchange: function () { put(s, "duration_s", dur, ss); } });
          var note = h("input", { type: "text", class: "pb-col-note", "aria-label": "Note for step " + (i + 1), placeholder: "Note (optional)", value: s.note || "", onchange: function () { put(s, "note", note, ss); } });
          if (focusId === s.id) setTimeout(function () { task.focus(); focusId = null; }, 30);
          stepsWrap.appendChild(h("div", { class: "pb-step-row" },
            h("span", { class: "step-num-pill", text: String(i + 1).padStart(2, "0") }),
            task,
            val,
            dur,
            note,
            h("div", { class: "row pb-col-acts", style: { gap: "3px", flexWrap: "nowrap" } },
              ss,
              h("button", { type: "button", class: "icon-btn", disabled: i === 0, title: "Move up", "aria-label": "Move step up", onclick: function () { swap(s, card.steps[i - 1]); } }, GL.icon(GL.ICONS.up, 15)),
              h("button", { type: "button", class: "icon-btn", disabled: i === card.steps.length - 1, title: "Move down", "aria-label": "Move step down", onclick: function () { swap(s, card.steps[i + 1]); } }, GL.icon(GL.ICONS.down, 15)),
              h("button", { type: "button", class: "icon-btn del", title: "Delete step", "aria-label": "Delete step", onclick: function () { delStep(card, s); } }, GL.icon(GL.ICONS.trash, 15))
            )
          ));
        });
        list.appendChild(h("div", { class: "card" },
          h("div", { class: "row spread" },
            h("div", { class: "row" },
              nameInp,
              h("span", { class: "badge b-grey", text: card.steps.length + (card.steps.length === 1 ? " step" : " steps") }),
              st
            ),
            h("div", { class: "row" },
              h("button", { type: "button", class: "btn sm", onclick: function () { addStep(card); } }, GL.icon(GL.ICONS.plus, 14), "Add Step"),
              card.head ? h("button", { type: "button", class: "btn sm danger", onclick: function () { delBook(card); } }, "Delete Playbook") : null
            )
          ),
          stepsWrap
        ));
      });
    }
    box.append(GL.pageHead("Playbooks", "Multi-step task sequences usable inside Daily Routine and 1-Click Tasks.",
      h("button", { type: "button", class: "btn primary", onclick: newBook }, GL.icon(GL.ICONS.plus, 15), "New Playbook")), list);
    reload();
  };
})();
