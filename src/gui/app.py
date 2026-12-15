"""抖音下载器 · 直接下载版。

粘贴主播主页链接，点「开始下载」就直接下：边找边下，
找到第一页立刻开始，4 条同时下载，下过的自动跳过。
没有作品列表、没有封面分页、没有进度条，界面只用文字报真数。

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
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from src.gui.logic import SETTING_FIELDS, PipelineEngine, coerce_settings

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
    "max_pages": "每次最多找多少页（0=不限）",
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
        win_w, win_h = 680, 470
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(600, 440)
        self.root.configure(fg_color=BG)
        self.root.update_idletasks()
        pos_x = max((self.root.winfo_screenwidth() - win_w) // 2, 0)
        pos_y = max((self.root.winfo_screenheight() - win_h) // 2, 0)
        self.root.geometry(f"+{pos_x}+{pos_y}")

        self.backend = None
        self.engine: PipelineEngine | None = None
        self.busy = False
        self._run_future = None
        # 真实计数（全部来自下载引擎事件，不编）
        self._ok = 0
        self._fail = 0
        self._skipped = 0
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

        # 状态卡片：一行大字说现在在干嘛，下面一行计数，没有进度条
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

    # ---------- 计数显示 ----------
    def _counts_text(self) -> str:
        return (
            f"已下好 {self._ok} 个 · 失败 {self._fail} 个 · "
            f"跳过已下过的 {self._skipped} 个"
        )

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
        self._ok = 0
        self._fail = 0
        self._skipped = 0
        self._set_busy(True)
        self.status_var.set("正在下载…")
        self._refresh_counts()
        self._run_future = self._submit(self._direct_download(url))

    async def _direct_download(self, url: str):
        """直接下载：边找边下，找到第一页立刻开始，4 条同时下。"""
        self.engine = PipelineEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            self.backend.has_id,
            on_event=lambda event: self.msg.put(("engine", event)),
        )
        await self.engine.run(
            lambda emit: self.backend.produce_pages(url, emit)
        )

    def _stop(self):
        if self.engine is not None:
            self.engine.request_stop()
            self.status_var.set("正在停止…")
        elif self._run_future is not None:
            self._run_future.cancel()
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
            self.msg.put(("error", f"设置保存后生效失败：{error}"))

    # ---------- 深色模式 ----------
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
        self.root.after(100, self._poll)

    def _finish(self, text: str):
        self._set_busy(False)
        self.engine = None
        self._run_future = None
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
        elif kind == "error":
            text = f"没成：{_plain_error(payload)}"
            self._finish(text)
            messagebox.showwarning(APP_TITLE, text)
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event: dict):
        if event.get("event") == "counts":
            self._ok = event["ok"]
            self._fail = event["fail"]
            self._skipped = event["skipped"]
            self.status_var.set("正在下载…")
            self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            self._ok = summary["ok"]
            self._fail = summary["fail"]
            self._skipped = summary["skipped"]
            if summary["stopped"]:
                self._finish(
                    f"已停止。这次下好 {self._ok} 个，失败 {self._fail} 个，"
                    f"跳过已下过的 {self._skipped} 个。"
                    f"下次点开始下载会接着下，下好的自动跳过。保存位置见下面。"
                )
            elif summary["error"]:
                text = (
                    f"中途停了：{_plain_error(summary['error'])}"
                    f"这次下好 {self._ok} 个，失败 {self._fail} 个，"
                    f"跳过已下过的 {self._skipped} 个。保存位置见下面。"
                )
                self._finish(text)
                messagebox.showwarning(APP_TITLE, text)
            elif self._ok == 0 and self._fail == 0:
                self._finish(
                    f"不用下载：{self._skipped} 个作品全都下过了。保存位置见下面。"
                )
            else:
                fail_text = (
                    f"，失败 {self._fail} 个（下次点开始下载会再试）"
                    if self._fail
                    else ""
                )
                self._finish(
                    f"全部下完了：这次下好 {self._ok} 个{fail_text}，"
                    f"跳过已下过的 {self._skipped} 个。保存位置见下面。"
                )

    def _on_close(self):
        if self.engine is not None and self.busy:
            self.engine.request_stop()
        if self._run_future is not None and self.busy:
            self._run_future.cancel()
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
