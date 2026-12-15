"""GUI 后台：把原来的 TikTokDownloader / TikTok / Downloader 接给界面用。

只组装、不改业务规则：
- 初始化照原程序 run() 的顺序：进数据库 → check_config → check_settings(False)，
  只是不进命令行菜单、不问免责声明。
- 加载作品照原来的链路：check_sec_user_id → Info 取账号信息 →
  deal_account_detail(api=True)。注意：api=True 时 _batch_process_detail
  只做 Extractor 清洗就返回数据，不会下载；严禁改用不带 source/api 的
  默认调用，那条路会连下载一起做。
- 下载照 1003 命令版并发：GUI 层同时跑 4 个作品（logic.DownloadEngine），
  每个作品走 Downloader.run([item])，回来查 is_downloaded 判成败。
  后端文件级信号量 MAX_WORKERS=4 仍然管着同时写盘的文件数。
"""

from __future__ import annotations

from typing import Optional

from src.application import TikTokDownloader
from src.application.main_terminal import TikTok


class GuiError(Exception):
    """给界面看的大白话错误。"""


class GuiBackend:
    def __init__(self, app: TikTokDownloader, tik: TikTok):
        self.app = app
        self.tik = tik
        self.author_name = ""
        self.author_uid = ""
        self.sec_user_id = ""

    # ---------- 初始化 ----------
    @classmethod
    async def create(cls) -> "GuiBackend":
        app = TikTokDownloader()
        await app.__aenter__()
        app.check_config()
        await app.check_settings(False)
        # server_mode=True：关掉命令行版的 rich 进度条渲染（窗口版没控制台，
        # 那套实时刷屏在老电脑上会把界面拖卡），进度改由界面自己显示
        return cls(app, TikTok(app.parameter, app.database, server_mode=True))

    async def close(self) -> None:
        await self.app.__aexit__(None, None, None)

    # ---------- 设置 ----------
    def read_settings(self) -> dict:
        return self.app.settings.read()

    async def apply_settings(self, updates: dict) -> None:
        """保存设置并让新设置马上生效（照原程序改设置的路子重建参数）。"""
        data = self.app.settings.read()
        data.update(updates)
        self.app.settings.update(data)
        await self.app.check_settings()
        self.tik = TikTok(self.app.parameter, self.app.database, server_mode=True)

    # ---------- 加载作品 ----------
    @staticmethod
    def _display_work(raw: dict) -> dict:
        """把接口原始作品转成列表显示用的样子（只为边加载边显示）。

        真正下载用的还是加载完后清洗好的那份，这里只取标题、日期、
        类型、封面这些显示字段，字段拿不到就空着，不挡加载。
        """
        import datetime

        raw = raw or {}
        images = raw.get("images") or []
        video = raw.get("video") or {}
        author = raw.get("author") or {}
        timestamp = raw.get("create_time") or 0
        try:
            create_time = (
                datetime.datetime.fromtimestamp(int(timestamp)).strftime(
                    "%Y-%m-%d %H:%M"
                )
                if int(timestamp)
                else ""
            )
        except (TypeError, ValueError, OSError):
            create_time = ""
            timestamp = 0
        cover = ""
        downloads: list[str] = []
        if images:
            type_ = "图集"
            for image in images:
                urls = (image or {}).get("url_list") or []
                if urls:
                    downloads.append(str(urls[0]))
            cover = downloads[0] if downloads else ""
        else:
            type_ = "视频"
            urls = ((video.get("cover") or {}).get("url_list")) or []
            cover = str(urls[0]) if urls else ""
        duration = ""
        try:
            seconds = int(video.get("duration") or 0) // 1000
            if seconds:
                duration = f"{seconds // 60:02d}:{seconds % 60:02d}"
        except (TypeError, ValueError):
            duration = ""
        return {
            "id": str(raw.get("aweme_id") or ""),
            "desc": str(raw.get("desc") or ""),
            "type": type_,
            "create_time": create_time,
            "create_timestamp": int(timestamp or 0),
            "duration": duration,
            "downloads": downloads,
            "static_cover": cover,
            "nickname": str(author.get("nickname") or ""),
            "uid": str(author.get("uid") or ""),
        }

    async def load_works(self, url: str, on_progress=None) -> list[dict]:
        # on_progress(已加载个数, 总数或None, 这一页的显示用作品)：
        # 后端每拉完一页就回调，界面边加载边把作品显示进列表，
        # 不用等全部拉完。总数来自账号信息的 aweme_count，
        # 拿不到就传 None，界面只显示已加载个数，不编假总数。
        url = (url or "").strip()
        if not url:
            raise GuiError("先把主播主页链接粘贴进来，再点开始下载。")
        sec_user_id = await self.tik.check_sec_user_id(url)
        if not sec_user_id:
            raise GuiError("没认出这个主页链接，检查一下链接对不对。")
        self.sec_user_id = sec_user_id
        # 取账号信息（昵称/UID）给界面上方显示；拿不到也不挡着加载作品
        info: Optional[dict] = None
        try:
            info = await self.tik.get_user_info_data(
                False,
                None,
                None,
                sec_user_id=sec_user_id,
            )
        except Exception:
            info = None
        total = None
        try:
            count = int((info or {}).get("aweme_count") or 0)
            if count > 0:
                total = count
        except (TypeError, ValueError):
            total = None
        self.author_name = (info or {}).get("nickname") or ""
        self.author_uid = (info or {}).get("uid") or ""
        if on_progress is not None:
            on_progress(0, total, [])

        def _page(loaded: int, new_raw: list | None = None) -> None:
            if on_progress is not None:
                page_works = [
                    self._display_work(item) for item in (new_raw or [])
                ]
                on_progress(loaded, total, page_works)

        works = await self.tik.deal_account_detail(
            0,
            sec_user_id=sec_user_id,
            tab="post",
            api=True,
            on_progress=_page,
        )
        if not works:
            raise GuiError(
                "没找到作品。可能是这个主播没有作品，或者 Cookie 没登录好，"
                "去设置里看看 Cookie。"
            )
        works = list(works)
        if on_progress is not None:
            on_progress(len(works), total, [])
        first = works[0]
        self.author_name = (
            (info or {}).get("nickname") or first.get("nickname") or ""
        )
        self.author_uid = (info or {}).get("uid") or first.get("uid") or ""
        return works

    # ---------- 已下载判断 / 分流 ----------
    async def has_id(self, work_id: str) -> bool:
        return await self.app.recorder.has_id(work_id)

    # ---------- 下载 ----------
    async def download_one(self, work: dict) -> None:
        await self.tik.download_detail_batch(
            [work],
            mode="post",
            user_id=str(work.get("uid") or self.author_uid or ""),
            user_name=str(work.get("nickname") or self.author_name or ""),
        )

    def downloaded_bytes(self) -> int:
        return int(getattr(self.tik.downloader, "bytes_downloaded", 0) or 0)

    def reset_downloaded_bytes(self) -> None:
        try:
            self.tik.downloader.bytes_downloaded = 0
        except Exception:
            pass

    async def is_downloaded(self, work: dict) -> bool:
        return await self.tik.downloader.is_downloaded(str(work.get("id") or ""))
