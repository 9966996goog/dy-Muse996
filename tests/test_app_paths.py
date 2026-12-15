# -*- coding: utf-8 -*-
"""点击版文件位置测试：自己一个桌面「抖音下载器点击版」文件夹。

exe 放哪都认桌面那一个，跟主聊天版的「抖音下载器」完全分开；
点击版 Cookie 为空时每次启动都从主聊天版/旧位置只补 Cookie
（不抄记录、不抄下载目录）；点击版已有 Cookie 绝不覆盖；
点击版旧版在 exe 旁边生成的 Volume 能迁过去且不丢记录。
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
    write_settings(click_volume, "点击版Cookie", cookie_tiktok="", root="")
    (click_volume / "DouK-Downloader.db").write_bytes(b"click-db")
    # 主聊天版是另一套 Cookie
    write_settings(
        desktop / "抖音下载器" / "Volume", "主聊天Cookie", cookie_tiktok="tk"
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 已有 Cookie 不覆盖，也不再去读主聊天版文件夹：
    # cookie_tiktok 空着也不补，主版用不到它
    assert read_cookie(home / "Volume") == "点击版Cookie"
    assert read_settings(home / "Volume")["cookie_tiktok"] == ""
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"click-db"


def test_empty_click_cookie_filled_from_main_on_later_run(tmp_path):
    """用户实测的坑：先打开过旧版，点击版已有空 Cookie 设置，
    之后每次启动都要能从主聊天版补上，不用重填。"""
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版已有一份空 Cookie 设置（旧版打开时建的），
    # 里面还有自己的其他设置，不能被冲掉
    click_volume = desktop / "抖音下载器点击版" / "Volume"
    write_settings(click_volume, "", cookie_tiktok="", root="D:/点击版下载")
    (click_volume / "DouK-Downloader.db").write_bytes(b"click-db")
    # 主聊天版有 Cookie（原版存法是字典），也有记录和下载目录
    main_volume = desktop / "抖音下载器" / "Volume"
    write_settings(
        main_volume,
        {"sessionid_ss": "主聊天Cookie"},
        cookie_tiktok={"sessionid_ss": "tk"},
        root="D:/主聊天下载",
    )
    (main_volume / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    data = read_settings(home / "Volume")
    assert data["cookie"] == {"sessionid_ss": "主聊天Cookie"}
    assert data["cookie_tiktok"] == {"sessionid_ss": "tk"}
    # 只补 Cookie：点击版自己的下载目录和记录原样保留
    assert data["root"] == "D:/点击版下载"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"click-db"
    # 主聊天版只读不写
    assert read_cookie(main_volume) == {"sessionid_ss": "主聊天Cookie"}


def test_main_without_cookie_keeps_empty_and_no_error(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    write_settings(desktop / "抖音下载器点击版" / "Volume", "", root="")
    write_settings(desktop / "抖音下载器" / "Volume", "", root="D:/主聊天下载")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == ""
    assert read_settings(home / "Volume")["root"] == ""


def test_cookie_found_in_alternate_main_locations(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版 Cookie 是空字典存法，也算没填
    write_settings(desktop / "抖音下载器点击版" / "Volume", {}, root="")
    # 主聊天版 settings.json 直接放在文件夹根（旧位置）
    main_folder = desktop / "抖音下载器"
    main_folder.mkdir(parents=True)
    (main_folder / "settings.json").write_text(
        json.dumps({"cookie": "根目录Cookie"}), encoding="utf-8"
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "根目录Cookie"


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
