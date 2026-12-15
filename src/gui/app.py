"""dy 下载器 · 主版（软件界面）。

界面控件用 CustomTkinter（别人做好的现代组件库）：圆角按钮、现成开关、
进度条、滚动列表，深/浅外观由组件库自带，按下面的 THEME_PRESET 换样子。
作品是带边框的卡片行，右边圆形状态图标
（✓ 绿=下好了，× 红=失败，↓ 蓝=下载中，… 灰=排队）。
所有输入框都带右键菜单（粘贴/复制/剪切/全选/清空），只用鼠标也能操作。

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Tkinter 本身不碰网络、不碰数据库。
"""

from __future__ import annotations

import asyncio
import queue
import sys
import threading
import time
import tkinter as tk
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.gui.logic import (
    PAGE_SIZE,
    SETTING_FIELDS,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_TEXT,
    DownloadEngine,
    coerce_settings,
    extra_text,
    paginate,
    sort_works,
    split_works,
)

APP_TITLE = "抖音下载器"
FONT = "Microsoft YaHei UI"

# ---------- 界面样式预设（挑样子就改这一个变量） ----------
# 配色由 CustomTkinter 自带主题决定（蓝/深蓝/绿），底色深浅由 appearance 决定；
# 设置里的“深色模式”开关只管 light/dark，配色一直跟着这里选的预设走。
THEME_PRESETS = {
    "A": {"appearance": "light", "color_theme": "blue"},
    "B": {"appearance": "dark", "color_theme": "dark-blue"},
    "C": {"appearance": "light", "color_theme": "green"},
    "D": {"appearance": "dark", "color_theme": "blue"},
}
THEME_PRESET = "A"

# 中性表面色（浅色, 深色）成对写，组件库会按当前外观自动取一个，
# 换深/浅时不用逐个控件改色。主色（按钮蓝/绿等）走组件库主题，不写死。
CARD = ("#FFFFFF", "#242424")  # 内容卡片
CARD_SOFT = ("#F1F5F9", "#2E2E2E")  # 作者条
BORDER = ("#D9DEE6", "#3F3F3F")  # 边框
SUB_TEXT = ("#6B7280", "#9AA3AF")  # 副文字
GREEN = "#16A34A"
RED = "#DC2626"
GRAY = "#9CA3AF"


# ---------- 作品封面 ----------
# 列表左边小块的尺寸，和原来放类型文字的灰块一模一样，位置、行高都不变：
# 先显示灰块占位，封面在后台下好了再把真图换进同一个小块里。
COVER_W, COVER_H = 84, 40
_COVER_SCALE = 2  # 封面按 2 倍像素做再缩回显示，看着更清楚
# 封面最多同时下 3 张：一页 20 张一起下+解码，老电脑会卡
_COVER_SEMAPHORE = threading.Semaphore(3)
_VIDEO_EXTS = (".mp4", ".mov", ".m3u8", ".ts", ".webm", ".flv", ".mkv")


def _cover_candidates(work: dict) -> list[str]:
    """从作品数据里找能当封面的图片地址，按可靠程度排好。

    视频用清洗时带出来的静态封面（static_cover），没有再退动态封面；
    图集没有单独封面，就用图集第一张；实况的第一条可能是视频直链，
    带视频后缀的跳过。都找不到就返回空列表，界面一直用灰块占位。
    """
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
    type_ = str(work.get("type") or "")
    if type_ == "视频":
        _add(work.get("dynamic_cover"))
    downloads = work.get("downloads") or []
    if type_ in ("图集", "实况") and downloads:
        _add(downloads[0])
    return urls


def _covers_dir() -> Path:
    """封面缓存文件夹：程序数据目录 Volume 下面的 cache/covers（和原程序同位置）。"""
    from ..app_paths import app_home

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
                # 缓存只留够列表和预览用的尺寸，原图几千像素存下来
                # 占内存又拖慢下次打开，老电脑吃不消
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
    """把缓存封面裁成列表小图（纯 PIL 活儿，在后台线程里做，不堵界面）。

    做不出来返回 None（继续用灰块）。
    """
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


def _fetch_image_pil(url: str, max_w: int = 720):
    """后台线程里下载一张图并缩小，返回 PIL 图；失败返回 None。"""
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

        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read(12 * 1024 * 1024 + 1)
        if len(data) > 12 * 1024 * 1024:
            return None
        with Image.open(io.BytesIO(data)) as image:
            rgb = image.convert("RGB")
        if rgb.width > max_w:
            rgb = rgb.resize((max_w, max(1, round(rgb.height * max_w / rgb.width))))
        return rgb
    except Exception:  # noqa: BLE001
        return None


def _theme_pair(widget_name: str, key: str):
    """取组件库主题里某个成对颜色（浅色, 深色），原样传给控件让它自适应。"""
    value = ctk.ThemeManager.theme[widget_name][key]
    if isinstance(value, (list, tuple)):
        return (value[0], value[1])
    return value


def _accent_pair():
    return _theme_pair("CTkButton", "fg_color")


def _apply_preset():
    preset = THEME_PRESETS[THEME_PRESET]
    ctk.set_default_color_theme(preset["color_theme"])
    ctk.set_appearance_mode(preset["appearance"])


# 设置页不露面的原始参数（保留原值，界面上不出现）：
# 文件名格式、分隔符、日期格式，以及其余没列进大白话清单的数字/文本项
_HIDDEN_SETTING_KEYS = {
    "name_format",
    "split",
    "date_format",
    "name_length",
    "max_size",
    "timeout",
    "proxy",
}
# 设置页数字项（键 -> 界面上的大白话名字）
_INT_SETTING_LABELS = {
    "desc_length": "标题最多留多少字",
    "album_threshold": "图集几张起单独建文件夹",
    "max_retry": "下载失败重试几次",
    "max_pages": "每次最多加载多少页（0=不限）",
}
# 设置页文本项（键 -> 界面上的大白话名字）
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
        if isinstance(widget, tk.Text):
            widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
        else:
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
    """给输入框绑右键菜单：粘贴 / 复制 / 剪切 / 全选 / 清空。

    widget 传真正的 tk 输入控件（CTk 输入框里面的那层）。返回建好的 Menu。
    """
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
        "font": (FONT, 12, "bold"),
        "height": 36,
        "corner_radius": 8,
    }
    if width:
        kwargs["width"] = width
    return ctk.CTkButton(parent, **kwargs)


def _outline_button(parent, text, command, bold=False, width=None):
    kwargs = {
        "text": text,
        "command": command,
        "font": (FONT, 12, "bold" if bold else "normal"),
        "height": 36,
        "corner_radius": 8,
        "fg_color": "transparent",
        "border_width": 1,
        "border_color": _theme_pair("CTkFrame", "border_color"),
        "text_color": _theme_pair("CTkLabel", "text_color"),
        "hover_color": _theme_pair("CTkFrame", "top_fg_color"),
    }
    if width:
        kwargs["width"] = width
    return ctk.CTkButton(parent, **kwargs)


def _entry(parent, variable=None, width=None):
    """圆角输入框，带右键菜单（菜单绑在里面真正的 tk 输入控件上）。"""
    kwargs = {
        "textvariable": variable,
        "height": 36,
        "corner_radius": 8,
        "font": (FONT, 12),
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
    """分页按钮要显示的页码（None 表示省略号 …），照预览图的样子。"""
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


class GuiApp:
    def __init__(self, root):
        _apply_preset()
        self.root = root
        self.root.title(APP_TITLE)
        # 默认小窗口、屏幕居中打开，不最大化；用户可以自己拉大
        win_w, win_h = 860, 560
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(760, 500)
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
        self.downloading = False
        self.author_name = ""
        # 当前页每行的右边区域（状态变化时只改这一行，不整表重建，
        # 整表重建 20 行控件是老电脑卡死的主因之一）
        self._row_right: dict[str, object] = {}
        self._row_work: dict[str, dict] = {}
        self._last_list_refresh = 0.0
        self._list_refresh_pending = False
        # 封面：当前页每行左边小块的控件、已做好的封面图、正在后台下的作品
        self._cover_labels: dict[str, object] = {}
        self._cover_images: dict[str, object] = {}
        self._cover_pending: set[str] = set()
        self._preview_callbacks: dict[int, object] = {}
        # 加载计数：后端每拉完一页报一次真实个数，总数拿不到就是 None
        self._load_count = 0
        self._load_total = None
        self._loading_bar_determinate = False
        # 深浅先按预设来；后端起来后读到上次存的 dark_mode 再对齐
        self.dark_mode = THEME_PRESETS[THEME_PRESET]["appearance"] == "dark"

        # 后台事件循环线程 + 消息队列
        self.msg: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._loop_main, daemon=True)
        self.loop_thread.start()
        self._submit(self._init_backend())

        self._build_widgets()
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
        except Exception as error:  # noqa: BLE001 - 要把原因告诉用户
            self.msg.put(("init_error", str(error)))

    # ---------- 界面 ----------
    def _build_widgets(self):
        outer = ctk.CTkFrame(self.root, fg_color=_theme_pair("CTk", "fg_color"))
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        card = ctk.CTkFrame(outer, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True)
        inner = ctk.CTkFrame(card, fg_color=CARD)
        inner.pack(fill="both", expand=True, padx=18, pady=14)

        # --- 链接行 ---
        top = ctk.CTkFrame(inner, fg_color=CARD)
        top.pack(fill="x")
        ctk.CTkLabel(top, text="主播主页链接", font=(FONT, 13, "bold")).pack(side="left")
        self.url_var = tk.StringVar()
        self.url_entry = _entry(top, variable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=10)
        _outline_button(top, "粘贴", self._paste).pack(side="left")
        self.load_button = _primary_button(top, "加载作品", self._load)
        self.load_button.pack(side="left", padx=(10, 0))
        _outline_button(top, "设置", self._open_settings).pack(side="left", padx=(10, 0))

        # --- 作者信息条 ---
        author = ctk.CTkFrame(inner, fg_color=CARD_SOFT, corner_radius=8)
        author.pack(fill="x", pady=(12, 0))
        self.avatar_label = ctk.CTkLabel(
            author,
            text="主",
            width=44,
            height=44,
            corner_radius=22,
            fg_color=_accent_pair(),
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
        self.folder_label = ctk.CTkLabel(
            author,
            text="下载文件夹：默认",
            font=(FONT, 11),
            text_color=SUB_TEXT,
            fg_color=CARD,
            corner_radius=6,
        )
        self.folder_label.pack(side="right", padx=12)

        # --- 列表切换 + 下载按钮 ---
        bar = ctk.CTkFrame(inner, fg_color=CARD)
        bar.pack(fill="x", pady=(12, 0))
        self.todo_button = ctk.CTkButton(
            bar,
            text="未下载 (0)",
            command=lambda: self._switch_view("todo"),
            font=(FONT, 12, "bold"),
            height=36,
            corner_radius=8,
            width=120,
        )
        self.todo_button.pack(side="left")
        self.done_button = ctk.CTkButton(
            bar,
            text="已完成 (0)",
            command=lambda: self._switch_view("done"),
            font=(FONT, 12),
            height=36,
            corner_radius=8,
            width=120,
        )
        self.done_button.pack(side="left", padx=(10, 0))
        self.download_button = _primary_button(bar, "下载全部作品", self._download_all, width=170)
        self.download_button.pack(side="right")
        self.stop_button = _outline_button(bar, "停止下载", self._stop)
        self.stop_button.pack(side="right", padx=(0, 10))
        self.stop_button.configure(state="disabled")
        self._style_tabs()

        # --- 加载中提示（平时藏着，点“加载作品”时才出现） ---
        self.loading_frame = ctk.CTkFrame(inner, fg_color=CARD)
        self.loading_label = ctk.CTkLabel(
            self.loading_frame,
            text="正在加载作品…",
            font=(FONT, 12),
            text_color=SUB_TEXT,
        )
        self.loading_label.pack(side="left")
        self.loading_bar = ctk.CTkProgressBar(
            self.loading_frame, mode="indeterminate", width=280, height=12
        )
        self.loading_bar.pack(side="left", padx=(10, 0))

        # --- 作品列表（卡片行，组件自带滚轮滚动） ---
        self.list_frame = ctk.CTkScrollableFrame(inner, fg_color=CARD)
        self.list_frame.pack(fill="both", expand=True, pady=(10, 0))

        # --- 底部分页 ---
        ctk.CTkFrame(inner, fg_color=BORDER, height=1).pack(fill="x", pady=(10, 0))
        pager = ctk.CTkFrame(inner, fg_color=CARD)
        pager.pack(fill="x", pady=(8, 0))
        ctk.CTkLabel(
            pager, text=f"每页 {PAGE_SIZE} 个 · 从最新到最旧", font=(FONT, 11), text_color=SUB_TEXT
        ).pack(side="left")
        self.page_var = tk.StringVar(value="第 1 页 / 共 1 页")
        ctk.CTkLabel(pager, textvariable=self.page_var, font=(FONT, 11), text_color=SUB_TEXT).pack(
            side="right"
        )
        self.pager_mid = ctk.CTkFrame(pager, fg_color=CARD)
        self.pager_mid.pack(side="left", fill="x", expand=True)

        # --- 最下面状态行 ---
        self.status_var = tk.StringVar(value="正在打开…")
        ctk.CTkLabel(
            inner, textvariable=self.status_var, font=(FONT, 11), text_color=SUB_TEXT, anchor="w"
        ).pack(fill="x", pady=(6, 0))

    # ---------- 加载中提示 ----------
    def _loading_text(self) -> str:
        if self._load_total:
            return (
                f"正在加载作品… 已加载 {self._load_count} / "
                f"共 {self._load_total} 个"
            )
        return f"正在加载作品… 已加载 {self._load_count} 个"

    def _show_loading(self, show: bool):
        if show:
            # CTkScrollableFrame 真正被 pack 的是它的外层框，before 要指它
            self.loading_frame.pack(
                fill="x", pady=(10, 0), before=self.list_frame._parent_frame
            )
            self.loading_label.configure(text=self._loading_text())
            if self._load_total:
                self.loading_bar.stop()
                self.loading_bar.configure(mode="determinate")
                self.loading_bar.set(
                    min(self._load_count / self._load_total, 1.0)
                )
                self._loading_bar_determinate = True
            else:
                if self._loading_bar_determinate:
                    self.loading_bar.configure(mode="indeterminate")
                    self._loading_bar_determinate = False
                self.loading_bar.start()
        else:
            self.loading_bar.stop()
            self.loading_frame.pack_forget()

    def _draw_avatar(self, first_char: str):
        self.avatar_label.configure(text=first_char or "主")

    def _style_tabs(self):
        for button, active in (
            (self.todo_button, self.view == "todo"),
            (self.done_button, self.view == "done"),
        ):
            if active:
                button.configure(
                    fg_color=_accent_pair(),
                    hover_color=_theme_pair("CTkButton", "hover_color"),
                    text_color=_theme_pair("CTkButton", "text_color"),
                    border_width=0,
                    font=(FONT, 12, "bold"),
                )
            else:
                button.configure(
                    fg_color="transparent",
                    hover_color=_theme_pair("CTkFrame", "top_fg_color"),
                    text_color=_theme_pair("CTkLabel", "text_color"),
                    border_width=1,
                    border_color=_theme_pair("CTkFrame", "border_color"),
                    font=(FONT, 12),
                )

    def _folder_text(self) -> str:
        root = ""
        folder = ""
        if self.backend is not None:
            try:
                settings = self.backend.read_settings()
                root = str(settings.get("root") or "")
                folder = str(settings.get("folder_name") or "")
            except Exception:
                pass
        if root and folder:
            return f"下载文件夹：{root}\\{folder}"
        if root:
            return f"下载文件夹：{root}"
        if folder:
            return f"下载文件夹：抖音下载器\\Volume\\{folder}"
        return "下载文件夹：默认"

    def _update_author(self, name: str, uid: str, total: int):
        self.author_name = name or ""
        self.author_name_label.configure(text=name or "（没拿到昵称）")
        sub = f"作品共 {total} 个"
        if uid:
            sub = f"抖音号：{uid}    " + sub
        sub += f"    未下载 {len(self.todo)} 个 · 已完成 {len(self.done)} 个"
        self.author_sub_label.configure(text=sub)
        self._draw_avatar((name or "主")[:1])
        self.folder_label.configure(text=_short(self._folder_text(), 44))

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
        self._row_work = {}
        for child in self.list_frame.winfo_children():
            child.destroy()
        try:
            self.list_frame._parent_canvas.yview_moveto(0)
        except Exception:
            pass
        if not works:
            empty_text = (
                "这边还没有作品。\n粘贴主播主页链接，点“加载作品”，没下过的作品会出现在这里。"
                if self.view == "todo"
                else "还没有下好的作品。\n下完一个，就会自动挪到这边。"
            )
            ctk.CTkLabel(
                self.list_frame,
                text=empty_text,
                font=(FONT, 13),
                text_color=SUB_TEXT,
                justify="center",
            ).pack(pady=110)
            return
        for work in works:
            work_id = str(work.get("id") or "")
            status = STATUS_OK if self.view == "done" else self.status.get(work_id, "wait")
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
                ctk.CTkLabel(center, text="…", font=(FONT, 12), text_color=SUB_TEXT, width=20).pack(
                    side="left", padx=4
                )
            elif num == self.page:
                btn = _primary_button(center, str(num), lambda: None, width=38)
                btn.configure(height=32)
                btn.pack(side="left", padx=(6, 0))
            else:
                btn = _outline_button(center, str(num), lambda n=num: self._goto_page(n), width=38)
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
        row = ctk.CTkFrame(
            self.list_frame, fg_color=CARD, corner_radius=8, border_width=1, border_color=BORDER
        )
        row.pack(fill="x", pady=(0, 6))
        # 内容统一放进内层并留 2px 边距：CTk 的边框画在外层画布上，
        # 子控件贴边会把边框线盖住，留边后整圈边框才完整
        row = ctk.CTkFrame(row, fg_color=CARD)
        row.pack(fill="both", expand=True, padx=2, pady=2)

        type_ = str(work.get("type") or "")
        # 左边小块：先放原来的灰块（只写类型文字，不放三角形那种像播放键的
        # 符号；类型拿不到就空着），封面图在后台下好了再换成真图
        cover_label = ctk.CTkLabel(
            row,
            text=type_,
            font=(FONT, 12, "bold"),
            text_color=_accent_pair(),
            fg_color=_theme_pair("CTkSegmentedButton", "unselected_color"),
            corner_radius=6,
            width=COVER_W,
            height=COVER_H,
        )
        cover_label.pack(side="left", padx=(10, 12), pady=7)
        cover_label.bind(
            "<Button-1>", lambda _e, w=work: self._open_preview(w)
        )
        work_id = str(work.get("id") or "")
        if work_id:
            self._cover_labels[work_id] = cover_label
            self._request_cover(work)

        middle = ctk.CTkFrame(row, fg_color=CARD)
        middle.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            middle,
            text=_short(work.get("desc") or "（无标题）"),
            font=(FONT, 12),
            anchor="w",
        ).pack(fill="x")
        sub = str(work.get("create_time") or "")
        extra = extra_text(work)
        if type_:
            sub += f"    {type_}"
        if extra:
            sub += f"    {extra}"
        ctk.CTkLabel(middle, text=sub, font=(FONT, 11), text_color=SUB_TEXT, anchor="w").pack(
            fill="x"
        )

        right = ctk.CTkFrame(row, fg_color=CARD)
        right.pack(side="right", padx=(8, 12))
        if work_id:
            self._row_right[work_id] = right
            self._row_work[work_id] = work
        self._fill_row_right(right, work, status)

    def _fill_row_right(self, right, work: dict, status: str):
        """一行右边：状态文字 + 预览 + 下载（已下载的只有预览）。

        以前右边是个没用的“…”圆圈，现在换成能点的明确按钮。
        """
        for child in right.winfo_children():
            child.destroy()
        self._make_status_text(right, status)
        preview_btn = _outline_button(
            right, "预览", lambda w=work: self._open_preview(w), width=64
        )
        preview_btn.configure(height=32)
        preview_btn.pack(side="left", padx=(0, 8))
        if status == STATUS_OK:
            self._status_circle(right, "ok")
        elif status in ("downloading", "retrying"):
            btn = _primary_button(right, "下载中…", lambda: None, width=84)
            btn.configure(height=32, state="disabled")
            btn.pack(side="left")
        else:
            label = "重新下载" if status == STATUS_FAIL else "下载"
            btn = _primary_button(
                right, label, lambda w=work: self._download_one(w), width=84
            )
            btn.configure(height=32)
            btn.pack(side="left")

    # ---------- 封面 ----------
    def _request_cover(self, work: dict):
        """给一行的左边小块安排封面：后台限流下载+裁图，界面只贴图。

        以前一页 20 张封面同时下、还在界面线程里解码裁图，
        老电脑上翻页和下载时都卡。现在最多同时 3 张，裁图也在后台。
        """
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
        except Exception:  # noqa: BLE001 - 行已经翻页销毁就算了
            pass

    def _make_status_text(self, parent, status: str):
        """行右边的一小段状态文字（按钮在 _fill_row_right 里加）。"""
        text, color = {
            STATUS_OK: ("已下载", SUB_TEXT),
            "retrying": ("失败了，正在重下…", RED),
            STATUS_FAIL: ("下载失败", RED),
            "downloading": ("正在下载…", SUB_TEXT),
            "stopped": ("已停止", SUB_TEXT),
        }.get(status, ("", SUB_TEXT))
        if text:
            ctk.CTkLabel(parent, text=text, font=(FONT, 11), text_color=color).pack(
                side="left", padx=(0, 10)
            )

    @staticmethod
    def _status_circle(parent, kind: str):
        if kind == "ok":
            circle = ctk.CTkLabel(
                parent, text="✓", width=34, height=34, corner_radius=17,
                fg_color=GREEN, text_color="#FFFFFF", font=(FONT, 15, "bold"),
            )
        elif kind == "fail":
            circle = ctk.CTkLabel(
                parent, text="×", width=34, height=34, corner_radius=17,
                fg_color=RED, text_color="#FFFFFF", font=(FONT, 16, "bold"),
            )
        elif kind == "downloading":
            circle = ctk.CTkLabel(
                parent, text="↓", width=34, height=34, corner_radius=17,
                fg_color=CARD, border_width=2, border_color=_accent_pair(),
                text_color=_accent_pair(), font=(FONT, 15, "bold"),
            )
        elif kind == "stopped":
            circle = ctk.CTkLabel(
                parent, text="■", width=34, height=34, corner_radius=17,
                fg_color=CARD, border_width=2, border_color=GRAY,
                text_color=GRAY, font=(FONT, 9),
            )
        else:
            circle = ctk.CTkLabel(
                parent, text="…", width=34, height=34, corner_radius=17,
                fg_color=CARD, border_width=2, border_color=GRAY,
                text_color=GRAY, font=(FONT, 14, "bold"),
            )
        circle.pack(side="left")
        return circle

    def _switch_view(self, view: str):
        self.view = view
        self.page = 1
        self._refresh_list()

    def _turn_page(self, step: int):
        self.page += step
        self._refresh_list()

    # ---------- 动作 ----------
    def _paste(self):
        # 直接用 Tk 自带剪贴板，不再带 pyperclip 这个库
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():
            self.url_var.set(text.strip())

    def _load(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.downloading:
            messagebox.showwarning(APP_TITLE, "正在下载，先停下来再加载新的。")
            return
        url = self.url_var.get().strip()
        self.load_button.configure(state="disabled")
        self._load_count = 0
        self._load_total = None
        self.status_var.set("正在加载作品… 已加载 0 个")
        self._show_loading(True)
        self._submit(self._load_works(url))

    async def _load_works(self, url: str):
        try:
            works = await self.backend.load_works(
                url,
                on_progress=lambda loaded, total: self.msg.put(
                    ("load_progress", (loaded, total))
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

    def _start_engine(self, works: list[dict], single: bool):
        """开一轮下载（全部或单独一条），都在后台事件循环线程里跑。

        界面线程不碰下载；进度靠队列回主线程，且只改对应那一行。
        一次只跑一轮，老电脑不并发抢资源。
        """
        self.downloading = True
        self.download_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.engine = DownloadEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            on_event=lambda event: self.msg.put(("engine", event)),
        )
        if single:
            work = works[0]
            self.status_var.set("正在下载这一条…")

            async def _run_single():
                # 临时列表装这一条：下好引擎会把它挪进 done，
                # 界面收到 finished 后再把它从未下载列表里拿掉
                await self.engine.run([work], self.done)

            self._submit(_run_single())
        else:
            self.status_var.set("开始下载全部作品…")
            # todo/done 就是界面这两个列表本身，下完会就地挪动
            self._submit(self.engine.run(self.todo, self.done))

    def _download_all(self):
        if self.backend is None or self.downloading:
            return
        if not self.todo:
            messagebox.showinfo(APP_TITLE, "未下载这边是空的，没有要下的。")
            return
        self._start_engine(list(self.todo), single=False)

    def _download_one(self, work: dict):
        """单独下载这一条。"""
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.downloading:
            messagebox.showwarning(
                APP_TITLE, "正在下载，等这一轮下完或先点停止下载。"
            )
            return
        self._start_engine([work], single=True)

    def _stop(self):
        if self.engine is not None:
            self.engine.request_stop()
            self.status_var.set("正在停止…")

    # ---------- 内容预览 ----------
    def _open_preview(self, work: dict):
        """预览窗口：大图+信息，图集能翻看，视频点播放用浏览器打开直链。

        不在软件里内嵌播放器：Tkinter 内嵌视频要带一整套解码库，
        老电脑又卡又容易崩。用浏览器播直链最稳，预览本身不堵界面
        （图片都在后台线程下载，好了再贴上来）。
        """
        type_ = str(work.get("type") or "")
        # 注意：视频的 downloads 是单个直链字符串，图集/实况才是列表。
        # 以前直接遍历字符串，把直链拆成一个个字符，播放地址就没了。
        raw_downloads = work.get("downloads") or []
        if isinstance(raw_downloads, str):
            raw_downloads = [raw_downloads]
        downloads = [
            str(u) for u in raw_downloads
            if str(u).startswith(("http://", "https://", "file://"))
        ]
        is_video = type_ == "视频"
        image_urls = [
            u for u in downloads
            if not u.split("?", 1)[0].lower().endswith(_VIDEO_EXTS)
            and "mime_type=video" not in u
        ]
        if type_ in ("图集", "实况") and image_urls:
            pictures = image_urls
        elif is_video:
            # 视频只显示一张封面，不走图集的上一张/下一张
            pictures = _cover_candidates(work)[:1]
        else:
            pictures = _cover_candidates(work)
        video_url = ""
        if is_video:
            # 直链优先（浏览器直接播动起来的视频）；直链没有就退回
            # 抖音作品页，保证视频类型一定有播放入口
            video_url = downloads[0] if downloads else ""
            if not video_url:
                video_url = str(work.get("share_url") or "")
            if not video_url and work.get("id"):
                video_url = f"https://www.douyin.com/video/{work['id']}"

        window = ctk.CTkToplevel(self.root)
        window.title("预览")
        window.geometry("640x560")
        window.minsize(520, 440)
        window.transient(self.root)
        token = id(window)
        state = {"index": 0, "image": None}

        image_label = ctk.CTkLabel(
            window, text="正在打开图片…", font=(FONT, 13), text_color=SUB_TEXT,
            width=580, height=320, corner_radius=8,
            fg_color=_theme_pair("CTkFrame", "top_fg_color"),
        )
        image_label.pack(fill="both", expand=True, padx=16, pady=(14, 8))

        ctk.CTkLabel(
            window, text=_short(work.get("desc") or "（无标题）", 80),
            font=(FONT, 13, "bold"), anchor="w", wraplength=600,
            justify="left",
        ).pack(fill="x", padx=16)
        info = str(work.get("create_time") or "")
        if type_:
            info += f"    {type_}"
        extra = extra_text(work)
        if extra:
            info += f"    {extra}"
        if work.get("nickname"):
            info += f"    {work['nickname']}"
        ctk.CTkLabel(
            window, text=info, font=(FONT, 11), text_color=SUB_TEXT, anchor="w",
        ).pack(fill="x", padx=16, pady=(2, 0))

        bar = ctk.CTkFrame(window, fg_color=_theme_pair("CTk", "fg_color"))
        bar.pack(fill="x", padx=16, pady=12)
        count_label = ctk.CTkLabel(
            bar, text="", font=(FONT, 11), text_color=SUB_TEXT
        )

        def show_picture():
            if not pictures:
                image_label.configure(text="这个作品没有能预览的图片")
                count_label.configure(text="")
                return
            index = state["index"] % len(pictures)
            state["index"] = index
            count_label.configure(
                text=f"第 {index + 1} 张 / 共 {len(pictures)} 张"
                if len(pictures) > 1 else ""
            )
            image_label.configure(text="正在打开图片…", image=None)
            url = pictures[index]

            def _done(pil, _index=index):
                if state["index"] != _index:
                    return  # 已经翻到别的图了，这张作废
                if pil is None:
                    image_label.configure(text="图片没打开出来，检查一下网络")
                    return
                # 按窗口大小等比缩放显示
                pil = pil.copy()
                pil.thumbnail((580, 320))
                image = ctk.CTkImage(
                    light_image=pil, dark_image=pil, size=pil.size
                )
                state["image"] = image
                image_label.configure(image=image, text="")

            self._preview_callbacks[token] = _done
            threading.Thread(
                target=lambda: self.msg.put(
                    ("preview_image", (token, _fetch_image_pil(url)))
                ),
                daemon=True,
            ).start()

        if type_ in ("图集", "实况") and len(pictures) > 1:
            prev_btn = _outline_button(
                bar, "上一张",
                lambda: (state.update(index=state["index"] - 1), show_picture()),
                width=84,
            )
            prev_btn.pack(side="left")
            next_btn = _outline_button(
                bar, "下一张",
                lambda: (state.update(index=state["index"] + 1), show_picture()),
                width=84,
            )
            next_btn.pack(side="left", padx=(8, 0))
            count_label.pack(side="left", padx=(12, 0))

        _outline_button(bar, "关闭", window.destroy, width=84).pack(side="right")
        work_id = str(work.get("id") or "")
        if self.status.get(work_id) != STATUS_OK and work not in self.done:
            dl_btn = _primary_button(
                bar, "下载这条",
                lambda w=work: self._download_one(w), width=110,
            )
            dl_btn.pack(side="right", padx=(0, 8))
        if is_video and video_url:
            # 视频预览的大播放按钮：点开用浏览器真播放，不是只看封面。
            # 不内嵌播放器：Tkinter 内嵌要带整套解码库，老电脑又卡又崩。
            play_btn = _primary_button(
                bar, "▶ 播放视频",
                lambda u=video_url: webbrowser.open(u), width=150,
            )
            play_btn.pack(side="left")
            image_label.bind(
                "<Button-1>", lambda _e, u=video_url: webbrowser.open(u)
            )

        def _on_preview_close():
            self._preview_callbacks.pop(token, None)
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", _on_preview_close)
        show_picture()

    # ---------- 设置 ----------
    def _open_settings(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        current = self.backend.read_settings()
        window = ctk.CTkToplevel(self.root)
        window.title("设置")
        window.geometry("700x620")
        window.minsize(620, 480)
        window.transient(self.root)

        header = ctk.CTkFrame(window, fg_color=_theme_pair("CTk", "fg_color"))
        header.pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(header, text="设置", font=(FONT, 15, "bold")).pack(side="left")
        ctk.CTkLabel(
            header, text="全是点开关，不用打命令", font=(FONT, 11), text_color=SUB_TEXT
        ).pack(side="left", padx=(10, 0))

        bottom = ctk.CTkFrame(window, fg_color=_theme_pair("CTk", "fg_color"))
        bottom.pack(side="bottom", fill="x", padx=16, pady=12)

        frame = ctk.CTkScrollableFrame(window, fg_color=_theme_pair("CTk", "fg_color"))
        frame.pack(side="left", fill="both", expand=True, padx=(16, 0), pady=8)

        variables: dict[str, tk.Variable] = {}
        text_widgets: dict[str, ctk.CTkTextbox] = {}

        def add_label(parent, text):
            ctk.CTkLabel(parent, text=text, font=(FONT, 12), anchor="w").pack(side="left")

        for key, label, kind in SETTING_FIELDS:
            if key in _HIDDEN_SETTING_KEYS:
                continue  # 原始格式参数不露面，原值留着不动
            if kind == "text":
                # Cookie：大框 + 粘贴按钮
                row = ctk.CTkFrame(frame, fg_color=_theme_pair("CTk", "fg_color"))
                row.pack(fill="x", pady=(10, 4))
                add_label(row, "抖音 Cookie（登录用）")
                cookie_row = ctk.CTkFrame(frame, fg_color=_theme_pair("CTk", "fg_color"))
                cookie_row.pack(fill="x", pady=(0, 6))

                def _paste_cookie(widget=None):
                    try:
                        clip = window.clipboard_get()
                    except tk.TclError:
                        clip = ""
                    if clip.strip() and widget is not None:
                        widget.delete("1.0", tk.END)
                        widget.insert("1.0", clip.strip())

                paste_btn = _outline_button(cookie_row, "粘贴", lambda: _paste_cookie(cookie_text))
                paste_btn.pack(side="right", padx=(10, 0), anchor="n")
                cookie_text = ctk.CTkTextbox(cookie_row, height=96, corner_radius=8, font=(FONT, 12))
                cookie_text.pack(side="left", fill="x", expand=True)
                cookie_text.insert("1.0", str(current.get(key, "") or ""))
                bind_context_menu(cookie_text._textbox)
                text_widgets[key] = cookie_text
                continue

            row = ctk.CTkFrame(frame, fg_color=_theme_pair("CTk", "fg_color"))
            row.pack(fill="x", pady=4)
            if kind == "bool":
                clean_label = label.replace("（开/关）", "")
                add_label(row, clean_label)
                var = tk.BooleanVar(value=bool(current.get(key)))
                ctk.CTkSwitch(row, text="", variable=var).pack(side="right")
                variables[key] = var
            elif kind == "int" and key in _INT_SETTING_LABELS:
                add_label(row, _INT_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "")))
                entry = _entry(row, variable=var, width=110)
                entry.pack(side="right")
                variables[key] = var
            elif kind == "str" and key in _STR_SETTING_LABELS:
                add_label(row, _STR_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "") or ""))
                entry = _entry(row, variable=var, width=280)
                variables[key] = var
                if key == "root":
                    # 下载目录：加个点选按钮，选完填进旁边的框，保存后写回 root。
                    # 按钮先 pack 占位，保证一定显示出来；输入框后 pack，用剩余宽度。
                    def _pick_root(var=var):
                        start = var.get().strip()
                        chosen = filedialog.askdirectory(
                            parent=window,
                            title="选择下载文件夹",
                            initialdir=start or None,
                        )
                        if chosen:
                            var.set(chosen)

                    _outline_button(row, "选择文件夹", _pick_root).pack(side="right")
                    entry.pack(side="right", padx=(0, 8))
                else:
                    entry.pack(side="right")
            # 其余没列进大白话清单的项不在界面出现，原值保留不动

        def save():
            raw = {key: var.get() for key, var in variables.items()}
            for key, widget in text_widgets.items():
                raw[key] = widget.get("1.0", "end-1c")
            updates = coerce_settings(raw, current)
            self._submit(self._apply_settings(updates))
            window.destroy()
            self.status_var.set("设置已保存，马上生效。")
            self.folder_label.configure(text=_short(self._folder_text(), 44))
            # 深色模式开关变了就当场换外观（值已经跟着设置一起存好了）
            if "dark_mode" in updates and bool(updates["dark_mode"]) != self.dark_mode:
                self._apply_theme(bool(updates["dark_mode"]))

        _primary_button(bottom, "保存设置", save, width=120).pack(side="right")
        _outline_button(bottom, "取消", window.destroy).pack(side="right", padx=(0, 10))

    async def _apply_settings(self, updates: dict):
        try:
            await self.backend.apply_settings(updates)
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", f"设置保存后生效失败：{error}"))

    # ---------- 深色模式 ----------
    def _apply_theme(self, dark: bool):
        """换外观深浅：组件库的控件会自己跟着变色，配色仍走 THEME_PRESET。"""
        ctk.set_appearance_mode("dark" if dark else "light")
        self.dark_mode = dark

    # ---------- 消息处理 ----------
    def _poll(self):
        # 每 200ms 收一轮消息，一轮最多处理 30 条：
        # 以前 100ms 一轮还整表重建列表，老电脑界面直接未响应。
        # 现在下载状态只改对应那一行，整表刷新节流到最多 2 秒一次。
        try:
            for _ in range(30):
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        if self._list_refresh_pending and (
            time.monotonic() - self._last_list_refresh >= 2.0
        ):
            self._refresh_list()
        self.root.after(200, self._poll)

    def _handle(self, kind: str, payload):
        if kind == "ready":
            self.status_var.set("打开好了，粘贴主播主页链接，点加载作品。")
            self.folder_label.configure(text=_short(self._folder_text(), 44))
            # 上次存的深色模式选择，开机就恢复；没存过就按预设的深浅来
            if self.backend is not None:
                try:
                    settings = self.backend.read_settings()
                except Exception:
                    settings = {}
                if "dark_mode" in settings and bool(settings["dark_mode"]) != self.dark_mode:
                    self._apply_theme(bool(settings["dark_mode"]))
            self._refresh_list()
        elif kind == "init_error":
            self.status_var.set(f"打开失败：{payload}")
            messagebox.showerror(APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "load_progress":
            loaded, total = payload
            # 只往前走不倒退；总数以账号信息为准，加载数超过总数时
            # 就不再显示总数（免得出现 60/53 这种假象）
            self._load_count = max(self._load_count, int(loaded or 0))
            if total:
                self._load_total = int(total)
            if self._load_total and self._load_count > self._load_total:
                self._load_total = None
            text = self._loading_text()
            self.loading_label.configure(text=text)
            self.status_var.set(text)
            if self._load_total:
                if not self._loading_bar_determinate:
                    self.loading_bar.stop()
                    self.loading_bar.configure(mode="determinate")
                    self._loading_bar_determinate = True
                self.loading_bar.set(
                    min(self._load_count / self._load_total, 1.0)
                )
        elif kind == "loaded":
            self._show_loading(False)
            self.todo = payload["todo"]
            self.done = payload["done"]
            self.status = {}
            self.view = "todo"
            self.page = 1
            self._update_author(payload["name"], payload["uid"], payload["total"])
            self.load_button.configure(state="normal")
            self.status_var.set(
                f"加载好了：共 {payload['total']} 个，"
                f"未下载 {len(payload['todo'])} 个，"
                f"已完成 {len(payload['done'])} 个。"
                "已下载的已经自动放到已完成那边。"
            )
            self._refresh_list()
        elif kind == "load_error":
            self._show_loading(False)
            self.load_button.configure(state="normal")
            if self._load_count:
                text = (
                    f"没加载完：已加载 {self._load_count} 个就停了。{payload}"
                )
            else:
                text = f"没成：{payload}"
            self.status_var.set(text)
            messagebox.showwarning(APP_TITLE, text)
        elif kind == "cover":
            work_id, pil = payload
            self._cover_pending.discard(work_id)
            if pil is not None and work_id not in self._cover_images:
                self._cover_images[work_id] = ctk.CTkImage(
                    light_image=pil, dark_image=pil, size=(COVER_W, COVER_H)
                )
            self._show_cover(work_id)
        elif kind == "preview_image":
            token, pil = payload
            callback = self._preview_callbacks.get(token)
            if callback is not None:
                try:
                    callback(pil)
                except Exception:  # noqa: BLE001 - 预览窗已关就算了
                    pass
        elif kind == "engine":
            self._handle_engine(payload)

    def _update_row_status(self, work_id: str):
        """只重画某一行右边（状态文字+按钮），不整表重建。"""
        right = self._row_right.get(work_id)
        work = self._row_work.get(work_id)
        if right is None or work is None:
            return
        try:
            if right.winfo_exists():
                self._fill_row_right(
                    right, work, self.status.get(work_id, "wait")
                )
        except Exception:  # noqa: BLE001
            pass

    def _handle_engine(self, event: dict):
        if event.get("event") == "status":
            work_id = event["id"]
            self.status[work_id] = event["status"]
            self.status_var.set(
                f"下载中… 已完成 {len(self.done)} 个 · 未下载 {len(self.todo)} 个"
            )
            self._refresh_counts()
            self._update_row_status(work_id)
            if event["status"] == STATUS_OK and self.view == "todo":
                # 下好的要从未下载列表挪走：整表刷新节流，
                # 连续下完很多条时最多 2 秒刷一次，不堵界面
                self._list_refresh_pending = True
        elif event.get("event") == "finished":
            summary = event["summary"]
            self.downloading = False
            self.download_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            # 单独下载下好的：从未下载列表里拿掉（下载全部时引擎已就地挪好）
            done_ids = {str(w.get("id") or "") for w in self.done}
            self.todo = [
                w for w in self.todo
                if str(w.get("id") or "") not in done_ids
            ]
            if summary["stopped"]:
                text = (
                    f"已停止。下好的 {summary['ok']} 个在已完成那边，"
                    f"没下完的还留在这边。"
                )
            elif summary["ok"] + summary["fail"] == 1:
                text = (
                    "这一条下好了，已挪到已完成那边。"
                    if summary["ok"]
                    else "这一条没下下来，留在未下载这边，可以再点下载。"
                )
            else:
                text = (
                    f"下完了：成功 {summary['ok']} 个，"
                    f"失败 {summary['fail']} 个（失败的还留在这边，下次再下）。"
                )
            self.status_var.set(text)
            self._refresh_list()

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
