// web/js/rules_editor.js —— 专注预设方案、应用/网页黑白名单拆分规则与全局额度设置

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;
  let presetDirty = false;
  let globalDirty = false;

  const getAppRuleType = (p) => p?.app_rule_type || p?.rule_type || "whitelist";
  const getWebRuleType = (p) => p?.web_rule_type || p?.rule_type || "whitelist";

  function renderFocusPresetOptions(data) {
    const focusPresets = data.presets.filter((p) => p.mode_scope === "focus");
    const select = document.getElementById("focusPresetSelect");
    const newTaskSelect = document.getElementById("newTaskPreset");
    const prevVal = select.value;
    const prevTaskPreset = newTaskSelect.value;

    const optsHtml = focusPresets
      .map((p) => {
        const appTag = getAppRuleType(p) === "whitelist" ? "应用白" : "应用黑";
        const webTag = !p.allow_browsers ? "禁浏览器" : getWebRuleType(p) === "whitelist" ? "网页白" : "网页黑";
        return `<option value="${p.id}">${p.name}（${appTag} + ${webTag}）</option>`;
      })
      .join("");
    if (select.innerHTML !== optsHtml) select.innerHTML = optsHtml;
    if (newTaskSelect.innerHTML !== optsHtml) newTaskSelect.innerHTML = optsHtml;

    if (prevVal && focusPresets.some((p) => p.id === prevVal)) select.value = prevVal;
    if (prevTaskPreset && focusPresets.some((p) => p.id === prevTaskPreset)) newTaskSelect.value = prevTaskPreset;

    const activePreset = focusPresets.find((p) => p.id === select.value) || focusPresets[0];
    if (activePreset) {
      const appRule = getAppRuleType(activePreset);
      const webRule = getWebRuleType(activePreset);
      const apps = appRule === "whitelist" ? activePreset.allowed_apps : activePreset.blocked_apps;
      const doms = webRule === "whitelist" ? activePreset.allowed_domains : activePreset.blocked_domains;
      document.getElementById("focusPresetPreview").textContent =
        `${appRule === "whitelist" ? "仅允许" : "禁止"}应用：${apps.slice(0, 6).join("、") || "无"}${apps.length > 6 ? "…" : ""} ｜ ` +
        `网页：${activePreset.allow_browsers ? `${webRule === "whitelist" ? "仅允许" : "禁止"}(${doms.slice(0, 4).join("、") || "全局黑名单"})` : "禁止浏览器"}`;
    }
  }

  function fillPresetForm(p) {
    if (!p) return;
    document.getElementById("peName").value = p.name || "";
    document.getElementById("peAppRuleType").value = getAppRuleType(p);
    document.getElementById("peWebRuleType").value = getWebRuleType(p);
    document.getElementById("peDefaultMin").value = p.default_minutes || 25;
    document.getElementById("peIncludeComms").checked = p.include_comms !== false;
    document.getElementById("peAllowBrowsers").checked = p.allow_browsers !== false;
    document.getElementById("peAllowedApps").value = (p.allowed_apps || []).join(", ");
    document.getElementById("peBlockedApps").value = (p.blocked_apps || []).join(", ");
    document.getElementById("peAllowedDomains").value = (p.allowed_domains || []).join(", ");
    document.getElementById("peBlockedDomains").value = (p.blocked_domains || []).join(", ");
  }

  function fillGlobalForm(cfg) {
    if (!cfg) return;
    document.getElementById("gcCommsApps").value = (cfg.comms_apps || []).join(", ");
    document.getElementById("gcBlackApps").value = (cfg.global_blacklist_apps || []).join(", ");
    document.getElementById("gcBlackDomains").value = (cfg.global_blacklist_domains || []).join(", ");
    document.getElementById("gcEntDomains").value = (cfg.entertainment_domains || []).join(", ");
    document.getElementById("gcForceQuitApps").value = (cfg.force_quit_apps || []).join(", ");
    const q = cfg.quotas || {};
    document.getElementById("qBasePlay").value = q.base_daily_play_minutes ?? 30;
    document.getElementById("qEarnFocus").value = q.earn_focus_minutes ?? 25;
    document.getElementById("qEarnPlay").value = q.earn_play_minutes ?? 10;
    document.getElementById("qMaxContPlay").value = q.max_continuous_play_minutes ?? 20;
    document.getElementById("qRestCooldown").value = q.rest_cooldown_minutes ?? 5;
    document.getElementById("qIdleSec").value = q.idle_threshold_seconds ?? 180;
    document.getElementById("qDailyFocusGoal").value = q.daily_focus_goal_minutes ?? 240;
    document.getElementById("qMinEffFocus").value = q.min_effective_focus_minutes ?? 10;
    document.getElementById("qWorkBreakMin").value = q.continuous_work_break_minutes ?? 45;
    document.getElementById("qEmergencyMin").value = q.emergency_pass_minutes ?? 3;
    document.getElementById("cfgStrictMode").checked = Boolean(cfg.strict_mode);
    const dndPolicyEl = document.getElementById("cfgDndPolicy");
    if (dndPolicyEl) dndPolicyEl.value = cfg.dnd_policy || (cfg.ask_dnd_on_focus === false ? "off" : "ask");
    document.getElementById("cfgInterceptionMode").value = cfg.interception_mode || "standard";
    document.getElementById("cfgOneSecDelay").value = cfg.one_sec_delay_seconds ?? 8;
    document.getElementById("cfgDndShortcut").value = cfg.dnd_shortcut_name || "专注免打扰";
  }

  function renderRulesEditorIfNeeded(data) {
    const tabsWrap = document.getElementById("presetEditorTabs");
    const presets = data.presets || [];
    if (!state.editingPresetId || !presets.some((p) => p.id === state.editingPresetId)) {
      state.editingPresetId = presets[0]?.id || null;
    }
    const tabsHtml = presets
      .map((p) => `<button type="button" class="preset-tab ${p.id === state.editingPresetId ? "active" : ""}" data-preset-id="${p.id}">${LW.escapeHtml(p.name)}</button>`)
      .join("");
    if (tabsWrap.innerHTML !== tabsHtml) tabsWrap.innerHTML = tabsHtml;

    document.getElementById("strictLockRuleHint")?.classList.toggle("hidden", !data.strict_locked_now);
    const extDrawer = document.getElementById("extPairingDrawer");
    if (extDrawer && !extDrawer.dataset.userToggled) {
      extDrawer.open = !data.extension_connected;
    }
    const activeEl = document.activeElement;
    if (!presetDirty && (!activeEl || !activeEl.closest("#presetEditorForm"))) {
      fillPresetForm(presets.find((p) => p.id === state.editingPresetId));
    }
    if (!globalDirty && (!activeEl || !activeEl.closest("#globalConfigForm"))) {
      fillGlobalForm(data.config);
    }
  }

  function bindRulesEditor(renderAllFn) {
    const markPresetDirty = () => { presetDirty = true; };
    const markGlobalDirty = () => { globalDirty = true; };
    document.getElementById("presetEditorForm")?.addEventListener("input", markPresetDirty);
    document.getElementById("presetEditorForm")?.addEventListener("change", markPresetDirty);
    document.getElementById("globalConfigForm")?.addEventListener("input", markGlobalDirty);
    document.getElementById("globalConfigForm")?.addEventListener("change", markGlobalDirty);

    document.getElementById("focusPresetSelect")?.addEventListener("change", () => {
      if (state.data) renderFocusPresetOptions(state.data);
    });

    document.getElementById("presetEditorTabs")?.addEventListener("click", (e) => {
      const tab = e.target.closest("[data-preset-id]");
      if (!tab) return;
      presetDirty = false;
      state.editingPresetId = tab.dataset.presetId;
      fillPresetForm((state.data?.presets || []).find((x) => x.id === state.editingPresetId));
      renderRulesEditorIfNeeded(state.data);
    });

    document.getElementById("btnAddPreset")?.addEventListener("click", async () => {
      if (!state.data) return;
      const presets = [...state.data.presets];
      const id = `custom_${Date.now()}`;
      presets.push({
        id, name: "新建自定义预设", mode_scope: "focus", app_rule_type: "whitelist", web_rule_type: "blacklist", rule_type: "whitelist",
        include_comms: true, allow_browsers: true, allowed_apps: ["Code", "Finder"], blocked_apps: [],
        allowed_domains: ["github.com"], blocked_domains: [...(state.data.config?.global_blacklist_domains || [])],
        color: "#38bdf8", default_minutes: 25,
      });
      const res = await LW.api("/api/config", { method: "POST", body: JSON.stringify({ presets }) });
      presetDirty = false;
      state.editingPresetId = id;
      LW.notifyNative({ type: "refreshPolicy" });
      renderAllFn(res.status);
      fillPresetForm(res.status.presets.find((p) => p.id === id));
    });

    document.getElementById("presetEditorForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.data || !state.editingPresetId) return;
      const presets = state.data.presets.map((p) => {
        if (p.id !== state.editingPresetId) return p;
        const appRuleType = document.getElementById("peAppRuleType").value;
        const webRuleType = document.getElementById("peWebRuleType").value;
        return {
          ...p,
          name: document.getElementById("peName").value.trim() || p.name,
          app_rule_type: appRuleType,
          web_rule_type: webRuleType,
          rule_type: appRuleType,
          default_minutes: Number(document.getElementById("peDefaultMin").value) || 25,
          include_comms: document.getElementById("peIncludeComms").checked,
          allow_browsers: document.getElementById("peAllowBrowsers").checked,
          allowed_apps: LW.splitList(document.getElementById("peAllowedApps").value),
          blocked_apps: LW.splitList(document.getElementById("peBlockedApps").value),
          allowed_domains: LW.splitList(document.getElementById("peAllowedDomains").value),
          blocked_domains: LW.splitList(document.getElementById("peBlockedDomains").value),
        };
      });
      const res = await LW.api("/api/config", { method: "POST", body: JSON.stringify({ presets }) });
      presetDirty = false;
      LW.notifyNative({ type: "refreshPolicy" });
      renderAllFn(res.status);
      LW.showToast("预设方案已保存并生效", "info");
    });

    document.getElementById("btnDeletePreset")?.addEventListener("click", async () => {
      if (!state.data || !state.editingPresetId) return;
      if (state.data.presets.filter((p) => p.mode_scope === "focus").length <= 1) {
        LW.showToast("至少需要保留一个专注预设方案");
        return;
      }
      const presets = state.data.presets.filter((p) => p.id !== state.editingPresetId);
      const res = await LW.api("/api/config", { method: "POST", body: JSON.stringify({ presets }) });
      presetDirty = false;
      state.editingPresetId = presets[0]?.id || null;
      LW.notifyNative({ type: "refreshPolicy" });
      renderAllFn(res.status);
      LW.showToast("已删除预设", "info");
    });

    document.getElementById("globalConfigForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await LW.api("/api/config", {
          method: "POST",
          body: JSON.stringify({
            strict_mode: document.getElementById("cfgStrictMode").checked,
            dnd_policy: document.getElementById("cfgDndPolicy")?.value || "ask",
            interception_mode: document.getElementById("cfgInterceptionMode").value,
            one_sec_delay_seconds: Number(document.getElementById("cfgOneSecDelay").value || 8),
            dnd_shortcut_name: document.getElementById("cfgDndShortcut").value.trim() || "专注免打扰",
            comms_apps: LW.splitList(document.getElementById("gcCommsApps").value),
            global_blacklist_apps: LW.splitList(document.getElementById("gcBlackApps").value),
            global_blacklist_domains: LW.splitList(document.getElementById("gcBlackDomains").value),
            entertainment_domains: LW.splitList(document.getElementById("gcEntDomains").value),
            force_quit_apps: LW.splitList(document.getElementById("gcForceQuitApps").value),
            quotas: {
              base_daily_play_minutes: Number(document.getElementById("qBasePlay").value),
              earn_focus_minutes: Number(document.getElementById("qEarnFocus").value),
              earn_play_minutes: Number(document.getElementById("qEarnPlay").value),
              max_continuous_play_minutes: Number(document.getElementById("qMaxContPlay").value),
              rest_cooldown_minutes: Number(document.getElementById("qRestCooldown").value),
              idle_threshold_seconds: Number(document.getElementById("qIdleSec").value),
              daily_focus_goal_minutes: Number(document.getElementById("qDailyFocusGoal").value),
              min_effective_focus_minutes: Number(document.getElementById("qMinEffFocus").value),
              continuous_work_break_minutes: Number(document.getElementById("qWorkBreakMin").value),
              emergency_pass_minutes: Number(document.getElementById("qEmergencyMin").value),
            },
          }),
        });
        globalDirty = false;
        LW.notifyNative({ type: "refreshPolicy" });
        renderAllFn(res.status);
        LW.showToast("全局规则与额度设置已保存", "info");
      } catch (err) {
        LW.showToast(err.message);
      }
    });

    document.getElementById("extPairingDrawer")?.addEventListener("toggle", (e) => {
      e.currentTarget.dataset.userToggled = "1";
    });

    document.getElementById("btnCopyExtPath")?.addEventListener("click", async () => {
      const path = document.getElementById("extPathCode").textContent;
      try {
        await navigator.clipboard.writeText(path);
        LW.showToast("扩展路径已复制到剪贴板", "info");
      } catch {
        LW.showToast(`请手动复制：${path}`, "info");
      }
    });

    const pairPortEl = document.getElementById("pairPortCode");
    if (pairPortEl) pairPortEl.textContent = location.port || "18421";
    const pairSecretEl = document.getElementById("pairSecretCode");
    if (pairSecretEl) pairSecretEl.textContent = window.LW_SECRET || "（后端未注入密钥）";

    document.getElementById("btnCopyPairSecret")?.addEventListener("click", async () => {
      const secret = window.LW_SECRET || "";
      if (!secret) {
        LW.showToast("当前页面未注入密钥，请从工作台应用内打开本页面");
        return;
      }
      try {
        await navigator.clipboard.writeText(secret);
        LW.showToast("共享密钥已复制到剪贴板", "info");
      } catch {
        LW.showToast(`请手动复制：${secret}`, "info");
      }
    });
  }

  LW.rules = { getAppRuleType, getWebRuleType, renderFocusPresetOptions, renderRulesEditorIfNeeded, bindRulesEditor };
})();
