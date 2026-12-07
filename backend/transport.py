#!/usr/bin/env python3
"""transport.py —— 高精度民航航路、真实 OSM 中国高铁铁轨切片与 OSRM 高速路由引擎。"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

from geo_utils import (
    great_circle_points,
    haversine_km,
    nearest_point_on_polyline,
    polyline_km,
    simplify_dp,
    slice_polyline_by_km,
)
from transport_catalog import (
    AIRPORTS,
    AIRWAY_ANCHORS,
    FLIGHT_SCHEDULES,
    HIGHWAY_CITIES,
    HIGHWAY_CRUISE_CORRIDORS,
    HIGHWAY_WAYPOINT_LANDMARKS,
    HSR_NETWORK_CORRIDORS,
    HSR_SCHEDULES,
    HSR_STATIONS,
    RECOMMENDED_HIGHWAY_PAIRS,
)

GEO_DATA_PATH = Path(__file__).resolve().parent / "geo_data.json"
HSR_TRACKS: dict[str, list[list[float]]] = {}
PREBAKED_HIGHWAY_ROUTES: dict[str, dict[str, Any]] = {}


def _load_geo_data() -> None:
    if not GEO_DATA_PATH.exists():
        return
    try:
        payload = json.loads(GEO_DATA_PATH.read_text(encoding="utf-8"))
        HSR_STATIONS.update(payload.get("hsr_stations") or {})
        AIRPORTS.update(payload.get("airports") or {})
        HIGHWAY_CITIES.update(payload.get("highway_cities") or {})
        HSR_TRACKS.update(payload.get("hsr_tracks") or {})
        PREBAKED_HIGHWAY_ROUTES.update(payload.get("highway_routes") or {})
    except Exception:
        pass


_load_geo_data()


def _extract_airway_waypoints(
    geom: list[list[float]], fa: dict[str, Any], ta: dict[str, Any], total_km: float, total_minutes: int
) -> list[dict[str, Any]]:
    wps: list[dict[str, Any]] = [
        {"name": f"{fa['code']} {fa['name']}", "lon": fa["lon"], "lat": fa["lat"], "km": 0, "min": 0}
    ]
    if total_km >= 950:
        hits = []
        for anc in AIRWAY_ANCHORS:
            _, dist_to_line, along_km = nearest_point_on_polyline(geom, anc["lon"], anc["lat"])
            if dist_to_line <= 165.0 and 220.0 <= along_km <= total_km - 220.0:
                hits.append((along_km, anc))
        hits.sort(key=lambda x: x[0])
        last_km = 0.0
        for along_km, anc in hits:
            if along_km - last_km < 380.0:
                continue
            last_km = along_km
            wps.append({
                "name": anc["name"],
                "lon": anc["lon"],
                "lat": anc["lat"],
                "km": round(along_km, 1),
                "min": int(round(total_minutes * (along_km / max(1.0, total_km)))),
            })
            if len(wps) >= 5:
                break
    wps.append({"name": f"{ta['code']} {ta['name']}", "lon": ta["lon"], "lat": ta["lat"], "km": total_km, "min": total_minutes})
    return wps


def build_flight_trip(schedule_id: str | None = None, from_code: str | None = None, to_code: str | None = None) -> dict[str, Any]:
    if schedule_id:
        sched = next((s for s in FLIGHT_SCHEDULES if s["id"] == schedule_id), None)
        if sched:
            fa, ta = AIRPORTS[sched["from"]], AIRPORTS[sched["to"]]
            dist_km = round(haversine_km(fa["lon"], fa["lat"], ta["lon"], ta["lat"]), 1)
            geom = great_circle_points(fa["lon"], fa["lat"], ta["lon"], ta["lat"], steps=120)
            return {
                "vehicle_type": "flight",
                "trip_mode": "fixed",
                "route_id": f"flight:sched:{sched['id']}",
                "route_code": sched["code"],
                "title": f"{sched['code']} {fa['name']} → {ta['name']}",
                "from_name": fa["name"],
                "to_name": ta["name"],
                "from_code": fa["code"],
                "to_code": ta["code"],
                "total_km": dist_km,
                "total_seconds": sched["minutes"] * 60,
                "cruise_speed_kmh": sched["speed_kmh"],
                "waypoints": _extract_airway_waypoints(geom, fa, ta, dist_km, sched["minutes"]),
                "geometry": geom,
                "source": "schedule",
            }

    fc, tc = (from_code or "PVG").upper(), (to_code or "HND").upper()
    if fc not in AIRPORTS or tc not in AIRPORTS or fc == tc:
        raise ValueError("请选择两个不同的有效机场")
    fa, ta = AIRPORTS[fc], AIRPORTS[tc]
    dist_km = round(haversine_km(fa["lon"], fa["lat"], ta["lon"], ta["lat"]), 1)
    speed = 840.0
    mins = max(20, int(round(dist_km / speed * 60 + 20)))
    geom = great_circle_points(fa["lon"], fa["lat"], ta["lon"], ta["lat"], steps=120)
    return {
        "vehicle_type": "flight",
        "trip_mode": "fixed",
        "route_id": f"flight:pair:{fa['code']}:{ta['code']}",
        "route_code": f"{fa['code']}-{ta['code']}",
        "title": f"{fa['code']} {fa['name']} → {ta['code']} {ta['name']}",
        "from_name": fa["name"],
        "to_name": ta["name"],
        "from_code": fa["code"],
        "to_code": ta["code"],
        "total_km": dist_km,
        "total_seconds": mins * 60,
        "cruise_speed_kmh": speed,
        "waypoints": _extract_airway_waypoints(geom, fa, ta, dist_km, mins),
        "geometry": geom,
        "source": "great_circle_calc",
    }


def _slice_hsr_corridor(corridors: list[str], start_pt: tuple[float, float], end_pt: tuple[float, float]) -> list[list[float]] | None:
    """从真实 OSM 高铁走廊铁轨点列中截取起终点之间连续的铁轨轨迹。"""
    tracks = [HSR_TRACKS.get(cid) for cid in corridors if HSR_TRACKS.get(cid)]
    if not tracks or len(tracks) != len(corridors):
        return None

    if len(tracks) == 1:
        tr = tracks[0]
        ia, da, _ = nearest_point_on_polyline(tr, start_pt[0], start_pt[1])
        ib, db, _ = nearest_point_on_polyline(tr, end_pt[0], end_pt[1])
        if da > 10.0 or db > 10.0 or ia == ib:
            return None
        sub = list(tr[ia:ib + 1]) if ia < ib else list(reversed(tr[ib:ia + 1]))
        return [[round(start_pt[0], 5), round(start_pt[1], 5)], *sub, [round(end_pt[0], 5), round(end_pt[1], 5)]]

    combined: list[list[float]] = []
    for t_idx, tr in enumerate(tracks):
        if t_idx == 0:
            ia, da, _ = nearest_point_on_polyline(tr, start_pt[0], start_pt[1])
            next_tr = tracks[t_idx + 1]
            ja = nearest_point_on_polyline(tr, next_tr[0][0], next_tr[0][1])
            jb = nearest_point_on_polyline(tr, next_tr[-1][0], next_tr[-1][1])
            ib = ja[0] if ja[1] <= jb[1] else jb[0]
            if da > 12.0:
                return None
            seg = list(tr[ia:ib + 1]) if ia <= ib else list(reversed(tr[ib:ia + 1]))
            combined.extend(seg)
        else:
            anchor = combined[-1]
            ia, _, _ = nearest_point_on_polyline(tr, anchor[0], anchor[1])
            ib, db, _ = nearest_point_on_polyline(tr, end_pt[0], end_pt[1])
            if db > 12.0:
                return None
            seg = list(tr[ia:ib + 1]) if ia <= ib else list(reversed(tr[ib:ia + 1]))
            combined.extend(seg[1:] if len(seg) > 1 else seg)

    if len(combined) < 4:
        return None
    return [[round(start_pt[0], 5), round(start_pt[1], 5)], *combined, [round(end_pt[0], 5), round(end_pt[1], 5)]]


def build_hsr_trip(schedule_id: str) -> dict[str, Any]:
    sched = next((s for s in HSR_SCHEDULES if s["id"] == schedule_id), None)
    if not sched:
        raise ValueError("未找到对应的高铁车次")
    stops = sched["stops"]
    waypoints = []
    fallback_geom = []
    for s in stops:
        st = HSR_STATIONS[s["name"]]
        waypoints.append({"name": s["name"], "lon": st["lon"], "lat": st["lat"], "km": s["km"], "min": s["min"]})
        fallback_geom.append([st["lon"], st["lat"]])

    first_st, last_st = HSR_STATIONS[stops[0]["name"]], HSR_STATIONS[stops[-1]["name"]]
    real_track = _slice_hsr_corridor(
        sched.get("corridors", []),
        (first_st["lon"], first_st["lat"]),
        (last_st["lon"], last_st["lat"]),
    )
    return {
        "vehicle_type": "hsr",
        "trip_mode": "fixed",
        "route_id": f"hsr:sched:{sched['id']}",
        "route_code": sched["code"],
        "title": sched["name"],
        "from_name": stops[0]["name"],
        "to_name": stops[-1]["name"],
        "from_code": sched["code"],
        "to_code": stops[-1]["name"],
        "total_km": float(sched["total_km"]),
        "total_seconds": int(sched["minutes"]) * 60,
        "cruise_speed_kmh": round(sched["total_km"] / (sched["minutes"] / 60.0), 1),
        "waypoints": waypoints,
        "geometry": real_track if real_track else fallback_geom,
        "source": "osm_rail_track" if real_track else "station_polyline",
    }


def fetch_osrm_driving_route(from_city: str, to_city: str, db=None) -> dict[str, Any]:
    if from_city not in HIGHWAY_CITIES or to_city not in HIGHWAY_CITIES or from_city == to_city:
        raise ValueError("请选择两个不同的有效高速节点城市")

    pb_key = f"{from_city}->{to_city}"
    if pb_key in PREBAKED_HIGHWAY_ROUTES:
        pb = PREBAKED_HIGHWAY_ROUTES[pb_key]
        return {"from": from_city, "to": to_city, "distance_km": float(pb["distance_km"]), "geometry": pb["geometry"], "source": "osrm_prebaked"}

    if db is not None:
        cached = db.get_highway_cache(from_city, to_city)
        if cached:
            return cached

    c1, c2 = HIGHWAY_CITIES[from_city], HIGHWAY_CITIES[to_city]
    url = f"https://router.project-osrm.org/route/v1/driving/{c1['lon']},{c1['lat']};{c2['lon']},{c2['lat']}?overview=full&geometries=geojson"
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LifeWorkbench/1.0"})
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if payload.get("code") == "Ok" and payload.get("routes"):
                r0 = payload["routes"][0]
                raw = [[float(pt[0]), float(pt[1])] for pt in r0["geometry"]["coordinates"]]
                coords = simplify_dp(raw, tol=0.00045) if len(raw) > 2500 else [[round(p[0], 5), round(p[1], 5)] for p in raw]
                dist_km = round(float(r0["distance"]) / 1000.0, 1)
                res = {"from": from_city, "to": to_city, "distance_km": dist_km, "geometry": coords, "source": "osrm_full"}
                if db is not None:
                    db.save_highway_cache(from_city, to_city, dist_km, coords, "osrm_full")
                return res
        except Exception:
            pass

    rev_key = f"{to_city}->{from_city}"
    if rev_key in PREBAKED_HIGHWAY_ROUTES:
        pb = PREBAKED_HIGHWAY_ROUTES[rev_key]
        return {"from": from_city, "to": to_city, "distance_km": float(pb["distance_km"]), "geometry": list(reversed(pb["geometry"])), "source": "osrm_prebaked_rev"}

    coords = great_circle_points(c1["lon"], c1["lat"], c2["lon"], c2["lat"], steps=40)
    dist_km = round(haversine_km(c1["lon"], c1["lat"], c2["lon"], c2["lat"]) * 1.22, 1)
    return {"from": from_city, "to": to_city, "distance_km": dist_km, "geometry": coords, "source": "offline_fallback"}


def _extract_highway_waypoints(
    geom: list[list[float]], from_city: str, to_city: str, start_label: str, end_label: str,
    end_pt: list[float], total_km: float, total_minutes: int,
) -> list[dict[str, Any]]:
    c1 = HIGHWAY_CITIES[from_city]
    wps: list[dict[str, Any]] = [{"name": start_label, "lon": c1["lon"], "lat": c1["lat"], "km": 0, "min": 0}]
    scale = total_km / max(1.0, polyline_km(geom))
    seen_names: set[str] = {from_city, to_city}
    hits: list[tuple[float, str, list[float]]] = []
    for hub in [*HIGHWAY_CITIES.values(), *HIGHWAY_WAYPOINT_LANDMARKS]:
        cname = hub["name"]
        if cname in seen_names:
            continue
        idx, perp_d, along_geom_km = nearest_point_on_polyline(geom, hub["lon"], hub["lat"])
        along_km = along_geom_km * scale
        if perp_d <= 25.0 and 24.0 <= along_km <= total_km - 24.0:
            seen_names.add(cname)
            hits.append((along_km, cname, geom[idx]))
    hits.sort(key=lambda x: x[0])
    last_km = 0.0
    for along_km, cname, snap_pt in hits:
        if along_km - last_km < 55.0:
            continue
        last_km = along_km
        wps.append({
            "name": f"{cname}互通",
            "lon": snap_pt[0],
            "lat": snap_pt[1],
            "km": round(along_km, 1),
            "min": int(round(total_minutes * (along_km / max(1.0, total_km)))),
        })
    wps.append({"name": end_label, "lon": end_pt[0], "lat": end_pt[1], "km": total_km, "min": total_minutes})
    return wps


def build_highway_trip(
    trip_mode: str, from_city: str, to_city: str, speed_kmh: float = 100.0,
    duration_minutes: int | None = None, corridor_code: str = "", db=None,
) -> dict[str, Any]:
    speed = max(40.0, min(140.0, float(speed_kmh or 100.0)))
    route_data = fetch_osrm_driving_route(from_city, to_city, db=db)
    full_km = float(route_data["distance_km"])
    full_geom = route_data["geometry"]
    c2 = HIGHWAY_CITIES[to_city]

    if trip_mode == "cruise":
        mins = max(5, min(240, int(duration_minutes or 25)))
        cruise_km = round(min(full_km, speed * (mins / 60.0)), 1)
        sub_geom = slice_polyline_by_km(full_geom, cruise_km)
        label = corridor_code or f"{from_city} → {to_city}方向"
        return {
            "vehicle_type": "highway",
            "trip_mode": "cruise",
            "route_id": f"highway:cruise:{from_city}:{to_city}",
            "route_code": label,
            "title": f"高速巡航 · {label}（{cruise_km} km）",
            "from_name": from_city,
            "to_name": f"{to_city}方向",
            "from_code": from_city,
            "to_code": f"{cruise_km}km",
            "total_km": cruise_km,
            "total_seconds": mins * 60,
            "cruise_speed_kmh": speed,
            "waypoints": _extract_highway_waypoints(sub_geom, from_city, to_city, f"{from_city}高速入口", f"巡航终点({cruise_km}km)", sub_geom[-1], cruise_km, mins),
            "geometry": sub_geom,
            "source": route_data["source"],
        }

    total_minutes = max(10, int(round((full_km / speed) * 60.0)))
    return {
        "vehicle_type": "highway",
        "trip_mode": "fixed",
        "route_id": f"highway:fixed:{from_city}:{to_city}",
        "route_code": f"{from_city}-{to_city}",
        "title": f"高速自驾 · {from_city} → {to_city}",
        "from_name": from_city,
        "to_name": to_city,
        "from_code": from_city,
        "to_code": to_city,
        "total_km": full_km,
        "total_seconds": total_minutes * 60,
        "cruise_speed_kmh": speed,
        "waypoints": _extract_highway_waypoints(full_geom, from_city, to_city, f"{from_city}枢纽", f"{to_city}枢纽", [c2["lon"], c2["lat"]], full_km, total_minutes),
        "geometry": full_geom,
        "source": route_data["source"],
    }


def get_catalog() -> dict[str, Any]:
    corridor_lines = list(HSR_TRACKS.values()) if HSR_TRACKS else [
        [[HSR_STATIONS[st]["lon"], HSR_STATIONS[st]["lat"]] for st in chain if st in HSR_STATIONS]
        for chain in HSR_NETWORK_CORRIDORS
    ]
    return {
        "airports": list(AIRPORTS.values()),
        "flights": [build_flight_trip(schedule_id=s["id"]) for s in FLIGHT_SCHEDULES],
        "hsr_schedules": [build_hsr_trip(s["id"]) for s in HSR_SCHEDULES],
        "hsr_network": corridor_lines,
        "highway_cities": list(HIGHWAY_CITIES.values()),
        "highway_corridors": HIGHWAY_CRUISE_CORRIDORS,
    }


def recommend_trips(target_minutes: int, db=None) -> list[dict[str, Any]]:
    """根据预期专注时长，从民航、高铁与高速路网中各推荐最契合的 1 条班次。"""
    target = max(5, int(target_minutes or 25))
    candidates: list[dict[str, Any]] = []

    for s in HSR_SCHEDULES:
        mins = int(s["minutes"])
        diff = abs(mins - target)
        fit_label = "本轮正点直达" if diff <= 6 else (f"略长 {mins - target}m" if mins > target else f"短 {target - mins}m")
        candidates.append({"vehicle_type": "hsr", "trip_mode": "fixed", "schedule_id": s["id"], "title": s["name"], "total_km": float(s["total_km"]), "duration_minutes": mins, "fit_label": fit_label, "score": diff + (0 if mins >= target - 5 else 8)})

    for s in FLIGHT_SCHEDULES:
        mins = int(s["minutes"])
        fa, ta = AIRPORTS[s["from"]], AIRPORTS[s["to"]]
        km = round(haversine_km(fa["lon"], fa["lat"], ta["lon"], ta["lat"]), 1)
        diff = abs(mins - target)
        fit_label = "本轮正点直达" if diff <= 8 else ("适合接力航线" if mins > target + 45 else f"约 {mins}m")
        candidates.append({"vehicle_type": "flight", "trip_mode": "fixed", "schedule_id": s["id"], "title": f"{s['code']} {fa['name']} → {ta['name']}", "total_km": km, "duration_minutes": mins, "fit_label": fit_label, "score": diff + (5 if mins > target + 60 else 0)})

    for fc, tc in RECOMMENDED_HIGHWAY_PAIRS:
        pb_key = f"{fc}->{tc}"
        if pb_key in PREBAKED_HIGHWAY_ROUTES:
            km = float(PREBAKED_HIGHWAY_ROUTES[pb_key]["distance_km"])
        elif db is not None and (cached := db.get_highway_cache(fc, tc)):
            km = float(cached["distance_km"])
        else:
            c1, c2 = HIGHWAY_CITIES[fc], HIGHWAY_CITIES[tc]
            km = round(haversine_km(c1["lon"], c1["lat"], c2["lon"], c2["lat"]) * 1.22, 1)
        mins = max(10, int(round((km / 100.0) * 60.0)))
        diff = abs(mins - target)
        candidates.append({"vehicle_type": "highway", "trip_mode": "fixed", "from_city": fc, "to_city": tc, "speed_kmh": 100, "title": f"高速 {fc} → {tc}", "total_km": km, "duration_minutes": mins, "fit_label": "高速直达" if diff <= 8 else f"约 {mins}m", "score": diff + 2})

    cor = HIGHWAY_CRUISE_CORRIDORS[0]
    cruise_km = round(100.0 * (target / 60.0), 1)
    candidates.append({"vehicle_type": "highway", "trip_mode": "cruise", "from_city": cor["from"], "to_city": cor["to"], "corridor_id": cor["id"], "corridor_code": cor["code"], "speed_kmh": 100, "title": f"{cor['code']} 自由巡航", "total_km": cruise_km, "duration_minutes": target, "fit_label": f"按 {target}m 刚好开 {cruise_km} km", "score": 4})

    best_by_vt: dict[str, dict[str, Any]] = {}
    for c in sorted(candidates, key=lambda x: x["score"]):
        best_by_vt.setdefault(c["vehicle_type"], c)
    return sorted(best_by_vt.values(), key=lambda x: x["score"])[:3]


def infer_route_id(trip_row: dict[str, Any]) -> str:
    """从在途或历史行程记录推断标准 route_id（兼容老表迁移）。"""
    existing = str(trip_row.get("route_id") or "").strip()
    if existing:
        return existing
    vt = str(trip_row.get("vehicle_type") or "flight")
    rc = str(trip_row.get("route_code") or "").strip()
    tmode = str(trip_row.get("trip_mode") or "fixed")
    if vt == "hsr":
        sched = next((s for s in HSR_SCHEDULES if s["id"] == rc or s["code"] == rc), None)
        return f"hsr:sched:{sched['id']}" if sched else (f"hsr:sched:{rc}" if rc else "hsr:sched:G7301")
    if vt == "highway":
        fc = str(trip_row.get("from_code") or trip_row.get("from_name") or "").strip()
        tc = str(trip_row.get("to_code") or trip_row.get("to_name") or "").replace("方向", "").strip()
        if tc not in HIGHWAY_CITIES:
            tc_alt = str(trip_row.get("to_name") or "").replace("方向", "").strip()
            if tc_alt in HIGHWAY_CITIES:
                tc = tc_alt
        cor = next((c for c in HIGHWAY_CRUISE_CORRIDORS if c["code"] == rc or c["id"] == rc), None)
        if cor and fc not in HIGHWAY_CITIES:
            fc, tc = cor["from"], cor["to"]
        if fc in HIGHWAY_CITIES and tc in HIGHWAY_CITIES and fc != tc:
            return f"highway:{tmode}:{fc}:{tc}"
        return f"highway:{tmode}:{rc or '上海-苏州'}"
    sched = next((s for s in FLIGHT_SCHEDULES if s["id"] == rc or s["code"] == rc), None)
    if sched:
        return f"flight:sched:{sched['id']}"
    fc = str(trip_row.get("from_code") or "").upper()
    tc = str(trip_row.get("to_code") or "").upper()
    if fc in AIRPORTS and tc in AIRPORTS and fc != tc:
        return f"flight:pair:{fc}:{tc}"
    return "flight:sched:HO1251"


def resolve_trip_geometry(trip_meta: dict[str, Any], db=None) -> dict[str, Any]:
    """根据轻量行程状态中的 route_id 在内存中重建高精折线与路点，无需落库复制几何坐标。"""
    hydrated = dict(trip_meta)
    rid = infer_route_id(hydrated)
    hydrated["route_id"] = rid
    parts = rid.split(":")
    kind = parts[0] if parts else hydrated.get("vehicle_type", "flight")
    built: dict[str, Any] | None = None

    try:
        if kind == "hsr" and len(parts) >= 3:
            built = build_hsr_trip(parts[2])
        elif kind == "flight" and len(parts) >= 3:
            if parts[1] == "sched":
                built = build_flight_trip(schedule_id=parts[2])
            elif parts[1] == "pair" and len(parts) >= 4:
                built = build_flight_trip(from_code=parts[2], to_code=parts[3])
        elif kind == "highway" and len(parts) >= 4:
            tmode = parts[1]
            fc, tc = parts[2], parts[3]
            mins = max(5, int(round(float(hydrated.get("total_seconds") or 1500) / 60.0)))
            built = build_highway_trip(
                trip_mode=tmode,
                from_city=fc,
                to_city=tc,
                speed_kmh=float(hydrated.get("cruise_speed_kmh") or 100.0),
                duration_minutes=mins,
                corridor_code=str(hydrated.get("route_code") or ""),
                db=db,
            )
    except Exception:
        built = None

    if built:
        hydrated["geometry"] = built["geometry"]
        hydrated["waypoints"] = built["waypoints"]
        hydrated["source"] = built.get("source", hydrated.get("source", ""))
    else:
        hydrated.setdefault("geometry", [])
        hydrated.setdefault("waypoints", [])
    return hydrated
