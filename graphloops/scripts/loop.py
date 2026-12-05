#!/usr/bin/env python3
"""graphloops の入口。中身は engine/（実行基盤。ループの中身を知らない）にある。

使い方（回す側が呼ぶ順）:
    loop.py init   --loop research-loop --request @依頼.md [--document 文書] [--input k=v ...] [--thickness 標準]
                   [--decider <graph の thickness.deciders の値>] [--unattended] [--stop-after-round N] [--dir <置き場>] [--validator <path>]
                   [--unfenced-delegates <理由>]   # 任せ先を sandbox で縛らない（人が明示したときだけ）
    loop.py run    [--dir] [--foreground]               # 回し手が engine の起動できるノードを回し続け、止まる所でだけ戻る（前景で打つ。下の終了コード）
    loop.py resume --reason <理由> (--stop-after-round N | --no-stop-after-round)   # init --stop-after-round で止めた run を次の周へ進める
    loop.py next   [--dir] [--accept-tree-change 理由]   # 走らせてよいノードをプロンプトごと JSON で返す（何度呼んでもよい。P1 後の作業ツリー突合を自分の変更として通すときは理由を添える）
    loop.py launch [--node <ノード>] [--dir]                # launch を持つノード（役・任せ先・走らせるだけの engine_run）を engine が起動し、返答を置き場へ書いて受け付けまで済ませる（役が終わるまで戻らない——会話からは打たずに run に任せる。端末・CI なら直に打ってよい。任せ先は sandbox の中）
    loop.py done   --node <ノード[鍵]> (--output <返答.json> | --stdin | 置き場 out_path) [--agent-id <id>] [--accept-tree-change 理由]
    loop.py skip   --node <ノード> --reason <理由> [--every-round]   # optional のノードを省く（報告に「省略」と載る。engine が走らせる CI のノードも人の指示で省ける——理由は記録に残り、収束の前に人に聞かれる。--every-round は run の間ずっと）
    loop.py answer --text <答え> [--note <本文>] [--detail <json>] [--by human|driver]  # 人に聞くターンのとき（本文は次の周の再審に渡る。--detail は rules が受ける構造の値。--by は打ち手の申告で trace に残る）
    loop.py stop   --reason <理由>                       # 走っている run を人がその時点で止める（理由は記録に残り、graph が宣言する後始末のノード——報告——だけが走る）
    loop.py children [--dir] [--stop --reason <理由> [--include-running]]   # 盤面の印から、この run が起動した子の残りを一覧する（信号なし）・止める
                                                     # （既定で止めるのは launch が居なくなった後の止め残しだけ。走っている試行と受け付けの前の instance は --include-running のときだけ）
    loop.py thicken --to <段> --reason <理由>           # 段の昇格（降格は不可。段名は graph の thickness.tiers）
    loop.py add    --file <items.json> --reason <理由>   # ループの外で得たものを記録へ（rules の add が受ける）
    loop.py patch  --path <[record.]記録のフィールド | state.<盤面のフィールド> | out.<ノード>.<フィールド>> (--file <json> | --delete) --reason   # 記録（既定）か盤面かノードの最新の出力の手当て——書くか消す（痕跡が残る最終手段）
    loop.py status [--dir] / loop.py record [--dir] / loop.py finalize [--dir]
    loop.py intake (--what <1 行> [--dir] | --export <file> [--all] [--with-stderr] | --send | --seen | --set-url <URL>) [--data-dir]
                                                     # 踏んだ問題を利用者の環境に残す手の口（非 0 の終わりは engine が自動で残す）

置き場（--dir 省略時）: `$(git rev-parse --git-dir)/graphloops/<loop>/<run-id>/`。作業ツリーの外
（`git status --porcelain` に映らない）で、リポジトリごとに残る。`current` がいちばん新しい run を指す。

終了コード: 0 = 受け付けた / 1 = 受け付けない（返答が型に合わない・ノードが待ち状態でない等。直して
呼び直す） / 2 = 盤面・グラフ・引数が読めない。run だけは止まった種類も返す（値の表の正本は engine/runner.py の CODES）:
0 = 終わった / 10 = 人の答え待ち / 11 = 指定の周で止めた / 12 = 進めない / 13 = 会話に返すノードがある（回し役なしの run では engine の
不具合） / 14 = 人が確かめる事がある /
20 = まだ回っている（見守りの上限。回し手と子は止めない）

盤面を書くコマンドは、盤面の置き場の錠（engine/filelock.py）の下で走る——回し手と会話と人が同じ盤面を同時に書いても、
読み直し→比べる→書くが割り込まれない
"""
import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

from engine import commands as c  # noqa: E402
from engine import children, filelock, intake, resume, runner, util  # noqa: E402
from engine.role_run import StopSignal, install_stop_handlers  # noqa: E402
from engine.util import BoardConflict, Reject, die  # noqa: E402


# 盤面を読んでから書くまでを丸ごと盤面の錠の下で走らせるコマンド（短い。next は機械のノードも走らせるので長くなりうるが、その間は
# 他の書き手が待つ——時間では諦めない）。launch は役の終わりまで戻らないので丸ごとは持たず、書く所だけで取る（BOARD_SHARERS）
BOARD_WRITERS = ("next", "done", "skip", "answer", "thicken", "add", "patch", "finalize", "resume")
BOARD_SHARERS = ("launch", "relaunch", "stop")


def build_parser():
    """loop.py のコマンドと引数の組み立て（読むだけで何も打たない）"""
    # prog を sys.argv[0] から明示する: 既定は __main__ の名前から引くので、同じプロセスで呼ぶ口（テストの土台）では
    # 「python -m pytest」になり、2 つの口の使い方の文がずれた（Python 3.14 の argparse）
    p = argparse.ArgumentParser(prog=pathlib.Path(sys.argv[0]).name, description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init")
    s.add_argument("--loop", default="research-loop")
    s.add_argument("--graph")
    s.add_argument("--request", required=True, help="依頼文（@file で読む）")
    s.add_argument("--document", help="対象の文書")
    s.add_argument("--input", action="append", help="ループ固有の入力 k=v（何度でも）")
    s.add_argument("--thickness", help="段（graph の thickness.tiers のキーのどれか。thickness.labels の表示の語でも受ける）")
    s.add_argument("--decider", help="段を誰が決めたか（graph の thickness.deciders の default か downgrade の値。表示の語でも受ける）")
    s.add_argument("--unattended", action="store_true")
    s.add_argument("--stop-after-round", type=int, help="この周の締め（記録・収束の判定）の後で、次の周を開かずに止める（1 以上）")
    s.add_argument("--dir")
    s.add_argument("--validator")
    s.add_argument("--lang")
    s.add_argument("--engine-runners", action="store_true",
                   help="回す側のノード（修正・修正案・手直し・基準点・前提・目的・報告・局所レビューなど、任せ先を持たないノード）も engine が claude -p で"
                        "起動する（既定なので付けなくても同じ。盤面に旗で選んだと残るだけ。loop.py run が止まる所でだけ戻る）")
    s.add_argument("--unfenced-delegates", metavar="REASON",
                   help="任せ先（delegate）を sandbox で縛らずに起動する（engine が sandbox の外で起動する。人が run ごとに明示したときだけ。"
                        "理由は盤面に残る）")
    s.set_defaults(fn=c.cmd_init)

    for name, fn in (("next", c.cmd_next), ("status", c.cmd_status), ("record", c.cmd_record), ("finalize", c.cmd_finalize)):
        s = sub.add_parser(name)
        s.add_argument("--dir")
        s.set_defaults(fn=fn)
    sub.choices["next"].add_argument("--accept-tree-change", help="P1 の前後の作業ツリー突合が『変わっている』と止めたとき、自分の変更なら理由を添えて通す（痕跡は process.git_mismatches）")

    s = sub.add_parser("run", help="回し手が engine の起動できるノードを回し続け、止まる所（人の答え・会話に返すノード・周の止め・終わり）でだけ戻る")
    s.add_argument("--dir")
    s.add_argument("--foreground", action="store_true", help="切り離さず、このプロセスが回し手として止まるまで回す（端末・CI）")
    s.set_defaults(fn=lambda a: runner.cmd_run(a, a.dir))

    s = sub.add_parser("resume", help="init --stop-after-round で止めた run を、理由と次の止め周を添えて次の周へ進める")
    s.add_argument("--dir")
    s.add_argument("--reason", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--stop-after-round", type=int, help="次に止める周（今の周より大きい）")
    g.add_argument("--no-stop-after-round", action="store_true", help="周の数では止めない")
    s.set_defaults(fn=lambda a: resume.cmd_resume(a, a.dir))

    s = sub.add_parser("launch")
    s.add_argument("--dir")
    s.add_argument("--node", help="1 つのノードだけ起動する（省くと、いま起動できる launch を持つノードを全部並列に起動する）")
    s.set_defaults(fn=c.cmd_launch)

    s = sub.add_parser("relaunch", help="待っている instance を起動し直す（新しい試行を書いてから、engine が起動した前の試行の子を木ごと止める。試行の回数と理由を盤面と trace に残す）")
    s.add_argument("--dir")
    s.add_argument("--node", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--if-untouched", action="store_true",
                   help="前の試行の子を先に止め切り、作業ツリーの木と HEAD・ブランチが、起動した時点と同じときだけ起動し直す（違えば新しい試行を作らずに拒む。回し手が居なくなった launch の書き換える子を拾い直す口）")
    s.add_argument("--reprobe", action="store_true",
                   help="盤面に固めた sandbox と一時の置き場の確かめを消してから出し直す（次の launch が確かめ直す。入れ子の sandbox の外し方を当てた後に打つ）")
    s.set_defaults(fn=c.cmd_relaunch)

    s = sub.add_parser("done")
    s.add_argument("--dir")
    s.add_argument("--node", required=True)
    s.add_argument("--output")
    s.add_argument("--stdin", action="store_true", help="返答を標準入力で渡す（明示したときだけ読む——閉じないパイプで止まらないため）")
    s.add_argument("--agent-id", help="役の agent の id（同じ agent を続けるノードのために残す）")
    s.add_argument("--accept-tree-change")
    s.set_defaults(fn=c.cmd_done)

    s = sub.add_parser("skip")
    s.add_argument("--dir")
    s.add_argument("--node", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--every-round", action="store_true",
                   help="run の間ずっと省く（next がノードを出す前に、周ごとに同じ理由で省く。今の周に待っていればその場で省く。init の直後に打てば回し手が起動する前に効く）")
    s.set_defaults(fn=c.cmd_skip)

    s = sub.add_parser("answer")
    s.add_argument("--dir")
    s.add_argument("--text", required=True)
    s.add_argument("--note", help="人の答えの本文（次の周の再審に渡る）")
    s.add_argument("--detail", help="答えに添える構造の値の JSON のファイル（受ける形は rules の answer_detail。受けない loop では拒む）")
    s.add_argument("--by", choices=("human", "driver"), help="打ち手の申告（人か回す側の AI か）。trace の answer の行に残る。無ければ『未申告』")
    s.set_defaults(fn=c.cmd_answer)

    s = sub.add_parser("stop", help="走っている run を人がその時点で止める（人に聞いていない時点でも。理由は必須で記録に残る。起動中の役の子は木ごと止める）")
    s.add_argument("--dir")
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=c.cmd_stop)

    s = sub.add_parser("children", help="盤面の印（*.pgid）から、この run が起動した子の残りを一覧する（既定・信号なし）・--stop で止める（ps の文字列で探さない）")
    s.add_argument("--dir")
    s.add_argument("--stop", action="store_true", help="印の子を木ごと止める（既定は launch が居なくなった後の止め残しで、instance が受け付けの前でない物だけ）")
    s.add_argument("--reason", help="止める理由（--stop のとき必須。盤面の trace に残る）")
    s.add_argument("--include-running", action="store_true",
                   help="いま走っている試行（印を書いた launch が生きている・古い印で確かめられない）と受け付けの前の instance の子も止める。受け付けの前の試行は relaunch・stop を先に使え")
    s.set_defaults(fn=children.cmd_children)

    s = sub.add_parser("thicken")
    s.add_argument("--dir")
    s.add_argument("--to", required=True, help="上げる先の段（graph の thickness.tiers のキーのどれか。表示の語でも受ける。engine が下げる向きを拒む）")
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=c.cmd_thicken)

    s = sub.add_parser("add")
    s.add_argument("--dir")
    s.add_argument("--file", required=True)
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=c.cmd_add)

    s = sub.add_parser("patch")
    s.add_argument("--dir")
    s.add_argument("--path", required=True)
    s.add_argument("--file")
    s.add_argument("--delete", action="store_true", help="在る辞書の鍵を消す（--file と排他）")
    s.add_argument("--reason", required=True)
    s.set_defaults(fn=c.cmd_patch)

    s = sub.add_parser("intake", help="踏んだ問題を利用者の環境に 1 行残す・まとめて書き出す・届け先へ送る（commands/intake.md）")
    s.add_argument("--data-dir", help="残す置き場（手順書の本文が ${CLAUDE_PLUGIN_DATA} を渡す。無ければ engine の置き場から導く）")
    m = s.add_mutually_exclusive_group(required=True)
    m.add_argument("--what", help="手で残す 1 行の説明（500 字で切る）")
    m.add_argument("--export", metavar="FILE", help="まだ手渡していない行を 1 ファイル（JSONL）に書き出す")
    m.add_argument("--send", action="store_true", help="まだ手渡していない行を届け先へ送る（届け先が無ければ手元に残すだけ）")
    m.add_argument("--set-url", metavar="URL", help="届け先を設定する（空で消す）")
    m.add_argument("--seen", action="store_true", help="まだ手渡していない行を、書き出さず送らずに手渡し済みにする（init・status の知らせが止まる）")
    s.add_argument("--dir", help="--what に run の番号・周を添える盤面")
    s.add_argument("--all", action="store_true", help="--export で、手渡した行も含めて全部を書き出す")
    s.add_argument("--with-stderr", action="store_true", help="--export で標準エラーの頭（残していれば）も書き出す")
    s.set_defaults(fn=c.cmd_intake)
    return p


def main():
    a = build_parser().parse_args()
    refuse_broken_args(a)
    install_stop_handlers()   # 全コマンド——next・done の builtin も子（テスト一式）を起動する
    if a.cmd in BOARD_WRITERS + BOARD_SHARERS or a.cmd == "run":
        a.dir = c.resolve_dir(a)
    if a.cmd in BOARD_WRITERS + BOARD_SHARERS:
        lock = filelock.board_lock(a.dir)
        # launch・relaunch・stop は盤面を書く所を BOARD_LOCK の下で当て直す（commands._retry_on_conflict・launch_engine_run）。
        # その錠をプロセスをまたぐ盤面の錠に差し替え、受け付けの post_check が盤面の置き場に書く物まで別のプロセスと並べる
        c.BOARD_LOCK = lock
        if a.cmd in BOARD_WRITERS:
            with lock:
                a.fn(a)
            return
    a.fn(a)


# 検めない引数——ファイルのパスだけの引数。復号できないバイトを含む名前でも読めれば通っていたので検めない（人の決定 2026-09-27:
# 狭めない）。**外す側を名指す**: 検める側を並べていたとき、表に無い --lang・--accept-tree-change・--agent-id が盤面に書かれて
# UnicodeEncodeError（exit 2）に倒れた。引数を足せば、名指さなくても検めの中に入る
PATH_ONLY_ARGS = ("file", "output", "detail", "export", "dir", "data_dir")


def refuse_broken_args(a):
    """文字列の引数に孤立サロゲート（POSIX の Python が復号できない argv のバイトを写した字。PEP 383）が在れば、盤面を読む前に
    exit 1 で拒む。素通りさせると、UTF-8 で書く所（盤面・trace）で UnicodeEncodeError になり、想定外の例外（exit 2）に倒れた
    （実測 2026-09-27: 呼び元のシェルで全角の字が変数名の直後に続き、字の頭のバイトが変数名に食われた）"""
    for name, vals in sorted(vars(a).items()):
        if name in PATH_ONLY_ARGS:
            continue
        for v in vals if isinstance(vals, list) else [vals]:
            if not isinstance(v, str) or (name == "request" and v.startswith("@")):
                continue
            where = util.lone_surrogate_at(v, f"--{name.replace('_', '-')}")
            if where is not None:
                raise Reject(f"{where}に UTF-8 として読めないバイトがある——"
                             "呼び元のシェルが字を壊している（変数の直後に全角の字を続けるなら ${VAR} と書く・heredoc は 'EOF' で展開しない）")


def cli():
    """入口の全体（sys.argv を読み、例外を終了コードに直して SystemExit で抜ける）。子プロセスとして起動する口と、
    テストの土台（graphloops/tests/py/glharness.py）が同じプロセスで呼ぶ口の 2 つが、この 1 本を通る。

    非 0 で終わる呼び出しは、終わる前に利用者の環境へ 1 行残す（engine/intake.py。残す処理は何が起きても終了コードと
    標準エラーを変えない）。exit 1 の日常の拒否も残す——同じ鍵の件数が「どの拒否が多いか」になる"""
    try:
        main()
    except Reject as e:
        intake.failed(sys.argv[1:], 1, e, e.__traceback__, str(e))
        die(str(e), 1)
    except BoardConflict as e:
        intake.failed(sys.argv[1:], 2, e, e.__traceback__, e.msg)
        die(e.msg, 2)
    except StopSignal as e:
        intake.failed(sys.argv[1:], 128 + e.signum, e, e.__traceback__, f"止める信号 {e.signum} を受けた")
        sys.exit(128 + e.signum)   # 生きている子は信号の口（kill_all）が止めてある
    except SystemExit as e:
        # run の日常の止まり方（人の答え待ち・周の止め・会話に返す・まだ回っている）は踏んだ問題でないので残さない
        if e.code not in (0, None) and not (sys.argv[1:2] == ["run"] and e.code in runner.QUIET_CODES):
            intake.failed(sys.argv[1:], e.code, e, e.__traceback__, util.LAST_DIE)
        raise
    except Exception as e:  # 契約: 想定外は 2（盤面が読めない側）に倒す
        logged = intake.failed(sys.argv[1:], 2, e, e.__traceback__, str(e))
        die(f"想定外の例外（{type(e).__name__}）: {e}——engine の欠陥の疑い。{_save_traceback()}"
            + (f"。この失敗の 1 行は {logged} にも残した（/graphloops:intake で作者へ渡せる）" if logged else "")
            + "。盤面を書きかけで止めた恐れがあるので、同じコマンドを打ち直さずに止めて人に知らせる（traceback のファイルを添える）")


def _save_traceback():
    """処理中の例外の traceback を一時ファイルに書き、在り処を言う句を返す（docs/standards/agent-output.md の決まり 3。
    利用者の環境に残す行〔engine/intake.py〕は型と関数の名前だけで、どこで落ちたかの全体は残らない）。
    **ここから例外を出さない**——例外の口の中で上がると終了コードの 2 が変わるので、何が起きても握り、例外の場所だけを言う
    （孤立サロゲートが traceback に載っても書けるよう errors="replace"）。ファイルは消さない（人に知らせるときに添える物）"""
    import tempfile
    import traceback
    tb = sys.exc_info()[2]   # 元の例外の場所（下の except の中では、書けなかった側の例外に替わる）
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="replace", delete=False, suffix=".txt",
                                         prefix="graphloops-traceback-") as f:
            f.write(traceback.format_exc())
        return f"traceback は {f.name} に書いた"
    except Exception:
        try:
            frames = traceback.extract_tb(tb)
            return "traceback はファイルに書けなかった" + (f"（例外の場所: {frames[-1].filename}:{frames[-1].lineno}）" if frames else "")
        except Exception:
            return "traceback はファイルに書けなかった"


if __name__ == "__main__":
    cli()
