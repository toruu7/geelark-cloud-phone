// Automated 24-Route + Drawer + Button Frontend Smoke & Undeclared-Global Guard (invoked by tests/test_dashboard.py)
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const STATIC_DIR = path.resolve(__dirname, "..", "dashboard", "static");
const SCRIPTS_ORDER = [
  "theme.js",
  "core.js",
  "ux_upgrades.js",
  "table.js",
  "pages_a.js",
  "pages_b.js",
  "playbooks_flow.js",
  "pages_c.js",
  "workspace.js",
  "app.js",
];

class MockClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  _sync() { this.el._className = Array.from(this.set).join(" "); }
  _load(cls) { this.set = new Set(String(cls || "").split(/\s+/).filter(Boolean)); }
  add(...names) { names.forEach(n => { if (n) this.set.add(n); }); this._sync(); }
  remove(...names) { names.forEach(n => this.set.delete(n)); this._sync(); }
  toggle(name, force) {
    const has = this.set.has(name);
    const add = force !== undefined ? !!force : !has;
    if (add) this.set.add(name); else this.set.delete(name);
    this._sync();
    return add;
  }
  contains(name) { return this.set.has(name); }
}

class MockElement {
  constructor(tag) {
    this.tagName = String(tag || "DIV").toUpperCase();
    this.nodeType = 1;
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this.style = {};
    this.dataset = {};
    this.listeners = {};
    this._className = "";
    this.classList = new MockClassList(this);
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this._text = "";
    this.scrollHeight = 48;
    this.scrollTop = 0;
    this.scrollLeft = 0;
    this.clientWidth = 800;
    this.clientHeight = 600;
  }
  get isConnected() { return true; }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get className() { return this._className; }
  set className(v) { this._className = String(v || ""); this.classList._load(this._className); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map(c => (typeof c === "string" ? c : c.textContent)).join("");
  }
  set textContent(v) {
    this.children = [];
    this._text = v === null || v === undefined ? "" : String(v);
  }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k === "class") this.className = v;
    if (k === "id") this.id = String(v);
    if (k === "value") this.value = String(v);
  }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(child) {
    if (child === null || child === undefined) return child;
    if (typeof child === "string" || typeof child === "number") {
      const t = new MockElement("#text");
      t._text = String(child);
      t.parentNode = this;
      this.children.push(t);
      return t;
    }
    if (child.tagName === "#FRAGMENT") {
      child.children.slice().forEach(c => this.appendChild(c));
      return child;
    }
    if (child.parentNode && child.parentNode.children) {
      const i = child.parentNode.children.indexOf(child);
      if (i >= 0) child.parentNode.children.splice(i, 1);
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  append(...kids) { kids.forEach(k => { if (k !== null && k !== undefined) this.appendChild(k); }); }
  insertBefore(node, ref) {
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx < 0) return this.appendChild(node);
    node.parentNode = this;
    this.children.splice(idx, 0, node);
    return node;
  }
  removeChild(child) {
    const i = this.children.indexOf(child);
    if (i >= 0) { this.children.splice(i, 1); child.parentNode = null; }
    return child;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  replaceChildren(...kids) { this.children = []; this._text = ""; this.append(...kids); }
  addEventListener(ev, fn) {
    if (!this.listeners[ev]) this.listeners[ev] = [];
    this.listeners[ev].push(fn);
  }
  removeEventListener(ev, fn) {
    if (!this.listeners[ev]) return;
    this.listeners[ev] = this.listeners[ev].filter(f => f !== fn);
  }
  dispatchEvent(evObj) {
    const ev = evObj.type;
    const list = (this.listeners[ev] || []).slice();
    if (typeof this["on" + ev] === "function") list.unshift(this["on" + ev]);
    list.forEach(fn => fn.call(this, Object.assign({ currentTarget: this, target: this, preventDefault(){}, stopPropagation(){} }, evObj)));
  }
  focus() {}
  blur() {}
  select() {}
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatchEvent({ type: "close" }); }
  click() { this.dispatchEvent({ type: "click" }); }
  scrollIntoView() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 200, bottom: 40, width: 200, height: 40 }; }
  setPointerCapture() {}
  releasePointerCapture() {}
  matches(sel) {
    if (!sel) return false;
    return sel.split(",").some(part => {
      const s = part.trim();
      if (!s) return false;
      if (s.startsWith("#")) return this.id === s.slice(1);
      if (s.startsWith(".")) return this.classList.contains(s.slice(1));
      return this.tagName === s.toUpperCase();
    });
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (cur.matches && cur.matches(sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    const visit = (node) => {
      (node.children || []).forEach(ch => {
        if (ch.matches && ch.matches(sel)) out.push(ch);
        visit(ch);
      });
    };
    visit(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const docEl = new MockElement("html");
const headEl = new MockElement("head");
const bodyEl = new MockElement("body");
const rootEl = new MockElement("div"); rootEl.id = "root";
const toastsEl = new MockElement("div"); toastsEl.id = "toasts";
const listsEl = new MockElement("div"); listsEl.id = "lists";
bodyEl.append(rootEl, toastsEl, listsEl);
docEl.append(headEl, bodyEl);

const SAMPLE_TABLES = {
  phones: [{ id: 1, enabled: true, label: "P01", type: "cloud", phone_id: "642101", group: "Watch 1", google_account: "demo@example.com", engage_ready: true, engage_note: "ok", proxy: "socks5://***@198.51.100.11:1080", proxy_location: "USA", youtube_channel: "Olivia Tech" }],
  personas: [{ id: 1, created: true, active_on_phone: true, phone: "P01", slot: "Slot 1 - Main", wave: "Wave 1", region: "USA", channel_name: "Olivia Tech", handle: "@olivia", warmup_keywords: "crm, ai", notes: "" }],
  warmup: [{ id: 1, enabled: true, phone: "P01", phone_id: "642101", videos_or_min: "5", keywords: "crm, ai", status: "Completed", duration_s: "120", phone_state: "Shut down", youtube_shot: "demo_run/shot.png", persona_channel: "Olivia Tech" }],
  trials: [
    { id: 1, enabled: true, phone: "P01", app: "Zoho CRM", offer_url: "https://www.youtube.com/watch?v=zu_rBFlMTeY | #2", otp_inbox: "google_sso", status: "active", evidence: "run_1/proof.png", claimed_at: "2026-12-19", note: "verified" },
    { id: 2, enabled: true, phone: "P02", app: "Zoho Desk", offer_url: "https://example.com", otp_inbox: "mail.tm", status: "handoff_needed", note: "gate" },
  ],
  handoff: [
    { id: 1, done: false, phone: "P01", channel: "Olivia Tech", video_link: "https://example.com", what_to_do: "[Email OTP Handoff - Zoho Desk] Enter OTP", qa_status: "Waiting", trial_id: 2, phone_id: "642101", lease_state: "handoff_open", hold_expires_at: new Date(Date.now() + 300000).toISOString(), claimed_by: "admin", screenshot: "run_1/gate.png", temp_email: "a@mail.example", otp_or_link: "123456" },
  ],
  videos: [
    { id: 1, enabled: true, phone: "P01", action: "like+comment", video_link: "https://www.youtube.com/watch?v=zu_rBFlMTeY", comment: "Solid breakdown of routing timers at 02:14 for small support teams.", status: "review_ready", summary: "Summary text", evidence: "02:14 - routing table", alternatives: "Alt one at 01:10 is clear enough for new teams. || Alt two at 04:22 shows practical SLA rules." },
    { id: 2, enabled: true, phone: "P01", action: "like", video_link: "https://www.youtube.com/watch?v=OHbdyRtHoGU", status: "approved" },
  ],
  feed: [{ id: 1, enabled: true, phone: "", video_link: "https://www.youtube.com/watch?v=zu_rBFlMTeY", note: "Pool" }],
  manual: [{ id: 1, queue: true, phone: "P01", task: "Watch YouTube video", value: "https://www.youtube.com/watch?v=zu_rBFlMTeY", duration_s: "90", status: "queued" }],
  routine: [{ id: 1, enabled: true, phone: "Watch 1", task: "Watch routine", value: "https://www.youtube.com/watch?v=zu_rBFlMTeY", duration_s: "90", note: "Daily" }],
  playbooks: [
    { id: 1, playbook: "Watch routine", task: "Open YouTube", value: "", duration_s: "", note: "step 1" },
    { id: 2, playbook: "Watch routine", task: "Watch YouTube video", value: "", duration_s: "90", note: "step 2" },
  ],
  library: [
    { id: 1, name: "Open YouTube", action: "open-app", params_template: '{"name":"youtube"}', value_hint: "", description: "Opens YT", category: "Open and close apps" },
    { id: 2, name: "Watch YouTube video", action: "flow", params_template: "{}", value_hint: "URL", description: "Watches YT", category: "YouTube" },
  ],
  qa_targets: [{ id: 1, enabled: true, service: "Zoho CRM", video_link: "https://www.youtube.com/watch?v=zu_rBFlMTeY", link_num: "2", affiliate_url: "https://example.com", preferred_slot: "Slot 2 - Business", times_tested: "3" }],
  proxies: [{ id: 1, enabled: true, scheme: "socks5", server: "198.51.100.11", port: "1080", location: "USA", status: "ok", assigned_phone: "P01", last_checked: "2026-12-19" }],
};

function mockApiResponse(urlStr, opts) {
  const u = String(urlStr).split("?")[0];
  if (u === "/api/me") return { ok: true, logged_in: true, user: { id: 1, username: "admin", display_name: "Admin", role: "admin" }, server_now_ms: Date.now() };
  if (u === "/api/config") return { ok: true, geelark_token: true, gemini_key: true, trial_imap: false, runner_mode: "integrated", user: { id: 1, username: "admin", display_name: "Admin", role: "admin" }, agent: { connected: true, backend: "antigravity_cli", label: "Antigravity CLI", models: ["flash", "pro", "flash_lite"] } };
  if (u === "/api/lookups") return {
    ok: true, phones: ["P01", "P02"], groups: ["Watch 1"], targets: ["P01", "P02", "Watch 1"],
    tasks: ["Open YouTube", "Watch YouTube video"],
    library: SAMPLE_TABLES.library,
    playbooks: ["Watch routine"], actions: ["open-app", "flow", "sleep"], categories: ["YouTube", "Open and close apps"],
    accounts: ["Slot 1 - Main"], persona_slots: ["Slot 1 - Main", "Slot 2 - Business"],
    personas_by_phone: { P01: [{ slot: "Slot 1 - Main", channel_name: "Olivia Tech", handle: "@olivia", active_on_phone: true }] },
    warmup_modes: ["Active on Phone"], warmup_platforms: ["YouTube", "TikTok"],
    otp_inboxes: ["google_sso", "mail.tm"], trial_statuses: ["", "active", "handoff_needed"],
    proxy_schemes: ["socks5", "http"], video_actions: ["like", "comment", "like+comment"], video_statuses: ["", "review_ready", "approved"],
  };
  if (u === "/api/overview") return {
    ok: true, status: "Active", next_run: "today at 09:00", batch: "2026-12-19", updated: "2026-12-19 13:00",
    runner: { mode: "integrated", alive: true, label: "Integrated HTTPS Worker" },
    budget: { used_min: 18.4, leased_min: 5.0, limit_min: 200, remaining_min: 176.6 },
    tiles: { tasks: 2, done: 1, failed: 0, skipped: 0, unfinished: 1, phones: 1, need_attention: 0, billed_minutes_today: 18.4 },
    counts: { phones: 2, videos_waiting: 1, handoff_open: 1, personas_created: 1, trials_expiring: 0 },
    alerts: [{ level: "warn", text: "1 open Handoff" }],
    phones: [{ phone: "P01", state: "running", done: 1, tasks: 2, first_problem: "" }],
  };
  if (u === "/api/health") return {
    ok: true,
    report: {
      checked_at: "2026-12-19T07:00:00Z", api_status: "ok", api_detail: "Plan active",
      summary: { healthy_phones: 2, proxy_issues: 0, swapped: 0, unused_spares: 1, not_ready: 0 },
      phones: [{ phone: "P01", status: "healthy", proxy: "socks5://198.51.100.11:1080", outbound_ip: "198.51.100.11", ready: true, note: "OK" }],
      issues: [],
    },
  };
  if (u === "/api/users") return { ok: true, users: [{ id: 1, username: "admin", display_name: "Admin", role: "admin", enabled: true, last_login_at: "2026-12-19" }, { id: 2, username: "sarah", display_name: "Sarah", role: "operator", enabled: true }] };
  if (u === "/api/audit") return { ok: true, total: 1, rows: [{ id: 1, timestamp: "2026-12-19T07:00:00Z", username: "admin", role: "admin", event_type: "login_ok", resource: "admin", detail: "", client_ip: "127.0.0.1" }] };
  if (u === "/api/settings") return { ok: true, rows: [{ key: "run_time", value: "09:00", help: "Daily start" }, { key: "paused", value: "FALSE", help: "Pause" }, { key: "daily_phone_minutes", value: "200", help: "Cap" }] };
  if (u.startsWith("/api/docs/")) return { ok: true, title: "Guide", markdown: "# Guide\n\n## Section\n\n![Shot](../dashboard/static/guide/01_overview_and_navigation.png \"Caption\")\n\n- **Step 1**: Click `#/overview`." };
  if (u === "/api/phone_peek") return {
    ok: true,
    phone: { id: 1, label: "P01", enabled: true, type: "cloud", group: "Watch 1", engage_ready: true, engage_note: "ok", youtube_channel: "Olivia Tech", proxy_location: "USA", proxy_display: "socks5://198.51.100.11:1080", phone_id: "642101", live_state: "ready" },
    active_persona: { id: 1, slot: "Slot 1 - Main", channel_name: "Olivia Tech", handle: "@olivia", created: true, active_on_phone: true },
    quotas: { likes_used: 1, likes_limit: 4, comments_used: 0, comments_limit: 2, billed_min_today: 18.4 },
    lease: { handoff_id: 1, state: "handoff_open", claimed_by: "admin" },
    running_task: { task: "Watch YouTube video", value: "https://youtube.com" },
    pending_count: 1,
    recent_tasks: [{ task_id: "t1", task: "Like video", status: "success", result: "Liked", when: "2026-12-19T07:00:00Z" }],
    screenshot: { url: "/api/artifacts/shots/run_1/shot.png", source: "Like video", timestamp: "2026-12-19T07:00:00Z" },
    can_power_off: true, can_live_capture: true,
  };
  if (u === "/api/schedule_timeline") return {
    ok: true, mode: "routine", today: "2026-12-19", timezone: "Asia/Dhaka", now_min: 560, run_time: "09:00", run_time_min: 540,
    max_parallel: 3, stagger_s: 120, window: [520, 680],
    lanes: [{ phone: "P01", wave: 1, tasks: 2, start_min: 540, end_min: 558, duration_min: 18, state: "running", label: "2 tasks · ~18m" }],
  };
  if (u === "/api/proofs") return {
    ok: true, today: "2026-12-19", total: 1,
    items: [{ url: "/api/artifacts/shots/run_1/shot.png", phone: "P01", kind: "engagement", title: "Like video", subtitle: "ok", timestamp: "2026-12-19T07:00:00Z", channel: "Olivia Tech" }],
  };
  if (u === "/api/chat/sessions") {
    if (opts && opts.method === "POST") {
      return {
        ok: true,
        agent: { connected: true, label: "Antigravity CLI", models: ["flash", "pro", "flash_lite"] },
        session: { id: 1, title: "Test thread", model: "flash", status: "idle" },
        messages: [{ id: 1, role: "user", content: "Status", status: "done", tools: [] }],
      };
    }
    return {
      ok: true, agent: { connected: true, label: "Antigravity CLI", models: ["flash", "pro", "flash_lite"] },
      sessions: [{ id: 1, title: "Test thread", preview: "Queued task", model: "flash", status: "idle", badge: "1 tool", updated_at: "2026-12-19T07:00:00Z" }],
    };
  }
  if (u.startsWith("/api/chat/sessions/")) return {
    ok: true, agent: { connected: true, label: "Antigravity CLI", models: ["flash", "pro", "flash_lite"] },
    session: { id: 1, title: "Test thread", model: "flash", status: "idle" },
    messages: [{ id: 1, role: "user", content: "Status", status: "done", tools: [] }, { id: 2, role: "assistant", content: "All good.", status: "done", tools: ["dashboard.cli status"] }],
  };
  if (u.startsWith("/api/log/")) return {
    ok: true, total: 1,
    rows: [{ id: 1, seq: 1, timestamp: "2026-12-19T07:00:00Z", date: "2026-12-19", run_id: "r1", task_id: "t1", phone: "P01", device: "cloud:642101", task: "Like video", action: "flow", status: "success", message: "Liked", result: "ok", duration_s: 14.2, minutes: 2.1, cost: 0.014, currency: "USD", total: 2, success: 2, failed: 0, tasks: 2, done: 2, restarts: 0, created_by: "admin" }],
  };
  if (u.startsWith("/api/table/")) {
    const parts = u.slice("/api/table/".length).split("/");
    const tbl = parts[0];
    return { ok: true, id: 99, server_now_ms: Date.now(), rows: (SAMPLE_TABLES[tbl] || []).map(x => Object.assign({}, x)) };
  }
  if (u === "/api/action/preflight") return { ok: true, phones_count: 1, phones: ["P01"], tasks_count: 1, est_minutes: 2.1, budget: { used_min: 18.4, limit_min: 200, remaining_now_min: 181.6, remaining_after_min: 179.5 }, conflicts: [] };
  if (u.startsWith("/api/action/")) return { ok: true, enqueued: 1, scheduled: 1, updated: 1, queued: 1, plan: [{ phone: "P01", task: "Watch", value: "https://youtube.com", action: "flow" }], problems: [], result: { drafted: 1, plan: [] } };
  return { ok: true };
}

const errors = [];
const sandbox = {
  console,
  setTimeout: (fn, ms, ...args) => {
    if ((ms || 0) <= 50) {
      try { fn(...args); } catch (e) { errors.push(`setTimeout error: ${e.stack || e}`); }
    }
    return 1;
  },
  clearTimeout: () => {},
  setInterval: () => 1,
  clearInterval: () => {},
  requestAnimationFrame: (fn) => { try { fn(); } catch (e) { errors.push(`rAF error: ${e.stack || e}`); } return 1; },
  localStorage: { _m: {}, getItem(k){ return this._m[k] || null; }, setItem(k,v){ this._m[k] = String(v); }, removeItem(k){ delete this._m[k]; } },
  location: { hash: "#/overview", origin: "http://127.0.0.1:8787", reload(){} },
  history: { replaceState(){} },
  navigator: { clipboard: { writeText: () => Promise.resolve() } },
  URL: { createObjectURL: () => "blob:mock", revokeObjectURL: () => {} },
  Blob: class { constructor(parts){ this.parts = parts; } },
  Event: class { constructor(type){ this.type = type; } },
  CustomEvent: class { constructor(type, init){ this.type = type; this.detail = init && init.detail; } },
  matchMedia: () => ({ matches: false, addEventListener(){} }),
  addEventListener: () => {},
  removeEventListener: () => {},
  scrollTo: () => {},
  innerWidth: 1440,
  innerHeight: 900,
  fetch: (url, opts) => {
    const data = mockApiResponse(url, opts);
    return Promise.resolve({
      status: 200,
      ok: true,
      headers: { get: () => "application/json" },
      text: () => Promise.resolve(JSON.stringify(data)),
      json: () => Promise.resolve(data),
    });
  },
  document: {
    documentElement: docEl,
    head: headEl,
    body: bodyEl,
    activeElement: bodyEl,
    visibilityState: "visible",
    title: "GeeLark",
    createElement: (t) => new MockElement(t),
    createElementNS: (ns, t) => new MockElement(t),
    createTextNode: (txt) => { const n = new MockElement("#text"); n._text = String(txt); return n; },
    createDocumentFragment: () => new MockElement("#FRAGMENT"),
    getElementById: (id) => docEl.querySelector("#" + id),
    querySelector: (s) => docEl.querySelector(s),
    querySelectorAll: (s) => docEl.querySelectorAll(s),
    addEventListener: (ev, fn) => docEl.addEventListener(ev, fn),
    removeEventListener: (ev, fn) => docEl.removeEventListener(ev, fn),
  },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;

vm.createContext(sandbox);
for (const file of SCRIPTS_ORDER) {
  const code = fs.readFileSync(path.join(STATIC_DIR, file), "utf8");
  vm.runInContext(code, sandbox, { filename: file });
}

async function flushPromises() {
  for (let i = 0; i < 8; i++) {
    await new Promise(r => setImmediate(r));
  }
}

(async () => {
  await flushPromises();
  const GL = sandbox.GL;
  GL.state.config = mockApiResponse("/api/config");
  GL.lookups = mockApiResponse("/api/lookups");

  const pageNames = Object.keys(GL.pages);
  if (pageNames.length < 23) {
    console.error("Expected at least 23 registered routes, got:", pageNames.length);
    process.exit(1);
  }

  for (const role of ["admin", "operator"]) {
    GL.state.user = { id: role === "admin" ? 1 : 2, username: role, display_name: role, role };
    for (const route of pageNames) {
      const box = new MockElement("div");
      rootEl.replaceChildren(box);
      sandbox.location.hash = "#/" + route;
      let cleanup = null;
      try {
        cleanup = GL.pages[route](box);
        await flushPromises();
      } catch (e) {
        errors.push(`[${role}] Route #/${route} threw synchronously: ${e.stack || e}`);
      }
      const txt = box.textContent;
      const errMatch = txt.match(/(This page hit a problem|Could not load [A-Za-z &]+|is not defined|Cannot read properties of)/i);
      if (errMatch) {
        errors.push(`[${role}] Route #/${route} rendered error banner: "${txt.slice(0, 220)}"`);
      }

      const buttons = box.querySelectorAll("button");
      for (const btn of buttons.slice(0, 20)) {
        const label = (btn.textContent || "").trim();
        try {
          btn.click();
          await flushPromises();
          bodyEl.querySelectorAll(".copilot-drawer-backdrop, .cmdk-backdrop, .modal-backdrop, dialog").forEach(b => b.remove());
        } catch (e) {
          errors.push(`[${role}] Route #/${route} button "${label}" threw: ${e.stack || e}`);
        }
      }

      const checkboxes = box.querySelectorAll("input");
      for (const inp of checkboxes.slice(0, 8)) {
        if (inp.attrs.type === "checkbox") {
          try {
            inp.checked = !inp.checked;
            inp.dispatchEvent({ type: "change" });
            await flushPromises();
          } catch (e) {
            errors.push(`[${role}] Route #/${route} checkbox threw: ${e.stack || e}`);
          }
        }
      }

      if (typeof cleanup === "function") {
        try { cleanup(); } catch (e) { errors.push(`[${role}] Route #/${route} cleanup threw: ${e.stack || e}`); }
      }
    }
  }

  for (const [name, fn] of [
    ["openDevicePeek", () => GL.openDevicePeek("P01")],
    ["openHelpDrawer", () => GL.openHelpDrawer("Handoff")],
    ["openActivityDrawer", () => GL.openActivityDrawer()],
    ["openCommandPalette", () => GL.openCommandPalette()],
    ["openCopilotDrawer", () => GL.openCopilotDrawer && GL.openCopilotDrawer()],
  ]) {
    try {
      fn();
      await flushPromises();
    } catch (e) {
      errors.push(`Global drawer ${name} threw: ${e.stack || e}`);
    }
  }

  if (errors.length) {
    console.error("FRONTEND_SMOKE_ERRORS:", errors.length);
    errors.forEach(e => console.error(" -", e));
    process.exit(1);
  }
  console.log("FRONTEND_SMOKE_OK:", pageNames.length, "routes verified across admin & operator");
})();
