"""抖音下载器 · 懒人直接下载版。

粘贴主播主页链接，点「开始下载」，剩下全自动：
自动找全部作品（真进度填满）→ 自动跳过已下载的 → 4 条同时下载，
界面只显示真实进度。没有作品列表、没有预览、没有分页。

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
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.gui.logic import (
    SETTING_FIELDS,
    STATUS_FAIL,
    STATUS_OK,
    DownloadEngine,
    coerce_settings,
    split_works,
)

APP_TITLE = "抖音下载器"
FONT = "Microsoft YaHei UI"

# 界面样式预设：蓝白（深色模式开关只管深/浅，配色一直走 blue）
THEME_PRESETS = {
    "A": {"appearance": "light", "color_theme": "blue"},
    "B": {"appearance": "dark", "color_theme": "dark-blue"},
    "C": {"appearance": "light", "color_theme": "green"},
    "D": {"appearance": "dark", "color_theme": "blue"},
}
THEME_PRESET = "A"

# 配色：浅色白卡片配浅灰底，深色深灰卡片配更深的底，
# 主按钮一直是同一个蓝，深/浅两套都协调。
BG = ("#F1F3F4", "#202124")
CARD = ("#FFFFFF", "#292A2D")
STATUS_BG = ("#F8F9FA", "#242528")
BORDER = ("#DADCE0", "#3C4043")
SUB_TEXT = ("#5F6368", "#9AA0A6")
ACCENT = ("#1A73E8", "#8AB4F8")
ACCENT_HOVER = ("#1765CC", "#AECBFA")
ENTRY_BG = ("#FFFFFF", "#242528")


def _theme_pair(widget_name: str, key: str):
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
        "font": (FONT, 13, "bold"),
        "height": 40,
        "corner_radius": 10,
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
        "height": 40,
        "corner_radius": 10,
        "fg_color": CARD,
        "border_width": 1,
        "border_color": BORDER,
        "text_color": _theme_pair("CTkLabel", "text_color"),
        "hover_color": STATUS_BG,
    }
    if width:
        kwargs["width"] = width
    return ctk.CTkButton(parent, **kwargs)


def _entry(parent, variable=None, width=None):
    """圆角输入框，带右键菜单（菜单绑在里面真正的 tk 输入控件上）。"""
    kwargs = {
        "textvariable": variable,
        "height": 40,
        "corner_radius": 10,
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


def _short(text: str, limit: int = 60) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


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
        return "网络没连上或者太慢，检查一下网络，再点一次开始下载。"
    return _short(text, 120)


class GuiApp:
    def __init__(self, root):
        _apply_preset()
        self.root = root
        self.root.title(APP_TITLE)
        # 内容少，窗口就小：700x520 居中打开，不最大化，可自己拉大
        win_w, win_h = 680, 545
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(600, 505)
        self.root.configure(fg_color=BG)
        self.root.update_idletasks()
        pos_x = max((self.root.winfo_screenwidth() - win_w) // 2, 0)
        pos_y = max((self.root.winfo_screenheight() - win_h) // 2, 0)
        self.root.geometry(f"+{pos_x}+{pos_y}")

        self.backend = None
        self.engine: DownloadEngine | None = None
        self.busy = False  # 加载中或下载中
        self._load_future = None
        self._stop_loading = False
        # 真实计数（全部来自后端回调和下载引擎事件，不编）
        self._found = 0  # 加载阶段已找到
        self._found_total = None  # 账号作品总数（拿不到就是 None）
        self._todo_total = 0  # 要下载的个数（去掉已下载的）
        self._skipped = 0  # 已下载跳过
        self._ok = 0
        self._fail = 0
        self._counted_ok: set[str] = set()
        self._counted_fail: set[str] = set()
        self._author_name = ""
        self._dl_started_at = None
        self._last_bytes = 0
        self._last_bytes_at = None
        self._speed_text = ""
        self.dark_mode = THEME_PRESETS[THEME_PRESET]["appearance"] == "dark"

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
        except Exception as error:  # noqa: BLE001
            self.msg.put(("init_error", str(error)))

    # ---------- 界面 ----------
    def _build_widgets(self):
        outer = ctk.CTkFrame(self.root, fg_color=BG)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        card = ctk.CTkFrame(
            outer, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER
        )
        card.pack(fill="both", expand=True)
        inner = ctk.CTkFrame(card, fg_color=CARD)
        inner.pack(fill="both", expand=True, padx=26, pady=22)

        # 标题：一大一小，先说清这软件干嘛
        ctk.CTkLabel(inner, text="抖音下载器", font=(FONT, 21, "bold")).pack(anchor="w")
        ctk.CTkLabel(
            inner,
            text="粘贴主播主页链接，点开始下载，剩下的它自己干。",
            font=(FONT, 12),
            text_color=SUB_TEXT,
        ).pack(anchor="w", pady=(4, 0))

        ctk.CTkLabel(inner, text="主播主页链接", font=(FONT, 13, "bold")).pack(
            anchor="w", pady=(20, 0)
        )
        link_row = ctk.CTkFrame(inner, fg_color=CARD)
        link_row.pack(fill="x", pady=(8, 0))
        self.url_var = tk.StringVar()
        self.url_entry = _entry(link_row, variable=self.url_var)
        self.url_entry.configure(height=46)
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _event: self._start())
        paste_button = _outline_button(link_row, "粘贴", self._paste, width=82)
        paste_button.configure(height=46)
        paste_button.pack(side="left", padx=(10, 0))
        settings_button = _outline_button(link_row, "设置", self._open_settings, width=82)
        settings_button.configure(height=46)
        settings_button.pack(side="left", padx=(10, 0))

        button_row = ctk.CTkFrame(inner, fg_color=CARD)
        button_row.pack(fill="x", pady=(16, 0))
        self.stop_button = _outline_button(button_row, "停止", self._stop, width=104)
        self.stop_button.configure(height=54, font=(FONT, 14))
        self.stop_button.pack(side="right", padx=(12, 0))
        self.stop_button.configure(state="disabled")
        self.start_button = _primary_button(button_row, "开始下载", self._start)
        self.start_button.configure(height=54, font=(FONT, 16, "bold"))
        self.start_button.pack(side="left", fill="x", expand=True)

        # 进度卡片：一行大字说现在在干嘛，下面一条进度条，再下面一行计数
        status_card = ctk.CTkFrame(
            inner, fg_color=STATUS_BG, corner_radius=12, border_width=1,
            border_color=BORDER,
        )
        status_card.pack(fill="x", pady=(20, 0))
        status_inner = ctk.CTkFrame(status_card, fg_color=STATUS_BG)
        status_inner.pack(fill="x", padx=16, pady=14)
        self.status_var = tk.StringVar(value="正在打开…")
        ctk.CTkLabel(
            status_inner,
            textvariable=self.status_var,
            font=(FONT, 15, "bold"),
            anchor="w",
            wraplength=560,
            justify="left",
        ).pack(fill="x")
        self.progress_bar = ctk.CTkProgressBar(
            status_inner,
            mode="determinate",
            height=16,
            corner_radius=8,
            fg_color=BORDER,
            progress_color=ACCENT,
        )
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", pady=(12, 0))
        self.percent_var = tk.StringVar(value="")
        ctk.CTkLabel(
            status_inner, textvariable=self.percent_var,
            font=(FONT, 12, "bold"), text_color=SUB_TEXT, anchor="e",
        ).pack(fill="x", pady=(6, 0))
        self.count_var = tk.StringVar(value="")
        ctk.CTkLabel(
            status_inner,
            textvariable=self.count_var,
            font=(FONT, 12),
            text_color=SUB_TEXT,
            anchor="w",
        ).pack(fill="x", pady=(10, 0))

        # 底部：保存位置 + 打开下载文件夹（下完不用自己翻文件夹）
        bottom_row = ctk.CTkFrame(inner, fg_color=CARD)
        bottom_row.pack(side="bottom", fill="x", pady=(16, 0))
        open_button = _outline_button(
            bottom_row, "打开下载文件夹", self._open_folder, width=140
        )
        open_button.configure(height=38, font=(FONT, 12))
        open_button.pack(side="right")
        self.folder_var = tk.StringVar(value="")
        ctk.CTkLabel(
            bottom_row,
            textvariable=self.folder_var,
            font=(FONT, 11),
            text_color=SUB_TEXT,
            anchor="w",
            wraplength=430,
            justify="left",
        ).pack(side="left", fill="x", expand=True, padx=(0, 12))

    # ---------- 进度显示 ----------
    def _set_bar(self, fraction):
        """进度条只认真实比例，从左到右填满，永不用小格子循环糊弄。
        fraction=None 表示总数还没拿到：条停在原地，靠状态文字每页
        报已找到个数让用户看见在动，不编假比例。"""
        if fraction is None:
            self.percent_var.set("")
            return
        value = min(max(float(fraction), 0.0), 1.0)
        self.progress_bar.set(value)
        self.percent_var.set(f"{round(value * 100)}%")

    def _counts_text(self) -> str:
        parts = []
        if self._found:
            parts.append(f"找到 {self._found} 个")
        if self._skipped:
            parts.append(f"跳过已下载 {self._skipped} 个")
        if self._todo_total:
            parts.append(f"要下载 {self._todo_total} 个")
        if self._ok:
            parts.append(f"已完成 {self._ok} 个")
        if self._fail:
            parts.append(f"失败 {self._fail} 个")
        if self._speed_text:
            parts.append(self._speed_text)
        return " · ".join(parts)

    def _refresh_counts(self):
        self.count_var.set(self._counts_text())

    def _download_dir(self) -> Path:
        """下载作品实际在哪个文件夹（作者文件夹都建在这里面）。"""
        root = ""
        if self.backend is not None:
            try:
                root = str(self.backend.read_settings().get("root") or "")
            except Exception:
                root = ""
        if root and Path(root).is_dir():
            return Path(root)
        # 没改过下载目录：桌面「抖音下载器」文件夹里的 Volume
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
                os.startfile(folder)  # noqa: S606 - 打开用户自己的下载文件夹
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception:
            messagebox.showwarning(
                APP_TITLE, f"文件夹没打开，它在：\n{folder}"
            )

    def _refresh_folder(self):
        self.folder_var.set(_short(self._folder_text(), 72))

    def _set_busy(self, busy: bool):
        self.busy = busy
        self.start_button.configure(
            state="disabled" if busy else "normal",
            fg_color=("#BDC1C6", "#5F6368") if busy else ACCENT,
            text="正在下载…" if busy else "开始下载",
        )
        self.stop_button.configure(state="normal" if busy else "disabled")

    # ---------- 动作 ----------
    def _paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():
            # 分享文字里夹着链接也能认，只把链接填进来
            self.url_var.set(_extract_url(text))

    def _start(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.busy:
            return
        url = _extract_url(self.url_var.get())
        if url:
            self.url_var.set(url)
        if not url:
            messagebox.showwarning(APP_TITLE, "先把主播主页链接粘贴进来，再点开始下载。")
            return
        self._found = 0
        self._found_total = None
        self._todo_total = 0
        self._skipped = 0
        self._ok = 0
        self._fail = 0
        self._counted_ok = set()
        self._counted_fail = set()
        self._author_name = ""
        self._stop_loading = False
        self._dl_started_at = None
        self._speed_text = ""
        self._set_busy(True)
        self.status_var.set("正在找这个主播的作品… 已找到 0 个")
        self._refresh_counts()
        self._set_bar(0)
        self._load_future = self._submit(self._load_and_download(url))

    async def _load_and_download(self, url: str):
        """全自动流程：找全部作品 → 跳过已下载 → 4 条同时下载。"""
        try:
            works = await self.backend.load_works(
                url,
                on_progress=lambda loaded, total: self.msg.put(
                    ("load_progress", (loaded, total))
                ),
            )
            todo, done = await split_works(works, self.backend.has_id)
        except asyncio.CancelledError:
            self.msg.put(("stopped_loading", None))
            return
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", str(error)))
            return
        self.msg.put(
            (
                "loaded",
                {
                    "todo": todo,
                    "done": done,
                    "name": self.backend.author_name,
                    "total": len(works),
                    # 计数先定格再发消息：todo/done 列表下载时会被引擎就地挪动，
                    # 界面晚一拍处理消息时再数长度就会数错
                    "skipped": len(done),
                    "todo_total": len(todo),
                },
            )
        )
        if not todo:
            return
        # 下载引擎照 1003 命令版 4 条同时下，失败自动重试这一条
        self.engine = DownloadEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            on_event=lambda event: self.msg.put(("engine", event)),
        )
        await self.engine.run(todo, done)

    def _stop(self):
        if self.engine is not None and self._todo_total:
            self.engine.request_stop()
            self.status_var.set("正在停止…")
        elif self._load_future is not None:
            self._stop_loading = True
            self._load_future.cancel()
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
            ctk.CTkLabel(parent, text=text, font=(FONT, 13), anchor="w").pack(side="left")

        def add_setting(parent, key):
            label, kind = fields[key]
            if kind == "text":
                # Cookie：大框 + 粘贴按钮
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

                paste_btn = _outline_button(cookie_row, "粘贴", _paste_cookie, width=82)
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

        # 分组显示：常用的排前面，命名细节收进后面两组，不挤成一长串。
        # 只改显示顺序和分组，所有开关都还在，原值不动。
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
            self._refresh_folder()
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
        ctk.set_appearance_mode("dark" if dark else "light")
        self.dark_mode = dark

    # ---------- 消息处理 ----------
    def _poll(self):
        self._refresh_speed()
        try:
            for _ in range(50):
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _refresh_speed(self):
        """真速度：后端实际下到的字节差/时间差；剩余时间按已完成
        作品平均耗时估，完成不到 2 个就不显示，不编。"""
        if not self.busy or self._dl_started_at is None or self.backend is None:
            return
        now = time.monotonic()
        if self._last_bytes_at is not None and now - self._last_bytes_at < 0.5:
            return
        total_bytes = self.backend.downloaded_bytes()
        elapsed = now - (self._last_bytes_at or now)
        parts = []
        if elapsed > 0 and total_bytes > self._last_bytes:
            speed = (total_bytes - self._last_bytes) / elapsed
            parts.append(f"速度 {speed / 1024 / 1024:.1f} MB/s")
        self._last_bytes = total_bytes
        self._last_bytes_at = now
        done_count = self._ok + self._fail
        if done_count >= 2 and self._todo_total > done_count:
            per_work = (now - self._dl_started_at) / done_count
            remain = int(per_work * (self._todo_total - done_count))
            if remain >= 60:
                parts.append(f"预计还要约 {remain // 60} 分 {remain % 60} 秒")
            elif remain > 0:
                parts.append(f"预计还要约 {remain} 秒")
        text = " · ".join(parts)
        if text != self._speed_text:
            self._speed_text = text
            self._refresh_counts()

    def _finish(self, text: str, fraction=0):
        self._speed_text = ""
        self._dl_started_at = None
        self._set_busy(False)
        self.engine = None
        self._load_future = None
        self._set_bar(fraction)
        self.status_var.set(text)
        self._refresh_counts()
        self._refresh_folder()

    def _handle(self, kind: str, payload):
        if kind == "ready":
            self.status_var.set("粘贴主播主页链接，点「开始下载」就行。")
            self._refresh_folder()
            if self.backend is not None:
                try:
                    settings = self.backend.read_settings()
                except Exception:
                    settings = {}
                if "dark_mode" in settings and bool(settings["dark_mode"]) != self.dark_mode:
                    self._apply_theme(bool(settings["dark_mode"]))
        elif kind == "init_error":
            self.status_var.set(f"打开失败：{payload}")
            messagebox.showerror(APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "load_progress":
            loaded, total = payload
            self._found = max(self._found, int(loaded or 0))
            if total:
                self._found_total = int(total)
            if self._found_total and self._found > self._found_total:
                self._found_total = None
            if self._found_total:
                self.status_var.set(
                    f"正在找这个主播的作品… 已找到 {self._found} / 共 {self._found_total} 个"
                )
                self._set_bar(self._found / self._found_total)
            else:
                self.status_var.set(
                    f"正在找这个主播的作品… 已找到 {self._found} 个"
                )
                self._set_bar(None)
            self._refresh_counts()
        elif kind == "loaded":
            self._found = payload["total"]
            self._skipped = payload["skipped"]
            self._todo_total = payload["todo_total"]
            self._author_name = payload["name"] or ""
            who = f"「{self._author_name}」" if self._author_name else "这个主播"
            if self._todo_total == 0:
                self._finish(
                    f"不用下载：{who}共 {self._found} 个作品，"
                    f"全都下过了。保存位置见下面。",
                    fraction=1,
                )
            else:
                self.status_var.set(
                    f"找到{who} {self._found} 个作品，"
                    f"跳过已下载 {self._skipped} 个，开始下载剩下的 {self._todo_total} 个…"
                )
                self._dl_started_at = time.monotonic()
                self._last_bytes = 0
                self._last_bytes_at = self._dl_started_at
                if self.backend is not None:
                    self.backend.reset_downloaded_bytes()
                self._set_bar(0)
                self._refresh_counts()
        elif kind == "stopped_loading":
            self._finish(
                f"已停止。刚才找到 {self._found} 个作品，还没开始下载。",
                fraction=0,
            )
        elif kind == "load_error":
            if self._stop_loading:
                self._finish(
                    f"已停止。刚才找到 {self._found} 个作品，还没开始下载。",
                    fraction=0,
                )
                return
            text = (
                f"没找完：找到 {self._found} 个就停了。{_plain_error(payload)}"
                if self._found
                else f"没成：{_plain_error(payload)}"
            )
            self._finish(text, fraction=0)
            messagebox.showwarning(APP_TITLE, text)
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event: dict):
        if event.get("event") == "status":
            work_id = event["id"]
            status = event["status"]
            if status == STATUS_OK and work_id not in self._counted_ok:
                self._counted_ok.add(work_id)
                self._ok += 1
            elif status == STATUS_FAIL and work_id not in self._counted_fail:
                self._counted_fail.add(work_id)
                self._fail += 1
            done_count = self._ok + self._fail
            if status in ("downloading", "retrying"):
                retry = "，有失败的正在重下" if status == "retrying" else ""
                self.status_var.set(
                    f"正在下载（4 个同时下）：已完成 {self._ok} / "
                    f"共 {self._todo_total} 个{retry}…"
                )
            if self._todo_total:
                self._set_bar(done_count / self._todo_total)
            self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            # 计数以引擎小结为准对齐（防漏数）
            self._ok = summary["ok"]
            self._fail = summary["fail"]
            if summary["stopped"]:
                remaining = summary["remaining"]
                self._finish(
                    f"已停止。这次下好 {self._ok} 个，失败 {self._fail} 个，"
                    f"还有 {remaining} 个没下。下次点开始下载会接着下，"
                    f"下好的自动跳过。保存位置见下面。",
                    fraction=(self._ok + self._fail) / self._todo_total
                    if self._todo_total
                    else 0,
                )
            else:
                fail_text = (
                    f"，失败 {self._fail} 个（下次点开始下载会再试）"
                    if self._fail
                    else ""
                )
                self._finish(
                    f"全部下完了：这次下好 {self._ok} 个{fail_text}，"
                    f"跳过已下载 {self._skipped} 个。保存位置见下面。",
                    fraction=1,
                )

    def _on_close(self):
        if self.engine is not None and self.busy:
            self.engine.request_stop()
        if self._load_future is not None and self.busy:
            self._load_future.cancel()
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
