"""--board の本文のパネルの描き手（mdview.render。docs/board.md の「本文のパネル」）: 見出し・箇条（番号・入れ子・チェックの印）・表・囲み・
引用・リンク・頭書きを HTML にし、字は全部エスケープし、生の HTML と http(s)・mailto でないリンクは描かない。"""

from __future__ import annotations

import re
import time
import unittest

import mdview
from .typed import given


def norm(h: str) -> str:
    return re.sub(r"\s+", " ", h)


class Blocks(unittest.TestCase):
    def test_headings_paragraphs_and_line_breaks(self) -> None:
        h = mdview.render("# 一\n## 結論\n一行目\n二行目\n\n次の段落\n#タグ")
        self.assertIn('<div class="h h1" role="heading" aria-level="4">一</div>', h)
        self.assertIn('<div class="h h2" role="heading" aria-level="5">結論</div>', h)
        self.assertIn("<p>一行目<br>二行目</p>", h)   # 段落の中の改行は改行のまま出す（日本語の文を空白でつながない）
        self.assertIn("<p>次の段落<br>#タグ</p>", h)    # # の後に空白が無ければ見出しにしない

    def test_ordered_nested_and_shallow_nested_lists(self) -> None:
        h = mdview.render("1. 一つ目\n   - 入れ子 A\n     1. 孫\n2. 二つ目\n  - 2 つだけ下げた入れ子\n3. 三つ目")
        self.assertEqual(h, '<div class="md"><ol><li>一つ目<ul><li>入れ子 A<ol><li>孫</li></ol></li></ul></li>'
                            '<li>二つ目<ul><li>2 つだけ下げた入れ子</li></ul></li><li>三つ目</li></ol></div>')

    def test_list_start_kinds_tasks_and_loose_items(self) -> None:
        h = mdview.render("3. 三\n4. 四\n\n- [ ] まだ\n- [x] 済み\n\n* a\n\n* b")
        self.assertIn('<ol start="3"><li>三</li><li>四</li></ol>', h)
        self.assertIn('<li><span class="box">☐</span> まだ</li><li><span class="box">☑</span> 済み</li>', h)
        self.assertIn("<ul><li><p>a</p></li><li><p>b</p></li></ul>", h)   # 項目の間を空けた箇条は段落で包む

    def test_a_different_list_after_a_blank_line_does_not_loosen_the_first(self) -> None:
        h = mdview.render("1. 一\n2. 二\n\n- 記号")
        self.assertIn("<ol><li>一</li><li>二</li></ol><ul><li>記号</li></ul>", h)

    def test_tables_with_alignment_escaped_pipes_and_code(self) -> None:
        h = mdview.render("| 列 A | 列 B |\n|:--|--:|\n| `x|y` | 2 |\n| a \\| b | **c** |\n\n後")
        self.assertIn('<th style="text-align:left">列 A</th><th style="text-align:right">列 B</th>', h)
        self.assertIn('<td style="text-align:left"><code>x|y</code></td>', h)
        self.assertIn('<td style="text-align:left">a | b</td><td style="text-align:right"><strong>c</strong></td>', h)
        self.assertIn("<p>後</p>", h)

    def test_a_table_with_too_many_cells_is_shown_as_text(self) -> None:
        doc = "|" + "a|" * 300 + "\n|" + "-|" * 300 + "\n" + "|\n" * 100   # 300 列 × 101 行 = 30300 枡（上限 mdblocks.CELLS は 20000）
        h = mdview.render(doc)
        self.assertNotIn("<table", h)
        self.assertTrue(h.startswith('<div class="md"><pre><code>|a|a|'), h[:60])

    def test_an_unclosed_backtick_in_a_cell_does_not_join_the_cells(self) -> None:
        h = mdview.render("| it`s | b |\n|---|---|\n| 1 | 2 |")
        self.assertIn("<th>it`s</th><th>b</th>", h)

    def test_a_table_can_follow_a_paragraph_line_and_keeps_code_pipes_and_titles(self) -> None:
        h = mdview.render('説明:\n | a | b | \n|:-:| --- |\n| `p\\|q` | [t](https://e.com "題") |')
        self.assertIn("<p>説明:</p><div class=\"tbl\"><table>", h)
        self.assertIn('<th style="text-align:center">a</th><th>b</th>', h)
        self.assertIn('<td style="text-align:center"><code>p|q</code></td>'
                      '<td><a href="https://e.com" target="_blank" rel="noopener noreferrer">t</a></td>', h)

    def test_a_pipe_line_without_a_matching_delimiter_row_is_a_paragraph(self) -> None:
        self.assertNotIn("<table", mdview.render("a | b\n|---|---|---|"))

    def test_fences_quotes_and_rules(self) -> None:
        h = mdview.render("```python\nx = '<b>'\n  y\n```\n> 引用\n続き\n> - 箇条\n\n---\n~~~\n閉じない囲み")
        self.assertIn("<pre><code>x = &#x27;&lt;b&gt;&#x27;\n  y</code></pre>", h)
        self.assertIn("<blockquote><p>引用<br>続き</p><ul><li>箇条</li></ul></blockquote>", h)
        self.assertIn("<hr>", h)
        self.assertIn("<pre><code>閉じない囲み</code></pre>", h)   # 閉じが無ければ最後まで囲みの中

    def test_a_backtick_line_with_backticks_after_it_is_not_a_fence(self) -> None:
        self.assertEqual(mdview.render("```code``` の説明\n次"), '<div class="md"><p><code>code</code> の説明<br>次</p></div>')

    def test_headings_drop_only_a_closing_run_of_hashes(self) -> None:
        self.assertIn(">結論</div>", mdview.render("# 結論 ##"))
        self.assertIn(">a #b</div>", mdview.render("# a #b"))
        self.assertIn('aria-level="4"></div>', mdview.render("# ###"))

    def test_lines_that_make_naive_patterns_slow_render_quickly(self) -> None:
        docs = {"見出しの空白": "# a" + " " * 20000 + "b", "` の並び": "a" + "`" * 6000, "閉じの無い印": "*a " * 20000,
                "広い表": "|" + "a|" * 5000 + "\n|" + "-|" * 5000 + "\n|" + "a|" * 5000, "空けた項目": "- a\n" + "\n  x\n" * 5000,
                "広い頭と多い行": "|" + "a|" * 5000 + "\n|" + "-|" * 5000 + "\n" + "|\n" * 5000, "閉じ括弧で終わる URL": "https://a" + ")" * 100000,
                "点で終わる URL": "https://a" + "." * 100000, "枡の中の ` の並び": "| a |\n|---|\n|" + "`` " * 30000,
                "区切りの行の空白": "|\n" + " " * 20000 + "x", "リンクの括弧の中の空白": "[a](" + " " * 20000 + "x"}
        for name, doc in docs.items():
            start = time.monotonic()
            mdview.render(doc)
            self.assertLess(time.monotonic() - start, 3, name)   # 行の長さに比例する手間なら 0.1 秒ほど

    def test_deep_nesting_and_odd_input_do_not_raise(self) -> None:
        for doc in (">" * 3000 + " x", "- " * 5000 + "x", "+++\na = " + "[" * 3000 + "\n+++\nb"):
            self.assertTrue(mdview.render(doc).startswith('<div class="md">'))


class FrontMatter(unittest.TestCase):
    def test_toml_front_matter_is_folded_into_a_table(self) -> None:
        h = mdview.render('+++\ntitle = "題 <b>"\n[review]\nby = "inspector"\n[[open]]\nquestion = "どうする"\nholder = "owner:choose"\n+++\n## 結論\n本文')
        self.assertTrue(h.startswith('<div class="md"><details class="front">'), h)   # 本文の頭に畳んで置く
        self.assertIn("<summary>頭書き（title・review・open）</summary><table>", h)
        self.assertIn("<tr><th>title</th><td>題 &lt;b&gt;</td></tr>", h)
        self.assertIn("<b>by</b>: inspector", h)
        self.assertIn("<ul><li><b>question</b>: どうする<br><b>holder</b>: owner:choose</li></ul>", h)
        self.assertIn('</details><div class="h h2"', h)   # 頭書きの後から本文を描く

    def test_yaml_and_broken_toml_are_folded_as_they_are(self) -> None:
        h = mdview.render("---\ntitle: 題\ntags: [a]\n---\n本文")
        self.assertIn("<summary>頭書き（title・tags）</summary><pre><code>title: 題\ntags: [a]</code></pre></details><p>本文</p>", h)
        self.assertIn("<pre><code>title = 閉じていない</code></pre>", mdview.render("+++\ntitle = 閉じていない\n+++\n"))

    def test_an_unclosed_or_late_mark_is_not_front_matter(self) -> None:
        self.assertNotIn("<details", mdview.render("+++\ntitle = \"x\"\n本文"))
        self.assertNotIn("<details", mdview.render("本文\n---\nあと\n---"))


class Inline(unittest.TestCase):
    def test_code_spans_close_on_a_run_of_the_same_length(self) -> None:
        h = mdview.render("`a` ``b ` c`` ```x` `y`")
        self.assertIn("<code>a</code> <code>b ` c</code> ```x<code> </code>y`", h)   # 閉じの無い ``` は字のまま

    def test_emphasis_code_and_strikethrough(self) -> None:
        h = mdview.render("**太字**と*斜体*と~~消し~~と`a **b**`と snake_case_name と __強__")
        self.assertIn("<strong>太字</strong>と<em>斜体</em>と<del>消し</del>と<code>a **b**</code>と snake_case_name と <strong>強</strong>", h)

    def test_links_and_bare_urls(self) -> None:
        h = mdview.render("[字](https://example.com/a_(b)) と https://example.com/x.html。と（https://example.com/y）と <https://e.com/z>")
        attrs = 'target="_blank" rel="noopener noreferrer"'
        self.assertIn(f'<a href="https://example.com/a_(b)" {attrs}>字</a>', h)
        self.assertIn(f'<a href="https://example.com/x.html" {attrs}>https://example.com/x.html</a>。', h)   # 終わりの句読点は入れない
        self.assertIn(f'<a href="https://example.com/y" {attrs}>https://example.com/y</a>）', h)
        self.assertIn(f'<a href="https://e.com/z" {attrs}>https://e.com/z</a>', h)

    def test_a_url_in_a_link_label_is_not_linked_twice(self) -> None:
        h = mdview.render("[https://a.example/](https://b.example/)")
        self.assertEqual(h.count("<a "), 1)
        self.assertIn('href="https://b.example/"', h)


def at(line: str) -> tuple[int, str] | None:
    """試験の担当者の読み手: 行の末尾の「 @名前」。本物の読み手（結果報告の「担当者:」を読む boardview.holder_at）は test_board_inbox で見る。"""
    i = line.rfind(" @")
    return (i, line[i + 2:]) if i >= 0 else None


class Outline(unittest.TestCase):
    """本文のパネルのセクション分け（mdview.outline）: 2 つ以上ある一番浅い見出しでセクションに切り、それより浅い頭の見出しは題にし、
    箇条の最後の行から呼ぶ側の読み手（holder）が見つけた担当者は項目ごとに抜き出す。字は render と同じにエスケープする。"""

    DOC = ("# 題\n前置き\n\n## 結論\n直した。\n\n## 未解決の質問\n- 一つ目 @相談\n"
           "- <b>二</b> @owner:choose\n- 担当者の無い項目\n\n## 決め手\n```\n## 囲みの中\n```\n\n---\n")

    def test_splits_at_the_level_with_two_or_more_headings_and_keeps_the_lead(self) -> None:
        o = mdview.outline(self.DOC, at)
        self.assertEqual(given(o)["title"], "題")
        self.assertEqual([(s["plain"], s["level"]) for s in given(o)["sections"]],
                         [("", 0), ("結論", 2), ("未解決の質問", 2), ("決め手", 2)])   # 囲みの中の ## は見出しにしない
        self.assertEqual(given(o)["sections"][0]["html"], "<p>前置き</p>")
        self.assertEqual(given(o)["sections"][1]["html"], "<p>直した。</p>")
        self.assertEqual(given(o)["sections"][3]["html"], "<pre><code>## 囲みの中</code></pre>")   # 末尾の --- は落とす
        self.assertIsNone(given(o)["sections"][1]["items"])

    def test_holder_suffixes_become_items_and_html_stays_text(self) -> None:
        items = given(mdview.outline(self.DOC, at))["sections"][2]["items"]
        self.assertEqual(items, [{"html": "一つ目", "holder": "相談"},
                                 {"html": "&lt;b&gt;二&lt;/b&gt;", "holder": "owner:choose"},
                                 {"html": "担当者の無い項目", "holder": None}])

    def test_without_a_holder_reader_no_items_are_made(self) -> None:
        self.assertIsNone(given(mdview.outline(self.DOC))["sections"][2]["items"])

    def test_too_long_holder_text_is_not_a_chip(self) -> None:
        o = mdview.outline("## a\n- q @" + "x" * (mdview.HOLDER_MAX + 1) + "\n## b\n", at)
        self.assertIsNone(given(o)["sections"][0]["items"])

    def test_holder_on_a_nested_item_stays_in_the_nested_text(self) -> None:
        o = mdview.outline("## a\n- p @x\n- q\n  - r @y\n- s\n  more @z\n", at)
        self.assertEqual(given(o)["sections"][0]["items"], [
            {"html": "p", "holder": "x"},
            {"html": "q<ul><li>r @y</li></ul>", "holder": None},
            {"html": "s<br>more", "holder": "z"}])

    def test_text_without_headings_is_one_section(self) -> None:
        o = mdview.outline("本文だけ")
        self.assertEqual((given(o)["title"], len(given(o)["sections"]), given(o)["sections"][0]["html"]), ("", 1, "<p>本文だけ</p>"))

    def test_raw_html_in_titles_and_sections_is_text(self) -> None:
        o = mdview.outline("## <script>x</script>\n<img src=x onerror=y>\n## b\n- c @<i>d</i>", at)
        html = [given(o)["title"]] + [x for s in given(o)["sections"] for x in [s["title"], s["html"]] + [i["html"] for i in s["items"] or []]]
        self.assertNotRegex("".join(html), r"<(script|img|i>)")
        self.assertEqual(given(given(o)["sections"][1]["items"])[0]["holder"], "<i>d</i>")   # 字のままの値（plain・holder）はページの esc で出す


class Escaping(unittest.TestCase):
    """守り: 生の HTML は字で出し、http(s)・mailto でない行き先はリンクにしない。属性の中の字もエスケープする。"""

    BAD = ["<script>alert(1)</script>", "<img src=x onerror=alert(1)>", '<a href="javascript:alert(1)">x</a>', "<!-- c -->"]

    def test_raw_html_anywhere_is_text(self) -> None:
        for bad in self.BAD:
            for doc in (bad, f"# {bad}", f"- {bad}", f"| a |\n|---|\n| {bad} |", f"> {bad}", f"```\n{bad}\n```",
                        f'+++\ntitle = "{bad.replace(chr(34), "")}"\n+++\n', f"**{bad}**", f"[{bad}](https://e.com)"):
                h = mdview.render(doc)
                self.assertNotRegex(h, r"<(script|img|!--)|<a href=\"javascript", (bad, doc))

    def test_unsafe_link_targets_stay_text(self) -> None:
        for href in ("javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x", "vbscript:x", "docs/a.md", "//evil.example/"):
            h = mdview.render(f"[押す]({href})")
            self.assertNotIn("<a ", h, href)
            self.assertIn("押す", h)

    def test_quotes_in_urls_cannot_leave_the_attribute(self) -> None:
        h = mdview.render('[x](https://e.com/"onmouseover="alert(1)) https://e.com/a"b')
        self.assertNotRegex(h, r'href="[^"]*"\s*onmouseover', h)
        for m in re.finditer(r'<a ([^>]*)>', h):
            self.assertEqual(set(re.findall(r'(\w+)="', m.group(1))), {"href", "target", "rel"}, h)

    def test_a_held_link_or_code_inside_a_link_target_cannot_open_the_attribute(self) -> None:
        for doc in ("[a](http://x<http://a/onmouseover=alert(1);//>)", "[a](http://x`c`)", "<http://a/`x`>"):
            h = mdview.render(doc)
            self.assertNotRegex(h, r'href="[^"]*<', doc)   # 行き先の中に別のタグが入らない
            for m in re.finditer(r'<a ([^>]*)>', h):
                self.assertEqual(set(re.findall(r'([\w:/;=()]+)="', m.group(1))), {"href", "target", "rel"}, h)

    def test_nul_characters_cannot_forge_the_held_marks(self) -> None:
        h = mdview.render("\x000\x00 `<b>`")
        self.assertNotIn("\x00", h)
        self.assertIn("<code>&lt;b&gt;</code>", h)


if __name__ == "__main__":
    unittest.main()
