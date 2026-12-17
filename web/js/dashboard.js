// web/js/dashboard.js —— 驾驶舱指标、护照里程、在途接力、任务列表、娱乐分析与周账本导出

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;
  let atlasRegion = "all";
  let isDraggingTask = false;
  let draggingTaskId = null;

  function renderHubAtlas(data) {
    const atlas = data.hub_atlas;
    const grid = document.getElementById("hubAtlasGrid");
    const chip = document.getElementById("atlasProgressChip");
    if (!atlas || !grid) return;
    if (chip) {
      chip.textContent = `中国 ${atlas.china_unlocked}/${atlas.china_total} · 全球 ${atlas.global_unlocked}/${atlas.global_total}`;
    }
    const items =
      atlasRegion === "china"
        ? atlas.china || []
        : atlasRegion === "global"
        ? atlas.global || []
        : [...(atlas.china || []), ...(atlas.global || [])];
    grid.innerHTML = items
      .map((h) => {
        const suffix = h.visited ? ` · ${h.visits}次` : "";
        return `<span class="hub-pill ${h.visited ? "lit" : ""}" title="${LW.escapeHtml(h.sub)}"><span class="hub-dot" aria-hidden="true"></span><span>${LW.escapeHtml(h.name)}${suffix}</span></span>`;
      })
      .join("");
  }

  function renderPassport(data) {
    const ts = data.transport_stats?.by_vehicle || {};
    const fl = ts.flight || { trips: 0, total_km: 0, total_seconds: 0 };
    const hs = ts.hsr || { trips: 0, total_km: 0, total_seconds: 0 };
    const hw = ts.highway || { trips: 0, total_km: 0, total_seconds: 0 };
    document.getElementById("passFlightTrips").textContent = `${fl.trips} 班次`;
    document.getElementById("passFlightKm").textContent = `${fl.total_km} km`;
    document.getElementById("passFlightTime").textContent = `累计飞行 ${LW.fmtMinutes(fl.total_seconds)}`;
    document.getElementById("passHsrTrips").textContent = `${hs.trips} 车次`;
    document.getElementById("passHsrKm").textContent = `${hs.total_km} km`;
    document.getElementById("passHsrTime").textContent = `累计行驶 ${LW.fmtMinutes(hs.total_seconds)}`;
    document.getElementById("passHighwayTrips").textContent = `${hw.trips} 趟`;
    document.getElementById("passHighwayKm").textContent = `${hw.total_km} km`;
    document.getElementById("passHighwayTime").textContent = `累计驾驶 ${LW.fmtMinutes(hw.total_seconds)}`;

    const relayStrip = document.getElementById("activeTripStrip");
    if (data.active_trip && data.mode !== "focus") {
      const tr = data.active_trip;
      const pct = Math.min(100, Math.round((tr.elapsed_seconds / Math.max(1, tr.total_seconds)) * 100));
      const doneKm = Math.round(tr.total_km * (tr.elapsed_seconds / Math.max(1, tr.total_seconds)) * 10) / 10;
      const goalTag = tr.goal_title ? ` · 🎯 ${tr.goal_title}` : "";
      const stopCnt = Array.isArray(tr.stop_logs) ? tr.stop_logs.length : 0;
      const stopTag = stopCnt > 0 ? ` · 已记 ${stopCnt} 条经停成果` : "";
      relayStrip.classList.remove("hidden");
      document.getElementById("relayTitle").textContent = `在途未完旅途 · ${tr.title}${goalTag}`;
      document.getElementById("relayMeta").textContent =
        `已前进 ${LW.fmtMinutes(tr.elapsed_seconds)} / ${LW.fmtMinutes(tr.total_seconds)}（${pct}% · ${doneKm}/${tr.total_km} km${stopTag}），抵达终点后计入护照`;
      const goalBtn = document.getElementById("btnEditTripGoal");
      if (goalBtn) goalBtn.textContent = tr.goal_title ? "修改目标" : "绑定项目目标";
    } else {
      relayStrip.classList.add("hidden");
    }
  }

  function renderTasks(data) {
    if (isDraggingTask) return;
    const list = document.getElementById("taskList");
    const tasks = data.tasks || [];
    document.getElementById("taskCountChip").textContent = `${tasks.filter((t) => t.status === "todo").length} 项待办`;
    if (!tasks.length) {
      list.innerHTML = `<li class="muted">暂无待办任务，可以在上方添加一个任务。</li>`;
      return;
    }
    list.innerHTML = tasks
      .map((t) => {
        const done = t.status === "done";
        const preset = data.presets.find((p) => p.id === t.preset_id);
        return `
          <li class="task-item ${done ? "done" : ""}" data-task-id="${t.id}" data-task-status="${t.status}" draggable="true">
            <div class="task-left">
              <span class="task-drag-handle" title="拖动调整顺序" aria-hidden="true">⋮⋮</span>
              <input type="checkbox" ${done ? "checked" : ""} data-task-action="toggle" data-next-done="${!done}" />
              <div>
                <div class="task-title">${LW.escapeHtml(t.title)}</div>
                <div class="task-meta">${preset ? preset.name : t.preset_id} · 已专注 ${Math.round(t.completed_minutes)}m / 预计 ${t.estimated_minutes}m</div>
              </div>
            </div>
            <div class="task-actions">
              ${done ? "" : `<button type="button" class="btn secondary small" data-task-action="focus">去专注</button>`}
              <button type="button" class="btn danger-ghost small" data-task-action="delete">删</button>
            </div>
          </li>
        `;
      })
      .join("");
  }

  function renderRecentBlocks(data) {
    const wrap = document.getElementById("recentBlockList");
    const chip = document.getElementById("recentBlockCountChip");
    if (!wrap) return;
    const blocks = data.recent_blocks || [];
    if (chip) chip.textContent = `${blocks.length} 条`;
    if (!blocks.length) {
      wrap.innerHTML = `<div class="muted">暂无拦截记录（当桌面弹窗、软件或网页被拦截时，这里会立即记下名称、动作与原因）。</div>`;
      return;
    }
    const actionMap = { hide: "已隐藏", force_quit: "已强退", redirect: "已拦截跳转" };
    const sourceMap = { host: "macOS宿主", extension: "浏览器扩展", safari: "Safari" };
    const canQuickAllow = data.mode === "focus" && !data.strict_locked_now;
    wrap.innerHTML = blocks
      .slice(0, 12)
      .map((b) => {
        const tStr = b.ts ? new Date(b.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "--:--";
        const kindLabel = b.kind === "website" ? "网页" : "应用/弹窗";
        const actLabel = actionMap[b.action] || "已拦截";
        const srcLabel = sourceMap[b.source] || b.source || "";
        const bundleTag = b.bundle_id ? ` · ${b.bundle_id}` : "";
        const allowBtn = canQuickAllow
          ? `<button type="button" class="btn secondary small" data-block-allow-kind="${LW.escapeHtml(b.kind)}" data-block-allow-target="${LW.escapeHtml(b.target)}">放行到当前预设</button>`
          : "";
        return `
          <div class="block-log-row">
            <span class="block-log-time">${tStr}</span>
            <span class="chip warn">${kindLabel}</span>
            <div class="block-log-main">
              <strong>${LW.escapeHtml(b.target)}</strong>
              <span class="block-log-meta">${LW.escapeHtml(actLabel)} · ${LW.escapeHtml(b.reason)}${srcLabel ? ` · ${LW.escapeHtml(srcLabel)}` : ""}${LW.escapeHtml(bundleTag)}</span>
            </div>
            <div>${allowBtn}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderDomainStats(data) {
    const wrap = document.getElementById("entDomainList");
    const rows = data.entertainment_domains || [];
    if (!rows.length) {
      wrap.innerHTML = `<div class="muted">今日暂无娱乐网站访问记录（干得漂亮）。</div>`;
      return;
    }
    const maxSec = Math.max(60, ...rows.map((r) => r.seconds));
    wrap.innerHTML = rows
      .slice(0, 8)
      .map((r) => {
        const pct = Math.min(100, (r.seconds / maxSec) * 100);
        const hitStr = r.blocked_hits > 0 ? ` · 拦截 ${r.blocked_hits} 次` : "";
        return `
          <div class="domain-row">
            <div class="domain-head"><span>${LW.escapeHtml(r.domain)}</span><span class="muted">${LW.fmtMinutes(r.seconds)}${hitStr}</span></div>
            <div class="domain-bar-bg"><div class="domain-bar-fill" style="width:${pct}%"></div></div>
          </div>
        `;
      })
      .join("");
  }

  function renderSessions(data) {
    const ul = document.getElementById("sessionList");
    const trips = (data.transport_stats?.recent_completed || []).slice(0, 4).map((tr) => {
      const goalTag = tr.goal_title ? ` · 🎯 ${LW.escapeHtml(tr.goal_title)}` : "";
      const stops = Array.isArray(tr.stop_logs) ? tr.stop_logs : [];
      const stopTag = stops.length ? ` · ${stops.length} 条经停成果` : "";
      return `
      <li class="session-item">
        <span style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">${LW.vehicleSvg(tr.vehicle_type)}<strong>抵达</strong> · ${LW.escapeHtml(tr.title)}${goalTag}${stopTag}</span>
        <span class="muted">${tr.total_km} km · ${LW.fmtMinutes(tr.total_seconds)}</span>
      </li>
    `;
    });
    const sess = (data.sessions || [])
      .filter((s) => s.active_seconds >= 5 || s.status === "active")
      .slice(0, 6)
      .map((s) => {
        const label = s.mode === "rest" && s.substate ? LW.formatRestLabel(s.substate) : LW.MODE_LABELS[s.mode] || s.mode;
        const refl = s.reflection ? ` · 打卡 ${LW.escapeHtml(s.reflection)}` : "";
        return `
        <li class="session-item">
          <span><strong>${label}</strong> · ${LW.escapeHtml(s.title || "")}${refl}</span>
          <span class="muted">${LW.fmtMinutes(s.active_seconds)}</span>
        </li>
      `;
      });
    ul.innerHTML = trips.length || sess.length ? [...trips, ...sess].join("") : `<li class="muted">暂无班次与会话记录</li>`;
  }

  function renderDashboard(data, renderAllFn) {
    const q = data.play_quota;
    const sum = data.summary;
    const dg = data.daily_goal || {};
    const goalPct = Math.max(0, Math.min(100, Number(dg.pct) || 0));
    const goalMin = Math.round((dg.goal_seconds || 14400) / 60);
    document.getElementById("kpiFocus").textContent = `${LW.fmtMinutes(sum.focus_seconds)} / ${Math.round(goalMin / 60)}h`;
    document.getElementById("kpiFocusMeta").textContent = `有效门槛 ${q.min_effective_focus_minutes ?? 10}m（已达标 ${LW.fmtMinutes(q.effective_focus_seconds ?? sum.focus_seconds)}）｜已赚 ${LW.fmtMinutes(q.earned_seconds)}`;
    const streakEl = document.getElementById("kpiGoalStreak");
    if (streakEl) streakEl.textContent = `连续 ${dg.streak_days || 0} 天`;
    const ringEl = document.getElementById("kpiGoalRing");
    if (ringEl) ringEl.style.strokeDashoffset = String((113.1 * (1 - goalPct / 100)).toFixed(1));
    const pctText = document.getElementById("kpiGoalPct");
    if (pctText) pctText.textContent = `${goalPct}%`;
    document.getElementById("kpiTasks").textContent = `${sum.remaining_tasks_count} 项`;
    document.getElementById("kpiTasksMeta").textContent = `预计还需 ${sum.remaining_tasks_minutes}m`;
    document.getElementById("kpiPlay").textContent = `${LW.fmtMinutes(q.used_seconds)} / ${LW.fmtMinutes(q.remaining_seconds)}`;
    document.getElementById("kpiPlayMeta").textContent = `保底 ${LW.fmtMinutes(q.base_seconds)} + 赚取 ${LW.fmtMinutes(q.earned_seconds)}`;
    document.getElementById("kpiIdle").textContent = LW.fmtMinutes(sum.rest_seconds);
    document.getElementById("kpiIdleMeta").textContent = `含离座 Idle ${LW.fmtMinutes(sum.idle_seconds)}`;

    renderPassport(data);
    renderHubAtlas(data);

    const extBadge = document.getElementById("extBadge");
    extBadge.textContent = data.extension_connected ? "浏览器扩展已连接 · 实时拦截" : "未检测到浏览器扩展（Safari 照常受控）";
    extBadge.classList.toggle("connected", Boolean(data.extension_connected));
    document.getElementById("standbyStrip").classList.toggle("hidden", data.mode === "focus" || data.mode === "play");

    const idleResumeStrip = document.getElementById("idleResumeStrip");
    if (idleResumeStrip) {
      const pausedFocus = data.mode === "rest" && data.paused_before_idle?.mode === "focus" ? data.paused_before_idle : null;
      idleResumeStrip.classList.toggle("hidden", !pausedFocus);
      if (pausedFocus) {
        const remSec = pausedFocus.planned_seconds > 0
          ? Math.max(60, Math.round(pausedFocus.planned_seconds - (pausedFocus.active_seconds || 0)))
          : 0;
        document.getElementById("idleResumeTitle").textContent = `离座暂停了专注 · ${pausedFocus.title || "原专注"}`;
        document.getElementById("idleResumeMeta").textContent =
          remSec > 0
            ? `原专注剩余约 ${LW.fmtMinutes(remSec)}，航程进度已安全保留，可随时一键恢复。`
            : "原专注进度与航程已安全保留，可随时一键恢复。";
      }
    }

    const capMin = Math.floor(q.max_requestable_seconds / 60);
    document.getElementById("playCapChip").textContent = q.play_locked ? `冷却中 ${LW.fmtClock(q.cooldown_remaining_seconds)}` : `本次最多可申 ${capMin}m`;
    const ratio = q.total_seconds > 0 ? Math.min(100, (q.remaining_seconds / q.total_seconds) * 100) : 0;
    document.getElementById("playQuotaBar").style.width = `${ratio}%`;
    document.getElementById("playQuotaDetail").textContent = q.play_locked
      ? q.play_lock_reason
      : `今日剩余 ${LW.fmtMinutes(q.remaining_seconds)} ｜ 本轮连续 ${LW.fmtMinutes(q.continuous_used_seconds)} / ${LW.fmtMinutes(q.max_continuous_seconds)}（仅累计满上限才冷却）`;
    document.getElementById("btnStartPlay").disabled =
      q.play_locked || capMin < 1 || data.mode === "play" || Boolean(data.strict_locked_now);

    renderTasks(data);
    renderDomainStats(data);
    renderSessions(data);
    renderRecentBlocks(data);
    LW.dashboard._renderAll = renderAllFn;
  }

  function bindDashboard(renderAllFn) {
    LW.dashboard._renderAll = renderAllFn;
    LW.bindSegGroup("#atlasRegionSelector", "atlas", (val) => {
      atlasRegion = val || "all";
      if (state.data) renderHubAtlas(state.data);
    });

    document.getElementById("newTaskForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const titleEl = document.getElementById("newTaskTitle");
      if (!titleEl.value.trim()) return;
      const res = await LW.api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({
          title: titleEl.value.trim(),
          preset_id: document.getElementById("newTaskPreset").value,
          estimated_minutes: Number(document.getElementById("newTaskEst").value),
        }),
      });
      titleEl.value = "";
      renderAllFn(res.status);
    });

    const taskList = document.getElementById("taskList");
    taskList?.addEventListener("change", async (e) => {
      const box = e.target.closest('[data-task-action="toggle"]');
      const row = e.target.closest("[data-task-id]");
      if (!box || !row) return;
      const res = await LW.api(`/api/tasks/${row.dataset.taskId}`, {
        method: "POST",
        body: JSON.stringify({ status: box.checked ? "done" : "todo" }),
      });
      renderAllFn(res.status);
    });

    taskList?.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-task-action]");
      const row = e.target.closest("[data-task-id]");
      if (!btn || !row) return;
      const tid = Number(row.dataset.taskId);
      const act = btn.dataset.taskAction;
      if (act === "delete") {
        const res = await LW.api(`/api/tasks/${tid}`, { method: "DELETE" });
        renderAllFn(res.status);
      } else if (act === "focus") {
        const t = (state.data?.tasks || []).find((x) => x.id === tid);
        if (!t) return;
        state.selectedTaskId = t.id;
        document.getElementById("focusTitleInput").value = t.title;
        document.getElementById("focusPresetSelect").value = t.preset_id;
        const keptMins = state.userPickedFocusMinutes
          ? Number(document.getElementById("focusMinutesInput").value) || t.estimated_minutes
          : LW.setFocusMinutes(t.estimated_minutes);
        LW.rules.renderFocusPresetOptions(state.data);
        LW.trips.updateTripPreviewUI();
        if (state.vehicleType === "highway" && state.highwayMode === "cruise") LW.trips.scheduleHighwayPreview();
        LW.trips.scheduleRecommendations(keptMins);
        document.getElementById("focusTitleInput").focus();
        LW.showToast(
          state.userPickedFocusMinutes
            ? `已选中任务「${t.title}」（已保留你选好的 ${keptMins} 分钟时长）`
            : `已选中任务「${t.title}」，已为你推荐最匹配班次`,
          "info"
        );
      }
    });

    // 任务拖拽排序
    const clearDragMarkers = () => {
      taskList?.querySelectorAll(".task-item").forEach((el) => {
        el.classList.remove("dragging", "drag-over-top", "drag-over-bottom");
      });
    };

    taskList?.addEventListener("dragstart", (e) => {
      const row = e.target.closest(".task-item[data-task-id]");
      if (!row) return;
      isDraggingTask = true;
      draggingTaskId = Number(row.dataset.taskId);
      row.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(draggingTaskId));
    });

    taskList?.addEventListener("dragover", (e) => {
      if (!isDraggingTask) return;
      const row = e.target.closest(".task-item[data-task-id]");
      if (!row || Number(row.dataset.taskId) === draggingTaskId) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      taskList.querySelectorAll(".task-item").forEach((el) => el.classList.remove("drag-over-top", "drag-over-bottom"));
      const rect = row.getBoundingClientRect();
      const before = e.clientY < rect.top + rect.height / 2;
      row.classList.add(before ? "drag-over-top" : "drag-over-bottom");
    });

    taskList?.addEventListener("drop", async (e) => {
      if (!isDraggingTask) return;
      e.preventDefault();
      const targetRow = e.target.closest(".task-item[data-task-id]");
      const draggedRow = taskList.querySelector(`.task-item[data-task-id="${draggingTaskId}"]`);
      if (targetRow && draggedRow && targetRow !== draggedRow) {
        const rect = targetRow.getBoundingClientRect();
        const before = e.clientY < rect.top + rect.height / 2;
        taskList.insertBefore(draggedRow, before ? targetRow : targetRow.nextSibling);
        const orderedIds = Array.from(taskList.querySelectorAll(".task-item[data-task-id]")).map((el) => Number(el.dataset.taskId));
        clearDragMarkers();
        isDraggingTask = false;
        draggingTaskId = null;
        try {
          const res = await LW.api("/api/tasks/reorder", {
            method: "POST",
            body: JSON.stringify({ task_ids: orderedIds }),
          });
          renderAllFn(res.status);
        } catch (err) {
          LW.showToast(err.message || "保存排序失败");
        }
        return;
      }
      clearDragMarkers();
      isDraggingTask = false;
      draggingTaskId = null;
    });

    taskList?.addEventListener("dragend", () => {
      clearDragMarkers();
      isDraggingTask = false;
      draggingTaskId = null;
    });

    // 近期拦截日志：一键查看全部 / 一键加入当前专注预设白名单
    document.getElementById("btnViewAllBlocks")?.addEventListener("click", () => {
      const kindSel = document.getElementById("histLogKind");
      if (kindSel) kindSel.value = "blocks";
      LW.switchTab("history");
    });

    document.getElementById("recentBlockList")?.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-block-allow-target]");
      if (!btn) return;
      const kind = btn.dataset.blockAllowKind;
      const target = btn.dataset.blockAllowTarget;
      btn.disabled = true;
      try {
        const endpoint = kind === "website" ? "/api/whitelist/domain" : "/api/whitelist/app";
        const body = kind === "website" ? { domain: target } : { app_name: target };
        const res = await LW.api(endpoint, { method: "POST", body: JSON.stringify(body) });
        LW.notifyNative({ type: "refreshPolicy" });
        renderAllFn(res.status);
        LW.showToast(res.message, "info");
      } catch (err) {
        LW.showToast(err.message);
        btn.disabled = false;
      }
    });

    document.getElementById("btnEditTripGoal")?.addEventListener("click", () => {
      const tr = state.data?.active_trip;
      if (!tr) return;
      LW.showModal({
        badge: "航旅项目目标",
        title: `为【${tr.title}】绑定现实目标`,
        bodyHtml: `
          <p style="margin:0 0 8px;">绑定后，本趟行程每轮专注的一句话成果打卡都会沉淀为经停站日志。</p>
          <input type="text" class="reflection-box" id="modalTripGoalInput" value="${LW.escapeHtml(tr.goal_title || "")}" placeholder="例如：完成毕业论文第三章 / 上线支付模块 v2" maxlength="120" />
        `,
        actions: [
          { label: "取消", className: "btn secondary" },
          {
            label: "保存项目目标",
            className: "btn primary",
            onClick: async () => {
              const val = document.getElementById("modalTripGoalInput")?.value?.trim() || "";
              try {
                const res = await LW.api("/api/transport/goal", {
                  method: "POST",
                  body: JSON.stringify({ goal_title: val }),
                });
                renderAllFn(res.status);
                LW.showToast(res.message, "info");
              } catch (err) {
                LW.showToast(err.message);
              }
            },
          },
        ],
      });
    });

    document.getElementById("btnUseRelay")?.addEventListener("click", () => {
      const tr = state.data?.active_trip;
      if (!tr) return;
      state.relayMode = "continue";
      document.querySelectorAll("#relayModeSelector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.relay === "continue"));
      const remMin = Math.max(1, Math.ceil((tr.total_seconds - tr.elapsed_seconds) / 60));
      LW.setFocusMinutes(Math.min(60, remMin));
      LW.trips.updateTripPreviewUI();
      document.getElementById("focusTitleInput").focus();
    });

    document.getElementById("btnAbandonRelay")?.addEventListener("click", () => {
      const tr = state.data?.active_trip;
      if (!tr) return;
      LW.showModal({
        badge: "在途作废警告",
        title: "确认放弃当前在途行程？",
        bodyText: `行程【${tr.title}】尚未抵达终点，放弃后已推进里程将清零且不计入护照。`,
        actions: [
          { label: "继续保留", className: "btn secondary" },
          {
            label: "确认放弃并清零",
            className: "btn rose",
            onClick: async () => {
              try {
                const res = await LW.api("/api/transport/abandon", { method: "POST", body: "{}" });
                state.relayMode = "new";
                renderAllFn(res.status);
                LW.showToast(res.message, "info");
              } catch (err) {
                LW.showToast(err.message);
              }
            },
          },
        ],
      });
    });

    document.getElementById("btnWeeklyReport")?.addEventListener("click", async () => {
      try {
        const res = await LW.api("/api/reports/weekly");
        state.lastExportedMarkdown = res.markdown || "";
        LW.showModal({
          badge: "本周旅途账本",
          title: `${res.ledger.week_start} ~ ${res.ledger.week_end}`,
          bodyHtml: `<pre class="report-preview">${LW.escapeHtml(res.markdown)}</pre>`,
          actions: [
            { label: "关闭", className: "btn secondary" },
            {
              label: "复制 Markdown",
              className: "btn secondary",
              close: false,
              onClick: async () => {
                try {
                  await navigator.clipboard.writeText(state.lastExportedMarkdown);
                  LW.showToast("本周旅途账本 Markdown 已复制到剪贴板", "info");
                } catch {
                  LW.showToast("复制失败，请直接导出到本地文件", "warn");
                }
              },
            },
            {
              label: "在 Finder 中查看",
              className: "btn secondary",
              id: "btnRevealReport",
              hidden: true,
              close: false,
              onClick: () => LW.notifyNative({ type: "revealFile", path: state.lastExportedReportPath }),
            },
            {
              label: "保存本地账本 (.md)",
              className: "btn primary",
              close: false,
              onClick: async () => {
                try {
                  const exp = await LW.api("/api/reports/export-weekly", { method: "POST", body: "{}" });
                  state.lastExportedReportPath = exp.path;
                  state.lastExportedMarkdown = exp.markdown;
                  document.getElementById("modalMsg").innerHTML = `<div>已导出到：<code>${LW.escapeHtml(exp.path)}</code></div><pre class="report-preview">${LW.escapeHtml(exp.markdown)}</pre>`;
                  const revealBtn = document.getElementById("btnRevealReport");
                  if (revealBtn) revealBtn.style.display = "inline-block";
                  LW.showToast(`已导出：${exp.filename}`, "info");
                } catch (err) {
                  LW.showToast(err.message);
                }
              },
            },
          ],
        });
      } catch (err) {
        LW.showToast(err.message);
      }
    });
  }

  LW.dashboard = { renderDashboard, bindDashboard, _renderAll: null };
})();
