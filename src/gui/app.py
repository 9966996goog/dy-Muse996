"""抖音下载器 · 懒人直接下载版。

粘贴主播主页链接，点「开始下载」，剩下全自动：
自动加载全部作品（实时报数）→ 自动跳过已下载的 → 逐个下载，
界面只显示真实进度。没有作品列表、没有预览、没有分页。

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Tkinter 本身不碰网络、不碰数据库，下载时界面不卡、能点停止。
"""

from __future__ import annotations

import asyncio
import queue
import threading
import tkinter as tk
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

CARD = ("#FFFFFF", "#242424")
BORDER = ("#D9DEE6", "#3F3F3F")
SUB_TEXT = ("#6B7280", "#9AA3AF")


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


def _short(text: str, limit: int = 60) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


class GuiApp:
    def __init__(self, root):
        _apply_preset()
        self.root = root
        self.root.title(APP_TITLE)
        # 内容少，窗口就小：680x420 居中打开，不最大化，可自己拉大
        win_w, win_h = 680, 420
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(600, 380)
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
        self._bar_indeterminate = False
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
        outer = ctk.CTkFrame(self.root, fg_color=_theme_pair("CTk", "fg_color"))
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        card = ctk.CTkFrame(
            outer, fg_color=CARD, corner_radius=12, border_width=1, border_color=BORDER
        )
        card.pack(fill="both", expand=True)
        inner = ctk.CTkFrame(card, fg_color=CARD)
        inner.pack(fill="both", expand=True, padx=20, pady=18)

        ctk.CTkLabel(inner, text="主播主页链接", font=(FONT, 14, "bold")).pack(
            anchor="w"
        )
        link_row = ctk.CTkFrame(inner, fg_color=CARD)
        link_row.pack(fill="x", pady=(8, 0))
        self.url_var = tk.StringVar()
        self.url_entry = _entry(link_row, variable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        _outline_button(link_row, "粘贴", self._paste, width=76).pack(
            side="left", padx=(10, 0)
        )
        _outline_button(link_row, "设置", self._open_settings, width=76).pack(
            side="left", padx=(10, 0)
        )

        button_row = ctk.CTkFrame(inner, fg_color=CARD)
        button_row.pack(fill="x", pady=(18, 0))
        self.start_button = _primary_button(
            button_row, "开始下载", self._start, width=220
        )
        self.start_button.configure(height=44, font=(FONT, 15, "bold"))
        self.start_button.pack(side="left")
        self.stop_button = _outline_button(button_row, "停止", self._stop, width=110)
        self.stop_button.configure(height=44)
        self.stop_button.pack(side="left", padx=(12, 0))
        self.stop_button.configure(state="disabled")

        # 进度：一行大字说现在在干嘛，下面一条进度条，再下面一行计数
        self.status_var = tk.StringVar(value="正在打开…")
        ctk.CTkLabel(
            inner,
            textvariable=self.status_var,
            font=(FONT, 14, "bold"),
            anchor="w",
            wraplength=600,
            justify="left",
        ).pack(fill="x", pady=(26, 0))
        self.progress_bar = ctk.CTkProgressBar(inner, mode="determinate", height=14)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", pady=(12, 0))
        self.count_var = tk.StringVar(value="")
        ctk.CTkLabel(
            inner,
            textvariable=self.count_var,
            font=(FONT, 12),
            text_color=SUB_TEXT,
            anchor="w",
        ).pack(fill="x", pady=(10, 0))

        self.folder_var = tk.StringVar(value="")
        ctk.CTkLabel(
            inner,
            textvariable=self.folder_var,
            font=(FONT, 11),
            text_color=SUB_TEXT,
            anchor="w",
        ).pack(side="bottom", fill="x")

    # ---------- 进度显示 ----------
    def _set_bar(self, fraction):
        """fraction 是 0~1 的真实比例；传 None 表示还不知道总数，进度条来回走。"""
        if fraction is None:
            if not self._bar_indeterminate:
                self.progress_bar.configure(mode="indeterminate")
                self.progress_bar.start()
                self._bar_indeterminate = True
        else:
            if self._bar_indeterminate:
                self.progress_bar.stop()
                self.progress_bar.configure(mode="determinate")
                self._bar_indeterminate = False
            self.progress_bar.set(min(max(float(fraction), 0.0), 1.0))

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
        return " · ".join(parts)

    def _refresh_counts(self):
        self.count_var.set(self._counts_text())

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
            return f"保存位置：{root}\\{folder}"
        if root:
            return f"保存位置：{root}"
        if folder:
            return f"保存位置：桌面「抖音下载器」文件夹\\Volume\\{folder}"
        return "保存位置：桌面「抖音下载器」文件夹"

    def _refresh_folder(self):
        self.folder_var.set(_short(self._folder_text(), 72))

    def _set_busy(self, busy: bool):
        self.busy = busy
        self.start_button.configure(state="disabled" if busy else "normal")
        self.stop_button.configure(state="normal" if busy else "disabled")

    # ---------- 动作 ----------
    def _paste(self):
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        if text.strip():
            self.url_var.set(text.strip())

    def _start(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.busy:
            return
        url = self.url_var.get().strip()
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
        self._set_busy(True)
        self.status_var.set("正在找这个主播的作品… 已找到 0 个")
        self._refresh_counts()
        self._set_bar(None)
        self._load_future = self._submit(self._load_and_download(url))

    async def _load_and_download(self, url: str):
        """全自动流程：加载全部作品 → 跳过已下载 → 逐个下载。"""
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
        # 下载引擎在后台事件循环里串行跑，失败自动重试这一条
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
        try:
            for _ in range(30):
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        self.root.after(200, self._poll)

    def _finish(self, text: str, fraction=0):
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
                f"没找完：找到 {self._found} 个就停了。{payload}"
                if self._found
                else f"没成：{payload}"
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
                current = min(done_count + 1, self._todo_total)
                retry = "（刚才失败了，正在重下）" if status == "retrying" else ""
                self.status_var.set(
                    f"正在下载第 {current} / 共 {self._todo_total} 个{retry}…"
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
