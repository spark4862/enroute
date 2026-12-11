// content_heartbeat.js —— 在可见且聚焦的网页内每 10 秒向后台汇报一次，
// 用于在 MV3 Service Worker 休眠期间保持扩展在线，并精确累计当前网页的停留时长。

(function () {
  const REPORT_INTERVAL_MS = 10000;
  let lastReportAt = Date.now();

  function report() {
    const now = Date.now();
    const seconds = Math.round((now - lastReportAt) / 1000);
    lastReportAt = now;
    if (document.visibilityState !== "visible" || !document.hasFocus()) return;
    try {
      chrome.runtime.sendMessage({ type: "lw_heartbeat", url: location.href, seconds });
    } catch {
      // 扩展被重新加载或更新后上下文失效，忽略即可
    }
  }

  setInterval(report, REPORT_INTERVAL_MS);
  document.addEventListener("visibilitychange", report);
  window.addEventListener("focus", report);
  window.addEventListener("pagehide", report);
})();
