"""原画质量默认打开 + 老用户一次性迁移测试。

三种情况：
1. 全新安装（没有 settings.json）：原画质量默认开；
2. 老用户升级（settings.json 里存着 original_quality=false）：
   新版第一次读自动变开，Cookie 等其他设置不动；
3. 迁移后用户在设置里自己关掉：重启仍关，不强行打开。

跑法：python3 -m unittest tests.test_original_quality_migration -v
（不需要装任何库：settings.py 用假的父包加载，绕开业务依赖。）
"""

import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_settings_module():
    """只加载 src/config/settings.py 本身，不触发包里的业务依赖。"""
    pkg = types.ModuleType("dytest_pkg")
    pkg.__path__ = []
    config_pkg = types.ModuleType("dytest_pkg.config")
    config_pkg.__path__ = []
    custom = types.ModuleType("dytest_pkg.custom")
    custom.IMPERSONATE = "chrome"
    translation = types.ModuleType("dytest_pkg.translation")
    translation._ = lambda text: text
    sys.modules.update(
        {
            "dytest_pkg": pkg,
            "dytest_pkg.config": config_pkg,
            "dytest_pkg.custom": custom,
            "dytest_pkg.translation": translation,
        }
    )
    spec = importlib.util.spec_from_file_location(
        "dytest_pkg.config.settings", ROOT / "src" / "config" / "settings.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


Settings = load_settings_module().Settings
MIGRATION_KEY = Settings.original_quality_migration_key


class FakeConsole:
    def info(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


class OriginalQualityMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def read(self) -> dict:
        return Settings(self.root, FakeConsole()).read()

    def saved(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8-sig"))

    def write_old(self, **extra):
        data = {"cookie": "my-cookie", "original_quality": False, **extra}
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_fresh_install_defaults_on(self):
        data = self.read()
        self.assertTrue(data["original_quality"])
        self.assertTrue(self.saved()["original_quality"])
        self.assertTrue(self.saved()[MIGRATION_KEY])

    def test_old_user_upgrades_to_on_once(self):
        self.write_old()
        data = self.read()
        self.assertTrue(data["original_quality"])
        self.assertEqual(data["cookie"], "my-cookie")
        saved = self.saved()
        self.assertTrue(saved["original_quality"])
        self.assertTrue(saved[MIGRATION_KEY])
        self.assertEqual(saved["cookie"], "my-cookie")

    def test_user_turning_off_stays_off(self):
        self.write_old()
        self.read()  # 第一次用新版：迁移打开
        # 用户在设置里自己关掉（照界面保存的路子：读出来改了再写回）
        settings = Settings(self.root, FakeConsole())
        data = settings.read()
        data["original_quality"] = False
        settings.update(data)
        # 重启再读：保持关，不强行打开
        self.assertFalse(self.read()["original_quality"])
        self.assertFalse(self.saved()["original_quality"])


if __name__ == "__main__":
    unittest.main()
