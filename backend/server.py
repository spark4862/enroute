#!/usr/bin/env python3
"""server.py —— 在途 (Enroute) 本地 HTTP API 路由与静态资源服务。"""

from __future__ import annotations

import hmac
import json
import os
import signal
import sys
import threading
import time
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from compaction import run_compaction
from db_schema import load_or_create_secret
from history_service import build_history_export, build_hub_atlas, get_history_overview, get_period_usage, search_history_logs
from reports import format_weekly_markdown, trigger_macos_dnd
from state_machine import WorkbenchEngine
from storage import CONFIG_PATH, DB_PATH, ROOT_DIR, Database, load_config
from transport import build_highway_trip, get_catalog, recommend_trips

WEB_DIR = ROOT_DIR / "web"

__all__ = ["WorkbenchServer", "format_weekly_markdown"]


def _safe_int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


class _Routes:
    """API 端点实现。GET 签名 (handler, query)，POST 签名 (handler, body)，路径参数由路由表解析后传入。"""

    def __init__(self, engine: WorkbenchEngine, db: Database) -> None:
        self.engine = engine
        self.db = db

    # --- GET ---

    def health(self, h: Any, qs: dict) -> None:
        h._send_json({"ok": True, "mode": self.engine.mode, "extension_path": str(ROOT_DIR / "extension")})

    def status(self, h: Any, qs: dict) -> None:
        h._send_json(self.engine.get_dashboard())

    def policy(self, h: Any, qs: dict) -> None:
        h._send_json(self.engine.get_policy())

    def evaluate_url(self, h: Any, qs: dict) -> None:
        h._send_json(self.engine.evaluate_url(qs.get("url", [""])[0]))

    def evaluate_app(self, h: Any, qs: dict) -> None:
        h._send_json(self.engine.evaluate_app(qs.get("app", [""])[0]))

    def list_tasks(self, h: Any, qs: dict) -> None:
        h._send_json({"tasks": self.db.list_tasks()})

    def transport_catalog(self, h: Any, qs: dict) -> None:
        h._send_json(get_catalog())

    def transport_recommend(self, h: Any, qs: dict) -> None:
        mins = _safe_int(qs.get("minutes", ["25"])[0], 25)
        h._send_json({"ok": True, "recommendations": recommend_trips(mins, db=self.db)})

    def reports_weekly(self, h: Any, qs: dict) -> None:
        min_eff = int((self.engine.cfg.get("quotas") or {}).get("min_effective_focus_minutes", 10))
        ledger = self.db.get_weekly_ledger(min_effective_focus_minutes=min_eff)
        h._send_json({"ok": True, "ledger": ledger, "markdown": format_weekly_markdown(ledger, self.engine.cfg)})

    def history_overview(self, h: Any, qs: dict) -> None:
        gran = qs.get("granularity", ["day"])[0]
        limit = _safe_int(qs.get("limit", ["30"])[0], 30)
        self.engine.tick()
        h._send_json(get_history_overview(self.db, granularity=gran, limit=limit, cfg=self.engine.cfg))

    def history_logs(self, h: Any, qs: dict) -> None:
        h._send_json(
            search_history_logs(
                self.db,
                kind=qs.get("kind", ["all"])[0],
                date_from=qs.get("from", [""])[0],
                date_to=qs.get("to", [""])[0],
                query=qs.get("q", [""])[0],
                limit=_safe_int(qs.get("limit", ["50"])[0], 50),
                offset=_safe_int(qs.get("offset", ["0"])[0], 0),
            )
        )

    def history_usage(self, h: Any, qs: dict) -> None:
        h._send_json(get_period_usage(self.db, period=qs.get("period", [""])[0]))

    def history_swimlane(self, h: Any, qs: dict) -> None:
        day = qs.get("day", [""])[0] or self.engine.current_day_str()
        self.engine.tick()
        live = {"id": self.engine.session_id, "active_seconds": self.engine.active_seconds} if day == self.engine.current_day else None
        h._send_json({"ok": True, "day": day, "segments": self.db.day_swimlane(day, live_override=live)})

    def history_atlas(self, h: Any, qs: dict) -> None:
        h._send_json({"ok": True, "atlas": build_hub_atlas(self.db)})

    def history_blocks(self, h: Any, qs: dict) -> None:
        lim = _safe_int(qs.get("limit", ["50"])[0], 50)
        h._send_json({"ok": True, "blocks": self.db.recent_block_events(limit=lim)})

    def history_export(self, h: Any, qs: dict) -> None:
        h._send_json(build_history_export(self.db, self.engine.cfg))

    def highway_preview(self, h: Any, qs: dict) -> None:
        try:
            preview = build_highway_trip(
                trip_mode=qs.get("mode", ["fixed"])[0],
                from_city=qs.get("from", ["上海"])[0],
                to_city=qs.get("to", ["苏州"])[0],
                speed_kmh=_safe_float(qs.get("speed", ["100"])[0], 100.0),
                duration_minutes=_safe_int(qs.get("minutes", ["25"])[0], 25),
                corridor_code=qs.get("corridor", [""])[0],
                db=self.db,
            )
            h._send_json({"ok": True, "trip": preview})
        except Exception as err:
            h._send_json({"ok": False, "message": str(err)}, 400)

    # --- POST ---

    def mode_focus(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.start_focus(
            preset_id=str(body.get("preset_id", "coding")),
            title=str(body.get("title", "")),
            duration_minutes=_safe_int(body.get("duration_minutes", 25), 25),
            task_id=body.get("task_id"),
            visual_theme=str(body.get("visual_theme", "flight")),
            trip_spec=body.get("trip") if isinstance(body.get("trip"), dict) else None,
            is_warmup=bool(body.get("is_warmup", False)),
        )
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def mode_quick_focus(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.start_quick_focus(
            minutes=_safe_int(body.get("minutes", 25), 25),
            warmup=bool(body.get("warmup", False)),
            preset_id=str(body["preset_id"]) if body.get("preset_id") else None,
            title=str(body["title"]) if body.get("title") else None,
            goal_title=str(body["goal_title"]) if body.get("goal_title") else None,
        )
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def transport_update_goal(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.update_active_trip_goal(str(body.get("goal_title", "")))
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def transport_abandon(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.abandon_active_trip()
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def reports_export_weekly(self, h: Any, body: dict) -> None:
        min_eff = int((self.engine.cfg.get("quotas") or {}).get("min_effective_focus_minutes", 10))
        ledger = self.db.get_weekly_ledger(min_effective_focus_minutes=min_eff)
        md = format_weekly_markdown(ledger, self.engine.cfg)
        reports_dir = self.db.db_path.parent / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        filename = f"weekly-{ledger['week_start']}_to_{ledger['week_end']}.md"
        out_path = reports_dir / filename
        out_path.write_text(md, encoding="utf-8")
        h._send_json({"ok": True, "path": str(out_path), "filename": filename, "markdown": md, "ledger": ledger})

    def mode_play(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.start_play(
            duration_minutes=_safe_int(body.get("duration_minutes", 15), 15),
            title=str(body.get("title", "娱乐放松")),
            preset_id=str(body.get("preset_id", "play_default")),
        )
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def mode_rest(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.start_rest(
            reason=str(body.get("reason", "主动强制休息")),
            kind=str(body.get("kind", "forced")),
        )
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()})

    def mode_standby(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.stop_to_standby()
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def mode_work_idle(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.pause_work_to_idle()
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def emergency_pass(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.request_emergency_pass(
            reason=str(body.get("reason", "")),
            target=str(body.get("target", "")),
        )
        h._send_json(
            {"ok": ok, "message": msg, "status": self.engine.get_dashboard(), "policy": self.engine.get_policy()},
            200 if ok else 400,
        )

    def system_dnd(self, h: Any, body: dict) -> None:
        sname = str(body.get("shortcut_name") or self.engine.cfg.get("dnd_shortcut_name", "专注免打扰"))
        h._send_json(trigger_macos_dnd(sname, bool(body.get("enabled", True))))

    def mode_resume_idle(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.resume_from_idle(resume_previous=bool(body.get("resume_previous", True)))
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()})

    def mode_theme(self, h: Any, body: dict) -> None:
        ok = self.engine.set_visual_theme(str(body.get("visual_theme", "flight")))
        h._send_json({"ok": ok, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def report_idle(self, h: Any, body: dict) -> None:
        self.engine.report_hid_idle(
            idle_seconds=_safe_float(body.get("idle_seconds", 0.0), 0.0),
            screen_locked=bool(body.get("screen_locked", False)),
        )
        h._send_json({"ok": True, "policy": self.engine.get_policy()})

    def telemetry(self, h: Any, body: dict) -> None:
        res = self.engine.record_telemetry(
            app_name=str(body.get("app_name", "")),
            url=str(body.get("url", "")),
            seconds=_safe_float(body.get("seconds", 1.0), 1.0),
            blocked=bool(body.get("blocked", False)),
            source=str(body.get("source", "host")),
            action=str(body.get("action", "")),
            bundle_id=str(body.get("bundle_id", "")),
        )
        h._send_json({"ok": True, "verdict": res})

    def whitelist_domain(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.allow_domain_in_current_preset(str(body.get("domain", "")))
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def whitelist_app(self, h: Any, body: dict) -> None:
        ok, msg = self.engine.allow_app_in_current_preset(str(body.get("app_name", "")))
        h._send_json({"ok": ok, "message": msg, "status": self.engine.get_dashboard()}, 200 if ok else 400)

    def reorder_tasks(self, h: Any, body: dict) -> None:
        raw_ids = body.get("task_ids")
        if not isinstance(raw_ids, list):
            h._send_json({"ok": False, "message": "缺少 task_ids 排序列表"}, 400)
            return
        tasks = self.db.reorder_tasks(raw_ids)
        h._send_json({"ok": True, "tasks": tasks, "status": self.engine.get_dashboard()})

    def create_task(self, h: Any, body: dict) -> None:
        title = str(body.get("title", "")).strip()
        if not title:
            h._send_json({"ok": False, "message": "任务标题不能为空"}, 400)
            return
        task = self.db.create_task(
            title=title,
            preset_id=str(body.get("preset_id", "coding")),
            estimated_minutes=_safe_int(body.get("estimated_minutes", 25), 25),
        )
        h._send_json({"ok": True, "task": task, "status": self.engine.get_dashboard()})

    def update_task(self, h: Any, body: dict, task_id: int) -> None:
        updated = self.db.update_task(task_id, body)
        h._send_json({"ok": updated is not None, "task": updated, "status": self.engine.get_dashboard()})

    def session_reflection(self, h: Any, body: dict, session_id: int) -> None:
        updated_sess = self.engine.save_session_reflection(session_id, str(body.get("reflection", "")))
        h._send_json({"ok": updated_sess is not None, "session": updated_sess, "status": self.engine.get_dashboard()})

    def update_config(self, h: Any, body: dict) -> None:
        try:
            updated = self.engine.update_config(body)
            h._send_json({"ok": True, "config": updated, "status": self.engine.get_dashboard()})
        except ValueError as err:
            h._send_json({"ok": False, "message": str(err)}, 400)

    def mindful_complete(self, h: Any, body: dict) -> None:
        duration_sec = max(0, min(3600, _safe_int(body.get("duration_seconds", 60), 60)))
        cycles = max(0, min(500, _safe_int(body.get("cycles", 0), 0)))
        pattern = str(body.get("pattern", "4-4-4-4")).strip()[:40]
        mood = str(body.get("mood", "")).strip()[:40]
        decision = str(body.get("decision", "rest")).strip()[:40]
        self.db.log_event(
            "mindful_breathe",
            {
                "duration_seconds": duration_sec,
                "cycles": cycles,
                "pattern": pattern,
                "mood": mood,
                "decision": decision,
            },
        )
        h._send_json({"ok": True})

    def storage_compact(self, h: Any, body: dict) -> None:
        self.engine.flush_for_maintenance()
        if any(k in body for k in ("warm_after_days", "cold_after_days", "highway_cache_max_entries")):
            self.engine.update_config({
                "retention": {
                    k: _safe_int(body[k], 30)
                    for k in ("warm_after_days", "cold_after_days", "highway_cache_max_entries")
                    if k in body
                }
            })
        ret = self.engine._retention()
        res = run_compaction(
            self.db,
            warm_after_days=ret["warm_after_days"],
            cold_after_days=ret["cold_after_days"],
            highway_cache_max_entries=ret["highway_cache_max_entries"],
            force_vacuum=bool(body.get("force_vacuum", True)),
        )
        h._send_json({**res, "overview": get_history_overview(self.db, cfg=self.engine.cfg)})


class WorkbenchServer:
    def __init__(self, host: str = "127.0.0.1", port: int | None = None, db_path: Path = DB_PATH, config_path: Path = CONFIG_PATH) -> None:
        self.db = Database(db_path)
        self.engine = WorkbenchEngine(self.db, config_path=config_path)
        cfg = load_config(config_path)
        self.secret = (os.environ.get("WORKBENCH_SECRET") or "").strip() or load_or_create_secret(config_path)
        self.host = host
        self.port = int(port if port is not None else os.environ.get("WORKBENCH_PORT", cfg.get("port", 18421)))
        self._httpd: ThreadingHTTPServer | None = None
        self._stop_event = threading.Event()
        self._ticker_thread: threading.Thread | None = None

    def make_handler(self):
        web_dir = WEB_DIR
        api_secret = self.secret
        routes = _Routes(self.engine, self.db)

        get_routes = {
            "/api/health": routes.health,
            "/api/status": routes.status,
            "/api/policy": routes.policy,
            "/api/evaluate-url": routes.evaluate_url,
            "/api/evaluate-app": routes.evaluate_app,
            "/api/tasks": routes.list_tasks,
            "/api/transport/catalog": routes.transport_catalog,
            "/api/transport/recommend": routes.transport_recommend,
            "/api/reports/weekly": routes.reports_weekly,
            "/api/history/overview": routes.history_overview,
            "/api/history/logs": routes.history_logs,
            "/api/history/usage": routes.history_usage,
            "/api/history/swimlane": routes.history_swimlane,
            "/api/history/atlas": routes.history_atlas,
            "/api/history/blocks": routes.history_blocks,
            "/api/history/export": routes.history_export,
            "/api/transport/highway-preview": routes.highway_preview,
        }

        post_routes = {
            "/api/mode/focus": routes.mode_focus,
            "/api/mode/quick-focus": routes.mode_quick_focus,
            "/api/transport/goal": routes.transport_update_goal,
            "/api/transport/abandon": routes.transport_abandon,
            "/api/reports/export-weekly": routes.reports_export_weekly,
            "/api/mode/play": routes.mode_play,
            "/api/mode/rest": routes.mode_rest,
            "/api/mode/rest-free": routes.mode_standby,
            "/api/mode/standby": routes.mode_standby,
            "/api/mode/work-idle": routes.mode_work_idle,
            "/api/emergency-pass": routes.emergency_pass,
            "/api/system/dnd": routes.system_dnd,
            "/api/mode/resume-idle": routes.mode_resume_idle,
            "/api/mode/theme": routes.mode_theme,
            "/api/idle": routes.report_idle,
            "/api/telemetry": routes.telemetry,
            "/api/whitelist/domain": routes.whitelist_domain,
            "/api/whitelist/app": routes.whitelist_app,
            "/api/tasks": routes.create_task,
            "/api/tasks/reorder": routes.reorder_tasks,
            "/api/config": routes.update_config,
            "/api/mindful/complete": routes.mindful_complete,
            "/api/storage/compact": routes.storage_compact,
        }

        # (前缀, 段数, 末段固定值, 处理函数)；形状不符时按 404 处理
        post_prefix_routes = (
            ("/api/tasks/", 3, None, routes.update_task),
            ("/api/sessions/", 4, "reflection", routes.session_reflection),
        )

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(web_dir), **kwargs)

            def log_message(self, format: str, *args) -> None:
                return

            def end_headers(self) -> None:
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
                self.send_header("Pragma", "no-cache")
                self.send_header("Expires", "0")
                super().end_headers()

            def _send_cors(self) -> None:
                # 本地 Chrome MV3 扩展从 chrome-extension:// 源访问 127.0.0.1 API，需要允许跨域
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Workbench-Secret")

            def _require_auth(self, path: str) -> bool:
                if not path.startswith("/api/"):
                    return True
                if hmac.compare_digest(self.headers.get("X-Workbench-Secret", ""), api_secret):
                    return True
                self._send_json({"ok": False, "message": "未授权：缺少或错误的共享密钥"}, 401)
                return False

            def _send_html_with_secret(self, file_path: Path) -> None:
                try:
                    html = file_path.read_text(encoding="utf-8")
                except OSError:
                    self._send_json({"ok": False, "message": "Not Found"}, 404)
                    return
                injected = f"<script>window.LW_SECRET = {json.dumps(api_secret)};</script>"
                html = html.replace("</head>", f"{injected}\n</head>", 1) if "</head>" in html else injected + html
                data = html.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_json(self, payload: Any, status: int = 200) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self._send_cors()
                self.end_headers()
                self.wfile.write(data)

            def _read_json(self) -> dict[str, Any]:
                length = _safe_int(self.headers.get("Content-Length", "0"), 0)
                if length <= 0 or length > 2_000_000:
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def do_OPTIONS(self) -> None:
                self.send_response(HTTPStatus.NO_CONTENT)
                self._send_cors()
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path

                if not self._require_auth(path):
                    return

                route = get_routes.get(path)
                if route is not None:
                    route(self, parse_qs(parsed.query))
                    return

                if path in ("/", "/index.html", "/blocked.html"):
                    self._send_html_with_secret(web_dir / ("blocked.html" if path == "/blocked.html" else "index.html"))
                    return
                super().do_GET()

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                if not self._require_auth(path):
                    return
                body = self._read_json()

                route = post_routes.get(path)
                if route is not None:
                    route(self, body)
                    return

                for prefix, segs, tail, fn in post_prefix_routes:
                    if not path.startswith(prefix):
                        continue
                    parts = path.strip("/").split("/")
                    if len(parts) == segs and parts[2].isdigit() and (tail is None or parts[segs - 1] == tail):
                        fn(self, body, int(parts[2]))
                        return
                    break

                self._send_json({"ok": False, "message": "Not Found"}, 404)

            def do_DELETE(self) -> None:
                raw_path = urlparse(self.path).path
                if not self._require_auth(raw_path):
                    return
                parts = raw_path.strip("/").split("/")
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "tasks" and parts[2].isdigit():
                    ok = routes.db.delete_task(int(parts[2]))
                    self._send_json({"ok": ok, "status": routes.engine.get_dashboard()})
                    return
                self._send_json({"ok": False, "message": "Not Found"}, 404)

        return Handler

    def start_background(self) -> None:
        self._httpd = ThreadingHTTPServer((self.host, self.port), self.make_handler())
        self.port = self._httpd.server_address[1]
        self._stop_event.clear()

        def _tick_loop():
            while not self._stop_event.wait(1.0):
                try:
                    self.engine.tick()
                except Exception:
                    pass

        self._ticker_thread = threading.Thread(target=_tick_loop, daemon=True)
        self._ticker_thread.start()
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def serve_forever(self) -> None:
        self.start_background()
        signal.signal(signal.SIGTERM, lambda *_: self._stop_event.set())
        print(f"[workbench-api] listening on http://{self.host}:{self.port}")
        sys.stdout.flush()
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(0.3)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        self._stop_event.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        self.engine.shutdown(time.time())
        self.db.close()


if __name__ == "__main__":
    WorkbenchServer().serve_forever()
