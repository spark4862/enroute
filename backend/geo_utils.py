#!/usr/bin/env python3
"""geo_utils.py —— 球面距离、大圆航线插值与 Douglas-Peucker 折线算法。"""

from __future__ import annotations

import math


def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """计算两点经纬度之间的地球大圆距离（km）。"""
    rad = math.pi / 180.0
    dlat = (lat2 - lat1) * rad
    dlon = (lon2 - lon1) * rad
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2.0 * math.asin(min(1.0, math.sqrt(a)))


def great_circle_points(lon1: float, lat1: float, lon2: float, lat2: float, steps: int = 120) -> list[list[float]]:
    """生成两点之间的等距球面大圆插值点列。"""
    rad = math.pi / 180.0
    deg = 180.0 / math.pi

    def to_xyz(lo: float, la: float) -> tuple[float, float, float]:
        rlo, rla = lo * rad, la * rad
        return math.cos(rla) * math.cos(rlo), math.cos(rla) * math.sin(rlo), math.sin(rla)

    p1 = to_xyz(lon1, lat1)
    p2 = to_xyz(lon2, lat2)
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(p1, p2))))
    omega = math.acos(dot)
    pts: list[list[float]] = []
    for i in range(steps + 1):
        t = i / steps
        if omega < 1e-5:
            x, y, z = p1
        else:
            s = math.sin(omega)
            a = math.sin((1 - t) * omega) / s
            b = math.sin(t * omega) / s
            x = a * p1[0] + b * p2[0]
            y = a * p1[1] + b * p2[1]
            z = a * p1[2] + b * p2[2]
        lat = math.atan2(z, math.sqrt(x * x + y * y)) * deg
        lon = math.atan2(y, x) * deg
        pts.append([round(lon, 5), round(lat, 5)])
    return pts


def polyline_km(coords: list[list[float]]) -> float:
    """累加折线总里程（km）。"""
    return sum(
        haversine_km(coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1])
        for i in range(1, len(coords))
    )


def simplify_dp(coords: list[list[float]], tol: float = 0.00045) -> list[list[float]]:
    """非递归 Douglas-Peucker 折线抽稀，保留主要弯道与枢纽位置。"""
    if len(coords) <= 2:
        return coords
    keep = [False] * len(coords)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi <= lo + 1:
            continue
        x1, y1 = coords[lo]
        x2, y2 = coords[hi]
        dx, dy = x2 - x1, y2 - y1
        denom = dx * dx + dy * dy
        max_d, idx = -1.0, -1
        for i in range(lo + 1, hi):
            x, y = coords[i]
            if denom == 0:
                d = math.hypot(x - x1, y - y1)
            else:
                t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / denom))
                d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
            if d > max_d:
                max_d, idx = d, i
        if max_d > tol and idx != -1:
            keep[idx] = True
            stack.append((lo, idx))
            stack.append((idx, hi))
    return [[round(coords[i][0], 5), round(coords[i][1], 5)] for i in range(len(coords)) if keep[i]]


def slice_polyline_by_km(coords: list[list[float]], target_km: float) -> list[list[float]]:
    """按目标公里数从完整折线上截取子路段（供高速自由巡航使用）。"""
    if len(coords) < 2 or target_km <= 0:
        return coords[:2]
    out = [list(coords[0])]
    acc = 0.0
    for i in range(1, len(coords)):
        seg = haversine_km(coords[i - 1][0], coords[i - 1][1], coords[i][0], coords[i][1])
        if acc + seg >= target_km:
            ratio = (target_km - acc) / max(1e-6, seg)
            lon = coords[i - 1][0] + (coords[i][0] - coords[i - 1][0]) * ratio
            lat = coords[i - 1][1] + (coords[i][1] - coords[i - 1][1]) * ratio
            out.append([round(lon, 5), round(lat, 5)])
            return out
        acc += seg
        out.append(list(coords[i]))
    return out


def nearest_point_on_polyline(coords: list[list[float]], lon: float, lat: float) -> tuple[int, float, float]:
    """返回点到折线的 (最近顶点下标, 最短球面距离km, 沿着折线的累计距离km)。"""
    best_i, best_d, cum, best_cum = 0, 1e12, 0.0, 0.0
    for i, pt in enumerate(coords):
        if i > 0:
            cum += haversine_km(coords[i - 1][0], coords[i - 1][1], pt[0], pt[1])
        d = haversine_km(lon, lat, pt[0], pt[1])
        if d < best_d:
            best_d, best_i, best_cum = d, i, cum
    return best_i, best_d, best_cum
