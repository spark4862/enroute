// web/js/blocked_page.js —— 网页拦截页：双套拦截逻辑（标准直接拦截 / One Sec 呼吸缓冲切娱乐）与严格锁紧急通行

(function () {
  const API_BASE = window.LW_BLOCKED_API_BASE || "";
  const p = new URLSearchParams(location.search);
  const domain = p.get("domain") || "";
  const targetUrl = p.get("url") || "";
  const reason = p.get("reason") || "";
  const mode = p.get("mode") || "";

  const domEl = document.getElementById("dom");
  const reasonEl = document.getElementById("reason");
  const badgeEl = document.getElementById("badge");
  const msgEl = document.getElementById("blockedFeedback");
  const wlBtn = document.getElementById("wlBtn");
  const oneSecBox = document.getElementById("oneSecPanel");
  const oneSecOrb = document.getElementById("oneSecRing");
  const oneSecText = document.getElementById("oneSecCountdownText");
  const oneSecActions = document.getElementById("oneSecActions");
  const strictBtn = document.getElementById("btnOpenEmergency");
  const emergencyPanel = document.getElementById("emergencyPanel");
  const emergencyForm = document.getElementById("emergencyForm");
  const emergencyReason = document.getElementById("emergencyReason");

  if (domEl) domEl.textContent = domain || "当前网页";
  if (reason && reasonEl) reasonEl.textContent = reason;

  document.getElementById("btnCloseTab")?.addEventListener("click", () => window.close());

  function showFeedback(text, isErr = false) {
    if (!msgEl) return;
    msgEl.textContent = text;
    msgEl.style.color = isErr ? "#e11d48" : "#059669";
  }

  async function postJson(path, payload) {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Workbench-Secret": window.LW_SECRET || "" },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.message || "操作失败");
    return data;
  }

  if (mode === "focus" && domain && wlBtn) {
    wlBtn.style.display = "inline-block";
    wlBtn.onclick = async () => {
      wlBtn.disabled = true;
      try {
        const data = await postJson("/api/whitelist/domain", { domain });
        showFeedback(`${data.message}，正在返回原网页…`);
        setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 450);
      } catch (err) {
        showFeedback(err.message, true);
        wlBtn.disabled = false;
      }
    };
  }

  function fmtMin(seconds) {
    return `${Math.max(0, Math.round((Number(seconds) || 0) / 60))} 分钟`;
  }

  // 把「被拦截」变成一次有信息量的选择：今天专注了多少、还剩多少娱乐额度、放行要付出什么
  function renderDecision(dash) {
    const panel = document.getElementById("decisionPanel");
    if (!panel) return;
    const q = dash.play_quota || {};
    const goal = dash.daily_goal || {};
    document.getElementById("decFocus").textContent = `${fmtMin(goal.focus_seconds)} / ${fmtMin(goal.goal_seconds)}`;
    document.getElementById("decPlay").textContent = fmtMin(q.remaining_seconds);
    document.getElementById("decCont").textContent = `${fmtMin(q.continuous_used_seconds)} / ${fmtMin(q.max_continuous_seconds)}`;

    const maxMin = Math.floor((q.max_requestable_seconds || 0) / 60);
    const note = document.getElementById("decNote");
    if (q.play_locked) {
      note.textContent = q.play_lock_reason || "娱乐额度正在冷却，需先休息或专注一轮。";
    } else if (maxMin < 1) {
      note.textContent = "今日娱乐额度已用完，继续专注可以赚取更多额度。";
    } else {
      note.textContent = `现在放行会从今日额度扣除，最多可申请 ${maxMin} 分钟（余额 ${fmtMin(q.remaining_seconds)}）。`;
    }
    panel.style.display = "block";
  }

  function startOneSecFlow(dash) {
    if (!oneSecBox) return;
    oneSecBox.style.display = "block";
    const delaySec = Math.max(3, Math.min(30, Number(dash.one_sec_delay_seconds) || 8));
    const total = delaySec;
    let left = delaySec;
    oneSecOrb?.style.setProperty("--breath-duration", `${total}s`);
    oneSecActions.innerHTML = "";

    const renderBreath = () => {
      const ratio = (total - left) / total;
      const phase = ratio < 0.35 ? "吸气…" : ratio < 0.5 ? "屏息…" : "呼气…";
      oneSecText.textContent = `跟着圆环${phase}还剩 ${left} 秒`;
    };
    renderBreath();

    const timer = setInterval(() => {
      left -= 1;
      if (left > 0) {
        renderBreath();
        return;
      }
      clearInterval(timer);
      oneSecOrb?.classList.add("ready");
      const q = dash.play_quota || {};
      const maxMin = Math.floor((q.max_requestable_seconds || 0) / 60);
      if (dash.strict_mode && dash.strict_locked_now) {
        oneSecText.textContent = "倒计时完成，但当前处于严格锁期间，无法直接切入娱乐模式。";
      } else if (q.play_locked || maxMin < 1) {
        oneSecText.textContent = q.play_lock_reason || "当前暂无可用娱乐额度或正在冷却，请先专注一轮。";
      } else {
        oneSecText.textContent = `倒计时完成（今日剩 ${Math.floor((q.remaining_seconds || 0) / 60)}m · 本次可申 ${maxMin}m），如仍决定访问可直接切换娱乐模式：`;
        [5, 10, 15]
          .filter((m) => m <= maxMin)
          .concat(maxMin > 0 && maxMin < 5 ? [maxMin] : [])
          .forEach((m) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.textContent = `切换娱乐 ${m} 分钟并打开原网页`;
            btn.onclick = async () => {
              btn.disabled = true;
              try {
                await postJson("/api/mode/play", {
                  duration_minutes: m,
                  title: domain ? `网页娱乐 · ${domain}` : "网页娱乐",
                });
                showFeedback(`已切换为娱乐模式（${m} 分钟），正在跳转…`);
                setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 350);
              } catch (err) {
                showFeedback(err.message, true);
                btn.disabled = false;
              }
            };
            oneSecActions.appendChild(btn);
          });
      }
    }, 1000);
  }

  async function initState() {
    try {
      const res = await fetch(`${API_BASE}/api/status`, {
        cache: "no-store",
        headers: { "X-Workbench-Secret": window.LW_SECRET || "" },
      });
      if (!res.ok) return;
      const dash = await res.json();
      renderDecision(dash);
      if (badgeEl) {
        const modeMap = { rest: "休息护栏", focus: "专注护栏", play: "娱乐限制" };
        badgeEl.textContent = `${modeMap[dash.mode] || "模式拦截"}${dash.strict_mode ? " · 🔒 严格锁" : ""}`;
      }
      if (dash.strict_mode && strictBtn) {
        strictBtn.style.display = "inline-block";
        strictBtn.onclick = () => {
          emergencyPanel.style.display = emergencyPanel.style.display === "block" ? "none" : "block";
        };
      }
      if (emergencyForm) {
        emergencyForm.onsubmit = async (e) => {
          e.preventDefault();
          const rsn = (emergencyReason?.value || "").trim();
          try {
            const out = await postJson("/api/emergency-pass", { reason: rsn, target: domain || targetUrl });
            showFeedback(`${out.message}，正在返回原网页…`);
            setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 450);
          } catch (err) {
            showFeedback(err.message, true);
          }
        };
      }
      if (dash.interception_mode === "one_sec") {
        startOneSecFlow(dash);
      }
    } catch {
      // ignore offline
    }
  }

  initState();
})();
