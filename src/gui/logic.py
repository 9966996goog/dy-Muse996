"""GUI 纯逻辑层：分页、排序、已下载分流、并发下载状态机、设置字段。

这一层不 import Tkinter，也不 import 项目其他模块，
所以可以在没有窗口、没有网络的环境里单独测试。
作品 dict 用的是原项目清洗后的统一格式，关键字段：
id / desc / type（视频·图集·实况）/ create_time / create_timestamp /
duration（"HH:MM:SS"）/ downloads（媒体直链列表）/ nickname / uid。
"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Iterable, Optional

PAGE_SIZE = 20

# 每条作品的状态（界面右边图标按这个显示）
STATUS_WAIT = "wait"  # 还没开始下，界面右边不显示任何东西
STATUS_DOWNLOADING = "downloading"  # 下载中 ↓ 蓝色
STATUS_RETRYING = "retrying"  # 下载失败，正在重新下载 红色提示
STATUS_OK = "ok"  # 下载成功 ✓ 绿色
STATUS_FAIL = "fail"  # 下载失败 × 红色
STATUS_STOPPED = "stopped"  # 已停止 ■ 灰色

STATUS_ICON = {
    STATUS_WAIT: "",
    STATUS_DOWNLOADING: "↓",
    STATUS_RETRYING: "↻",
    STATUS_OK: "✓",
    STATUS_FAIL: "×",
    STATUS_STOPPED: "■",
}

STATUS_TEXT = {
    STATUS_WAIT: "",
    STATUS_DOWNLOADING: "下载中",
    STATUS_RETRYING: "下载失败，正在重新下载",
    STATUS_OK: "已下载",
    STATUS_FAIL: "下载失败",
    STATUS_STOPPED: "已停止",
}


def _timestamp(work: dict) -> int:
    try:
        return int(work.get("create_timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def sort_works(works: Iterable[dict]) -> list[dict]:
    """从最新到最旧排（create_timestamp 倒序），同时间的保持原顺序。"""
    return sorted(works, key=_timestamp, reverse=True)


def page_count(total: int, page_size: int = PAGE_SIZE) -> int:
    if total <= 0:
        return 1
    return (total + page_size - 1) // page_size


def paginate(
    works: list[dict],
    page: int,
    page_size: int = PAGE_SIZE,
) -> tuple[list[dict], int, int]:
    """切一页。返回 (本页作品, 实际页码, 总页数)，页码从 1 开始，越界自动夹住。"""
    total_pages = page_count(len(works), page_size)
    page = min(max(int(page or 1), 1), total_pages)
    start = (page - 1) * page_size
    return works[start : start + page_size], page, total_pages


def extra_text(work: dict) -> str:
    """列表里日期后面那一小段：视频显示时长，图集/实况显示张数。"""
    type_ = str(work.get("type") or "")
    downloads = work.get("downloads") or []
    if type_ in ("图集", "实况") and downloads:
        return f"{len(downloads)}张"
    duration = str(work.get("duration") or "")
    if duration.startswith("00:"):
        duration = duration[3:]
    return duration


def split_by_ids(
    works: list[dict],
    downloaded_ids: set,
) -> tuple[list[dict], list[dict]]:
    """按作品ID分流：已下载的进已完成，没下的进未下载。入参应已排序。"""
    todo, done = [], []
    for work in works:
        (done if str(work.get("id")) in downloaded_ids else todo).append(work)
    return todo, done


async def _false() -> bool:
    return False


async def split_works(
    works: list[dict],
    has_id: Callable[[str], Awaitable[bool]],
) -> tuple[list[dict], list[dict]]:
    """分流：逐个查 has_id（DownloadRecorder.has_id），已下载直接进已完成。"""
    ids = [str(work.get("id") or "") for work in works]
    # 并发查已下载记录：几百个作品逐个查数据库要等半天，一起查快得多
    results = await asyncio.gather(
        *(has_id(work_id) if work_id else _false() for work_id in ids)
    )
    downloaded = {i for i, hit in zip(ids, results) if i and hit}
    return split_by_ids(sort_works(works), downloaded)


class DownloadEngine:
    """并发下载状态机：照 1003 命令版的方式多条同时下。

    命令版后端 Downloader 本来就有文件级信号量 MAX_WORKERS=4，
    命令版把全部作品的任务一起丢进去，所以是 4 个文件同时下。
    界面版之前一条一条串行喂，等于把并发关了，速度差几倍。
    这里同时跑 concurrency 个作品（默认 4，和命令版一致），
    每个作品内部的文件仍受后端信号量管着，不会把老电脑压垮。

    download_one(work)：真正下载一个作品的协程（GUI 层接 Downloader）。
    is_downloaded(work)：查记录判断这个作品到底下好没有的协程。
    on_event(event)：状态变化回调，event 是 dict：
        {"event": "status", "id": ..., "status": ..., "attempt": 第几次}
        {"event": "finished", "summary": {...}}
    """

    def __init__(
        self,
        download_one: Callable[[dict], Awaitable[None]],
        is_downloaded: Callable[[dict], Awaitable[bool]],
        on_event: Optional[Callable[[dict], None]] = None,
        retries: int = 1,
        concurrency: int = 4,
    ):
        self._download_one = download_one
        self._is_downloaded = is_downloaded
        self._on_event = on_event or (lambda event: None)
        self.retries = max(int(retries), 0)
        self.concurrency = max(int(concurrency), 1)
        self.status: dict[str, str] = {}
        self._stop_requested = False
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._children: set[asyncio.Task] = set()

    # ---------- 停止 ----------
    def request_stop(self) -> None:
        """界面点“停止下载”时调用（可从别的线程调用）。"""
        self._stop_requested = True
        task, loop = self._task, self._loop
        if task is not None and loop is not None and not task.done():
            loop.call_soon_threadsafe(task.cancel)

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    # ---------- 内部 ----------
    def _set_status(self, work: dict, status: str, attempt: int = 0) -> None:
        work_id = str(work.get("id") or "")
        self.status[work_id] = status
        self._on_event(
            {"event": "status", "id": work_id, "status": status, "attempt": attempt}
        )

    async def _try_once(self, work: dict) -> bool:
        await self._download_one(work)
        return bool(await self._is_downloaded(work))

    async def _run_one(self, work, semaphore, todo, done, summary) -> None:
        async with semaphore:
            if self._stop_requested:
                return
            success = False
            for attempt in range(self.retries + 1):
                self._set_status(
                    work,
                    STATUS_DOWNLOADING if attempt == 0 else STATUS_RETRYING,
                    attempt,
                )
                try:
                    success = await self._try_once(work)
                except asyncio.CancelledError:
                    self._set_status(work, STATUS_STOPPED, attempt)
                    raise
                except Exception:
                    success = False
                if success or self._stop_requested:
                    break
            if success:
                if work in todo:
                    todo.remove(work)
                done.append(work)
                done.sort(key=_timestamp, reverse=True)
                self._set_status(work, STATUS_OK)
                summary["ok"] += 1
            elif self._stop_requested:
                self._set_status(work, STATUS_STOPPED)
            else:
                self._set_status(work, STATUS_FAIL)
                summary["fail"] += 1

    # ---------- 主流程 ----------
    async def run(
        self,
        todo: list[dict],
        done: list[dict],
    ) -> dict:
        """并发下载 todo 里的全部作品（就地修改两个列表）。

        返回小结 {"ok": 成功数, "fail": 失败数, "stopped": 是否被停止,
                  "remaining": 还留在未下载里的数量}。
        失败、停止的作品都留在 todo 里，绝不写假完成（完成与否只认
        is_downloaded 查到的原下载记录）。
        """
        self._stop_requested = False
        self._task = asyncio.current_task()
        self._loop = asyncio.get_running_loop()
        summary = {"ok": 0, "fail": 0, "stopped": False, "remaining": len(todo)}
        semaphore = asyncio.Semaphore(self.concurrency)
        children = [
            asyncio.create_task(self._run_one(work, semaphore, todo, done, summary))
            for work in list(todo)
        ]
        self._children = set(children)
        try:
            await asyncio.gather(*children)
        except asyncio.CancelledError:
            summary["stopped"] = True
            for child in children:
                child.cancel()
            await asyncio.gather(*children, return_exceptions=True)
        finally:
            self._children = set()
            self._task = None
        if self._stop_requested:
            summary["stopped"] = True
        return self._finish(summary, todo)

    def _finish(self, summary: dict, todo: list[dict]) -> dict:
        summary["remaining"] = len(todo)
        self._on_event({"event": "finished", "summary": dict(summary)})
        return summary


class PipelineEngine:
    """边找边下：生产者一页一页把作品递进来，4 个工人立刻开下。

    produce(emit)：找作品的协程，找到一页就 await emit(这一页作品)，
    全部找完就返回。第一页一到下载就开始，不等全部找完。
    has_id(work_id)：查已下载记录，下过的直接跳过计数。
    download_one / is_downloaded 同 DownloadEngine。
    on_event({"event": "counts", "ok":, "fail":, "skipped":, "seen":})
    每次计数变化回调；结束回调 {"event": "finished", "summary": {...}}。
    summary: ok/fail/skipped/seen/stopped/error（找作品中途出错时
    已排队的照样下完，error 带回出错原因，不假装全部成功）。
    """

    def __init__(
        self,
        download_one: Callable[[dict], Awaitable[None]],
        is_downloaded: Callable[[dict], Awaitable[bool]],
        has_id: Callable[[str], Awaitable[bool]],
        on_event: Optional[Callable[[dict], None]] = None,
        retries: int = 1,
        concurrency: int = 4,
    ):
        self._download_one = download_one
        self._is_downloaded = is_downloaded
        self._has_id = has_id
        self._on_event = on_event or (lambda event: None)
        self.retries = max(int(retries), 0)
        self.concurrency = max(int(concurrency), 1)
        self.counts = {"ok": 0, "fail": 0, "skipped": 0, "seen": 0}
        self._stop_requested = False
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def request_stop(self) -> None:
        self._stop_requested = True
        task, loop = self._task, self._loop
        if task is not None and loop is not None and not task.done():
            loop.call_soon_threadsafe(task.cancel)

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    def _emit_counts(self) -> None:
        self._on_event({"event": "counts", **self.counts})

    async def _run_one(self, work: dict) -> None:
        work_id = str(work.get("id") or "")
        if work_id and await self._has_id(work_id):
            self.counts["skipped"] += 1
            self._emit_counts()
            return
        success = False
        for _attempt in range(self.retries + 1):
            try:
                await self._download_one(work)
                success = bool(await self._is_downloaded(work))
            except asyncio.CancelledError:
                raise
            except Exception:
                success = False
            if success or self._stop_requested:
                break
        self.counts["ok" if success else "fail"] += 1
        self._emit_counts()

    async def run(self, produce) -> dict:
        self._stop_requested = False
        self._task = asyncio.current_task()
        self._loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        error: Optional[str] = None

        async def emit(works) -> None:
            for work in works:
                self.counts["seen"] += 1
                await queue.put(work)

        async def producer() -> None:
            nonlocal error
            try:
                await produce(emit)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # 找作品中途出错，已排队的下完再报
                error = str(exc)
            finally:
                for _ in range(self.concurrency):
                    await queue.put(None)

        async def worker() -> None:
            while True:
                work = await queue.get()
                if work is None:
                    return
                if self._stop_requested:
                    continue
                await self._run_one(work)

        tasks = [asyncio.create_task(producer())] + [
            asyncio.create_task(worker()) for _ in range(self.concurrency)
        ]
        stopped = False
        try:
            await asyncio.gather(*tasks)
        except asyncio.CancelledError:
            stopped = True
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self._task = None
        if self._stop_requested:
            stopped = True
        summary = {
            **self.counts,
            "stopped": stopped,
            "error": error,
            "remaining": max(
                self.counts["seen"]
                - self.counts["ok"]
                - self.counts["fail"]
                - self.counts["skipped"],
                0,
            ),
        }
        self._on_event({"event": "finished", "summary": dict(summary)})
        return summary


# ---------- 设置页字段 ----------
# kind: bool=开/关开关，int=数字，str=一句话，text=长文本（如 Cookie）
SETTING_FIELDS: list[tuple[str, str, str]] = [
    ("cookie", "抖音 Cookie（登录用）", "text"),
    ("dark_mode", "深色模式（开/关）", "bool"),
    ("root", "下载根目录（留空就是默认）", "str"),
    ("folder_name", "下载文件夹名", "str"),
    ("name_format", "文件名格式", "str"),
    ("split", "文件名分隔符", "str"),
    ("date_format", "日期格式", "str"),
    ("desc_length", "标题最多留多长", "int"),
    ("name_length", "文件名最多留多长", "int"),
    ("folder_mode", "文件夹模式（开/关）", "bool"),
    ("music", "下载背景音乐（开/关）", "bool"),
    ("album_threshold", "图集几张起单独建文件夹", "int"),
    ("live_folder_music", "实况单独建文件夹带音乐（开/关）", "bool"),
    ("video_root_mode", "纯视频放根目录不带音乐（开/关）", "bool"),
    ("folder_show_date", "文件夹名带日期（开/关）", "bool"),
    ("folder_show_type", "文件夹名带类型（开/关）", "bool"),
    ("folder_show_title", "文件夹名带标题（开/关）", "bool"),
    ("folder_show_id", "文件夹名带作品ID（开/关）", "bool"),
    ("file_show_date", "文件名带日期（开/关）", "bool"),
    ("file_show_type", "文件名带类型（开/关）", "bool"),
    ("file_show_author", "文件名带作者（开/关）", "bool"),
    ("file_show_title", "文件名带标题（开/关）", "bool"),
    ("file_show_id", "文件名带作品ID（开/关）", "bool"),
    ("dynamic_cover", "下载动态封面（开/关）", "bool"),
    ("static_cover", "下载静态封面（开/关）", "bool"),
    ("proxy", "代理地址（没有就留空）", "str"),
    ("download", "下载开关（开/关）", "bool"),
    ("max_size", "文件大小上限（0=不限）", "int"),
    ("timeout", "超时秒数", "int"),
    ("max_retry", "下载失败重试次数", "int"),
    ("max_pages", "最多找多少页（0=不限）", "int"),
    ("original_quality", "原画质量（开/关）", "bool"),
]


def coerce_settings(raw: dict, current: dict) -> dict:
    """把设置窗口收到的值整理成能写回 settings.json 的 dict。

    只处理 SETTING_FIELDS 里有的键，其余键原样保留（跟着 current 走，
    函数只返回要更新的那部分）。数字填错时用当前值兜底，不让保存崩掉。
    """
    result = {}
    for key, _label, kind in SETTING_FIELDS:
        if key not in raw:
            continue
        value = raw[key]
        if kind == "bool":
            result[key] = bool(value)
        elif kind == "int":
            try:
                result[key] = int(str(value).strip())
            except (TypeError, ValueError):
                if key in current:
                    result[key] = current[key]
        else:
            result[key] = str(value)
    return result
