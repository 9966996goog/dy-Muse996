"""抖音下载器 · 软件界面（PySide6 / Qt）。

基准是带作品列表、真封面、每页 20 个、下载全部的那个版，
界面换成 Qt 重做：渐变、有色彩、圆角卡片、平滑滚动和进度动画，
深色浅色两套。下载照 1003 命令版多条同时并发（见 logic.DownloadEngine）。

原来的异步业务跑在一个后台事件循环线程里，界面只通过队列收消息，
Qt 本身不碰网络、不碰数据库，下载时界面不卡、能点停止。
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.gui.logic import (
    PAGE_SIZE,
    SETTING_FIELDS,
    STATUS_DOWNLOADING,
    STATUS_FAIL,
    STATUS_OK,
    STATUS_RETRYING,
    STATUS_STOPPED,
    STATUS_WAIT,
    DownloadEngine,
    coerce_settings,
    extra_text,
    paginate,
    split_works,
)

APP_TITLE = "抖音下载器"
FONT = "Microsoft YaHei UI"
COVER_W, COVER_H = 96, 54

# ---------------- 配色：有色彩，不只有黑白 ----------------
# 主色走蓝→紫→粉的渐变（抖音的青/粉也在里面），卡片和底色带一点蓝紫调。
PALETTES = {
    False: {  # 浅色
        "bg": "#EDF0FA",
        "card": "#FFFFFF",
        "card_soft": "#F3F5FD",
        "border": "#DDE3F2",
        "text": "#1B2138",
        "sub": "#6B7390",
        "entry": "#F7F9FF",
        "hover": "#EEF2FF",
        "scroll": "#C3CB E6".replace(" ", ""),
    },
    True: {  # 深色
        "bg": "#12141F",
        "card": "#1E2233",
        "card_soft": "#262B40",
        "border": "#333A55",
        "text": "#EEF1FF",
        "sub": "#9AA3C2",
        "entry": "#171B29",
        "hover": "#2A3050",
        "scroll": "#3A4166",
    },
}
GRADIENT = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2563EB, stop:0.55 #7C3AED, stop:1 #DB2777)"
GRADIENT_HOVER = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #1D4ED8, stop:0.55 #6D28D9, stop:1 #BE185D)"

TYPE_COLORS = {
    "视频": ("#DBEAFE", "#2563EB"),
    "图集": ("#FCE7F3", "#DB2777"),
    "实况": ("#D1FAE5", "#059669"),
}
STATUS_STYLE = {
    STATUS_DOWNLOADING: ("下载中", "#DBEAFE", "#2563EB"),
    STATUS_RETRYING: ("正在重下", "#FEF3C7", "#D97706"),
    STATUS_OK: ("✓ 已下载", "#D1FAE5", "#059669"),
    STATUS_FAIL: ("× 下载失败", "#FEE2E2", "#DC2626"),
    STATUS_STOPPED: ("已停止", "#E5E7EB", "#6B7280"),
    STATUS_WAIT: ("", "transparent", "transparent"),
}

_HIDDEN_SETTING_KEYS = {
    "name_format", "split", "date_format", "name_length",
    "max_size", "timeout", "proxy",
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


def _short(text, limit=60):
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
    text = str(payload or "").strip()
    lowered = text.lower()
    if any(w in lowered for w in ("cookie", "login", "403", "401", "未登录")):
        return "抖音不让下，多半是 Cookie 过期了，去设置里重新粘贴一份 Cookie 再试。"
    if any(w in lowered for w in ("timeout", "timed out", "connection", "network", "超时", "连接")):
        return "网络没连上或者太慢，检查一下网络，再点一次。"
    return _short(text, 120)


def _page_numbers(page: int, total: int) -> list:
    if total <= 7:
        return list(range(1, total + 1))
    nums = {1, 2, page - 1, page, page + 1, total - 1, total}
    result, last = [], 0
    for num in sorted(n for n in nums if 1 <= n <= total):
        if last and num - last > 1:
            result.append(None)
        result.append(num)
        last = num
    return result


# ---------------- 封面 ----------------
_VIDEO_EXTS = (".mp4", ".mov", ".m3u8", ".ts", ".webm", ".flv", ".mkv")


def _cover_candidates(work: dict) -> list[str]:
    urls: list[str] = []

    def _add(url):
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
    from src.app_paths import app_home

    folder = app_home() / "Volume" / "cache" / "covers"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _cover_cache_file(work_id: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in work_id)
    return _covers_dir() / f"{safe}.jpg"


def _fetch_cover(urls: list[str], cache_file: Path) -> bool:
    """后台线程把封面下到缓存。成功 True，失败 False，绝不抛错。"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
        "Referer": "https://www.douyin.com/",
    }
    for url in urls:
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=10) as response:
                data = response.read(8 * 1024 * 1024 + 1)
            if len(data) > 8 * 1024 * 1024:
                continue
            pixmap = QPixmap()
            if not pixmap.loadFromData(data):
                continue
            temp_file = cache_file.with_name(cache_file.name + ".tmp")
            if pixmap.save(str(temp_file), "JPEG", 88):
                temp_file.replace(cache_file)
                return True
        except Exception:  # noqa: BLE001 - 一个地址不行就试下一个
            continue
    return False


def _rounded_pixmap(source: QPixmap, width: int, height: int, radius: int = 10) -> QPixmap:
    """把封面裁成填满小块的圆角图（2 倍像素，高清屏也清楚）。"""
    scale = 2
    scaled = source.scaled(
        width * scale, height * scale,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = (scaled.width() - width * scale) // 2
    y = (scaled.height() - height * scale) // 2
    cropped = scaled.copy(x, y, width * scale, height * scale)
    result = QPixmap(width * scale, height * scale)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, width * scale, height * scale), radius * scale, radius * scale)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    result.setDevicePixelRatio(scale)
    return result


def _placeholder_cover(type_: str, dark: bool) -> QPixmap:
    """封面还没下好时的小块：渐变底 + 类型文字，不是灰块。"""
    scale = 2
    pixmap = QPixmap(COVER_W * scale, COVER_H * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, COVER_W * scale, COVER_H * scale)
    pairs = {
        "视频": ("#3B82F6", "#7C3AED"),
        "图集": ("#EC4899", "#F59E0B"),
        "实况": ("#10B981", "#06B6D4"),
    }
    start, end = pairs.get(type_, ("#64748B", "#94A3B8"))
    gradient.setColorAt(0, QColor(start))
    gradient.setColorAt(1, QColor(end))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, COVER_W * scale, COVER_H * scale), 10 * scale, 10 * scale)
    painter.fillPath(path, QBrush(gradient))
    painter.setPen(QColor("#FFFFFF"))
    font = QFont(FONT, 13 * scale, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, type_ or "作品")
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


# ---------------- 小控件 ----------------
class GradientHeader(QWidget):
    """顶部渐变条：蓝→紫→粉，带几个半透明圆圈，像液态玻璃那种层次。"""

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QLinearGradient(0, 0, self.width(), self.height())
        gradient.setColorAt(0, QColor("#2563EB"))
        gradient.setColorAt(0.55, QColor("#7C3AED"))
        gradient.setColorAt(1, QColor("#DB2777"))
        painter.fillRect(self.rect(), QBrush(gradient))
        painter.setPen(Qt.PenStyle.NoPen)
        for cx, cy, r, alpha in (
            (0.82, -0.4, 90, 46), (0.93, 1.15, 64, 36), (0.68, 1.3, 44, 28),
        ):
            painter.setBrush(QColor(255, 255, 255, alpha))
            painter.drawEllipse(
                int(self.width() * cx - r), int(self.height() * cy - r), r * 2, r * 2
            )
        painter.end()


class ToggleSwitch(QWidget):
    """开/关开关：圆角轨道 + 圆钮，点一下滑动切换。"""

    toggled = Signal(bool)

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self.setFixedSize(48, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self):
        return self._checked

    def setChecked(self, value):
        self._checked = bool(value)
        self.update()

    def mousePressEvent(self, _event):
        self._checked = not self._checked
        self.update()
        self.toggled.emit(self._checked)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._checked:
            gradient = QLinearGradient(0, 0, self.width(), 0)
            gradient.setColorAt(0, QColor("#2563EB"))
            gradient.setColorAt(1, QColor("#7C3AED"))
            painter.setBrush(QBrush(gradient))
        else:
            painter.setBrush(QColor("#C7CCDD"))
        painter.drawRoundedRect(QRectF(0, 0, 48, 26), 13, 13)
        painter.setBrush(QColor("#FFFFFF"))
        x = 25 if self._checked else 3
        painter.drawEllipse(QRectF(x, 3, 20, 20))
        painter.end()


def _stylesheet(p: dict) -> str:
    return f"""
    QWidget {{ color: {p['text']}; font-family: "{FONT}", "Microsoft YaHei", sans-serif; font-size: 13px; }}
    QMainWindow, QDialog {{ background: {p['bg']}; }}
    #card {{ background: {p['card']}; border: 1px solid {p['border']}; border-radius: 16px; }}
    #softCard {{ background: {p['card_soft']}; border: 1px solid {p['border']}; border-radius: 14px; }}
    QLabel#sub {{ color: {p['sub']}; }}
    QLabel#subSmall {{ color: {p['sub']}; font-size: 12px; }}
    QLineEdit, QTextEdit {{
        background: {p['entry']}; border: 1px solid {p['border']};
        border-radius: 12px; padding: 0 14px; selection-background-color: #7C3AED;
    }}
    QLineEdit:focus, QTextEdit:focus {{ border: 2px solid #7C3AED; }}
    QPushButton {{
        background: {p['card']}; border: 1px solid {p['border']};
        border-radius: 12px; padding: 0 18px; min-height: 40px;
    }}
    QPushButton:hover {{ background: {p['hover']}; border-color: #A5B4FC; }}
    QPushButton:pressed {{ background: {p['card_soft']}; }}
    QPushButton:disabled {{ color: {p['sub']}; background: {p['card_soft']}; }}
    QPushButton#primary {{
        background: {GRADIENT}; color: #FFFFFF; border: none; font-weight: bold;
    }}
    QPushButton#primary:hover {{ background: {GRADIENT_HOVER}; }}
    QPushButton#primary:disabled {{ background: #9AA3C2; color: #E8EBF8; }}
    QPushButton#glass {{
        background: rgba(255,255,255,0.18); color: #FFFFFF;
        border: 1px solid rgba(255,255,255,0.45); min-height: 36px;
    }}
    QPushButton#glass:hover {{ background: rgba(255,255,255,0.32); }}
    QPushButton#tab {{ border-radius: 11px; min-height: 38px; font-weight: bold; }}
    QPushButton#tab[active="true"] {{ background: {GRADIENT}; color: #FFFFFF; border: none; }}
    QPushButton#tab[active="false"] {{ background: {p['card_soft']}; }}
    QPushButton#page {{ min-height: 32px; min-width: 36px; padding: 0 8px; border-radius: 10px; }}
    QPushButton#page[active="true"] {{ background: {GRADIENT}; color: #FFFFFF; border: none; font-weight: bold; }}
    QProgressBar {{
        background: {p['card_soft']}; border: 1px solid {p['border']};
        border-radius: 7px; height: 12px; text-align: center;
    }}
    QProgressBar::chunk {{ background: {GRADIENT}; border-radius: 6px; }}
    QListWidget {{ background: transparent; border: none; outline: none; }}
    QListWidget::item {{ background: transparent; border: none; padding: 0; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {p['scroll']}; border-radius: 5px; min-height: 36px; }}
    QScrollBar::handle:vertical:hover {{ background: #8B93B8; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    """


class GuiApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(920, 660)
        self.setMinimumSize(800, 540)
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(
            screen.x() + max((screen.width() - 920) // 2, 0),
            screen.y() + max((screen.height() - 660) // 2, 0),
        )
        self.dark_mode = os.environ.get("DY_GUI_DARK") == "1"
        self.fake_mode = os.environ.get("DY_GUI_FAKE") == "1"

        self.backend = None
        self.engine: DownloadEngine | None = None
        self.todo: list[dict] = []
        self.done: list[dict] = []
        self.status: dict[str, str] = {}
        self.view = "todo"
        self.page = 1
        self.loading = False
        self.downloading = False
        self.author_name = ""
        self._load_future = None
        self._stop_loading = False
        self._ok = 0
        self._fail = 0
        self._todo_total = 0
        self._row_status: dict[str, QLabel] = {}
        self._cover_labels: dict[str, QLabel] = {}
        self._cover_pending: set[str] = set()
        self._cover_semaphore = threading.Semaphore(3)

        self.msg: queue.Queue = queue.Queue()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._loop_main, daemon=True)
        self.loop_thread.start()
        if not self.fake_mode:
            self._submit(self._init_backend())

        self._build_widgets()
        self._apply_theme()
        if self.fake_mode:
            self._fill_fake()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(100)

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
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = GradientHeader()
        header.setFixedHeight(76)
        head_layout = QHBoxLayout(header)
        head_layout.setContentsMargins(24, 12, 20, 12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("抖音下载器")
        title.setStyleSheet("color:#FFFFFF; font-size:24px; font-weight:bold; background:transparent;")
        subtitle = QLabel("粘贴主播主页链接，加载作品，一键全部下载")
        subtitle.setStyleSheet("color:rgba(255,255,255,0.88); font-size:12px; background:transparent;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        head_layout.addLayout(titles)
        head_layout.addStretch(1)
        folder_btn = QPushButton("打开下载文件夹")
        folder_btn.setObjectName("glass")
        folder_btn.clicked.connect(self._open_folder)
        head_layout.addWidget(folder_btn)
        settings_btn = QPushButton("设置")
        settings_btn.setObjectName("glass")
        settings_btn.clicked.connect(self._open_settings)
        head_layout.addWidget(settings_btn)
        outer.addWidget(header)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 16, 18, 14)
        body_layout.setSpacing(10)
        outer.addWidget(body, 1)

        # 链接行
        link_card = QFrame()
        link_card.setObjectName("card")
        link_layout = QHBoxLayout(link_card)
        link_layout.setContentsMargins(16, 12, 16, 12)
        link_layout.setSpacing(10)
        link_label = QLabel("主播主页链接")
        link_label.setStyleSheet("font-weight:bold; font-size:14px;")
        link_layout.addWidget(link_label)
        self.url_entry = QLineEdit()
        self.url_entry.setPlaceholderText("把主播主页链接粘贴到这里")
        self.url_entry.setMinimumHeight(44)
        self.url_entry.returnPressed.connect(self._load)
        link_layout.addWidget(self.url_entry, 1)
        paste_btn = QPushButton("粘贴")
        paste_btn.setMinimumHeight(44)
        paste_btn.clicked.connect(self._paste)
        link_layout.addWidget(paste_btn)
        self.load_button = QPushButton("加载作品")
        self.load_button.setObjectName("primary")
        self.load_button.setMinimumHeight(44)
        self.load_button.setMinimumWidth(128)
        self.load_button.clicked.connect(self._load)
        link_layout.addWidget(self.load_button)
        body_layout.addWidget(link_card)

        # 作者条
        author_card = QFrame()
        author_card.setObjectName("softCard")
        author_layout = QHBoxLayout(author_card)
        author_layout.setContentsMargins(16, 10, 16, 10)
        author_layout.setSpacing(12)
        self.avatar_label = QLabel("主")
        self.avatar_label.setFixedSize(46, 46)
        self.avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar_label.setStyleSheet(
            f"background:{GRADIENT}; color:#FFFFFF; border-radius:23px;"
            "font-size:18px; font-weight:bold;"
        )
        author_layout.addWidget(self.avatar_label)
        who = QVBoxLayout()
        who.setSpacing(2)
        self.author_name_label = QLabel("还没加载")
        self.author_name_label.setStyleSheet("font-size:16px; font-weight:bold;")
        self.author_sub_label = QLabel("先粘贴主播主页链接，点「加载作品」")
        self.author_sub_label.setObjectName("subSmall")
        who.addWidget(self.author_name_label)
        who.addWidget(self.author_sub_label)
        author_layout.addLayout(who, 1)
        self.folder_label = QLabel("保存位置：桌面「抖音下载器」文件夹里")
        self.folder_label.setObjectName("subSmall")
        author_layout.addWidget(self.folder_label)
        body_layout.addWidget(author_card)

        # 页签 + 下载按钮
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.todo_button = QPushButton("未下载 (0)")
        self.todo_button.setObjectName("tab")
        self.todo_button.clicked.connect(lambda: self._switch_view("todo"))
        self.done_button = QPushButton("已完成 (0)")
        self.done_button.setObjectName("tab")
        self.done_button.clicked.connect(lambda: self._switch_view("done"))
        bar.addWidget(self.todo_button)
        bar.addWidget(self.done_button)
        bar.addStretch(1)
        self.stop_button = QPushButton("停止下载")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop)
        bar.addWidget(self.stop_button)
        self.download_button = QPushButton("下载全部作品")
        self.download_button.setObjectName("primary")
        self.download_button.setMinimumWidth(168)
        self.download_button.clicked.connect(self._download_all)
        bar.addWidget(self.download_button)
        body_layout.addLayout(bar)

        # 进度 + 状态
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self._bar_anim = QPropertyAnimation(self.progress_bar, b"value", self)
        self._bar_anim.setDuration(350)
        self._bar_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        body_layout.addWidget(self.progress_bar)
        self.status_label = QLabel("正在打开…")
        self.status_label.setObjectName("sub")
        body_layout.addWidget(self.status_label)

        # 作品列表：像素级平滑滚动
        self.list_widget = QListWidget()
        self.list_widget.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list_widget.verticalScrollBar().setSingleStep(14)
        self.list_widget.setSpacing(8)
        self.list_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body_layout.addWidget(self.list_widget, 1)

        # 分页
        pager = QHBoxLayout()
        pager.setSpacing(8)
        left = QLabel(f"每页 {PAGE_SIZE} 个 · 从最新到最旧")
        left.setObjectName("sub")
        pager.addWidget(left)
        pager.addStretch(1)
        self.pager_mid = QHBoxLayout()
        self.pager_mid.setSpacing(6)
        pager.addLayout(self.pager_mid)
        pager.addStretch(1)
        self.page_label = QLabel("第 1 页 / 共 1 页")
        self.page_label.setObjectName("sub")
        pager.addWidget(self.page_label)
        body_layout.addLayout(pager)
        self._style_tabs()
        self._refresh_list()

    def _apply_theme(self):
        palette = PALETTES[self.dark_mode]
        QApplication.instance().setStyleSheet(_stylesheet(palette))
        self._refresh_list()

    def _palette(self):
        return PALETTES[self.dark_mode]

    # ---------- 列表 ----------
    def _current_list(self):
        return self.todo if self.view == "todo" else self.done

    def _style_tabs(self):
        for button, active in (
            (self.todo_button, self.view == "todo"),
            (self.done_button, self.view == "done"),
        ):
            button.setProperty("active", "true" if active else "false")
            button.style().unpolish(button)
            button.style().polish(button)

    def _refresh_counts(self):
        self.todo_button.setText(f"未下载 ({len(self.todo)})")
        self.done_button.setText(f"已完成 ({len(self.done)})")
        self._style_tabs()

    def _refresh_list(self):
        if not hasattr(self, "list_widget"):
            return
        self._refresh_counts()
        works, self.page, total_pages = paginate(self._current_list(), self.page)
        self.page_label.setText(f"第 {self.page} 页 / 共 {total_pages} 页")
        self._refresh_pager(total_pages)
        self._row_status = {}
        self._cover_labels = {}
        self.list_widget.clear()
        if not works:
            empty = QLabel(
                "这边还没有作品。\n粘贴主播主页链接，点「加载作品」，没下过的作品会出现在这里。"
                if self.view == "todo"
                else "还没有下好的作品。\n下完一个，就会自动挪到这边。"
            )
            empty.setObjectName("sub")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("font-size:14px;")
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 220))
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, empty)
            return
        for work in works:
            work_id = str(work.get("id") or "")
            status = STATUS_OK if self.view == "done" else self.status.get(work_id, STATUS_WAIT)
            row = self._make_row(work, status)
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 72))
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, row)
        self.list_widget.verticalScrollBar().setValue(0)

    def _refresh_pager(self, total_pages):
        while self.pager_mid.count():
            child = self.pager_mid.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        prev_btn = QPushButton("‹ 上一页")
        prev_btn.setObjectName("page")
        prev_btn.setEnabled(self.page > 1)
        prev_btn.clicked.connect(lambda: self._turn_page(-1))
        self.pager_mid.addWidget(prev_btn)
        for num in _page_numbers(self.page, total_pages):
            if num is None:
                dots = QLabel("…")
                dots.setObjectName("sub")
                self.pager_mid.addWidget(dots)
            else:
                btn = QPushButton(str(num))
                btn.setObjectName("page")
                btn.setProperty("active", "true" if num == self.page else "false")
                btn.clicked.connect(lambda _=False, n=num: self._goto_page(n))
                self.pager_mid.addWidget(btn)
        next_btn = QPushButton("下一页 ›")
        next_btn.setObjectName("page")
        next_btn.setEnabled(self.page < total_pages)
        next_btn.clicked.connect(lambda: self._turn_page(1))
        self.pager_mid.addWidget(next_btn)

    def _goto_page(self, page):
        self.page = page
        self._refresh_list()

    def _turn_page(self, step):
        self.page += step
        self._refresh_list()

    def _switch_view(self, view):
        self.view = view
        self.page = 1
        self._refresh_list()

    def _make_row(self, work, status):
        p = self._palette()
        row = QFrame()
        row.setObjectName("card")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 10, 16, 10)
        layout.setSpacing(14)

        type_ = str(work.get("type") or "")
        cover = QLabel()
        cover.setFixedSize(COVER_W, COVER_H)
        cover.setPixmap(_placeholder_cover(type_, self.dark_mode))
        layout.addWidget(cover)
        work_id = str(work.get("id") or "")
        if work_id:
            self._cover_labels[work_id] = cover
            if not self.fake_mode:
                self._request_cover(work)

        middle = QVBoxLayout()
        middle.setSpacing(5)
        title = QLabel(_short(work.get("desc") or "（无标题）", 56))
        title.setStyleSheet("font-size:14px; font-weight:bold;")
        middle.addWidget(title)
        meta = QHBoxLayout()
        meta.setSpacing(8)
        date = QLabel(str(work.get("create_time") or ""))
        date.setObjectName("subSmall")
        meta.addWidget(date)
        if type_:
            bg, fg = TYPE_COLORS.get(type_, ("#E5E7EB", "#374151"))
            chip = QLabel(type_)
            chip.setStyleSheet(
                f"background:{bg}; color:{fg}; border-radius:8px;"
                "padding:1px 9px; font-size:11px; font-weight:bold;"
            )
            meta.addWidget(chip)
        extra = extra_text(work)
        if extra:
            extra_label = QLabel(extra)
            extra_label.setObjectName("subSmall")
            meta.addWidget(extra_label)
        meta.addStretch(1)
        middle.addLayout(meta)
        layout.addLayout(middle, 1)

        status_label = QLabel()
        status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status_label.setFixedHeight(30)
        self._paint_status(status_label, status)
        layout.addWidget(status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        if work_id:
            self._row_status[work_id] = status_label
        return row

    def _paint_status(self, label: QLabel, status: str):
        text, bg, fg = STATUS_STYLE.get(status, STATUS_STYLE[STATUS_WAIT])
        label.setText(text)
        if text:
            label.setStyleSheet(
                f"background:{bg}; color:{fg}; border-radius:10px;"
                "padding:4px 12px; font-size:12px; font-weight:bold;"
            )
            label.show()
        else:
            # 还没开始下的作品右边什么都不显示，没有摆设控件
            label.setStyleSheet("background:transparent;")
            label.hide()

    # ---------- 封面 ----------
    def _request_cover(self, work):
        work_id = str(work.get("id") or "")
        if not work_id or work_id in self._cover_pending:
            return
        cache_file = _cover_cache_file(work_id)
        if cache_file.is_file():
            self._show_cover(work_id, cache_file)
            return
        urls = _cover_candidates(work)
        if not urls:
            return
        self._cover_pending.add(work_id)

        def job():
            with self._cover_semaphore:
                ok = _fetch_cover(urls, cache_file)
            self.msg.put(("cover", (work_id, str(cache_file) if ok else "")))

        threading.Thread(target=job, daemon=True).start()

    def _show_cover(self, work_id, cache_file):
        label = self._cover_labels.get(work_id)
        if label is None:
            return
        pixmap = QPixmap(str(cache_file))
        if not pixmap.isNull():
            label.setPixmap(_rounded_pixmap(pixmap, COVER_W, COVER_H))

    # ---------- 进度 ----------
    def _set_bar(self, fraction):
        if fraction is None:
            self._bar_anim.stop()
            self.progress_bar.setRange(0, 0)
            return
        if self.progress_bar.maximum() == 0:
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(0)
        target = int(min(max(float(fraction), 0.0), 1.0) * 1000)
        self._bar_anim.stop()
        self._bar_anim.setStartValue(self.progress_bar.value())
        self._bar_anim.setEndValue(target)
        self._bar_anim.start()

    def _set_status_text(self, text):
        self.status_label.setText(text)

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
            QMessageBox.warning(self, APP_TITLE, f"文件夹没打开，它在：\n{folder}")

    # ---------- 动作 ----------
    def _paste(self):
        text = QApplication.clipboard().text()
        if text.strip():
            self.url_entry.setText(_extract_url(text))

    def _load(self):
        if self.fake_mode:
            return
        if self.backend is None:
            QMessageBox.warning(self, APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if self.loading or self.downloading:
            return
        url = _extract_url(self.url_entry.text())
        if url:
            self.url_entry.setText(url)
        if not url:
            QMessageBox.warning(self, APP_TITLE, "先把主播主页链接粘贴进来，再点加载作品。")
            return
        self.loading = True
        self._stop_loading = False
        self.load_button.setEnabled(False)
        self.download_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._set_status_text("正在加载作品… 已加载 0 个")
        self._set_bar(None)
        self._load_future = self._submit(self._load_works(url))

    async def _load_works(self, url):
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
        self.msg.put((
            "loaded",
            {
                "todo": todo,
                "done": done,
                "name": self.backend.author_name,
                "uid": self.backend.author_uid,
                "total": len(works),
            },
        ))

    def _download_all(self):
        if self.fake_mode or self.downloading or self.loading:
            return
        if self.backend is None:
            QMessageBox.warning(self, APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        if not self.todo:
            QMessageBox.information(
                self, APP_TITLE,
                "未下载这边没有作品了。先加载作品，或者都已经下好了。",
            )
            return
        self.downloading = True
        self._ok = 0
        self._fail = 0
        self._todo_total = len(self.todo)
        self.download_button.setEnabled(False)
        self.load_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._set_bar(0)
        self._set_status_text(
            f"开始下载 {self._todo_total} 个作品，几条同时下…"
        )
        self.engine = DownloadEngine(
            self.backend.download_one,
            self.backend.is_downloaded,
            on_event=lambda event: self.msg.put(("engine", event)),
            concurrency=4,
        )
        self._submit(self.engine.run(self.todo, self.done))

    def _stop(self):
        if self.downloading and self.engine is not None:
            self.engine.request_stop()
            self._set_status_text("正在停止…")
        elif self.loading and self._load_future is not None:
            self._stop_loading = True
            self._load_future.cancel()
            self._set_status_text("正在停止…")

    # ---------- 设置 ----------
    def _open_settings(self):
        if self.backend is None and not self.fake_mode:
            QMessageBox.warning(self, APP_TITLE, "程序还没打开好，稍等一下再点。")
            return
        current = self.backend.read_settings() if self.backend else {"dark_mode": self.dark_mode}
        dialog = QDialog(self)
        dialog.setWindowTitle("设置")
        dialog.resize(720, 640)
        dialog.setMinimumSize(640, 500)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel("设置")
        title.setStyleSheet("font-size:20px; font-weight:bold;")
        header.addWidget(title)
        hint = QLabel("全是点开关，不用打命令")
        hint.setObjectName("sub")
        header.addWidget(hint)
        header.addStretch(1)
        layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.verticalScrollBar().setSingleStep(14)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 8, 0)
        content_layout.setSpacing(14)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        fields = {key: (label, kind) for key, label, kind in SETTING_FIELDS}
        widgets: dict[str, object] = {}

        def add_setting(parent_layout, key):
            label, kind = fields[key]
            if kind == "text":
                row_label = QLabel("抖音 Cookie（登录用）")
                row_label.setStyleSheet("font-weight:bold;")
                parent_layout.addWidget(row_label)
                row = QHBoxLayout()
                text_edit = QTextEdit()
                text_edit.setFixedHeight(84)
                text_edit.setPlainText(str(current.get(key, "") or ""))
                row.addWidget(text_edit, 1)

                def _paste_cookie(widget=text_edit):
                    clip = QApplication.clipboard().text()
                    if clip.strip():
                        widget.setPlainText(clip.strip())

                paste_btn = QPushButton("粘贴")
                paste_btn.clicked.connect(_paste_cookie)
                row.addWidget(paste_btn, 0, Qt.AlignmentFlag.AlignTop)
                parent_layout.addLayout(row)
                widgets[key] = text_edit
                return
            row = QHBoxLayout()
            row.setSpacing(12)
            name = QLabel(label.replace("（开/关）", ""))
            row.addWidget(name, 1)
            if kind == "bool":
                toggle = ToggleSwitch(bool(current.get(key)))
                row.addWidget(toggle)
                widgets[key] = toggle
            elif kind == "int" and key in _INT_SETTING_LABELS:
                name.setText(_INT_SETTING_LABELS[key])
                entry = QLineEdit(str(current.get(key, "")))
                entry.setFixedWidth(110)
                entry.setMinimumHeight(38)
                row.addWidget(entry)
                widgets[key] = entry
            elif kind == "str" and key in _STR_SETTING_LABELS:
                name.setText(_STR_SETTING_LABELS[key])
                entry = QLineEdit(str(current.get(key, "") or ""))
                entry.setMinimumWidth(240)
                entry.setMinimumHeight(38)
                row.addWidget(entry)
                widgets[key] = entry
                if key == "root":
                    def _pick_root(entry=entry):
                        chosen = QFileDialog.getExistingDirectory(
                            dialog, "选择下载文件夹", entry.text().strip() or ""
                        )
                        if chosen:
                            entry.setText(chosen)

                    pick_btn = QPushButton("选择文件夹")
                    pick_btn.clicked.connect(_pick_root)
                    row.addWidget(pick_btn)
            parent_layout.addLayout(row)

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
        for group_title, keys in groups:
            group_label = QLabel(group_title)
            group_label.setStyleSheet("font-size:15px; font-weight:bold;")
            content_layout.addWidget(group_label)
            card = QFrame()
            card.setObjectName("card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(18, 14, 18, 14)
            card_layout.setSpacing(12)
            for key in keys:
                if key in fields and key not in _HIDDEN_SETTING_KEYS:
                    add_setting(card_layout, key)
            content_layout.addWidget(card)
        content_layout.addStretch(1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(dialog.reject)
        bottom.addWidget(cancel_btn)
        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("primary")
        save_btn.setMinimumWidth(128)

        def save():
            raw = {}
            for key, widget in widgets.items():
                if isinstance(widget, ToggleSwitch):
                    raw[key] = widget.isChecked()
                elif isinstance(widget, QTextEdit):
                    raw[key] = widget.toPlainText()
                else:
                    raw[key] = widget.text()
            updates = coerce_settings(raw, current)
            dialog.accept()
            if self.backend is not None:
                self._submit(self._apply_settings(updates))
            self._set_status_text("设置已保存，马上生效。")
            self.folder_label.setText(_short(self._folder_text(), 48))
            if "dark_mode" in updates and bool(updates["dark_mode"]) != self.dark_mode:
                self.dark_mode = bool(updates["dark_mode"])
                self._apply_theme()

        save_btn.clicked.connect(save)
        bottom.addWidget(save_btn)
        layout.addLayout(bottom)
        dialog.exec()

    async def _apply_settings(self, updates):
        try:
            await self.backend.apply_settings(updates)
        except Exception as error:  # noqa: BLE001
            self.msg.put(("load_error", f"设置保存后生效失败：{error}"))

    # ---------- 消息处理 ----------
    def _poll(self):
        for _ in range(50):
            try:
                kind, payload = self.msg.get_nowait()
            except queue.Empty:
                break
            self._handle(kind, payload)

    def _finish_loading_ui(self):
        self.loading = False
        self.load_button.setEnabled(True)
        self.download_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def _handle(self, kind, payload):
        if kind == "ready":
            self._set_status_text("粘贴主播主页链接，点「加载作品」就行。")
            self.folder_label.setText(_short(self._folder_text(), 48))
            if self.backend is not None:
                try:
                    settings = self.backend.read_settings()
                except Exception:
                    settings = {}
                if "dark_mode" in settings and bool(settings["dark_mode"]) != self.dark_mode:
                    self.dark_mode = bool(settings["dark_mode"])
                    self._apply_theme()
        elif kind == "init_error":
            self._set_status_text(f"打开失败：{payload}")
            QMessageBox.critical(self, APP_TITLE, f"程序打开失败：\n{payload}")
        elif kind == "cover":
            work_id, path = payload
            self._cover_pending.discard(work_id)
            if path:
                self._show_cover(work_id, Path(path))
        elif kind == "load_progress":
            loaded, total = payload
            if total and loaded <= total:
                self._set_status_text(f"正在加载作品… 已加载 {loaded} / 共 {total} 个")
                self._set_bar(loaded / total)
            else:
                self._set_status_text(f"正在加载作品… 已加载 {loaded} 个")
                self._set_bar(None)
        elif kind == "loaded":
            self._finish_loading_ui()
            self.todo = payload["todo"]
            self.done = payload["done"]
            self.status = {}
            self.view = "todo"
            self.page = 1
            self.author_name = payload["name"] or ""
            self.author_name_label.setText(self.author_name or "（没拿到昵称）")
            self.avatar_label.setText((self.author_name or "主")[:1])
            sub = f"作品共 {payload['total']} 个"
            if payload["uid"]:
                sub = f"抖音号：{payload['uid']}    " + sub
            sub += f"    未下载 {len(self.todo)} 个 · 已完成 {len(self.done)} 个"
            self.author_sub_label.setText(sub)
            self.folder_label.setText(_short(self._folder_text(), 48))
            self._set_bar(1)
            self._set_status_text(
                f"加载好了：共 {payload['total']} 个，未下载 {len(self.todo)} 个，"
                f"已完成 {len(self.done)} 个。点「下载全部作品」开始下。"
            )
            self._refresh_list()
        elif kind == "stopped_loading":
            self._finish_loading_ui()
            self._set_bar(0)
            self._set_status_text("已停止加载。")
        elif kind == "load_error":
            was_loading = self.loading
            self._finish_loading_ui()
            if self._stop_loading:
                self._set_bar(0)
                self._set_status_text("已停止加载。")
                return
            text = _plain_error(payload)
            self._set_bar(0)
            self._set_status_text(f"没成：{text}")
            if was_loading:
                QMessageBox.warning(self, APP_TITLE, text)
        elif kind == "engine":
            self._handle_engine(payload)

    def _handle_engine(self, event):
        if event.get("event") == "status":
            work_id = event["id"]
            status = event["status"]
            self.status[work_id] = status
            label = self._row_status.get(work_id)
            if label is not None:
                self._paint_status(label, status)
            if status == STATUS_OK:
                self._ok += 1
            elif status == STATUS_FAIL:
                self._fail += 1
            finished = self._ok + self._fail
            if self._todo_total:
                self._set_bar(finished / self._todo_total)
            self._set_status_text(
                f"正在下载… 已完成 {self._ok} 个"
                + (f"，失败 {self._fail} 个" if self._fail else "")
                + f"，共 {self._todo_total} 个"
            )
            self._refresh_counts()
        elif event.get("event") == "finished":
            summary = event["summary"]
            self._ok = summary["ok"]
            self._fail = summary["fail"]
            self.downloading = False
            self.engine = None
            self.download_button.setEnabled(True)
            self.load_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            if summary["stopped"]:
                self._set_bar(
                    (self._ok + self._fail) / self._todo_total if self._todo_total else 0
                )
                self._set_status_text(
                    f"已停止。这次下好 {self._ok} 个，失败 {self._fail} 个，"
                    f"还有 {summary['remaining']} 个没下。下次点「下载全部作品」接着下，"
                    "下好的自动跳过。"
                )
            else:
                self._set_bar(1)
                fail_text = (
                    f"，失败 {self._fail} 个（再点一次下载全部会重试）"
                    if self._fail else ""
                )
                self._set_status_text(
                    f"全部下完了：这次下好 {self._ok} 个{fail_text}。保存位置见上面。"
                )
            self._refresh_list()

    def closeEvent(self, event):
        if self.engine is not None and self.downloading:
            self.engine.request_stop()
        if self._load_future is not None and self.loading:
            self._load_future.cancel()
        if self.backend is not None:
            future = self._submit(self.backend.close())
            try:
                future.result(timeout=5)
            except Exception:
                pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        event.accept()

    # ---------- 假数据（只为截图验证界面长相） ----------
    def _fill_fake(self):
        types = ["视频", "图集", "视频", "实况", "视频", "图集"]
        titles = [
            "海边日落延时摄影，云层被染成橘子汽水色",
            "周末探店合集，这家小面馆藏在老巷子里",
            "猫咪第一次看见雪，反应笑死人了",
            "城市夜景航拍，灯火像星星落在地上",
            "手工做一把木梳子，全过程记录",
            "山顶云海日出，爬了三个小时值了",
        ]
        self.todo = [
            {
                "id": str(i), "desc": titles[i % len(titles)],
                "type": types[i % len(types)],
                "create_time": f"2026-12-{15 - i % 14:02d} 18:30",
                "create_timestamp": 2000 - i,
                "duration": "00:01:23",
                "downloads": ["x"] * 6,
            }
            for i in range(23)
        ]
        self.done = [
            {
                "id": f"d{i}", "desc": f"已经下好的作品 {i + 1}",
                "type": "视频", "create_time": "2026-11-20 09:12",
                "create_timestamp": 1000 - i, "duration": "00:00:45",
                "downloads": ["x"],
            }
            for i in range(5)
        ]
        self.status = {"0": STATUS_DOWNLOADING, "1": STATUS_DOWNLOADING,
                       "2": STATUS_RETRYING, "3": STATUS_FAIL}
        self.author_name = "山海小馆"
        self.author_name_label.setText("山海小馆")
        self.avatar_label.setText("山")
        self.author_sub_label.setText(
            "抖音号：shanhai    作品共 28 个    未下载 23 个 · 已完成 5 个"
        )
        self._set_status_text("正在下载… 已完成 3 个，共 23 个")
        self._set_bar(0.35)
        self._refresh_list()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    font = QFont(FONT, 13)
    app.setFont(font)
    window = GuiApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
