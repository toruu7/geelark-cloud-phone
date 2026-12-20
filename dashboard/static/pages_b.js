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
    var viewLayout = "board"; // "board" | "cards"
    var filterTab = "review"; // review | approved | history | all
    var actionMode = "comment";
    var cardsBox = h("div", { class: "workflow-list" });
    var tabsWrap = h("div");
    var layoutSeg = h("div", { class: "theme-seg", role: "group", "aria-label": "Videos layout" });
    var vidPreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () { return { kind: "videos" }; }) : null;

    var phoneSel = h("select", { "aria-label": "Target phone or group" });
    var personaSel = h("select", { "aria-label": "YouTube channel or persona" });
    var urlInp = h("input", { type: "text", placeholder: "https://www.youtube.com/watch?v=...", autocomplete: "off" });
    var commentTa = h("textarea", { rows: "2", placeholder: "Optional: leave blank and AI watches the video to draft 3 grounded options, or type your own plain-English comment..." });
    var ruleHint = h("div", { class: "rule-hint" });
    var commentFieldWrap = h("div", { style: { marginTop: "12px" } },
      GL.field("Comment text (optional, leave blank to let AI draft options)", commentTa),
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
          GL.toast("Video added. Drafting comment options now...", "ok");
          return GL.action("draft_videos", {}).then(function () { return reload(); });
        }
        filterTab = "approved";
        GL.toast("Added and marked Approved.", "ok");
        return reload();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function renderLayoutSeg() {
      GL.clear(layoutSeg);
      [["board", "Stage Board"], ["cards", "List Cards"]].forEach(function (m) {
        layoutSeg.appendChild(h("button", {
          type: "button",
          class: "theme-seg-btn" + (viewLayout === m[0] ? " active" : ""),
          onclick: function () { viewLayout = m[0]; renderLayoutSeg(); renderFilterTabs(); renderCards(); }
        }, m[1]));
      });
    }

    function buildVideoCard(r, compact) {
      var wantsComment = r.action !== "like";
      var alts = String(r.alternatives || "").split("||").map(function (x) { return x.trim(); }).filter(Boolean);
      var cardRuleEl = wantsComment ? h("div", { class: "rule-hint" }) : null;
      var editTa = wantsComment ? h("textarea", {
        rows: "2",
        "aria-label": "Comment draft for " + (r.phone || "phone"),
        value: r.comment || "",
        placeholder: "(Waiting for AI draft. Click Draft Waiting Comments above, or type your own comment.)",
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

      var thumbNode = (GL.ux && GL.ux.ytThumb) ? GL.ux.ytThumb(r.video_link, { compact: compact }) : null;
      var cardEl = h("div", {
        class: "wf-card" + (r.status === "error" ? " problem" : "") + (compact ? " swimlane-card" : ""),
        draggable: compact ? "true" : null,
        ondragstart: compact ? function (ev) {
          if (ev.dataTransfer) ev.dataTransfer.setData("text/plain", String(r.id));
        } : null
      },
        h("div", { class: "wf-head" },
          h("div", { class: "wf-meta" },
            h("span", { class: "phone-tag", text: r.phone || "Phone" }),
            r.account ? h("span", { class: "channel-tag", text: r.account }) : null,
            h("span", { class: "badge b-info", text: r.action || "like" }),
            GL.badge(r.status, "Waiting for draft")
          ),
          h("div", { class: "row", style: { gap: "5px" } },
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
        h("div", { class: "yt-media-split" + (compact ? " compact" : "") },
          thumbNode,
          h("div", { class: "yt-media-info" },
            /^https?:\/\//i.test(String(r.video_link || ""))
              ? h("a", { href: r.video_link, target: "_blank", rel: "noopener noreferrer", class: "yt-link-title", text: r.video_link })
              : h("span", { text: r.video_link || "" }),
            (r.summary || r.evidence) ? h("div", { class: "well", style: { fontSize: "0.86rem", marginTop: "6px" } },
              r.summary ? h("div", null, h("b", { text: "Summary: " }), r.summary) : null,
              r.evidence ? h("div", { style: { marginTop: "3px", color: "var(--accent)", fontWeight: "600" } }, "Grounded moment: " + r.evidence) : null
            ) : null
          )
        ),
        editTa ? h("div", null, editTa, cardRuleEl) : null,
        alts.length ? h("div", { style: { display: "grid", gap: "5px" } },
          h("div", { class: "small muted", style: { fontWeight: "640" }, text: "Alternative AI drafts (click to swap):" }),
          alts.map(function (alt) {
            var isCurrent = String(r.comment || "").trim() === alt;
            return h("div", { class: "row spread well", style: { padding: "7px 11px" } },
              h("span", { class: "small", text: alt }),
              h("button", {
                type: "button", class: "btn sm" + (isCurrent ? " primary" : ""),
                disabled: isCurrent,
                onclick: function () {
                  GL.api("PUT", "/api/table/videos/" + r.id, { comment: alt }).then(function () {
                    GL.toast("Swapped comment draft.", "ok");
                    reload();
                  }).catch(function (e) { GL.toast(e.message, "bad"); });
                }
              }, isCurrent ? "Selected" : "Use Draft")
            );
          })
        ) : null,
        r.note ? h("div", { class: "small muted", text: r.note + (r.created_by ? " · Added by @" + r.created_by : "") }) : null
      );
      return cardEl;
    }

    function renderFilterTabs() {
      GL.clear(tabsWrap);
      if (viewLayout === "board") return;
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

    function promoteVideoStatus(idStr, nextStatus) {
      var id = Number(idStr);
      if (!id) return;
      GL.api("PUT", "/api/table/videos/" + id, { status: nextStatus }).then(function () {
        GL.toast("Moved video to " + (nextStatus || "Needs Review") + ".", "ok");
        reload();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function renderCards() {
      GL.clear(cardsBox);
      if (viewLayout === "board" && GL.ux && GL.ux.renderSwimlanes) {
        if (!rows.length) {
          cardsBox.appendChild(GL.empty("No video engagements yet", "Paste a YouTube link above to draft grounded AI comments and promote cards across stages."));
          return;
        }
        var colReview = [], colApproved = [], colQueued = [], colHistory = [];
        rows.forEach(function (r) {
          var st = String(r.status || "").toLowerCase();
          if (st === "approved") colApproved.push(buildVideoCard(r, true));
          else if (st === "queued" || st === "running") colQueued.push(buildVideoCard(r, true));
          else if (st === "done" || st === "success" || st === "error" || st === "skipped") colHistory.push(buildVideoCard(r, true));
          else colReview.push(buildVideoCard(r, true));
        });
        cardsBox.appendChild(GL.ux.renderSwimlanes([
          { title: "Needs Review", tone: "warn", items: colReview, emptyText: "No drafts waiting for review", onDropItem: function (id) { promoteVideoStatus(id, "review_ready"); } },
          { title: "Approved", tone: "ok", items: colApproved, emptyText: "Drag or click Approve to stage items", onDropItem: function (id) { promoteVideoStatus(id, "approved"); } },
          { title: "Queued / Running", tone: "info", items: colQueued, emptyText: "Items actively queued on phones" },
          { title: "History & Exceptions", tone: "neutral", items: colHistory, emptyText: "Completed or skipped items" }
        ]));
        return;
      }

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
      visible.forEach(function (r) { cardsBox.appendChild(buildVideoCard(r, false)); });
    }

    function reload() {
      return GL.get("/api/table/videos").then(function (d) {
        rows = (d.rows || []).slice().reverse();
        renderFilterTabs();
        renderCards();
        if (vidPreflight) vidPreflight.refresh();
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

    renderLayoutSeg();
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
      GL.pageHead("Videos", "Draft grounded YouTube comments, review timestamped evidence, and queue likes or comments safely.",
        h("div", { class: "row", style: { gap: "8px" } }, layoutSeg, GL.helpBtn("Videos"))),
      composerCard,
      h("div", { class: "toolbar gap-top" },
        tabsWrap,
        vidPreflight ? vidPreflight.el : null,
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
      { id: "shorts", task: "Browse YouTube Shorts (~2 min)", icon: "flame", title: "Browse Shorts (~2 min)", desc: "Natural 2-minute Shorts feed swipe session. No video link needed.", allowGroup: true },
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
    var quickPreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () {
      var p = selectedPreset;
      return {
        kind: "quick_task",
        phone: phoneSel.value,
        account: personaSel.value,
        task: p.isCustom ? customTaskSel.value : p.task,
        duration_s: p.isCustom ? durInp.value.trim() : (p.needsDur ? (durInp.value.trim() || durationSec || "90") : "")
      };
    }) : null;
    function syncQuickPreflight() { if (quickPreflight) quickPreflight.refresh(); }

    phoneSel.addEventListener("change", function () { populatePersonaSelect(personaSel, phoneSel.value, ""); syncQuickPreflight(); });
    personaSel.addEventListener("change", syncQuickPreflight);
    customTaskSel.addEventListener("change", syncQuickPreflight);
    durInp.addEventListener("input", syncQuickPreflight);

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
            syncQuickPreflight();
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
      h("div", { class: "row spread gap-top", style: { flexWrap: "wrap", gap: "10px" } },
        quickPreflight ? quickPreflight.el : h("span", { class: "small muted", text: "Runs alongside other team tasks without interrupting anyone else's queue." }),
        h("button", { type: "submit", class: "btn primary", style: { padding: "10px 20px" } }, GL.icon(GL.ICONS.bolt, 16), "Queue & Run Now")
      )
    );

    box.append(
      GL.pageHead("1-Click Quick Tasks", "Run everyday YouTube, TikTok, and link tasks in a single step.", GL.helpBtn("1-Click")),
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
    var timeline = (GL.ux && GL.ux.scheduleTimelineCard) ? GL.ux.scheduleTimelineCard("routine") : null;
    var routinePreflight = (GL.ux && GL.ux.preflightPill) ? GL.ux.preflightPill(function () { return { kind: "routine" }; }) : null;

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
          return GL.confirm({ title: "Remove routine step?", text: (row.phone || "") + ": " + (row.task || ""), danger: true, okText: "Remove" }).then(function (yes) {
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
                GL.confirm({ title: "Delete routine step?", text: (r.phone || "") + ": " + (r.task || ""), danger: true, okText: "Delete" }).then(function (yes) {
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
        if (timeline) timeline.refresh();
        if (routinePreflight) routinePreflight.refresh();
      }).catch(function (e) { GL.clear(listEl).appendChild(GL.empty("Could not load Daily Routine", e.message)); });
    }

    box.append(
      GL.pageHead("Daily Routine", "Fixed daily pipeline queued automatically at your scheduled run time.",
        h("button", { type: "button", class: "btn primary", onclick: function () { openStepEditor(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Routine Step")),
      timeline ? timeline.el : h("div", { class: "strip" }, "Configured schedule time lives in ", h("a", { href: "#/settings", text: "Settings" }), ". Steps execute sequentially per phone from top to bottom."),
      h("div", { class: "toolbar" },
        countBadge,
        routinePreflight ? routinePreflight.el : null,
        h("div", { class: "grow" }),
        bt("Preview Today's Plan", "", function () {
          return GL.previewFlow({ title: "Today's plan", intro: "Dry-run preview of expanded tasks.", dry: function () { return GL.action("enqueue_routine", { dry_run: true }); } });
        }),
        bt("Queue Routine Now", "primary", function () {
          return GL.previewFlow({
            title: "Queue Daily Routine Now",
            intro: "Expands active Routine steps across enabled fleet phones.",
            okText: "Queue & Start",
            dry: function () { return GL.action("enqueue_routine", { dry_run: true }); },
            real: function () { return GL.action("enqueue_routine", { force: true }); }
          }).then(reload);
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

  // Display masking for screen-sharing: account names, proxy endpoints, profile IDs and contact numbers are shortened by
  // default and only shown in full while the page's "Show details" toggle is on. The real values stay in the row objects
  // (search, copy and the Edit drawer use them). Shared with pages_c.js (Health page) through GL.privacy.
  GL.privacy = {
    account: function (v) {
      var s = String(v || "").split("|")[0].trim();
      if (!s) return "";
      var at = s.indexOf("@");
      if (at > 0) {
        var local = s.slice(0, at);
        return local.slice(0, local.length > 2 ? 2 : 1) + "***" + s.slice(at);
      }
      return s.length > 3 ? (s.slice(0, 2) + "***") : (s.slice(0, 1) + "***");
    },
    endpoint: function (v) {
      var s = String(v || "").trim();
      if (!s) return "";
      if (/\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b/.test(s)) {
        return s.replace(/\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b/g, "$1.***");
      }
      var m = /^((?:[a-z][a-z0-9+.-]*:\/\/)?)([^:\/\s]+)(.*)$/i.exec(s);
      if (!m) return "***";
      var host = m[2];
      return m[1] + (host.length > 4 ? host.slice(0, 3) : host.slice(0, 1)) + "***" + m[3];
    },
    id: function (v) {
      var s = String(v || "").trim();
      if (s.length > 10) return s.slice(0, 4) + "\u2026" + s.slice(-4);
      if (s.length > 4) return s.slice(0, 2) + "\u2026" + s.slice(-2);
      return s;
    },
    contact: function (v) {
      var s = String(v || "").trim();
      return s.length > 6 ? (s.slice(0, 3) + "***" + s.slice(-2)) : (s ? "***" : "");
    }
  };

  // Reveal toggle used by Phones and Health. Not persisted: every page load starts masked.
  GL.privacyToggle = function (onChange) {
    var on = false;
    var btn = h("button", { type: "button", class: "btn sm privacy-toggle", "aria-pressed": "false",
      title: "Show full account names, proxy addresses and profile IDs on this page (resets on reload)",
      onclick: function () {
        on = !on;
        btn.setAttribute("aria-pressed", on ? "true" : "false");
        btn.classList.toggle("active", on);
        btn.textContent = on ? "Hide details" : "Show details";
        onChange(on);
      } }, "Show details");
    return btn;
  };

  var PHONE_VIEW_KEY = "gl.phones.view";
  function readPhoneView() {
    try { var v = window.localStorage.getItem(PHONE_VIEW_KEY); return v === "cards" ? "cards" : "table"; } catch (e) { return "table"; }
  }
  function savePhoneView(v) {
    try { window.localStorage.setItem(PHONE_VIEW_KEY, v); } catch (e) { /* storage blocked: keep the choice for this visit only */ }
  }

  GL.pages.phones = function (box) {
    var rows = [];
    var selectedIds = {};
    var q = "";
    var activeFilter = "all"; // all | ready | attention | group:<name>
    var viewMode = readPhoneView(); // table | cards
    var showDetails = false;
    var sortKey = "label", sortDir = 1; // label | group | status
    var tilesBox = h("div", { class: "tiles" });
    var pillsBox = h("div", { class: "filter-pills" });
    var gridEl = h("div", { class: "phones-view" });
    var viewSeg = h("div", { class: "seg-tabs", role: "group", "aria-label": "Phones layout" });
    var selCountSpan = h("span", { class: "small muted tabular" });
    var P = GL.privacy;
    function shown(kind, v) { return showDetails ? String(v || "") : P[kind](v); }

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

    function selectedRowIds() {
      return rows.filter(function (r) { return !!selectedIds[r.id]; }).map(function (r) { return r.id; });
    }

    var bulkDock = (GL.ux && GL.ux.createBulkDock) ? GL.ux.createBulkDock({
      singular: "phone",
      plural: "phones",
      onClear: function () { selectedIds = {}; render(); },
      actions: [
        {
          label: "Move to Group...",
          primary: true,
          run: function (ids) {
            return GL.ask({ title: "Assign Fleet Group", text: "Move " + ids.length + " selected phone(s) into a group (e.g. Watch 1, Watch 2, Hold).", label: "Group name", okText: "Move Phones" }).then(function (grp) {
              if (grp === null) return;
              return GL.action("bulk_update", { table: "phones", op: "move_group", ids: ids, group: grp }).then(function (res) {
                if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
                GL.toast("Moved " + res.updated + " phone(s) to " + (grp || "(Unassigned)") + ".", "ok");
                return refreshLookups().then(reload);
              });
            });
          }
        },
        {
          label: "Enable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "phones", op: "set_enabled", ids: ids, enabled: true }).then(function () {
              GL.toast("Enabled " + ids.length + " phone(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Disable",
          run: function (ids) {
            return GL.action("bulk_update", { table: "phones", op: "set_enabled", ids: ids, enabled: false }).then(function () {
              GL.toast("Disabled " + ids.length + " phone(s).", "ok");
              return reload();
            });
          }
        },
        {
          label: "Readiness Check",
          run: function () { return runCheck(selectedLabels()); }
        },
        {
          label: "Auto-Swap Proxy",
          run: function (ids) {
            return GL.action("bulk_update", { table: "phones", op: "swap_proxy", ids: ids }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Swapped " + (res.updated || 0) + " phone proxy assignment(s) from healthy spare pool.", "ok");
              return reload();
            });
          }
        },
        {
          label: "Queue Warmup",
          run: function (ids) {
            return GL.action("bulk_update", { table: "phones", op: "queue_warmup", ids: ids, run: false }).then(function (res) {
              if (!res.ok) { GL.toast(GL.explain(res.error, res), "bad"); return; }
              GL.toast("Enabled " + (res.updated || ids.length) + " phone(s) in Channel Warmup.", "ok");
              location.hash = "#/warmup";
            });
          }
        }
      ]
    }) : null;

    function updateSelectionLabel() {
      var n = selectedLabels().length;
      selCountSpan.textContent = n ? (n + " selected") : "";
      if (bulkDock) bulkDock.sync(selectedRowIds());
    }

    function openPhoneDrawer(row) {
      var isNew = !row;
      var pm = maskProxy(row && row.proxy);
      GL.openFormDrawer({
        title: isNew ? "Add Cloud Phone" : ("Edit Phone · " + (row.label || "Device")),
        subtitle: "Save account display names only. Never enter Google passwords here.",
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
            placeholder: pm.hidden ? ("Saved (" + pm.text + "), leave blank to keep") : "host:port",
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
      if (labels && !labels.length) { GL.toast("Tick at least one phone first.", "bad"); return Promise.resolve(); }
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
          onclick: function () { activeFilter = d[0]; renderSummaryAndPills(); render(); }
        }, d[1]));
      });
    }

    function statusOf(r) {
      if (!r.enabled) return { rank: 3, text: "Off", cls: "b-grey" };
      if (isHoldRow(r)) return { rank: 2, text: "Hold", cls: "b-warn" };
      if (r.engage_ready) return { rank: 0, text: "Ready", cls: "b-ok" };
      return { rank: 1, text: "Needs check", cls: "b-warn" };
    }

    function natCmp(a, b) {
      return String(a || "").localeCompare(String(b || ""), undefined, { numeric: true, sensitivity: "base" });
    }

    function sortedVisible() {
      var visible = rows.filter(matchesFilter);
      if (viewMode !== "table") return visible;
      return visible.slice().sort(function (a, b) {
        var c = 0;
        if (sortKey === "group") c = natCmp(a.group, b.group);
        else if (sortKey === "status") c = statusOf(a).rank - statusOf(b).rank;
        if (!c) c = natCmp(a.label, b.label);
        return c * sortDir;
      });
    }

    function selectBox(r, onToggle) {
      var cb = h("input", {
        type: "checkbox",
        checked: !!selectedIds[r.id],
        "aria-label": "Select " + (r.label || "phone"),
        onchange: function () {
          selectedIds[r.id] = cb.checked;
          onToggle(cb.checked);
          updateSelectionLabel();
        }
      });
      return cb;
    }

    function enableSwitch(r) {
      var sw = h("input", {
        type: "checkbox",
        checked: !!r.enabled,
        "aria-label": "Enable " + (r.label || "phone"),
        onchange: function () {
          GL.api("PUT", "/api/table/phones/" + r.id, { enabled: sw.checked }).then(function () {
            r.enabled = sw.checked;
            renderSummaryAndPills();
            render();
          }).catch(function (e) { sw.checked = !!r.enabled; GL.toast(e.message, "bad"); });
        }
      });
      return h("label", { class: "switch", title: "Enable phone" }, sw, h("span"));
    }

    function rowActions(r) {
      return [
        r.label ? h("button", { type: "button", class: "btn sm", title: "Live Device Peek for " + r.label, onclick: function () { GL.openDevicePeek(r.label); } }, "Peek") : null,
        r.label ? h("button", { type: "button", class: "btn sm", title: "Queue readiness check on " + r.label, onclick: function () { runCheck([r.label]); } }, "Check") : null,
        h("button", { type: "button", class: "btn sm", onclick: function () { openPhoneDrawer(r); } }, "Edit")
      ];
    }

    function idChip(r, small) {
      if (!r.phone_id) return h("span", { class: "muted", text: "Missing ID" });
      return h("button", {
        type: "button",
        class: "copy-chip" + (small ? " pt-id" : ""),
        style: small ? null : { padding: "2px 8px", fontSize: "0.86rem" },
        title: "Click to copy Profile ID",
        "aria-label": "Copy " + (r.label || "phone") + " Profile ID",
        onclick: function () { GL.copyText(r.phone_id, (r.label || "phone") + " Profile ID"); }
      }, GL.icon(GL.ICONS.copy, 12), shown("id", r.phone_id));
    }

    function renderViewSeg() {
      GL.clear(viewSeg);
      [["table", "Table"], ["cards", "Cards"]].forEach(function (it) {
        viewSeg.appendChild(h("button", {
          type: "button",
          class: "seg-tab" + (viewMode === it[0] ? " active" : ""),
          "aria-pressed": viewMode === it[0] ? "true" : "false",
          onclick: function () {
            if (viewMode === it[0]) return;
            viewMode = it[0];
            savePhoneView(viewMode);
            renderViewSeg();
            render();
          }
        }, it[1]));
      });
    }

    function render() {
      GL.clear(gridEl);
      updateSelectionLabel();
      var visible = sortedVisible();
      if (!visible.length) {
        gridEl.appendChild(GL.empty(rows.length ? "No matching phones" : "No phones configured yet",
          rows.length ? "Try clearing your search or switching filter pills above." : "Click Add Phone in the top-right to register your first GeeLark profile."));
        return;
      }
      if (viewMode === "cards") renderCards(visible); else renderTable(visible);
    }

    function renderTable(visible) {
      function sortTh(key, label) {
        var active = sortKey === key;
        return h("th", { "aria-sort": active ? (sortDir > 0 ? "ascending" : "descending") : "none" },
          h("button", {
            type: "button",
            class: "pt-sort" + (active ? " active" : ""),
            title: "Sort by " + label.toLowerCase(),
            onclick: function () {
              if (sortKey === key) sortDir = -sortDir; else { sortKey = key; sortDir = 1; }
              render();
            }
          }, label, h("span", { class: "pt-arrow", "aria-hidden": "true", text: active ? (sortDir > 0 ? "\u25B2" : "\u25BC") : "\u21C5" })));
      }
      var tbody = h("tbody");
      visible.forEach(function (r) {
        var st = statusOf(r);
        var pm = maskProxy(r.proxy);
        var hold = isHoldRow(r);
        var tr = h("tr", { class: (hold ? "row-hold" : "") + (!r.enabled ? " pt-off" : "") + (selectedIds[r.id] ? " is-selected" : "") });
        tr.append(
          h("td", { class: "center" }, selectBox(r, function (on) { tr.classList.toggle("is-selected", on); })),
          h("td", { class: "center" }, enableSwitch(r)),
          h("td", { class: "nowrap" },
            h("span", { class: "phone-tag", text: r.label || "New" }),
            r.type === "local" ? h("span", { class: "badge b-grey pt-local", text: "Local ADB" }) : null),
          h("td", { class: "nowrap" }, r.group ? h("span", { class: "badge " + (hold ? "b-warn" : "b-info"), text: r.group }) : h("span", { class: "muted", text: "None" })),
          h("td", { class: "nowrap" }, h("span", { class: "badge " + st.cls, title: r.engage_note || st.text, text: st.text })),
          h("td", { class: "pt-clip" + (r.youtube_channel ? "" : " muted"), title: r.youtube_channel || "", text: r.youtube_channel || "Not set" }),
          h("td", { class: "pt-clip mono" + (r.google_account ? "" : " muted"), text: r.google_account ? shown("account", r.google_account) : "Not set" }),
          h("td", { class: "nowrap" + (r.proxy_location ? "" : " muted"), text: r.proxy_location || "Unset" }),
          h("td", { class: "nowrap mono pt-proxy" + (pm.text ? "" : " muted"), title: pm.hidden ? "Proxy credentials are stored masked on the server" : null,
            text: pm.text ? shown("endpoint", pm.text) : "No proxy" }),
          h("td", { class: "nowrap" }, idChip(r, true)),
          h("td", { class: "acts" }, h("div", { class: "pt-acts" }, rowActions(r)))
        );
        tbody.appendChild(tr);
      });
      var table = h("table", { class: "t phones-table" },
        h("thead", null, h("tr", null,
          h("th", { class: "center" }, h("span", { class: "pt-sr", text: "Select" })),
          h("th", { class: "center", text: "On" }),
          sortTh("label", "Phone"),
          sortTh("group", "Group"),
          sortTh("status", "Status"),
          h("th", { text: "YouTube Channel" }),
          h("th", { text: "Account" }),
          h("th", { text: "Region" }),
          h("th", { text: "Proxy" }),
          h("th", { text: "Profile ID" }),
          h("th", { class: "acts-h", text: "Actions" })
        )),
        tbody);
      gridEl.appendChild(h("div", { class: "table-wrap phones-table-wrap" }, table));
    }

    function renderCards(visible) {
      var grid = h("div", { class: "entity-grid wide" });
      gridEl.appendChild(grid);
      visible.forEach(function (r) {
        var hold = isHoldRow(r);
        var pm = maskProxy(r.proxy);
        var isSel = !!selectedIds[r.id];
        var cardEl;
        var selCb = selectBox(r, function (on) { cardEl.classList.toggle("is-selected", on); });

        var proxyDisplay = (r.proxy_location ? (r.proxy_location + " · ") : "") + (pm.text ? shown("endpoint", pm.text) : "No proxy");
        var noteCls = (r.engage_ready && !hold) ? "ok" : "warn";

        cardEl = h("div", {
          class: "entity-card" + (!r.enabled ? " is-off" : "") + (hold ? " is-hold" : "") + (isSel ? " is-selected" : "")
        },
          h("div", { class: "entity-head" },
            h("div", { class: "entity-title-row" },
              selCb,
              enableSwitch(r),
              h("span", { class: "phone-tag", style: { fontSize: "0.86rem", padding: "4px 11px" }, text: r.label || "New" }),
              r.group ? h("span", { class: "badge " + (hold ? "b-warn" : "b-info"), text: r.group }) : null,
              h("span", { class: "badge " + (r.engage_ready ? "b-ok" : "b-warn"), text: r.engage_ready ? "Ready" : "Needs check" }),
              r.type === "local" ? h("span", { class: "badge b-grey", text: "Local ADB" }) : null
            ),
            h("div", { class: "row", style: { gap: "6px" } }, rowActions(r))
          ),
          h("div", { class: "meta-grid" },
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "YouTube Channel" }),
              h("div", { class: "meta-v" + (r.youtube_channel ? "" : " muted"), text: r.youtube_channel || "Not set" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Account Label" }),
              h("div", { class: "meta-v" + (r.google_account ? "" : " muted"), text: r.google_account ? shown("account", r.google_account) : "Not set" })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "Region & Proxy" }),
              h("div", { class: "meta-v mono", style: { fontSize: "0.86rem" }, text: proxyDisplay + (pm.hidden ? " (credentials masked)" : "") })
            ),
            h("div", { class: "meta-item" },
              h("div", { class: "meta-k", text: "GeeLark Profile ID" }),
              idChip(r, false)
            ),
            (r.tiktok || r.phone_number) ? h("div", { class: "meta-item full" },
              h("div", { class: "meta-k", text: "Additional Handles" }),
              h("div", { class: "meta-v", text: [r.tiktok ? ("TikTok: " + r.tiktok) : "", r.phone_number ? ("Contact: " + shown("contact", r.phone_number)) : ""].filter(Boolean).join(" · ") })
            ) : null
          ),
          r.engage_note ? h("div", { class: "note-strip " + noteCls, text: r.engage_note }) : null
        );
        grid.appendChild(cardEl);
      });
    }

    function reload() {
      return GL.get("/api/table/phones").then(function (d) {
        rows = d.rows || [];
        renderSummaryAndPills();
        render();
      }).catch(function (e) { GL.clear(gridEl).appendChild(GL.empty("Could not load Fleet Phones", e.message)); });
    }

    var phoneSearch = h("input", {
      type: "search",
      "aria-label": "Filter phones",
      placeholder: "Filter phone, group, region, channel, or note...",
      oninput: function () { q = phoneSearch.value.trim().toLowerCase(); render(); }
    });

    box.append(
      GL.pageHead("Fleet Phones", "Cloud Android profiles, group routing pools, masked proxies, and engagement readiness.",
        h("div", { class: "row pt-head-acts" },
          GL.privacyToggle(function (on) { showDetails = on; render(); }),
          h("button", { type: "button", class: "btn primary", onclick: function () { openPhoneDrawer(null); } }, GL.icon(GL.ICONS.plus, 15), "Add Phone"))),
      tilesBox,
      h("div", { style: { marginBottom: "12px" } }, pillsBox),
      h("div", { class: "toolbar" },
        phoneSearch,
        selCountSpan,
        h("div", { class: "grow" }),
        bt("Select Visible", "sm", function () {
          rows.filter(matchesFilter).forEach(function (r) { selectedIds[r.id] = true; });
          render();
        }),
        bt("Clear Selection", "sm ghost", function () { selectedIds = {}; render(); }),
        bt("Check Selected", "", function () { return runCheck(selectedLabels()); }),
        bt("Check All Ready", "", function () { return runCheck(null); }),
        viewSeg
      ),
      gridEl
    );
    renderViewSeg();
    reload();
    return function () { if (bulkDock) bulkDock.destroy(); };
  };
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

  // Playbooks (#/playbooks) is implemented in dashboard/static/playbooks_flow.js (n8n-style Node Workflow Studio).
})();
