# -*- coding: utf-8 -*-
"""程序文件放哪：点击版自己一个桌面「抖音下载器点击版」文件夹。

不管 exe 放在桌面、「下载」文件夹还是别处，Volume（设置含
Cookie、下载记录、缓存、默认下载）永远用桌面上这一个文件夹，
跟主聊天版的桌面「抖音下载器」完全分开，免得两个程序共用
一套文件互串。桌面位置先问 Windows 本身（桌面可能被
OneDrive 等重定向），问不到再退到用户目录下的 Desktop，
再不行才退回 exe 旁边，保证打得开。

只有点击版文件夹首次创建、里面还没有设置时，才去主聊天版
文件夹里把 Cookie 抄一份过来，免得用户重填；只抄 Cookie，
不抄下载记录、不抄下载目录设置。之后两边完全独立，互不
读写。点击版之前在 exe 旁边生成过的旧 Volume 会搬/合并
进来；点击版已有的设置/Cookie/记录绝不覆盖。源码直接跑
（没打包）时用仓库根目录。
"""

import json
import shutil
import sys
from pathlib import Path

APP_FOLDER_NAME = "抖音下载器点击版"

# 主聊天版的文件夹：只在点击版首次创建、还没有设置时，
# 从里面抄一份 Cookie 过来；平时绝不读写它来运行。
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
    它只作首次抄 Cookie 的来源（见 _copy_cookie_from_main）。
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
    点击版已有带 Cookie 的设置就原样保留；已有设置还没填
    Cookie、点击版旧位置有，就把 Cookie 补过去，其余不动。

    点击版文件夹首次创建、里面还没有设置、旧位置也没迁来
    设置时，才从主聊天版文件夹只抄一份 Cookie 过来。
    """
    target_settings = home / "Volume" / "settings.json"
    had_settings = target_settings.is_file()
    try:
        old_homes = _old_homes(exe_dir, desktop, home)
    except Exception:
        old_homes = []
    _carry_cookie(old_homes, home)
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
    if not had_settings and not target_settings.is_file():
        _copy_cookie_from_main(desktop, home)


def _copy_cookie_from_main(desktop: Path | None, home: Path) -> None:
    """首次创建点击版文件夹时，从主聊天版只抄 Cookie 过来。

    只写 cookie（和 cookie_tiktok）两项，其余设置由原版引擎
    按默认值补齐：下载目录默认进点击版自己文件夹，下载记录
    一条不抄，免得误跳过没下到这边的作品。主聊天版那边
    只读不写；抄不到就什么都不做，用户自己填即可。
    """
    if desktop is None:
        return
    source = _read_settings(
        desktop / _MAIN_FOLDER_NAME / "Volume" / "settings.json"
    )
    if not source or not str(source.get("cookie") or "").strip():
        return
    data = {"cookie": source["cookie"]}
    if str(source.get("cookie_tiktok") or "").strip():
        data["cookie_tiktok"] = source["cookie_tiktok"]
    target = home / "Volume" / "settings.json"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        encoding = "utf-8-sig" if sys.platform == "win32" else "utf-8"
        with target.open("x", encoding=encoding) as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
    except OSError:
        pass


def _read_settings(path: Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _carry_cookie(old_homes: list[Path], home: Path) -> None:
    """点击版设置没 Cookie、点击版旧设置有，把 Cookie 补过去。"""
    target = home / "Volume" / "settings.json"
    if not target.is_file():
        return  # 点击版还没有设置，整份旧设置随后会搬过来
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
