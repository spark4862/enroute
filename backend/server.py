#!/usr/bin/env python3
"""server.py —— 人生工作台本地 HTTP API 路由与静态资源服务。"""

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
        engine = self.engine
        db = self.db
        web_dir = WEB_DIR
        api_secret = self.secret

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
                qs = parse_qs(parsed.query)

                if not self._require_auth(path):
                    return

                if path == "/api/health":
                    self._send_json({"ok": True, "mode": engine.mode, "extension_path": str(ROOT_DIR / "extension")})
                    return
                if path == "/api/status":
                    self._send_json(engine.get_dashboard())
                    return
                if path == "/api/policy":
                    self._send_json(engine.get_policy())
                    return
                if path == "/api/evaluate-url":
                    self._send_json(engine.evaluate_url(qs.get("url", [""])[0]))
                    return
                if path == "/api/evaluate-app":
                    self._send_json(engine.evaluate_app(qs.get("app", [""])[0]))
                    return
                if path == "/api/tasks":
                    self._send_json({"tasks": db.list_tasks()})
                    return
                if path == "/api/transport/catalog":
                    self._send_json(get_catalog())
                    return
                if path == "/api/transport/recommend":
                    mins = _safe_int(qs.get("minutes", ["25"])[0], 25)
                    self._send_json({"ok": True, "recommendations": recommend_trips(mins, db=db)})
                    return
                if path == "/api/reports/weekly":
                    ledger = db.get_weekly_ledger()
                    self._send_json({"ok": True, "ledger": ledger, "markdown": format_weekly_markdown(ledger, engine.cfg)})
                    return
                if path == "/api/history/overview":
                    gran = qs.get("granularity", ["day"])[0]
                    limit = _safe_int(qs.get("limit", ["30"])[0], 30)
                    engine.tick()
                    self._send_json(get_history_overview(db, granularity=gran, limit=limit, cfg=engine.cfg))
                    return
                if path == "/api/history/logs":
                    res = search_history_logs(
                        db,
                        kind=qs.get("kind", ["all"])[0],
                        date_from=qs.get("from", [""])[0],
                        date_to=qs.get("to", [""])[0],
                        query=qs.get("q", [""])[0],
                        limit=_safe_int(qs.get("limit", ["50"])[0], 50),
                        offset=_safe_int(qs.get("offset", ["0"])[0], 0),
                    )
                    self._send_json(res)
                    return
                if path == "/api/history/usage":
                    self._send_json(get_period_usage(db, period=qs.get("period", [""])[0]))
                    return
                if path == "/api/history/swimlane":
                    day = qs.get("day", [""])[0] or engine.current_day_str()
                    engine.tick()
                    live = {"id": engine.session_id, "active_seconds": engine.active_seconds} if day == engine.current_day else None
                    self._send_json({"ok": True, "day": day, "segments": db.day_swimlane(day, live_override=live)})
                    return
                if path == "/api/history/atlas":
                    self._send_json({"ok": True, "atlas": build_hub_atlas(db)})
                    return
                if path == "/api/history/export":
                    self._send_json(build_history_export(db, engine.cfg))
                    return
                if path == "/api/transport/highway-preview":
                    try:
                        preview = build_highway_trip(
                            trip_mode=qs.get("mode", ["fixed"])[0],
                            from_city=qs.get("from", ["上海"])[0],
                            to_city=qs.get("to", ["苏州"])[0],
                            speed_kmh=_safe_float(qs.get("speed", ["100"])[0], 100.0),
                            duration_minutes=_safe_int(qs.get("minutes", ["25"])[0], 25),
                            corridor_code=qs.get("corridor", [""])[0],
                            db=db,
                        )
                        self._send_json({"ok": True, "trip": preview})
                    except Exception as err:
                        self._send_json({"ok": False, "message": str(err)}, 400)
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

                if path == "/api/mode/focus":
                    ok, msg = engine.start_focus(
                        preset_id=str(body.get("preset_id", "coding")),
                        title=str(body.get("title", "")),
                        duration_minutes=_safe_int(body.get("duration_minutes", 25), 25),
                        task_id=body.get("task_id"),
                        visual_theme=str(body.get("visual_theme", "flight")),
                        trip_spec=body.get("trip") if isinstance(body.get("trip"), dict) else None,
                    )
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/transport/abandon":
                    ok, msg = engine.abandon_active_trip()
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/reports/export-weekly":
                    ledger = db.get_weekly_ledger()
                    md = format_weekly_markdown(ledger, engine.cfg)
                    reports_dir = db.db_path.parent / "reports"
                    reports_dir.mkdir(parents=True, exist_ok=True)
                    filename = f"weekly-{ledger['week_start']}_to_{ledger['week_end']}.md"
                    out_path = reports_dir / filename
                    out_path.write_text(md, encoding="utf-8")
                    self._send_json({"ok": True, "path": str(out_path), "filename": filename, "markdown": md, "ledger": ledger})
                    return

                if path == "/api/mode/play":
                    ok, msg = engine.start_play(
                        duration_minutes=_safe_int(body.get("duration_minutes", 15), 15),
                        title=str(body.get("title", "娱乐放松")),
                        preset_id=str(body.get("preset_id", "play_default")),
                    )
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/mode/rest":
                    ok, msg = engine.start_rest(
                        reason=str(body.get("reason", "主动强制休息")),
                        kind=str(body.get("kind", "forced")),
                    )
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()})
                    return

                if path in ("/api/mode/rest-free", "/api/mode/standby"):
                    ok, msg = engine.stop_to_standby()
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/mode/work-idle":
                    ok, msg = engine.pause_work_to_idle()
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/emergency-pass":
                    ok, msg = engine.request_emergency_pass(
                        reason=str(body.get("reason", "")),
                        target=str(body.get("target", "")),
                    )
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard(), "policy": engine.get_policy()}, 200 if ok else 400)
                    return

                if path == "/api/system/dnd":
                    sname = str(body.get("shortcut_name") or engine.cfg.get("dnd_shortcut_name", "专注免打扰"))
                    self._send_json(trigger_macos_dnd(sname, bool(body.get("enabled", True))))
                    return

                if path == "/api/mode/resume-idle":
                    ok, msg = engine.resume_from_idle(resume_previous=bool(body.get("resume_previous", True)))
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()})
                    return

                if path == "/api/mode/theme":
                    ok = engine.set_visual_theme(str(body.get("visual_theme", "flight")))
                    self._send_json({"ok": ok, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/idle":
                    engine.report_hid_idle(
                        idle_seconds=_safe_float(body.get("idle_seconds", 0.0), 0.0),
                        screen_locked=bool(body.get("screen_locked", False)),
                    )
                    self._send_json({"ok": True, "policy": engine.get_policy()})
                    return

                if path == "/api/telemetry":
                    res = engine.record_telemetry(
                        app_name=str(body.get("app_name", "")),
                        url=str(body.get("url", "")),
                        seconds=_safe_float(body.get("seconds", 1.0), 1.0),
                        blocked=bool(body.get("blocked", False)),
                        source=str(body.get("source", "host")),
                    )
                    self._send_json({"ok": True, "verdict": res})
                    return

                if path == "/api/whitelist/domain":
                    ok, msg = engine.allow_domain_in_current_preset(str(body.get("domain", "")))
                    self._send_json({"ok": ok, "message": msg, "status": engine.get_dashboard()}, 200 if ok else 400)
                    return

                if path == "/api/tasks":
                    title = str(body.get("title", "")).strip()
                    if not title:
                        self._send_json({"ok": False, "message": "任务标题不能为空"}, 400)
                        return
                    task = db.create_task(
                        title=title,
                        preset_id=str(body.get("preset_id", "coding")),
                        estimated_minutes=_safe_int(body.get("estimated_minutes", 25), 25),
                    )
                    self._send_json({"ok": True, "task": task, "status": engine.get_dashboard()})
                    return

                if path.startswith("/api/tasks/"):
                    parts = path.strip("/").split("/")
                    if len(parts) == 3 and parts[2].isdigit():
                        updated = db.update_task(int(parts[2]), body)
                        self._send_json({"ok": updated is not None, "task": updated, "status": engine.get_dashboard()})
                        return

                if path.startswith("/api/sessions/") and path.endswith("/reflection"):
                    parts = path.strip("/").split("/")
                    if len(parts) == 4 and parts[2].isdigit():
                        updated_sess = db.update_session_reflection(int(parts[2]), str(body.get("reflection", "")))
                        self._send_json({"ok": updated_sess is not None, "session": updated_sess, "status": engine.get_dashboard()})
                        return

                if path == "/api/config":
                    try:
                        updated = engine.update_config(body)
                        self._send_json({"ok": True, "config": updated, "status": engine.get_dashboard()})
                    except ValueError as err:
                        self._send_json({"ok": False, "message": str(err)}, 400)
                    return

                if path == "/api/storage/compact":
                    engine.flush_for_maintenance()
                    if any(k in body for k in ("warm_after_days", "cold_after_days", "highway_cache_max_entries")):
                        engine.update_config({
                            "retention": {
                                k: _safe_int(body[k], 30)
                                for k in ("warm_after_days", "cold_after_days", "highway_cache_max_entries")
                                if k in body
                            }
                        })
                    ret = engine._retention()
                    res = run_compaction(
                        db,
                        warm_after_days=ret["warm_after_days"],
                        cold_after_days=ret["cold_after_days"],
                        highway_cache_max_entries=ret["highway_cache_max_entries"],
                        force_vacuum=bool(body.get("force_vacuum", True)),
                    )
                    self._send_json({**res, "overview": get_history_overview(db, cfg=engine.cfg)})
                    return

                self._send_json({"ok": False, "message": "Not Found"}, 404)

            def do_DELETE(self) -> None:
                raw_path = urlparse(self.path).path
                if not self._require_auth(raw_path):
                    return
                parts = raw_path.strip("/").split("/")
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "tasks" and parts[2].isdigit():
                    ok = db.delete_task(int(parts[2]))
                    self._send_json({"ok": ok, "status": engine.get_dashboard()})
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
