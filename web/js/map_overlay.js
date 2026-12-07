// web/js/map_overlay.js —— 地图画布载具轮廓、路网轨迹、参考城市与枢纽标签绘制层（依赖 geo_proj.js）

(function () {
  const LW = (window.LW = window.LW || {});
  const G = LW.geo;

  const VEHICLE_PALETTES = {
    hsr: { primary: "#ea580c", end: "#0284c7", glow: "rgba(249, 115, 22, 0.28)" },
    highway: { primary: "#059669", end: "#10b981", glow: "rgba(16, 185, 129, 0.28)" },
    flight: { primary: "#0284c7", end: "#10b981", glow: "rgba(14, 165, 233, 0.28)" },
  };

  function tracePoints(ctx, pts, uptoIdx = pts.length - 1, tailPt = null) {
    ctx.beginPath();
    const last = Math.min(pts.length - 1, uptoIdx);
    for (let i = 0; i <= last; i++) {
      if (i === 0) ctx.moveTo(pts[i][0], pts[i][1]);
      else ctx.lineTo(pts[i][0], pts[i][1]);
    }
    if (tailPt) ctx.lineTo(tailPt[0], tailPt[1]);
  }

  function drawVehicleIcon(ctx, vt, curPt, angle) {
    const pal = VEHICLE_PALETTES[vt] || VEHICLE_PALETTES.flight;
    ctx.save();
    ctx.translate(curPt[0], curPt[1]);
    ctx.rotate(angle);

    const glow = ctx.createRadialGradient(0, 0, 2, 0, 0, 24);
    glow.addColorStop(0, pal.glow.replace("0.28", "0.52"));
    glow.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(0, 0, 24, 0, Math.PI * 2);
    ctx.fill();

    if (vt === "hsr") {
      ctx.fillStyle = "#ffffff";
      ctx.strokeStyle = "#d97706";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(16, 0);
      ctx.quadraticCurveTo(10, -4.8, 2, -4.8);
      ctx.lineTo(-15, -4.8);
      ctx.lineTo(-15, 4.8);
      ctx.lineTo(2, 4.8);
      ctx.quadraticCurveTo(10, 4.8, 16, 0);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#0f172a";
      G.roundedRectPath(ctx, 5, -2.5, 5, 5, 1.5);
      ctx.fill();
    } else if (vt === "highway") {
      const beam = ctx.createLinearGradient(8, 0, 30, 0);
      beam.addColorStop(0, "rgba(250, 204, 21, 0.55)");
      beam.addColorStop(1, "rgba(250, 204, 21, 0)");
      ctx.fillStyle = beam;
      ctx.beginPath();
      ctx.moveTo(8, -2.5);
      ctx.lineTo(30, -10);
      ctx.lineTo(30, 10);
      ctx.lineTo(8, 2.5);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = "#10b981";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.4;
      G.roundedRectPath(ctx, -10, -5.0, 20, 10.0, 3);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#064e3b";
      ctx.fillRect(-3, -3.4, 7, 6.8);
    } else {
      ctx.fillStyle = "#ffffff";
      ctx.strokeStyle = "#0284c7";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(15, 0);
      ctx.lineTo(5, 2.3);
      ctx.lineTo(-4, 13.5);
      ctx.lineTo(-7.5, 13.5);
      ctx.lineTo(-2, 2.3);
      ctx.lineTo(-10, 1.9);
      ctx.lineTo(-14.5, 5.8);
      ctx.lineTo(-16.5, 5.8);
      ctx.lineTo(-14, 0);
      ctx.lineTo(-16.5, -5.8);
      ctx.lineTo(-14.5, -5.8);
      ctx.lineTo(-10, -1.9);
      ctx.lineTo(-2, -2.3);
      ctx.lineTo(-7.5, -13.5);
      ctx.lineTo(-4, -13.5);
      ctx.lineTo(5, -2.3);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawRouteAndOverlay(ctx, { vt, cam, cw, ch, isDarkMap, tilesRendered, hsrNetwork, geom, waypoints, activeTrip, p, animTimeMs, project }) {
    const pal = VEHICLE_PALETTES[vt] || VEHICLE_PALETTES.flight;

    if (vt === "hsr" && Array.isArray(hsrNetwork)) {
      ctx.save();
      ctx.strokeStyle = isDarkMap ? "rgba(245, 158, 11, 0.34)" : "rgba(217, 119, 6, 0.28)";
      ctx.lineWidth = Math.max(1.5, Math.min(3.2, cam.zoom * 0.22));
      ctx.lineJoin = "round";
      for (const line of hsrNetwork) {
        if (!line || line.length < 2) continue;
        tracePoints(ctx, line.map(([lo, la]) => project(lo, la)));
        ctx.stroke();
      }
      ctx.restore();
    }

    const projPts = geom.map(([lo, la]) => project(lo, la));
    const firstPt = projPts[0];
    const lastPt = projPts[projPts.length - 1];

    if (tilesRendered === 0 || cam.zoom < 5.6) {
      ctx.font = '11px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';
      ctx.textBaseline = "middle";
      for (const c of G.MAP_REF_CITIES) {
        const [rx, ry] = project(c.lon, c.lat);
        if (rx < 40 || rx > cw - 40 || ry < 56 || ry > ch - 44) continue;
        if (Math.hypot(rx - firstPt[0], ry - firstPt[1]) < 46 || Math.hypot(rx - lastPt[0], ry - lastPt[1]) < 46) continue;
        if (waypoints.some((wp) => Math.hypot(project(wp.lon, wp.lat)[0] - rx, project(wp.lon, wp.lat)[1] - ry) < 38)) continue;
        ctx.fillStyle = isDarkMap ? "rgba(253, 224, 71, 0.65)" : "rgba(2, 132, 199, 0.65)";
        ctx.beginPath();
        ctx.arc(rx, ry, 2.3, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = isDarkMap ? "rgba(226, 232, 240, 0.85)" : "rgba(30, 41, 59, 0.85)";
        ctx.fillText(c.name, rx + 6, ry);
      }
    }

    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (vt === "highway") {
      ctx.strokeStyle = isDarkMap ? "rgba(15, 23, 42, 0.88)" : "rgba(6, 78, 59, 0.72)";
      ctx.lineWidth = 7.0;
      tracePoints(ctx, projPts);
      ctx.stroke();
      ctx.strokeStyle = isDarkMap ? "rgba(148, 163, 184, 0.52)" : "rgba(255, 255, 255, 0.9)";
      ctx.lineWidth = 3.2;
      tracePoints(ctx, projPts);
      ctx.stroke();
      ctx.strokeStyle = "rgba(16, 185, 129, 0.65)";
      ctx.lineWidth = 1.2;
      ctx.setLineDash([7, 7]);
      tracePoints(ctx, projPts);
      ctx.stroke();
    } else if (vt === "hsr") {
      ctx.strokeStyle = isDarkMap ? "rgba(15, 23, 42, 0.85)" : "rgba(124, 45, 18, 0.55)";
      ctx.lineWidth = 5.4;
      tracePoints(ctx, projPts);
      ctx.stroke();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2.6;
      tracePoints(ctx, projPts);
      ctx.stroke();
      ctx.strokeStyle = isDarkMap ? "#f59e0b" : "#c2410c";
      ctx.lineWidth = 2.6;
      ctx.setLineDash([8, 8]);
      tracePoints(ctx, projPts);
      ctx.stroke();
    } else {
      ctx.strokeStyle = isDarkMap ? "rgba(186, 230, 253, 0.5)" : "rgba(2, 132, 199, 0.45)";
      ctx.lineWidth = 2.4;
      ctx.setLineDash([7, 6]);
      tracePoints(ctx, projPts);
      ctx.stroke();
    }
    ctx.restore();

    const interp = G.interpolatePolyline(projPts, p);
    const curPt = interp.pt;
    if (p > 0.001) {
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = pal.glow;
      ctx.lineWidth = 9.5;
      tracePoints(ctx, projPts, interp.segIdx, curPt);
      ctx.stroke();

      const grad = ctx.createLinearGradient(firstPt[0], firstPt[1], curPt[0], curPt[1]);
      grad.addColorStop(0, pal.primary);
      grad.addColorStop(1, pal.end);
      ctx.strokeStyle = grad;
      ctx.lineWidth = 3.8;
      tracePoints(ctx, projPts, interp.segIdx, curPt);
      ctx.stroke();
      ctx.restore();
    }

    const pulse = ((animTimeMs || Date.now()) % 2200) / 2200;
    const placedBoxes = [];
    const flownKm = (activeTrip.total_km || 0) * p;
    if (waypoints.length >= 2) {
      const wpScreen = waypoints.map((wp, idx) => {
        const [wx, wy] = project(wp.lon, wp.lat);
        return { wp, idx, wx, wy, isEnd: idx === 0 || idx === waypoints.length - 1 };
      });
      const ordered = [...wpScreen.filter((x) => x.isEnd), ...wpScreen.filter((x) => !x.isEnd)];
      for (const item of ordered) {
        const passed = flownKm >= (item.wp.km || 0) - 0.1;
        const col = item.idx === waypoints.length - 1 ? pal.end : pal.primary;
        ctx.save();
        if (item.isEnd) {
          ctx.strokeStyle = col;
          ctx.globalAlpha = (1 - pulse) * 0.55;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.arc(item.wx, item.wy, 6 + pulse * 13, 0, Math.PI * 2);
          ctx.stroke();
          ctx.globalAlpha = 1;
        }
        ctx.fillStyle = item.isEnd || passed ? col : isDarkMap ? "#0f172a" : "#ffffff";
        ctx.beginPath();
        ctx.arc(item.wx, item.wy, item.isEnd ? 5.6 : 4.0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = item.isEnd ? "#ffffff" : col;
        ctx.lineWidth = 1.8;
        ctx.stroke();

        if (item.isEnd || cam.zoom >= 5.6) {
          ctx.font = `${item.isEnd ? "600 12px" : "600 11px"} -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif`;
          const bw = ctx.measureText(item.wp.name).width + 12;
          const bh = 20;
          const dirs = [[item.wx + 9, item.wy - 22], [item.wx - bw - 9, item.wy - 22], [item.wx + 9, item.wy + 6], [item.wx - bw - 9, item.wy + 6]];
          let chosen = dirs[0];
          let overlap = true;
          for (const [bx, by] of dirs) {
            if (bx < 8 || bx + bw > cw - 8 || by < 48 || by + bh > ch - 26) continue;
            if (!placedBoxes.some((o) => !(bx + bw + 4 < o.x || bx > o.x + o.w + 4 || by + bh + 4 < o.y || by > o.y + o.h + 4))) {
              chosen = [bx, by];
              overlap = false;
              break;
            }
          }
          if (!overlap || item.isEnd) {
            placedBoxes.push({ x: chosen[0], y: chosen[1], w: bw, h: bh });
            ctx.fillStyle = isDarkMap ? "rgba(6, 13, 28, 0.86)" : "rgba(255, 255, 255, 0.94)";
            G.roundedRectPath(ctx, chosen[0], chosen[1], bw, bh, 6);
            ctx.fill();
            ctx.strokeStyle = isDarkMap ? "rgba(148, 163, 184, 0.35)" : "rgba(15, 23, 42, 0.16)";
            ctx.lineWidth = 1;
            ctx.stroke();
            ctx.fillStyle = isDarkMap ? (passed || item.isEnd ? "#f8fafc" : "#cbd5e1") : passed || item.isEnd ? "#0f172a" : "#475569";
            ctx.textBaseline = "middle";
            ctx.fillText(item.wp.name, chosen[0] + 6, chosen[1] + 10);
          }
        }
        ctx.restore();
      }
    }

    drawVehicleIcon(ctx, vt, curPt, interp.angle);
  }

  LW.mapOverlay = { drawRouteAndOverlay, drawVehicleIcon };
})();
