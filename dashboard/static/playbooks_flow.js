/* Playbooks Node Workflow Studio (#/playbooks):
 * Interactive n8n-style visual node canvas + docked node inspector + searchable task palette + step-list fallback.
 * 100% compatible with the existing SQLite `playbooks` table schema and `/api/table/playbooks` endpoints.
 * Zero innerHTML, strict CSP compliance, Light & Dark borderless tonal surfaces.
 */
(function () {
  "use strict";
  var h = GL.h;
  var SVG_NS = "http://www.w3.org/2000/svg";
  var LAYOUT_KEY = "gl_pb_layout_v1";

  var NODE_W = 244;
  var NODE_H = 132;
  var TRIG_W = 224;
  var TRIG_H = 116;
  var GHOST_W = 160;
  var GHOST_H = 72;
  var START_X = 52;
  var START_Y = 82;
  var GRID_COLS = 3;
  var COL_GAP_X = 296;
  var ROW_GAP_Y = 192;

  function svgEl(tag, attrs) {
    var el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (attrs[k] !== null && attrs[k] !== undefined) el.setAttribute(k, String(attrs[k]));
      });
    }
    return el;
  }

  function loadLayouts() {
    try {
      var raw = localStorage.getItem(LAYOUT_KEY);
      return raw ? (JSON.parse(raw) || {}) : {};
    } catch (e) {
      return {};
    }
  }

  function saveLayouts(map) {
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(map || {})); } catch (e) {}
  }

  function categoryTone(cat, taskName) {
    var c = String(cat || "").toLowerCase();
    var t = String(taskName || "").toLowerCase();
    if (c.indexOf("watch") >= 0 || c.indexOf("browse") >= 0 || t.indexOf("watch") >= 0 || t.indexOf("shorts") >= 0) {
      return { key: "watch", label: cat || "Watch & browse", icon: "play" };
    }
    if (c.indexOf("engage") >= 0 || t.indexOf("like") >= 0 || t.indexOf("comment") >= 0 || t.indexOf("subscribe") >= 0) {
      return { key: "engage", label: cat || "Engagement", icon: "flame" };
    }
    if (c.indexOf("account") >= 0 || t.indexOf("channel") >= 0 || t.indexOf("account") >= 0 || t.indexOf("sign") >= 0) {
      return { key: "account", label: cat || "Account", icon: "users" };
    }
    if (c.indexOf("app") >= 0 || c.indexOf("nav") >= 0 || t.indexOf("open") >= 0 || t.indexOf("home") >= 0 || t.indexOf("url") >= 0) {
      return { key: "nav", label: cat || "Apps & nav", icon: "phone" };
    }
    if (c.indexOf("trial") >= 0 || c.indexOf("qa") >= 0 || t.indexOf("trial") >= 0 || t.indexOf("affiliate") >= 0) {
      return { key: "qa", label: cat || "Trial & QA", icon: "target" };
    }
    return { key: "check", label: cat || "Checks & utility", icon: "clock" };
  }

  function fmtSeconds(sec) {
    var n = Math.round(Number(sec || 0));
    if (!isFinite(n) || n <= 0) return "0s";
    if (n < 60) return n + "s";
    var m = Math.floor(n / 60);
    var r = n % 60;
    return r ? (m + "m " + r + "s") : (m + "m");
  }

  function estimateStepSec(step, libMap) {
    var raw = String(step.duration_s || "").trim();
    if (raw && !isNaN(Number(raw)) && Number(raw) > 0) return Number(raw);
    var lib = libMap[String(step.task || "").trim()];
    if (lib && lib.params_template) {
      var m = String(lib.params_template).match(/"(?:seconds|duration|watch_seconds)"\s*:\s*(\d+)/);
      if (m) return Number(m[1]);
    }
    return step.task ? 15 : 0;
  }

  function clipStr(s, max) {
    var v = String(s || "").trim();
    if (!v) return "";
    return v.length > max ? (v.slice(0, max - 1) + "…") : v;
  }

  var STARTER_TEMPLATES = [
    {
      name: "Warm Watch + Shorts Session",
      desc: "Opens YouTube, browses the Shorts stream (~2 min), pauses naturally, and exits Home.",
      steps: [
        { task: "Open YouTube", fallback: "open youtube", value: "", duration_s: "", note: "Launch app cold" },
        { task: "Browse YouTube Shorts (~2 min)", fallback: "shorts", value: "", duration_s: "", note: "Swipe Shorts stream" },
        { task: "Wait", fallback: "wait", value: "", duration_s: "15", note: "Natural settle pause" },
        { task: "Press Home", fallback: "home", value: "", duration_s: "", note: "Return to launcher" }
      ]
    },
    {
      name: "Channel Switch + Target Watch",
      desc: "Switches/verifies persona channel, watches caller video URL, captures proof, and closes.",
      steps: [
        { task: "Switch YouTube account", fallback: "account", value: "", duration_s: "", note: "Select persona channel" },
        { task: "Watch YouTube video", fallback: "watch", value: "", duration_s: "150", note: "Inherits URL from Routine / 1-Click" },
        { task: "Take screenshot", fallback: "screenshot", value: "", duration_s: "", note: "Save watch proof" },
        { task: "Close YouTube", fallback: "close youtube", value: "", duration_s: "", note: "Exit cleanly" }
      ]
    },
    {
      name: "Quick Readiness & Screen Check",
      desc: "Runs readiness checklist, opens YouTube feed, waits 10s, and saves a proof screenshot.",
      steps: [
        { task: "Check phone is ready", fallback: "ready", value: "", duration_s: "", note: "Verify account & keyboard" },
        { task: "Open YouTube", fallback: "open youtube", value: "", duration_s: "", note: "Check app launch" },
        { task: "Wait", fallback: "wait", value: "", duration_s: "10", note: "Allow feed load" },
        { task: "Take screenshot", fallback: "screenshot", value: "", duration_s: "", note: "Capture visual proof" }
      ]
    }
  ];

  GL.pages.playbooks = function (box) {
    var URL = "/api/table/playbooks";
    var rows = [];
    var libRows = [];
    var libMap = {};
    var layouts = loadLayouts();

    var viewMode = "canvas"; // "canvas" | "list"
    var activeBookName = "";
    var selectedKind = "trigger"; // "trigger" | "step" | "palette"
    var selectedStepId = null;
    var paletteInsertIndex = null; // 0..steps.length (0 = before head, k = after step k-1)
    var paletteSearch = "";
    var paletteCat = "All";
    var railFilter = "";
    var railOpen = false; // narrow screens: is the full workflow list unfolded under the compact bar?

    var panX = 28;
    var panY = 36;
    var zoom = 1;
    var isDraggingCanvas = false;
    var isDraggingNode = false;
    var spaceHeld = false;

    var hostWrap = h("div", { class: "pbf-page-host" });
    var modeCanvasBtn = h("button", { type: "button", class: "theme-seg-btn active" }, GL.icon(GL.ICONS.layers, 14), "Flow Canvas");
    var modeListBtn = h("button", { type: "button", class: "theme-seg-btn" }, GL.icon(GL.ICONS.list, 14), "Step List");
    var modeToggle = h("div", { class: "theme-seg", role: "group", "aria-label": "Playbook editor view" }, modeCanvasBtn, modeListBtn);

    // Persistent canvas DOM references so pan/zoom/drag stay 60fps without rebuilding DOM
    var viewportEl = null;
    var worldEl = null;
    var wiresSvg = null;
    var wireBtnsLayer = null;
    var zoomLabelEl = null;
    var nodeDomById = {};
    var trigDom = null;
    var ghostDom = null;

    function refreshLookups() { return GL.loadLookups().catch(function () {}); }
    function fail(e) { GL.toast((e && e.message) ? e.message : String(e), "bad"); }
    function seq(fns) { return fns.reduce(function (p, f) { return p.then(f); }, Promise.resolve()); }

    function parseBooks() {
      var out = [], cur = null;
      rows.forEach(function (r) {
        var pb = String(r.playbook || "").trim();
        if (pb) {
          cur = { name: pb, head: r, steps: [r] };
          out.push(cur);
        } else {
          if (!cur) {
            cur = { name: "(Untitled)", head: r, steps: [] };
            out.push(cur);
          }
          cur.steps.push(r);
        }
      });
      return out;
    }

    function currentBook(books) {
      books = books || parseBooks();
      if (!books.length) return null;
      var found = books.filter(function (b) { return b.name === activeBookName; })[0];
      if (found) return found;
      activeBookName = books[0].name;
      return books[0];
    }

    function bookLayout(bookName) {
      if (!layouts[bookName]) layouts[bookName] = { nodes: {} };
      if (!layouts[bookName].nodes) layouts[bookName].nodes = {};
      return layouts[bookName];
    }

    function slotPos(slotIndex) {
      var col = slotIndex % GRID_COLS;
      var row = Math.floor(slotIndex / GRID_COLS);
      return {
        x: START_X + col * COL_GAP_X,
        y: START_Y + row * ROW_GAP_Y
      };
    }

    function defaultStepPos(idx) {
      // Slot 0 is Trigger; steps occupy slots 1..N across clean 3-node rows
      var p = slotPos(idx + 1);
      return { x: p.x, y: p.y - 4 };
    }

    function getStepPos(bookName, step, idx) {
      var bl = bookLayout(bookName);
      var saved = bl.nodes[String(step.id)];
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        return { x: saved.x, y: saved.y };
      }
      return defaultStepPos(idx);
    }

    function getTrigPos(bookName) {
      var bl = bookLayout(bookName);
      var saved = bl.nodes.__trigger;
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        return { x: saved.x, y: saved.y };
      }
      return { x: START_X, y: START_Y };
    }

    function getGhostPos(book) {
      if (!book || !book.steps.length) {
        var tp = getTrigPos(book ? book.name : "");
        return { x: tp.x + TRIG_W + 72, y: tp.y + 22 };
      }
      var lastIdx = book.steps.length - 1;
      var lastStep = book.steps[lastIdx];
      var bl = bookLayout(book.name);
      if (bl.nodes[String(lastStep.id)]) {
        var lp = getStepPos(book.name, lastStep, lastIdx);
        return { x: lp.x + NODE_W + 64, y: lp.y + 26 };
      }
      var sp = slotPos(book.steps.length + 1);
      return { x: sp.x, y: sp.y + 22 };
    }

    function setNodePos(bookName, key, x, y) {
      var bl = bookLayout(bookName);
      bl.nodes[String(key)] = { x: Math.round(x), y: Math.round(y) };
      saveLayouts(layouts);
    }

    function resetBookLayout(bookName) {
      if (layouts[bookName]) {
        layouts[bookName].nodes = {};
        saveLayouts(layouts);
      }
    }

    function syncCameraTransform() {
      if (!worldEl || !viewportEl) return;
      worldEl.style.transform = "translate3d(" + panX.toFixed(1) + "px," + panY.toFixed(1) + "px,0) scale(" + zoom.toFixed(3) + ")";
      var gridStep = Math.max(12, 24 * zoom);
      viewportEl.style.backgroundSize = gridStep.toFixed(1) + "px " + gridStep.toFixed(1) + "px";
      viewportEl.style.backgroundPosition = (panX % gridStep).toFixed(1) + "px " + (panY % gridStep).toFixed(1) + "px";
      if (zoomLabelEl) zoomLabelEl.textContent = Math.round(zoom * 100) + "%";
    }

    function fitCanvasToBook(book) {
      if (!viewportEl || !book) return;
      var rect = viewportEl.getBoundingClientRect();
      var vw = Math.max(360, rect.width || 760);
      var vh = Math.max(340, rect.height || 520);

      var tp = getTrigPos(book.name);
      var minX = tp.x - 28, minY = tp.y, maxX = tp.x + TRIG_W + 26, maxY = tp.y + TRIG_H;
      book.steps.forEach(function (s, idx) {
        var p = getStepPos(book.name, s, idx);
        if (p.x - 32 < minX) minX = p.x - 32;
        if (p.y < minY) minY = p.y;
        if (p.x + NODE_W + 30 > maxX) maxX = p.x + NODE_W + 30;
        if (p.y + NODE_H > maxY) maxY = p.y + NODE_H;
      });
      var gp = getGhostPos(book);
      if (gp.x - 32 < minX) minX = gp.x - 32;
      if (gp.x + GHOST_W + 20 > maxX) maxX = gp.x + GHOST_W + 20;
      if (gp.y + GHOST_H > maxY) maxY = gp.y + GHOST_H;

      var topChrome = 68;
      var botChrome = 54;
      var sidePad = 24;
      var availW = Math.max(240, vw - sidePad * 2);
      var availH = Math.max(180, vh - topChrome - botChrome);
      var boxW = Math.max(260, maxX - minX);
      var boxH = Math.max(140, maxY - minY);
      var targetZ = Math.min(1.04, Math.max(0.32, Math.min(availW / boxW, availH / boxH)));
      zoom = targetZ;
      panX = sidePad + (availW - boxW * zoom) / 2 - minX * zoom;
      panY = topChrome + (availH - boxH * zoom) / 2 - minY * zoom;
      syncCameraTransform();
    }

    function setZoomAt(newZoom, clientX, clientY) {
      if (!viewportEl) return;
      var clamped = Math.min(1.65, Math.max(0.45, newZoom));
      var rect = viewportEl.getBoundingClientRect();
      var cx = (clientX !== undefined ? clientX - rect.left : rect.width / 2);
      var cy = (clientY !== undefined ? clientY - rect.top : rect.height / 2);
      var wx = (cx - panX) / zoom;
      var wy = (cy - panY) / zoom;
      zoom = clamped;
      panX = cx - wx * zoom;
      panY = cy - wy * zoom;
      syncCameraTransform();
    }

    // ---- Data Mutations (100% SQLite playbooks schema preserving) ------------------------------------------------------------
    function reload(opts) {
      opts = opts || {};
      return Promise.all([
        GL.get(URL),
        libRows.length && !opts.reloadLib ? Promise.resolve({ rows: libRows }) : GL.get("/api/table/library")
      ]).then(function (res) {
        rows = (res[0] && res[0].rows) || [];
        libRows = (res[1] && res[1].rows) || [];
        libMap = {};
        libRows.forEach(function (lr) {
          var nm = String(lr.name || "").trim();
          if (nm) libMap[nm] = lr;
        });
        var books = parseBooks();
        var book = currentBook(books);
        if (selectedKind === "step" && book) {
          var stillExists = book.steps.some(function (s) { return s.id === selectedStepId; });
          if (!stillExists) {
            selectedKind = book.steps.length ? "step" : "trigger";
            selectedStepId = book.steps.length ? book.steps[0].id : null;
          }
        }
        render();
        if (opts.fit && book && viewMode === "canvas") {
          setTimeout(function () { fitCanvasToBook(book); }, 20);
        }
        return refreshLookups();
      }).catch(function (e) {
        GL.clear(hostWrap).appendChild(GL.empty("Could not load Playbooks", e.message || String(e)));
      });
    }

    function updateStepField(step, field, val, statusNode) {
      var prev = step[field] === null || step[field] === undefined ? "" : String(step[field]);
      var next = String(val === null || val === undefined ? "" : val);
      if (prev === next) return Promise.resolve();
      if (statusNode) statusNode.textContent = "Saving...";
      var body = {};
      body[field] = next;
      return GL.api("PUT", URL + "/" + step.id, body).then(function () {
        step[field] = next;
        if (statusNode) {
          statusNode.textContent = "Saved";
          setTimeout(function () { if (statusNode.textContent === "Saved") statusNode.textContent = ""; }, 1400);
        }
        if (field === "playbook") {
          var oldName = activeBookName;
          activeBookName = next;
          if (oldName && oldName !== next && layouts[oldName]) {
            layouts[next] = layouts[oldName];
            delete layouts[oldName];
            saveLayouts(layouts);
          }
          refreshLookups();
        }
        render();
      }).catch(function (e) {
        if (statusNode) statusNode.textContent = "Error";
        fail(e);
      });
    }

    function insertStepAt(book, insertIdx, taskName) {
      var chosen = String(taskName || "").trim();
      var steps = book.steps;
      if (!steps.length) {
        return GL.api("POST", URL, { playbook: book.name, task: chosen, value: "", duration_s: "", note: "" }).then(function (d) {
          selectedKind = "step";
          selectedStepId = d.id;
          return reload({ fit: true });
        }).catch(fail);
      }
      // Re-index any un-dragged grid nodes cleanly; only shift custom positions when user explicitly moved nodes
      var bl = bookLayout(book.name);
      if (insertIdx <= 0) {
        // Insert before Step 01: create row right after head, then swap content fields so head row keeps `playbook = book.name`!
        var head = book.head || steps[0];
        var newId = null;
        return GL.api("POST", URL, {
          after: head.id, playbook: "", task: chosen, value: "", duration_s: "", note: ""
        }).then(function (d) {
          newId = d.id;
          return GL.api("POST", URL + "/swap", {
            a: head.id, b: newId, fields: ["task", "value", "duration_s", "note"]
          });
        }).then(function () {
          if (bl.nodes[String(head.id)]) {
            bl.nodes[String(newId)] = { x: bl.nodes[String(head.id)].x, y: bl.nodes[String(head.id)].y };
            delete bl.nodes[String(head.id)];
            saveLayouts(layouts);
          }
          selectedKind = "step";
          selectedStepId = head.id;
          return reload({ fit: Object.keys(bl.nodes).length === 0 });
        }).catch(fail);
      }
      var anchor = steps[Math.min(steps.length - 1, insertIdx - 1)];
      return GL.api("POST", URL, {
        after: anchor.id, playbook: "", task: chosen, value: "", duration_s: "", note: ""
      }).then(function (d) {
        selectedKind = "step";
        selectedStepId = d.id;
        return reload({ fit: Object.keys(bl.nodes).length === 0 });
      }).catch(fail);
    }

    function duplicateStep(book, step, idx) {
      var bl = bookLayout(book.name);
      var pos = getStepPos(book.name, step, idx);
      return GL.api("POST", URL, {
        after: step.id,
        playbook: "",
        task: step.task || "",
        value: step.value || "",
        duration_s: step.duration_s || "",
        note: step.note || ""
      }).then(function (d) {
        if (Object.keys(bl.nodes).length > 0) {
          bl.nodes[String(d.id)] = { x: pos.x + 44, y: pos.y + 44 };
          saveLayouts(layouts);
        }
        selectedKind = "step";
        selectedStepId = d.id;
        GL.toast("Duplicated step.", "ok", 1800);
        return reload();
      }).catch(fail);
    }

    function swapSteps(book, a, b) {
      var bl = bookLayout(book.name);
      var ka = String(a.id), kb = String(b.id);
      if (bl.nodes[ka] || bl.nodes[kb]) {
        var idxA = book.steps.indexOf(a), idxB = book.steps.indexOf(b);
        var pa = getStepPos(book.name, a, idxA);
        var pb = getStepPos(book.name, b, idxB);
        bl.nodes[ka] = pa;
        bl.nodes[kb] = pb;
        saveLayouts(layouts);
      }
      return GL.api("POST", URL + "/swap", {
        a: a.id, b: b.id, fields: ["task", "value", "duration_s", "note"]
      }).then(function () {
        if (selectedStepId === a.id) selectedStepId = b.id;
        else if (selectedStepId === b.id) selectedStepId = a.id;
        return reload();
      }).catch(fail);
    }

    function deleteStep(book, step) {
      if (book.steps.length <= 1) {
        return GL.confirm({
          title: "Remove last step in \"" + book.name + "\"?",
          text: "This is the only step in the playbook. Deleting it will delete the playbook itself.",
          okText: "Delete Playbook",
          danger: true
        }).then(function (yes) {
          if (!yes) return;
          return GL.api("DELETE", URL + "/" + step.id).then(function () {
            selectedKind = "trigger";
            selectedStepId = null;
            return reload({ fit: true });
          });
        }).catch(fail);
      }
      return GL.confirm({
        title: "Delete step \"" + (step.task || "Untitled step") + "\"?",
        text: "Downstream steps will automatically connect together.",
        okText: "Delete Step",
        danger: true
      }).then(function (yes) {
        if (!yes) return;
        var next = book.steps[1];
        var p = Promise.resolve();
        if (step === book.head && next) {
          p = GL.api("PUT", URL + "/" + next.id, { playbook: book.name });
        }
        return p.then(function () {
          return GL.api("DELETE", URL + "/" + step.id);
        }).then(function () {
          var bl = bookLayout(book.name);
          delete bl.nodes[String(step.id)];
          saveLayouts(layouts);
          if (selectedStepId === step.id) {
            selectedKind = "trigger";
            selectedStepId = null;
          }
          return reload();
        });
      }).catch(fail);
    }

    function createNewPlaybook(defaultTasks) {
      var defaultTask = (libRows[0] && libRows[0].name) || "Open YouTube";
      return GL.ask({
        title: "Create New Playbook",
        text: "Give this workflow a clear, reusable name (you can trigger it from Daily Routine or 1-Click Tasks).",
        label: "Playbook name",
        okText: "Create Workflow"
      }).then(function (name) {
        var clean = String(name || "").trim();
        if (!clean) return;
        var books = parseBooks();
        if (books.some(function (b) { return b.name.toLowerCase() === clean.toLowerCase(); })) {
          GL.toast("A playbook named \"" + clean + "\" already exists.", "bad");
          return;
        }
        var seed = (defaultTasks && defaultTasks.length) ? defaultTasks : [{ task: defaultTask, value: "", duration_s: "", note: "" }];
        var lastId = null;
        var firstId = null;
        return seq(seed.map(function (st, idx) {
          return function () {
            var body = {
              playbook: idx === 0 ? clean : "",
              task: st.task || "",
              value: st.value || "",
              duration_s: st.duration_s || "",
              note: st.note || ""
            };
            if (lastId) body.after = lastId;
            return GL.api("POST", URL, body).then(function (d) {
              lastId = d.id;
              if (idx === 0) firstId = d.id;
            });
          };
        })).then(function () {
          activeBookName = clean;
          selectedKind = "step";
          selectedStepId = firstId;
          GL.toast("Created playbook \"" + clean + "\".", "ok");
          return reload({ fit: true });
        });
      }).catch(fail);
    }

    function resolveTemplateTaskName(st) {
      if (st.task && libMap[st.task]) return st.task;
      var fb = String(st.fallback || st.task || "").toLowerCase();
      if (fb) {
        for (var i = 0; i < libRows.length; i++) {
          var nm = String(libRows[i].name || "");
          if (nm.toLowerCase().indexOf(fb) >= 0) return nm;
        }
      }
      return (libRows[0] && libRows[0].name) || st.task || "";
    }

    function applyStarterTemplate(tpl) {
      var books = parseBooks();
      var baseName = tpl.name;
      var candidate = baseName;
      var suffix = 2;
      while (books.some(function (b) { return b.name.toLowerCase() === candidate.toLowerCase(); })) {
        candidate = baseName + " " + suffix;
        suffix++;
      }
      var steps = (tpl.steps || []).map(function (st) {
        return {
          task: resolveTemplateTaskName(st),
          value: st.value || "",
          duration_s: st.duration_s || "",
          note: st.note || ""
        };
      }).filter(function (st) { return !!st.task; });
      if (!steps.length) steps = [{ task: (libRows[0] && libRows[0].name) || "", value: "", duration_s: "", note: "" }];
      var lastId = null;
      var firstId = null;
      return seq(steps.map(function (st, idx) {
        return function () {
          var body = {
            playbook: idx === 0 ? candidate : "",
            task: st.task,
            value: st.value,
            duration_s: st.duration_s,
            note: st.note
          };
          if (lastId) body.after = lastId;
          return GL.api("POST", URL, body).then(function (d) {
            lastId = d.id;
            if (idx === 0) firstId = d.id;
          });
        };
      })).then(function () {
        activeBookName = candidate;
        selectedKind = "trigger";
        selectedStepId = firstId;
        GL.toast("Created " + steps.length + "-node workflow \"" + candidate + "\".", "ok");
        return reload({ fit: true });
      }).catch(fail);
    }

    function duplicatePlaybook(book) {
      if (!book) return;
      return GL.ask({
        title: "Duplicate \"" + book.name + "\"",
        text: "Enter a name for the cloned workflow.",
        label: "New playbook name",
        value: book.name + " Copy",
        okText: "Duplicate"
      }).then(function (name) {
        var clean = String(name || "").trim();
        if (!clean) return;
        if (parseBooks().some(function (b) { return b.name.toLowerCase() === clean.toLowerCase(); })) {
          GL.toast("A playbook with that name already exists.", "bad");
          return;
        }
        var lastId = null;
        var firstId = null;
        return seq(book.steps.map(function (st, idx) {
          return function () {
            var body = {
              playbook: idx === 0 ? clean : "",
              task: st.task || "",
              value: st.value || "",
              duration_s: st.duration_s || "",
              note: st.note || ""
            };
            if (lastId) body.after = lastId;
            return GL.api("POST", URL, body).then(function (d) {
              lastId = d.id;
              if (idx === 0) firstId = d.id;
            });
          };
        })).then(function () {
          activeBookName = clean;
          selectedKind = "step";
          selectedStepId = firstId;
          GL.toast("Duplicated \"" + book.name + "\".", "ok");
          return reload({ fit: true });
        });
      }).catch(fail);
    }

    function deletePlaybook(book) {
      if (!book) return;
      return GL.confirm({
        title: "Delete playbook \"" + book.name + "\"?",
        text: "All " + book.steps.length + " node(s) in this workflow will be permanently removed.",
        okText: "Delete Playbook",
        danger: true
      }).then(function (yes) {
        if (!yes) return;
        return seq(book.steps.map(function (s) {
          return function () { return GL.api("DELETE", URL + "/" + s.id); };
        })).then(function () {
          delete layouts[book.name];
          saveLayouts(layouts);
          activeBookName = "";
          selectedKind = "trigger";
          selectedStepId = null;
          GL.toast("Deleted playbook \"" + book.name + "\".", "ok");
          return reload({ fit: true });
        });
      }).catch(fail);
    }

    function openTestRunDrawer(book) {
      if (!book) return;
      var emptySteps = book.steps.filter(function (s) { return !String(s.task || "").trim(); });
      if (emptySteps.length) {
        GL.toast("Assign a task to every node before running this playbook.", "warn");
        selectedKind = "step";
        selectedStepId = emptySteps[0].id;
        render();
        return;
      }
      var phones = (GL.lookups && GL.lookups.phones) || [];
      var groups = (GL.lookups && GL.lookups.groups) || [];
      var targetOpts = [];
      phones.forEach(function (p) { targetOpts.push({ value: p, label: p + " (Phone)" }); });
      groups.forEach(function (g) { targetOpts.push({ value: g, label: g + " (Fleet Group)" }); });
      if (!targetOpts.length) {
        GL.toast("Configure at least one enabled phone in Phones first.", "warn");
        return;
      }
      GL.openFormDrawer({
        title: "Run Playbook · " + book.name,
        saveLabel: "Queue & Run Now",
        values: {
          phone: targetOpts[0].value,
          value: "",
          duration_s: "",
          note: "Playbook studio run: " + book.name
        },
        fields: [
          {
            key: "phone",
            label: "Target Phone or Fleet Group",
            type: "select",
            options: targetOpts,
            help: "Expands all " + book.steps.length + " node(s) in order on the chosen device or group."
          },
          {
            key: "value",
            label: "Caller Input Value / URL (optional)",
            placeholder: "https://www.youtube.com/watch?v=... or search query",
            help: "Passed into any node in this workflow whose own Value field is left blank."
          },
          {
            key: "duration_s",
            label: "Caller Default Duration in seconds (optional)",
            placeholder: "e.g. 120",
            half: true
          },
          {
            key: "note",
            label: "Run Note",
            placeholder: "Optional audit label",
            half: true
          }
        ],
        onSave: function (payload) {
          return GL.action("quick_task", {
            phone: payload.phone,
            task: book.name,
            value: payload.value || "",
            duration_s: payload.duration_s || "",
            note: payload.note || "",
            run: true
          }).then(function (res) {
            if (!res || !res.ok) {
              GL.toast(GL.explain(res && res.error, res), "bad");
              return false;
            }
            GL.toast("Queued " + (res.enqueued || book.steps.length) + " task(s) from \"" + book.name + "\" onto " + payload.phone + ".", "ok");
            if (GL.refreshSidebarBadges) GL.refreshSidebarBadges();
            return true;
          });
        }
      });
    }

    // ---- Wire Drawing (SVG Cubic-Bezier + Midpoint "+" Insertion Buttons) ----------------------------------------------------
    function redrawWires(book) {
      if (!wiresSvg || !wireBtnsLayer || !book) return;
      GL.clear(wiresSvg);
      GL.clear(wireBtnsLayer);

      var defs = svgEl("defs");
      var marker = svgEl("marker", {
        id: "pbf-arrow",
        viewBox: "0 0 10 10",
        refX: "7",
        refY: "5",
        markerWidth: "6",
        markerHeight: "6",
        orient: "auto-start-reverse"
      });
      marker.appendChild(svgEl("path", { d: "M 1 1.5 L 8 5 L 1 8.5 z", class: "pbf-arrow-head" }));
      defs.appendChild(marker);
      wiresSvg.appendChild(defs);

      function addCurve(x1, y1, x2, y2, opts) {
        opts = opts || {};
        var d, mx, my;
        if (x2 < x1 - 24 && y2 >= y1 + 48) {
          // Clean rounded S-return path through the empty inter-row lane so multi-row flows never cross node cards
          var rx = x1 + 24;
          var lx = x2 - 26;
          var midY = (y1 + y2) / 2;
          var r = Math.max(8, Math.min(18, Math.abs(midY - y1) * 0.45, Math.abs(y2 - midY) * 0.45));
          d = "M " + x1.toFixed(1) + " " + y1.toFixed(1) +
              " L " + (rx - r).toFixed(1) + " " + y1.toFixed(1) +
              " Q " + rx.toFixed(1) + " " + y1.toFixed(1) + " " + rx.toFixed(1) + " " + (y1 + r).toFixed(1) +
              " L " + rx.toFixed(1) + " " + (midY - r).toFixed(1) +
              " Q " + rx.toFixed(1) + " " + midY.toFixed(1) + " " + (rx - r).toFixed(1) + " " + midY.toFixed(1) +
              " L " + (lx + r).toFixed(1) + " " + midY.toFixed(1) +
              " Q " + lx.toFixed(1) + " " + midY.toFixed(1) + " " + lx.toFixed(1) + " " + (midY + r).toFixed(1) +
              " L " + lx.toFixed(1) + " " + (y2 - r).toFixed(1) +
              " Q " + lx.toFixed(1) + " " + y2.toFixed(1) + " " + (lx + r).toFixed(1) + " " + y2.toFixed(1) +
              " L " + x2.toFixed(1) + " " + y2.toFixed(1);
          mx = (rx + lx) / 2;
          my = midY;
        } else {
          var dx = Math.max(46, Math.abs(x2 - x1) * 0.46);
          d = "M " + x1.toFixed(1) + " " + y1.toFixed(1) +
              " C " + (x1 + dx).toFixed(1) + " " + y1.toFixed(1) +
              ", " + (x2 - dx).toFixed(1) + " " + y2.toFixed(1) +
              ", " + x2.toFixed(1) + " " + y2.toFixed(1);
          var cx1 = x1 + dx, cy1 = y1, cx2 = x2 - dx, cy2 = y2;
          mx = 0.125 * x1 + 0.375 * cx1 + 0.375 * cx2 + 0.125 * x2;
          my = 0.125 * y1 + 0.375 * cy1 + 0.375 * cy2 + 0.125 * y2;
        }
        var path = svgEl("path", {
          d: d,
          class: "pbf-wire" + (opts.dashed ? " dashed" : "") + (opts.active ? " active" : ""),
          "marker-end": "url(#pbf-arrow)"
        });
        wiresSvg.appendChild(path);

        if (typeof opts.insertAt === "number") {
          var isPendingSlot = selectedKind === "palette" && paletteInsertIndex === opts.insertAt;
          var addBtn = h("button", {
            type: "button",
            class: "pbf-wire-add" + (isPendingSlot ? " active" : ""),
            title: "Insert node here (position #" + (opts.insertAt + 1) + ")",
            "aria-label": "Insert step at position " + (opts.insertAt + 1),
            style: { left: mx.toFixed(1) + "px", top: my.toFixed(1) + "px" },
            onpointerdown: function (ev) { ev.stopPropagation(); },
            onclick: function (ev) {
              ev.stopPropagation();
              selectedKind = "palette";
              paletteInsertIndex = opts.insertAt;
              render();
            }
          }, GL.icon(GL.ICONS.plus, 12));
          wireBtnsLayer.appendChild(addBtn);
        }
      }

      var tp = getTrigPos(book.name);
      var prevOutX = tp.x + TRIG_W;
      var prevOutY = tp.y + Math.round(TRIG_H / 2);

      book.steps.forEach(function (st, idx) {
        var sp = getStepPos(book.name, st, idx);
        var inX = sp.x;
        var inY = sp.y + Math.round(NODE_H / 2);
        var isActiveEdge = (selectedKind === "step" && selectedStepId === st.id) ||
                           (selectedKind === "palette" && paletteInsertIndex === idx);
        addCurve(prevOutX, prevOutY, inX, inY, { insertAt: idx, active: isActiveEdge });
        prevOutX = sp.x + NODE_W;
        prevOutY = inY;
      });

      var gp = getGhostPos(book);
      addCurve(prevOutX, prevOutY, gp.x, gp.y + Math.round(GHOST_H / 2), {
        dashed: true,
        active: selectedKind === "palette" && paletteInsertIndex === book.steps.length
      });
    }

    // ---- Dragging Logic (1:1 pointer tracking for Nodes & Canvas Pan) --------------------------------------------------------
    function attachNodeDrag(el, book, key, getPosFn, onSelectFn) {
      el.addEventListener("pointerdown", function (ev) {
        if (ev.button !== 0) return;
        if (ev.target && ev.target.closest("button, input, select, textarea, a")) return;
        if (spaceHeld) return; // let viewport pan handle Space+drag
        ev.stopPropagation();

        var startClientX = ev.clientX;
        var startClientY = ev.clientY;
        var orig = getPosFn();
        var moved = false;
        isDraggingNode = true;
        try { el.setPointerCapture(ev.pointerId); } catch (e) {}

        function onMove(me) {
          var dx = me.clientX - startClientX;
          var dy = me.clientY - startClientY;
          if (!moved && Math.hypot(dx, dy) < 5) return;
          if (!moved) {
            moved = true;
            el.classList.add("dragging");
          }
          var nx = orig.x + dx / zoom;
          var ny = orig.y + dy / zoom;
          el.style.left = Math.round(nx) + "px";
          el.style.top = Math.round(ny) + "px";
          setNodePos(book.name, key, nx, ny);
          if (ghostDom) {
            var gp = getGhostPos(book);
            ghostDom.style.left = gp.x + "px";
            ghostDom.style.top = gp.y + "px";
          }
          redrawWires(book);
        }

        function onUp(ue) {
          isDraggingNode = false;
          el.classList.remove("dragging");
          try { el.releasePointerCapture(ue.pointerId); } catch (e) {}
          el.removeEventListener("pointermove", onMove);
          el.removeEventListener("pointerup", onUp);
          el.removeEventListener("pointercancel", onUp);
          if (!moved && typeof onSelectFn === "function") {
            onSelectFn();
          }
        }

        el.addEventListener("pointermove", onMove);
        el.addEventListener("pointerup", onUp);
        el.addEventListener("pointercancel", onUp);
      });
    }

    function attachViewportInteractions(vp, book) {
      vp.addEventListener("pointerdown", function (ev) {
        var isMid = ev.button === 1;
        var isLeftBg = ev.button === 0 && (!ev.target.closest(".pbf-node, .pbf-trig-node, .pbf-ghost-node, .pbf-wire-add, .pbf-canvas-top, .pbf-cam-bar") || spaceHeld);
        if (!isMid && !isLeftBg) return;
        ev.preventDefault();
        isDraggingCanvas = true;
        vp.classList.add("panning");
        var sx = ev.clientX, sy = ev.clientY;
        var ox = panX, oy = panY;
        try { vp.setPointerCapture(ev.pointerId); } catch (e) {}

        function onMove(me) {
          panX = ox + (me.clientX - sx);
          panY = oy + (me.clientY - sy);
          syncCameraTransform();
        }
        function onUp(ue) {
          isDraggingCanvas = false;
          vp.classList.remove("panning");
          try { vp.releasePointerCapture(ue.pointerId); } catch (e) {}
          vp.removeEventListener("pointermove", onMove);
          vp.removeEventListener("pointerup", onUp);
          vp.removeEventListener("pointercancel", onUp);
        }
        vp.addEventListener("pointermove", onMove);
        vp.addEventListener("pointerup", onUp);
        vp.addEventListener("pointercancel", onUp);
      });

      vp.addEventListener("wheel", function (ev) {
        ev.preventDefault();
        if (ev.ctrlKey || ev.metaKey) {
          var factor = Math.exp(-ev.deltaY * 0.0018);
          setZoomAt(zoom * factor, ev.clientX, ev.clientY);
        } else {
          panX -= ev.deltaX;
          panY -= ev.deltaY;
          syncCameraTransform();
        }
      }, { passive: false });

      vp.addEventListener("dblclick", function (ev) {
        if (ev.target === vp || ev.target === worldEl || ev.target === wiresSvg) {
          fitCanvasToBook(book);
        }
      });
    }

    // ---- Build Right-Hand Inspector / Searchable Task Palette ---------------------------------------------------------------
    function buildInspector(book) {
      if (!book) return h("aside", { class: "pbf-inspector" });

      // Mode 1: Add / Pick Task Palette
      if (selectedKind === "palette") {
        var insPos = (paletteInsertIndex === null || paletteInsertIndex === undefined) ? book.steps.length : paletteInsertIndex;
        var cats = ["All"];
        libRows.forEach(function (r) {
          var c = r.category || "Other";
          if (cats.indexOf(c) < 0) cats.push(c);
        });

        var listBox = h("div", { class: "pbf-palette-list seto-scroll" });

        function renderPaletteItems() {
          GL.clear(listBox);
          var q = paletteSearch.trim().toLowerCase();
          var matches = libRows.filter(function (r) {
            if (!r.name) return false;
            if (paletteCat !== "All" && (r.category || "Other") !== paletteCat) return false;
            if (!q) return true;
            var blob = (r.name + " " + (r.category || "") + " " + (r.description || "") + " " + (r.action || "")).toLowerCase();
            return blob.indexOf(q) >= 0;
          });
          if (!matches.length) {
            listBox.appendChild(h("div", { class: "small muted", style: { padding: "18px 8px", textAlign: "center" }, text: "No library actions match your filter." }));
            return;
          }
          matches.forEach(function (r) {
            var tone = categoryTone(r.category, r.name);
            listBox.appendChild(h("button", {
              type: "button",
              class: "pbf-palette-item tone-" + tone.key,
              onclick: function () {
                insertStepAt(book, insPos, r.name);
              }
            },
              h("div", { class: "pbf-pal-icon tone-" + tone.key }, GL.icon(GL.ICONS[tone.icon] || GL.ICONS.bolt, 15)),
              h("div", { class: "pbf-pal-body" },
                h("div", { class: "row spread", style: { gap: "6px" } },
                  h("strong", { class: "pbf-pal-title", text: r.name }),
                  h("span", { class: "pbf-cat-tag tone-" + tone.key, text: tone.label })
                ),
                h("div", { class: "small muted", text: clipStr(r.description || r.value_hint || r.action || "Validated phone action", 95) })
              )
            ));
          });
        }

        var searchInp = h("input", {
          type: "search",
          placeholder: "Search actions (Watch, Shorts, Open URL...)",
          "aria-label": "Search library actions",
          value: paletteSearch,
          oninput: function () { paletteSearch = searchInp.value; renderPaletteItems(); }
        });

        var catBar = h("div", { class: "pbf-cat-pills" },
          cats.map(function (c) {
            return h("button", {
              type: "button",
              class: "pbf-pill-filter" + (paletteCat === c ? " active" : ""),
              onclick: function () { paletteCat = c; render(); }
            }, c);
          })
        );

        renderPaletteItems();
        setTimeout(function () { if (searchInp.isConnected) searchInp.focus(); }, 25);

        return h("aside", { class: "pbf-inspector" },
          h("div", { class: "pbf-insp-head" },
            h("div", null,
              h("span", { class: "pbf-eyebrow", text: insPos >= book.steps.length ? "APPEND TO END" : ("INSERT AT STEP #" + String(insPos + 1).padStart(2, "0")) }),
              h("h3", { text: "Add Action Node" })
            ),
            h("button", {
              type: "button",
              class: "seto-round-btn",
              title: "Cancel insertion",
              "aria-label": "Close action palette",
              onclick: function () { selectedKind = "trigger"; render(); }
            }, GL.icon(GL.ICONS.close, 14))
          ),
          h("div", { class: "pbf-insp-search" }, searchInp, catBar),
          listBox
        );
      }

      // Mode 2: Step Node Inspector
      var stepIdx = -1;
      var step = null;
      if (selectedKind === "step" && selectedStepId !== null) {
        book.steps.forEach(function (s, idx) {
          if (s.id === selectedStepId) { step = s; stepIdx = idx; }
        });
      }

      if (step) {
        var lib = libMap[String(step.task || "").trim()] || null;
        var tone = categoryTone(lib && lib.category, step.task);
        var saveStatus = h("span", { class: "small muted", "aria-live": "polite" });

        // Grouped <select> by category for fast switching
        var taskSelect = h("select", {
          "aria-label": "Node library task",
          onchange: function () { updateStepField(step, "task", taskSelect.value, saveStatus); }
        }, h("option", { value: "", selected: !step.task, text: "(Select an action...)" }));

        var byCat = {}, catOrder = [];
        libRows.forEach(function (r) {
          if (!r.name) return;
          var ck = r.category || "Other";
          if (!byCat[ck]) { byCat[ck] = []; catOrder.push(ck); }
          byCat[ck].push(r);
        });
        if (step.task && !libMap[step.task]) {
          taskSelect.appendChild(h("option", { value: step.task, selected: true, text: step.task + " (unlisted)" }));
        }
        catOrder.forEach(function (ck) {
          var og = h("optgroup", { label: ck });
          byCat[ck].forEach(function (r) {
            og.appendChild(h("option", { value: r.name, selected: r.name === step.task, text: r.name }));
          });
          taskSelect.appendChild(og);
        });

        var valHint = (lib && lib.value_hint) ? lib.value_hint : "URL, search query, or input value (optional)";
        var valInp = h("input", {
          type: "text",
          value: step.value || "",
          placeholder: valHint,
          "aria-label": "Node input value",
          onchange: function () { updateStepField(step, "value", valInp.value.trim(), saveStatus); }
        });

        var durInp = h("input", {
          type: "text",
          inputmode: "numeric",
          value: step.duration_s || "",
          placeholder: "Inherit / default",
          "aria-label": "Duration in seconds",
          onchange: function () { updateStepField(step, "duration_s", durInp.value.trim(), saveStatus); }
        });

        var presetRow = h("div", { class: "pbf-dur-presets" },
          [["", "Inherit"], ["15", "15s"], ["45", "45s"], ["90", "90s"], ["180", "3m"]].map(function (pair) {
            var active = String(step.duration_s || "").trim() === pair[0];
            return h("button", {
              type: "button",
              class: "pbf-preset-chip" + (active ? " active" : ""),
              onclick: function () {
                durInp.value = pair[0];
                updateStepField(step, "duration_s", pair[0], saveStatus);
              }
            }, pair[1]);
          })
        );

        var noteTa = h("textarea", {
          rows: 2,
          value: step.note || "",
          placeholder: "Explain why this step runs or any operator context...",
          "aria-label": "Step note",
          onchange: function () { updateStepField(step, "note", noteTa.value.trim(), saveStatus); }
        });

        return h("aside", { class: "pbf-inspector" },
          h("div", { class: "pbf-insp-head" },
            h("div", null,
              h("div", { class: "row", style: { gap: "6px", marginBottom: "3px" } },
                h("span", { class: "pbf-eyebrow", text: "NODE " + String(stepIdx + 1).padStart(2, "0") + " OF " + String(book.steps.length).padStart(2, "0") }),
                h("span", { class: "pbf-cat-tag tone-" + tone.key, text: tone.label }),
                saveStatus
              ),
              h("h3", { text: step.task || "Unassigned Step" })
            ),
            h("button", {
              type: "button",
              class: "seto-round-btn",
              title: "Show workflow overview",
              "aria-label": "Deselect node",
              onclick: function () { selectedKind = "trigger"; selectedStepId = null; render(); }
            }, GL.icon(GL.ICONS.close, 14))
          ),
          h("div", { class: "pbf-insp-body seto-scroll" },
            lib ? h("div", { class: "pbf-task-desc" },
              h("div", { class: "small", text: lib.description || "Validated cloud-phone task." }),
              lib.action ? h("div", { class: "row", style: { gap: "6px", marginTop: "6px" } },
                h("span", { class: "small muted", text: "Runner action:" }),
                h("span", { class: "tool-pill", text: lib.action })
              ) : null
            ) : (!step.task ? h("div", { class: "banner warn", style: { padding: "10px 12px", marginBottom: "4px" } },
              h("span", { class: "small", text: "Pick a Library action below so this node can execute." })
            ) : null),

            GL.field("Action (Task Library)", taskSelect),
            h("div", null,
              GL.field("Target URL / Input Value", valInp),
              h("div", { class: "small muted", style: { marginTop: "4px" }, text: step.value ? "Fixed value hardcoded into this node." : "Blank = inherits the URL/value passed when this playbook is queued." })
            ),
            h("div", null,
              GL.field("Duration (seconds)", durInp),
              presetRow
            ),
            GL.field("Node Note", noteTa)
          ),
          h("div", { class: "pbf-insp-foot" },
            h("div", { class: "row spread", style: { width: "100%", gap: "6px" } },
              h("div", { class: "row", style: { gap: "6px" } },
                h("button", {
                  type: "button", class: "btn sm",
                  disabled: stepIdx === 0,
                  title: "Move earlier in sequence",
                  onclick: function () { swapSteps(book, step, book.steps[stepIdx - 1]); }
                }, "← Earlier"),
                h("button", {
                  type: "button", class: "btn sm",
                  disabled: stepIdx === book.steps.length - 1,
                  title: "Move later in sequence",
                  onclick: function () { swapSteps(book, step, book.steps[stepIdx + 1]); }
                }, "Later →")
              ),
              h("button", {
                type: "button", class: "btn sm",
                title: "Insert new node right after this one",
                onclick: function () {
                  selectedKind = "palette";
                  paletteInsertIndex = stepIdx + 1;
                  render();
                }
              }, GL.icon(GL.ICONS.plus, 13), "After")
            ),
            h("div", { class: "row spread", style: { width: "100%", gap: "6px" } },
              h("button", {
                type: "button", class: "btn sm",
                onclick: function () { duplicateStep(book, step, stepIdx); }
              }, GL.icon(GL.ICONS.copy, 13), "Duplicate"),
              h("button", {
                type: "button", class: "btn sm danger",
                onclick: function () { deleteStep(book, step); }
              }, GL.icon(GL.ICONS.trash, 13), "Delete Node")
            )
          )
        );
      }

      // Mode 3: Trigger / Playbook Overview Inspector
      var totalSec = 0;
      var inheritedCount = 0;
      var unassignedCount = 0;
      book.steps.forEach(function (s) {
        totalSec += estimateStepSec(s, libMap);
        if (!String(s.value || "").trim()) inheritedCount++;
        if (!String(s.task || "").trim()) unassignedCount++;
      });
      var pbSaveSt = h("span", { class: "small muted" });
      var renameInp = h("input", {
        type: "text",
        value: book.name,
        "aria-label": "Rename playbook",
        disabled: !book.head,
        onchange: function () {
          var v = renameInp.value.trim();
          if (!v) { renameInp.value = book.name; GL.toast("Playbook name cannot be empty.", "bad"); return; }
          if (v.toLowerCase() !== book.name.toLowerCase() && parseBooks().some(function (b) { return b.name.toLowerCase() === v.toLowerCase(); })) {
            renameInp.value = book.name;
            GL.toast("Another playbook already uses that name.", "bad");
            return;
          }
          updateStepField(book.head, "playbook", v, pbSaveSt);
        }
      });

      return h("aside", { class: "pbf-inspector" },
        h("div", { class: "pbf-insp-head" },
          h("div", null,
            h("div", { class: "row", style: { gap: "6px" } },
              h("span", { class: "pbf-eyebrow", text: "WORKFLOW TRIGGER" }),
              pbSaveSt
            ),
            h("h3", { text: book.name })
          )
        ),
        h("div", { class: "pbf-insp-body seto-scroll" },
          GL.field("Workflow Name", renameInp),
          h("div", { class: "pbf-stat-grid" },
            h("div", { class: "pbf-stat-box" },
              h("span", { class: "pbf-stat-val", text: String(book.steps.length) }),
              h("span", { class: "small muted", text: book.steps.length === 1 ? "Action node" : "Action nodes" })
            ),
            h("div", { class: "pbf-stat-box" },
              h("span", { class: "pbf-stat-val", text: "~" + fmtSeconds(totalSec) }),
              h("span", { class: "small muted", text: "Est. runtime" })
            )
          ),
          unassignedCount > 0 ? h("div", { class: "banner warn", style: { padding: "10px 12px" } },
            h("span", { class: "small", text: unassignedCount + " node(s) still need a Library task selected. Click the amber node on the canvas to configure it." })
          ) : null,
          h("div", { class: "pbf-task-desc" },
            h("strong", { style: { fontSize: "0.86rem", display: "block", marginBottom: "4px", color: "var(--ink)" }, text: "How Playbook Inputs Flow" }),
            h("div", { class: "small muted", style: { lineHeight: "1.5" }, text: "When queued from Daily Routine or 1-Click Tasks, every node executes in sequence on the target phone. Any node with a blank Value (" + inheritedCount + " of " + book.steps.length + ") automatically inherits the caller's URL or value." })
          ),
          h("div", { class: "pbf-mini-outline" },
            h("span", { class: "pbf-eyebrow", text: "EXECUTION ORDER" }),
            book.steps.map(function (st, idx) {
              var lib = libMap[String(st.task || "").trim()];
              var tone = categoryTone(lib && lib.category, st.task);
              return h("button", {
                type: "button",
                class: "pbf-outline-row",
                onclick: function () {
                  selectedKind = "step";
                  selectedStepId = st.id;
                  render();
                }
              },
                h("span", { class: "pbf-outline-num", text: String(idx + 1).padStart(2, "0") }),
                h("span", { class: "pbf-dot tone-" + tone.key }),
                h("span", { class: "pbf-outline-name", text: st.task || "(Pick task...)" }),
                h("span", { class: "small muted mono", text: st.duration_s ? (st.duration_s + "s") : "" })
              );
            })
          )
        ),
        h("div", { class: "pbf-insp-foot" },
          h("button", {
            type: "button",
            class: "btn primary",
            style: { width: "100%", justifyContent: "center" },
            onclick: function () { openTestRunDrawer(book); }
          }, GL.icon(GL.ICONS.play, 14), "Test / Run Playbook"),
          h("div", { class: "row spread", style: { width: "100%", gap: "6px" } },
            h("button", {
              type: "button", class: "btn sm",
              onclick: function () { duplicatePlaybook(book); }
            }, GL.icon(GL.ICONS.copy, 13), "Clone"),
            h("button", {
              type: "button", class: "btn sm danger",
              onclick: function () { deletePlaybook(book); }
            }, GL.icon(GL.ICONS.trash, 13), "Delete")
          )
        )
      );
    }

    function selectBook(b) {
      var wasOpen = railOpen;
      railOpen = false;
      if (activeBookName === b.name) { if (wasOpen) render(); return; }
      activeBookName = b.name;
      selectedKind = "trigger";
      selectedStepId = null;
      render();
      setTimeout(function () { fitCanvasToBook(b); }, 15);
    }

    // ---- Build Left Playbooks Selector Rail ---------------------------------------------------------------------------------
    function buildRail(books, activeBook) {
      var listEl = h("div", { class: "pbf-rail-list seto-scroll" });
      var q = railFilter.trim().toLowerCase();
      var shown = !q ? books : books.filter(function (b) { return b.name.toLowerCase().indexOf(q) >= 0; });

      shown.forEach(function (b) {
        var isCur = activeBook && b.name === activeBook.name;
        var sec = 0;
        var dots = [];
        b.steps.forEach(function (s, idx) {
          sec += estimateStepSec(s, libMap);
          if (idx < 6) {
            var lib = libMap[String(s.task || "").trim()];
            var tone = categoryTone(lib && lib.category, s.task);
            dots.push(h("span", { class: "pbf-dot tone-" + tone.key, title: s.task || "Unassigned" }));
          }
        });
        if (b.steps.length > 6) dots.push(h("span", { class: "small muted", text: "+" + (b.steps.length - 6) }));

        listEl.appendChild(h("button", {
          type: "button",
          class: "pbf-rail-item" + (isCur ? " active" : ""),
          onclick: function () { selectBook(b); }
        },
          h("div", { class: "pbf-rail-title", text: b.name }),
          h("div", { class: "row spread", style: { width: "100%", marginTop: "4px" } },
            h("div", { class: "row", style: { gap: "4px" } }, dots),
            h("span", { class: "small muted", text: b.steps.length + (b.steps.length === 1 ? " node" : " nodes") + " · ~" + fmtSeconds(sec) })
          )
        ));
      });

      if (!shown.length) {
        listEl.appendChild(h("div", { class: "small muted", style: { padding: "14px 10px" }, text: "No matching playbooks." }));
      }

      var filterInp = books.length > 4 ? h("input", {
        type: "search",
        placeholder: "Filter playbooks...",
        "aria-label": "Filter playbooks",
        value: railFilter,
        oninput: function () {
          railFilter = filterInp.value;
          var caret = filterInp.selectionStart;
          render();
          // render() rebuilds the rail; keep typing in the new filter box.
          var again = hostWrap.querySelector(".pbf-rail-filter input");
          if (again) {
            again.focus();
            try { again.setSelectionRange(caret, caret); } catch (e) { /* search inputs may refuse */ }
          }
        }
      }) : null;

      // Compact bar shown instead of the side rail on narrow screens (CSS hides it on wide ones).
      var bookSelect = h("select", {
        class: "pbf-rail-select",
        "aria-label": "Choose playbook",
        onchange: function () {
          var pick = books.filter(function (b) { return b.name === bookSelect.value; })[0];
          if (pick) selectBook(pick);
        }
      }, books.map(function (b) {
        return h("option", { value: b.name, selected: !!(activeBook && b.name === activeBook.name), text: b.name + " (" + b.steps.length + ")" });
      }));
      var compactBar = h("div", { class: "pbf-rail-compact" },
        h("span", { class: "pbf-eyebrow", text: "WORKFLOW" }),
        bookSelect,
        h("button", {
          type: "button",
          class: "btn sm",
          "aria-expanded": railOpen ? "true" : "false",
          title: "Browse, filter and start workflows",
          onclick: function () { railOpen = !railOpen; render(); }
        }, GL.icon(railOpen ? GL.ICONS.close : GL.ICONS.list, 13), railOpen ? "Close list" : "Change"),
        h("button", {
          type: "button",
          class: "btn sm",
          onclick: function () { createNewPlaybook(); }
        }, GL.icon(GL.ICONS.plus, 13), "New")
      );

      var tplMenu = h("div", { class: "pbf-rail-templates" },
        h("span", { class: "pbf-eyebrow", text: "1-CLICK STARTERS" }),
        STARTER_TEMPLATES.map(function (tpl) {
          return h("button", {
            type: "button",
            class: "pbf-tpl-btn",
            title: tpl.desc,
            onclick: function () { applyStarterTemplate(tpl); }
          },
            GL.icon(GL.ICONS.plus, 12),
            h("span", { text: tpl.name })
          );
        })
      );

      return h("aside", { class: "pbf-rail" + (railOpen ? " open" : "") },
        compactBar,
        h("div", { class: "pbf-rail-head row spread" },
          h("span", { class: "pbf-eyebrow", text: "WORKFLOWS (" + books.length + ")" }),
          h("button", {
            type: "button",
            class: "btn sm",
            onclick: function () { createNewPlaybook(); }
          }, GL.icon(GL.ICONS.plus, 13), "New")
        ),
        filterInp ? h("div", { class: "pbf-rail-filter" }, filterInp) : null,
        listEl,
        tplMenu
      );
    }

    // ---- Build Center Interactive Pan/Zoom Canvas ---------------------------------------------------------------------------
    function buildCanvas(book) {
      nodeDomById = {};
      wiresSvg = svgEl("svg", { class: "pbf-wires", "aria-hidden": "true" });
      wireBtnsLayer = h("div", { class: "pbf-wire-btns" });
      worldEl = h("div", { class: "pbf-world" }, wiresSvg, wireBtnsLayer);

      // 1. Trigger Node
      var tp = getTrigPos(book.name);
      var trigSelected = selectedKind === "trigger";
      trigDom = h("div", {
        class: "pbf-trig-node" + (trigSelected ? " selected" : ""),
        tabindex: "0",
        role: "button",
        "aria-label": "Playbook trigger node: " + book.name,
        style: { left: tp.x + "px", top: tp.y + "px", width: TRIG_W + "px", height: TRIG_H + "px" },
        onkeydown: function (e) {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            selectedKind = "trigger";
            selectedStepId = null;
            render();
          }
        }
      },
        h("div", { class: "pbf-trig-head" },
          h("span", { class: "pbf-trig-pill" }, GL.icon(GL.ICONS.bolt, 12), "TRIGGER"),
          h("span", { class: "small muted", text: "Entry" })
        ),
        h("div", { class: "pbf-node-title", text: "When Playbook Runs" }),
        h("div", { class: "pbf-node-sub", text: "Target Phone / Group · passes caller {value}" }),
        h("span", { class: "pbf-port out", "aria-hidden": "true" })
      );
      attachNodeDrag(trigDom, book, "__trigger", function () { return getTrigPos(book.name); }, function () {
        selectedKind = "trigger";
        selectedStepId = null;
        render();
      });
      worldEl.appendChild(trigDom);

      // 2. Step Nodes
      book.steps.forEach(function (st, idx) {
        var sp = getStepPos(book.name, st, idx);
        var lib = libMap[String(st.task || "").trim()] || null;
        var tone = categoryTone(lib && lib.category, st.task);
        var isSel = selectedKind === "step" && selectedStepId === st.id;
        var missingTask = !String(st.task || "").trim();

        var valText = String(st.value || "").trim();
        var durText = String(st.duration_s || "").trim();
        var noteText = String(st.note || "").trim();

        var nodeEl = h("div", {
          class: "pbf-node tone-" + tone.key + (isSel ? " selected" : "") + (missingTask ? " warn" : ""),
          tabindex: "0",
          role: "button",
          "aria-label": "Step " + (idx + 1) + ": " + (st.task || "Unassigned"),
          style: { left: sp.x + "px", top: sp.y + "px", width: NODE_W + "px", height: NODE_H + "px" },
          onkeydown: function (e) {
            if (e.target !== nodeEl) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              selectedKind = "step";
              selectedStepId = st.id;
              render();
            } else if (e.key === "Delete" || e.key === "Backspace") {
              e.preventDefault();
              deleteStep(book, st);
            }
          }
        },
          h("span", { class: "pbf-port in", "aria-hidden": "true" }),
          h("div", { class: "pbf-node-head" },
            h("div", { class: "pbf-node-meta" },
              h("span", { class: "pbf-node-icon tone-" + tone.key }, GL.icon(GL.ICONS[tone.icon] || GL.ICONS.bolt, 14)),
              h("span", { class: "pbf-step-badge", text: String(idx + 1).padStart(2, "0") }),
              h("span", { class: "pbf-cat-label", text: clipStr(tone.label, 16) })
            ),
            h("div", { class: "pbf-node-quick" },
              idx > 0 ? h("button", {
                type: "button", class: "pbf-mini-btn", title: "Move earlier", "aria-label": "Move step earlier",
                onclick: function (ev) { ev.stopPropagation(); swapSteps(book, st, book.steps[idx - 1]); }
              }, "←") : null,
              idx < book.steps.length - 1 ? h("button", {
                type: "button", class: "pbf-mini-btn", title: "Move later", "aria-label": "Move step later",
                onclick: function (ev) { ev.stopPropagation(); swapSteps(book, st, book.steps[idx + 1]); }
              }, "→") : null,
              h("button", {
                type: "button", class: "pbf-mini-btn danger", title: "Delete node", "aria-label": "Delete node",
                onclick: function (ev) { ev.stopPropagation(); deleteStep(book, st); }
              }, GL.icon(GL.ICONS.close, 12))
            )
          ),
          h("div", { class: "pbf-node-title", text: st.task || "Pick Library Task..." }),
          h("div", { class: "pbf-node-chips" },
            valText
              ? h("span", { class: "pbf-param-chip fixed", title: valText, text: clipStr(valText, 24) })
              : h("span", { class: "pbf-param-chip inherit", text: lib && lib.value_hint ? "Inherits {value}" : "Ready" }),
            durText
              ? h("span", { class: "pbf-param-chip dur", text: durText + "s" })
              : null
          ),
          noteText ? h("div", { class: "pbf-node-note", title: noteText, text: clipStr(noteText, 34) }) : null,
          h("span", { class: "pbf-port out", "aria-hidden": "true" })
        );

        attachNodeDrag(nodeEl, book, st.id, function () { return getStepPos(book.name, st, idx); }, function () {
          selectedKind = "step";
          selectedStepId = st.id;
          render();
        });
        nodeDomById[st.id] = nodeEl;
        worldEl.appendChild(nodeEl);
      });

      // 3. Trailing "+ Add Step" Ghost Node
      var gp = getGhostPos(book);
      var ghostActive = selectedKind === "palette" && paletteInsertIndex === book.steps.length;
      ghostDom = h("button", {
        type: "button",
        class: "pbf-ghost-node" + (ghostActive ? " active" : ""),
        style: { left: gp.x + "px", top: gp.y + "px", width: GHOST_W + "px", height: GHOST_H + "px" },
        onpointerdown: function (ev) { ev.stopPropagation(); },
        onclick: function () {
          selectedKind = "palette";
          paletteInsertIndex = book.steps.length;
          render();
        }
      },
        h("span", { class: "pbf-port in", "aria-hidden": "true" }),
        GL.icon(GL.ICONS.plus, 16),
        h("span", { text: "Add Node" })
      );
      worldEl.appendChild(ghostDom);

      // Top Floating Workflow Toolbar inside Canvas
      var totalSec = 0;
      book.steps.forEach(function (s) { totalSec += estimateStepSec(s, libMap); });
      var topBar = h("div", { class: "pbf-canvas-top" },
        h("div", { class: "row", style: { gap: "8px", flexWrap: "wrap" } },
          h("strong", { class: "pbf-canvas-title", text: book.name }),
          h("span", { class: "badge b-grey", text: book.steps.length + (book.steps.length === 1 ? " node" : " nodes") }),
          h("span", { class: "badge b-ok", text: "~" + fmtSeconds(totalSec) })
        ),
        h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } },
          h("button", {
            type: "button", class: "btn sm",
            title: "Snap all nodes back to clean pipeline spacing",
            onclick: function () {
              resetBookLayout(book.name);
              render();
              setTimeout(function () { fitCanvasToBook(book); }, 15);
              GL.toast("Nodes auto-arranged.", "ok", 1600);
            }
          }, "Auto-Arrange"),
          h("button", {
            type: "button", class: "btn sm",
            onclick: function () {
              selectedKind = "palette";
              paletteInsertIndex = book.steps.length;
              render();
            }
          }, GL.icon(GL.ICONS.plus, 13), "Add Node"),
          h("button", {
            type: "button", class: "btn sm primary",
            onclick: function () { openTestRunDrawer(book); }
          }, GL.icon(GL.ICONS.play, 13), "Test Run")
        )
      );

      // Bottom-left Camera Controls Pill
      zoomLabelEl = h("button", {
        type: "button",
        class: "pbf-cam-btn mono",
        title: "Reset zoom to 100%",
        onclick: function () { setZoomAt(1); }
      }, Math.round(zoom * 100) + "%");

      var camBar = h("div", {
        class: "pbf-cam-bar",
        role: "group",
        "aria-label": "Canvas camera controls",
        title: "Drag empty space to pan · Drag nodes to move · Ctrl+Wheel to zoom"
      },
        h("button", {
          type: "button", class: "pbf-cam-btn", title: "Zoom out", "aria-label": "Zoom out",
          onclick: function () { setZoomAt(zoom / 1.18); }
        }, "−"),
        zoomLabelEl,
        h("button", {
          type: "button", class: "pbf-cam-btn", title: "Zoom in", "aria-label": "Zoom in",
          onclick: function () { setZoomAt(zoom * 1.18); }
        }, "+"),
        h("button", {
          type: "button", class: "pbf-cam-btn", title: "Fit entire workflow in view",
          onclick: function () { fitCanvasToBook(book); }
        }, "Fit")
      );

      viewportEl = h("div", {
        class: "pbf-viewport",
        "aria-label": "Playbook visual workflow canvas"
      }, topBar, worldEl, camBar);

      attachViewportInteractions(viewportEl, book);
      redrawWires(book);
      syncCameraTransform();
      return viewportEl;
    }

    // ---- Classic Step-List Fallback View (with upgraded category pills) -----------------------------------------------------
    function buildStepListView(books) {
      var list = h("div", { class: "cards-grid" });
      books.forEach(function (card) {
        var st = h("span", { class: "small muted" });
        var nameInp = h("input", {
          type: "text", "aria-label": "Playbook name", value: card.name, placeholder: "(unnamed)", disabled: !card.head,
          style: { fontWeight: 700, fontSize: "1.02rem", maxWidth: "300px" },
          onchange: function () {
            var v = nameInp.value.trim();
            if (!v) { nameInp.value = card.name; GL.toast("Playbook name cannot be empty.", "bad"); return; }
            updateStepField(card.head, "playbook", v, st);
          }
        });
        var stepsWrap = h("div", { class: "pb-steps" });
        card.steps.forEach(function (s, i) {
          var ss = h("span", { class: "small muted" });
          var curTask = String(s.task || "");
          var taskOpts = libRows.map(function (r) { return r.name; }).filter(Boolean);
          var taskSel = h("select", {
            "aria-label": "Task for step " + (i + 1),
            onchange: function () { updateStepField(s, "task", taskSel.value, ss); }
          },
            h("option", { value: "", selected: !curTask, text: "(Pick library task...)" }),
            (curTask && taskOpts.indexOf(curTask) < 0) ? h("option", { value: curTask, selected: true, text: curTask }) : null,
            taskOpts.map(function (tName) { return h("option", { value: tName, selected: tName === curTask, text: tName }); })
          );
          var val = h("input", {
            type: "text", class: "pb-col-val", "aria-label": "Value for step " + (i + 1),
            placeholder: "Target URL or value (blank = inherit)", value: s.value || "",
            onchange: function () { updateStepField(s, "value", val.value.trim(), ss); }
          });
          var dur = h("input", {
            type: "text", "aria-label": "Seconds for step " + (i + 1),
            placeholder: "Sec", value: s.duration_s || "",
            onchange: function () { updateStepField(s, "duration_s", dur.value.trim(), ss); }
          });
          var note = h("input", {
            type: "text", class: "pb-col-note", "aria-label": "Note for step " + (i + 1),
            placeholder: "Note (optional)", value: s.note || "",
            onchange: function () { updateStepField(s, "note", note.value.trim(), ss); }
          });
          stepsWrap.appendChild(h("div", { class: "pb-step-row" },
            h("span", { class: "step-num-pill", text: String(i + 1).padStart(2, "0") }),
            taskSel, val, dur, note,
            h("div", { class: "row pb-col-acts", style: { gap: "3px", flexWrap: "nowrap" } },
              ss,
              h("button", { type: "button", class: "icon-btn", disabled: i === 0, title: "Move up", "aria-label": "Move step up", onclick: function () { swapSteps(card, s, card.steps[i - 1]); } }, GL.icon(GL.ICONS.up, 15)),
              h("button", { type: "button", class: "icon-btn", disabled: i === card.steps.length - 1, title: "Move down", "aria-label": "Move step down", onclick: function () { swapSteps(card, s, card.steps[i + 1]); } }, GL.icon(GL.ICONS.down, 15)),
              h("button", { type: "button", class: "icon-btn del", title: "Delete step", "aria-label": "Delete step", onclick: function () { deleteStep(card, s); } }, GL.icon(GL.ICONS.trash, 15))
            )
          ));
        });
        list.appendChild(h("div", { class: "card" },
          h("div", { class: "row spread" },
            h("div", { class: "row", style: { gap: "8px" } },
              nameInp,
              h("span", { class: "badge b-grey", text: card.steps.length + (card.steps.length === 1 ? " step" : " steps") }),
              st
            ),
            h("div", { class: "row", style: { gap: "6px" } },
              h("button", {
                type: "button", class: "btn sm",
                onclick: function () {
                  activeBookName = card.name;
                  viewMode = "canvas";
                  render();
                  setTimeout(function () { fitCanvasToBook(card); }, 15);
                }
              }, GL.icon(GL.ICONS.layers, 14), "Open in Flow Canvas"),
              h("button", { type: "button", class: "btn sm", onclick: function () { insertStepAt(card, card.steps.length, (libRows[0] && libRows[0].name) || ""); } }, GL.icon(GL.ICONS.plus, 14), "Add Step"),
              h("button", { type: "button", class: "btn sm", onclick: function () { openTestRunDrawer(card); } }, GL.icon(GL.ICONS.play, 13), "Test Run"),
              card.head ? h("button", { type: "button", class: "btn sm danger", onclick: function () { deletePlaybook(card); } }, "Delete") : null
            )
          ),
          stepsWrap
        ));
      });
      return list;
    }

    function render() {
      modeCanvasBtn.classList.toggle("active", viewMode === "canvas");
      modeListBtn.classList.toggle("active", viewMode === "list");
      modeCanvasBtn.setAttribute("aria-pressed", viewMode === "canvas" ? "true" : "false");
      modeListBtn.setAttribute("aria-pressed", viewMode === "list" ? "true" : "false");

      GL.clear(hostWrap);
      var books = parseBooks();
      if (!books.length) {
        hostWrap.appendChild(h("div", { class: "card", style: { padding: "28px", textAlign: "center" } },
          h("h2", { style: { marginBottom: "6px" }, text: "Build Your First Playbook Workflow" }),
          h("p", { class: "muted", style: { maxWidth: "520px", margin: "0 auto 18px" }, text: "Chain multiple cloud-phone actions into a visual node pipeline, or launch one of the starter workflows below in one click." }),
          h("div", { class: "row", style: { justifyContent: "center", gap: "10px", flexWrap: "wrap" } },
            h("button", { type: "button", class: "btn primary", onclick: function () { createNewPlaybook(); } }, GL.icon(GL.ICONS.plus, 15), "Blank Workflow"),
            STARTER_TEMPLATES.map(function (tpl) {
              return h("button", { type: "button", class: "btn", onclick: function () { applyStarterTemplate(tpl); } }, tpl.name);
            })
          )
        ));
        return;
      }

      if (viewMode === "list") {
        hostWrap.appendChild(buildStepListView(books));
        return;
      }

      var book = currentBook(books);
      hostWrap.appendChild(h("div", { class: "pbf-studio" + (railOpen ? " rail-open" : "") },
        buildRail(books, book),
        buildCanvas(book),
        buildInspector(book)
      ));
    }

    modeCanvasBtn.onclick = function () {
      if (viewMode === "canvas") return;
      viewMode = "canvas";
      render();
      var b = currentBook();
      if (b) setTimeout(function () { fitCanvasToBook(b); }, 15);
    };
    modeListBtn.onclick = function () {
      if (viewMode === "list") return;
      viewMode = "list";
      render();
    };

    function onKeyDown(e) {
      if (e.code === "Space" && !isDraggingNode) {
        var ae = document.activeElement;
        var inField = ae && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA" || ae.tagName === "SELECT" || ae.isContentEditable);
        if (!inField) spaceHeld = true;
      }
    }
    function onKeyUp(e) {
      if (e.code === "Space") spaceHeld = false;
    }
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);

    box.append(
      GL.pageHead(
        "Playbooks",
        "Visual node workflow studio for multi-step cloud-phone sequences usable in Daily Routine and 1-Click Tasks.",
        h("div", { class: "row", style: { gap: "8px", flexWrap: "wrap" } },
          modeToggle,
          GL.helpBtn ? GL.helpBtn("Playbooks", "Guide") : null,
          h("button", { type: "button", class: "btn primary", onclick: function () { createNewPlaybook(); } }, GL.icon(GL.ICONS.plus, 15), "New Playbook")
        )
      ),
      hostWrap
    );

    reload({ fit: true });
    return function () {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  };
})();
