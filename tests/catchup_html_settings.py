"""catchup の HTML のページの試験の部品: 雛形（TemplateTest）・VS Code で開く口（VscodeTest・OpenerExtensionTest）・attention-open（OpenFileTest）・設定（SettingsTest）。"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import re
import shutil
import tempfile
import time
import unittest
import zipfile
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NoReturn, Optional, Union
from unittest import mock

import catchup_case_fixtures  # noqa: F401  attention/scripts/ を sys.path に足す
import catchup_html
import open_file
import page_js
from typed_fakes import swap
from typed_values import found, given
import vscode_opener
import vscode_view

Acks = Mapping[str, Mapping[str, object]]  # 拡張の窓の pid → 返事
Sleep = Callable[[float], None]


def answering(opener: pathlib.Path, acks: Acks) -> Sleep:
    """time.sleep の代わり。呼ばれたら、書かれた頼みに acks で答える偽の拡張。"""
    def sleep(_sec: float) -> None:
        for req in (opener / "requests").glob("*.json"):
            rid = json.loads(req.read_text(encoding="utf-8"))["id"]
            for pid, ack in acks.items():
                (opener / "acks").mkdir(parents=True, exist_ok=True)
                (opener / "acks" / f"{rid}.{pid}.json").write_text(json.dumps(ack), encoding="utf-8")
    return sleep


class Commands:
    """code の CLI を走らせる口の偽物。打たれたコマンドを calls に残し、成功（0）を返す。"""

    def __init__(self) -> None:
        self.calls: list[Sequence[str]] = []

    def __call__(self, argv: Sequence[str], env: Mapping[str, str]) -> int:
        self.calls.append(argv)
        return 0


def first_number(pattern: str, text: str) -> int:
    """pattern の 1 つ目の括弧が取る数"""
    return int(found(pattern, text, re.M).group(1))


def settings_at(path: pathlib.Path) -> dict[str, object]:
    """読めることを確かめた、VS Code の設定の中身"""
    got = catchup_html.read_settings(path)
    assert isinstance(got, vscode_view.ReadSettings), got
    return got.obj


class TemplateTest(unittest.TestCase):
    """雛形の作りの決まり。ブラウザで描く所は試験で動かせないので、作りの印で固定する。"""
    TPL = catchup_html.page_template()

    def test_comment_markdown_is_drawn_by_the_pinned_parser_with_raw_html_escaped(self) -> None:
        # 発言の本文は GitHub と同じく Markdown で描く。生の HTML・javascript: のリンク・外の画像は描かせない
        self.assertIn("marked 15.0.12 marked.min.js（MIT", self.TPL)
        self.assertIn("marked v15.0.12", self.TPL)
        self.assertRegex(self.TPL, r"html\(tok\) \{ return esc\(")
        self.assertIn("safeHref", self.TPL)
        self.assertRegex(self.TPL, r"image\(tok\) \{[^\n]*<a href")
        self.assertNotIn("</script", self.TPL.split("marked 15.0.12 marked.min.js", 1)[1].split("埋め込みここまで", 1)[0])

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_turn_history_is_a_folded_log_inside_the_turn_section(self) -> None:
        # ターンの動きは、いまのターンのセクションの中に畳んだ記録として、時刻・誰・何の 1 行ずつで置く（別のセクションの
        # 縦の流れは、同じことを文と 2 回言って読みにくかった）。続けて動いた同じ人（20 分以内）は 1 行にまとめ、
        # 担当の付け替えはターンを動かさないので入れない。私の行には印（me）を付ける
        evs = [{"who": "自分", "when": "11-02 10:00", "min": 0, "kind": "コメント"},
               {"who": "自分", "when": "11-02 10:15", "min": 15, "kind": "スレッドに返信"},
               {"who": "hanako", "when": "11-02 10:20", "min": 20, "kind": "担当を付けた"},
               {"who": "hanako", "when": "11-02 11:00", "min": 60, "cat": "push", "kind": "push", "sha": "abc1234"},
               {"who": "hanako", "when": "11-02 11:15", "min": 75, "cat": "push", "kind": "push", "sha": "def5678"},
               # 同じ人でも 20 分より空けば別の行
               {"who": "hanako", "when": "11-02 12:00", "min": 120, "kind": "スレッドに指摘"}]

        def rows(cap: int) -> Any:
            shown = json.dumps(evs, ensure_ascii=False)
            return page_js.calc(catchup_html.page_template(), f"CALC.eventRows(CALC.groupEvents({shown}, '自分'), {cap})")

        got = rows(12)
        self.assertEqual(got["cut"], 0)
        self.assertEqual([(r["when"], r["who"], r["label"], r["me"]) for r in got["rows"]],
                         [("11/02 10:00–10:15", "自分", "1 件に返信 · コメント", True),
                          ("11/02 11:00–11:15", "hanako", "push def5678 ほか 1", False),
                          ("11/02 12:00", "hanako", "1 件に指摘", False)])
        # 並べるのは新しい方の cap 個まで。古い方は省いて数を返す
        short = rows(1)
        self.assertEqual(([r["when"] for r in short["rows"]], short["cut"]), (["11/02 12:00"], 2))
        # 記録を描く関数がこの数え方を使い、畳んだ記録（evlog）にする（配線）
        tpl = catchup_html.page_template()
        log = page_js.body(catchup_html.page_template(), "eventLog")
        for want in ("CALC.eventRows(", 'class: "evlog"'):
            self.assertIn(want, log)
        self.assertIn("CALC.groupEvents(", tpl)

    def test_blocker_chips_keep_their_spacing_and_only_figure_chips_are_tight(self) -> None:
        # 図の点の印を詰める規則を .chips だけで書いたら、上部の「マージを止めているもの」の印の間隔も 8px から 4px に
        # 詰まった（タスク c348d0）。セレクタが .chips だけの規則は 1 つにし、詰めるのは図の中の印だけにする
        bare = re.findall(r"^\.chips \{([^}]*)\}", self.TPL, re.M)
        self.assertEqual(len(bare), 1)
        self.assertRegex(bare[0], r"\bgap: 8px;")
        node = re.findall(r"^\.g-node \.chips \{([^}]*)\}", self.TPL, re.M)
        self.assertEqual(len(node), 1)
        self.assertRegex(node[0], r"\bgap: 4px;")

    def test_toc_folds_and_the_choice_survives_reopening(self) -> None:
        # 左の目次は折りたたんで本文を広く使える（持ち主 2026-12-01「catchupで出るhtmlの左アウトラインはたためるようにできますか。」）。
        # 閉じても左の端のボタンで開き直せ、開閉は localStorage に残す。ページは VS Code の HTML ビューアで開くので、
        # 別のファイルを読まずにページの中だけで済ませる（形の決まりは下の CALC の試験。ここは配線と CSS）
        tpl = self.TPL
        # 開閉の状態を支援技術にも伝え、目次の並び（id="toc-list"）を指す
        for want in ('"aria-expanded"', '"aria-controls": "toc-list"', 'el("ol", { id: "toc-list" }'):
            self.assertIn(want, tpl)
        # localStorage を使えない窓でもページが止まらないよう、読み書きは try の中だけ
        lines = re.findall(r"^.*localStorage\.(?:get|set)Item.*$", tpl, re.M)
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertRegex(line, r"try \{[^}]*localStorage\.(?:get|set)Item")
        # 閉じた形は本文の左の空きを目次の幅（236px）より狭くし、目次の見出しと並びを隠す（ボタンは残す）
        self.assertLess(first_number(r"^body\.toc-on\.toc-shut \.wrap \{ padding-left: (\d+)px; \}", tpl), 236)
        self.assertRegex(tpl, r"(?m)^body\.toc-shut \.toc-h, body\.toc-shut \.toc ol \{ display: none; \}")
        self.assertNotRegex(tpl, r"(?m)^body\.toc-shut[^{]*\.toc-btn[^{]*\{[^}]*display: none")

    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_toc_shape_follows_the_window_width_and_the_kept_choice(self) -> None:
        # 目次はどの幅でも作り、閉じた形でも開閉のボタンを出す（VS Code でエディタを分割すると窓が 1200px 未満になる。
        # 持ち主 2026-12-01「あれ。折りたたむかどうかの選択もでないことある？」）。広ければ本文の左に並べて残した開閉で始め、
        # 狭ければ閉じた形で始めて、開くと本文に重ねる
        def calc(expr: str) -> object:
            return page_js.calc(catchup_html.page_template(), expr)

        for wide in (True, False):
            for saved in (None, "open", "shut"):
                got = calc(f"CALC.tocClasses({json.dumps(wide)}, {json.dumps(saved)})")
                self.assertEqual(got, {"toc-on": wide, "toc-narrow": not wide, "toc-shut": not wide or saved == "shut"},
                                 (wide, saved))
        # 押した開閉を残すのは広い時だけ（狭い時に開いても、広い時の形を書き換えない）
        self.assertEqual(calc("[[true, true], [true, false], [false, true], [false, false]].map(([w, s]) => CALC.tocKeep(w, s))"),
                         ["shut", "open", None, None])
        # ボタンの字は定着語で、閉じていれば開く字、開いていれば閉じる字。aria-expanded は開いているか
        self.assertEqual(calc("[[true, true], [true, false], [false, true], [false, false]]"
                              ".map(([w, s]) => { const b = CALC.tocButton(w, s); return [b.text, b.expanded]; })"),
                         [["目次を開く", "false"], ["折りたたむ", "true"], ["目次を開く", "false"], ["閉じる", "true"]])

    def test_toc_button_shows_on_narrow_windows_and_follows_resize(self) -> None:
        # 目次の形・ボタンの字・残す開閉・開いた後の resize への追従は、catchup-dom-suite.py が描いて見る。ここは CSS だけ
        tpl = self.TPL
        # 狭い時の目次は表に出し、閉じた形は左の端のボタンだけにする。本文はボタンの分だけ空け、開いても本文を寄せず重ねる
        self.assertRegex(tpl, r"(?m)^body\.toc-on \.toc, body\.toc-narrow \.toc \{ display: block; position: fixed;")
        self.assertRegex(tpl, r"(?m)^body\.toc-on\.toc-shut \.toc, body\.toc-narrow\.toc-shut \.toc \{ width: 28px;")
        self.assertGreaterEqual(first_number(r"^body\.toc-narrow \.wrap \{ padding-left: (\d+)px; \}", tpl), 16 + 28)
        self.assertNotRegex(tpl, r"(?m)^body\.toc-narrow:not\(\.toc-shut\) \.wrap")
        over = found(r"^body\.toc-narrow:not\(\.toc-shut\) \.toc \{([^}]*)\}", tpl, re.M)
        for want in ("z-index:", "background: var(--bgColor-default)"):
            self.assertIn(want, over.group(1))

    def test_no_owner_specific_values(self) -> None:
        for s in ("my_notes", "/Users/", "raiki61"):
            self.assertNotIn(s, self.TPL)
        # 番号の形の login。6 桁の数字の並びを、色の値を除いて全部見る
        no_colors = re.sub(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?(?![0-9a-fA-F])", "", self.TPL)
        self.assertNotRegex(no_colors, r"\d{6}")

    def test_pages_load_nothing_from_outside(self) -> None:
        # CSP で外のサイトからの読み込みを塞ぐ（タスク e07d56）。meta の CSP はそれより後の読み込みにだけ効くので、
        # head の中で最初のスクリプトと style より前に置く。ページの中のスクリプトと style だけを許す
        index = catchup_html.index_html([])
        for name, page, allowed in (("雛形", self.TPL, {"script-src", "style-src"}), ("一覧", index, {"script-src", "style-src"})):
            with self.subTest(name):
                m = found(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
                first = min(i for i in (page.find("<script"), page.find("<style")) if i >= 0)
                self.assertLess(m.start(), first)
                rules = {name: value for name, _, value in (r.strip().partition(" ") for r in m.group(1).split(";")) if name}
                self.assertEqual(rules["default-src"], "'none'")
                self.assertEqual({k for k, v in rules.items() if v != "'none'"}, allowed)
                self.assertTrue(all(v == "'unsafe-inline'" for k, v in rules.items() if k in allowed))
                self.assertIsNone(re.search(r'<(?:script|link|img|iframe)\b[^>]*\b(?:src|href)="(?:https?:)?//', page))


class VscodeTest(unittest.TestCase):
    """描いたページは、フォーカスを取らずに開く拡張（attention/vscode-opener/）にファイルで頼んで開かせる。code の CLI では開かない
    （開くと打っていた端末からフォーカスを取る。タスク 415e63・e126e7）。拡張の側は偽物の返事で置き換える。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.socks = []
        for i, name in enumerate(["old", "mid", "new"]):
            p = self.dir / f"vscode-ipc-{name}.sock"
            p.write_text("")
            os.utime(p, (1000 + i, 1000 + i))
            self.socks.append(str(p))
        self.env = {"TMPDIR": str(self.dir) + os.sep}
        self.opener = vscode_opener.root(self.dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def alive(self, *pids: str, age: float = 0) -> None:
        for pid in pids:
            p = self.opener / "alive" / f"{pid}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}", encoding="utf-8")
            t = time.time() - age
            os.utime(p, (t, t))

    def open(self, acks: Optional[Acks] = None, env: Optional[Mapping[str, str]] = None) -> str:
        """ページを開かせ、人に見せる 1 行を返す。acks が有れば、待つ間に偽の拡張が答える。"""
        with mock.patch("time.sleep", answering(self.opener, acks or {})), mock.patch.object(vscode_opener, "ACK_WAIT_SEC", 0.3):
            return catchup_html.open_in_vscode("/p/1.html", env=self.env if env is None else env, home=self.dir)

    def test_sockets_newest_first_with_stale_hook(self) -> None:
        env = dict(self.env, VSCODE_IPC_HOOK_CLI=self.socks[0])
        self.assertEqual(catchup_html.ipc_sockets(env), list(reversed(self.socks)))

    def test_opens_through_every_live_extension_without_focus(self) -> None:
        self.alive("111", "222")
        self.alive("333", age=vscode_opener.BEAT_STALE_SEC + 5)  # 書き直されていない印は死んだ窓
        msg = self.open({"111": {"ok": True}, "222": {"ok": True}})
        self.assertEqual(msg, "VS Code のウィンドウ 2 個で、フォーカスを取らずに開いた")
        reqs = [json.loads(p.read_text(encoding="utf-8")) for p in (self.opener / "requests").glob("*.json")]
        self.assertEqual([(r["path"], r["view_type"]) for r in reqs], [("/p/1.html", catchup_html.VIEW_TYPE)])

    def test_no_extension_or_no_window_does_not_open_and_writes_nothing(self) -> None:
        msg = self.open()
        self.assertIn("フォーカスを取らずに開く拡張が入っていない", msg)
        self.assertIn("/catchup setup", msg)
        self.assertIn("path をクリック", msg)
        ext = self.dir / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
        ext.mkdir(parents=True)
        self.alive("111", age=vscode_opener.BEAT_STALE_SEC + 5)
        msg = self.open()
        self.assertIn("動いている窓が無い", msg)
        self.assertFalse((self.opener / "requests").exists())

    def test_disabled_writes_nothing(self) -> None:
        self.alive("111")
        self.assertEqual(self.open(env=dict(self.env, ATTENTION_CATCHUP_OPEN="0")), "開いていない（ATTENTION_CATCHUP_OPEN=0）")
        self.assertFalse((self.opener / "requests").exists())
        # 前の「開く」旗の 1 も、ほかの値も、0 でなければ開く
        self.assertIn("フォーカスを取らずに開いた", self.open({"111": {"ok": True}},
                                                             env=dict(self.env, ATTENTION_CATCHUP_OPEN="1")))

    def test_silent_or_failed_extension_says_so(self) -> None:
        self.alive("111")
        msg = self.open()
        self.assertIn("応えなかった", msg)
        self.assertIn("path をクリック", msg)
        msg = self.open({"111": {"ok": False, "error": "壊れた"}})
        self.assertIn("開けなかった（拡張の答え: 壊れた", msg)

    def test_old_requests_and_answers_are_swept(self) -> None:
        self.alive("111")
        old = self.opener / "requests" / "old.json"
        old.parent.mkdir(parents=True)
        old.write_text("{}", encoding="utf-8")
        t = time.time() - vscode_opener.KEEP_SEC - 5
        os.utime(old, (t, t))
        self.open({"111": {"ok": True}})
        self.assertFalse(old.exists())

    def test_open_says_when_the_preview_association_is_missing(self) -> None:
        # 紐付けが無いと HTML はソースのまま出て、開いたこと自体は成功に見える。黙らずに添える
        settings = catchup_html.settings_path(self.dir)
        settings.parent.mkdir(parents=True)
        settings.write_text('// 注記\n{"git.repositoryScanMaxDepth": 3}\n', encoding="utf-8")
        self.alive("111")
        msg = self.open({"111": {"ok": True}})
        self.assertIn("紐付けがない", msg)
        self.assertIn("/catchup setup", msg)
        self.assertTrue(catchup_html.merge_settings(settings)[1])
        self.assertEqual(self.open({"111": {"ok": True}}), "VS Code のウィンドウ 1 個で、フォーカスを取らずに開いた")
        # 開かないときも、持ち主がクリックして開くページがソースのまま出るなら添える
        settings.write_text('{"git.repositoryScanMaxDepth": 3}\n', encoding="utf-8")
        shutil.rmtree(self.opener)
        self.assertIn("紐付けがない", self.open())

    def test_failure_inside_is_swallowed(self) -> None:
        def broken(path: str | os.PathLike[str], view_type: str | None, home: str | os.PathLike[str] | None = None,
                   now: Callable[[], float] | None = None, sleep: Callable[[float], object] | None = None, wait: float | None = None,
                   line: int | None = None, preview: bool | None = None, proto: int = 1) -> NoReturn:
            raise RuntimeError("x")
        with swap(vscode_opener, vscode_opener.request_open)(broken):
            self.assertIn("開けなかった", catchup_html.open_in_vscode("/p", env=self.env, home=self.dir))

    def test_remote_cli_fallback_picks_newest_server(self) -> None:
        for i, sid in enumerate(["Stable-a", "Stable-b"]):
            p = self.dir / ".vscode-server" / "cli" / "servers" / sid / "server" / "bin" / "remote-cli" / "code"
            p.parent.mkdir(parents=True)
            p.write_text("")
            os.utime(p, (2000 - i * 500, 2000 - i * 500))
        self.assertIn("Stable-a", given(catchup_html.code_cli(self.dir, which=lambda n: None)))


class OpenerExtensionTest(unittest.TestCase):
    """フォーカスを取らずに開く拡張の元（attention/vscode-opener/）と、受け渡しの相手の vscode_opener が同じ約束を持つか。"""

    def setUp(self) -> None:
        self.js = (vscode_opener.SOURCE / "extension.js").read_text(encoding="utf-8")

    def test_runs_on_the_remote_and_starts_with_the_window(self) -> None:
        manifest = json.loads((vscode_opener.SOURCE / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["extensionKind"], ["workspace"])
        self.assertEqual(manifest["activationEvents"], ["onStartupFinished"])
        self.assertEqual(manifest["main"], "./extension.js")

    def test_opens_without_focus_through_the_shared_files(self) -> None:
        self.assertIn("preserveFocus: true", self.js)
        self.assertIn("'vscode.openWith'", self.js)
        self.assertIn("path.join(os.homedir(), '.cache', 'attention', 'opener')", self.js)
        self.assertEqual(vscode_opener.root(pathlib.Path("/h")), pathlib.Path("/h/.cache/attention/opener"))
        for name in ("'alive'", "'requests'", "'acks'", "`${req.id}.${host}.json`", "req.view_type"):
            self.assertIn(name, self.js)
        # 印を書き直す間（ミリ秒）の 3 回ぶんが、描く側が生きていると見る秒に収まり、頼みを見る間が返事を待つ秒より短い
        beat = first_number(r"const BEAT_MS = (\d+);", self.js)
        poll = first_number(r"const POLL_MS = (\d+);", self.js)
        self.assertLessEqual(beat * 3, vscode_opener.BEAT_STALE_SEC * 1000)
        self.assertLess(poll * 2, vscode_opener.ACK_WAIT_SEC * 1000)

    def test_vsix_holds_the_source_and_matches_what_is_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            vsix = vscode_opener.build_vsix(home / "o.vsix")
            with zipfile.ZipFile(vsix) as z:
                self.assertEqual(sorted(z.namelist()), sorted(["[Content_Types].xml", "extension.vsixmanifest",
                                                               "extension/package.json", "extension/extension.js"]))
                # 拡張に入るのはファイルのバイトのまま（Windows の core.autocrlf で CRLF に checkout したローカルの clone でも、文字で読み直した LF と比べない）
                self.assertEqual(z.read("extension/extension.js"), (vscode_opener.SOURCE / "extension.js").read_bytes())
                self.assertIn('Publisher="raiki61"', z.read("extension.vsixmanifest").decode("utf-8"))
            self.assertFalse(vscode_opener.up_to_date(home))
            ext = home / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
            ext.mkdir(parents=True)
            for n in vscode_opener.SOURCE_FILES:
                shutil.copy(vscode_opener.SOURCE / n, ext / n)
            self.assertTrue(vscode_opener.up_to_date(home))
            (ext / "extension.js").write_text("// 古い中身\n", encoding="utf-8")
            self.assertFalse(vscode_opener.up_to_date(home))


class OpenFileTest(unittest.TestCase):
    """attention-open（bin/。中身は scripts/open-file.py）: ホームの下のファイルと行を、フォーカスを取らずに開く拡張に頼む。
    頼むのはファイルと行を受ける版（印の proto が 2 以上）の窓だけで、開けなければ 0 以外で返し、code の CLI へは戻さない
    （持ち主 2026-12-08「ひらいていいけど、フォーカスは取らないで」。タスク 27f20b）。拡張の側は偽物の返事で置き換える。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name).resolve()
        self.opener = vscode_opener.root(self.home)
        self.file = self.home / "notes" / "a.md"
        self.file.parent.mkdir()
        self.file.write_text("1\n2\n3\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def alive(self, pid: str, beat: Mapping[str, int]) -> None:
        p = self.opener / "alive" / f"{pid}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(beat), encoding="utf-8")

    def run_open(self, *argv: Union[str, pathlib.Path, int], answer: Optional[Acks] = None) -> tuple[int, str, str]:
        """open-file の main を走らせ、(終了の値, stdout, stderr)。answer が有れば、待つ間に偽の拡張が答える。"""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("time.sleep", answering(self.opener, answer or {})), mock.patch.object(vscode_opener, "ACK_WAIT_SEC", 0.3), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = open_file.main([str(a) for a in argv], home=self.home)
        return rc, out.getvalue(), err.getvalue()

    def requests(self) -> list[Any]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in (self.opener / "requests").glob("*.json")]

    def test_opens_the_file_at_the_line_in_windows_that_take_files(self) -> None:
        self.alive("111", {"pid": 111, "proto": 2})
        self.alive("222", {"pid": 222})  # 版を書かない前の拡張（読み直していない窓）には頼まず、数にも入れない
        rc, out, _ = self.run_open(self.file, 2, answer={"111": {"ok": True}, "222": {"ok": False, "error": "x"}})
        self.assertEqual(rc, 0)
        self.assertIn("窓 1 個", out)
        [req] = self.requests()
        self.assertEqual((req["path"], req["line"], req["preview"], req["view_type"]), (str(self.file), 2, False, None))

    def test_without_a_window_that_takes_files_it_does_not_open(self) -> None:
        rc, _, err = self.run_open(self.file)
        self.assertEqual(rc, 1)
        self.assertIn("入っていない", err)
        self.alive("222", {"pid": 222, "proto": 1})
        rc, _, err = self.run_open(self.file)
        self.assertEqual(rc, 1)
        self.assertIn("古い", err)
        self.assertIn("Reload Window", err)
        self.assertEqual(self.requests() if (self.opener / "requests").exists() else [], [])

    def test_refused_or_unanswered_is_not_success(self) -> None:
        self.alive("111", {"pid": 111, "proto": 2})
        rc, _, err = self.run_open(self.file, answer={"111": {"ok": False, "error": "refused-by-extension"}})
        self.assertEqual(rc, 1)
        self.assertIn("refused-by-extension", err)  # 拡張の断った訳をそのまま見せる
        self.assertEqual(self.run_open(self.file)[0], 1)  # 待ちきっても返事が無い

    def test_wrong_arguments_return_2_and_ask_nothing(self) -> None:
        self.alive("111", {"pid": 111, "proto": 2})
        outside = tempfile.NamedTemporaryFile(suffix=".md")
        self.addCleanup(outside.close)
        for argv in ([self.home / "notes" / "none.md"], [self.file.parent], [outside.name], [self.file, 0]):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_open(*argv)[0], 2)
        self.assertFalse((self.opener / "requests").exists())

    def test_extension_reads_the_new_fields_at_the_same_version(self) -> None:
        js = (vscode_opener.SOURCE / "extension.js").read_text(encoding="utf-8")
        self.assertEqual(first_number(r"const PROTO = (\d+);", js), open_file.PROTO)
        for name in ("proto: PROTO", "req.line", "req.preview", "options.selection", "fs.realpathSync(os.homedir())"):
            self.assertIn(name, js)


class SettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / "settings.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_adds_both_keeps_others_and_backs_up(self) -> None:
        self.path.write_text(json.dumps({"a.b": 1, catchup_html.ASSOC_KEY: {"*.x": "v"}}), encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path, now=dt.datetime(2026, 10, 15, 9, 0, 0))
        self.assertTrue(ok, lines)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(got["a.b"], 1)
        self.assertEqual(got[catchup_html.ASSOC_KEY], {"*.x": "v", catchup_html.ASSOC_GLOB: catchup_html.VIEW_TYPE})
        self.assertEqual(got[catchup_html.AUTO_REFRESH[0]], catchup_html.AUTO_REFRESH[1])
        backup = self.path.with_name("settings.json.bak-20261015-090000")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), {"a.b": 1, catchup_html.ASSOC_KEY: {"*.x": "v"}})
        self.assertEqual(catchup_html.merge_settings(self.path)[0], [f"設定は揃っている（{self.path}）"])

    def test_symlinked_settings_stay_a_link_and_keep_their_mode(self) -> None:
        # dotfiles 管理の symlink を普通の file に置き換えない。権限（0600 の既定ではなく元の値）も保つ
        real = self.path.with_name("real.json")
        real.write_text(json.dumps({"a.b": 1}), encoding="utf-8")
        os.chmod(real, 0o644)
        self.path.symlink_to(real)
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertTrue(ok, lines)
        self.assertTrue(self.path.is_symlink())
        if os.name != "nt":
            self.assertEqual(os.stat(real).st_mode & 0o777, 0o644)
        else:   # Windows の chmod は読み取り専用の印だけを変え、0o644 を渡しても 0o666 のまま。書ける印が残ることだけを見る
            self.assertTrue(os.stat(real).st_mode & 0o200)
        self.assertEqual(catchup_html.settings_gaps(json.loads(real.read_text(encoding="utf-8"))), [])

    def test_commas_and_brackets_inside_strings_survive_the_rewrite(self) -> None:
        self.path.write_text(json.dumps({"editor.wordSeparators": "a,]b", "x": "[1,}"}), encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertTrue(ok, lines)
        got = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((got["editor.wordSeparators"], got["x"]), ("a,]b", "[1,}"))

    def test_missing_file_is_created_without_backup(self) -> None:
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertTrue(ok)
        self.assertEqual(catchup_html.settings_gaps(json.loads(self.path.read_text(encoding="utf-8"))), [])
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["settings.json"])

    def test_file_with_comments_gets_keys_and_keeps_comments(self) -> None:
        # dotfiles の chezmoi が作る形（頭に注記の 1 行）。前は注記が有ると書かずに止まり、紐付けが入らないまま
        # ページがソースで開いていた（2026-11-30）
        raw = '// 元は dotfiles の vscode.toml\n{\n  "git.repositoryScanMaxDepth": 3\n}\n'
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path, now=dt.datetime(2026, 11, 30, 9, 0, 0))
        self.assertTrue(ok, lines)
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], raw.splitlines()[0])  # 頭の注記の行が残る
        obj = settings_at(self.path)
        self.assertEqual(catchup_html.settings_gaps(obj), [])
        self.assertEqual(obj["git.repositoryScanMaxDepth"], 3)
        self.assertEqual(self.path.with_name("settings.json.bak-20261130-090000").read_text(encoding="utf-8"), raw)
        self.assertEqual(catchup_html.merge_settings(self.path)[0], [f"設定は揃っている（{self.path}）"])

    def test_comments_trailing_comma_and_existing_associations(self) -> None:
        raw = ('{\n    // 私の注記\n    "workbench.editorAssociations": {\n        "*.md": "md.preview", // md\n    },\n'
               '    "x": "a // 注記でない",\n}\n')
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertTrue(ok, lines)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("// 私の注記", text)
        self.assertIn("// md", text)
        obj = settings_at(self.path)
        self.assertEqual(obj[catchup_html.ASSOC_KEY], {"*.md": "md.preview", catchup_html.ASSOC_GLOB: catchup_html.VIEW_TYPE})
        self.assertEqual(obj["x"], "a // 注記でない")
        self.assertEqual(catchup_html.settings_gaps(obj), [])

    def test_comments_with_a_different_value_are_not_rewritten(self) -> None:
        raw = '{\n  // 私の注記\n  "simpleHtmlViewer.autoRefresh": "off",\n}\n'
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertFalse(ok)
        self.assertIn("別の値", lines[0])
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)
        self.assertEqual(settings_at(self.path), {"simpleHtmlViewer.autoRefresh": "off"})  # 注記と末尾の , を落として読める

    def test_comment_shapes_one_line_block_crlf_and_nested_key(self) -> None:
        # 1 行の {…}・/* */・CRLF・入れ子の同じ名前の key でも、注記を残して足し、中身を変えない
        cases = [
            '/* c */ {"a": {"workbench.editorAssociations": {"x": "y"}}, "b": "}{,\\""}',
            '{ // c\r\n  "a": 1\r\n}\r\n',
            '{ // c\n}\n',
            '// c\n{"workbench.editorAssociations": {}}',
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8", newline="")
                before = settings_at(self.path)
                lines, ok = catchup_html.merge_settings(self.path)
                self.assertTrue(ok, lines)
                text = self.path.read_bytes().decode("utf-8")
                self.assertTrue("/* c */" in text or "// c" in text, text)
                if "\r\n" in raw:
                    self.assertNotIn("\n", text.replace("\r\n", ""))  # 改行が混ざらない
                obj = settings_at(self.path)
                self.assertEqual(catchup_html.settings_gaps(obj), [])
                for k, v in before.items():
                    if k != catchup_html.ASSOC_KEY:
                        self.assertEqual(obj[k], v)

    def test_comments_with_unreadable_shapes_are_not_written(self) -> None:
        # null の紐付け（足すと key が 2 つになる）・閉じの無い注記は、書かずに止まる
        for raw in ('// c\n{"workbench.editorAssociations": null}\n', '// c\n{"a": 1 /* 閉じない\n'):
            with self.subTest(raw=raw):
                self.path.write_text(raw, encoding="utf-8")
                lines, ok = catchup_html.merge_settings(self.path)
                self.assertFalse(ok, lines)
                self.assertEqual(self.path.read_text(encoding="utf-8"), raw)

    def test_comments_duplicate_key_and_other_association_value(self) -> None:
        # 同じ key が 2 つなら、json.loads と同じく後の方に足す。紐付けの glob に別の値が有れば書かない
        raw = '// c\n{"workbench.editorAssociations": {"q": "1"}, "workbench.editorAssociations": {"z": "2"}}\n'
        self.path.write_text(raw, encoding="utf-8")
        self.assertTrue(catchup_html.merge_settings(self.path)[1])
        self.assertEqual(settings_at(self.path)[catchup_html.ASSOC_KEY], {"z": "2", catchup_html.ASSOC_GLOB: catchup_html.VIEW_TYPE})
        raw = '// c\n{"workbench.editorAssociations": {"%s": "default"}}\n' % catchup_html.ASSOC_GLOB
        self.path.write_text(raw, encoding="utf-8")
        lines, ok = catchup_html.merge_settings(self.path)
        self.assertFalse(ok, lines)
        self.assertEqual(self.path.read_text(encoding="utf-8"), raw)

    def test_check_mode_changes_nothing(self) -> None:
        home = pathlib.Path(self.tmp.name)
        (home / ".vscode-server").mkdir()
        code, lines = catchup_html.setup(check=True, home=home, env={"TMPDIR": str(home)}, run=lambda a, e: 1,
                               which=lambda n: "/bin/code")
        self.assertEqual(code, 1)
        text = "\n".join(lines)
        self.assertIn("生きている VS Code のウィンドウがない", text)
        self.assertIn("拡張 Simple HTML Viewer が入っていない", text)
        self.assertIn(f"フォーカスを取らずに開く拡張（{vscode_opener.extension_id()}）が入っていない", text)
        self.assertIn(catchup_html.ASSOC_GLOB, text)
        self.assertEqual(list((home / ".vscode-server").iterdir()), [])
        self.assertFalse((home / ".cache").exists())

    def _setup_home(self, home: pathlib.Path) -> tuple[int, str, list[Sequence[str]]]:
        """VS Code のウィンドウが 1 つ生きている home で catchup_html.setup を回した (終わりの値, 出力, 打ったコマンドの並び)。"""
        commands = Commands()
        code, lines = catchup_html.setup(home=home, env={"TMPDIR": str(home)}, run=commands, which=lambda n: "/bin/code",
                                         sleep=lambda _s: None)
        return code, "\n".join(lines), commands.calls

    def _place_running_opener(self, home: pathlib.Path) -> None:
        """home に、フォーカスを取らずに開く拡張を、入っていて動いている形で置く。"""
        ext = home / ".vscode-server" / "extensions" / f"{vscode_opener.extension_id()}-0.1.0"
        ext.mkdir(parents=True)
        for n in vscode_opener.SOURCE_FILES:
            shutil.copy(vscode_opener.SOURCE / n, ext / n)
        alive = vscode_opener.root(home) / "alive" / "111.json"
        alive.parent.mkdir(parents=True)
        alive.write_text("{}", encoding="utf-8")

    def test_setup_installs_the_opener_from_a_vsix_and_opens_the_sample_without_focus(self) -> None:
        home = pathlib.Path(self.tmp.name)
        (home / ".vscode-server").mkdir()
        (home / "vscode-ipc-1.sock").write_text("")
        code, text, calls = self._setup_home(home)
        vsix = vscode_opener.root(home) / "attention-page-opener.vsix"
        self.assertIn(["/bin/code", "--install-extension", str(vsix), "--force"], calls)
        self.assertTrue(zipfile.is_zipfile(vsix))
        self.assertIn("フォーカスを取らずに開く拡張を入れた", text)
        # 入れたばかりの拡張が動き出さなければ、窓の読み直しを足りないものに出す（code の CLI で見本を開かない）
        self.assertEqual(code, 1)
        self.assertIn("Developer: Reload Window", text)
        self.assertEqual([a for a in calls if "--reuse-window" in a], [])
        # 入っていて動いていれば、入れ直さず、見本をフォーカスを取らずに開く
        self._place_running_opener(home)
        # 動いている拡張のまねで、開く頼みに開いたと返す
        with mock.patch("time.sleep", answering(vscode_opener.root(home), {"111": {"ok": True}})):
            code, text, calls = self._setup_home(home)
        self.assertEqual([a for a in calls if a[1:2] == ["--install-extension"] and str(vsix) in a], [])
        self.assertIn("フォーカスを取らずに開く拡張は入っている", text)
        self.assertIn("見本: VS Code のウィンドウ 1 個で、フォーカスを取らずに開いた", text)

    def test_machine_without_remote_server_gets_reason_and_nothing_written(self) -> None:
        # ローカルの VS Code の端末から打たれた形: code も生きた窓も有るが、Remote-SSH の置き場が無い
        home = pathlib.Path(self.tmp.name)
        (home / "vscode-ipc-1.sock").write_text("")
        commands = Commands()
        code, lines = catchup_html.setup(home=home, env={"TMPDIR": str(home)}, run=commands, which=lambda n: "/bin/code")
        self.assertEqual(code, 1)
        self.assertIn("Remote-SSH の置き場", "\n".join(lines))
        self.assertEqual([a for a in commands.calls if a[1:2] != ["--status"]], [])  # 拡張を入れず、見本も開かない
        self.assertFalse((home / ".vscode-server").exists())
        self.assertFalse((home / ".cache").exists())
