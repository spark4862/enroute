const DEFAULT_PORT = 18421;
const params = new URLSearchParams(location.search);
const domain = params.get("domain") || "";
const targetUrl = params.get("url") || "";
const reason = params.get("reason") || "";
const mode = params.get("mode") || "";

let apiBase = "";
let apiSecret = "";

const modeMap = {
  standby: "自由休息中（仅通讯软件可用）",
  rest: "休息护栏中（仅通讯软件可用）",
  focus: "专注模式护栏",
  idle: "离座休息 (Idle)",
};

document.getElementById("modeBadge").textContent = modeMap[mode] || "模式锁定拦截";
document.getElementById("domainLabel").textContent = domain || "当前网页";
if (reason) {
  document.getElementById("reasonText").textContent = reason;
}
document.getElementById("closeBtn").addEventListener("click", () => window.close());

const wlBtn = document.getElementById("whitelistBtn");
const feedback = document.getElementById("feedback");
const oneSecPanel = document.getElementById("oneSecPanel");
const oneSecRing = document.getElementById("oneSecRing");
const oneSecText = document.getElementById("oneSecCountdownText");
const oneSecActions = document.getElementById("oneSecActions");
const strictBtn = document.getElementById("btnOpenEmergency");
const emergencyPanel = document.getElementById("emergencyPanel");
const emergencyForm = document.getElementById("emergencyForm");
const emergencyReason = document.getElementById("emergencyReason");

function setMsg(text, isErr = false) {
  feedback.style.color = isErr ? "#fb7185" : "#34d399";
  feedback.textContent = text;
}

async function loadConfig() {
  const stored = await chrome.storage.local.get(["lwPort", "lwSecret"]);
  apiSecret = (stored.lwSecret || "").trim();
  apiBase = `http://127.0.0.1:${Number(stored.lwPort) || DEFAULT_PORT}`;
  return apiSecret !== "";
}

async function postJson(path, payload) {
  const res = await fetch(`${apiBase}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Workbench-Secret": apiSecret },
    body: JSON.stringify(payload || {}),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) throw new Error(data.message || "操作失败");
  return data;
}

if (mode === "focus" && domain) {
  wlBtn.style.display = "inline-block";
  wlBtn.addEventListener("click", async () => {
    wlBtn.disabled = true;
    try {
      const data = await postJson("/api/whitelist/domain", { domain });
      setMsg(`${data.message}，正在返回原网页…`);
      setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 500);
    } catch (err) {
      setMsg(err.message || "加入白名单失败", true);
      wlBtn.disabled = false;
    }
  });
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
  oneSecPanel.style.display = "block";
  const delaySec = Math.max(3, Math.min(30, Number(dash.one_sec_delay_seconds) || 8));
  const total = delaySec;
  let left = delaySec;
  oneSecRing.style.setProperty("--breath-duration", `${total}s`);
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
    oneSecRing.classList.add("ready");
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
          btn.className = "primary";
          btn.textContent = `切换娱乐 ${m} 分钟并打开原网页`;
          btn.onclick = async () => {
            btn.disabled = true;
            try {
              await postJson("/api/mode/play", {
                duration_minutes: m,
                title: domain ? `网页娱乐 · ${domain}` : "网页娱乐",
              });
              setMsg(`已切换为娱乐模式（${m} 分钟），正在跳转…`);
              setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 350);
            } catch (err) {
              setMsg(err.message || "切换娱乐模式失败", true);
              btn.disabled = false;
            }
          };
          oneSecActions.appendChild(btn);
        });
    }
  }, 1000);
}

(async function initState() {
  if (!(await loadConfig())) {
    setMsg("扩展尚未配对：请在扩展选项页填入工作台共享密钥", true);
    return;
  }
  try {
    const res = await fetch(`${apiBase}/api/status`, {
      cache: "no-store",
      headers: { "X-Workbench-Secret": apiSecret },
    });
    if (!res.ok) {
      if (res.status === 401) setMsg("共享密钥不正确，工作台拒绝了本次连接", true);
      return;
    }
    const dash = await res.json();
    renderDecision(dash);
    if (dash.strict_mode) {
      document.getElementById("modeBadge").textContent += " · 🔒 严格锁";
      strictBtn.style.display = "inline-block";
      strictBtn.addEventListener("click", () => {
        emergencyPanel.style.display = emergencyPanel.style.display === "block" ? "none" : "block";
      });
      emergencyForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const out = await postJson("/api/emergency-pass", { reason: emergencyReason.value.trim(), target: domain || targetUrl });
          setMsg(`${out.message}，正在返回原网页…`);
          setTimeout(() => { if (targetUrl) location.href = targetUrl; }, 450);
        } catch (err) {
          setMsg(err.message || "紧急通行申请失败", true);
        }
      });
    }
    if (dash.interception_mode === "one_sec") {
      startOneSecFlow(dash);
    }
  } catch {
    // ignore offline
  }
})();
