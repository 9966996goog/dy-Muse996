# -*- coding: utf-8 -*-
"""点击版文件位置测试：自己一个桌面「抖音下载器点击版」文件夹。

exe 放哪都认桌面那一个，跟主聊天版的「抖音下载器」完全分开；
首次创建、还没有设置时只从主聊天版抄一份 Cookie（不抄记录、
不抄下载目录）；已有点击版设置绝不覆盖；点击版旧版在 exe
旁边生成的 Volume 能迁过去且不丢 Cookie 和记录。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.app_paths import app_home


def write_settings(volume: Path, cookie: str, **extra) -> None:
    volume.mkdir(parents=True, exist_ok=True)
    data = {"cookie": cookie, **extra}
    (volume / "settings.json").write_text(
        json.dumps(data, ensure_ascii=False), encoding="utf-8"
    )


def read_settings(volume: Path) -> dict:
    return json.loads((volume / "settings.json").read_text(encoding="utf-8-sig"))


def read_cookie(volume: Path) -> str:
    return read_settings(volume).get("cookie", "")


def test_exe_anywhere_uses_own_desktop_folder(tmp_path):
    desktop = tmp_path / "OneDrive" / "桌面"
    exe_dir = tmp_path / "下载" / "随便一个地方"
    exe_dir.mkdir(parents=True)
    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    assert home.is_dir()
    # exe 旁边不新建 Volume，也不新建任何程序文件夹
    assert not (exe_dir / "Volume").exists()
    assert not (exe_dir / "抖音下载器点击版").exists()
    # 主聊天版文件夹不存在时不去创建它
    assert not (desktop / "抖音下载器").exists()


def test_first_run_copies_only_cookie_from_main(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 主聊天版已有 Cookie、下载目录设置和下载记录
    main_volume = desktop / "抖音下载器" / "Volume"
    write_settings(
        main_volume,
        "主聊天Cookie",
        cookie_tiktok="tk",
        root="D:/主聊天下载",
        folder_name="主聊天目录",
    )
    (main_volume / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 只抄 Cookie：没有 root/folder_name，默认下载进自己文件夹
    assert read_settings(home / "Volume") == {
        "cookie": "主聊天Cookie",
        "cookie_tiktok": "tk",
    }
    # 下载记录一条不抄
    assert not (home / "Volume" / "DouK-Downloader.db").exists()
    # 主聊天版那边只读不写，原样还在
    assert read_cookie(main_volume) == "主聊天Cookie"
    assert (main_volume / "DouK-Downloader.db").read_bytes() == b"main-db"


def test_existing_click_settings_never_overwritten(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版已有自己的设置和记录
    click_volume = desktop / "抖音下载器点击版" / "Volume"
    write_settings(click_volume, "点击版Cookie", root="")
    (click_volume / "DouK-Downloader.db").write_bytes(b"click-db")
    # 主聊天版是另一套 Cookie
    write_settings(desktop / "抖音下载器" / "Volume", "主聊天Cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    assert read_cookie(home / "Volume") == "点击版Cookie"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"click-db"


def test_no_recopy_after_first_run(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 第一次打开时主聊天版还没有 Cookie，点击版建了空设置
    home = app_home(exe_dir=exe_dir, desktop=desktop)
    write_settings(home / "Volume", "", root="")
    # 之后主聊天版填了 Cookie，点击版也不再去抄，两边独立
    write_settings(desktop / "抖音下载器" / "Volume", "主聊天Cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == ""


def test_old_volume_beside_exe_migrates(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "下载"
    exe_dir.mkdir(parents=True)
    write_settings(exe_dir / "Volume", "旧Cookie", root="")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"records")
    (exe_dir / "Volume" / "Download").mkdir()
    (exe_dir / "Volume" / "Download" / "作品.mp4").write_bytes(b"video")
    # 主聊天版也有 Cookie，但点击版自己的旧设置优先，不去抄它
    write_settings(desktop / "抖音下载器" / "Volume", "主聊天Cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    assert read_cookie(home / "Volume") == "旧Cookie"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"records"
    assert (home / "Volume" / "Download" / "作品.mp4").read_bytes() == b"video"
    assert not (exe_dir / "Volume").exists()
    # 主聊天版原样不动
    assert read_cookie(desktop / "抖音下载器" / "Volume") == "主聊天Cookie"


def test_exe_inside_main_folder_does_not_steal_it(tmp_path):
    desktop = tmp_path / "Desktop"
    # exe 就放在主聊天版文件夹里打开
    exe_dir = desktop / "抖音下载器"
    write_settings(exe_dir / "Volume", "主聊天Cookie", root="D:/主聊天下载")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 只抄到 Cookie，主聊天版的 Volume 和记录没被搬走
    assert read_settings(home / "Volume") == {"cookie": "主聊天Cookie"}
    assert read_cookie(exe_dir / "Volume") == "主聊天Cookie"
    assert (exe_dir / "Volume" / "DouK-Downloader.db").read_bytes() == b"main-db"


def test_cookie_carried_into_empty_click_settings(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版设置已存在但没填 Cookie，自己旧 Volume 里有
    write_settings(
        desktop / "抖音下载器点击版" / "Volume", "", folder_name="Download"
    )
    write_settings(exe_dir / "Volume", "旧Cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "旧Cookie"
    assert read_settings(home / "Volume")["folder_name"] == "Download"
