#!/usr/bin/env python3
"""VS Code の拡張 attention/vscode-opener/extension.js を、偽の vscode の API を渡して node で動かし、置いた頼みへの答えを固定する。

固定するのは: 頼みを古い順に 1 回ずつ開くこと、いつもフォーカスを取らないこと、行・プレビュー・前からのタブの扱い、エディタの拡張が
無いときの既定の開き方、古い頼みと形の違う頼みを開かないこと、ホームの下の通常のファイルのほかは断って訳を返すこと、動いている印を書いて
窓を閉じるときに消すこと。頼む側（attention/scripts/lib/vscode_opener.py）と約束が揃うかは catchup_html_settings.py が見る。
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from typing import Optional, TypedDict

from typed_values import given

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

EXTENSION = pathlib.Path(__file__).resolve().parent.parent / "attention" / "vscode-opener" / "extension.js"
NODE = shutil.which("node")

# 標準入力の JSON（{"extension", "tabs", "missing", "requests"}）を読み、拡張を動かして頼みを置き、2 回ぶん見に来るのを待って、
# {"calls"（打たれた VS Code のコマンド）, "acks", "alive", "gone"} を 1 行で出す。missing は拡張の入っていないエディタの view type。
# 頼みの age（秒）は、その頼みが何秒前の物か
RUNNER = r"""
const Module = require('module'), fs = require('fs'), os = require('os'), path = require('path');
const job = JSON.parse(fs.readFileSync(0, 'utf8')), calls = [];
class TabInputText { constructor(uri) { this.uri = uri; } }
class TabInputCustom { constructor(uri, viewType) { this.uri = uri; this.viewType = viewType; } }
class Range { constructor(...at) { this.at = at; } }
const file = p => ({ path: p, toString: () => 'file://' + p });
const tabs = job.tabs.map(t => ({ isPreview: t.preview, group: { viewColumn: t.column },
  input: t.custom ? new TabInputCustom(file(t.path), t.custom) : new TabInputText(file(t.path)) }));
const vscode = { TabInputText, TabInputCustom, Range, Uri: { file }, ViewColumn: { Beside: -2 }, workspace: { name: 'window' },
  window: { tabGroups: { all: [{ tabs }] } },
  commands: { async executeCommand(name, uri, ...rest) {
    const options = rest.pop();
    calls.push({ name, file: path.basename(uri.path), editor: rest[0] || null, options });
    if (name === 'vscode.openWith' && rest[0] === job.missing) throw new Error('no such editor');
  } } };
const load = Module._load;
Module._load = (id, ...rest) => (id === 'vscode' ? vscode : load(id, ...rest));
const context = { subscriptions: [] }, root = path.join(os.homedir(), '.cache', 'attention', 'opener');
const readAll = dir => Object.fromEntries(fs.readdirSync(path.join(root, dir)).map(n => [n.replace(`.${process.pid}.json`, ''),
  JSON.parse(fs.readFileSync(path.join(root, dir, n), 'utf8'))]));
require(job.extension).activate(context);
for (const { age, ...req } of job.requests) {
  fs.writeFileSync(path.join(root, 'requests', `${req.id}.json`), JSON.stringify({ ...req, at: Date.now() / 1000 - age }));
}
setTimeout(() => {
  const acks = readAll('acks'), alive = Object.values(readAll('alive'));
  context.subscriptions.forEach(d => d.dispose());
  process.stdout.write(JSON.stringify({ calls, acks, alive, gone: fs.readdirSync(path.join(root, 'alive')).length === 0 }));
}, 1700);
"""


class Shown(TypedDict):
    """打たれた VS Code のコマンドの、開き方の指定"""
    preserveFocus: bool
    preview: bool
    viewColumn: int


class Call(TypedDict):
    """打たれた VS Code のコマンド 1 つ（RUNNER の calls）"""
    name: str
    file: str
    editor: Optional[str]
    options: Shown


class Ack(TypedDict):
    """頼みへの答え"""
    ok: bool
    error: str
    window: str


class Alive(TypedDict):
    """動いている印"""
    window: str
    proto: int


class Ran(TypedDict):
    """RUNNER が出す 1 行"""
    calls: list[Call]
    acks: dict[str, Ack]
    alive: list[Alive]
    gone: bool


@unittest.skipUnless(NODE, "node が無い")
class OpenerTest(unittest.TestCase):
    """置いた頼みに、拡張がどう答えるか。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name).resolve() / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def file(self, name: str, home: bool = True) -> str:
        path = (self.home if home else self.home.parent) / name
        path.write_text("a\nb\n", encoding="utf-8")
        return str(path)

    def run_with(self, *requests: dict[str, object], tabs: Sequence[dict[str, object]] = (), missing: str | None = None) -> Ran:
        job = {"extension": str(EXTENSION), "tabs": list(tabs), "missing": missing, "requests": [{"age": 0, **r} for r in requests]}
        env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)}
        got = subprocess.run([given(NODE), "-e", RUNNER], input=json.dumps(job), capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(got.returncode, 0, got.stderr)
        ran: Ran = json.loads(got.stdout)
        return ran

    def test_requests_open_once_from_the_oldest_without_taking_focus(self) -> None:
        page, note = self.file("page.html"), self.file("note.md")
        got = self.run_with({"id": "new", "path": note, "view_type": None, "line": 2, "preview": False, "age": 1},
                            {"id": "old", "path": page, "view_type": "html.viewer", "age": 3})
        self.assertEqual([(c["name"], c["file"], c["editor"]) for c in got["calls"]],
                         [("vscode.openWith", "page.html", "html.viewer"), ("vscode.open", "note.md", None)])
        self.assertEqual([c["options"] for c in got["calls"]], [
            {"preserveFocus": True, "preview": True, "viewColumn": -2},
            {"preserveFocus": True, "preview": False, "viewColumn": -2, "selection": {"at": [1, 0, 1, 0]}}])
        self.assertEqual(got["acks"], {k: {"ok": True, "error": "", "window": "window"} for k in ("new", "old")})

    def test_a_file_already_open_comes_forward_in_its_own_tab(self) -> None:
        page, note = self.file("page.html"), self.file("note.md")
        tabs = [{"path": page, "custom": "html.viewer", "preview": False, "column": 1}, {"path": note, "preview": True, "column": 2}]
        got = self.run_with({"id": "a", "path": page, "view_type": None, "age": 2}, {"id": "b", "path": note, "view_type": "other", "age": 1}, tabs=tabs)
        self.assertEqual([(c["name"], c["editor"], c["options"]["viewColumn"], c["options"]["preview"]) for c in got["calls"]],
                         [("vscode.openWith", "html.viewer", 1, False), ("vscode.openWith", "default", 2, True)])

    def test_a_missing_editor_falls_back_to_the_default_way(self) -> None:
        got = self.run_with({"id": "a", "path": self.file("page.html"), "view_type": "html.viewer"}, missing="html.viewer")
        self.assertEqual([c["name"] for c in got["calls"]], ["vscode.openWith", "vscode.open"])
        self.assertTrue(got["acks"]["a"]["ok"])

    def test_old_malformed_and_outside_requests_are_not_opened(self) -> None:
        ok = self.file("page.html")
        got = self.run_with({"id": "stale", "path": ok, "age": 60}, {"id": "shape", "path": 1}, {"id": "outside", "path": self.file("x.txt", home=False)},
                            {"id": "folder", "path": str(self.home)}, {"id": "missing", "path": str(self.home / "none.txt")})
        self.assertEqual(got["calls"], [])
        # 古い頼みと形の違う頼みには答えない。開けない物には、断った訳を返す
        self.assertEqual({k: (a["ok"], bool(a["error"])) for k, a in got["acks"].items()},
                         {k: (False, True) for k in ("outside", "folder", "missing")})

    def test_the_window_says_it_is_alive_until_it_closes(self) -> None:
        got = self.run_with()
        self.assertEqual([(a["window"], a["proto"]) for a in got["alive"]], [("window", 2)])
        self.assertTrue(got["gone"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
