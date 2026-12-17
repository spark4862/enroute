// web/js/companion.js —— 陪伴视图 HUD 渲染、实时地图平移/缩放/底图风格交互

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;

  // 轮询与逐帧渲染会频繁调用这些写入，只有内容真正变化时才触碰 DOM，
  // 避免吞掉按钮点击、打断进度条过渡以及每帧重复排版
  function setHtml(el, html) {
    if (el && el.__lwHtml !== html) {
      el.__lwHtml = html;
      el.innerHTML = html;
    }
  }

  function setText(el, text) {
    if (el && el.__lwText !== text) {
      el.__lwText = text;
      el.textContent = text;
    }
  }

  function setWidth(el, pct) {
    const value = `${Math.min(100, Math.max(0, pct))}%`;
    if (el && el.__lwWidth !== value) {
      el.__lwWidth = value;
      el.style.width = value;
    }
  }

  let hudObserver = null;

  function updateHudClearance(hud) {
    const h = hud.offsetHeight || 152;
    document.getElementById("companionStage")?.style.setProperty("--hud-clearance", `${h + 32}px`);
  }

  function ensureHudObserver(hud) {
    if (hudObserver || typeof ResizeObserver === "undefined") return;
    hudObserver = new ResizeObserver(() => updateHudClearance(hud));
    hudObserver.observe(hud);
  }

  function getSmoothTripProgress(data) {
    const trip = data?.active_trip;
    if (!trip || !trip.total_seconds) {
      if (data?.mode === "play" && data.planned_seconds > 0) {
        const extra = Math.min(1.5, Math.max(0, (Date.now() - state.lastPollAt) / 1000));
        return Math.max(0, Math.min(1, (data.active_seconds + extra) / data.planned_seconds));
      }
      return 0;
    }
    const extra = data.mode === "focus" ? Math.min(1.5, Math.max(0, (Date.now() - state.lastPollAt) / 1000)) : 0;
    return Math.max(0, Math.min(1, (trip.elapsed_seconds + extra) / trip.total_seconds));
  }

  function renderTransportCanvas(data) {
    const canvas = document.getElementById("flightCanvas");
    if (!canvas || !window.renderTransportMap) return;

    const trip = data?.active_trip || null;
    const info = window.renderTransportMap(canvas, trip, getSmoothTripProgress(data), state.catalog?.hsr_network || [], Date.now());
    const vt = trip?.vehicle_type || "flight";

    const dot = document.getElementById("flightPillDot");
    if (dot) {
      const colorVar = vt === "hsr" ? "var(--amber)" : vt === "highway" ? "var(--emerald)" : "var(--cyan)";
      if (dot.__lwColor !== colorVar) {
        dot.__lwColor = colorVar;
        dot.style.background = colorVar;
        dot.style.boxShadow = `0 0 8px ${colorVar}`;
      }
    }

    const labelEl = document.getElementById("flightRouteLabel");
    if (data?.mode === "play") setText(labelEl, `娱乐巡航 · ${data.title || "娱乐放松"}`);
    else setText(labelEl, trip ? `${LW.VEHICLE_LABELS?.[vt] || ""} · ${trip.title}` : "人生航旅工作台");

    const telEl = document.getElementById("flightTelemetryText");
    if (telEl && info) {
      if (vt === "flight") setText(telEl, `ALT ${info.altM.toLocaleString()}m · ${info.speedKmh} km/h · 已飞 ${info.doneKm} / ${info.totalKm} km`);
      else if (vt === "hsr") setText(telEl, `${info.speedKmh} km/h · 下一站 ${info.nextStop} · ${info.doneKm} / ${info.totalKm} km`);
      else setText(telEl, `高速 ${info.speedKmh} km/h · 已行驶 ${info.doneKm} / ${info.totalKm} km`);
    }

    if (window.MapCamera) {
      document.getElementById("btnMapFollow")?.classList.toggle("active", window.MapCamera.mode === "follow");
      document.getElementById("btnMapFit")?.classList.toggle("active", window.MapCamera.mode === "fit");
      document.getElementById("btnMapTiles")?.classList.toggle("active", Boolean(window.MapCamera.useTiles));
      document.querySelectorAll("#mapStyleBar .map-style-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.mapstyle === window.MapCamera.tileStyle);
      });
    }
    const scalePill = document.getElementById("mapScalePill");
    if (scalePill && info) setText(scalePill, `Z ${info.zoom} · ${info.scaleLabel || "--"}`);
  }

  function collectHudEls() {
    return {
      hud: document.getElementById("companionHud"),
      flightLayer: document.getElementById("flightScene"),
      restLayer: document.getElementById("restScene"),
      badge: document.getElementById("compBadge"),
      title: document.getElementById("compTitle"),
      clock: document.getElementById("compClock"),
      meta: document.getElementById("compMeta"),
      bar: document.getElementById("compProgressBar"),
      chips: document.getElementById("compAllowedChips"),
      actions: document.getElementById("compActions"),
    };
  }

  const COOLDOWN_MICRO_ACTIONS = [
    "起身接一杯温水，让双手和眼睛真正离开屏幕",
    "望向 6 米外窗景或远方 20 秒，放松睫状肌",
    "站起来慢绕双肩 10 圈、轻转颈部，释放久坐僵硬",
    "放下手机闭眼做 4 次慢深呼吸，清空刚才的信息流残留",
    "离开座位原地伸展背部 30 秒，让大脑重新充氧",
  ];

  function currentRecoveryCue() {
    const idx = Math.floor(Date.now() / 60000) % COOLDOWN_MICRO_ACTIONS.length;
    return COOLDOWN_MICRO_ACTIONS[idx];
  }

  function renderFocusHud(data, els) {
    const { flightLayer, badge, title, clock, meta, bar, chips, actions } = els;
    flightLayer.classList.remove("hidden");
    renderTransportCanvas(data);
    const trip = data.active_trip;
    const pct =
      trip && trip.total_seconds > 0
        ? Math.round((trip.elapsed_seconds / trip.total_seconds) * 100)
        : data.planned_seconds > 0
        ? Math.round((data.active_seconds / data.planned_seconds) * 100)
        : 0;

    const vt = trip?.vehicle_type || data.visual_theme || "flight";
    const modeTag = data.is_warmup ? "🌱 热身起步" : data.warmup_upgraded ? "专注中 · 心流续跑" : "专注中";
    setHtml(badge, `${LW.vehicleSvg(vt)}<span>${modeTag} · ${LW.escapeHtml(data.preset_name)}</span>`);
    setText(title, data.title);
    setText(clock, LW.fmtClock(data.remaining_seconds));
    LW.ambient?.syncWithVehicle(vt);
    LW.ambient?.autoResumeIfEnabled();
    const contWorkMin = Math.floor((data.continuous_work_seconds || 0) / 60);
    const workBreakMin = data.continuous_work_break_minutes || 45;
    const workTag = workBreakMin > 0 ? ` · 连续工作 ${contWorkMin}/${workBreakMin}m` : "";
    const goalTag = trip?.goal_title ? ` · 🎯 ${trip.goal_title}` : "";
    setText(
      meta,
      data.is_warmup
        ? `5 分钟热身起步中 · 到点不打断无缝切入 25 分钟心流${goalTag}`
        : trip
        ? `行程进度 ${pct}%（${Math.round(trip.elapsed_seconds / 60)}/${Math.round(trip.total_seconds / 60)} 分钟）${goalTag}${workTag}`
        : `本轮进度 ${pct}% · 到点自动弹出工作台${workTag}`
    );
    setWidth(bar, pct);

    const preset = data.presets.find((p) => p.id === data.preset_id);
    const apps = preset ? (LW.rules.getAppRuleType(preset) === "whitelist" ? preset.allowed_apps : ["除黑名单外全部"]) : [];
    setHtml(chips, apps.slice(0, 8).map((a) => `<span class="chip">${LW.escapeHtml(a)}</span>`).join(""));
    setHtml(
      actions,
      data.strict_mode
        ? `
          <button type="button" class="btn secondary small" data-comp-action="work_idle">暂停专注</button>
          <button type="button" class="btn ghost small" data-comp-action="emergency_pass">紧急通行</button>
        `
        : `
          <button type="button" class="btn secondary small" data-comp-action="work_idle">暂停专注</button>
          <button type="button" class="btn primary small" data-comp-action="free_rest">结束本轮</button>
        `
    );
  }

  function renderPlayHud(data, els) {
    const { flightLayer, badge, title, clock, meta, bar, chips, actions } = els;
    flightLayer.classList.remove("hidden");
    renderTransportCanvas(data);
    LW.ambient?.syncWithVehicle("rain");
    const q = data.play_quota;
    setText(badge, "娱乐模式");
    setText(title, data.title || "娱乐放松");
    setText(clock, LW.fmtClock(data.remaining_seconds));
    setText(meta, `连续娱乐累计 ${LW.fmtMinutes(q.continuous_used_seconds)} / ${LW.fmtMinutes(q.max_continuous_seconds)}，满上限才强制冷却（娱乐期间不进入 Idle）`);
    setWidth(bar, Math.round(getSmoothTripProgress(data) * 100));
    setHtml(chips, `<span class="chip warn">正在统计娱乐网站耗时</span>`);
    setHtml(
      actions,
      `
        <button type="button" class="btn secondary small" data-comp-action="free_rest">结束娱乐并自由休息</button>
        <button type="button" class="btn primary small" data-comp-action="forced_rest">强制休息（置顶）</button>
      `
    );
  }

  function renderRestHud(data, els) {
    const { restLayer, badge, title, clock, meta, bar, chips, actions } = els;
    restLayer.classList.remove("hidden");
    const q = data.play_quota;
    const rk = data.rest_kind || "free";
    const orbTitle = document.getElementById("restOrbTitle");
    const subText = document.getElementById("restSubText");
    setText(
      orbTitle,
      rk === "idle" ? "离座休息 (Idle)" : rk === "cooldown" ? "冷却休息置顶" : rk === "forced" ? "强制休息置顶" : "自由休息中"
    );
    setText(subText, rk === "idle" ? "回来后可恢复原任务" : rk === "free" ? "后台拦截 · 不置顶" : "置顶中 · 仅通讯软件可用");
    setHtml(chips, (data.config.comms_apps || []).map((a) => `<span class="chip">${LW.escapeHtml(a)}</span>`).join(""));

    if (rk === "idle") {
      setText(badge, "休息 · 离座 (Idle)");
      setText(title, "已进入离座休息 (Idle)");
      setText(clock, LW.fmtClock(data.active_seconds));
      setText(
        meta,
        q.play_locked
          ? `离开期间已暂停原计时并计入休息·Idle（同步计入冷却：还剩 ${LW.fmtClock(q.cooldown_remaining_seconds)} 或单次离座满 ${LW.fmtMinutes(q.rest_cooldown_seconds)} 解锁）`
          : "离开期间已暂停原计时并计入休息·Idle"
      );
      const pct = q.play_locked && q.rest_cooldown_seconds > 0
        ? Math.min(100, ((q.cooldown_elapsed_seconds ?? data.active_seconds) / q.rest_cooldown_seconds) * 100)
        : 0;
      setWidth(bar, pct);
      const canResumeFocus = data.paused_before_idle?.mode === "focus";
      setHtml(
        actions,
        canResumeFocus
          ? `<button type="button" class="btn primary" data-comp-action="resume_idle">恢复原专注</button>
             <button type="button" class="btn secondary" data-comp-action="drop_idle">留在自由休息</button>`
          : `<button type="button" class="btn primary" data-comp-action="drop_idle">回到自由休息驾驶舱</button>`
      );
    } else if (rk === "cooldown") {
      const cue = currentRecoveryCue();
      setText(subText, `真休息建议：${cue}`);
      setText(badge, "冷却休息（置顶）");
      setText(title, "连续娱乐冷却中 · 给大脑 5 分钟恢复");
      setText(clock, LW.fmtClock(q.cooldown_remaining_seconds));
      setText(meta, `💡 ${cue}｜满 ${LW.fmtMinutes(q.rest_cooldown_seconds)} 后自动解锁（离座 Idle 同样计入冷却）`);
      const elapsedCd = q.cooldown_elapsed_seconds ?? data.active_seconds;
      const pct = q.rest_cooldown_seconds > 0 ? Math.min(100, (elapsedCd / q.rest_cooldown_seconds) * 100) : 0;
      setWidth(bar, pct);
      const emBtn = data.strict_mode ? `<button type="button" class="btn ghost" data-comp-action="emergency_pass">紧急通行</button>` : "";
      setHtml(actions, `<button type="button" class="btn primary" data-comp-action="go_dashboard">前往驾驶舱开启专注</button>${emBtn}`);
    } else if (rk === "forced") {
      const cue = currentRecoveryCue();
      setText(subText, `真休息建议：${cue}`);
      setText(badge, "强制休息（置顶）");
      setText(title, "主动休息置顶中");
      setText(clock, LW.fmtClock(data.active_seconds));
      setText(meta, `💡 ${cue}｜仅可用通讯软件，点击下方可取消置顶回到驾驶舱`);
      setWidth(bar, 0);
      setHtml(actions, `<button type="button" class="btn primary" data-comp-action="free_rest">取消置顶（回驾驶舱）</button>`);
    } else {
      const canResumeFocus = data.paused_before_idle?.mode === "focus";
      if (canResumeFocus) {
        const prevTitle = data.paused_before_idle.title || "原专注";
        setText(orbTitle, "欢迎回来");
        setText(subText, "离座前有未完成的专注，可一键恢复");
        setText(badge, "离座返回 · 可恢复专注");
        setText(title, `要继续专注「${prevTitle}」吗？`);
        setText(clock, LW.fmtClock(data.active_seconds));
        setText(meta, "刚才的离座时间已归入休息·Idle，原专注剩余时长与航旅进度均已保留");
        setWidth(bar, 0);
        setHtml(
          actions,
          `<button type="button" class="btn primary" data-comp-action="resume_idle">恢复原专注</button>
           <button type="button" class="btn secondary" data-comp-action="drop_idle">留在自由休息</button>`
        );
      } else {
        setText(badge, "自由休息中");
        setText(title, "自由休息中（未分配任务）");
        setText(clock, LW.fmtClock(data.active_seconds));
        setText(meta, "后台照常拦截非通讯软件，随时可回驾驶舱申请专注或娱乐");
        setWidth(bar, 0);
        setHtml(actions, `<button type="button" class="btn primary" data-comp-action="go_dashboard">进入驾驶舱申请专注 / 娱乐</button>`);
      }
    }
  }

  function renderCompanion(data) {
    const mode = data.mode;
    const els = collectHudEls();
    const isDocked = mode === "focus" || mode === "play";

    els.flightLayer.classList.add("hidden");
    els.restLayer.classList.add("hidden");
    document.getElementById("companionStage")?.classList.toggle("is-docked", isDocked);
    els.hud.classList.toggle("docked", isDocked);
    els.hud.classList.toggle("centered", !isDocked);

    if (mode === "focus") renderFocusHud(data, els);
    else if (mode === "play") renderPlayHud(data, els);
    else renderRestHud(data, els);

    if (isDocked) {
      ensureHudObserver(els.hud);
      requestAnimationFrame(() => updateHudClearance(els.hud));
    }
  }

  function bindMapInteractions(actionsHandler) {
    const canvas = document.getElementById("flightCanvas");
    if (!canvas) return;
    let dragging = false, lastX = 0, lastY = 0;

    canvas.addEventListener("mousedown", (e) => {
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
    });
    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      window.panMapBy?.(dx, dy);
      if (state.data) renderTransportCanvas(state.data);
    });
    window.addEventListener("mouseup", () => {
      dragging = false;
    });
    canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        window.zoomMapAt?.(e.deltaY < 0 ? 0.35 : -0.35, canvas, e.offsetX, e.offsetY);
        if (state.data) renderTransportCanvas(state.data);
      },
      { passive: false }
    );
    canvas.addEventListener("dblclick", () => {
      window.setMapCameraMode?.("follow");
      if (state.data) renderTransportCanvas(state.data);
    });

    const redrawIfActive = () => state.data && renderTransportCanvas(state.data);
    document.getElementById("btnMapZoomIn")?.addEventListener("click", () => { window.zoomMapAt?.(0.7, canvas); redrawIfActive(); });
    document.getElementById("btnMapZoomOut")?.addEventListener("click", () => { window.zoomMapAt?.(-0.7, canvas); redrawIfActive(); });
    document.getElementById("btnMapFollow")?.addEventListener("click", () => { window.setMapCameraMode?.("follow"); redrawIfActive(); });
    document.getElementById("btnMapFit")?.addEventListener("click", () => { window.setMapCameraMode?.("fit"); redrawIfActive(); });
    document.getElementById("btnMapTiles")?.addEventListener("click", () => {
      const on = window.toggleMapTiles?.();
      LW.showToast(on ? "已开启在线高清瓦片" : "已切换为高对比离线矢量底图", "info");
      redrawIfActive();
    });

    document.querySelectorAll("#mapStyleBar .map-style-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const style = btn.dataset.mapstyle;
        window.setMapTileStyle?.(style);
        const names = {
          amap_vec: "标准路网地图（境内外自动适配）",
          amap_sat: "高清卫星实景 + 国界路网标注",
        };
        LW.showToast(`已切换：${names[style] || style}`, "info");
        redrawIfActive();
      });
    });

    document.getElementById("compActions")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-comp-action]");
      if (btn && actionsHandler) actionsHandler(btn.dataset.compAction);
    });

    window.setMapTileCallback?.(() => {
      if (state.data && state.selectedTab === "companion") renderTransportCanvas(state.data);
    });
  }

  LW.companion = { renderTransportCanvas, renderCompanion, bindMapInteractions };
})();
