"""dy 下载器 · 主版（软件界面）。

布局照定好的 v3 预览：
- 上面：主播主页链接输入框 + 粘贴 + 加载作品 + 设置
- 作者信息一行
- 未下载 / 已完成两个列表切换（带数量），下载全部 / 停止下载
- 列表每页 20 个（最新到最旧），最底下分页
- 右边状态：✓ 绿=下好了，× 红=失败，↓ 蓝=下载中，… 灰=排队

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Tkinter 本身不碰网络、不碰数据库。
"""

from __future__ import annotations

import asyncio
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from src.gui.logic import (
    PAGE_SIZE,
    SETTING_FIELDS,
    STATUS_FAIL,
    STATUS_ICON,
    STATUS_OK,
    STATUS_TEXT,
    DownloadEngine,
    coerce_settings,
    extra_text,
    paginate,
    sort_works,
    split_works,
)

APP_TITLE = "dy下载器 · 主版"


class GuiApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1060x720")
        self.root.minsize(880, 560)

        self.backend = None
        self.engine: DownloadEngine | None = None
        self.todo: list[dict] = []
        self.done: list[dict] = []
        self.status: dict[str, str] = {}
        self.view = "todo"  # 当前看哪个列表：todo / done
        self.page = 1
        self.downloading = False

        # 后台事件循环线程 + 消息队列
        self.msg: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(
            target=self._loop_main, daemon=True
        )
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
        top = ttk.Frame(self.root, padding=(10, 10, 10, 0))
        top.pack(fill="x")
        ttk.Label(top, text="主播主页链接").pack(side="left")
        self.url_var = tk.StringVar()
        url_entry = ttk.Entry(top, textvariable=self.url_var)
        url_entry.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(top, text="粘贴", command=self._paste).pack(side="left")
        self.load_button = ttk.Button(
            top, text="加载作品", command=self._load
        )
        self.load_button.pack(side="left", padx=(6, 0))
        ttk.Button(top, text="设置", command=self._open_settings).pack(
            side="left", padx=(6, 0)
        )

        author = ttk.Frame(self.root, padding=(10, 8, 10, 0))
        author.pack(fill="x")
        self.author_var = tk.StringVar(value="还没加载，先粘贴主页链接点“加载作品”")
        ttk.Label(author, textvariable=self.author_var).pack(side="left")

        bar = ttk.Frame(self.root, padding=(10, 8, 10, 0))
        bar.pack(fill="x")
        self.todo_button = ttk.Button(
            bar, text="未下载 (0)", command=lambda: self._switch_view("todo")
        )
        self.todo_button.pack(side="left")
        self.done_button = ttk.Button(
            bar, text="已完成 (0)", command=lambda: self._switch_view("done")
        )
        self.done_button.pack(side="left", padx=(8, 0))
        self.stop_button = ttk.Button(
            bar, text="停止下载", command=self._stop, state="disabled"
        )
        self.stop_button.pack(side="right")
        self.download_button = ttk.Button(
            bar, text="下载全部作品", command=self._download_all
        )
        self.download_button.pack(side="right", padx=(0, 8))

        list_frame = ttk.Frame(self.root, padding=(10, 8, 10, 0))
        list_frame.pack(fill="both", expand=True)
        columns = ("status", "type", "title", "date", "extra", "state")
        self.tree = ttk.Treeview(
            list_frame, columns=columns, show="headings", height=20
        )
        for key, text, width, stretch in (
            ("status", "", 36, False),
            ("type", "类型", 60, False),
            ("title", "标题", 460, True),
            ("date", "日期", 150, False),
            ("extra", "时长/张数", 90, False),
            ("state", "状态", 170, False),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(
                key, width=width, anchor="w", stretch=stretch
            )
        self.tree.tag_configure("ok", foreground="#16A34A")
        self.tree.tag_configure("fail", foreground="#DC2626")
        self.tree.tag_configure("downloading", foreground="#2563EB")
        self.tree.tag_configure("wait", foreground="#6B7280")
        scroll = ttk.Scrollbar(
            list_frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        pager = ttk.Frame(self.root, padding=(10, 8, 10, 0))
        pager.pack(fill="x")
        ttk.Label(pager, text=f"每页 {PAGE_SIZE} 个 · 从最新到最旧").pack(
            side="left"
        )
        self.next_button = ttk.Button(
            pager, text="下一页 ›", command=lambda: self._turn_page(1)
        )
        self.next_button.pack(side="right")
        self.page_var = tk.StringVar(value="第 1 页 / 共 1 页")
        ttk.Label(pager, textvariable=self.page_var).pack(
            side="right", padx=10
        )
        self.prev_button = ttk.Button(
            pager, text="‹ 上一页", command=lambda: self._turn_page(-1)
        )
        self.prev_button.pack(side="right")

        self.status_var = tk.StringVar(value="正在打开…")
        ttk.Label(
            self.root, textvariable=self.status_var, padding=(10, 6, 10, 10)
        ).pack(fill="x")

    # ---------- 列表显示 ----------
    def _current_list(self) -> list[dict]:
        return self.todo if self.view == "todo" else self.done

    def _refresh_counts(self):
        self.todo_button.configure(text=f"未下载 ({len(self.todo)})")
        self.done_button.configure(text=f"已完成 ({len(self.done)})")

    def _refresh_list(self):
        self._refresh_counts()
        works, self.page, total_pages = paginate(
            self._current_list(), self.page
        )
        self.page_var.set(f"第 {self.page} 页 / 共 {total_pages} 页")
        self.prev_button.configure(
            state="normal" if self.page > 1 else "disabled"
        )
        self.next_button.configure(
            state="normal" if self.page < total_pages else "disabled"
        )
        self.tree.delete(*self.tree.get_children())
        for work in works:
            work_id = str(work.get("id") or "")
            status = (
                STATUS_OK
                if self.view == "done"
                else self.status.get(work_id, "wait")
            )
            self.tree.insert(
                "",
                "end",
                iid=work_id or None,
                values=(
                    STATUS_ICON.get(status, "…"),
                    work.get("type") or "",
                    work.get("desc") or "",
                    work.get("create_time") or "",
                    extra_text(work),
                    STATUS_TEXT.get(status, ""),
                ),
                tags=(self._tag_of(status),),
            )

    @staticmethod
    def _tag_of(status: str) -> str:
        if status == STATUS_OK:
            return "ok"
        if status == STATUS_FAIL or status == "retrying":
            return "fail"
        if status == "downloading":
            return "downloading"
        return "wait"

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
        self.load_button.configure(state="disabled")
        self.status_var.set("正在加载作品…")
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
        self.download_button.configure(state="disabled")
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
        window.geometry("640x560")
        window.transient(self.root)

        canvas = tk.Canvas(window)
        scrollbar = ttk.Scrollbar(
            window, orient="vertical", command=canvas.yview
        )
        frame = ttk.Frame(canvas, padding=10)
        frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        variables: dict[str, tk.Variable] = {}
        for row, (key, label, kind) in enumerate(SETTING_FIELDS):
            ttk.Label(frame, text=label).grid(
                row=row, column=0, sticky="w", pady=3
            )
            if kind == "bool":
                var = tk.BooleanVar(value=bool(current.get(key)))
                widget = ttk.Checkbutton(
                    frame, variable=var, text="开 / 关"
                )
            elif kind == "int":
                var = tk.StringVar(value=str(current.get(key, "")))
                widget = ttk.Entry(frame, textvariable=var, width=42)
            else:
                var = tk.StringVar(value=str(current.get(key, "") or ""))
                widget = ttk.Entry(frame, textvariable=var, width=42)
            widget.grid(row=row, column=1, sticky="w", padx=8, pady=3)
            variables[key] = var

        def save():
            raw = {key: var.get() for key, var in variables.items()}
            updates = coerce_settings(raw, current)
            self._submit(self._apply_settings(updates))
            window.destroy()
            self.status_var.set("设置已保存，马上生效。")

        ttk.Button(window, text="保存设置", command=save).pack(
            side="bottom", pady=8
        )

    async def _apply_settings(self, updates: dict):
        try:
            await self.backend.apply_settings(updates)
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", f"设置保存后生效失败：{error}"))

    # ---------- 消息处理 ----------
    def _poll(self):
        try:
            while True:
                kind, payload = self.msg.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _handle(self, kind: str, payload):
        if kind == "ready":
            self.status_var.set("打开好了，粘贴主播主页链接，点加载作品。")
        elif kind == "init_error":
            self.status_var.set(f"打开失败：{payload}")
            messagebox.showerror(APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "loaded":
            self.todo = payload["todo"]
            self.done = payload["done"]
            self.status = {}
            self.view = "todo"
            self.page = 1
            name = payload["name"] or "（没拿到昵称）"
            self.author_var.set(
                f"{name}    作品共 {payload['total']} 个    "
                f"未下载 {len(self.todo)} 个 · 已完成 {len(self.done)} 个"
            )
            self.load_button.configure(state="normal")
            self.status_var.set(
                "加载好了。已下载的已经自动放到已完成那边，"
                "这边只剩下没下过的。"
            )
            self._refresh_list()
        elif kind == "load_error":
            self.load_button.configure(state="normal")
            self.status_var.set(f"没成：{payload}")
            messagebox.showwarning(APP_TITLE, str(payload))
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event: dict):
        if event.get("event") == "status":
            self.status[event["id"]] = event["status"]
            done_count = len(self.done)
            self.status_var.set(
                f"下载中… 已完成 {done_count} 个 · 未下载 {len(self.todo)} 个"
            )
            if self.view == "todo":
                self._refresh_list()
            else:
                self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            self.downloading = False
            self.download_button.configure(state="normal")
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
    try:
        ttk.Style(root).theme_use("clam")
    except tk.TclError:
        pass
    GuiApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
