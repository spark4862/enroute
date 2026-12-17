#!/usr/bin/env python3
"""test_workbench.py —— 在途 (Enroute) 后端核心状态机、额度闭环、黑白名单预设与 HTTP API 验证。"""

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from compaction import checkpoint_wal, get_storage_stats, run_compaction
from history_service import build_hub_atlas, get_history_overview, get_period_usage, search_history_logs
from policy import evaluate_url_access
from server import WorkbenchServer
from state_machine import WorkbenchEngine
from storage import Database, load_config
from transport import build_flight_trip, build_highway_trip, build_hsr_trip, get_catalog, recommend_trips


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


class TestWorkbenchEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = Database(self.root / "wb.db")
        self.cfg_path = self.root / "config.json"
        self.clock = FakeClock()
        self.engine = WorkbenchEngine(self.db, config_path=self.cfg_path, now_fn=self.clock)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_default_rest_free_allows_only_comms(self) -> None:
        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "free")
        self.assertFalse(self.engine.get_policy()["keep_workbench_front"])
        self.assertTrue(self.engine.evaluate_app("WeChat")["allowed"])
        self.assertTrue(self.engine.evaluate_app("微信")["allowed"])
        self.assertTrue(self.engine.evaluate_app("QQ")["allowed"])
        # 不能因为名字含 QQ 就放行 QQ音乐
        self.assertFalse(self.engine.evaluate_app("QQ音乐")["allowed"])
        self.assertFalse(self.engine.evaluate_app("Code")["allowed"])
        self.assertFalse(self.engine.evaluate_app("Google Chrome")["allowed"])
        self.assertFalse(self.engine.evaluate_url("https://github.com/test")["allowed"])

    @unittest.skipUnless(shutil.which("node"), "需要 node 才能比对扩展侧策略判定")
    def test_extension_policy_matches_backend_policy(self) -> None:
        """扩展 policy.js 与后端 policy.py 对同一组模式/预设/URL 必须给出相同裁决。

        仅覆盖 ASCII 域名：浏览器 URL 解析会把国际化域名转成 punycode，后端不会，两者在此存在已知差异。
        """
        cfg = self.engine.cfg
        base_policy = self.engine.get_policy()
        urls = [
            "",
            "https://www.bilibili.com/video/BV1",
            "https://bilibili.com",
            "https://m.bilibili.com/x",
            "https://github.com/a/b",
            "https://docs.github.com/en",
            "https://news.ycombinator.com/",
            "https://feishu.cn/docs",
            "https://example.com:8443/path?q=1",
            "https://user:pw@example.com/x",
            "HTTPS://WWW.Example.COM/Path",
            "bilibili.com",
            "not a url",
            f"http://127.0.0.1:{cfg.get('port', 18421)}/index.html",
            "http://localhost:3000/app",
            "chrome://extensions",
            "edge://settings",
            "about:blank",
            "chrome-extension://abc/blocked.html",
            "extension://abc/page",
        ]
        presets = [None] + list(cfg.get("presets", []))
        cases = []
        for mode in ("rest", "standby", "idle", "focus", "play", "unknown"):
            for preset in presets:
                for url in urls:
                    policy = dict(base_policy)
                    policy.update({"mode": mode, "preset": preset, "emergency_pass_active": False})
                    cases.append({"url": url, "policy": policy})

        proc = subprocess.run(
            ["node", str(BACKEND_DIR / "tests" / "policy_parity.js")],
            input=json.dumps(cases),
            capture_output=True,
            text=True,
            check=True,
        )
        actual = json.loads(proc.stdout)
        self.assertEqual(len(actual), len(cases))

        for case, got in zip(cases, actual):
            policy = case["policy"]
            expected = evaluate_url_access(cfg, policy["mode"], policy["preset"], case["url"])
            preset_id = (policy["preset"] or {}).get("id")
            with self.subTest(mode=policy["mode"], preset=preset_id, url=case["url"]):
                self.assertEqual(got["allowed"], bool(expected["allowed"]))
                self.assertEqual(got["domain"], expected["domain"])
                self.assertEqual(got["reason"], expected["reason"])

    def test_focus_presets_whitelist_vs_blacklist_and_completion(self) -> None:
        task = self.db.create_task("写状态机测试", preset_id="coding", estimated_minutes=25)
        ok, _ = self.engine.start_focus("coding", "", 25, task_id=task["id"], visual_theme="flight")
        self.assertTrue(ok)
        self.assertEqual(self.engine.mode, "focus")
        self.assertEqual(self.engine.title, "写状态机测试")
        self.assertEqual(self.engine.visual_theme, "flight")

        # 编程预设默认：应用白名单（放行 Code、拦截 Steam/未列入应用）+ 网页黑名单（放行一般网页、拦截 bilibili 等黑名单域名）
        self.assertTrue(self.engine.evaluate_app("Code")["allowed"])
        self.assertFalse(self.engine.evaluate_app("Steam")["allowed"])
        self.assertFalse(self.engine.evaluate_app("Photoshop")["allowed"])
        self.assertTrue(self.engine.evaluate_url("https://docs.github.com/en")["allowed"])
        self.assertTrue(self.engine.evaluate_url("https://news.ycombinator.com/")["allowed"])
        self.assertFalse(self.engine.evaluate_url("https://www.bilibili.com/video/BV1")["allowed"])

        # 切换到「文档与写作」（应用白名单 + 网页白名单）
        self.engine.start_focus("writing", "写文档", 10)
        self.assertTrue(self.engine.evaluate_app("Obsidian")["allowed"])
        self.assertFalse(self.engine.evaluate_app("Code")["allowed"])
        self.assertTrue(self.engine.evaluate_url("https://feishu.cn/docs")["allowed"])
        self.assertFalse(self.engine.evaluate_url("https://news.ycombinator.com/")["allowed"])

        # 一键加当前预设白名单
        ok_wl, _ = self.engine.allow_domain_in_current_preset("https://news.ycombinator.com/news")
        self.assertTrue(ok_wl)
        self.assertTrue(self.engine.evaluate_url("https://news.ycombinator.com/")["allowed"])
        # 全局黑名单依然不能靠一键预设白名单绕过
        ok_bl, _ = self.engine.allow_domain_in_current_preset("https://www.bilibili.com")
        self.assertFalse(ok_bl)

        # 切回 coding 验证完整 25 分钟完成流程（使用默认 HO1251 75m 航班接力 25m）
        self.engine.start_focus("coding", "写状态机测试", 25, task_id=task["id"], visual_theme="flight")

        # 模拟完成 25 分钟专注（按 10 秒步进推进）
        for _ in range(150):
            self.clock.advance(10)
            self.engine.tick()

        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "free")
        policy = self.engine.get_policy()
        self.assertIsNotNone(policy["popup"])
        self.assertEqual(policy["popup"]["kind"], "focus_completed")

        # 专注 25 分钟应赚取 10 分钟娱乐额度（基础 30m + 赚取 10m = 40m）
        quota = self.engine.get_play_quota()
        self.assertAlmostEqual(quota["earned_seconds"], 600.0, delta=10.0)
        self.assertAlmostEqual(quota["total_seconds"], 2400.0, delta=10.0)

    def test_transport_relay_abandon_and_completion_passport(self) -> None:
        # 1) 选长途高铁 G1（268m, 1318km），工作 45 分钟，应停在途且尚未计入完成护照
        ok, _ = self.engine.start_focus(
            "coding", "长途高铁第一段", 45,
            trip_spec={"vehicle_type": "hsr", "schedule_id": "G1"},
        )
        self.assertTrue(ok)
        for _ in range(270):
            self.clock.advance(10)
            self.engine.tick()

        self.assertIsNotNone(self.engine.active_trip)
        self.assertAlmostEqual(self.engine.active_trip["elapsed_seconds"], 2700, delta=10)
        stats0 = self.db.get_transport_stats()
        self.assertEqual(stats0["total_trips"], 0)
        self.assertEqual(stats0["total_km"], 0.0)

        # 2) 未走完 G1 直接切换为短途高铁 C2001（30m, 117km），旧行程必须作废不计里程，且 60m 请求被适配成 30m
        ok2, _ = self.engine.start_focus(
            "coding", "短途高铁", 60,
            trip_spec={"vehicle_type": "hsr", "schedule_id": "C2001"},
        )
        self.assertTrue(ok2)
        self.assertEqual(self.engine.planned_seconds, 1800)  # 工作时长适配高铁 30m
        for _ in range(180):
            self.clock.advance(10)
            self.engine.tick()

        self.assertIsNone(self.engine.active_trip)
        stats1 = self.db.get_transport_stats()
        self.assertEqual(stats1["by_vehicle"]["hsr"]["trips"], 1)
        self.assertEqual(stats1["by_vehicle"]["hsr"]["total_km"], 117.0)
        self.assertEqual(stats1["by_vehicle"]["hsr"]["total_seconds"], 1800)
        self.assertEqual(stats1["by_vehicle"]["flight"]["trips"], 0)

        # 抵达信息随专注完成弹窗一起下发，供前端做抵达仪式
        popup = self.engine.get_policy()["popup"]
        self.assertEqual(popup["kind"], "focus_completed")
        self.assertEqual(popup["extra"]["trip"]["vehicle_type"], "hsr")
        self.assertEqual(popup["extra"]["trip"]["total_km"], 117.0)

        # 3) 高速自由巡航：提前中断不计里程；完整跑完计入高速里程
        ok3, _ = self.engine.start_focus(
            "coding", "高速巡航中断", 30,
            trip_spec={"vehicle_type": "highway", "trip_mode": "cruise", "from_city": "上海", "to_city": "北京", "speed_kmh": 100},
        )
        self.assertTrue(ok3)
        for _ in range(30):  # 只跑 5 分钟就退出
            self.clock.advance(10)
            self.engine.tick()
        self.engine.stop_to_standby()
        self.assertIsNone(self.engine.active_trip)
        self.assertEqual(self.db.get_transport_stats()["by_vehicle"]["highway"]["trips"], 0)

        # 完整跑完一次 30m @ 100 km/h 自由巡航 -> +1 趟 / +50 km
        ok4, _ = self.engine.start_focus(
            "coding", "高速巡航完成", 30,
            trip_spec={"vehicle_type": "highway", "trip_mode": "cruise", "from_city": "上海", "to_city": "北京", "speed_kmh": 100},
        )
        self.assertTrue(ok4)
        for _ in range(180):
            self.clock.advance(10)
            self.engine.tick()
        stats2 = self.db.get_transport_stats()
        self.assertEqual(stats2["by_vehicle"]["highway"]["trips"], 1)
        self.assertAlmostEqual(stats2["by_vehicle"]["highway"]["total_km"], 50.0, delta=0.5)
        self.assertEqual(stats2["by_vehicle"]["hsr"]["trips"], 1)  # 互不干扰

    def test_play_quota_cumulative_continuous_cooldown_and_rest_lock(self) -> None:
        # 初始有 30m 保底，且首次不能一次用完、连续上限 20m
        quota = self.engine.get_play_quota()
        self.assertEqual(quota["max_requestable_seconds"], 1200)  # 20m

        ok_too_long, _ = self.engine.start_play(25)
        self.assertFalse(ok_too_long)

        # 第一段：5 分钟娱乐 -> 结束后应回到不置顶的自由休息 rest(free)，不触发冷却锁定
        ok_play, _ = self.engine.start_play(5, title="刷短视频")
        self.assertTrue(ok_play)
        self.assertEqual(self.engine.mode, "play")
        self.assertTrue(self.engine.evaluate_app("Steam")["allowed"])
        self.assertTrue(self.engine.evaluate_url("https://www.bilibili.com/video/1")["allowed"])

        # 按常规分段心跳记录 5 分钟娱乐网站访问统计（单次上限 60s）
        for _ in range(5):
            self.engine.record_telemetry(url="https://www.bilibili.com/video/1", seconds=60, blocked=False, source="extension")

        for _ in range(30):
            self.clock.advance(10)
            self.engine.tick()

        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "free")
        self.assertFalse(self.engine.play_locked)
        self.assertFalse(self.engine.get_policy()["keep_workbench_front"])
        quota_after_5m = self.engine.get_play_quota()
        self.assertAlmostEqual(quota_after_5m["continuous_used_seconds"], 300.0, delta=10.0)
        self.assertEqual(quota_after_5m["max_requestable_seconds"], 900)  # 本轮仅剩 15m 连续额度

        # 再申请 15 分钟娱乐 -> 累计满 20 分钟后才触发 cooldown 强制置顶休息
        ok_play2, _ = self.engine.start_play(15, title="刷长视频")
        self.assertTrue(ok_play2)
        for _ in range(90):
            self.clock.advance(10)
            self.engine.tick()

        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "cooldown")
        self.assertTrue(self.engine.play_locked)
        self.assertTrue(self.engine.get_policy()["keep_workbench_front"])
        self.assertFalse(self.engine.evaluate_app("Steam")["allowed"])
        self.assertTrue(self.engine.evaluate_app("微信")["allowed"])

        # 休息不满 5 分钟不能立即再申请娱乐
        ok_cheat, _ = self.engine.start_play(5)
        self.assertFalse(ok_cheat)

        # 休息满 5 分钟冷却后自动退回自由休息并解锁
        for _ in range(31):
            self.clock.advance(10)
            self.engine.tick()
        self.assertFalse(self.engine.play_locked)
        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "free")
        self.assertAlmostEqual(self.engine.continuous_play_seconds, 0.0, delta=1.0)

        # 再测专注 >=5m 重置连续娱乐累计：先玩 10m，再专注 5m
        ok_p2, _ = self.engine.start_play(10)
        self.assertTrue(ok_p2)
        for _ in range(60):
            self.clock.advance(10)
            self.engine.tick()
        self.assertFalse(self.engine.play_locked)
        self.assertGreaterEqual(self.engine.continuous_play_seconds, 590)

        self.engine.start_focus("research", "调研文档", 10)
        # 调研是黑名单模式：放行普通网站、屏蔽 B 站
        self.assertTrue(self.engine.evaluate_url("https://wikipedia.org")["allowed"])
        self.assertFalse(self.engine.evaluate_url("https://www.bilibili.com")["allowed"])
        for _ in range(30):
            self.clock.advance(10)
            self.engine.tick()
        self.assertFalse(self.engine.play_locked)
        self.assertEqual(self.engine.continuous_play_seconds, 0.0)

        # 检查娱乐网站分析数据
        dash = self.engine.get_dashboard()
        ent = dash["entertainment_domains"]
        self.assertTrue(any(d["domain"] == "bilibili.com" and d["seconds"] == 300 for d in ent))

    def test_idle_detection_substate_no_play_idle_and_resume(self) -> None:
        # 娱乐期间放宽 Idle：即使长时间无键鼠操作也不打断进入 Idle
        self.engine.start_play(10, title="看番剧")
        for _ in range(18):
            self.clock.advance(10)
            self.engine.tick()
        self.engine.report_hid_idle(300.0, screen_locked=False)
        self.assertEqual(self.engine.mode, "play")
        self.engine.stop_to_standby()

        self.engine.start_focus("coding", "修 Bug", 30)
        for _ in range(60):  # 10 分钟真实专注
            self.clock.advance(10)
            self.engine.tick()

        # 再空跑 3 分钟（180s）模拟期间一直没动键鼠直到触发 Idle 阈值
        for _ in range(18):
            self.clock.advance(10)
            self.engine.tick()
        self.engine.report_hid_idle(180.0, screen_locked=False)

        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "idle")
        self.assertFalse(self.engine.get_policy()["keep_workbench_front"])
        # 回到电脑前（模拟 2 分钟实时离座步进，不触发 >30s 睡眠保护）
        for _ in range(12):
            self.clock.advance(10)
            self.engine.tick()
        self.engine.report_hid_idle(1.0, screen_locked=False)
        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "free")
        policy = self.engine.get_policy()
        self.assertEqual(policy["popup"]["kind"], "idle_returned")
        dash = self.engine.get_dashboard()
        self.assertGreaterEqual(dash["summary"]["idle_seconds"], 280)
        self.assertGreaterEqual(dash["summary"]["rest_seconds"], dash["summary"]["idle_seconds"])

        # 选择恢复原专注任务，计划时长应接近 20 分钟（30 - 10，Idle 前 3 分钟被扣回）
        ok, _ = self.engine.resume_from_idle(resume_previous=True)
        self.assertTrue(ok)
        self.assertEqual(self.engine.mode, "focus")
        self.assertAlmostEqual(self.engine.planned_seconds, 1200, delta=15)

    def test_telemetry_clamps_abnormal_seconds_and_blocked_safe_url(self) -> None:
        self.engine.start_play(10, title="测试异常遥测钳位")
        # 休眠唤醒/非法值不会把数小时误记进网站或应用耗时
        self.engine.record_telemetry(url="https://www.bilibili.com/video/2", seconds=3600, blocked=False, source="extension")
        self.engine.record_telemetry(url="https://www.bilibili.com/video/2", seconds=-25, blocked=False, source="extension")
        self.engine.record_telemetry(url="https://www.bilibili.com/video/2", seconds=float("nan"), blocked=False, source="extension")
        self.engine.record_telemetry(url="https://www.bilibili.com/video/2", seconds=float("inf"), blocked=False, source="extension")
        self.engine.record_telemetry(app_name="Steam", seconds=9999, blocked=False, source="host")
        self.engine.record_telemetry(app_name="Steam", seconds=-10, blocked=False, source="host")

        dash = self.engine.get_dashboard()
        bili = next((d for d in dash["entertainment_domains"] if d["domain"] == "bilibili.com"), None)
        self.assertIsNotNone(bili)
        self.assertEqual(bili["seconds"], 60.0)
        steam = next((a for a in dash["app_stats"] if a["app_name"] == "Steam"), None)
        self.assertIsNotNone(steam)
        self.assertEqual(steam["seconds"], 60.0)

        # 验证拦截页共享核心仅放行 http/https 跳回，拒绝 javascript:/data:/file: 等协议
        node = shutil.which("node")
        if node is None:
            self.skipTest("系统未安装 node，跳过拦截页安全 URL 校验")
        core_path = BACKEND_DIR.parent / "extension" / "blocked_core.js"
        script = (
            "const { safeHttpUrl } = require(process.argv[1]);"
            "const cases = JSON.parse(process.argv[2]);"
            "process.stdout.write(JSON.stringify(cases.map(safeHttpUrl)));"
        )
        urls = [
            "https://www.bilibili.com/video/1?t=10",
            "http://127.0.0.1:3000/page",
            "javascript:alert(window.LW_SECRET)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "file:///etc/passwd",
            "//evil.example.com/phish",
            "",
        ]
        proc = subprocess.run([node, "-e", script, str(core_path), json.dumps(urls)], capture_output=True, text=True, check=True)
        outs = json.loads(proc.stdout)
        self.assertEqual(outs[0], "https://www.bilibili.com/video/1?t=10")
        self.assertEqual(outs[1], "http://127.0.0.1:3000/page")
        self.assertEqual(outs[2:], ["", "", "", "", "", ""])

    def test_state_machine_invariants_strict_lock_manual_idle_popup_ttl_warmup_and_quick_focus_todo(self) -> None:
        # 1) start_quick_focus 优先取待办清单第 1 项，而非上次专注标题
        self.engine.start_focus("coding", "旧的上次题目", 25)
        self.engine.stop_to_standby()
        self.db.create_task("较早待办任务", preset_id="coding", estimated_minutes=20)
        top_task = self.db.create_task("待办第一项任务", preset_id="coding", estimated_minutes=30)
        self.assertEqual(self.db.list_tasks(include_done=False)[0]["id"], top_task["id"])
        ok_q, _ = self.engine.start_quick_focus(minutes=25, warmup=False)
        self.assertTrue(ok_q)
        self.assertEqual(self.engine.title, "待办第一项任务")
        self.assertEqual(self.engine.task_id, top_task["id"])
        self.engine.stop_to_standby()

        # 2) 严格锁期间拦截 start_play / start_rest(free|forced) / allow_domain / allow_app
        self.engine.update_config({"strict_mode": True})
        ok_f, _ = self.engine.start_focus("writing", "严格专注不变量测试", 25)
        self.assertTrue(ok_f)
        self.assertTrue(self.engine.is_strict_locked())

        self.assertFalse(self.engine.start_play(5)[0])
        self.assertFalse(self.engine.start_rest(kind="free")[0])
        self.assertFalse(self.engine.start_rest(kind="forced")[0])
        self.assertFalse(self.engine.allow_domain_in_current_preset("https://news.ycombinator.com")[0])
        self.assertFalse(self.engine.allow_app_in_current_preset("Raycast")[0])

        # 3) 手动暂停专注 (_manual_idle) 不得被键鼠活动自动踢回自由休息
        ok_pause, _ = self.engine.pause_work_to_idle()
        self.assertTrue(ok_pause)
        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "idle")
        self.assertTrue(self.engine._manual_idle)
        for _ in range(3):
            self.clock.advance(5)
            self.engine.report_hid_idle(0.5, screen_locked=False)
        self.assertEqual(self.engine.mode, "rest")
        self.assertEqual(self.engine.rest_kind, "idle")
        self.assertTrue(self.engine.get_policy()["can_resume_idle"])
        ok_res, _ = self.engine.resume_from_idle(True)
        self.assertTrue(ok_res)
        self.assertEqual(self.engine.mode, "focus")
        self.assertFalse(self.engine._manual_idle)

        # 关闭严格锁需在非锁定态：先走完专注以测试 20s 弹窗 TTL（多端并发轮询不丢）
        for _ in range(155):
            if self.engine.mode != "focus":
                break
            self.clock.advance(10)
            self.engine.tick()
        self.assertEqual(self.engine.mode, "rest")
        pol1 = self.engine.get_policy()
        pol2 = self.engine.get_policy()
        self.assertIsNotNone(pol1["popup"])
        self.assertEqual(pol1["popup"]["id"], pol2["popup"]["id"])
        self.clock.advance(25)
        pol3 = self.engine.get_policy()
        self.assertIsNone(pol3["popup"])

        # 4) 热身标志 (is_warmup / warmup_upgraded) 跨手动 Idle 与跨午夜 rollover 必须保留，退出专注后清零
        self.engine.update_config({"strict_mode": False})
        ok_w, _ = self.engine.start_focus("coding", "热身保留测试", 5, is_warmup=True)
        self.assertTrue(ok_w)
        self.assertTrue(self.engine.is_warmup)
        self.engine.pause_work_to_idle()
        self.assertFalse(self.engine.is_warmup)
        self.engine.resume_from_idle(True)
        self.assertTrue(self.engine.is_warmup)
        self.clock.advance(86400)  # 跨午夜 rollover
        self.engine.tick()
        self.assertEqual(self.engine.mode, "focus")
        self.assertTrue(self.engine.is_warmup)
        self.engine.stop_to_standby()
        self.assertFalse(self.engine.is_warmup)
        self.assertFalse(self.engine.warmup_upgraded)


class TestWorkbenchHTTPAPI(unittest.TestCase):
    def test_api_requires_shared_secret(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv = WorkbenchServer(host="127.0.0.1", port=0, db_path=root / "wb.db", config_path=root / "cfg.json")
            srv.start_background()
            base = f"http://127.0.0.1:{srv.port}"
            try:
                bare = urllib.request.build_opener()
                with self.assertRaises(urllib.error.HTTPError) as no_secret:
                    bare.open(f"{base}/api/health")
                self.assertEqual(no_secret.exception.code, 401)
                no_secret.exception.close()

                wrong = urllib.request.build_opener()
                wrong.addheaders = [("X-Workbench-Secret", "not-the-real-secret")]
                with self.assertRaises(urllib.error.HTTPError) as bad_secret:
                    wrong.open(f"{base}/api/status")
                self.assertEqual(bad_secret.exception.code, 401)
                bad_secret.exception.close()

                good = urllib.request.build_opener()
                good.addheaders = [("X-Workbench-Secret", srv.secret)]
                with good.open(f"{base}/api/health") as r:
                    self.assertEqual(r.status, 200)

                # 页面由后端注入密钥，前端无需额外配置即可通过校验
                with good.open(f"{base}/") as r:
                    html = r.read().decode("utf-8")
                self.assertIn("window.LW_SECRET", html)
                self.assertIn(srv.secret, html)
            finally:
                srv.stop()

    def test_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv = WorkbenchServer(host="127.0.0.1", port=0, db_path=root / "wb.db", config_path=root / "cfg.json")
            srv.start_background()
            base = f"http://127.0.0.1:{srv.port}"
            opener = urllib.request.build_opener()
            opener.addheaders = [("X-Workbench-Secret", srv.secret)]
            urllib.request.install_opener(opener)
            try:
                with urllib.request.urlopen(f"{base}/api/health") as r:
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read())["ok"])

                # 创建任务并开始专注
                req = urllib.request.Request(
                    f"{base}/api/tasks",
                    data=json.dumps({"title": "API 集成测试", "preset_id": "coding", "estimated_minutes": 25}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req) as r:
                    t = json.loads(r.read())["task"]
                    self.assertEqual(t["title"], "API 集成测试")

                req_f = urllib.request.Request(
                    f"{base}/api/mode/focus",
                    data=json.dumps({"preset_id": "coding", "title": "API 专注", "duration_minutes": 15}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_f) as r:
                    d = json.loads(r.read())
                    self.assertEqual(d["status"]["mode"], "focus")

                with urllib.request.urlopen(f"{base}/api/evaluate-url?url=https%3A%2F%2Fgithub.com") as r:
                    self.assertTrue(json.loads(r.read())["allowed"])

                with urllib.request.urlopen(f"{base}/api/evaluate-url?url=https%3A%2F%2Fbilibili.com") as r:
                    self.assertFalse(json.loads(r.read())["allowed"])

                with urllib.request.urlopen(f"{base}/api/transport/recommend?minutes=45") as r:
                    rec = json.loads(r.read())
                    self.assertTrue(rec["ok"])
                    self.assertEqual(len(rec["recommendations"]), 3)

                req_rest = urllib.request.Request(
                    f"{base}/api/mode/rest",
                    data=json.dumps({"reason": "主动休息", "kind": "forced"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_rest) as r:
                    rd = json.loads(r.read())
                    self.assertEqual(rd["status"]["mode"], "rest")
                    self.assertEqual(rd["status"]["rest_kind"], "forced")

                req_free = urllib.request.Request(
                    f"{base}/api/mode/rest-free",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_free) as r:
                    fd = json.loads(r.read())
                    self.assertEqual(fd["status"]["mode"], "rest")
                    self.assertEqual(fd["status"]["rest_kind"], "free")

                with urllib.request.urlopen(f"{base}/api/reports/weekly") as r:
                    rep = json.loads(r.read())
                    self.assertTrue(rep["ok"])
                    self.assertIn("在途周报", rep["markdown"])

                req_exp = urllib.request.Request(
                    f"{base}/api/reports/export-weekly",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_exp) as r:
                    exp = json.loads(r.read())
                    self.assertTrue(exp["ok"])
                    self.assertTrue(Path(exp["path"]).exists())

                with urllib.request.urlopen(f"{base}/api/history/overview?granularity=month") as r:
                    ov = json.loads(r.read())
                    self.assertTrue(ov["ok"])
                    self.assertIn("storage", ov)
                    self.assertIn("timeline", ov)

                with urllib.request.urlopen(f"{base}/api/history/logs?kind=all&limit=10") as r:
                    lg = json.loads(r.read())
                    self.assertTrue(lg["ok"])
                    self.assertGreaterEqual(lg["total"], 1)

                with urllib.request.urlopen(f"{base}/api/history/usage") as r:
                    us = json.loads(r.read())
                    self.assertTrue(us["ok"])
                    self.assertIn("domains", us)
                    self.assertIn("apps", us)

                req_cmp = urllib.request.Request(
                    f"{base}/api/storage/compact",
                    data=json.dumps({"warm_after_days": 30, "cold_after_days": 180}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_cmp) as r:
                    cmp_res = json.loads(r.read())
                    self.assertTrue(cmp_res["ok"])
                    self.assertIn("after_bytes", cmp_res)

                with urllib.request.urlopen(f"{base}/api/history/swimlane") as r:
                    sw = json.loads(r.read())
                    self.assertTrue(sw["ok"])
                    self.assertIn("segments", sw)

                with urllib.request.urlopen(f"{base}/api/history/atlas") as r:
                    at = json.loads(r.read())
                    self.assertTrue(at["ok"])
                    self.assertGreaterEqual(at["atlas"]["china_total"], 15)
                    self.assertGreaterEqual(at["atlas"]["global_total"], 8)
            finally:
                srv.stop()

    def test_recommendations_cover_all_vehicles(self) -> None:
        recs = recommend_trips(48)
        self.assertEqual(len(recs), 3)
        self.assertEqual({r["vehicle_type"] for r in recs}, {"flight", "hsr", "highway"})
        self.assertTrue(any(r["schedule_id"] == "G7301" for r in recs if r["vehicle_type"] == "hsr"))

    def test_precision_rail_tracks_highway_and_active_upgrade(self) -> None:
        g1 = build_hsr_trip("G1")
        self.assertEqual(g1["source"], "osm_rail_track")
        self.assertGreaterEqual(len(g1["geometry"]), 200)
        self.assertGreaterEqual(len(g1["waypoints"]), 8)

        # 反向切片沪宁段：上海虹桥 -> 南京南
        g7002 = build_hsr_trip("G7002")
        self.assertEqual(g7002["source"], "osm_rail_track")
        self.assertGreaterEqual(len(g7002["geometry"]), 80)
        self.assertGreater(g7002["geometry"][0][0], 121.0)  # 上海起点
        self.assertLess(g7002["geometry"][-1][0], 119.2)   # 南京终点

        # 多走廊拼接：沪杭 + 沪昆（上海虹桥 -> 昆明南）
        g1373 = build_hsr_trip("G1373")
        self.assertEqual(g1373["source"], "osm_rail_track")
        self.assertGreaterEqual(len(g1373["geometry"]), 400)
        self.assertLess(g1373["geometry"][-1][0], 103.5)

        # 高速干线预烘焙全精几何 + 沿途互通节点
        g2 = build_highway_trip("fixed", "上海", "北京")
        self.assertGreaterEqual(len(g2["geometry"]), 400)
        self.assertGreaterEqual(len(g2["waypoints"]), 4)

        # 民航含航路空域检查点
        mu553 = build_flight_trip("MU553")
        self.assertGreaterEqual(len(mu553["geometry"]), 100)
        self.assertGreaterEqual(len(mu553["waypoints"]), 3)

        # 旧版粗糙 4 点在途行程自动无损升级并保留已走耗时
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = Database(root / "wb.db")
            legacy_trip = {
                "vehicle_type": "hsr",
                "trip_mode": "fixed",
                "route_code": "G1",
                "title": "G1 北京南 → 上海虹桥",
                "from_name": "北京南",
                "to_name": "上海虹桥",
                "from_code": "G1",
                "to_code": "上海虹桥",
                "total_km": 1318.0,
                "total_seconds": 16080,
                "cruise_speed_kmh": 295.0,
                "waypoints": [{"name": "北京南", "lon": 116.379, "lat": 39.865, "km": 0, "min": 0}],
                "geometry": [[116.379, 39.865], [121.320, 31.194]],
                "source": "hsr_schedule",
            }
            created = db.create_trip(legacy_trip, 1700000000.0)
            db.update_trip_progress(created["id"], 4200.0)
            eng = WorkbenchEngine(db, config_path=root / "cfg.json")
            self.assertIsNotNone(eng.active_trip)
            self.assertEqual(eng.active_trip["source"], "osm_rail_track")
            self.assertGreaterEqual(len(eng.active_trip["geometry"]), 200)
            self.assertAlmostEqual(eng.active_trip["elapsed_seconds"], 4200.0, delta=0.1)
            db.close()

        cat = get_catalog()
        self.assertGreaterEqual(len(cat["hsr_network"]), 8)

    def test_legacy_transport_trips_migration_drops_geometry_and_hydrates_route_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy.db"
            raw = sqlite3.connect(str(db_path))
            raw.executescript(
                """
                CREATE TABLE transport_trips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vehicle_type TEXT NOT NULL,
                    trip_mode TEXT NOT NULL,
                    route_code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    from_name TEXT NOT NULL,
                    to_name TEXT NOT NULL,
                    from_code TEXT NOT NULL DEFAULT '',
                    to_code TEXT NOT NULL DEFAULT '',
                    total_km REAL NOT NULL,
                    total_seconds INTEGER NOT NULL,
                    elapsed_seconds REAL NOT NULL DEFAULT 0,
                    cruise_speed_kmh REAL NOT NULL DEFAULT 100,
                    waypoints_json TEXT NOT NULL,
                    geometry_json TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    started_at REAL NOT NULL,
                    completed_at REAL
                );
                """
            )
            huge_geom = json.dumps([[116.379, 39.865]] * 400)
            recent_start = time.time() - 86400.0
            # 1) 近期已完成行程 -> 应迁入轻量 trip_history（不带几何）
            raw.execute(
                """
                INSERT INTO transport_trips (
                    vehicle_type, trip_mode, route_code, title, from_name, to_name,
                    from_code, to_code, total_km, total_seconds, elapsed_seconds,
                    cruise_speed_kmh, waypoints_json, geometry_json, source, status, started_at, completed_at
                ) VALUES ('flight', 'fixed', 'HO1251', 'HO1251 上海虹桥 → 北京首都', '上海虹桥', '北京首都', 'SHA', 'PEK', 1076.0, 4500, 4500, 860, '[]', ?, 'schedule', 'completed', ?, ?)
                """,
                (huge_geom, recent_start, recent_start + 4500.0),
            )
            # 2) 已作废行程 -> 应直接丢弃，不保留
            raw.execute(
                """
                INSERT INTO transport_trips (
                    vehicle_type, trip_mode, route_code, title, from_name, to_name,
                    total_km, total_seconds, elapsed_seconds, waypoints_json, geometry_json, source, status, started_at, completed_at
                ) VALUES ('highway', 'cruise', '沪苏线', '半途作废高速', '上海', '苏州方向', 40.0, 1800, 300, '[]', ?, 'osrm_full', 'abandoned', 1700005000, 1700005300)
                """,
                (huge_geom,),
            )
            # 3) 在途老版粗糙高铁 -> 迁入单行 active_trip_state 并靠 route_id 在内存还原高精轨道
            raw.execute(
                """
                INSERT INTO transport_trips (
                    vehicle_type, trip_mode, route_code, title, from_name, to_name,
                    from_code, to_code, total_km, total_seconds, elapsed_seconds,
                    cruise_speed_kmh, waypoints_json, geometry_json, source, status, started_at
                ) VALUES ('hsr', 'fixed', 'G1', 'G1 北京南 → 上海虹桥', '北京南', '上海虹桥', 'G1', '上海虹桥', 1318.0, 16080, 1800, 295, '[]', '[[116.379,39.865],[121.32,31.194]]', 'hsr_schedule', 'active', 1700010000)
                """
            )
            raw.commit()
            raw.close()

            db = Database(db_path)
            eng = WorkbenchEngine(db, config_path=Path(td) / "cfg.json")
            with db._lock:
                has_old = db._conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='transport_trips'"
                ).fetchone()
                hist_cols = [r["name"] for r in db._conn.execute("PRAGMA table_info(trip_history)").fetchall()]
                hist_cnt = db._conn.execute("SELECT COUNT(*) FROM trip_history").fetchone()[0]
            self.assertIsNone(has_old)
            self.assertNotIn("geometry_json", hist_cols)
            self.assertEqual(hist_cnt, 1)
            self.assertEqual(db.get_transport_stats()["total_km"], 1076.0)
            self.assertIsNotNone(eng.active_trip)
            self.assertEqual(eng.active_trip["route_id"], "hsr:sched:G1")
            self.assertEqual(eng.active_trip["source"], "osm_rail_track")
            self.assertGreaterEqual(len(eng.active_trip["geometry"]), 200)
            self.assertAlmostEqual(eng.active_trip["elapsed_seconds"], 1800.0, delta=0.1)
            db.close()

    def test_tiered_compaction_wal_and_history_queries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = Database(root / "wb.db")
            clock = FakeClock(1_796_620_000.0)
            eng = WorkbenchEngine(db, config_path=root / "cfg.json", now_fn=clock)

            # 验证每秒 tick 批处理减少写盘且 get_dashboard 实时反映秒数 + shutdown 截断 WAL
            eng.start_focus("coding", "批处理写盘验证", 10)
            for _ in range(10):
                clock.advance(1.0)
                eng.tick()
            dash_live = eng.get_dashboard()
            self.assertGreaterEqual(dash_live["summary"]["focus_seconds"], 9.5)
            eng.shutdown()

            # 注入冷/温/热三层历史测试数据（基准日期 2026-12-07）
            ref = date(2026, 12, 7)
            with db._lock:
                # 冷数据 (>180 天): 2025-05-10
                db._conn.execute(
                    "INSERT INTO sessions (day, mode, substate, preset_id, title, planned_seconds, active_seconds, started_at, ended_at, status) VALUES ('2025-05-10', 'focus', '', 'coding', '旧功能开发', 1500, 1500, 1746840000, 1746841500, 'completed')"
                )
                db._conn.execute(
                    "INSERT INTO sessions (day, mode, substate, preset_id, title, planned_seconds, active_seconds, started_at, ended_at, status) VALUES ('2025-05-10', 'rest', 'idle', NULL, '旧离座', 0, 300, 1746842000, 1746842300, 'completed')"
                )
                db._conn.execute(
                    "INSERT INTO domain_stats (day, domain, category, seconds, blocked_hits) VALUES ('2025-05-10', 'bilibili.com', 'entertainment', 600, 2)"
                )
                db._conn.execute(
                    "INSERT INTO app_stats (day, app_name, category, seconds, blocked_hits) VALUES ('2025-05-10', 'Code', 'work', 1800, 0)"
                )
                db._conn.execute(
                    "INSERT INTO trip_history (day, vehicle_type, trip_mode, route_id, route_code, title, from_name, to_name, total_km, total_seconds, completed_at) VALUES ('2025-05-10', 'flight', 'fixed', 'flight:sched:HO1251', 'HO1251', 'HO1251 虹桥 → 首都', '上海虹桥', '北京首都', 1200.0, 4500, 1746841500)"
                )
                db._conn.execute(
                    "INSERT INTO events (ts, day, event_type, detail_json) VALUES (1746840000, '2025-05-10', 'focus_completed', '{}')"
                )

                # 温数据 (31-180 天): 2026-10-15 —— 多条碎片休息 & 碎片事件 + 1条专注 + 1条里程碑事件
                db._conn.execute(
                    "INSERT INTO sessions (day, mode, substate, preset_id, title, planned_seconds, active_seconds, started_at, ended_at, status) VALUES ('2026-10-15', 'focus', '', 'coding', '温层专注任务', 1800, 1800, 1792030000, 1792031800, 'completed')"
                )
                for idx in range(3):
                    db._conn.execute(
                        "INSERT INTO sessions (day, mode, substate, preset_id, title, planned_seconds, active_seconds, started_at, ended_at, status) VALUES ('2026-10-15', 'rest', 'free', NULL, ?, 0, 120, ?, ?, 'completed')",
                        (f"碎片休息{idx}", 1792032000 + idx * 200, 1792032120 + idx * 200),
                    )
                for idx in range(2):
                    db._conn.execute(
                        "INSERT INTO sessions (day, mode, substate, preset_id, title, planned_seconds, active_seconds, started_at, ended_at, status) VALUES ('2026-10-15', 'rest', 'idle', NULL, '离座休息', 0, 150, ?, ?, 'completed')",
                        (1792033000 + idx * 300, 1792033150 + idx * 300),
                    )
                for ev in ("enter_idle", "exit_idle", "to_rest_free", "focus_completed"):
                    db._conn.execute(
                        "INSERT INTO events (ts, day, event_type, detail_json) VALUES (1792031800, '2026-10-15', ?, '{}')",
                        (ev,),
                    )

                # 热数据 (<30 天): 2026-12-06
                db._conn.execute(
                    "INSERT INTO events (ts, day, event_type, detail_json) VALUES (1796530000, '2026-12-06', 'enter_idle', '{}')"
                )
                db._conn.commit()

            res1 = run_compaction(db, warm_after_days=30, cold_after_days=180, ref_day=ref)
            self.assertEqual(res1["archived_months"], 1)
            self.assertGreaterEqual(res1["cold_rows_deleted"], 6)
            self.assertEqual(res1["warm_events_deleted"], 3)
            self.assertEqual(res1["warm_sessions_merged"], 3)  # (3-1) + (2-1) = 3

            # 再次执行必须严格幂等（不重复累加、不重复合并删除）
            res2 = run_compaction(db, warm_after_days=30, cold_after_days=180, ref_day=ref)
            self.assertEqual(res2["archived_months"], 0)
            self.assertEqual(res2["cold_rows_deleted"], 0)
            self.assertEqual(res2["warm_events_deleted"], 0)
            self.assertEqual(res2["warm_sessions_merged"], 0)

            # 热数据完好；人生护照保留已冷归档的 1200 km 飞行里程
            with db._lock:
                hot_ev = db._conn.execute("SELECT COUNT(*) FROM events WHERE day = '2026-12-06'").fetchone()[0]
                warm_rest = db._conn.execute(
                    "SELECT COUNT(*), SUM(active_seconds) FROM sessions WHERE day = '2026-10-15' AND mode = 'rest'"
                ).fetchone()
            self.assertEqual(hot_ev, 1)
            self.assertEqual(warm_rest[0], 2)  # 1 merged free + 1 merged idle
            self.assertAlmostEqual(warm_rest[1], 660.0, delta=0.1)
            self.assertEqual(db.get_transport_stats()["total_km"], 1200.0)

            # 历史查询与存储接口无缝兼容冷+温+热
            ov_month = get_history_overview(db, granularity="month", limit=24)
            periods = {it["period"]: it for it in ov_month["timeline"]}
            self.assertIn("2025-05", periods)
            self.assertAlmostEqual(periods["2025-05"]["focus_seconds"], 1500.0, delta=0.1)
            self.assertEqual(periods["2025-05"]["trips_km"], 1200.0)
            self.assertIn("2026-10", periods)

            usage_cold = get_period_usage(db, "2025-05")
            self.assertTrue(any(d["domain"] == "bilibili.com" and d["seconds"] == 600.0 for d in usage_cold["domains"]))
            self.assertTrue(any(a["app_name"] == "Code" and a["seconds"] == 1800.0 for a in usage_cold["apps"]))

            logs = search_history_logs(db, kind="sessions", query="温层")
            self.assertEqual(logs["total"], 1)
            st = get_storage_stats(db)
            self.assertEqual(st["tiers"]["archived_months"], 1)
            cp = checkpoint_wal(db, "TRUNCATE")
            self.assertEqual(cp["busy"], 0)
            db.close()

    def test_strict_mode_emergency_pass_min_effective_focus_work_fatigue_streak_reflection_and_atlas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = Database(root / "wb.db")
            clock = FakeClock(1_796_620_000.0)
            eng = WorkbenchEngine(db, config_path=root / "cfg.json", now_fn=clock)

            # 1) 非严格模式不可申请紧急通行
            ok_em_off, _ = eng.request_emergency_pass("需要验证短信")
            self.assertFalse(ok_em_off)

            # 2) 最小有效专注门槛 (默认 10m)：专注 5m 提前结束应记录专注总时长但不奖励娱乐额度
            eng.start_focus("coding", "短冲刺测试", 25)
            for _ in range(30):  # 5m
                clock.advance(10)
                eng.tick()
            ok_stop, _ = eng.stop_to_standby()
            self.assertTrue(ok_stop)
            dash_short = eng.get_dashboard()
            self.assertGreaterEqual(dash_short["summary"]["focus_seconds"], 299)
            self.assertEqual(dash_short["play_quota"]["earned_seconds"], 0.0)
            self.assertIsNotNone(dash_short["last_ended_focus"])
            self.assertFalse(dash_short["last_ended_focus"]["earned_eligible"])

            # 3) 写入成果打卡并校验周账本与泳道
            sid = dash_short["last_ended_focus"]["session_id"]
            db.update_session_reflection(sid, "完成接口脚手架搭建")
            ledger = db.get_weekly_ledger(ref_day=date.fromtimestamp(clock()))
            self.assertTrue(any("接口脚手架" in r["reflection"] for r in ledger["reflections"]))
            sw = db.day_swimlane(dash_short["day"])
            self.assertTrue(any(seg["reflection"] == "完成接口脚手架搭建" for seg in sw))

            # 4) 开启严格锁 + 两套拦截模式切换验证
            eng.update_config({"strict_mode": True, "interception_mode": "one_sec", "quotas": {"continuous_work_break_minutes": 45}})
            ok_sf, _ = eng.start_focus(
                "coding",
                "严格锁定开发",
                180,
                visual_theme="flight",
                trip_spec={"vehicle_type": "flight", "from_code": "PVG", "to_code": "HND"},
            )
            self.assertTrue(ok_sf)
            self.assertTrue(eng.is_strict_locked())

            # 严格锁生效中：不可取消严格锁，不可直接放弃回到 free
            with self.assertRaises(ValueError):
                eng.update_config({"strict_mode": False})
            ok_abandon_strict, _ = eng.stop_to_standby()
            self.assertFalse(ok_abandon_strict)

            # 严格锁下可填理由申请紧急通行，不扣娱乐额度且 3 分钟后失效
            ok_short_reason, _ = eng.request_emergency_pass("x")
            self.assertFalse(ok_short_reason)
            ok_em, _ = eng.request_emergency_pass("处理紧急银行验证码", target="bilibili.com")
            self.assertTrue(ok_em)
            self.assertTrue(eng.evaluate_app("Steam")["allowed"])
            self.assertTrue(eng.evaluate_url("https://www.bilibili.com")["allowed"])
            self.assertEqual(eng.get_play_quota()["used_seconds"], 0.0)  # 不扣娱乐

            # 推进 45m 连续专注（同时紧急通行将在前 3m 后自动过期）-> 应收到连续工作疲劳提醒
            got_fatigue = False
            for step in range(270):  # 45m
                clock.advance(10)
                eng.tick()
                if step == 20:
                    # 210s > 180s：紧急通行已自动恢复严格拦截
                    self.assertFalse(eng.evaluate_app("Steam")["allowed"])
                pol = eng.get_policy()
                if pol.get("popup") and pol["popup"]["kind"] == "work_fatigue_reminder":
                    got_fatigue = True
            self.assertTrue(got_fatigue)

            # 严格锁下允许主动「工作暂歇 (Idle)」并保持航程，回来可继续
            ok_wi, _ = eng.pause_work_to_idle()
            self.assertTrue(ok_wi)
            self.assertEqual(eng.mode, "rest")
            self.assertEqual(eng.rest_kind, "idle")
            ok_res, _ = eng.resume_from_idle(True)
            self.assertTrue(ok_res)
            self.assertEqual(eng.mode, "focus")

            # 完成整轮 PVG -> HND，验证点亮中国/全球枢纽图鉴
            for _ in range(1200):
                if eng.mode != "focus":
                    break
                clock.advance(10)
                eng.tick()
            self.assertEqual(eng.mode, "rest")
            atlas = build_hub_atlas(db)
            self.assertGreaterEqual(atlas["china_unlocked"], 1)
            self.assertGreaterEqual(atlas["global_unlocked"], 1)
            self.assertTrue(any(h["name"] == "东京羽田" and h["visited"] for h in atlas["global"]))

            # 再补一轮 100m 专注以达到 240m 每日目标，验证进度环与连续达标天数
            eng.start_focus("coding", "完成当日目标", 100, visual_theme="hsr", trip_spec={"vehicle_type": "hsr", "schedule_id": "G1"})
            for _ in range(605):
                if eng.mode != "focus":
                    break
                clock.advance(10)
                eng.tick()
            dash_done = eng.get_dashboard()
            self.assertEqual(dash_done["daily_goal"]["pct"], 100)
            self.assertGreaterEqual(dash_done["daily_goal"]["streak_days"], 1)

            eng.shutdown()
            db.close()

    def test_cooldown_preserves_progress_across_idle_and_unlocks_on_sufficient_idle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = Database(root / "wb.db")
            clock = FakeClock(1_796_620_000.0)
            eng = WorkbenchEngine(db, config_path=root / "cfg.json", now_fn=clock)
            eng.update_config({"quotas": {"base_daily_play_minutes": 60, "rest_cooldown_minutes": 6, "idle_threshold_seconds": 180}})

            # A) 满 20 分钟娱乐进入 6 分钟（360s）冷却休息，休息一半（3 分钟）后因离座进入 Idle
            ok_p1, _ = eng.start_play(20, "看视频")
            self.assertTrue(ok_p1)
            for _ in range(120):
                clock.advance(10)
                eng.tick()
            self.assertTrue(eng.play_locked)
            self.assertEqual(eng.mode, "rest")
            self.assertEqual(eng.rest_kind, "cooldown")

            for _ in range(18):  # 前 3m (180s)
                clock.advance(10)
                eng.tick()
            eng.report_hid_idle(180.0, screen_locked=False)
            self.assertEqual(eng.mode, "rest")
            self.assertEqual(eng.rest_kind, "idle")
            self.assertAlmostEqual(eng.get_play_quota()["cooldown_elapsed_seconds"], 180.0, delta=1.0)

            # 仅再离座 1m（总计 4m < 6m）回来，不得清零重置成 6m，应保留剩余 ~2m（120s）冷却
            for _ in range(6):
                clock.advance(10)
                eng.tick()
            eng.report_hid_idle(1.0, screen_locked=False)
            self.assertTrue(eng.play_locked)
            self.assertEqual(eng.rest_kind, "cooldown")
            self.assertAlmostEqual(eng.get_play_quota()["cooldown_remaining_seconds"], 120.0, delta=5.0)

            # 补满剩余 2m -> 自动解锁并退回自由休息
            for _ in range(12):
                clock.advance(10)
                eng.tick()
            self.assertFalse(eng.play_locked)
            self.assertEqual(eng.rest_kind, "free")

            # B) 冷却中途切专注后单次 Idle 满 6 分钟（360s）也能直接刷新冷却；未满 6m 仅玩 10m 的连续累计同样会被单次 6m Idle 清空
            ok_p2, _ = eng.start_play(20, "第二轮触发冷却")
            self.assertTrue(ok_p2)
            for _ in range(120):
                clock.advance(10)
                eng.tick()
            self.assertTrue(eng.play_locked)

            # 仅专注 1m（不足 5m 专注解锁门槛），然后锁屏进入单次 Idle 并保持 6 分钟（360s）
            eng.start_focus("coding", "短暂切换", 25)
            for _ in range(6):
                clock.advance(10)
                eng.tick()
            eng.report_hid_idle(0.0, screen_locked=True)
            self.assertEqual(eng.rest_kind, "idle")

            for _ in range(36):  # 单次 Idle 满 360s
                clock.advance(10)
                eng.tick()
            self.assertFalse(eng.play_locked)
            self.assertEqual(eng.continuous_play_seconds, 0.0)

            eng.report_hid_idle(1.0, screen_locked=False)
            self.assertEqual(eng.rest_kind, "free")

            # C) 累计玩 10m（未达 20m），后续单次 Idle 满 6m 也应清零连续娱乐累计
            ok_p3, _ = eng.start_play(10, "短娱乐")
            self.assertTrue(ok_p3)
            for _ in range(60):
                clock.advance(10)
                eng.tick()
            self.assertFalse(eng.play_locked)
            self.assertGreaterEqual(eng.continuous_play_seconds, 590)

            eng.report_hid_idle(0.0, screen_locked=True)
            for _ in range(36):
                clock.advance(10)
                eng.tick()
            self.assertEqual(eng.continuous_play_seconds, 0.0)

            eng.shutdown()
            db.close()

    def test_quick_focus_warmup_seamless_upgrade_trip_goal_stop_logs_and_weekly_insights(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = Database(root / "wb.db")
            clock = FakeClock(1_796_620_000.0)
            eng = WorkbenchEngine(db, config_path=root / "cfg.json", now_fn=clock)

            # 1) 勿扰策略 auto / ask / off 持久化与向后兼容
            eng.update_config({"dnd_policy": "auto"})
            self.assertEqual(eng.cfg["dnd_policy"], "auto")
            self.assertFalse(eng.cfg["ask_dnd_on_focus"])
            reloaded = load_config(root / "cfg.json")
            self.assertEqual(reloaded["dnd_policy"], "auto")

            # 2) 5 分钟热身起步：到点不打断，原地无缝升级为 25 分钟心流
            ok_w, _ = eng.start_quick_focus(
                minutes=5,
                warmup=True,
                title="搭建测试框架",
                goal_title="交付 v2.0 核心里程碑",
            )
            self.assertTrue(ok_w)
            self.assertEqual(eng.mode, "focus")
            self.assertTrue(eng.is_warmup)
            self.assertEqual(eng.planned_seconds, 300)
            self.assertIsNotNone(eng.active_trip)
            self.assertEqual(eng.active_trip["goal_title"], "交付 v2.0 核心里程碑")

            for _ in range(30):  # 走完 5 分钟热身
                clock.advance(10)
                eng.tick()
            self.assertEqual(eng.mode, "focus")
            self.assertFalse(eng.is_warmup)
            self.assertTrue(eng.warmup_upgraded)
            self.assertEqual(eng.planned_seconds, 1500)

            # 3) 中途记录违规拦截与成果打卡，并同步沉淀到在途航旅经停站日志
            eng.record_telemetry(url="https://www.bilibili.com/video/1", seconds=0, blocked=True, source="extension")
            sid_w = eng.session_id
            for _ in range(60):  # 再专注 10 分钟（共 15 分钟达有效门槛）
                clock.advance(10)
                eng.tick()
            eng.stop_to_standby()
            eng.save_session_reflection(sid_w, "完成热身并写出核心状态机")
            self.assertIsNotNone(eng.active_trip)
            self.assertTrue(any("核心状态机" in s["reflection"] for s in eng.active_trip["stop_logs"]))

            # 4) 更新在途目标并用 1 秒快速发车续跑直到抵达，验证 goal_title 与 stop_logs 完整落入 trip_history
            ok_g, _ = eng.update_active_trip_goal("交付 v2.0 完整闭环")
            self.assertTrue(ok_g)
            self.assertEqual(eng.active_trip["goal_title"], "交付 v2.0 完整闭环")

            ok_q, _ = eng.start_quick_focus(minutes=60, warmup=False)
            self.assertTrue(ok_q)
            self.assertEqual(eng.title, "搭建测试框架")
            for _ in range(400):
                if eng.mode != "focus":
                    break
                clock.advance(10)
                eng.tick()
            self.assertEqual(eng.mode, "rest")
            recent = db.get_transport_stats()["recent_completed"]
            self.assertTrue(recent)
            self.assertEqual(recent[0]["goal_title"], "交付 v2.0 完整闭环")
            self.assertTrue(any("核心状态机" in s["reflection"] for s in recent[0]["stop_logs"]))

            # 5) 严格锁紧急通行 + 周度 3 项行为洞察 + 菜单栏策略摘要字段
            eng.update_config({"strict_mode": True})
            ok_em, _ = eng.request_emergency_pass("收发双因素验证码", target="auth.example.com")
            self.assertTrue(ok_em)
            pol = eng.get_policy()
            self.assertGreater(pol["today_focus_seconds"], 0)
            self.assertIn("play_remaining_seconds", pol)
            self.assertIn("daily_goal_seconds", pol)

            ledger = db.get_weekly_ledger(ref_day=date.fromtimestamp(clock()), min_effective_focus_minutes=10)
            ins = ledger["insights"]
            self.assertGreaterEqual(ins["total_distraction_events"], 2)
            self.assertTrue(ins["peak_distraction_hours"])
            self.assertTrue(any("双因素验证码" in e["reason"] for e in ins["emergency_passes"]))
            self.assertGreater(ins["effective_focus_rate_pct"], 0)
            self.assertIn("交付 v2.0 完整闭环", ins["outcomes_markdown"])

            eng.shutdown()
            db.close()

            # 6) HTTP 端点联调：/api/mode/quick-focus, /api/transport/goal, /api/history/overview, /api/reports/weekly
            srv = WorkbenchServer(host="127.0.0.1", port=0, db_path=root / "http.db", config_path=root / "http_cfg.json")
            srv.start_background()
            base = f"http://127.0.0.1:{srv.port}"
            opener = urllib.request.build_opener()
            opener.addheaders = [("X-Workbench-Secret", srv.secret)]
            try:
                req = urllib.request.Request(
                    f"{base}/api/mode/quick-focus",
                    data=json.dumps({"minutes": 5, "warmup": True, "goal_title": "HTTP 目标测试"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req) as r:
                    qf = json.loads(r.read())
                    self.assertTrue(qf["ok"])
                    self.assertTrue(qf["status"]["is_warmup"])
                    self.assertEqual(qf["status"]["active_trip"]["goal_title"], "HTTP 目标测试")

                req_g = urllib.request.Request(
                    f"{base}/api/transport/goal",
                    data=json.dumps({"goal_title": "HTTP 更新后目标"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_g) as r:
                    ug = json.loads(r.read())
                    self.assertTrue(ug["ok"])
                    self.assertEqual(ug["status"]["active_trip"]["goal_title"], "HTTP 更新后目标")

                with opener.open(f"{base}/api/history/overview") as r:
                    ov = json.loads(r.read())
                    self.assertIn("weekly_insights", ov)
                    self.assertIn("outcomes_markdown", ov["weekly_insights"])

                with opener.open(f"{base}/api/reports/weekly") as r:
                    wk = json.loads(r.read())
                    self.assertIn("八、本周行为洞察", wk["markdown"])

                # 内置正念呼吸页面与完成记录落库检索
                with opener.open(f"{base}/") as r:
                    index_html = r.read().decode("utf-8")
                    self.assertIn('id="view-breathe"', index_html)
                    self.assertIn('id="recentBlockList"', index_html)

                req_m = urllib.request.Request(
                    f"{base}/api/mindful/complete",
                    data=json.dumps({
                        "duration_seconds": 60,
                        "cycles": 4,
                        "pattern": "均衡 4-4-4-4",
                        "mood": "不想启动",
                        "decision": "warmup",
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_m) as r:
                    self.assertTrue(json.loads(r.read())["ok"])
                with opener.open(f"{base}/api/history/logs?kind=events&q=mindful_breathe") as r:
                    logs = json.loads(r.read())
                    self.assertGreaterEqual(logs["total"], 1)

                # 任务拖拽排序持久化：创建 3 个任务后调整顺序并校验
                created_ids = []
                for idx, title in enumerate(("任务A", "任务B", "任务C")):
                    req_t = urllib.request.Request(
                        f"{base}/api/tasks",
                        data=json.dumps({"title": title, "preset_id": "coding", "estimated_minutes": 20 + idx * 5}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with opener.open(req_t) as r:
                        created_ids.append(json.loads(r.read())["task"]["id"])

                desired_order = [created_ids[1], created_ids[2], created_ids[0]]
                req_re = urllib.request.Request(
                    f"{base}/api/tasks/reorder",
                    data=json.dumps({"task_ids": desired_order}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_re) as r:
                    re_out = json.loads(r.read())
                    self.assertTrue(re_out["ok"])
                    self.assertEqual([t["id"] for t in re_out["tasks"]], desired_order)

                # 拦截日志（含弹窗 bundle_id / 动作 / 原因）与一键加入应用白名单
                req_blk = urllib.request.Request(
                    f"{base}/api/telemetry",
                    data=json.dumps({
                        "app_name": "Raycast",
                        "bundle_id": "com.raycast.macos",
                        "blocked": True,
                        "seconds": 0,
                        "source": "host",
                        "action": "hide",
                    }).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_blk) as r:
                    self.assertTrue(json.loads(r.read())["ok"])

                with opener.open(f"{base}/api/history/blocks?limit=10") as r:
                    blks = json.loads(r.read())["blocks"]
                    self.assertTrue(any(b["target"] == "Raycast" and b["bundle_id"] == "com.raycast.macos" and b["action"] == "hide" for b in blks))

                with opener.open(f"{base}/api/history/logs?kind=blocks&q=Raycast") as r:
                    blk_logs = json.loads(r.read())
                    self.assertGreaterEqual(blk_logs["total"], 1)
                    self.assertIn("已隐藏窗口", blk_logs["rows"][0]["detail"])

                req_wl = urllib.request.Request(
                    f"{base}/api/whitelist/app",
                    data=json.dumps({"app_name": "Raycast"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req_wl) as r:
                    wl_out = json.loads(r.read())
                    self.assertTrue(wl_out["ok"])
                    self.assertTrue(srv.engine.evaluate_app("Raycast")["allowed"])
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
