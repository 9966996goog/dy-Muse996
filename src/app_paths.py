# -*- coding: utf-8 -*-
"""程序文件放哪：跟主聊天版共用桌面「抖音下载器」文件夹。

不管 exe 放在桌面、「下载」文件夹还是别处，Volume（设置含
Cookie、下载记录、缓存、默认下载）永远用桌面上这一个文件夹，
跟主聊天版同一套，不再在 exe 旁边另建一套。桌面位置先问
Windows 本身（桌面可能被 OneDrive 等重定向），问不到再退到
用户目录下的 Desktop，再不行才退回 exe 旁边，保证打得开。

点击版之前在 exe 旁边生成过的旧 Volume 会搬/合并进桌面
文件夹；桌面文件夹里已有的设置/Cookie/记录不覆盖，两边都有
时以桌面那套为准。源码直接跑（没打包）时用仓库根目录。
"""

import json
import shutil
import sys
from pathlib import Path

APP_FOLDER_NAME = "抖音下载器"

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
    """程序生成文件的家目录：桌面「抖音下载器」文件夹。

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
    # 桌面拿不到/建不了时的老办法：exe 旁边的「抖音下载器」，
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
    """旧设置可能待的地方：exe 旁边的「抖音下载器」文件夹、
    exe 旁边散落的 Volume（点击版旧版就是这样）、桌面上散落的。
    每一项是“装着 Volume 的那一层”，和目标相同的跳过。"""
    homes: list[Path] = []
    named = exe_dir if exe_dir.name == APP_FOLDER_NAME else exe_dir / APP_FOLDER_NAME
    home_resolved = home.resolve()
    for candidate in (named, exe_dir, desktop):
        if candidate is None:
            continue
        resolved = candidate.resolve()
        if resolved != home_resolved and resolved not in homes:
            homes.append(resolved)
    return homes


def _migrate_old_settings(exe_dir: Path, desktop: Path | None, home: Path) -> None:
    """把旧位置的设置搬/合并进桌面文件夹，不覆盖已有设置。

    settings.json 的真实位置是 <家目录>/Volume/settings.json。
    桌面已有带 Cookie 的设置就原样保留；桌面设置还没填
    Cookie、旧位置有，就把 Cookie 补过去，其余不动。
    """
    try:
        old_homes = _old_homes(exe_dir, desktop, home)
    except Exception:
        return
    _carry_cookie(old_homes, home)
    for old_home in old_homes:
        # exe 旁边的「抖音下载器」是本程序自己建的，整套可搬；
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


def _read_settings(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _carry_cookie(old_homes: list[Path], home: Path) -> None:
    """桌面设置没 Cookie、旧设置有，把 Cookie 补过去。"""
    target = home / "Volume" / "settings.json"
    if not target.is_file():
        return  # 桌面还没有设置，整份旧设置随后会搬过来
    current = _read_settings(target)
    if current is None or str(current.get("cookie") or "").strip():
        return  # 读不懂或已有 Cookie，都不碰它
    for old_home in old_homes:
        old = _read_settings(old_home / "Volume" / "settings.json")
        if not old or not str(old.get("cookie") or "").strip():
            continue
        current["cookie"] = old["cookie"]
        if not str(current.get("cookie_tiktok") or "").strip() and old.get(
            "cookie_tiktok"
        ):
            current["cookie_tiktok"] = old["cookie_tiktok"]
        try:
            encoding = "utf-8-sig" if sys.platform == "win32" else "utf-8"
            with target.open("w", encoding=encoding) as f:
                json.dump(current, f, indent=4, ensure_ascii=False)
        except OSError:
            pass
        return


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
