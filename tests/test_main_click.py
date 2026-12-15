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
from src.application.main_click import (
    FUNCTIONS,
    ClickCore,
    extract_account_url,
    parse_links_text,
)


class FakeLinks:
    async def run(self, url, type_="detail"):
        if type_ == "user":
            import re

            match = re.search(r"/user/([A-Za-z0-9_-]+)", url)
            if match:
                return [match.group(1)]
            return ["sec123"] if "v.douyin.com" in url else []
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
    nickname = ""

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

    async def get_user_info_data(self, tiktok=False, cookie=None, proxy=None, sec_user_id=""):
        return {"nickname": self.nickname} if self.nickname else {}

    async def check_sec_user_id(self, url, tiktok=False):
        return "sec-from-" + url.rstrip("/").rsplit("/", 1)[-1]

    async def deal_account_detail(self, index, sec_user_id, **kwargs):
        self.calls.append(("deal_one", index, sec_user_id, kwargs))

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
        self.data = {
            "album_threshold": 2,
            # 原版默认那条空链接
            "accounts_urls": [
                {
                    "mark": "",
                    "url": "",
                    "tab": "",
                    "earliest": "",
                    "latest": "",
                    "enable": True,
                }
            ],
        }

    def read(self):
        import copy

        return copy.deepcopy(self.data)

    def update(self, data):
        import copy

        self.data = copy.deepcopy(data)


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
            ("uid1", "甲作者", "账号作品", 5, ("uid1", "uid1b")),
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
            cookie_dict={"sessionid_ss": "saved-secret", "foo": "bar"},
            cookie_str="",
            root=Path("/tmp"),
            folder_name="Download",
            accounts_urls=[],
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
        # 模拟原版重读设置：已保存账号同步到 parameter（空链接和
        # 停用的会被原版 check_urls_params 过滤掉）
        self.parameter.accounts_urls = [
            SimpleNamespace(**item)
            for item in self.settings.data.get("accounts_urls") or []
            if item.get("url") and item.get("enable", True)
        ]

    async def change_config(self, key):
        self.config[key] = 0 if self.config[key] else 1
        self.console.print("修改设置成功！")
        await self.check_settings()

    async def check_update(self):
        self.console.info("当前已是最新正式版")


def make_core(monkeypatch, disclaimer=1, cookie_recoverer=None):
    monkeypatch.setattr(main_click, "TikTok", FakeEngine)
    FakeEngine.instances.clear()
    FakeEngine.nickname = ""
    app = FakeApp(disclaimer=disclaimer)
    core = ClickCore(app_factory=lambda: app, cookie_recoverer=cookie_recoverer)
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
    logs = []
    while time.time() < deadline:
        kind, payload = core.events.get(timeout=0.2)
        if kind == "log":
            logs.append(payload)
        if kind == "job" and payload[0] is False:
            return logs
    raise AssertionError("任务没有结束")


def submit_and_wait(core, title, factory):
    ok, error = core.submit(title, factory)
    assert ok, error
    return wait_job_done(core)


def test_menu_mapping_covers_original_functions():
    mapping = {key: [s for s, _ in sources] for key, _, sources in FUNCTIONS}
    assert mapping == {
        "account": ["link", "txt"],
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
        assert any(c[0] == "account_handle" for c in all_calls)
        submit_and_wait(core, "合集", lambda: core.job_mix_link("https://douyin.com/mix/y"))
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("mix_handle", True, ["mix456"], False) in all_calls
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "https://www.douyin.com/user/MS4wLjABAAAAtest", "测试主播"
            ),
        )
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
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account("https://www.douyin.com/user/abc123"),
        )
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
            assert rows[0]["uids"] == ["uid1", "uid1b"]
            await core.job_delete_author(rows[0]["uids"], "账号作品", "甲作者")
            await core.job_clear_records()

        submit_and_wait(core, "记录", check_authors)
        assert (["uid1", "uid1b"], "账号作品") in app.recorder.deleted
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


def drain_logs(core):
    logs = []
    while True:
        try:
            kind, payload = core.events.get_nowait()
        except Exception:
            break
        if kind == "log":
            logs.append(payload)
    return logs


def test_extract_account_url_from_share_text():
    text = "复制打开抖音，看看【某主播】 https://v.douyin.com/iAbCdEf/ 好看"
    assert extract_account_url(text) == "https://v.douyin.com/iAbCdEf/"
    assert extract_account_url("https://www.douyin.com/user/MS4w123?from=1") == (
        "https://www.douyin.com/user/MS4w123?from=1"
    )
    assert extract_account_url("没有链接的一段话") == ""
    assert extract_account_url("") == ""


def test_saved_accounts_save_dedupe_delete_and_download(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        # 默认空链接不算已保存账号
        assert core.list_saved_accounts() == []

        # 空列表点开始：大白话提示，不调用引擎批量下载
        logs = submit_and_wait(core, "已保存账号", core.job_account_saved)
        logs += drain_logs(core)
        assert any("还没有保存账号" in line for line in logs)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("account_saved",) not in all_calls

        # 整段分享文字保存，带备注；格式跟原版一致
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "看看【甲主播】 https://www.douyin.com/user/MS4wAAA 好看",
                "甲主播",
            ),
        )
        saved = app.settings.data["accounts_urls"]
        assert saved == [
            {
                "mark": "甲主播",
                "url": "https://www.douyin.com/user/MS4wAAA",
                "tab": "post",
                "earliest": "",
                "latest": "",
                "enable": True,
            }
        ]
        rows = core.list_saved_accounts()
        assert rows == [
            {
                "mark": "甲主播",
                "url": "https://www.douyin.com/user/MS4wAAA",
                "enable": True,
            }
        ]
        # 保存马上生效：parameter 里已经有了，不用重启
        assert [a.url for a in app.parameter.accounts_urls] == [
            "https://www.douyin.com/user/MS4wAAA"
        ]

        # 同一个账号换个带参数的链接再存：去重并提示
        drain_logs(core)
        logs = submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "https://www.douyin.com/user/MS4wAAA?from_tab=1", "别的名字"
            ),
        )
        assert len(app.settings.data["accounts_urls"]) == 1
        assert any("已保存过" in line for line in logs + drain_logs(core))

        # 没链接的文字不存
        submit_and_wait(
            core, "保存账号", lambda: core.job_save_account("随便一段话")
        )
        assert len(app.settings.data["accounts_urls"]) == 1

        # 保存后马上能用已保存账号下载（走原版 account_detail_batch）
        submit_and_wait(core, "已保存账号", core.job_account_saved)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("account_saved",) in all_calls

        # 删除后列表空了，再点开始又回到提示
        submit_and_wait(
            core, "删除保存的账号",
            lambda: core.job_delete_saved_account(
                "https://www.douyin.com/user/MS4wAAA"
            ),
        )
        assert core.list_saved_accounts() == []
        assert app.parameter.accounts_urls == []
    finally:
        core.shutdown()


def test_existing_saved_accounts_listed_and_deletable(monkeypatch):
    # 用户以前手改设置文件存的账号：能列出来、能删，不弄丢
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        app.settings.data["accounts_urls"] = [
            {
                "mark": "老账号",
                "url": "https://www.douyin.com/user/MS4wOLD",
                "tab": "post",
                "earliest": "2024-01-01",
                "latest": "",
                "enable": True,
            },
            {
                "mark": "停用的",
                "url": "https://www.douyin.com/user/MS4wOFF",
                "tab": "",
                "earliest": "",
                "latest": "",
                "enable": False,
            },
        ]
        rows = core.list_saved_accounts()
        assert [r["mark"] for r in rows] == ["老账号", "停用的"]
        assert rows[1]["enable"] is False

        # 再保存一个新账号，老账号的 tab/earliest 原样保留
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account("https://www.douyin.com/user/MS4wNEW"),
        )
        saved = app.settings.data["accounts_urls"]
        assert len(saved) == 3
        assert saved[0]["tab"] == "post"
        assert saved[0]["earliest"] == "2024-01-01"

        # 删掉老账号，其余不动
        submit_and_wait(
            core, "删除保存的账号",
            lambda: core.job_delete_saved_account(
                "https://www.douyin.com/user/MS4wOLD"
            ),
        )
        assert [r["mark"] for r in core.list_saved_accounts()] == ["停用的", ""]
    finally:
        core.shutdown()


def test_saved_one_download_only_selected_and_all(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        app.settings.data["accounts_urls"] = [
            {
                "mark": "甲主播",
                "url": "https://www.douyin.com/user/MS4wAAA",
                "tab": "post",
                "earliest": "2024-01-01",
                "latest": "",
                "enable": True,
            },
            {
                "mark": "乙主播",
                "url": "https://www.douyin.com/user/MS4wBBB",
                "tab": "",
                "earliest": "",
                "latest": "",
                "enable": True,
            },
        ]

        # 没选中就点「下载这个主播」：大白话提示，不下载
        logs = submit_and_wait(
            core, "下载这个主播", lambda: core.job_account_saved_one("")
        )
        assert any("点选一个主播" in line for line in logs)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert not any(c[0] == "deal_one" for c in all_calls)

        # 只下载选中的乙主播：走原版单账号路径，甲不下
        submit_and_wait(
            core, "下载这个主播",
            lambda: core.job_account_saved_one(
                "https://www.douyin.com/user/MS4wBBB"
            ),
        )
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        deals = [c for c in all_calls if c[0] == "deal_one"]
        assert len(deals) == 1
        assert deals[0][2] == "sec-from-MS4wBBB"
        assert deals[0][3]["mark"] == "乙主播"
        assert deals[0][3]["tiktok"] is False
        assert ("account_saved",) not in all_calls

        # 下载全部主播：走原版 account_detail_batch
        submit_and_wait(core, "下载全部主播", core.job_account_saved)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("account_saved",) in all_calls

        # 选中的主播已被删掉：提示，不下载
        logs = submit_and_wait(
            core, "下载这个主播",
            lambda: core.job_account_saved_one(
                "https://www.douyin.com/user/MS4wGONE"
            ),
        )
        assert any("不在保存列表" in line for line in logs)
    finally:
        core.shutdown()


def test_paste_account_download_auto_saves_account(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        assert core.list_saved_accounts() == []

        # 合集下载不往账号列表里存
        submit_and_wait(
            core, "合集", lambda: core.job_mix_link("https://douyin.com/mix/y")
        )
        assert core.list_saved_accounts() == []

        # 无效链接认不出账号：不自动保存，也不下载
        submit_and_wait(
            core, "账号", lambda: core.job_account_link("https://example.com/nope")
        )
        assert core.list_saved_accounts() == []
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert not any(c[0] == "account_handle" for c in all_calls)

        # 整段分享文字粘贴下载：自动保存，格式跟原版一致
        drain_logs(core)
        logs = submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "看看【甲主播】 https://www.douyin.com/user/MS4wAAA 好看"
            ),
        )
        assert app.settings.data["accounts_urls"] == [
            {
                "mark": "",
                "url": "https://www.douyin.com/user/MS4wAAA",
                "tab": "post",
                "earliest": "",
                "latest": "",
                "enable": True,
            }
        ]
        assert any("已保存主播" in line for line in logs + drain_logs(core))
        assert not any("一键更新" in line for line in logs + drain_logs(core))
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert any(c[0] == "account_handle" for c in all_calls)

        # 同一个主播再下一次（带参数）：不重复存，日志一句说明
        drain_logs(core)
        logs = submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wAAA?from_tab=1"
            ),
        )
        assert len(app.settings.data["accounts_urls"]) == 1
        assert any(
            "已保存过" in line for line in logs + drain_logs(core)
        )

        # 自动保存的账号能在保存页点选删掉
        submit_and_wait(
            core, "删除保存的账号",
            lambda: core.job_delete_saved_account(
                "https://www.douyin.com/user/MS4wAAA"
            ),
        )
        assert core.list_saved_accounts() == []
    finally:
        core.shutdown()


def test_auto_save_fills_nickname_mark(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        FakeEngine.nickname = "甲主播"
        drain_logs(core)
        logs = submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wAAA"
            ),
        )
        saved = app.settings.data["accounts_urls"]
        assert len(saved) == 1
        assert saved[0]["mark"] == "甲主播"
        assert core.list_saved_accounts()[0]["mark"] == "甲主播"
        assert any("甲主播" in line for line in logs + drain_logs(core))

        # 已有备注不覆盖：昵称变了也不改用户看到的名字
        FakeEngine.nickname = "改名后的甲"
        submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wAAA"
            ),
        )
        assert app.settings.data["accounts_urls"][0]["mark"] == "甲主播"
        assert len(app.settings.data["accounts_urls"]) == 1
    finally:
        core.shutdown()


def test_manual_save_without_mark_fills_nickname_and_empty_mark_later(
    monkeypatch,
):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        # 手动保存没填备注：自动补昵称
        FakeEngine.nickname = "乙主播"
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "https://www.douyin.com/user/MS4wBBB"
            ),
        )
        assert app.settings.data["accounts_urls"][0]["mark"] == "乙主播"

        # 用户自己填了备注：不覆盖
        FakeEngine.nickname = "不该用的名字"
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "https://www.douyin.com/user/MS4wCCC", "我填的名字"
            ),
        )
        marks = [a["mark"] for a in app.settings.data["accounts_urls"]]
        assert marks == ["乙主播", "我填的名字"]

        # 已保存但备注为空，之后下载到他时补上
        app.settings.data["accounts_urls"].append(
            {
                "mark": "",
                "url": "https://www.douyin.com/user/MS4wDDD",
                "tab": "",
                "earliest": "",
                "latest": "",
                "enable": True,
            }
        )
        FakeEngine.nickname = "丁主播"
        submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wDDD"
            ),
        )
        marks = [a["mark"] for a in app.settings.data["accounts_urls"]]
        assert marks == ["乙主播", "我填的名字", "丁主播"]
    finally:
        core.shutdown()


def test_no_nickname_does_not_block_save_or_download(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        FakeEngine.nickname = ""  # 拿不到昵称
        submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wEEE"
            ),
        )
        saved = app.settings.data["accounts_urls"]
        assert len(saved) == 1
        assert saved[0]["mark"] == ""
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert any(c[0] == "account_handle" for c in all_calls)
    finally:
        core.shutdown()


def test_failed_job_does_not_claim_completed(monkeypatch):
    core, _app = make_core(monkeypatch)
    try:
        _payload, seen = wait_event(core, "ready")
        # 启动日志不再是原版英文横幅
        logs = [payload for kind, payload in seen if kind == "log"]
        assert not any("DouK-Downloader" in line for line in logs)
        assert any("准备好了" in line for line in logs)
        logs = submit_and_wait(
            core, "批量下载账号作品",
            lambda: core.job_account_link("https://example.com/nope"),
        )
        logs += drain_logs(core)
        assert any("没有完成" in line for line in logs)
        assert not any("已完成" in line for line in logs)
        assert not any("sec_user_id" in line for line in logs)
    finally:
        core.shutdown()


def test_manual_save_rejects_non_homepage_and_canonicalizes(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        # 作品链接不能存进账号列表
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account(
                "https://www.douyin.com/video/1234567890123456789"
            ),
        )
        assert core.list_saved_accounts() == []
        # 短链保存统一成主页链接
        submit_and_wait(
            core, "保存账号",
            lambda: core.job_save_account("https://v.douyin.com/iAbCdEf/"),
        )
        assert core.list_saved_accounts()[0]["url"] == (
            "https://www.douyin.com/user/sec123"
        )
    finally:
        core.shutdown()


def test_disabled_saved_account_download_one_enables_it(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        app.settings.data["accounts_urls"] = [
            {
                "mark": "停用的",
                "url": "https://www.douyin.com/user/MS4wOFF",
                "tab": "",
                "earliest": "",
                "latest": "",
                "enable": False,
            }
        ]
        # 下载全部会跳过停用的并说明，不静默
        logs = submit_and_wait(core, "下载全部主播", core.job_account_saved)
        assert any("停用" in line for line in logs + drain_logs(core))
        # 点选他单独下载：直接启用并下载，不让用户改设置文件
        submit_and_wait(
            core, "下载这个主播",
            lambda: core.job_account_saved_one(
                "https://www.douyin.com/user/MS4wOFF"
            ),
        )
        assert app.settings.data["accounts_urls"][0]["enable"] is True
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert any(c[0] == "deal_one" for c in all_calls)
    finally:
        core.shutdown()


def test_mix_saved_empty_gives_plain_hint(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        app.parameter.mix_urls = []
        logs = submit_and_wait(core, "批量下载合集作品", core.job_mix_saved)
        logs += drain_logs(core)
        assert any("还没有保存合集" in line for line in logs)
        assert any("没有完成" in line for line in logs)
        all_calls = [c for e in FakeEngine.instances for c in e.calls]
        assert ("mix_saved",) not in all_calls
    finally:
        core.shutdown()


def test_build_label_and_manual_recover_cookie(monkeypatch):
    assert main_click.BUILD_LABEL == "12月15日优化版"
    calls = []

    def recoverer():
        calls.append(1)
        if len(calls) == 1:
            return {"found": True, "already_valid": False}
        return {
            "found": False,
            "already_valid": False,
            "diagnostic_path": "C:/桌面/抖音下载器点击版/Cookie诊断日志.txt",
        }

    core, app = make_core(monkeypatch, cookie_recoverer=recoverer)
    try:
        _status, seen = wait_event(core, "ready")
        logs = [payload for kind, payload in seen if kind == "log"]
        assert any("12月15日优化版" in line for line in logs)
        checked_before = app.checked_settings
        logs = submit_and_wait(
            core, "自动找回 Cookie", core.job_recover_cookie
        )
        assert any("补上了" in line for line in logs + drain_logs(core))
        # 补上后重读设置，马上生效
        assert app.checked_settings > checked_before
        logs = submit_and_wait(
            core, "自动找回 Cookie", core.job_recover_cookie
        )
        all_logs = logs + drain_logs(core)
        assert any("没找到现成 Cookie" in line for line in all_logs)
        assert any("Cookie诊断日志.txt" in line for line in all_logs)
    finally:
        core.shutdown()


def test_saved_cookie_shown_in_settings_box(monkeypatch):
    # 字典存法显示成 a=b; c=d，字符串存法原样显示；
    # 状态写已保存时，框里必须有真东西，不能是空的
    assert main_click.format_cookie_text(
        {"sessionid_ss": "saved-secret", "foo": "bar"}
    ) == "sessionid_ss=saved-secret; foo=bar"
    assert (
        main_click.format_cookie_text("sessionid_ss=abc; foo=bar")
        == "sessionid_ss=abc; foo=bar"
    )
    core, app = make_core(monkeypatch)
    try:
        status, _seen = wait_event(core, "ready")
        assert status["cookie_saved"] is True
        assert status["cookie_text"] == "sessionid_ss=saved-secret; foo=bar"
        # 字符串存法也原样进状态，界面照着填框
        app.parameter.cookie_dict = {}
        app.parameter.cookie_str = "sessionid_ss=str-secret; foo=bar"
        status = core.status()
        assert status["cookie_saved"] is True
        assert status["cookie_text"] == "sessionid_ss=str-secret; foo=bar"
    finally:
        core.shutdown()


def test_save_cookie_unchanged_does_not_break_saved(monkeypatch):
    core, app = make_core(monkeypatch)
    try:
        status, _seen = wait_event(core, "ready")
        checked_before = app.checked_settings
        logs = submit_and_wait(
            core,
            "保存 Cookie",
            lambda: core.job_save_cookie(status["cookie_text"]),
        )
        logs += drain_logs(core)
        assert any("没有改动" in line for line in logs)
        # 没改动保存：不重写 Cookie、不重读设置，已保存的原样还在
        assert app.cookie.saved is None
        assert app.checked_settings == checked_before
        assert core.status()["cookie_text"] == status["cookie_text"]
    finally:
        core.shutdown()


def test_encipher_internal_line_not_in_click_log():
    # 原版内部参数生成提示每次打开都刷，对用户没用，挡掉；
    # 真错误（如加载失败）不挡
    lines = []
    console = main_click.GuiConsole(SimpleNamespace(log=lines.append))
    console.print("encipher.py 未加载，将使用内置参数生成代码！")
    assert lines == []
    console.error("encipher.py 加载失败，无法使用外部参数生成代码！")
    assert lines == ["encipher.py 加载失败，无法使用外部参数生成代码！"]


def test_empty_tab_is_post_without_warning_and_saved_tab_post(monkeypatch):
    # 旧保存账号 tab 为空：按 post 处理，不报设置错误；
    # 手改成别的值仍照原样提醒
    from src.interface.account import Account

    warnings = []
    account = object.__new__(Account)
    account.log = SimpleNamespace(warning=warnings.append)
    account.post_api = "post-api"
    account.favorite_api = "favorite-api"
    assert account.check_type("", 3) == ("post-api", False, 99999)
    assert account.check_type("post", 3) == ("post-api", False, 99999)
    assert warnings == []
    assert account.check_type("favorite", 3) == ("favorite-api", True, 3)
    account.check_type("乱写的", 3)
    assert len(warnings) == 1 and "tab" in warnings[0]

    # 自动保存的新账号 tab 写 post；老账号空 tab 同步时也按 post
    core, app = make_core(monkeypatch)
    try:
        wait_event(core, "ready")
        submit_and_wait(
            core, "账号",
            lambda: core.job_account_link(
                "https://www.douyin.com/user/MS4wAAA"
            ),
        )
        assert app.settings.data["accounts_urls"][0]["tab"] == "post"
        assert app.parameter.accounts_urls[0].tab == "post"
        app.settings.data["accounts_urls"][0]["tab"] = ""
        core._sync_saved_accounts()
        assert app.parameter.accounts_urls[0].tab == "post"
    finally:
        core.shutdown()


def test_download_404_does_not_retry_five_times(tmp_path):
    # 404 是文件不存在，同地址重试没用：只请求一次就跳过，
    # 返回失败（不误记成功），日志大白话说明跳过哪个文件
    from curl_cffi.requests.exceptions import HTTPError

    from src.downloader.download import Downloader

    calls = []

    class FakeClient:
        async def request(self, method, url, headers=None, stream=True):
            calls.append(url)
            raise HTTPError("HTTP Error 404: ")

    warnings = []
    downloader = object.__new__(Downloader)
    downloader.semaphore = asyncio.Semaphore(1)
    downloader.client = FakeClient()
    downloader.client_tiktok = FakeClient()
    downloader.headers = {}
    downloader.headers_tiktok = {}
    downloader.max_retry = 5
    downloader.log = SimpleNamespace(
        info=lambda *a, **k: None, warning=warnings.append,
        error=warnings.append,
    )
    downloader.console = SimpleNamespace(warning=warnings.append)

    result = asyncio.run(
        downloader.request_file(
            "https://example.com/gone.mp4",
            tmp_path / "temp",
            tmp_path / "actual.mp4",
            "某作品",
            "work1",
            "mp4",
            SimpleNamespace(),
            None,
        )
    )
    assert result is False
    assert len(calls) == 1
    assert any("404" in line and "跳过" in line for line in warnings)
    assert not any("重试" in line for line in warnings)


def test_standard_account_link_parsed_locally_without_request():
    # 保存账号存的标准主页链接本地就能认 ID，不该再联网
    # 请求主页并等随机延迟；短链才走联网解析
    from src.link.extractor import Extractor

    extractor = object.__new__(Extractor)
    calls = []

    class FakeRequester:
        async def run(self, text, proxy=None):
            calls.append(text)
            return "https://www.douyin.com/user/MS4wShortResolved"

    extractor.requester = FakeRequester()
    result = asyncio.run(
        extractor.run("https://www.douyin.com/user/MS4wAAA", "user")
    )
    assert result == ["MS4wAAA"]
    assert calls == []
    result = asyncio.run(extractor.run("https://v.douyin.com/abc/", "user"))
    assert result == ["MS4wShortResolved"]
    assert len(calls) == 1


def test_data_request_wait_moved_before_next_request(monkeypatch):
    # 请求间隔不变，但等待挪到下一次请求前：已拿到的数据
    # 立刻返回，最后一页后不再白等
    from src.interface import template as template_module
    from src.interface.template import API

    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(template_module, "sleep", fake_sleep)
    monkeypatch.setattr(template_module, "get_wait_time", lambda: 6.0)
    API._last_data_response_at = 0.0
    API._next_data_delay = 0.0
    try:
        asyncio.run(API._pace_before_data_request())
        assert sleeps == []  # 第一次请求不等
        API._mark_data_response()
        asyncio.run(API._pace_before_data_request())
        assert len(sleeps) == 1 and 5.0 < sleeps[0] <= 6.0
    finally:
        API._last_data_response_at = 0.0
        API._next_data_delay = 0.0


def test_skipped_works_not_logged_one_by_one():
    lines = []
    console = main_click.GuiConsole(SimpleNamespace(log=lines.append))
    console.print("【视频】某作品 存在下载记录或文件已存在，跳过下载")
    console.print("【音乐】某作品 已有下载记录，跳过背景音乐")
    assert lines == []
    console.print("【视频】某作品 文件下载成功")
    console.print("跳过已下载：视频 48 个")
    assert len(lines) == 2


def test_log_wording_not_nagging():
    # 说明书式提示不进日志；汇总说人话
    lines = []
    console = main_click.GuiConsole(SimpleNamespace(log=lines.append))
    for nag in (
        "创建默认配置文件 settings.json 成功！",
        "请参考项目文档的快速入门部分，设置 Cookie 后重新运行程序！",
        "建议根据实际使用需求修改配置文件 settings.json！",
        "配置文件 cookie 参数未设置，抖音平台功能可能无法正常使用",
        "当前 抖音 Cookie 已登录",
        "写入 抖音 Cookie 成功！",
        "开始提取作品数据",
        "筛选处理后作品数量: 55",
    ):
        console.print(nag)
    assert lines == []
    console.print("主播：绿小林子")
    console.print("下载了：视频 175 个、图集 1 个、实况 1 个")
    assert lines == [
        "主播：绿小林子",
        "下载了：视频 175 个、图集 1 个、实况 1 个",
    ]


def test_window_size_clamped_to_screen():
    assert main_click.window_size(1920, 1080) == (820, 560)
    width, height = main_click.window_size(700, 500)
    assert width <= 700 - 32 and height <= 500 - 72
    width, height = main_click.window_size(320, 320)
    assert width == 320 and height == 320


def test_404_file_remembered_and_skipped_next_time(tmp_path):
    # 连续两次 404 后记住：下一次直接跳过、不联网请求；
    # 第一次仍正常请求并说明
    from curl_cffi.requests.exceptions import HTTPError

    from src.downloader.download import Downloader

    calls = []

    class FakeClient:
        async def request(self, method, url, headers=None, stream=True):
            calls.append(url)
            raise HTTPError("HTTP Error 404: ")

    class FakeMissingRecorder:
        def __init__(self):
            self.state = None

        async def missing_file_state(self, id_, file_name):
            return self.state

        async def note_missing_file(self, id_, file_name, expire):
            count = (self.state or {}).get("count", 0) + 1
            self.state = {"count": count, "last_seen": time.time()}
            return count

        async def clear_missing_file(self, id_, file_name):
            self.state = None

    warnings = []
    downloader = object.__new__(Downloader)
    downloader.semaphore = asyncio.Semaphore(1)
    downloader.client = FakeClient()
    downloader.client_tiktok = FakeClient()
    downloader.headers = {}
    downloader.headers_tiktok = {}
    downloader.max_retry = 5
    downloader.recorder = FakeMissingRecorder()
    downloader.missing_404_files = set()
    downloader.suppressed_missing_files = set()
    downloader.log = SimpleNamespace(
        info=lambda *a, **k: None, warning=warnings.append,
        error=warnings.append,
    )
    downloader.console = SimpleNamespace(warning=warnings.append)

    def once():
        return asyncio.run(
            downloader.request_file(
                "https://example.com/gone.mp4",
                tmp_path / "temp",
                tmp_path / "actual.mp4",
                "某实况",
                "work404",
                "mp4",
                SimpleNamespace(),
                None,
            )
        )

    assert once() is False and len(calls) == 1
    assert once() is False and len(calls) == 2
    assert any("连续两次" in line for line in warnings)
    # 第三次：已记住，直接跳过，不再联网
    assert once() is False and len(calls) == 2
    assert ("work404", "actual.mp4") in downloader.suppressed_missing_files


def test_dark_mode_default_on_and_remembered(tmp_path, monkeypatch):
    settings = tmp_path / "settings.json"
    # 没设置过默认深色开
    assert main_click.load_dark_mode(settings) is True
    main_click.save_dark_mode(False, settings)
    assert main_click.load_dark_mode(settings) is False
    main_click.save_dark_mode(True, settings)
    assert main_click.load_dark_mode(settings) is True
    # 深色配色对比度够、蓝色按钮保留；字体是微软雅黑 UI 且加大
    assert main_click.THEMES[True]["bg"] == "#202124"
    assert main_click.THEMES[True]["fg"] == "#E8EAED"
    assert main_click._FONT == ("Microsoft YaHei UI", 11)
    # DPI 感知函数存在；非 Windows 返回 None 不报错
    assert main_click.enable_dpi_awareness() is None or isinstance(
        main_click.enable_dpi_awareness(), int
    )

    core, app = make_core(monkeypatch)
    try:
        status, _ = wait_event(core, "ready")
        assert status["dark_mode"] is True
        submit_and_wait(
            core, "切换深色模式", lambda: core.job_set_dark_mode(False)
        )
        assert app.settings.data["dark_mode"] is False
        submit_and_wait(
            core, "切换深色模式", lambda: core.job_set_dark_mode(True)
        )
        assert app.settings.data["dark_mode"] is True
    finally:
        core.shutdown()
