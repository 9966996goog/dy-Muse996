from sys import platform

from cx_Freeze import Executable, setup

build_exe_options = {
    "packages": [
        "rich",
        "uvicorn",
        "tkinter",
    ],
    "include_files": [
        ("locale", "locale"),
        ("static", "static"),
    ],
    "include_msvcr": True,
}

executables = [
    Executable(
        script="main.py",
        icon="./static/images/DouK-Downloader",
        target_name="DouK-Downloader",
    ),
    # 主版软件界面入口（原命令行入口保留不动）
    Executable(
        script="gui_main.py",
        icon="./static/images/DouK-Downloader",
        target_name="DouK-Downloader-GUI",
        # 界面程序不需要黑框命令行窗口（只在 Windows 上有这个说法）
        base="Win32GUI" if platform == "win32" else None,
    ),
]

setup(
    name="DouK-Downloader",
    options={"build_exe": build_exe_options},
    executables=executables,
)
