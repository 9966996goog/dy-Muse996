# -*- coding: utf-8 -*-
"""点击版界面（主版 v5.8.1003）：把命令菜单换成鼠标点击。

原版下载逻辑原封不动：本文件只做界面层的事——按钮、粘贴框、
文件选择框、文字日志区。下载仍走原版 TikTok 引擎（账号作品 /
直播拉流 / 合集作品），并发、分页、重试、跳过已下载、文件命名、
默认画质等全部沿用原版设置与代码，本文件不改任何引擎文件。

引擎跑在后台线程的事件循环里，窗口不卡；「停止」取消当前任务，
停了之后可以再开始下一次。没有进度条：原版命令窗口里给人看的
文字输出原样显示在日志区（引擎以 server_mode=True 构造，关掉的
只是富文本进度条的绘制，下载本身走同一条代码路径）。

文件用点击版自己的桌面「抖音下载器点击版」文件夹
（src/app_paths.py）：exe 放哪都用这一套 Cookie、下载记录、
设置和下载目录，跟主聊天版完全分开，不在 exe 旁边另建
Volume；旧版在 exe 旁边生成的 Volume 会自动搬/合并过去，
不覆盖已有的。点击版 Cookie 为空时，每次启动都会从主
聊天版/旧位置只补一份 Cookie 过来，免得重填。
"""

import asyncio
import json
import queue
import re
import threading
from pathlib import Path
from time import localtime, strftime

from ..interface import API, CollectsMix
from ..translation import _
from .main_terminal import TikTok

__all__ = [
    "ClickCore",
    "GuiConsole",
    "run_click",
    "parse_links_text",
    "extract_account_url",
    "format_cookie_text",
    "window_size",
    "load_dark_mode",
    "save_dark_mode",
    "THEMES",
    "enable_dpi_awareness",
]

# 构建标识：窗口标题和启动日志都带上，用户一眼能确认
# 开的是不是最新版，不会跟旧 exe 混淆
BUILD_LABEL = "12月15日优化版"

# 深色默认开；用户在设置页关掉后记住选择，下次按他的选择打开。
THEMES = {
    True: {
        "bg": "#202124", "surface": "#2B2C30", "input": "#17181A",
        "fg": "#E8EAED", "sub": "#B0B3B8", "border": "#4A4D52",
        "button": "#34363B", "button_active": "#41444B",
        "tab": "#2B2C30", "selected": "#3A3D42", "disabled": "#777C84",
    },
    False: {
        "bg": "#F5F5F5", "surface": "#FFFFFF", "input": "#FFFFFF",
        "fg": "#262626", "sub": "#6B7280", "border": "#D4D4D4",
        "button": "#FFFFFF", "button_active": "#EEEEEE",
        "tab": "#E9E9E9", "selected": "#FFFFFF", "disabled": "#B9C6E4",
    },
}


def _settings_path() -> Path:
    from ..app_paths import app_home

    return app_home() / "Volume" / "settings.json"


def _read_settings_file(path: Path) -> dict:
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            data = json.loads(path.read_text(encoding=encoding))
        except (OSError, ValueError, UnicodeError):
            continue
        return data if isinstance(data, dict) else {}
    return {}


def load_dark_mode(path: Path | None = None) -> bool:
    """没设置过默认深色；明确关掉过才用浅色。"""
    try:
        data = _read_settings_file(path or _settings_path())
    except Exception:
        return True
    return data.get("dark_mode") is not False


def save_dark_mode(enabled: bool, path: Path | None = None) -> None:
    """把深色选择写回设置文件，其他设置原样保留。"""
    target = path or _settings_path()
    data = _read_settings_file(target)
    data["dark_mode"] = bool(enabled)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8-sig"
    )

def enable_dpi_awareness() -> int | None:
    """声明 DPI 感知，避免 Windows 缩放把窗口拉伸糊。

    优先 Per-Monitor V2，其次 Per-Monitor/System；返回系统 DPI，
    拿不到返回 None。非 Windows 或调用失败都不影响打开窗口。
    """
    import sys

    if sys.platform != "win32":
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        try:
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                pass
            else:
                raise OSError
        except Exception:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                user32.SetProcessDPIAware()
        try:
            return int(user32.GetDpiForSystem())
        except Exception:
            return 96
    except Exception:
        return None


# 下载规则的键（与原版「下载规则设置」完全一致）
RULE_BOOL_KEYS = (
    "live_folder_music",
    "video_root_mode",
    "folder_show_date",
    "folder_show_type",
    "folder_show_title",
    "folder_show_id",
    "file_show_date",
    "file_show_type",
    "file_show_author",
    "file_show_title",
    "file_show_id",
)

# 删除作者记录时来源的展示顺序（与原版一致）
SOURCE_ORDER = ["账号作品", "收藏作品", "收藏夹", "合集作品", "链接作品", ""]


def _now() -> str:
    return strftime("%H:%M:%S", localtime())


def parse_links_text(text: str) -> str:
    """粘贴进来的整段分享文字原样交给原版链接提取器处理，
    这里只去掉首尾空白（原版在命令窗口里输入的也是整段文字）。"""
    return (text or "").strip()


_URL_RE = re.compile(r"https?://[^\s，。；、）)】》\"'<>]+")
_USER_ID_RE = re.compile(r"/user/([A-Za-z0-9_\-]+)")


def extract_account_url(text: str) -> str:
    """从粘贴内容里认出账号主页链接：整段分享文字里把链接
    抠出来存，免得把一整段话存进设置文件。认不出链接时
    返回空字符串。"""
    match = _URL_RE.search(text or "")
    if not match:
        return ""
    return match.group(0).rstrip(".,;:!?。，；：！？、")


def format_cookie_text(value) -> str:
    """把已保存的 Cookie 显示成设置页框里能看的字符串。

    原版存法有两种：字典转成 a=b; c=d，字符串原样显示。
    这是用户自己电脑上自己的 Cookie，设置页就该让他看见
    真东西；日志和诊断里仍然绝不记录这个值。
    """
    if isinstance(value, dict):
        return "; ".join(
            f"{key}={item}"
            for key, item in value.items()
            if item is not None and str(item) != ""
        )
    if isinstance(value, str):
        return value.strip()
    return ""


_SESSION_COOKIE_RE = re.compile(r"(?:^|[;\s])sessionid_ss\s*=\s*([^;\s]+)")


def cookie_text_has_session(text: str) -> bool:
    match = _SESSION_COOKIE_RE.search(text or "")
    return bool(match and match.group(1).strip())


def _account_key(url: str) -> str:
    """判重用的键：主页链接里的账号 ID 优先（带不带参数、
    末尾斜杠都算同一个账号），没有 ID 就用链接本身。"""
    match = _USER_ID_RE.search(url or "")
    if match:
        return f"user:{match.group(1)}"
    return (url or "").strip().rstrip("/").lower()


def _plain(args) -> str:
    text = " ".join(str(a) for a in args)
    if "[" in text and "]" in text:
        # 去掉 rich 标记（如 [bold]），取纯文字显示
        try:
            from rich.text import Text

            return Text.from_markup(text).plain
        except Exception:
            return text
    return text


class GuiConsole:
    """代替命令窗口的控制台：原版代码往控制台打印的文字，
    转发到窗口日志区；原版需要人输入的地方（极少数，如文件被
    占用时问是否重试）弹出点击对话框。"""

    def __init__(self, core: "ClickCore"):
        self._core = core

    # 原版保存设置时顺手打印的确认话，点击版自己会报结果，
    # 再显示一遍只会让日志看起来像在自言自语
    _QUIET_LINES = {
        "保存配置成功！",
        "修改设置成功！",
        # 原版内部参数生成方式的提示，每次打开都刷一行，
        # 对用户没有任何用，挡掉；真加载失败的错误不挡
        "encipher.py 未加载，将使用内置参数生成代码！",
        # 原版说明书式提示：点击版自己会用大白话报状态，
        # 这些重复确认只会让日志看起来像在念说明书
        "创建默认配置文件 settings.json 成功！",
        "请参考项目文档的快速入门部分，设置 Cookie 后重新运行程序！",
        "建议根据实际使用需求修改配置文件 settings.json！",
        "配置文件 cookie 参数未设置，抖音平台功能可能无法正常使用",
        "配置文件 cookie_tiktok 参数未设置，TikTok 平台功能可能无法正常使用",
        "当前 抖音 Cookie 已登录",
        "写入 抖音 Cookie 成功！",
        "开始提取作品数据",
    }

    # 内部话日志：整行挡掉（带数量的那种按开头认）
    _QUIET_PREFIXES = (
        "筛选处理后作品数量",
    )

    # 已下载跳过的逐条日志：更新保存账号时几十条刷满屏，
    # 汇总数在每批结束时本来就会报（跳过视频作品 N 个），
    # 逐条的就不再显示；下载成功的逐条保留
    _SKIP_MARKERS = (
        "存在下载记录或文件已存在，跳过下载",
        "存在下载记录，跳过下载",
        "文件已存在，跳过下载",
        "已有下载记录，跳过背景音乐",
    )

    def _forward(self, args):
        text = _plain(args)
        if text.strip() in self._QUIET_LINES:
            return
        if text.strip().startswith(self._QUIET_PREFIXES):
            return
        if any(marker in text for marker in self._SKIP_MARKERS):
            return
        self._core.log(text)

    def print(self, *args, **kwargs):
        self._forward(args)

    def info(self, *args, **kwargs):
        self._forward(args)

    def warning(self, *args, **kwargs):
        self._forward(args)

    def error(self, *args, **kwargs):
        self._forward(args)

    def debug(self, *args, **kwargs):
        pass

    def input(self, prompt="", *args, **kwargs):
        return self._core.ask_input(str(prompt))


class ClickCore:
    """点击版业务核心：持有原版 app 与引擎，处理窗口的全部操作。

    不涉及窗口控件，可独立测试。所有引擎调用都在后台线程的
    事件循环里执行，与原版终端模式共用同一套对象归属。
    """

    def __init__(self, app_factory=None, cookie_recoverer=None):
        # 测试注入点：替换真实 app 构造方式，生产环境为 None
        self._app_factory = app_factory
        # 测试注入点：替换「自动找回 Cookie」的搜索实现
        self._cookie_recoverer = cookie_recoverer
        self.events: queue.Queue = queue.Queue()
        self.app = None
        self.engine = None
        self.console = GuiConsole(self)
        self._thread = None
        self._loop = None
        self._job_task = None
        self._job_title = ""
        self._stop_requested = threading.Event()
        self._job_finished = threading.Event()
        self._job_finished.set()
        self._shutdown = threading.Event()
        self.ready = False

    # ---------- 与窗口通信 ----------

    def log(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            self.events.put(("log", f"[{_now()}] {line}"))

    def _emit(self, kind, payload=None) -> None:
        self.events.put((kind, payload))

    def feedback(self, target: str, text: str) -> None:
        """把结果显示在用户当前那一页，而不是只写进下载页日志。"""
        self._emit("feedback", (target, text))

    def ask(self, kind, payload):
        """向窗口提一个需要点击回答的问题，阻塞等回答（和原版
        在命令窗口等输入一样）。点「停止」时中断等待。"""
        answer = {}
        done = threading.Event()
        self.events.put((kind, (payload, answer, done)))
        while not done.wait(0.2):
            if self._stop_requested.is_set() or self._shutdown.is_set():
                raise asyncio.CancelledError()
        return answer.get("value")

    def ask_input(self, prompt: str) -> str:
        value = self.ask("ask_input", prompt)
        return "" if value is None else str(value)

    # ---------- 启动 / 关闭 ----------

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._thread_main, name="dy-click-engine", daemon=True
        )
        self._thread.start()

    def _thread_main(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except Exception as error:  # noqa: BLE001 - 要让窗口看到原因
            self._emit("fatal", str(error))
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _serve(self) -> None:
        if self._app_factory is not None:
            self.app = self._app_factory()
        else:
            from .TikTokDownloader import TikTokDownloader

            self.app = TikTokDownloader()
        # 控制台换成窗口日志：settings / cookie 在 app 构造时
        # 拿的是旧控制台，一并换掉；之后 parameter、logger、
        # 引擎拿到的都是窗口日志，与原版打印内容一致
        self.app.console = self.console
        self.app.settings.console = self.console
        self.app.cookie.console = self.console
        async with self.app:
            # 不打印原版命令窗口那套英文横幅/项目地址：窗口标题
            # 已经写清是什么软件，日志里再来一遍只会显得怪
            self.app.check_config()
            await self.app.check_settings(False)
            await self._skip_disclaimer()
            self._build_engine()
            self.ready = True
            self.log(
                f"准备好了（{BUILD_LABEL}）。粘贴链接点「开始」就能下载。"
            )
            try:
                from ..app_paths import last_cookie_result

                cookie_result = last_cookie_result() or {}
            except Exception:
                cookie_result = {}
            if cookie_result.get("found"):
                self.log("Cookie 已自动补上，不用重新填。")
            elif not self.app.parameter.cookie_state:
                self.log(
                    "还没找到现成 Cookie。去「设置」页点"
                    "「自动找回 Cookie」，或粘贴后保存。"
                )
            self._emit("ready", self.status())
            # 等窗口关闭信号；任务由 submit() 往这个循环里投递
            while not self._shutdown.is_set():
                await asyncio.sleep(0.2)
            if self._job_task and not self._job_task.done():
                self._job_task.cancel()
                try:
                    await self._job_task
                except (asyncio.CancelledError, Exception):
                    pass
        API._web_progress_hook = None

    async def _skip_disclaimer(self) -> None:
        # 点击版不弹免责声明：全新配置和老配置（Disclaimer=0）
        # 都直接视为已同意并写回，打开直接进主界面
        if not self.app.config.get("Disclaimer"):
            await self.app.database.update_config_data("Disclaimer", 1)
            self.app.config["Disclaimer"] = 1

    def shutdown(self) -> None:
        self._shutdown.set()
        self._stop_requested.set()

    def _build_engine(self) -> None:
        # server_mode=True 只关掉富文本进度条绘制（改用空进度
        # 对象），下载代码路径、并发与原版命令窗口完全相同
        self.engine = TikTok(
            self.app.parameter,
            self.app.database,
            server_mode=True,
        )
        API._web_progress_hook = self._on_progress

    def _on_progress(self, text, count, page) -> None:
        self.log(f"正在获取{text}数据（已获取 {count} 条，第 {page} 页）")

    async def _refresh_engine(self) -> None:
        """配置变更后与原版一致：重读配置并重建引擎，立即生效。"""
        await self.app.check_settings()
        self._build_engine()

    def _current_cookie_text(self) -> str:
        parameter = getattr(self.app, "parameter", None)
        dict_text = format_cookie_text(
            getattr(parameter, "cookie_dict", None)
        )
        str_text = format_cookie_text(getattr(parameter, "cookie_str", ""))
        if dict_text and str_text and str_text not in dict_text:
            return f"{dict_text}; {str_text}"
        return dict_text or str_text

    def status(self) -> dict:
        parameter = self.app.parameter
        download_dir = parameter.root.joinpath(parameter.folder_name)
        cookie_text = self._current_cookie_text()
        return {
            "cookie_state": bool(parameter.cookie_state),
            # 只认带 sessionid_ss 且值非空的：残缺 Cookie 显示
            # “已保存”会误导用户，下载时又提示未登录
            "cookie_saved": cookie_text_has_session(cookie_text),
            # 设置页输入框直接显示已保存的 Cookie 本身，
            # 状态写已保存、框里却空着，用户看着就是没存
            "cookie_text": cookie_text,
            "root": str(download_dir),
            "dark_mode": getattr(parameter, "dark_mode", True) is not False,
            "record": bool(self.app.config.get("Record")),
            "logger": bool(self.app.config.get("Logger")),
            "accounts_count": len(parameter.accounts_urls),
            "mix_count": len(parameter.mix_urls),
        }

    # ---------- 任务投递 / 停止 ----------

    def submit(self, title: str, coro_factory, quiet: bool = False) -> tuple[bool, str]:
        if not self.ready:
            return False, "程序还在准备，稍等一下再点。"
        if self._job_task and not self._job_finished.is_set():
            return False, "已有任务正在进行，等它完成或先点「停止」。"
        self._stop_requested.clear()
        self._job_finished.clear()
        self._job_title = title

        async def runner():
            if not quiet:
                self._emit("job", (True, title, None))
            success = True
            try:
                # 任务返回 False 表示没做成（链接不对、没保存等），
                # 不能再报「已完成」误导用户
                if await coro_factory() is False:
                    success = False
                    if not quiet:
                        self.log(f"「{title}」没有完成，看上面提示。")
                elif not quiet:
                    self.log(f"「{title}」已完成。")
            except asyncio.CancelledError:
                success = False
                self.log(
                    "已停止。已经下载好的文件不会白下，"
                    "下次下载时会自动跳过它们。"
                )
            except Exception as error:  # noqa: BLE001 - 窗口要看到原因
                success = False
                self.log(f"出错：{error}")
            finally:
                # 任务结束（尤其被停止）后重建引擎，下一次开始
                # 时状态干净；这不影响已保存的设置与下载记录
                try:
                    self._build_engine()
                except Exception:
                    pass
                self._job_finished.set()
                if not quiet:
                    self._emit("job", (False, title, success))
                self._emit("ready", self.status())

        self._job_task = asyncio.run_coroutine_threadsafe(
            runner(), self._loop
        )
        return True, ""

    def stop(self) -> None:
        self._stop_requested.set()
        if self._job_task and not self._job_task.done():
            self._job_task.cancel()

    @property
    def running(self) -> bool:
        return bool(self._job_task and not self._job_finished.is_set())

    # ---------- 账号作品 ----------

    async def job_account_link(self, text: str) -> bool:
        url = parse_links_text(text)
        if not url:
            self.log("先把账号主页链接粘贴进来，再点开始。")
            return False
        links = await self.engine.links.run(url, "user")
        if not links:
            # 链接认不出是账号主页：不自动保存，免得污染列表
            self.log("没认出这是账号主页链接，检查一下链接再试。")
            return False
        # 认出是账号主页就自动存进保存账号列表，再开始下载；
        # 下载失败也保留，之后能在保存页一键重试或删掉。
        # 自动保存出问题不挡这次下载。备注昵称等下载完再补，
        # 不在下载前多发一次请求拖慢开始。
        try:
            await self._auto_save_account(links)
        except asyncio.CancelledError:
            raise
        except Exception:
            self.log("自动保存账号失败，不影响这次下载。")
        await self.engine._TikTok__account_detail_handle(links, False)
        try:
            await self._fill_empty_marks(
                {f"user:{str(i).strip()}" for i in links}
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        return True

    async def job_account_saved(self) -> bool:
        rows = self.list_saved_accounts()
        if not rows:
            self.log(
                "还没有保存账号。粘贴主播主页链接下载一次，"
                "就会自动存好；也可以去「保存账号」页手动保存。"
            )
            return False
        if not any(row["enable"] for row in rows):
            names = "、".join(row["mark"] or row["url"] for row in rows)
            self.log(
                f"保存的账号都是停用状态，这次没有下载：{names}。"
                "去「保存账号」页点选一个，点「下载这个主播」就会启用他。"
            )
            return False
        disabled = [r for r in rows if not r["enable"]]
        if disabled:
            names = "、".join(r["mark"] or r["url"] for r in disabled)
            self.log(f"有 {len(disabled)} 个保存的账号是停用状态，这次跳过：{names}")
        await self.engine.account_detail_batch()
        # 备注为空的下载完再补昵称，不挡下载开始
        try:
            await self._fill_empty_marks()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        return True

    async def job_account_saved_one(self, url: str) -> bool:
        # 只下载选中的这一个已保存主播：与原版批量下载里处理
        # 单个账号完全同一条路径，保存时的备注/日期等设置照样生效
        if not (url or "").strip():
            self.log("先在「保存账号」列表里点选一个主播，再点「下载这个主播」。")
            return False
        entry = None
        data = self.app.settings.read()
        for item in data.get("accounts_urls") or []:
            if (
                isinstance(item, dict)
                and str(item.get("url") or "").strip() == url.strip()
            ):
                entry = item
                break
        if entry is None:
            self.log("这个主播已经不在保存列表里了，刷新列表再选一次。")
            self._emit("saved_accounts", self.list_saved_accounts())
            return False
        if not entry.get("enable", True):
            # 用户都点选他下载了，意思很明确：直接启用，不让他
            # 去改设置文件找一个界面上根本没有的开关
            entry["enable"] = True
            data["accounts_urls"] = [
                entry if item is entry else item
                for item in data.get("accounts_urls") or []
            ]
            self.app.settings.update(data)
            self._sync_saved_accounts()
            self._emit("saved_accounts", self.list_saved_accounts())
            name = str(entry.get("mark") or "").strip()
            self.log(f"「{name or url}」原来是停用状态，已启用并开始下载。")
        sec_user_id = await self.engine.check_sec_user_id(url, False)
        if not sec_user_id:
            self.log("没认出这个保存账号的主页链接，可能链接已经失效。")
            return False
        await self.engine.deal_account_detail(
            1,
            **{k: v for k, v in entry.items() if k != "url"},
            sec_user_id=sec_user_id,
            tiktok=False,
        )
        if not str(entry.get("mark") or "").strip():
            try:
                await self._fill_empty_marks({_account_key(url)})
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        return True

    # ---------- 保存账号（原版 accounts_urls，点选管理） ----------

    def list_saved_accounts(self) -> list[dict]:
        """列出设置文件里已保存的账号（包括以前手改设置文件
        存的）。默认那条空链接不算。"""
        data = self.app.settings.read()
        rows = []
        for item in data.get("accounts_urls") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            rows.append(
                {
                    "mark": str(item.get("mark") or "").strip(),
                    "url": url,
                    "enable": bool(item.get("enable", True)),
                }
            )
        return rows

    def _sync_saved_accounts(self) -> None:
        """保存列表改完马上同步到引擎，不用重读全部设置、
        不用关掉网络连接重建引擎（以前存个账号就重建一遍，
        又慢又怪）。"""
        from types import SimpleNamespace

        data = self.app.settings.read()
        synced = [
            SimpleNamespace(
                mark=item.get("mark", ""),
                url=str(item["url"]).strip(),
                # 旧保存账号 tab 可能是空的，按默认 post 同步，
                # 不让原版校验每次下载都报 tab 设置错误
                tab=str(item.get("tab") or "").strip() or "post",
                earliest=item.get("earliest", ""),
                latest=item.get("latest", ""),
                enable=True,
            )
            for item in data.get("accounts_urls") or []
            if isinstance(item, dict)
            and str(item.get("url") or "").strip()
            and item.get("enable", True)
        ]
        self.app.parameter.accounts_urls = synced
        if self.engine is not None:
            self.engine.accounts = synced

    async def job_save_account(self, text: str, mark: str = "") -> bool:
        if not extract_account_url(text):
            message = "没认出链接。把主播主页链接粘贴进来，再点「保存账号」。"
            self.log(message)
            self.feedback("saved", message)
            return False
        # 跟下载时一样先认清是不是账号主页：作品/合集链接
        # 不能存进账号列表，短链也统一成主页链接免得重复存
        links = await self.engine.links.run(parse_links_text(text), "user")
        if not links:
            message = "没认出这是账号主页链接，没有保存。检查一下链接再试。"
            self.log(message)
            self.feedback("saved", message)
            return False
        sec_user_id = str(links[0]).strip()
        url = f"https://www.douyin.com/user/{sec_user_id}"
        if not (mark or "").strip():
            mark = await self._nickname_if_needed(url, sec_user_id=sec_user_id)
        await self._store_saved_account(url, mark=mark)
        return True

    async def _auto_save_account(self, links: list) -> None:
        """粘贴主页链接下载时自动保存这些主播。

        统一存主页链接，同一个主播不管用短链还是主页链接
        下，都去重成一份。备注昵称下载完再补，不拖慢开始。
        """
        for sec_user_id in links:
            sec_user_id = str(sec_user_id).strip()
            if sec_user_id:
                await self._store_saved_account(
                    f"https://www.douyin.com/user/{sec_user_id}",
                    auto=True,
                )

    def _find_saved_account(self, url: str) -> dict | None:
        key = _account_key(url)
        data = self.app.settings.read()
        for item in data.get("accounts_urls") or []:
            if isinstance(item, dict) and _account_key(
                str(item.get("url") or "")
            ) == key:
                return item
        return None

    async def _fetch_nickname(self, sec_user_id: str) -> str:
        """用原版账号信息接口拿主播昵称；拿不到返回空，不报错。"""
        sec_user_id = (sec_user_id or "").strip()
        if not sec_user_id:
            return ""
        try:
            info = await asyncio.wait_for(
                self.engine.get_user_info_data(
                    False, sec_user_id=sec_user_id
                ),
                timeout=15,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return ""
        if isinstance(info, dict):
            return str(info.get("nickname") or "").strip()
        return ""

    async def _nickname_if_needed(
        self, url: str, sec_user_id: str = ""
    ) -> str:
        """需要自动备注时才去拿昵称：新账号、或已保存但备注
        为空时。已有备注不拿、更不覆盖。"""
        existing = self._find_saved_account(url)
        if existing is not None and str(existing.get("mark") or "").strip():
            return ""
        if not sec_user_id:
            match = _USER_ID_RE.search(url or "")
            sec_user_id = match.group(1) if match else ""
        if not sec_user_id:
            try:
                sec_user_id = await self.engine.check_sec_user_id(url, False)
            except asyncio.CancelledError:
                raise
            except Exception:
                return ""
        return await self._fetch_nickname(sec_user_id)

    async def _fill_empty_marks(self, only_keys=None) -> None:
        """给备注为空的已保存账号补主播昵称（下载完再补）。

        几个账号一起补时只写一次设置、只同步一次，不再
        一个账号重建一遍引擎。已有备注绝不覆盖，拿不到
        昵称就空着，不报错。
        """
        targets = [
            row
            for row in self.list_saved_accounts()
            if row["enable"]
            and not row["mark"]
            and (only_keys is None or _account_key(row["url"]) in only_keys)
        ]
        if not targets:
            return
        nicknames = {}
        for row in targets:
            nickname = await self._nickname_if_needed(row["url"])
            if nickname:
                nicknames[_account_key(row["url"])] = nickname
        if not nicknames:
            return
        data = self.app.settings.read()
        accounts = data.get("accounts_urls") or []
        changed = []
        for item in accounts:
            if not isinstance(item, dict):
                continue
            key = _account_key(str(item.get("url") or ""))
            if key in nicknames and not str(item.get("mark") or "").strip():
                item["mark"] = nicknames[key]
                changed.append(nicknames[key])
        if not changed:
            return
        data["accounts_urls"] = accounts
        self.app.settings.update(data)
        self._sync_saved_accounts()
        self._emit("saved_accounts", self.list_saved_accounts())
        self.log("已保存主播：" + "、".join(changed))

    async def _store_saved_account(
        self, url: str, mark: str = "", auto: bool = False
    ) -> None:
        data = self.app.settings.read()
        accounts = [
            item
            for item in (data.get("accounts_urls") or [])
            if isinstance(item, dict) and str(item.get("url") or "").strip()
        ]
        key = _account_key(url)
        for item in accounts:
            if _account_key(str(item.get("url") or "")) == key:
                changed = False
                # 老账号 tab 存的是空的，顺手补成默认 post，
                # 免得每次下载都报 tab 参数设置错误
                if not str(item.get("tab") or "").strip():
                    item["tab"] = "post"
                    changed = True
                mark_filled = bool(
                    (mark or "").strip()
                    and not str(item.get("mark") or "").strip()
                )
                if mark_filled:
                    item["mark"] = mark.strip()
                    changed = True
                if changed:
                    data["accounts_urls"] = accounts
                    self.app.settings.update(data)
                    self._sync_saved_accounts()
                    self._emit("saved_accounts", self.list_saved_accounts())
                if mark_filled:
                    message = f"已保存主播：{mark.strip()}"
                    self.log(message)
                    self.feedback("saved", message)
                    return
                name = str(item.get("mark") or "").strip()
                message = f"已保存过{f'：{name}' if name else ''}。"
                self.log(message)
                self.feedback("saved", message)
                return
        accounts.append(
            {
                "mark": (mark or "").strip(),
                "url": url,
                # tab 写默认 post，写空原版每次下载都报设置错误
                "tab": "post",
                "earliest": "",
                "latest": "",
                "enable": True,
            }
        )
        data["accounts_urls"] = accounts
        self.app.settings.update(data)
        self._sync_saved_accounts()
        self._emit("saved_accounts", self.list_saved_accounts())
        name = (mark or "").strip()
        message = f"已保存主播{f'：{name}' if name else ''}。"
        self.log(message)
        self.feedback("saved", message)

    async def job_delete_saved_account(self, url: str) -> bool:
        data = self.app.settings.read()
        accounts = data.get("accounts_urls") or []
        kept = []
        removed = None
        for item in accounts:
            if (
                removed is None
                and isinstance(item, dict)
                and str(item.get("url") or "").strip() == (url or "").strip()
            ):
                removed = item
                continue
            kept.append(item)
        if removed is None:
            message = "这个账号已经不在保存列表里了。"
            self.log(message)
            self.feedback("saved", message)
            self._emit("saved_accounts", self.list_saved_accounts())
            return False
        data["accounts_urls"] = kept
        self.app.settings.update(data)
        self._sync_saved_accounts()
        self._emit("saved_accounts", self.list_saved_accounts())
        name = str(removed.get("mark") or "").strip()
        message = (
            f"已删除保存的账号{f'「{name}」' if name else ''}，"
            "已经下载好的作品不会受影响。"
        )
        self.log(message)
        self.feedback("saved", message)
        return True

    async def job_account_txt(self, path: str) -> bool:
        text = self._read_txt(path)
        if text is None:
            return False
        return await self._from_txt(
            text,
            type_="user",
            error="文本文档里没认出账号主页链接，检查一下文件内容。",
            callback=self.engine._TikTok__account_detail_handle,
        )

    # ---------- 合集作品 ----------

    async def job_mix_link(self, text: str) -> bool:
        url = parse_links_text(text)
        if not url:
            self.log("先把合集或作品链接粘贴进来，再点开始。")
            return False
        mix_id, ids = await self.engine.links.run(url, type_="mix")
        if not ids:
            self.log("没认出这是合集或作品链接，检查一下链接再试。")
            return False
        await self.engine._TikTok__mix_handle(mix_id, ids)
        return True

    async def job_mix_saved(self) -> bool:
        if not getattr(self.app.parameter, "mix_urls", None):
            self.log(
                "还没有保存合集。这个入口用的是以前在设置里存好的合集，"
                "没存过就用「粘贴合集或作品链接」或「从我收藏的合集里选」。"
            )
            return False
        await self.engine.mix_batch()
        return True

    async def job_mix_txt(self, path: str) -> bool:
        text = self._read_txt(path)
        if text is None:
            return False
        return await self._from_txt(
            text,
            type_="mix",
            error="文本文档里没认出合集或作品链接，检查一下文件内容。",
            callback=self.engine._TikTok__mix_handle,
        )

    async def job_mix_collection(self) -> bool:
        # 原版「获取当前账号收藏合集列表」，选序号改成点选
        if not self.app.parameter.cookie_state:
            self.log("Cookie 还没保存或已失效，先去「设置」页保存 Cookie。")
            return False
        data = await CollectsMix(self.app.parameter).run()
        if not any(data):
            self.log("没有获取到收藏合集列表。")
            return False
        data = self.engine.extractor.extract_mix_collect_info(data)
        picked = self.ask(
            "pick_mix", [str(i.get("title") or i.get("id") or "") for i in data]
        )
        if not picked:
            self.log("没有选择合集，已取消。")
            return False
        ids = [data[i]["id"] for i in picked if 0 <= i < len(data)]
        if not ids:
            return False
        await self.engine._TikTok__mix_handle(True, ids)
        return True

    # ---------- 直播拉流地址 ----------

    async def job_live_link(self, text: str) -> bool:
        url = parse_links_text(text)
        if not url:
            self.log("先把直播链接粘贴进来，再点开始。")
            return False
        ids = await self.engine.links.run(url, type_="live")
        if not ids:
            self.log("没认出这是直播链接，检查一下链接再试。")
            return False
        live_data = [await self.engine.get_live_data(i) for i in ids]
        live_data = await self.engine.extractor.run(live_data, None, "live")
        if not [i for i in live_data if i]:
            self.log("没拿到直播信息，可能直播已经结束或链接不对。")
            return False
        tasks = []
        for item in live_data:
            if not item:
                continue
            self.log(f"直播标题: {item['title']}")
            self.log(f"主播昵称: {item['nickname']}")
            self.log(f"在线观众: {item['user_count_str']}")
            self.log(f"观看次数: {item['total_user_str']}")
            if item["status"] == 4:
                self.log("当前直播已结束！")
                continue
            self.log("FLV 拉流地址: ")
            for i, (k, v) in enumerate(item["flv_pull_url"].items(), start=1):
                self.log(f"{i} {k} {v}")
            self.log("M3U8 拉流地址: ")
            for i, (k, v) in enumerate(
                item["hls_pull_url_map"].items(), start=1
            ):
                self.log(f"{i} {k} {v}")
            if self.app.parameter.download:
                picked = self._choice_live_quality(
                    item["flv_pull_url"], item["hls_pull_url_map"]
                )
                if picked:
                    tasks.append((item, *picked))
        if tasks:
            await self.engine.downloader.run(tasks, type_="live")
        else:
            self.log("直播地址已经显示在上面了，没有下载直播。")
        return True

    def _choice_live_quality(self, flv_items: dict, m3u8_items: dict):
        # 与原版 _choice_live_quality 相同逻辑，输序号改成点选；
        # 设置里写了 live_qualities 时仍按原版直接用那个清晰度
        if not self.engine.ffmpeg:
            self.log("这台电脑缺少下载直播需要的工具，只能看地址，不能下载直播。")
            return None
        preset = self.app.parameter.live_qualities
        if preset:
            if u := flv_items.get(preset):
                return u, m3u8_items.get(preset)
            try:
                i = int(preset) - 1
            except ValueError:
                self.log("设置里的直播清晰度不对，跳过下载，只显示地址。")
                return None
            if not 0 <= i < len(flv_items):
                self.log("设置里的直播清晰度不对，跳过下载，只显示地址。")
                return None
            return list(flv_items.values())[i], list(m3u8_items.values())[i]
        keys = list(flv_items.keys())
        picked = self.ask("pick_live_quality", keys)
        if picked is None or not 0 <= picked < len(keys):
            self.log("没有选择清晰度，跳过下载，只显示地址。")
            return None
        key = keys[picked]
        return flv_items[key], m3u8_items.get(key)

    # ---------- 文本文档来源（原版 _read_from_txt 的同一逻辑） ----------

    def _read_txt(self, path: str):
        if not path:
            self.log("先点「选择文本文档」选一个文件，再点开始。")
            return None
        file = Path(path)
        if not file.is_file():
            self.log(f"{path} 文件不存在！")
            return None
        try:
            return file.read_text(encoding="UTF-8-SIG")
        except Exception as error:  # noqa: BLE001
            self.log(f"{path} 文件读取异常: {error}")
            return None

    async def _from_txt(self, text, type_, error, callback) -> bool:
        links = await self.engine.links.run(text, type_)
        if not links or not isinstance(links[0], bool | None):
            links = [links]
        if not links[-1]:
            self.log(error)
            return False
        await callback(*links, tiktok=False)
        return True

    # ---------- 设置 ----------

    async def job_save_cookie(self, text: str) -> bool:
        cookie = (text or "").strip()
        if not cookie:
            message = "Cookie 内容是空的，先粘贴进来再保存。"
            self.log(message)
            self.feedback("settings", message)
            return False
        if cookie == self._current_cookie_text():
            # 框里显示的就是已保存的，没改动直接点保存：
            # 什么都不用做，绝不能把已保存的弄坏或清空
            message = "Cookie 没有改动。"
            self.log(message)
            self.feedback("settings", message)
            return True
        if self.app.cookie.run(cookie, tiktok=False):
            await self._refresh_engine()
            message = "Cookie 已保存。"
            self.log(message)
            self.feedback("settings", message)
            return True
        message = "这段内容不像有效的 Cookie，请重新复制。"
        self.log(message)
        self.feedback("settings", message)
        return False

    async def job_recover_cookie(self) -> bool:
        """「自动找回 Cookie」：重新搜索旧文件夹并补，结果
        直接显示在设置页。补上了就重读设置马上生效。"""
        try:
            if self._cookie_recoverer is not None:
                result = self._cookie_recoverer()
            else:
                from ..app_paths import recover_cookie

                result = recover_cookie()
        except Exception as error:  # noqa: BLE001 - 结果要显示给用户
            message = f"自动找回出错：{error}"
            self.log(message)
            self.feedback("settings", message)
            return False
        result = result or {}
        if result.get("found"):
            await self._refresh_engine()
            message = "找到现成 Cookie 并补上了，不用重新填。"
        elif result.get("already_valid"):
            message = "Cookie 已经保存好了，不用重新填。"
        else:
            diagnostic = result.get("diagnostic_path") or ""
            message = "没找到现成 Cookie。"
            if diagnostic:
                message += f"诊断日志在：{diagnostic}，把这个文件发回来能定位。"
        self.log(message)
        self.feedback("settings", message)
        return bool(result.get("found") or result.get("already_valid"))

    async def job_set_dark_mode(self, enabled: bool) -> bool:
        data = self.app.settings.read()
        data["dark_mode"] = bool(enabled)
        self.app.settings.update(data)
        if getattr(self.app, "parameter", None) is not None:
            self.app.parameter.dark_mode = bool(enabled)
        message = f"深色模式已改为：{'开' if enabled else '关'}"
        self.log(message)
        self.feedback("settings", message)
        return True

    async def job_toggle(self, key: str, name: str = "") -> bool:
        # 原版主菜单的开/关切换：改配置、重读设置、立即生效
        await self.app.change_config(key)
        self._build_engine()
        state = "开" if self.app.config.get(key) else "关"
        message = f"{name or key}已改为：{state}"
        self.log(message)
        self.feedback("settings", message)
        return True

    def get_rules(self) -> dict:
        parameter = self.app.parameter
        rules = {"album_threshold": parameter.album_threshold}
        for key in RULE_BOOL_KEYS:
            rules[key] = bool(getattr(parameter, key))
        return rules

    async def job_save_rules(self, values: dict) -> bool:
        try:
            threshold = int(values.get("album_threshold", 2))
            if not 1 <= threshold <= 999:
                raise ValueError
        except (TypeError, ValueError):
            message = "图片张数不正确，规则没有保存。"
            self.log(message)
            self.feedback("rules", message)
            return False
        data = self.app.settings.read()
        data["album_threshold"] = threshold
        for key in RULE_BOOL_KEYS:
            data[key] = bool(values.get(key))
        self.app.settings.update(data)
        await self._refresh_engine()
        message = "下载规则已保存，马上生效。"
        self.log(message)
        self.feedback("rules", message)
        return True

    # ---------- 下载记录 ----------

    async def list_authors(self, keyword: str = "") -> list[dict]:
        rows = []
        for r in await self.app.recorder.list_authors():
            uid, name, source, count = r[0], r[1], r[2] or "", r[3]
            # 合并行包含的全部 UID，删除时一起删干净；旧的
            # 四元组记录没有第五项时就只有代表 UID 一个。
            uids = r[4] if len(r) > 4 and r[4] else (uid,)
            rows.append(
                {
                    "uid": str(uid or ""),
                    "uids": [str(item) for item in uids if str(item)],
                    "name": str(name or ""),
                    "source": str(source),
                    "source_label": str(source) or "早期记录",
                    "count": int(count or 0),
                }
            )
        if keyword:
            rows = [r for r in rows if keyword in r["name"]]
        rows.sort(
            key=lambda r: (
                SOURCE_ORDER.index(r["source"])
                if r["source"] in SOURCE_ORDER
                else len(SOURCE_ORDER),
                -r["count"],
                r["name"],
            )
        )
        return rows

    async def job_delete_author(
        self, uid: str | list | tuple, source: str, label: str
    ) -> int:
        deleted = await self.app.recorder.delete_by_author(uid, source)
        message = (
            f"已删除作者 {label} 的 {deleted} 部作品下载记录，"
            "这类作品可以重新下载了。"
        )
        self.log(message)
        self.feedback("records", message)
        return deleted

    async def job_clear_records(self) -> bool:
        await self.app.recorder.delete_ids("ALL")
        message = "已清空全部下载记录，下过的作品下次会重新下载。"
        self.log(message)
        self.feedback("records", message)
        return True


# ---------- 窗口层（tkinter 在此惰性导入，导入本模块不需要显示器） ----------

_BG = "#F5F5F5"
_FG = "#262626"
_SUB = "#6B7280"
_BLUE = "#2563EB"
_BLUE_ACTIVE = "#1D4ED8"
_BORDER = "#D4D4D4"
_FONT = ("Microsoft YaHei UI", 11)
_FONT_SMALL = ("Microsoft YaHei UI", 10)

# 功能与来源：(功能键, 功能名, [(来源键, 来源名), ...])
FUNCTIONS = (
    (
        "account",
        "批量下载账号作品",
        (
            ("link", "粘贴主页链接"),
            ("txt", "从文本文档读"),
        ),
    ),
    (
        "live",
        "获取直播拉流地址",
        (("link", "粘贴直播链接"),),
    ),
    (
        "mix",
        "批量下载合集作品",
        (
            ("link", "粘贴合集或作品链接"),
            ("saved", "用已保存的合集"),
            ("collection", "从我收藏的合集里选"),
            ("txt", "从文本文档读"),
        ),
    ),
)

_LINK_HINT = {
    "account": "把账号主页链接粘贴到这里（整段分享文字也可以），点开始下载并自动保存这个主播",
    "live": "把直播链接粘贴到这里（整段分享文字也可以）",
    "mix": "把合集或作品链接粘贴到这里（整段分享文字也可以）",
}

_RULE_GROUPS = (
    (
        "存放方式",
        (
            ("live_folder_music", "实况照片：单独建文件夹，并下载背景音乐"),
            ("video_root_mode", "纯视频：直接放在下载目录里，不建文件夹"),
        ),
    ),
    (
        "文件夹名字里包含",
        (
            ("folder_show_date", "日期"),
            ("folder_show_type", "类型（视频/图集/实况）"),
            ("folder_show_title", "标题"),
            ("folder_show_id", "作品ID"),
        ),
    ),
    (
        "文件名字里包含",
        (
            ("file_show_date", "日期"),
            ("file_show_type", "类型（视频/图集/实况）"),
            ("file_show_author", "作者"),
            ("file_show_title", "标题"),
            ("file_show_id", "作品ID"),
        ),
    ),
)


def window_size(screen_width: int, screen_height: int) -> tuple[int, int]:
    """默认窗口大小：正常屏幕 820×560，小屏幕/缩放下按屏幕
    收小，保证右边按钮不被裁到屏幕外。"""
    width = min(820, max(320, screen_width - 32))
    height = min(560, max(320, screen_height - 72))
    return width, height


def run_click(core: ClickCore | None = None) -> None:
    """打开点击版窗口，直到用户关闭窗口才返回。"""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    core = core or ClickCore()

    dpi = enable_dpi_awareness()
    root = tk.Tk()
    if dpi:
        try:
            root.tk.call("tk", "scaling", dpi / 72)
        except tk.TclError:
            pass
    root.title(f"抖音下载器 v5.8.1003 点击版（{BUILD_LABEL}）")
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    width, height = window_size(screen_width, screen_height)
    root.minsize(min(680, width), min(500, height))
    x = min(max((screen_width - width) // 2, 0), max(screen_width - width, 0))
    y = min(max((screen_height - height) // 2, 0), max(screen_height - height, 0))
    root.geometry(f"{width}x{height}+{x}+{y}")
    dark_state = {"enabled": load_dark_mode()}
    themed_texts = []
    themed_menus = []

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    def apply_theme(enabled: bool) -> None:
        """深色/浅色马上生效：所有页签、按钮、输入框、列表、
        日志区一起换，不用重启。配色干净克制，蓝色按钮保留。"""
        dark_state["enabled"] = bool(enabled)
        c = THEMES[bool(enabled)]
        root.configure(background=c["bg"])
        style.configure("TFrame", background=c["bg"])
        style.configure("TLabel", background=c["bg"], foreground=c["fg"], font=_FONT)
        style.configure(
            "Sub.TLabel", background=c["bg"], foreground=c["sub"], font=_FONT_SMALL
        )
        style.configure(
            "Title.TLabel", background=c["bg"], foreground=c["fg"],
            font=("Microsoft YaHei UI", 13, "bold"),
        )
        style.configure(
            "TButton", background=c["button"], foreground=c["fg"],
            bordercolor=c["border"], font=_FONT, padding=(14, 7),
        )
        style.map(
            "TButton",
            background=[("active", c["button_active"]), ("disabled", c["bg"])],
            foreground=[("disabled", c["sub"])],
        )
        style.configure(
            "Blue.TButton", background=_BLUE, foreground="#FFFFFF",
            bordercolor=_BLUE, font=("Microsoft YaHei UI", 12, "bold"),
            padding=(22, 8),
        )
        style.map(
            "Blue.TButton",
            background=[("active", _BLUE_ACTIVE), ("disabled", c["disabled"])],
        )
        for widget_style in ("TRadiobutton", "TCheckbutton"):
            style.configure(
                widget_style, background=c["bg"], foreground=c["fg"], font=_FONT
            )
            style.map(
                widget_style,
                background=[("active", c["bg"])],
                foreground=[("disabled", c["sub"])],
                indicatorbackground=[("selected", _BLUE), ("!selected", c["input"])],
            )
        style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
        style.configure(
            "TLabelframe.Label", background=c["bg"], foreground=c["fg"],
            font=("Microsoft YaHei UI", 11, "bold"),
        )
        style.configure("TNotebook", background=c["bg"], borderwidth=0)
        style.configure(
            "TNotebook.Tab", background=c["tab"], foreground=c["sub"],
            font=_FONT, padding=(18, 8),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", c["surface"])],
            foreground=[("selected", c["fg"])],
        )
        for widget_style in ("TEntry", "TSpinbox"):
            style.configure(
                widget_style, fieldbackground=c["input"], foreground=c["fg"],
                insertcolor=c["fg"], bordercolor=c["border"], font=_FONT,
                padding=(6, 5),
            )
        style.configure(
            "Treeview", background=c["input"], fieldbackground=c["input"],
            foreground=c["fg"], rowheight=28, font=_FONT,
        )
        style.map(
            "Treeview",
            background=[("selected", _BLUE)],
            foreground=[("selected", "#FFFFFF")],
        )
        style.configure(
            "Treeview.Heading", background=c["surface"], foreground=c["fg"],
            bordercolor=c["border"], font=("Microsoft YaHei UI", 11, "bold"),
        )
        style.configure(
            "Vertical.TScrollbar", background=c["button"],
            troughcolor=c["bg"], bordercolor=c["border"],
            arrowcolor=c["fg"], darkcolor=c["button"], lightcolor=c["button"],
        )
        style.map(
            "Vertical.TScrollbar",
            background=[("active", c["button_active"])],
        )
        for text in themed_texts:
            text.configure(
                background=c["input"], foreground=c["fg"],
                insertbackground=c["fg"], selectbackground=_BLUE,
                selectforeground="#FFFFFF", highlightbackground=c["border"],
                highlightcolor=c["border"],
            )
        for menu in themed_menus:
            menu.configure(
                background=c["surface"], foreground=c["fg"],
                activebackground=_BLUE, activeforeground="#FFFFFF",
            )

    apply_theme(dark_state["enabled"])

    def paste_into(entry) -> None:
        try:
            text = root.clipboard_get()
        except tk.TclError:
            text = ""
        if text:
            entry.delete(0, "end")
            entry.insert(0, text.strip())

    def add_context_menu(widget, paste=None) -> None:
        menu = tk.Menu(root, tearoff=0)
        themed_menus.append(menu)
        apply_theme(dark_state["enabled"])
        if paste is not None:
            menu.add_command(label="粘贴", command=paste)
        menu.add_command(
            label="全选",
            command=lambda: (widget.focus_set(), widget.select_range(0, "end"))
            if isinstance(widget, ttk.Entry)
            else widget.tag_add("sel", "1.0", "end"),
        )

        def copy_selection():
            try:
                text = widget.selection_get()
            except tk.TclError:
                return
            root.clipboard_clear()
            root.clipboard_append(text)

        menu.add_command(label="复制", command=copy_selection)
        widget.bind(
            "<Button-3>",
            lambda e: menu.tk_popup(e.x_root, e.y_root),
        )

    # ---------- 顶部 ----------
    header = ttk.Frame(root)
    header.pack(fill="x", padx=14, pady=(10, 2))
    ttk.Label(header, text="抖音下载器 v5.8.1003 点击版", style="Title.TLabel").pack(
        side="left"
    )
    status_var = tk.StringVar(value="正在准备…")
    ttk.Label(header, textvariable=status_var, style="Sub.TLabel").pack(side="right")

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=12, pady=8)
    # 有任务在跑时变灰的按钮：免得点了只弹「已有任务」警告
    busy_widgets = []

    # ---------- 页 1：下载 ----------
    page = ttk.Frame(notebook)
    notebook.add(page, text="下载")

    func_var = tk.StringVar(value="account")
    source_var = tk.StringVar(value="link")
    func_row = ttk.Frame(page)
    func_row.pack(fill="x", padx=10, pady=(10, 2))
    for key, label, _sources in FUNCTIONS:
        ttk.Radiobutton(
            func_row, text=label, value=key, variable=func_var,
            command=lambda: refresh_source_row(),
        ).pack(side="left", padx=(0, 14))

    source_row = ttk.Frame(page)
    source_row.pack(fill="x", padx=10, pady=2)
    source_buttons: dict[str, ttk.Radiobutton] = {}

    link_row = ttk.Frame(page)
    link_var = tk.StringVar()
    link_entry = ttk.Entry(link_row, textvariable=link_var)
    link_entry.pack(side="left", fill="x", expand=True)
    ttk.Button(
        link_row, text="粘贴", command=lambda: paste_into(link_entry)
    ).pack(side="left", padx=(6, 0))
    ttk.Button(
        link_row, text="清空", command=lambda: link_var.set("")
    ).pack(side="left", padx=(6, 0))
    add_context_menu(link_entry, paste=lambda: paste_into(link_entry))
    hint_var = tk.StringVar(value=_LINK_HINT["account"])
    hint_label = ttk.Label(page, textvariable=hint_var, style="Sub.TLabel")

    file_row = ttk.Frame(page)
    file_var = tk.StringVar(value="还没有选文件")
    file_path = {"path": ""}

    def choose_file() -> None:
        path = filedialog.askopenfilename(
            parent=root,
            title="选择文本文档",
            filetypes=[("文本文档", "*.txt"), ("所有文件", "*.*")],
        )
        if path:
            file_path["path"] = path
            file_var.set(path)

    ttk.Button(file_row, text="选择文本文档", command=choose_file).pack(side="left")
    ttk.Label(file_row, textvariable=file_var, style="Sub.TLabel").pack(
        side="left", padx=8
    )

    saved_hint = ttk.Label(page, style="Sub.TLabel")

    def refresh_source_row() -> None:
        func = func_var.get()
        sources = next(s for k, _l, s in FUNCTIONS if k == func)
        for btn in source_buttons.values():
            btn.destroy()
        source_buttons.clear()
        if source_var.get() not in [k for k, _l in sources]:
            source_var.set(sources[0][0])
        if len(sources) > 1:
            for key, label in sources:
                btn = ttk.Radiobutton(
                    source_row, text=label, value=key, variable=source_var,
                    command=refresh_input_rows,
                )
                btn.pack(side="left", padx=(0, 12))
                source_buttons[key] = btn
        refresh_input_rows()

    def refresh_input_rows() -> None:
        func, source = func_var.get(), source_var.get()
        link_row.pack_forget()
        hint_label.pack_forget()
        file_row.pack_forget()
        saved_hint.pack_forget()
        if source == "link":
            hint_var.set(_LINK_HINT[func])
            link_row.pack(fill="x", padx=10, pady=(6, 0), before=action_row)
            hint_label.pack(anchor="w", padx=12, pady=(2, 0), before=action_row)
        elif source == "txt":
            file_row.pack(fill="x", padx=10, pady=(6, 0), before=action_row)
        elif source == "saved":
            saved_hint.configure(
                text="用设置文件里已保存的合集链接，点「开始」就下载。"
            )
            saved_hint.pack(anchor="w", padx=12, pady=(6, 0), before=action_row)
        elif source == "collection":
            saved_hint.configure(text="点「开始」后，会弹出你收藏的合集列表，点选要下载的。")
            saved_hint.pack(anchor="w", padx=12, pady=(6, 0), before=action_row)

    action_row = ttk.Frame(page)
    action_row.pack(fill="x", padx=10, pady=(10, 6))
    btn_start = ttk.Button(action_row, text="开始", style="Blue.TButton", width=14)
    btn_start.pack(side="left")
    btn_stop = ttk.Button(action_row, text="停止", state="disabled")
    btn_stop.pack(side="left", padx=8)
    job_var = tk.StringVar(value="")
    ttk.Label(action_row, textvariable=job_var, style="Sub.TLabel").pack(side="left")

    log_frame = ttk.Frame(page)
    log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 6))
    log_text = tk.Text(
        log_frame, height=10, wrap="word", font=("Microsoft YaHei UI", 10),
        background="#FFFFFF", foreground=_FG, relief="solid", borderwidth=1,
    )
    themed_texts.append(log_text)
    log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=log_text.yview)
    log_text.configure(yscrollcommand=log_scroll.set, state="disabled")
    log_text.pack(side="left", fill="both", expand=True)
    log_scroll.pack(side="right", fill="y")
    add_context_menu(log_text)

    bottom_row = ttk.Frame(page)
    bottom_row.pack(fill="x", padx=10, pady=(0, 8), side="bottom")
    ttk.Label(
        bottom_row, text="停止不会白下：下好的文件下次自动跳过", style="Sub.TLabel"
    ).pack(side="left")

    def clear_log() -> None:
        log_text.configure(state="normal")
        log_text.delete("1.0", "end")
        log_text.configure(state="disabled")

    ttk.Button(bottom_row, text="清空日志", command=clear_log).pack(side="right")

    def start_job() -> None:
        func, source = func_var.get(), source_var.get()
        title = next(l for k, l, _s in FUNCTIONS if k == func)
        link = link_var.get()
        path = file_path["path"]
        jobs = {
            ("account", "link"): lambda: core.job_account_link(link),
            ("account", "txt"): lambda: core.job_account_txt(path),
            ("live", "link"): lambda: core.job_live_link(link),
            ("mix", "link"): lambda: core.job_mix_link(link),
            ("mix", "saved"): core.job_mix_saved,
            ("mix", "collection"): core.job_mix_collection,
            ("mix", "txt"): lambda: core.job_mix_txt(path),
        }
        ok, error = core.submit(title, jobs[(func, source)])
        if not ok:
            messagebox.showwarning("暂时不能开始", error, parent=root)

    btn_start.configure(command=start_job)
    btn_stop.configure(command=core.stop)


    # ---------- 页 2：保存账号 ----------
    page_saved = ttk.Frame(notebook)
    notebook.add(page_saved, text="保存账号")
    ttk.Label(
        page_saved,
        text="下载过的主播会自动存到这里。点选一个只下载他，"
        "或点「下载全部主播」挨个更新；不想要的点选后删掉。",
        style="Sub.TLabel",
        wraplength=700,
    ).pack(anchor="w", padx=12, pady=(12, 6))

    saved_link_row = ttk.Frame(page_saved)
    saved_link_row.pack(fill="x", padx=12)
    ttk.Label(saved_link_row, text="主页链接：").pack(side="left")
    saved_link_var = tk.StringVar()
    saved_link_entry = ttk.Entry(saved_link_row, textvariable=saved_link_var)
    saved_link_entry.pack(side="left", fill="x", expand=True)
    ttk.Button(
        saved_link_row, text="粘贴", command=lambda: paste_into(saved_link_entry)
    ).pack(side="left", padx=(6, 0))
    ttk.Button(
        saved_link_row, text="清空", command=lambda: saved_link_var.set("")
    ).pack(side="left", padx=(6, 0))
    add_context_menu(saved_link_entry, paste=lambda: paste_into(saved_link_entry))
    ttk.Label(
        page_saved,
        text="整段分享文字也可以粘贴，会自动认出里面的链接。",
        style="Sub.TLabel",
    ).pack(anchor="w", padx=12, pady=(2, 6))

    saved_mark_row = ttk.Frame(page_saved)
    saved_mark_row.pack(fill="x", padx=12)
    ttk.Label(saved_mark_row, text="备注名（可不填）：").pack(side="left")
    saved_mark_var = tk.StringVar()
    saved_mark_entry = ttk.Entry(saved_mark_row, textvariable=saved_mark_var, width=24)
    saved_mark_entry.pack(side="left")
    add_context_menu(saved_mark_entry, paste=lambda: paste_into(saved_mark_entry))

    pending_save = {"value": False}

    def save_account() -> None:
        text = saved_link_var.get()
        mark = saved_mark_var.get()
        ok, error = core.submit(
            "保存账号", lambda: core.job_save_account(text, mark)
        )
        if not ok:
            messagebox.showwarning("暂时不能保存", error, parent=root)
            return
        # 留在保存页看结果；存成功了才清空输入，失败时链接
        # 还在，不用重新粘贴
        pending_save["value"] = True
        saved_feedback.set("正在保存…")

    btn_save_account = ttk.Button(
        saved_mark_row, text="保存账号", style="Blue.TButton", command=save_account
    )
    btn_save_account.pack(side="left", padx=(10, 0))
    busy_widgets.append(btn_save_account)

    saved_tree_frame = ttk.Frame(page_saved)
    saved_tree_frame.pack(fill="both", expand=True, padx=12, pady=(10, 0))
    saved_tree = ttk.Treeview(
        saved_tree_frame, columns=("mark", "url", "state"),
        show="headings", height=7,
    )
    saved_tree.heading("mark", text="备注名")
    saved_tree.heading("url", text="主页链接")
    saved_tree.heading("state", text="状态")
    saved_tree.column("mark", width=190)
    saved_tree.column("url", width=390)
    saved_tree.column("state", width=80, anchor="center")
    saved_scroll = ttk.Scrollbar(
        saved_tree_frame, orient="vertical", command=saved_tree.yview
    )
    saved_tree.configure(yscrollcommand=saved_scroll.set)
    saved_tree.pack(side="left", fill="both", expand=True)
    saved_scroll.pack(side="right", fill="y")
    saved_rows: list[dict] = []
    saved_feedback = tk.StringVar(value="还没有保存账号")
    saved_bottom = ttk.Frame(page_saved)
    saved_bottom.pack(fill="x", padx=12, pady=10)
    ttk.Label(saved_bottom, textvariable=saved_feedback, style="Sub.TLabel").pack(
        side="left"
    )

    def fill_saved_accounts(rows) -> None:
        selected_url = ""
        selection = saved_tree.selection()
        if selection and saved_rows:
            try:
                selected_url = saved_rows[int(selection[0])]["url"]
            except (IndexError, ValueError):
                selected_url = ""
        saved_rows.clear()
        saved_rows.extend(rows)
        saved_tree.delete(*saved_tree.get_children())
        for index, row in enumerate(rows):
            saved_tree.insert(
                "", "end", iid=str(index),
                values=(
                    row["mark"] or "（没填备注）",
                    row["url"],
                    "会下载" if row["enable"] else "已停用",
                ),
            )
        for index, row in enumerate(rows):
            if row["url"] == selected_url:
                saved_tree.selection_set(str(index))
                saved_tree.see(str(index))
                break
        if not pending_save["value"]:
            saved_feedback.set(
                f"共保存了 {len(rows)} 个账号" if rows else "还没有保存账号"
            )

    def refresh_saved_accounts() -> None:
        if not core.ready:
            return
        try:
            fill_saved_accounts(core.list_saved_accounts())
        except Exception:
            pass

    def delete_saved_account() -> None:
        selection = saved_tree.selection()
        if not selection:
            saved_feedback.set("先在列表里点一下要删除的账号")
            return
        row = saved_rows[int(selection[0])]
        name = row["mark"] or row["url"]
        if not messagebox.askyesno(
            "删除保存的账号",
            f"确定把「{name}」从保存列表里删掉吗？\n"
            "已经下载好的作品不会受影响。",
            parent=root,
        ):
            return
        ok, error = core.submit(
            "删除保存的账号",
            lambda: core.job_delete_saved_account(row["url"]),
        )
        if not ok:
            messagebox.showwarning("暂时不能删除", error, parent=root)
            return
        saved_feedback.set("正在删除…")

    def download_saved_one() -> None:
        if not saved_rows:
            saved_feedback.set("还没有保存账号，先粘贴主页链接点「保存账号」")
            return
        selection = saved_tree.selection()
        if not selection:
            saved_feedback.set("先在列表里点一下要下载的主播")
            return
        row = saved_rows[int(selection[0])]
        ok, error = core.submit(
            "下载这个主播", lambda: core.job_account_saved_one(row["url"])
        )
        if not ok:
            messagebox.showwarning("暂时不能下载", error, parent=root)
            return
        notebook.select(page)

    def download_saved_all() -> None:
        if not saved_rows:
            saved_feedback.set("还没有保存账号，先粘贴主页链接点「保存账号」")
            return
        ok, error = core.submit("下载全部主播", core.job_account_saved)
        if not ok:
            messagebox.showwarning("暂时不能下载", error, parent=root)
            return
        notebook.select(page)

    btn_delete_saved = ttk.Button(
        saved_bottom, text="删除选中的账号", command=delete_saved_account
    )
    btn_delete_saved.pack(side="right")
    btn_download_all = ttk.Button(
        saved_bottom, text="下载全部主播", command=download_saved_all
    )
    btn_download_all.pack(side="right", padx=(0, 6))
    btn_download_one = ttk.Button(
        saved_bottom, text="下载这个主播", style="Blue.TButton",
        command=download_saved_one,
    )
    btn_download_one.pack(side="right", padx=(0, 6))
    busy_widgets.extend([btn_delete_saved, btn_download_all, btn_download_one])

    # ---------- 页 3：设置 ----------
    page_set = ttk.Frame(notebook)
    notebook.add(page_set, text="设置")

    ttk.Label(page_set, text="Cookie（登录凭证）", style="Title.TLabel").pack(
        anchor="w", padx=12, pady=(12, 2)
    )
    cookie_status_var = tk.StringVar(value="当前状态：正在确认 Cookie…")
    ttk.Label(page_set, textvariable=cookie_status_var).pack(
        anchor="w", padx=12
    )
    ttk.Label(
        page_set,
        text="下面框里就是已经保存的 Cookie，能滚动看全。"
        "只有要换新的 Cookie 时，才从浏览器复制后点「从剪贴板粘贴」，"
        "再点「保存 Cookie」；没改动直接点保存不会弄坏它。",
        style="Sub.TLabel",
        wraplength=700,
    ).pack(anchor="w", padx=12)
    cookie_frame = ttk.Frame(page_set)
    cookie_frame.pack(fill="x", padx=12, pady=6)
    cookie_text = tk.Text(
        cookie_frame, height=3, wrap="word", font=("Microsoft YaHei UI", 10),
        background="#FFFFFF", foreground=_FG, relief="solid", borderwidth=1,
    )
    themed_texts.append(cookie_text)
    cookie_scroll = ttk.Scrollbar(
        cookie_frame, orient="vertical", command=cookie_text.yview
    )
    cookie_text.configure(yscrollcommand=cookie_scroll.set)
    cookie_text.pack(side="left", fill="x", expand=True)
    cookie_scroll.pack(side="right", fill="y")
    add_context_menu(cookie_text)
    # 上次由程序填进框里的已保存 Cookie：状态刷新时只更新
    # 没被用户改过的框，用户粘贴/编辑的新内容不被覆盖
    cookie_shown = {"value": ""}
    cookie_row = ttk.Frame(page_set)
    cookie_row.pack(fill="x", padx=12)

    def paste_cookie() -> None:
        try:
            text = root.clipboard_get()
        except tk.TclError:
            text = ""
        cookie_text.delete("1.0", "end")
        if text:
            cookie_text.insert("1.0", text.strip())

    def save_cookie() -> None:
        text = cookie_text.get("1.0", "end")
        ok, error = core.submit("保存 Cookie", lambda: core.job_save_cookie(text))
        if not ok:
            messagebox.showwarning("暂时不能保存", error, parent=root)

    ttk.Button(cookie_row, text="从剪贴板粘贴", command=paste_cookie).pack(side="left")
    btn_save_cookie = ttk.Button(cookie_row, text="保存 Cookie", command=save_cookie)
    btn_save_cookie.pack(side="left", padx=8)

    def recover_cookie_click() -> None:
        ok, error = core.submit(
            "自动找回 Cookie", lambda: core.job_recover_cookie()
        )
        if not ok:
            messagebox.showwarning("暂时不能找回", error, parent=root)

    btn_recover_cookie = ttk.Button(
        cookie_row, text="自动找回 Cookie", command=recover_cookie_click
    )
    btn_recover_cookie.pack(side="left")
    busy_widgets.extend([btn_save_cookie, btn_recover_cookie])
    settings_feedback_var = tk.StringVar(value="")
    ttk.Label(
        page_set, textvariable=settings_feedback_var, style="Sub.TLabel"
    ).pack(anchor="w", padx=12, pady=(4, 0))

    ttk.Label(page_set, text="开关", style="Title.TLabel").pack(
        anchor="w", padx=12, pady=(10, 4)
    )
    record_var = tk.BooleanVar(value=True)
    logger_var = tk.BooleanVar(value=False)
    record_label = tk.StringVar(value="作品下载记录：开")
    logger_label = tk.StringVar(value="运行日志：关")

    def toggle(key, var, label_var, name) -> None:
        # 先把勾选恢复原样，等后端确认后再由状态刷新改过来
        var.set(not var.get())

        async def _job():
            await core.job_toggle(key, name)

        ok, error = core.submit(f"切换{name}", _job)
        if not ok:
            messagebox.showwarning("暂时不能切换", error, parent=root)

    dark_var = tk.BooleanVar(value=dark_state["enabled"])
    dark_label = tk.StringVar(
        value=f"深色模式：{'开' if dark_state['enabled'] else '关'}"
    )

    def toggle_dark_mode() -> None:
        enabled = bool(dark_var.get())
        dark_label.set(f"深色模式：{'开' if enabled else '关'}")
        apply_theme(enabled)
        ok, _error = core.submit(
            "切换深色模式", lambda: core.job_set_dark_mode(enabled), quiet=True
        )
        if not ok:
            # 程序还在准备或有任务时，直接写设置文件记住选择
            try:
                save_dark_mode(enabled)
            except Exception:
                pass

    chk_dark = ttk.Checkbutton(
        page_set, textvariable=dark_label, variable=dark_var,
        command=toggle_dark_mode,
    )
    chk_dark.pack(anchor="w", padx=12, pady=2)
    chk_record = ttk.Checkbutton(
        page_set, textvariable=record_label, variable=record_var,
        command=lambda: toggle("Record", record_var, record_label, "作品下载记录"),
    )
    chk_record.pack(anchor="w", padx=12, pady=2)
    chk_logger = ttk.Checkbutton(
        page_set, textvariable=logger_label, variable=logger_var,
        command=lambda: toggle("Logger", logger_var, logger_label, "运行日志"),
    )
    chk_logger.pack(anchor="w", padx=12, pady=2)
    busy_widgets.extend([chk_record, chk_logger])
    ttk.Label(
        page_set,
        text="作品下载记录开着时，下过的作品下次自动跳过；运行日志开着时，日志会存成文件。",
        style="Sub.TLabel",
    ).pack(anchor="w", padx=12, pady=(2, 0))

    other_row = ttk.Frame(page_set)
    other_row.pack(fill="x", padx=12, pady=(10, 4))

    download_dir = {"path": ""}

    def open_download_dir() -> None:
        path = download_dir["path"]
        if not path:
            return
        import os
        import subprocess
        import sys

        try:
            from pathlib import Path as _Path

            _Path(path).mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(path)  # noqa: S606 - 打开用户自己的下载目录
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as error:  # noqa: BLE001
            messagebox.showwarning("打不开", str(error), parent=root)

    ttk.Button(other_row, text="打开下载文件夹", command=open_download_dir).pack(
        side="left"
    )
    dir_var = tk.StringVar(value="")
    ttk.Label(page_set, textvariable=dir_var, style="Sub.TLabel").pack(
        anchor="w", padx=12
    )

    # ---------- 页 4：下载记录 ----------
    page_rec = ttk.Frame(notebook)
    notebook.add(page_rec, text="下载记录")
    search_row = ttk.Frame(page_rec)
    search_row.pack(fill="x", padx=12, pady=10)
    ttk.Label(search_row, text="按作者名查找：").pack(side="left")
    search_var = tk.StringVar()
    search_entry = ttk.Entry(search_row, textvariable=search_var, width=24)
    search_entry.pack(side="left", padx=6)
    add_context_menu(search_entry, paste=lambda: paste_into(search_entry))
    tree_frame = ttk.Frame(page_rec)
    tree_frame.pack(fill="both", expand=True, padx=12)
    tree = ttk.Treeview(
        tree_frame, columns=("name", "source", "count"),
        show="headings", height=10,
    )
    tree.heading("name", text="作者")
    tree.heading("source", text="下载来源")
    tree.heading("count", text="作品数")
    tree.column("name", width=330)
    tree.column("source", width=130, anchor="center")
    tree.column("count", width=80, anchor="center")
    tree_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=tree_scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    tree_scroll.pack(side="right", fill="y")
    author_rows: list[dict] = []
    rec_feedback = tk.StringVar(value="")
    rec_row = ttk.Frame(page_rec)
    rec_row.pack(fill="x", padx=12, pady=10)
    ttk.Label(rec_row, textvariable=rec_feedback, style="Sub.TLabel").pack(side="left")

    def fill_authors(rows) -> None:
        selected = None
        selection = tree.selection()
        if selection and author_rows:
            try:
                old = author_rows[int(selection[0])]
                selected = (old["name"], old["source"], tuple(old.get("uids") or ()))
            except (IndexError, ValueError):
                selected = None
        author_rows.clear()
        author_rows.extend(rows)
        tree.delete(*tree.get_children())
        for index, row in enumerate(rows):
            tree.insert(
                "", "end", iid=str(index),
                values=(row["name"] or row["uid"], row["source_label"], row["count"]),
            )
        for index, row in enumerate(rows):
            if selected and (
                row["name"], row["source"], tuple(row.get("uids") or ())
            ) == selected:
                tree.selection_set(str(index))
                tree.see(str(index))
                break
        rec_feedback.set(
            f"共 {len(rows)} 条" if rows else "还没有带作者信息的下载记录"
        )

    def refresh_authors() -> None:
        if not core.ready:
            rec_feedback.set("程序还在准备，稍等一下")
            return
        if core.running:
            rec_feedback.set("有任务正在进行，等它完成再刷新")
            return
        keyword = search_var.get().strip()

        async def _load():
            rows = await core.list_authors(keyword)
            core.events.put(("authors", rows))

        ok, _error = core.submit("读取下载记录", _load, quiet=True)
        if not ok:
            rec_feedback.set("有任务正在进行，等它完成再刷新")

    btn_search = ttk.Button(search_row, text="查找", command=refresh_authors)
    btn_search.pack(side="left")
    btn_show_all = ttk.Button(
        search_row, text="显示全部",
        command=lambda: (search_var.set(""), refresh_authors()),
    )
    btn_show_all.pack(side="left", padx=6)
    busy_widgets.extend([btn_search, btn_show_all])

    def delete_selected() -> None:
        selection = tree.selection()
        if not selection:
            rec_feedback.set("先在列表里点一下要删除的作者")
            return
        row = author_rows[int(selection[0])]
        if not messagebox.askyesno(
            "删除下载记录",
            f"确定删除「{row['name'] or row['uid']}」（{row['source_label']}）"
            f"的 {row['count']} 条下载记录吗？\n删掉后，这些作品下次会被重新下载。",
            parent=root,
        ):
            return

        async def _delete():
            await core.job_delete_author(
                row.get("uids") or row["uid"],
                row["source"],
                row["name"] or row["uid"],
            )
            rows = await core.list_authors(search_var.get().strip())
            core.events.put(("authors", rows))

        ok, error = core.submit("删除下载记录", _delete)
        if not ok:
            messagebox.showwarning("暂时不能删除", error, parent=root)

    def clear_all() -> None:
        if not messagebox.askyesno(
            "清空全部记录",
            "确定清空全部下载记录吗？\n清空后，所有下过的作品下次都会被重新下载。",
            parent=root,
        ):
            return

        async def _clear():
            await core.job_clear_records()
            rows = await core.list_authors(search_var.get().strip())
            core.events.put(("authors", rows))

        ok, error = core.submit("清空下载记录", _clear)
        if not ok:
            messagebox.showwarning("暂时不能清空", error, parent=root)

    btn_clear_records = ttk.Button(
        rec_row, text="清空全部记录", command=clear_all
    )
    btn_clear_records.pack(side="right", padx=(6, 0))
    btn_delete_author = ttk.Button(
        rec_row, text="删除选中作者的记录", command=delete_selected
    )
    btn_delete_author.pack(side="right")
    busy_widgets.extend([btn_clear_records, btn_delete_author])
    def on_tab_changed(_event) -> None:
        index = notebook.index(notebook.select())
        if index == 1:
            refresh_saved_accounts()
        elif index == 3:
            refresh_authors()

    notebook.bind("<<NotebookTabChanged>>", on_tab_changed)

    # ---------- 页 5：下载规则 ----------
    page_rules = ttk.Frame(notebook)
    notebook.add(page_rules, text="下载规则")
    threshold_var = tk.IntVar(value=2)
    row_top = ttk.Frame(page_rules)
    row_top.pack(fill="x", padx=12, pady=(10, 2))
    ttk.Label(
        row_top, text="图集有几张图片时，单独建一个文件夹（并下载背景音乐）："
    ).pack(side="left")
    ttk.Spinbox(row_top, from_=1, to=999, width=6, textvariable=threshold_var).pack(
        side="left", padx=6
    )
    rule_vars: dict[str, tk.BooleanVar] = {}
    for group_title, items in _RULE_GROUPS:
        frame = ttk.Labelframe(page_rules, text=group_title)
        frame.pack(fill="x", padx=12, pady=4)
        inner = ttk.Frame(frame)
        inner.pack(fill="x", padx=6, pady=2)
        for column, (key, label) in enumerate(items):
            var = tk.BooleanVar(value=False)
            rule_vars[key] = var
            ttk.Checkbutton(inner, text=label, variable=var).grid(
                row=column // 2, column=column % 2, sticky="w", padx=6, pady=1
            )
    rules_row = ttk.Frame(page_rules)
    rules_row.pack(fill="x", padx=12, pady=8)
    rules_feedback_var = tk.StringVar(value="改完点「保存规则」，马上生效。")
    ttk.Label(
        rules_row, textvariable=rules_feedback_var, style="Sub.TLabel"
    ).pack(side="left")

    def save_rules() -> None:
        values = {k: v.get() for k, v in rule_vars.items()}
        try:
            values["album_threshold"] = threshold_var.get()
        except tk.TclError:
            messagebox.showwarning("图片张数不正确", "请填 1 到 999 的数字。", parent=root)
            return
        ok, error = core.submit(
            "保存下载规则", lambda: core.job_save_rules(values)
        )
        if not ok:
            messagebox.showwarning("暂时不能保存", error, parent=root)

    btn_save_rules = ttk.Button(rules_row, text="保存规则", command=save_rules)
    btn_save_rules.pack(side="right")
    busy_widgets.append(btn_save_rules)

    def fill_rules() -> None:
        if not core.ready:
            return
        rules = core.get_rules()
        threshold_var.set(int(rules["album_threshold"]))
        for key, var in rule_vars.items():
            var.set(bool(rules[key]))

    # ---------- 后端事件 ----------
    def append_log(line: str) -> None:
        append_logs([line])

    def append_logs(new_lines: list[str]) -> None:
        if not new_lines:
            return
        at_bottom = log_text.yview()[1] > 0.999
        log_text.configure(state="normal")
        # 一批日志一次写入、一次限行，下载刷日志快时窗口不卡
        log_text.insert("end", "\n".join(new_lines) + "\n")
        lines = int(log_text.index("end-1c").split(".")[0])
        if lines > 2000:
            log_text.delete("1.0", f"{lines - 2000}.0")
        log_text.configure(state="disabled")
        if at_bottom:
            log_text.see("end")

    def answer_dialog(kind, payload, answer, done) -> None:
        def finish(value):
            answer["value"] = value
            done.set()
            dialog.destroy()

        dialog = tk.Toplevel(root)
        dialog.configure(background=THEMES[dark_state["enabled"]]["bg"])
        dialog.transient(root)
        dialog.grab_set()
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(None))
        if kind == "pick_mix":
            dialog.title("选择要下载的收藏合集")
            dialog.geometry("440x380")
            ttk.Label(dialog, text="点选要下载的合集（可多选）：").pack(
                anchor="w", padx=12, pady=(12, 4)
            )
            _c = THEMES[dark_state["enabled"]]
            listbox = tk.Listbox(
                dialog, selectmode="extended", font=_FONT,
                background=_c["input"], foreground=_c["fg"],
                selectbackground=_BLUE, selectforeground="#FFFFFF",
                highlightbackground=_c["border"], highlightcolor=_c["border"],
            )
            for title in payload:
                listbox.insert("end", title)
            listbox.pack(fill="both", expand=True, padx=12)
            row = ttk.Frame(dialog)
            row.pack(fill="x", padx=12, pady=12)
            ttk.Button(
                row, text="全选",
                command=lambda: listbox.selection_set(0, "end"),
            ).pack(side="left")
            ttk.Button(row, text="取消", command=lambda: finish(None)).pack(
                side="right", padx=(6, 0)
            )
            ttk.Button(
                row, text="开始下载选中的", style="Blue.TButton",
                command=lambda: finish(list(listbox.curselection())),
            ).pack(side="right")
        elif kind == "pick_live_quality":
            dialog.title("选择直播清晰度")
            ttk.Label(dialog, text="下载这个直播吗？选一个清晰度：").pack(
                anchor="w", padx=12, pady=(12, 4)
            )
            for index, key in enumerate(payload):
                ttk.Button(
                    dialog, text=str(key),
                    command=lambda i=index: finish(i),
                ).pack(fill="x", padx=12, pady=2)
            ttk.Button(
                dialog, text="不下载，只看地址", command=lambda: finish(None)
            ).pack(fill="x", padx=12, pady=(6, 12))
        else:  # ask_input：原版等回车的地方，改成点按钮
            dialog.title("需要确认")
            ttk.Label(dialog, text=payload, wraplength=420).pack(
                anchor="w", padx=12, pady=12
            )
            row = ttk.Frame(dialog)
            row.pack(fill="x", padx=12, pady=(0, 12))
            if "YES/NO" in payload:
                ttk.Button(
                    row, text="不恢复", command=lambda: finish("NO")
                ).pack(side="left")
                ttk.Button(
                    row, text="恢复备份", style="Blue.TButton",
                    command=lambda: finish("YES"),
                ).pack(side="right")
            elif "跳过" in payload:
                ttk.Button(row, text="跳过", command=lambda: finish("x")).pack(
                    side="left"
                )
                ttk.Button(
                    row, text="重试", style="Blue.TButton",
                    command=lambda: finish(""),
                ).pack(side="right")
                ttk.Button(
                    row, text="停止下载",
                    command=lambda: (core.stop(), finish(None)),
                ).pack(side="right", padx=(0, 6))
            else:
                ttk.Button(
                    row, text="继续", style="Blue.TButton",
                    command=lambda: finish(""),
                ).pack(side="right")
        dialog.update_idletasks()
        x = root.winfo_x() + (root.winfo_width() - dialog.winfo_width()) // 2
        y = root.winfo_y() + (root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    closed = {"value": False}

    def on_close() -> None:
        if core.running and not messagebox.askyesno(
            "正在下载", "还有任务正在进行，确定关闭吗？", parent=root
        ):
            return
        closed["value"] = True
        core.shutdown()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)

    rules_filled = {"value": False}

    def apply_status(status) -> None:
        status_var.set(
            "Cookie：已保存"
            if status.get("cookie_saved", status["cookie_state"])
            else "Cookie：还没保存"
        )
        cookie_status_var.set(
            "当前状态：Cookie 已保存，不用重新填"
            if status.get("cookie_saved", status["cookie_state"])
            else "当前状态：Cookie 还没保存，在下面粘贴后点「保存 Cookie」"
        )
        # 框里直接显示已保存的 Cookie 本身，和状态对得上；
        # 用户正在编辑/粘贴的新内容不被状态刷新覆盖
        saved_cookie_text = status.get("cookie_text") or ""
        current_cookie_text = cookie_text.get("1.0", "end").strip()
        if current_cookie_text in ("", cookie_shown["value"]):
            if current_cookie_text != saved_cookie_text:
                cookie_text.delete("1.0", "end")
                if saved_cookie_text:
                    cookie_text.insert("1.0", saved_cookie_text)
            cookie_shown["value"] = saved_cookie_text
        if "dark_mode" in status:
            enabled = bool(status["dark_mode"])
            dark_var.set(enabled)
            dark_label.set(f"深色模式：{'开' if enabled else '关'}")
            if enabled != dark_state["enabled"]:
                apply_theme(enabled)
        record_var.set(status["record"])
        logger_var.set(status["logger"])
        record_label.set(f"作品下载记录：{'开' if status['record'] else '关'}")
        logger_label.set(f"运行日志：{'开' if status['logger'] else '关'}")
        download_dir["path"] = status["root"]
        dir_var.set(f"下载目录：{status['root']}")
        refresh_saved_accounts()
        if not rules_filled["value"]:
            rules_filled["value"] = True
            fill_rules()

    def poll_events() -> None:
        if closed["value"]:
            return
        pending_logs = []
        try:
            for _ in range(500):
                kind, payload = core.events.get_nowait()
                if kind == "log":
                    pending_logs.append(payload)
                    continue
                append_logs(pending_logs)
                pending_logs = []
                if kind == "ready":
                    apply_status(payload)
                    if not job_var.get():
                        job_var.set("点「开始」下载")
                elif kind == "authors":
                    fill_authors(payload)
                elif kind == "saved_accounts":
                    fill_saved_accounts(payload)
                elif kind == "feedback":
                    target, text = payload
                    if target == "saved":
                        saved_feedback.set(text)
                        if pending_save["value"]:
                            pending_save["value"] = False
                            if text.startswith(("已保存", "这个账号已经保存")):
                                saved_link_var.set("")
                                saved_mark_var.set("")
                    elif target == "settings":
                        settings_feedback_var.set(text)
                    elif target == "rules":
                        rules_feedback_var.set(text)
                    elif target == "records":
                        # 列表刷新事件在后面，会把这句盖掉；
                        # 延迟一小会儿再显示删除结果
                        root.after(150, lambda t=text: rec_feedback.set(t))
                elif kind == "job":
                    running, title, success = payload
                    btn_start.configure(state="disabled" if running else "normal")
                    btn_stop.configure(state="normal" if running else "disabled")
                    for widget in busy_widgets:
                        widget.configure(
                            state="disabled" if running else "normal"
                        )
                    if running:
                        job_var.set(f"正在进行：{title}")
                    elif success:
                        job_var.set("已结束")
                    else:
                        job_var.set("没有完成，看日志提示")
                elif kind in ("pick_mix", "pick_live_quality", "ask_input"):
                    ask_payload, answer, done = payload
                    answer_dialog(kind, ask_payload, answer, done)
                elif kind == "fatal":
                    append_log(f"程序出错：{payload}")
                    status_var.set("出错了，看日志")
        except queue.Empty:
            pass
        append_logs(pending_logs)
        root.after(50, poll_events)

    refresh_source_row()
    core.start()
    root.after(50, poll_events)
    root.mainloop()
    core.shutdown()
