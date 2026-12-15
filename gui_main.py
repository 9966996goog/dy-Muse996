"""dy 下载器 · 主版（软件界面）入口。

原来的命令行入口是 main.py，没有动；
这个文件是新加的图形界面入口。
"""

import shutil
import sys
from pathlib import Path


def _prepare_bundled_files():
    """单文件版（PyInstaller onefile）第一次打开时，把 exe 里带着的
    static / locale 两个文件夹放到桌面「抖音下载器」文件夹里。

    业务代码是按「抖音下载器」文件夹找这些文件的，
    不放出来签名脚本和翻译文件就找不到。已经有了就不重复放。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return
    from src.app_paths import app_home

    # 放进桌面「抖音下载器」文件夹，不散在 exe 旁边
    base = app_home()
    for name in ("static", "locale"):
        source = Path(meipass, name)
        target = base / name
        if source.is_dir() and not target.exists():
            try:
                shutil.copytree(source, target)
            except OSError:
                pass


_prepare_bundled_files()

from src.gui.app import main

if __name__ == "__main__":
    main()
