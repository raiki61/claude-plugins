"""arsenal の入口（arsenal.py）が arsenal の置き場を決める形。

置き場は環境変数 ARSENAL_ROOT だけで決め、起動スクリプト engine/launch/arsenal.ts の在る所だけを採る。入れた arsenal のプラグインは
読まない（そのスキルが同じ頼みで起動する、もう 1 つの入口になるので、入口をスキル skills/arsenal の 1 つにする）。"""

import pathlib
import unittest
import unittest.mock

import arsenal
from . import scratch


class FindRoot(unittest.TestCase):
    def setUp(self):
        self.base = pathlib.Path(scratch())

    def launchable(self, name):
        root = self.base / name
        (root / arsenal.LAUNCH).parent.mkdir(parents=True)
        (root / arsenal.LAUNCH).write_text("", encoding="utf-8")
        return str(root)

    def test_named_root_with_the_launcher_is_used(self):
        named = self.launchable("clone")
        self.assertEqual(arsenal.find_root({arsenal.ROOT_ENV: named}), (named, ""))

    def test_named_root_under_home_is_expanded(self):
        named = self.launchable("clone")
        # ~ を広げる元は、Windows では USERPROFILE、ほかでは HOME
        with unittest.mock.patch.dict("os.environ", {"HOME": str(self.base), "USERPROFILE": str(self.base)}):
            root, why = arsenal.find_root({arsenal.ROOT_ENV: "~/clone"})
        # Windows の expanduser は ~ だけを置き換え、残りの / はそのまま残すので、字でなく置き場として比べる
        self.assertEqual(why, "")
        self.assertEqual(pathlib.Path(root), pathlib.Path(named))

    def test_named_root_without_the_launcher_stops_and_says_where(self):
        root, why = arsenal.find_root({arsenal.ROOT_ENV: str(self.base)})
        self.assertIsNone(root)
        self.assertIn(arsenal.ROOT_ENV, why)

    def test_nothing_named_stops_and_names_the_variable(self):
        for env in ({}, {arsenal.ROOT_ENV: ""}):
            with self.subTest(env=env):
                root, why = arsenal.find_root(env)
                self.assertIsNone(root)
                self.assertIn(arsenal.ROOT_ENV, why)


if __name__ == "__main__":
    unittest.main()
