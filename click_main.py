# -*- coding: utf-8 -*-
"""抖音下载器 v5.8.1003 点击版入口：双击打开窗口，鼠标操作。

下载逻辑与原版命令版完全相同（见 src/application/main_click.py
说明）；文件用点击版自己的桌面「抖音下载器点击版」文件夹，
exe 放哪都用这一套 Cookie、下载记录、设置和下载目录。
"""

import sys
from pathlib import Path


def _fix_frozen_locale() -> None:
    # PyInstaller 单文件把 locale 打包在临时目录里，而原版翻译
    # 模块按 exe 所在目录找 locale；指回打包目录，切换语言的
    # 日志翻译才能找到。Volume 在桌面「抖音下载器点击版」文件夹里。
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


def _report_crash(error: BaseException) -> None:
    # 窗口版没有命令窗口，出错时把原因写到 exe 旁边的文件里，
    # 并弹一个提示框，避免双击没反应又不知道为什么
    import traceback

    text = "".join(
        traceback.format_exception(type(error), error, error.__traceback__)
    )
    try:
        base = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path.cwd()
        )
        (base / "抖音下载器-出错日志.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "程序出错了，原因写在 exe 旁边的「抖音下载器-出错日志.txt」里。",
            "抖音下载器 v5.8.1003 点击版",
            0x10,
        )
    except Exception:
        print(text)


if __name__ == "__main__":
    try:
        main()
    except BaseException as error:  # noqa: BLE001 - 窗口版要留出错原因
        _report_crash(error)
