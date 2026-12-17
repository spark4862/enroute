// flight_map.js —— 专注航旅高精度画布渲染引擎与自由视角相机控制（依赖 geo_proj.js 与 tile_layer.js）

(function () {
  const LW = (window.LW = window.LW || {});
  const G = LW.geo;
  const T = LW.tiles;
  const TILE_SIZE = G.TILE_SIZE;

  const VALID_STYLES = new Set(["amap_vec", "amap_sat"]);
  const savedStyle = typeof localStorage !== "undefined" ? localStorage.getItem("lw_map_style") : null;
  // 用户未显式选择底图时，跟随界面主题，避免浅色主题配卫星底图或深色主题配浅色底图
  const defaultStyle = document.documentElement.getAttribute("data-theme") === "dark" ? "amap_sat" : "amap_vec";

  window.MapCamera = {
    mode: "fit", // "fit" | "follow" | "manual"
    useTiles: typeof localStorage !== "undefined" ? localStorage.getItem("lw_map_tiles") !== "0" : true,
    tileStyle: savedStyle && VALID_STYLES.has(savedStyle) ? savedStyle : defaultStyle,
    centerU: G.lonToU(118.8),
    centerV: G.latToV(35.0),
    zoom: 5.5,
    followZoom: null,
    lastTripKey: "",
  };

  // 瓦片异步到货、离线矢量就绪或瓦片失败回退时递增，用于让静态底图缓存失效并重绘。
  // 同一帧内可能连续到货多片瓦片，合并成每帧一次失效后再触发回调，避免无效重绘。
  let tileEpoch = 0;
  let tileEpochPending = false;
  let mapRedrawCb = null;

  function bumpTileEpoch() {
    if (tileEpochPending) return;
    tileEpochPending = true;
    requestAnimationFrame(() => {
      tileEpochPending = false;
      tileEpoch += 1;
      mapRedrawCb?.();
    });
  }

  G.setVectorReadyCallback?.(bumpTileEpoch);
  T.setTileFailedCallback?.(bumpTileEpoch);

  window.setMapTileCallback = (cb) => {
    mapRedrawCb = cb;
    T.setTileLoadedCallback(bumpTileEpoch);
  };

  window.setMapTileStyle = function (style) {
    if (!VALID_STYLES.has(style)) return window.MapCamera.tileStyle;
    window.MapCamera.tileStyle = style;
    window.MapCamera.useTiles = true;
    if (typeof localStorage !== "undefined") {
      localStorage.setItem("lw_map_style", style);
      localStorage.setItem("lw_map_tiles", "1");
    }
    return style;
  };

  window.panMapBy = function (dx, dy) {
    const cam = window.MapCamera;
    const W = TILE_SIZE * Math.pow(2, cam.zoom);
    cam.mode = "manual";
    cam.centerU -= dx / W;
    cam.centerV = Math.max(0.05, Math.min(0.95, cam.centerV - dy / W));
  };

  window.zoomMapAt = function (dz, canvas, px, py) {
    const cam = window.MapCamera;
    const rect = canvas ? canvas.getBoundingClientRect() : { width: 1000, height: 600 };
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    const mx = px ?? cx;
    const my = py ?? cy;

    const wOld = TILE_SIZE * Math.pow(2, cam.zoom);
    const uCursor = cam.centerU + (mx - cx) / wOld;
    const vCursor = cam.centerV + (my - cy) / wOld;

    cam.zoom = Math.max(1.6, Math.min(cam.useTiles ? 17.5 : 11.5, cam.zoom + dz));
    const wNew = TILE_SIZE * Math.pow(2, cam.zoom);
    if (cam.mode === "fit") cam.mode = "manual";
    if (cam.mode === "manual") {
      cam.centerU = uCursor - (mx - cx) / wNew;
      cam.centerV = Math.max(0.05, Math.min(0.95, cam.centerV - (my - cy) / wNew));
    }
  };

  window.setMapCameraMode = function (mode) {
    const cam = window.MapCamera;
    cam.mode = mode;
    // 目标缩放交给渲染管线缓动过渡，不在这里直接改 zoom
    cam.followZoom = mode === "follow" && cam.zoom < 7.5 ? 8.8 : null;
  };

  window.toggleMapTiles = function () {
    window.MapCamera.useTiles = !window.MapCamera.useTiles;
    if (typeof localStorage !== "undefined") {
      localStorage.setItem("lw_map_tiles", window.MapCamera.useTiles ? "1" : "0");
    }
    return window.MapCamera.useTiles;
  };

  // --- 几何与相机缓存 ---

  // 行程几何每轮轮询都会重新反序列化，这里按内容指纹复用投影结果与累计长度。
  // 指纹覆盖全部坐标（1e-6 度精度，约 0.1 米），避免只采样首尾时中段变化命中旧缓存。
  function geomFingerprint(geom, useGcj) {
    let h = 2166136261 ^ (useGcj ? 1 : 0);
    for (let i = 0; i < geom.length; i++) {
      const pt = geom[i];
      h = Math.imul(h ^ Math.round(pt[0] * 1e6), 16777619);
      h = Math.imul(h ^ Math.round(pt[1] * 1e6), 16777619);
    }
    return `${useGcj ? "gcj" : "wgs"}|${geom.length}|${h >>> 0}`;
  }

  const trackCache = { raw: null, gcj: null };

  function getTrack(geom, useGcj) {
    const fp = geomFingerprint(geom, useGcj);
    const cached = useGcj ? trackCache.gcj : trackCache.raw;
    if (cached && cached.fp === fp) return cached;

    const pts = geom.map(([lo, la]) => {
      const [glon, glat] = useGcj ? G.wgs84ToGcj02(lo, la) : [lo, la];
      return [G.lonToU(glon), G.latToV(glat)];
    });
    const track = G.buildPolylineTrack(pts);
    track.fp = fp;
    if (useGcj) trackCache.gcj = track;
    else trackCache.raw = track;
    return track;
  }

  function computeFitCameraFromUV(uvPts, cw, ch, vt) {
    let minU = 1, maxU = 0, minV = 1, maxV = 0;
    for (const [u, v] of uvPts) {
      if (u < minU) minU = u;
      if (u > maxU) maxU = u;
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    }
    const minSpanU = (vt === "highway" ? 1.8 : vt === "hsr" ? 3.2 : 16) / 360;
    const spanU = Math.max(minSpanU, (maxU - minU) * 1.48);
    const spanV = Math.max(minSpanU * 0.55, (maxV - minV) * 1.68);
    const zoom = Math.max(
      1.8,
      Math.min(14.5, Math.log2(Math.min(Math.max(220, cw - 110) / spanU, Math.max(180, ch - 190) / spanV) / TILE_SIZE))
    );
    return {
      centerU: (minU + maxU) / 2,
      centerV: (minV + maxV) / 2 + 48 / (TILE_SIZE * Math.pow(2, zoom)),
      zoom,
    };
  }

  const fitCache = { raw: { key: "", cam: null }, gcj: { key: "", cam: null } };

  function getFitCamera(track, cw, ch, vt, useGcj) {
    const slot = useGcj ? fitCache.gcj : fitCache.raw;
    const key = `${track.fp}|${cw}x${ch}|${vt}`;
    if (slot.key !== key) {
      slot.key = key;
      slot.cam = computeFitCameraFromUV(track.pts, cw, ch, vt);
    }
    return slot.cam;
  }

  const projCache = { key: "", pts: null };

  // 相机在 fit / follow 之间切换时做 320ms 缓动，避免瞬移丢失方位感；manual 模式保持用户操作不被覆盖
  const camAnim = { active: false, from: null, startedAt: 0, duration: 320, lastMode: "" };

  function applyCamera(cam, target, nowMs) {
    if (cam.mode === "manual") {
      camAnim.active = false;
      camAnim.lastMode = cam.mode;
      cam.followZoom = null;
      return;
    }
    if (camAnim.lastMode !== cam.mode) {
      camAnim.lastMode = cam.mode;
      camAnim.active = true;
      camAnim.from = { centerU: cam.centerU, centerV: cam.centerV, zoom: cam.zoom };
      camAnim.startedAt = nowMs;
    }
    if (!camAnim.active) {
      // follow 模式下航行位移在单帧内通常不足 0.01px，加 1px 死区滞回避免 60fps 持续击穿离屏底图与投影缓存
      if (cam.mode === "follow") {
        const wPx = TILE_SIZE * Math.pow(2, target.zoom);
        const movedPx = Math.hypot((target.centerU - cam.centerU) * wPx, (target.centerV - cam.centerV) * wPx);
        if (movedPx < 1.0 && Math.abs(target.zoom - cam.zoom) < 1e-4) {
          return;
        }
      }
      cam.centerU = target.centerU;
      cam.centerV = target.centerV;
      cam.zoom = target.zoom;
      return;
    }
    const t = Math.min(1, (nowMs - camAnim.startedAt) / camAnim.duration);
    const e = t * t * (3 - 2 * t);
    cam.centerU = camAnim.from.centerU + (target.centerU - camAnim.from.centerU) * e;
    cam.centerV = camAnim.from.centerV + (target.centerV - camAnim.from.centerV) * e;
    cam.zoom = camAnim.from.zoom + (target.zoom - camAnim.from.zoom) * e;
    if (t >= 1) {
      camAnim.active = false;
      cam.followZoom = null;
    }
  }

  function smoothCurve(t) {
    const c = Math.max(0, Math.min(1, t));
    return c * c * (3 - 2 * c);
  }

  // 起降 / 进出站阶段用缓动曲线还原速度与高度变化，巡航段加一点轻微抖动让读数更像仪表
  function cruiseReadouts(vt, p, baseSpeed) {
    if (vt === "flight") {
      const climb = p < 0.1 ? smoothCurve(p / 0.1) : p > 0.88 ? smoothCurve((1 - p) / 0.12) : 1;
      const alt = Math.round(10600 * climb + (climb >= 1 ? Math.sin(p * 42) * 60 : 0));
      const speed = Math.round(baseSpeed * (0.35 + 0.65 * climb) + (climb >= 1 ? Math.sin(p * 57) * baseSpeed * 0.01 : 0));
      return { altM: Math.max(0, alt), speedKmh: Math.max(0, speed) };
    }
    if (vt === "hsr") {
      const run = p < 0.06 ? smoothCurve(p / 0.06) : p > 0.94 ? smoothCurve((1 - p) / 0.06) : 1;
      return { altM: 0, speedKmh: Math.round(baseSpeed * (0.5 + 0.5 * run) + (run >= 1 ? Math.sin(p * 63) * baseSpeed * 0.008 : 0)) };
    }
    return { altM: 0, speedKmh: Math.round(baseSpeed + Math.sin(p * 51) * baseSpeed * 0.012) };
  }

  function resolveFrameStyle(requestedStyle, geom, cam) {
    const req = VALID_STYLES.has(requestedStyle) ? requestedStyle : "amap_vec";
    const cLon = G.uToLon(cam.centerU);
    const cLat = G.vToLat(cam.centerV);
    const routeOutside =
      geom.length >= 2 &&
      (G.outOfChinaGcjArea(geom[0][0], geom[0][1]) || G.outOfChinaGcjArea(geom[geom.length - 1][0], geom[geom.length - 1][1]));
    if (routeOutside || G.outOfChinaGcjArea(cLon, cLat)) {
      return req === "amap_sat"
        ? { frameStyle: "esri_sat", useGcj: false, isDark: true }
        : { frameStyle: "esri_street", useGcj: false, isDark: false };
    }
    return { frameStyle: req, useGcj: true, isDark: req === "amap_sat" };
  }

  // --- 静态底图层（背景 + 离线路网 + 在线瓦片） ---

  function paintMapBackground(ctx, cw, ch, isDarkMap, frameStyle) {
    const bgGrad = ctx.createLinearGradient(0, 0, cw, ch);
    if (!isDarkMap) {
      bgGrad.addColorStop(0, "#cfe6f8");
      bgGrad.addColorStop(1, "#dfeffc");
    } else if (frameStyle === "amap_sat" || frameStyle === "esri_sat") {
      bgGrad.addColorStop(0, "#0b1f2c");
      bgGrad.addColorStop(1, "#102a36");
    } else {
      bgGrad.addColorStop(0, "#071122");
      bgGrad.addColorStop(1, "#0d1b33");
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, cw, ch);
  }

  function drawVectorPolygons(ctx, uvToScreen, bounds, isDarkMap) {
    const vcache = G.ensureVectorCache();
    if (!vcache) return;
    function paint(items, fillColor, strokeColor, lineWidth, fill) {
      if (fill) ctx.fillStyle = fillColor;
      if (strokeColor) {
        ctx.strokeStyle = strokeColor;
        ctx.lineWidth = lineWidth;
      }
      for (let i = 0; i < items.length; i++) {
        const item = items[i];
        if (item.maxU < bounds.minU || item.minU > bounds.maxU || item.maxV < bounds.minV || item.minV > bounds.maxV) continue;
        const pts = item.pts;
        ctx.beginPath();
        let lx = -99999, ly = -99999;
        for (let j = 0; j < pts.length; j++) {
          const [sx, sy] = uvToScreen(pts[j][0], pts[j][1]);
          if (j === 0) {
            ctx.moveTo(sx, sy);
            lx = sx;
            ly = sy;
          } else if (j === pts.length - 1 || Math.abs(sx - lx) + Math.abs(sy - ly) >= 1.2) {
            ctx.lineTo(sx, sy);
            lx = sx;
            ly = sy;
          }
        }
        if (fill) {
          ctx.closePath();
          ctx.fill();
        }
        if (strokeColor) ctx.stroke();
      }
    }

    if (!isDarkMap) {
      paint(vcache.countries, "#f4f5ef", "rgba(100, 116, 139, 0.35)", 1.0, true);
      paint(vcache.lakes, "#c8e3f8", "rgba(56, 189, 248, 0.35)", 0.8, true);
      paint(vcache.admin1, null, "rgba(100, 116, 139, 0.22)", 0.75, false);
    } else {
      paint(vcache.countries, "#14273e", "rgba(56, 189, 248, 0.28)", 1.0, true);
      paint(vcache.lakes, "#0a1c31", "rgba(56, 189, 248, 0.25)", 0.8, true);
      paint(vcache.admin1, null, "rgba(148, 163, 184, 0.16)", 0.75, false);
    }
  }

  function drawTiles(ctx, cam, dpr, styleInfo, bounds, uvToScreen) {
    if (!cam.useTiles) return 0;
    let zTile = Math.max(3, Math.min(18, Math.ceil(cam.zoom + (dpr > 1 ? 0.25 : 0))));
    while (zTile > 3) {
      const N = 1 << zTile;
      const cnt =
        (Math.floor(bounds.maxU * N) - Math.floor(bounds.minU * N) + 1) *
        (Math.min(N - 1, Math.floor(bounds.maxV * N)) - Math.max(0, Math.floor(bounds.minV * N)) + 1);
      if (cnt <= 48) break;
      zTile--;
    }
    const N = 1 << zTile;
    const txMin = Math.floor(bounds.minU * N);
    const txMax = Math.floor(bounds.maxU * N);
    const tyMin = Math.max(0, Math.floor(bounds.minV * N));
    const tyMax = Math.min(N - 1, Math.floor(bounds.maxV * N));

    let rendered = 0;
    ctx.save();
    for (let ty = tyMin; ty <= tyMax; ty++) {
      for (let tx = txMin; tx <= txMax; tx++) {
        if (styleInfo.frameStyle === "amap_sat") {
          const ok = T.drawTileWithFallback(ctx, "amap_sat_base", zTile, tx, ty, uvToScreen);
          T.drawTileWithFallback(ctx, "amap_sat_label", zTile, tx, ty, uvToScreen);
          if (ok) rendered++;
        } else if (styleInfo.frameStyle === "esri_sat") {
          const ok = T.drawTileWithFallback(ctx, "esri_sat", zTile, tx, ty, uvToScreen);
          T.drawTileWithFallback(ctx, "esri_sat_label", zTile, tx, ty, uvToScreen);
          if (ok) rendered++;
        } else if (T.drawTileWithFallback(ctx, styleInfo.frameStyle, zTile, tx, ty, uvToScreen)) {
          rendered++;
        }
      }
    }
    ctx.restore();
    return rendered;
  }

  // 底图只在相机、画布尺寸、底图风格或瓦片到货状态变化时重绘，其余帧直接整图贴回主画布
  const staticLayer = { canvas: null, key: "", tilesRendered: 0 };

  function drawStaticLayer(ctx, w, h, dpr, cw, ch, cam, styleInfo, bounds, uvToScreen) {
    const key = [
      w,
      h,
      dpr,
      cam.centerU,
      cam.centerV,
      cam.zoom,
      styleInfo.frameStyle,
      cam.useTiles ? 1 : 0,
      tileEpoch,
    ].join("|");

    if (staticLayer.key !== key) {
      if (!staticLayer.canvas) staticLayer.canvas = document.createElement("canvas");
      const sc = staticLayer.canvas;
      if (sc.width !== w || sc.height !== h) {
        sc.width = w;
        sc.height = h;
      }
      const sctx = sc.getContext("2d");
      sctx.save();
      sctx.scale(dpr, dpr);
      paintMapBackground(sctx, cw, ch, styleInfo.isDark, styleInfo.frameStyle);
      // 仅在关闭在线瓦片、已有矢量缓存或在线瓦片加载失败时才绘制/懒加载 1.8MB 离线矢量底图
      if (!cam.useTiles || G.hasVectorCache?.() || T.hasTileFailure?.()) {
        drawVectorPolygons(sctx, uvToScreen, bounds, styleInfo.isDark);
      }
      staticLayer.tilesRendered = drawTiles(sctx, cam, dpr, styleInfo, bounds, uvToScreen);
      sctx.restore();
      staticLayer.key = key;
    }

    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.drawImage(staticLayer.canvas, 0, 0);
    ctx.restore();
    return staticLayer.tilesRendered;
  }

  window.renderTransportMap = function (canvas, trip, progress, hsrNetwork, animTimeMs) {
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 20) return null;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(rect.width * dpr);
    const h = Math.round(rect.height * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }

    const activeTrip = trip || {
      id: "preview",
      vehicle_type: "hsr",
      geometry: [[116.3724, 39.8635], [121.3162, 31.1960]],
      waypoints: [
        { name: "北京南", lon: 116.3724, lat: 39.8635, km: 0, min: 0 },
        { name: "上海虹桥", lon: 121.3162, lat: 31.1960, km: 1318, min: 268 },
      ],
      total_km: 1318,
      total_seconds: 16080,
      cruise_speed_kmh: 295,
    };

    const vt = activeTrip.vehicle_type || "flight";
    const geom = activeTrip.geometry && activeTrip.geometry.length >= 2 ? activeTrip.geometry : [[116.3724, 39.8635], [121.3162, 31.1960]];
    const waypoints = activeTrip.waypoints || [];
    const p = Math.max(0, Math.min(1, progress));
    const cw = rect.width;
    const ch = rect.height;
    const cam = window.MapCamera;

    const tripKey = `${activeTrip.id || ""}_${activeTrip.route_code || ""}_${geom.length}`;
    if (tripKey !== cam.lastTripKey) {
      cam.lastTripKey = tripKey;
      cam.mode = "fit";
    }

    const nowMs = animTimeMs || Date.now();
    const rawTrack = getTrack(geom, false);
    let target;
    if (cam.mode === "fit") {
      target = getFitCamera(rawTrack, cw, ch, vt, false);
    } else if (cam.mode === "follow") {
      const uvRaw = G.interpolateTrack(rawTrack, p);
      const followZoom = cam.followZoom ?? cam.zoom;
      target = { centerU: uvRaw.pt[0], centerV: uvRaw.pt[1] + 52 / (TILE_SIZE * Math.pow(2, followZoom)), zoom: followZoom };
    } else {
      target = { centerU: cam.centerU, centerV: cam.centerV, zoom: cam.zoom };
    }

    const styleInfo = resolveFrameStyle(cam.tileStyle, geom, target);
    const useGcj = cam.useTiles && styleInfo.useGcj;
    const isDarkMap = styleInfo.isDark;

    const track = useGcj ? getTrack(geom, true) : rawTrack;
    const uvInterp = G.interpolateTrack(track, p);
    if (useGcj && cam.mode === "fit") {
      target = getFitCamera(track, cw, ch, vt, true);
    } else if (useGcj && cam.mode === "follow") {
      const followZoom = cam.followZoom ?? cam.zoom;
      target = { centerU: uvInterp.pt[0], centerV: uvInterp.pt[1] + 52 / (TILE_SIZE * Math.pow(2, followZoom)), zoom: followZoom };
    }

    applyCamera(cam, target, nowMs);

    const W = TILE_SIZE * Math.pow(2, cam.zoom);
    const cx = cw / 2;
    const cy = ch / 2;
    const uvToScreen = (u, v) => [cx + (u - cam.centerU) * W, cy + (v - cam.centerV) * W];
    const project = (lon, lat) => {
      const [glon, glat] = useGcj ? G.wgs84ToGcj02(lon, lat) : [lon, lat];
      return uvToScreen(G.lonToU(glon), G.latToV(glat));
    };
    const bounds = { minU: cam.centerU - cx / W - 0.02, maxU: cam.centerU + cx / W + 0.02, minV: cam.centerV - cy / W - 0.02, maxV: cam.centerV + cy / W + 0.02 };

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);

    const tilesRendered = drawStaticLayer(ctx, w, h, dpr, cw, ch, cam, styleInfo, bounds, uvToScreen);

    const projKey = `${track.fp}|${cam.centerU}|${cam.centerV}|${cam.zoom}|${cw}x${ch}`;
    if (projCache.key !== projKey) {
      projCache.key = projKey;
      projCache.pts = track.pts.map(([u, v]) => [cx + (u - cam.centerU) * W, cy + (v - cam.centerV) * W]);
    }

    LW.mapOverlay?.drawRouteAndOverlay(ctx, {
      vt,
      cam,
      cw,
      ch,
      isDarkMap,
      tilesRendered,
      hsrNetwork,
      projPts: projCache.pts,
      interp: { pt: uvToScreen(uvInterp.pt[0], uvInterp.pt[1]), angle: uvInterp.angle, segIdx: uvInterp.segIdx },
      waypoints,
      activeTrip,
      p,
      animTimeMs,
      project,
    });
    ctx.restore();

    const flownKm = (activeTrip.total_km || 0) * p;
    let nextStop = waypoints[waypoints.length - 1]?.name || "";
    for (const wp of waypoints) {
      if ((wp.km || 0) > flownKm + 0.5) {
        nextStop = wp.name;
        break;
      }
    }
    const totalKm = Math.round((activeTrip.total_km || 0) * 10) / 10;
    const doneKm = Math.round(flownKm * 10) / 10;
    const scaleInfo = G.computeScaleInfo(G.vToLat(cam.centerV), cam.zoom);

    return {
      totalKm,
      doneKm,
      remKm: Math.max(0, Math.round((totalKm - doneKm) * 10) / 10),
      ...cruiseReadouts(vt, p, activeTrip.cruise_speed_kmh || 100),
      nextStop,
      zoom: Math.round(cam.zoom * 10) / 10,
      scaleLabel: scaleInfo.label,
      frameStyle: styleInfo.frameStyle,
    };
  };
})();
