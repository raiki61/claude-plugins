#!/usr/bin/env python3
"""変更の地図の部品（attention/scripts/lib/ の changemap と、そこから役目ごとに分けた gitdiff・filelang・fileoutline・
changeframe・filetree・localgit・gitremote・eawidth）の規則を固定する。GitHub にも git にも触らない。

固定するのは「材料 → 出力」の規則だけ: diff の分解（引用形の日本語 path・改名・' b/' を含む path・
削除・バイナリ）、先頭コメント / docstring の取り方と切れの申告、骨組みの正規表現、名前の言及、
変更の枠（今の姿に帯）、木の描画と周辺の選び方、git status --porcelain の読み方、remote URL の
末尾（owner/name）の読み方と差し替え。
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING
from unittest import mock

from typed_fakes import keep, swap, With
from typed_values import given

if TYPE_CHECKING:
    from kit import extcmd

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
# 部品どうしは `import localgit` の形で読み合うので、試験も lib/ を sys.path に足して同じ形で読む——差し替え
# （swap(localgit, localgit.git)）が、どの部品からの呼び出しにも効く（ファイルから別のモジュールとして読むと、部品が読む物と別になる）
sys.path.insert(0, str(ROOT / "attention" / "scripts" / "lib"))
import changeframe  # noqa: E402
import changemap  # noqa: E402
from kit import eawidth  # noqa: E402
import filelang  # noqa: E402
import fileoutline  # noqa: E402
import filetree  # noqa: E402
from kit import gitdiff  # noqa: E402
from kit import gitremote  # noqa: E402
from kit import localgit  # noqa: E402


def show(path: str) -> str:
    """上限で切れた続きを出すコマンドの代わり。"""
    return f"show {path}"


DIFF = '''diff --git "a/docs/\\346\\227\\245\\346\\234\\254.md" "b/docs/\\346\\227\\245\\346\\234\\254.md"
new file mode 100644
--- /dev/null
+++ "b/docs/\\346\\227\\245\\346\\234\\254.md"
@@ -0,0 +1,2 @@
+# 見出し
+本文
diff --git a/old/name.py b/new/name.py
similarity index 90%
rename from old/name.py
rename to new/name.py
--- a/old/name.py
+++ b/new/name.py
@@ -1,2 +1,2 @@
-x = 1
+x = 2
 y
diff --git a/weird b/dir/f.txt b/weird b/dir/f.txt
--- a/weird b/dir/f.txt
+++ b/weird b/dir/f.txt
@@ -1 +1 @@
-a
+b
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
diff --git a/img.png b/img.png
Binary files a/img.png and b/img.png differ
'''


class Diff(unittest.TestCase):
    def test_unquote_octal_utf8(self) -> None:
        self.assertEqual(gitdiff.unquote_git_path('"docs/\\346\\227\\245\\346\\234\\254.md"'), "docs/日本.md")
        self.assertEqual(gitdiff.unquote_git_path("plain/x.py"), "plain/x.py")

    def test_split_handles_quoted_rename_space_deleted_binary(self) -> None:
        files, renames = gitdiff.split_diff(DIFF)
        self.assertEqual(set(files), {"docs/日本.md", "new/name.py", "weird b/dir/f.txt", "gone.txt", "img.png"})
        self.assertEqual(gitdiff.added_lines(files["docs/日本.md"]), ["# 見出し", "本文"])
        self.assertEqual(renames, {"new/name.py": "old/name.py"})
        self.assertEqual(files["weird b/dir/f.txt"], ["@@ -1 +1 @@", "-a", "+b"])
        self.assertEqual(files["gone.txt"], ["@@ -1 +0,0 @@", "-bye"])
        self.assertEqual(files["img.png"], [])

    def test_hunk_line_starting_with_dashes_is_not_a_header(self) -> None:
        d = "diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1 +1 @@\n--- old comment\n+-- new comment\n"
        files, _ = gitdiff.split_diff(d)
        self.assertEqual(files["q.sql"], ["@@ -1 +1 @@", "--- old comment", "+-- new comment"])


class Head(unittest.TestCase):
    def test_py_docstring_after_coding_line_and_prefix(self) -> None:
        h, cut = fileoutline.file_head("a.py", ['#!/usr/bin/env python3', '# -*- coding: utf-8 -*-', 'r"""Doc 1', 'line 2"""', 'x=1'])
        self.assertEqual(h, ['# -*- coding: utf-8 -*-', 'r"""Doc 1', 'line 2"""'])
        self.assertFalse(cut)

    def test_py_one_liner_and_comment_only(self) -> None:
        self.assertEqual(fileoutline.file_head("b.py", ['"""one"""', 'def f(): pass']), (['"""one"""'], False))
        self.assertEqual(fileoutline.file_head("d.py", ['# only', '# here', '', 'import os']), (['# only', '# here'], False))

    def test_truncation_is_reported(self) -> None:
        h, cut = fileoutline.file_head("c.py", ['"""long'] + [f"l{i}" for i in range(12)])
        self.assertEqual(len(h), fileoutline.HEAD_LINES)
        self.assertTrue(cut)
        h, cut = fileoutline.file_head("w2.yml", ["# " + str(i) for i in range(10)])
        self.assertEqual((len(h), cut), (fileoutline.HEAD_LINES, True))

    def test_yaml_comment_block_after_name(self) -> None:
        self.assertEqual(fileoutline.file_head("w.yml", ["name: X", "# c1", "# c2", "on:"]), (["# c1", "# c2"], False))
        self.assertEqual(fileoutline.file_head("w.yml", ["on:", "  push:", "jobs:"]), ([], False))


class Outline(unittest.TestCase):
    def test_yaml_steps_including_uses_and_id(self) -> None:
        o = fileoutline.outline("w.yml", ["jobs:", "  build:", "    steps:", "      - uses: actions/checkout@v4",
                                 "      - name: Build", "        uses: docker/bake-action@v7",
                                 "      - id: detect", "        run: echo"])
        self.assertEqual(o, ["jobs:", "  build:", "      - uses: actions/checkout@v4", "      - name: Build",
                             "        uses: docker/bake-action@v7", "      - id: detect"])

    def test_python_shell_bats_hcl_adoc(self) -> None:
        self.assertEqual(fileoutline.outline("a.py", ["async def f():", "def g():", "class C:", "    async def m(self):", "x = 1"]),
                         ["async def f():", "def g():", "class C:", "    async def m(self):"])
        self.assertEqual(fileoutline.outline("s.sh", ["my-func() {", "function other-one {", "x=1"]), ["my-func() {", "function other-one {"])
        self.assertEqual(fileoutline.outline("t.bats", ['@test "a" {', "  run x"]), ['@test "a" {'])
        self.assertEqual(fileoutline.outline("b.hcl", ['target "x" {', "  tags = []", 'group "default" {']), ['target "x" {', 'group "default" {'])
        self.assertEqual(fileoutline.outline("d.adoc", ["== セクション", "本文", "=== 小セクション"]), ["== セクション", "=== 小セクション"])
        self.assertEqual(fileoutline.outline("z.unknown", ["a", "b"]), [])

    def test_fence_lang_is_a_highlightjs_name_or_plaintext(self) -> None:
        """枠の言語名は機械が決める（AI に選ばせると .md を plaintext にした）。表に無い種類は拡張子そのまま
        （知らない名前でも害は無い）。plaintext は拡張子が無い file と .txt だけ。"""
        for path, lang in [("a.py", "python"), ("docs/x.md", "markdown"), ("s.sh", "bash"), ("w.yml", "yaml"),
                           ("t.tsx", "typescript"), ("Dockerfile", "dockerfile"), ("build/Dockerfile.ci", "dockerfile"),
                           ("Makefile", "makefile"), ("z.unknown", "unknown"), ("LICENSE", "plaintext"),
                           ("b.hcl", "hcl"), ("notes.txt", "plaintext")]:
            self.assertEqual(filelang.fence_lang(path), lang, path)
        self.assertEqual(filelang.lang_tag("a.py"), "（言語名 python）")


class Refs(unittest.TestCase):
    def test_mentions_with_lines_and_action_dir_name(self) -> None:
        hunks = {
            "a.yml": ["@@", "+  run: python3 deploy/x.py go", "+# x.py is nice", "+  uses: ./.github/actions/setup-thing"],
            "deploy/x.py": ["@@", "+print(1)"],
            ".github/actions/setup-thing/action.yml": ["@@", "+name: t"],
        }
        rel = gitdiff.call_refs(list(hunks), hunks)
        self.assertEqual(rel["a.yml"], [
            (".github/actions/setup-thing/action.yml", ["  uses: ./.github/actions/setup-thing"]),
            ("deploy/x.py", ["  run: python3 deploy/x.py go", "# x.py is nice"]),
        ])
        self.assertNotIn("deploy/x.py", rel)


class Tree(unittest.TestCase):
    def test_tree_marks_notes_siblings_and_rest_counts(self) -> None:
        entries = [
            filetree.Entry(".github/workflows/kind-deploy-check.yml", "+", "+526"),
            filetree.Entry(".github/workflows/helm-chart-check.yml", "~", "+5/-1"),
            filetree.Entry("docker-bake.hcl", "+", "+81"),
            filetree.Entry("gone.txt", "-", "-3"),
        ]
        siblings = {
            ".": ["README.md", ".github", "docker-bake.hcl", "skaffold.yaml", "backend", "gone.txt"],
            ".github/workflows": ["lint.yml", "helm-chart-check.yml", "container-build-check.yml",
                                  "release-pr.yml", "docs-check.yml", "frontend-checks.yml", "a.yml"],
            ".github": ["workflows", "actions"],
        }
        lines = filetree.render_tree(entries, siblings, root_label="repo")
        text = "\n".join(lines)
        self.assertEqual(lines[0], " repo/")
        self.assertTrue(any(ln.startswith("+") and "kind-deploy-check.yml" in ln and ln.rstrip().endswith("+526") for ln in lines))
        self.assertTrue(any(ln.startswith("~") and "helm-chart-check.yml" in ln for ln in lines))
        self.assertTrue(any(ln.startswith("-") and "gone.txt" in ln and ln.rstrip().endswith("-3") for ln in lines))
        # 周辺は名前の近いものから 4 件（-check を共有するもの）。残りは「… ほか N」
        self.assertIn("container-build-check.yml", text)
        self.assertIn("docs-check.yml", text)
        self.assertIn("frontend-checks.yml", text)   # checks / check を同じ語に数える
        self.assertRegex(text, r"workflows/  … ほか 2")  # 7 − 変更 1 − 表示 4
        # 途中の階層（.github）も周辺（actions）を薄く出す。ルートは 6 件全部が出るので「ほか」が無い
        self.assertIn("actions", text)
        self.assertNotRegex(text, r"repo/  … ほか")

    def test_tree_long_name_moves_note_to_next_line(self) -> None:
        long = "deploy/scripts/tests/release_verify_notify_with_long_suffix_name.bats"
        lines = filetree.render_tree([filetree.Entry(long, "+", "+327")], None)
        self.assertTrue(all(eawidth.width(l) <= 60 for l in lines), lines)
        self.assertEqual(lines[-1].strip(), "+327")
        self.assertTrue(lines[-2].startswith("+") and lines[-2].endswith(".bats"))

    def test_tree_sibling_dirs_keep_slash_and_are_not_double_counted(self) -> None:
        entries = [filetree.Entry("a/x.py", "~", "+1")]
        lines = filetree.render_tree(entries, {".": ["a/", "b/", "c.txt"], "a": ["x.py", "y.py", "sub/"]})
        text = "\n".join(lines)
        self.assertIn("b/", text)
        self.assertIn("sub/", text)
        self.assertNotRegex(text, r"\./  … ほか")   # a/ は木に出ているので残りに数えない

    def test_tree_without_siblings(self) -> None:
        lines = filetree.render_tree([filetree.Entry("a/b.py", "~", "+1")], None)
        self.assertEqual(lines, [" ./", "   a/", "~    b.py" + " " * (filetree.TREE_NOTE_COL - len("~    b.py")) + "+1"])

    def test_rank_siblings_prefers_shared_tokens_then_extension(self) -> None:
        names = ["zeta.py", "kind-tests.bats", "verify-values.py", "readme.md", "ci-kind-checks.py"]
        picked = filetree.rank_siblings(names, {"ci-kind-checks.py"}, shown=2)
        self.assertEqual(picked, ["kind-tests.bats", "verify-values.py"])


class Porcelain(unittest.TestCase):
    def test_paths_survive_a_stripped_first_line(self) -> None:
        """git status の行からパスを位置で切らない。出力の全体を strip されると 1 行目の先頭の空白が消え、桁で切ると 1 文字欠ける。"""
        stripped = "M deploy/local/README.adoc\0 M hack/prune-disk.sh\0?? new.txt\0"
        got = [e.path for e in filetree.entries_from_records(filetree.porcelain_records(stripped))]
        self.assertEqual(got, ["deploy/local/README.adoc", "hack/prune-disk.sh", "new.txt"])

    def test_entries_from_porcelain_and_numstat(self) -> None:
        # git status --porcelain -z と git diff --numstat -z の形。改名は元の path が次のフィールドに来る。
        # path に " -> " や " => " が入っても割らない
        por = (" M a/b.py\0?? new.txt\0D  gone.txt\0R  new.md\0old.md\0MM docs/日.md\0"
               "R  docs/r.md\0docs/o.md\0?? newdir/\0 M odd -> name.txt\0")
        num = filetree.parse_numstat(
            "3\t1\ta/b.py\0" "0\t4\tgone.txt\0" "-\t-\timg.png\0" "2\t2\tdocs/日.md\0"
            "1\t0\t\0docs/o.md\0docs/r.md\0" "5\t0\t\0old.md\0new.md\0" "1\t0\t\0src/a/x.py\0src/b/x.py\0"
            "7\t0\todd -> name.txt\0")
        ent = filetree.entries_from_records(filetree.porcelain_records(por), num)
        got = {e.path: (e.mark, e.note) for e in ent}
        self.assertEqual(got["a/b.py"], ("~", "+3/-1"))
        self.assertEqual(got["new.txt"], ("+", "新規"))
        self.assertEqual(got["gone.txt"], ("-", "-4"))
        self.assertEqual(got["new.md"], ("~", "+5  旧: old.md"))
        self.assertEqual(got["docs/日.md"], ("~", "+2/-2"))       # -z は日本語名を引用形にしない
        self.assertEqual(got["docs/r.md"], ("~", "+1  旧: docs/o.md"))
        self.assertEqual(got["odd -> name.txt"], ("~", "+7"))     # 矢印を含む名前を改名に読まない
        self.assertEqual(num["src/b/x.py"], (1, 0))
        self.assertEqual(num["img.png"], (None, None))
        self.assertEqual(got["newdir"][0], "+")                   # 階層ごと新規。名前の無い行にしない
        self.assertIn("階層ごと", got["newdir"][1])


FRAME_DIFF = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1,9 +1,11 @@ def f():
 def f():
     x = 1
+    y = 2
     return x


 def g(a,
-      b):
+      b, c):
+    z = 3
     return a
@@ -40,3 +42,3 @@ def h():
 def h():
-    old = 1
+    new = 1
     return 0
diff --git a/web/app.ts b/web/app.ts
--- a/web/app.ts
+++ b/web/app.ts
@@ -1,3 +1,3 @@
 const a = 1;
-const b = 2;
+const b = 3;
 export {a, b};
diff --git a/docs/new.md b/docs/new.md
new file mode 100644
--- /dev/null
+++ b/docs/new.md
@@ -0,0 +1,2 @@
+# t
+body
diff --git a/docs/d.md b/docs/d.md
--- a/docs/d.md
+++ b/docs/d.md
@@ -1,3 +1,3 @@
 # t
-old text
+new text
 same
"""
# 空の文脈行は実物（git / GitHub）では " "（空白 1 文字）。ここの "" は frame_hunk が許容する形で、
# 実物の " " は UncommittedChanges（本物の git）が通す


class Frame(unittest.TestCase):
    """変更の枠: 今の姿に帯を入れる。今の行は 1 文字も変えない。"""

    def setUp(self) -> None:
        self.fr = changeframe.framed_diff(FRAME_DIFF)

    def test_bands_wrap_changes_and_old_lines_become_aligned_comments(self) -> None:
        block = self.fr["src/a.py"].blocks[0]
        self.assertEqual(block[0], "def f():")                       # 今の行はそのまま
        self.assertTrue(block[2].startswith("    # ┏━━ 追加 ━━"))     # y = 2 の前に帯（字下げは区間の最浅）
        self.assertEqual(block[3], "    y = 2")
        self.assertTrue(block[4].startswith("    # ┗━━━"))
        i = block.index("      b, c):")
        self.assertEqual(block[i - 1], "#│    b):")                 # 前の行は #│ の印で桁を揃えて薄く
        self.assertTrue(block[i - 2].startswith("    # ┏━━ 変更 ━━"))    # 帯は区間で一番浅い行に合わせる
        self.assertEqual(block[i + 1], "    z = 3")                  # 隣り合う変更は同じ枠（間 0 行）
        self.assertTrue(block[i + 2].startswith("    # ┗━━━"))
        self.assertEqual({eawidth.width(l) for l in block if "━" in l or "┅" in l}, {78})  # 帯の幅は 78 に揃う

    def test_old_line_mark_differs_from_added_comment_line(self) -> None:
        """前の行の印は専用——コメント記号だけだと、今足したコメント行と同じ字面になり読み方が 2 つになる。"""
        out = changeframe.frame_hunk("a.py", [" import os", "-x = 1", "+# x = 1", "+x = 2", " z = 3"])
        self.assertEqual(out[2], "#│ x = 1")                        # 前
        self.assertEqual(out[3], "# x = 1")                         # 今足したコメント行（そのまま）
        self.assertNotEqual(out[2], out[3])
        shallow = changeframe.old_line(("#", ""), "  foo")                   # 字下げが印より浅い行は 1 桁だけずれる
        self.assertEqual(shallow, "#│ foo")

    def test_delete_only_and_other_languages(self) -> None:
        h = self.fr["src/a.py"].blocks[1]
        self.assertTrue(h[1].startswith("    # ┏━━ 変更 ━━"))
        self.assertEqual(h[2], "#│  old = 1")
        self.assertEqual(h[3], "    new = 1")
        ts = self.fr["web/app.ts"].blocks[0]
        self.assertTrue(ts[1].startswith("// ┏━━ 変更 ━━"))
        self.assertEqual(ts[2], "//│ const b = 2;")
        self.assertEqual(ts[3], "const b = 3;")
        deleted = changeframe.frame_hunk("x.py", [" a", "-b", " c"])
        self.assertTrue(deleted[1].startswith("# ┏━━ 削除 ━━"))
        self.assertEqual(deleted[2], "#│ b")
        md = self.fr["docs/d.md"].blocks[0]                       # markup は <!-- --> で前後を挟む
        self.assertTrue(md[1].startswith("<!-- ┏━━ 変更 ━━") and md[1].endswith(" -->"))
        self.assertEqual(eawidth.width(md[1]), 78)
        self.assertEqual(md[2], "<!--│ old text -->")
        css = changeframe.frame_hunk("a.css", [" a {", "-  color: red;", "+  color: blue;", " }"])
        self.assertTrue(css[1].startswith("  /* ┏━━ 変更 ━━") and css[1].endswith(" */"))
        self.assertEqual(css[2], "/*│ color: red; */")
        go = changeframe.frame_hunk("m.go", [" func f() {", "-\tx := 1", "+\tx := 2", " }"])
        self.assertTrue(go[1].startswith("    // ┏━━ 変更 ━━"))       # 帯の字下げの tab は空白 4 つ
        self.assertEqual(eawidth.width(go[1].expandtabs(8)), 78)
        self.assertEqual(go[2], "//│ \tx := 1")

    def test_new_file_has_no_bands_and_gaps_between_hunks(self) -> None:
        new = self.fr["docs/new.md"]
        self.assertTrue(new.new)
        self.assertEqual(new.blocks, [["# t", "body"]])
        self.assertEqual(self.fr["src/a.py"].gaps, [42 - 12])    # 2 つ目の hunk までの行数

    def test_join_caps_at_function_boundary_and_separates_hunks(self) -> None:
        rows = changeframe.join_frames("src/a.py", self.fr["src/a.py"], show, cap=999)
        texts = [t for _, t in rows]
        self.assertTrue(any(t.startswith("# ┅┅┅ 30 行省略") for t in texts))  # hunk の間は点線
        capped = changeframe.join_frames("src/a.py", self.fr["src/a.py"], show, cap=15)
        self.assertEqual(capped[-1][0], "")                          # 関数の切れ目で止めて申告
        self.assertIn("show src/a.py", capped[-1][1])
        frames = [t for p, t in capped[:-1] if p == "| "]
        self.assertEqual(len(frames), len(capped) - 2)              # 枠の行の他は飛び先 1 行だけ
        self.assertEqual(frames[0], "def f():")                      # 上限に収まる分は関数まるごと
        self.assertIn("残り 1 コードブロック 6 行", capped[-1][1])                  # 申告の数字は残りの枠と行数

    def test_long_function_folds_unchanged_runs_and_caps_old_lines(self) -> None:
        body = [" line%d" % i for i in range(120)] + ["-o", "+n"] + [" tail%d" % i for i in range(120)]
        out = changeframe.frame_hunk("x.py", body)
        folds = [l for l in out if "行省略" in l]
        self.assertEqual(len(folds), 2)                              # 前後の長い区間を畳む（200 行超）
        self.assertIn("line119", "\n".join(out))                     # 変更の前 FOLD_KEEP（30）行は残る
        self.assertIn("line90", "\n".join(out))
        self.assertNotIn("line50", "\n".join(out))                  # 畳んだ区間（先頭 30 と末尾 30 の間）
        short = changeframe.frame_hunk("x.py", [" line%d" % i for i in range(90)] + ["-o", "+n"] + [" tail%d" % i for i in range(90)])
        self.assertFalse(any("行省略" in l for l in short))         # 200 行以内は畳まない
        many = changeframe.frame_hunk("x.py", ["-o%d" % i for i in range(20)] + ["+n"])
        self.assertTrue(any("前の行 17 行省略" in l for l in many))
        self.assertEqual(sum(1 for l in many if l.startswith("#│ o")), 3)

    def test_gap_rule_splits_far_changes(self) -> None:
        near = changeframe.frame_hunk("x.py", ["+a", " 1", " 2", " 3", "+b"])
        far = changeframe.frame_hunk("x.py", ["+a", " 1", " 2", " 3", " 4", "+b"])
        self.assertEqual(sum(1 for l in near if "┏" in l), 1)
        self.assertIn("追加（変わっていない 3 行を挟む）", near[0])          # 挟まった行の数を帯に書く
        self.assertEqual(sum(1 for l in far if "┏" in l), 2)
        self.assertNotIn("挟む", far[0])


class Jumps(unittest.TestCase):
    """飛び先（path:行）: 各枠の head 側の先頭行。AI が箇所の見出しと枠の上の注釈に写す。"""

    def setUp(self) -> None:
        self.fr = changeframe.framed_diff(FRAME_DIFF)

    def test_starts_match_new_side_of_hunk_headers(self) -> None:
        self.assertEqual(self.fr["src/a.py"].starts, [1, 42])          # @@ -1,9 +1,11 @@ と @@ -40,3 +42,3 @@
        self.assertEqual(self.fr["web/app.ts"].starts, [1])
        self.assertEqual(len(self.fr["src/a.py"].starts), len(self.fr["src/a.py"].blocks))

    def test_jump_line_precedes_each_block_and_frame_rows_are_untouched(self) -> None:
        rows = changeframe.join_frames("src/a.py", self.fr["src/a.py"], show, cap=999)
        blocks = self.fr["src/a.py"].blocks
        framed = [t for p, t in rows if p == "| " and "┅" not in t]
        self.assertEqual(framed, blocks[0] + blocks[1])                  # 枠の行は block そのまま
        self.assertEqual([t for p, t in rows if p == ""], ["ジャンプ先 src/a.py:1", "ジャンプ先 src/a.py:42"])
        self.assertEqual(rows[0], ("", "ジャンプ先 src/a.py:1"))
        self.assertEqual(rows[1], ("| ", "def f():"))
        i = rows.index(("", "ジャンプ先 src/a.py:42"))
        self.assertTrue(rows[i - 1][1].startswith("# ┅┅┅ 30 行省略"))   # 点線の帯の後ろ・枠の前
        self.assertEqual(rows[i + 1], ("| ", "def h():"))
        self.assertEqual(changeframe.frame_lines("src/a.py", self.fr["src/a.py"], show),
                         ["    " + p + t for p, t in rows])

    def test_cap_keeps_jump_before_the_first_block_only(self) -> None:
        capped = changeframe.join_frames("src/a.py", self.fr["src/a.py"], show, cap=15)
        self.assertEqual(capped[0], ("", "ジャンプ先 src/a.py:1"))
        self.assertEqual(sum(1 for _, t in capped if t.startswith("ジャンプ先 ")), 1)  # 止めた枠の飛び先は出ない
        self.assertIn("show src/a.py", capped[-1][1])

    def test_cap_also_applies_to_the_first_block(self) -> None:
        """先頭の枠だけ素通しすると、file 全体が 1 つの hunk になる書き換え（散文でよく起きる）が
        上限ゼロで全部出る。出さずに「残り N 枠 M 行は <続きのコマンド>」と申告する。"""
        capped = changeframe.join_frames("src/a.py", self.fr["src/a.py"], show, cap=5)
        self.assertEqual(capped, [("", "（残り 2 コードブロック 21 行は show src/a.py で全部出る）")])

    def test_new_file_jumps_to_its_first_line(self) -> None:
        """新規は全行が追加で帯が何も伝えないが、開く場所は要る——飛び先は 1 行目。"""
        new = self.fr["docs/new.md"]
        self.assertEqual(new.starts, [1])
        rows = changeframe.join_frames("docs/new.md", new, show, cap=999)
        self.assertEqual(rows, [("", "ジャンプ先 docs/new.md:1"), ("| ", "# t"), ("| ", "body")])

    def test_head_and_outline_starts_with_the_jump(self) -> None:
        """新規 file の材料（先頭と骨組み）にも同じ飛び先を置く——地図の「新規ファイルの先頭と骨組み」と
        未追跡の新規は、枠でなくこちらを通る。"""
        rows = fileoutline.head_and_outline("src/n.py", ['"""new one"""', "def g():", "    return 1"])
        self.assertEqual(rows[0], ("", "ジャンプ先 src/n.py:1"))

    def test_deleted_file_has_no_jump_line(self) -> None:
        """file ごと削除の hunk は新側が 0 行（+0,0）。head に開く行が無いので飛び先は置かない（置くと
        `gone.py:0` が見出しに写る）。削除の帯は今までどおり出る。"""
        gone = changeframe.framed_diff("diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n"
                              "--- a/gone.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-x = 1\n-y = 2\n")["gone.py"]
        self.assertEqual(gone.starts, [None])
        rows = changeframe.join_frames("gone.py", gone, show, cap=999)
        self.assertFalse(any(p == "" for p, _ in rows))
        self.assertTrue(rows[0][1].startswith("# ┏━━ 削除 ━━"))


def git_answers(answer: Callable[[tuple[str, ...]], str | None]) -> With:
    """with の間、git が、打たれた引数だけを見て answer の答えを返す。"""
    def git(*args: str, cwd: extcmd.Where = None) -> str | None:
        return answer(args)
    return swap(localgit, localgit.git)(git)


class FrameDiff(unittest.TestCase):
    """枠のための diff の取り方: コードは -W（関数まるごと）、散文・設定は文脈 10 行（-U10）。git は差し替える。"""

    def setUp(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.answer: Callable[[tuple[str, ...]], str | None] = lambda args: (
            "M\0src/a.py\0M\0docs/b.md\0" if "--name-status" in args else "diff " + " ".join(args[-2:]) + "\n")
        keep(self, swap(localgit, localgit.git)(self.fake))

    def fake(self, *args: str, cwd: extcmd.Where = None) -> str | None:
        """打たれた引数を calls に残し、answer の答えを返す。答えを替える試験は answer を入れ替える"""
        self.calls.append(args)
        return self.answer(args)

    def diffs(self) -> list[tuple[str, ...]]:
        """中身の diff の呼び出しだけ（HEAD の有無を聞く rev-parse と、変更 file を聞く --name-status を除く）。"""
        return [a for a in self.calls if "diff" in a and "--name-status" not in a]

    def test_code_uses_W_and_prose_uses_three_lines(self) -> None:
        out = changemap.frame_diff(cwd="/x", rev="HEAD")
        wide = [a for a in self.diffs() if "-W" in a]
        narrow = [a for a in self.diffs() if "-W" not in a]
        self.assertEqual([a[-1] for a in wide], [":(top,literal)src/a.py"])    # -W はコードだけ
        self.assertEqual([a[-1] for a in narrow], [":(top,literal)docs/b.md"])  # 散文は -U10
        self.assertTrue(all("-U10" in a for a in narrow))
        self.assertEqual(given(out).count("diff "), 2)                     # 2 本を繋いだ 1 本

    def test_git_tells_which_files_changed(self) -> None:
        changemap.frame_diff(cwd="/x", rev="a...b")
        self.assertEqual(self.calls[0][-4:], ("--name-status", "-z", "a...b", "--"))  # HEAD でなければ rev-parse しない
        self.assertEqual([a[-1] for a in self.diffs()],
                         [":(top,literal)src/a.py", ":(top,literal)docs/b.md"])

    def test_rename_keeps_old_and_new_in_the_same_pathspec(self) -> None:
        """新側だけを pathspec に渡すと git が対を作れず、中身の変更が消えて全行 + の「新規」になる。"""
        self.answer = lambda args: "R096\0src/old.py\0src/new.py\0" if "--name-status" in args else "diff\n"
        pairs = localgit.changed_pairs(cwd="/x")
        self.assertEqual(pairs, [("src/new.py", ("src/old.py", "src/new.py"))])

    def test_rename_across_kinds_stays_in_one_group(self) -> None:
        """py → md の改名で新旧が別の diff に割れると、どちらの側でも対が作れない。"""
        self.answer = lambda args: "R096\0src/old.py\0docs/new.md\0" if "--name-status" in args else "diff\n"
        changemap.frame_diff(cwd="/x")
        diffs = self.diffs()
        self.assertEqual(len(diffs), 1)                             # 1 本にまとまる
        self.assertNotIn("-W", diffs[0])                            # 振り分けは新側（md）で決まる
        self.assertEqual(diffs[0][-2:], (":(top,literal)src/old.py", ":(top,literal)docs/new.md"))

    def test_one_group_only_runs_one_diff(self) -> None:
        self.answer = lambda args: "M\0docs/b.md\0" if "--name-status" in args else "diff\n"
        changemap.frame_diff(cwd="/x")
        self.assertEqual(len(self.diffs()), 1)
        self.assertNotIn("-W", self.diffs()[0])

    def test_any_failure_returns_none(self) -> None:
        """半分の diff を返すと、落ちた側の file が「変更なし」に見える。"""
        self.answer = lambda args: "M\0src/a.py\0M\0docs/b.md\0" if "--name-status" in args else None if "-W" in args else "diff\n"
        self.assertIsNone(changemap.frame_diff(cwd="/x"))
        self.answer = lambda args: None
        self.assertIsNone(changemap.frame_diff(cwd="/x"))


class GitFailure(unittest.TestCase):
    """commit_tree / working_tree の戻り: git の失敗は「変更なし」の [] にしない。"""

    def setUp(self) -> None:
        keep(self, swap(localgit, localgit.repo_top)(lambda cwd=None: None))

    def test_git_failure_is_none_not_empty(self) -> None:
        """timeout などで落ちたのを空の木で返すと、呼び手が「変更なし」「未コミットの変更なし」と断定する。"""
        with git_answers(lambda a: None):
            self.assertIsNone(changemap.commit_tree("a..b"))
            self.assertIsNone(changemap.working_tree())

    def test_clean_tree_is_still_empty(self) -> None:
        with git_answers(lambda a: ""):
            self.assertEqual(changemap.working_tree(), changemap.ChangeTree([], []))
            self.assertEqual(changemap.commit_tree("a..b"), changemap.ChangeTree([], []))


@unittest.skipUnless(shutil.which("git"), "git が無い")
class RealGitConfig(unittest.TestCase):
    """読み手の git 設定（diff.mnemonicPrefix・diff.relative）と下の階層からの呼び出しで、実物の git の出力が
    読めること。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.top = os.path.realpath(self.tmp.name)
        self.sub = os.path.join(self.top, "sub")
        os.makedirs(self.sub)
        keep(self, mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "diff.mnemonicPrefix",
                           "GIT_CONFIG_VALUE_0": "true", "GIT_CONFIG_KEY_1": "diff.relative",
                           "GIT_CONFIG_VALUE_1": "true", "GIT_CONFIG_GLOBAL": os.devnull,
                           "GIT_CONFIG_NOSYSTEM": "1"}))
        self.addCleanup(self.tmp.cleanup)

    def git(self, *args: str, cwd: str | None = None) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd or self.top, check=True,
                       capture_output=True, stdin=subprocess.DEVNULL)

    def write(self, rel: str, data: bytes) -> None:
        with open(os.path.join(self.top, rel), "wb") as f:
            f.write(data)

    def test_frames_survive_prefix_and_relative_config_from_a_subdir(self) -> None:
        self.write("sub/in.py", b"def f():\n    return 1\n")
        self.write("out.py", b"def g():\n    return 1\n")
        self.write("blob.bin", b"\0\1\2")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "init")
        self.write("sub/in.py", b"def f():\n    return 2\n")
        self.write("out.py", b"def g():\n    return 2\n")
        self.write("blob.bin", b"\0\1\3")
        self.write("new.txt", b"hello\n")
        paths = given(changemap.working_tree(self.sub)).paths
        self.assertCountEqual(paths, ["sub/in.py", "out.py", "blob.bin", "new.txt"])  # cwd の外も落ちない
        text = "\n".join(changemap.frames_section(self.sub, paths, show))
        self.assertNotIn("out.py （中身が diff にない", text)
        self.assertNotIn("sub/in.py （中身が diff にない", text)
        self.assertIn("=== out.py", text)
        self.assertIn("blob.bin （中身が diff にない", text)   # バイナリは追跡 file として断る（tracked_set が当たる）
        self.assertIn("=== new.txt （未追跡の新規", text)       # 下の階層から呼んでもルートに繋いで読める

    def commit_all(self) -> None:
        self.git("add", ".")
        self.git("commit", "-qm", "init")

    def test_frame_of_a_renamed_file_is_the_edit_not_a_new_file(self) -> None:
        """改名した file は旧側も一緒に pathspec に入れる。新側だけにすると git が対を作れず、全行 + の「新規」になる（実測）。"""
        self.git("init", "-q")
        self.write("a.py", b"def f():\n    return 1\n\n\ndef g():\n    return 2\n")
        self.commit_all()
        self.git("mv", "a.py", "b.py")
        self.write("b.py", b"def f():\n    return 1\n\n\ndef g():\n    return 3\n")
        info = changeframe.framed_diff(given(changemap.frame_diff(cwd=self.sub)))["b.py"]
        self.assertFalse(info.new)
        self.assertIn("    return 3", "\n".join(info.blocks[0]))

    def test_reader_git_config_cannot_change_the_diff(self) -> None:
        """color.ui=always は ANSI を、diff.external は unified でない何かを、textconv は書き換えた行を、
        diff.noprefix は a/・b/ の無い見出しを返す。どれも split_diff を外して「中身が diff に無い」の嘘になる
        （実測）。実物の git に読み手の設定を入れ、コード（-W）と散文（-U10）の両方の枠が読めるかで見る。"""
        self.git("init", "-q")
        self.write(".gitattributes", b"*.py diff=up\n*.md diff=up\n")
        self.write("a.py", b"def f():\n    return 1\n")
        self.write("b.md", b"# t\n\nold line\n")
        self.commit_all()
        for key, value in (("color.ui", "always"), ("diff.external", "echo EXTERNAL"),
                           ("diff.up.textconv", "sed s/e/E/g"), ("diff.noprefix", "true")):
            self.git("config", key, value)
        self.write("a.py", b"def f():\n    return 2\n")
        self.write("b.md", b"# t\n\nchanged line\n")
        info = changeframe.framed_diff(changemap.frame_diff(cwd=self.top) or "")
        # textconv が効くと e が E に替わり、下の行が見つからない
        for path, line in (("a.py", "    return 2"), ("b.md", "changed line")):
            self.assertIn(path, info)
            text = "\n".join("\n".join(block) for block in info[path].blocks)
            self.assertIn(line, text)
            self.assertNotIn("\x1b[", text)
            self.assertNotIn("EXTERNAL", text)

    def test_repo_without_commits_frames_new_files(self) -> None:
        """git init の直後（HEAD が無い）は空の木と比べる。HEAD のまま渡すと git diff が失敗し、木は出るのに
        中身が「出せない」になった（実測）。"""
        self.git("init", "-q")
        self.write("new.py", b"print(1)\n")
        self.write("sub/x.md", b"# x\n")
        self.git("add", "sub/x.md")
        paths, tree = given(changemap.working_tree(self.top))
        self.assertCountEqual(paths, ["new.py", "sub/x.md"])
        self.assertRegex("\n".join(tree), r"x\.md\s+\+1")              # numstat も空の木と比べて取れる
        text = "\n".join(changemap.frames_section(self.top, paths, show))
        self.assertNotIn("出せない", text)
        self.assertIn("=== sub/x.md （add 済みの新規", text)
        self.assertIn("=== new.py （未追跡の新規", text)
        info = changeframe.framed_diff(changemap.frame_diff(cwd=self.top) or "").get("sub/x.md")
        self.assertTrue(info and info.new)

    def _renamed_and_copied(self, value: str | None) -> tuple[str, str, str]:
        """1 つの元を複写と改名に割った file（a.py → b.py と c.py）と、元も変わった複写（sub/big.txt → sub/big2.txt）を持つ
        リポジトリの (add しただけのときの木, commit した後の木, コードブロック)。value は改名の探し方の設定（None なら設定しない）。"""
        body = "".join(f"v{i}=1\n" for i in range(1, 61)).encode()
        big = "".join(f"{i}\n" for i in range(1, 51)).encode()
        top = os.path.join(self.top, f"r-{value}", "repo")    # 木の頭はディレクトリ名なので揃える
        os.makedirs(os.path.join(top, "sub"))

        def add(files: Mapping[str, bytes]) -> None:
            for rel, data in files.items():
                pathlib.Path(top, rel).write_bytes(data)
            self.git("add", "-A", cwd=top)
        self.git("init", "-q", cwd=top)
        if value:
            for key in ("diff.renames", "status.renames"):
                self.git("config", key, value, cwd=top)
        add({"a.py": body, "sub/big.txt": big})
        self.git("commit", "-qm", "1", cwd=top)
        self.git("mv", "a.py", "c.py", cwd=top)
        add({"b.py": body + b"x=1\n", "c.py": body + b"y=2\nz=3\n", "sub/big2.txt": big, "sub/big.txt": big + b"51\n"})
        staged = "\n".join(given(changemap.working_tree(top)).rows)
        self.git("commit", "-qm", "2", cwd=top)
        rev = "HEAD~1..HEAD"
        frames = changemap.frames_section(top, ["b.py", "c.py", "sub/big2.txt"], show, rev=rev, new_from_file=False)
        return staged, "\n".join(given(changemap.commit_tree(rev, top)).rows), "\n".join(frames)

    def _assert_renamed_and_copied(self, staged: str, committed: str, frames: str) -> None:
        """_renamed_and_copied の木の印と行数・コードブロックの中身が、改名 1 つ・複写 2 つの読みになっている。"""
        for tree in (staged, committed):
            self.assertRegex(tree, r"(?m)^~\s+b\.py\s+\+1  旧: a\.py$")
            self.assertRegex(tree, r"(?m)^\+\s+c\.py\s+\+62$")
            self.assertRegex(tree, r"(?m)^\s*\+\s+big2\.txt\s+\+50$")
            self.assertRegex(tree, r"(?m)^\s*~\s+big\.txt\s+\+1$")
        b_frame, rest = frames.split("=== c.py")
        c_frame, big2_frame = rest.split("=== sub/big2.txt")
        self.assertIn("x=1", b_frame)                           # b は a との差（x=1 の所だけ）
        self.assertNotIn("| v1=1", b_frame)
        self.assertIn("| v1=1", c_frame)                        # c と big2 は新規の中身
        self.assertIn("50", big2_frame)
        self.assertNotIn("中身が diff にない", frames)

    def test_reader_rename_setting_cannot_change_the_tree_or_the_frames(self) -> None:
        """改名の探し方（diff.renames・status.renames）を読み手がどう設定しても、木・行数・コードブロックは設定の無いときと同じ。
        ローカルの add 済み（working_tree）と commit（commit_tree）の両方で見る。木の印と行数は、コードブロックの対と同じ組で数える。"""
        seen = {}
        for value in (None, "false", "true", "copies"):
            with self.subTest(renames=value):
                seen[value] = self._renamed_and_copied(value)
                self._assert_renamed_and_copied(*seen[value])
        self.assertEqual({v: s for v, s in seen.items()}, {v: seen[None] for v in seen})


@unittest.skipUnless(shutil.which("git"), "git が無い")
class UncommittedChanges(unittest.TestCase):
    """未コミットの変更の木と中身を、本物の git で。今の姿に機械が帯を入れた枠で出し、各枠の前に飛び先を置く。"""

    TAIL = "\n    a = 1\n    b = 2\n    c = 3\n    d = 4\n    return x\n"   # 既定の文脈（3 行）より長く、-W が無いと関数の末尾が落ちる
    FILLER = "".join(f"行{i}\n" for i in range(1, 9))                       # 「え」が変更の 10 行下・「末尾」が 11 行下

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.top = pathlib.Path(os.path.realpath(tmp.name)) / "work"
        self.top.mkdir()
        self.git("init", "-q")
        self.write({"src/x.py": "def f():\n    x = 1\n" + self.TAIL, "src/old_name.py": "def moved():\n    return 1\n" + self.TAIL,
                    "doc.md": "# 見出し\n本文\n" + self.FILLER + "え\n末尾\n", "docs/a.md": "a\n", "docs/b.md": "b\n", "lib/y.py": "y = 1\n"})
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.top, check=True, capture_output=True,
                       stdin=subprocess.DEVNULL)

    def write(self, files: Mapping[str, str]) -> None:
        for rel, text in files.items():
            path = self.top / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")

    def frames(self) -> str:
        return "\n".join(changemap.frames_section(self.top, given(changemap.working_tree(self.top)).paths, show))

    def test_tree_shows_changes_among_their_tracked_neighbours(self) -> None:
        self.write({"docs/a.md": "a\nmore\n", "docs/new.md": "n\n", "newdir/n.txt": "n\n"})
        rows = given(changemap.working_tree(self.top)).rows
        self.assertTrue(any(r.startswith("+") and r[1:].strip().startswith("new.md") and r.rstrip().endswith("新規") for r in rows))
        self.assertTrue(any(r.startswith("~") and r[1:].strip().startswith("a.md") and r.rstrip().endswith("+1") for r in rows))
        self.assertTrue(any(r.startswith(" ") and r.strip() == "b.md" for r in rows))                 # 周辺の追跡 file
        self.assertTrue(any(r.startswith("+") and r[1:].strip().startswith("n.txt") for r in rows))   # 未追跡の階層は中の file で出る
        self.assertFalse(any(r[1:].strip().startswith("y.py") for r in rows))                         # 触っていない階層の中は出さない

    def test_code_is_framed_by_whole_function_with_old_lines_marked(self) -> None:
        self.write({"src/x.py": "def f():\n    x = 2\n    y = 3\n" + self.TAIL})
        out = self.frames()
        for want in ("=== src/x.py （言語名 python）", "    ジャンプ先 src/x.py:1\n    | def f():", "    |     # ┏━━ 変更 ━━", "    | #│  x = 1",
                     "    |     x = 2", "    |     y = 3", "    |     return x", changeframe.JUMP_NOTE):
            self.assertIn(want, out)

    def test_prose_is_framed_with_ten_lines_of_context(self) -> None:
        self.write({"doc.md": "# 見出し\n足した行\n本文\n" + self.FILLER + "え\n末尾\n"})
        out = self.frames()
        for want in ("=== doc.md （言語名 markdown）", "    ジャンプ先 doc.md:1", "    | 足した行", "    | <!-- ┏━━ 追加 ", "    | え"):
            self.assertIn(want, out)
        self.assertNotIn("    | 末尾", out)

    def test_new_files_show_head_and_outline_and_a_rename_is_not_new(self) -> None:
        self.write({"src/n.py": '"""new one"""\ndef g():\n    pass\n', "src/s.py": '"""staged"""\ndef h():\n    pass\n'})
        self.git("add", "src/s.py")
        self.git("mv", "src/old_name.py", "src/new_name.py")
        self.write({"src/new_name.py": "def moved():\n    return 99\n" + self.TAIL})
        out = self.frames()
        for want in ("=== src/n.py （未追跡の新規", '    | """new one"""', "    | def g():", "    ジャンプ先 src/n.py:1",
                     "=== src/s.py （add 済みの新規", "    | def h():", "    ジャンプ先 src/s.py:1",
                     "=== src/new_name.py （言語名 python）\n    ジャンプ先 src/new_name.py:1\n    | def moved():", "    | #│  return 1", "    |     return 99"):
            self.assertIn(want, out)

    def test_git_failure_is_said_and_not_a_verdict(self) -> None:
        """失敗と言い、file ごとの枠や「diff にない」の断定（変更なしに読める）を出さない。"""
        with swap(changemap, changemap.frame_diff)(lambda cwd=None, rev="HEAD": None):
            failed = "\n".join(changemap.frames_section(self.top, ["src/x.py"], show))
        self.assertIn("失敗", failed)
        self.assertNotIn("===", failed)
        self.assertNotIn("diff にない", failed)


class Prose(unittest.TestCase):
    """散文・設定も枠で出す（file の種類で地図の中身を出し分けない）。文脈 3 行の diff から枠と飛び先。"""

    def test_markdown_gets_frames_and_a_jump(self) -> None:
        info = changeframe.framed_diff(
            "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n"
            "@@ -10,3 +10,4 @@\n # 見出し\n+足した行\n 本文\n 末尾\n")["README.md"]
        rows = changeframe.join_frames("README.md", info, show)
        self.assertEqual(rows[0], ("", "ジャンプ先 README.md:10"))
        self.assertIn("<!-- ┏━━ 追加 ", rows[2][1])          # 帯は md のコメント記法で入る
        self.assertIn(("| ", "足した行"), rows)

    def test_is_prose_is_only_about_how_the_diff_is_taken(self) -> None:
        self.assertTrue(filelang.is_prose("docs/a.md") and filelang.is_prose("x.json"))
        self.assertFalse(filelang.is_prose("src/a.py") or filelang.is_prose("run.sh"))

    def test_config_files_take_the_three_line_context(self) -> None:
        """yaml/toml は -W だと top-level key まで文脈が広がり、枠が 60 行・飛び先が 28 行ずれる（実測）。"""
        for path in ("ci.yml", "a.yaml", "pyproject.toml", "setup.cfg", "tox.ini"):
            self.assertTrue(filelang.is_prose(path), path)


class Literals(unittest.TestCase):
    """複数行の文字列リテラルの畳みと、共通の字下げ。畳むのは代入・引数の後ろで始まるリテラルだけで、
    docstring（行頭から始まる）と変更を含むリテラルは畳まない。"""
    SQL = (["    async def save(self):", '        query = """', "        INSERT INTO t ("]
           + [f"            c{i}," for i in range(12)] + ["        ) VALUES (%s)", '        """', "        row = 1"])

    def test_fold_assigned_literal_keeps_head_and_tail(self) -> None:
        self.assertEqual(changeframe.literal_ranges(self.SQL, "a.py"), [(1, 16)])
        rows = changeframe.fold_literals(self.SQL, "a.py")
        texts = [t for _, t in rows]
        self.assertIn("            c1,", texts)                       # 中の先頭 3 行は残る
        self.assertNotIn("            c5,", texts)                    # 真ん中は畳む
        self.assertIn("        ) VALUES (%s)", texts)                 # 中の末尾 1 行は残る
        fold = next(t for k, t in rows if k is None)
        self.assertIn("文字列の中 10 行省略", fold)
        self.assertEqual(eawidth.width(fold), 78)                          # 点線は帯と同じ幅
        self.assertEqual([k for k, _ in rows if k is not None], [0, 1, 2, 3, 4, 15, 16, 17])

    def test_docstring_short_and_unknown_ext_not_folded(self) -> None:
        doc = ["def f():", '    """長い docstring'] + ["    説明"] * 12 + ['    """', "    return 1"]
        self.assertEqual(changeframe.literal_ranges(doc, "a.py"), [])
        self.assertEqual(changeframe.fold_literals(doc, "a.py"), list(enumerate(doc)))
        self.assertEqual(changeframe.literal_ranges(['q = """', "a", "b", '"""'], "a.py"), [])   # 8 行以内
        self.assertEqual(changeframe.literal_ranges(self.SQL, "a.md"), [])                     # 記号の無い種類
        js = ["const q = `"] + ["  x"] * 10 + ["`;"]
        self.assertEqual(changeframe.literal_ranges(js, "a.ts"), [(0, 11)])

    def test_closing_line_is_not_a_new_opening(self) -> None:
        texts = ['    """doc', "    x", '    """', '    q = """'] + ["    l"] * 10 + ['    """']
        self.assertEqual(changeframe.literal_ranges(texts, "a.py"), [(3, 14)])

    def test_frame_hunk_folds_unchanged_literal_only(self) -> None:
        ctx = [" " + t for t in self.SQL]
        out = changeframe.frame_hunk("a.py", ctx[:-1] + ["-        row = 1", "+        row = 2"])
        self.assertTrue(any("文字列の中 10 行省略" in l for l in out))
        self.assertIn("        row = 2", out)
        changed = ([" " + t for t in self.SQL[:5]] + ["-            c2,", "+            c2_renamed,"]
                   + [" " + t for t in self.SQL[6:]])
        out2 = changeframe.frame_hunk("a.py", changed)
        self.assertFalse(any("文字列の中" in l for l in out2))        # 変更を含むリテラルは畳まない
        self.assertIn("            c2_renamed,", out2)

    def test_common_indent_and_dedent(self) -> None:
        texts = ["        a", "", "            b", "        c"]
        self.assertEqual(changeframe.common_indent(texts), "        ")
        self.assertEqual(changeframe.dedent(texts, "        "), ["a", "", "    b", "c"])
        self.assertEqual(changeframe.common_indent(["x", "  y"]), "")
        self.assertEqual(changeframe.common_indent([]), "")
        self.assertEqual(changeframe.dedent(["  a"], ""), ["  a"])


class Remote(unittest.TestCase):
    r"""remote URL の末尾（owner/name）。**区切りは `/` だけではない。** Windows の checkout では
    remote が `C:\...\o\r.git` の形で来るので、`/` 固定だと末尾が取れず、origin が当のリポジトリでも
    「別のリポジトリ」と読まれて /catchup --switch が何もしない（実測 2026-09-16: windows-latest だけで
    6 件が赤かった）。どの OS でも赤くなるように、区切りの字を材料に持つ純関数で固定する。"""

    WIN = r"C:\Users\RUNNER~1\AppData\Local\Temp\tmp1\o\r.git"

    def test_origin_is_reads_both_separators(self) -> None:
        for url in ("https://github.com/o/r.git", "git@github.com:o/r.git",
                    "https://github.com/o/r/", "ssh://git@github.com/o/r", self.WIN):
            self.assertTrue(gitremote.origin_is(url, "O", "R"), url)   # 大小は無視する
        # 部分一致で拾わない（org/platform-docs を org/platform と読むと別リポジトリが混ざる）
        self.assertFalse(gitremote.origin_is("https://github.com/org/platform-docs", "org", "platform"))
        self.assertFalse(gitremote.origin_is(self.WIN, "tmp1", "o"))

    def test_swap_repo_keeps_the_separator_it_found(self) -> None:
        # scheme・host・.git はそのまま。`\` の path に `/` を混ぜない（混ぜると、書いた追跡先が
        # gh pr checkout の値と 1 字違いになる）
        self.assertEqual(gitremote.swap_repo("https://github.com/o/r.git", "other/r"),
                         "https://github.com/other/r.git")
        self.assertEqual(gitremote.swap_repo("git@github.com:o/r.git", "other/r"),
                         "git@github.com:other/r.git")
        self.assertEqual(gitremote.swap_repo(self.WIN, "other/r"),
                         self.WIN.replace(r"\o\r.git", r"\other\r.git"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
