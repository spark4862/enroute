// blocked_core.js —— 拦截页共享逻辑：web 拦截页（/blocked.html）与扩展拦截页（blocked.html）共用同一份实现。
// 两端外壳只负责解析参数、确定 API 地址与密钥、套各自的主题样式。

(function (root) {
  const MODE_LABELS = {
    standby: "自由休息中（仅通讯软件可用）",
    rest: "休息护栏中（仅通讯软件可用）",
    focus: "专注模式护栏",
    play: "娱乐限制",
    idle: "离座休息 (Idle)",
  };

  function modeLabel(mode) {
    return MODE_LABELS[mode] || "模式锁定拦截";
  }

  function fmtMin(seconds) {
    return `${Math.max(0, Math.round((Number(seconds) || 0) / 60))} 分钟`;
  }

  // 仅允许跳回 http/https 目标页，拒绝 javascript:/data:/file: 等非网页协议
  function safeHttpUrl(rawUrl) {
    const raw = String(rawUrl || "").trim();
    if (!raw) return "";
    try {
      const parsed = new URL(raw);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch {
      // 非法或相对路径直接拒绝
    }
    return "";
  }

  function createApi(base, secret) {
    const headers = { "Content-Type": "application/json", "X-Workbench-Secret": secret };
    return {
      async post(path, payload) {
        const res = await fetch(`${base}${path}`, {
          method: "POST",
          headers,
          body: JSON.stringify(payload || {}),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.message || "操作失败");
        return data;
      },
      async getStatus() {
        const res = await fetch(`${base}/api/status`, {
          cache: "no-store",
          headers: { "X-Workbench-Secret": secret },
        });
        if (!res.ok) throw Object.assign(new Error("status_failed"), { status: res.status });
        return res.json();
      },
    };
  }

  // 把「被拦截」变成一次有信息量的选择：今天专注了多少、还剩多少娱乐额度、放行要付出什么
  function renderDecision(doc, dash) {
    const panel = doc.getElementById("decisionPanel");
    if (!panel) return;
    const q = dash.play_quota || {};
    const goal = dash.daily_goal || {};
    doc.getElementById("decFocus").textContent = `${fmtMin(goal.focus_seconds)} / ${fmtMin(goal.goal_seconds)}`;
    doc.getElementById("decPlay").textContent = fmtMin(q.remaining_seconds);
    doc.getElementById("decCont").textContent = `${fmtMin(q.continuous_used_seconds)} / ${fmtMin(q.max_continuous_seconds)}`;

    const maxMin = Math.floor((q.max_requestable_seconds || 0) / 60);
    const note = doc.getElementById("decNote");
    if (q.play_locked) {
      note.textContent = q.play_lock_reason || "娱乐额度正在冷却，需先休息或专注一轮。";
    } else if (maxMin < 1) {
      note.textContent = "今日娱乐额度已用完，继续专注可以赚取更多额度。";
    } else {
      note.textContent = `现在放行会从今日额度扣除，最多可申请 ${maxMin} 分钟（余额 ${fmtMin(q.remaining_seconds)}）。`;
    }
    panel.style.display = "block";
  }

  function startOneSecFlow(ctx, dash) {
    const { doc } = ctx;
    const panel = doc.getElementById("oneSecPanel");
    const ring = doc.getElementById("oneSecRing");
    const text = doc.getElementById("oneSecCountdownText");
    const actions = doc.getElementById("oneSecActions");
    if (!panel || !ring || !text || !actions) return;

    panel.style.display = "block";
    const total = Math.max(3, Math.min(30, Number(dash.one_sec_delay_seconds) || 8));
    let left = total;
    ring.style.setProperty("--breath-duration", `${total}s`);
    actions.innerHTML = "";

    const renderBreath = () => {
      const ratio = (total - left) / total;
      const phase = ratio < 0.35 ? "吸气…" : ratio < 0.5 ? "屏息…" : "呼气…";
      text.textContent = `跟着圆环${phase}还剩 ${left} 秒`;
    };
    renderBreath();

    const timer = setInterval(() => {
      left -= 1;
      if (left > 0) {
        renderBreath();
        return;
      }
      clearInterval(timer);
      ring.classList.add("ready");
      const q = dash.play_quota || {};
      const maxMin = Math.floor((q.max_requestable_seconds || 0) / 60);
      if (dash.strict_mode && dash.strict_locked_now) {
        text.textContent = "倒计时完成，但当前处于严格锁期间，无法直接切入娱乐模式。";
      } else if (q.play_locked || maxMin < 1) {
        text.textContent = q.play_lock_reason || "当前暂无可用娱乐额度或正在冷却，请先专注一轮。";
      } else {
        text.textContent = `倒计时完成（今日剩 ${Math.floor((q.remaining_seconds || 0) / 60)}m · 本次可申 ${maxMin}m），如仍决定访问可直接切换娱乐模式：`;
        [5, 10, 15]
          .filter((m) => m <= maxMin)
          .concat(maxMin > 0 && maxMin < 5 ? [maxMin] : [])
          .forEach((m) => {
            const btn = doc.createElement("button");
            btn.type = "button";
            btn.className = "primary";
            btn.textContent = `切换娱乐 ${m} 分钟并打开原网页`;
            btn.addEventListener("click", async () => {
              btn.disabled = true;
              try {
                await ctx.api.post("/api/mode/play", {
                  duration_minutes: m,
                  title: ctx.domain ? `网页娱乐 · ${ctx.domain}` : "网页娱乐",
                });
                ctx.setMsg(`已切换为娱乐模式（${m} 分钟），正在跳转…`);
                setTimeout(() => ctx.backToTarget(), 350);
              } catch (err) {
                ctx.setMsg(err.message || "切换娱乐模式失败", true);
                btn.disabled = false;
              }
            });
            actions.appendChild(btn);
          });
      }
    }, 1000);
  }

  function bindWhitelist(ctx) {
    const { doc } = ctx;
    const btn = doc.getElementById("wlBtn");
    if (!btn || ctx.mode !== "focus" || !ctx.domain) return;
    btn.style.display = "inline-block";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const data = await ctx.api.post("/api/whitelist/domain", { domain: ctx.domain });
        ctx.setMsg(`${data.message}，正在返回原网页…`);
        setTimeout(() => ctx.backToTarget(), 450);
      } catch (err) {
        ctx.setMsg(err.message || "加入白名单失败", true);
        btn.disabled = false;
      }
    });
  }

  function bindEmergency(ctx) {
    const { doc } = ctx;
    const btn = doc.getElementById("btnOpenEmergency");
    const panel = doc.getElementById("emergencyPanel");
    const form = doc.getElementById("emergencyForm");
    const reason = doc.getElementById("emergencyReason");
    if (!btn || !panel || !form || !reason) return;
    btn.style.display = "inline-block";
    btn.addEventListener("click", () => {
      panel.style.display = panel.style.display === "block" ? "none" : "block";
    });
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const out = await ctx.api.post("/api/emergency-pass", {
          reason: reason.value.trim(),
          target: ctx.domain || ctx.targetUrl,
        });
        ctx.setMsg(`${out.message}，正在返回原网页…`);
        setTimeout(() => ctx.backToTarget(), 450);
      } catch (err) {
        ctx.setMsg(err.message || "紧急通行申请失败", true);
      }
    });
  }

  // ctx: { doc, api, mode, domain, targetUrl, setMsg(text, isErr), backToTarget() }
  async function init(ctx) {
    const { doc } = ctx;
    bindWhitelist(ctx);

    let dash;
    try {
      dash = await ctx.api.getStatus();
    } catch (err) {
      if (err && err.status === 401) ctx.setMsg("共享密钥不正确，工作台拒绝了本次连接", true);
      return;
    }

    const badge = doc.getElementById("badge");
    if (badge) badge.textContent = `${modeLabel(dash.mode)}${dash.strict_mode ? " · 🔒 严格锁" : ""}`;
    renderDecision(doc, dash);
    if (dash.strict_mode) bindEmergency(ctx);
    if (dash.interception_mode === "one_sec") startOneSecFlow(ctx, dash);
  }

  const api = { modeLabel, fmtMin, safeHttpUrl, createApi, init };
  root.LWBlockedCore = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : self);
