// web/js/trip_planner.js —— 真实交通目录加载、班次推荐、高速路线预览与在途接力管理

(function () {
  const LW = (window.LW = window.LW || {});
  const state = LW.state;
  let recDebounce = null;
  let hwDebounce = null;
  let tripGoalDirty = false;

  async function refreshHighwayPreview() {
    if (!state.catalog) return;
    const focusMins = Math.max(5, Number(document.getElementById("focusMinutesInput").value) || 25);
    let params;
    if (state.highwayMode === "cruise") {
      const cid = document.getElementById("hwCorridorSelect").value;
      const cor = state.catalog.highway_corridors.find((c) => c.id === cid) || state.catalog.highway_corridors[0];
      params = new URLSearchParams({
        mode: "cruise",
        from: cor.from,
        to: cor.to,
        speed: String(Number(document.getElementById("hwCruiseSpeedInput").value) || 100),
        minutes: String(focusMins),
        corridor: cor.code,
      });
    } else {
      const from = document.getElementById("hwFromCity").value || "上海";
      const to = document.getElementById("hwToCity").value || "苏州";
      if (from === to) {
        state.highwayPreview = { error: "出发城市与目的城市不能相同" };
        updateTripPreviewUI();
        return;
      }
      params = new URLSearchParams({
        mode: "fixed",
        from,
        to,
        speed: String(Number(document.getElementById("hwSpeedInput").value) || 100),
      });
    }
    try {
      const res = await LW.api(`/api/transport/highway-preview?${params.toString()}`);
      state.highwayPreview = res.trip;
    } catch (err) {
      state.highwayPreview = { error: err.message };
    }
    updateTripPreviewUI();
  }

  function scheduleHighwayPreview() {
    clearTimeout(hwDebounce);
    hwDebounce = setTimeout(refreshHighwayPreview, 180);
  }

  async function refreshRecommendations(targetMins = null) {
    const mins = Math.max(5, Number(targetMins ?? document.getElementById("focusMinutesInput")?.value) || 25);
    try {
      const res = await LW.api(`/api/transport/recommend?minutes=${mins}`);
      state.recommendations = res.recommendations || [];
      renderRecommendations();
    } catch {}
  }

  function scheduleRecommendations(targetMins = null) {
    clearTimeout(recDebounce);
    recDebounce = setTimeout(() => refreshRecommendations(targetMins), 180);
  }

  async function applyRecommendation(idx) {
    const r = (state.recommendations || [])[idx];
    if (!r) return;
    if (state.data?.active_trip) {
      state.relayMode = "new";
      document.querySelectorAll("#relayModeSelector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.relay === "new"));
    }
    state.vehicleType = r.vehicle_type;
    if (r.vehicle_type === "flight") {
      state.flightKind = "schedule";
      document.querySelectorAll("#flightKindSelector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.fkind === "schedule"));
      document.getElementById("flightSchedWrap").classList.remove("hidden");
      document.getElementById("flightCustomWrap").classList.add("hidden");
      document.getElementById("flightSchedSelect").value = r.schedule_id;
    } else if (r.vehicle_type === "hsr") {
      document.getElementById("hsrSchedSelect").value = r.schedule_id;
    } else if (r.vehicle_type === "highway") {
      state.highwayMode = r.trip_mode || "fixed";
      document.querySelectorAll("#highwayKindSelector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.hwmode === state.highwayMode));
      document.getElementById("hwFixedWrap").classList.toggle("hidden", state.highwayMode !== "fixed");
      document.getElementById("hwCruiseWrap").classList.toggle("hidden", state.highwayMode !== "cruise");
      if (state.highwayMode === "fixed") {
        document.getElementById("hwFromCity").value = r.from_city;
        document.getElementById("hwToCity").value = r.to_city;
      } else if (r.corridor_id) {
        document.getElementById("hwCorridorSelect").value = r.corridor_id;
      }
      await refreshHighwayPreview();
    }
    if (r.duration_minutes && r.duration_minutes <= 240) {
      LW.setFocusMinutes(r.duration_minutes);
    }
    updateTripPreviewUI();
    renderRecommendations();
    LW.showToast(`已选中推荐班次：${r.title}`, "info");
  }

  function renderRecommendations() {
    const wrap = document.getElementById("recommendChips");
    const box = document.getElementById("recommendBox");
    if (!wrap || !box) return;
    box.classList.toggle("hidden", Boolean(state.data?.active_trip) && state.relayMode === "continue");

    const list = state.recommendations || [];
    if (!list.length) {
      wrap.innerHTML = `<span class="muted">暂无推荐</span>`;
      return;
    }
    wrap.innerHTML = list
      .map((r, idx) => {
        const icon = LW.vehicleSvg(r.vehicle_type);
        return `
          <button type="button" class="rec-chip" data-rec-idx="${idx}">
            ${icon}<span>${LW.escapeHtml(r.title)}</span>
            <em>${r.duration_minutes}m · ${LW.escapeHtml(r.fit_label)}</em>
          </button>
        `;
      })
      .join("");
  }

  function resolveEndpointCode(explicitCode, title, fallbackName, isTo = false) {
    if (explicitCode && /^[A-Z]{3}$/.test(explicitCode)) return explicitCode;
    const codes = String(title || "").match(/\b[A-Z]{3}\b/g);
    if (codes && codes.length >= 2) return isTo ? codes[codes.length - 1] : codes[0];
    return fallbackName;
  }

  function getPreviewedTripSummary() {
    const focusMin = Math.max(1, Number(document.getElementById("focusMinutesInput")?.value) || 25);
    const active = state.data?.active_trip;
    if (active && state.relayMode === "continue") {
      const remSec = Math.max(60, active.total_seconds - active.elapsed_seconds);
      const remMin = Math.max(1, Math.ceil(remSec / 60));
      const remKm = Math.round(active.total_km * (remSec / active.total_seconds) * 10) / 10;
      const wps = active.waypoints || [];
      const fName = wps[0]?.name || active.from_name || "当前位置";
      const tName = wps[wps.length - 1]?.name || active.to_name || "终点";
      const fc = resolveEndpointCode(active.from_code, active.title, fName, false);
      const tc = resolveEndpointCode(active.to_code, active.title, tName, true);
      return {
        fixedDurationMin: remMin,
        text: `接力 · ${active.title} · 剩余 ${remKm} km（约 ${remMin} 分钟到达）`,
        bp: {
          modeTag: `${LW.VEHICLE_LABELS[active.vehicle_type] || "在途"}接力`,
          fromCode: fc,
          fromName: fc === fName ? "始发站" : fName,
          toCode: tc,
          toName: tc === tName ? "终点站" : tName,
          midPill: `余 ${remMin}m · ${remKm}km`,
        },
      };
    }
    if (!state.catalog) {
      return {
        fixedDurationMin: 25,
        text: "正在加载路网目录…",
        bp: { modeTag: "航旅调度", fromCode: "---", fromName: "出发站", toCode: "---", toName: "目的站", midPill: `${focusMin}m` },
      };
    }

    if (state.vehicleType === "flight") {
      if (state.flightKind === "schedule") {
        const code = document.getElementById("flightSchedSelect").value;
        const f = state.catalog.flights.find((x) => x.route_code === code) || state.catalog.flights[0];
        const mins = Math.round(f.total_seconds / 60);
        const wps = f.waypoints || [];
        const fName = wps[0]?.name || f.from_name || f.route_code || "出发";
        const tName = wps[wps.length - 1]?.name || f.to_name || "到达";
        const fc = resolveEndpointCode(f.from_code, f.title, fName, false);
        const tc = resolveEndpointCode(f.to_code, f.title, tName, true);
        return {
          fixedDurationMin: mins,
          text: `${f.title} · 航距 ${f.total_km} km · 全程约 ${mins} 分钟`,
          bp: {
            modeTag: `民航 ${f.route_code || ""}`.trim(),
            fromCode: fc,
            fromName: fc === fName ? "起飞机场" : fName,
            toCode: tc,
            toName: tc === tName ? "降落机场" : tName,
            midPill: `${focusMin}m · ${f.total_km}km`,
          },
        };
      }
      const fc = document.getElementById("flightFromAirport").value;
      const tc = document.getElementById("flightToAirport").value;
      if (fc === tc) {
        return {
          fixedDurationMin: null,
          text: "请选择两个不同的机场",
          bp: { modeTag: "自选航线", fromCode: fc || "---", fromName: "同机场", toCode: tc || "---", toName: "请重选", midPill: "--" },
        };
      }
      const a1 = state.catalog.airports.find((a) => a.code === fc);
      const a2 = state.catalog.airports.find((a) => a.code === tc);
      const km = Math.round(LW.geo.haversineKm(a1.lon, a1.lat, a2.lon, a2.lat));
      const mins = Math.max(20, Math.round((km / 840) * 60 + 20));
      return {
        fixedDurationMin: mins,
        text: `${a1.code} ${a1.name} → ${a2.code} ${a2.name} · 大圆航距 ${km} km · 预计 ${mins} 分钟`,
        bp: { modeTag: "自定义航班", fromCode: a1.code, fromName: a1.name, toCode: a2.code, toName: a2.name, midPill: `${focusMin}m · ${km}km` },
      };
    }

    if (state.vehicleType === "hsr") {
      const code = document.getElementById("hsrSchedSelect").value;
      const h = state.catalog.hsr_schedules.find((x) => x.route_code === code) || state.catalog.hsr_schedules[0];
      const mins = Math.round(h.total_seconds / 60);
      const wps = h.waypoints || [];
      const fName = wps[0]?.name || "始发站";
      const tName = wps[wps.length - 1]?.name || "终到站";
      return {
        fixedDurationMin: mins,
        text: `${wps.map((w) => w.name).join(" → ")} · ${h.total_km} km · 时刻表 ${mins} 分钟`,
        bp: { modeTag: `高铁 ${h.route_code || ""}`.trim(), fromCode: fName, fromName: `${wps.length} 站`, toCode: tName, toName: `全程 ${mins}m`, midPill: `${focusMin}m · ${h.total_km}km` },
      };
    }

    const hw = state.highwayPreview;
    if (!hw) {
      return {
        fixedDurationMin: null,
        text: "正在查询 OSRM 真实高速公路网…",
        bp: { modeTag: "高速公路", fromCode: "...", fromName: "规划中", toCode: "...", toName: "请稍候", midPill: `${focusMin}m` },
      };
    }
    if (hw.error) {
      return {
        fixedDurationMin: null,
        text: hw.error,
        bp: { modeTag: "高速公路", fromCode: "--", fromName: "起点", toCode: "--", toName: "终点", midPill: "无效路线" },
      };
    }
    const srcTag = hw.source?.startsWith("osrm") ? "OSRM实测" : "离线网";
    if (state.highwayMode === "cruise") {
      return {
        fixedDurationMin: null,
        text: `${hw.route_code}（${srcTag}）· 按当前专注将巡航 ${hw.total_km} km`,
        bp: { modeTag: `巡航 ${hw.route_code || ""}`.trim(), fromCode: hw.from_name || "起点", fromName: "自由巡航", toCode: hw.to_name || "方向", toName: `${srcTag}`, midPill: `${focusMin}m · ${hw.total_km}km` },
      };
    }
    const mins = Math.round(hw.total_seconds / 60);
    return {
      fixedDurationMin: mins,
      text: `${hw.from_name} → ${hw.to_name}（${srcTag}）· ${hw.total_km} km · 预计 ${mins} 分钟`,
      bp: { modeTag: `高速定程 · ${srcTag}`, fromCode: hw.from_name || "起点", fromName: "高速公路", toCode: hw.to_name || "终点", toName: `全程 ${mins}m`, midPill: `${focusMin}m · ${hw.total_km}km` },
    };
  }

  function updateTripPreviewUI() {
    const hasActive = Boolean(state.data?.active_trip);
    document.getElementById("relayModeSelector").classList.toggle("hidden", !hasActive);
    const isContinue = hasActive && state.relayMode === "continue";
    document.getElementById("panelFlight").classList.toggle("hidden", isContinue || state.vehicleType !== "flight");
    document.getElementById("panelHsr").classList.toggle("hidden", isContinue || state.vehicleType !== "hsr");
    document.getElementById("panelHighway").classList.toggle("hidden", isContinue || state.vehicleType !== "highway");

    document.querySelectorAll("#relayModeSelector .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.relay === state.relayMode);
    });

    document.querySelectorAll("#vehicleSelector .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.vehicle === state.vehicleType);
      b.disabled = isContinue;
    });

    const goalInput = document.getElementById("tripGoalInput");
    if (goalInput && !tripGoalDirty && !goalInput.matches(":focus")) {
      if (isContinue && state.data?.active_trip) {
        goalInput.value = state.data.active_trip.goal_title || "";
      }
    }
    const summary = getPreviewedTripSummary();
    document.getElementById("tripPreviewText").textContent = summary.text;
    if (summary.bp) {
      const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
      setTxt("bpModeTag", summary.bp.modeTag);
      setTxt("bpFromCode", summary.bp.fromCode);
      setTxt("bpFromName", summary.bp.fromName);
      setTxt("bpToCode", summary.bp.toCode);
      setTxt("bpToName", summary.bp.toName);
      setTxt("bpMidPill", summary.bp.midPill);
    }
    const fitBtn = document.getElementById("btnFitTripDur");
    if (summary.fixedDurationMin && summary.fixedDurationMin <= 240) {
      fitBtn.classList.remove("hidden");
      fitBtn.textContent = `适配全程 (${summary.fixedDurationMin}m)`;
      fitBtn.dataset.mins = String(summary.fixedDurationMin);
    } else if (summary.fixedDurationMin && summary.fixedDurationMin > 240) {
      fitBtn.classList.remove("hidden");
      fitBtn.textContent = "长途接力 (每次最多240m)";
      fitBtn.dataset.mins = "60";
    } else {
      fitBtn.classList.add("hidden");
    }
    renderRecommendations();
  }

  function buildTripSpecForSubmit() {
    const goalTitle = document.getElementById("tripGoalInput")?.value?.trim() || "";
    const withGoal = (spec) => (goalTitle ? { ...spec, goal_title: goalTitle } : spec);
    if (state.data?.active_trip && state.relayMode === "continue") return withGoal({ continue_trip: true });
    if (state.vehicleType === "flight") {
      return withGoal(
        state.flightKind === "schedule"
          ? { vehicle_type: "flight", schedule_id: document.getElementById("flightSchedSelect").value }
          : { vehicle_type: "flight", from_code: document.getElementById("flightFromAirport").value, to_code: document.getElementById("flightToAirport").value }
      );
    }
    if (state.vehicleType === "hsr") return withGoal({ vehicle_type: "hsr", schedule_id: document.getElementById("hsrSchedSelect").value });
    if (state.highwayMode === "cruise") {
      const cid = document.getElementById("hwCorridorSelect").value;
      const cor = (state.catalog?.highway_corridors || []).find((c) => c.id === cid) || { from: "上海", to: "北京", code: "G2" };
      return withGoal({
        vehicle_type: "highway", trip_mode: "cruise", from_city: cor.from, to_city: cor.to,
        corridor_code: cor.code, speed_kmh: Number(document.getElementById("hwCruiseSpeedInput").value) || 100,
      });
    }
    return withGoal({
      vehicle_type: "highway", trip_mode: "fixed",
      from_city: document.getElementById("hwFromCity").value,
      to_city: document.getElementById("hwToCity").value,
      speed_kmh: Number(document.getElementById("hwSpeedInput").value) || 100,
    });
  }

  async function loadTransportCatalog() {
    try {
      const cat = await LW.api("/api/transport/catalog");
      state.catalog = cat;
      document.getElementById("flightSchedSelect").innerHTML = cat.flights
        .map((f) => `<option value="${f.route_code}">${f.title}（${f.total_km} km · ${Math.round(f.total_seconds / 60)} 分钟）</option>`)
        .join("");
      const apOpts = cat.airports.map((a) => `<option value="${a.code}">${a.code} ${a.name}</option>`).join("");
      document.getElementById("flightFromAirport").innerHTML = apOpts;
      document.getElementById("flightToAirport").innerHTML = apOpts;
      document.getElementById("flightFromAirport").value = "PVG";
      document.getElementById("flightToAirport").value = "HND";

      document.getElementById("hsrSchedSelect").innerHTML = cat.hsr_schedules
        .map((h) => `<option value="${h.route_code}">${h.title}（${h.total_km} km · ${Math.round(h.total_seconds / 60)} 分钟）</option>`)
        .join("");
      document.getElementById("hsrSchedSelect").value = "G7301";

      const cityOpts = cat.highway_cities.map((c) => `<option value="${c.name}">${c.name}</option>`).join("");
      document.getElementById("hwFromCity").innerHTML = cityOpts;
      document.getElementById("hwToCity").innerHTML = cityOpts;
      document.getElementById("hwFromCity").value = "上海";
      document.getElementById("hwToCity").value = "苏州";
      document.getElementById("hwCorridorSelect").innerHTML = cat.highway_corridors
        .map((c) => `<option value="${c.id}">${c.code}（${c.from} → ${c.to}）</option>`)
        .join("");

      await refreshHighwayPreview();
      await refreshRecommendations();
      updateTripPreviewUI();
    } catch {}
  }

  function bindTripPlanner() {
    LW.bindSegGroup("#vehicleSelector", "vehicle", (val) => {
      state.vehicleType = val;
      updateTripPreviewUI();
      if (val === "highway") scheduleHighwayPreview();
    });
    LW.bindSegGroup("#relayModeSelector", "relay", (val) => {
      state.relayMode = val;
      updateTripPreviewUI();
    });
    LW.bindSegGroup("#flightKindSelector", "fkind", (val) => {
      state.flightKind = val;
      document.getElementById("flightSchedWrap").classList.toggle("hidden", val !== "schedule");
      document.getElementById("flightCustomWrap").classList.toggle("hidden", val !== "custom");
      updateTripPreviewUI();
    });
    LW.bindSegGroup("#highwayKindSelector", "hwmode", (val) => {
      state.highwayMode = val;
      document.getElementById("hwFixedWrap").classList.toggle("hidden", val !== "fixed");
      document.getElementById("hwCruiseWrap").classList.toggle("hidden", val !== "cruise");
      scheduleHighwayPreview();
    });

    ["flightSchedSelect", "flightFromAirport", "flightToAirport", "hsrSchedSelect"].forEach((id) => {
      document.getElementById(id)?.addEventListener("change", updateTripPreviewUI);
    });
    ["hwFromCity", "hwToCity", "hwSpeedInput", "hwCorridorSelect", "hwCruiseSpeedInput"].forEach((id) => {
      document.getElementById(id)?.addEventListener("change", scheduleHighwayPreview);
    });
    document.getElementById("tripGoalInput")?.addEventListener("input", () => {
      tripGoalDirty = true;
    });
    document.getElementById("focusMinutesInput")?.addEventListener("input", (e) => {
      state.userPickedFocusMinutes = true;
      LW.syncFocusDurationChips(e.target.value);
      updateTripPreviewUI();
      if (state.vehicleType === "highway" && state.highwayMode === "cruise") scheduleHighwayPreview();
      scheduleRecommendations();
    });
    document.getElementById("btnFitTripDur")?.addEventListener("click", () => {
      const mins = Number(document.getElementById("btnFitTripDur").dataset.mins || 0);
      if (mins > 0) {
        LW.setFocusMinutes(mins, { markUserPicked: true });
        updateTripPreviewUI();
      }
    });
    document.getElementById("recommendChips")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rec-idx]");
      if (btn) applyRecommendation(Number(btn.dataset.recIdx));
    });
  }

  LW.trips = {
    loadTransportCatalog,
    scheduleHighwayPreview,
    scheduleRecommendations,
    updateTripPreviewUI,
    buildTripSpecForSubmit,
    bindTripPlanner,
    resetGoalDirty: () => { tripGoalDirty = false; },
  };
})();
