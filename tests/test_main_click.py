# -*- coding: utf-8 -*-
"""点击版界面逻辑测试：菜单映射、粘贴解析、停止取消、设置保存。

用假 app / 假引擎，不连网络、不需要显示器。真实下载需要用户
自己的 Cookie，由用户实测。
"""

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.application import main_click
from src.application.main_click import FUNCTIONS, ClickCore, parse_links_text


class FakeLinks:
    async def run(self, url, type_="detail"):
        if type_ == "user":
            return ["sec123"] if "user" in url else []
        if type_ == "mix":
            return (True, ["mix456"]) if "mix" in url else (None, [])
        if type_ == "live":
            return ["room789"] if "live" in url else []
        return []


class FakeExtractor:
    async def run(self, data, record, type_="batch", **kwargs):
        return data

    def extract_mix_collect_info(self, data):
        return [{"title": "合集甲", "id": "m1"}, {"title": "合集乙", "id": "m2"}]


class FakeDownloader:
    def __init__(self):
        self.calls = []

    async def run(self, data, type_, tiktok=False, **kwargs):
        self.calls.append((type_, data))


class FakeEngine:
    instances = []

    def __init__(self, parameter, database, server_mode=False):
        assert server_mode is True  # 只关进度条绘制，不动下载路径
        self.parameter = parameter
        self.links = FakeLinks()
        self.extractor = FakeExtractor()
        self.downloader = FakeDownloader()
        self.ffmpeg = True
        self.calls = []
        FakeEngine.instances.append(self)

    async def _TikTok__account_detail_handle(self, links, tiktok=False):
        self.calls.append(("account_handle", links, tiktok))

    async def _TikTok__mix_handle(self, mix_id, ids, tiktok=False):
        self.calls.append(("mix_handle", mix_id, ids, tiktok))

    async def account_detail_batch(self):
        self.calls.append(("account_saved",))

    async def mix_batch(self):
        self.calls.append(("mix_saved",))

    async def get_live_data(self, room_id):
        return {
            "title": "直播间",
            "nickname": "主播",
            "user_count_str": "100",
            "total_user_str": "200",
            "status": 2,
            "flv_pull_url": {"高清": "https://example.com/a.flv"},
            "hls_pull_url_map": {"高清": "https://example.com/a.m3u8"},
        }


class FakeSettings:
    def __init__(self):
        self.console = None
        self.data = {"album_threshold": 2}

    def read(self):
        return dict(self.data)

    def update(self, data):
        self.data = dict(data)


class FakeCookie:
    def __init__(self):
        self.console = None
        self.saved = None

    def run(self, cookie, tiktok=False):
        if "sessionid" not in cookie:
            return False
        self.saved = cookie
        return True


class FakeRecorder:
    def __init__(self):
        self.deleted = []

    async def list_authors(self):
        return [
            ("uid2", "乙作者", "合集作品", 3),
            ("uid1", "甲作者", "账号作品", 5),
            ("uid3", "丙作者", "", 1),
        ]

    async def delete_by_author(self, uid, source):
        self.deleted.append((uid, source))
        return 5

    async def delete_ids(self, ids):
        self.deleted.append(("ALL", ids))


class FakeDatabase:
    def __init__(self):
        self.updated = []

    async def update_config_data(self, name, value):
        self.updated.append((name, value))


class FakeApp:
    def __init__(self, disclaimer=1):
        self.console = None
        self.settings = FakeSettings()
        self.cookie = FakeCookie()
        self.config = {"Record": 1, "Logger": 0}
        if disclaimer is not None:
            self.config["Disclaimer"] = disclaimer
        self.database = FakeDatabase()
        self.recorder = FakeRecorder()
        self.parameter = SimpleNamespace(
            cookie_state=True,
            root=Path("/tmp"),
            folder_name="Download",
            accounts_urls=[object()],
            mix_urls=[object(), object()],
            download=True,
            live_qualities="",
            album_threshold=2,
            live_folder_music=True,
            video_root_mode=True,
            folder_show_date=True,
            folder_show_type=True,
            folder_show_title=False,
            folder_show_id=False,
            file_show_date=True,
            file_show_type=True,
            file_show_author=True,
            file_show_title=True,
            file_show_id=False,
        )
        self.checked_settings = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    def project_info(self):
        self.console.print("DouK-Downloader V5.8 Stable")

    def check_config(self):
        pass

    async def check_settings(self, restart=True):
        self.checked_settings += 1

    async def change_config(self, key):
        self.config[key] = 0 if self.config[key] else 1
        self.console.print("修改设置成功！")
        await self.check_settings()

    async def check_update(self):
        self.console.info("当前已是最新正式版")


def make_core(monkeypatch, disclaimer=1):
    monkeypatch.setattr(main_click, "TikTok", FakeEngine)
    FakeEngine.instances.clear()
    app = FakeApp(disclaimer=disclaimer)
    core = ClickCore(app_factory=lambda: app)
    core.start()
    return core, app


def wait_event(core, kind, timeout=5):
    deadline = time.time() + timeout
    seen = []
    while time.time() < deadline:
        try:
            event_kind, payload = core.events.get(timeout=0.2)
        except Exception:
            continue
        seen.append((event_kind, payload))
        if event_kind == kind:
            return payload, seen
    raise AssertionError(f"等不到事件 {kind}，已收到：{seen}")


def wait_job_done(core, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        kind, payload = core.events.get(timeout=0.2)
        if kind == "job" and payload[0] is False:
            return
    raise AssertionError("任务没有结束")


def submit_and_wait(core, title, factory):
    ok, error = core.submit(title, factory)
    assert ok, error
    wait_job_done(core)


def test_menu_mapping_covers_original_functions():
    mapping = {key: [s for s, _ in sources] for key, _, sources in FUNCTIONS}
    assert mapping == {
        "account": ["link", "saved", "txt"],
        "live": ["link"],
        "mix": ["link", "saved", "collection", "txt"],
    }
    labels = [label for _, label, _ in FUNCTIONS]
    assert labels == ["批量下载账号作品", "获取直播拉流地址", "批量下载合集作品"]


def test_parse_links_text_keeps_share_text():
    text = "  复制打开抖音，看看【某人】 https://v.douyin.com/abc/  "
    assert parse_links_text(text) == text.strip()
    assert parse_links_text("") == ""
    assert parse_links_text(None) == ""


def test_account_and_mix_link_jobs(monkeypatch):
    core, _app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        submit_and_wait(
            core, "账号", lambda: core.job_account_link("https://douyin.com/user/x")
        )
        engine = FakeEngine.instances[-1]
        # 任务结束后引擎会重建，调用记录在上一个引擎上
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("account_handle", ["sec123"], False) in all_calls
        submit_and_wait(core, "合集", lambda: core.job_mix_link("https://douyin.com/mix/y"))
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("mix_handle", True, ["mix456"], False) in all_calls
        submit_and_wait(core, "已保存账号", core.job_account_saved)
        submit_and_wait(core, "已保存合集", core.job_mix_saved)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("account_saved",) in all_calls
        assert ("mix_saved",) in all_calls
    finally:
        core.shutdown()


def test_live_link_asks_quality_by_click(monkeypatch):
    core, _app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        ok, error = core.submit(
            "直播", lambda: core.job_live_link("https://live.douyin.com/live/1")
        )
        assert ok, error
        payload, _seen = wait_event(core, "pick_live_quality")
        options, answer, done = payload
        assert options == ["高清"]
        answer["value"] = 0
        done.set()
        wait_job_done(core)
        downloads = [
            c for e in FakeEngine.instances for c in e.downloader.calls
        ]
        assert downloads and downloads[0][0] == "live"
        assert downloads[0][1][0][1] == "https://example.com/a.flv"
    finally:
        core.shutdown()


def test_stop_cancels_and_can_start_again(monkeypatch):
    core, _app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")

        async def long_job():
            await asyncio.sleep(60)

        ok, error = core.submit("长任务", long_job)
        assert ok, error
        time.sleep(0.3)
        assert core.running
        core.stop()
        wait_job_done(core)
        assert not core.running
        # 停了之后能再开始下一次
        submit_and_wait(core, "已保存账号", core.job_account_saved)
    finally:
        core.shutdown()


def test_cookie_toggle_rules_and_records(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        status, _ = wait_event(core, "ready")
        assert status["record"] is True and status["logger"] is False
        submit_and_wait(
            core, "保存 Cookie",
            lambda: core.job_save_cookie("sessionid=abc; other=1"),
        )
        assert app.cookie.saved.startswith("sessionid=")
        submit_and_wait(core, "切换记录", lambda: core.job_toggle("Record"))
        assert app.config["Record"] == 0
        submit_and_wait(core, "切换日志", lambda: core.job_toggle("Logger"))
        assert app.config["Logger"] == 1
        values = {key: False for key in main_click.RULE_BOOL_KEYS}
        values["album_threshold"] = 3
        values["live_folder_music"] = True
        submit_and_wait(core, "保存规则", lambda: core.job_save_rules(values))
        assert app.settings.data["album_threshold"] == 3
        assert app.settings.data["live_folder_music"] is True
        assert app.settings.data["video_root_mode"] is False

        async def check_authors():
            rows = await core.list_authors()
            assert [r["name"] for r in rows] == ["甲作者", "乙作者", "丙作者"]
            assert rows[2]["source_label"] == "早期记录"
            await core.job_delete_author("uid1", "账号作品", "甲作者")
            await core.job_clear_records()

        submit_and_wait(core, "记录", check_authors)
        assert ("uid1", "账号作品") in app.recorder.deleted
    finally:
        core.shutdown()


def test_fresh_volume_starts_without_disclaimer(monkeypatch):
    # 全新 Volume：配置里还没有 Disclaimer，直接进主界面不弹窗
    core, app = make_core(monkeypatch, disclaimer=None)
    try:
        _payload, seen = wait_event(core, "ready")
        assert all(kind != "disclaimer" for kind, _ in seen)
        assert app.config["Disclaimer"] == 1
        assert app.database.updated == [("Disclaimer", 1)]
    finally:
        core.shutdown()


def test_old_config_disclaimer_zero_starts_without_disclaimer(monkeypatch):
    # 老用户 Volume 里 Disclaimer=0：同样不弹窗，直接能进
    core, app = make_core(monkeypatch, disclaimer=0)
    try:
        _payload, seen = wait_event(core, "ready")
        assert all(kind != "disclaimer" for kind, _ in seen)
        assert app.config["Disclaimer"] == 1
        assert app.database.updated == [("Disclaimer", 1)]
    finally:
        core.shutdown()
