"""リポジトリのツールのケースの台本を起動する表: 会社の形の役「配布」と「CI の見張り」のツールと、部署が main の CI を待つツール。

claude・herdr・gh・git は、台本の中の偽物の runner が答える。本物のアカウント・GitHub・受信箱には触らない。
"""
import pathlib

import pytest
from case_scripts import Row, check, rows

SPREAD = [
    *rows("tests/spread-plugins-case.py",
          ("spread-plugins: 手の空いた部署と窓口の会話にだけ打ち、ターンの途中・打ちかけの会話とローカルの除外は飛ばす（薄字の候補は打ちかけと見ない）。自分の marketplace の物だけ更新",
           "only-company-talks", "ONLY_COMPANY_TALKS_OK"),
          ("spread-plugins: 設定の accounts と skip に形の違う物が混ざれば、黙って飛ばさずに止める", "bad-config", "BAD_CONFIG_OK"),
          ("spread-plugins: 入口を起動すると本体が回り、本体の終了の値で終わる", "entry", "ENTRY_OK"),
          ("spread-plugins: 1 つでも失敗したら 0 以外で終わる（works-dispatch が AI の部署に回す）。marketplace の更新は落ちたら 1 回だけ打ち直し、なお落ちても入った版がメインブランチとそろえば数えない。プラグインの更新が落ちたアカウントは 1 回だけ配り直す",
           "failure-is-nonzero", "FAILURE_IS_NONZERO_OK"),
          ("spread-plugins: ローカルの設定の accounts（部署を起動しないアカウント）にも配り、同じ設定のフォルダは 1 回だけ",
           "local-accounts", "LOCAL_ACCOUNTS_OK"),
          ("spread-plugins: 更新が 0 で終わっても入った写しに plugin.json が無いか版がメインブランチ（全アカウントに配った後に読む）と違えば、ずれたアカウントだけ 1 回配り直してなお違うときに失敗に数え、失敗の行を出力の終わりに並べ直す",
           "broken-copy", "BROKEN_COPY_OK"),
          ("spread-plugins: marketplace の clone の作業ツリーから消えたファイルを、プラグインの更新の前に戻す。clone の置き場が無いとき（別の会話が取り直している間）は失敗に数えずに進む",
           "mend-clone", "MEND_CLONE_OK"),
          ("spread-plugins: claude plugin list --json と herdr pane list の実物から採った見本で、使うフィールドが読めて配れる",
           "real-shapes", "REAL_SHAPES_OK"),
          ("spread-plugins: marketplace の clone に載っているのに入っていないプラグインは install で入れ、写しと版も照合する（ローカルの設定の no_install は入れない。marketplace から外した物は update しない。入っている物を読めなければ入れない。一覧の形が違えば失敗に数える）",
           "install-missing", "INSTALL_MISSING_OK"),
          ("spread-plugins: 外のツールの形が変わったら（id が無い・この marketplace の物が 0 件・claude の窓が 0 件・知らない状態）、配ったと出さずに失敗に数える",
           "shape-changed", "SHAPE_CHANGED_OK"),
          ("spread-plugins: 配った後に、前の版の印から 1 時間を超え、生きている会話のいま読む版でもプロセスが場所を持つ版でもない古い版だけを消す（終わった会話・pid の使い回し・新しい版へ移った会話の印は使用中と見ない。空打ちは消さない。印を読めない版の在るプラグインは消さない。/proc の無い OS では消さずに 1 行出す）",
           "prune-unused", "PRUNE_UNUSED_OK")),
]
CI = [
    *rows("tests/ci-watch-case.py",
          ("ci-watch: main の最新の決着した run（取り消しを除く）が赤なら知らせ、最後の緑から赤までの commit の範囲を添える。読む数の外の緑・取り消しに埋もれた赤も引き、ファイルの無い workflow は見ない。落ちた job がどれも step 0 の取り消しなら範囲の代わりにそう書く",
           "red-range", "RED_RANGE_OK"),
          ("ci-watch: 知らせた件は、このツールから回したタスクが開いているうちは知らせ直さず、新しい件だけを知らせる。開いたタスクを回してから 1 日を過ぎたら、そのタスク番号を添えて知らせ直す",
           "told-while-open", "TOLD_WHILE_OPEN_OK"),
          ("ci-watch: 黙らせるのは同じ件を載せたタスクだけで、「赤が多い」の持ち主の答え待ちや、ほかの赤のタスクが開いていても、main の赤を知らせる",
           "by-cause", "BY_CAUSE_OK"),
          ("ci-watch: 赤が続く間に落ちた試験の名前が増えたら、タスクが開いていても増えた名前を添えて知らせ、同じ顔ぶれとログを読めない回は黙る",
           "grown", "GROWN_OK"),
          ("ci-watch: 依頼元がほかの会社の会話で、結果報告がその会社の受信箱にだけ在るタスクも、ログの行が指す受信箱まで足し合わせて閉じたとみる",
           "cross", "CROSS_OK"),
          ("ci-watch: タスクが閉じた後は、閉じた後に決着した赤だけ知らせ直し（戻しの run を待つ）、緑に戻った件は忘れる。タスクが直しをほかの部署へ回して閉じたら、回したタスクが開いている間は黙る",
           "reopen-after-close", "REOPEN_AFTER_CLOSE_OK"),
          ("ci-watch: 1 度も回っていない workflow・止められた workflow・間隔と 1 日より古い定期の run（push の run に埋もれても別に引く）を知らせる",
           "age", "AGE_OK"),
          ("ci-watch: gh が落ちたら黙らずに知らせ、読めない入力は 2 で止める", "unreadable", "UNREADABLE_OK"),
          ("ci-watch: GitHub の利用制限で断られた回はタスクにせず黙って時刻を覚え、1 日を過ぎても続けば知らせ、読めた回に時刻を消す",
           "limited", "LIMITED_OK"),
          ("ci-watch: gh が通信の失敗（proxy への接続の時間切れなど）で GitHub に届かなかった回もタスクにせず黙って時刻を覚え、1 日を過ぎても続けば知らせる。HTTP 502 のような届いた上での失敗は知らせる",
           "unreachable", "UNREACHABLE_OK"),
          ("ci-watch: 赤の run より後の main の commit がその run の番号を書いていれば、ほかの機械の clone から直した赤も直し済みとみて黙る（桁の違う番号・読めない git log・より新しい赤の run では知らせる）",
           "fixed-by-commit", "FIXED_BY_COMMIT_OK"),
          ("ci-watch: 直近 7 日に main で赤が始まった回（続いた赤は 1 回）が 2 回より多ければ、ADR 0077 の見直す条件として知らせる（7 日より前・ランナーを割り当てられなかった赤は数えず、読む数が 7 日を覆わなければ引き直す）",
           "often", "OFTEN_OK"),
          ("ci-watch: works-dispatch がタスクに付ける題の形が、ツールが自分のタスクを見分ける形のまま", "title", "TITLE_OK")),
    *rows("tests/ci-wait-case.py",
          ("ci-wait: 自分の commit を含まない run と取り消された run を飛ばし、最初に決着した run が緑になるまで待って 0 で終わる", "green", "GREEN_OK"),
          ("ci-wait: 最初に決着した run が赤なら 1 で終わり、落ちた試験を、1 つ前の決着した run でも落ちていた物と新しい物に分けて出す", "red", "RED_OK"),
          ("ci-wait: 最初に決着した run が赤でも、最新の決着した run が緑なら 0 で終わり、赤だった run と間の commit の範囲を添える",
           "healed", "HEALED_OK"),
          ("ci-wait: ランナーを割り当てられなかった run は決着に数えず後の run を待ち、後の run が無ければ回し直して待つ", "unstarted", "UNSTARTED_OK"),
          ("ci-wait: 1 つ前の決着した run が緑で間の push が自分の 1 つだけの赤は、回し直しか後の run でも落ちれば 10、緑なら 0、間にほかの push が在れば 1 で終わる",
           "blamed", "BLAMED_OK"),
          ("ci-wait: main に入っていない commit と引数の誤りは 2、上限を過ぎた・GitHub を読めないは 3 で終わり、利用制限と通信の失敗は読み直す",
           "giveup", "GIVEUP_OK")),
]


@pytest.mark.parametrize("row", SPREAD)
def test_spread_plugins(row: Row) -> None:
    check(row)


@pytest.mark.parametrize("row", CI)
def test_ci_tools_leave_nothing_behind(row: Row, tmp_path: pathlib.Path) -> None:
    """一時の場所の残り: ci-watch の場合を回し終えた TMPDIR に、試験が一時の場所を残さない

    台本が mkdtemp で作った場所を消さずにいたとき、一時の置き場に 5 日で ci-watch-* が 1,500 余り残った（タスク 24f62a）"""
    check(row, TMPDIR=str(tmp_path))
    assert list(tmp_path.iterdir()) == []
