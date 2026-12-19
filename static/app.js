(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var me = null, chosen = null, replaceTarget = null, importTarget = null;
  var apps = {}, adminApps = {}, people = [], userRows = {}, allApps = [];
  var VIS = {
    selected: "Selected people",
    users: "Everyone signed in",
    "public": "Anyone with the link",
    "private": "Hidden (admins only)"
  };

  // ---------- helpers
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function size(n) {
    if (n < 1024) return n + " B";
    if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
    if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
    return (n / 1073741824).toFixed(2) + " GB";
  }
  function when(ts) {
    var d = new Date(ts * 1000), s = (Date.now() - d) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    return d.toLocaleDateString();
  }
  // mirrors the server: "A-Better-PTO-Tracker-2026-11-11-mk2.html" -> "A Better PTO Tracker"
  function prettyName(f) {
    var s = f.replace(/\.(html?|zip)$/i, "")
      .replace(/[-_ .]+by[-_ .]+[^-_ .].*$/i, "")
      .replace(/[-_ .]*\d{4}-\d{2}-\d{2}([-_ .]*mk\d+)?$/i, "")
      .replace(/[-_ .]*(v|ver|version)?[-_ ]?\d+(\.\d+)+$/i, "")
      .replace(/[-_ .]*(mk|rev)\d+$/i, "")
      .replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim();
    if (s && s === s.toLowerCase()) s = s.replace(/\b\w/g, function (c) { return c.toUpperCase(); });
    return s || "Untitled app";
  }
  function appIcon(a, cls) {
    if (a.icon) return '<img class="' + cls + ' icon" src="' + esc(a.icon) + '" alt="">';
    var letter = (a.title.trim()[0] || "?").toUpperCase();
    return '<div class="' + cls + '" style="background:hsl(' + hue(a.title) + ',62%,48%)">' + esc(letter) + "</div>";
  }
  var IMG_RE = /^image\/(png|jpeg|gif|webp|svg\+xml)$/;
  function previewInto(file, img, hint) {
    var url = URL.createObjectURL(file);
    img.src = url; img.classList.remove("hidden");
    if (hint) hint.classList.add("hidden");
  }
  // Phone photos are several MB; app images show at most ~100 px, so shrink them to 512 px before uploading.
  // GIFs (may be animated) and SVGs are sent as they are; anything the browser can't read is sent as it is too.
  function shrinkImage(file) {
    var MAX = 512;
    if (!/^image\/(png|jpe?g|webp)$/i.test(file.type)) return Promise.resolve(file);
    return new Promise(function (resolve) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        URL.revokeObjectURL(url);
        var w = img.naturalWidth, h = img.naturalHeight, k = Math.min(1, MAX / Math.max(w, h));
        if (k === 1 && file.size < 1048576) return resolve(file);
        var cv = document.createElement("canvas");
        cv.width = Math.max(1, Math.round(w * k)); cv.height = Math.max(1, Math.round(h * k));
        var cx = cv.getContext("2d");
        cx.imageSmoothingQuality = "high";
        cx.drawImage(img, 0, 0, cv.width, cv.height);
        var keepAlpha = !/jpe?g/i.test(file.type);
        cv.toBlob(function (b) {
          if (b && b.type === "image/webp") return resolve(b);
          cv.toBlob(function (b2) { resolve(b2 || file); }, keepAlpha ? "image/png" : "image/jpeg", 0.9);
        }, "image/webp", 0.9);
      };
      img.onerror = function () { URL.revokeObjectURL(url); resolve(file); };
      img.src = url;
    });
  }
  function uploadIcon(appId, file) {
    return shrinkImage(file).then(function (blob) {
      return api("/api/admin/apps/" + appId + "/icon", {
        method: "POST", headers: { "Content-Type": blob.type || "application/octet-stream" }, body: blob
      });
    });
  }
  function hue(s) { var h = 0; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360; return h; }
  var toastTimer;
  function toast(msg, err) {
    var t = document.querySelector(".toast") || document.body.appendChild(document.createElement("div"));
    t.className = "toast" + (err ? " err" : "");
    t.textContent = msg;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.remove(); }, 3200);
  }
  function api(path, opts) {
    opts = opts || {};
    opts.headers = Object.assign({ "X-PV": "1" }, opts.headers || {});
    if (opts.json !== undefined) {
      opts.body = JSON.stringify(opts.json);
      opts.headers["Content-Type"] = "application/json";
      delete opts.json;
    }
    return fetch(path, opts).then(function (r) {
      if (r.status === 401) { location.href = "/login"; throw new Error("Signed out"); }
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok) throw new Error(d.error || r.statusText);
        return d;
      });
    });
  }
  function fail(e) { toast(e.message || String(e), true); }
  function visOptions(sel) {
    return Object.keys(VIS).map(function (v) {
      return '<option value="' + v + '"' + (v === sel ? " selected" : "") + ">" + VIS[v] + "</option>";
    }).join("");
  }
  function checklist(items, selected, labelKey) {
    if (!items.length) return '<span class="none">Nothing here yet.</span>';
    return items.map(function (it) {
      return '<label><input type="checkbox" value="' + it.id + '"' + (selected.indexOf(it.id) >= 0 ? " checked" : "") +
        "> " + esc(it[labelKey]) + "</label>";
    }).join("");
  }
  function checked(container) {
    return Array.prototype.map.call(container.querySelectorAll("input:checked"), function (i) { return +i.value; });
  }
  function members() { return people.filter(function (u) { return !u.is_admin; }); }

  // ---------- dialog
  var dlg = $("dlg"), dlgForm = $("dlgForm"), dlgOk = null;
  function openDialog(title, bodyHtml, okLabel, onOk) {
    dlgForm.innerHTML = "<h2>" + esc(title) + "</h2>" + bodyHtml +
      '<div class="actions">' + (okLabel ? '<button class="btn primary" value="ok">' + esc(okLabel) + "</button>" : "") +
      '<button class="btn" value="cancel">' + (okLabel ? "Cancel" : "Close") + "</button></div>";
    dlgOk = onOk;
    dlg.showModal();
  }
  var dlgBtn = null, dlgBusy = false;   // older iPhones don't say which button submitted the form, so remember the tap
  dlgForm.addEventListener("click", function (e) { var b = e.target.closest("button[value]"); if (b) dlgBtn = b; });
  dlgForm.addEventListener("submit", function (e) {
    var b = e.submitter || dlgBtn;
    dlgBtn = null;
    var ok = b ? b.value === "ok" : true;   // Enter in a field with no button info = Save
    if (dlgBusy) { e.preventDefault(); return; }
    if (!ok || !dlgOk) return;
    e.preventDefault();
    var okBtn = dlgForm.querySelector('button[value="ok"]'), label = okBtn ? okBtn.textContent : "";
    dlgBusy = true;
    dlgForm.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
    if (okBtn) okBtn.textContent = "Saving…";
    var done = function () {
      dlgBusy = false;
      dlgForm.querySelectorAll("button").forEach(function (x) { x.disabled = false; });
      if (okBtn) okBtn.textContent = label;
    };
    Promise.resolve(dlgOk(dlgForm)).then(function (close) { done(); if (close !== false) dlg.close(); }, function (err) { done(); fail(err); });
  });
  dlg.addEventListener("cancel", function (e) { if (dlgBusy) e.preventDefault(); });   // Esc / back can't close it mid-save

  // ---------- tabs
  var PAGES = {
    manage: ["Manage apps", "Upload apps, set who can use them, and give each one a name and image."],
    people: ["People", "Accounts on this PageVault and the apps each person can open."],
    updates: ["Updates", "Keep your apps current from your GitHub repos."],
    account: ["Account", "Your password and how your data is stored."]
  };
  function showTab(name) {
    document.querySelectorAll("#tabs button").forEach(function (x) { x.classList.toggle("on", x.dataset.tab === name); });
    var pg = PAGES[name];
    $("pageHead").classList.toggle("hidden", !pg);
    if (pg) { $("pageTitle").textContent = pg[0]; $("pageSub").textContent = pg[1]; }
    document.title = pg ? pg[0] + " · PageVault" : "PageVault";
    window.scrollTo(0, 0);
    ["apps", "manage", "people", "updates", "account"].forEach(function (t) { $("tab-" + t).classList.toggle("hidden", t !== name); });
    if (name === "apps") { loadApps(); loadDashUpdates(); }
    if (name === "manage") loadManage();
    if (name === "people") loadPeople();
    if (name === "updates") loadUpdates();
  }
  document.querySelectorAll("#tabs button").forEach(function (b) { b.onclick = function () { showTab(b.dataset.tab); }; });
  $("logout").onclick = function () {
    var b = $("logout");
    if (b.disabled) return;
    b.disabled = true;
    toast("Signing out…");
    api("/api/logout", { method: "POST" })
      .then(function () { location.replace("/login"); })
      .catch(function (e) { b.disabled = false; fail(e); });
  };
  // Back after signing out (or switching people) can show a saved copy of this page: check who's signed in again
  window.addEventListener("pageshow", function (e) { if (e.persisted) location.reload(); });

  // ================= MY APPS (everyone)
  // sort, arrange, favorite and hide are saved per person on the server (prefs), so they follow you to every device
  var prefs = { sort: "custom", order: [], fav: [], hidden: [], units: "f", clock: "auto", weather: true };
  var appList = [], arranging = false, showHidden = false, search = "", prefTimer = null;
  var SORT_LBL = { custom: "My order", name: "Name (A–Z)", recent: "Recently opened", most: "Most opened" };
  function savePrefs(now) {
    clearTimeout(prefTimer);
    var go = function () { api("/api/prefs", { method: "POST", json: prefs }).catch(fail); };
    if (now) go(); else prefTimer = setTimeout(go, 400);
  }
  function has(list, id) { return list.indexOf(id) >= 0; }
  function toggleIn(list, id) { var i = list.indexOf(id); if (i >= 0) list.splice(i, 1); else list.push(id); }
  // apps in display order: favorites first, then by the chosen sort
  function sortedApps() {
    var pos = {}; prefs.order.forEach(function (id, i) { pos[id] = i; });
    var cmp = {
      custom: function (a, b) { var pa = a.id in pos ? pos[a.id] : 1e6, pb = b.id in pos ? pos[b.id] : 1e6; return pa - pb || a.title.localeCompare(b.title); },
      name: function (a, b) { return a.title.localeCompare(b.title, undefined, { numeric: true, sensitivity: "base" }); },
      recent: function (a, b) { return (b.last_open || 0) - (a.last_open || 0) || a.title.localeCompare(b.title); },
      most: function (a, b) { return (b.opens || 0) - (a.opens || 0) || (b.last_open || 0) - (a.last_open || 0) || a.title.localeCompare(b.title); }
    }[arranging ? "custom" : prefs.sort];
    return appList.slice().sort(function (a, b) {
      var fa = has(prefs.fav, a.id) ? 0 : 1, fb = has(prefs.fav, b.id) ? 0 : 1;
      return fa - fb || cmp(a, b);
    });
  }
  function usageLine(a) {
    if (prefs.sort === "recent" && a.last_open) return "Opened " + when(a.last_open);
    if (prefs.sort === "most" && a.opens) return "Opened " + a.opens + " time" + (a.opens === 1 ? "" : "s");
    return "";
  }
  function drawApps() {
    var list = sortedApps(), q = search.trim().toLowerCase();
    var hiddenCount = list.filter(function (a) { return has(prefs.hidden, a.id); }).length;
    var shown = list.filter(function (a) {
      if (has(prefs.hidden, a.id) && !showHidden && !arranging) return false;
      return !q || (a.title + " " + (a.description || "")).toLowerCase().indexOf(q) >= 0;
    });
    $("appBar").classList.toggle("hidden", !appList.length);
    $("appSort").value = arranging ? "custom" : prefs.sort; $("appSort").disabled = arranging;
    $("appArrange").textContent = arranging ? "Done" : "Arrange";
    $("appArrange").classList.toggle("done", arranging);
    $("tiles").classList.toggle("arranging", arranging);
    $("arrangeHint").classList.toggle("hidden", !arranging);
    $("hiddenToggle").classList.toggle("hidden", !hiddenCount || arranging);
    $("hiddenToggle").textContent = showHidden ? "Hide hidden apps" : "Show hidden apps (" + hiddenCount + ")";
    if (!appList.length) {
      $("tiles").innerHTML = '<div class="card empty" style="grid-column:1/-1">' +
        (me.is_admin ? "No apps yet. Go to <b>Manage apps</b> to upload your first one."
                     : "You don't have any apps yet. Ask your administrator to give you access.") + "</div>";
      return;
    }
    $("tiles").innerHTML = shown.length ? shown.map(function (a, i) {
      var fav = has(prefs.fav, a.id), hid = has(prefs.hidden, a.id), u = usageLine(a);
      return '<a class="tile' + (hid ? " is-hidden" : "") + '" href="' + esc(a.url) + '" data-id="' + a.id + '"' + (arranging ? ' draggable="false"' : "") + ">" +
        (fav ? '<span class="favmark" title="Favorite" aria-label="Favorite">★</span>' : "") + appIcon(a, "icon") +
        '<div class="name">' + esc(a.title) + "</div>" +
        (a.description ? '<div class="desc">' + esc(a.description) + "</div>" : "") +
        (arranging ? "" : '<div class="tfoot"><span class="used">' + esc(u || (a.last_open ? "Opened " + when(a.last_open) : "Not opened yet")) + "</span>" +
          '<span class="go" aria-hidden="true">Open <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></span></div>') +
        (arranging
          ? '<div class="arr" role="group" aria-label="Arrange ' + esc(a.title) + '">' +
            '<button type="button" data-mv="-1" data-id="' + a.id + '" aria-label="Move ' + esc(a.title) + ' earlier"' + (i === 0 ? " disabled" : "") + '>‹</button>' +
            '<span class="grip" data-grip="' + a.id + '" title="Drag to move" aria-hidden="true">⠿</span>' +
            '<button type="button" data-mv="1" data-id="' + a.id + '" aria-label="Move ' + esc(a.title) + ' later"' + (i === shown.length - 1 ? " disabled" : "") + '>›</button>' +
            '<button type="button" data-fav="' + a.id + '" class="' + (fav ? "on" : "") + '" aria-pressed="' + fav + '" title="' + (fav ? "Unpin from top" : "Pin to top") + '">★</button>' +
            '<button type="button" data-hide="' + a.id + '" class="' + (hid ? "on" : "") + '" aria-pressed="' + hid + '" title="' + (hid ? "Show on my launcher" : "Hide from my launcher") + '">' + (hid ? "Show" : "Hide") + "</button></div>"
          : '<button class="more" data-more="' + a.id + '" title="Options" aria-label="Options">⋯</button>') + "</a>";
    }).join("") : '<div class="card empty" style="grid-column:1/-1">No apps match “' + esc(search) + "”.</div>";
    drawDash();
  }

  // ---------- dashboard: greeting, stat cards and "Jump back in"
  var dash = { used: 0, updates: null, upErr: false };
  var svgI = function (d) { return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + d + "</svg>"; };
  var SI = {
    apps: svgI('<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>'),
    star: svgI('<path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/>'),
    data: svgI('<ellipse cx="12" cy="6" rx="7.5" ry="3"/><path d="M4.5 6v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3V6"/><path d="M4.5 12v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6"/>'),
    people: svgI('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.6 3.2-5.5 6.5-5.5s5.9 1.9 6.5 5.5"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18.5 14.8c1.7.7 2.7 2.4 3 5.2"/>'),
    upd: svgI('<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>')
  };
  function stat(icon, tone, label, value, sub, tab) {
    var tag = tab ? 'button type="button" data-go="' + tab + '"' : "div";
    return "<" + tag + ' class="stat ' + tone + '"><span class="si">' + icon + "</span>" +
      '<span class="st"><span class="sl">' + esc(label) + '</span><span class="sv" title="' + esc(value) + '">' + esc(value) + "</span>" +
      (sub ? '<span class="ss">' + esc(sub) + "</span>" : "") + "</span></" + (tab ? "button" : "div") + ">";
  }
  function drawDash() {
    if (!me) return;
    var visible = appList.filter(function (a) { return !has(prefs.hidden, a.id); });
    $("appCount").textContent = visible.length ? visible.length : "";
    var top = appList.slice().sort(function (a, b) { return (b.opens || 0) - (a.opens || 0); })[0];
    var h = stat(SI.apps, "t-blue", "Your apps", String(visible.length), prefs.fav.length ? prefs.fav.length + " pinned" : "Available to you") +
      stat(SI.star, "t-amber", "Most used", top && top.opens ? top.title : "—", top && top.opens ? "Opened " + top.opens + " time" + (top.opens === 1 ? "" : "s") : "Open an app to see it here") +
      stat(SI.data, "t-green", "Saved data", dash.used ? size(dash.used) : "0 B", "Private to you");
    if (me.is_admin) {
      var members = people.length;
      h += stat(SI.people, "t-violet", "People", members ? String(members) : "—", members === 1 ? "account" : "accounts", "people");
      var u = dash.updates;
      h += stat(SI.upd, u && (u.n || u.alert) ? "t-red" : "t-teal", "App updates",
        dash.upErr ? "—" : u == null ? "…" : u.alert ? "Check token" : u.n ? u.n + " available" : u.connected ? "Up to date" : "Not set up",
        u && u.last ? "Checked " + when(u.last) : "Tap to manage", "updates");
    }
    $("stats").innerHTML = h;
    var rec = appList.filter(function (a) { return a.last_open && !has(prefs.hidden, a.id); })
      .sort(function (a, b) { return b.last_open - a.last_open; }).slice(0, 4);
    $("recentWrap").classList.toggle("hidden", !rec.length || arranging);
    $("recent").innerHTML = rec.map(function (a) {
      return '<a class="rc" href="' + esc(a.url) + '">' + appIcon(a, "icon") +
        '<span class="rt"><b>' + esc(a.title) + "</b><small>" + esc(when(a.last_open)) + "</small></span></a>";
    }).join("");
  }
  $("stats").addEventListener("click", function (e) { var b = e.target.closest("[data-go]"); if (b) showTab(b.dataset.go); });
  function loadDashUpdates() {
    if (!me || !me.is_admin) return;
    api("/api/admin/updates").then(function (d) {
      var n = (d.report || []).filter(function (r) { return r.status === "update" || r.status === "new"; }).length;
      dash.updates = { n: n, last: d.last_check, alert: !!d.token_alert, connected: !!(d.config && d.config.repo) };
      dash.upErr = false; drawDash();
    }).catch(function () { dash.upErr = true; drawDash(); });
  }
  function greet() {
    var d = new Date(), hr = d.getHours();
    var part = hr < 5 ? "Good evening" : hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : "Good evening";
    var name = me ? me.username.charAt(0).toUpperCase() + me.username.slice(1) : "";
    $("greet").textContent = part + (name ? ", " + name : "");
    $("heroDate").textContent = "PageVault · " + (me && me.is_admin ? "Admin dashboard" : "Your dashboard");
  }
  // custom order = what's on screen now (so switching from A–Z to My order and arranging keeps your place)
  function freezeOrder() { prefs.order = sortedApps().map(function (a) { return a.id; }); }
  function moveApp(id, delta) {
    freezeOrder();
    var o = prefs.order, i = o.indexOf(id), j = i + delta;
    if (i < 0 || j < 0 || j >= o.length) return;
    // keep favorites and the rest in their own groups
    if (has(prefs.fav, o[i]) !== has(prefs.fav, o[j])) return;
    o.splice(j, 0, o.splice(i, 1)[0]);
    drawApps(); savePrefs();
    var b = document.querySelector('[data-mv="' + delta + '"][data-id="' + id + '"]'); if (b && !b.disabled) b.focus();
  }
  function loadApps() {
    return api("/api/apps").then(function (d) {
      apps = {};
      d.apps.forEach(function (a) { apps[a.id] = a; });
      appList = d.apps;
      if (d.prefs) prefs = d.prefs;
      drawApps();
      dash.used = d.storage.used || 0;
      $("storage").textContent = d.storage.quota ? "Your saved data: " + size(d.storage.used) + " of " + size(d.storage.quota) : "";
      var n = appList.length;
      $("heroSub").textContent = n ? "You have " + n + " app" + (n === 1 ? "" : "s") + " ready. Everything you save stays on your own server." : "Your private app suite.";
      drawDash();
      if (d.standalone) { $("standaloneLink").href = d.standalone; $("standaloneLink").textContent = d.standalone.replace(/^https?:\/\//, "").replace(/\?.*$/, ""); }
      $("standalone").classList.toggle("hidden", !d.standalone);
      startClock();
    }).catch(fail);
  }
  $("appSort").onchange = function () {
    if ($("appSort").value === "custom" && !prefs.order.length) { prefs.sort = "custom"; }
    prefs.sort = $("appSort").value; drawApps(); savePrefs(true);
  };
  $("appArrange").onclick = function () {
    arranging = !arranging;
    if (arranging) { freezeOrder(); search = ""; $("appSearch").value = ""; }
    else { prefs.sort = "custom"; savePrefs(true); toast("Saved. Sorting by My order"); }
    drawApps();
  };
  $("appSearch").oninput = function () { search = $("appSearch").value; drawApps(); };
  document.addEventListener("keydown", function (e) {
    var t = e.target, typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
    var k = (e.key === "k" || e.key === "K") && (e.ctrlKey || e.metaKey);
    if ((e.key === "/" && !typing) || k) {
      if ($("tab-apps").classList.contains("hidden") || $("appBar").classList.contains("hidden") || dlg.open) return;
      e.preventDefault(); $("appSearch").focus(); $("appSearch").select();
    }
  });
  if (!window.matchMedia || !matchMedia("(hover: hover)").matches) $("kbdHint").classList.add("hidden");
  $("hiddenToggle").onclick = function () { showHidden = !showHidden; drawApps(); };

  // arrange mode: buttons, and drag (mouse and touch) by the grip
  $("tiles").addEventListener("click", function (e) {
    if (!arranging) return;
    var b = e.target.closest("button");
    if (e.target.closest(".tile")) e.preventDefault();
    if (!b) return;
    e.stopPropagation();
    var id;
    if (b.dataset.mv) moveApp(+b.dataset.id, +b.dataset.mv);
    else if ((id = b.dataset.fav)) { freezeOrder(); toggleIn(prefs.fav, +id); drawApps(); savePrefs(); }
    else if ((id = b.dataset.hide)) { toggleIn(prefs.hidden, +id); drawApps(); savePrefs(); }
  }, true);
  var drag = null;
  $("tiles").addEventListener("pointerdown", function (e) {
    var g = e.target.closest("[data-grip]");
    if (!arranging || !g) return;
    e.preventDefault();
    freezeOrder();
    var tile = g.closest(".tile");
    drag = { id: +g.dataset.grip, tile: tile, pid: e.pointerId };
    tile.classList.add("dragging");
    try { g.setPointerCapture(e.pointerId); } catch (x) {}
  });
  $("tiles").addEventListener("pointermove", function (e) {
    if (!drag || e.pointerId !== drag.pid) return;
    e.preventDefault();
    var over = document.elementFromPoint(e.clientX, e.clientY), t = over && over.closest(".tile");
    if (!t || t === drag.tile) return;
    var to = +t.dataset.id, o = prefs.order, i = o.indexOf(drag.id), j = o.indexOf(to);
    if (i < 0 || j < 0 || has(prefs.fav, drag.id) !== has(prefs.fav, to)) return;
    o.splice(j, 0, o.splice(i, 1)[0]);
    var before = j < i;
    t.parentNode.insertBefore(drag.tile, before ? t : t.nextSibling);
  });
  function endDrag() {
    if (!drag) return;
    drag.tile.classList.remove("dragging");
    drag = null; drawApps(); savePrefs();
  }
  $("tiles").addEventListener("pointerup", endDrag);
  $("tiles").addEventListener("pointercancel", endDrag);

  // ---------- date, time and today's weather (bottom of My apps)
  var clockTimer = null, wxTimer = null, wxData = null;
  var WX = { 0: ["Clear", "☀️", "🌙"], 1: ["Mostly clear", "🌤️", "🌙"], 2: ["Partly cloudy", "⛅", "☁️"], 3: ["Cloudy", "☁️", "☁️"],
    45: ["Fog", "🌫️"], 48: ["Freezing fog", "🌫️"], 51: ["Light drizzle", "🌦️"], 53: ["Drizzle", "🌦️"], 55: ["Heavy drizzle", "🌧️"],
    56: ["Freezing drizzle", "🌧️"], 57: ["Freezing drizzle", "🌧️"], 61: ["Light rain", "🌦️"], 63: ["Rain", "🌧️"], 65: ["Heavy rain", "🌧️"],
    66: ["Freezing rain", "🌧️"], 67: ["Freezing rain", "🌧️"], 71: ["Light snow", "🌨️"], 73: ["Snow", "🌨️"], 75: ["Heavy snow", "❄️"],
    77: ["Snow grains", "🌨️"], 80: ["Rain showers", "🌦️"], 81: ["Rain showers", "🌧️"], 82: ["Heavy showers", "⛈️"],
    85: ["Snow showers", "🌨️"], 86: ["Heavy snow showers", "❄️"], 95: ["Thunderstorms", "⛈️"], 96: ["Thunderstorms, hail", "⛈️"], 99: ["Thunderstorms, hail", "⛈️"] };
  function hour12() { return prefs.clock === "auto" ? undefined : prefs.clock === "12"; }
  function drawClock() {
    var d = new Date();
    $("today").textContent = d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
    $("now").textContent = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", hour12: hour12() });
    greet();
  }
  function startClock() {
    drawClock();
    if (!clockTimer) clockTimer = setInterval(drawClock, 15000);
    loadWeather();
  }
  function round(n) { return n == null ? "–" : Math.round(n); }
  function loadWeather(force) {
    var box = $("wx");
    if (prefs.weather === false) { box.innerHTML = '<button type="button" class="linkish" data-wxset>Show weather</button>'; return; }
    if (!prefs.loc) { box.innerHTML = '<button type="button" class="btn small" data-wxset>☀️ Add your location for weather</button>'; return; }
    if (wxData && !force && wxData.key === prefs.loc.lat + "," + prefs.loc.lon + prefs.units && Date.now() / 1000 - wxData.at < 900) return drawWeather();
    box.innerHTML = '<span class="muted">Getting the weather…</span>';
    api("/api/weather?lat=" + prefs.loc.lat + "&lon=" + prefs.loc.lon + "&units=" + prefs.units).then(function (w) {
      w.key = prefs.loc.lat + "," + prefs.loc.lon + prefs.units; wxData = w; drawWeather();
      clearTimeout(wxTimer); wxTimer = setTimeout(function () { loadWeather(true); }, 15 * 60 * 1000);
    }).catch(function () {
      box.innerHTML = '<span class="muted">Weather isn’t available right now.</span> <button type="button" class="linkish" data-wxset>Change</button>';
    });
  }
  function drawWeather() {
    var w = wxData, c = WX[w.code] || ["", "🌡️"], icon = (!w.day && c[2]) || c[1], u = w.units === "c" ? "°C" : "°F";
    var t = function (iso) { return iso ? new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit", hour12: hour12() }) : ""; };
    $("wx").innerHTML = '<div class="wxmain"><span class="wxicon" aria-hidden="true">' + icon + '</span><span class="wxtemp">' + round(w.temp) + u + '</span>' +
      '<span class="wxdesc"><b>' + esc(c[0]) + '</b><br><span class="muted">H ' + round(w.hi) + "° · L " + round(w.lo) + "°" + (w.rain != null ? " · " + w.rain + "% rain" : "") + "</span></span></div>" +
      '<div class="wxmore muted">Feels like ' + round(w.feels) + "° · Wind " + round(w.wind) + (w.units === "c" ? " km/h" : " mph") +
      (w.sunrise ? " · Sunrise " + t(w.sunrise) + " · Sunset " + t(w.sunset) : "") + "</div>" +
      '<div class="wxloc muted">' + esc(prefs.loc.name || "Your location") + ' · <button type="button" class="linkish" data-wxset>Change</button></div>';
  }
  $("wx").addEventListener("click", function (e) { if (e.target.closest("[data-wxset]")) weatherSettings(); });
  function weatherSettings() {
    var secure = window.isSecureContext && navigator.geolocation;
    openDialog("Weather and clock",
      '<div><label for="wxQ">City or ZIP code</label><div class="row" style="flex-wrap:nowrap;gap:8px"><input id="wxQ" placeholder="e.g. Denver, CO or 80202" autocomplete="off" value="' + esc(prefs.loc ? prefs.loc.name : "") + '">' +
      '<button type="button" class="btn" id="wxFind">Search</button></div><div class="wxres" id="wxRes"></div>' +
      (secure ? '<button type="button" class="btn small" id="wxGeo" style="margin-top:8px">📍 Use my current location</button>' : '<p class="muted" style="font-size:13px;margin:6px 0 0">Your browser only shares your location over a secure (https) connection, so search for your city instead.</p>') + "</div>" +
      '<div class="grid" style="grid-template-columns:1fr 1fr"><div><label for="wxU">Temperature</label><select id="wxU"><option value="f">°F</option><option value="c">°C</option></select></div>' +
      '<div><label for="wxC">Clock</label><select id="wxC"><option value="auto">Automatic</option><option value="12">12-hour</option><option value="24">24-hour</option></select></div></div>' +
      '<label class="chk"><input type="checkbox" id="wxOn"' + (prefs.weather !== false ? " checked" : "") + "> Show the weather</label>" +
      '<p class="muted" style="font-size:12.5px;margin:8px 0 0">Weather from Open-Meteo, fetched by your PageVault server. Your location is saved only to your account.</p>',
      "Save", function () {
        prefs.units = $("wxU").value; prefs.clock = $("wxC").value; prefs.weather = $("wxOn").checked;
        if (pick) prefs.loc = pick;
        wxData = null; savePrefs(true); drawClock(); loadWeather(true);
      });
    $("wxU").value = prefs.units; $("wxC").value = prefs.clock;
    var pick = null;
    var choose = function (r) { pick = r; $("wxQ").value = r.name; $("wxRes").innerHTML = '<span class="ok">✓ ' + esc(r.name) + "</span>"; };
    var find = function () {
      var q = $("wxQ").value.trim(); if (!q) return;
      $("wxRes").innerHTML = '<span class="muted">Searching…</span>';
      api("/api/geocode?q=" + encodeURIComponent(q)).then(function (d) {
        if (!d.results.length) { $("wxRes").innerHTML = '<span class="muted">No places found. Try the city name and state.</span>'; return; }
        $("wxRes").innerHTML = d.results.map(function (r, i) { return '<button type="button" class="btn small" data-r="' + i + '">' + esc(r.name) + "</button>"; }).join("");
        $("wxRes").querySelectorAll("[data-r]").forEach(function (b) { b.onclick = function () { choose(d.results[+b.dataset.r]); }; });
        if (d.results.length === 1) choose(d.results[0]);
      }).catch(function (e) { $("wxRes").innerHTML = '<span class="err">' + esc(e.message) + "</span>"; });
    };
    $("wxFind").onclick = find;
    $("wxQ").onkeydown = function (e) { if (e.key === "Enter") { e.preventDefault(); find(); } };
    if ($("wxGeo")) $("wxGeo").onclick = function () {
      $("wxRes").innerHTML = '<span class="muted">Finding you…</span>';
      navigator.geolocation.getCurrentPosition(function (p) {
        choose({ name: "My location", lat: +p.coords.latitude.toFixed(4), lon: +p.coords.longitude.toFixed(4) });
      }, function () { $("wxRes").innerHTML = '<span class="muted">Location wasn’t shared. Search for your city instead.</span>'; }, { timeout: 10000 });
    };
  }

  $("tiles").addEventListener("click", function (e) {
    if (arranging) return;
    var b = e.target.closest("[data-more]");
    if (!b) return;
    e.preventDefault();
    var a = apps[b.dataset.more];
    openDialog(a.title,
      '<p class="muted" style="margin-top:-6px">' + (a.data_keys ? "You have " + size(a.data_bytes) + " saved in this app." : "Nothing saved in this app yet.") + "</p>" +
      '<div class="sheet">' +
      '<button class="btn" type="button" data-sheet="export">Export my data (backup)</button>' +
      '<button class="btn" type="button" data-sheet="import">Import my data from a backup</button>' +
      '<button class="btn danger" type="button" data-sheet="clear">Erase my data in this app</button></div>', null, null);
    dlgForm.querySelectorAll("[data-sheet]").forEach(function (btn) {
      btn.onclick = function () {
        dlg.close();
        var act = btn.dataset.sheet;
        if (act === "export") location.href = "/api/apps/" + a.id + "/data";
        if (act === "import") { importTarget = a; $("importFile").value = ""; $("importFile").click(); }
        if (act === "clear" && confirm("Erase everything you've saved in “" + a.title + "”? This can't be undone.")) {
          api("/api/apps/" + a.id + "/data", { method: "DELETE" }).then(function () { toast("Erased"); loadApps(); }).catch(fail);
        }
      };
    });
  });

  $("importFile").onchange = function () {
    var f = $("importFile").files[0];
    if (!f || !importTarget) return;
    if (!confirm("Replace your saved data in “" + importTarget.title + "” with this backup?")) return;
    f.text().then(function (txt) {
      var obj;
      try { obj = JSON.parse(txt); } catch (e) { throw new Error("That file isn't a valid backup"); }
      return api("/api/apps/" + importTarget.id + "/data", { method: "POST", json: obj });
    }).then(function (r) { toast("Restored " + r.keys + " item(s)"); loadApps(); }).catch(fail);
  };

  // ================= MANAGE APPS (admin)
  $("upVis").innerHTML = visOptions("selected");
  $("upVis").onchange = function () { $("upPeopleWrap").classList.toggle("hidden", $("upVis").value !== "selected"); };

  var drop = $("drop"), fileInput = $("file");
  drop.onclick = function () { fileInput.click(); };
  ["dragenter", "dragover"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
  ["dragleave", "drop"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
  drop.addEventListener("drop", function (e) { if (e.dataTransfer.files[0]) choose(e.dataTransfer.files[0]); });
  fileInput.onchange = function () { if (fileInput.files[0]) choose(fileInput.files[0]); };

  function choose(f) {
    if (!/\.(html?|zip)$/i.test(f.name)) { toast("Choose an .html or .zip file", true); return; }
    chosen = f;
    $("upName").textContent = f.name + " · " + size(f.size);
    $("upBtn").disabled = false;
    if (!$("upTitle").value) $("upTitle").value = prettyName(f.name);
  }
  var chosenImg = null;
  $("upImgPick").onclick = function (e) { if (e.target !== $("upImg")) $("upImg").click(); };
  $("upImg").onchange = function () {
    var f = $("upImg").files[0];
    if (!f) return;
    if (!IMG_RE.test(f.type)) { toast("Use a PNG, JPG, GIF, WebP or SVG image", true); return; }
    chosenImg = f; previewInto(f, $("upImgPrev"), $("upImgHint"));
  };
  function resetUpImg() {
    chosenImg = null; $("upImg").value = "";
    $("upImgPrev").classList.add("hidden"); $("upImgPrev").removeAttribute("src"); $("upImgHint").classList.remove("hidden");
  }
  function upload(file, params) {
    return api("/api/admin/apps?" + new URLSearchParams(params), {
      method: "POST",
      headers: { "X-Filename": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" },
      body: file
    });
  }
  $("upBtn").onclick = function () {
    if (!chosen) return;
    $("upBtn").disabled = true; $("upBtn").textContent = "Uploading…";
    upload(chosen, {
      title: $("upTitle").value, slug: $("upSlug").value, description: $("upDesc").value,
      visibility: $("upVis").value, access: checked($("upPeople")).join(",")
    }).then(function (p) {
      return chosenImg ? uploadIcon(p.id, chosenImg).then(function () { return p; }) : p;
    }).then(function (p) {
      toast("Uploaded “" + p.title + "”");
      resetUpImg();
      chosen = null; fileInput.value = "";
      ["upTitle", "upSlug", "upDesc"].forEach(function (id) { $(id).value = ""; });
      $("upName").textContent = "";
      loadManage();
    }).catch(fail).then(function () { $("upBtn").textContent = "Upload"; $("upBtn").disabled = !chosen; });
  };

  function whoCan(a) {
    if (a.visibility !== "selected") return VIS[a.visibility];
    var names = people.filter(function (u) { return a.access.indexOf(u.id) >= 0 && !u.is_admin; })
      .map(function (u) { return u.username; });
    return names.length ? names.join(", ") : "Nobody yet (admins only)";
  }

  function loadManage() {
    return api("/api/admin/apps").then(function (d) {
      people = d.users; adminApps = {};
      d.apps.forEach(function (a) { adminApps[a.id] = a; });
      $("upPeople").innerHTML = checklist(members(), [], "username");
      $("appList").innerHTML = d.apps.length ? d.apps.map(function (a) {
        var url = location.origin + a.url;
        return '<div class="page" data-id="' + a.id + '">' +
          '<div class="head">' + appIcon(a, "thumb") + '<div class="title">' + esc(a.title) +
          '<span class="chip ' + a.visibility + '">' + VIS[a.visibility] + "</span></div></div>" +
          '<div class="meta">' + (a.description ? esc(a.description) + "<br>" : "") +
          "Who can use it: <b>" + esc(whoCan(a)) + "</b><br>" + (a.version ? "Version " + esc(a.version) + " · " : "") + "Updated " + when(a.updated) + " · " + a.files +
          (a.files === 1 ? " file" : " files") + " · " + size(a.bytes) + "</div>" +
          '<div class="link"><code>' + esc(url) + '</code><button class="btn small" data-act="copy">Copy</button>' +
          '<a class="btn small" target="_blank" rel="noopener" href="' + esc(a.url) + '">Open</a></div>' +
          '<div class="menu"><button class="btn small" data-act="edit">Edit name, image & access</button>' +
          '<button class="btn small" data-act="replace">Upload new version</button>' +
          '<button class="btn small danger" data-act="delete">Delete</button></div></div>';
      }).join("") : '<div class="empty">No apps yet. Upload one above.</div>';
    }).catch(fail);
  }

  $("appList").addEventListener("click", function (e) {
    var b = e.target.closest("[data-act]");
    if (!b) return;
    var a = adminApps[b.closest(".page").dataset.id];
    var act = b.dataset.act;
    if (act === "copy") {
      var url = location.origin + a.url;
      (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
        .then(function () { toast("Link copied"); }, function () { prompt("Copy this link:", url); });
    } else if (act === "replace") {
      replaceTarget = a; $("replaceFile").value = ""; $("replaceFile").click();
    } else if (act === "delete") {
      if (!confirm("Delete “" + a.title + "” and everyone's saved data in it? This can't be undone.")) return;
      api("/api/admin/apps/" + a.id, { method: "DELETE" }).then(function () { toast("Deleted"); loadManage(); }).catch(fail);
    } else if (act === "edit") {
      var newImg = null, dropImg = false;
      openDialog("Edit app",
        '<div><label>Image</label><div class="imgrow"><div class="imgpick" data-pick>' +
          (a.icon ? '<img src="' + esc(a.icon) + '" alt="">' : '<img class="hidden" alt=""><span>+ Image</span>') +
          '</div><div class="row"><button type="button" class="btn small" data-pick>Choose image…</button>' +
          '<button type="button" class="btn small danger' + (a.icon ? "" : " hidden") + '" data-drop>Remove</button></div>' +
          '<input type="file" class="hidden" data-file accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml"></div>' +
          '<div class="muted" style="margin-top:4px">Square images look best (at least 256×256).</div></div>' +
        '<div><label>Name</label><input name="title" value="' + esc(a.title) + '"></div>' +
        '<div><label>Short description</label><input name="description" maxlength="300" value="' + esc(a.description) + '"></div>' +
        '<div><label>Link name</label><input name="slug" autocapitalize="none" value="' + esc(a.slug) + '"></div>' +
        '<div><label>Who can use it</label><select name="visibility">' + visOptions(a.visibility) + "</select></div>" +
        '<div class="peopleBox"><label>People</label><div class="checks">' + checklist(members(), a.access, "username") + "</div></div>",
        "Save", function (f) {
          var vals = { title: f.title.value, description: f.description.value, slug: f.slug.value,
                       visibility: f.visibility.value, access: checked(f.querySelector(".checks")) };
          // the image goes first: if it fails, nothing else has changed yet and the dialog stays open to try again
          var img = newImg ? uploadIcon(a.id, newImg)
            : dropImg ? api("/api/admin/apps/" + a.id + "/icon", { method: "DELETE" }) : Promise.resolve();
          return img.then(function () {
            newImg = null; dropImg = false;
            return api("/api/admin/apps/" + a.id, { method: "PATCH", json: vals });
          }).then(function () { toast("Saved"); loadManage(); });
        });
      var fileEl = dlgForm.querySelector("[data-file]"), prevImg = dlgForm.querySelector(".imgpick img"),
          hintEl = dlgForm.querySelector(".imgpick span"), dropBtn = dlgForm.querySelector("[data-drop]");
      dlgForm.querySelectorAll("[data-pick]").forEach(function (el) { el.onclick = function () { fileEl.click(); }; });
      fileEl.onchange = function () {
        var f = fileEl.files[0];
        if (!f) return;
        if (!IMG_RE.test(f.type)) { toast("Use a PNG, JPG, GIF, WebP or SVG image", true); return; }
        newImg = f; dropImg = false; previewInto(f, prevImg, hintEl); dropBtn.classList.remove("hidden");
      };
      dropBtn.onclick = function () {
        newImg = null; dropImg = true; fileEl.value = "";
        prevImg.classList.add("hidden"); prevImg.removeAttribute("src");
        if (hintEl) hintEl.classList.remove("hidden");
        else { hintEl = document.createElement("span"); hintEl.textContent = "+ Image"; prevImg.after(hintEl); }
        dropBtn.classList.add("hidden");
      };
      var sel = dlgForm.visibility, box = dlgForm.querySelector(".peopleBox");
      var sync = function () { box.classList.toggle("hidden", sel.value !== "selected"); };
      sel.onchange = sync; sync();
    }
  });

  $("replaceFile").onchange = function () {
    var f = $("replaceFile").files[0];
    if (!f || !replaceTarget) return;
    toast("Uploading new version…");
    upload(f, { replace: replaceTarget.id })
      .then(function () { toast("Updated. Same link, everyone's data kept."); loadManage(); }).catch(fail);
  };

  // ================= PEOPLE (admin)
  function loadPeople() {
    return api("/api/admin/users").then(function (d) {
      allApps = d.apps; userRows = {};
      $("regOpen").checked = d.registration_open;
      var assignable = allApps.filter(function (a) { return a.visibility === "selected"; });
      $("nuApps").innerHTML = checklist(assignable, [], "title");
      $("users").innerHTML = "<tr><th>Person</th><th>Role</th><th>Apps</th><th>Saved data</th><th></th></tr>" +
        d.users.map(function (u) {
          userRows[u.id] = u;
          var n = u.is_admin ? "All" : allApps.filter(function (a) {
            return a.visibility === "users" || a.visibility === "public" || (a.visibility === "selected" && u.apps.indexOf(a.id) >= 0);
          }).length;
          return '<tr data-uid="' + u.id + '"><td><b>' + esc(u.username) + "</b>" + (u.id === me.id ? ' <span class="muted">(you)</span>' : "") +
            "</td><td>" + (u.is_admin ? "Admin" : "Member") + (u.must_change ? '<br><span class="muted">temp password</span>' : "") + "</td><td>" + n + "</td><td>" + size(u.data_bytes) +
            '</td><td><div class="row" style="justify-content:flex-end;flex-wrap:nowrap">' +
            (u.is_admin ? "" : '<button class="btn small" data-uact="apps">Apps</button>') +
            '<button class="btn small" data-uact="role">' + (u.is_admin ? "Make member" : "Make admin") + "</button>" +
            '<button class="btn small" data-uact="pw">Reset password</button>' +
            (u.id === me.id ? "" : '<button class="btn small danger" data-uact="del">Delete</button>') + "</div></td></tr>";
        }).join("");
    }).catch(fail);
  }
  $("regOpen").onchange = function () {
    api("/api/admin/settings", { method: "POST", json: { registration_open: $("regOpen").checked } })
      .then(function () { toast($("regOpen").checked ? "Self sign-up is on" : "Self sign-up is off"); }).catch(fail);
  };
  $("nuAdmin").onchange = function () { $("nuApps").closest("div").classList.toggle("hidden", $("nuAdmin").value === "1"); };
  $("addUser").onsubmit = function (e) {
    e.preventDefault();
    var name = $("nuName").value;
    api("/api/admin/users", { method: "POST", json: {
      username: name, password: $("nuPw").value, is_admin: $("nuAdmin").value === "1", apps: checked($("nuApps"))
    } }).then(function () { toast("Added " + name); $("addUser").reset(); $("nuAdmin").onchange(); loadPeople(); }).catch(fail);
  };
  $("users").addEventListener("click", function (e) {
    var b = e.target.closest("[data-uact]");
    if (!b) return;
    var u = userRows[b.closest("tr").dataset.uid], act = b.dataset.uact;
    if (act === "apps") {
      var assignable = allApps.filter(function (a) { return a.visibility === "selected"; });
      var open = allApps.filter(function (a) { return a.visibility === "users" || a.visibility === "public"; });
      var adminOnly = allApps.filter(function (a) { return a.visibility === "private"; });
      var fixed = function (list, on, why) {
        return list.map(function (a) {
          return '<label class="fixed" title="' + esc(why) + '"><input type="checkbox" disabled' + (on ? " checked" : "") + "> " + esc(a.title) + "</label>";
        }).join("");
      };
      openDialog("Apps for " + u.username,
        '<p class="muted" style="margin-top:0">Tick the apps ' + esc(u.username) + " can open.</p>" +
        '<div class="checks">' + (assignable.length ? checklist(assignable, u.apps, "title") : '<span class="none">No apps are set to “Selected people” yet.</span>') + "</div>" +
        (open.length ? '<label style="margin-top:12px">Open to everyone signed in</label><div class="checks">' + fixed(open, true, "Open to everyone") + "</div>" : "") +
        (adminOnly.length ? '<label style="margin-top:12px">Only admins</label><div class="checks">' + fixed(adminOnly, false, "Only admins") + "</div>" : "") +
        ((open.length || adminOnly.length) ? '<p class="muted">To choose who gets one of the greyed-out apps, go to <b>Apps → Edit name, image &amp; access</b> and set <b>Who can use it</b> to <b>Selected people</b>.</p>' : ""),
        "Save", function (f) {
          return api("/api/admin/users/" + u.id, { method: "PATCH", json: { apps: checked(f.querySelector(".checks")) } })
            .then(function () { toast("Saved"); loadPeople(); });
        });
    } else if (act === "role") {
      api("/api/admin/users/" + u.id, { method: "PATCH", json: { is_admin: !u.is_admin } })
        .then(function () { toast(u.username + " is now " + (u.is_admin ? "a member" : "an admin")); loadPeople(); }).catch(fail);
    } else if (act === "pw") {
      var pw = prompt("New password for " + u.username + " (8+ characters):");
      if (!pw) return;
      api("/api/admin/users/" + u.id + "/password", { method: "POST", json: { password: pw } })
        .then(function () { toast("Password reset. " + (u.id === me.id ? "" : u.username + " will choose a new one at next sign-in.")); }).catch(fail);
    } else if (act === "del" && confirm("Delete " + u.username + " and all of their saved data?")) {
      api("/api/admin/users/" + u.id, { method: "DELETE" }).then(function () { toast("Deleted " + u.username); loadPeople(); }).catch(fail);
    }
  });

  // ================= UPDATES (admin)
  var ghReport = [];
  var STATUS = { current: "Up to date", update: "Update available", "new": "Not installed" };
  function renderReport(report) {
    ghReport = report;
    $("ghList").innerHTML = report.length ? report.map(function (r, i) {
      var vers = r.versions.map(function (v, k) {
        return '<option value="' + v.sha + '">' + esc(v.version) + (k === 0 ? " (latest)" : "") + "</option>";
      }).join("");
      var main = r.status === "update" ? '<button class="btn small primary" data-gh="update">Update now</button>'
               : r.status === "new" ? '<button class="btn small primary" data-gh="add">Add as new app</button>' : "";
      return '<div class="page" data-i="' + i + '"><div class="title">' + esc(r.app ? r.app.title : r.name) +
        '<span class="chip ' + r.status + '">' + STATUS[r.status] + "</span></div>" +
        '<div class="meta">' + (r.app ? "Installed: <b>" + esc(r.app.version) + "</b> · " : "") +
        "Latest in repo: <b>" + esc(r.latest.version) + "</b><br><code>" + esc(r.latest.repo + "/" + r.latest.path) + "</code></div>" +
        '<div class="menu">' + main + (r.app && r.versions.length > 1 ?
          '<select data-gh="ver" style="width:auto;padding:4px 8px;font-size:13px">' + vers + "</select>" +
          '<button class="btn small" data-gh="pick">Install this version</button>' : "") + "</div></div>";
    }).join("") : '<div class="empty">Nothing found yet. Connect your repo below, then tap Check now.</div>';
  }
  function ghStatus(d) {
    var parts = [];
    if (d.last_check) parts.push("Last checked " + when(d.last_check));
    if (d.config && d.config.auto) parts.push("automatic updates on");
    $("ghStatus").innerHTML = (d.last_error ? '<div class="err-box">' + esc(d.last_error) + "</div>" : "") + esc(parts.join(" · "));
  }
  function loadUpdates() {
    return api("/api/admin/updates").then(function (d) {
      var c = d.config;
      $("ghRepo").value = c.repo; $("ghBranch").value = c.branch; $("ghFolder").value = c.folder;
      $("ghToken").value = ""; $("ghToken").placeholder = c.has_token ? "Saved ✓ (leave blank to keep)" : "github_pat_…";
      $("ghForget").classList.toggle("hidden", !c.has_token);
      $("ghAuto").checked = c.auto; $("ghInterval").value = String(c.interval);
      if (!$("ghInterval").value) $("ghInterval").value = "60";
      ghStatus(d); renderReport(d.report);
      markUpdatesTab(!!d.token_alert);
      var tokInfo = $("ghTokInfo");
      if (!tokInfo) { tokInfo = document.createElement("div"); tokInfo.id = "ghTokInfo"; $("ghToken").parentNode.appendChild(tokInfo); }
      if (d.token_alert) {
        tokInfo.innerHTML = '<div class="err-box" style="margin-top:8px"><b>' + esc(tokenTitle(d.token_alert)) + '.</b> <a href="#" data-tokhelp>How to renew it</a></div>';
        tokInfo.querySelector("[data-tokhelp]").onclick = function (e) { e.preventDefault(); var a = Object.assign({}, d.token_alert, { snoozable: false }); showTokenAlert(a); };
      } else {
        tokInfo.innerHTML = d.token_expires ? '<div class="muted" style="margin-top:4px">Token expires ' +
          new Date(d.token_expires * 1000).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" }) +
          ". You'll get a reminder a week before.</div>" : "";
      }
      $("ghLog").innerHTML = d.log.length ? "<table><tr><th>When</th><th>App</th><th>Version</th><th>How</th></tr>" +
        d.log.map(function (l) {
          return "<tr><td>" + when(l.ts) + "</td><td>" + esc(l.title) + "</td><td>" + esc(l.version) + "</td><td>" +
            ({ auto: "Automatic", manual: "By you", "new": "Added" }[l.how] || esc(l.how)) + "</td></tr>";
        }).join("") + "</table>" : '<div class="muted">No updates installed yet.</div>';
    }).catch(fail);
  }
  $("ghForm").onsubmit = function (e) {
    e.preventDefault();
    api("/api/admin/updates/config", { method: "POST", json: {
      repo: $("ghRepo").value, branch: $("ghBranch").value, folder: $("ghFolder").value,
      token: $("ghToken").value, auto: $("ghAuto").checked, interval: $("ghInterval").value
    } }).then(function () { toast("Saved. Checking your repo…"); return checkNow(); }).catch(fail);
  };
  $("ghForget").onclick = function () {
    if (!confirm("Remove the saved GitHub token? Update checks will stop until you add a new one.")) return;
    api("/api/admin/updates/config", { method: "POST", json: {
      repo: $("ghRepo").value, branch: $("ghBranch").value, folder: $("ghFolder").value,
      auto: $("ghAuto").checked, interval: $("ghInterval").value, clear_token: true
    } }).then(function () { toast("Token removed"); loadUpdates(); }).catch(fail);
  };
  function checkNow() {
    $("ghCheck").disabled = true; $("ghCheck").textContent = "Checking…";
    return api("/api/admin/updates/check", { method: "POST" })
      .then(function () { toast("Checked"); }).catch(fail)
      .then(function () { $("ghCheck").disabled = false; $("ghCheck").textContent = "Check now"; return loadUpdates(); });
  }
  $("ghCheck").onclick = checkNow;
  $("ghList").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-gh]");
    if (!b) return;
    var r = ghReport[b.closest(".page").dataset.i], sha = r.latest.sha, msg;
    if (b.dataset.gh === "pick") {
      sha = b.closest(".menu").querySelector("select").value;
      var v = r.versions.filter(function (x) { return x.sha === sha; })[0];
      if (!confirm("Install version " + v.version + " of " + (r.app ? r.app.title : r.name) + "? Everyone's saved data is kept.")) return;
      msg = "Installed " + v.version;
    } else if (b.dataset.gh === "add") {
      msg = "Added “" + r.name + "”. It's hidden until you choose who can use it in Manage apps.";
    } else {
      msg = "Updated to " + r.latest.version;
    }
    b.disabled = true; b.textContent = "Installing…";
    api("/api/admin/updates/install", { method: "POST", json: { key: r.key, sha: sha, app_id: r.app ? r.app.id : null } })
      .then(function () { toast(msg); loadUpdates(); }).catch(function (err) { fail(err); loadUpdates(); });
  });

  // ================= GitHub token reminder (admins)
  function tokenTitle(a) {
    if (a.state === "expiring") return a.days_left > 0 ? "Your GitHub token expires in " + a.days_left + " day" + (a.days_left === 1 ? "" : "s") : "Your GitHub token expires today";
    if (a.state === "expired") return "Your GitHub token has expired";
    return "GitHub stopped accepting your token";
  }
  function tokenStepsHtml(a) {
    var date = a.expires ? new Date(a.expires * 1000).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" }) : "";
    var lead = a.state === "expiring"
      ? "On " + esc(date) + " PageVault will stop finding app updates until you give it a new token. Your apps and everyone's data aren't affected."
      : a.state === "expired"
        ? "It expired on " + esc(date) + ", so PageVault can't check GitHub for app updates. Your apps and everyone's data are fine."
        : "GitHub turned the saved token down. It may have been deleted or regenerated. Until you add a new one, PageVault can't check for app updates. Your apps and data are fine.";
    return '<p style="margin-top:-4px">' + lead + "</p>" +
      '<ol style="padding-left:20px;margin:10px 0;line-height:1.55">' +
      "<li>Open GitHub's token page (button below). If you get lost: your profile picture → <b>Settings</b> → <b>Developer settings</b> → <b>Personal access tokens</b> → <b>Fine-grained tokens</b>.</li>" +
      "<li>Click your PageVault token, then <b>Regenerate token</b>. Pick a new expiration and confirm. It keeps the same repos and permissions.</li>" +
      "<li><b>Copy the new token</b>. GitHub only shows it once.</li>" +
      "<li>Back here, go to <b>Updates</b>, paste it into <b>Access token</b> and click <b>Save</b>.</li></ol>" +
      '<div class="row" style="margin-top:6px">' +
      '<a class="btn primary" style="text-decoration:none" target="_blank" rel="noopener" href="' + esc(a.github_url) + '">Open GitHub token page ↗</a>' +
      '<button type="button" class="btn" data-tok="paste">Paste new token</button>' +
      (a.snoozable === false ? "" : '<button type="button" class="btn" data-tok="later">Remind me tomorrow</button>') + "</div>";
  }
  function showTokenAlert(a) {
    openDialog(tokenTitle(a), tokenStepsHtml(a), null, null);
    dlgForm.querySelectorAll("[data-tok]").forEach(function (b) {
      b.onclick = function () {
        dlg.close();
        if (b.dataset.tok === "later") api("/api/admin/updates/snooze", { method: "POST" }).then(function () { toast("I'll remind you tomorrow"); }).catch(fail);
        else { showTab("updates"); setTimeout(function () { $("ghToken").focus(); $("ghToken").scrollIntoView({ block: "center" }); }, 300); }
      };
    });
  }
  function markUpdatesTab(on) {
    var b = document.querySelector('#tabs button[data-tab="updates"]');
    if (b) { b.classList.toggle("alert", !!on); b.title = on ? "Your GitHub token needs attention" : ""; }
  }

  // ================= ACCOUNT
  $("exportAll").onclick = function () {
    var b = this;
    b.disabled = true; b.textContent = "Preparing…";
    location.href = "/api/export";
    setTimeout(function () { b.disabled = false; b.textContent = "Download everything"; }, 8000);
  };
  $("pwForm").onsubmit = function (e) {
    e.preventDefault();
    api("/api/account/password", { method: "POST", json: { current: $("pwCur").value, new: $("pwNew").value } })
      .then(function () { toast("Password updated"); $("pwForm").reset(); }).catch(fail);
  };

  // ================= boot
  // logo intro: let it play at least 1.9 s, then fade into the dashboard once it's ready
  var splashDone = false;
  function hideSplash() {
    var sp = $("splash");
    if (splashDone || !sp) return;
    splashDone = true;
    var left = Math.max(0, 1900 - (Date.now() - (window.__pvSplashStart || 0)));
    if (document.documentElement.classList.contains("nosplash")) left = 0;
    setTimeout(function () {
      sp.classList.add("out");
      setTimeout(function () { sp.remove(); }, 600);
    }, left);
  }
  setTimeout(hideSplash, 4000);
  api("/api/me").then(function (d) {
    if (!d.user) { location.href = "/login"; return; }
    me = d.user;
    $("who").textContent = me.username;
    $("role").textContent = me.is_admin ? "Administrator" : "Member";
    $("avatar").textContent = (me.username[0] || "?").toUpperCase();
    $("avatar").style.background = "linear-gradient(135deg,hsl(" + hue(me.username) + ",70%,55%),hsl(" + ((hue(me.username) + 40) % 360) + ",70%,45%))";
    if (d.version) { $("ver").textContent = "Version " + d.version; $("footBrand").textContent = "PageVault " + d.version + " · self-hosted · your data stays on your server"; }
    greet();
    if (me.must_change) {
      document.body.classList.add("forcepw");
      $("tab-apps").classList.add("hidden");
      $("forcePw").classList.remove("hidden");
      hideSplash();
      $("forceForm").onsubmit = function (e) {
        e.preventDefault();
        $("fpErr").textContent = "";
        if ($("fpNew").value !== $("fpConfirm").value) { $("fpErr").textContent = "Passwords don't match."; return; }
        api("/api/account/password", { method: "POST", json: { new: $("fpNew").value } })
          .then(function () { location.reload(); })
          .catch(function (err) { $("fpErr").textContent = err.message; });
      };
      return;
    }
    document.querySelectorAll(".admin-only").forEach(function (el) { el.classList.toggle("hidden", !me.is_admin); });
    if (me.is_admin) { api("/api/admin/apps").then(function (r) { people = r.users; drawDash(); }).catch(function () {}); loadDashUpdates(); }
    if (me.is_admin && d.token_alert) { markUpdatesTab(true); setTimeout(function () { showTokenAlert(d.token_alert); }, 400); }
    loadApps().then(hideSplash, hideSplash);
  }).catch(function (e) { hideSplash(); fail(e); });
})();
