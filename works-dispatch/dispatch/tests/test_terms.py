"""IT の定着語でない言い方の検査と直し（terms.py）。"""

import io
import json
import unittest
from unittest import mock

import terms


class Find(unittest.TestCase):
    def test_words_are_found_outside_quotes_code_and_quoted_lines(self) -> None:
        self.assertEqual(terms.line_problems("ブランチを本流に入れる命令"), [("本流", terms.MAIN), ("命令", "コマンド")])
        self.assertEqual(terms.line_problems("「本流に入れる」と `枝` を書く"), [])   # 人の言葉の引用とコード
        self.assertEqual(terms.line_problems("> 本流の枝"), [])                        # 引用の行
        self.assertEqual(terms.line_problems("[^a]: 本流の枝"), [])                    # 脚注の定義
        self.assertEqual(terms.text_problems("一\n手番"), [(2, "手番", "ターン")])

    def test_ordinary_words_that_share_a_letter_are_not_found(self) -> None:
        for ok in ("節約する", "タスク番号", "一番目", "順番待ち", "根拠", "屋根", "引き起こす", "網羅する", "自分の番の PR",
                   "思い起こす", "障害を起こした", "定番", "出番", "二番", "網掛け", "空欄", "欄外", "根づく", "溜める", "溜め込む",
                   "門番", "連番", "欠番", "何番", "私の番"):
            self.assertEqual(terms.line_problems(ok), [], ok)


class Fix(unittest.TestCase):
    def test_verbs_are_fixed_by_their_form(self) -> None:
        cases = {"部署を起こす": "部署を起動する", "起こさない": "起動しない", "起こせる": "起動できる", "起こし方": "起動方法",
                 "起こし直す": "起動し直す", "照らし合わせた": "照合した", "照らしの結果": "照合の結果", "載せ直してから": "リベースしてから",
                 "載せ直せれば": "リベースできれば", "設計書 4 節の決まり": "設計書のセクション 4 の決まり", "タブ欄": "タブバー",
                 "設計の 8 節": "設計のセクション 8", "載せ直し、push する": "リベースし、push する",
                 "載せ直し・赤の直し": "リベース・赤の直し", "載せ直しに巻き込まない": "リベースに巻き込まない",
                 "載せ直し（rebase）、": "リベースし（rebase）、", "溜めの中": "キャッシュの中"}
        for before, after in cases.items():
            self.assertEqual(terms.fix_line(before), after, before)

    def test_former_names_of_department_lifetimes_are_fixed_but_ordinary_words_are_not(self) -> None:
        # 2026-10-31 に寿命の語を会社の形の鍵の値にそろえた（keep → always・clear → new・continue → carry。tmp は per-ask と
        # on-demand に分かれたので「畳む部署」）。前の語（常設・都度・永続・エフェメラル・毎回クリア・引き継ぎ・keep・tmp・clear）も直す。
        # 2026-11-01 に on-demand を until-idle に替えた（タスク 76a031）ので、部署の話の形の on-demand も直す
        cases = {"常設の部署": "always の部署", "都度の部署": "畳む部署", "常設・毎回空": "always · new",
                 "担当は常設で 1 人": "担当は always で 1 人", "その都度の部署": "その都度の部署",
                 "その都度確かめる": "その都度確かめる", "常設の展示": "常設の展示",
                 "チェックが毎回空振りする": "チェックが毎回空振りする", "常設の会話": "always の会話",
                 "常設でない部署": "always でない部署", "常設の役員": "常設の役員",
                 "席が毎回空く": "席が毎回空く", "タンクが毎回空になる": "タンクが毎回空になる", "常設・仮設": "常設・仮設",
                 "常設の席": "常設の席", "エフェメラルの部署": "畳む部署",
                 "永続の部署": "always の部署", "永続・毎回クリア": "always · new", "永続・引き継ぎ": "always · carry",
                 "常設・持ち越し": "always · carry", "毎回クリアする部署": "new の部署", "毎回クリアする担当": "new の担当",
                 "毎回空にする部署": "new の部署", "オンデマンドの受け持ち": "until-idle の受け持ち", "on-demand の受け持ち": "until-idle の受け持ち",
                 "on-demand · new": "until-idle · new", "on-demand なら畳む": "until-idle なら畳む",
                 "per-ask・on-demand・always": "per-ask・until-idle・always", "on-demand・per-ask": "until-idle・per-ask",
                 "on-demand・オンプレ": "on-demand・オンプレ",
                 "AWS の on-demand instances": "AWS の on-demand instances", "--on-demand の部署": "--on-demand の部署", "永続に上げる": "always に上げる",
                 "keep の部署": "always の部署", "tmp の部署": "畳む部署", "keep・clear": "always · new",
                 "keep・continue": "always · carry", "clear の部署": "new の部署", "keep の担当": "always の担当",
                 "/clear の後": "/clear の後", "reset --keep で": "reset --keep で", "$CLAUDE_JOB_DIR/tmp の中": "$CLAUDE_JOB_DIR/tmp の中",
                 "状態の永続化": "状態の永続化", "ディスク永続の checkpointer": "ディスク永続の checkpointer",
                 "永続の checkpointer": "永続の checkpointer", "会話の引き継ぎ": "会話の引き継ぎ", "引き継ぎの文": "引き継ぎの文",
                 "永続ボリューム": "永続ボリューム", "オンデマンドインスタンス": "オンデマンドインスタンス"}
        for before, after in cases.items():
            self.assertEqual(terms.fix_line(before), after, before)
        self.assertEqual(terms.line_problems("毎回空にする部署"), [("毎回空", "new")])
        # per-ask か until-idle かを文から決める tmp は、見つけるだけで直さない
        self.assertEqual(terms.fix_line("tmp で立てる"), "tmp で立てる")
        self.assertEqual(terms.line_problems("tmp で立てる"), [("tmp", "畳む部署（per-ask か until-idle）")])

    def test_a_plan_written_as_a_step_is_fixed_but_steps_and_layers_are_not(self) -> None:
        # サブスクのプランの意味の 段 だけを当てる（my_notes の tools/checks/terms.py の項を元にした形）
        cases = {"アカウントごとの契約の段（Max 20x など）": "アカウントごとのプラン（Max 20x など）",
                 "契約の段が引けない": "プランが引けない", "Max 20x の段で動く": "Max 20x のプランで動く",
                 "Max 5X/20X の段": "Max 5X/20X のプラン", "段（Pro・Max）を返す": "プラン（Pro・Max）を返す",
                 "段 (Proの値)": "プラン (Proの値)", "サブスクの段": "サブスクのプラン",
                 "Free の段": "Free のプラン"}
        for before, after in cases.items():
            self.assertEqual(terms.line_problems(before)[0][1], "プラン", before)
            self.assertEqual(terms.fix_line(before), after, before)
        for ok in ("3 段で書く", "段ごとに回す", "tiers の段 2", "段 0〜3 に分けて点検する", "段取り", "契約の段落",
                   "Pro の段階", "料金の段差", "値段と手段", "段（tier）", "段 (Production)",
                   "サブスクを替えて 3 段で書く", "GoPro の段", "アカウントの段ごとに"):
            self.assertEqual(terms.line_problems(ok), [], ok)
            self.assertEqual(terms.fix_line(ok), ok, ok)

    def test_a_word_whose_meaning_splits_is_found_but_not_fixed(self) -> None:
        # 網 は通信ならネットワーク、検出の範囲（網に掛かる）ならゲートかテストで、機械では決められない
        self.assertEqual(terms.line_problems("回帰の網に掛かる"), [("網", "ネットワーク（検出の範囲の意味ならゲートかテスト）")])
        self.assertEqual(terms.fix_line("回帰の網に掛かる"), "回帰の網に掛かる")

    def test_former_words_of_dispatch_are_fixed_but_ordinary_words_are_not(self) -> None:
        # 用語集（works-dispatch/docs/glossary.md）の前の語。名詞の 頼み・受付 は番号を添えた形だけ当てる（タスク fe73e7）
        cases = {
            "頼み元の会話": "依頼元の会話",
            "頼み先へ送る": "依頼先へ送る",
            "受付番号を書く": "タスク番号を書く",
            "受付箱の置き場": "受信箱の置き場",
            "頼み 1f27bb で決めた": "タスク 1f27bb で決めた",
            "受付 20261205-233659-fe73e7 の": "タスク 20261205-233659-fe73e7 の",
            "納品する": "結果報告する",
            "納品の要約を送る": "結果報告を送る",
            "残った疑問に書く": "未解決の質問に書く",
        }
        for text, want in cases.items():
            self.assertEqual(terms.fix_line(text), want)
        for text in ("頼みを受ける", "受付の窓", "頼みの綱", "読み手に残った疑問", "読み終えて残った疑問", "台帳に残す", "答え待ち", "頼み deadbeef0"):
            self.assertEqual(terms.line_problems(text), [], text)
        # 未納品 は文の形を文から決めるので、見つけるだけで直さない
        self.assertEqual(terms.line_problems("未納品のタスク"), [("納品", "結果報告")])
        self.assertEqual(terms.fix_line("未納品のタスク"), "未納品のタスク")
        self.assertEqual(terms.fix_line("未納品の要約"), "未納品の要約")

    def test_ascii_words_get_spaces_only_next_to_japanese_letters(self) -> None:
        self.assertEqual(terms.fix_line("本流へ早送りする"), "メインブランチへ fast-forward する")
        self.assertEqual(terms.fix_line("窓口・本流", main="main"), "窓口・main")
        self.assertEqual(terms.fix_line("（本流）", main="main"), "（main）")

    def test_quotes_and_code_are_kept_unless_asked(self) -> None:
        self.assertEqual(terms.fix_line("「自分の枝」の枝と `枝`"), "「自分の枝」のブランチと `枝`")
        self.assertEqual(terms.fix_line("```toml"), "```toml")   # 囲みの頭の ``` を崩さない
        self.assertEqual(terms.fix_line("「自分の枝」", quoted=True), "「自分のブランチ」")
        self.assertEqual(terms.fix_line("> 本流の枝"), "> 本流の枝")

    def test_fenced_code_is_neither_found_nor_fixed(self) -> None:
        text = '```toml\ndeliver = ["結論", "枝"]\n```\n枝\n'
        self.assertEqual(terms.fix_text(text), '```toml\ndeliver = ["結論", "枝"]\n```\nブランチ\n')
        self.assertEqual(terms.text_problems(text), [(4, "枝", "ブランチ")])


class English(unittest.TestCase):
    """英語の区画（terms: english-begin〜english-end の行の間。AI だけが読む文）。"""

    def test_the_word_list_is_not_applied_inside_and_japanese_outside_quotes_is_found(self) -> None:
        text = ("枝\n# terms: english-begin\nAsk the 「窓口」 with `--ask 作業`. 命令\nsend it 本流\n"
                "# terms: english-end\n枝\n")
        self.assertEqual(terms.text_problems(text), [(1, "枝", "ブランチ"), (3, "命令", terms.ENGLISH),
                                                     (4, "本流", terms.ENGLISH), (6, "枝", "ブランチ")])
        self.assertIn("英語の区画に日本語の「命令」がある", terms.describe("命令", terms.ENGLISH))

    def test_an_unclosed_region_is_found_and_the_rest_is_checked_as_japanese(self) -> None:
        text = "# terms: english-begin\nok\n枝\n"
        self.assertEqual(terms.text_problems(text), [(1, "terms: english-begin", terms.UNCLOSED), (3, "枝", "ブランチ")])
        # 閉じる前の 2 つ目の始まりは、1 つ目を閉じの無い始まりとして当てる
        text = "# terms: english-begin\n# terms: english-begin\nok\n# terms: english-end\n"
        self.assertEqual(terms.text_problems(text), [(1, "terms: english-begin", terms.UNCLOSED)])

    def test_fix_leaves_the_region_alone(self) -> None:
        text = "枝\n# terms: english-begin\n枝\n# terms: english-end\n"
        self.assertEqual(terms.text_problems("印は `# terms: english-begin` の行\n枝\n"), [(2, "枝", "ブランチ")])
        self.assertEqual(terms.fix_text(text), "ブランチ\n# terms: english-begin\n枝\n# terms: english-end\n")

    def test_the_summary_of_a_delivery_does_not_honor_regions(self) -> None:
        summary = "## 結論\nterms: english-begin\n枝\nterms: english-end"
        self.assertEqual(terms.deliver_problems({"summary": summary}), ["3 行目: 「枝」は IT の定着語でない。「ブランチ」と書く"])


class Deliver(unittest.TestCase):
    def test_the_summary_of_a_delivery_is_checked(self) -> None:
        for summary, code in (("## 結論\n枝を本流に入れた", 1), ("## 結論\n「枝」をブランチに替えた", 0)):
            with mock.patch("sys.stdin", io.StringIO(json.dumps({"summary": summary}))), \
                    mock.patch("sys.stdout", io.StringIO()) as out:
                self.assertEqual(terms.main(["--deliver"]), code, summary)
            if code:
                self.assertIn("「枝」は IT の定着語でない。「ブランチ」と書く", out.getvalue())

    def test_a_payload_that_is_not_an_object_has_no_summary(self) -> None:
        for raw in ("[]", '{"summary": 1}'):
            with mock.patch("sys.stdin", io.StringIO(raw)), mock.patch("sys.stdout", io.StringIO()):
                self.assertEqual(terms.main(["--deliver"]), 0, raw)

    def test_main_without_a_word_is_refused(self) -> None:
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(terms.main(["--fix", "--main"]), 2)
        self.assertIn("--main の後に", out.getvalue())
