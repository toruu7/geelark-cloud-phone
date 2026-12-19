/* Synchronous FOUC-free theme controller (loaded in <head> under strict CSP script-src 'self'). */
(function () {
  "use strict";
  var STORAGE_KEY = "gl_theme";
  var listeners = [];
  var pinned = null;

  try {
    var saved = window.localStorage && window.localStorage.getItem(STORAGE_KEY);
    if (saved === "dark" || saved === "light") pinned = saved;
  } catch (e) {}

  function systemPrefersDark() {
    try {
      return !!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
    } catch (e) {
      return false;
    }
  }

  function currentTheme() {
    return pinned || (systemPrefersDark() ? "dark" : "light");
  }

  function applyDom(theme, withoutTransition) {
    var root = document.documentElement;
    if (!root) return;
    if (withoutTransition && document.body) {
      root.classList.add("theme-switching");
    }
    root.setAttribute("data-theme", theme);
    root.style.colorScheme = theme;
    var meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.setAttribute("content", theme);
    if (withoutTransition && document.body) {
      void root.offsetHeight;
      var clear = function () { root.classList.remove("theme-switching"); };
      if (window.requestAnimationFrame) {
        window.requestAnimationFrame(function () { window.requestAnimationFrame(clear); });
      } else {
        setTimeout(clear, 32);
      }
    }
  }

  function notify(theme) {
    var snap = listeners.slice();
    for (var i = 0; i < snap.length; i++) {
      try { snap[i](theme); } catch (e) {}
    }
  }

  function setTheme(next, persist) {
    var theme = next === "dark" ? "dark" : "light";
    if (persist !== false) {
      pinned = theme;
      try {
        if (window.localStorage) window.localStorage.setItem(STORAGE_KEY, theme);
      } catch (e) {}
    }
    applyDom(theme, true);
    notify(theme);
    return theme;
  }

  // Apply before first paint so dark mode never flashes white on load
  applyDom(currentTheme(), false);

  try {
    var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
    if (mq && mq.addEventListener) {
      mq.addEventListener("change", function () {
        if (!pinned) {
          var t = currentTheme();
          applyDom(t, true);
          notify(t);
        }
      });
    }
  } catch (e) {}

  window.GLTheme = {
    get: function () {
      return (document.documentElement && document.documentElement.getAttribute("data-theme")) || currentTheme();
    },
    set: function (theme) {
      return setTheme(theme, true);
    },
    toggle: function () {
      return setTheme(this.get() === "dark" ? "light" : "dark", true);
    },
    subscribe: function (fn) {
      if (typeof fn !== "function") return function () {};
      listeners.push(fn);
      return function () {
        var idx = listeners.indexOf(fn);
        if (idx >= 0) listeners.splice(idx, 1);
      };
    }
  };
})();
