# -*- coding: utf-8 -*-
"""点击版文件位置测试：跟主聊天版共用桌面「抖音下载器」文件夹。

exe 放哪都认桌面那一个；桌面已有 Cookie 不覆盖；点击版旧版
在 exe 旁边生成的 Volume 能迁过去且不丢 Cookie 和记录。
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


def read_cookie(volume: Path) -> str:
    data = json.loads((volume / "settings.json").read_text(encoding="utf-8-sig"))
    return data.get("cookie", "")


def test_exe_anywhere_uses_desktop_folder(tmp_path):
    desktop = tmp_path / "OneDrive" / "桌面"
    exe_dir = tmp_path / "下载" / "随便一个地方"
    exe_dir.mkdir(parents=True)
    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器"
    assert home.is_dir()
    # exe 旁边不新建 Volume，也不新建「抖音下载器」文件夹
    assert not (exe_dir / "Volume").exists()
    assert not (exe_dir / "抖音下载器").exists()


def test_desktop_cookie_not_overwritten(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 桌面已有主聊天版的设置和记录
    write_settings(desktop / "抖音下载器" / "Volume", "桌面Cookie", root="")
    (desktop / "抖音下载器" / "Volume" / "DouK-Downloader.db").write_bytes(b"desktop-db")
    # exe 旁边旧 Volume 里是另一套
    write_settings(exe_dir / "Volume", "旧Cookie")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"old-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器"
    assert read_cookie(home / "Volume") == "桌面Cookie"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"desktop-db"


def test_old_volume_beside_exe_migrates(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "下载"
    exe_dir.mkdir(parents=True)
    write_settings(exe_dir / "Volume", "旧Cookie", root="")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"records")
    (exe_dir / "Volume" / "Download").mkdir()
    (exe_dir / "Volume" / "Download" / "作品.mp4").write_bytes(b"video")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器"
    assert read_cookie(home / "Volume") == "旧Cookie"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"records"
    assert (home / "Volume" / "Download" / "作品.mp4").read_bytes() == b"video"
    assert not (exe_dir / "Volume").exists()


def test_cookie_carried_into_empty_desktop_settings(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 桌面设置已存在但没填 Cookie，旧 Volume 里有
    write_settings(desktop / "抖音下载器" / "Volume", "", folder_name="Download")
    write_settings(exe_dir / "Volume", "旧Cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "旧Cookie"
    data = json.loads((home / "Volume" / "settings.json").read_text(encoding="utf-8-sig"))
    assert data["folder_name"] == "Download"
