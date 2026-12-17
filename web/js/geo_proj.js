// web/js/geo_proj.js —— 墨卡托投影、WGS84->GCJ02 纠偏、比例尺计算与 50m 离线矢量缓存

(function () {
  const LW = (window.LW = window.LW || {});
  const RAD = Math.PI / 180;
  const TILE_SIZE = 256;
  const GCJ_A = 6378245.0;
  const GCJ_EE = 0.00669342162296594323;

  let vectorCache = null;
  let vectorLoadStarted = false;
  let onVectorReady = null;

  const MAP_REF_CITIES = [
    { name: "北京", lon: 116.407, lat: 39.904 },
    { name: "天津", lon: 117.201, lat: 39.085 },
    { name: "石家庄", lon: 114.514, lat: 38.042 },
    { name: "上海", lon: 121.474, lat: 31.230 },
    { name: "苏州", lon: 120.585, lat: 31.299 },
    { name: "无锡", lon: 120.312, lat: 31.491 },
    { name: "杭州", lon: 120.155, lat: 30.274 },
    { name: "南京", lon: 118.797, lat: 32.060 },
    { name: "合肥", lon: 117.227, lat: 31.821 },
    { name: "济南", lon: 117.120, lat: 36.651 },
    { name: "青岛", lon: 120.383, lat: 36.067 },
    { name: "徐州", lon: 117.284, lat: 34.205 },
    { name: "郑州", lon: 113.625, lat: 34.747 },
    { name: "武汉", lon: 114.305, lat: 30.593 },
    { name: "南昌", lon: 115.858, lat: 28.683 },
    { name: "长沙", lon: 112.939, lat: 28.228 },
    { name: "广州", lon: 113.264, lat: 23.129 },
    { name: "深圳", lon: 114.058, lat: 22.543 },
    { name: "香港", lon: 114.169, lat: 22.319 },
    { name: "台北", lon: 121.565, lat: 25.033 },
    { name: "西安", lon: 108.940, lat: 34.342 },
    { name: "成都", lon: 104.066, lat: 30.572 },
    { name: "重庆", lon: 106.552, lat: 29.563 },
    { name: "贵阳", lon: 106.630, lat: 26.647 },
    { name: "昆明", lon: 102.833, lat: 24.880 },
    { name: "沈阳", lon: 123.431, lat: 41.806 },
    { name: "东京", lon: 139.692, lat: 35.690 },
    { name: "大阪", lon: 135.502, lat: 34.694 },
    { name: "首尔", lon: 126.978, lat: 37.566 },
    { name: "新加坡", lon: 103.820, lat: 1.352 },
    { name: "曼谷", lon: 100.502, lat: 13.756 },
    { name: "吉隆坡", lon: 101.687, lat: 3.139 },
    { name: "胡志明", lon: 106.630, lat: 10.823 },
    { name: "雅加达", lon: 106.846, lat: -6.209 },
    { name: "德里", lon: 77.209, lat: 28.614 },
    { name: "迪拜", lon: 55.271, lat: 25.205 },
    { name: "伊斯坦布尔", lon: 28.978, lat: 41.008 },
    { name: "开罗", lon: 31.236, lat: 30.044 },
    { name: "莫斯科", lon: 37.617, lat: 55.755 },
    { name: "伦敦", lon: -0.128, lat: 51.507 },
    { name: "巴黎", lon: 2.352, lat: 48.857 },
    { name: "法兰克福", lon: 8.682, lat: 50.111 },
    { name: "罗马", lon: 12.496, lat: 41.903 },
    { name: "马德里", lon: -3.704, lat: 40.417 },
    { name: "纽约", lon: -74.006, lat: 40.713 },
    { name: "洛杉矶", lon: -118.244, lat: 34.052 },
    { name: "旧金山", lon: -122.419, lat: 37.775 },
    { name: "多伦多", lon: -79.383, lat: 43.653 },
    { name: "圣保罗", lon: -46.633, lat: -23.551 },
    { name: "悉尼", lon: 151.209, lat: -33.869 },
    { name: "墨尔本", lon: 144.963, lat: -37.814 },
    { name: "奥克兰", lon: 174.763, lat: -36.849 },
    { name: "约翰内斯堡", lon: 28.047, lat: -26.204 },
  ];

  function clampLat(lat) {
    return Math.max(-80, Math.min(82, lat));
  }

  function lonToU(lon) {
    return (lon + 180) / 360;
  }

  function latToV(lat) {
    const phi = clampLat(lat) * RAD;
    return 0.5 - Math.log(Math.tan(Math.PI / 4 + phi / 2)) / (2 * Math.PI);
  }

  function uToLon(u) {
    return u * 360 - 180;
  }

  function vToLat(v) {
    const n = Math.PI - 2 * Math.PI * v;
    return (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  }

  function haversineKm(lon1, lat1, lon2, lat2) {
    const dLat = (lat2 - lat1) * RAD;
    const dLon = (lon2 - lon1) * RAD;
    const a =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(dLon / 2) ** 2;
    return 6371.0 * 2.0 * Math.asin(Math.min(1.0, Math.sqrt(a)));
  }

  function outOfChinaGcjArea(lon, lat) {
    if (lon < 72.004 || lon > 135.5 || lat < 17.5 || lat > 54.0) return true;
    if (lon > 124.2 && lat < 39.8) return true;
    if (lon > 119.8 && lon < 122.6 && lat > 21.5 && lat < 25.5) return true;
    return false;
  }

  function _transformLat(x, y) {
    let ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
    ret += ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0;
    ret += ((20.0 * Math.sin(y * Math.PI) + 40.0 * Math.sin((y / 3.0) * Math.PI)) * 2.0) / 3.0;
    ret += ((160.0 * Math.sin((y / 12.0) * Math.PI) + 320 * Math.sin((y * Math.PI) / 30.0)) * 2.0) / 3.0;
    return ret;
  }

  function _transformLon(x, y) {
    let ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
    ret += ((20.0 * Math.sin(6.0 * x * Math.PI) + 20.0 * Math.sin(2.0 * x * Math.PI)) * 2.0) / 3.0;
    ret += ((20.0 * Math.sin(x * Math.PI) + 40.0 * Math.sin((x / 3.0) * Math.PI)) * 2.0) / 3.0;
    ret += ((150.0 * Math.sin((x / 12.0) * Math.PI) + 300.0 * Math.sin((x / 30.0) * Math.PI)) * 2.0) / 3.0;
    return ret;
  }

  function wgs84ToGcj02(lon, lat) {
    if (outOfChinaGcjArea(lon, lat)) return [lon, lat];
    let dLat = _transformLat(lon - 105.0, lat - 35.0);
    let dLon = _transformLon(lon - 105.0, lat - 35.0);
    const radLat = (lat / 180.0) * Math.PI;
    let magic = Math.sin(radLat);
    magic = 1 - GCJ_EE * magic * magic;
    const sqrtMagic = Math.sqrt(magic);
    dLat = (dLat * 180.0) / (((GCJ_A * (1 - GCJ_EE)) / (magic * sqrtMagic)) * Math.PI);
    dLon = (dLon * 180.0) / ((GCJ_A / sqrtMagic) * Math.cos(radLat) * Math.PI);
    return [lon + dLon, lat + dLat];
  }

  function _buildLayerCache(rawList) {
    const out = [];
    if (!Array.isArray(rawList)) return out;
    for (let i = 0; i < rawList.length; i++) {
      const ring = rawList[i];
      if (!ring || ring.length < 2) continue;
      const pts = [];
      let minU = 1, maxU = 0, minV = 1, maxV = 0;
      let hasJump = false;
      for (let j = 0; j < ring.length; j++) {
        const lon = ring[j][0];
        const lat = ring[j][1];
        if (j > 0 && Math.abs(lon - ring[j - 1][0]) > 180) hasJump = true;
        const u = lonToU(lon);
        const v = latToV(lat);
        if (u < minU) minU = u;
        if (u > maxU) maxU = u;
        if (v < minV) minV = v;
        if (v > maxV) maxV = v;
        pts.push([u, v]);
      }
      if (!hasJump) out.push({ pts, minU, maxU, minV, maxV });
    }
    return out;
  }

  function buildVectorCache() {
    return {
      countries: _buildLayerCache(window.WORLD_MAP_POLYGONS),
      lakes: _buildLayerCache(window.WORLD_LAKES_POLYGONS),
      admin1: _buildLayerCache(window.WORLD_ADMIN1_LINES),
    };
  }

  // 离线矢量数据约 1.8MB，改成首次绘制地图时按需加载，避免拖慢首屏
  function loadWorldMapScript() {
    return new Promise((resolve, reject) => {
      const el = document.createElement("script");
      el.src = "/world_map.js?v=20";
      el.onload = () => resolve();
      el.onerror = () => reject(new Error("world_map.js 加载失败"));
      document.head.appendChild(el);
    });
  }

  function ensureVectorCache() {
    if (vectorCache) return vectorCache;
    if (!vectorLoadStarted) {
      vectorLoadStarted = true;
      loadWorldMapScript()
        .then(() => {
          vectorCache = buildVectorCache();
          if (onVectorReady) onVectorReady();
        })
        .catch(() => {
          vectorLoadStarted = false;
        });
    }
    return null;
  }

  function setVectorReadyCallback(cb) {
    onVectorReady = cb;
    if (vectorCache && cb) cb();
  }

  function roundedRectPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + w - r, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + r);
    ctx.lineTo(x + w, y + h - r);
    ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    ctx.lineTo(x + r, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
  }

  function buildPolylineTrack(pts) {
    const lengths = [0];
    let total = 0;
    for (let i = 1; i < pts.length; i++) {
      total += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      lengths.push(total);
    }
    return { pts, lengths, total };
  }

  function interpolateTrack(track, progress) {
    const pts = track.pts;
    if (!pts || pts.length === 0) return { pt: [0, 0], angle: 0, segIdx: 0 };
    if (pts.length === 1) return { pt: pts[0], angle: 0, segIdx: 0 };
    const lengths = track.lengths;
    if (track.total < 1e-6) return { pt: pts[0], angle: 0, segIdx: 0 };
    const target = Math.max(0, Math.min(1, progress)) * track.total;
    let idx = 0;
    while (idx < lengths.length - 2 && lengths[idx + 1] < target) idx++;
    const segLen = Math.max(1e-6, lengths[idx + 1] - lengths[idx]);
    const frac = Math.max(0, Math.min(1, (target - lengths[idx]) / segLen));
    const x = pts[idx][0] + (pts[idx + 1][0] - pts[idx][0]) * frac;
    const y = pts[idx][1] + (pts[idx + 1][1] - pts[idx][1]) * frac;
    const pA = pts[Math.max(0, idx - 1)];
    const pB = pts[Math.min(pts.length - 1, idx + 2)];
    const angle = Math.atan2(pB[1] - pA[1], pB[0] - pA[0]);
    return { pt: [x, y], angle, segIdx: idx };
  }

  function computeScaleInfo(centerLat, zoom) {
    const metersPerPx = (156543.03392 * Math.cos(centerLat * RAD)) / Math.pow(2, zoom);
    const steps = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000, 1000000];
    let chosen = steps[steps.length - 1];
    for (const m of steps) {
      const px = m / Math.max(0.01, metersPerPx);
      if (px >= 48 && px <= 116) {
        chosen = m;
        break;
      }
    }
    return {
      label: chosen >= 1000 ? `${chosen / 1000} km` : `${chosen} m`,
      widthPx: Math.max(36, Math.min(120, chosen / Math.max(0.01, metersPerPx))),
    };
  }

  LW.geo = {
    TILE_SIZE,
    MAP_REF_CITIES,
    lonToU,
    latToV,
    uToLon,
    vToLat,
    haversineKm,
    outOfChinaGcjArea,
    wgs84ToGcj02,
    ensureVectorCache,
    hasVectorCache: () => Boolean(vectorCache),
    setVectorReadyCallback,
    roundedRectPath,
    buildPolylineTrack,
    interpolateTrack,
    computeScaleInfo,
  };
})();
