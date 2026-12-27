#!/usr/bin/env python3
"""外部投稿ゲート (PreToolUse/Bash)。

gh で GitHub へ本文を投稿するコマンド(issue/PR のコメント・本文、release notes、gist 等)を
検出すると、フック自身が読み役を走らせる:
コマンドから本文を取り出し、文脈ゼロの別プロセス(既定は claude -p の headless 実行)に
初見で読ませ、理解を妨げた「詰まり」が出たら deny の理由にその指摘を載せて止める。
「疑問」(理解はできたが答えが本文に無いもの)は止めずに申し送る——疑問ゼロの文章は
ほぼ書けず、疑問で止めるとゲートが厳しすぎて逃げ道が常態化するため。
works-dispatch の dispatch.py がほかの会話へ送る本文は、結果報告のうち持ち主に向けた問いだけを読む(DISPATCH_BODY_FLAGS の上の注記)。

検査の実行を書き手(モデル)の申告に頼らないので、「検査した印だけ押して通す」穴が
構造的に無い(自動の振る舞いはフックが実行する、の原則)。再実行のたびに新しい
読み手が直後の本文を読むため、「毎回新規の読み役」も機械が保証する(別プロセスとして新しい。同じ投稿の書き直しの
2 回目からは、前の回の指摘と差分を渡す)。

エージェントが自分で検査を外す逃げ道は無い(持ち主の判断 2026-10-16。前の COLDREAD_SKIP=1 は、本文ファイルの
書き直しを避けて未検査のまま出す口に 22 回使われた。今は書かれていても効かせず、書いた事実だけを記録する)。
読み役が起動できないときも止める。往復の上限は置かない(持ち主 2026-10-17)。同じ投稿の書き直しは、2 回目から
前の回の指摘と直した差分を読み手に渡し、解けていない指摘と直しが持ち込んだ物だけで止め、CARRY_ONLY_ROUND 回目(3)からは
前の回から残った物だけで止める(FOLLOWUP_NOTE)。2 回目からは、読み手が「解けない」と言い切った(sure)物だけで止める(UNSURE_NOTE)。
読み手が詰まりの根拠に引いた字(quotes)が本文に無い指摘は、回に関わらず止めない(MISQUOTED_NOTE)。持ち主に通させる口は置かない(持ち主 2026-10-17)。
同じ投稿が STUCK_MARK 回(3)続けて止まったら stuck.log に残す(初見指摘は読み手ごとに揺れ、
完全収束しないため。2026-09-07 の試走: 画面を広げた後でも、
3,693 字の実物の返信が 3 回とも別の詰まり 1〜2 件で止まり——4:27/7:40=58% を「計算が合わない」
と読む等——10,179 字版は 3 回中 1 回通った。揺れは画面の広さでは消えない。揺れの中身は
疑問(意味は取れたが根拠・出所が欲しい)を詰まりに格上げする癖だったので、依頼文で詰まりの線を
「その箇所で意味が取れず次の文へ読み進められない」に絞り「迷ったら疑問」と明記した——同じ返信が
4 回中 3 回通り、10,179 字版は 2/2、初稿は 1/1。止まるべき側は止まったまま: コンサル語の地の文
(なぞり 4 件)・未解決の参照「引用 (2)」・文脈ゼロの新規 issue の未定義略語 PXK/RQ-7)。

「補完」(読み手が推測で埋めた箇所)も止めずに申し送る。詰まりを数える設計では、
読み手が自信を持って誤読した本文は詰まり 0 件で通ってしまうため、埋めた中身の側を
書かせて書き手に返す。

読み手が持つ文脈は投稿先で変える。PR/issue のスレッドへ付く返信・編集は、題・番号・
file と行・元の指摘・これまでの返信が同じ画面に見えている状態で読まれるので、フックが
gh でその「画面」を取り、読み手に既知として渡す。新しい PR・issue も、GitHub が本文の周りに出すもの
(題・リポジトリ・ブランチ・変更ファイル・本文が指す #番号 の題)を渡す(release・gist・discussion の新規作成は
文脈ゼロのまま)。画面を渡さずに読ませると、@相手の名前・PR 番号・相手が付けた印・
相手自身の語まで詰まりに出て、書き手がそれを直すと宛先本人に本人の名前と自分の指摘の
意味を説明する返信になる(2026-09-06 に PR 1583 で実測: 1 本の返信が 39 回止まり、
1,021 字 → 2,555 字に膨れて逃げ道で出た。短く戻した版も止まった)。
画面に有るものを本文で説明している箇所は「冗長」として止めずに申し送る。

画面が既知にするのは「何を指しているか」であって「どう書くか」ではない。相手の言い回し・
業界外の横文字・比喩を本文が自分の地の文として使えば、画面に同じ語が有っても詰まり(相手の語を
指して答えるのは既知)。画面をスレッドの語彙の辞書にすると、スレッドの癖のある書き方に読み手が
引っ張られ、本文がその癖を写す向きに働く。写した箇所は「なぞり」として詰まりと同じく止める(直し方は
説明を足すことではなく、自分の言葉に置き換える)。詰まりの条件文に「相手の語で書けば詰まり」と埋めた
形は実物の読み手に 1 件も拾われなかったが、独立のフィールドとして問うと 3 語とも拾い、引用して指す返信は
拾わなかった(2026-09-07 に北極星・ニアバイ・クロージングで実測)。

読み手に渡す画面は、参加者が実際に見ているものまで広げる: 題・番号・状態(open/merged/draft)・
本文の全文・変更ファイルの一覧・これまでの返信(答える相手の直前のものは切らない)・本文と
スレッドが参照する #番号 の題。2026-09-07 に PR 1429 で実測: 文脈ゼロの読み手(0.9.0 導入前に
開始し 0.8.0 のまま走っていたセッション)が「#1231 #1581 #1283 が何か」「9/2 の提案とは」
「相手の『ご依頼』とは」を詰まりに出し、6 回の deny で 5,455 字 → 10,179 字(用語集 19 語が
全体の 25%)に膨れて逃げ道で出た。詰まりは全件、スレッドを見ていれば出ないものだった。旧上限
(本文 800 字・1 コメント 1,500 字)では画面モードでも同じ——1429 の本文 10,150 字の 8%、相手の
返信 4,698 字の 32% しか見せていなかった。

連続 deny は書き手(session)と投稿先の組で数える。log は profile で共有なので、並行セッションの deny が
自分の連続数を増やし、他所の skip が自分の案内を消す(同じ 2026-09-07 に実測: 7 回目の deny で
案内が消えたのは、その 2 分前に別セッションが skip したため)。log の各行に session・版・投稿先を
残すので、どの版のどのセッションがどこへ出したかを後から grep で引ける(今回は版の推定に列の
形を数える必要があった)。cache に自分より新しい版が在れば検査の結果にその旨を 1 行添える——
`${CLAUDE_PLUGIN_ROOT}` はセッション開始時に固定され、長く開いたセッションは更新後も古い版で
検査し続ける(上の 1429 がそれ。16 時間 0.8.0 のままだった)。

読み手は利用者の CLAUDE.md を読まない(--setting-sources を空にして起動する)。読ませると
「初見が読んでもわかるように書く」等の書き手向けの規則を読み手が自分の指示として持ち、
識別子を全部詰まりに出す側へ寄る(2026-09-06 に実測: 素の起動では利用者の CLAUDE.md の
見出しをそのまま引用した。空にすると NONE)。

記録は $CLAUDE_CONFIG_DIR/coldread-gate/ に置く。投稿の検査の記録は次の 4 本と置き場 1 つ(ほかに、読み手の使った量の
reader-usage.jsonl〔READER_LOG。中身は gates/README.md〕・期限の注記を出した日の expiry-told.json〔EXPIRY_TOLD〕・
ローカルの文書の初見読みの docs.log と docs/〔DOC_LOG・DOC_DIR〕を置く):
  denies.log  allow / deny の別(deny はタブ区切りで種別も。maxlen・parse-fail・
              blocked・reader-down・reader-auth・reader-shape・finding)。finding と allow には本文の長さと読み方
              (screen=スレッドの画面を渡した / new=新しい PR・issue の画面を渡した / cold=文脈ゼロ)も付く——連続 deny の間に本文が
              どれだけ膨れたかを示すため。blocked には止めた理由(why=)が付く。各行の末尾に sid=(session id の先頭 8 字)
              v=(このゲートの版) to=(投稿先。種別:repo:番号、新規作成はサブコマンド)、本文を読んだ deny には
              fp=(本文の指紋。本文を写さずに、同じ投稿の書き直しかを比べる)
  skip.log    効かせなかった逃げ道(refused)と、読み役の中で発火した呼び出しのコマンド先頭
  misses.log  本文旗の綴りが在るのに候補も blocked も空だった単純コマンドの、旗の綴りと先頭の語
              =ゲートから漏れた疑い。「投稿でなかった」と区別が付かないと押し出しの量を測れないので分けて残す
  stuck.log   STUCK_MARK 回続けて止まった投稿の、会話・版・宛先の種類・止めた回数と理由の並び・本文の長さの並び
              (本文は写さない)。ゲートか書き方のどちらかがおかしい合図なので、後で直す材料にする
  rounds/     書き直しの前の回の本文と指摘(書き手と投稿先の組ごとに 1 つ。通ったら消す。FOLLOWUP_NOTE)

環境変数:
  COLDREAD_READER_CMD        読み役コマンドの差し替え(POSIX sh 文字列として sh -c 実行。stdin に依頼文+本文)。テスト用
  COLDREAD_GH_CMD            画面(投稿先のスレッド)を取る gh の差し替え(POSIX sh 文字列として
                             sh -c 実行。$1 以降に gh の引数列)。テスト用
  COLDREAD_MODEL             既定 sonnet
  COLDREAD_EFFORT            既定 medium
  (ローカルの文書の読み手の環境変数 COLDREAD_DOC_* は、下の「ローカルの文書」のセクションの冒頭)
  COLDREAD_MAX_LEN           これを超えるコマンドは解析せず deny。既定 100000
  COLDREAD_IN_READER=1       読み役の中であることの印(自動で付く)。入れ子の再発火を防ぐ
  WORKS_DISPATCH_CONFIG      会話がモデルを読み替えているとき、読み手を走らせるほかのアカウントの一覧(既定
                             ~/.config/works-dispatch/dispatch.toml。読むだけ。reader_envs)
  COLDREAD_KEYCHAIN_SERVICE  macOS Keychain の OAuth トークンのサービス名(未指定なら
                             CLAUDE_CONFIG_DIR の末尾から推定: ~/.claude-p1 → claude-code-oauth-p1)

中身は役目ごとに隣の coldread_*.py に分けてある(このファイルは入口で、フックと手で打つコマンドが起動する)。並びは読む向きの順で、
後ろの物は前の物だけを読む(循環しない。向きは gates/tach.toml に書き、CI の Tach が見る):
  coldread_lib          OS のファイルと git の扱い(ロック・原子的な書き込み・控えと記録の読み書き・git の呼び方)
  coldread_common       記録と状態の置き場・上限と時間切れの値・失敗の知らせ
  coldread_lex          シェルの字を読む下回り(本文を運ぶ旗と予約語と区切りの表・盾の印の形・ヒアドキュメントの区切りの語・括弧と case と # の読み)
  coldread_subst        $( )・` `・${ } の置換の範囲と、展開される置換・変数が在るかの見分け
  coldread_shield       ヒアドキュメントの盾(本文を印に替える)と $'…' の書き直し
  coldread_normalize    行継続と注釈の除去と、盾と合わせた前処理の口(prepare)
  coldread_shell        トークン化と単純コマンドへの区切り
  coldread_dispatch     works-dispatch の結果報告の読み(持ち主への問いの取り出し・送った本文の鍵)
  coldread_heads        コマンドの頭の見分けと gh・works-dispatch の呼び出しの見つけ方
  coldread_values       本文の旗の値の読み(積む口 BodySink・gh api の JSON と graphql の本文)
  coldread_ghargs       gh の引数列の表と読み(旗の表・サブコマンド・案内の旗・gist と agent-task の位置引数・api の宛先)
  coldread_classify     投稿の判定の口(gh の投稿か・本文を運ぶ旗。投稿の判定の正本)
  coldread_ghview       画面の材料として gh から取る JSON の形(issue・PR・コメント・リポジトリ)
  coldread_screen       投稿先の画面
  coldread_bodyenv      本文ファイルと変数を静的に解く下回り(コマンドの表・パスの写し・本文ファイルの読み)
  coldread_bodywriters  本文ファイルを同じコマンドの中で書く物の見分け(BodyFiles の mixin)
  coldread_bodyfiles    gh が読む本文ファイルと変数の静的な解き(BodyFiles)
  coldread_body         本文の取り出し(コマンドの解析 analyze と、置換の中の読み)
  coldread_log          記録の書き方・続けて止まった回数・入っている版と期限の知らせ
  coldread_findings     読み手の指摘(種類の表・答えの JSON Schema・Finding と Findings への読み・止めない側に下げる口)
  coldread_verdict      読み手への依頼文(初見で読む観点の正本 COLD_PROMPT)・前の回の引き継ぎ・allow と deny
  coldread_result       読み手の claude が返す JSON の読み(答えと使用量)
  coldread_reader       読み手(claude -p)の起動
  coldread_doc_state    ローカルの文書の初見読みの状態の置き場と帳面・読みの時間と数の上限・指摘の全文の書き出し
  coldread_doc_rows     帳面の行と控えの JSON の形(書いた印・Bash の窓・走る前の控え・書く前の版)
  coldread_doc_writes   書いた文書の見分け(Bash のコマンドの字と、書くツールの入力)
  coldread_doc_base     書く前の版の控えと取り出し
  coldread_doc_excerpt  書き換えた所を含むセクションの抜き出し
  coldread_doc_pick     待ちの一覧の文書のうち、読む物の選び
  coldread_doc_queue    書いた役ごとの待ちの一覧の取り方(読みかけ)
  coldread_doc_read     文書 1 本の読み(依頼文・読み手の起動・指摘の文の形・手で読ませるコマンド)
  coldread_doc_record   書いた文書の記録(docs-record)
  coldread_doc_told     前に返した詰まりを、引いた文が変わらない間は返し直さない見分け
  coldread_docs         書いた役の終わりの読みと知らせ(docs-check)
  coldread_postnotes    投稿のゲートが書き手に返す文(止めた理由の見出しと直し方・持ち主への案内)と、もう効かない逃げ道の印
  coldread_postround    投稿のゲートの書き直しの回の記録(本文の指紋)と、読み手に読ませる本文の選び
  coldread_post         投稿のゲートの本体(main)
  coldread_branchmarks  main に入れる前のゲートの判定の控えと問い直し(メインブランチの版との比べ・前の回の詰まり)
  coldread_branchdocs   main に入れる前のゲートの、ブランチが書いた文書とその版(分かれ目・--land との環境変数の約束)
  coldread_branch       main に入れる前のゲート(branch-check)
"""
from __future__ import annotations

import io
import os
import sys
import types

# Windows では stdio が locale 既定の code page になり(GitHub Actions windows-latest で
# cp1252 を実測。日本語 Windows なら cp932)、日本語の deny メッセージが UnicodeEncodeError で
# 落ちてフック自体が素通りになるため、UTF-8 に固定する(hook の入出力は UTF-8 の JSON)。
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# 部品(coldread_*.py)は隣に、認証の段(claude_auth。複数のプラグインに写しで在り、同一性は tests/run.sh のチェックが見る)は隣の vendor/ に在る。
# **`sys.path[0]` に頼らない**——検査は importlib でパスから読み込むので、自分の在り処から明示で足す。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 部品は、この入口を読み込むたびに読み直す。1 つのプロセスで入口を 2 度読む(試験が別の置き場の写しを読むなど)と、前に読んだ
# 部品(別の置き場の物や、値を差し替えた物)を使い回してしまうため。1 本のファイルだった頃と同じく、読み込みごとに別の中身にする。
_PART_NAMES = ("coldread_lib", "coldread_common", "coldread_lex", "coldread_subst", "coldread_shield", "coldread_normalize",
               "coldread_shell", "coldread_dispatch", "coldread_heads", "coldread_values", "coldread_ghargs",
               "coldread_classify", "coldread_ghview", "coldread_screen", "coldread_bodyenv", "coldread_bodywriters", "coldread_bodyfiles",
               "coldread_body", "coldread_log", "coldread_findings", "coldread_verdict", "coldread_result", "coldread_reader",
               "coldread_doc_state", "coldread_doc_rows", "coldread_doc_writes", "coldread_doc_base", "coldread_doc_excerpt", "coldread_doc_pick",
               "coldread_doc_queue", "coldread_doc_read", "coldread_doc_record", "coldread_doc_told", "coldread_docs", "coldread_postnotes",
               "coldread_postround", "coldread_post", "coldread_branchmarks", "coldread_branchdocs", "coldread_branch")
for _name in _PART_NAMES:
    sys.modules.pop(_name, None)
del _name

import coldread_lib  # noqa: E402
import coldread_common  # noqa: E402
import coldread_lex  # noqa: E402
import coldread_subst  # noqa: E402
import coldread_shield  # noqa: E402
import coldread_normalize  # noqa: E402
import coldread_shell  # noqa: E402
import coldread_dispatch  # noqa: E402
import coldread_heads  # noqa: E402
import coldread_values  # noqa: E402
import coldread_ghargs  # noqa: E402
import coldread_classify  # noqa: E402
import coldread_ghview  # noqa: E402
import coldread_screen  # noqa: E402
import coldread_bodyenv  # noqa: E402
import coldread_bodywriters  # noqa: E402
import coldread_bodyfiles  # noqa: E402
import coldread_body  # noqa: E402
import coldread_log  # noqa: E402
import coldread_findings  # noqa: E402
import coldread_verdict  # noqa: E402
import coldread_result  # noqa: E402
import coldread_reader  # noqa: E402
import coldread_doc_state  # noqa: E402
import coldread_doc_rows  # noqa: E402
import coldread_doc_writes  # noqa: E402
import coldread_doc_base  # noqa: E402
import coldread_doc_excerpt  # noqa: E402
import coldread_doc_pick  # noqa: E402
import coldread_doc_queue  # noqa: E402
import coldread_doc_read  # noqa: E402
import coldread_doc_record  # noqa: E402
import coldread_doc_told  # noqa: E402
import coldread_docs  # noqa: E402
import coldread_postnotes  # noqa: E402
import coldread_postround  # noqa: E402
import coldread_post  # noqa: E402
import coldread_branchmarks  # noqa: E402
import coldread_branchdocs  # noqa: E402
import coldread_branch  # noqa: E402

_PARTS = (coldread_lib, coldread_common, coldread_lex, coldread_subst, coldread_shield, coldread_normalize, coldread_shell,
          coldread_dispatch, coldread_heads, coldread_values, coldread_ghargs, coldread_classify, coldread_ghview, coldread_screen,
          coldread_bodyenv, coldread_bodywriters, coldread_bodyfiles, coldread_body, coldread_log, coldread_findings, coldread_verdict,
          coldread_result, coldread_reader, coldread_doc_state, coldread_doc_rows, coldread_doc_writes, coldread_doc_base,
          coldread_doc_excerpt, coldread_doc_pick, coldread_doc_queue, coldread_doc_read, coldread_doc_record, coldread_doc_told,
          coldread_docs, coldread_postnotes, coldread_postround, coldread_post, coldread_branchmarks, coldread_branchdocs, coldread_branch)

# 1 本のファイルだった頃の名前を、この入口からも全部引けるようにする。隣のフック(gate_shell.load_coldread)と試験は、
# この入口を読み込んで cr.log_line・g.KINDS のように名前で引く。
for _part in _PARTS:
    for _key, _value in vars(_part).items():
        if not _key.startswith("__"):
            globals().setdefault(_key, _value)
del _part, _key, _value

from coldread_common import READER_NOTICES, _lost  # noqa: E402
from coldread_log import _expiry_lines  # noqa: E402
from coldread_findings import finding_lines  # noqa: E402
from coldread_verdict import COLD_PROMPT, section  # noqa: E402
from coldread_reader import mark_source  # noqa: E402
from coldread_doc_state import docs_off  # noqa: E402
from coldread_doc_read import _down_reason, doc_feedback, read_doc, skill_premise  # noqa: E402
from coldread_doc_record import docs_record  # noqa: E402
from coldread_docs import docs_check, docs_session_end  # noqa: E402
from coldread_post import main  # noqa: E402
from coldread_branch import branch_check  # noqa: E402
from hook_input import read_hook_input  # noqa: E402

_ABSENT = object()


class _Entry(types.ModuleType):
    """入口の名前を差し替える(試験の g.X = … や mock.patch.object(g, "X"))と、同じ物を持つ部品の名前も替える。
    1 本のファイルだった頃は名前の置き場が 1 つで、差し替えがどの関数にも効いた。分けた後も同じ効き方にする。"""

    def __setattr__(self, name: str, value: object) -> None:
        old = vars(self).get(name, _ABSENT)
        super().__setattr__(name, value)
        if old is not _ABSENT:
            for part in _PARTS:
                if vars(part).get(name, _ABSENT) is old:
                    setattr(part, name, value)

    def __delattr__(self, name: str) -> None:
        old = vars(self).get(name, _ABSENT)
        super().__delattr__(name)
        if old is not _ABSENT:
            for part in _PARTS:
                if vars(part).get(name, _ABSENT) is old:
                    delattr(part, name)


def _this_module() -> types.ModuleType | None:
    """この入口のモジュールの物を探す。__main__ と import で読んだときは sys.modules に在る。importlib の
    module_from_spec で読んだとき(試験・gate_shell)は sys.modules に入らないので、読み込みの途中の呼び出し元(exec_module)の
    ローカルから、名前の置き場がこの globals() である物を探す。見つからなければ None(差し替えは入口の名前にだけ効く)。"""
    mod = sys.modules.get(__name__)
    if mod is not None and vars(mod) is globals():
        return mod
    frame: types.FrameType | None = sys._getframe(1)
    while frame is not None:
        for value in list(frame.f_locals.values()):
            if isinstance(value, types.ModuleType) and vars(value) is globals():
                return value
        frame = frame.f_back
    return None


_self = _this_module()
if _self is not None:
    _self.__class__ = _Entry
del _self


def read_now(path: str) -> int:
    """手で 1 本を読ませる(記録もハッシュも見ない)。指摘を出し、詰まりが在れば 1 で終わる。"""
    mark_source()
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        found = read_doc(text, premise=skill_premise(path))
    except Exception as exc:
        print("\n".join(["読めなかった: %s" % _down_reason(exc), *_expiry_lines(), *sorted(READER_NOTICES)]))
        return 1
    body = doc_feedback(path, found)
    print(body or "CLEAN(詰まりも補完も無い)" + ("\n" + section("残った疑問:", finding_lines(found, "question"))
                                                 if found.question else ""))
    for note in _expiry_lines():
        print(note)
    return 1 if found.stuck else 0


def hook_main(mode: str) -> None:
    """ローカルの文書の口。フックの入力は JSON の stdin。失敗しても書き手の作業を止めない(ローカルの文書は書いた後でも直せる)。"""
    if docs_off() or os.environ.get("COLDREAD_IN_READER") == "1":
        return
    try:
        hook = read_hook_input()
    except Exception as exc:
        # 書いた後の口なので止める物が無い(書き込みは済んでいる)。黙らずに、読めなかったことを出す(決まり 4)
        _lost("フックの入力(JSON)を読めない(%s の口。この回の文書は記録・読みをしない)" % mode, exc)
        return
    if mode == "docs-record":
        docs_record(hook)
    elif mode == "docs-session-end":
        docs_session_end(hook)
    else:
        docs_check(hook, background=mode == "docs-check-async")


if __name__ == "__main__":
    MODE = sys.argv[1] if len(sys.argv) > 1 else ""
    coldread_common.MODE = MODE   # 読み役の記録が口ごとに数える(coldread_reader の run_reader)
    if MODE in ("docs-record", "docs-check", "docs-check-async", "docs-session-end"):
        hook_main(MODE)
    elif MODE == "branch-check":
        sys.exit(branch_check(sys.argv[2:]))
    elif MODE == "read" and len(sys.argv) == 3:
        sys.exit(read_now(sys.argv[2]))
    elif MODE == "prompt":
        # 初見で読む観点の正本はこの 1 か所(COLD_PROMPT)。手で読み手を立てるときも、これを依頼文にする。
        # バイトで出す(Windows の文字の出力は改行を \r\n に替え、正本と同じバイトにならない)
        sys.stdout.flush()
        sys.stdout.buffer.write(COLD_PROMPT.encode("utf-8"))
    elif MODE:
        sys.exit("使い方: coldread-gate.py [docs-record | docs-check | docs-check-async | branch-check [--base <ref>] [--fixer <Python のファイル>] | read <パス> | prompt](引数なしは投稿のゲート)")
    else:
        main()
