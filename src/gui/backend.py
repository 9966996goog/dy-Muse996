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
    async def load_works(self, url: str, on_progress=None) -> list[dict]:
        # on_progress(已加载个数, 总数或None)：后端每拉完一页就回调，
        # 界面靠它实时报数。总数来自账号信息的 aweme_count，拿不到就传 None，
        # 界面只显示已加载个数，不编假总数。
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
        if on_progress is not None:
            on_progress(0, total)

        def _page(loaded: int) -> None:
            if on_progress is not None:
                on_progress(loaded, total)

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
            on_progress(len(works), total)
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
