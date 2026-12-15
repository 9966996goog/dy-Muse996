# -*- coding: utf-8 -*-
"""程序文件放哪：点击版自己一个桌面「抖音下载器点击版」文件夹。

不管 exe 放在桌面、「下载」文件夹还是别处，Volume（设置含
Cookie、下载记录、缓存、默认下载）永远用桌面上这一个文件夹，
跟主聊天版的桌面「抖音下载器」完全分开，免得两个程序共用
一套文件互串。桌面位置先问 Windows 本身（桌面可能被
OneDrive 等重定向），问不到再退到用户目录下的 Desktop，
再不行才退回 exe 旁边，保证打得开。

只要点击版自己的 Cookie 还是空的，每次启动都去主聊天版
文件夹和点击版旧位置找现成 Cookie 补一份过来，免得用户
重填；只补 Cookie，不抄下载记录、不抄下载目录设置。
点击版已有 Cookie 时绝不覆盖，补上之后独立使用。点击版
之前在 exe 旁边生成过的旧 Volume 会搬/合并进来。源码
直接跑（没打包）时用仓库根目录。
"""

import json
import shutil
import sys
from pathlib import Path

APP_FOLDER_NAME = "抖音下载器点击版"

# 主聊天版的文件夹：点击版 Cookie 为空时，从里面只读
# 抄一份 Cookie 过来；平时绝不写它、也不拿它来运行。
_MAIN_FOLDER_NAME = "抖音下载器"

# 旧位置的文件夹，搬进桌面文件夹，旧配置不丢。
_LEGACY_FOLDERS = ("Volume", "static", "locale")

# 散在外面的文件夹先认一认是不是本程序的，别把用户别的东西搬走。
_LEGACY_MARKERS = {
    "Volume": ("settings.json", "DouK-Downloader.db"),
    "static": ("images/DouK-Downloader.ico", "js/X-Bogus.js"),
    "locale": ("zh_CN/LC_MESSAGES",),
}

_cached_home: Path | None = None


def app_home(exe_dir: Path | None = None, desktop: Path | None = None) -> Path:
    """程序生成文件的家目录：桌面「抖音下载器点击版」文件夹。

    exe_dir / desktop 可注入（测试用）；不传时按真实 exe 位置
    和 Windows 真桌面解析。源码直接跑时返回仓库根目录。
    """
    global _cached_home
    injected = exe_dir is not None or desktop is not None
    if not injected:
        if not getattr(sys, "frozen", False):
            return Path(__file__).resolve().parent.parent
        if _cached_home is not None:
            return _cached_home
    if exe_dir is None:
        exe_dir = Path(sys.executable).resolve().parent
    if desktop is None:
        desktop = _desktop_dir()

    candidates = []
    if desktop is not None:
        candidates.append(desktop / APP_FOLDER_NAME)
    # 桌面拿不到/建不了时的老办法：exe 旁边的「抖音下载器点击版」，
    # exe 本身就在这个文件夹里就用它自己。
    candidates.append(
        exe_dir if exe_dir.name == APP_FOLDER_NAME else exe_dir / APP_FOLDER_NAME
    )

    for home in candidates:
        try:
            home.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        # 迁移失败也不能让程序打不开，里面每一步都自己兜底。
        _migrate_old_settings(exe_dir, desktop, home)
        if not injected:
            _cached_home = home
        return home
    # 连文件夹都建不了（极少见）：退回 exe 旁边，至少能打开。
    if not injected:
        _cached_home = exe_dir
    return exe_dir


def _desktop_dir() -> Path | None:
    """真桌面位置：先问 Windows，问不到退用户目录下的 Desktop。"""
    known = _known_folder_desktop()
    if known is not None:
        return known
    try:
        fallback = Path.home() / "Desktop"
    except (OSError, RuntimeError):
        return None
    # 用户目录都拿不到时 Path.home() 可能给出怪路径，
    # 只有父目录真实存在才信它。
    return fallback if fallback.parent.is_dir() else None


def _known_folder_desktop() -> Path | None:
    """用 Windows 已知文件夹 API 拿桌面，桌面被 OneDrive 重定向也准。"""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from uuid import UUID

        # FOLDERID_Desktop，微软文档里的固定编号。
        folder_id = ctypes.create_string_buffer(
            UUID("{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}").bytes_le, 16
        )
        path_ptr = ctypes.c_wchar_p()
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            folder_id, 0, None, ctypes.byref(path_ptr)
        )
        if result != 0 or not path_ptr.value:
            return None
        try:
            return Path(path_ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(path_ptr)
    except Exception:
        return None


def _old_homes(exe_dir: Path, desktop: Path | None, home: Path) -> list[Path]:
    """点击版自己的旧设置可能待的地方：exe 旁边的
    「抖音下载器点击版」文件夹、exe 旁边散落的 Volume
    （点击版旧版就是这样）、桌面上散落的。每一项是“装着
    Volume 的那一层”，和目标相同的跳过。

    主聊天版的「抖音下载器」文件夹永远不在这里：哪怕 exe
    就放在它里面，也不能把它的 Volume 搬走或合并进来，
    它只作补 Cookie 的只读来源（见 _fill_missing_cookies）。
    """
    homes: list[Path] = []
    named = exe_dir if exe_dir.name == APP_FOLDER_NAME else exe_dir / APP_FOLDER_NAME
    home_resolved = home.resolve()
    for candidate in (named, exe_dir, desktop):
        if candidate is None:
            continue
        resolved = candidate.resolve()
        if resolved.name == _MAIN_FOLDER_NAME:
            continue
        if resolved != home_resolved and resolved not in homes:
            homes.append(resolved)
    return homes


def _migrate_old_settings(exe_dir: Path, desktop: Path | None, home: Path) -> None:
    """把点击版旧位置的设置搬/合并进自己的文件夹，不覆盖已有。

    settings.json 的真实位置是 <家目录>/Volume/settings.json。
    搬完之后，只要点击版自己的 Cookie 还是空的，就去主聊天
    版文件夹和点击版旧位置找现成 Cookie 补上（每次启动都
    找）：用户先打开过旧版、桌面点击版文件夹里已经留下一份
    空 Cookie 设置时，也能补过来，不用重填。已有 Cookie
    绝不覆盖。
    """
    try:
        old_homes = _old_homes(exe_dir, desktop, home)
    except Exception:
        old_homes = []
    for old_home in old_homes:
        # exe 旁边的「抖音下载器点击版」是本程序自己建的，整套可搬；
        # 散落的文件夹要先认标记才搬。
        trusted = old_home.name == APP_FOLDER_NAME
        for name in _LEGACY_FOLDERS:
            old = old_home / name
            if not old.is_dir():
                continue
            if not trusted and not any(
                (old / marker).exists() for marker in _LEGACY_MARKERS[name]
            ):
                continue
            _merge_move(old, home / name)
    _fill_missing_cookies(exe_dir, desktop, old_homes, home)


def _cookie_empty(value) -> bool:
    """Cookie 算不算空：原版存法有字符串和字典两种。

    空字符串、空字典、字典里值全是空的，都算没填；只要有
    一项真内容就算已有，绝不覆盖。
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, dict):
        return not any(
            str(item).strip() for item in value.values() if item is not None
        )
    return not value


def _cookie_sources(
    exe_dir: Path, desktop: Path | None, old_homes: list[Path], home: Path
) -> list[Path]:
    """找现成 Cookie 的地方，按优先顺序排，只读不写。

    先点击版自己的旧位置，再主聊天版桌面「抖音下载器」
    文件夹（含它 settings.json 直接放在文件夹根、桌面散落
    Volume、exe 旁边主聊天版文件夹等旧位置）。目标自己
    的 settings.json 不算来源。
    """
    candidates: list[Path] = []
    for old_home in old_homes:
        candidates.append(old_home / "Volume" / "settings.json")
        candidates.append(old_home / "settings.json")
    if desktop is not None:
        candidates.append(
            desktop / _MAIN_FOLDER_NAME / "Volume" / "settings.json"
        )
        candidates.append(desktop / _MAIN_FOLDER_NAME / "settings.json")
        candidates.append(desktop / "Volume" / "settings.json")
    candidates.append(exe_dir / _MAIN_FOLDER_NAME / "Volume" / "settings.json")
    candidates.append(exe_dir / _MAIN_FOLDER_NAME / "settings.json")

    target = (home / "Volume" / "settings.json").resolve()
    sources: list[Path] = []
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved != target and resolved not in sources:
            sources.append(resolved)
    return sources


def _fill_missing_cookies(
    exe_dir: Path, desktop: Path | None, old_homes: list[Path], home: Path
) -> None:
    """点击版 Cookie 为空时，找现成 Cookie 补进自己的设置。

    cookie 和 cookie_tiktok 分别判断：哪项空就补哪项，已有
    的绝不覆盖。只写这两项，其余设置原样保留（还没有设置
    文件时只建一份只有 Cookie 的，其余由原版引擎按默认值
    补齐，下载目录默认进点击版自己文件夹）；下载记录一条
    不抄。来源那边只读不写；找不到就什么都不做，不报错。
    """
    target = home / "Volume" / "settings.json"
    if target.is_file():
        current = _read_settings(target)
        if current is None:
            return  # 设置读不懂就不碰它，免得弄丢用户其他设置
    else:
        current = {}
    # 点击版自己的抖音 Cookie 已有就直接独立使用，不再每次
    # 启动都去读主聊天版文件夹（cookie_tiktok 空着也不找，
    # 主版用不到它，为它一直去读别人的文件夹很怪）
    if not _cookie_empty(current.get("cookie")):
        return
    missing = [
        key for key in ("cookie", "cookie_tiktok") if _cookie_empty(current.get(key))
    ]
    missing_count = len(missing)
    for source_path in _cookie_sources(exe_dir, desktop, old_homes, home):
        if not missing:
            break
        source = _read_settings(source_path)
        if not source:
            continue
        for key in list(missing):
            if not _cookie_empty(source.get(key)):
                current[key] = source[key]
                missing.remove(key)
    if len(missing) == missing_count:
        return  # 一项都没找到，不建空设置、不改文件
    # 至少补到一项才写；两项都缺但只找到一项也照样写。
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        encoding = "utf-8-sig" if sys.platform == "win32" else "utf-8"
        with target.open("w", encoding=encoding) as f:
            json.dump(current, f, indent=4, ensure_ascii=False)
    except OSError:
        pass


def _read_settings(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _merge_move(old: Path, new: Path) -> None:
    """把 old 里的东西搬进 new，已有的不覆盖，搬空删掉 old。"""
    try:
        if old.resolve() == new.resolve():
            return
        new.mkdir(parents=True, exist_ok=True)
        for child in list(old.iterdir()):
            dest = new / child.name
            try:
                if child.is_dir() and dest.is_dir():
                    _merge_move(child, dest)
                elif not dest.exists():
                    shutil.move(str(child), str(dest))
            except OSError:
                continue
        old.rmdir()  # 没搬空（有重名留下的）就留着，不报错
    except OSError:
        pass
