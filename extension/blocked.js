const API_BASE = "http://127.0.0.1:18421";
const params = new URLSearchParams(location.search);
const domain = params.get("domain") || "";
const targetUrl = params.get("url") || "";
const reason = params.get("reason") || "";
const mode = params.get("mode") || "";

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

async function postJson(path, payload) {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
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

function startOneSecFlow(dash) {
  oneSecPanel.style.display = "block";
  const delaySec = Math.max(3, Math.min(30, Number(dash.one_sec_delay_seconds) || 8));
  let left = delaySec;
  oneSecText.textContent = `One Sec 正念缓冲：深呼吸等待 ${left} 秒确认意图…`;
  oneSecActions.innerHTML = "";

  const timer = setInterval(() => {
    left -= 1;
    if (left > 0) {
      oneSecText.textContent = `One Sec 正念缓冲：深呼吸等待 ${left} 秒确认意图…`;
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
              setMsg(err.message, true);
              btn.disabled = false;
            }
          };
          oneSecActions.appendChild(btn);
        });
    }
  }, 1000);
}

(async function initState() {
  try {
    const res = await fetch(`${API_BASE}/api/status`, { cache: "no-store" });
    if (!res.ok) return;
    const dash = await res.json();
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
          setMsg(err.message, true);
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
