// flight_map.js —— 专注航旅高精度画布渲染引擎与自由视角相机控制（依赖 geo_proj.js 与 tile_layer.js）

(function () {
  const LW = (window.LW = window.LW || {});
  const G = LW.geo;
  const T = LW.tiles;
  const TILE_SIZE = G.TILE_SIZE;

  const VALID_STYLES = new Set(["amap_vec", "amap_sat"]);
  const savedStyle = typeof localStorage !== "undefined" ? localStorage.getItem("lw_map_style") : null;

  window.MapCamera = {
    mode: "fit", // "fit" | "follow" | "manual"
    useTiles: typeof localStorage !== "undefined" ? localStorage.getItem("lw_map_tiles") !== "0" : true,
    tileStyle: savedStyle && VALID_STYLES.has(savedStyle) ? savedStyle : "amap_vec",
    centerU: G.lonToU(118.8),
    centerV: G.latToV(35.0),
    zoom: 5.5,
    lastTripKey: "",
  };

  window.setMapTileCallback = (cb) => T.setTileLoadedCallback(cb);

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
      cam.centerV = Math.max(0.05, Math.min(0.95, vCursor - (my - cy) / wNew));
    }
  };

  window.setMapCameraMode = function (mode) {
    window.MapCamera.mode = mode;
    if (mode === "follow" && window.MapCamera.zoom < 7.5) {
      window.MapCamera.zoom = 8.8;
    }
  };

  window.toggleMapTiles = function () {
    window.MapCamera.useTiles = !window.MapCamera.useTiles;
    if (typeof localStorage !== "undefined") {
      localStorage.setItem("lw_map_tiles", window.MapCamera.useTiles ? "1" : "0");
    }
    return window.MapCamera.useTiles;
  };

  function computeFitCamera(geom, cw, ch, vt) {
    let minU = 1, maxU = 0, minV = 1, maxV = 0;
    for (const [lo, la] of geom) {
      const u = G.lonToU(lo);
      const v = G.latToV(la);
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
        : { frameStyle: "voyager", useGcj: false, isDark: false };
    }
    return { frameStyle: req, useGcj: true, isDark: req === "amap_sat" };
  }

  function drawVectorLayers(ctx, uvToScreen, bounds, cw, ch, isDarkMap, frameStyle) {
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

    const vcache = G.ensureVectorCache();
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
        } else if (T.drawTileWithFallback(ctx, styleInfo.frameStyle, zTile, tx, ty, uvToScreen)) {
          rendered++;
        }
      }
    }
    ctx.restore();
    return rendered;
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

    if (cam.mode === "fit") {
      Object.assign(cam, computeFitCamera(geom, cw, ch, vt));
    } else if (cam.mode === "follow") {
      const uvRaw = G.interpolatePolyline(geom.map(([lo, la]) => [G.lonToU(lo), G.latToV(la)]), p);
      cam.centerU = uvRaw.pt[0];
      cam.centerV = uvRaw.pt[1] + 52 / (TILE_SIZE * Math.pow(2, cam.zoom));
    }

    const styleInfo = resolveFrameStyle(cam.tileStyle, geom, cam);
    const useGcj = cam.useTiles && styleInfo.useGcj;
    const isDarkMap = styleInfo.isDark;

    const geoToUV = (lon, lat) => {
      const [glon, glat] = useGcj ? G.wgs84ToGcj02(lon, lat) : [lon, lat];
      return [G.lonToU(glon), G.latToV(glat)];
    };

    const uvInterp = G.interpolatePolyline(geom.map(([lo, la]) => geoToUV(lo, la)), p);
    if (useGcj && cam.mode === "fit") {
      Object.assign(cam, computeFitCamera(geom.map(([lo, la]) => G.wgs84ToGcj02(lo, la)), cw, ch, vt));
    } else if (useGcj && cam.mode === "follow") {
      cam.centerU = uvInterp.pt[0];
      cam.centerV = uvInterp.pt[1] + 52 / (TILE_SIZE * Math.pow(2, cam.zoom));
    }

    const W = TILE_SIZE * Math.pow(2, cam.zoom);
    const cx = cw / 2;
    const cy = ch / 2;
    const uvToScreen = (u, v) => [cx + (u - cam.centerU) * W, cy + (v - cam.centerV) * W];
    const project = (lon, lat) => uvToScreen(...geoToUV(lon, lat));
    const bounds = { minU: cam.centerU - cx / W - 0.02, maxU: cam.centerU + cx / W + 0.02, minV: cam.centerV - cy / W - 0.02, maxV: cam.centerV + cy / W + 0.02 };

    const ctx = canvas.getContext("2d");
    ctx.save();
    ctx.scale(dpr, dpr);

    drawVectorLayers(ctx, uvToScreen, bounds, cw, ch, isDarkMap, styleInfo.frameStyle);
    const tilesRendered = drawTiles(ctx, cam, dpr, styleInfo, bounds, uvToScreen);
    LW.mapOverlay?.drawRouteAndOverlay(ctx, {
      vt,
      cam,
      cw,
      ch,
      isDarkMap,
      tilesRendered,
      hsrNetwork,
      geom,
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
      altM: vt === "flight" ? (p < 0.08 ? Math.round((p / 0.08) * 10600) : p > 0.9 ? Math.round(((1 - p) / 0.1) * 10600) : 10600) : 0,
      speedKmh: Math.round(activeTrip.cruise_speed_kmh || 100),
      nextStop,
      zoom: Math.round(cam.zoom * 10) / 10,
      scaleLabel: scaleInfo.label,
      frameStyle: styleInfo.frameStyle,
    };
  };
})();
