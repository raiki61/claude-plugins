"""arsenal の入口（arsenal.py）が arsenal の置き場を決める順と、会話の口（claudex.py）が入れたプラグインの置き場を読む形。

置き場は、環境変数 ARSENAL_ROOT が先、無ければ入れた arsenal のプラグイン。どちらも起動スクリプト engine/launch/arsenal.ts の在る所だけを採る。"""

import json
import pathlib
import subprocess
import unittest

import arsenal
import claudex
from . import scratch


def _done(code, out):
    return subprocess.CompletedProcess([], code, stdout=out, stderr="")


class FindRoot(unittest.TestCase):
    def setUp(self):
        self.base = pathlib.Path(scratch())

    def launchable(self, name):
        root = self.base / name
        (root / arsenal.LAUNCH).parent.mkdir(parents=True)
        (root / arsenal.LAUNCH).write_text("", encoding="utf-8")
        return str(root)

    def test_named_root_wins_over_the_installed_plugin(self):
        named, plugin = self.launchable("clone"), self.launchable("plugin")
        got = arsenal.find_root({arsenal.ROOT_ENV: named}, plugin_paths=lambda name: ([plugin], ""))
        self.assertEqual(got, (named, ""))

    def test_named_root_without_the_launcher_stops_and_says_where(self):
        root, why = arsenal.find_root({arsenal.ROOT_ENV: str(self.base)}, plugin_paths=lambda name: ([], "unused"))
        self.assertIsNone(root)
        self.assertIn(arsenal.ROOT_ENV, why)

    def test_installed_plugin_is_used_when_nothing_is_named(self):
        plugin = self.launchable("plugin")
        asked = []
        got = arsenal.find_root({}, plugin_paths=lambda name: (asked.append(name), ([str(self.base / "empty"), plugin], ""))[1])
        self.assertEqual(got, (plugin, ""))
        self.assertEqual(asked, [arsenal.PLUGIN])

    def test_nothing_found_passes_on_the_reason(self):
        self.assertEqual(arsenal.find_root({}, plugin_paths=lambda name: ([], "入っていない")), (None, "入っていない"))


class PluginPaths(unittest.TestCase):
    def test_reads_install_paths_of_the_named_plugin_only(self):
        listed = json.dumps([{"id": "arsenal@arsenal", "installPath": "/a"}, {"id": "arsenal-extra@m", "installPath": "/b"},
                             {"id": "works-dispatch@raiki61", "installPath": "/c"}])
        self.assertEqual(claudex.plugin_paths("arsenal", runner=lambda argv: _done(0, listed)), (["/a"], ""))

    def test_disabled_plugin_is_not_used(self):
        listed = json.dumps([{"id": "arsenal@arsenal", "installPath": "/a", "enabled": False}])
        paths, why = claudex.plugin_paths("arsenal", runner=lambda argv: _done(0, listed))
        self.assertEqual(paths, [])
        self.assertTrue(why)

    def test_failures_return_no_paths_and_a_reason(self):
        for runner in (lambda argv: _done(1, ""), lambda argv: _done(0, "not json"), lambda argv: _done(0, "[]")):
            with self.subTest(runner=runner):
                paths, why = claudex.plugin_paths("arsenal", runner=runner)
                self.assertEqual(paths, [])
                self.assertTrue(why)


if __name__ == "__main__":
    unittest.main()
