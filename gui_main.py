"""dy 下载器 · 主版（软件界面）入口。

原来的命令行入口是 main.py，没有动；
这个文件是新加的图形界面入口。
"""

import shutil
import sys
from pathlib import Path


def _prepare_bundled_files():
    """单文件版（PyInstaller onefile）第一次打开时，把 exe 里带着的
    static / locale 两个文件夹放到 exe 旁边。

    业务代码是按“exe 所在目录”找这些文件的（和以前文件夹版的放法一样），
    不放出来签名脚本和翻译文件就找不到。已经有了就不重复放。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return
    base = Path(sys.executable).resolve().parent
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
