// web/js/tile_layer.js —— 在线高清瓦片 LRU 缓存、URL 构造与父瓦片平滑过渡

(function () {
  const LW = (window.LW = window.LW || {});
  const TILE_CACHE = new Map();
  const MAX_TILES = 450;
  let onLoadedCb = null;
  let onFailedCb = null;
  let anyTileFailed = false;

  function buildTileUrl(style, z, x, y) {
    const sAmap = ((x + y) % 4) + 1;
    switch (style) {
      case "amap_vec":
        return `https://wprd0${sAmap}.is.autonavi.com/appmaptile?x=${x}&y=${y}&z=${z}&lang=zh_cn&size=1&scl=2&style=7`;
      case "amap_sat_base":
        return `https://webst0${sAmap}.is.autonavi.com/appmaptile?style=6&x=${x}&y=${y}&z=${z}`;
      case "amap_sat_label":
        return `https://wprd0${sAmap}.is.autonavi.com/appmaptile?x=${x}&y=${y}&z=${z}&lang=zh_cn&size=1&scl=2&style=8&ltype=11`;
      case "esri_sat":
        return "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
          .replace("{z}", z).replace("{y}", y).replace("{x}", x);
      case "esri_sat_label":
        return "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}"
          .replace("{z}", z).replace("{y}", y).replace("{x}", x);
      case "esri_street":
      default:
        return "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"
          .replace("{z}", z).replace("{y}", y).replace("{x}", x);
    }
  }

  function getOrLoadTile(style, z, x, y) {
    if (typeof Image === "undefined") return null;
    const maxN = 1 << z;
    if (y < 0 || y >= maxN) return null;
    const wx = ((x % maxN) + maxN) % maxN;
    const key = `${style}/${z}/${wx}/${y}`;
    let entry = TILE_CACHE.get(key);
    if (entry) {
      TILE_CACHE.delete(key);
      TILE_CACHE.set(key, entry);
      return entry;
    }

    const img = new Image();
    entry = { img, loaded: false, failed: false, z, x: wx, y };
    img.onload = () => {
      entry.loaded = true;
      if (onLoadedCb) onLoadedCb();
    };
    img.onerror = () => {
      entry.failed = true;
      if (!anyTileFailed) {
        anyTileFailed = true;
        if (onFailedCb) onFailedCb();
      }
    };
    img.src = buildTileUrl(style, z, wx, y);

    TILE_CACHE.set(key, entry);
    if (TILE_CACHE.size > MAX_TILES) {
      TILE_CACHE.delete(TILE_CACHE.keys().next().value);
    }
    return entry;
  }

  function drawTileWithFallback(ctx, layerKey, zTile, tx, ty, uvToScreen) {
    const N = 1 << zTile;
    const [sx, sy] = uvToScreen(tx / N, ty / N);
    const [sx2, sy2] = uvToScreen((tx + 1) / N, (ty + 1) / N);
    const tileW = sx2 - sx;
    const tileH = sy2 - sy;

    const entry = getOrLoadTile(layerKey, zTile, tx, ty);
    if (entry && entry.loaded && !entry.failed) {
      ctx.drawImage(entry.img, sx, sy, tileW + 0.65, tileH + 0.65);
      return true;
    }

    for (let step = 1; step <= 3 && zTile - step >= 2; step++) {
      const pz = zTile - step;
      const pN = 1 << pz;
      const ptx = (((tx >> step) % pN) + pN) % pN;
      const pty = ty >> step;
      const parent = TILE_CACHE.get(`${layerKey}/${pz}/${ptx}/${pty}`);
      if (parent && parent.loaded && !parent.failed) {
        const div = 1 << step;
        const srcW = parent.img.width / div;
        const srcH = parent.img.height / div;
        ctx.drawImage(
          parent.img,
          (((tx % div) + div) % div) * srcW,
          (ty % div) * srcH,
          srcW,
          srcH,
          sx,
          sy,
          tileW + 0.65,
          tileH + 0.65
        );
        return true;
      }
    }
    return false;
  }

  LW.tiles = {
    drawTileWithFallback,
    hasTileFailure: () => anyTileFailed,
    setTileLoadedCallback(cb) {
      onLoadedCb = cb;
    },
    setTileFailedCallback(cb) {
      onFailedCb = cb;
    },
  };
})();
