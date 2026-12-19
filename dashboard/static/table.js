/* Editable table: behaves like a spreadsheet, saves each changed cell on its own. */
(function () {
  "use strict";
  var h = GL.h;

  GL.EditableTable = function (o) {
    var tbl = { rows: [], selected: function () { return tbl.rows.filter(function (r) { return r._sel; }); } };
    var wrap = h("div", { class: "table-wrap" });
    var addBtn = h("button", { type: "button", class: "btn", onclick: function () { tbl.add(); } }, o.addLabel || "Add a row");
    tbl.el = h("div", null, wrap, h("div", { class: "row gap-top" }, addBtn, o.footer || null));
    var url = "/api/table/" + o.name;
    var pending = [];                                  // saves that have not landed yet: a reload or a row action waits for them
    tbl.flush = function () { return Promise.all(pending.slice()); };

    function setState(tr, kind, text) {
      var td = tr.querySelector(".state"); if (!td) return;
      td.className = "state " + (kind || ""); td.textContent = text || "";
      if (kind === "saved") setTimeout(function () { if (td.classList.contains("saved")) { td.textContent = ""; td.className = "state"; } }, 1800);
    }

    function save(row, tr, col, el, value) {
      var old = row[col.key];
      var same = col.type === "bool" ? !!old === !!value : String(old === null || old === undefined ? "" : old) === String(value);
      if (same) return;
      setState(tr, "saving", "Saving...");
      var body = {}; body[col.key] = value;
      var job = row._chain = (row._chain || Promise.resolve()).then(function () { return GL.api("PUT", url + "/" + row.id, body); }).then(function () {
        row[col.key] = value; setState(tr, "saved", "Saved");
        if (o.afterSave) o.afterSave(row, col, tr);
      }, function (e) {
        if (col.type === "bool") el.checked = !!old; else { el.value = old === null || old === undefined ? "" : old; if (el.tagName === "TEXTAREA") GL.autosize(el); }
        setState(tr, "error", "Not saved");
        var typed = col.type === "bool" ? "" : ' Your text was: "' + String(value).slice(0, 200) + '"';
        GL.toast("Could not save " + (col.label || col.key) + ". " + e.message + typed, "bad");
      });
      pending.push(job);
      job.then(function () { pending.splice(pending.indexOf(job), 1); });
    }

    tbl.save = save;

    function cell(row, tr, col) {
      var td = h("td", { class: (col.cls || "") });
      var v = row[col.key]; if (v === null || v === undefined) v = "";
      var label = col.label + (o.rowLabel ? " (" + o.rowLabel(row) + ")" : "");
      if (col.render) { var r = col.render(row, td, tbl); if (r) td.appendChild(r); if (col.sys) td.classList.add("sys"); return td; }
      if (col.type === "bool") {
        td.classList.add("center");
        var cb = h("input", { type: "checkbox", checked: !!v, "aria-label": label, onchange: function () { save(row, tr, col, cb, cb.checked); } });
        td.appendChild(cb);
      } else if (col.type === "readonly" || col.type === "badge") {
        td.classList.add("sys");
        td.appendChild(col.type === "badge" ? GL.badge(v, col.empty) : h("div", { class: "cell-text", text: String(v) }));
      } else if (col.type === "select") {
        var opts = typeof col.options === "function" ? col.options() : col.options;
        var sel = h("select", { "aria-label": label, onchange: function () { save(row, tr, col, sel, sel.value); } });
        var list = opts.slice(); if (list.indexOf(String(v)) < 0) list.unshift(String(v));
        list.forEach(function (x) { sel.appendChild(h("option", { value: x, selected: String(x) === String(v), text: x === "" ? "(none)" : x })); });
        td.appendChild(sel);
      } else if (col.type === "area") {
        var ta = h("textarea", { rows: 1, "aria-label": label, placeholder: col.placeholder || "", class: col.mono ? "mono" : "", value: String(v),
          onchange: function () { save(row, tr, col, ta, ta.value); },
          oninput: function () { GL.autosize(ta); },
          onkeydown: function (e) { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ta.blur(); } } });
        td.appendChild(ta);
        setTimeout(function () { GL.autosize(ta); }, 0);
        row._autos = row._autos || []; row._autos.push(ta);
      } else {
        var inp = h("input", { type: "text", "aria-label": label, placeholder: col.placeholder || "", value: String(v), class: col.mono ? "mono" : "",
          list: col.list || null, autocomplete: "off",
          onchange: function () { save(row, tr, col, inp, inp.value); },
          onkeydown: function (e) { if (e.key === "Enter") { e.preventDefault(); inp.blur(); } } });
        td.appendChild(inp);
      }
      return td;
    }

    function buildRow(row) {
      var tr = h("tr");
      var cls = o.rowClass ? o.rowClass(row) : ""; if (cls) tr.className = cls;
      if (o.selectable) {
        var sc = h("input", { type: "checkbox", "aria-label": "Select this row", onchange: function () { row._sel = sc.checked; if (o.onSelect) o.onSelect(tbl); } });
        sc.checked = !!row._sel;
        tr.appendChild(h("td", { class: "center" }, sc));
      }
      o.columns.forEach(function (c) { tr.appendChild(cell(row, tr, c)); });
      var acts = h("td", { class: "acts" }, h("div", { class: "state" }));
      (o.rowActions || []).forEach(function (a) {
        if (a.show && !a.show(row)) return;
        acts.appendChild(h("button", { type: "button", class: "btn sm " + (a.kind || ""), title: a.title || "", onclick: function (e) {
          var b = e.currentTarget; if (b.disabled) return; b.disabled = true;
          tbl.flush().then(function () { return a.run(row, tbl, tr); }).then(function () { b.disabled = false; }, function (err) { b.disabled = false; GL.toast(err.message || String(err), "bad"); });
        } }, a.label));
      });
      if (o.canMove) {
        acts.appendChild(h("button", { type: "button", class: "icon-btn", title: "Move up", "aria-label": "Move this row up", onclick: function () { tbl.move(row, "up"); } }, GL.icon(GL.ICONS.up, 16)));
        acts.appendChild(h("button", { type: "button", class: "icon-btn", title: "Move down", "aria-label": "Move this row down", onclick: function () { tbl.move(row, "down"); } }, GL.icon(GL.ICONS.down, 16)));
      }
      acts.appendChild(h("button", { type: "button", class: "icon-btn del", title: "Delete this row", "aria-label": "Delete this row", onclick: function () { tbl.remove(row); } }, GL.icon(GL.ICONS.trash, 16)));
      tr.appendChild(acts);
      return tr;
    }

    tbl.render = function () {
      var top = wrap.scrollTop, left = wrap.scrollLeft;
      GL.clear(wrap);
      if (!tbl.rows.length) { wrap.appendChild(GL.empty(o.emptyTitle || "Nothing here yet", o.emptyText || "Use the button below to add the first row.")); return; }
      var thead = h("thead"), hr = h("tr");
      if (o.selectable) {
        var all = h("input", { type: "checkbox", "aria-label": "Select all rows", onchange: function () { tbl.rows.forEach(function (r) { r._sel = all.checked; }); tbl.render(); if (o.onSelect) o.onSelect(tbl); } });
        hr.appendChild(h("th", { class: "center", title: "Select rows" }, all));
      }
      o.columns.forEach(function (c) {
        hr.appendChild(h("th", { title: c.help || "", style: c.w ? { minWidth: c.w } : null, class: (c.type === "bool" ? "center" : "") }, c.label, c.hint ? h("span", { class: "hint", text: c.hint }) : null));
      });
      hr.appendChild(h("th", { class: "acts-h", text: "" }));
      thead.appendChild(hr);
      var tbody = h("tbody");
      (o.group ? o.group(tbl.rows, tbody, buildRow, o.columns.length + (o.selectable ? 1 : 0) + 1) : tbl.rows.forEach(function (r) { tbody.appendChild(buildRow(r)); }));
      wrap.appendChild(h("table", { class: "t" }, thead, tbody));
      wrap.scrollTop = top; wrap.scrollLeft = left;
      tbl.rows.forEach(function (r) { (r._autos || []).forEach(GL.autosize); });
    };

    tbl.reload = function () {
      return tbl.flush().then(function () { return GL.get(url); }).then(function (d) {
        var sel = {}; tbl.rows.forEach(function (r) { if (r._sel) sel[r.id] = true; });
        tbl.rows = d.rows.map(function (r) { r._sel = !!sel[r.id]; return r; });
        tbl.columnsFromServer = d.columns;
        tbl.render();
        if (o.onLoaded) o.onLoaded(tbl);
      }, function (e) {
        GL.clear(wrap).appendChild(GL.empty("Could not load this table", e.message));
      });
    };

    tbl.add = function (values) {
      var body = Object.assign({}, o.addDefaults || {}, values || {});
      return GL.api("POST", url, body).then(function (d) {
        return tbl.reload().then(function () {
          if (o.afterStructure) o.afterStructure();
          var trs = wrap.querySelectorAll("tbody tr:not(.cat)");
          var row = tbl.rows.filter(function (r) { return r.id === d.id; })[0];
          var idx = tbl.rows.indexOf(row);
          var tr = trs[idx] || trs[trs.length - 1];
          if (tr) { var f = tr.querySelector("input[type=text], textarea, select"); wrap.scrollTop = tr.offsetTop; if (f) f.focus(); }
          return d;
        });
      }, function (e) { GL.toast("Could not add a row. " + e.message, "bad"); });
    };

    tbl.remove = function (row) {
      return GL.confirm({ title: "Delete this row?", text: (o.rowLabel ? o.rowLabel(row) + ". " : "") + "This cannot be undone.", okText: "Delete", danger: true }).then(function (yes) {
        if (!yes) return;
        return GL.api("DELETE", url + "/" + row.id).then(function () { return tbl.reload(); }).then(function () { if (o.afterStructure) o.afterStructure(); },
          function (e) { GL.toast("Could not delete. " + e.message, "bad"); });
      });
    };

    tbl.move = function (row, dir) {
      return GL.api("POST", url + "/" + row.id + "/move", { direction: dir }).then(function () { return tbl.reload(); }, function (e) { GL.toast("Could not move the row. " + e.message, "bad"); });
    };

    return tbl;
  };

  // helper: plain read-only data table with a column spec [{key,label,help,kind,cls}]
  GL.dataTable = function (cols, rows) {
    var thead = GL.h("thead", null, GL.h("tr", null, cols.map(function (c) { return GL.h("th", { title: c.help || "", class: c.kind === "num" ? "num" : "" }, c.label); })));
    var tbody = GL.h("tbody");
    rows.forEach(function (r) {
      var tr = GL.h("tr", { class: r._cls || "" });
      cols.forEach(function (c) {
        var v = r[c.key]; if (v === null || v === undefined) v = "";
        var td = GL.h("td", { class: (c.kind === "num" ? "num " : "") + (c.kind === "time" || c.kind === "nowrap" ? "nowrap " : ""), style: c.kind === "clip" ? { minWidth: "220px" } : null });
        if (c.kind === "badge") td.appendChild(GL.badge(v));
        else if (c.kind === "time") td.textContent = GL.fmtTime(v);
        else if (c.kind === "num") td.textContent = v === "" ? "" : String(Math.round(Number(v) * 1000) / 1000);
        else if (c.kind === "clip") td.appendChild(GL.clipText(String(v)));
        else td.textContent = String(v);
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    return GL.h("div", { class: "table-wrap" }, GL.h("table", { class: "t" }, thead, tbody));
  };

  // Modern telemetry / activity feed renderer (replaces multi-column log spreadsheets with scannable structured cards,
  // while keeping GL.dataTable available for compact modal previews).
  GL.telemetryList = function (cfg, rows) {
    var list = GL.h("div", { class: "log-feed" });
    rows.forEach(function (r) {
      var cls = "log-row-card" + (r._cls ? (" " + r._cls) : "");
      var left = GL.h("div", { class: "log-row-left" });
      var right = GL.h("div", { class: "log-row-right" });
      var details = [];

      if (cfg.statusKey && r[cfg.statusKey] !== undefined && r[cfg.statusKey] !== null && r[cfg.statusKey] !== "") {
        left.appendChild(GL.badge(r[cfg.statusKey]));
      }
      if (cfg.phoneKey && r[cfg.phoneKey]) {
        left.appendChild(GL.h("span", { class: "phone-tag", text: String(r[cfg.phoneKey]) }));
      }
      if (cfg.channelKey && r[cfg.channelKey]) {
        left.appendChild(GL.h("span", { class: "channel-tag", text: String(r[cfg.channelKey]) }));
      }
      if (cfg.titleFn) {
        var titleText = cfg.titleFn(r);
        if (titleText) left.appendChild(GL.h("strong", { style: { color: "var(--ink)", fontSize: "0.94rem" }, text: titleText }));
      }
      (cfg.pills || []).forEach(function (p) {
        var val = typeof p === "function" ? p(r) : r[p.key];
        if (val !== undefined && val !== null && val !== "") {
          left.appendChild(GL.h("span", { class: "log-metric-chip", text: typeof p === "function" ? val : ((p.prefix || "") + val + (p.suffix || "")) }));
        }
      });

      (cfg.metrics || []).forEach(function (m) {
        var raw = r[m.key];
        if (raw === undefined || raw === null || raw === "") return;
        var txt = m.kind === "time" ? GL.fmtTime(raw) : (m.kind === "num" ? String(Math.round(Number(raw) * 1000) / 1000) : String(raw));
        right.appendChild(GL.h("span", { class: m.chip ? "log-metric-chip" : "" },
          m.label ? (m.label + ": ") : "",
          m.bold ? GL.h("b", { style: { color: "var(--ink)" }, text: txt + (m.unit || "") }) : (txt + (m.unit || ""))
        ));
      });

      (cfg.details || []).forEach(function (d) {
        var raw = r[d.key];
        if (raw === undefined || raw === null || String(raw).trim() === "") return;
        var rowEl = GL.h("div", { class: "log-detail-box" });
        if (d.label) rowEl.appendChild(GL.h("span", { class: "small muted", style: { fontWeight: "660", marginRight: "6px" }, text: d.label + ":" }));
        rowEl.appendChild(GL.clipText(String(raw)));
        details.push(rowEl);
      });

      list.appendChild(GL.h("div", { class: cls },
        GL.h("div", { class: "log-row-top" }, left, right),
        details
      ));
    });
    return list;
  };

  // long text: three lines, then a "show more" toggle, plus inline proof screenshot link when a shot path is present
  var SHOT_RE = /(?:^|[\s"'=:])([A-Za-z0-9_.\-]{6,}\/[A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg))(?=$|[\s"',}\]])/i;
  GL.clipText = function (text) {
    var m = SHOT_RE.exec(text);
    var shotLink = m ? GL.h("div", null, GL.h("a", {
      class: "shot-link-pill",
      href: "/api/artifacts/shots/" + m[1],
      target: "_blank",
      rel: "noopener noreferrer",
      text: "View Screenshot"
    })) : null;
    if (text.length < 110 && text.indexOf("\n") < 0) {
      var sp = GL.h("span", { text: text, style: { overflowWrap: "anywhere" } });
      return shotLink ? GL.h("div", null, sp, shotLink) : sp;
    }
    var box = GL.h("div", { class: "clip", title: text.slice(0, 500), text: text });
    var btn = GL.h("button", { type: "button", class: "link-btn more", "aria-expanded": "false", onclick: function () { var o = box.classList.toggle("open"); btn.textContent = o ? "show less" : "show more"; btn.setAttribute("aria-expanded", o ? "true" : "false"); } }, "show more");
    return GL.h("div", null, box, btn, shotLink);
  };
})();
