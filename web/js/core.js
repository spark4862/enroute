// web/js/core.js —— 全局状态、API 请求封装、Modal 弹窗、Toast、主题与通用格式化工具

(function () {
  const LW = (window.LW = window.LW || {});

  LW.state = {
    data: null,
    catalog: null,
    selectedTab: "dashboard",
    vehicleType: "flight",
    relayMode: "new",
    flightKind: "schedule",
    highwayMode: "fixed",
    highwayPreview: null,
    recommendations: [],
    lastExportedReportPath: "",
    lastExportedMarkdown: "",
    selectedTaskId: null,
    userPickedFocusMinutes: false,
    editingPresetId: null,
    lastPopupId: null,
    lastBlockTs: 0,
    lastPollAt: Date.now(),
  };

  LW.MODE_LABELS = {
    rest: "休息中",
    focus: "专注中",
    play: "娱乐中",
    standby: "自由休息",
    idle: "离座 Idle",
  };

  LW.REST_KIND_LABELS = {
    free: "自由休息",
    cooldown: "冷却休息",
    forced: "强制休息",
    idle: "离座 Idle",
  };

  LW.formatRestLabel = function (restKind) {
    return LW.REST_KIND_LABELS[restKind || "free"] || "休息中";
  };

  LW.VEHICLE_LABELS = {
    flight: "民航",
    hsr: "高铁",
    highway: "高速",
  };

  LW.VEHICLE_ICONS = LW.VEHICLE_LABELS;

  LW.ICONS = {
    flight: '<path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"></path>',
    hsr: '<rect x="4" y="3" width="16" height="16" rx="2"></rect><path d="M4 11h16"></path><path d="M12 3v8"></path><path d="m8 19-2 3"></path><path d="m18 22-2-3"></path><circle cx="8" cy="15" r="1"></circle><circle cx="16" cy="15" r="1"></circle>',
    highway: '<path d="M19 17h2c.6 0 1-.4 1-1v-3c0-.9-.7-1.7-1.5-1.9C18.7 10.6 16 10 16 10s-1.3-1.4-2.2-2.3c-.5-.4-1.1-.7-1.8-.7H5c-.6 0-1.1.4-1.4.9l-1.4 2.9A3.7 3.7 0 0 0 2 12v4c0 .6.4 1 1 1h2"></path><circle cx="7" cy="17" r="2"></circle><path d="M9 17h6"></path><circle cx="17" cy="17" r="2"></circle>',
    sun: '<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2"></path><path d="M12 20v2"></path><path d="m4.93 4.93 1.41 1.41"></path><path d="m17.66 17.66 1.41 1.41"></path><path d="M2 12h2"></path><path d="M20 12h2"></path><path d="m6.34 17.66-1.41 1.41"></path><path d="m19.07 4.93-1.41 1.41"></path>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"></path>',
    volumeOn: '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path><path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path>',
    volumeOff: '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><line x1="22" y1="9" x2="16" y2="15"></line><line x1="16" y1="9" x2="22" y2="15"></line>',
    coffee: '<path d="M17 8h1a4 4 0 1 1 0 8h-1"></path><path d="M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"></path><line x1="6" y1="2" x2="6" y2="4"></line><line x1="10" y1="2" x2="10" y2="4"></line>',
    alert: '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line>',
    lock: '<rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect><path d="M7 11V7a5 5 0 0 1 10 0v4"></path>',
    play: '<polygon points="5 3 19 12 5 21 5 3"></polygon>',
  };

  LW.icon = function (name, cls = "") {
    const body = LW.ICONS[name] || "";
    const extra = cls ? ` ${cls}` : "";
    return `<svg class="lw-icon${extra}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
  };

  LW.vehicleSvg = function (vt, cls = "sm") {
    return LW.icon(vt in LW.ICONS ? vt : "flight", cls);
  };

  LW.notifyNative = function (msg) {
    try {
      if (window.webkit?.messageHandlers?.workbench) {
        window.webkit.messageHandlers.workbench.postMessage(msg);
      }
    } catch {
      // 在普通浏览器中运行，无原生桥接
    }
  };

  LW.api = async function (path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", "X-Workbench-Secret": window.LW_SECRET || "" },
      ...options,
    });
    const json = await res.json();
    if (!res.ok) {
      throw new Error(json.message || "请求失败");
    }
    return json;
  };

  LW.fmtMinutes = function (seconds) {
    const s = Math.max(0, Math.round(seconds || 0));
    const m = Math.floor(s / 60);
    const h = Math.floor(m / 60);
    const rm = m % 60;
    if (h > 0) return `${h}h ${rm}m`;
    if (m === 0 && s > 0) return `${s}s`;
    return `${m}m`;
  };

  LW.fmtClock = function (seconds) {
    const s = Math.max(0, Math.floor(seconds || 0));
    const mm = String(Math.floor(s / 60)).padStart(2, "0");
    const ss = String(s % 60).padStart(2, "0");
    return `${mm}:${ss}`;
  };

  LW.splitList = function (str) {
    return String(str || "")
      .split(/[\n,，]+/)
      .map((s) => s.trim())
      .filter(Boolean);
  };

  LW.escapeHtml = function (str) {
    return String(str || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  };

  let toastTimer = null;

  LW.showToast = function (text, type = "warn") {
    const banner = document.getElementById("toastBanner");
    if (!banner) return;
    banner.classList.remove("hidden", "info");
    if (type === "info") banner.classList.add("info");
    document.getElementById("toastText").textContent = text;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => banner.classList.add("hidden"), 6000);
  };

  LW.hideToast = function () {
    if (toastTimer) {
      clearTimeout(toastTimer);
      toastTimer = null;
    }
    document.getElementById("toastBanner")?.classList.add("hidden");
  };

  LW.switchTab = function (tab) {
    const prevTab = LW.state.selectedTab;
    if (prevTab === "breathe" && tab !== "breathe") LW.breathe?.onLeave();
    LW.state.selectedTab = tab;
    document.getElementById("appLayout")?.setAttribute("data-tab", tab);
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    document.querySelectorAll(".view").forEach((v) => {
      v.classList.toggle("active", v.id === `view-${tab}`);
    });
    if (tab === "history") LW.history?.loadAll();
    if (tab === "breathe") LW.breathe?.onEnter();
    if (tab === "companion" && LW.state.data) {
      requestAnimationFrame(() => LW.companion?.renderTransportCanvas(LW.state.data));
    }
  };

  LW.closeModal = function () {
    document.getElementById("popupModal")?.classList.add("hidden");
  };

  /**
   * 统一构建并展示模态框，消除分散各处的 DOM 拼接重复。
   */
  LW.showModal = function ({ badge = "提醒", title = "", bodyText = "", bodyHtml = "", actions = [] }) {
    const modal = document.getElementById("popupModal");
    if (!modal) return;
    document.getElementById("modalBadge").textContent = badge;
    document.getElementById("modalTitle").textContent = title;
    const msgEl = document.getElementById("modalMsg");
    if (bodyHtml) {
      msgEl.innerHTML = bodyHtml;
    } else {
      msgEl.textContent = bodyText;
    }
    const actEl = document.getElementById("modalActions");
    actEl.innerHTML = "";
    actions.forEach((act) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = act.className || "btn secondary";
      btn.textContent = act.label;
      if (act.id) btn.id = act.id;
      if (act.hidden) btn.style.display = "none";
      btn.addEventListener("click", () => {
        if (act.close !== false) LW.closeModal();
        if (act.onClick) act.onClick(btn);
      });
      actEl.appendChild(btn);
    });
    modal.classList.remove("hidden");
  };

  LW.syncFocusDurationChips = function (mins) {
    const val = Number(mins);
    document.querySelectorAll('.dur-chip[data-target="focus"]').forEach((c) => {
      c.classList.toggle("active", Number(c.dataset.min) === val);
    });
  };

  LW.setFocusMinutes = function (mins, { markUserPicked = false } = {}) {
    const num = Math.max(1, Math.min(240, Number(mins) || 25));
    const input = document.getElementById("focusMinutesInput");
    if (input) input.value = String(num);
    LW.syncFocusDurationChips(num);
    if (markUserPicked) LW.state.userPickedFocusMinutes = true;
    return num;
  };

  LW.syncPlayDurationChips = function (mins) {
    const val = Number(mins);
    document.querySelectorAll('.dur-chip[data-target="play"]').forEach((c) => {
      c.classList.toggle("active", Number(c.dataset.min) === val);
    });
  };

  LW.setPlayMinutes = function (mins) {
    const num = Math.max(1, Math.min(120, Number(mins) || 15));
    const input = document.getElementById("playMinutesInput");
    if (input) input.value = String(num);
    LW.syncPlayDurationChips(num);
    return num;
  };

  LW.bindSegGroup = function (containerSelector, attrName, onSelect) {
    const buttons = document.querySelectorAll(`${containerSelector} .seg-btn`);
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        buttons.forEach((b) => b.classList.toggle("active", b === btn));
        onSelect(btn.dataset[attrName], btn);
      });
    });
  };

  LW.initThemeToggle = function () {
    const btn = document.getElementById("btnThemeToggle");
    function applyTheme(theme) {
      if (theme === "dark") {
        document.documentElement.setAttribute("data-theme", "dark");
      } else {
        document.documentElement.removeAttribute("data-theme");
      }
      try {
        localStorage.setItem("lw_ui_theme", theme);
      } catch {}
      if (btn) {
        const iconName = theme === "dark" ? "sun" : "moon";
        const label = theme === "dark" ? "浅色" : "深色";
        btn.innerHTML = `${LW.icon(iconName)}<span class="btn-label">${label}</span>`;
        btn.title = theme === "dark" ? "切换为明亮浅色工作台" : "切换为夜间深色工作台";
      }
    }

    let initial = "light";
    try {
      if (localStorage.getItem("lw_ui_theme") === "dark") initial = "dark";
    } catch {}
    applyTheme(initial);

    btn?.addEventListener("click", () => {
      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      applyTheme(isDark ? "light" : "dark");
    });
  };
})();
