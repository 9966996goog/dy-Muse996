"""程序文件放哪：打包版统一收进 exe 旁边的「抖音下载器」文件夹。

exe 本身由用户放在桌面双击，程序不能移动自己；但它生成的
static / locale / Volume（配置、缓存、默认下载）都放进桌面上
这一个单独文件夹里，不再散在桌面上。

源码直接跑（没打包）时还是用仓库根目录，不建新文件夹。
"""

import shutil
import sys
from pathlib import Path

APP_FOLDER_NAME = "抖音下载器"

# 旧版散在 exe 旁边的文件夹，第一次运行新版时搬进新文件夹，
# 这样旧配置（包括用户改过的下载目录）不会丢，桌面也收干净。
_LEGACY_FOLDERS = ("Volume", "static", "locale")


def app_home() -> Path:
    """程序生成文件的家目录。"""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent
    exe_dir = Path(sys.executable).resolve().parent
    if exe_dir.name == APP_FOLDER_NAME:
        home = exe_dir
    else:
        home = exe_dir / APP_FOLDER_NAME
        _migrate_legacy(exe_dir, home)
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError:
        return exe_dir
    return home


def _migrate_legacy(exe_dir: Path, home: Path) -> None:
    for name in _LEGACY_FOLDERS:
        old = exe_dir / name
        new = home / name
        if old.is_dir() and not new.exists():
            try:
                home.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old), str(new))
            except OSError:
                pass
