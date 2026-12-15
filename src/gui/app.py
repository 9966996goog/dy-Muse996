"""抖音下载器 · 作品列表版。

粘贴主播主页链接，点「加载作品」，作品边加载边出现在列表里
（真封面、每页 20 个、分页、未下载/已完成两个页签），
再点「下载全部作品」，照 1003 命令版 4 条同时下载。
没有大进度条：加载和下载都只用文字报真数。
每行右边只显示真状态（下载中/已下载/下载失败），
没开始下的什么都不显示，没有没用的三个点，也没有“排队等待”。

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Tkinter 本身不碰网络、不碰数据库，下载时界面不卡、能点停止。
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.gui.logic import (
    PAGE_SIZE,
    SETTING_FIELDS,
    STATUS_FAIL,
    STATUS_OK,
    DownloadEngine,
    coerce_settings,
    extra_text,
    paginate,
    split_works,
)

APP_TITLE = "抖音下载器"
FONT = "Microsoft YaHei UI"

THEME_PRESETS = {
    "A": {"appearance": "light", "color_theme": "blue"},
    "D": {"appearance": "dark", "color_theme": "blue"},
}
THEME_PRESET = "A"

# 配色：干净中性。浅色白卡片配浅灰底，深色深灰卡片配更深的底，
# 只有一个蓝用在主按钮和选中页签上，不搞彩色花哨。
BG = ("#F1F3F4", "#202124")
CARD = ("#FFFFFF", "#292A2D")
CARD_SOFT = ("#F8F9FA", "#242528")
BORDER = ("#DADCE0", "#3C4043")
SUB_TEXT = ("#5F6368", "#9AA0A6")
ACCENT = ("#1A73E8", "#8AB4F8")
ACCENT_HOVER = ("#1765CC", "#AECBFA")
ENTRY_BG = ("#FFFFFF", "#242528")
RED = ("#C5221F", "#F28B82")


def _theme_pair(widget_name: str, key: str):
    value = ctk.ThemeManager.theme[widget_name][key]
    if isinstance(value, (list, tuple)):
        return (value[0], value[1])
    return value


def _apply_preset():
    preset = THEME_PRESETS[THEME_PRESET]
    ctk.set_default_color_theme(preset["color_theme"])
    ctk.set_appearance_mode(preset["appearance"])


# ---------- 作品封面 ----------
COVER_W, COVER_H = 84, 40
_COVER_SCALE = 2
# 封面最多同时下 3 张：一页 20 张一起下+解码，老电脑会卡
_COVER_SEMAPHORE = threading.Semaphore(3)
_VIDEO_EXTS = (".mp4", ".mov", ".m3u8", ".ts", ".webm", ".flv", ".mkv")


def _cover_candidates(work: dict) -> list[str]:
    urls: list[str] = []

    def _add(url) -> None:
        url = str(url or "").strip()
        if not url.startswith(("http://", "https://", "file://")):
            return
        if url.split("?", 1)[0].lower().endswith(_VIDEO_EXTS):
            return
        if url not in urls:
            urls.append(url)

    _add(work.get("static_cover"))
    if str(work.get("type") or "") == "视频":
        _add(work.get("dynamic_cover"))
    downloads = work.get("downloads") or []
    if str(work.get("type") or "") in ("图集", "实况") and downloads:
        _add(downloads[0])
    return urls


def _covers_dir() -> Path:
    from src.app_paths import app_home

    folder = app_home() / "Volume" / "cache" / "covers"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _cover_cache_file(work_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in work_id)
    return _covers_dir() / f"{safe}.jpg"


def _fetch_cover(urls: list[str], cache_file: Path) -> bool:
    """后台线程里把封面下下来存进缓存。成功 True，失败 False，绝不抛错。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
    }
    try:
        import io

        from PIL import Image

        for url in urls:
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=10) as response:
                    data = response.read(8 * 1024 * 1024 + 1)
                if len(data) > 8 * 1024 * 1024:
                    continue
                with Image.open(io.BytesIO(data)) as image:
                    rgb = image.convert("RGB")
                if rgb.width > 720:
                    rgb = rgb.resize(
                        (720, max(1, round(rgb.height * 720 / rgb.width)))
                    )
                temp_file = cache_file.with_name(cache_file.name + ".tmp")
                rgb.save(temp_file, "JPEG", quality=88)
                temp_file.replace(cache_file)
                return True
            except Exception:  # noqa: BLE001 - 一个地址不行就试下一个
                continue
    except Exception:  # noqa: BLE001 - 封面下不成不许影响主界面
        pass
    return False


def _prepare_cover_pil(cache_file: Path):
    """把缓存封面裁成列表小图（后台线程里做，不堵界面）。"""
    try:
        from PIL import Image, ImageDraw, ImageOps

        with Image.open(cache_file) as image:
            fitted = ImageOps.fit(
                image.convert("RGB"),
                (COVER_W * _COVER_SCALE, COVER_H * _COVER_SCALE),
            )
        mask = Image.new("L", fitted.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, fitted.size[0], fitted.size[1]],
            radius=6 * _COVER_SCALE,
            fill=255,
        )
        fitted = fitted.convert("RGBA")
        fitted.putalpha(mask)
        return fitted
    except Exception:  # noqa: BLE001
        return None


# 设置页不露面的原始参数（保留原值，界面上不出现）
_HIDDEN_SETTING_KEYS = {
    "name_format",
    "split",
    "date_format",
    "name_length",
    "max_size",
    "timeout",
    "proxy",
}
_INT_SETTING_LABELS = {
    "desc_length": "标题最多留多少字",
    "album_threshold": "图集几张起单独建文件夹",
    "max_retry": "下载失败重试几次",
    "max_pages": "每次最多加载多少页（0=不限）",
}
_STR_SETTING_LABELS = {
    "root": "下载到哪个目录（留空就是默认）",
    "folder_name": "下载文件夹名字",
}


# ---------- 右键菜单（所有输入框通用） ----------
def _selection_text(widget) -> str:
    try:
        if isinstance(widget, tk.Text):
            return widget.get(tk.SEL_FIRST, tk.SEL_LAST)
        return widget.get()[widget.index(tk.SEL_FIRST) : widget.index(tk.SEL_LAST)]
    except tk.TclError:
        return ""


def _cm_paste(widget) -> None:
    try:
        text = widget.clipboard_get()
    except tk.TclError:
        return
    if not text:
        return
    try:
        widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
    except tk.TclError:
        pass
    widget.insert(tk.INSERT, text)


def _cm_copy(widget) -> None:
    text = _selection_text(widget)
    if not text:
        text = widget.get("1.0", "end-1c") if isinstance(widget, tk.Text) else widget.get()
    if text:
        widget.clipboard_clear()
        widget.clipboard_append(text)


def _cm_cut(widget) -> None:
    text = _selection_text(widget)
    if not text:
        return
    widget.clipboard_clear()
    widget.clipboard_append(text)
    try:
        widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
    except tk.TclError:
        pass


def _cm_select_all(widget) -> None:
    if isinstance(widget, tk.Text):
        widget.tag_add(tk.SEL, "1.0", "end-1c")
        widget.mark_set(tk.INSERT, "end-1c")
    else:
        widget.select_range(0, tk.END)
        widget.icursor(tk.END)
    return "break"


def _cm_clear(widget) -> None:
    if isinstance(widget, tk.Text):
        widget.delete("1.0", tk.END)
    else:
        widget.delete(0, tk.END)


def bind_context_menu(widget):
    menu = tk.Menu(widget, tearoff=0, font=(FONT, 10))
    menu.add_command(label="粘贴", command=lambda: _cm_paste(widget))
    menu.add_command(label="复制", command=lambda: _cm_copy(widget))
    menu.add_command(label="剪切", command=lambda: _cm_cut(widget))
    menu.add_separator()
    menu.add_command(label="全选", command=lambda: _cm_select_all(widget))
    menu.add_command(label="清空", command=lambda: _cm_clear(widget))

    def _popup(event):
        try:
            widget.focus_set()
        except tk.TclError:
            pass
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    widget.bind("<Button-3>", _popup)
    widget.bind("<Button-2>", _popup)
    return menu


# ---------- 小控件 ----------
def _primary_button(parent, text, command, width=None):
    kwargs = {
        "text": text,
        "command": command,
        "font": (FONT, 13, "bold"),
        "height": 38,
        "corner_radius": 9,
        "fg_color": ACCENT,
        "hover_color": ACCENT_HOVER,
        "text_color": "#FFFFFF",
        "text_color_disabled": ("#DCE6F7", "#E8EEF9"),
    }
    if width:
        kwargs["width"] = width
    return ctk.CTkButton(parent, **kwargs)


def _outline_button(parent, text, command, bold=False, width=None):
    kwargs = {
        "text": text,
        "command": command,
        "font": (FONT, 13, "bold" if bold else "normal"),
        "height": 38,
        "corner_radius": 9,
        "fg_color": CARD,
        "border_width": 1,
        "border_color": BORDER,
        "text_color": _theme_pair("CTkLabel", "text_color"),
        "hover_color": CARD_SOFT,
    }
    if width:
        kwargs["width"] = width
    return ctk.CTkButton(parent, **kwargs)


def _entry(parent, variable=None, width=None):
    kwargs = {
        "textvariable": variable,
        "height": 38,
        "corner_radius": 9,
        "border_width": 1,
        "border_color": BORDER,
        "fg_color": ENTRY_BG,
        "font": (FONT, 13),
    }
    if width:
        kwargs["width"] = width
    entry = ctk.CTkEntry(parent, **kwargs)
    bind_context_menu(entry._entry)
    return entry


def _short(text: str, limit: int = 52) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _page_numbers(page: int, total: int) -> list:
    if total <= 7:
        return list(range(1, total + 1))
    pages = {1, 2, total}
    for num in (page - 1, page, page + 1):
        if 1 <= num <= total:
            pages.add(num)
    if page <= 3:
        pages.update({3, 4, 5})
    result: list = []
    last = 0
    for num in sorted(pages):
        if last and num - last > 1:
            result.append(None)
        result.append(num)
        last = num
    return result


_URL_RE = re.compile(r"https?://[^\s，。；、）】\"'<>]+")


def _extract_url(text: str) -> str:
    """从一整段分享文字里认出链接；本来就是链接就原样返回。"""
    text = (text or "").strip()
    match = _URL_RE.search(text)
    if match:
        return match.group(0).rstrip(".,;:!?，。；：！？")
    return text


def _plain_error(payload) -> str:
    """把后端抛出来的技术报错翻成大白话，认不出的保留原文。"""
    text = str(payload or "").strip()
    lowered = text.lower()
    if any(word in lowered for word in ("cookie", "login", "403", "401", "未登录")):
        return "抖音不让下，多半是 Cookie 过期了，去设置里重新粘贴一份 Cookie 再试。"
    if any(
        word in lowered
        for word in ("timeout", "timed out", "connection", "network", "超时", "连接")
    ):
        return "网络没连上或者太慢，检查一下网络，再点一次加载作品。"
    return _short(text, 120)



class GuiApp:
    def __init__(self, root):
        _apply_preset()
        self.root = root
        self.root.title(APP_TITLE)
        # 默认小窗口、屏幕居中打开，不最大化；用户可以自己拉大
        win_w, win_h = 860, 560
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(760, 500)
        self.root.configure(fg_color=BG)
        self.root.update_idletasks()
        pos_x = max((self.root.winfo_screenwidth() - win_w) // 2, 0)
        pos_y = max((self.root.winfo_screenheight() - win_h) // 2, 0)
        self.root.geometry(f"+{pos_x}+{pos_y}")

        self.backend = None
        self.engine: DownloadEngine | None = None
        self.todo: list[dict] = []
        self.done: list[dict] = []
        self.status: dict[str, str] = {}
        self.view = "todo"  # 当前看哪个列表：todo / done
        self.page = 1
        self.loading = False
        self.downloading = False
        self.author_name = ""
        self._loaded_count = 0
        self._dl_total = 0  # 这一轮要下载的个数
        self._dl_ok = 0
        self._dl_fail = 0
        self._counted_ok: set[str] = set()
        self._counted_fail: set[str] = set()
        self._stream_ids: set[str] = set()
        self._row_right: dict[str, object] = {}
        self._last_list_refresh = 0.0
        self._list_refresh_pending = False
        self._cover_labels: dict[str, object] = {}
        self._cover_images: dict[str, object] = {}
        self._cover_pending: set[str] = set()
        self.dark_mode = THEME_PRESETS[THEME_PRESET]["appearance"] == "dark"

        self.msg: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._loop_main, daemon=True)
        self.loop_thread.start()
        self._submit(self._init_backend())

        self._build_widgets()
        self._refresh_list()
        self.root.after(100, self._poll)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- 后台循环 ----------
    def _loop_main(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def _init_backend(self):
        try:
            from src.gui.backend import GuiBackend

            self.backend = await GuiBackend.create()
            self.msg.put(("ready", None))
        except Exception as error:  # noqa: BLE001
            self.msg.put(("init_error", str(error)))

    # ---------- 界面 ----------
    def _build_widgets(self):
        outer = ctk.CTkFrame(self.root, fg_color=BG)
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        card = ctk.CTkFrame(
            outer, fg_color=CARD, corner_radius=14, border_width=1,
            border_color=BORDER,
        )
        card.pack(fill="both", expand=True)
        inner = ctk.CTkFrame(card, fg_color=CARD)
        inner.pack(fill="both", expand=True, padx=18, pady=14)

        # --- 链接行 ---
        top = ctk.CTkFrame(inner, fg_color=CARD)
        top.pack(fill="x")
        ctk.CTkLabel(top, text="主播主页链接", font=(FONT, 13, "bold")).pack(
            side="left"
        )
        self.url_var = tk.StringVar()
        self.url_entry = _entry(top, variable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=10)
        self.url_entry.bind("<Return>", lambda _event: self._load())
        _outline_button(top, "粘贴", self._paste, width=72).pack(side="left")
        self.load_button = _primary_button(top, "加载作品", self._load, width=104)
        self.load_button.pack(side="left", padx=(10, 0))
        _outline_button(top, "设置", self._open_settings, width=72).pack(
            side="left", padx=(10, 0)
        )

        # --- 作者信息条 ---
        author = ctk.CTkFrame(inner, fg_color=CARD_SOFT, corner_radius=10)
        author.pack(fill="x", pady=(12, 0))
        self.avatar_label = ctk.CTkLabel(
            author,
            text="主",
            width=44,
            height=44,
            corner_radius=22,
            fg_color=ACCENT,
            text_color="#FFFFFF",
            font=(FONT, 15, "bold"),
        )
        self.avatar_label.pack(side="left", padx=(12, 10), pady=7)
        who = ctk.CTkFrame(author, fg_color=CARD_SOFT)
        who.pack(side="left", fill="x", expand=True)
        self.author_name_label = ctk.CTkLabel(
            who, text="还没加载", font=(FONT, 15, "bold"), anchor="w"
        )
        self.author_name_label.pack(fill="x")
        self.author_sub_label = ctk.CTkLabel(
            who,
            text="先粘贴主播主页链接，点“加载作品”",
            font=(FONT, 11),
            text_color=SUB_TEXT,
            anchor="w",
        )
        self.author_sub_label.pack(fill="x")
        open_button = _outline_button(
            author, "打开下载文件夹", self._open_folder, width=132
        )
        open_button.configure(height=34, font=(FONT, 12))
        open_button.pack(side="right", padx=12)

        # --- 列表切换 + 下载按钮 ---
        bar = ctk.CTkFrame(inner, fg_color=CARD)
        bar.pack(fill="x", pady=(12, 0))
        self.todo_button = ctk.CTkButton(
            bar,
            text="未下载 (0)",
            command=lambda: self._switch_view("todo"),
            font=(FONT, 13, "bold"),
            height=38,
            corner_radius=9,
            width=124,
        )
        self.todo_button.pack(side="left")
        self.done_button = ctk.CTkButton(
            bar,
            text="已完成 (0)",
            command=lambda: self._switch_view("done"),
            font=(FONT, 13),
            height=38,
            corner_radius=9,
            width=124,
        )
        self.done_button.pack(side="left", padx=(10, 0))
        self.download_button = _primary_button(
            bar, "下载全部作品", self._download_all, width=168
        )
        self.download_button.pack(side="right")
        self.stop_button = _outline_button(bar, "停止下载", self._stop, width=104)
        self.stop_button.pack(side="right", padx=(0, 10))
        self.stop_button.configure(state="disabled")
        self._style_tabs()

        # --- 作品列表 ---
        self.list_frame = ctk.CTkScrollableFrame(inner, fg_color=CARD)
        self.list_frame.pack(fill="both", expand=True, pady=(10, 0))

        # --- 底部分页 ---
        ctk.CTkFrame(inner, fg_color=BORDER, height=1).pack(fill="x", pady=(10, 0))
        pager = ctk.CTkFrame(inner, fg_color=CARD)
        pager.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(
            pager,
            text=f"每页 {PAGE_SIZE} 个 · 从最新到最旧",
            font=(FONT, 11),
            text_color=SUB_TEXT,
        ).pack(side="left")
        self.page_var = tk.StringVar(value="第 1 页 / 共 1 页")
        ctk.CTkLabel(
            pager, textvariable=self.page_var, font=(FONT, 11), text_color=SUB_TEXT
        ).pack(side="right")
        self.pager_mid = ctk.CTkFrame(pager, fg_color=CARD)
        self.pager_mid.pack(side="left", fill="x", expand=True)

        # --- 最下面状态行（只用文字报真数，没有大进度条）---
        self.status_var = tk.StringVar(value="正在打开…")
        ctk.CTkLabel(
            inner,
            textvariable=self.status_var,
            font=(FONT, 12),
            text_color=SUB_TEXT,
            anchor="w",
        ).pack(fill="x", pady=(6, 0))

    def _style_tabs(self):
        for button, active in (
            (self.todo_button, self.view == "todo"),
            (self.done_button, self.view == "done"),
        ):
            if active:
                button.configure(
                    fg_color=ACCENT,
                    hover_color=ACCENT_HOVER,
                    text_color="#FFFFFF",
                    border_width=0,
                    font=(FONT, 13, "bold"),
                )
            else:
                button.configure(
                    fg_color=CARD,
                    hover_color=CARD_SOFT,
                    text_color=_theme_pair("CTkLabel", "text_color"),
                    border_width=1,
                    border_color=BORDER,
                    font=(FONT, 13),
                )

    # ---------- 文件夹 ----------
    def _download_dir(self) -> Path:
        root = ""
        if self.backend is not None:
            try:
                root = str(self.backend.read_settings().get("root") or "")
            except Exception:
                root = ""
        if root and Path(root).is_dir():
            return Path(root)
        from src.app_paths import app_home

        return app_home() / "Volume"

    def _folder_text(self) -> str:
        root = ""
        if self.backend is not None:
            try:
                root = str(self.backend.read_settings().get("root") or "")
            except Exception:
                pass
        if root and Path(root).is_dir():
            return f"保存位置：{root}"
        return "保存位置：桌面「抖音下载器」文件夹里"

    def _open_folder(self):
        folder = self._download_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(folder)  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception:
            messagebox.showwarning(APP_TITLE, f"文件夹没打开，它在：\n{folder}")

    def _update_author(self, name: str, uid: str, total: int):
        self.author_name = name or self.author_name
        if self.author_name:
            self.author_name_label.configure(text=self.author_name)
            self.avatar_label.configure(text=self.author_name[:1])
        sub = f"作品共 {total} 个" if total else ""
        if uid:
            sub = f"抖音号：{uid}    " + sub
        if total:
            sub += f"    未下载 {len(self.todo)} 个 · 已完成 {len(self.done)} 个"
        if sub.strip():
            self.author_sub_label.configure(text=sub)

    # ---------- 列表显示 ----------
    def _current_list(self) -> list[dict]:
        return self.todo if self.view == "todo" else self.done

    def _refresh_counts(self):
        self.todo_button.configure(text=f"未下载 ({len(self.todo)})")
        self.done_button.configure(text=f"已完成 ({len(self.done)})")
        self._style_tabs()

    def _refresh_list(self):
        self._refresh_counts()
        works, self.page, total_pages = paginate(self._current_list(), self.page)
        self.page_var.set(f"第 {self.page} 页 / 共 {total_pages} 页")
        self._refresh_pager(total_pages)
        self._last_list_refresh = time.monotonic()
        self._list_refresh_pending = False
        self._cover_labels = {}
        self._row_right = {}
        for child in self.list_frame.winfo_children():
            child.destroy()
        try:
            self.list_frame._parent_canvas.yview_moveto(0)
        except Exception:
            pass
        if not works:
            empty_text = (
                "这边还没有作品。\n粘贴主播主页链接，点“加载作品”，作品会一个个出现在这里。"
                if self.view == "todo"
                else "还没有下好的作品。\n下完一个，就会自动挪到这边。"
            )
            ctk.CTkLabel(
                self.list_frame,
                text=empty_text,
                font=(FONT, 13),
                text_color=SUB_TEXT,
                justify="center",
            ).pack(pady=90)
            return
        for work in works:
            work_id = str(work.get("id") or "")
            status = (
                STATUS_OK
                if self.view == "done"
                else self.status.get(work_id, "wait")
            )
            self._make_row(work, status)

    def _refresh_pager(self, total_pages: int):
        for child in self.pager_mid.winfo_children():
            child.destroy()
        center = ctk.CTkFrame(self.pager_mid, fg_color=CARD)
        center.pack()
        prev_btn = _outline_button(center, "‹ 上一页", lambda: self._turn_page(-1))
        prev_btn.configure(height=32)
        prev_btn.pack(side="left")
        if self.page <= 1:
            prev_btn.configure(state="disabled")
        for num in _page_numbers(self.page, total_pages):
            if num is None:
                ctk.CTkLabel(
                    center, text="…", font=(FONT, 12), text_color=SUB_TEXT, width=20
                ).pack(side="left", padx=4)
            elif num == self.page:
                btn = _primary_button(center, str(num), lambda: None, width=38)
                btn.configure(height=32)
                btn.pack(side="left", padx=(6, 0))
            else:
                btn = _outline_button(
                    center, str(num), lambda n=num: self._goto_page(n), width=38
                )
                btn.configure(height=32)
                btn.pack(side="left", padx=(6, 0))
        next_btn = _outline_button(center, "下一页 ›", lambda: self._turn_page(1))
        next_btn.configure(height=32)
        next_btn.pack(side="left", padx=(6, 0))
        if self.page >= total_pages:
            next_btn.configure(state="disabled")

    def _goto_page(self, page: int):
        self.page = page
        self._refresh_list()

    def _make_row(self, work: dict, status: str):
        outer = ctk.CTkFrame(
            self.list_frame, fg_color=CARD, corner_radius=9, border_width=1,
            border_color=BORDER,
        )
        outer.pack(fill="x", pady=(0, 6))
        row = ctk.CTkFrame(outer, fg_color=CARD)
        row.pack(fill="both", expand=True, padx=2, pady=2)

        type_ = str(work.get("type") or "")
        cover_label = ctk.CTkLabel(
            row,
            text=type_,
            font=(FONT, 12, "bold"),
            text_color=SUB_TEXT,
            fg_color=CARD_SOFT,
            corner_radius=6,
            width=COVER_W,
            height=COVER_H,
        )
        cover_label.pack(side="left", padx=(10, 12), pady=7)
        work_id = str(work.get("id") or "")
        if work_id:
            self._cover_labels[work_id] = cover_label
            self._request_cover(work)

        middle = ctk.CTkFrame(row, fg_color=CARD)
        middle.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            middle,
            text=_short(work.get("desc") or "（无标题）"),
            font=(FONT, 13),
            anchor="w",
        ).pack(fill="x")
        sub = str(work.get("create_time") or "")
        extra = extra_text(work)
        if type_:
            sub += f"    {type_}"
        if extra and extra != type_:
            sub += f"    {extra}"
        ctk.CTkLabel(
            middle, text=sub, font=(FONT, 11), text_color=SUB_TEXT, anchor="w"
        ).pack(fill="x")

        # 右边状态区定死尺寸：没状态时是空的，不定尺寸会被默认
        # 200 高撑满整行，列表就只剩一行看得见
        right = ctk.CTkFrame(row, fg_color=CARD, width=96, height=40)
        right.pack(side="right", padx=(8, 14))
        right.pack_propagate(False)
        if work_id:
            self._row_right[work_id] = right
        self._fill_row_right(right, status)

    def _fill_row_right(self, right, status: str):
        """一行右边只显示真状态。没开始下的什么都不显示，
        没有三个点，没有“排队等待”。"""
        for child in right.winfo_children():
            child.destroy()
        text, color = {
            STATUS_OK: ("已下载", SUB_TEXT),
            "downloading": ("下载中", ACCENT),
            "retrying": ("失败了，正在重下", RED),
            STATUS_FAIL: ("下载失败", RED),
            "stopped": ("已停止", SUB_TEXT),
        }.get(status, ("", SUB_TEXT))
        if text:
            ctk.CTkLabel(
                right, text=text, font=(FONT, 12), text_color=color
            ).place(relx=1.0, rely=0.5, anchor="e")

    # ---------- 封面 ----------
    def _request_cover(self, work: dict):
        work_id = str(work.get("id") or "")
        if not work_id:
            return
        if work_id in self._cover_images:
            self._show_cover(work_id)
            return
        if work_id in self._cover_pending:
            return
        try:
            cache_file = _cover_cache_file(work_id)
        except Exception:  # noqa: BLE001
            return
        urls = [] if cache_file.is_file() else _cover_candidates(work)
        if not cache_file.is_file() and not urls:
            return
        self._cover_pending.add(work_id)
        threading.Thread(
            target=self._cover_thread,
            args=(work_id, urls, cache_file),
            daemon=True,
        ).start()

    def _cover_thread(self, work_id: str, urls: list, cache_file: Path):
        with _COVER_SEMAPHORE:
            if urls and not cache_file.is_file():
                _fetch_cover(urls, cache_file)
            pil = _prepare_cover_pil(cache_file) if cache_file.is_file() else None
        self.msg.put(("cover", (work_id, pil)))

    def _show_cover(self, work_id: str):
        label = self._cover_labels.get(work_id)
        image = self._cover_images.get(work_id)
        if label is None or image is None:
            return
        try:
            if label.winfo_exists():
                label.configure(image=image, text="", fg_color="transparent")
        except Exception:  # noqa: BLE001
            pass

    def _switch_view(self, view: str):
        self.view = view
        self.page = 1
        self._refresh_list()

    def _turn_page(self, step: int):
        self.page += step
        self._refresh_list()

    # ---------- 动作 ----------
    def _paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():
            self.url_var.set(_extract_url(text))

    def _load(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.downloading:
            messagebox.showwarning(APP_TITLE, "正在下载，先停下来再加载新的。")
            return
        if self.loading:
            return
        url = _extract_url(self.url_var.get())
        if url:
            self.url_var.set(url)
        if not url:
            messagebox.showwarning(
                APP_TITLE, "先把主播主页链接粘贴进来，再点加载作品。"
            )
            return
        self.loading = True
        self.todo = []
        self.done = []
        self.status = {}
        self.view = "todo"
        self.page = 1
        self._loaded_count = 0
        self._stream_ids = set()
        self.load_button.configure(state="disabled")
        self.download_button.configure(state="disabled")
        self.status_var.set("正在加载作品… 已加载 0 个")
        self._refresh_list()
        self._submit(self._load_works(url))

    async def _load_works(self, url: str):
        try:
            works = await self.backend.load_works(
                url,
                on_progress=lambda loaded, total, page_works: self.msg.put(
                    ("load_progress", (loaded, total, page_works))
                ),
            )
            todo, done = await split_works(works, self.backend.has_id)
            self.msg.put(
                (
                    "loaded",
                    {
                        "todo": todo,
                        "done": done,
                        "name": self.backend.author_name,
                        "uid": self.backend.author_uid,
                        "total": len(works),
                    },
                )
            )
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", str(error)))

    def _download_all(self):
        if self.backend is None or self.downloading or self.loading:
            return
        if not self.todo:
            messagebox.showinfo(APP_TITLE, "未下载这边是空的，没有要下的。")
            return
        self.downloading = True
        self._dl_total = len(self.todo)
        self._dl_ok = 0
        self._dl_fail = 0
        self._counted_ok = set()
        self._counted_fail = set()
        self.download_button.configure(state="disabled")
        self.load_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status_var.set(
            f"正在下载（4 个同时下）：已完成 0 / 共 {self._dl_total} 个…"
        )
        # 照 1003 命令版 4 条同时下，失败自动重试这一条
        self.engine = DownloadEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            on_event=lambda event: self.msg.put(("engine", event)),
        )
        self._submit(self.engine.run(self.todo, self.done))

    def _stop(self):
        if self.engine is not None and self.downloading:
            self.engine.request_stop()
            self.status_var.set("正在停止…")

    # ---------- 设置 ----------
    def _open_settings(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        current = self.backend.read_settings()
        window = ctk.CTkToplevel(self.root)
        window.title("设置")
        window.geometry("720x640")
        window.minsize(640, 500)
        window.configure(fg_color=BG)
        window.transient(self.root)

        header = ctk.CTkFrame(window, fg_color=BG)
        header.pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(header, text="设置", font=(FONT, 18, "bold")).pack(side="left")
        ctk.CTkLabel(
            header, text="全是点开关，不用打命令", font=(FONT, 11), text_color=SUB_TEXT
        ).pack(side="left", padx=(10, 0))

        bottom = ctk.CTkFrame(window, fg_color=BG)
        bottom.pack(side="bottom", fill="x", padx=16, pady=12)

        frame = ctk.CTkScrollableFrame(window, fg_color=BG)
        frame.pack(side="left", fill="both", expand=True, padx=(16, 8), pady=8)

        variables: dict[str, tk.Variable] = {}
        text_widgets: dict[str, ctk.CTkTextbox] = {}
        fields = {key: (label, kind) for key, label, kind in SETTING_FIELDS}

        def add_label(parent, text):
            ctk.CTkLabel(parent, text=text, font=(FONT, 13), anchor="w").pack(
                side="left"
            )

        def add_setting(parent, key):
            label, kind = fields[key]
            if kind == "text":
                row = ctk.CTkFrame(parent, fg_color=CARD)
                row.pack(fill="x", pady=(6, 4))
                add_label(row, "抖音 Cookie（登录用）")
                cookie_row = ctk.CTkFrame(parent, fg_color=CARD)
                cookie_row.pack(fill="x", pady=(0, 6))
                cookie_text = ctk.CTkTextbox(
                    cookie_row, height=84, corner_radius=10, border_width=1,
                    border_color=BORDER, fg_color=ENTRY_BG, font=(FONT, 12),
                )

                def _paste_cookie(widget=cookie_text):
                    try:
                        clip = window.clipboard_get()
                    except tk.TclError:
                        clip = ""
                    if clip.strip():
                        widget.delete("1.0", tk.END)
                        widget.insert("1.0", clip.strip())

                paste_btn = _outline_button(
                    cookie_row, "粘贴", _paste_cookie, width=82
                )
                paste_btn.pack(side="right", padx=(10, 0), anchor="n")
                cookie_text.pack(side="left", fill="x", expand=True)
                cookie_text.insert("1.0", str(current.get(key, "") or ""))
                bind_context_menu(cookie_text._textbox)
                text_widgets[key] = cookie_text
                return

            row = ctk.CTkFrame(parent, fg_color=CARD)
            row.pack(fill="x", pady=5)
            if kind == "bool":
                add_label(row, label.replace("（开/关）", ""))
                var = tk.BooleanVar(value=bool(current.get(key)))
                ctk.CTkSwitch(
                    row, text="", variable=var,
                    progress_color=ACCENT, button_color="#FFFFFF",
                ).pack(side="right")
                variables[key] = var
            elif kind == "int" and key in _INT_SETTING_LABELS:
                add_label(row, _INT_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "")))
                _entry(row, variable=var, width=110).pack(side="right")
                variables[key] = var
            elif kind == "str" and key in _STR_SETTING_LABELS:
                add_label(row, _STR_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "") or ""))
                entry = _entry(row, variable=var, width=280)
                variables[key] = var
                if key == "root":
                    def _pick_root(var=var):
                        chosen = filedialog.askdirectory(
                            parent=window,
                            title="选择下载文件夹",
                            initialdir=var.get().strip() or None,
                        )
                        if chosen:
                            var.set(chosen)

                    _outline_button(row, "选择文件夹", _pick_root).pack(side="right")
                    entry.pack(side="right", padx=(0, 8))
                else:
                    entry.pack(side="right")

        groups = [
            ("常用", ["cookie", "dark_mode", "original_quality", "root",
                      "folder_name", "music", "max_retry", "max_pages"]),
            ("文件夹名字里带什么", ["folder_mode", "folder_show_date",
                      "folder_show_type", "folder_show_title", "folder_show_id",
                      "album_threshold", "live_folder_music", "video_root_mode"]),
            ("文件名里带什么", ["file_show_date", "file_show_type",
                      "file_show_author", "file_show_title", "file_show_id",
                      "desc_length"]),
            ("其他", ["dynamic_cover", "static_cover", "download"]),
        ]
        for title, keys in groups:
            ctk.CTkLabel(frame, text=title, font=(FONT, 14, "bold")).pack(
                anchor="w", pady=(14, 6)
            )
            group_card = ctk.CTkFrame(
                frame, fg_color=CARD, corner_radius=12, border_width=1,
                border_color=BORDER,
            )
            group_card.pack(fill="x")
            group_inner = ctk.CTkFrame(group_card, fg_color=CARD)
            group_inner.pack(fill="x", padx=16, pady=10)
            for key in keys:
                if key in fields and key not in _HIDDEN_SETTING_KEYS:
                    add_setting(group_inner, key)

        def save():
            raw = {key: var.get() for key, var in variables.items()}
            for key, widget in text_widgets.items():
                raw[key] = widget.get("1.0", "end-1c")
            updates = coerce_settings(raw, current)
            self._submit(self._apply_settings(updates))
            window.destroy()
            self.status_var.set("设置已保存，马上生效。")
            if "dark_mode" in updates and bool(updates["dark_mode"]) != self.dark_mode:
                self._apply_theme(bool(updates["dark_mode"]))

        _primary_button(bottom, "保存设置", save, width=120).pack(side="right")
        _outline_button(bottom, "取消", window.destroy).pack(
            side="right", padx=(0, 10)
        )

    async def _apply_settings(self, updates: dict):
        try:
            await self.backend.apply_settings(updates)
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", f"设置保存后生效失败：{error}"))

    def _apply_theme(self, dark: bool):
        ctk.set_appearance_mode("dark" if dark else "light")
        self.dark_mode = dark

    # ---------- 消息处理 ----------
    def _poll(self):
        try:
            for _ in range(50):
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        if self._list_refresh_pending and (
            time.monotonic() - self._last_list_refresh > 0.6
        ):
            self._refresh_list()
        self.root.after(100, self._poll)

    def _schedule_list_refresh(self):
        # 下载中状态变化频繁，整表刷新节流，老电脑不卡；
        # 当前页那一行右边单独更新，不等整表
        if time.monotonic() - self._last_list_refresh > 0.6:
            self._refresh_list()
        else:
            self._list_refresh_pending = True

    def _handle(self, kind: str, payload):
        if kind == "ready":
            self.status_var.set(
                "粘贴主播主页链接，点“加载作品”。" + self._folder_text()
            )
            if self.backend is not None:
                try:
                    settings = self.backend.read_settings()
                except Exception:
                    settings = {}
                if "dark_mode" in settings and bool(
                    settings["dark_mode"]
                ) != self.dark_mode:
                    self._apply_theme(bool(settings["dark_mode"]))
        elif kind == "init_error":
            self.status_var.set(f"打开失败：{payload}")
            messagebox.showerror(APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "cover":
            work_id, pil = payload
            self._cover_pending.discard(work_id)
            if pil is not None:
                self._cover_images[work_id] = ctk.CTkImage(
                    light_image=pil, dark_image=pil, size=(COVER_W, COVER_H)
                )
                self._show_cover(work_id)
        elif kind == "load_progress":
            loaded, total, page_works = payload
            self._loaded_count = max(self._loaded_count, int(loaded or 0))
            # 边加载边显示：这一页作品立刻进列表，不等全部加载完
            for work in page_works or []:
                work_id = str(work.get("id") or "")
                if work_id and work_id not in self._stream_ids:
                    self._stream_ids.add(work_id)
                    self.todo.append(work)
            if self.backend is not None and self.backend.author_name:
                self._update_author(
                    self.backend.author_name, self.backend.author_uid, 0
                )
            if total:
                self.status_var.set(
                    f"正在加载作品… 已加载 {self._loaded_count} / 共 {total} 个"
                )
            else:
                self.status_var.set(
                    f"正在加载作品… 已加载 {self._loaded_count} 个"
                )
            if page_works:
                self._schedule_list_refresh()
            else:
                self._refresh_counts()
        elif kind == "loaded":
            self.loading = False
            self.todo = payload["todo"]
            self.done = payload["done"]
            self.status = {}
            self.page = 1
            self.load_button.configure(state="normal")
            self.download_button.configure(state="normal")
            self._update_author(payload["name"], payload["uid"], payload["total"])
            self._refresh_list()
            self.status_var.set(
                f"加载好了：共 {payload['total']} 个作品，"
                f"未下载 {len(self.todo)} 个，已完成 {len(self.done)} 个。"
                f"点“下载全部作品”开始下。"
            )
        elif kind == "load_error":
            self.loading = False
            self.load_button.configure(state="normal")
            self.download_button.configure(state="normal")
            text = (
                f"没加载完：已加载 {self._loaded_count} 个就停了。"
                f"{_plain_error(payload)}"
                if self._loaded_count
                else f"没成：{_plain_error(payload)}"
            )
            self.status_var.set(text)
            messagebox.showwarning(APP_TITLE, text)
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event: dict):
        if event.get("event") == "status":
            work_id = event["id"]
            status = event["status"]
            self.status[work_id] = status
            if status == STATUS_OK and work_id not in self._counted_ok:
                self._counted_ok.add(work_id)
                self._dl_ok += 1
            elif status == STATUS_FAIL and work_id not in self._counted_fail:
                self._counted_fail.add(work_id)
                self._dl_fail += 1
            right = self._row_right.get(work_id)
            if right is not None:
                try:
                    if right.winfo_exists():
                        self._fill_row_right(right, status)
                except Exception:  # noqa: BLE001
                    pass
            retry = "，有失败的正在重下" if status == "retrying" else ""
            self.status_var.set(
                f"正在下载（4 个同时下）：已完成 {self._dl_ok} / "
                f"共 {self._dl_total} 个"
                + (f"，失败 {self._dl_fail} 个" if self._dl_fail else "")
                + f"{retry}…"
            )
            if status == STATUS_OK:
                self._schedule_list_refresh()
            else:
                self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            self._dl_ok = summary["ok"]
            self._dl_fail = summary["fail"]
            self.downloading = False
            self.engine = None
            self.download_button.configure(state="normal")
            self.load_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            self._refresh_list()
            if summary["stopped"]:
                self.status_var.set(
                    f"已停止。这次下好 {self._dl_ok} 个，失败 {self._dl_fail} 个，"
                    f"还有 {summary['remaining']} 个没下。"
                    f"下次点“下载全部作品”会接着下，下好的自动跳过。"
                )
            else:
                fail_text = (
                    f"，失败 {self._dl_fail} 个（再点一次下载全部作品会再试）"
                    if self._dl_fail
                    else ""
                )
                self.status_var.set(
                    f"全部下完了：这次下好 {self._dl_ok} 个{fail_text}。"
                    + self._folder_text()
                )

    def _on_close(self):
        if self.engine is not None and self.downloading:
            self.engine.request_stop()
        if self.backend is not None:
            future = self._submit(self.backend.close())
            try:
                future.result(timeout=5)
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.root.destroy()


def main():
    _apply_preset()
    root = ctk.CTk()
    GuiApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
