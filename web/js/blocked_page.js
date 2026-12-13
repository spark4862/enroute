// web/js/blocked_page.js —— 网页拦截页外壳：解析参数、确定工作台地址与密钥，其余逻辑见 blocked_core.js

(function () {
  const core = window.LWBlockedCore;
  const p = new URLSearchParams(location.search);
  const domain = p.get("domain") || "";
  const targetUrl = p.get("url") || "";
  const reason = p.get("reason") || "";
  const mode = p.get("mode") || "";

  const domEl = document.getElementById("dom");
  const reasonEl = document.getElementById("reason");
  const badgeEl = document.getElementById("badge");
  const msgEl = document.getElementById("blockedFeedback");

  if (domEl) domEl.textContent = domain || "当前网页";
  if (reason && reasonEl) reasonEl.textContent = reason;
  if (badgeEl) badgeEl.textContent = core.modeLabel(mode);
  document.getElementById("btnCloseTab")?.addEventListener("click", () => window.close());

  function setMsg(text, isErr = false) {
    if (!msgEl) return;
    msgEl.textContent = text;
    msgEl.style.color = isErr ? "#e11d48" : "#059669";
  }

  core.init({
    doc: document,
    api: core.createApi(window.LW_BLOCKED_API_BASE || "", window.LW_SECRET || ""),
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
