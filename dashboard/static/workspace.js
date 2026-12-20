/* Command Studio (#/workspace) + slide-over Plain-Text Command drawer + zero-innerHTML GFM Markdown renderer. */
(function () {
  "use strict";
  var h = GL.h;

  var OPERATOR_PRESETS = [
    ["Today's queue & budget status", "Give me a quick summary of today's task queue, remaining daily phone minutes, open handoffs, and video drafts."],
    ["Watch a YouTube video (90s)", "Have P01 watch https://www.youtube.com/watch?v=zu_rBFlMTeY for 90 seconds."],
    ["Like a YouTube video", "Have P01 like https://www.youtube.com/watch?v=zu_rBFlMTeY."],
    ["Draft a video comment", "Add https://www.youtube.com/watch?v=zu_rBFlMTeY on P01 for a comment and draft grounded options now."],
    ["Start YouTube warmup", "Sync phones into Warmup and start a YouTube warmup on P01 and P02."],
    ["Browse YouTube Shorts", "Have P01 browse YouTube Shorts for 2 minutes."],
    ["Run Google Sign-In Trial check", "Run a Zoho CRM trial signup on P01 for https://www.youtube.com/watch?v=zu_rBFlMTeY | #4 using Sign in with Google."],
    ["Resume Trial after CAPTCHA", "I solved the CAPTCHA. Please resume the open Handoff trial check now."]
  ];

  var ADMIN_EXTRA_PRESETS = [
    ["Run fleet health check", "Run a fleet health check right now and summarize our GeeLark API status and any proxy issues."],
    ["Auto-heal dead proxies", "Run the Health Doctor with auto-heal enabled to swap any dead or colliding phone proxies from the spare pool."],
    ["Cancel all waiting tasks", "Cancel all pending waiting tasks in the queue and confirm how many were cleared."]
  ];

  function slugify(s) {
    return String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "section";
  }

  function safeLinkHref(raw) {
    var u = String(raw || "").trim();
    if (/^(#\/[a-z0-9_\/-]*|#[a-z0-9_-]+|https?:\/\/\S+)$/i.test(u)) return u;
    return "";
  }

  function safeDocImgSrc(raw) {
    var u = String(raw || "").trim();
    u = u.replace(/^(?:\.\.\/)+dashboard\/static\//, "/").replace(/^dashboard\/static\//, "/");
    if (u.indexOf("..") >= 0) return "";
    if (/^\/(?:guide|static\/guide)\/[A-Za-z0-9_.\-]+\.(?:png|svg|jpg|jpeg)$/i.test(u)) return u;
    if (/^\/api\/artifacts\/shots\/[A-Za-z0-9_.\-]+\/[A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg)$/i.test(u)) return u;
    if (/^https:\/\/\S+$/i.test(u)) return u;
    return "";
  }

  function openDocLightbox(src, caption) {
    var existing = document.getElementById("doc-shot-lightbox");
    if (existing) existing.remove();
    var closeFn = function () {};
    var closeBtn = h("button", {
      type: "button",
      class: "seto-round-btn",
      onclick: function () { closeFn(); },
      "aria-label": "Close enlarged screenshot"
    }, GL.icon(GL.ICONS.close, 16));
    var dialog = h("div", {
      class: "doc-lightbox-card",
      onclick: function (e) { e.stopPropagation(); }
    },
      h("div", { class: "doc-lightbox-head" },
        h("strong", { text: caption || "Visual Walkthrough" }),
        closeBtn
      ),
      h("div", { class: "doc-lightbox-body" },
        h("img", { class: "doc-lightbox-img", src: src, alt: caption || "Enlarged guide screenshot" })
      )
    );
    var backdrop = h("div", {
      class: "copilot-drawer-backdrop doc-lightbox-backdrop",
      id: "doc-shot-lightbox",
      onclick: function () { closeFn(); }
    }, dialog);
    document.body.appendChild(backdrop);
    closeFn = GL.bindDrawer ? GL.bindDrawer(backdrop, dialog, caption || "Visual Walkthrough", null, closeBtn) : function () { backdrop.remove(); };
  }

  // Safe DOM Markdown renderer (zero innerHTML). Supports headings, callouts, tables, lists, links, inline code, fenced blocks.
  function renderInline(line) {
    var out = [];
    var re = /(\[([^\]]+)\]\(([^)]+)\)|\*\*([^*]+)\*\*|`([^`]+)`|#\/[a-z_]+)/g;
    var last = 0, m;
    while ((m = re.exec(line)) !== null) {
      if (m.index > last) out.push(line.slice(last, m.index));
      if (m[2] !== undefined && m[3] !== undefined) {
        var href = safeLinkHref(m[3]);
        if (href) {
          var ext = /^https?:\/\//i.test(href);
          out.push(h("a", { href: href, target: ext ? "_blank" : null, rel: ext ? "noopener noreferrer" : null, text: m[2] }));
        } else {
          out.push(m[2]);
        }
      } else if (m[4] !== undefined) {
        out.push(h("strong", { text: m[4] }));
      } else if (m[5] !== undefined) {
        out.push(h("code", { text: m[5] }));
      } else if (m[0].slice(0, 2) === "#/") {
        out.push(h("a", { href: m[0], text: m[0] }));
      }
      last = re.lastIndex;
    }
    if (last < line.length) out.push(line.slice(last));
    return out;
  }

  function splitTableRow(ln) {
    var s = ln.trim().replace(/^\|/, "").replace(/\|$/, "");
    return s.split("|").map(function (c) { return c.trim(); });
  }

  GL.renderMarkdown = function (raw, opts) {
    opts = opts || {};
    var wrap = h("div", { class: "md-body" });
    var toc = [];
    var text = String(raw || "").replace(/\r\n/g, "\n");
    if (!text.trim()) {
      if (opts.onToc) opts.onToc(toc);
      return wrap;
    }
    var blocks = text.split(/```/);
    blocks.forEach(function (blk, idx) {
      if (idx % 2 === 1) {
        var nl = blk.indexOf("\n");
        var codeText = nl >= 0 ? blk.slice(nl + 1) : blk;
        wrap.appendChild(h("pre", null, h("code", { text: codeText.replace(/\n$/, "") })));
        return;
      }
      var lines = blk.split("\n");
      var listEl = null, listKind = "";
      var quoteLines = [];
      var tableLines = [];

      function flushList() { if (listEl) { wrap.appendChild(listEl); listEl = null; listKind = ""; } }
      function flushQuote() {
        if (!quoteLines.length) return;
        var first = quoteLines[0];
        var cls = "";
        var alertM = first.match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i);
        var qKids = [];
        if (alertM) {
          var kind = alertM[1].toLowerCase();
          cls = "callout-" + kind;
          qKids.push(h("div", { style: { fontWeight: "700", marginBottom: "3px" }, text: alertM[1].toUpperCase() }));
          if (alertM[2]) qKids.push(h("p", null, renderInline(alertM[2])));
          quoteLines.slice(1).forEach(function (ql) { if (ql) qKids.push(h("p", null, renderInline(ql))); });
        } else {
          qKids.push(h("p", null, renderInline(quoteLines.join(" "))));
        }
        wrap.appendChild(h("blockquote", { class: cls }, qKids));
        quoteLines = [];
      }
      function flushTable() {
        if (!tableLines.length) return;
        if (tableLines.length >= 2 && /^[\s|:\-]+$/.test(tableLines[1])) {
          var heads = splitTableRow(tableLines[0]);
          var thead = h("thead", null, h("tr", null, heads.map(function (hd) { return h("th", null, renderInline(hd)); })));
          var tbody = h("tbody");
          tableLines.slice(2).forEach(function (rl) {
            var cells = splitTableRow(rl);
            tbody.appendChild(h("tr", null, heads.map(function (_, ci) { return h("td", null, renderInline(cells[ci] || "")); })));
          });
          wrap.appendChild(h("div", { class: "table-wrap" }, h("table", { class: "t" }, thead, tbody)));
        } else {
          tableLines.forEach(function (tl) { wrap.appendChild(h("p", null, renderInline(tl))); });
        }
        tableLines = [];
      }

      lines.forEach(function (ln) {
        var trimmed = ln.trim();
        if (!trimmed) {
          flushList(); flushQuote(); flushTable();
          return;
        }
        if (/^---+$/.test(trimmed)) {
          flushList(); flushQuote(); flushTable();
          return;
        }
        if (trimmed.charAt(0) === ">" ) {
          flushList(); flushTable();
          quoteLines.push(trimmed.replace(/^>\s?/, ""));
          return;
        }
        flushQuote();

        if (trimmed.charAt(0) === "|" && trimmed.indexOf("|", 1) > 0) {
          flushList();
          tableLines.push(trimmed);
          return;
        }
        flushTable();

        var imgMatch = trimmed.match(/^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)$/);
        if (imgMatch) {
          flushList();
          var imgSrc = safeDocImgSrc(imgMatch[2]);
          var capText = imgMatch[3] || imgMatch[1] || "";
          if (imgSrc) {
            wrap.appendChild(h("figure", { class: "doc-figure" },
              h("button", {
                type: "button",
                class: "doc-shot-btn",
                title: "Click to enlarge marked screenshot",
                onclick: function () { openDocLightbox(imgSrc, capText); }
              },
                h("img", {
                  class: "doc-shot",
                  src: imgSrc,
                  alt: imgMatch[1] || "Marked guide screenshot",
                  loading: "lazy"
                })
              ),
              capText ? h("figcaption", { class: "doc-figcaption" },
                h("span", { text: capText }),
                h("span", { class: "doc-zoom-hint", text: "Click to enlarge" })
              ) : null
            ));
            return;
          }
        }
        var hMatch = trimmed.match(/^(#{1,4})\s+(.*)$/);
        if (hMatch) {
          flushList();
          var lvl = hMatch[1].length;
          var tag = "h" + lvl;
          var id = "doc-" + slugify(hMatch[2]);
          if (lvl === 2) toc.push({ id: id, title: hMatch[2].replace(/`/g, "") });
          wrap.appendChild(h(tag, { id: id }, renderInline(hMatch[2])));
          return;
        }
        var ulMatch = trimmed.match(/^[-*•]\s+(.*)$/);
        if (ulMatch) {
          if (listKind !== "ul") { flushList(); listEl = h("ul"); listKind = "ul"; }
          listEl.appendChild(h("li", null, renderInline(ulMatch[1])));
          return;
        }
        var olMatch = trimmed.match(/^\d+[.)]\s+(.*)$/);
        if (olMatch) {
          if (listKind !== "ol") { flushList(); listEl = h("ol"); listKind = "ol"; }
          listEl.appendChild(h("li", null, renderInline(olMatch[1])));
          return;
        }
        flushList();
        wrap.appendChild(h("p", null, renderInline(trimmed)));
      });
      flushList(); flushQuote(); flushTable();
    });
    if (opts.onToc) opts.onToc(toc);
    return wrap;
  };

  var MODEL_LABELS = { flash: "Model: Flash", pro: "Model: Pro", flash_lite: "Model: Lite" };
  var MODEL_ORDER = ["flash", "pro", "flash_lite"];

  GL.pages.workspace = function (main) {
    main.classList.add("is-workspace");
    var activeId = GL.state.activeChatId || null;
    var sessions = [];
    var messages = [];
    var sessionObj = null;
    var includeContext = true;
    var model = "flash";
    var searchQuery = "";
    var selectedIds = {};
    var pollTimer = null;
    var liveStats = null;
    var disposed = false;

    function getPresets() {
      return GL.isAdmin() ? OPERATOR_PRESETS.concat(ADMIN_EXTRA_PRESETS) : OPERATOR_PRESETS;
    }

    var scrollBox = h("div", { class: "seto-scroll" });
    var ta = h("textarea", {
      rows: "1",
      placeholder: "Describe a task in plain English (e.g. \"Have P01 watch https://... for 90s\" or \"Start YouTube warmup on P01, P02\")...",
      "aria-label": "Plain-text command prompt",
      oninput: function () {
        ta.style.height = "auto";
        ta.style.height = Math.min(Math.max(ta.scrollHeight, 40), 160) + "px";
      },
      onkeydown: function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          sendPrompt();
        }
      }
    });

    var ctxChip = h("button", {
      type: "button",
      class: "seto-chip active",
      title: "Include live queue and budget snapshot with your command",
      onclick: function () {
        includeContext = !includeContext;
        ctxChip.classList.toggle("active", includeContext);
      }
    }, GL.icon(GL.ICONS.clip, 14), "Live Context");

    var agentCfg = (GL.state.config && GL.state.config.agent) || {};
    var isCliBackend = agentCfg.backend === "antigravity_cli";
    var modelChip = GL.isAdmin() ? (isCliBackend
      ? h("span", {
          class: "seto-chip",
          title: "Uses the active model configured in your signed-in Antigravity CLI session (or AGY_CLI_MODEL)"
        }, GL.icon(GL.ICONS.sliders, 14), "Antigravity CLI")
      : h("button", {
          type: "button",
          class: "seto-chip",
          title: "Cycle model tier",
          onclick: function () {
            var nxt = MODEL_ORDER[(MODEL_ORDER.indexOf(model) + 1) % MODEL_ORDER.length];
            model = nxt;
            GL.clear(modelChip);
            modelChip.appendChild(GL.icon(GL.ICONS.sliders, 14));
            modelChip.appendChild(document.createTextNode(MODEL_LABELS[model]));
          }
        }, GL.icon(GL.ICONS.sliders, 14), MODEL_LABELS[model])
    ) : null;

    var presetsChip = h("button", {
      type: "button",
      class: "seto-chip",
      onclick: function () { openPresetsModal(); }
    }, GL.icon(GL.ICONS.list, 14), "Examples");

    var sendBtn = h("button", {
      type: "button",
      class: "seto-send-btn",
      title: "Run command (Enter)",
      "aria-label": "Run command",
      onclick: function () { sendPrompt(); }
    }, GL.icon(GL.ICONS.send, 17));

    var clearBtn = h("button", {
      type: "button",
      class: "seto-round-btn",
      title: "Start a fresh thread",
      "aria-label": "Start a fresh thread",
      onclick: function () { startBlankView(); }
    }, GL.icon(GL.ICONS.plus, 16));

    var jumpChip = GL.openCommandPalette ? h("button", {
      type: "button",
      class: "seto-chip seto-jump-chip",
      title: "Jump to any page or action (Ctrl+K)",
      "aria-label": "Jump to a page",
      onclick: function () { GL.openCommandPalette(); }
    }, GL.icon(GL.ICONS.search, 13),
      h("span", { class: "seto-jump-label", text: "Jump" }),
      h("span", { class: "cmdk-kbd seto-jump-kbd", "aria-hidden": "true", text: "Ctrl K" })) : null;

    var composer = h("div", { class: "seto-composer-wrap" },
      h("div", { class: "seto-composer" },
        h("div", { class: "seto-composer-top" }, GL.icon(GL.ICONS.terminal, 17), ta),
        h("div", { class: "seto-composer-bar" },
          h("div", { class: "seto-chips" }, ctxChip, modelChip, presetsChip, jumpChip, GL.helpBtn("Plain-English")),
          h("div", { class: "seto-send-group" }, clearBtn, sendBtn)
        )
      )
    );

    var historyActionBtn = h("button", {
      type: "button",
      class: "seto-round-btn",
      title: "Delete selected threads or refresh",
      onclick: function () {
        var ids = Object.keys(selectedIds).filter(function (k) { return selectedIds[k]; });
        if (!ids.length) { loadSessions(); return; }
        GL.confirm({ title: "Delete selected threads?", text: "Remove " + ids.length + " thread(s) from history?", danger: true, okText: "Delete" })
          .then(function (yes) {
            if (!yes) return;
            GL.api("POST", "/api/chat/sessions/delete", { ids: ids }).then(function () {
              selectedIds = {};
              if (activeId && ids.indexOf(String(activeId)) >= 0) {
                activeId = null; GL.state.activeChatId = null; messages = []; sessionObj = null;
              }
              updateHistoryHeadBtn();
              loadSessions();
              renderStage();
            });
          });
      }
    }, GL.icon(GL.ICONS.refresh, 15));

    function updateHistoryHeadBtn() {
      var n = Object.keys(selectedIds).filter(function (k) { return selectedIds[k]; }).length;
      GL.clear(historyActionBtn);
      historyActionBtn.appendChild(GL.icon(n ? GL.ICONS.trash : GL.ICONS.refresh, 15));
      historyActionBtn.style.color = n ? "var(--bad)" : "";
      historyActionBtn.title = n ? ("Delete " + n + " selected thread(s)") : "Refresh history";
    }

    var searchInput = h("input", {
      type: "search",
      placeholder: "Search commands...",
      "aria-label": "Search command history",
      oninput: GL.debounce(function () { searchQuery = searchInput.value.trim(); loadSessions(); }, 180)
    });
    var sessionListEl = h("div", { class: "seto-session-list" });
    var createChatBtn = h("button", {
      type: "button",
      class: "seto-new-btn",
      onclick: function () { startBlankView(); ta.focus(); }
    }, "New Command Thread");

    var historyDrawer = h("aside", { class: "seto-history", "aria-label": "Command history" },
      h("div", { class: "seto-history-head" },
        h("h2", { text: "Recent threads" }),
        h("div", { class: "seto-history-actions" },
          GL.themeToggleBtn ? GL.themeToggleBtn() : null,
          historyActionBtn
        )
      ),
      h("div", { class: "seto-search" }, GL.icon(GL.ICONS.search, 15), searchInput),
      sessionListEl,
      createChatBtn
    );

    var stage = h("section", { class: "seto-stage" }, scrollBox, composer);
    var layout = h("div", { class: "seto-ws" }, stage, historyDrawer);
    main.appendChild(layout);

    function openPresetsModal() {
      var list = h("div", { style: { display: "grid", gap: "8px" } });
      getPresets().forEach(function (pr) {
        list.appendChild(h("button", {
          type: "button",
          class: "seto-quick-card",
          style: { padding: "12px 14px", gap: "4px" },
          onclick: function () {
            var dlg = list.closest("dialog");
            if (dlg) dlg.close();
            ta.value = pr[1];
            ta.dispatchEvent(new Event("input"));
            ta.focus();
          }
        }, h("div", { class: "seto-quick-title", text: pr[0] }), h("div", { class: "seto-quick-desc", text: pr[1] })));
      });
      GL.dialog({ title: "Plain-English command examples", body: list, buttons: [{ label: "Close", value: true }] });
    }

    function startBlankView() {
      stopPolling();
      activeId = null;
      GL.state.activeChatId = null;
      sessionObj = null;
      messages = [];
      renderSessionList();
      renderStage();
    }

    function renderHero() {
      var chips = [];
      var user = GL.state.user || {};
      var firstName = String(user.display_name || user.username || "Team").split(" ")[0];
      if (liveStats) {
        var ov = liveStats.ov || {}, hl = liveStats.hl || {};
        var t = ov.tiles || {}, c = ov.counts || {}, b = ov.budget || {};
        chips.push(h("a", { class: "seto-stat-chip", href: "#/overview" },
          h("span", { class: "status-dot" + (ov.status === "Active" ? "" : " off") }),
          "Status: " + (ov.status || "Active")));
        if (b.limit_min !== null && b.limit_min !== undefined) {
          chips.push(h("a", { class: "seto-stat-chip", href: "#/overview", text: "Budget: " + (b.used_min || 0) + " / " + b.limit_min + " min used" }));
        }
        chips.push(h("a", { class: "seto-stat-chip", href: "#/manual", text: (t.unfinished || 0) + " Queued · " + (t.done || 0) + " Done" }));
        if (GL.isAdmin() && hl.summary) {
          chips.push(h("a", { class: "seto-stat-chip", href: "#/health", text: "Proxies: " + (hl.summary.healthy_phones || 0) + " Healthy" }));
        }
        if (c.handoff_open) {
          chips.push(h("a", { class: "seto-stat-chip", href: "#/handoff", text: c.handoff_open + " Open Handoff" }));
        }
      }

      var cards = [
        {
          icon: GL.ICONS.play,
          title: "Watch or engage a video",
          desc: "Queue a watch, like, or grounded comment draft on any phone in plain English.",
          action: function () {
            ta.value = "Have P01 watch https://www.youtube.com/watch?v=zu_rBFlMTeY for 90 seconds.";
            ta.dispatchEvent(new Event("input"));
            ta.focus();
          }
        },
        GL.isAdmin() ? {
          icon: GL.ICONS.pulse,
          title: "Check fleet & proxy health",
          desc: "Inspect GeeLark plan status, test phone proxies, and swap unreachable IPs.",
          action: function () {
            sendPrompt("Run a fleet health check right now and summarize GeeLark plan status and any proxy issues.");
          }
        } : {
          icon: GL.ICONS.flame,
          title: "Start channel warmup",
          desc: "Schedule staggered YouTube or TikTok warmup sessions across ready phones.",
          action: function () {
            ta.value = "Start a YouTube warmup on P01 and P02 using their active channel keywords.";
            ta.dispatchEvent(new Event("input"));
            ta.focus();
          }
        },
        {
          icon: GL.ICONS.key,
          title: "Google Login Trial + CAPTCHA Handoff",
          desc: "Sign in with Google on the phone; pauses 5 min in Handoff if a CAPTCHA appears, then resumes.",
          action: function () {
            ta.value = "Run a Zoho HelpDesk trial signup on P03 for https://www.youtube.com/watch?v=OHbdyRtHoGU | #3 using Sign in with Google.";
            ta.dispatchEvent(new Event("input"));
            ta.focus();
          }
        }
      ];

      return h("div", { class: "seto-hero" },
        h("div", { class: "hero-mark" }, GL.brandMarkSvg(24)),
        h("h1", { text: "Hello, " + firstName }),
        h("p", { class: "seto-hero-sub", text: "Queue phone tasks in plain English below, or use 1-Click Tasks in the left sidebar." }),
        chips.length ? h("div", { class: "seto-live-strip" }, chips) : null,
        h("div", { class: "seto-quick-grid" }, cards.map(function (c) {
          return h("button", { type: "button", class: "seto-quick-card", onclick: c.action },
            h("div", { class: "seto-quick-icon" }, GL.icon(c.icon, 20)),
            h("div", null, h("div", { class: "seto-quick-title", text: c.title }), h("div", { class: "seto-quick-desc", text: c.desc }))
          );
        }))
      );
    }

    function renderStage() {
      GL.clear(scrollBox);
      var isRunning = sessionObj && sessionObj.status === "running";
      sendBtn.disabled = !!isRunning;
      if (!messages.length) {
        scrollBox.appendChild(renderHero());
        return;
      }
      var thread = h("div", { class: "seto-thread" });
      messages.forEach(function (m) {
        if (m.role === "user") {
          thread.appendChild(h("div", { class: "msg-user", text: m.content || "" }));
          return;
        }
        var tools = Array.isArray(m.tools) ? m.tools : [];
        var card = h("div", { class: "msg-ai" },
          h("div", { class: "msg-ai-head" },
            h("div", { class: "msg-ai-who" },
              h("span", { class: "msg-ai-mark" }, GL.icon(GL.ICONS.terminal, 14)),
              "Operations Assistant"
            ),
            h("span", { class: "small muted", text: GL.relTime(m.created_at) })
          ),
          tools.length ? h("div", { class: "msg-tools" }, tools.map(function (t) {
            return h("span", { class: "tool-pill", text: t });
          })) : null,
          m.status === "running" ? h("div", { class: "msg-thinking" },
            h("span", { class: "pulse-dot" }),
            h("span", { text: m.thinking || "Executing command..." })
          ) : null,
          m.content ? GL.renderMarkdown(m.content) : null
        );
        thread.appendChild(card);
      });
      scrollBox.appendChild(thread);
      scrollBox.scrollTop = scrollBox.scrollHeight;
    }

    function renderSessionList() {
      GL.clear(sessionListEl);
      if (!sessions.length) {
        sessionListEl.appendChild(h("div", { class: "empty", style: { padding: "26px 12px" } },
          h("b", { text: "No threads yet" }), "Type a plain-English instruction to queue your first task."));
        return;
      }
      sessions.forEach(function (s) {
        var checked = !!selectedIds[s.id];
        var cb = h("input", {
          type: "checkbox",
          checked: checked,
          "aria-label": "Select " + (s.title || "thread"),
          onclick: function (e) {
            e.stopPropagation();
            selectedIds[s.id] = cb.checked;
            updateHistoryHeadBtn();
          }
        });
        var delOneBtn = h("button", {
          type: "button",
          class: "session-del-btn",
          title: "Delete thread",
          "aria-label": "Delete thread " + (s.title || ""),
          onclick: function (e) {
            e.stopPropagation();
            GL.api("DELETE", "/api/chat/sessions/" + s.id).then(function () {
              delete selectedIds[s.id];
              if (activeId === s.id) {
                activeId = null; GL.state.activeChatId = null; messages = []; sessionObj = null;
                renderStage();
              }
              updateHistoryHeadBtn();
              loadSessions();
            }).catch(function (er) { GL.toast(er.message, "bad"); });
          }
        }, GL.icon(GL.ICONS.trash, 13));
        var item = h("div", {
          class: "seto-session-item" + (activeId === s.id ? " active" : ""),
          tabindex: "0",
          role: "button",
          "aria-current": activeId === s.id ? "true" : null,
          onclick: function () { openSession(s.id); },
          onkeydown: function (e) {
            if (e.key === "Enter" || e.key === " ") {
              if (e.target !== item) return;
              e.preventDefault();
              openSession(s.id);
            }
          }
        },
          cb,
          h("div", { class: "seto-session-body" },
            h("div", { class: "seto-session-title", text: s.title || "New command" }),
            h("div", { class: "seto-session-prev", text: s.preview || "" }),
            h("div", { class: "seto-session-meta" },
              h("span", { class: "badge b-grey", text: s.username ? ("@" + s.username) : (s.badge || "Thread") }),
              h("span", { class: "seto-session-time", text: s.status === "running" ? "Running..." : GL.relTime(s.updated_at) })
            )
          ),
          delOneBtn
        );
        sessionListEl.appendChild(item);
      });
    }

    function stopPolling() {
      if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
    }

    var lastPollSig = "";
    function schedulePoll(delayMs) {
      stopPolling();
      if (disposed || !activeId) return;
      if (!sessionObj || sessionObj.status !== "running") return;
      pollTimer = setTimeout(function () {
        if (disposed || !activeId) return;
        GL.get("/api/chat/sessions/" + activeId).then(function (d) {
          if (disposed || !d.ok) return;
          sessionObj = d.session;
          messages = d.messages || [];
          var sig = JSON.stringify([sessionObj.status, messages]);
          if (sig !== lastPollSig) {
            lastPollSig = sig;
            renderStage();
          }
          if (sessionObj.status === "running") {
            schedulePoll(950);
          } else {
            loadSessions();
            loadLiveStats();
            if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
          }
        }).catch(function () { schedulePoll(1800); });
      }, delayMs || 950);
    }

    function openSession(id) {
      stopPolling();
      activeId = id;
      GL.state.activeChatId = id;
      renderSessionList();
      GL.get("/api/chat/sessions/" + id).then(function (d) {
        if (disposed || !d.ok) return;
        sessionObj = d.session;
        messages = d.messages || [];
        renderStage();
        if (sessionObj.status === "running") schedulePoll();
      }).catch(function (e) { GL.toast(e.message, "bad"); });
    }

    function sendPrompt(overrideText) {
      var text = (overrideText !== undefined ? overrideText : ta.value).trim();
      if (!text) return;
      if (sessionObj && sessionObj.status === "running") {
        GL.toast("Please wait for the active command to finish.", "warn");
        return;
      }
      if (overrideText === undefined) {
        ta.value = "";
        ta.style.height = "40px";
      }
      sendBtn.disabled = true;
      var req = activeId
        ? GL.api("POST", "/api/chat/sessions/" + activeId + "/send", { text: text, model: model, include_context: includeContext })
        : GL.api("POST", "/api/chat/sessions", { text: text, model: model, include_context: includeContext });
      req.then(function (d) {
        if (disposed) return;
        if (!d || !d.ok || !d.session) { GL.toast(GL.explain(d && d.error, d), "bad"); sendBtn.disabled = false; return; }
        activeId = d.session.id;
        GL.state.activeChatId = activeId;
        sessionObj = d.session;
        messages = d.messages || [];
        renderStage();
        loadSessions();
        schedulePoll();
      }, function (e) {
        sendBtn.disabled = false;
        GL.toast(e.message, "bad");
      });
    }

    function loadSessions() {
      var url = "/api/chat/sessions" + (searchQuery ? ("?q=" + encodeURIComponent(searchQuery)) : "");
      return GL.get(url).then(function (d) {
        if (disposed) return;
        sessions = d.sessions || [];
        if (d.agent && GL.updateAgentStatus) GL.updateAgentStatus(d.agent);
        renderSessionList();
      }).catch(function () {});
    }

    function loadLiveStats() {
      var calls = [GL.get("/api/overview")];
      if (GL.isAdmin()) calls.push(GL.get("/api/health").catch(function () { return {}; }));
      Promise.all(calls).then(function (arr) {
        if (disposed) return;
        liveStats = { ov: arr[0], hl: ((arr[1] || {}).report) || {} };
        if (!messages.length) renderStage();
      }).catch(function () {});
    }

    GL.startNewWorkspaceChat = function () { startBlankView(); ta.focus(); };

    loadLiveStats();
    loadSessions().then(function () {
      if (activeId) openSession(activeId);
      else renderStage();
    });

    return function () {
      disposed = true;
      stopPolling();
      main.classList.remove("is-workspace");
      delete GL.startNewWorkspaceChat;
    };
  };

  // Slide-over Plain-Text Command drawer available on every operational page
  GL.openCopilotDrawer = function (onTurnFinished) {
    var existing = document.getElementById("copilot-backdrop");
    if (existing) existing.remove();
    var closed = false, timer = null, sid = GL.state.activeChatId || null;
    var stream = h("div", { class: "seto-scroll", style: { padding: "8px 2px" } });
    var input = h("textarea", {
      rows: "1",
      "aria-label": "Plain-English command prompt",
      placeholder: "Type a plain-English command...",
      oninput: function () { input.style.height = "auto"; input.style.height = Math.min(Math.max(input.scrollHeight, 38), 120) + "px"; },
      onkeydown: function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }
    });
    var sBtn = h("button", { type: "button", class: "seto-send-btn", "aria-label": "Send command", title: "Send command (Enter)", onclick: submit }, GL.icon(GL.ICONS.send, 16));
    var closeDrawer = function () {};
    function onDrawerClosing() {
      closed = true;
      if (timer) clearTimeout(timer);
    }

    function drawMessages(msgs, sess) {
      GL.clear(stream);
      if (!msgs || !msgs.length) {
        stream.appendChild(h("div", { class: "empty", style: { padding: "28px 14px" } },
          h("b", { text: "Plain-Text Command" }),
          "Try \"Have P01 watch https://... for 90s\", \"Start YouTube warmup on P01\", or \"What is our queue status?\"."));
        return;
      }
      var box = h("div", { class: "seto-thread", style: { gap: "12px" } });
      msgs.forEach(function (m) {
        if (m.role === "user") box.appendChild(h("div", { class: "msg-user", text: m.content }));
        else {
          var tools = Array.isArray(m.tools) ? m.tools : [];
          box.appendChild(h("div", { class: "msg-ai" },
            tools.length ? h("div", { class: "msg-tools" }, tools.map(function (t) { return h("span", { class: "tool-pill", text: t }); })) : null,
            m.status === "running" ? h("div", { class: "msg-thinking" }, h("span", { class: "pulse-dot" }), h("span", { text: m.thinking || "Working..." })) : null,
            m.content ? GL.renderMarkdown(m.content) : null
          ));
        }
      });
      stream.appendChild(box);
      stream.scrollTop = stream.scrollHeight;
      sBtn.disabled = !!(sess && sess.status === "running");
    }

    var lastDrawerSig = "";
    function poll(delayMs) {
      if (closed || !sid) return;
      timer = setTimeout(function () {
        GL.get("/api/chat/sessions/" + sid).then(function (d) {
          if (closed || !d || !d.ok || !d.session) return;
          var sig = JSON.stringify([d.session.status, d.messages]);
          if (sig !== lastDrawerSig) {
            lastDrawerSig = sig;
            drawMessages(d.messages, d.session);
          }
          if (d.session.status === "running") poll(950);
          else {
            if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
            if (typeof onTurnFinished === "function") onTurnFinished();
          }
        }).catch(function () { poll(1800); });
      }, delayMs || 950);
    }

    function submit() {
      var txt = input.value.trim();
      if (!txt) return;
      input.value = ""; input.style.height = "38px"; sBtn.disabled = true;
      var p = sid ? GL.api("POST", "/api/chat/sessions/" + sid + "/send", { text: txt, model: "flash", include_context: true })
                  : GL.api("POST", "/api/chat/sessions", { text: txt, model: "flash", include_context: true });
      p.then(function (d) {
        if (closed) return;
        if (!d || !d.ok || !d.session) { sBtn.disabled = false; if (d && d.error) GL.toast(GL.explain(d.error, d), "bad"); return; }
        sid = d.session.id; GL.state.activeChatId = sid;
        drawMessages(d.messages, d.session);
        poll();
      }, function (e) { sBtn.disabled = false; GL.toast(e.message, "bad"); });
    }

    var drawer = h("div", { class: "copilot-drawer", onclick: function (e) { e.stopPropagation(); } },
      h("div", { class: "drawer-head" },
        h("div", { class: "row", style: { gap: "8px" } },
          h("span", { class: "copilot-pill-mark" }, GL.icon(GL.ICONS.terminal, 13)),
          h("strong", { text: "Plain-Text Command" })
        ),
        h("div", { class: "row", style: { gap: "6px" } },
          h("a", { class: "btn sm", href: "#/workspace", onclick: function () { closeDrawer(); } }, "Command Studio"),
          h("button", { type: "button", class: "seto-round-btn", onclick: function () { closeDrawer(); }, "aria-label": "Close command drawer" }, GL.icon(GL.ICONS.close, 15))
        )
      ),
      stream,
      h("div", { class: "seto-composer", style: { marginTop: "8px" } },
        h("div", { class: "seto-composer-top" }, GL.icon(GL.ICONS.terminal, 15), input),
        h("div", { class: "row spread", style: { marginTop: "8px" } },
          h("button", { type: "button", class: "seto-chip", onclick: function () { sid = null; GL.state.activeChatId = null; drawMessages([], null); input.focus(); } }, "New thread"),
          sBtn
        )
      )
    );
    var backdrop = h("div", { class: "copilot-drawer-backdrop", id: "copilot-backdrop", onclick: function () { closeDrawer(); } }, drawer);
    document.body.appendChild(backdrop);
    closeDrawer = GL.bindDrawer ? GL.bindDrawer(backdrop, drawer, "Plain-Text Command", onDrawerClosing, input) : function () { onDrawerClosing(); backdrop.remove(); };
    if (sid) {
      GL.get("/api/chat/sessions/" + sid).then(function (d) { if (!closed && d && d.ok && d.session) { drawMessages(d.messages, d.session); if (d.session.status === "running") poll(); } });
    } else {
      drawMessages([], null);
    }
    setTimeout(function () { input.focus(); }, 20);
  };
})();
