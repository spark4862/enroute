// blocked.js —— 扩展拦截页外壳：从 storage 读取配对信息，其余逻辑见 blocked_core.js

(async function () {
  const core = self.LWBlockedCore;
  const params = new URLSearchParams(location.search);
  const domain = params.get("domain") || "";
  const targetUrl = params.get("url") || "";
  const reason = params.get("reason") || "";
  const mode = params.get("mode") || "";

  const domEl = document.getElementById("dom");
  const reasonEl = document.getElementById("reason");
  const badgeEl = document.getElementById("badge");
  const feedback = document.getElementById("blockedFeedback");

  if (domEl) domEl.textContent = domain || "当前网页";
  if (reason && reasonEl) reasonEl.textContent = reason;
  if (badgeEl) badgeEl.textContent = core.modeLabel(mode);
  document.getElementById("btnCloseTab")?.addEventListener("click", () => window.close());

  function setMsg(text, isErr = false) {
    if (!feedback) return;
    feedback.style.color = isErr ? "#fb7185" : "#34d399";
    feedback.textContent = text;
  }

  const stored = await chrome.storage.local.get(["lwPort", "lwSecret"]);
  const secret = (stored.lwSecret || "").trim();
  if (!secret) {
    setMsg("扩展尚未配对：请在扩展选项页填入工作台共享密钥", true);
    return;
  }

  const base = `http://127.0.0.1:${Number(stored.lwPort) || self.LWPolicy.DEFAULT_PORT}`;
  await core.init({
    doc: document,
    api: core.createApi(base, secret),
    mode,
    domain,
    targetUrl,
    setMsg,
    backToTarget() {
      const safe = core.safeHttpUrl(targetUrl);
      if (safe) location.href = safe;
    },
  });
})();
