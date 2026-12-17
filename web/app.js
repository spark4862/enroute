// web/app.js —— 在途 (Enroute) 应用入口：状态汇总、模式切换、表单提交流程与轮询循环

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;

  function renderHeader(data) {
    const mode = data.mode;
    const rk = data.rest_kind || "free";
    const vt = data.active_trip?.vehicle_type || data.visual_theme || "flight";
    const dotClass = mode === "rest" && rk === "idle" ? "idle" : mode;
    document.getElementById("modeDot").className = `mode-dot ${dotClass}`;
    document.getElementById("modeSubtitle").textContent =
      mode === "focus"
        ? `${LW.VEHICLE_LABELS?.[vt] || "航旅"}专注 · ${data.title}`
        : mode === "play"
        ? `娱乐中 · ${data.title}`
        : rk === "cooldown"
        ? "冷却休息 · 工作台已置顶"
        : rk === "forced"
        ? "强制休息 · 工作台已置顶"
        : rk === "idle"
        ? "离座 Idle · 休息子状态"
        : "自由休息 · 仅通讯软件可用";

    document.getElementById("topTimerLabel").textContent =
      mode === "rest" ? LW.formatRestLabel(rk) : LW.MODE_LABELS[mode] || mode;
    if (mode === "focus" || mode === "play") {
      document.getElementById("topTimerValue").textContent = LW.fmtClock(data.remaining_seconds);
    } else if (rk === "cooldown") {
      document.getElementById("topTimerValue").textContent = LW.fmtClock(data.play_quota.cooldown_remaining_seconds);
    } else if (rk === "forced" || rk === "idle") {
      document.getElementById("topTimerValue").textContent = LW.fmtClock(data.active_seconds);
    } else {
      document.getElementById("topTimerValue").textContent = "自由休息";
    }

    document.getElementById("topQuotaValue").textContent = LW.fmtMinutes(data.play_quota.remaining_seconds);
    const strictWrap = document.getElementById("strictBarWrap");
    const strictChip = document.getElementById("strictHeaderChip");
    const emBtn = document.getElementById("btnEmergencyHeader");
    const em = data.emergency_pass || {};
    const showStrictArea = Boolean(data.strict_mode || em.active);
    if (strictWrap) strictWrap.classList.toggle("hidden", !showStrictArea);
    if (strictChip) {
      strictChip.classList.toggle("hidden", !showStrictArea);
      strictChip.textContent = em.active ? `通行中 ${LW.fmtClock(em.remaining_seconds)}` : "严格锁";
    }
    if (emBtn) {
      emBtn.classList.toggle("hidden", !data.strict_mode || em.active);
    }
    const quickRestBtn = document.getElementById("btnQuickRest");
    if (quickRestBtn) {
      const inFocus = mode === "focus";
      quickRestBtn.disabled = inFocus;
      quickRestBtn.title = inFocus
        ? "专注中请使用陪伴页的「暂停专注」或「结束本轮」"
        : "进入休息模式（置顶且仅可用通讯软件）";
    }
  }

  function renderAll(data) {
    const prevActiveId = state.data?.active_trip?.id;
    const prevWarmupUpgraded = Boolean(state.data?.warmup_upgraded);
    const newActiveId = data.active_trip?.id;
    state.data = data;

    if (data.mode === "focus" && data.warmup_upgraded && !prevWarmupUpgraded) {
      LW.showToast("5 分钟热身完成，已无缝转入 25 分钟心流专注！", "info");
    }

    if (prevActiveId !== newActiveId) {
      LW.trips?.resetGoalDirty?.();
      if (data.active_trip) {
        state.relayMode = "continue";
        state.vehicleType = data.active_trip.vehicle_type;
      } else {
        state.relayMode = "new";
      }
    }

    renderHeader(data);
    LW.dashboard.renderDashboard(data, renderAll);
    LW.rules.renderFocusPresetOptions(data);
    LW.trips.updateTripPreviewUI();
    LW.companion.renderCompanion(data);
    LW.rules.renderRulesEditorIfNeeded(data);
    if (state.selectedTab === "breathe") {
      LW.breathe?.onRender?.(data);
    }

    if (data.block_notice && data.block_notice.ts > state.lastBlockTs) {
      state.lastBlockTs = data.block_notice.ts;
      LW.showToast(`已拦截 ${data.block_notice.target}：${data.block_notice.reason}`);
    }
  }

  async function postModeTransition(endpoint, payload, targetTab) {
    const res = await LW.api(endpoint, { method: "POST", body: JSON.stringify(payload || {}) });
    LW.notifyNative({ type: "refreshPolicy" });
    renderAll(res.status);
    if (targetTab) LW.switchTab(targetTab);
    return res;
  }

  function openEmergencyPassModal(target = "") {
    if (!state.data?.strict_mode) {
      LW.showToast("仅严格锁模式下支持紧急通行，普通模式可直接切换");
      return;
    }
    const mins = state.data?.emergency_pass?.minutes || 3;
    LW.showModal({
      badge: "严格锁 · 紧急通行",
      title: `申请临时通行 ${mins} 分钟`,
      bodyHtml: `
        <p style="margin:0 0 8px;">紧急通行<strong>不会扣除今日娱乐额度</strong>，请填写必要原因（至少 2 字）：</p>
        <input type="text" class="reflection-box" id="emergencyModalReason" placeholder="例如：紧急收发验证码 / 恢复系统工作环境" />
      `,
      actions: [
        { label: "取消", className: "btn secondary" },
        {
          label: `立即通行 ${mins}m`,
          className: "btn primary",
          close: false,
          onClick: async () => {
            const reason = document.getElementById("emergencyModalReason")?.value?.trim() || "";
            try {
              const res = await LW.api("/api/emergency-pass", {
                method: "POST",
                body: JSON.stringify({ reason, target }),
              });
              LW.closeModal();
              LW.notifyNative({ type: "refreshPolicy" });
              renderAll(res.status);
              LW.showToast(res.message, "info");
            } catch (err) {
              LW.showToast(err.message);
            }
          },
        },
      ],
    });
  }

  function openReflectionModal(sessionId, title, msgText, badgeText, trip) {
    const goalLine = trip?.goal_title
      ? `<span style="font-size:12.5px;color:var(--accent);font-weight:600;">🎯 项目目标：${LW.escapeHtml(trip.goal_title)}</span>`
      : "";
    const stopLogs = Array.isArray(trip?.stop_logs) ? trip.stop_logs : [];
    const stopsHtml = stopLogs.length
      ? `<div class="trip-stop-list"><strong>经停站成果轨迹（${stopLogs.length} 条）</strong>${stopLogs
          .slice(-6)
          .map((s) => `<div>· ${LW.escapeHtml(s.day || "")} ${LW.escapeHtml(s.title || "")}：${LW.escapeHtml(s.reflection || "")}</div>`)
          .join("")}</div>`
      : "";
    const arrivalHtml = trip
      ? `
        <div style="display:flex;align-items:center;gap:14px;margin:14px 0 8px;padding:12px 14px;border-radius:12px;border:1px solid rgba(148,163,184,0.28);background:rgba(148,163,184,0.10);">
          <div id="modalArrivalStamp" style="flex-shrink:0;width:62px;height:62px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700;letter-spacing:1px;color:#059669;border:2px dashed #10b981;">已抵达</div>
          <div style="display:flex;flex-direction:column;gap:2px;min-width:0;">
            <strong style="font-size:14px;">${LW.escapeHtml(trip.title || "")}</strong>
            ${goalLine}
            <span style="font-size:13px;color:var(--muted);">里程 +${LW.escapeHtml(String(trip.total_km ?? 0))} km 已计入护照</span>
          </div>
        </div>
        ${stopsHtml}
      `
      : "";

    LW.showModal({
      badge: badgeText || "专注成果打卡",
      title,
      bodyHtml: `
        <div style="white-space:pre-line;">${LW.escapeHtml(msgText)}</div>
        ${arrivalHtml}
        <input type="text" class="reflection-box" id="modalReflectionInput" placeholder="一句话成果打卡：本轮推进了什么？（选填）" />
      `,
      actions: [
        { label: "跳过", className: "btn secondary" },
        {
          label: "保存成果打卡",
          className: "btn primary",
          onClick: async () => {
            const val = document.getElementById("modalReflectionInput")?.value?.trim() || "";
            if (!val || !sessionId) return;
            try {
              const res = await LW.api(`/api/sessions/${sessionId}/reflection`, {
                method: "POST",
                body: JSON.stringify({ reflection: val }),
              });
              renderAll(res.status);
              LW.showToast("已记录专注成果打卡", "info");
            } catch (err) {
              LW.showToast(err.message);
            }
          },
        },
      ],
    });

    if (!trip) return;
    LW.ambient?.playChime("arrive");
    document.getElementById("modalArrivalStamp")?.animate(
      [
        { transform: "scale(2.1) rotate(-18deg)", opacity: 0 },
        { transform: "scale(0.94) rotate(-6deg)", opacity: 1, offset: 0.7 },
        { transform: "scale(1) rotate(-6deg)", opacity: 1 },
      ],
      { duration: 620, easing: "cubic-bezier(0.2, 0.9, 0.3, 1)" }
    );
  }

  function handleCompanionAction(action) {
    if (action === "free_rest" || action === "standby") {
      const wasFocus = state.data?.mode === "focus";
      return postModeTransition("/api/mode/rest-free", {}, "dashboard").then((res) => {
        const lastF = res.status?.last_ended_focus;
        if (wasFocus && lastF?.session_id) {
          const effHint = lastF.earned_eligible
            ? "已达有效专注门槛并记入娱乐奖励。"
            : `本轮不足最小有效门槛 ${state.data?.daily_goal?.min_effective_focus_minutes ?? 10}m，暂不发放娱乐奖励。`;
          openReflectionModal(lastF.session_id, `已结束「${lastF.title}」`, effHint, "成果打卡");
        }
      }).catch((err) => LW.showToast(err.message));
    }
    if (action === "work_idle") {
      return postModeTransition("/api/mode/work-idle", {}, "companion").catch((err) => LW.showToast(err.message));
    }
    if (action === "emergency_pass") {
      return openEmergencyPassModal();
    }
    if (action === "forced_rest" || action === "rest") {
      return postModeTransition("/api/mode/rest", { reason: "主动强制休息", kind: "forced" }, "companion").catch((err) => LW.showToast(err.message));
    }
    if (action === "go_dashboard") {
      LW.switchTab("dashboard");
      return;
    }
    if (action === "resume_idle") {
      return postModeTransition("/api/mode/resume-idle", { resume_previous: true }).then((r) => {
        LW.switchTab(r.status.mode === "focus" ? "companion" : "dashboard");
      });
    }
    if (action === "drop_idle") {
      return postModeTransition("/api/mode/resume-idle", { resume_previous: false }, "dashboard");
    }
  }

  function handlePolicyPopup(policy) {
    if (!policy || !policy.popup || policy.popup.id === state.lastPopupId) return;
    const p = policy.popup;
    state.lastPopupId = p.id;
    const badgeText = policy.mode === "rest" ? LW.formatRestLabel(policy.rest_kind) : LW.MODE_LABELS[policy.mode] || "提醒";

    if (p.kind === "focus_completed" && p.extra?.can_reflect && p.extra?.session_id) {
      openReflectionModal(p.extra.session_id, p.title, p.message, badgeText, p.extra.trip || null);
      LW.notifyNative({ type: "bringToFront" });
      return;
    }

    if (p.kind === "work_fatigue_reminder" && p.extra?.can_pause_idle) {
      LW.showModal({
        badge: "护眼暂歇提醒",
        title: p.title,
        bodyText: p.message,
        actions: [
          { label: "继续当前专注", className: "btn secondary" },
          { label: "进入工作暂歇 (Idle)", className: "btn primary", onClick: () => handleCompanionAction("work_idle") },
        ],
      });
      LW.notifyNative({ type: "bringToFront" });
      return;
    }

    const isIdleResume = p.kind === "idle_returned" && p.extra?.can_resume;
    LW.showModal({
      badge: badgeText,
      title: p.title,
      bodyText: p.message,
      actions: isIdleResume
        ? [
            { label: "留在自由休息", className: "btn secondary", onClick: () => handleCompanionAction("drop_idle") },
            { label: `继续「${p.extra.prev_title || ""}」`, className: "btn primary", onClick: () => handleCompanionAction("resume_idle") },
          ]
        : [{ label: "知道了", className: "btn primary" }],
    });
    LW.notifyNative({ type: "bringToFront" });
  }

  function resolveFocusTarget({ isWarmup = false } = {}) {
    const inputEl = document.getElementById("focusTitleInput");
    const typed = inputEl?.value?.trim() || "";
    if (typed) return { title: typed, taskId: state.selectedTaskId };
    const firstTodo = (state.data?.tasks || []).find((t) => t.status === "todo");
    if (firstTodo) {
      if (inputEl) inputEl.value = firstTodo.title;
      state.selectedTaskId = firstTodo.id;
      return { title: firstTodo.title, taskId: firstTodo.id };
    }
    if (isWarmup) return { title: "5 分钟热身专注", taskId: null };
    return { title: "", taskId: null };
  }

  async function submitFocusLaunch({ enableDnd = false, isWarmup = false } = {}) {
    const { title: titleVal, taskId } = resolveFocusTarget({ isWarmup });
    if (!titleVal) {
      LW.showToast("请填写专注题目，或先在右侧添加待办任务");
      document.getElementById("focusTitleInput")?.focus();
      return;
    }
    const durVal = isWarmup ? 5 : Number(document.getElementById("focusMinutesInput").value);
    const res = await LW.api("/api/mode/focus", {
      method: "POST",
      body: JSON.stringify({
        preset_id: document.getElementById("focusPresetSelect").value,
        title: titleVal,
        duration_minutes: durVal,
        task_id: taskId,
        visual_theme: state.vehicleType,
        trip: LW.trips.buildTripSpecForSubmit(),
        is_warmup: Boolean(isWarmup),
      }),
    });
    state.selectedTaskId = null;
    LW.trips?.resetGoalDirty?.();
    LW.notifyNative({ type: "refreshPolicy" });
    renderAll(res.status);
    LW.switchTab("companion");
    if (isWarmup) {
      LW.showToast("已开启 5 分钟热身起步：到点不打断，无缝切入 25 分钟心流", "info");
    } else if (res.message && res.status?.planned_seconds && Math.round(res.status.planned_seconds / 60) < durVal) {
      LW.showToast(res.message, "info");
    }
    if (enableDnd && res.status?.dnd_policy !== "auto") {
      try {
        const dnd = await LW.api("/api/system/dnd", {
          method: "POST",
          body: JSON.stringify({ enabled: true, shortcut_name: res.status.dnd_shortcut_name || "专注免打扰" }),
        });
        if (dnd.ok) {
          LW.showToast(`已同步开启系统勿扰（快捷指令：${dnd.shortcut_name}）`, "info");
        } else {
          LW.showToast(dnd.message || "未能自动开启系统勿扰，请在系统控制中心手动打开", "warn");
        }
      } catch {}
    }
  }

  function launchFocusFlow({ isWarmup = false } = {}) {
    const dndPolicy = state.data?.dnd_policy || (state.data?.ask_dnd_on_focus ? "ask" : "off");
    if (dndPolicy === "ask" && !isWarmup) {
      LW.showModal({
        badge: "专注勿扰联动",
        title: "是否同步开启 macOS 勿扰模式？",
        bodyHtml: `
          <p style="margin:0 0 8px;">开启专注期间若希望屏蔽系统横幅弹窗，可触发快捷指令「${LW.escapeHtml(state.data.dnd_shortcut_name || "专注免打扰")}」。</p>
          <label style="font-size:12px;color:var(--muted);display:flex;align-items:center;gap:6px;">
            <input type="checkbox" id="chkRememberDnd" /> 记住选择，以后不再弹窗（可在规则设置随时修改）
          </label>
        `,
        actions: [
          {
            label: "仅开启专注",
            className: "btn secondary",
            onClick: async () => {
              if (document.getElementById("chkRememberDnd")?.checked) {
                LW.api("/api/config", { method: "POST", body: JSON.stringify({ dnd_policy: "off" }) }).catch(() => {});
              }
              try { await submitFocusLaunch({ enableDnd: false, isWarmup }); } catch (err) { LW.showToast(err.message); }
            },
          },
          {
            label: "开启专注 + 系统勿扰",
            className: "btn primary",
            onClick: async () => {
              if (document.getElementById("chkRememberDnd")?.checked) {
                LW.api("/api/config", { method: "POST", body: JSON.stringify({ dnd_policy: "auto" }) }).catch(() => {});
              }
              try { await submitFocusLaunch({ enableDnd: true, isWarmup }); } catch (err) { LW.showToast(err.message); }
            },
          },
        ],
      });
      return;
    }
    submitFocusLaunch({ enableDnd: false, isWarmup }).catch((err) => LW.showToast(err.message));
  }

  async function triggerQuickFocus(warmup) {
    try {
      const res = await postModeTransition("/api/mode/quick-focus", { minutes: warmup ? 5 : 25, warmup }, "companion");
      LW.showToast(res.message, "info");
    } catch (err) {
      LW.showToast(err.message);
    }
  }

  function openOneSecPlayModal(minutes, title) {
    const delaySec = Math.max(3, Math.min(30, Number(state.data?.one_sec_delay_seconds) || 8));
    let left = delaySec;
    let timer = null;
    LW.showModal({
      badge: "One Sec 正念缓冲",
      title: `先深呼吸 ${delaySec} 秒再决定娱乐`,
      bodyHtml: `
        <div class="onesec-ring"></div>
        <div id="oneSecModalMsg" style="text-align:center;">确认真的要开启「${LW.escapeHtml(title)}（${minutes} 分钟）」吗？请等待 <strong id="oneSecModalSec">${left}</strong> 秒…</div>
      `,
      actions: [
        { label: "放弃娱乐，回去工作", className: "btn secondary", onClick: () => { if (timer) clearInterval(timer); } },
        {
          label: `请等待 (${left}s)`,
          className: "btn primary",
          id: "btnConfirmOneSecPlay",
          onClick: async () => {
            if (timer) clearInterval(timer);
            try {
              await postModeTransition("/api/mode/play", { duration_minutes: minutes, title }, "companion");
            } catch (err) { LW.showToast(err.message); }
          },
        },
      ],
    });
    const okBtn = document.getElementById("btnConfirmOneSecPlay");
    if (okBtn) okBtn.disabled = true;
    timer = setInterval(() => {
      left -= 1;
      const btnEl = document.getElementById("btnConfirmOneSecPlay");
      const secEl = document.getElementById("oneSecModalSec");
      if (!btnEl) { clearInterval(timer); return; }
      if (left > 0) {
        btnEl.textContent = `请等待 (${left}s)`;
        if (secEl) secEl.textContent = String(left);
      } else {
        clearInterval(timer);
        btnEl.disabled = false;
        btnEl.textContent = `确认娱乐 ${minutes} 分钟`;
        const msgEl = document.getElementById("oneSecModalMsg");
        if (msgEl) msgEl.textContent = "深呼吸完成！如仍决定放松，可点击下方按钮开启本轮娱乐。";
      }
    }, 1000);
  }

  function bindAppEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) =>
      btn.addEventListener("click", () => {
        LW.switchTab(btn.dataset.tab);
        if (btn.dataset.tab === "history") LW.history?.loadAll();
      })
    );
    document.getElementById("toastClose")?.addEventListener("click", LW.hideToast);
    document.getElementById("btnStartRest")?.addEventListener("click", () => handleCompanionAction("rest"));
    document.getElementById("btnQuickRest")?.addEventListener("click", () => handleCompanionAction("rest"));
    document.getElementById("btnResumeIdleDash")?.addEventListener("click", () => handleCompanionAction("resume_idle"));
    document.getElementById("btnDropIdleDash")?.addEventListener("click", () => handleCompanionAction("drop_idle"));
    document.getElementById("btnEmergencyHeader")?.addEventListener("click", () => openEmergencyPassModal());
    document.getElementById("btnQuickFocusStrip")?.addEventListener("click", () => triggerQuickFocus(false));
    document.getElementById("btnWarmupFocusStrip")?.addEventListener("click", () => triggerQuickFocus(true));
    document.getElementById("btnBreatheStrip")?.addEventListener("click", () => LW.switchTab("breathe"));
    document.getElementById("btnStartWarmup")?.addEventListener("click", () => launchFocusFlow({ isWarmup: true }));

    document.querySelectorAll(".dur-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const target = chip.dataset.target;
        const min = chip.dataset.min;
        if (target === "focus") {
          LW.setFocusMinutes(min, { markUserPicked: true });
          LW.trips.updateTripPreviewUI();
          if (state.vehicleType === "highway" && state.highwayMode === "cruise") LW.trips.scheduleHighwayPreview();
          LW.trips.scheduleRecommendations(min);
        } else {
          LW.setPlayMinutes(min);
        }
      });
    });

    document.getElementById("playMinutesInput")?.addEventListener("input", (e) => {
      LW.syncPlayDurationChips(e.target.value);
    });

    document.getElementById("focusForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const { title } = resolveFocusTarget({ isWarmup: false });
      if (!title) {
        LW.showToast("请填写专注题目，或先在右侧添加待办任务");
        document.getElementById("focusTitleInput")?.focus();
        return;
      }
      if (state.data?.active_trip && state.relayMode === "new") {
        LW.showModal({
          badge: "在途旅途提醒",
          title: "确认更换新旅途？",
          bodyText: `你当前还有未完成的行程【${state.data.active_trip.title}】，若直接开启新旅途，旧行程已走进度将作废且不计里程。`,
          actions: [
            { label: "取消", className: "btn secondary" },
            {
              label: "作废旧行程并出发",
              className: "btn rose",
              onClick: () => launchFocusFlow(),
            },
          ],
        });
        return;
      }
      launchFocusFlow();
    });

    document.getElementById("playForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const mins = Number(document.getElementById("playMinutesInput").value);
      const title = document.getElementById("playTitleInput").value || "娱乐放松";
      if (state.data?.interception_mode === "one_sec") {
        openOneSecPlayModal(mins, title);
        return;
      }
      try {
        await postModeTransition("/api/mode/play", { duration_minutes: mins, title }, "companion");
      } catch (err) { LW.showToast(err.message); }
    });

    document.getElementById("btnQuitApp")?.addEventListener("click", () => {
      LW.showModal({
        badge: "退出确认",
        title: "确认关闭在途？",
        bodyText: "退出后将停止应用和网页拦截，直到下次重新打开工作台。",
        actions: [
          { label: "取消", className: "btn secondary" },
          {
            label: "确认关闭软件",
            className: "btn rose",
            onClick: () => {
              if (window.webkit?.messageHandlers?.workbench) LW.notifyNative({ type: "quitApp" });
              else LW.showToast("如您在浏览器中打开，请从菜单栏图标点击「退出工作台」。", "info");
            },
          },
        ],
      });
    });
  }

  async function poll() {
    try {
      const [dash, policy] = await Promise.all([LW.api("/api/status"), LW.api("/api/policy")]);
      state.lastPollAt = Date.now();
      const prevMode = state.data?.mode;
      const prevRestKind = state.data?.rest_kind;
      renderAll(dash);
      handlePolicyPopup(policy);
      const transitioned = prevMode && (prevMode !== dash.mode || prevRestKind !== dash.rest_kind);
      if (transitioned) {
        LW.hideToast();
        const rk = dash.rest_kind || "free";
        const returningFromIdleWithFocus = prevRestKind === "idle" && dash.mode === "rest" && rk === "free" && dash.paused_before_idle?.mode === "focus";
        if (dash.mode === "focus" || dash.mode === "play" || (dash.mode === "rest" && (rk === "cooldown" || rk === "forced"))) {
          LW.switchTab("companion");
        } else if (dash.mode === "rest" && rk === "free" && !returningFromIdleWithFocus) {
          LW.switchTab("dashboard");
        }
      }
    } catch {}
  }

  function animateCompanion() {
    if (state.selectedTab === "companion" && state.data && (state.data.mode === "focus" || state.data.mode === "play")) {
      LW.companion.renderTransportCanvas(state.data);
    }
    requestAnimationFrame(animateCompanion);
  }

  LW.initThemeToggle();
  bindAppEvents();
  LW.trips.bindTripPlanner();
  LW.dashboard.bindDashboard(renderAll);
  LW.rules.bindRulesEditor(renderAll);
  LW.history.bindHistory();
  LW.breathe?.bindBreathe(renderAll);
  LW.ambient?.bindAmbient();
  LW.companion.bindMapInteractions(handleCompanionAction);
  LW.trips.loadTransportCatalog();
  poll();
  setInterval(poll, 1000);
  requestAnimationFrame(animateCompanion);
})();
