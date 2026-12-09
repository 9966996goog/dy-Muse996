"""dy 下载器 · 主版（软件界面）。

样式照定好的 v3 预览图做：浅灰底 + 白色内容区、蓝色主按钮、
作者信息浅灰蓝条、作品是带边框的卡片行、右边圆形状态图标
（✓ 绿=下好了，× 红=失败，↓ 蓝=下载中，… 灰=排队）。
所有输入框都带右键菜单（粘贴/复制/剪切/全选/清空），只用鼠标也能操作。

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Tkinter 本身不碰网络、不碰数据库。
"""

from __future__ import annotations

import asyncio
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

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

# ---------- 样式（照 v3 预览图） ----------
FONT = "Microsoft YaHei UI"
BG = "#EEF1F5"  # 窗口整体浅灰
WHITE = "#FFFFFF"
SOFT = "#F1F5F9"  # 作者条浅灰蓝
LINE = "#D9DEE6"  # 边框浅灰
TEXT = "#16181D"  # 主文字深色
SUB = "#6B7280"  # 副文字灰
BLUE = "#2563EB"
BLUE_DARK = "#1D4ED8"
BLUE_DISABLED = "#9DB9F2"
THUMB = "#DCE6F5"  # 缩略块浅蓝
TRACK = "#E5E7EB"  # 下载中进度条的底槽
GREEN = "#16A34A"
RED = "#DC2626"
GRAY = "#9CA3AF"

# 深色/浅色两套色板：切换时把上面这几个全局颜色整体换掉，
# 已经画出来的控件再按旧色->新色逐个改色（见 _apply_theme）。
THEME_ROLES = ("BG", "WHITE", "SOFT", "LINE", "TEXT", "SUB", "THUMB", "TRACK")
THEMES = {
    "light": {
        "BG": "#EEF1F5",
        "WHITE": "#FFFFFF",
        "SOFT": "#F1F5F9",
        "LINE": "#D9DEE6",
        "TEXT": "#16181D",
        "SUB": "#6B7280",
        "THUMB": "#DCE6F5",
        "TRACK": "#E5E7EB",
    },
    "dark": {
        "BG": "#101216",
        "WHITE": "#1C2027",
        "SOFT": "#252A33",
        "LINE": "#363D49",
        "TEXT": "#E9EBEF",
        "SUB": "#A8B0BC",
        "THUMB": "#2A3852",
        "TRACK": "#30363F",
    },
}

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

    右键点在哪个框上，菜单就作用在哪个框上。返回建好的 Menu。
    """
    menu = tk.Menu(
        widget,
        tearoff=0,
        font=(FONT, 10),
        bg=WHITE,
        fg=TEXT,
        activebackground=BLUE,
        activeforeground="#FFFFFF",
        bd=1,
    )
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
def _primary_button(parent, text, command, padx=20):
    return tk.Button(
        parent,
        text=text,
        command=command,
        relief="flat",
        bd=0,
        highlightthickness=0,
        bg=BLUE,
        fg="#FFFFFF",
        activebackground=BLUE_DARK,
        activeforeground="#FFFFFF",
        disabledforeground="#DCE6F5",
        font=(FONT, 10, "bold"),
        padx=padx,
        pady=7,
        cursor="hand2",
    )


def _outline_button(parent, text, command, padx=16, bold=False):
    return tk.Button(
        parent,
        text=text,
        command=command,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=LINE,
        highlightcolor=LINE,
        bg=WHITE,
        fg=TEXT,
        activebackground=SOFT,
        activeforeground=TEXT,
        disabledforeground=GRAY,
        font=(FONT, 10, "bold" if bold else "normal"),
        padx=padx,
        pady=7,
        cursor="hand2",
    )


def _entry(parent, variable=None, width=None):
    """白底、扁平、浅灰边框的输入框（外框 Frame 做出边框感），带右键菜单。"""
    wrap = tk.Frame(parent, bg=WHITE, highlightbackground=LINE, highlightthickness=1, bd=0)
    entry = tk.Entry(
        wrap,
        textvariable=variable,
        width=width,
        relief="flat",
        bd=0,
        highlightthickness=0,
        bg=WHITE,
        fg=TEXT,
        insertbackground=TEXT,
        font=(FONT, 10),
    )
    entry.pack(fill="both", expand=True, padx=8, pady=6)
    bind_context_menu(entry)
    return wrap, entry


class ToggleSwitch(tk.Frame):
    """能点的开/关：开=绿底白字“开”，关=灰底白字“关”，点一下切换。"""

    def __init__(self, parent, variable: tk.BooleanVar):
        super().__init__(parent, bg=WHITE)
        self.variable = variable
        self.label = tk.Label(
            self,
            width=6,
            font=(FONT, 10, "bold"),
            fg="#FFFFFF",
            padx=8,
            pady=4,
            cursor="hand2",
        )
        self.label.pack(fill="both", expand=True)
        self.label.bind("<Button-1>", self._toggle)
        self.bind("<Button-1>", self._toggle)
        variable.trace_add("write", lambda *_: self._redraw())
        self._redraw()

    def _redraw(self):
        if self.variable.get():
            self.label.configure(text="开", bg=GREEN)
        else:
            self.label.configure(text="关", bg=GRAY)

    def _toggle(self, _event=None):
        self.variable.set(not self.variable.get())
        return "break"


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
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        # 默认正常大小、屏幕居中打开，不最大化；用户可以自己拉大
        win_w, win_h = 1020, 660
        self.root.geometry(f"{win_w}x{win_h}")
        self.root.minsize(880, 560)
        self.root.update_idletasks()
        pos_x = max((self.root.winfo_screenwidth() - win_w) // 2, 0)
        pos_y = max((self.root.winfo_screenheight() - win_h) // 2, 0)
        self.root.geometry(f"+{pos_x}+{pos_y}")
        self.root.configure(bg=BG)

        self.backend = None
        self.engine: DownloadEngine | None = None
        self.todo: list[dict] = []
        self.done: list[dict] = []
        self.status: dict[str, str] = {}
        self.view = "todo"  # 当前看哪个列表：todo / done
        self.page = 1
        self.downloading = False
        self.author_name = ""
        self._anim_tick = 0
        self.dark_mode = False
        self._wheel_canvases: list = []  # 能用滚轮滚的画布（列表、设置页）

        # 后台事件循环线程 + 消息队列
        self.msg: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._loop_main, daemon=True)
        self.loop_thread.start()
        self._submit(self._init_backend())

        self._build_widgets()
        self._bind_wheel()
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
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        card = tk.Frame(outer, bg=WHITE, highlightbackground=LINE, highlightthickness=1, bd=0)
        card.pack(fill="both", expand=True)
        inner = tk.Frame(card, bg=WHITE)
        inner.pack(fill="both", expand=True, padx=18, pady=14)

        # --- 链接行 ---
        top = tk.Frame(inner, bg=WHITE)
        top.pack(fill="x")
        tk.Label(top, text="主播主页链接", font=(FONT, 11, "bold"), fg=TEXT, bg=WHITE).pack(side="left")
        self.url_var = tk.StringVar()
        url_wrap, _entry_widget = _entry(top, variable=self.url_var)
        url_wrap.pack(side="left", fill="x", expand=True, padx=10)
        _outline_button(top, "粘贴", self._paste).pack(side="left")
        self.load_button = _primary_button(top, "加载作品", self._load)
        self.load_button.pack(side="left", padx=(10, 0))
        _outline_button(top, "设置", self._open_settings).pack(side="left", padx=(10, 0))

        # --- 作者信息条 ---
        author = tk.Frame(inner, bg=SOFT, highlightbackground=LINE, highlightthickness=1, bd=0)
        author.pack(fill="x", pady=(12, 0))
        self.avatar = tk.Canvas(author, width=46, height=46, bg=SOFT, highlightthickness=0, bd=0)
        self.avatar.pack(side="left", padx=(12, 10), pady=7)
        self._draw_avatar("主")
        who = tk.Frame(author, bg=SOFT)
        who.pack(side="left", fill="x", expand=True)
        self.author_name_label = tk.Label(
            who, text="还没加载", font=(FONT, 12, "bold"), fg=TEXT, bg=SOFT, anchor="w"
        )
        self.author_name_label.pack(fill="x")
        self.author_sub_label = tk.Label(
            who,
            text="先粘贴主播主页链接，点“加载作品”",
            font=(FONT, 9),
            fg=SUB,
            bg=SOFT,
            anchor="w",
        )
        self.author_sub_label.pack(fill="x")
        folder_box = tk.Frame(author, bg=WHITE, highlightbackground=LINE, highlightthickness=1, bd=0)
        folder_box.pack(side="right", padx=12)
        self.folder_label = tk.Label(
            folder_box, text="下载文件夹：默认", font=(FONT, 9), fg=SUB, bg=WHITE
        )
        self.folder_label.pack(padx=8, pady=4)

        # --- 列表切换 + 下载按钮 ---
        bar = tk.Frame(inner, bg=WHITE)
        bar.pack(fill="x", pady=(12, 0))
        self.todo_button = tk.Button(
            bar,
            text="未下载 (0)",
            command=lambda: self._switch_view("todo"),
            relief="flat",
            bd=0,
            font=(FONT, 10, "bold"),
            padx=22,
            pady=7,
            cursor="hand2",
        )
        self.todo_button.pack(side="left")
        self.done_button = tk.Button(
            bar,
            text="已完成 (0)",
            command=lambda: self._switch_view("done"),
            relief="flat",
            bd=0,
            font=(FONT, 10),
            padx=22,
            pady=7,
            cursor="hand2",
        )
        self.done_button.pack(side="left", padx=(10, 0))
        self.download_button = _primary_button(bar, "下载全部作品", self._download_all, padx=30)
        self.download_button.pack(side="right")
        self.stop_button = _outline_button(bar, "停止下载", self._stop)
        self.stop_button.pack(side="right", padx=(0, 10))
        self.stop_button.configure(state="disabled")
        self._style_tabs()

        # --- 加载中提示（平时藏着，点“加载作品”时才出现） ---
        self.loading_frame = tk.Frame(inner, bg=WHITE)
        tk.Label(
            self.loading_frame,
            text="正在加载作品…",
            font=(FONT, 10),
            fg=SUB,
            bg=WHITE,
        ).pack(side="left")
        self.loading_bar = ttk.Progressbar(
            self.loading_frame, mode="indeterminate", length=280
        )
        self.loading_bar.pack(side="left", padx=(10, 0))

        # --- 作品列表（卡片行，可滚动） ---
        list_wrap = tk.Frame(inner, bg=WHITE)
        list_wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.list_wrap = list_wrap
        self.list_canvas = tk.Canvas(list_wrap, bg=WHITE, highlightthickness=0, bd=0)
        list_scroll = tk.Scrollbar(list_wrap, orient="vertical", command=self.list_canvas.yview)
        self.rows_frame = tk.Frame(self.list_canvas, bg=WHITE)
        self._rows_window = self.list_canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")
        self.rows_frame.bind(
            "<Configure>",
            lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")),
        )
        self.list_canvas.bind(
            "<Configure>",
            lambda e: self.list_canvas.itemconfigure(self._rows_window, width=e.width),
        )
        self.list_canvas.configure(yscrollcommand=list_scroll.set)
        self.list_canvas.pack(side="left", fill="both", expand=True)
        list_scroll.pack(side="right", fill="y")
        self._wheel_canvases.append(self.list_canvas)

        # --- 底部分页 ---
        tk.Frame(inner, bg=LINE, height=1).pack(fill="x", pady=(10, 0))
        pager = tk.Frame(inner, bg=WHITE)
        pager.pack(fill="x", pady=(8, 0))
        tk.Label(
            pager, text=f"每页 {PAGE_SIZE} 个 · 从最新到最旧", font=(FONT, 9), fg=SUB, bg=WHITE
        ).pack(side="left")
        self.page_var = tk.StringVar(value="第 1 页 / 共 1 页")
        tk.Label(pager, textvariable=self.page_var, font=(FONT, 9), fg=SUB, bg=WHITE).pack(side="right")
        self.pager_mid = tk.Frame(pager, bg=WHITE)
        self.pager_mid.pack(side="left", fill="x", expand=True)

        # --- 最下面状态行 ---
        self.status_var = tk.StringVar(value="正在打开…")
        tk.Label(inner, textvariable=self.status_var, font=(FONT, 9), fg=SUB, bg=WHITE, anchor="w").pack(
            fill="x", pady=(6, 0)
        )

    # ---------- 鼠标滚轮 ----------
    def _bind_wheel(self):
        # 全局绑一次，滚的时候看指针落在哪个可滚动区域上，就滚哪个
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(seq, self._on_wheel)

    def _on_wheel(self, event):
        canvas = None
        widget = getattr(event, "widget", None)
        while widget is not None:
            if widget in self._wheel_canvases:
                canvas = widget
                break
            widget = getattr(widget, "master", None)
        if canvas is None:
            return
        num = getattr(event, "num", None)
        if num == 4:  # Linux 滚轮上
            steps = -1
        elif num == 5:  # Linux 滚轮下
            steps = 1
        else:
            delta = getattr(event, "delta", 0) or 0
            if delta == 0:
                return
            steps = int(-delta / 120) or (1 if delta < 0 else -1)
        try:
            canvas.yview_scroll(steps, "units")
        except tk.TclError:
            pass
        return "break"

    # ---------- 加载中提示 ----------
    def _show_loading(self, show: bool):
        if show:
            self.loading_frame.pack(fill="x", pady=(10, 0), before=self.list_wrap)
            self.loading_bar.start(12)
        else:
            self.loading_bar.stop()
            self.loading_frame.pack_forget()

    def _draw_avatar(self, first_char: str):
        self.avatar.delete("all")
        self.avatar.create_oval(3, 3, 43, 43, fill=BLUE, outline=BLUE)
        self.avatar.create_text(
            23, 24, text=first_char or "主", fill="#FFFFFF", font=(FONT, 13, "bold")
        )

    def _style_tabs(self):
        for button, active in (
            (self.todo_button, self.view == "todo"),
            (self.done_button, self.view == "done"),
        ):
            if active:
                button.configure(
                    bg=BLUE,
                    fg="#FFFFFF",
                    activebackground=BLUE_DARK,
                    activeforeground="#FFFFFF",
                    highlightthickness=0,
                    font=(FONT, 10, "bold"),
                )
            else:
                button.configure(
                    bg=WHITE,
                    fg=TEXT,
                    activebackground=SOFT,
                    activeforeground=TEXT,
                    highlightthickness=1,
                    highlightbackground=LINE,
                    highlightcolor=LINE,
                    font=(FONT, 10),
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
            return f"下载文件夹：默认目录\\{folder}"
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
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self.list_canvas.yview_moveto(0)
        if not works:
            empty_text = (
                "这边还没有作品。\n粘贴主播主页链接，点“加载作品”，没下过的作品会出现在这里。"
                if self.view == "todo"
                else "还没有下好的作品。\n下完一个，就会自动挪到这边。"
            )
            tk.Label(
                self.rows_frame,
                text=empty_text,
                font=(FONT, 11),
                fg=SUB,
                bg=WHITE,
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
        center = tk.Frame(self.pager_mid, bg=WHITE)
        center.pack()
        prev_btn = _outline_button(center, "‹ 上一页", lambda: self._turn_page(-1), padx=10)
        prev_btn.pack(side="left")
        if self.page <= 1:
            prev_btn.configure(state="disabled")
        for num in _page_numbers(self.page, total_pages):
            if num is None:
                tk.Label(center, text="…", font=(FONT, 10), fg=SUB, bg=WHITE).pack(
                    side="left", padx=4
                )
            elif num == self.page:
                btn = _primary_button(center, str(num), lambda: None, padx=8)
                btn.pack(side="left", padx=(6, 0))
            else:
                btn = _outline_button(center, str(num), lambda n=num: self._goto_page(n), padx=8)
                btn.pack(side="left", padx=(6, 0))
        next_btn = _outline_button(center, "下一页 ›", lambda: self._turn_page(1), padx=10)
        next_btn.pack(side="left", padx=(6, 0))
        if self.page >= total_pages:
            next_btn.configure(state="disabled")

    def _goto_page(self, page: int):
        self.page = page
        self._refresh_list()

    def _make_row(self, work: dict, status: str):
        row = tk.Frame(
            self.rows_frame, bg=WHITE, highlightbackground=LINE, highlightthickness=1, bd=0
        )
        row.pack(fill="x", pady=(0, 4))

        type_ = str(work.get("type") or "")
        thumb = tk.Frame(row, bg=THUMB, width=84, height=40)
        thumb.pack(side="left", padx=(10, 12), pady=7)
        thumb.pack_propagate(False)
        # 只写类型文字（视频/图集/实况），不放三角形那种像播放键的符号；
        # 类型拿不到就空着，不放任何图案
        tk.Label(
            thumb,
            text=type_,
            font=(FONT, 11, "bold"),
            fg=BLUE,
            bg=THUMB,
        ).pack(expand=True)

        middle = tk.Frame(row, bg=WHITE)
        middle.pack(side="left", fill="x", expand=True)
        tk.Label(
            middle,
            text=_short(work.get("desc") or "（无标题）"),
            font=(FONT, 11),
            fg=TEXT,
            bg=WHITE,
            anchor="w",
        ).pack(fill="x")
        sub = str(work.get("create_time") or "")
        extra = extra_text(work)
        if type_:
            sub += f"    {type_}"
        if extra:
            sub += f"    {extra}"
        tk.Label(middle, text=sub, font=(FONT, 9), fg=SUB, bg=WHITE, anchor="w").pack(fill="x")

        right = tk.Frame(row, bg=WHITE)
        right.pack(side="right", padx=(8, 12))
        self._make_status(right, status)

    def _make_status(self, parent, status: str):
        if status == STATUS_OK:
            tk.Label(parent, text="已下载", font=(FONT, 9), fg=SUB, bg=WHITE).pack(
                side="left", padx=(0, 10)
            )
            self._status_circle(parent, "ok")
        elif status == "retrying":
            tk.Label(
                parent, text="下载失败，正在重新下载…", font=(FONT, 10), fg=RED, bg=WHITE
            ).pack(side="left", padx=(0, 10))
            self._status_circle(parent, "fail")
        elif status == STATUS_FAIL:
            tk.Label(parent, text="下载失败", font=(FONT, 10), fg=RED, bg=WHITE).pack(
                side="left", padx=(0, 10)
            )
            self._status_circle(parent, "fail")
        elif status == "downloading":
            bar_wrap = tk.Frame(parent, bg=WHITE)
            bar_wrap.pack(side="left", padx=(0, 10))
            track = tk.Frame(bar_wrap, bg=TRACK, width=200, height=14)
            track.pack(side="left")
            track.pack_propagate(False)
            fraction = (0.3, 0.55, 0.8)[self._anim_tick % 3]
            tk.Frame(track, bg=BLUE, width=int(200 * fraction), height=14).pack(side="left")
            tk.Label(bar_wrap, text="下载中", font=(FONT, 9), fg=SUB, bg=WHITE).pack(
                side="left", padx=(8, 0)
            )
            self._status_circle(parent, "downloading")
        elif status == "stopped":
            tk.Label(parent, text="已停止", font=(FONT, 9), fg=SUB, bg=WHITE).pack(
                side="left", padx=(0, 10)
            )
            self._status_circle(parent, "stopped")
        else:  # wait
            tk.Label(parent, text="排队等待", font=(FONT, 9), fg=SUB, bg=WHITE).pack(
                side="left", padx=(0, 10)
            )
            self._status_circle(parent, "wait")

    @staticmethod
    def _status_circle(parent, kind: str):
        canvas = tk.Canvas(parent, width=38, height=38, bg=WHITE, highlightthickness=0, bd=0)
        canvas.pack(side="left")
        if kind == "ok":
            canvas.create_oval(3, 3, 35, 35, fill=GREEN, outline=GREEN)
            canvas.create_text(19, 20, text="✓", fill="#FFFFFF", font=(FONT, 14, "bold"))
        elif kind == "fail":
            canvas.create_oval(3, 3, 35, 35, fill=RED, outline=RED)
            canvas.create_text(19, 20, text="×", fill="#FFFFFF", font=(FONT, 15, "bold"))
        elif kind == "downloading":
            canvas.create_oval(3, 3, 35, 35, outline=BLUE, width=2)
            canvas.create_text(19, 20, text="↓", fill=BLUE, font=(FONT, 14, "bold"))
        elif kind == "stopped":
            canvas.create_oval(3, 3, 35, 35, outline=GRAY, width=2)
            canvas.create_text(19, 20, text="■", fill=GRAY, font=(FONT, 8))
        else:
            canvas.create_oval(3, 3, 35, 35, outline=GRAY, width=2)
            canvas.create_text(19, 19, text="…", fill=GRAY, font=(FONT, 13, "bold"))
        return canvas

    def _switch_view(self, view: str):
        self.view = view
        self.page = 1
        self._refresh_list()

    def _turn_page(self, step: int):
        self.page += step
        self._refresh_list()

    # ---------- 动作 ----------
    def _paste(self):
        text = ""
        try:
            import pyperclip

            text = pyperclip.paste() or ""
        except Exception:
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
        self.load_button.configure(state="disabled", bg=BLUE_DISABLED)
        self.status_var.set("正在加载作品…")
        self._show_loading(True)
        self._submit(self._load_works(url))

    async def _load_works(self, url: str):
        try:
            works = await self.backend.load_works(url)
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
        if self.backend is None or self.downloading:
            return
        if not self.todo:
            messagebox.showinfo(APP_TITLE, "未下载这边是空的，没有要下的。")
            return
        self.downloading = True
        self.download_button.configure(state="disabled", bg=BLUE_DISABLED)
        self.stop_button.configure(state="normal")
        self.status_var.set("开始下载全部作品…")
        self.engine = DownloadEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            on_event=lambda event: self.msg.put(("engine", event)),
        )
        # 注意：todo/done 就是界面这两个列表本身，下完会就地挪动
        self._submit(self.engine.run(self.todo, self.done))

    def _stop(self):
        if self.engine is not None:
            self.engine.request_stop()
            self.status_var.set("正在停止…")

    # ---------- 设置 ----------
    def _open_settings(self):
        if self.backend is None:
            messagebox.showwarning(APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        current = self.backend.read_settings()
        window = tk.Toplevel(self.root)
        window.title("设置")
        window.geometry("700x620")
        window.minsize(620, 480)
        window.configure(bg=WHITE)
        window.transient(self.root)

        header = tk.Frame(window, bg=WHITE)
        header.pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(header, text="设置", font=(FONT, 13, "bold"), fg=TEXT, bg=WHITE).pack(side="left")
        tk.Label(
            header, text="全是点开关，不用打命令", font=(FONT, 9), fg=SUB, bg=WHITE
        ).pack(side="left", padx=(10, 0))

        canvas = tk.Canvas(window, bg=WHITE, highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(window, orient="vertical", command=canvas.yview)
        frame = tk.Frame(canvas, bg=WHITE)
        frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        frame_window = canvas.create_window((0, 0), window=frame, anchor="nw")
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfigure(frame_window, width=e.width),
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(16, 0), pady=8)
        scrollbar.pack(side="right", fill="y")
        # 设置页也能用滚轮滚；窗口关掉时把这个画布从滚轮名单里去掉
        self._wheel_canvases.append(canvas)

        def _forget_canvas(event=None, _canvas=canvas):
            if event is not None and event.widget is not window:
                return
            if _canvas in self._wheel_canvases:
                self._wheel_canvases.remove(_canvas)

        window.bind("<Destroy>", _forget_canvas)

        variables: dict[str, tk.Variable] = {}
        text_widgets: dict[str, tk.Text] = {}

        def add_label(parent, text):
            tk.Label(parent, text=text, font=(FONT, 10), fg=TEXT, bg=WHITE, anchor="w").pack(
                side="left"
            )

        for key, label, kind in SETTING_FIELDS:
            if key in _HIDDEN_SETTING_KEYS:
                continue  # 原始格式参数不露面，原值留着不动
            if kind == "text":
                # Cookie：大框 + 粘贴按钮
                row = tk.Frame(frame, bg=WHITE)
                row.pack(fill="x", pady=(10, 4))
                add_label(row, "抖音 Cookie（登录用）")
                cookie_row = tk.Frame(frame, bg=WHITE)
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
                text_wrap = tk.Frame(
                    cookie_row, bg=WHITE, highlightbackground=LINE, highlightthickness=1, bd=0
                )
                text_wrap.pack(side="left", fill="x", expand=True)
                cookie_text = tk.Text(
                    text_wrap,
                    height=4,
                    width=36,
                    wrap="word",
                    relief="flat",
                    bd=0,
                    highlightthickness=0,
                    bg=WHITE,
                    fg=TEXT,
                    insertbackground=TEXT,
                    font=(FONT, 10),
                )
                cookie_text.pack(fill="both", expand=True, padx=8, pady=6)
                cookie_text.insert("1.0", str(current.get(key, "") or ""))
                bind_context_menu(cookie_text)
                text_widgets[key] = cookie_text
                continue

            row = tk.Frame(frame, bg=WHITE)
            row.pack(fill="x", pady=4)
            if kind == "bool":
                clean_label = label.replace("（开/关）", "")
                add_label(row, clean_label)
                var = tk.BooleanVar(value=bool(current.get(key)))
                ToggleSwitch(row, var).pack(side="right")
                variables[key] = var
            elif kind == "int" and key in _INT_SETTING_LABELS:
                add_label(row, _INT_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "")))
                wrap, _e = _entry(row, variable=var, width=12)
                wrap.pack(side="right")
                variables[key] = var
            elif kind == "str" and key in _STR_SETTING_LABELS:
                add_label(row, _STR_SETTING_LABELS[key])
                var = tk.StringVar(value=str(current.get(key, "") or ""))
                wrap, _e = _entry(row, variable=var, width=30)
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
                    wrap.pack(side="right", padx=(0, 8))
                else:
                    wrap.pack(side="right")
            # 其余没列进大白话清单的项不在界面出现，原值保留不动

        bottom = tk.Frame(window, bg=WHITE)
        bottom.pack(side="bottom", fill="x", padx=16, pady=12)

        def save():
            raw = {key: var.get() for key, var in variables.items()}
            for key, widget in text_widgets.items():
                raw[key] = widget.get("1.0", "end-1c")
            updates = coerce_settings(raw, current)
            self._submit(self._apply_settings(updates))
            window.destroy()
            self.status_var.set("设置已保存，马上生效。")
            self.folder_label.configure(text=_short(self._folder_text(), 44))
            # 深色模式开关变了就当场换色（值已经跟着设置一起存好了）
            if "dark_mode" in updates and bool(updates["dark_mode"]) != self.dark_mode:
                self._apply_theme(bool(updates["dark_mode"]))

        _primary_button(bottom, "保存设置", save, padx=26).pack(side="right")
        _outline_button(bottom, "取消", window.destroy).pack(side="right", padx=(0, 10))

    async def _apply_settings(self, updates: dict):
        try:
            await self.backend.apply_settings(updates)
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", f"设置保存后生效失败：{error}"))

    # ---------- 深色模式 ----------
    def _apply_theme(self, dark: bool):
        """整体换色：先换全局色板，再把已画出的控件按旧色逐个改成新色，
        最后重画列表（新画的行直接用新色板）。蓝/绿/红这些功能色两套一样，不动。"""
        target = THEMES["dark" if dark else "light"]
        source = THEMES["light" if dark else "dark"]
        mapping = {source[role]: target[role] for role in THEME_ROLES}
        # 前景色映射里去掉“表面白”：按钮上写死的白字 #FFFFFF 不能被换成深色
        fg_mapping = {k: v for k, v in mapping.items() if k != source["WHITE"]}
        for role, value in target.items():
            globals()[role] = value
        self.dark_mode = dark
        self.root.configure(bg=target["BG"])
        self._remap_widget(self.root, mapping, fg_mapping)
        self._style_tabs()
        self._refresh_list()

    def _remap_widget(self, widget, mapping: dict, fg_mapping: dict):
        for opt in (
            "bg",
            "activebackground",
            "highlightbackground",
            "highlightcolor",
            "insertbackground",
            "troughcolor",
        ):
            self._remap_option(widget, opt, mapping)
        for opt in ("fg", "activeforeground"):
            self._remap_option(widget, opt, fg_mapping)
        for child in widget.winfo_children():
            self._remap_widget(child, mapping, fg_mapping)

    @staticmethod
    def _remap_option(widget, opt: str, mapping: dict):
        try:
            current = widget.cget(opt)
        except tk.TclError:
            return
        if isinstance(current, str) and current in mapping:
            try:
                widget.configure(**{opt: mapping[current]})
            except tk.TclError:
                pass

    # ---------- 消息处理 ----------
    def _poll(self):
        try:
            while True:
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        if self.downloading:
            self._anim_tick += 1
            if self._anim_tick % 7 == 0 and self.view == "todo":
                self._refresh_list()
        self.root.after(100, self._poll)

    def _handle(self, kind: str, payload):
        if kind == "ready":
            self.status_var.set("打开好了，粘贴主播主页链接，点加载作品。")
            self.folder_label.configure(text=_short(self._folder_text(), 44))
            # 上次存的深色模式选择，开机就恢复
            saved_dark = False
            if self.backend is not None:
                try:
                    saved_dark = bool(self.backend.read_settings().get("dark_mode"))
                except Exception:
                    saved_dark = False
            if saved_dark:
                self._apply_theme(True)
            self._refresh_list()
        elif kind == "init_error":
            self.status_var.set(f"打开失败：{payload}")
            messagebox.showerror(APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "loaded":
            self._show_loading(False)
            self.todo = payload["todo"]
            self.done = payload["done"]
            self.status = {}
            self.view = "todo"
            self.page = 1
            self._update_author(payload["name"], payload["uid"], payload["total"])
            self.load_button.configure(state="normal", bg=BLUE)
            self.status_var.set(
                "加载好了。已下载的已经自动放到已完成那边，这边只剩下没下过的。"
            )
            self._refresh_list()
        elif kind == "load_error":
            self._show_loading(False)
            self.load_button.configure(state="normal", bg=BLUE)
            self.status_var.set(f"没成：{payload}")
            messagebox.showwarning(APP_TITLE, str(payload))
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event: dict):
        if event.get("event") == "status":
            self.status[event["id"]] = event["status"]
            self.status_var.set(
                f"下载中… 已完成 {len(self.done)} 个 · 未下载 {len(self.todo)} 个"
            )
            if self.view == "todo":
                self._refresh_list()
            else:
                self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            self.downloading = False
            self.download_button.configure(state="normal", bg=BLUE)
            self.stop_button.configure(state="disabled")
            if summary["stopped"]:
                text = (
                    f"已停止。下好的 {summary['ok']} 个在已完成那边，"
                    f"没下完的 {summary['remaining']} 个还留在这边。"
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
    root = tk.Tk()
    GuiApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
