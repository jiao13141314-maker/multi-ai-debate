/* 多AI辩论 · 前端逻辑（网页版与 Windows 程序版共用同一份） */
(function () {
  "use strict";

  var S = {
    roles: [],
    sessions: [],
    session: null,
    limits: { max_rounds: 2, default_chars: 150 },
    unit: "元",
    viewId: null,
    configRoles: [],
    configOpen: false,
    usageOpen: false,
    usageData: null,
    balancing: {},
    settings: {},
    settingsDirty: false,
    needFull: false,
    appearOpen: false,
    promptOpen: false,
    dataDir: "",
    version: "",
    selfUpdate: false,
    aboutOpen: false,
    updateInfo: null,
    hasNew: false,
    dlTimer: null,
    dlActive: false,
    dlPolling: false,
    creatingDebate: false,
    dataWarned: false,
    providers: null,
    defaultRepo: "",
    updateSources: null,
    token: localStorage.getItem("debate_token") || ""
  };

  var WP_PRESETS = {
    none: "none",
    aurora: "linear-gradient(135deg,#a8edea 0%,#c3d3ff 50%,#fed6e3 100%)",
    sunset: "linear-gradient(135deg,#ffecd2 0%,#fcb69f 55%,#f78ca0 100%)",
    mint: "linear-gradient(160deg,#d4fc79 0%,#96e6a1 60%,#5ad1c4 100%)",
    paper: "repeating-linear-gradient(45deg,#f7f3e8,#f7f3e8 4px,#efe9db 4px,#efe9db 8px)"
  };
  var lastAwaitKey = "";
  var appearTimer = null;

  var KIND_LABEL = { proposer: "提议", critic: "质疑", host: "主持人" };
  var KIND_OPTIONS = [
    ["proposer", "提议（立论）"],
    ["critic", "质疑（挑漏洞）"],
    ["host", "主持人（收敛）"]
  ];
  var PHASE_NAME = { opening: "立论阶段", cross: "交叉质询", rebuttal: "回应阶段", verdict: "收敛阶段" };
  var STATUS_TEXT = { connected: "已连接", disconnected: "未连接", checking: "检测中…", unknown: "未检测" };

  var renderedIds = [];
  var renderedSessionKey = "";
  var lastRolesJson = "";
  var lastMembersJson = "";
  var lastSessionsJson = "";
  var lastHeaderKey = "";
  var liveKey = "";
  var liveEl = null;
  var liveFull = "";
  var liveShown = 0;
  var stickBottom = true;
  var pillShown = false;
  var atState = { open: false, items: [], index: 0, start: 0, end: 0 };
  var atBlurTimer = null;
  var toastTimer = null;
  var renameSid = null;
  var menuSid = null;
  var promptShown = false;
  var polling = false;
  var typeTimer = null;
  var pollTimer = null;
  var scrollScheduled = false;
  var lastSettingsJson = "";

  /* ------------------------------ 基础 ------------------------------ */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function roleById(id) {
    var list = S.roles || [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  function avatarSrc(url) {
    if (!url) return "";
    if (!S.token) return url;
    return url + (url.indexOf("?") >= 0 ? "&" : "?") + "token=" + encodeURIComponent(S.token);
  }

  /** 统一头像：有自定义图片用图片，否则用色块 + 首字。rid 可选。 */
  function avatarHtml(name, color, rid) {
    var role = rid ? roleById(rid) : null;
    var col = safeColor(color);
    if (role && role.avatar_url) {
      return '<span class="avatar has-img" style="background:' + esc(col) + '">' +
        '<img src="' + esc(avatarSrc(role.avatar_url)) + '" alt=""></span>';
    }
    return '<span class="avatar" style="background:' + esc(col) + '">' + esc(firstChar(name)) + "</span>";
  }

  function themeIsDark(theme) {
    if (theme === "dark") return true;
    if (theme === "auto" && window.matchMedia) {
      return window.matchMedia("(prefers-color-scheme: dark)").matches;
    }
    return false;
  }

  /** 把 settings 里的外观项应用到页面（主题/字号/字体/文字色/壁纸）。 */
  function applyAppearance(st) {
    st = st || {};
    var root = document.documentElement;
    var theme = st.theme || "light";
    var dark = themeIsDark(theme);
    root.setAttribute("data-theme", dark ? "dark" : "light");
    var fs = Number(st.font_size) || 14;
    if (fs < 12) fs = 12;
    if (fs > 20) fs = 20;
    root.style.setProperty("--fs-scale", String(Math.round((fs / 14) * 1000) / 1000));
    root.setAttribute("data-font", st.font_family || "system");
    if (st.text_color) root.style.setProperty("--text", st.text_color);
    else root.style.removeProperty("--text");
    var wp = st.wallpaper || "none";
    var img = "";
    if (wp === "custom") {
      img = "url('" + avatarSrc("/api/wallpaper?v=" + (st.wallpaper_ver || 0)) + "')";
    } else if (WP_PRESETS[wp] && wp !== "none") {
      img = WP_PRESETS[wp];
    }
    root.style.setProperty("--wp-image", img || "none");
    var dim = Number(st.wallpaper_dim);
    if (isNaN(dim)) dim = 55;
    dim = Math.max(0, Math.min(85, dim)) / 100;
    var maskColor = dark ? "14,20,28" : "246,248,251";
    root.style.setProperty("--wp-mask", "rgba(" + maskColor + "," + dim.toFixed(2) + ")");
  }

  function firstChar(name) {
    var s = String(name || "?").trim();
    return s ? Array.from(s)[0].toUpperCase() : "?";
  }
  function fmtTime(ts) {
    if (!ts) return "";
    var p = String(ts).split(" ");
    var t = p[p.length - 1] || "";
    return t.slice(0, 5);
  }
  function fmtWhen(ts) {
    if (!ts) return "";
    var today = new Date();
    var ymd = today.getFullYear() + "-" + String(today.getMonth() + 1).padStart(2, "0") + "-" + String(today.getDate()).padStart(2, "0");
    if (String(ts).indexOf(ymd) === 0) return String(ts).slice(11, 16);
    return String(ts).slice(5, 16);
  }
  function statusText(s) { return STATUS_TEXT[s] || "未检测"; }

  function safeColor(c) {
    return /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(String(c || "")) ? c : "#3B82F6";
  }
  function fmtTokens(n) {
    n = Number(n) || 0;
    if (n >= 1000000) return (n / 1000000).toFixed(2) + "M";
    if (n >= 1000) return (n / 1000).toFixed(1) + "k";
    return String(n);
  }
  function fmtCost(cost, unit) {
    if (cost == null || isNaN(Number(cost))) return "";
    var n = Number(cost);
    var txt;
    if (n === 0) txt = "0";
    else if (n < 0.0001) txt = "<0.0001";
    else if (n < 0.01) txt = n.toFixed(4);
    else txt = n.toFixed(2);
    return txt + " " + (unit || S.unit || "元");
  }
  function fmtUsageLine(u) {
    if (!u || !u.total_tokens) return "";
    var s = fmtTokens(u.total_tokens) + " tokens（入 " + fmtTokens(u.prompt_tokens) + " / 出 " + fmtTokens(u.completion_tokens) + "）";
    if (u.cost != null) s += " · ≈ " + fmtCost(u.cost, u.unit);
    if (u.estimated) s += " · 估算";
    return s;
  }
  function takeTokenFromUrl() {
    try {
      var u = new URL(window.location.href);
      var t = u.searchParams.get("token");
      if (!t) return;
      S.token = t;
      localStorage.setItem("debate_token", t);
      u.searchParams.delete("token");
      window.history.replaceState(null, "", u.pathname + (u.search || "") + (u.hash || ""));
    } catch (e) { /* 旧浏览器不支持 URL 时忽略 */ }
  }

  function toast(msg) {
    var el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.add("hidden"); }, 2400);
  }

  function api(method, url, body) {
    var opt = { method: method, headers: {}, cache: "no-store" };
    if (S.token) opt.headers["X-Debate-Token"] = S.token;
    if (body !== undefined) {
      opt.headers["Content-Type"] = "application/json";
      opt.body = JSON.stringify(body);
    }
    return fetch(url, opt).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (resp.status === 401) {
          $("#tokenMask").classList.remove("hidden");
          setTimeout(function () { $("#tokenInput").focus(); }, 50);
          throw new Error(data.error || "需要访问口令");
        }
        if (!resp.ok) throw new Error(data.error || ("请求失败（" + resp.status + "）"));
        return data;
      });
    });
  }

  function copyText(text) {
    if (!text) return;
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast("已复制"); }, function () { fallbackCopy(text); });
    } else {
      fallbackCopy(text);
    }
  }
  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); toast("已复制"); } catch (e) { toast("复制失败"); }
    document.body.removeChild(ta);
  }

  /* ------------------------------ 左侧会话列表 ------------------------------ */

  function sessStatusLabel(st) {
    if (st === "running") return ["进行中", "st-run"];
    if (st === "waiting") return ["等待粘贴", "st-run"];
    if (st === "paused") return ["已暂停", "st-paused"];
    if (st === "finished") return ["已结束", "st-finished"];
    return ["未开始", ""];
  }

  function renderSessions() {
    var data = S.sessions || [];
    var json = JSON.stringify(data) + "|" + (S.viewId || "");
    if (json === lastSessionsJson) return;
    lastSessionsJson = json;
    $("#sessionCount").textContent = String(data.length);

    if (!data.length) {
      $("#sessionList").innerHTML = '<div class="sess-empty">还没有辩论会话<br>点下方「＋ 新建辩论」开始</div>';
      return;
    }
    $("#sessionList").innerHTML = data.map(function (s) {
      var st = sessStatusLabel(s.status);
      return (
        '<div class="sess-item' + (s.id === S.viewId ? " active" : "") + '" data-sid="' + esc(s.id) + '" title="' + esc(s.title) + '">' +
          '<div class="sess-main">' +
            '<div class="sess-top"><span class="sess-title">' + esc(s.title || "未命名辩论") + "</span>" +
              '<span class="sess-time">' + esc(fmtWhen(s.updated_at)) + "</span></div>" +
            '<div class="sess-meta"><span>' + esc(s.role_count || 0) + " 个角色</span><span>·</span><span>" + esc(s.rounds || 2) + ' 轮</span><span>·</span><span class="' + st[1] + '">' + st[0] + "</span></div>" +
          "</div>" +
          '<button class="sess-more" data-more="' + esc(s.id) + '" title="更多">⋯</button>' +
        "</div>"
      );
    }).join("");
  }

  /* ------------------------------ 群成员头像条 ------------------------------ */

  function renderMembers() {
    var roles = S.roles || [];
    var json = JSON.stringify(roles);
    if (json === lastMembersJson) return;
    lastMembersJson = json;
    var bar = $("#membersBar");
    if (!roles.length) {
      bar.innerHTML = '<div class="members-empty">还没有配置 AI 角色，<button id="lnkGoConfig">去设置里添加</button></div>';
      var lnk = $("#lnkGoConfig");
      if (lnk) lnk.addEventListener("click", function () { openConfig(); });
      return;
    }
    bar.innerHTML = roles.map(function (r) {
      var st = r.conn_status || "unknown";
      var tip = r.name + " · 模型 " + (r.model || "未填") + " · " + statusText(st) +
        (r.conn_reason ? "（" + r.conn_reason + "）" : "") + (r.conn_detail && st === "connected" ? "（" + r.conn_detail + "）" : "");
      return (
        '<div class="member" data-role-id="' + esc(r.id) + '" title="' + esc(tip) + '">' +
          '<span class="m-av">' + avatarHtml(r.name, r.color, r.id) +
          '<span class="m-dot ' + esc(st) + '"></span></span>' +
          '<span class="m-name">' + esc(r.name) + "</span>" +
        "</div>"
      );
    }).join("");
  }

  /* ------------------------------ 顶栏 / 状态 ------------------------------ */

  function renderHeader() {
    var d = S.session;
    var title = d ? (d.title || "未命名辩论") : "多AI辩论";
    var progress = "未开始";
    var sub = "选一个历史会话，或点「新建辩论」开始";
    var isRunning = false, isPaused = false;

    if (d) {
      isRunning = d.status === "running";
      isPaused = d.status === "paused";
      if (d.status === "finished") {
        progress = "已结束";
        sub = "本轮已结束 · 可导出 Markdown 或新建辩论";
      } else if (d.status === "waiting" && d.awaiting) {
        progress = "等待 @" + (d.awaiting.name || "角色") + " 粘贴回答";
        sub = "复制提示词到网页版 AI，再把回答贴回下面";
      } else if (d.topic) {
        progress = "第 " + (d.round || 1) + "/" + (d.rounds || 2) + " 轮 · " + (PHASE_NAME[d.phase] || "准备中");
        if (d.status === "paused") {
          sub = "已暂停 · 点「继续」接着跑";
        } else if (d.live) {
          sub = d.live.name + " 正在发言 · " + (PHASE_NAME[d.phase] || "");
        } else if (isRunning) {
          sub = "辩论进行中 · " + (PHASE_NAME[d.phase] || "");
        } else {
          sub = "未开始 · 点「继续」开始";
        }
      } else {
        progress = "未开始";
      }
    }

    var usageLine = d && d.usage && d.usage.total_tokens ? fmtUsageLine(d.usage) : "";
    var key = [title, sub, progress, d && d.status, usageLine].join("|");
    if (key !== lastHeaderKey) {
      lastHeaderKey = key;
      $("#chatTitle").textContent = title;
      $("#chatSub").textContent = sub;
      $("#progress").textContent = progress;
      $("#tbSub").textContent = d && d.topic ? d.topic : "本地多模型圆桌 · 轮流发言";
      var cu = $("#chatUsage");
      if (cu) {
        cu.textContent = usageLine ? ("本场消耗 " + usageLine) : "";
        cu.title = usageLine ? ("本场消耗：" + usageLine + "（点顶栏「用量」查看明细与余额）") : "本场辩论的 token 消耗与估算费用";
      }
    }

    $("#btnStop").classList.toggle("hidden", !isRunning);
    $("#btnResume").classList.toggle("hidden", !isPaused);

    var connected = S.roles.filter(function (r) { return r.conn_status === "connected"; }).length;
    var connText = S.roles.length ? ("角色 " + S.roles.length + " · 已连接 " + connected) : "";
    var cs = $("#composerStatus");
    if (cs.textContent !== connText) cs.textContent = connText;

    var input = $("#input");
    var ph;
    if (!d) ph = "输入辩题并回车，新建一场辩论…";
    else if (isRunning || isPaused) ph = "辩论进行中，可补充发言；@ 可点名角色…";
    else ph = "输入消息，@ 可点名角色…";
    if (input.placeholder !== ph) input.placeholder = ph;
  }

  /* ------------------------------ 消息流 ------------------------------ */

  function mentionHtml(escapedText) {
    return escapedText.replace(/@([^\s@，。,.!?！？:：;；]+)/g, '<span class="mention">@$1</span>');
  }

  function msgCopyText(m) {
    if (!m) return "";
    if (m.type === "ai") return m.text || "";
    if (m.type === "user") return m.text || "";
    if (m.type === "system") return m.text || "";
    if (m.type === "verdict") {
      var lines = ["【主持结论】" + (m.by || "")];
      (m.sections || []).forEach(function (sec) {
        if (sec.items && sec.items.length) lines.push(sec.label + "：" + sec.items.join("；"));
        else lines.push(sec.label + "：" + (sec.text || ""));
      });
      return lines.join("\n");
    }
    return "";
  }

  function quoteHtml(quote) {
    if (!quote || !quote.ref) return "";
    return '<div class="quote" data-ref="' + esc(quote.ref) + '" title="点击查看原消息">↪ 回复 #' +
      esc(quote.ref) + " · " + esc(quote.author || "") + "：" + esc(quote.text || "") + "</div>";
  }

  function usageTag(m) {
    var u = m && m.usage;
    if (!u || !u.total_tokens) return "";
    var txt = fmtTokens(u.total_tokens) + " tok";
    if (u.cost != null) txt += " · " + fmtCost(u.cost, u.unit);
    var tip = "输入 " + u.prompt_tokens + " / 输出 " + u.completion_tokens + " tokens" +
      (u.estimated ? "（接口未返回用量，按字数估算）" : "（接口返回）");
    return '<span class="msg-usage" title="' + esc(tip) + '">' + esc(txt) + "</span>";
  }

  function messageNode(m) {
    if (m.type === "system") {
      var sys = document.createElement("div");
      sys.className = "sys-row";
      sys.setAttribute("data-mid", m.id);
      sys.innerHTML = '<div class="sys-text">' + mentionHtml(esc(m.text)) + "</div>";
      return sys;
    }
    if (m.type === "verdict") {
      var v = document.createElement("div");
      v.className = "verdict-row";
      v.setAttribute("data-mid", m.id);
      var secs = (m.sections || []).map(function (sec) {
        if (sec.items && sec.items.length) {
          return '<div class="verdict-sec"><b>' + esc(sec.label) + "</b><ul>" +
            sec.items.map(function (it) { return "<li>" + esc(it) + "</li>"; }).join("") + "</ul></div>";
        }
        return '<div class="verdict-sec"><b>' + esc(sec.label) + "</b>：" + esc(sec.text || "") + "</div>";
      }).join("");
      v.innerHTML = '<div class="verdict-card" title="点击复制结论"><div class="verdict-title">主持结论 ' +
        '<span class="by">' + esc(m.by || "") + " · " + esc(fmtTime(m.ts)) + "</span></div>" + secs + "</div>";
      return v;
    }
    var isUser = m.type === "user";
    var color = isUser ? "linear-gradient(135deg,#12b7f5,#0072ff)" : (m.color || "#3B82F6");
    var name = isUser ? "我" : (m.name || "角色");
    var kindLabel = isUser ? "" : (KIND_LABEL[m.kind] || "");
    var wrap = document.createElement("div");
    wrap.className = "msg-row " + (isUser ? "user" : "ai");
    wrap.setAttribute("data-mid", m.id);
    var meta = isUser
      ? '<div class="msg-meta"><span class="msg-time">' + esc(fmtTime(m.ts)) + '</span><span class="msg-name">我</span></div>'
      : '<div class="msg-meta"><span class="msg-name">' + esc(name) + "</span>" +
        (kindLabel ? '<span class="kind-tag">' + esc(kindLabel) + "</span>" : "") +
        '<span class="msg-time">' + esc(fmtTime(m.ts)) + "</span>" + usageTag(m) + "</div>";
    wrap.innerHTML =
      avatarHtml(name, color, m.role_id) +
      '<div class="msg-main">' + meta +
        '<div class="bubble" title="点击复制">' + quoteHtml(m.quote) +
          "<div>" + mentionHtml(esc(m.text)) + (m.partial ? '<span class="typing-tag">（已停止）</span>' : "") + "</div>" +
        "</div>" +
      "</div>";
    return wrap;
  }

  function emptyNode(kind) {
    var div = document.createElement("div");
    div.className = "empty-state";
    div.id = "emptyState";
    if (kind === "noroles") {
      div.innerHTML = '<div class="empty-logo">辩</div><div class="empty-title">还没有配置 AI 角色</div>' +
        '<div class="empty-desc">去设置里添加角色并填好 API 地址、密钥、模型名<br>检测显示「已连接」后即可开始辩论' +
        '<br><button id="emptyGoConfig">去设置里添加</button></div>';
    } else if (kind === "nosession") {
      div.innerHTML = '<div class="empty-logo">辩</div><div class="empty-title">还没有辩论会话</div>' +
        '<div class="empty-desc">点「新建辩论」填一个辩题，AI 们才会开始<br>' +
        '<button id="emptyNewDebate">＋ 新建辩论</button></div>';
    }
    return div;
  }

  function scrollBottom() {
    var box = $("#messages");
    box.scrollTop = box.scrollHeight;
  }

  /** 流式阶段用 rAF 合并滚动，避免打字机每次 tick 都强制一次同步布局。 */
  function scheduleScroll() {
    if (scrollScheduled) return;
    scrollScheduled = true;
    var run = function () { scrollScheduled = false; scrollBottom(); };
    if (window.requestAnimationFrame) requestAnimationFrame(run); else setTimeout(run, 16);
  }

  function hidePill() {
    pillShown = false;
    $("#newMsgPill").classList.add("hidden");
  }
  function showPill() {
    if (pillShown) return;
    pillShown = true;
    $("#newMsgPill").classList.remove("hidden");
  }

  function updateLiveEl() {
    var box = $("#messages");
    var d = S.session;
    var live = d && d.status === "running" ? d.live : null;
    if (!live) {
      if (liveEl && liveEl.parentNode) liveEl.parentNode.removeChild(liveEl);
      liveEl = null;
      liveKey = "";
      return;
    }
    var key = [live.role_id, live.phase, live.ts].join("|");
    if (key !== liveKey || !liveEl) {
      liveKey = key;
      liveFull = "";
      liveShown = 0;
      if (liveEl && liveEl.parentNode) liveEl.parentNode.removeChild(liveEl);
      liveEl = document.createElement("div");
      liveEl.className = "msg-row ai live-msg";
      liveEl.innerHTML =
        avatarHtml(live.name, live.color, live.role_id) +
        '<div class="msg-main">' +
          '<div class="msg-meta"><span class="msg-name">' + esc(live.name || "") + "</span>" +
            '<span class="kind-tag">' + esc(KIND_LABEL[live.kind] || "") + "</span>" +
            '<span class="msg-time">' + esc(fmtTime(live.ts)) + "</span></div>" +
          '<div class="bubble live-bubble">' + quoteHtml(live.quote) +
            '<span class="live-text"></span><span class="caret"></span></div>' +
          '<div class="typing-row"><span class="dots"><span></span><span></span><span></span></span>正在输入…</div>' +
        "</div>";
      var av = liveEl.querySelector(".avatar");
      if (av && !av.classList.contains("has-img")) av.textContent = firstChar(live.name || "?");
      box.appendChild(liveEl);
    }
    liveFull = live.text || "";
    if (liveShown > liveFull.length) liveShown = liveFull.length;
    // 同步引用（流式阶段可能更新）
    var qBox = liveEl.querySelector(".quote");
    if (live.quote && !qBox) {
      var bubble = liveEl.querySelector(".bubble");
      if (bubble) bubble.insertAdjacentHTML("afterbegin", quoteHtml(live.quote));
    }
    var typing = liveEl.querySelector(".typing-row");
    if (typing) typing.style.display = liveFull ? "flex" : "none";
  }

  function tickTypewriter() {
    if (!liveEl || !liveEl.parentNode) return;
    if (liveShown >= liveFull.length) return;
    if (document.hidden) return;
    var diff = liveFull.length - liveShown;
    var step = Math.max(1, Math.ceil(diff / 4));
    liveShown = Math.min(liveFull.length, liveShown + step);
    var span = liveEl.querySelector(".live-text");
    if (span) span.textContent = liveFull.slice(0, liveShown);
    if (stickBottom) scheduleScroll(); else showPill();
  }

  function renderMessages() {
    var box = $("#messages");
    var d = S.session;

    // 空态
    if (!S.roles.length) {
      if (!box.querySelector("#emptyState")) {
        box.innerHTML = "";
        box.appendChild(emptyNode("noroles"));
      }
      if (liveEl) { liveEl = null; liveKey = ""; }
      renderedIds = [];
      return;
    }
    if (!d) {
      if (!box.querySelector("#emptyState")) {
        box.innerHTML = "";
        box.appendChild(emptyNode("nosession"));
      }
      if (liveEl) { liveEl = null; liveKey = ""; }
      renderedIds = [];
      return;
    }
    var empty = box.querySelector("#emptyState");
    if (empty) empty.remove();

    var msgs = d.messages || [];
    var sessKey = d.id || "new";
    var mismatch = sessKey !== renderedSessionKey || msgs.length < renderedIds.length;
    if (!mismatch) {
      for (var i = 0; i < renderedIds.length; i++) {
        if (msgs[i].id !== renderedIds[i]) { mismatch = true; break; }
      }
    }
    if (mismatch) {
      $$(".msg-row, .sys-row, .verdict-row", box).forEach(function (n) { n.remove(); });
      renderedIds = [];
      renderedSessionKey = sessKey;
      stickBottom = true;
      hidePill();
    }

    var added = 0;
    for (var j = renderedIds.length; j < msgs.length; j++) {
      var node = messageNode(msgs[j]);
      var beforeLive = liveEl && liveEl.parentNode === box ? liveEl : null;
      if (beforeLive) box.insertBefore(node, beforeLive); else box.appendChild(node);
      renderedIds.push(msgs[j].id);
      added++;
    }
    updateLiveEl();
    if (added) {
      if (stickBottom) scrollBottom(); else showPill();
    }
  }

  /* ------------------------------ 轮询 ------------------------------ */

  function applyState(data) {
    if (data.data_warnings && data.data_warnings.length && !S.dataWarned) {
      S.dataWarned = true;
      toast(data.data_warnings[0]);
    }
    if (data.roles) S.roles = data.roles;
    if (data.sessions) S.sessions = data.sessions;
    if (data.limits) S.limits = data.limits;
    if (data.unit) S.unit = data.unit;
    if (data.settings && !S.settingsDirty) {
      // 本地有未保存的外观改动时，不用轮询回来的旧值覆盖
      var sj = JSON.stringify(data.settings);
      S.settings = data.settings;
      // 设置没变就不重复写 CSS 变量（避免整页样式重算）
      if (sj !== lastSettingsJson) {
        lastSettingsJson = sj;
        applyAppearance(S.settings);
      }
    }
    if (data.data_dir) S.dataDir = data.data_dir;
    if (data.version) S.version = data.version;
    if ("self_update" in data) S.selfUpdate = !!data.self_update;
    if ("session" in data) {
      var inc = data.session;
      if (inc && inc.id) {
        var offset = inc.messages_offset || 0;
        if (S.session && S.session.id === inc.id && offset > 0) {
          // 增量快照：把新消息接在本地已有消息后面
          var base = S.session.messages || [];
          if (base.length === offset) {
            inc.messages = base.concat(inc.messages || []);
            S.session = inc;
            S.viewId = inc.id;
            S.needFull = false;
          } else {
            // 本地消息数对不上（例如换过标签页操作过），下一轮拉全量
            S.needFull = true;
          }
        } else {
          S.session = inc;
          S.viewId = inc.id;
          S.needFull = false;
        }
      } else {
        S.session = null;
        S.needFull = false;
        if (!data.current) S.viewId = null;
      }
    }
  }

  function stateUrl(full) {
    var q = [];
    if (S.viewId) q.push("session_id=" + encodeURIComponent(S.viewId));
    // 增量拉取：带上本地最后一条消息 id，只回传其后的新消息
    if (!full && !S.needFull && S.session && S.session.id === S.viewId) {
      var msgs = S.session.messages || [];
      if (msgs.length) q.push("after=" + encodeURIComponent(String(msgs[msgs.length - 1].id)));
    }
    return "/api/state" + (q.length ? ("?" + q.join("&")) : "");
  }

  function fetchState() {
    return api("GET", stateUrl(true)).then(function (data) {
      applyState(data);
      renderAll();
      return data;
    }).catch(function () {});
  }

  /** 轮询间隔：流式发言时快一点，空闲时放慢，省电也省 CPU。 */
  function pollDelay() {
    if (document.hidden) return 2000;      // 窗口在后台时不拉状态，切回来立即刷新
    var d = S.session;
    if (d && d.status === "running") return 150;
    if (d && (d.status === "waiting" || d.status === "paused")) return 800;
    return 1600;
  }

  function schedulePoll() {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, pollDelay());
  }

  function poll() {
    if (polling) { schedulePoll(); return; }
    if (document.hidden) { schedulePoll(); return; }
    polling = true;
    api("GET", stateUrl()).then(function (data) {
      applyState(data);
      renderAll();
    }).catch(function () {}).then(function () {
      polling = false;
      schedulePoll();
    });
  }

  function renderAll() {
    renderSessions();
    renderMembers();
    renderHeader();
    renderMessages();
    renderAwait();
    updateChip();
  }

  /* ------------------------------ 未完成提示 ------------------------------ */

  function maybePromptUnfinished() {
    if (promptShown) return;
    var d = S.session;
    if (!d || d.status !== "paused" || !(d.messages || []).length) return;
    if (!(d.plan || []).length || (d.step_index || 0) >= (d.plan || []).length) return;
    var dismissed = sessionStorage.getItem("dismissed_" + d.id);
    if (dismissed) return;
    promptShown = true;
    $("#unfinishedText").textContent = "「" + (d.title || "未命名辩论") + "」停在第 " +
      (d.step_index || 0) + "/" + (d.plan || []).length + " 步（" + (PHASE_NAME[d.phase] || "进行中") +
      "）。上次有一场未完成的辩论，是否继续？";
    $("#unfinishedMask").classList.remove("hidden");
  }

  /* ------------------------------ 输入框 / @ ------------------------------ */

  function autoResize() {
    var ta = $("#input");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 120) + "px";
  }
  function closeAt() {
    atState.open = false;
    $("#atPopup").classList.add("hidden");
  }
  function renderAtPopup() {
    var pop = $("#atPopup");
    if (!atState.open) { pop.classList.add("hidden"); return; }
    pop.innerHTML = atState.items.map(function (r, i) {
      return '<div class="at-item' + (i === atState.index ? " active" : "") + '" data-idx="' + i + '">' +
        '<div class="avatar" style="background:' + esc(safeColor(r.color)) + '">' + esc(firstChar(r.name)) + "</div>" +
        "<span>" + esc(r.name) + "</span>" +
        '<span class="at-kind">' + esc(r.kind_label || KIND_LABEL[r.kind] || "") + "</span></div>";
    }).join("");
    pop.classList.remove("hidden");
  }
  function updateAtPopup() {
    var ta = $("#input");
    var pos = ta.selectionStart;
    var before = ta.value.slice(0, pos);
    var m = before.match(/@([^\s@]*)$/);
    if (!m) { closeAt(); return; }
    var q = m[1].toLowerCase();
    var items = S.roles.filter(function (r) { return String(r.name || "").toLowerCase().indexOf(q) >= 0; }).slice(0, 8);
    if (!items.length) { closeAt(); return; }
    atState = { open: true, items: items, index: 0, start: pos - m[0].length, end: pos };
    renderAtPopup();
  }
  function pickAt(idx) {
    var item = atState.items[idx];
    if (!item) return;
    var ta = $("#input");
    var insert = "@" + item.name + " ";
    ta.value = ta.value.slice(0, atState.start) + insert + ta.value.slice(atState.end);
    var caret = atState.start + insert.length;
    ta.setSelectionRange(caret, caret);
    closeAt();
    ta.focus();
    autoResize();
  }

  function sendMessage() {
    var ta = $("#input");
    var text = (ta.value || "").trim();
    if (!text) return;
    if (!S.roles.length) {
      toast("请先在「角色设置」里添加角色");
      openConfig();
      return;
    }
    if (!S.session) {
      // 没有会话：把输入当辩题，打开新建弹窗
      ta.value = "";
      autoResize();
      openNewDebate(text);
      return;
    }
    ta.value = "";
    autoResize();
    closeAt();
    api("POST", "/api/sessions/" + encodeURIComponent(S.session.id) + "/message", { text: text }).then(function (res) {
      applyState({ session: res.session });
      stickBottom = true;
      renderAll();
      scrollBottom();
    }).catch(function (err) {
      ta.value = text;
      autoResize();
      toast(err.message || "发送失败");
    });
  }

  /* ------------------------------ 会话操作 ------------------------------ */

  function selectSession(sid) {
    if (sid === S.viewId) return;
    api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/select").then(function (res) {
      S.viewId = sid;
      S.session = res.session;
      renderedSessionKey = "";
      lastHeaderKey = "";
      stickBottom = true;
      fetchState().then(function () { scrollBottom(); });
    }).catch(function (err) { toast(err.message || "切换失败"); });
  }

  function newDebate() {
    if (!S.roles.length) {
      toast("还没有配置 AI 角色，去设置里添加");
      openConfig();
      return;
    }
    openNewDebate("");
  }

  function openNewDebate(prefill) {
    $("#newTopic").value = prefill || "";
    $("#newRounds").value = String(S.limits.max_rounds || 2);
    $("#newChars").value = String(S.limits.default_chars || 150);
    $("#newAiHost").checked = false;
    $("#newMask").classList.remove("hidden");
    setTimeout(function () { $("#newTopic").focus(); }, 60);
  }

  function submitNewDebate() {
    if (S.creatingDebate) return;
    var topic = ($("#newTopic").value || "").trim();
    if (!topic) { toast("请填写辩题"); return; }
    var rounds = parseInt($("#newRounds").value, 10) || 2;
    var chars = parseInt($("#newChars").value, 10) || 150;
    if (chars < 40) chars = 40;
    if (chars > 400) chars = 400;
    var aiHost = $("#newAiHost").checked;
    S.creatingDebate = true;
    var startBtn = $("#btnStartDebate");
    if (startBtn) startBtn.disabled = true;
    api("POST", "/api/sessions", { topic: topic, rounds: rounds, max_chars: chars, ai_host: aiHost }).then(function (res) {
      $("#newMask").classList.add("hidden");
      S.viewId = res.current;
      S.session = res.session;
      S.sessions = res.sessions;
      S.roles = res.roles || S.roles;
      renderedSessionKey = "";
      lastSessionsJson = "";
      lastRolesJson = "";
      lastHeaderKey = "";
      stickBottom = true;
      renderAll();
      scrollBottom();
    }).catch(function (err) {
      toast(err.message || "创建失败");
      if (String(err.message || "").indexOf("角色") >= 0) {
        $("#newMask").classList.add("hidden");
        openConfig();
      }
    }).then(function () {
      S.creatingDebate = false;
      if (startBtn) startBtn.disabled = false;
    });
  }

  function stopDebate() {
    if (!S.session) return;
    api("POST", "/api/sessions/" + encodeURIComponent(S.session.id) + "/stop").then(function (res) {
      applyState({ session: res.session });
      lastHeaderKey = "";
      renderAll();
    }).catch(function (err) { toast(err.message || "停止失败"); });
  }

  function resumeDebate(silent) {
    var sid = S.viewId;
    if (!sid) return;
    api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/resume").then(function (res) {
      applyState({ session: res.session });
      if (!silent) toast("继续辩论");
      lastHeaderKey = "";
      renderAll();
    }).catch(function (err) { toast(err.message || "继续失败"); });
  }

  function exportSession(sid) {
    if (!sid) { toast("没有可导出的会话"); return; }
    api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/export").then(function (res) {
      toast("已导出：" + res.path);
      // 同时触发浏览器下载一份（网页版方便直接打开）
      var a = document.createElement("a");
      a.href = "/api/sessions/" + encodeURIComponent(sid) + "/export.md" + (S.token ? ("?token=" + encodeURIComponent(S.token)) : "");
      a.download = res.filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    }).catch(function (err) { toast(err.message || "导出失败"); });
  }

  /* -------------------- 服务商预设（API 地址可选列表） -------------------- */

  var provPop = null;
  var provTarget = null; // { card, idx }
  var provScanResults = [];

  function presetFor(base) {
    var b = String(base || "").trim().replace(/\/+$/, "").toLowerCase();
    if (!b) return null;
    var list = S.providers || [];
    for (var i = 0; i < list.length; i++) {
      if (String(list[i].base_url || "").toLowerCase().replace(/\/+$/, "") === b) return list[i];
    }
    return null;
  }

  function isModelFromPresets(model) {
    var m = String(model || "").trim().toLowerCase();
    if (!m) return false;
    var list = S.providers || [];
    for (var i = 0; i < list.length; i++) {
      var ms = list[i].models || [];
      for (var j = 0; j < ms.length; j++) {
        if (String(ms[j]).toLowerCase() === m) return true;
      }
    }
    return false;
  }

  function providerHintHtml(base) {
    var p = presetFor(base);
    if (!p) return { tag: "", html: "" };
    var html = esc(p.note || "");
    if (p.models && p.models.length) {
      html += '<span class="prov-chips">建议模型：' + p.models.map(function (m) {
        return '<button type="button" class="model-chip" data-model="' + esc(m) + '">' + esc(m) + "</button>";
      }).join("") + "</span>";
    }
    return { tag: p.name, html: html };
  }

  function refreshProviderUi(card) {
    if (!card) return;
    var input = $(".f-base", card);
    var base = input ? input.value : "";
    var info = providerHintHtml(base);
    var tag = $(".prov-tag", card);
    var note = $(".prov-note", card);
    if (tag) tag.textContent = info.tag ? ("· " + info.tag) : "";
    if (note) {
      if (info.html) { note.innerHTML = info.html; note.classList.remove("hidden"); }
      else { note.innerHTML = ""; note.classList.add("hidden"); }
    }
    var p = presetFor(base);
    var mi = $(".f-model", card);
    if (mi) mi.placeholder = (p && p.models && p.models.length) ? p.models[0] : "模型名，如 gpt-4o-mini";
  }

  function closeProvPop() {
    if (provPop) provPop.classList.add("hidden");
    provTarget = null;
  }

  function ensureProvPop() {
    if (provPop) return provPop;
    provPop = document.createElement("div");
    provPop.className = "prov-pop hidden";
    provPop.id = "provPop";
    provPop.innerHTML =
      '<div class="prov-search-row"><input class="prov-search" placeholder="搜索服务商或地址，如 deepseek、127.0.0.1" spellcheck="false"></div>' +
      '<div class="prov-scan-row">' +
        '<button class="btn small prov-scan-btn" type="button">扫描本机网关</button>' +
        '<span class="prov-scan-hint">自动查找 WorkBuddy / Ollama / LM Studio</span>' +
      '</div>' +
      '<div class="prov-list"></div>';
    document.body.appendChild(provPop);
    provPop.addEventListener("mousedown", function (e) { e.stopPropagation(); });
    $(".prov-search", provPop).addEventListener("input", renderProvList);
    $(".prov-search", provPop).addEventListener("keydown", function (e) {
      if (e.key === "Escape") { closeProvPop(); return; }
      if (e.key === "Enter") {
        e.preventDefault();
        var first = $(".prov-item", provPop);
        if (first) pickProvItem(first);
      }
    });
    $(".prov-scan-btn", provPop).addEventListener("click", scanLocalGateways);
    $(".prov-list", provPop).addEventListener("click", function (e) {
      var item = e.target.closest(".prov-item");
      if (item) pickProvItem(item);
    });
    document.addEventListener("mousedown", function (e) {
      if (!provPop || provPop.classList.contains("hidden")) return;
      if (provPop.contains(e.target)) return;
      if (e.target.closest && e.target.closest(".prov-btn")) return;
      closeProvPop();
    });
    window.addEventListener("resize", function () { closeProvPop(); });
    // Esc 关闭面板（捕获阶段拦下，避免同时把角色设置弹窗也关掉）
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (!provPop || provPop.classList.contains("hidden")) return;
      e.stopPropagation();
      e.preventDefault();
      closeProvPop();
    }, true);
    return provPop;
  }

  function provMatches(p, kw) {
    if (!kw) return true;
    var hay = ((p.name || "") + " " + (p.base_url || "") + " " + (p.group || "") + " " + (p.id || "")).toLowerCase();
    return kw.split(/\s+/).every(function (w) { return !w || hay.indexOf(w) >= 0; });
  }

  function renderProvList() {
    if (!provPop) return;
    var kw = ($(".prov-search", provPop).value || "").trim().toLowerCase();
    var listEl = $(".prov-list", provPop);
    var cur = "";
    if (provTarget) {
      var inp = $(".f-base", provTarget.card);
      if (inp) cur = String(inp.value || "").trim().replace(/\/+$/, "").toLowerCase();
    }
    var html = "";
    if (provScanResults.length && !kw) {
      html += '<div class="prov-group">本机扫描结果</div>';
      provScanResults.forEach(function (f) {
        var isCur = String(f.base_url || "").replace(/\/+$/, "").toLowerCase() === cur;
        var extra = f.auth_required ? " · 需要 Key" : ((f.models && f.models.length) ? " · " + f.models.length + " 个模型" : "");
        html += '<div class="prov-item scanish' + (isCur ? " active" : "") + '" data-url="' + esc(f.base_url) + '" data-label="' + esc(f.label || "") + '">' +
          '<div class="prov-item-name">' + esc(f.label || "本机服务") + ' <span class="prov-badge ok">已找到</span></div>' +
          '<div class="prov-item-url">' + esc(f.base_url) + extra + '</div>' +
        '</div>';
      });
    }
    var groups = {};
    var order = [];
    (S.providers || []).forEach(function (p) {
      if (!provMatches(p, kw)) return;
      var g = p.group || "其他";
      if (!groups[g]) { groups[g] = []; order.push(g); }
      groups[g].push(p);
    });
    order.forEach(function (g) {
      html += '<div class="prov-group">' + esc(g) + '</div>';
      groups[g].forEach(function (p) {
        var isCur = String(p.base_url || "").replace(/\/+$/, "").toLowerCase() === cur;
        html += '<div class="prov-item' + (isCur ? " active" : "") + '" data-url="' + esc(p.base_url) + '" data-id="' + esc(p.id) + '" title="' + esc(p.note || "") + '">' +
          '<div class="prov-item-name">' + esc(p.name) + (p.local ? ' <span class="prov-badge">本机</span>' : "") + '</div>' +
          '<div class="prov-item-url">' + esc(p.base_url) + '</div>' +
        '</div>';
      });
    });
    if (!html) html = '<div class="prov-empty">没有匹配的服务商，可以直接在输入框里手填地址。</div>';
    html += '<div class="prov-group">自定义</div>' +
      '<div class="prov-item prov-custom" data-custom="1">' +
        '<div class="prov-item-name">自定义地址…</div>' +
        '<div class="prov-item-url">关掉列表，直接在输入框里填自己的 base_url</div>' +
      '</div>';
    listEl.innerHTML = html;
  }

  function pickProvItem(item) {
    if (!provTarget) { closeProvPop(); return; }
    var card = provTarget.card;
    var idx = provTarget.idx;
    var input = $(".f-base", card);
    if (!input) { closeProvPop(); return; }
    if (item.getAttribute("data-custom")) {
      closeProvPop();
      input.focus();
      if (input.select) input.select();
      return;
    }
    var url = item.getAttribute("data-url") || "";
    if (url) {
      var prevBase = input.value;
      var mi = $(".f-model", card);
      var curModel = mi ? String(mi.value || "").trim() : "";
      input.value = url;
      if (S.configRoles[idx]) S.configRoles[idx].base_url = url;
      var p = presetFor(url);
      // 换服务商时同步模型：用户没手动改过模型名，就用新服务商的示例模型（没有示例就先清空）
      var touched = card.getAttribute("data-model-touched") === "1";
      if (mi && url !== prevBase && !touched && (curModel || (p && p.models && p.models.length))) {
        var nextModel = (p && p.models && p.models.length) ? p.models[0] : "";
        mi.value = nextModel;
        if (S.configRoles[idx]) S.configRoles[idx].model = nextModel;
      }
      var sel = $(".model-select", card);
      if (sel) { sel.classList.add("hidden"); sel.innerHTML = ""; }
      if (p) {
        refreshProviderUi(card);
      } else {
        var tag = $(".prov-tag", card);
        var note = $(".prov-note", card);
        if (tag) tag.textContent = "";
        if (note) {
          note.innerHTML = "已填入本机扫描到的地址" + (item.classList.contains("scanish") && item.getAttribute("data-label") ? "（" + esc(item.getAttribute("data-label")) + "）" : "") +
            "，可点「读取模型」确认能连通。";
          note.classList.remove("hidden");
        }
        if (mi) mi.placeholder = "模型名，可点「读取模型」查看";
      }
    }
    closeProvPop();
  }

  function openProvPop(btn, card, idx) {
    ensureProvPop();
    provTarget = { card: card, idx: idx };
    provScanResults = [];
    $(".prov-search", provPop).value = "";
    $(".prov-scan-hint", provPop).textContent = "自动查找 WorkBuddy / Ollama / LM Studio";
    renderProvList();
    provPop.classList.remove("hidden");
    var rect = btn.getBoundingClientRect();
    var width = Math.min(Math.max(rect.width + 60, 400), window.innerWidth - 16);
    var left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
    provPop.style.width = width + "px";
    provPop.style.left = left + "px";
    provPop.style.top = "0px";
    var h = Math.min(provPop.offsetHeight || 380, 400);
    var below = window.innerHeight - rect.bottom - 12;
    var top = below >= Math.min(h, 240) ? rect.bottom + 4 : Math.max(8, rect.top - h - 4);
    provPop.style.top = top + "px";
    var active = $(".prov-item.active", provPop);
    if (active && active.scrollIntoView) active.scrollIntoView({ block: "nearest" });
    var si = $(".prov-search", provPop);
    setTimeout(function () { if (provPop && !provPop.classList.contains("hidden")) si.focus(); }, 30);
  }

  function scanLocalGateways() {
    var btn = $(".prov-scan-btn", provPop);
    var hint = $(".prov-scan-hint", provPop);
    btn.disabled = true;
    hint.textContent = "正在扫描本机常见端口…";
    api("POST", "/api/providers/detect-local", {}).then(function (res) {
      provScanResults = res.found || [];
      btn.disabled = false;
      if (provPop) {
        if (!provScanResults.length) {
          hint.textContent = "没发现本机网关：确认 WorkBuddy 网关已启动，或手动填写地址";
        } else {
          hint.textContent = "找到 " + provScanResults.length + " 个，点上面的条目即可填入";
        }
        renderProvList();
      }
    }).catch(function (err) {
      btn.disabled = false;
      if (hint) hint.textContent = "扫描失败：" + (err.message || "未知错误");
    });
  }

  function fetchModels(idx) {
    var card = $('#configList .role-card[data-idx="' + idx + '"]');
    if (!card) return;
    var base = ($(".f-base", card).value || "").trim();
    if (!base) { toast("先填写或选择 API 地址"); return; }
    var keyVal = ($(".f-key", card).value || "").trim();
    var pay = { base_url: base, api_key: keyVal };
    var rid = (S.configRoles[idx] || {}).id;
    if (rid) pay.role_id = rid;
    var btn = $(".model-btn", card);
    btn.disabled = true;
    btn.textContent = "读取中…";
    api("POST", "/api/providers/models", pay).then(function (res) {
      btn.disabled = false;
      btn.textContent = "读取模型";
      var models = res.models || [];
      if (res.error) { toast("读取失败：" + res.error); return; }
      if (!models.length) { toast("接口没有返回模型"); return; }
      var sel = $(".model-select", card);
      if (!sel) return;
      sel.innerHTML = '<option value="">从 ' + models.length + ' 个模型里选择…</option>' +
        models.map(function (m) { return '<option value="' + esc(m) + '">' + esc(m) + "</option>"; }).join("");
      sel.classList.remove("hidden");
      var cur = ($(".f-model", card).value || "").trim();
      sel.value = cur && models.indexOf(cur) >= 0 ? cur : "";
      toast("已读取 " + models.length + " 个模型");
    }).catch(function (err) {
      btn.disabled = false;
      btn.textContent = "读取模型";
      toast(err.message || "读取模型失败");
    });
  }

  /* ------------------------------ 角色设置 ------------------------------ */

  function connectionChip(r) {
    if (r && (r.channel || "api") === "prompt") {
      return '<span class="conn-chip" title="在线接入：不调用 API，手动粘贴网页版 AI 的回答">' +
        '<span class="dot connected"></span><span class="ok">在线接入（手动粘贴）</span></span>';
    }
    var st = r.conn_status || "unknown";
    var reason = r.conn_reason || "";
    var detail = r.conn_detail || "";
    var tail = "";
    if (st === "connected") tail = '<span class="ok">已连接' + (detail ? "（" + esc(detail) + "）" : "") + "</span>";
    else if (st === "disconnected") tail = '<span class="reason">未连接 · ' + esc(reason || "未知原因") + "</span>";
    else tail = "<span>" + esc(statusText(st)) + "</span>";
    return '<span class="conn-chip" title="' + esc((detail || reason || "") + " · " + (r.conn_checked_at || "尚未检测")) + '">' +
      '<span class="dot ' + esc(st) + '"></span>' + tail + "</span>";
  }

  function renderConfig() {
    closeProvPop();
    var list = $("#configList");
    if (!S.configRoles.length) {
      list.innerHTML = '<div class="role-card" style="text-align:center;color:#8a94a6;font-size:13px">还没有角色，点左下角「添加角色」。</div>';
      return;
    }
    list.innerHTML = S.configRoles.map(function (r, idx) {
      var rawKey = (r.api_key && String(r.api_key).indexOf("•") < 0 && r.api_key !== "***") ? String(r.api_key) : "";
      var hasKey = !!r.has_key || !!rawKey;
      var keyPh = hasKey ? (rawKey ? "已填写（保存后生效）" : ("已保存：" + (r.api_key || "••••") + "（留空不修改）")) : "sk-...（仅保存在本机）";
      var kindOpts = KIND_OPTIONS.map(function (opt) {
        return '<option value="' + opt[0] + '"' + (r.kind === opt[0] ? " selected" : "") + ">" + opt[1] + "</option>";
      }).join("");
      var isPrompt = (r.channel || "api") === "prompt";
      var channelOpts =
        '<option value="api"' + (isPrompt ? "" : " selected") + '>API 直连</option>' +
        '<option value="prompt"' + (isPrompt ? " selected" : "") + '>在线接入（粘贴）</option>';
      var pinfo = providerHintHtml(r.base_url);
      var pres = presetFor(r.base_url);
      var modelPh = (pres && pres.models && pres.models.length) ? pres.models[0] : "模型名，如 gpt-4o-mini";
      var avCls = "avatar" + (r.avatar_url ? " has-img" : "");
      var avInner = r.avatar_url
        ? '<img src="' + esc(avatarSrc(r.avatar_url)) + '" alt="">'
        : esc(firstChar(r.name));
      return (
        '<div class="role-card' + (isPrompt ? " prompt-role" : "") + '" data-idx="' + idx + '" data-role-id="' + esc(r.id || "") + '">' +
          '<div class="role-head">' +
            '<span class="' + avCls + ' avatar-tap" title="点击上传头像图片">' + avInner + "</span>" +
            (r.avatar_url ? '<button class="av-clear" type="button" title="清除头像">×</button>' : "") +
            '<input type="color" class="color-input" value="' + esc(safeColor(r.color)) + '" title="头像颜色（默认名字首字+色块）">' +
            '<input class="name-input" value="' + esc(r.name || "") + '" placeholder="显示名称（必填、不可重复）" maxlength="20">' +
            '<select class="kind-select" title="角色定位">' + kindOpts + "</select>" +
            '<select class="channel-select" title="接入方式">' + channelOpts + "</select>" +
          "</div>" +
          (isPrompt ? '<div class="prompt-note">在线接入：不调用 API、不填 Key、不消耗额度。轮到它发言时底部会弹出等待条，复制提示词到任意网页版 AI，再把回答贴回来。</div>' : "") +
          '<div class="role-fields' + (isPrompt ? " hidden" : "") + '">' +
            '<div class="field full"><label>API 地址 base_url（OpenAI 兼容）<span class="prov-tag">' + (pinfo.tag ? "· " + esc(pinfo.tag) : "") + '</span></label>' +
              '<div class="base-row">' +
                '<input class="f-base" value="' + esc(r.base_url || "") + '" placeholder="点右侧「常用服务」选，或直接填 https://api.openai.com/v1" spellcheck="false">' +
                '<button class="prov-btn" type="button" title="从常用服务列表里选（可搜索，也可扫描本机网关）">常用服务 ▾</button>' +
              '</div>' +
              '<div class="prov-note' + (pinfo.html ? "" : " hidden") + '">' + pinfo.html + '</div></div>' +
            '<div class="field full"><label>模型名</label>' +
              '<div class="base-row">' +
                '<input class="f-model" value="' + esc(r.model || "") + '" placeholder="' + esc(modelPh) + '" spellcheck="false">' +
                '<button class="model-btn" type="button" title="向该地址请求 /models，列出可选模型">读取模型</button>' +
              '</div>' +
              '<select class="model-select hidden" title="接口返回的模型列表"></select></div>' +
            '<div class="field"><label title="按 token 用量换算成金额：填该模型在服务商处的每百万 tokens 价格；填 0 就只统计 token、不算钱">输入单价（' + esc(S.unit || "元") + ' / 百万 tokens，可选）</label>' +
              '<input class="f-price-in" type="number" min="0" step="0.01" value="' + esc(r.price_in || 0) + '" placeholder="0"></div>' +
            '<div class="field"><label title="按 token 用量换算成金额：填该模型在服务商处的每百万 tokens 价格；填 0 就只统计 token、不算钱">输出单价（' + esc(S.unit || "元") + ' / 百万 tokens，可选）</label>' +
              '<input class="f-price-out" type="number" min="0" step="0.01" value="' + esc(r.price_out || 0) + '" placeholder="0"></div>' +
            '<div class="field full"><label>API Key</label><div class="key-wrap">' +
              '<input class="f-key" type="password" value="' + esc(rawKey) + '" placeholder="' + esc(keyPh) + '" autocomplete="off">' +
              '<button class="eye-btn" type="button">显示</button></div></div>' +
          "</div>" +
          '<div class="role-foot">' + connectionChip(r) +
            '<div class="role-foot-btns">' +
              '<button class="btn small dup-btn" title="复制一份同样的配置">复制一份</button>' +
              '<button class="btn small recheck-btn">重新检测</button>' +
              '<button class="btn small danger-text del-btn">删除</button>' +
            "</div>" +
          "</div>" +
        "</div>"
      );
    }).join("");
  }

  function collectRolesFromDom() {
    var cards = $$(".role-card", $("#configList"));
    var out = [];
    cards.forEach(function (card, i) {
      if (!card.getAttribute("data-idx")) return;
      var base = S.configRoles[i] || {};
      var keyVal = ($(".f-key", card).value || "").trim();
      var role = {
        id: base.id || "",
        name: ($(".name-input", card).value || "").trim(),
        color: $(".color-input", card).value,
        kind: $(".kind-select", card).value,
        base_url: ($(".f-base", card).value || "").trim(),
        model: ($(".f-model", card).value || "").trim(),
        price_in: parseFloat($(".f-price-in", card).value) || 0,
        price_out: parseFloat($(".f-price-out", card).value) || 0,
        channel: ($(".channel-select", card) || {}).value || "api"
      };
      if (keyVal) role.api_key = keyVal;
      out.push(role);
    });
    return out;
  }

  function openConfig(focusRoleId) {
    S.configRoles = S.roles.map(function (r) { return Object.assign({}, r); });
    S.configOpen = true;
    $("#configMask").classList.remove("hidden");
    $("#saveHint").textContent = "";
    renderConfig();
    if (focusRoleId) {
      var card = $('#configList .role-card[data-role-id="' + focusRoleId + '"]');
      if (card) {
        card.scrollIntoView({ block: "center" });
        card.classList.add("flash");
        setTimeout(function () { card.classList.remove("flash"); }, 900);
      }
    }
  }
  function closeConfig() {
    S.configOpen = false;
    closeProvPop();
    $("#configMask").classList.add("hidden");
  }

  function rejectHandled(msg) {
    var err = new Error(msg);
    err.handled = true;
    return Promise.reject(err);
  }

  function saveAndCheck() {
    var hint = $("#saveHint");
    var payload = collectRolesFromDom();
    var names = {};
    for (var i = 0; i < payload.length; i++) {
      if (!payload[i].name) { toast("角色名称不能为空"); return rejectHandled("角色名称不能为空"); }
      if (names[payload[i].name]) { toast("角色名称不能重复：" + payload[i].name); return rejectHandled("角色名称不能重复"); }
      names[payload[i].name] = true;
    }
    hint.textContent = "保存中…";
    return api("POST", "/api/roles", { roles: payload }).then(function (saved) {
      S.configRoles = saved.roles;
      S.roles = saved.roles;
      lastRolesJson = "";
      lastMembersJson = "";
      renderMembers();
      S.configRoles = S.configRoles.map(function (r) {
        if (r.base_url && r.model) return Object.assign({}, r, { conn_status: "checking" });
        return r;
      });
      renderConfig();
      hint.textContent = "正在逐个试连…";
      return api("POST", "/api/roles/check-all");
    }).then(function (res) {
      S.roles = res.roles;
      lastRolesJson = "";
      lastMembersJson = "";
      renderMembers();
      renderHeader();
      if (S.configOpen) {
        S.configRoles = res.roles;
        renderConfig();
        var ok = res.roles.filter(function (r) { return r.conn_status === "connected"; }).length;
        hint.textContent = "已保存 · " + ok + "/" + res.roles.length + " 已连接";
      }
    }).catch(function (err) {
      hint.textContent = "";
      if (err && !err.handled && err.message) toast(err.message || "保存失败");
    });
  }

  function recheckOne(idx) {
    // 先保存当前卡片里的编辑内容（否则检测的是旧配置，刚填的地址/密钥/模型会丢）
    var payload = collectRolesFromDom();
    var names = {};
    for (var i = 0; i < payload.length; i++) {
      if (!payload[i].name) { toast("角色名称不能为空"); return; }
      if (names[payload[i].name]) { toast("角色名称不能重复：" + payload[i].name); return; }
      names[payload[i].name] = true;
    }
    var target = S.configRoles[idx];
    if (!target) { saveAndCheck(); return; }
    api("POST", "/api/roles", { roles: payload }).then(function (saved) {
      S.roles = saved.roles;
      S.configRoles = saved.roles;
      var role = saved.roles[idx] || saved.roles.filter(function (r) { return r.name === target.name; })[0];
      if (!role) return null;
      S.configRoles = S.configRoles.map(function (r) {
        return r.id === role.id ? Object.assign({}, r, { conn_status: "checking" }) : r;
      });
      renderConfig();
      return api("POST", "/api/roles/" + encodeURIComponent(role.id) + "/check");
    }).then(function (res) {
      if (!res || !res.role) return;
      S.roles = S.roles.map(function (r) { return r.id === res.role.id ? res.role : r; });
      S.configRoles = S.configRoles.map(function (r) { return r.id === res.role.id ? res.role : r; });
      lastRolesJson = "";
      lastMembersJson = "";
      renderMembers();
      renderHeader();
      if (S.configOpen) renderConfig();
    }).catch(function (err) { toast(err.message || "检测失败"); });
  }

  function duplicateRole(idx) {
    var role = S.configRoles[idx];
    if (!role || !role.id) { toast("先保存角色再复制"); return; }
    // 先把当前编辑保存掉，再复制
    api("POST", "/api/roles", { roles: collectRolesFromDom() }).then(function () {
      return api("POST", "/api/roles/" + encodeURIComponent(role.id) + "/duplicate");
    }).then(function (res) {
      S.roles = res.roles;
      S.configRoles = res.roles;
      lastRolesJson = "";
      lastMembersJson = "";
      renderMembers();
      renderConfig();
      toast("已复制为「" + res.role.name + "」");
      var card = $('#configList .role-card[data-role-id="' + res.role.id + '"]');
      if (card) card.scrollIntoView({ block: "nearest" });
      return api("POST", "/api/roles/check-all");
    }).then(function (res) {
      if (!res) return;
      S.roles = res.roles;
      S.configRoles = res.roles;
      lastRolesJson = "";
      lastMembersJson = "";
      renderMembers();
      if (S.configOpen) renderConfig();
    }).catch(function (err) { toast(err.message || "复制失败"); });
  }

  /* ------------------------------ 用量与余额 ------------------------------ */

  function balanceText(b, rid) {
    if (S.balancing && S.balancing[rid]) return "查询中…";
    if (!b) return "未查询";
    if (!b.ok) return "无法查询（" + (b.error || "服务未提供接口") + "）";
    var parts = [];
    if (b.remaining != null) parts.push("剩余 " + (Math.round(Number(b.remaining) * 10000) / 10000) + " " + (b.currency || ""));
    else parts.push("余额未知");
    if (b.total != null) parts.push("总额 " + b.total);
    if (b.used != null) parts.push("已用 " + b.used);
    if (b.source) parts.push(b.source);
    if (b.checked_at) parts.push(String(b.checked_at).slice(5, 16));
    return parts.join(" · ");
  }

  function renderUsage() {
    var data = S.usageData || {};
    var sess = (S.session && S.session.usage) || { total_tokens: 0, prompt_tokens: 0, completion_tokens: 0 };
    $("#uSessTokens").textContent = fmtTokens(sess.total_tokens) + " tokens";
    var sessSub = "入 " + fmtTokens(sess.prompt_tokens || 0) + " / 出 " + fmtTokens(sess.completion_tokens || 0);
    if (sess.cost != null) sessSub += " · ≈ " + fmtCost(sess.cost, sess.unit || S.unit);
    if (sess.estimated) sessSub += "（含估算）";
    $("#uSessCost").textContent = sessSub;

    var total = data.total || { total_tokens: 0, prompt_tokens: 0, completion_tokens: 0 };
    $("#uTotalTokens").textContent = fmtTokens(total.total_tokens) + " tokens";
    var totalSub = (total.calls || 0) + " 次 · 入 " + fmtTokens(total.prompt_tokens) + " / 出 " + fmtTokens(total.completion_tokens);
    if (total.cost != null) totalSub += " · ≈ " + fmtCost(total.cost, data.unit || S.unit);
    $("#uTotalCost").textContent = totalSub;

    var today = data.today || { total_tokens: 0, prompt_tokens: 0, completion_tokens: 0 };
    $("#uTodayTokens").textContent = fmtTokens(today.total_tokens) + " tokens";
    var todaySub = "调用 " + (today.calls || 0) + " 次";
    if (today.cost != null) todaySub += " · ≈ " + fmtCost(today.cost, data.unit || S.unit);
    $("#uTodayCost").textContent = todaySub;

    $("#unitInput").value = data.unit || S.unit || "元";

    var byRole = {};
    (data.by_role || []).forEach(function (r) { byRole[r.role_id] = r; });
    var rows = (S.roles || []).map(function (r) { return { role: r, stat: byRole[r.id] || null, exists: true }; });
    (data.by_role || []).forEach(function (st) {
      if (!st.exists) rows.push({ role: null, stat: st, exists: false });
    });
    var html = rows.map(function (row) {
      var r = row.role;
      var st = row.stat || { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, cost: null };
      var name = r ? r.name : (st.name || "已删除角色");
      var model = r ? (r.model || "") : (st.model || "");
      var rid = r ? r.id : st.role_id;
      var stats = "调用 " + (st.calls || 0) + " 次 · 入 " + fmtTokens(st.prompt_tokens) + " / 出 " + fmtTokens(st.completion_tokens);
      if (st.cost != null) stats += " · 费用 " + fmtCost(st.cost, data.unit || S.unit);
      var bal = "余额：" + balanceText(r ? r.balance : null, rid);
      var btn = r ? '<button class="btn small bal-btn" data-bal="' + esc(rid) + '"' + (S.balancing && S.balancing[rid] ? " disabled" : "") + ">" + (S.balancing && S.balancing[rid] ? "查询中…" : "查询余额") + "</button>" : "";
      return '<div class="usage-row">' +
        '<div class="ur-main">' +
          '<div class="ur-name">' + esc(name) + (model ? ' <span class="ur-model">' + esc(model) + "</span>" : "") + "</div>" +
          '<div class="ur-stats">' + esc(stats) + "</div>" +
          '<div class="ur-bal">' + esc(bal) + "</div>" +
        "</div>" + btn + "</div>";
    }).join("");
    $("#usageRoles").innerHTML = html || '<div class="usage-empty">还没有角色</div>';
  }

  function fetchUsage() {
    return api("GET", "/api/usage").then(function (data) {
      S.usageData = data.usage;
      if (data.unit) S.unit = data.unit;
      if (data.roles) S.roles = data.roles;
      lastRolesJson = "";
      renderMembers();
      renderUsage();
      return data;
    }).catch(function (err) { toast(err.message || "读取用量失败"); });
  }

  function openUsage() {
    S.usageOpen = true;
    $("#usageMask").classList.remove("hidden");
    $("#usageHint").textContent = "";
    renderUsage();
    fetchUsage();
  }
  function closeUsage() {
    S.usageOpen = false;
    $("#usageMask").classList.add("hidden");
  }

  function queryBalance(roleId) {
    if (S.balancing[roleId]) return Promise.resolve();
    S.balancing[roleId] = true;
    renderUsage();
    return api("POST", "/api/roles/" + encodeURIComponent(roleId) + "/balance").then(function (res) {
      delete S.balancing[roleId];
      S.roles = S.roles.map(function (r) { return r.id === roleId ? res.role : r; });
      lastRolesJson = "";
      renderMembers();
      renderUsage();
      return res.balance;
    }).catch(function (err) {
      delete S.balancing[roleId];
      renderUsage();
      toast(err.message || "余额查询失败");
      return null;
    });
  }

  function queryAllBalances() {
    var ids = S.roles.map(function (r) { return r.id; });
    if (!ids.length) { toast("没有角色可查"); return; }
    $("#usageHint").textContent = "正在查询各角色余额…";
    var chain = Promise.resolve();
    ids.forEach(function (id) {
      chain = chain.then(function () { return queryBalance(id); });
    });
    chain.then(function () {
      $("#usageHint").textContent = "余额查询完成（不支持余额接口的服务会显示无法查询）";
      setTimeout(function () { if (S.usageOpen) $("#usageHint").textContent = ""; }, 4000);
    });
  }

  function saveUnit() {
    var unit = ($("#unitInput").value || "").trim() || "元";
    api("POST", "/api/settings", { price_unit: unit }).then(function (res) {
      S.unit = res.unit || unit;
      if (res.usage) S.usageData = res.usage;
      renderUsage();
      renderHeader();
      toast("计价单位已设为「" + S.unit + "」");
    }).catch(function (err) { toast(err.message || "保存失败"); });
  }

  /* ------------------------------ 等待粘贴（在线接入） ------------------------------ */

  function renderAwait() {
    var bar = $("#awaitBar");
    if (!bar) return;
    var d = S.session;
    var aw = d && d.awaiting;
    if (!aw) {
      bar.classList.add("hidden");
      lastAwaitKey = "";
      return;
    }
    bar.classList.remove("hidden");
    var key = [aw.role_id, aw.step_index, aw.ts].join("|");
    if (key !== lastAwaitKey) {
      lastAwaitKey = key;
      $("#awaitWho").textContent = "等待 @" + (aw.name || "角色") + " · " + (PHASE_NAME[aw.phase] || "本轮") + " 发言";
      $("#awaitPreview").textContent = (aw.prompt || "").replace(/\s+/g, " ").slice(0, 150) + "…";
      $("#awaitText").value = "";
      $("#awaitHint").textContent = "这一步不消耗 API 额度：复制提示词去问网页版 AI，再把整段回答贴回来";
    }
  }

  function copyAwaitPrompt() {
    var aw = S.session && S.session.awaiting;
    if (!aw) return;
    copyText(aw.prompt || "");
  }

  function submitAwait(skip) {
    var d = S.session;
    if (!d || !d.awaiting) return;
    var sid = d.id;
    var text = ($("#awaitText").value || "").trim();
    if (!skip && !text) { toast("先把 AI 的回答粘贴到输入框"); return; }
    var btn = $("#btnSubmitAwait");
    if (btn) btn.disabled = true;
    api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/inject", skip ? { skip: true } : { text: text }).then(function (res) {
      if (res.session) S.session = res.session;
      if (res.sessions) { S.sessions = res.sessions; lastSessionsJson = ""; }
      lastAwaitKey = "";
      lastHeaderKey = "";
      renderAll();
      toast(skip ? "已跳过这一步" : "已提交，继续往下走");
      scrollBottom();
    }).catch(function (err) {
      toast(err.message || "提交失败");
    }).then(function () { if (btn) btn.disabled = false; });
  }

  /* ------------------------------ 外观设置 ------------------------------ */

  function openAppear() {
    S.appearOpen = true;
    $("#appearMask").classList.remove("hidden");
    syncAppearForm();
  }

  function closeAppear() {
    S.appearOpen = false;
    $("#appearMask").classList.add("hidden");
    if (appearTimer) {
      // 别把用户刚拖完/选完的改动连同防抖定时器一起丢掉：关闭时立刻补发保存。
      clearTimeout(appearTimer);
      appearTimer = null;
      sendAppearSave();
    }
  }

  function syncAppearForm() {
    var st = S.settings || {};
    $$("#themeSeg button").forEach(function (b) {
      b.classList.toggle("active", (b.getAttribute("data-theme") || "light") === (st.theme || "light"));
    });
    if ($("#fsRange")) $("#fsRange").value = st.font_size || 14;
    if ($("#fsValue")) $("#fsValue").textContent = String(st.font_size || 14);
    if ($("#fontFamily")) $("#fontFamily").value = st.font_family || "system";
    if ($("#textColor")) $("#textColor").value = st.text_color || "#1f2329";
    if ($("#wpDim")) $("#wpDim").value = (st.wallpaper_dim == null ? 55 : st.wallpaper_dim);
    $$("#wpList .wp-item").forEach(function (b) {
      b.classList.toggle("active", (b.getAttribute("data-wp") || "none") === (st.wallpaper || "none"));
    });
  }

  function sendAppearSave() {
    if (!S.settingsDirty) return;
    var snapshot = JSON.stringify(S.settings);
    api("POST", "/api/settings", S.settings).then(function (res) {
      // 保存期间用户又改了，就等下一次保存，不要清 dirty
      if (JSON.stringify(S.settings) === snapshot) S.settingsDirty = false;
      var h = $("#appearHint");
      if (h) {
        h.textContent = "已保存";
        setTimeout(function () { if (h.textContent === "已保存") h.textContent = ""; }, 1400);
      }
    }).catch(function (err) {
      S.settingsDirty = false;
      toast(err.message || "保存外观设置失败");
    });
  }

  /** 乐观更新 + 防抖保存：滑杆拖动时不会每次都打请求。 */
  function queueSaveAppear(patch) {
    S.settings = Object.assign({}, S.settings, patch);
    S.settingsDirty = true;
    applyAppearance(S.settings);
    if (appearTimer) clearTimeout(appearTimer);
    appearTimer = setTimeout(function () {
      appearTimer = null;
      sendAppearSave();
    }, 220);
  }

  function compressImage(file, maxSide, quality, cb) {
    if (!file || !file.type || file.type.indexOf("image/") !== 0) { toast("请选择图片文件"); return; }
    if (file.size > 12 * 1024 * 1024) { toast("图片太大（12MB 以内）"); return; }
    var reader = new FileReader();
    reader.onload = function () {
      var img = new Image();
      img.onload = function () {
        var w = img.width, h = img.height;
        var scale = Math.min(1, maxSide / Math.max(w, h));
        w = Math.max(1, Math.round(w * scale));
        h = Math.max(1, Math.round(h * scale));
        var cv = document.createElement("canvas");
        cv.width = w; cv.height = h;
        cv.getContext("2d").drawImage(img, 0, 0, w, h);
        cb(cv.toDataURL("image/jpeg", quality));
      };
      img.onerror = function () { toast("图片解析失败"); };
      img.src = reader.result;
    };
    reader.onerror = function () { toast("读取图片失败"); };
    reader.readAsDataURL(file);
  }

  function pickAndUploadWallpaper(file) {
    if (!file) return;
    compressImage(file, 1920, 0.86, function (dataUrl) {
      api("POST", "/api/settings/wallpaper", { data_url: dataUrl }).then(function (res) {
        if (res.settings) S.settings = res.settings;
        applyAppearance(S.settings);
        if (S.appearOpen) syncAppearForm();
        toast("壁纸已更新");
      }).catch(function (err) { toast(err.message || "壁纸上传失败"); });
    });
  }

  /* ------------------------------ 角色头像上传 ------------------------------ */

  var avatarTargetIdx = -1;

  function pickAvatar(idx) {
    var r = S.configRoles[idx];
    if (!r) return;
    if (!r.id) { toast("先点「保存并检测」保存角色，再上传头像"); return; }
    avatarTargetIdx = idx;
    var inp = $("#avatarFile");
    if (!inp) return;
    inp.value = "";
    inp.click();
  }

  function uploadAvatar(idx, file) {
    var r = S.configRoles[idx];
    if (!r || !r.id) return;
    compressImage(file, 256, 0.86, function (dataUrl) {
      api("POST", "/api/avatars/" + encodeURIComponent(r.id), { data_url: dataUrl }).then(function (res) {
        if (res.role) {
          S.configRoles[idx] = Object.assign({}, S.configRoles[idx], res.role);
          S.roles = S.roles.map(function (x) { return x.id === res.role.id ? res.role : x; });
          lastMembersJson = "";
          lastRolesJson = "";
          renderConfig();
          renderMembers();
          renderMessages();
          toast("头像已更新");
        }
      }).catch(function (err) { toast(err.message || "头像上传失败"); });
    });
  }

  function clearAvatar(idx) {
    var r = S.configRoles[idx];
    if (!r || !r.id) return;
    api("DELETE", "/api/avatars/" + encodeURIComponent(r.id)).then(function (res) {
      if (res.role) {
        S.configRoles[idx] = Object.assign({}, S.configRoles[idx], res.role);
        S.roles = S.roles.map(function (x) { return x.id === res.role.id ? res.role : x; });
        lastMembersJson = "";
        lastRolesJson = "";
        renderConfig();
        renderMembers();
        renderMessages();
        toast("已清除头像");
      }
    }).catch(function (err) { toast(err.message || "清除失败"); });
  }

  /* ------------------------------ 接入新角色（两种通道） ------------------------------ */

  function joinPromptText() {
    var dir = S.dataDir || "（本机数据目录，位于用户目录下的 MultiAIDebate 或 .multi-ai-debate）";
    var lines = [
      "我在用本地程序「多AI辩论」（多模型圆桌辩论工具，配置存在本机）。请帮我把一个新角色配置好并写进配置文件。",
      "",
      "数据目录：" + dir,
      "配置文件：" + dir + "/config.json（结构：{\"roles\": [...], \"settings\": {...}}）",
      "",
      "role 字段说明：",
      "  id        必填，r- 加 8 位小写字母数字（如 r-a1b2c3d4），不能和已有重复",
      "  name      必填，20 字以内，不能和现有角色重名",
      "  color     头像颜色 #RRGGBB",
      "  kind      proposer（提议/立论）| critic（质疑）| host（主持人）",
      "  base_url  OpenAI 兼容接口地址，例如 https://api.deepseek.com/v1",
      "  api_key   API Key，只写进本机文件，不要在聊天里回显完整值",
      "  model     模型名，例如 deepseek-chat",
      "  price_in / price_out  可选，每百万 tokens 单价，不知道填 0",
      "  channel   api（Key 直连，默认）| prompt（在线接入，手动粘贴）",
      "",
      "现有角色（保留，不要删除，不要改它们的 api_key）："
    ];
    if ((S.roles || []).length) {
      S.roles.forEach(function (r) {
        lines.push("  - " + r.name + "（id=" + r.id + "，kind=" + r.kind + "，model=" + (r.model || "未填") + "，channel=" + (r.channel || "api") + "）");
      });
    } else {
      lines.push("  （暂无）");
    }
    lines = lines.concat([
      "",
      "请按这个顺序做：",
      "1. 先问我：要接入哪个服务商 / 哪个模型 / 这个角色是提议还是质疑（或主持人）；",
      "2. 读一遍 config.json，保留 roles 里已有角色，在 roles 末尾追加新角色；",
      "3. 改之前把原文件备份成 config.json.bak；",
      "4. 需要我提供 Key 时，告诉我去哪里申请、填哪一项；我给了之后你再写入，写入后不要在回复里打印完整 key；",
      "5. 最后只回我一段 JSON：{\"roles\":[只含新增的那个角色]}（api_key 写成 \"***\"），我在界面里粘贴核对。"
    ]);
    return lines.join("\n");
  }

  function openJoin() {
    S.promptOpen = true;
    $("#joinPrompt").value = joinPromptText();
    $("#joinJson").value = "";
    $("#joinJsonHint").textContent = "";
    $("#promptMask").classList.remove("hidden");
    // 默认停在通道一
    $$("#promptTabs .tab").forEach(function (x, i) { x.classList.toggle("active", i === 0); });
    $("#paneAuto").classList.remove("hidden");
    $("#paneOnline").classList.add("hidden");
  }

  function closeJoin() {
    S.promptOpen = false;
    $("#promptMask").classList.add("hidden");
  }

  function parseJoinJson() {
    var raw = ($("#joinJson").value || "").trim();
    if (!raw) { $("#joinJsonHint").textContent = "先粘贴 AI 返回的 JSON"; return; }
    raw = raw.replace(/^```[a-zA-Z]*\s*/, "").replace(/```\s*$/, "").trim();
    var data = null;
    try { data = JSON.parse(raw); } catch (e) {
      var a = raw.indexOf("{"), b = raw.lastIndexOf("}");
      if (a >= 0 && b > a) { try { data = JSON.parse(raw.slice(a, b + 1)); } catch (e2) { data = null; } }
    }
    if (!data) { $("#joinJsonHint").textContent = "解析失败：不是合法 JSON"; return; }
    var list = [];
    if (Array.isArray(data)) list = data;
    else if (data.roles && Array.isArray(data.roles)) list = data.roles;
    else list = [data];
    if (!S.configOpen) S.configRoles = (S.roles || []).map(function (r) { return Object.assign({}, r); });
    var added = 0;
    list.forEach(function (item) {
      if (!item || typeof item !== "object") return;
      var name = String(item.name || "").trim().slice(0, 20);
      if (!name) return;
      var dup = S.configRoles.some(function (r) { return r.name === name; });
      if (dup) name = (name + "2").slice(0, 20);
      var key = String(item.api_key || "").trim();
      var isMask = !key || key === "***" || key.indexOf("•") >= 0;
      S.configRoles.push({
        id: "", name: name, color: safeColor(item.color || "#3B82F6"),
        kind: item.kind === "critic" || item.kind === "host" ? item.kind : "proposer",
        base_url: String(item.base_url || "").trim(),
        model: String(item.model || "").trim(),
        api_key: isMask ? "" : key,
        price_in: Number(item.price_in) || 0,
        price_out: Number(item.price_out) || 0,
        channel: item.channel === "prompt" ? "prompt" : "api",
        has_key: !isMask,
        conn_status: "unknown", conn_reason: "", conn_detail: "", avatar_url: ""
      });
      added++;
    });
    if (!added) { $("#joinJsonHint").textContent = "没找到可用角色（至少要有 name 字段）"; return; }
    $("#joinJsonHint").textContent = "已填入 " + added + " 个角色，记得点「保存并检测」";
    closeJoin();
    if (S.configOpen) {
      renderConfig();
      $("#saveHint").textContent = "已从提示词填入，记得点「保存并检测」";
    } else {
      openConfig();
      $("#saveHint").textContent = "已从提示词填入，记得点「保存并检测」";
    }
  }

  function addOnlineRole() {
    closeJoin();
    if (!S.configOpen) openConfig();
    S.configRoles = S.configRoles || [];
    var colors = ["#3B82F6", "#F59E0B", "#10B981", "#8B5CF6", "#EC4899", "#06B6D4"];
    var names = {};
    S.configRoles.forEach(function (r) { names[r.name] = true; });
    var n = S.configRoles.length + 1;
    var nm = "在线角色" + n;
    while (names[nm]) { n++; nm = "在线角色" + n; }
    S.configRoles.push({
      id: "", name: nm, color: colors[S.configRoles.length % colors.length], kind: "proposer",
      base_url: "", model: "", api_key: "", price_in: 0, price_out: 0, channel: "prompt",
      conn_status: "unknown", conn_reason: "", conn_detail: "", avatar_url: ""
    });
    if (!S.configOpen) {
      var keep = S.configRoles.slice();
      openConfig();
      S.configRoles = keep;
    }
    renderConfig();
    $("#saveHint").textContent = "已新建在线接入角色，点「保存并检测」生效";
    var cards = $$(".role-card", $("#configList"));
    var last = cards[cards.length - 1];
    if (last) last.scrollIntoView({ block: "nearest" });
  }

  /* ------------------------------ 事件绑定 ------------------------------ */

  /* ------------------------------ 关于与更新 ------------------------------ */

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / 1024 / 1024).toFixed(1) + " MB";
  }

  /** 顶栏版本号：有新版时右上角亮个红点。 */
  function updateChip() {
    var el = $("#btnAbout");
    if (!el) return;
    var txt = "v" + (S.version || "—");
    if (el.textContent !== txt) el.textContent = txt;
    if (el.classList.contains("has-new") !== !!S.hasNew) el.classList.toggle("has-new", !!S.hasNew);
  }

  function setUpdateLine(text, cls) {
    var el = $("#updateLine");
    if (!el) return;
    el.textContent = text;
    el.className = "update-line" + (cls ? " " + cls : "");
  }

  /* -------------------- 更新源：自选 / 添加自己的源 / 测速 -------------------- */

  var repoPop = null;

  function repoIsValid(v) {
    return /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(String(v || "").trim());
  }

  function normalizeRepo(v) {
    var t = String(v || "").trim();
    t = t.replace(/^https?:\/\/(www\.)?github\.com\//i, "").replace(/\/+$/, "");
    if (/\.git$/i.test(t)) t = t.substring(0, t.length - 4);
    return t;
  }

  function extraRepos() {
    var list = (S.settings && S.settings.update_sources) || [];
    return Array.isArray(list) ? list.slice() : [];
  }

  /** 参与本次检查/测速的源：当前选中的 + 我的源（与后端 _update_candidates 一致） */
  function allRepoSources() {
    var out = [];
    var selected = ((S.settings && S.settings.update_repo) || "").trim();
    [selected].concat(extraRepos()).forEach(function (r) {
      r = normalizeRepo(r);
      if (r && out.indexOf(r) < 0) out.push(r);
    });
    if (!out.length && S.defaultRepo) out.push(normalizeRepo(S.defaultRepo));
    return out;
  }

  /** 列表里已经出现过的源（含内置默认源），用来判断要不要显示「添加并使用」 */
  function knownRepoSources() {
    var list = allRepoSources().slice();
    var d = normalizeRepo(S.defaultRepo || "");
    if (d && list.indexOf(d) < 0) list.push(d);
    return list;
  }

  function closeRepoPop() {
    if (repoPop) repoPop.classList.add("hidden");
  }

  function ensureRepoPop() {
    if (repoPop) return repoPop;
    repoPop = document.createElement("div");
    repoPop.className = "prov-pop repo-pop hidden";
    repoPop.id = "repoPop";
    repoPop.innerHTML =
      '<div class="prov-search-row"><input class="prov-search" placeholder="搜索更新源，或粘贴 owner/repo / GitHub 链接" spellcheck="false"></div>' +
      '<div class="prov-list"></div>';
    document.body.appendChild(repoPop);
    repoPop.addEventListener("mousedown", function (e) { e.stopPropagation(); });
    $(".prov-search", repoPop).addEventListener("input", renderRepoList);
    $(".prov-search", repoPop).addEventListener("keydown", function (e) {
      if (e.key === "Escape") { closeRepoPop(); return; }
      if (e.key === "Enter") {
        e.preventDefault();
        var first = $(".prov-item", repoPop);
        if (first) pickRepoItem(first);
      }
    });
    $(".prov-list", repoPop).addEventListener("click", function (e) {
      var del = e.target.closest(".repo-del");
      if (del) { removeRepoSource(del.getAttribute("data-repo") || ""); return; }
      var item = e.target.closest(".prov-item");
      if (item) pickRepoItem(item);
    });
    document.addEventListener("mousedown", function (e) {
      if (!repoPop || repoPop.classList.contains("hidden")) return;
      if (repoPop.contains(e.target)) return;
      if (e.target.closest && e.target.closest("#btnRepoPick")) return;
      closeRepoPop();
    });
    window.addEventListener("resize", function () { closeRepoPop(); });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape") return;
      if (!repoPop || repoPop.classList.contains("hidden")) return;
      e.stopPropagation();
      e.preventDefault();
      closeRepoPop();
    }, true);
    return repoPop;
  }

  function renderRepoList() {
    if (!repoPop) return;
    var raw = ($(".prov-search", repoPop).value || "").trim();
    var kw = raw.toLowerCase();
    var maybe = normalizeRepo(raw);
    var listEl = $(".prov-list", repoPop);
    var selected = ((S.settings && S.settings.update_repo) || "").trim().toLowerCase();
    var defaultRepo = normalizeRepo(S.defaultRepo || "");
    var extra = extraRepos();
    var existing = knownRepoSources();
    var html = "";

    if (maybe && repoIsValid(maybe) && existing.indexOf(maybe) < 0) {
      html += '<div class="prov-group">添加自己的源</div>' +
        '<div class="prov-item repo-add" data-add="1" data-repo="' + esc(maybe) + '">' +
          '<div class="prov-item-name">＋ 添加并使用：' + esc(maybe) + '</div>' +
          '<div class="prov-item-url">加进「我的更新源」，之后可随时切换；做镜像/备份源都行</div>' +
        '</div>';
    }

    var builtin = [];
    if (defaultRepo && (!kw || defaultRepo.toLowerCase().indexOf(kw) >= 0)) builtin.push(defaultRepo);
    if (builtin.length) {
      html += '<div class="prov-group">内置源</div>';
      builtin.forEach(function (r) {
        html += '<div class="prov-item' + (r.toLowerCase() === selected ? " active" : "") + '" data-repo="' + esc(r) + '">' +
          '<div class="prov-item-name">' + esc(r) + ' <span class="prov-badge">官方默认</span></div>' +
          '<div class="prov-item-url">GitHub Releases 官方发布仓库</div>' +
        '</div>';
      });
    }

    var mine = extra.filter(function (r) { return !kw || r.toLowerCase().indexOf(kw) >= 0; });
    if (mine.length) {
      html += '<div class="prov-group">我的源（' + extra.length + '）</div>';
      mine.forEach(function (r) {
        html += '<div class="prov-item repo-item' + (r.toLowerCase() === selected ? " active" : "") + '" data-repo="' + esc(r) + '">' +
          '<div class="prov-item-main">' +
            '<div class="prov-item-name">' + esc(r) + '</div>' +
            '<div class="prov-item-url">自己添加的更新源</div>' +
          '</div>' +
          '<button type="button" class="repo-del" data-repo="' + esc(r) + '" title="从我的源里移除">×</button>' +
        '</div>';
      });
    }

    if (!html) html = '<div class="prov-empty">没有匹配的更新源；在上面粘贴 owner/repo 或 GitHub 链接即可添加。</div>';
    html += '<div class="prov-group">自定义</div>' +
      '<div class="prov-item prov-custom" data-custom="1">' +
        '<div class="prov-item-name">手动填写…</div>' +
        '<div class="prov-item-url">关掉列表，直接在输入框里填 owner/repo 再点「保存」</div>' +
      '</div>';
    listEl.innerHTML = html;
  }

  function openRepoPop() {
    ensureRepoPop();
    $(".prov-search", repoPop).value = "";
    renderRepoList();
    repoPop.classList.remove("hidden");
    var btn = $("#btnRepoPick");
    var rect = btn.getBoundingClientRect();
    var width = Math.min(Math.max(rect.width + 120, 420), window.innerWidth - 16);
    var left = Math.max(8, Math.min(rect.left - 40, window.innerWidth - width - 8));
    repoPop.style.width = width + "px";
    repoPop.style.left = left + "px";
    repoPop.style.top = "0px";
    var h = Math.min(repoPop.offsetHeight || 320, 360);
    var below = window.innerHeight - rect.bottom - 12;
    var top = below >= Math.min(h, 220) ? rect.bottom + 4 : Math.max(8, rect.top - h - 4);
    repoPop.style.top = top + "px";
    var si = $(".prov-search", repoPop);
    setTimeout(function () { if (repoPop && !repoPop.classList.contains("hidden")) si.focus(); }, 30);
  }

  function applySettingsLocal(res) {
    if (res && res.settings) S.settings = res.settings;
    $("#aboutRepo").textContent = (S.settings.update_repo || "未设置");
    $("#repoInput").value = S.settings.update_repo || "";
    var auto = S.settings.update_auto !== false;
    if ($("#autoSource")) $("#autoSource").checked = auto;
    if ($("#mirrorBoost")) $("#mirrorBoost").checked = S.settings.update_mirror !== false;
  }

  function afterRepoChange(msg) {
    S.updateInfo = null;
    S.hasNew = false;
    updateChip();
    refreshRepoSources();
    checkUpdate(true);
    if (msg) toast(msg);
  }

  function pickRepoItem(item) {
    if (item.getAttribute("data-custom")) {
      closeRepoPop();
      var inp = $("#repoInput");
      inp.focus();
      if (inp.select) inp.select();
      return;
    }
    var repo = normalizeRepo(item.getAttribute("data-repo") || "");
    if (!repo) { closeRepoPop(); return; }
    closeRepoPop();
    var list = extraRepos();
    var isAdd = item.getAttribute("data-add") === "1";
    var payload = { update_repo: repo };
    if (isAdd && list.indexOf(repo) < 0) payload.update_sources = list.concat([repo]);
    api("POST", "/api/settings", payload).then(function (res) {
      applySettingsLocal(res);
      afterRepoChange(isAdd ? ("已添加并选用更新源：" + repo) : ("已切换更新源：" + repo));
    }).catch(function (err) { toast((err && err.message) || "保存失败"); });
  }

  function removeRepoSource(repo) {
    var list = extraRepos().filter(function (r) { return r !== repo; });
    var payload = { update_sources: list };
    var selected = ((S.settings && S.settings.update_repo) || "").trim();
    if (selected === repo) payload.update_repo = S.defaultRepo || "";
    api("POST", "/api/settings", payload).then(function (res) {
      applySettingsLocal(res);
      refreshRepoSources();
      if (repoPop && !repoPop.classList.contains("hidden")) {
        var cur = ($(".prov-search", repoPop).value || "");
        renderRepoList();
        if (cur !== undefined) $(".prov-search", repoPop).value = cur;
      }
      afterRepoChange("已移除更新源：" + repo);
    }).catch(function (err) { toast((err && err.message) || "删除失败"); });
  }

  function refreshRepoSources() {
    return api("GET", "/api/update/sources").then(function (res) {
      S.updateSources = res;
      if (res.default_repo) S.defaultRepo = res.default_repo;
      if (res.selected && S.settings) S.settings.update_repo = res.selected;
      if (res.extra && S.settings) S.settings.update_sources = res.extra;
      if (S.settings && typeof res.auto === "boolean") S.settings.update_auto = res.auto;
      if (S.settings && typeof res.mirror === "boolean") S.settings.update_mirror = res.mirror;
      var hint = $("#repoHint");
      if (hint) {
        var n = (res.sources || []).length;
        var h = n > 1 ? ("共 " + n + " 个源" + (res.auto ? " · 自动选最快" : " · 只用选中的"))
          : (res.auto ? "已开自动选最快" : "");
        if (res.mirror) h += (h ? " · " : "") + "镜像加速开";
        hint.textContent = h;
      }
      if (repoPop && !repoPop.classList.contains("hidden")) renderRepoList();
    }).catch(function () {});
  }

  function renderProbe(res) {
    var box = $("#repoProbe");
    var tried = (res && res.tried) || [];
    if (!tried.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    box.innerHTML = tried.map(function (t, i) {
      var ok = !!t.ok;
      var right = ok ? (t.latest ? ("最新 " + esc(t.latest)) : "可连通，暂无发布") : esc(t.error || "不可用");
      return '<div class="rp-row">' +
        (i === 0 && ok ? '<span class="rp-best">最快</span>' : "") +
        '<span class="rp-repo" title="' + esc(t.repo) + '">' + esc(t.repo) +
          (t.mirror ? ' <span class="rp-mirror">' + esc(t.mirror_name || t.mirror) + '</span>' : '') + '</span>' +
        '<span class="rp-ms">' + esc(String(t.ms || 0)) + ' ms</span>' +
        '<span class="' + (ok ? "rp-ok" : "rp-bad") + '">' + right + '</span>' +
      '</div>';
    }).join("") +
      (res.auto ? "" : '<div class="rp-row"><span class="repo-hint">「自动选最快的源」没开：检查更新和下载仍只用当前选中的那一个。</span></div>');
  }

  function probeRepoSources() {
    var btn = $("#btnProbeSources");
    var box = $("#repoProbe");
    btn.disabled = true;
    btn.textContent = "测速中…";
    box.classList.remove("hidden");
    box.innerHTML = '<div class="rp-row"><span class="rp-repo">正在给 ' + allRepoSources().length + ' 个更新源并发测速…</span></div>';
    api("POST", "/api/update/probe", {}).then(function (res) {
      btn.disabled = false;
      btn.textContent = "测速";
      renderProbe(res);
      refreshRepoSources();
      toast(res.fastest ? ("测速完成，最快：" + res.fastest) : "测速完成");
    }).catch(function (err) {
      btn.disabled = false;
      btn.textContent = "测速";
      box.innerHTML = '<div class="rp-row rp-bad"><span class="rp-repo">测速失败：' + esc((err && err.message) || "未知错误") + '</span></div>';
    });
  }

  function openAbout() {
    S.aboutOpen = true;
    $("#aboutMask").classList.remove("hidden");
    $("#aboutVersion").textContent = "v" + (S.version || "—");
    $("#aboutMode").textContent = S.selfUpdate ? "安装版 · 支持一键升级" : "网页版 · 升级请手动下载";
    var repo = (S.settings && S.settings.update_repo) || "";
    $("#repoInput").value = repo;
    $("#aboutRepo").textContent = repo || "未设置";
    $("#autoSource").checked = !(S.settings && S.settings.update_auto === false);
    $("#mirrorBoost").checked = !(S.settings && S.settings.update_mirror === false);
    $("#repoProbe").classList.add("hidden");
    refreshRepoSources();
    if (S.updateInfo) renderUpdate(S.updateInfo);
    if (S.dlActive) {
      // 关闭“关于”不会中断下载轮询；重新打开时把进度界面接回来。
      $("#updateProgressWrap").classList.remove("hidden");
      pollDownload();
    }
  }

  /** 检查结果里带上「实际用的哪个源、多快」 */
  function sourceSuffix(info) {
    if (!info || !info.repo) return "";
    var text = " · 来源 " + info.repo + (info.mirror ? " · 镜像 " + (info.mirror_name || info.mirror) : "");
    if (info.auto) {
      text += "（自动选最快" + (info.source_ms ? " " + info.source_ms + " ms" : "") +
        (info.tried && info.tried.length ? "，共测 " + info.tried.length + " 个源" : "") + "）";
    }
    return text;
  }

  function closeAbout() {
    S.aboutOpen = false;
    closeRepoPop();
    $("#aboutMask").classList.add("hidden");
  }

  function renderUpdate(info) {
    if (!info) return;
    var actions = $("#updateActions");
    var notes = $("#updateNotes");
    var dl = $("#btnDownloadUpdate");
    $("#updateProgressWrap").classList.add("hidden");
    actions.classList.add("hidden");
    notes.classList.add("hidden");
    dl.classList.remove("hidden");
    dl.disabled = false;
    if (info.error) {
      setUpdateLine("检查失败：" + info.error, "warn");
      actions.classList.remove("hidden");
      dl.classList.add("hidden");
      return;
    }
    if (!info.latest) {
      setUpdateLine("这个仓库还没有发布版本。" + sourceSuffix(info), "warn");
      return;
    }
    if (!info.has_update) {
      setUpdateLine("已是最新版本（v" + info.current + "） · 检查于 " + (info.checked_at || "—") + sourceSuffix(info), "ok");
      actions.classList.remove("hidden");
      dl.classList.add("hidden");
      return;
    }
    var when = String(info.published_at || "").replace("T", " ").replace("Z", "");
    setUpdateLine("发现新版本 v" + String(info.latest).replace(/^v/i, "") + "（当前 v" + info.current + "）" +
      (when ? " · 发布于 " + when : "") + sourceSuffix(info), "new");
    if (info.notes) {
      // 更新说明是 Markdown，去掉 # 标题符只保留可读文字
      notes.textContent = String(info.notes).replace(/^#{1,6}\s*/gm, "");
      notes.classList.remove("hidden");
    }
    actions.classList.remove("hidden");
    dl.textContent = (S.selfUpdate && info.asset) ? "下载并升级" : "下载新版";
  }

  function checkUpdate(silent) {
    var btn = $("#btnCheckUpdate");
    if (btn && !silent) { btn.disabled = true; btn.textContent = "检查中…"; }
    if (S.aboutOpen) setUpdateLine("正在查询 GitHub Releases…", "");
    return api("GET", "/api/update/check?force=" + (silent ? 0 : 1)).then(function (info) {
      if (btn) { btn.disabled = false; btn.textContent = "检查更新"; }
      S.updateInfo = info;
      S.hasNew = !!(info && info.has_update);
      updateChip();
      if (S.aboutOpen) renderUpdate(info);
      if (info && info.has_update && silent) {
        toast("发现新版本 v" + String(info.latest).replace(/^v/i, "") + "，点右上角版本号可升级");
      } else if (info && info.error && !silent) {
        toast(info.error);
      }
      return info;
    }).catch(function (err) {
      if (btn) { btn.disabled = false; btn.textContent = "检查更新"; }
      if (S.aboutOpen) setUpdateLine("检查失败：" + ((err && err.message) || "网络错误"), "warn");
    });
  }

  function startDownload() {
    var info = S.updateInfo;
    if (!info) { checkUpdate(false); return; }
    if (!S.selfUpdate || !info.asset) {
      var url = (info.asset && info.asset.url) || info.html_url;
      if (url) window.open(url, "_blank", "noopener");
      return;
    }
    var btn = $("#btnDownloadUpdate");
    if (btn) { btn.disabled = true; btn.textContent = "准备下载…"; }
    api("POST", "/api/update/download", {}).then(function (res) {
      if (res.error) {
        if (btn) { btn.disabled = false; btn.textContent = "下载并升级"; }
        setUpdateLine(res.error, "warn");
        return;
      }
      $("#updateProgressWrap").classList.remove("hidden");
      $("#updateBar").style.width = "0%";
      $("#updateProgressText").textContent = "连接下载地址…";
      S.dlActive = true;
      pollDownload();
    }).catch(function (err) {
      if (btn) { btn.disabled = false; btn.textContent = "下载并升级"; }
      setUpdateLine((err && err.message) || "下载启动失败", "warn");
    });
  }

  function pollDownload() {
    if (S.dlPolling) return;
    if (S.dlTimer) { clearTimeout(S.dlTimer); S.dlTimer = null; }
    S.dlPolling = true;
    api("GET", "/api/update/progress").then(function (st) {
      var bar = $("#updateBar");
      var txt = $("#updateProgressText");
      if (st.state === "downloading") {
        var p = Math.max(0, Math.min(100, st.pct || 0));
        bar.style.width = p.toFixed(1) + "%";
        txt.textContent = "下载中 " + p.toFixed(0) + "%" +
          (st.total ? "（" + fmtBytes(st.received) + " / " + fmtBytes(st.total) + "）" : "");
        S.dlTimer = setTimeout(pollDownload, 300);
      } else if (st.state === "done") {
        S.dlActive = false;
        bar.style.width = "100%";
        if (st.self_update) {
          txt.textContent = "下载完成，正在替换程序并重启…";
          applyUpdate();
        } else {
          txt.textContent = "已下载： " + st.path + "（网页版不能自动替换，请手动使用）";
        }
      } else if (st.state === "error") {
        S.dlActive = false;
        txt.textContent = "下载失败：" + (st.error || "未知错误");
        var btn = $("#btnDownloadUpdate");
        if (btn) { btn.disabled = false; btn.textContent = "重试下载"; }
      } else {
        txt.textContent = "等待开始…";
        S.dlTimer = setTimeout(pollDownload, 500);
      }
    }).catch(function () {
      var txt = $("#updateProgressText");
      if (txt) txt.textContent = "取不到下载进度（程序可能正在重启）";
    }).then(function () {
      S.dlPolling = false;
    });
  }

  function applyUpdate() {
    api("POST", "/api/update/apply", {}).then(function (res) {
      if (res.error) {
        setUpdateLine(res.error, "warn");
        $("#updateProgressText").textContent = res.error;
        return;
      }
      setUpdateLine("升级程序已启动，窗口几秒后会自动关闭并重启。", "ok");
      $("#updateProgressText").textContent = "正在重启…";
    }).catch(function () {});
  }

  function saveRepo(valOverride) {
    var val = typeof valOverride === "string" ? valOverride : ($("#repoInput").value || "").trim();
    api("POST", "/api/settings", { update_repo: val }).then(function (res) {
      applySettingsLocal(res);
      afterRepoChange("更新源已保存");
      refreshRepoSources();
    }).catch(function (err) {
      toast((err && err.message) || "保存失败");
      $("#repoInput").value = (S.settings && S.settings.update_repo) || "";
    });
  }

  function openRelease() {
    var url = (S.updateInfo && S.updateInfo.html_url) || "";
    if (url) window.open(url, "_blank", "noopener");
  }

  function bindEvents() {
    var input = $("#input");
    input.addEventListener("input", function () { autoResize(); updateAtPopup(); });
    input.addEventListener("click", function () { updateAtPopup(); });
    input.addEventListener("blur", function () {
      if (atBlurTimer) clearTimeout(atBlurTimer);
      atBlurTimer = setTimeout(function () {
        atBlurTimer = null;
        // 点“@”按钮时刚切走的焦点会马上被 .focus() 收回，这种情况不能关闭候选框。
        if (document.activeElement !== input) closeAt();
      }, 120);
    });
    input.addEventListener("keydown", function (e) {
      if (e.isComposing || e.keyCode === 229) return;
      if (atState.open) {
        if (e.key === "ArrowDown") { e.preventDefault(); atState.index = (atState.index + 1) % atState.items.length; renderAtPopup(); return; }
        if (e.key === "ArrowUp") { e.preventDefault(); atState.index = (atState.index - 1 + atState.items.length) % atState.items.length; renderAtPopup(); return; }
        if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickAt(atState.index); return; }
        if (e.key === "Escape") { e.preventDefault(); closeAt(); return; }
      }
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
    });

    $("#btnSend").addEventListener("click", sendMessage);
    $("#btnAt").addEventListener("click", function () {
      if (atBlurTimer) { clearTimeout(atBlurTimer); atBlurTimer = null; }
      var ta = $("#input");
      var pos = ta.selectionStart || ta.value.length;
      ta.value = ta.value.slice(0, pos) + "@" + ta.value.slice(pos);
      ta.focus();
      ta.setSelectionRange(pos + 1, pos + 1);
      autoResize();
      updateAtPopup();
    });
    $("#atPopup").addEventListener("mousedown", function (e) {
      var item = e.target.closest(".at-item");
      if (!item) return;
      e.preventDefault();
      pickAt(parseInt(item.getAttribute("data-idx"), 10));
    });

    // 消息区：复制 / 引用跳转 / 空态按钮
    var box = $("#messages");
    box.addEventListener("scroll", function () {
      stickBottom = (box.scrollHeight - box.scrollTop - box.clientHeight) < 90;
      if (stickBottom) hidePill();
    });
    box.addEventListener("click", function (e) {
      if (e.target.closest("#emptyGoConfig")) { openConfig(); return; }
      if (e.target.closest("#emptyNewDebate")) { newDebate(); return; }
      var q = e.target.closest(".quote");
      if (q) {
        var ref = q.getAttribute("data-ref");
        var target = box.querySelector('[data-mid="' + ref + '"]');
        if (target) {
          target.scrollIntoView({ block: "center", behavior: "smooth" });
          if (target.animate) {
            target.animate([{ boxShadow: "0 0 0 0 rgba(0,153,255,.55)" }, { boxShadow: "0 0 0 10px rgba(0,153,255,0)" }], { duration: 900 });
          }
        }
        return;
      }
      var bubble = e.target.closest(".bubble");
      if (bubble && bubble.closest(".live-msg")) { return; }
      if (bubble) {
        var row = bubble.closest("[data-mid]");
        var mid = row ? parseInt(row.getAttribute("data-mid"), 10) : null;
        if (mid != null && S.session) {
          var msg = (S.session.messages || []).filter(function (m) { return m.id === mid; })[0];
          copyText(msgCopyText(msg));
        }
        return;
      }
      var vc = e.target.closest(".verdict-card");
      if (vc) {
        var vrow = vc.closest("[data-mid]");
        var vid = vrow ? parseInt(vrow.getAttribute("data-mid"), 10) : null;
        var vm = S.session ? (S.session.messages || []).filter(function (m) { return m.id === vid; })[0] : null;
        copyText(msgCopyText(vm));
      }
    });

    $("#newMsgPill").addEventListener("click", function () {
      stickBottom = true;
      hidePill();
      scrollBottom();
    });

    // 左侧会话
    $("#sessionList").addEventListener("click", function (e) {
      var more = e.target.closest(".sess-more");
      if (more) {
        e.stopPropagation();
        openSessionMenu(more.getAttribute("data-more"), more);
        return;
      }
      var item = e.target.closest(".sess-item");
      if (item) selectSession(item.getAttribute("data-sid"));
    });

    document.addEventListener("click", function (e) {
      if (!e.target.closest("#sessMenu") && !e.target.closest(".sess-more")) hideSessionMenu();
    });
    $("#sessMenu").addEventListener("click", function (e) {
      var it = e.target.closest(".ctx-item");
      if (!it || !menuSid) return;
      var act = it.getAttribute("data-act");
      var sid = menuSid;
      hideSessionMenu();
      if (act === "rename") {
        renameSid = sid;
        var s = S.sessions.filter(function (x) { return x.id === sid; })[0];
        $("#renameInput").value = s ? s.title : "";
        $("#renameMask").classList.remove("hidden");
        setTimeout(function () { $("#renameInput").focus(); $("#renameInput").select(); }, 60);
      } else if (act === "export") {
        exportSession(sid);
      } else if (act === "delete") {
        if (!window.confirm("确定删除这个会话？删除后不可恢复。")) return;
        api("DELETE", "/api/sessions/" + encodeURIComponent(sid)).then(function (res) {
          S.sessions = res.sessions;
          lastSessionsJson = "";
          if (S.viewId === sid) {
            S.viewId = res.current || null;
            S.session = res.session || null;
            renderedSessionKey = "";
          }
          renderAll();
          toast("已删除");
        }).catch(function (err) { toast(err.message || "删除失败"); });
      }
    });

    // 顶栏按钮
    $("#btnNewDebate").addEventListener("click", newDebate);
    $("#btnSideNew").addEventListener("click", newDebate);
    $("#btnExport").addEventListener("click", function () { exportSession(S.viewId); });
    $("#btnUsage").addEventListener("click", openUsage);
    $("#btnConfig").addEventListener("click", function () { openConfig(); });
    $("#btnStop").addEventListener("click", stopDebate);
    $("#btnResume").addEventListener("click", function () { resumeDebate(false); });

    // 外观设置
    $("#btnAbout").addEventListener("click", openAbout);
    $("#btnCloseAbout").addEventListener("click", closeAbout);
    $("#aboutMask").addEventListener("mousedown", function (e) { if (e.target === $("#aboutMask")) closeAbout(); });
    $("#btnCheckUpdate").addEventListener("click", function () { checkUpdate(false); });
    $("#btnSaveRepo").addEventListener("click", saveRepo);
    $("#btnRepoPick").addEventListener("click", function (e) {
      e.stopPropagation();
      if (repoPop && !repoPop.classList.contains("hidden")) { closeRepoPop(); return; }
      openRepoPop();
    });
    $("#btnProbeSources").addEventListener("click", probeRepoSources);
    $("#mirrorBoost").addEventListener("change", function (e) {
      var on = !!e.target.checked;
      api("POST", "/api/settings", { update_mirror: on }).then(function (res) {
        applySettingsLocal(res);
        refreshRepoSources();
        checkUpdate(true);
        toast(on ? "已开启镜像加速：自动测速选最快的镜像，失败回退直连" : "已关闭镜像加速：只用 GitHub 直连");
      }).catch(function (err) { toast((err && err.message) || "保存失败"); });
    });
    $("#autoSource").addEventListener("change", function (e) {
      var on = !!e.target.checked;
      api("POST", "/api/settings", { update_auto: on }).then(function (res) {
        if (res && res.settings) S.settings = res.settings;
        refreshRepoSources();
        afterRepoChange(on ? "已开启：自动选最快的更新源" : "已关闭：只用当前选中的更新源");
      }).catch(function (err) {
        e.target.checked = !on;
        toast((err && err.message) || "保存失败");
      });
    });
    $("#btnDownloadUpdate").addEventListener("click", startDownload);
    $("#btnOpenRelease").addEventListener("click", openRelease);
    var ulog = $("#btnUpdateLog");
    if (ulog) ulog.addEventListener("click", function () {
      var box = $("#updateLogBox");
      if (!box) return;
      if (!box.classList.contains("hidden")) { box.classList.add("hidden"); ulog.textContent = "升级日志"; return; }
      api("GET", "/api/update/log").then(function (res) {
        box.textContent = (res.text || "").trim() || "还没有升级记录（只有点过「下载并升级」才会有）。";
        box.classList.remove("hidden");
        ulog.textContent = "收起日志";
      }).catch(function (err) { toast((err && err.message) || "读取日志失败"); });
    });
    $("#btnAppear").addEventListener("click", openAppear);
    $("#btnCloseAppear").addEventListener("click", closeAppear);
    $("#btnCloseAppear2").addEventListener("click", closeAppear);
    $("#appearMask").addEventListener("mousedown", function (e) { if (e.target === $("#appearMask")) closeAppear(); });
    $("#themeSeg").addEventListener("click", function (e) {
      var b = e.target.closest("button[data-theme]");
      if (!b) return;
      queueSaveAppear({ theme: b.getAttribute("data-theme") });
      syncAppearForm();
    });
    $("#fsRange").addEventListener("input", function (e) {
      $("#fsValue").textContent = e.target.value;
      queueSaveAppear({ font_size: Number(e.target.value) });
    });
    $("#fontFamily").addEventListener("change", function (e) { queueSaveAppear({ font_family: e.target.value }); });
    $("#textColor").addEventListener("input", function (e) { queueSaveAppear({ text_color: e.target.value }); });
    $("#btnClearTextColor").addEventListener("click", function () {
      queueSaveAppear({ text_color: "" });
      setTimeout(syncAppearForm, 20);
    });
    $("#wpList").addEventListener("click", function (e) {
      var b = e.target.closest(".wp-item");
      if (!b) return;
      var wp = b.getAttribute("data-wp");
      if (wp === "custom") {
        var f = $("#wpFile");
        f.value = "";
        f.click();
        return;
      }
      queueSaveAppear({ wallpaper: wp });
      syncAppearForm();
    });
    $("#wpFile").addEventListener("change", function (e) {
      pickAndUploadWallpaper(e.target.files && e.target.files[0]);
    });
    $("#wpDim").addEventListener("input", function (e) { queueSaveAppear({ wallpaper_dim: Number(e.target.value) }); });
    $("#btnResetAppear").addEventListener("click", function () {
      queueSaveAppear({ theme: "light", font_size: 14, font_family: "system", text_color: "", wallpaper: "none", wallpaper_dim: 55 });
      setTimeout(syncAppearForm, 30);
      toast("已恢复默认外观");
    });

    // 接入新角色（两种通道）
    $("#btnJoinRole").addEventListener("click", openJoin);
    $("#btnClosePrompt").addEventListener("click", closeJoin);
    $("#btnClosePrompt2").addEventListener("click", closeJoin);
    $("#promptMask").addEventListener("mousedown", function (e) { if (e.target === $("#promptMask")) closeJoin(); });
    $("#promptTabs").addEventListener("click", function (e) {
      var b = e.target.closest(".tab");
      if (!b) return;
      var tab = b.getAttribute("data-tab");
      $$("#promptTabs .tab").forEach(function (x) { x.classList.toggle("active", x === b); });
      $("#paneAuto").classList.toggle("hidden", tab !== "auto");
      $("#paneOnline").classList.toggle("hidden", tab !== "online");
    });
    $("#btnCopyJoinPrompt").addEventListener("click", function () { copyText($("#joinPrompt").value || ""); });
    $("#btnParseJoinJson").addEventListener("click", parseJoinJson);
    $("#btnAddOnlineRole").addEventListener("click", addOnlineRole);

    // 等待粘贴条
    $("#btnCopyAwait").addEventListener("click", copyAwaitPrompt);
    $("#awaitPreview").addEventListener("click", copyAwaitPrompt);
    $("#btnSkipAwait").addEventListener("click", function () { submitAwait(true); });
    $("#btnSubmitAwait").addEventListener("click", function () { submitAwait(false); });
    $("#avatarFile").addEventListener("change", function (e) {
      var f = e.target.files && e.target.files[0];
      if (f && avatarTargetIdx >= 0) uploadAvatar(avatarTargetIdx, f);
    });

    // 用量弹窗
    $("#btnCloseUsage").addEventListener("click", closeUsage);
    $("#btnCloseUsage2").addEventListener("click", closeUsage);
    $("#usageMask").addEventListener("mousedown", function (e) { if (e.target === $("#usageMask")) closeUsage(); });
    $("#btnRefreshBal").addEventListener("click", queryAllBalances);
    $("#btnSaveUnit").addEventListener("click", saveUnit);
    $("#usageRoles").addEventListener("click", function (e) {
      var btn = e.target.closest(".bal-btn");
      if (btn && btn.getAttribute("data-bal")) queryBalance(btn.getAttribute("data-bal"));
    });

    // 新建弹窗
    $("#btnCloseNew").addEventListener("click", function () { $("#newMask").classList.add("hidden"); });
    $("#btnCancelNew").addEventListener("click", function () { $("#newMask").classList.add("hidden"); });
    $("#btnStartDebate").addEventListener("click", submitNewDebate);
    $("#newMask").addEventListener("mousedown", function (e) { if (e.target === $("#newMask")) $("#newMask").classList.add("hidden"); });

    // 重命名
    $("#btnCloseRename").addEventListener("click", function () { $("#renameMask").classList.add("hidden"); });
    $("#btnCancelRename").addEventListener("click", function () { $("#renameMask").classList.add("hidden"); });
    $("#btnConfirmRename").addEventListener("click", function () {
      var title = ($("#renameInput").value || "").trim();
      if (!title) { toast("标题不能为空"); return; }
      api("PATCH", "/api/sessions/" + encodeURIComponent(renameSid), { title: title }).then(function (res) {
        $("#renameMask").classList.add("hidden");
        S.sessions = res.sessions;
        lastSessionsJson = "";
        if (S.session && S.session.id === renameSid && res.session) S.session = res.session;
        lastHeaderKey = "";
        renderAll();
        toast("已重命名");
      }).catch(function (err) { toast(err.message || "重命名失败"); });
    });

    // 未完成提示
    $("#btnResumeUnfinished").addEventListener("click", function () {
      $("#unfinishedMask").classList.add("hidden");
      resumeDebate(true);
    });
    $("#btnDiscardUnfinished").addEventListener("click", function () {
      $("#unfinishedMask").classList.add("hidden");
      if (S.session) sessionStorage.setItem("dismissed_" + S.session.id, "1");
    });

    // 角色设置
    $("#btnCloseConfig").addEventListener("click", closeConfig);
    $("#configMask").addEventListener("mousedown", function (e) { if (e.target === $("#configMask")) closeConfig(); });
    $("#btnAddRole").addEventListener("click", function () {
      var colors = ["#3B82F6", "#F59E0B", "#10B981", "#8B5CF6", "#EC4899", "#06B6D4"];
      var names = {};
      S.configRoles.forEach(function (r) { names[r.name] = true; });
      var n = S.configRoles.length + 1;
      var nm = "新角色" + n;
      while (names[nm]) { n++; nm = "新角色" + n; }
      S.configRoles.push({
        id: "", name: nm, color: colors[S.configRoles.length % colors.length], kind: "proposer",
        base_url: "", model: "", api_key: "", conn_status: "unknown", conn_reason: "", conn_detail: ""
      });
      renderConfig();
      var cards = $$(".role-card", $("#configList"));
      var last = cards[cards.length - 1];
      if (last) {
        last.scrollIntoView({ block: "nearest" });
        var ni = $(".name-input", last);
        ni.focus();
        ni.select();
      }
    });
    $("#btnSaveRoles").addEventListener("click", function () { saveAndCheck(); });
    $("#btnCheckAll").addEventListener("click", function () { saveAndCheck(); });

    $("#configList").addEventListener("click", function (e) {
      var card = e.target.closest(".role-card");
      if (!card || !card.getAttribute("data-idx")) return;
      var idx = parseInt(card.getAttribute("data-idx"), 10);
      if (e.target.closest(".eye-btn")) {
        var keyInput = $(".f-key", card);
        var btn = e.target.closest(".eye-btn");
        if (keyInput.type === "password") { keyInput.type = "text"; btn.textContent = "隐藏"; }
        else { keyInput.type = "password"; btn.textContent = "显示"; }
        keyInput.focus();
        return;
      }
      if (e.target.closest(".del-btn")) {
        S.configRoles.splice(idx, 1);
        renderConfig();
        $("#saveHint").textContent = "已删除，记得点「保存并检测」";
        return;
      }
      if (e.target.closest(".prov-btn")) {
        e.stopPropagation();
        openProvPop(e.target.closest(".prov-btn"), card, idx);
        return;
      }
      if (e.target.closest(".model-btn")) { fetchModels(idx); return; }
      if (e.target.closest(".model-chip")) {
        var chipModel = e.target.closest(".model-chip").getAttribute("data-model") || "";
        var minput = $(".f-model", card);
        if (minput && chipModel) {
          minput.value = chipModel;
          S.configRoles[idx].model = chipModel;
          card.setAttribute("data-model-touched", "1");
        }
        return;
      }
      if (e.target.closest(".recheck-btn")) { recheckOne(idx); return; }
      if (e.target.closest(".av-clear")) { clearAvatar(idx); return; }
      if (e.target.closest(".avatar")) { pickAvatar(idx); return; }
      if (e.target.closest(".dup-btn")) { duplicateRole(idx); }
    });

    $("#configList").addEventListener("input", function (e) {
      var card = e.target.closest(".role-card");
      if (!card || !card.getAttribute("data-idx")) return;
      var idx = parseInt(card.getAttribute("data-idx"), 10);
      if (e.target.classList.contains("color-input")) {
        S.configRoles[idx].color = e.target.value;
        $(".avatar", card).style.background = e.target.value;
      }
      if (e.target.classList.contains("name-input")) {
        S.configRoles[idx].name = e.target.value;
        var av = $(".avatar", card);
        if (av && !av.classList.contains("has-img")) av.textContent = firstChar(e.target.value);
      }
      if (e.target.classList.contains("kind-select")) S.configRoles[idx].kind = e.target.value;
      if (e.target.classList.contains("f-base")) {
        S.configRoles[idx].base_url = e.target.value.trim();
        refreshProviderUi(card);
      }
      if (e.target.classList.contains("f-model")) {
        S.configRoles[idx].model = e.target.value.trim();
        card.setAttribute("data-model-touched", "1");
      }
      if (e.target.classList.contains("f-price-in")) S.configRoles[idx].price_in = parseFloat(e.target.value) || 0;
      if (e.target.classList.contains("f-price-out")) S.configRoles[idx].price_out = parseFloat(e.target.value) || 0;
      if (e.target.classList.contains("f-key")) S.configRoles[idx].api_key = e.target.value.trim();
    });

    // 接入方式切换（切换后重绘卡片）；模型下拉选择
    $("#configList").addEventListener("change", function (e) {
      var card = e.target.closest(".role-card");
      if (!card || !card.getAttribute("data-idx")) return;
      var idx = parseInt(card.getAttribute("data-idx"), 10);
      if (e.target.classList.contains("model-select")) {
        if (!e.target.value) return;
        var mi = $(".f-model", card);
        if (mi) mi.value = e.target.value;
        S.configRoles[idx].model = e.target.value;
        card.setAttribute("data-model-touched", "1");
        return;
      }
      if (!e.target.classList.contains("channel-select")) return;
      S.configRoles[idx].channel = e.target.value;
      renderConfig();
    });

    // 访问口令
    $("#btnTokenOk").addEventListener("click", function () {
      S.token = ($("#tokenInput").value || "").trim();
      localStorage.setItem("debate_token", S.token);
      $("#tokenMask").classList.add("hidden");
      lastSessionsJson = "";
      lastRolesJson = "";
      lastMembersJson = "";
      fetchState().then(function () { maybePromptUnfinished(); });
    });
    $("#tokenInput").addEventListener("keydown", function (e) {
      if (e.key === "Enter") $("#btnTokenOk").click();
    });

    // 成员条点击打开配置
    $("#membersBar").addEventListener("click", function (e) {
      var m = e.target.closest(".member");
      if (m) openConfig(m.getAttribute("data-role-id"));
    });
  }

  function openSessionMenu(sid, anchor) {
    menuSid = sid;
    var menu = $("#sessMenu");
    menu.classList.remove("hidden");
    var rect = anchor.getBoundingClientRect();
    menu.style.left = Math.min(rect.left, window.innerWidth - 160) + "px";
    menu.style.top = Math.min(rect.bottom + 4, window.innerHeight - 130) + "px";
  }
  function hideSessionMenu() {
    menuSid = null;
    $("#sessMenu").classList.add("hidden");
  }

  /* ------------------------------ 启动 ------------------------------ */

  function loadProviders() {
    return api("GET", "/api/providers").then(function (res) {
      S.providers = res.presets || [];
      if (S.configOpen) {
        // 配置面板开着时只刷新提示文字，不重建输入框（避免吃掉正在输入的内容）
        $$(".role-card", $("#configList")).forEach(refreshProviderUi);
      }
    }).catch(function () { S.providers = S.providers || []; });
  }

  function boot() {
    takeTokenFromUrl();
    bindEvents();
    loadProviders();
    typeTimer = setInterval(tickTypewriter, 40);
    if (window.matchMedia) {
      var mq = window.matchMedia("(prefers-color-scheme: dark)");
      var onChange = function () {
        if ((S.settings || {}).theme === "auto") applyAppearance(S.settings);
      };
      if (mq.addEventListener) mq.addEventListener("change", onChange);
      else if (mq.addListener) mq.addListener(onChange);
    }
    document.addEventListener("visibilitychange", function () {
      if (document.hidden) return;
      if (pollTimer) clearTimeout(pollTimer);
      poll();
    });
    fetchState().then(function () {
      maybePromptUnfinished();
      scrollBottom();
      schedulePoll();
      // 静默查一次更新：有新版只在版本号上亮红点 + 一条提示，不打断使用
      setTimeout(function () { checkUpdate(true); }, 1500);
    });
    $("#input").focus();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
