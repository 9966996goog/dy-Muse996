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
        "sessionid_ss=main-cookie",
        cookie_tiktok="sessionid_ss=tk-cookie",
        root="D:/主聊天下载",
        folder_name="主聊天目录",
    )
    (main_volume / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 只抄 Cookie：没有 root/folder_name，默认下载进自己文件夹
    assert read_settings(home / "Volume") == {
        "cookie": "sessionid_ss=main-cookie",
        "cookie_tiktok": "sessionid_ss=tk-cookie",
    }
    # 下载记录一条不抄
    assert not (home / "Volume" / "DouK-Downloader.db").exists()
    # 主聊天版那边只读不写，原样还在
    assert read_cookie(main_volume) == "sessionid_ss=main-cookie"
    assert (main_volume / "DouK-Downloader.db").read_bytes() == b"main-db"


def test_existing_click_settings_never_overwritten(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版已有自己的设置和记录
    click_volume = desktop / "抖音下载器点击版" / "Volume"
    write_settings(click_volume, "sessionid_ss=click-cookie", cookie_tiktok="", root="")
    (click_volume / "DouK-Downloader.db").write_bytes(b"click-db")
    # 主聊天版是另一套 Cookie
    write_settings(
        desktop / "抖音下载器" / "Volume", "sessionid_ss=main-cookie", cookie_tiktok="sessionid_ss=tk-cookie"
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 已有 Cookie 不覆盖，也不再去读主聊天版文件夹：
    # cookie_tiktok 空着也不补，主版用不到它
    assert read_cookie(home / "Volume") == "sessionid_ss=click-cookie"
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
        {"sessionid_ss": "main-cookie"},
        cookie_tiktok={"sessionid_ss": "tk-cookie"},
        root="D:/主聊天下载",
    )
    (main_volume / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    data = read_settings(home / "Volume")
    assert data["cookie"] == {"sessionid_ss": "main-cookie"}
    assert data["cookie_tiktok"] == {"sessionid_ss": "tk-cookie"}
    # 只补 Cookie：点击版自己的下载目录和记录原样保留
    assert data["root"] == "D:/点击版下载"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"click-db"
    # 主聊天版只读不写
    assert read_cookie(main_volume) == {"sessionid_ss": "main-cookie"}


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
        json.dumps({"cookie": "sessionid_ss=root-cookie"}), encoding="utf-8"
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "sessionid_ss=root-cookie"


def test_old_volume_beside_exe_migrates(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "下载"
    exe_dir.mkdir(parents=True)
    write_settings(exe_dir / "Volume", "sessionid_ss=old-cookie", root="")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"records")
    (exe_dir / "Volume" / "Download").mkdir()
    (exe_dir / "Volume" / "Download" / "作品.mp4").write_bytes(b"video")
    # 主聊天版也有 Cookie，但点击版自己的旧设置优先，不去抄它
    write_settings(desktop / "抖音下载器" / "Volume", "sessionid_ss=main-cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    assert read_cookie(home / "Volume") == "sessionid_ss=old-cookie"
    assert (home / "Volume" / "DouK-Downloader.db").read_bytes() == b"records"
    assert (home / "Volume" / "Download" / "作品.mp4").read_bytes() == b"video"
    assert not (exe_dir / "Volume").exists()
    # 主聊天版原样不动
    assert read_cookie(desktop / "抖音下载器" / "Volume") == "sessionid_ss=main-cookie"


def test_exe_inside_main_folder_does_not_steal_it(tmp_path):
    desktop = tmp_path / "Desktop"
    # exe 就放在主聊天版文件夹里打开
    exe_dir = desktop / "抖音下载器"
    write_settings(exe_dir / "Volume", "sessionid_ss=main-cookie", root="D:/主聊天下载")
    (exe_dir / "Volume" / "DouK-Downloader.db").write_bytes(b"main-db")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert home == desktop / "抖音下载器点击版"
    # 只抄到 Cookie，主聊天版的 Volume 和记录没被搬走
    assert read_settings(home / "Volume") == {"cookie": "sessionid_ss=main-cookie"}
    assert read_cookie(exe_dir / "Volume") == "sessionid_ss=main-cookie"
    assert (exe_dir / "Volume" / "DouK-Downloader.db").read_bytes() == b"main-db"


def test_cookie_carried_into_empty_click_settings(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    # 点击版设置已存在但没填 Cookie，自己旧 Volume 里有
    write_settings(
        desktop / "抖音下载器点击版" / "Volume", "", folder_name="Download"
    )
    write_settings(exe_dir / "Volume", "sessionid_ss=old-cookie")

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "sessionid_ss=old-cookie"
    assert read_settings(home / "Volume")["folder_name"] == "Download"


def test_cookie_found_via_user_and_onedrive_desktop(tmp_path):
    """桌面解析指错地方时，还要能从用户目录/OneDrive 桌面找到。"""
    user_home = tmp_path / "用户"
    onedrive = tmp_path / "OneDrive"
    exe_dir = tmp_path / "下载"
    exe_dir.mkdir(parents=True)
    # KnownFolder 指到不存在的位置；真桌面在 OneDrive 下，
    # 主聊天版 Cookie 在那里。用户目录 Desktop 也存在但没主版。
    (user_home / "Desktop").mkdir(parents=True)
    write_settings(
        onedrive / "Desktop" / "抖音下载器" / "Volume",
        "sessionid_ss=onedrive-secret",
    )

    home = app_home(
        exe_dir=exe_dir,
        desktop=tmp_path / "不存在的桌面",
        user_home=user_home,
        environ={"OneDrive": str(onedrive)},
    )
    assert read_cookie(home / "Volume") == "sessionid_ss=onedrive-secret"
    diagnostic = (home / "Cookie诊断日志.txt").read_text(encoding="utf-8-sig")
    assert "抖音下载器" in diagnostic
    assert "onedrive-secret" not in diagnostic


def test_residual_click_cookie_without_session_is_replaced(tmp_path):
    """点击版 Cookie 有内容但没有 sessionid_ss，算没填好，要补。"""
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    write_settings(
        desktop / "抖音下载器点击版" / "Volume",
        {"foo": "bar"},
        root="D:/点击版下载",
    )
    write_settings(
        desktop / "抖音下载器" / "Volume",
        "other=1; sessionid_ss=main-secret",
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    data = read_settings(home / "Volume")
    assert data["cookie"] == "other=1; sessionid_ss=main-secret"
    assert data["root"] == "D:/点击版下载"


def test_gbk_encoded_main_settings_can_be_read(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    write_settings(desktop / "抖音下载器点击版" / "Volume", "")
    main_volume = desktop / "抖音下载器" / "Volume"
    main_volume.mkdir(parents=True)
    payload = json.dumps(
        {"cookie": "sessionid_ss=gbk-secret", "root": "D:/中文下载目录"},
        ensure_ascii=False,
    )
    (main_volume / "settings.json").write_bytes(payload.encode("gb18030"))

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "sessionid_ss=gbk-secret"


def test_unreadable_click_settings_backed_up_before_fill(tmp_path):
    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "elsewhere"
    exe_dir.mkdir(parents=True)
    click_volume = desktop / "抖音下载器点击版" / "Volume"
    click_volume.mkdir(parents=True)
    (click_volume / "settings.json").write_text(
        '{"root": "D:/别丢", 坏掉的JSON', encoding="utf-8"
    )
    write_settings(
        desktop / "抖音下载器" / "Volume", "sessionid_ss=main-secret"
    )

    home = app_home(exe_dir=exe_dir, desktop=desktop)
    assert read_cookie(home / "Volume") == "sessionid_ss=main-secret"
    backups = list(click_volume.glob("settings.json.读不懂备份-*"))
    assert len(backups) == 1
    assert "别丢" in backups[0].read_text(encoding="utf-8")


def test_manual_recover_cookie_and_diagnostic_has_no_value(tmp_path):
    from src.app_paths import recover_cookie

    desktop = tmp_path / "Desktop"
    exe_dir = tmp_path / "下载"
    exe_dir.mkdir(parents=True)
    home = desktop / "抖音下载器点击版"
    write_settings(home / "Volume", "")
    write_settings(
        desktop / "抖音下载器" / "Volume", "sessionid_ss=manual-secret"
    )

    result = recover_cookie(home=home, exe_dir=exe_dir, desktop=desktop)
    assert result["found"] is True
    assert read_cookie(home / "Volume") == "sessionid_ss=manual-secret"
    diagnostic = Path(result["diagnostic_path"]).read_text(encoding="utf-8-sig")
    assert str(home) in diagnostic
    assert "sessionid_ss" in diagnostic
    assert "manual-secret" not in diagnostic

    # 再点一次：已经好了，不覆盖
    again = recover_cookie(home=home, exe_dir=exe_dir, desktop=desktop)
    assert again["already_valid"] is True
    assert again["found"] is False


def test_engine_settings_read_gbk_cookie(tmp_path):
    """诊断能读 GBK 设置，引擎 Settings.read 也必须能读到 Cookie。"""
    from types import SimpleNamespace

    from src.config.settings import Settings

    volume = tmp_path / "Volume"
    volume.mkdir(parents=True)
    payload = json.dumps(
        {
            "cookie": {"sessionid_ss": "gbk-secret"},
            "root": "D:/中文下载目录",
        },
        ensure_ascii=False,
    )
    (volume / "settings.json").write_bytes(payload.encode("gb18030"))
    console = SimpleNamespace(
        info=lambda *a, **k: None,
        error=lambda *a, **k: None,
        print=lambda *a, **k: None,
    )
    data = Settings(volume, console).read()
    assert data["cookie"] == {"sessionid_ss": "gbk-secret"}
    assert data["root"] == "D:/中文下载目录"


def test_engine_settings_unreadable_backed_up_before_update(tmp_path):
    """设置读不懂时不能拿空配置直接覆盖：写入前先备份原文件。"""
    from types import SimpleNamespace

    from src.config.settings import Settings

    volume = tmp_path / "Volume"
    volume.mkdir(parents=True)
    (volume / "settings.json").write_text(
        '{"root": "D:/别丢", 坏掉的JSON', encoding="utf-8"
    )
    console = SimpleNamespace(
        info=lambda *a, **k: None,
        error=lambda *a, **k: None,
        print=lambda *a, **k: None,
    )
    settings = Settings(volume, console)
    data = settings.read()
    assert data["cookie"] == ""
    # 改返回值不能污染类上的默认配置
    data["cookie"] = "sessionid_ss=new-secret"
    assert Settings.default["cookie"] == ""
    settings.update(data)
    backups = list(volume.glob("settings.json.读不懂备份-*"))
    assert len(backups) == 1
    assert "别丢" in backups[0].read_text(encoding="utf-8")
    assert read_cookie(volume) == "sessionid_ss=new-secret"
