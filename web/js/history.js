// web/js/history.js —— 历史趋势、日志检索、分时段应用域名统计与冷热存储控制台

(function () {
  const LW = (window.LW = window.LW || {});
  let granularity = "day";
  let usageKind = "day";
  let logOffset = 0;
  let lastWeeklyOutcomesMd = "";
  const LOG_LIMIT = 20;

  function fmtBytes(bytes) {
    const b = Math.max(0, Number(bytes) || 0);
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(2)} MB`;
    if (b >= 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${b} B`;
  }

  function todayStr() {
    const d = new Date();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${d.getFullYear()}-${mm}-${dd}`;
  }

  function renderStorage(storage) {
    if (!storage) return;
    const files = storage.files || {};
    const tiers = storage.tiers || {};
    const ret = storage.retention || {};

    document.getElementById("histDbSize").textContent = fmtBytes(files.db_bytes);
    document.getElementById("histDbMeta").textContent = `总占用（含 WAL/SHM）${fmtBytes(files.total_bytes)}`;
    document.getElementById("histWalSize").textContent = fmtBytes(files.wal_bytes);
    document.getElementById("histWalMeta").textContent =
      files.wal_bytes > 512 * 1024 ? "建议点击右侧清理 WAL" : "已启用 15s 批处理与自动截断";
    document.getElementById("histHotWarmCount").textContent = `${(tiers.hot_sessions || 0) + (tiers.warm_sessions || 0)} 条`;
    document.getElementById("histHotWarmMeta").textContent = tiers.min_day
      ? `覆盖 ${tiers.min_day} ~ ${tiers.max_day}（热 ${tiers.hot_sessions} / 温 ${tiers.warm_sessions}）`
      : "暂无会话跨度";
    document.getElementById("histColdCount").textContent = `${tiers.archived_months || 0} 个月`;
    document.getElementById("histColdMeta").textContent = storage.last_compacted_at
      ? `上次维护 ${storage.last_compacted_at.replace("T", " ")}`
      : "尚未执行过压缩";

    const warmInput = document.getElementById("retWarmDays");
    const coldInput = document.getElementById("retColdDays");
    const cacheInput = document.getElementById("retCacheMax");
    if (warmInput && !warmInput.matches(":focus")) warmInput.value = ret.warm_after_days ?? 30;
    if (coldInput && !coldInput.matches(":focus")) coldInput.value = ret.cold_after_days ?? 180;
    if (cacheInput && !cacheInput.matches(":focus")) cacheInput.value = ret.highway_cache_max_entries ?? 100;
    document.getElementById("histCompactChip").textContent = `${ret.warm_after_days ?? 30}天/${ret.cold_after_days ?? 180}天策略`;

    const tables = storage.tables || [];
    document.getElementById("histTableCountChip").textContent = `共 ${tables.length} 张表`;
    const maxBytes = Math.max(4096, ...tables.map((t) => Number(t.bytes) || 0));
    document.getElementById("histTableBars").innerHTML = tables
      .map((t) => {
        const pct = Math.max(2, Math.round(((Number(t.bytes) || 0) / maxBytes) * 100));
        return `
          <div class="hist-table-row">
            <strong>${LW.escapeHtml(t.name)}</strong>
            <div class="hist-bar-track"><div class="hist-bar-fill" style="width:${pct}%"></div></div>
            <span class="muted" style="text-align:right;">${t.rows} 行 · ${fmtBytes(t.bytes)}</span>
          </div>
        `;
      })
      .join("");

    const s = storage.last_compacted_summary;
    const metaEl = document.getElementById("histLastCompactMeta");
    if (metaEl) {
      metaEl.textContent = s
        ? `最近压缩详情：温层事件清理 ${s.warm_events_deleted || 0} 条，休息会话合并 ${s.warm_sessions_merged || 0} 条，冷归档月数 ${s.archived_months || 0} 个`
        : "首次跨天会自动检查执行一次幂等冷热压缩；也可随时点击上方按钮手动触发。";
    }
  }

  function renderTimeline(timeline) {
    const el = document.getElementById("histTimelineList");
    if (!el) return;
    if (!timeline || !timeline.length) {
      el.innerHTML = `<div class="muted">所选粒度下暂无历史数据</div>`;
      return;
    }
    const maxTotal = Math.max(
      60,
      ...timeline.map((r) => (r.focus_seconds || 0) + (r.play_seconds || 0) + (r.rest_seconds || 0))
    );
    el.innerHTML = timeline
      .map((r) => {
        const fPct = Math.round(((r.focus_seconds || 0) / maxTotal) * 100);
        const pPct = Math.round(((r.play_seconds || 0) / maxTotal) * 100);
        const rPct = Math.round(((r.rest_seconds || 0) / maxTotal) * 100);
        return `
          <div class="hist-tl-row">
            <strong>${LW.escapeHtml(r.period)}</strong>
            <div class="hist-tl-bars" title="专注 ${LW.fmtMinutes(r.focus_seconds)} / 娱乐 ${LW.fmtMinutes(r.play_seconds)} / 休息 ${LW.fmtMinutes(r.rest_seconds)}">
              <div class="hist-seg focus" style="width:${fPct}%"></div>
              <div class="hist-seg play" style="width:${pPct}%"></div>
              <div class="hist-seg rest" style="width:${rPct}%"></div>
            </div>
            <div class="hist-tl-metrics muted">
              专注 ${LW.fmtMinutes(r.focus_seconds)} · 旅途 ${r.trips_count} 趟/${r.trips_km}km
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderWeeklyInsights(insights, weekRange) {
    const ins = insights || {};
    lastWeeklyOutcomesMd = ins.outcomes_markdown || "";
    const wkEl = document.getElementById("insightWeekChip");
    if (wkEl && weekRange) wkEl.textContent = weekRange;

    const peakEl = document.getElementById("insightPeakHours");
    if (peakEl) {
      const peaks = ins.peak_distraction_hours || [];
      peakEl.innerHTML = peaks.length
        ? peaks
            .map(
              (p) =>
                `<div class="insight-row"><strong>${LW.escapeHtml(p.label)}</strong><span class="muted">${p.count} 次 · 占 ${p.share_pct}%</span></div>`
            )
            .join("")
        : `<div class="muted">本周暂无被拦截或娱乐申请记录，节律非常稳健。</div>`;
    }

    const emList = ins.emergency_passes || [];
    const emCntEl = document.getElementById("insightEmergencyCount");
    if (emCntEl) emCntEl.textContent = `${emList.length} 次`;
    const emEl = document.getElementById("insightEmergencyList");
    if (emEl) {
      emEl.innerHTML = emList.length
        ? emList
            .slice(0, 5)
            .map(
              (e) =>
                `<div class="insight-row"><span>${LW.escapeHtml(e.day)} ${LW.escapeHtml(e.reason)}</span><span class="muted">${LW.escapeHtml(e.target || `${e.minutes}m`)}</span></div>`
            )
            .join("")
        : `<div class="muted">本周零次紧急通行，严格锁边界稳固。</div>`;
    }

    const effEl = document.getElementById("insightEffRate");
    if (effEl) effEl.textContent = `${ins.effective_focus_rate_pct ?? 0}%`;
    const outEl = document.getElementById("insightOutcomesPreview");
    if (outEl) {
      const lines = (ins.outcomes_markdown || "")
        .split("\n")
        .filter((l) => l.startsWith("- "))
        .slice(0, 4);
      const summaryLine = `<div class="muted">达标专注 ${ins.effective_focus_sessions ?? 0} / ${ins.total_focus_sessions ?? 0} 轮（占比 ${ins.effective_focus_rate_pct ?? 0}%）</div>`;
      outEl.innerHTML =
        summaryLine +
        (lines.length
          ? lines.map((l) => `<div class="insight-row"><span>${LW.escapeHtml(l.slice(2))}</span></div>`).join("")
          : `<div class="muted">完成专注后填一句成果打卡，将自动汇总为本周推进清单。</div>`);
    }
  }

  async function loadOverview() {
    const res = await LW.api(`/api/history/overview?granularity=${encodeURIComponent(granularity)}&limit=24`);
    renderWeeklyInsights(res.weekly_insights, res.week_range);
    renderStorage(res.storage);
    renderTimeline(res.timeline);
  }

  function badgeLabel(row) {
    if (row.kind === "blocks") return "已拦截";
    if (row.kind === "trips") return `${LW.VEHICLE_LABELS?.[row.badge] || "航旅"}抵达`;
    if (row.kind === "events") return `事件 · ${row.badge}`;
    if (row.badge?.startsWith("rest:")) return LW.formatRestLabel(row.badge.split(":")[1]);
    return LW.MODE_LABELS[row.badge] || row.badge;
  }

  async function loadLogs(offset = logOffset) {
    logOffset = Math.max(0, offset);
    const kind = document.getElementById("histLogKind")?.value || "all";
    const from = document.getElementById("histFromDate")?.value || "";
    const to = document.getElementById("histToDate")?.value || "";
    const q = document.getElementById("histLogQuery")?.value || "";
    const params = new URLSearchParams({
      kind,
      from,
      to,
      q,
      limit: String(LOG_LIMIT),
      offset: String(logOffset),
    });
    const res = await LW.api(`/api/history/logs?${params.toString()}`);
    document.getElementById("histLogsTotalChip").textContent = `共 ${res.total} 条`;

    const listEl = document.getElementById("histLogList");
    const rows = res.rows || [];
    listEl.innerHTML = rows.length
      ? rows
          .map((row) => {
            const rightMetric =
              row.km !== null && row.km !== undefined
                ? `${row.km} km`
                : row.duration_seconds !== null && row.duration_seconds !== undefined
                ? LW.fmtMinutes(row.duration_seconds)
                : "";
            const timeStr = row.ts ? new Date(row.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
            return `
              <div class="hist-log-row">
                <span class="muted">${LW.escapeHtml(row.day)} ${timeStr}</span>
                <span class="chip">${LW.escapeHtml(badgeLabel(row))}</span>
                <div class="hist-log-main">
                  <strong>${LW.escapeHtml(row.title)}</strong>
                  <span class="muted">${LW.escapeHtml(row.detail)}</span>
                </div>
                <span class="muted" style="text-align:right;">${LW.escapeHtml(rightMetric)}</span>
              </div>
            `;
          })
          .join("")
      : `<div class="muted">没有匹配的历史明细记录</div>`;

    const page = Math.floor(logOffset / LOG_LIMIT) + 1;
    const totalPages = Math.max(1, Math.ceil((res.total || 0) / LOG_LIMIT));
    document.getElementById("histLogsPagerInfo").textContent = `第 ${page} / ${totalPages} 页`;
    document.getElementById("btnLogsPrev").disabled = logOffset <= 0;
    document.getElementById("btnLogsNext").disabled = logOffset + LOG_LIMIT >= (res.total || 0);
  }

  function renderUsageList(ulId, rows, nameField, emptyText) {
    const ul = document.getElementById(ulId);
    if (!ul) return;
    ul.innerHTML = rows.length
      ? rows
          .map(
            (r) => `
          <li class="stat-item">
            <span>${LW.escapeHtml(r[nameField])}</span>
            <span class="muted">${LW.fmtMinutes(r.seconds)} · 拦截 ${r.blocked_hits} 次</span>
          </li>`
          )
          .join("")
      : `<li class="muted">${emptyText}</li>`;
  }

  async function loadUsage() {
    const period =
      usageKind === "month"
        ? document.getElementById("histUsageMonth")?.value || todayStr().slice(0, 7)
        : document.getElementById("histUsageDate")?.value || todayStr();
    const res = await LW.api(`/api/history/usage?period=${encodeURIComponent(period)}`);
    renderUsageList("histPeriodDomains", res.domains || [], "domain", "该时段无域名记录");
    renderUsageList("histPeriodApps", res.apps || [], "app_name", "该时段无软件记录");
  }

  async function loadSwimlane() {
    const day = document.getElementById("histSwimlaneDate")?.value || todayStr();
    const res = await LW.api(`/api/history/swimlane?day=${encodeURIComponent(day)}`);
    const track = document.getElementById("histSwimlaneTrack");
    const tipEl = document.getElementById("swimlaneTooltip");
    const sumEl = document.getElementById("histSwimlaneSummary");
    if (!track) return;
    const segs = res.segments || [];
    if (!segs.length) {
      track.innerHTML = "";
      tipEl?.classList.add("hidden");
      if (sumEl) sumEl.textContent = `${day} 暂无会话时段记录`;
      return;
    }
    const fmtClock = (sec) => {
      const h = String(Math.floor(sec / 3600)).padStart(2, "0");
      const m = String(Math.floor((sec % 3600) / 60)).padStart(2, "0");
      return `${h}:${m}`;
    };
    track.innerHTML = segs
      .map((s) => {
        const leftPct = (s.start_sec / 86400) * 100;
        const widthPct = Math.max(0.45, ((s.end_sec - s.start_sec) / 86400) * 100);
        const cls = s.mode === "rest" && s.substate === "idle" ? "idle" : s.mode;
        const tip = `${fmtClock(s.start_sec)}-${fmtClock(s.end_sec)} [${s.mode}${s.substate ? `:${s.substate}` : ""}] ${s.title} (${LW.fmtMinutes(s.active_seconds)})${s.reflection ? ` · 成果：${s.reflection}` : ""}`;
        return `<div class="swimlane-seg ${cls}" style="left:${leftPct.toFixed(2)}%;width:${widthPct.toFixed(2)}%" data-tip="${LW.escapeHtml(tip)}"></div>`;
      })
      .join("");
    if (sumEl) sumEl.textContent = `${day} 共 ${segs.length} 段记录 · 悬停或点击上方彩色时间块可看详情`;
    track.onmousemove = (e) => {
      const seg = e.target.closest("[data-tip]");
      if (!seg || !tipEl) {
        tipEl?.classList.add("hidden");
        return;
      }
      const rect = track.getBoundingClientRect();
      const x = Math.max(90, Math.min(rect.width - 90, e.clientX - rect.left));
      tipEl.textContent = seg.dataset.tip;
      tipEl.style.left = `${x}px`;
      tipEl.classList.remove("hidden");
    };
    track.onmouseleave = () => tipEl?.classList.add("hidden");
    track.onclick = (e) => {
      const seg = e.target.closest("[data-tip]");
      if (seg && sumEl) sumEl.textContent = seg.dataset.tip;
    };
  }

  async function loadAll() {
    try {
      await Promise.all([loadOverview(), loadSwimlane(), loadLogs(0), loadUsage()]);
    } catch (err) {
      LW.showToast(`加载历史数据失败：${err.message}`);
    }
  }

  function bindHistory() {
    const t = todayStr();
    const uDate = document.getElementById("histUsageDate");
    const uMonth = document.getElementById("histUsageMonth");
    const swDate = document.getElementById("histSwimlaneDate");
    if (uDate && !uDate.value) uDate.value = t;
    if (uMonth && !uMonth.value) uMonth.value = t.slice(0, 7);
    if (swDate && !swDate.value) swDate.value = t;
    swDate?.addEventListener("change", loadSwimlane);

    LW.bindSegGroup("#histGranSelector", "gran", (val) => {
      granularity = val || "day";
      loadOverview();
    });

    LW.bindSegGroup("#histUsageKindSelector", "ukind", (val) => {
      usageKind = val || "day";
      uDate?.classList.toggle("hidden", usageKind === "month");
      uMonth?.classList.toggle("hidden", usageKind !== "month");
      loadUsage();
    });

    uDate?.addEventListener("change", loadUsage);
    uMonth?.addEventListener("change", loadUsage);

    document.getElementById("btnSearchLogs")?.addEventListener("click", () => loadLogs(0));
    document.getElementById("histLogKind")?.addEventListener("change", () => loadLogs(0));
    document.getElementById("histLogQuery")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        loadLogs(0);
      }
    });
    document.getElementById("btnLogsPrev")?.addEventListener("click", () => loadLogs(Math.max(0, logOffset - LOG_LIMIT)));
    document.getElementById("btnLogsNext")?.addEventListener("click", () => loadLogs(logOffset + LOG_LIMIT));

    document.getElementById("retentionForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await LW.api("/api/storage/compact", {
          method: "POST",
          body: JSON.stringify({
            warm_after_days: Number(document.getElementById("retWarmDays").value || 30),
            cold_after_days: Number(document.getElementById("retColdDays").value || 180),
            highway_cache_max_entries: Number(document.getElementById("retCacheMax").value || 100),
            force_vacuum: true,
          }),
        });
        if (res.overview) {
          renderStorage(res.overview.storage);
          renderTimeline(res.overview.timeline);
        }
        await loadLogs(0);
        LW.showToast(
          `压缩维护完成！释放 ${fmtBytes(res.saved_bytes)}，当前库+WAL 共 ${fmtBytes(res.after_bytes?.total_bytes)}`,
          "info"
        );
      } catch (err) {
        LW.showToast(err.message);
      }
    });

    document.getElementById("btnCopyWeeklyOutcomes")?.addEventListener("click", async () => {
      if (!lastWeeklyOutcomesMd) {
        LW.showToast("暂无本周推进清单可复制");
        return;
      }
      try {
        await navigator.clipboard.writeText(lastWeeklyOutcomesMd);
        LW.showToast("本周推进清单 Markdown 已复制到剪贴板", "info");
      } catch {
        LW.showToast("复制失败，可在今日工作台打开周账本查看", "warn");
      }
    });

    document.getElementById("btnExportHistoryJson")?.addEventListener("click", async () => {
      try {
        const snap = await LW.api("/api/history/export");
        const blob = new Blob([JSON.stringify(snap, null, 2)], { type: "application/json;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `life-workbench-history-${todayStr()}.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        LW.showToast("已触发历史备份 JSON 导出", "info");
      } catch (err) {
        LW.showToast(`导出失败：${err.message}`);
      }
    });
  }

  LW.history = { bindHistory, loadAll, loadOverview, loadLogs, loadUsage };
})();
