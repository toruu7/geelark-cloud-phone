/* Studio UX Upgrades Suite (GL.ux):
 * 1. Phone-Bezel "Live Device Peek" Slide-Over Drawer + global `.phone-tag` click/keyboard delegation
 * 2. Visual Proof Filmstrip & Full Client Audit Gallery + Lightbox
 * 3. 24-Hour Fleet Schedule & Stagger Timeline Strip (`routine` & `warmup`)
 * 4. Pre-Flight Cost & Guardrail Impact Pill (`manual`, `warmup`, `routine`, `videos`)
 * 5. Floating Multi-Select Bulk Action Dock (`phones`, `warmup`, `personas`)
 * 6. YouTube Thumbnail Helper & Kanban Stage Swimlane Builder (`videos` & `trials`)
 *
 * Zero innerHTML, strict CSP compliance, borderless Light & Dark tonal surfaces.
 */
(function () {
  "use strict";
  var h = GL.h;
  var UX = GL.ux = {};

  function fmtHM(minOfDay) {
    var m = Math.max(0, Math.min(1440, Math.round(Number(minOfDay || 0))));
    var hh = Math.floor(m / 60) % 24;
    var mm = m % 60;
    if (m === 1440) return "24:00";
    return String(hh).padStart(2, "0") + ":" + String(mm).padStart(2, "0");
  }

  function initialsOf(name) {
    var parts = String(name || "").replace(/[^A-Za-z0-9 ]+/g, " ").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "YT";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }

  // ---- YouTube Video ID & Thumbnail Helper ----------------------------------------------------------------------------------
  UX.ytVideoId = function (rawUrl) {
    var s = String(rawUrl || "").split("|")[0].trim();
    if (!s) return "";
    var m = s.match(/(?:[?&]v=|youtu\.be\/|youtube\.com\/shorts\/|youtube\.com\/embed\/)([A-Za-z0-9_-]{11})/);
    return m ? m[1] : "";
  };

  UX.ytThumb = function (rawUrl, opts) {
    opts = opts || {};
    var vid = UX.ytVideoId(rawUrl);
    var cleanHref = String(rawUrl || "").split("|")[0].trim();
    if (!vid) {
      return h("div", { class: "yt-thumb-box fallback" + (opts.compact ? " compact" : "") },
        GL.icon(GL.ICONS.video, 18)
      );
    }
    var box = h("a", {
      class: "yt-thumb-box" + (opts.compact ? " compact" : ""),
      href: /^https?:\/\//i.test(cleanHref) ? cleanHref : ("https://www.youtube.com/watch?v=" + vid),
      target: "_blank",
      rel: "noopener noreferrer",
      title: "Open YouTube video (" + vid + ")"
    });
    var img = h("img", {
      src: "https://i.ytimg.com/vi/" + vid + "/mqdefault.jpg",
      alt: "YouTube thumbnail " + vid,
      loading: "lazy",
      onerror: function () {
        box.classList.add("fallback");
        if (img.parentNode) img.remove();
      }
    });
    box.append(
      img,
      h("span", { class: "yt-thumb-play", "aria-hidden": "true" }, GL.icon(GL.ICONS.play, 12))
    );
    return box;
  };

  // ---- Hardware Device Bezel Frame (following device-frames geometry: separate case, bezel, punch-hole, & clipped screen) ---
  UX.deviceFrame = function (imgUrl, altText, opts) {
    opts = opts || {};
    var screenInner = h("div", { class: "dev-screen" });
    if (imgUrl) {
      var img = h("img", {
        src: imgUrl,
        alt: altText || "Cloud phone screen",
        loading: "lazy",
        onerror: function () {
          GL.clear(screenInner).appendChild(h("div", { class: "dev-screen-empty" },
            GL.icon(GL.ICONS.phone, 22),
            h("span", { text: "Preview unavailable" })
          ));
        }
      });
      screenInner.appendChild(img);
    } else {
      screenInner.appendChild(h("div", { class: "dev-screen-empty" },
        GL.icon(GL.ICONS.phone, opts.mini ? 18 : 26),
        h("span", { text: opts.emptyText || "No screen captured yet" })
      ));
    }

    var frame = h("div", {
      class: "dev-frame" + (opts.mini ? " mini" : "") + (opts.clickable && imgUrl ? " clickable" : ""),
      onclick: (opts.clickable && imgUrl && typeof opts.onClick === "function") ? opts.onClick : null
    },
      h("span", { class: "dev-btn-vol-up", "aria-hidden": "true" }),
      h("span", { class: "dev-btn-vol-dn", "aria-hidden": "true" }),
      h("span", { class: "dev-btn-pwr", "aria-hidden": "true" }),
      h("div", { class: "dev-bezel" },
        screenInner,
        h("span", { class: "dev-camera-dot", "aria-hidden": "true" })
      )
    );
    return frame;
  };

  // ---- Proof Lightbox Modal (with ← / → keyboard navigation) ----------------------------------------------------------------
  UX.openProofLightbox = function (items, startIdx) {
    if (!items || !items.length) return;
    var existing = document.getElementById("proof-lightbox-backdrop");
    if (existing) existing.remove();
    var idx = Math.max(0, Math.min(items.length - 1, Number(startIdx || 0)));
    var closeFn = function () {};

    var stageBox = h("div", { class: "proof-lb-stage" });
    var metaBox = h("div", { class: "proof-lb-meta" });
    var counterSpan = h("span", { class: "small muted tabular" });

    function drawCurrent() {
      var it = items[idx];
      counterSpan.textContent = (idx + 1) + " / " + items.length;
      GL.clear(stageBox).appendChild(UX.deviceFrame(it.url, it.title || "Visual proof"));
      GL.clear(metaBox).append(
        h("div", { class: "row", style: { gap: "8px", marginBottom: "6px" } },
          it.phone ? h("span", { class: "phone-tag", text: it.phone }) : null,
          it.channel ? h("span", { class: "channel-tag", text: it.channel }) : null,
          it.kind ? h("span", { class: "badge b-teal", text: it.kind }) : null
        ),
        h("h3", { style: { margin: "0 0 4px", color: "var(--ink)" }, text: it.title || "Visual Proof" }),
        it.subtitle ? h("p", { class: "small muted", style: { margin: "0 0 10px" }, text: it.subtitle }) : null,
        it.timestamp ? h("div", { class: "small muted", style: { marginBottom: "14px" }, text: "Captured: " + GL.fmtTime(it.timestamp) }) : null,
        h("div", { class: "row", style: { gap: "8px", flexWrap: "wrap" } },
          h("a", { class: "btn sm primary", href: it.url, target: "_blank", rel: "noopener noreferrer" }, "Open Full Resolution"),
          h("button", {
            type: "button", class: "btn sm",
            onclick: function () {
              var fullUrl = it.url.indexOf("http") === 0 ? it.url : (location.origin + it.url);
              GL.copyText(fullUrl, "proof link");
            }
          }, GL.icon(GL.ICONS.copy, 13), "Copy Proof Link"),
          it.phone ? h("button", {
            type: "button", class: "btn sm",
            onclick: function () { closeFn(); GL.openDevicePeek(it.phone); }
          }, GL.icon(GL.ICONS.phone, 13), "Peek " + it.phone) : null
        )
      );
    }

    var prevBtn = items.length > 1 ? h("button", {
      type: "button", class: "btn sm",
      onclick: function () { idx = (idx - 1 + items.length) % items.length; drawCurrent(); }
    }, "← Prev") : null;
    var nextBtn = items.length > 1 ? h("button", {
      type: "button", class: "btn sm",
      onclick: function () { idx = (idx + 1) % items.length; drawCurrent(); }
    }, "Next →") : null;
    var closeBtn = h("button", {
      type: "button", class: "seto-round-btn", "aria-label": "Close proof viewer",
      onclick: function () { closeFn(); }
    }, GL.icon(GL.ICONS.close, 15));

    var modal = h("div", { class: "proof-lb-box", onclick: function (e) { e.stopPropagation(); } },
      h("div", { class: "drawer-head" },
        h("div", { class: "row", style: { gap: "8px" } },
          GL.icon(GL.ICONS.phone, 17),
          h("strong", { text: "Visual Proof Inspector" }),
          counterSpan
        ),
        h("div", { class: "row", style: { gap: "6px" } }, prevBtn, nextBtn, closeBtn)
      ),
      h("div", { class: "proof-lb-grid" }, stageBox, metaBox)
    );

    function onNavKey(e) {
      if (e.key === "ArrowLeft" && items.length > 1) { idx = (idx - 1 + items.length) % items.length; drawCurrent(); }
      else if (e.key === "ArrowRight" && items.length > 1) { idx = (idx + 1) % items.length; drawCurrent(); }
    }
    document.addEventListener("keydown", onNavKey);

    var backdrop = h("div", { class: "cmdk-backdrop", id: "proof-lightbox-backdrop", onclick: function () { closeFn(); } }, modal);
    document.body.appendChild(backdrop);
    closeFn = GL.bindDrawer(backdrop, modal, "Visual Proof Inspector", function () {
      document.removeEventListener("keydown", onNavKey);
    }, closeBtn);
    drawCurrent();
  };

  // ---- 1. Phone-Bezel "Live Device Peek" Slide-Over Drawer ------------------------------------------------------------------
  GL.openDevicePeek = UX.openDevicePeek = function (phoneLabel) {
    var lab = String(phoneLabel || "").trim();
    if (!lab) return;
    var existing = document.getElementById("device-peek-backdrop");
    if (existing) existing.remove();

    var closeDrawer = function () {};
    var closeBtn = h("button", { type: "button", class: "seto-round-btn", "aria-label": "Close device peek", onclick: function () { closeDrawer(); } }, GL.icon(GL.ICONS.close, 15));
    var titleEl = h("strong", { style: { fontSize: "1.05rem", color: "var(--ink)" }, text: "Device Peek · " + lab });
    var stateHost = h("span");
    var bodyHost = h("div", { class: "seto-scroll peek-body" }, h("p", { class: "muted", text: "Loading phone details..." }));

    function quotaMeter(label, used, limit, toneCls) {
      var hasLim = limit !== null && limit !== undefined && limit > 0;
      var pct = hasLim ? Math.min(100, Math.round((used / limit) * 100)) : 0;
      var barCls = pct >= 100 ? "bad" : (pct >= 75 ? "warn" : (toneCls || "ok"));
      return h("div", { class: "peek-quota-box" },
        h("div", { class: "row spread small" },
          h("span", { class: "muted", text: label }),
          h("strong", { class: "tabular", text: hasLim ? (used + " / " + limit) : String(used) })
        ),
        hasLim ? h("div", { class: "peek-meter-track" },
          h("div", { class: "peek-meter-fill " + barCls, style: { transform: "scaleX(" + (pct / 100) + ")" } })
        ) : null
      );
    }

    function loadPeek() {
      return GL.get("/api/phone_peek?phone=" + encodeURIComponent(lab)).then(function (d) {
        var ph = d.phone || {};
        titleEl.textContent = "Device Peek · " + (ph.label || lab);
        GL.clear(stateHost).appendChild(GL.badge(ph.live_state || "ready"));
        GL.clear(bodyHost);

        var shot = d.screenshot || {};
        var refreshBtn = h("button", {
          type: "button",
          class: "btn sm",
          disabled: !d.can_live_capture,
          title: d.can_live_capture ? "Capture a fresh screenshot from GeeLark right now" : "Live capture requires GEELARK_API_TOKEN and a running cloud phone",
          onclick: function (ev) {
            GL.busy(ev.currentTarget, function () {
              return GL.action("phone_screenshot", { phone: ph.label }).then(function (res) {
                if (!res || !res.ok) {
                  GL.toast(GL.explain(res && res.error, res), "warn");
                  return;
                }
                GL.toast("Captured fresh live screen from " + ph.label + ".", "ok");
                return loadPeek();
              });
            });
          }
        }, GL.icon(GL.ICONS.refresh, 13), "Refresh Screen");

        var powerOffBtn = d.can_power_off ? h("button", {
          type: "button",
          class: "btn sm danger",
          onclick: function (ev) {
            var btnEl = ev.currentTarget;
            GL.confirm({
              title: "Power off " + ph.label + "?",
              text: "Sends an immediate /phone/stop shutdown signal to GeeLark and closes any active Handoff billing lease.",
              okText: "Power Off Now",
              danger: true
            }).then(function (yes) {
              if (!yes) return;
              return GL.busy(btnEl, function () {
                return GL.action("phone_power_off", { phone: ph.label }).then(function (res) {
                  if (!res || !res.ok) { GL.toast(GL.explain(res && res.error, res), "bad"); return; }
                  GL.toast(res.detail || ("Powered off " + ph.label + "."), "ok");
                  if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
                  return loadPeek();
                });
              });
            });
          }
        }, "Emergency Power Off") : null;

        var screenCard = h("div", { class: "peek-hero-grid" },
          h("div", { class: "peek-bezel-col" },
            UX.deviceFrame(shot.url, ph.label + " screen", {
              emptyText: "No proof shot yet",
              clickable: !!shot.url,
              onClick: function () {
                UX.openProofLightbox([{
                  url: shot.url,
                  phone: ph.label,
                  title: shot.source || (ph.label + " Screen"),
                  timestamp: shot.timestamp || ""
                }], 0);
              }
            }),
            shot.source ? h("div", { class: "small muted", style: { textAlign: "center", marginTop: "6px" }, text: shot.source + (shot.timestamp ? (" · " + GL.relTime(shot.timestamp)) : "") }) : null
          ),
          h("div", { class: "peek-info-col" },
            // Active Persona Card
            h("div", { class: "peek-section-card" },
              h("div", { class: "pbf-eyebrow", text: "ACTIVE YOUTUBE PERSONA" }),
              d.active_persona ? h("div", { class: "row", style: { gap: "10px", marginTop: "6px" } },
                h("div", { class: "peek-avatar", text: initialsOf(d.active_persona.channel_name || ph.youtube_channel) }),
                h("div", { style: { minWidth: "0" } },
                  h("div", { style: { fontWeight: "700", color: "var(--ink)" }, text: d.active_persona.channel_name || ph.youtube_channel || "Channel" }),
                  h("div", { class: "small muted", text: [d.active_persona.handle, d.active_persona.slot].filter(Boolean).join(" · ") })
                )
              ) : h("div", { class: "small muted", style: { marginTop: "5px" }, text: ph.youtube_channel || "No created persona assigned yet" })
            ),

            // Network & Readiness Card
            h("div", { class: "peek-section-card" },
              h("div", { class: "pbf-eyebrow", text: "PROXY & READINESS" }),
              h("div", { class: "row", style: { gap: "6px", marginTop: "6px", flexWrap: "wrap" } },
                ph.group ? h("span", { class: "badge b-info", text: ph.group }) : null,
                ph.proxy_location ? h("span", { class: "badge b-teal", text: ph.proxy_location }) : null,
                h("span", { class: "badge " + (ph.engage_ready ? "b-ok" : "b-warn"), text: ph.engage_ready ? "Engage Ready" : "Needs Check" })
              ),
              ph.proxy_display ? h("div", { class: "small mono muted", style: { marginTop: "6px" }, text: "Proxy: " + ph.proxy_display }) : null,
              ph.engage_note ? h("div", { class: "small muted", style: { marginTop: "4px" }, text: ph.engage_note }) : null
            ),

            // Today's Quotas
            h("div", { class: "peek-section-card" },
              h("div", { class: "row spread", style: { marginBottom: "6px" } },
                h("span", { class: "pbf-eyebrow", text: "TODAY'S QUOTAS" }),
                h("span", { class: "small muted tabular", text: (d.quotas && d.quotas.billed_min_today || 0) + " min billed" })
              ),
              quotaMeter("Likes today", (d.quotas && d.quotas.likes_used) || 0, d.quotas && d.quotas.likes_limit),
              quotaMeter("Comments today", (d.quotas && d.quotas.comments_used) || 0, d.quotas && d.quotas.comments_limit)
            ),

            h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } },
              refreshBtn,
              GL.isAdmin() ? h("button", {
                type: "button", class: "btn sm",
                onclick: function (ev) {
                  GL.busy(ev.currentTarget, function () {
                    return GL.action("readiness", { labels: [ph.label], run: true }).then(function (r) {
                      if (!r.ok) { GL.toast(GL.explain(r.error, r), "bad"); return; }
                      GL.toast("Queued readiness check on " + ph.label + ".", "ok");
                      return loadPeek();
                    });
                  });
                }
              }, "Queue Check") : null,
              powerOffBtn
            )
          )
        );

        bodyHost.appendChild(screenCard);

        if (d.lease) {
          bodyHost.appendChild(h("div", { class: "banner warn", style: { marginTop: "4px" } },
            h("div", { class: "row spread", style: { width: "100%" } },
              h("span", null, h("b", { text: "Held open for CAPTCHA / Handoff verification" }), d.lease.claimed_by ? (" (@" + d.lease.claimed_by + ")") : ""),
              h("a", { class: "btn sm primary", href: "#/handoff", onclick: function () { closeDrawer(); } }, "Open Handoff")
            )
          ));
        }

        if (d.running_task) {
          bodyHost.appendChild(h("div", { class: "banner info", style: { marginTop: "4px" } },
            h("span", null, h("b", { text: "Running now: " }), d.running_task.task, d.running_task.value ? (" · " + d.running_task.value) : "")
          ));
        }

        // Recent Tasks on This Phone
        if ((d.recent_tasks || []).length) {
          bodyHost.appendChild(h("div", { class: "peek-section-card", style: { marginTop: "6px" } },
            h("div", { class: "row spread", style: { marginBottom: "8px" } },
              h("span", { class: "pbf-eyebrow", text: "RECENT ACTIVITY ON " + ph.label }),
              d.pending_count ? h("span", { class: "badge b-info", text: d.pending_count + " waiting" }) : null
            ),
            h("div", { style: { display: "grid", gap: "6px" } },
              d.recent_tasks.map(function (t) {
                return h("div", { class: "row spread well", style: { padding: "7px 11px" } },
                  h("div", { style: { minWidth: "0" } },
                    h("div", { class: "small", style: { fontWeight: "650", color: "var(--ink)" }, text: t.task }),
                    t.result ? h("div", { class: "small muted", text: t.result }) : null
                  ),
                  h("div", { class: "row", style: { gap: "6px" } },
                    GL.badge(t.status),
                    t.when ? h("span", { class: "small muted", text: GL.relTime(t.when) }) : null
                  )
                );
              })
            )
          ));
        }
      }).catch(function (e) {
        GL.clear(bodyHost).appendChild(GL.empty("Could not load " + lab, e.message));
      });
    }

    var drawer = h("div", { class: "copilot-drawer peek-drawer", onclick: function (e) { e.stopPropagation(); } },
      h("div", { class: "drawer-head" },
        h("div", { class: "row", style: { gap: "8px" } }, GL.icon(GL.ICONS.phone, 18), titleEl, stateHost),
        closeBtn
      ),
      bodyHost
    );
    var backdrop = h("div", { class: "copilot-drawer-backdrop", id: "device-peek-backdrop", onclick: function () { closeDrawer(); } }, drawer);
    document.body.appendChild(backdrop);
    closeDrawer = GL.bindDrawer(backdrop, drawer, "Device Peek " + lab, null, closeBtn);
    loadPeek();
  };

  // Global delegated click on any `.phone-tag` badge across all pages!
  function isRealPhoneLabel(txt) {
    var s = String(txt || "").trim();
    if (!s || s === "Phone" || s === "All phones" || s === "Target" || s === "New" || s === "cloud") return false;
    var known = (GL.lookups && GL.lookups.phones) || [];
    if (known.indexOf(s) >= 0) return true;
    return /^P\d{1,3}$/i.test(s);
  }

  document.addEventListener("click", function (ev) {
    var tag = ev.target && ev.target.closest ? ev.target.closest(".phone-tag") : null;
    if (!tag) return;
    if (tag.closest("#device-peek-backdrop")) return;
    var txt = (tag.textContent || "").trim();
    if (!isRealPhoneLabel(txt)) return;
    ev.preventDefault();
    ev.stopPropagation();
    GL.openDevicePeek(txt);
  });

  // ---- 2. Visual Proof Filmstrip & Full Client Audit Gallery ----------------------------------------------------------------
  UX.proofGalleryView = function (opts) {
    opts = opts || {};
    var isFilmstrip = opts.mode === "filmstrip";
    var scope = opts.defaultScope || "all";
    var kind = "all";
    var phone = "";
    var wrap = h("div", { class: isFilmstrip ? "card gap-top" : "proof-gallery-host" });
    var gridHost = h("div", { class: isFilmstrip ? "proof-filmstrip" : "proof-gallery-grid" });
    var countBadge = h("span", { class: "badge b-grey", text: "0 proofs" });

    function load() {
      var lim = isFilmstrip ? 14 : 48;
      var url = "/api/proofs?scope=" + encodeURIComponent(scope) +
                "&kind=" + encodeURIComponent(kind) +
                "&phone=" + encodeURIComponent(phone) +
                "&limit=" + lim;
      return GL.get(url).then(function (d) {
        var items = d.items || [];
        countBadge.textContent = (d.total || items.length) + ((d.total || items.length) === 1 ? " proof" : " proofs");
        GL.clear(gridHost);
        if (!items.length) {
          gridHost.appendChild(GL.empty(
            "No visual proofs in this filter yet",
            isFilmstrip
              ? "Completed likes, comments, trial signups, warmups, and readiness screenshots appear here automatically in phone bezels."
              : "Try switching from Today Only to All Time, or clear the category/phone filter above."
          ));
          return;
        }
        items.forEach(function (it, idx) {
          var card = h("div", { class: "proof-card" },
            UX.deviceFrame(it.url, it.title, {
              mini: true,
              clickable: true,
              onClick: function () { UX.openProofLightbox(items, idx); }
            }),
            h("div", { class: "proof-card-meta" },
              h("div", { class: "row spread", style: { gap: "4px" } },
                it.phone ? h("span", { class: "phone-tag", text: it.phone }) : h("span", { class: "badge b-grey", text: it.kind }),
                h("span", { class: "small muted", text: GL.relTime(it.timestamp) })
              ),
              h("strong", { class: "proof-card-title", title: it.title, text: it.title }),
              it.channel ? h("span", { class: "small muted", style: { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }, text: it.channel }) : null
            )
          );
          gridHost.appendChild(card);
        });
      }).catch(function (e) {
        GL.clear(gridHost).appendChild(GL.empty("Could not load Visual Proofs", e.message));
      });
    }

    var filterBar = h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } });
    function rebuildFilters() {
      GL.clear(filterBar);
      [["all", "All Time"], ["today", "Today"]].forEach(function (sc) {
        filterBar.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (scope === sc[0] ? " active" : ""),
          onclick: function () { scope = sc[0]; rebuildFilters(); load(); }
        }, sc[1]));
      });
      [
        ["all", "All Types"],
        ["engagement", "Likes & Comments"],
        ["trial", "Trials"],
        ["warmup", "Warmups"],
        ["handoff", "Handoff"],
        ["check", "Checks"]
      ].forEach(function (kd) {
        filterBar.appendChild(h("button", {
          type: "button",
          class: "filter-pill" + (kind === kd[0] ? " active" : ""),
          onclick: function () { kind = kd[0]; rebuildFilters(); load(); }
        }, kd[1]));
      });
      if (!isFilmstrip) {
        var phSel = h("select", {
          "aria-label": "Filter proofs by phone",
          style: { width: "auto", minWidth: "120px", minHeight: "32px", padding: "4px 10px", fontSize: "0.82rem" },
          onchange: function () { phone = phSel.value; load(); }
        },
          h("option", { value: "", selected: !phone, text: "All Phones" }),
          ((GL.lookups && GL.lookups.phones) || []).map(function (p) {
            return h("option", { value: p, selected: p === phone, text: p });
          })
        );
        filterBar.appendChild(phSel);
      }
    }
    rebuildFilters();

    if (isFilmstrip) {
      wrap.append(
        h("div", { class: "row spread", style: { marginBottom: "10px", gap: "10px", flexWrap: "wrap" } },
          h("div", { class: "row", style: { gap: "8px" } },
            h("h2", { text: "Visual Proof Filmstrip" }),
            countBadge
          ),
          h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } },
            filterBar,
            h("button", {
              type: "button", class: "btn sm",
              onclick: function () {
                if (GL.isAdmin()) location.hash = "#/reports";
                else UX.openProofGalleryDrawer();
              }
            }, "Full Gallery")
          )
        ),
        gridHost
      );
    } else {
      wrap.append(
        h("div", { class: "row spread", style: { marginBottom: "12px", gap: "10px", flexWrap: "wrap" } },
          filterBar,
          h("div", { class: "row", style: { gap: "8px" } },
            countBadge,
            h("button", { type: "button", class: "btn sm", onclick: load }, GL.icon(GL.ICONS.refresh, 13), "Refresh")
          )
        ),
        gridHost
      );
    }

    load();
    return { el: wrap, reload: load };
  };

  UX.openProofGalleryDrawer = function () {
    var existing = document.getElementById("proof-gallery-drawer-backdrop");
    if (existing) existing.remove();
    var closeFn = function () {};
    var closeBtn = h("button", { type: "button", class: "seto-round-btn", "aria-label": "Close gallery", onclick: function () { closeFn(); } }, GL.icon(GL.ICONS.close, 15));
    var gal = UX.proofGalleryView({ mode: "gallery" });
    var drawer = h("div", { class: "copilot-drawer", style: { width: "min(860px, 95vw)" }, onclick: function (e) { e.stopPropagation(); } },
      h("div", { class: "drawer-head" },
        h("div", { class: "row", style: { gap: "8px" } }, GL.icon(GL.ICONS.phone, 18), h("strong", { text: "Visual Proof Audit Gallery" })),
        closeBtn
      ),
      h("div", { class: "seto-scroll", style: { padding: "14px 18px" } }, gal.el)
    );
    var backdrop = h("div", { class: "copilot-drawer-backdrop", id: "proof-gallery-drawer-backdrop", onclick: function () { closeFn(); } }, drawer);
    document.body.appendChild(backdrop);
    closeFn = GL.bindDrawer(backdrop, drawer, "Visual Proof Audit Gallery", null, closeBtn);
  };

  // ---- 3. 24-Hour Fleet Schedule & Stagger Timeline Strip (`routine` & `warmup`) --------------------------------------------
  UX.scheduleTimelineCard = function (mode) {
    var zoomMode = "window"; // "window" | "24h"
    var card = h("div", { class: "card tl-card", style: { marginBottom: "14px" } });
    var bodyHost = h("div");
    var metaRow = h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } });

    var winBtn = h("button", { type: "button", class: "theme-seg-btn active" }, "Active Window");
    var dayBtn = h("button", { type: "button", class: "theme-seg-btn" }, "Full 24h");
    var zoomSeg = h("div", { class: "theme-seg" }, winBtn, dayBtn);
    var lastData = null;

    function renderData(d) {
      lastData = d;
      winBtn.classList.toggle("active", zoomMode === "window");
      dayBtn.classList.toggle("active", zoomMode === "24h");
      GL.clear(metaRow);
      if (d.run_time) metaRow.appendChild(h("span", { class: "badge b-teal", text: "Start " + d.run_time }));
      metaRow.appendChild(h("span", { class: "badge b-info", text: "Wave cap: " + d.max_parallel + " concurrent" }));
      metaRow.appendChild(h("span", { class: "badge b-grey", text: "Stagger: " + (d.stagger_s >= 60 ? (Math.round(d.stagger_s / 6) / 10 + "m") : (d.stagger_s + "s")) }));
      metaRow.appendChild(h("span", { class: "small muted", text: d.timezone || "UTC" }));

      GL.clear(bodyHost);
      var lanes = d.lanes || [];
      if (!lanes.length) {
        bodyHost.appendChild(h("div", { class: "small muted", style: { padding: "10px 2px 2px" }, text: mode === "warmup" ? "Sync and enable phones below to preview their staggered boot windows across the day." : "Enable routine steps below to visualize per-phone boot windows and wave concurrency." }));
        return;
      }

      var rStart = zoomMode === "24h" ? 0 : (d.window ? d.window[0] : 0);
      var rEnd = zoomMode === "24h" ? 1440 : (d.window ? d.window[1] : 1440);
      var span = Math.max(60, rEnd - rStart);

      function pct(m) {
        return Math.max(0, Math.min(100, ((m - rStart) / span) * 100));
      }

      // Ruler ticks
      var stepMin = span <= 240 ? 30 : (span <= 600 ? 60 : 180);
      var firstTick = Math.ceil(rStart / stepMin) * stepMin;
      var rulerTrack = h("div", { class: "tl-ruler-track" });
      for (var tm = firstTick; tm <= rEnd; tm += stepMin) {
        rulerTrack.appendChild(h("span", {
          class: "tl-tick",
          style: { left: pct(tm).toFixed(2) + "%" },
          text: fmtHM(tm)
        }));
      }

      var rowsBox = h("div", { class: "tl-lanes" });
      lanes.slice(0, 16).forEach(function (ln) {
        var leftP = pct(ln.start_min);
        var rightP = pct(ln.end_min);
        var widthP = Math.max(2.5, rightP - leftP);
        var actualW = Math.min(100 - leftP, widthP);
        var summaryTxt = fmtHM(ln.start_min) + " · " + ln.label;
        var isNarrowBar = actualW < 22;
        var bar = h("div", {
          class: "tl-bar state-" + (ln.state || "projected"),
          style: { left: leftP.toFixed(2) + "%", width: actualW.toFixed(2) + "%" },
          title: ln.phone + ": " + fmtHM(ln.start_min) + " to " + fmtHM(ln.end_min) + " (" + ln.label + ")"
        }, !isNarrowBar ? h("span", { class: "tl-bar-text", text: summaryTxt }) : null);

        var track = h("div", { class: "tl-track" }, bar);
        if (isNarrowBar) {
          var sideLeft = leftP + actualW + 1.2;
          track.appendChild(h("span", {
            class: "tl-side-caption",
            style: sideLeft < 78 ? { left: sideLeft.toFixed(2) + "%" } : { right: (100 - leftP + 1.2).toFixed(2) + "%" },
            text: summaryTxt
          }));
        }
        if (d.now_min >= rStart && d.now_min <= rEnd) {
          track.appendChild(h("span", { class: "tl-now-line", style: { left: pct(d.now_min).toFixed(2) + "%" }, title: "Current time " + fmtHM(d.now_min) }));
        }
        if (d.run_time_min !== null && d.run_time_min !== undefined && d.run_time_min >= rStart && d.run_time_min <= rEnd) {
          track.appendChild(h("span", { class: "tl-start-line", style: { left: pct(d.run_time_min).toFixed(2) + "%" }, title: "Daily start " + fmtHM(d.run_time_min) }));
        }

        rowsBox.appendChild(h("div", { class: "tl-row" },
          h("div", { class: "tl-label-col" },
            h("span", { class: "phone-tag", text: ln.phone }),
            ln.wave ? h("span", { class: "small muted", text: "W" + ln.wave }) : null
          ),
          track
        ));
      });
      if (lanes.length > 16) {
        rowsBox.appendChild(h("div", { class: "small muted", style: { paddingTop: "4px" }, text: "+ " + (lanes.length - 16) + " additional phone lane(s)" }));
      }

      bodyHost.append(
        h("div", { class: "tl-ruler-row" },
          h("span", { class: "small muted", text: "Phone" }),
          rulerTrack
        ),
        rowsBox,
        h("div", { class: "tl-legend row", style: { gap: "12px", marginTop: "10px", flexWrap: "wrap" } },
          h("span", { class: "small muted row", style: { gap: "5px" } }, h("i", { class: "tl-dot projected" }), "Scheduled / Projected"),
          h("span", { class: "small muted row", style: { gap: "5px" } }, h("i", { class: "tl-dot running" }), "Running / Active"),
          h("span", { class: "small muted row", style: { gap: "5px" } }, h("i", { class: "tl-dot done" }), "Completed Today"),
          h("span", { class: "small muted row", style: { gap: "5px" } }, h("i", { class: "tl-now-swatch" }), "Now (" + fmtHM(d.now_min) + ")")
        )
      );
    }

    function refresh() {
      return GL.get("/api/schedule_timeline?mode=" + encodeURIComponent(mode || "routine")).then(renderData).catch(function () {});
    }

    winBtn.onclick = function () { zoomMode = "window"; if (lastData) renderData(lastData); };
    dayBtn.onclick = function () { zoomMode = "24h"; if (lastData) renderData(lastData); };

    card.append(
      h("div", { class: "row spread", style: { gap: "10px", flexWrap: "wrap", marginBottom: "8px" } },
        h("div", { class: "row", style: { gap: "10px", flexWrap: "wrap" } },
          h("h2", { text: mode === "warmup" ? "24h Warmup Boot & Stagger Timeline" : "24h Fleet Schedule & Wave Timeline" }),
          metaRow
        ),
        h("div", { class: "row", style: { gap: "6px" } },
          zoomSeg,
          h("button", { type: "button", class: "btn sm", onclick: refresh, title: "Recalculate timeline" }, GL.icon(GL.ICONS.refresh, 13))
        )
      ),
      bodyHost
    );

    refresh();
    return { el: card, refresh: refresh };
  };

  // ---- 4. Pre-Flight Cost & Guardrail Impact Pill ---------------------------------------------------------------------------
  UX.preflightPill = function (getPayloadFn) {
    var pill = h("div", { class: "preflight-pill", "aria-live": "polite" },
      h("span", { class: "pf-dot" }),
      h("span", { class: "pf-text", text: "Checking remaining minutes and daily limits..." })
    );
    var reqSeq = 0;

    var refresh = GL.debounce(function () {
      var payload;
      try { payload = getPayloadFn() || {}; } catch (e) { payload = {}; }
      reqSeq += 1;
      var mySeq = reqSeq;
      GL.action("preflight", payload).then(function (d) {
        if (mySeq !== reqSeq || !d || !d.ok) return;
        var conflicts = d.conflicts || [];
        var b = d.budget || {};
        var parts = [
          "Boots " + d.phones_count + (d.phones_count === 1 ? " phone" : " phones"),
          "~" + d.est_minutes + " min est."
        ];
        if (b.limit_min !== null && b.limit_min !== undefined) {
          parts.push("leaves " + b.remaining_after_min + " / " + b.limit_min + " min today");
        }
        if (conflicts.length) {
          parts.push(conflicts.length + (conflicts.length === 1 ? " guardrail warning: " : " warnings: ") + conflicts[0]);
          pill.className = "preflight-pill warn";
        } else {
          parts.push("0 cap conflicts");
          pill.className = "preflight-pill ok";
        }
        pill.title = conflicts.length ? conflicts.join(" · ") : "Safe to launch within today's phone-minute budget and account-safety caps.";
        pill.querySelector(".pf-text").textContent = parts.join(" · ");
      }).catch(function () {});
    }, 180);

    refresh();
    return { el: pill, refresh: refresh };
  };

  // ---- 5. Floating Multi-Select Bulk Action Dock ----------------------------------------------------------------------------
  UX.createBulkDock = function (opts) {
    opts = opts || {};
    var dockEl = h("div", { class: "bulk-float-dock hidden", role: "region", "aria-label": "Bulk selection actions" });
    document.body.appendChild(dockEl);

    function sync(selectedIdsList) {
      var ids = (selectedIdsList || []).filter(Boolean);
      if (!ids.length) {
        dockEl.classList.add("hidden");
        GL.clear(dockEl);
        return;
      }
      dockEl.classList.remove("hidden");
      GL.clear(dockEl);
      var noun = ids.length === 1 ? (opts.singular || "item") : (opts.plural || "items");
      dockEl.appendChild(h("span", { class: "bulk-dock-count", text: ids.length + " " + noun + " selected" }));

      var actsWrap = h("div", { class: "bulk-dock-actions" });
      (opts.actions || []).forEach(function (act) {
        if (act.adminOnly && !GL.isAdmin()) return;
        actsWrap.appendChild(h("button", {
          type: "button",
          class: "bulk-dock-btn" + (act.danger ? " danger" : "") + (act.primary ? " primary" : ""),
          onclick: function (ev) {
            GL.busy(ev.currentTarget, function () {
              return Promise.resolve(act.run(ids));
            }).catch(function (e) { GL.toast(e.message || String(e), "bad"); });
          }
        }, act.label));
      });
      dockEl.appendChild(actsWrap);

      dockEl.appendChild(h("button", {
        type: "button",
        class: "bulk-dock-clear",
        title: "Clear selection",
        onclick: function () { if (typeof opts.onClear === "function") opts.onClear(); }
      }, "Clear"));
    }

    function destroy() {
      if (dockEl.parentNode) dockEl.remove();
    }

    return { sync: sync, destroy: destroy, el: dockEl };
  };

  // ---- 6. Kanban Stage Swimlanes Board Builder (`videos` & `trials`) --------------------------------------------------------
  UX.renderSwimlanes = function (columns) {
    var board = h("div", { class: "swimlane-board" });
    columns.forEach(function (col) {
      var items = col.items || [];
      var body = h("div", { class: "swimlane-col-body" });
      if (typeof col.onDropItem === "function") {
        body.addEventListener("dragover", function (ev) {
          ev.preventDefault();
          body.classList.add("drop-over");
        });
        body.addEventListener("dragleave", function () {
          body.classList.remove("drop-over");
        });
        body.addEventListener("drop", function (ev) {
          ev.preventDefault();
          body.classList.remove("drop-over");
          var rawId = ev.dataTransfer ? ev.dataTransfer.getData("text/plain") : "";
          if (rawId) col.onDropItem(rawId);
        });
      }
      if (!items.length) {
        body.appendChild(h("div", { class: "swimlane-empty", text: col.emptyText || "No items in this stage" }));
      } else {
        items.forEach(function (cardNode) { body.appendChild(cardNode); });
      }
      board.appendChild(h("section", { class: "swimlane-col tone-" + (col.tone || "neutral") },
        h("div", { class: "swimlane-col-head" },
          h("div", { class: "row", style: { gap: "7px" } },
            h("span", { class: "swimlane-dot tone-" + (col.tone || "neutral") }),
            h("strong", { text: col.title })
          ),
          h("span", { class: "badge b-grey tabular", text: String(items.length) })
        ),
        body
      ));
    });
    return board;
  };
})();
