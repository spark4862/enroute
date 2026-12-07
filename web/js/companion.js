// web/js/companion.js —— 陪伴视图 HUD 渲染、实时地图平移/缩放/底图风格交互

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;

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
      dot.style.background = colorVar;
      dot.style.boxShadow = `0 0 8px ${colorVar}`;
    }

    const labelEl = document.getElementById("flightRouteLabel");
    if (labelEl) {
      if (data?.mode === "play") labelEl.textContent = `娱乐巡航 · ${data.title || "娱乐放松"}`;
      else labelEl.textContent = trip ? `${LW.VEHICLE_LABELS?.[vt] || ""} · ${trip.title}` : "人生航旅工作台";
    }

    const telEl = document.getElementById("flightTelemetryText");
    if (telEl && info) {
      if (vt === "flight") telEl.textContent = `ALT ${info.altM.toLocaleString()}m · ${info.speedKmh} km/h · 已飞 ${info.doneKm} / ${info.totalKm} km`;
      else if (vt === "hsr") telEl.textContent = `${info.speedKmh} km/h · 下一站 ${info.nextStop} · ${info.doneKm} / ${info.totalKm} km`;
      else telEl.textContent = `高速 ${info.speedKmh} km/h · 已行驶 ${info.doneKm} / ${info.totalKm} km`;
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
    if (scalePill && info) scalePill.textContent = `Z ${info.zoom} · ${info.scaleLabel || "--"}`;
  }

  function renderCompanion(data) {
    const mode = data.mode;
    const hud = document.getElementById("companionHud");
    const flightLayer = document.getElementById("flightScene");
    const restLayer = document.getElementById("restScene");
    const badge = document.getElementById("compBadge");
    const title = document.getElementById("compTitle");
    const clock = document.getElementById("compClock");
    const meta = document.getElementById("compMeta");
    const bar = document.getElementById("compProgressBar");
    const chips = document.getElementById("compAllowedChips");
    const actions = document.getElementById("compActions");

    flightLayer.classList.add("hidden");
    restLayer.classList.add("hidden");

    const isDocked = mode === "focus" || mode === "play";
    document.getElementById("companionStage")?.classList.toggle("is-docked", isDocked);
    hud.classList.toggle("docked", isDocked);
    hud.classList.toggle("centered", !isDocked);

    if (mode === "focus") {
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
      badge.innerHTML = `${LW.vehicleSvg(vt)}<span>专注中 · ${LW.escapeHtml(data.preset_name)}</span>`;
      title.textContent = data.title;
      clock.textContent = LW.fmtClock(data.remaining_seconds);
      LW.ambient?.syncWithVehicle(vt);
      const contWorkMin = Math.floor((data.continuous_work_seconds || 0) / 60);
      const workBreakMin = data.continuous_work_break_minutes || 45;
      const workTag = workBreakMin > 0 ? ` · 连续工作 ${contWorkMin}/${workBreakMin}m` : "";
      meta.textContent = trip
        ? `行程进度 ${pct}%（${Math.round(trip.elapsed_seconds / 60)}/${Math.round(trip.total_seconds / 60)} 分钟）${workTag}`
        : `本轮进度 ${pct}% · 到点自动弹出工作台${workTag}`;
      bar.style.width = `${Math.min(100, pct)}%`;

      const preset = data.presets.find((p) => p.id === data.preset_id);
      const apps = preset ? (LW.rules.getAppRuleType(preset) === "whitelist" ? preset.allowed_apps : ["除黑名单外全部"]) : [];
      chips.innerHTML = apps.slice(0, 8).map((a) => `<span class="chip">${LW.escapeHtml(a)}</span>`).join("");
      actions.innerHTML = data.strict_mode
        ? `
          <button type="button" class="btn secondary small" data-comp-action="work_idle">暂歇 (Idle)</button>
          <button type="button" class="btn ghost small" data-comp-action="emergency_pass">紧急通行</button>
        `
        : `
          <button type="button" class="btn secondary small" data-comp-action="work_idle">暂歇 (Idle)</button>
          <button type="button" class="btn primary small" data-comp-action="free_rest">结束本轮</button>
          <button type="button" class="btn ghost small" data-comp-action="forced_rest">强制休息</button>
        `;
    } else if (mode === "play") {
      flightLayer.classList.remove("hidden");
      renderTransportCanvas(data);
      LW.ambient?.syncWithVehicle("rain");
      const q = data.play_quota;
      badge.textContent = "娱乐模式";
      title.textContent = data.title || "娱乐放松";
      clock.textContent = LW.fmtClock(data.remaining_seconds);
      meta.textContent = `连续娱乐累计 ${LW.fmtMinutes(q.continuous_used_seconds)} / ${LW.fmtMinutes(q.max_continuous_seconds)}，满上限才强制冷却（娱乐期间不进入 Idle）`;
      bar.style.width = `${Math.round(getSmoothTripProgress(data) * 100)}%`;
      chips.innerHTML = `<span class="chip warn">正在统计娱乐网站耗时</span>`;
      actions.innerHTML = `
        <button type="button" class="btn secondary small" data-comp-action="free_rest">结束娱乐并自由休息</button>
        <button type="button" class="btn primary small" data-comp-action="forced_rest">强制休息（置顶）</button>
      `;
    } else {
      restLayer.classList.remove("hidden");
      const q = data.play_quota;
      const rk = data.rest_kind || "free";
      const orbTitle = document.getElementById("restOrbTitle");
      const subText = document.getElementById("restSubText");
      if (orbTitle) {
        orbTitle.textContent =
          rk === "idle" ? "离座休息 (Idle)" : rk === "cooldown" ? "冷却休息置顶" : rk === "forced" ? "强制休息置顶" : "自由休息中";
      }
      if (subText) {
        subText.textContent = rk === "idle" ? "回来后可恢复原任务" : rk === "free" ? "后台拦截 · 不置顶" : "置顶中 · 仅通讯软件可用";
      }
      chips.innerHTML = (data.config.comms_apps || []).map((a) => `<span class="chip">${LW.escapeHtml(a)}</span>`).join("");

      if (rk === "idle") {
        badge.textContent = "休息 · 离座 (Idle)";
        title.textContent = "已进入离座休息 (Idle)";
        clock.textContent = LW.fmtClock(data.active_seconds);
        meta.textContent = q.play_locked
          ? `离开期间已暂停原计时并计入休息·Idle（同步计入冷却：还剩 ${LW.fmtClock(q.cooldown_remaining_seconds)} 或单次离座满 ${LW.fmtMinutes(q.rest_cooldown_seconds)} 解锁）`
          : "离开期间已暂停原计时并计入休息·Idle";
        const pct = q.play_locked && q.rest_cooldown_seconds > 0
          ? Math.min(100, ((q.cooldown_elapsed_seconds ?? data.active_seconds) / q.rest_cooldown_seconds) * 100)
          : 0;
        bar.style.width = `${pct}%`;
        const canResumeFocus = data.paused_before_idle?.mode === "focus";
        actions.innerHTML = canResumeFocus
          ? `<button type="button" class="btn primary" data-comp-action="resume_idle">恢复原专注</button>
             <button type="button" class="btn secondary" data-comp-action="drop_idle">留在自由休息</button>`
          : `<button type="button" class="btn primary" data-comp-action="drop_idle">回到自由休息驾驶舱</button>`;
      } else if (rk === "cooldown") {
        badge.textContent = "冷却休息（置顶）";
        title.textContent = "连续娱乐冷却中 · 工作台已置顶";
        clock.textContent = LW.fmtClock(q.cooldown_remaining_seconds);
        meta.textContent = `仅可用通讯软件，满 ${LW.fmtMinutes(q.rest_cooldown_seconds)} 后自动退回自由休息并解锁娱乐（中途进 Idle 会保留冷却进度）`;
        const elapsedCd = q.cooldown_elapsed_seconds ?? data.active_seconds;
        const pct = q.rest_cooldown_seconds > 0 ? Math.min(100, (elapsedCd / q.rest_cooldown_seconds) * 100) : 0;
        bar.style.width = `${pct}%`;
        const emBtn = data.strict_mode ? `<button type="button" class="btn ghost" data-comp-action="emergency_pass">紧急通行</button>` : "";
        actions.innerHTML = `<button type="button" class="btn primary" data-comp-action="go_dashboard">前往驾驶舱开启专注</button>${emBtn}`;
      } else if (rk === "forced") {
        badge.textContent = "强制休息（置顶）";
        title.textContent = "主动休息置顶中";
        clock.textContent = LW.fmtClock(data.active_seconds);
        meta.textContent = "仅可用通讯软件，点击下方可取消置顶并回到驾驶舱";
        bar.style.width = "0%";
        actions.innerHTML = `<button type="button" class="btn primary" data-comp-action="free_rest">取消置顶（回驾驶舱）</button>`;
      } else {
        badge.textContent = "自由休息中";
        title.textContent = "自由休息中（未分配任务）";
        clock.textContent = LW.fmtClock(data.active_seconds);
        meta.textContent = "后台照常拦截非通讯软件，随时可回驾驶舱申请专注或娱乐";
        bar.style.width = "0%";
        actions.innerHTML = `<button type="button" class="btn primary" data-comp-action="go_dashboard">进入驾驶舱申请专注 / 娱乐</button>`;
      }
    }

    if (isDocked) {
      requestAnimationFrame(() => {
        const h = hud.offsetHeight || 152;
        document.getElementById("companionStage")?.style.setProperty("--hud-clearance", `${h + 32}px`);
      });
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
          amap_vec: "标准中文高清地图（自动对齐坐标）",
          amap_sat: "高清卫星实景 + 路网标注",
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
