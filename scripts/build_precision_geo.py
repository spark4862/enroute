#!/usr/bin/env python3
"""build_precision_geo.py —— 从 OpenStreetMap Overpass/Nominatim 与 OSRM 抓取并校验高精度站点、铁轨与路网，生成 backend/geo_data.json。"""

from __future__ import annotations

import heapq
import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from transport import haversine_km, polyline_km, simplify_dp  # noqa: E402

OUT_PATH = BACKEND_DIR / "geo_data.json"
CACHE_DIR = ROOT_DIR / "data" / "geo_build_cache"

OVERPASS_URLS = [
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]

# 所有需要精确坐标的中国高铁站（含中间停靠大站与廊道控制站）
SEED_HSR_STATIONS: dict[str, tuple[float, float]] = {
    "北京南": (116.379, 39.865),
    "北京西": (116.321, 39.895),
    "廊坊": (116.703, 39.508),
    "天津": (117.210, 39.135),
    "天津西": (117.163, 39.157),
    "天津南": (117.058, 39.056),
    "沧州西": (116.760, 38.306),
    "德州东": (116.456, 37.409),
    "济南西": (116.890, 36.667),
    "泰安": (117.024, 36.178),
    "曲阜东": (117.065, 35.554),
    "枣庄": (117.295, 34.819),
    "徐州东": (117.302, 34.268),
    "宿州东": (117.245828, 33.677243),
    "蚌埠南": (117.441, 32.902),
    "滁州": (118.299, 32.228),
    "南京南": (118.798, 31.969),
    "镇江南": (119.442, 32.155),
    "丹阳北": (119.634, 32.025),
    "常州北": (119.956, 31.853),
    "无锡东": (120.464, 31.594),
    "苏州北": (120.643, 31.422),
    "昆山南": (120.953, 31.357),
    "上海虹桥": (121.316, 31.196),
    "嘉兴南": (120.807, 30.692),
    "杭州东": (120.213, 30.291),
    "金华": (119.634, 29.106),
    "上饶": (117.959, 28.487),
    "南昌西": (115.792, 28.622),
    "新余北": (114.891326, 27.915231),
    "石家庄": (114.484, 38.009),
    "保定东": (115.565, 38.867),
    "邯郸东": (114.544, 36.615),
    "安阳东": (114.432, 36.090),
    "郑州东": (113.778, 34.759),
    "驻马店西": (113.972, 32.990),
    "信阳东": (114.139, 32.164),
    "武汉": (114.424, 30.607),
    "咸宁北": (114.289, 29.882),
    "岳阳东": (113.184, 29.365),
    "长沙南": (113.065, 28.147),
    "株洲西": (113.068, 27.795),
    "衡阳东": (112.695, 26.890),
    "郴州西": (112.964531, 25.739132),
    "韶关": (113.529, 24.754),
    "广州南": (113.269, 22.989),
    "虎门": (113.674, 22.861),
    "深圳北": (114.029, 22.610),
    "怀化南": (110.025, 27.515),
    "凯里南": (107.884280, 26.517660),
    "贵阳北": (106.674, 26.620),
    "安顺西": (105.872345, 26.202134),
    "曲靖北": (103.781261, 25.592489),
    "昆明南": (102.861, 24.868),
    "成都东": (104.141, 30.630),
    "资阳北": (104.645, 30.155),
    "内江北": (105.059, 29.622),
    "永川东": (105.948, 29.368),
    "重庆西": (106.437, 29.498),
    "西安北": (108.938, 34.376),
    "洛阳龙门": (112.459, 34.591),
    "商丘": (115.657, 34.455),
    "汉中": (107.022, 33.084),
    "广元": (105.809, 32.429),
    "绵阳": (104.725, 31.464),
    "合肥南": (117.289, 31.798),
    "宜昌东": (111.366, 30.659),
    "恩施": (109.490, 30.340),
}

# 民航机场代码 + 精确名/OSM 搜索提示 + 现有坐标基准
SEED_AIRPORTS: dict[str, dict[str, Any]] = {
    "SHA": {"name": "上海虹桥", "query": "上海虹桥国际机场", "lon": 121.336, "lat": 31.198},
    "PVG": {"name": "上海浦东", "query": "上海浦东国际机场", "lon": 121.805, "lat": 31.143},
    "PEK": {"name": "北京首都", "query": "北京首都国际机场", "lon": 116.585, "lat": 40.080},
    "PKX": {"name": "北京大兴", "query": "北京大兴国际机场", "lon": 116.411, "lat": 39.509},
    "CAN": {"name": "广州白云", "query": "广州白云国际机场", "lon": 113.299, "lat": 23.392},
    "SZX": {"name": "深圳宝安", "query": "深圳宝安国际机场", "lon": 113.811, "lat": 22.639},
    "CTU": {"name": "成都双流", "query": "成都双流国际机场", "lon": 103.947, "lat": 30.578},
    "TFU": {"name": "成都天府", "query": "成都天府国际机场", "lon": 104.441, "lat": 30.319},
    "TAO": {"name": "青岛胶东", "query": "青岛胶东国际机场", "lon": 120.095, "lat": 36.369},
    "XIY": {"name": "西安咸阳", "query": "西安咸阳国际机场", "lon": 108.752, "lat": 34.447},
    "KMG": {"name": "昆明长水", "query": "昆明长水国际机场", "lon": 102.929, "lat": 25.102},
    "HKG": {"name": "香港国际", "query": "Hong Kong International Airport", "lon": 113.915, "lat": 22.309},
    "ICN": {"name": "首尔仁川", "query": "Incheon International Airport", "lon": 126.451, "lat": 37.469},
    "HND": {"name": "东京羽田", "query": "Haneda Airport", "lon": 139.779, "lat": 35.552},
    "KIX": {"name": "大阪关西", "query": "Kansai International Airport", "lon": 135.244, "lat": 34.427},
    "SIN": {"name": "新加坡樟宜", "query": "Singapore Changi Airport", "lon": 103.994, "lat": 1.350},
    "BKK": {"name": "曼谷素万那普", "query": "Suvarnabhumi Airport", "lon": 100.747, "lat": 13.681},
    "DXB": {"name": "迪拜国际", "query": "Dubai International Airport", "lon": 55.364, "lat": 25.253},
    "LHR": {"name": "伦敦希思罗", "query": "Heathrow Airport", "lon": -0.461, "lat": 51.477},
    "CDG": {"name": "巴黎戴高乐", "query": "Charles de Gaulle Airport", "lon": 2.548, "lat": 49.010},
    "FRA": {"name": "法兰克福", "query": "Frankfurt Airport", "lon": 8.571, "lat": 50.033},
    "SYD": {"name": "悉尼金斯福德", "query": "Sydney Airport", "lon": 151.177, "lat": -33.946},
}

# 高速枢纽城市与主要互通入口定位（让起点/终点直接落在环线/高速收费站附近）
HIGHWAY_CITY_HUBS: dict[str, tuple[float, float]] = {
    "上海": (121.318, 31.268),  # G2/G42 江桥互通附近
    "苏州": (120.618, 31.375),  # G2 苏州互通附近
    "杭州": (120.285, 30.308),  # 杭甬/彭埠枢纽附近
    "南京": (118.889, 32.084),  # 沪宁马群枢纽附近
    "合肥": (117.344, 31.862),  # 肥东/绕城高速枢纽附近
    "北京": (116.512, 39.826),  # G2 京沪十八里店/亦庄枢纽附近
    "天津": (117.285, 39.062),  # 外环高速枢纽附近
    "济南": (117.215, 36.680),  # 济青/京台零点立交附近
    "青岛": (120.415, 36.225),  # 青银/城阳南枢纽附近
    "郑州": (113.805, 34.725),  # 京港澳甫田/圃田互通附近
    "武汉": (114.435, 30.655),  # 绕城/武汉北高速枢纽
    "长沙": (113.085, 28.248),  # 京港澳雨花/长永互通
    "广州": (113.385, 23.168),  # 北环/广深火村枢纽
    "深圳": (114.035, 22.615),  # 梅观/南坪快速互通
    "西安": (109.025, 34.345),  # 绕城谢王枢纽附近
    "成都": (104.175, 30.665),  # 成渝/十陵立交附近
    "重庆": (106.592, 29.602),  # 内环东环立交附近
    "昆明": (102.798, 24.948),  # 昆石小喜村收费站附近
    "厦门": (118.148, 24.578),  # 沈海厦门收费站附近
    "沈阳": (123.512, 41.845),  # 沈海/东西快速绕城互通
}

# 要从 OSM 抓取真实铁轨的铁路 Relation
RAIL_RELATIONS: dict[str, dict[str, Any]] = {
    "jinghu": {
        "rel_id": 356778,
        "name": "京沪高速铁路",
        "anchors": [
            "北京南", "廊坊", "天津南", "沧州西", "德州东", "济南西",
            "泰安", "曲阜东", "枣庄", "徐州东", "宿州东", "蚌埠南",
            "滁州", "南京南", "镇江南", "丹阳北", "常州北", "无锡东",
            "苏州北", "昆山南", "上海虹桥",
        ],
    },
    "jingjin": {
        "rel_id": 6148942,
        "name": "京津城际铁路",
        "anchors": ["北京南", "天津"],
    },
    "huhang": {
        "rel_id": 14192552,
        "name": "沪杭高速铁路",
        "anchors": ["上海虹桥", "嘉兴南", "杭州东"],
    },
    "hukun": {
        "rel_id": 10627959,
        "name": "沪昆高速铁路",
        "anchors": [
            "杭州东", "金华", "上饶", "南昌西", "新余北",
            "长沙南", "怀化南", "凯里南", "贵阳北", "安顺西", "曲靖北", "昆明南",
        ],
    },
    "jingguang": {
        "rel_id": 12265072,
        "name": "京广高速铁路",
        "anchors": [
            "北京西", "保定东", "石家庄", "邯郸东", "安阳东", "郑州东",
            "驻马店西", "信阳东", "武汉", "咸宁北", "岳阳东",
            "长沙南", "株洲西", "衡阳东", "郴州西", "韶关", "广州南",
        ],
    },
    "guangshen": {
        "rel_id": 9405634,
        "name": "广深港高速铁路",
        "anchors": ["广州南", "虎门", "深圳北"],
    },
    "chengyu": {
        "rel_id": 3419497,
        "name": "成渝高速铁路",
        "anchors": ["成都东", "资阳北", "内江北", "永川东", "重庆西"],
    },
    "xulan": {
        "rel_id": 6651966,
        "name": "徐兰高速铁路",
        "anchors": ["徐州东", "商丘", "郑州东", "洛阳龙门", "西安北"],
    },
    "xicheng": {
        "rel_id": 1925853,
        "name": "西成高速铁路",
        "anchors": ["西安北", "汉中", "广元", "绵阳", "成都东"],
    },
    "hurong": {
        "rel_id": 10694395,
        "name": "沪蓉高速走廊",
        "anchors": ["南京南", "合肥南", "武汉", "宜昌东", "恩施", "重庆西"],
    },
}

HIGHWAY_PAIRS_TO_CACHE = [
    ("上海", "苏州"),
    ("广州", "深圳"),
    ("北京", "天津"),
    ("上海", "杭州"),
    ("上海", "南京"),
    ("成都", "重庆"),
    ("杭州", "南京"),
    ("上海", "北京"),
    ("上海", "成都"),
    ("北京", "广州"),
    ("上海", "昆明"),
    ("西安", "成都"),
    ("青岛", "厦门"),
    ("上海", "合肥"),
    ("南京", "合肥"),
    ("武汉", "长沙"),
    ("北京", "济南"),
    ("郑州", "武汉"),
]


def overpass_query(q: str, cache_name: str, timeout_s: int = 45) -> dict[str, Any]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{cache_name}.json"
    if cache_file.exists():
        data = json.loads(cache_file.read_text("utf-8"))
        if data.get("elements"):
            return data
    for attempt in range(3):
        for url in OVERPASS_URLS:
            try:
                req = urllib.request.Request(
                    url,
                    data=("data=" + urllib.parse.quote(q)).encode("utf-8"),
                    headers={"User-Agent": "LifeWorkbench-GeoBuilder/1.0"},
                )
                with urllib.request.urlopen(req, timeout=timeout_s) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if data.get("elements"):
                    cache_file.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
                    return data
            except Exception as e:
                print(f"  [Overpass attempt {attempt+1} fallback] {url}: {e}")
        time.sleep(4.5 * (attempt + 1))
    return {"elements": []}


def fetch_exact_hsr_stations() -> dict[str, dict[str, Any]]:
    print("1/4 查询 OpenStreetMap 高精高铁站坐标...")
    keys = list(SEED_HSR_STATIONS.keys())
    elements: list[dict[str, Any]] = []
    for batch_idx, start in enumerate(range(0, len(keys), 15)):
        sub = keys[start:start + 15]
        q_parts = []
        for name in sub:
            lon, lat = SEED_HSR_STATIONS[name]
            q_parts.append(f'node(around:5000,{lat},{lon})["railway"="station"]["name"="{name}"];')
            q_parts.append(f'node(around:5000,{lat},{lon})["railway"="station"]["name"="{name}站"];')
        q = "[out:json][timeout:18];(\n" + "\n".join(q_parts) + "\n);out body;"
        res = overpass_query(q, f"stations_exact_{batch_idx}", timeout_s=22)
        elements.extend(res.get("elements", []))
        time.sleep(0.15)

    out: dict[str, dict[str, Any]] = {}
    for name, (seed_lon, seed_lat) in SEED_HSR_STATIONS.items():
        best_pt = (seed_lon, seed_lat)
        best_score = 9999.0
        for el in elements:
            tags = el.get("tags", {})
            ename = tags.get("name", "")
            if not ename or (name != ename and ename != f"{name}站"):
                continue
            # 过滤纯地铁站
            if tags.get("station") == "subway" or tags.get("subway") == "yes":
                continue
            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")
            if lat is None or lon is None:
                continue
            dist = haversine_km(seed_lon, seed_lat, float(lon), float(lat))
            if dist > 6.5:
                continue
            # 优先精确站名与 railway=station
            prio = dist - (0.8 if ename in (name, f"{name}站") else 0.0) - (0.3 if tags.get("highspeed") == "yes" else 0.0)
            if prio < best_score:
                best_score = prio
                best_pt = (round(float(lon), 6), round(float(lat), 6))
        shift_m = round(haversine_km(seed_lon, seed_lat, best_pt[0], best_pt[1]) * 1000)
        print(f"  站 {name}: {best_pt[0]}, {best_pt[1]} (校准偏移 {shift_m}m)")
        out[name] = {"name": name, "lon": best_pt[0], "lat": best_pt[1]}
    return out


def fetch_exact_airports() -> dict[str, dict[str, Any]]:
    print("2/4 查询 OpenStreetMap 高精机场坐标...")
    codes = list(SEED_AIRPORTS.keys())
    elements: list[dict[str, Any]] = []
    for batch_idx, start in enumerate(range(0, len(codes), 8)):
        sub = codes[start:start + 8]
        q_parts = []
        for code in sub:
            ap = SEED_AIRPORTS[code]
            q_parts.append(f'nwr(around:15000,{ap["lat"]},{ap["lon"]})["aeroway"="aerodrome"]["iata"="{code}"];')
        q = "[out:json][timeout:25];(\n" + "\n".join(q_parts) + "\n);out center;"
        res = overpass_query(q, f"airports_batch_{batch_idx}")
        elements.extend(res.get("elements", []))

    out: dict[str, dict[str, Any]] = {}
    for code, ap in SEED_AIRPORTS.items():
        best_pt = (ap["lon"], ap["lat"])
        best_area = 0.0
        for el in elements:
            tags = el.get("tags", {})
            if (tags.get("iata") or "").upper() != code:
                continue
            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")
            if lat is None or lon is None:
                continue
            dist = haversine_km(ap["lon"], ap["lat"], float(lon), float(lat))
            if dist > 20:
                continue
            # way/relation 通常才是整个机场跑道+航站区中心，比单点更准
            score = 2.0 if el["type"] in ("way", "relation") else 1.0
            if score >= best_area:
                best_area = score
                best_pt = (round(float(lon), 6), round(float(lat), 6))
        shift_m = round(haversine_km(ap["lon"], ap["lat"], best_pt[0], best_pt[1]) * 1000)
        print(f"  机场 {code} {ap['name']}: {best_pt[0]}, {best_pt[1]} (校准偏移 {shift_m}m)")
        out[code] = {"code": code, "name": ap["name"], "lon": best_pt[0], "lat": best_pt[1]}
    return out


def stitch_relation_between_stations(rel_data: dict[str, Any], anchor_pts: list[tuple[float, float]]) -> list[list[float]]:
    """利用 Dijkstra 在真实 OSM 铁轨拓扑图上按有序车站提取一条单线连续主轨。"""
    els = rel_data.get("elements", [])
    if not els:
        return [[round(lon, 5), round(lat, 5)] for lon, lat in anchor_pts]

    rel = els[0]
    raw_ways: list[list[tuple[float, float]]] = []
    for m in rel.get("members", []):
        if m.get("type") == "way" and m.get("geometry") and len(m["geometry"]) >= 2:
            role = (m.get("role") or "").lower()
            if "platform" in role:
                continue
            pts = [(float(p["lon"]), float(p["lat"])) for p in m["geometry"]]
            raw_ways.append(pts)

    if len(raw_ways) < 5:
        return [[round(lon, 5), round(lat, 5)] for lon, lat in anchor_pts]

    # 以 ~80m 栅格合并双线共用/相邻节点，构图
    def snap_key(pt: tuple[float, float]) -> tuple[int, int]:
        return (int(round(pt[0] / 0.0008)), int(round(pt[1] / 0.0008)))

    node_coords: dict[tuple[int, int], tuple[float, float]] = {}
    adj: dict[tuple[int, int], list[tuple[tuple[int, int], float, list[tuple[float, float]]]]] = {}

    def ensure_node(k: tuple[int, int], pt: tuple[float, float]) -> None:
        if k not in node_coords:
            node_coords[k] = pt
            adj[k] = []

    for wpts in raw_ways:
        k1 = snap_key(wpts[0])
        k2 = snap_key(wpts[-1])
        ensure_node(k1, wpts[0])
        ensure_node(k2, wpts[-1])
        if k1 == k2:
            continue
        dist = polyline_km([[p[0], p[1]] for p in wpts])
        adj[k1].append((k2, dist, wpts))
        adj[k2].append((k1, dist, list(reversed(wpts))))

    # 连接邻近断头（站内股道/道岔/小缺口，用距离惩罚保证优先沿连续轨道走）
    all_keys = list(node_coords.keys())
    # 只找度数较少或相邻节点建短跳桥接，避免 O(N^2) 过大，先用粗桶索引
    buckets: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for k in all_keys:
        lon, lat = node_coords[k]
        bk = (int(math.floor(lon / 0.08)), int(math.floor(lat / 0.08)))
        buckets.setdefault(bk, []).append(k)

    for k in all_keys:
        lon, lat = node_coords[k]
        bx, by = int(math.floor(lon / 0.08)), int(math.floor(lat / 0.08))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for nb in buckets.get((bx + dx, by + dy), []):
                    if nb <= k:
                        continue
                    nlon, nlat = node_coords[nb]
                    d_km = haversine_km(lon, lat, nlon, nlat)
                    if d_km <= 8.0:
                        penalty = d_km * (1.2 if d_km < 0.4 else 8.0)
                        seg = [(lon, lat), (nlon, nlat)]
                        adj[k].append((nb, penalty, seg))
                        adj[nb].append((k, penalty, [(nlon, nlat), (lon, lat)]))

    def nearest_node(pt: tuple[float, float]) -> tuple[tuple[int, int], float]:
        best_k = all_keys[0]
        best_d = 1e9
        for k in all_keys:
            nlon, nlat = node_coords[k]
            d = (nlon - pt[0]) ** 2 + (nlat - pt[1]) ** 2
            if d < best_d:
                best_d = d
                best_k = k
        nlon, nlat = node_coords[best_k]
        return best_k, haversine_km(pt[0], pt[1], nlon, nlat)

    def dijkstra(src: tuple[int, int], dst: tuple[int, int]) -> list[tuple[float, float]] | None:
        if src == dst:
            return [node_coords[src]]
        dist_map: dict[tuple[int, int], float] = {src: 0.0}
        prev: dict[tuple[int, int], tuple[tuple[int, int], list[tuple[float, float]]]] = {}
        pq: list[tuple[float, tuple[int, int]]] = [(0.0, src)]
        while pq:
            d, u = heapq.heappop(pq)
            if u == dst:
                break
            if d > dist_map.get(u, 1e18):
                continue
            for v, w, pts in adj.get(u, []):
                nd = d + w
                if nd < dist_map.get(v, 1e18):
                    dist_map[v] = nd
                    prev[v] = (u, pts)
                    heapq.heappush(pq, (nd, v))
        if dst not in prev:
            return None
        segs: list[list[tuple[float, float]]] = []
        cur = dst
        while cur != src:
            pu, pts = prev[cur]
            segs.append(pts)
            cur = pu
        segs.reverse()
        merged: list[tuple[float, float]] = []
        for s in segs:
            if not merged:
                merged.extend(s)
            else:
                merged.extend(s[1:])
        return merged

    full_track: list[list[float]] = []
    for i in range(len(anchor_pts) - 1):
        a_pt = anchor_pts[i]
        b_pt = anchor_pts[i + 1]
        u, du = nearest_node(a_pt)
        v, dv = nearest_node(b_pt)
        seg = None
        if du < 12.0 and dv < 12.0:
            seg = dijkstra(u, v)
        expected_km = haversine_km(a_pt[0], a_pt[1], b_pt[0], b_pt[1])
        if seg and len(seg) >= 2:
            seg_km = polyline_km([[p[0], p[1]] for p in seg])
            # 防御异常绕远
            if seg_km <= max(30.0, expected_km * 1.9):
                pts_to_add = [[round(p[0], 5), round(p[1], 5)] for p in seg]
                if not full_track:
                    full_track.append([round(a_pt[0], 5), round(a_pt[1], 5)])
                full_track.extend(pts_to_add)
                full_track.append([round(b_pt[0], 5), round(b_pt[1], 5)])
                continue
        if not full_track:
            full_track.append([round(a_pt[0], 5), round(a_pt[1], 5)])
        full_track.append([round(b_pt[0], 5), round(b_pt[1], 5)])

    # 抽稀：约 25m 容差（zoom 15 轨道弯道依然完全顺滑贴合）
    simplified = simplify_dp(full_track, tol=0.00025)
    return simplified


def fetch_hsr_tracks(stations: dict[str, dict[str, Any]]) -> dict[str, list[list[float]]]:
    print("3/4 从 OSM 抓取并拼接真实高铁轨道路线...")
    tracks: dict[str, list[list[float]]] = {}
    for key, spec in RAIL_RELATIONS.items():
        rid = spec["rel_id"]
        q = f"[out:json][timeout:45];relation({rid});out geom;"
        rel_data = overpass_query(q, f"rail_rel_{rid}", timeout_s=50)
        anchors = [(stations[s]["lon"], stations[s]["lat"]) for s in spec["anchors"] if s in stations]
        track = stitch_relation_between_stations(rel_data, anchors)
        km = round(polyline_km(track), 1)
        print(f"  轨道 {spec['name']} (rel {rid}): {len(track)} 轨迹点, 轨道总长 {km} km")
        tracks[key] = track
        time.sleep(2.5)
    return tracks


def fetch_highway_routes(hubs: dict[str, tuple[float, float]]) -> dict[str, dict[str, Any]]:
    print("4/4 预抓取并缓存 OSRM 全精高速公路路网...")
    out: dict[str, dict[str, Any]] = {}
    cache_file = CACHE_DIR / "osrm_routes.json"
    if cache_file.exists():
        cached_all = json.loads(cache_file.read_text("utf-8"))
    else:
        cached_all = {}

    for fc, tc in HIGHWAY_PAIRS_TO_CACHE:
        key = f"{fc}->{tc}"
        if key in cached_all and cached_all[key].get("source") == "osrm_full" and len(cached_all[key].get("geometry", [])) >= 20:
            out[key] = cached_all[key]
            print(f"  高速 {key} (缓存命中): {len(out[key]['geometry'])} 点, {out[key]['distance_km']} km")
            continue

        c1, c2 = hubs[fc], hubs[tc]
        url = (
            f"https://router.project-osrm.org/route/v1/driving/"
            f"{c1[0]},{c1[1]};{c2[0]},{c2[1]}?overview=full&geometries=geojson"
        )
        ok_data = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "LifeWorkbench-GeoBuilder/1.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                if payload.get("code") == "Ok" and payload.get("routes"):
                    r0 = payload["routes"][0]
                    raw_coords = [[pt[0], pt[1]] for pt in r0["geometry"]["coordinates"]]
                    coords = simplify_dp(raw_coords, tol=0.00045)
                    dist_km = round(float(r0["distance"]) / 1000.0, 1)
                    ok_data = {
                        "from": fc,
                        "to": tc,
                        "distance_km": dist_km,
                        "geometry": coords,
                        "source": "osrm_full",
                    }
                    break
            except Exception as e:
                print(f"  [OSRM retry {attempt+1}] {key}: {e}")
                time.sleep(1.0)
        if ok_data:
            out[key] = ok_data
            cached_all[key] = ok_data
            cache_file.write_text(json.dumps(cached_all, ensure_ascii=False), "utf-8")
            print(f"  高速 {key}: {len(ok_data['geometry'])} 精细点 (原 {len(raw_coords)}), {ok_data['distance_km']} km")
        else:
            print(f"  [WARN] 高速 {key} 抓取失败")
        time.sleep(0.25)
    return out


def main() -> None:
    stations = fetch_exact_hsr_stations()
    airports = fetch_exact_airports()
    tracks = fetch_hsr_tracks(stations)
    hubs = {k: v for k, v in HIGHWAY_CITY_HUBS.items()}
    highway_routes = fetch_highway_routes(hubs)

    payload = {
        "version": 2,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "hsr_stations": stations,
        "airports": airports,
        "highway_cities": {k: {"name": k, "lon": v[0], "lat": v[1]} for k, v in hubs.items()},
        "hsr_tracks": tracks,
        "highway_routes": highway_routes,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"\n生成完成: {OUT_PATH} ({OUT_PATH.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
