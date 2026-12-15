"""app_home 路径逻辑测试：假装打包版 exe 放在下载文件夹等场景。

跑法：python3 -m unittest tests.test_app_paths -v
（在仓库根目录跑；不需要装任何库。）
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import app_paths


def write_settings(home: Path, cookie: str, **extra) -> Path:
    volume = home / "Volume"
    volume.mkdir(parents=True, exist_ok=True)
    path = volume / "settings.json"
    path.write_text(
        json.dumps({"cookie": cookie, **extra}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def read_cookie(home: Path) -> str:
    data = json.loads(
        (home / "Volume" / "settings.json").read_text(encoding="utf-8-sig")
    )
    return data.get("cookie", "")


class AppHomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.desktop = root / "Desktop"
        self.desktop.mkdir()
        self.downloads = root / "Downloads"
        self.downloads.mkdir()
        self.desktop_home = self.desktop / "抖音下载器"
        app_paths._cached_home = None

    def tearDown(self):
        app_paths._cached_home = None
        self.tmp.cleanup()

    def run_frozen(self, exe_dir: Path, desktop: Path | None = ...) -> Path:
        """假装打包版：exe 在 exe_dir，Windows 报的桌面是 desktop。"""
        app_paths._cached_home = None
        if desktop is ...:
            desktop = self.desktop
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(sys, "executable", str(exe_dir / "抖音下载器.exe")),
            mock.patch.object(
                app_paths, "_known_folder_desktop", return_value=desktop
            ),
        ):
            return app_paths.app_home()

    def test_exe_in_downloads_uses_desktop_folder(self):
        home = self.run_frozen(self.downloads)
        self.assertEqual(home, self.desktop_home.resolve())
        self.assertTrue(home.is_dir())
        self.assertFalse((self.downloads / "抖音下载器").exists())

    def test_exe_on_desktop_uses_same_folder(self):
        home = self.run_frozen(self.desktop)
        self.assertEqual(home, self.desktop_home.resolve())

    def test_old_settings_in_downloads_migrate_to_desktop(self):
        old_home = self.downloads / "抖音下载器"
        write_settings(old_home, "old-cookie", root="D:/视频")
        home = self.run_frozen(self.downloads)
        self.assertEqual(read_cookie(home), "old-cookie")
        data = json.loads(
            (home / "Volume" / "settings.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(data["root"], "D:/视频")
        self.assertFalse((old_home / "Volume" / "settings.json").exists())

    def test_desktop_settings_with_cookie_not_overwritten(self):
        write_settings(self.desktop_home, "desktop-cookie")
        write_settings(self.downloads / "抖音下载器", "downloads-cookie")
        home = self.run_frozen(self.downloads)
        self.assertEqual(read_cookie(home), "desktop-cookie")

    def test_empty_desktop_cookie_filled_from_old(self):
        write_settings(self.desktop_home, "", root="E:/我的下载")
        write_settings(self.downloads / "抖音下载器", "old-cookie")
        home = self.run_frozen(self.downloads)
        data = json.loads(
            (home / "Volume" / "settings.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(data["cookie"], "old-cookie")
        self.assertEqual(data["root"], "E:/我的下载")  # 桌面原设置其余不动

    def test_scattered_volume_next_to_exe_migrates(self):
        write_settings(self.downloads, "scattered-cookie")
        unrelated = self.downloads / "static"
        unrelated.mkdir()
        (unrelated / "别人的文件.txt").write_text("别搬我", encoding="utf-8")
        home = self.run_frozen(self.downloads)
        self.assertEqual(read_cookie(home), "scattered-cookie")
        self.assertTrue((unrelated / "别人的文件.txt").exists())

    def test_desktop_unknown_falls_back_to_home_desktop(self):
        fake_home = Path(self.tmp.name) / "用户目录"
        fake_home.mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            home = self.run_frozen(self.downloads, desktop=None)
        self.assertEqual(home, (fake_home / "Desktop" / "抖音下载器").resolve())

    def test_no_desktop_at_all_falls_back_next_to_exe(self):
        missing = Path(self.tmp.name) / "不存在的用户目录"
        with mock.patch.dict(os.environ, {"HOME": str(missing)}):
            home = self.run_frozen(self.downloads, desktop=None)
        self.assertEqual(home, (self.downloads / "抖音下载器").resolve())

    def test_desktop_folder_uncreatable_falls_back_next_to_exe(self):
        blocker = Path(self.tmp.name) / "假桌面"
        blocker.write_text("这是一个文件不是文件夹", encoding="utf-8")
        home = self.run_frozen(self.downloads, desktop=blocker)
        self.assertEqual(home, (self.downloads / "抖音下载器").resolve())

    def test_source_run_uses_repo_root(self):
        app_paths._cached_home = None
        with mock.patch.object(sys, "frozen", False, create=True):
            home = app_paths.app_home()
        self.assertEqual(home, Path(app_paths.__file__).resolve().parent.parent)


if __name__ == "__main__":
    unittest.main()
