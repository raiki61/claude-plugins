#!/usr/bin/env python3
"""IT の仕事で定着した語でない言い方を見つけ、定着語に直す。

持ち主の CLAUDE.md の「日本語は IT 業界の定着語を使う」を、エージェントが書く文（指示ファイル・役の本文・ツールの出力・結果報告）で
守らせる。TERMS は、textlint-rule-prh の辞書（prh.yml）と同じく、正しい表記（expected）と、それに当たる言い方の正規表現
（patterns）の組を並べる（https://github.com/textlint-rule/textlint-rule-prh）。語は my_notes の tools/checks/terms.py と
同じにそろえ（「本流」は、my_notes では master、ここでは会社ごとに名前の違うメインブランチと書く）、claude-plugins に多い
4 つ（持ち手・関門・柵・根）を足した。
正しい表記には、英語のまま通じる短い語（always・until-idle・fast-forward など）も置く（持ち主 2026-10-29「別に英単語もつかっていいんじゃない？」。
どこまで英単語を許すかの線は claude-plugins のルートの CLAUDE.md の「会話」）。

見ないもの: 引用（`>` の行）と脚注の定義の行と、「」の中（人の言葉やほかの文書の見出しをそのまま引く）と、`` ` `` の中
（コマンド・パス・コード）と、コードブロック（``` か ~~~ で囲んだ所）の中。

英語の区画: AI だけが読む文（部署の役の本文・部署へ返す自動の差し戻し）は英語で書く（claude-plugins のルートの CLAUDE.md の
「会話」）。その文は `# terms: english-begin` の行と `# terms: english-end` の行（印だけのコメントの行。# か // か <!-- で始める）で挟み、
語の一覧を当てない。代わりに、区画の中に「」と `` ` `` の外の日本語の字があれば当てる（日本語の文が区画に紛れて検査から
外れないため）。閉じの無い区画の始まりも当てる（閉じ忘れでファイルの残りが外れないため）。結果報告（--deliver）は区画を見ない。

使い方:
    python3 terms.py <ファイル>...                  # 当たった行を出す（当たれば 1、読めないファイルが在れば 2 で終わる）
    python3 terms.py --fix [--main 語] <ファイル>...  # 活用ごとの置き換えで直し、直せなかった行を出す
    python3 terms.py --deliver                      # 結果報告の検査（会社の形の役の deliver_check）として、標準入力の JSON の summary を見る

--fix は機械の置き換えなので、直した後に差分を読み、意味の違う所（「本流」が元にした別のプロジェクトを指す、グラフの「節」は
ノード、など）を手で直す。--main は「本流」を直す語（既定はメインブランチ。ブランチの名前が決まっている文書なら main）。
--deliver は、--deliver の組み込みの検査の後に走る結果報告の検査（会社の形の役の deliver_check。標準入力に要約の入った JSON が来る）
として打つ。リポジトリ全体の検査は claude-plugins の scripts/terms.py。
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
import typing

if typing.TYPE_CHECKING:
    from collections.abc import Sequence

MAIN = "メインブランチ"
# 起こす のうち、引き起こす・掘り起こす・呼び起こす・思い起こすと、障害などを「起こす」（生じさせる）は直さない
_START = "(?<![きりびい])(?<!障害を)(?<!問題を)(?<!事故を)(?<!混乱を)(?<!エラーを)"
# 番 のうち、番号の意味（一番・連番・欠番・何番・番号・番目）と、門番・交番・定番・出番・順番と、attention の画面の名前の
# 「自分の番」「私の番」は直さない
_TURN = r"(?<![一二三四五六七八九十順当本交輪週張定出門連欠何0-9])(?<![0-9] )(?<!自分の)(?<!相手の)(?<!私の)番(?![号目地組人兵台])"
# 部署の寿命の前の呼び名。works-dispatch は 2026-10-18 に、常設・都度・毎回空・持ち越しを永続（persistent）・「エフェメラル」（ephemeral）・
# 毎回クリア・引き継ぎに替え（GitHub Actions の persistent・ephemeral のランナー、Claude Code の /clear に寄せた）、2026-10-29 に
# 表示の幅を取る「エフェメラル」を tmp に替え（持ち主「エフェメラルじゃなく tmp」）、続けて残りも短い英単語にそろえた（持ち主
# 「全部短いなじみのある英単語にそろえたら？」）: 永続 → keep（Claude Code が worktree の会話を閉じるときに問う keep か remove の keep）、
# 毎回クリア → clear（Claude Code の /clear）、引き継ぎ → continue（claude --continue）、オンデマンド → on-demand。
# 2026-10-31 に会社の形の鍵を lifetime（per-ask・on-demand・always）と context（new・carry）に入れ替え（持ち主「全部入れ替えたら
# いいでしょ？」。タスク 755c1f）、語も鍵の値にそろえた: keep → always、clear → new、continue → carry。tmp（always でない部署）は
# per-ask と on-demand に分かれたので、両方を指す所は「畳む部署」と書く。2026-11-01 に on-demand を until-idle に替えた（always との
# 違いの「手が空いたら畳む」が名前に出るように。持ち主 2026-11-01「A」。タスク 76a031）。部署の話の形の on-demand も until-idle に直す。
# 「その都度」「常設の展示」「永続化」「ディスク永続の checkpointer」「永続ボリューム」「オンデマンドインスタンス」、/clear・
# claude --continue・reset --keep・$CLAUDE_JOB_DIR/tmp などのふつうの言い方は当てず、部署の話の形だけを当てる
_DEPT = r"\s?(?:の(?:部署|役(?![員割])|担当|受け持ち|会話)|で立|でな|なら)"   # 部署の話の形（英単語の後ろ）
_PERSISTENT = (r"常設(?=の部署|の役(?![員割])|の担当|の受け持ち|の会話|で立|で 1|でな|なら|・(?=毎回|持ち越|引き継)|か都度|に上げ|に残)"
               r"|(?<!ディスク)永続(?![化性的ァ-ヶ]|する|の ?[A-Za-z])"
               rf"|(?<![A-Za-z/.-])keep(?={_DEPT}|\s?で 1|・|\s?か\s?tmp|\s?に上げ|\s?に残)")
_EPHEMERAL = (r"(?<!その)都度(?=の部署|の役(?![員割])|の会話|で立|でな|なら|とみな|と見な|・|か常設)|(?<=常設か|永続か)都度|エフェメラル"
              rf"|(?<![A-Za-z/.$_-])tmp(?={_DEPT}|\s?とみな)|(?<=keep か )tmp")
_CLEARED = (r"(?<=常設・|永続・)毎回空|毎回空(?=の部署|で立|にする部署)|毎回クリア"
            r"|(?<=keep・)clear|(?<![A-Za-z/.-])clear(?=\s?の(?:部署|担当|役(?![員割]))|\s?で立)")
_CARRY = (r"(?:(?<=常設・)|(?<=永続・)|(?<=keep・)|(?<=毎回空・)|(?<=毎回クリア・)|(?<=clear・))(?:持ち越し|引き継ぎ|continue)"
          r"|(?:(?<=毎回空、)|(?<=毎回クリア、))持ち越し")
_UNTIL_IDLE = (rf"オンデマンド(?![ァ-ヶ]|配信|印刷)|(?<![A-Za-z/.$_-])on-demand(?={_DEPT}|\s?·|・(?:always|per-ask))"
               r"|(?<=per-ask・)on-demand")   # 寿命の値の列挙（per-ask・on-demand・always）も当てる
# 段 は順序や層（3 段・段ごと・tiers の段 0〜3・段取り・段落）にも使うので、契約・アカウント・プランの名前に付いた形（契約の段・
# Max 20x の段）と、段の直後に括弧でプランの名前を添えた形（段（Pro））だけを当てる。my_notes の tools/checks/terms.py の項を元に、
# サブスクの後ろを語の形に限り（\w* だと「サブスクを替えて 3 段」まで伸びる）、英字の語の末尾の Pro（GoPro）を外し、段ごと と Free を足した
_PLAN_OF = (r"(?:契約|サブスク(?:リプション)?|購読|課金|料金|アカウント(?:ごと)?|"
            r"(?<![A-Za-z])(?:Free|Pro|Max(?:\s*\d+[xX×](?:/\d+[xX×])*)?|Team|Enterprise))\s*の?")
_PLAN_TAIL = r"段(?![取落階組差数位目々ボご])"
_PLAN_NAMED = r"段(?=\s*[（(]\s*(?:Pro|Max|Team|Enterprise|plan)(?![A-Za-z0-9_]))"
# works-dispatch の管理の前の言葉。2026-12-06 に works-dispatch の中（タスク a8b7bb）とその外（タスク 2a5eda）を用語集
# （works-dispatch/docs/glossary.md）の語に揃えたので、前の語で書いた結果報告を止める（タスク 896907 の決まり。タスク fe73e7）。
# ふつうの日本語にも使う語は当てない: 名詞の 頼み と 受付（番号を添えた形だけ当てる）、台帳（決めた事の台帳・レビューの記録にも
# 使う）、状態の字の 動いている・済・取り下げ・届かず、答え待ち・返事待ち（attention の「誰のターンか」や、レビューの記録の状態にも
# 使う）。残った疑問 は、初見の読み手の「読み手に残った疑問」「読み終えて残った疑問」を当てない
_ASK_ID = r"(?=(?:\d{8}-\d{6}-)?[0-9a-f]{6}(?![0-9A-Za-z]))"   # タスク番号（20261205-233659-fe73e7 か末尾 6 文字）
_OLD_ASK = r"(?:頼み|受付) ?" + _ASK_ID
_OLD_OPEN = r"(?<![にてがの])残った疑問"

# (正しい表記, 当たる言い方の正規表現)
TERMS = (
    ("セクション", r"(?<![季調関使礼文音])節(?![約度目句分])"),
    ("ターン", r"手番|" + _TURN),
    ("評価実行", r"試し走り"),
    ("ブランチ", r"(?<![「`])枝(?![」`])"),
    (MAIN, r"本流"),
    ("ページ", r"頁"),
    ("キャッシュ", r"溜め(?![るずなてたまれ込こ])"),
    ("ピクセル", r"画素"),
    ("ネットワーク（検出の範囲の意味ならゲートかテスト）", r"(?<!安全)網(?![羅掛目])"),
    ("リベース", r"載せ直"),
    ("fast-forward", r"早送り"),
    ("ゲート", r"関所|関門"),
    ("ツール", r"道具"),
    ("コマンド", r"命令"),
    ("照合する", r"照ら[さしすせ]"),
    ("起動する", _START + r"起こ[さしすせ]"),
    ("フィールド", r"(?<!空)欄(?!外)"),
    ("サブエージェント", r"作業役"),
    ("担当者", r"持ち手"),
    ("チェック", r"柵"),
    ("ルート", r"(?<![屋垣大羽心球尾草禍性精島箱])根(?![拠本気性底幹深元源っ強絶回菜付差づ])"),
    ("プラン", _PLAN_OF + _PLAN_TAIL + "|" + _PLAN_NAMED),
    ("always", _PERSISTENT),
    ("畳む部署（per-ask か until-idle）", _EPHEMERAL),
    ("new", _CLEARED),
    ("carry", _CARRY),
    ("until-idle", _UNTIL_IDLE),
    ("依頼元", r"頼み元"),
    ("依頼先", r"頼み先"),
    ("タスク番号", r"受付番号"),
    ("受信箱", r"受付箱"),
    ("タスク（番号を添えた頼み・受付）", _OLD_ASK),
    ("結果報告", r"納品"),
    ("未解決の質問", _OLD_OPEN),
)
PATTERNS = tuple((expected, re.compile(p)) for expected, p in TERMS)
SKIPPED_LINE = re.compile(r"^\s*(>|\[\^[^\]]+\]:)")
# 「」と `` の中は見ない（人の言葉・見出しの引用と、コマンド・パス・コード）
PROTECTED = re.compile(r"「[^」\n]*」|`[^`\n]*`")
# コードブロック（``` か ~~~ で囲んだ所）の中は見ない（設定の例の文字列などを書き換えないため）
FENCE = re.compile(r"^\s*(```|~~~)")

# 網 は、通信の意味（ネットワーク）と検出の範囲の意味（「網に掛かる」はゲート・テスト）で訳が分かれるので、見つけるだけで直さない
# 和文の字（中黒「・」と長音「ー」の隣には空白を置かない）と、守る部分の閉じ
_CJK = "\u3040-\u30fa\u30fd-\u30ff\u3400-\u9fff\uff66-\uff9f"
# 直し方（活用ごとに、長い形から先に当てる）。英字の語は前後を \x01・\x02 で挟み、和文の字に接していれば空白にする
_NOUN = r"(?=[のがはをも〔][^な]|[のがはをも〔]$)"   # 連用形が名詞として使われている（「照らしの結果」）
FIXES = (
    # 起こす → 起動する（_START の除外は直さない）
    (_START + r"起こし直", "起動し直"),
    (_START + r"起こし方", "起動方法"),
    (_START + r"起こさ(?=ない|なく|なけれ|なかっ)", "起動し"),
    (_START + r"起こさず", "起動せず"),
    (_START + r"起こさ(?=[れせ])", "起動さ"),
    (_START + r"起こせれば", "起動できれば"),
    (_START + r"起こせば", "起動すれば"),
    (_START + r"起こせ(?=[るなたてま])", "起動でき"),
    (_START + r"起こそう", "起動しよう"),
    (_START + rf"起こし{_NOUN}", "起動"),
    (_START + r"起こし", "起動し"),
    (_START + r"起こす", "起動する"),
    # 照らす → 照合する
    (r"照らし合わせる", "照合する"),
    (r"照らし合わせた", "照合した"),
    (r"照らし合わせて", "照合して"),
    (r"照らし合わせ", "照合"),
    (r"照らさ(?=ない|なく|なけれ|なかっ)", "照合し"),
    (r"照らさず", "照合せず"),
    (r"照らさ(?=[れせ])", "照合さ"),
    (r"照らせれば", "照合できれば"),
    (r"照らせば", "照合すれば"),
    (r"照らせ(?=[るなたてま])", "照合でき"),
    (rf"照らし{_NOUN}", "照合"),
    (r"照らし", "照合し"),
    (r"照らす", "照合する"),
    # 載せ直す → リベースする
    (r"載せ直さ(?=ない|なく|なけれ|なかっ)", "リベースし"),
    (r"載せ直さず", "リベースせず"),
    (r"載せ直さ(?=[れせ])", "リベースさ"),
    (r"載せ直せれば", "リベースできれば"),
    (r"載せ直せ(?=[るなたてま])", "リベースでき"),
    (r"載せ直し(?=[のがはをもとにで・。）〔]|$)", "リベース"),
    (r"載せ直し", "リベースし"),
    (r"載せ直す", "リベースする"),
    (r"早送り", "\x01fast-forward\x02"),
    (r"手番", "ターン"),
    (r"試し走り", "評価実行"),
    (r"作業役", "サブエージェント"),
    (r"持ち手", "担当者"),
    (r"関所|関門", "ゲート"),
    (r"道具", "ツール"),
    (r"命令", "コマンド"),
    (r"タブ欄", "タブバー"),
    (r"(?<!空)欄(?!外)", "フィールド"),
    (r"柵", "チェック"),
    (r"頁", "ページ"),
    (r"画素", "ピクセル"),
    (r"溜め(?![るずなてたまれ込こ])", "キャッシュ"),
    (r"(?<![「`])枝(?![」`])", "ブランチ"),
    (r"(?<![屋垣大羽心球尾草禍性精島箱])根(?![拠本気性底幹深元源っ強絶回菜付差づ])", "ルート"),
    (r"(?<=書) ?(\d+(?:\.\d+)*) ?節(?![約度目句分])", "のセクション \\1\x02"),
    (r"(?<=の) (\d+(?:\.\d+)*) ?節(?![約度目句分])", "セクション \\1\x02"),
    (r"(\d+(?:\.\d+)*) ?節(?![約度目句分])", "セクション \\1\x02"),
    (r"(?<![季調関使礼文音])節(?![約度目句分])", "セクション"),
    (_TURN, "ターン"),
    # 契約の段 → プラン、ほかは名前を残して段だけ直す（Max 20x の段 → Max 20x のプラン）
    (r"契約\s*の" + _PLAN_TAIL, "プラン"),
    (rf"({_PLAN_OF})" + _PLAN_TAIL, "\\1プラン"),
    (_PLAN_NAMED, "プラン"),
    # 寿命の語は、2 語の組（席の見え方）を先に、前の語を後ろ読みに使う物（都度・引き継ぎ・毎回クリア）を永続を直す前に直す。
    # 「tmp の部署」のほかの tmp（tmp で立てる、など）は per-ask か until-idle かを文から決めるので、直さずに残す
    (r"(?:keep|常設|永続)・(?:clear|毎回空|毎回クリア)", "\x01always · new\x02"),
    (r"(?:keep|常設|永続)・(?:continue|持ち越し|引き継ぎ)", "\x01always · carry\x02"),
    (rf"(?:(?<=[{_CJK}、（]) )?(?:(?<![A-Za-z/.$_-])tmp|(?<!その)都度|エフェメラル) ?の部署", "畳む部署"),
    (r"(?:毎回空にする|毎回クリアする)(?=部署|担当)", "\x01new\x02の"),
    (_CLEARED, "\x01new\x02"),
    (_PERSISTENT, "\x01always\x02"),
    (_UNTIL_IDLE, "\x01until-idle\x02"),
    # works-dispatch の管理の前の言葉。未納品は文の形（結果報告していない・結果報告の無い）を文から決めるので、見つけるだけで直さない
    (r"頼み元", "依頼元"),
    (r"頼み先", "依頼先"),
    (r"受付番号", "タスク番号"),
    (r"受付箱", "受信箱"),
    (_OLD_ASK, "タスク "),
    (r"(?<!未)納品の要約", "結果報告"),
    (r"(?<!未)納品", "結果報告"),
    (_OLD_OPEN, "未解決の質問"),
)
FIX_PATTERNS = tuple((re.compile(p), r) for p, r in FIXES)


def _fix(text: str, main: str) -> str:
    for pattern, repl in FIX_PATTERNS:
        text = pattern.sub(repl, text)
    ascii_main = main.isascii()
    return text.replace("本流", f"\x01{main}\x02" if ascii_main else main)


def _space(text: str) -> str:
    text = re.sub(rf"(?<=[{_CJK}」`])\x01", " ", text).replace("\x01", "")
    return re.sub(rf"\x02(?=[{_CJK}「`])", " ", text).replace("\x02", "")


# 英語の区画の始まりと閉じの印（コメントの行に書く）と、区画の中で当てる日本語の字（和文の字・和文の記号・全角の字）
# 印は行の頭のコメントだけ（文の中で印の名前を引いても区画にならない）
ENGLISH_BEGIN = re.compile(r"^\s*(?:#|//|<!--)\s*terms:\s*english-begin\b")
ENGLISH_END = re.compile(r"^\s*(?:#|//|<!--)\s*terms:\s*english-end\b")
JAPANESE = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]+")
ENGLISH = "英語（英語の区画の中の日本語の語は「」か `` ` `` で囲む）"
UNCLOSED = "閉じの行（terms: english-end）"


def describe(found: str, expected: str) -> str:
    """当たった 1 件を人に見せる文。"""
    if expected == ENGLISH:
        return f"英語の区画に日本語の「{found}」がある。英語で書くか、日本語の語は「」か `` ` `` で囲む"
    if expected == UNCLOSED:
        return "英語の区画の始まり（terms: english-begin）に閉じ（terms: english-end）が無い"
    return f"「{found}」は IT の定着語でない。「{expected}」と書く"


def line_problems(line: str) -> list[tuple[str, str]]:
    """1 行の中の言い方ごとに、(当たった語, 正しい表記) を返す。"""
    if SKIPPED_LINE.match(line):
        return []
    text = PROTECTED.sub(lambda m: m.group(0)[0] + m.group(0)[-1], line)
    return [(m.group(0), expected) for expected, pattern in PATTERNS for m in pattern.finditer(text)]


def english_lines(lines: Sequence[str]) -> tuple[set[int], list[int]]:
    """英語の区画の中の行の番号（0 から）の集まりと、閉じの無い始まりの行の番号の並び。印の行は区画に入れない。
    閉じの無い始まりの後ろの行は区画に入れない（語の一覧を当てる）。"""
    inside: set[int] = set()
    unclosed: list[int] = []
    start = None
    for i, line in enumerate(lines):
        if start is None and ENGLISH_BEGIN.search(line):
            start = i
        elif start is not None and ENGLISH_END.search(line):
            inside.update(range(start + 1, i))
            start = None
        elif start is not None and ENGLISH_BEGIN.search(line):
            unclosed.append(start)
            start = i
    if start is not None:
        unclosed.append(start)
    return inside, unclosed


def text_problems(text: str | None, regions: bool = True) -> list[tuple[int, str, str]]:
    """複数行の文の中の言い方ごとに、(行の番号, 当たった語, 正しい表記) を返す。regions が偽なら英語の区画を見ない（結果報告）。"""
    lines = (text or "").splitlines()
    inside, unclosed = english_lines(lines) if regions else (set(), [])
    out, fenced = [(i + 1, "terms: english-begin", UNCLOSED) for i in unclosed], False
    for n, line in enumerate(lines, start=1):
        if n - 1 in inside:
            out += [(n, m.group(0), ENGLISH) for m in JAPANESE.finditer(PROTECTED.sub("", line))]
        elif FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            out += [(n, found, expected) for found, expected in line_problems(line)]
    return sorted(out, key=lambda x: x[0])


def fix_line(line: str, main: str = MAIN, quoted: bool = False) -> str:
    """1 行の言い方を直した行。守る部分（「」と ``）の中は quoted のときだけ直す。引用の行はそのまま返す。"""
    if SKIPPED_LINE.match(line):
        return line
    if quoted:
        out = PROTECTED.sub(lambda m: m.group(0)[0] + _fix(m.group(0)[1:-1], main) + m.group(0)[-1], line)
        return _space(_fix(out, main))
    # 守る部分を 1 つずつ \x00 で伏せて直し、伏せた所に元の字を戻す
    kept = [m.group(0) for m in PROTECTED.finditer(line)]
    parts = _fix(PROTECTED.sub("\x00", line), main).split("\x00")
    out = parts[0] + "".join(k + p for k, p in zip(kept, parts[1:]))
    return _space(out)


def fix_text(text: str, main: str = MAIN, quoted: bool = False) -> str:
    lines = text.splitlines(keepends=True)
    inside = english_lines(lines)[0]
    out, fenced = [], False
    for i, x in enumerate(lines):
        if i in inside:
            pass   # 英語の区画は直さない
        elif FENCE.match(x):
            fenced = not fenced
        elif not fenced:
            x = fix_line(x.rstrip("\n"), main, quoted) + ("\n" if x.endswith("\n") else "")
        out.append(x)
    return "".join(out)


def deliver_problems(payload: object) -> list[str]:
    """結果報告の検査に渡る JSON（payload）の要約の、言い方ごとの違反の文の並び。"""
    summary = payload.get("summary") if isinstance(payload, dict) else None
    return [f"{n} 行目: {describe(found, expected)}"
            for n, found, expected in text_problems(summary if isinstance(summary, str) else "", regions=False)]


def _deliver_main() -> int:
    """--deliver: 標準入力の JSON（結果報告の検査の入力）の要約を検査する。"""
    try:
        payload = json.load(sys.stdin)
    except ValueError as e:
        print(f"結果報告の検査の JSON を読めない（{e}）")
        return 2
    bad = deliver_problems(payload)
    if bad:
        print("\n".join(["要約に IT の定着語でない言い方がある（引くときは「」で囲む）:"] + [f"  {x}" for x in bad]))
    return 1 if bad else 0


def _parse_args(argv: Sequence[str]) -> tuple[bool, bool, str, list[str]] | None:
    """(fix, quoted, word, paths)。--main の後に語が無ければ None。"""
    fix, quoted, word = False, False, MAIN
    paths: list[str] = []
    args = iter(argv)
    for x in args:
        if x == "--fix":
            fix = True
        elif x == "--quoted":
            quoted = True
        elif x == "--main":
            given = next(args, None)
            if not given:
                return None
            word = given
        else:
            paths.append(x)
    return fix, quoted, word, paths


def _check_file(p: str, fix: bool, word: str, quoted: bool) -> tuple[bool, bool]:
    """ファイル 1 つを検査する（fix なら直してから）。(違反が有ったか, 読めたか)。"""
    path = pathlib.Path(p)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        # 無いパス・読めないファイルを飛ばして 0 で終わると、打ち損じたパスが「当たり無し」と読める
        print(f"{p}: 読めない（{e}）", file=sys.stderr)
        return False, False
    if fix:
        fixed = fix_text(text, word, quoted)
        if fixed != text:
            path.write_text(fixed, encoding="utf-8")
        text = fixed
    found_any = False
    for n, found, expected in text_problems(text):
        print(f"{p}:{n}: {describe(found, expected)}")
        found_any = True
    return found_any, True


def main(argv: list[str]) -> int:
    if argv[:1] == ["--deliver"]:
        return _deliver_main()
    parsed = _parse_args(argv)
    if parsed is None:
        print("--main の後に、本流と書いた所に入れる語を書く（例: --main main）")
        return 2
    fix, quoted, word, paths = parsed
    bad, unread = 0, 0
    for p in paths:
        found, read = _check_file(p, fix, word, quoted)
        bad = 1 if found else bad
        unread += 0 if read else 1
    return 2 if unread else bad


if __name__ == "__main__":
    # 日本語を出すので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く（読み込む側の出力は変えない）
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
