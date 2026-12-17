// web/js/breathe.js —— 内置正念呼吸页面引擎（参考 xhalr.com 四段慢呼吸 + 结束后清醒决策闭环）

(function () {
  const LW = (window.LW = window.LW || {});
  const RING_CIRCUMFERENCE = 2 * Math.PI * 114;

  const PATTERNS = {
    box: {
      label: "均衡 4-4-4-4",
      hint: "方块呼吸（参考 xhalr）：四段等长，快速稳住心率与思绪。",
      steps: [
        { phase: "inhale", word: "吸气", sec: 4 },
        { phase: "hold_in", word: "屏息", sec: 4 },
        { phase: "exhale", word: "呼气", sec: 4 },
        { phase: "hold_out", word: "停顿", sec: 4 },
      ],
    },
    "478": {
      label: "舒缓 4-7-8",
      hint: "4-7-8 生理降躁呼吸：延长屏息与呼气，平复冲动与焦躁。",
      steps: [
        { phase: "inhale", word: "吸气", sec: 4 },
        { phase: "hold_in", word: "屏息", sec: 7 },
        { phase: "exhale", word: "慢呼", sec: 8 },
      ],
    },
    calm: {
      label: "长呼 4-2-6",
      hint: "呼气长于吸气，快速激活副交感神经，适合抗拒启动或卡壳时。",
      steps: [
        { phase: "inhale", word: "吸气", sec: 4 },
        { phase: "hold_in", word: "轻停", sec: 2 },
        { phase: "exhale", word: "长呼", sec: 6 },
      ],
    },
    custom: {
      label: "自定义",
      hint: "按你最舒服的节拍微调四段时长（设为 0 秒则跳过该停顿）。",
      steps: [],
    },
  };

  const bstate = {
    stage: "setup", // setup | running | paused | done
    mood: "",
    patternKey: "box",
    durationSec: 60,
    soundOn: true,
    showWords: true,
    steps: [],
    stepIdx: 0,
    stepElapsedMs: 0,
    totalElapsedMs: 0,
    cycles: 0,
    lastFrameAt: 0,
    rafId: 0,
    loggedDone: false,
    renderAllFn: null,
  };

  let audioCtx = null;

  function el(id) {
    return document.getElementById(id);
  }

  function loadPrefs() {
    try {
      const p = JSON.parse(localStorage.getItem("lw_breathe_prefs") || "{}");
      if (p.patternKey && PATTERNS[p.patternKey]) bstate.patternKey = p.patternKey;
      if (Number(p.durationSec) >= 30) bstate.durationSec = Number(p.durationSec);
      if (typeof p.soundOn === "boolean") bstate.soundOn = p.soundOn;
      if (typeof p.showWords === "boolean") bstate.showWords = p.showWords;
      if (p.custom) {
        ["bInhale", "bHoldIn", "bExhale", "bHoldOut"].forEach((id) => {
          const inp = el(id);
          if (inp && p.custom[id] !== undefined) inp.value = String(p.custom[id]);
        });
      }
    } catch {}
  }

  function savePrefs() {
    try {
      localStorage.setItem(
        "lw_breathe_prefs",
        JSON.stringify({
          patternKey: bstate.patternKey,
          durationSec: bstate.durationSec,
          soundOn: bstate.soundOn,
          showWords: bstate.showWords,
          custom: {
            bInhale: Number(el("bInhale")?.value || 4),
            bHoldIn: Number(el("bHoldIn")?.value || 4),
            bExhale: Number(el("bExhale")?.value || 4),
            bHoldOut: Number(el("bHoldOut")?.value || 4),
          },
        })
      );
    } catch {}
  }

  function ensureAudio() {
    if (audioCtx) return audioCtx;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    audioCtx = new Ctx();
    return audioCtx;
  }

  function playPhaseTone(phase) {
    if (!bstate.soundOn) return;
    const ctx = ensureAudio();
    if (!ctx) return;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});

    const now = ctx.currentTime;
    const freqs =
      phase === "inhale"
        ? [392.0]
        : phase === "hold_in"
        ? [493.88]
        : phase === "exhale"
        ? [329.63]
        : phase === "done"
        ? [392.0, 493.88, 587.33]
        : [293.66];

    freqs.forEach((f, idx) => {
      const startAt = now + idx * 0.14;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(f, startAt);
      gain.gain.setValueAtTime(0.0001, startAt);
      gain.gain.exponentialRampToValueAtTime(phase === "done" ? 0.08 : 0.045, startAt + 0.06);
      gain.gain.exponentialRampToValueAtTime(0.0001, startAt + (phase === "done" ? 1.1 : 0.65));
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(startAt);
      osc.stop(startAt + (phase === "done" ? 1.2 : 0.75));
    });
  }

  function easeInOutSine(t) {
    const c = Math.max(0, Math.min(1, t));
    return -(Math.cos(Math.PI * c) - 1) / 2;
  }

  function resolveSteps() {
    if (bstate.patternKey !== "custom") return PATTERNS[bstate.patternKey].steps;
    const clamp = (id, lo, hi, fb) => {
      const n = Math.round(Number(el(id)?.value));
      return Number.isNaN(n) ? fb : Math.max(lo, Math.min(hi, n));
    };
    return [
      { phase: "inhale", word: "吸气", sec: clamp("bInhale", 2, 12, 4) },
      { phase: "hold_in", word: "屏息", sec: clamp("bHoldIn", 0, 12, 4) },
      { phase: "exhale", word: "呼气", sec: clamp("bExhale", 2, 14, 4) },
      { phase: "hold_out", word: "停顿", sec: clamp("bHoldOut", 0, 12, 4) },
    ].filter((s) => s.sec > 0);
  }

  function activePatternLabel() {
    if (bstate.patternKey !== "custom") return PATTERNS[bstate.patternKey].label;
    return resolveSteps()
      .map((s) => s.sec)
      .join("-");
  }

  function applyOrbVisual(phase, progress) {
    const orbCore = el("bOrbCore");
    const orbHalo = el("bOrbHalo");
    const ring = el("bRingProgress");
    if (!orbCore || !orbHalo || !ring) return;

    let scale = 0.64;
    let haloScale = 0.68;
    if (phase === "inhale") {
      const e = easeInOutSine(progress);
      scale = 0.56 + 0.44 * e;
      haloScale = 0.64 + 0.42 * e;
    } else if (phase === "hold_in") {
      scale = 1.0 + Math.sin(progress * Math.PI) * 0.018;
      haloScale = 1.06;
    } else if (phase === "exhale") {
      const e = easeInOutSine(progress);
      scale = 1.0 - 0.44 * e;
      haloScale = 1.06 - 0.42 * e;
    } else if (phase === "hold_out") {
      scale = 0.56;
      haloScale = 0.64;
    } else if (phase === "done") {
      scale = 0.92;
      haloScale = 1.0;
    }

    orbCore.style.transform = `scale(${scale.toFixed(4)})`;
    orbHalo.style.transform = `scale(${haloScale.toFixed(4)})`;
    ring.style.strokeDashoffset = (RING_CIRCUMFERENCE * (1 - Math.max(0, Math.min(1, progress)))).toFixed(2);
  }

  function setStage(stage) {
    bstate.stage = stage;
    const page = el("breathePage");
    if (page) page.dataset.stage = stage;
    el("bPanelSetup")?.classList.toggle("hidden", stage !== "setup");
    el("bPanelRunning")?.classList.toggle("hidden", stage !== "running" && stage !== "paused");
    el("bPanelDecision")?.classList.toggle("hidden", stage !== "done");
    el("bTimerPill")?.classList.toggle("hidden", stage !== "running" && stage !== "paused");
  }

  function syncSetupUI() {
    document.querySelectorAll("#bPatternRow .breathe-chip").forEach((b) => {
      b.classList.toggle("active", b.dataset.pattern === bstate.patternKey);
    });
    el("bCustomCadence")?.classList.toggle("hidden", bstate.patternKey !== "custom");
    const hint = el("bPatternHint");
    if (hint) hint.textContent = PATTERNS[bstate.patternKey].hint;

    document.querySelectorAll("#bDurationRow .breathe-chip").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.dur) === bstate.durationSec);
    });

    const soundBtn = el("btnBreatheSound");
    if (soundBtn) {
      soundBtn.classList.toggle("active", bstate.soundOn);
      soundBtn.textContent = bstate.soundOn ? "提示音 开" : "提示音 关";
    }
    const wordsBtn = el("btnBreatheWords");
    if (wordsBtn) {
      wordsBtn.classList.toggle("active", bstate.showWords);
      wordsBtn.textContent = bstate.showWords ? "文字 开" : "文字 关";
    }
    el("bOrbCopy")?.classList.toggle("words-hidden", !bstate.showWords);
  }

  function startSession(overrideSec) {
    if (overrideSec) bstate.durationSec = overrideSec;
    savePrefs();
    bstate.steps = resolveSteps();
    bstate.stepIdx = 0;
    bstate.stepElapsedMs = 0;
    bstate.totalElapsedMs = 0;
    bstate.cycles = 0;
    bstate.loggedDone = false;
    bstate.lastFrameAt = performance.now();

    setStage("running");
    const pauseBtn = el("btnBreathePause");
    if (pauseBtn) pauseBtn.textContent = "暂停";
    const first = bstate.steps[0];
    const page = el("breathePage");
    if (page) page.dataset.phase = first.phase;
    el("bPhaseWord").textContent = first.word;
    el("bPhaseSec").textContent = `${first.sec}s`;
    el("bTotalClock").textContent = LW.fmtClock(bstate.durationSec);
    el("bCycleMeta").textContent = `第 1 轮 · ${activePatternLabel()}`;
    playPhaseTone(first.phase);

    cancelAnimationFrame(bstate.rafId);
    bstate.rafId = requestAnimationFrame(tick);
  }

  function tick(now) {
    if (bstate.stage !== "running") return;
    const dt = Math.min(200, Math.max(0, now - bstate.lastFrameAt));
    bstate.lastFrameAt = now;
    bstate.totalElapsedMs += dt;
    bstate.stepElapsedMs += dt;

    const totalMs = bstate.durationSec * 1000;
    if (bstate.totalElapsedMs >= totalMs) {
      finishSession();
      return;
    }

    let cur = bstate.steps[bstate.stepIdx];
    let stepMs = cur.sec * 1000;
    while (bstate.stepElapsedMs >= stepMs) {
      bstate.stepElapsedMs -= stepMs;
      bstate.stepIdx += 1;
      if (bstate.stepIdx >= bstate.steps.length) {
        bstate.stepIdx = 0;
        bstate.cycles += 1;
      }
      cur = bstate.steps[bstate.stepIdx];
      stepMs = cur.sec * 1000;
      const page = el("breathePage");
      if (page) page.dataset.phase = cur.phase;
      playPhaseTone(cur.phase);
    }

    const progress = bstate.stepElapsedMs / stepMs;
    const stepLeft = Math.max(1, Math.ceil((stepMs - bstate.stepElapsedMs) / 1000));
    el("bPhaseWord").textContent = cur.word;
    el("bPhaseSec").textContent = `${stepLeft}s`;
    el("bTotalClock").textContent = LW.fmtClock(Math.ceil((totalMs - bstate.totalElapsedMs) / 1000));
    el("bCycleMeta").textContent = `第 ${bstate.cycles + 1} 轮 · ${activePatternLabel()}`;
    applyOrbVisual(cur.phase, progress);

    bstate.rafId = requestAnimationFrame(tick);
  }

  function renderDecisionContext(data) {
    if (!data) return;
    const dg = data.daily_goal || {};
    const q = data.play_quota || {};
    el("bCtxFocus").textContent = `${LW.fmtMinutes(dg.focus_seconds)} / ${LW.fmtMinutes(dg.goal_seconds)}`;
    el("bCtxPlay").textContent = q.play_locked ? `冷却 ${LW.fmtClock(q.cooldown_remaining_seconds)}` : LW.fmtMinutes(q.remaining_seconds);
    el("bCtxMode").textContent = LW.MODE_LABELS[data.mode] || data.mode;

    const tripEl = el("bCtxTrip");
    if (tripEl) {
      if (data.active_trip) {
        const pct = Math.min(100, Math.round((data.active_trip.elapsed_seconds / Math.max(1, data.active_trip.total_seconds)) * 100));
        const goal = data.active_trip.goal_title ? ` · 🎯 ${data.active_trip.goal_title}` : "";
        tripEl.textContent = `当前在途行程：${data.active_trip.title}（${pct}%）${goal}`;
        tripEl.classList.remove("hidden");
      } else {
        tripEl.classList.add("hidden");
      }
    }

    const btnWarmup = el("btnBreatheDecWarmup");
    const btnRest = el("btnBreatheDecRest");
    const fTitle = el("bDecFocusTitle");
    const fSub = el("bDecFocusSub");
    if (data.mode === "focus") {
      btnWarmup?.classList.add("hidden");
      if (fTitle) fTitle.textContent = `⚡ 回到当前专注：${data.title || "进行中"}`;
      if (fSub) fSub.textContent = `本轮还剩 ${LW.fmtClock(data.remaining_seconds)}，直接切回陪伴地图继续`;
      if (btnRest) btnRest.textContent = "📋 返回工作台（保持专注）";
    } else {
      btnWarmup?.classList.remove("hidden");
      if (fTitle) fTitle.textContent = "⚡ 直接开始专注 25 分钟";
      if (fSub) fSub.textContent = "优先拉起待办第 1 项并沿用在途行程，立刻进入状态";
      if (btnRest) btnRest.textContent = "☕ 先继续休息";
    }

    const playHint = el("bDecPlayHint");
    const playBtns = el("bDecPlayButtons");
    if (playHint && playBtns) {
      playBtns.innerHTML = "";
      const maxMin = Math.floor((q.max_requestable_seconds || 0) / 60);
      if (data.strict_mode && data.strict_locked_now) {
        playHint.textContent = "当前处于严格锁期间，暂不可切换娱乐";
      } else if (q.play_locked) {
        playHint.textContent = q.play_lock_reason || "娱乐额度冷却中";
      } else if (maxMin < 1) {
        playHint.textContent = "今日娱乐额度已用完，先专注一轮即可赚取";
      } else {
        playHint.textContent = `本次最多可申请 ${maxMin} 分钟（清醒选择，不带负罪感）`;
        const choices = [5, 10, 15].filter((m) => m <= maxMin);
        if (!choices.length && maxMin >= 1) choices.push(maxMin);
        choices.forEach((m) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn secondary small";
          btn.textContent = `放松 ${m} 分钟`;
          btn.addEventListener("click", () => commitDecision("play", m));
          playBtns.appendChild(btn);
        });
      }
    }
  }

  function finishSession() {
    cancelAnimationFrame(bstate.rafId);
    const page = el("breathePage");
    if (page) page.dataset.phase = "done";
    setStage("done");
    el("bPhaseWord").textContent = "已稳住";
    el("bPhaseSec").textContent = "清醒选择";
    applyOrbVisual("done", 1);
    playPhaseTone("done");

    const actualSec = Math.max(1, Math.round(bstate.totalElapsedMs / 1000));
    const durLabel = actualSec >= 60 ? `${Math.round(actualSec / 60)} 分钟` : `${actualSec} 秒`;
    const moodPrefix = bstate.mood ? `从「${bstate.mood}」抽离 · ` : "";
    el("bDoneSummary").textContent = `${moodPrefix}已完成 ${durLabel}慢呼吸（${Math.max(1, bstate.cycles)} 轮）`;
    renderDecisionContext(LW.state.data);
  }

  async function recordMindful(decision) {
    if (bstate.loggedDone) return;
    bstate.loggedDone = true;
    try {
      await LW.api("/api/mindful/complete", {
        method: "POST",
        body: JSON.stringify({
          duration_seconds: Math.max(1, Math.round(bstate.totalElapsedMs / 1000)),
          cycles: bstate.cycles,
          pattern: activePatternLabel(),
          mood: bstate.mood,
          decision,
        }),
      });
    } catch {}
  }

  function resetToSetup() {
    cancelAnimationFrame(bstate.rafId);
    const page = el("breathePage");
    if (page) page.dataset.phase = "idle";
    setStage("setup");
    el("bPhaseWord").textContent = "准备好了吗";
    el("bPhaseSec").textContent = "跟着光环慢慢呼吸";
    applyOrbVisual("idle", 0);
  }

  async function commitDecision(kind, playMinutes = 10) {
    try {
      await recordMindful(kind);
      if (kind === "warmup") {
        const res = await LW.api("/api/mode/quick-focus", { method: "POST", body: JSON.stringify({ minutes: 5, warmup: true }) });
        LW.notifyNative({ type: "refreshPolicy" });
        bstate.renderAllFn?.(res.status);
        resetToSetup();
        LW.switchTab("companion");
        LW.showToast(res.message, "info");
      } else if (kind === "focus") {
        if (LW.state.data?.mode !== "focus") {
          const res = await LW.api("/api/mode/quick-focus", { method: "POST", body: JSON.stringify({ minutes: 25, warmup: false }) });
          LW.notifyNative({ type: "refreshPolicy" });
          bstate.renderAllFn?.(res.status);
          LW.showToast(res.message, "info");
        }
        resetToSetup();
        LW.switchTab("companion");
      } else if (kind === "play") {
        const res = await LW.api("/api/mode/play", {
          method: "POST",
          body: JSON.stringify({ duration_minutes: playMinutes, title: `正念后理性放松 (${playMinutes}m)` }),
        });
        LW.notifyNative({ type: "refreshPolicy" });
        bstate.renderAllFn?.(res.status);
        resetToSetup();
        LW.switchTab("companion");
        LW.showToast(`已开启 ${playMinutes} 分钟娱乐模式`, "info");
      } else {
        resetToSetup();
        LW.switchTab("dashboard");
        LW.showToast("已记录本次正念呼吸", "info");
      }
    } catch (err) {
      LW.showToast(err.message || "操作失败");
    }
  }

  function onEnter() {
    if (bstate.stage === "done" && LW.state.data) {
      renderDecisionContext(LW.state.data);
    }
  }

  function onRender(data) {
    if (bstate.stage === "done" && data) {
      renderDecisionContext(data);
    }
  }

  function onLeave() {
    if (bstate.stage === "running") {
      bstate.stage = "paused";
      cancelAnimationFrame(bstate.rafId);
      const pauseBtn = el("btnBreathePause");
      if (pauseBtn) pauseBtn.textContent = "继续呼吸";
      const secEl = el("bPhaseSec");
      if (secEl) secEl.textContent = "已暂停";
    }
  }

  function bindBreathe(renderAllFn) {
    bstate.renderAllFn = renderAllFn;
    loadPrefs();
    syncSetupUI();
    applyOrbVisual("idle", 0);

    el("bMoodRow")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-mood]");
      if (!btn) return;
      bstate.mood = bstate.mood === btn.dataset.mood ? "" : btn.dataset.mood;
      document.querySelectorAll("#bMoodRow .breathe-chip").forEach((b) => {
        b.classList.toggle("active", b.dataset.mood === bstate.mood);
      });
    });

    el("bPatternRow")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-pattern]");
      if (!btn) return;
      bstate.patternKey = btn.dataset.pattern;
      savePrefs();
      syncSetupUI();
    });

    ["bInhale", "bHoldIn", "bExhale", "bHoldOut"].forEach((id) => {
      el(id)?.addEventListener("change", savePrefs);
    });

    el("bDurationRow")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-dur]");
      if (!btn) return;
      bstate.durationSec = Number(btn.dataset.dur) || 60;
      savePrefs();
      syncSetupUI();
    });

    el("btnBreatheSound")?.addEventListener("click", () => {
      bstate.soundOn = !bstate.soundOn;
      savePrefs();
      syncSetupUI();
    });

    el("btnBreatheWords")?.addEventListener("click", () => {
      bstate.showWords = !bstate.showWords;
      savePrefs();
      syncSetupUI();
    });

    el("btnBreatheStart")?.addEventListener("click", () => startSession());

    el("btnBreathePause")?.addEventListener("click", () => {
      if (bstate.stage === "running") {
        bstate.stage = "paused";
        cancelAnimationFrame(bstate.rafId);
        el("btnBreathePause").textContent = "继续呼吸";
        el("bPhaseSec").textContent = "已暂停";
      } else if (bstate.stage === "paused") {
        bstate.stage = "running";
        bstate.lastFrameAt = performance.now();
        el("btnBreathePause").textContent = "暂停";
        bstate.rafId = requestAnimationFrame(tick);
      }
    });

    el("btnBreatheFinish")?.addEventListener("click", () => finishSession());
    el("btnBreatheDecWarmup")?.addEventListener("click", () => commitDecision("warmup"));
    el("btnBreatheDecFocus")?.addEventListener("click", () => commitDecision("focus"));
    el("btnBreatheMore")?.addEventListener("click", () => startSession(60));
    el("btnBreatheDecRest")?.addEventListener("click", () => commitDecision("rest"));

    window.addEventListener("keydown", (e) => {
      if (LW.state.selectedTab !== "breathe") return;
      if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")) return;
      if (e.code === "Space") {
        e.preventDefault();
        if (bstate.stage === "setup") startSession();
        else if (bstate.stage === "running" || bstate.stage === "paused") el("btnBreathePause")?.click();
      }
    });
  }

  LW.breathe = { bindBreathe, onEnter, onLeave, onRender, renderDecisionContext };
})();
