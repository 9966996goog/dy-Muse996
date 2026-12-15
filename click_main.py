# -*- coding: utf-8 -*-
"""抖音下载器 v5.8.1003 点击版入口：双击打开窗口，鼠标操作。

下载逻辑与原版命令版完全相同（见 src/application/main_click.py
说明）；Volume 仍在 exe 旁边，放进原命令版文件夹即可沿用
Cookie、下载记录和设置。
"""

import sys
from pathlib import Path


def _fix_frozen_locale() -> None:
    # PyInstaller 单文件把 locale 打包在临时目录里，而原版翻译
    # 模块按 exe 所在目录找 locale；指回打包目录，切换语言的
    # 日志翻译才能找到。Volume 的位置不受影响，仍在 exe 旁边。
    meipass = getattr(sys, "_MEIPASS", None)
    if not meipass:
        return
    locale_dir = Path(meipass) / "locale"
    if not locale_dir.is_dir():
        return
    try:
        from src.translation.translate import TranslationManager

        manager = TranslationManager()
        manager.localedir = locale_dir
        manager.current_translator = manager.setup_translation(
            manager.get_language_code()
        )
    except Exception:
        pass


def main() -> None:
    _fix_frozen_locale()
    from src.application.main_click import run_click

    run_click()


if __name__ == "__main__":
    main()
