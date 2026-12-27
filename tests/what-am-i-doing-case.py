#!/usr/bin/env python3
"""what-am-i-doing.py の判定を、本物のセッション記録に触らず固定の材料で回す。

記録の場所の解決（CLAUDE_CONFIG_DIR と cwd から辿る）まで含めて回すため、
作業用の設定ディレクトリを毎回作って差し替える。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence

from typed_fakes import swap

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
# 部品どうしは `import changemap` の形で読み合うので、試験も lib/ を sys.path に足して同じ形で読む
sys.path.insert(0, str(ROOT / "attention" / "scripts" / "lib"))
import changeframe  # noqa: E402
import changemap  # noqa: E402
import filetree  # noqa: E402
from stance import stance  # noqa: E402
import what_am_i_doing as wai  # noqa: E402

Rec = dict[str, object]    # 会話の記録（JSONL）の 1 行
Case = Callable[[str], str]

SESSION = "11111111-2222-3333-4444-555555555555"
T0 = "2026-08-30T01:00:00.000Z"


def ask(text: str, at: str = T0) -> Rec:
    return {"type": "user", "promptSource": "typed", "timestamp": at,
            "message": {"content": text}, "sessionId": SESSION}


def tool_result(text: str = "ツールの出力") -> Rec:
    """ツールの出力も user レコードとして落ちる。依頼に数えてはいけない。"""
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "content": text}]}, "sessionId": SESSION}


def reply(text: str, tools: Sequence[tuple[str, str | None]] = (), at: str = T0) -> Rec:
    blocks: list[Rec] = [{"type": "text", "text": text}]
    for name, cmd in tools:
        blocks.append({"type": "tool_use", "name": name,
                       "input": ({"command": cmd} if cmd else {})})
    return {"type": "assistant", "timestamp": at,
            "message": {"content": blocks}, "sessionId": SESSION}


def slug(cwd: pathlib.Path) -> str:
    """Claude Code の実物の置き場の名前（英数字以外を全部 `-`）。実物の例は
    `/Users/me/.herdr/wt` → `-Users-me--herdr-wt`（`.herdr` の `.` も `-` になる）。
    試験の側で本体の project_folder を使わない——同じ間違いを両方に書くと試験が通ってしまう。"""
    return "".join(c if c.isascii() and c.isalnum() else "-" for c in str(cwd))


def build(tmp: str, records: Sequence[Rec], title: str | None = "テストの題", work: str = "work",
          sid: str | None = SESSION) -> pathlib.Path:
    cwd = pathlib.Path(tmp) / work
    cwd.mkdir(parents=True, exist_ok=True)
    # macOS の一時ディレクトリは /var → /private/var の symlink。chdir 後に見える
    # cwd は解決済みの方なので、記録の置き場も解決済みのパスから決める
    cwd = cwd.resolve()
    config = pathlib.Path(tmp) / "config"
    folder = config / "projects" / slug(cwd)
    folder.mkdir(parents=True, exist_ok=True)

    lines = list(records)
    if title:
        lines.append({"type": "ai-title", "aiTitle": title, "sessionId": SESSION})
    (folder / f"{SESSION}.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
        encoding="utf-8")

    os.environ["CLAUDE_CONFIG_DIR"] = str(config)
    if sid:
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
    else:
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    os.chdir(cwd)
    return cwd


def run(argv: Sequence[str] = ()) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        wai.main(list(argv))
    return buf.getvalue()


CASES: dict[str, Case] = {}


def verdict(tag: str, want: Mapping[str, object], detail: str) -> str:
    """want の値がどれも真なら「<tag>_OK」、偽が在れば「<tag>_NG <偽の名前,…>」の行に detail を続ける。"""
    bad = [k for k, v in want.items() if not v]
    return tag + "_OK" if not bad else tag + "_NG " + ",".join(bad) + "\n" + detail


def git(cwd: pathlib.Path, *args: str) -> None:
    """試しの作業場で git を打つ(名前と宛先は試し用の物)。"""
    subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args], cwd=cwd, check=True)


def case(name: str) -> Callable[[Case], Case]:
    def deco(fn: Case) -> Case:
        CASES[name] = fn
        return fn
    return deco


@case("pairs")
def _pairs(tmp: str) -> str:
    """依頼と、それに対する返答が対で並ぶ。片方だけでは追いつけない。"""
    build(tmp, [ask("最初のお願い"), reply("承知しました。まず調べます"),
                ask("次のお願い"), reply("直して push しました")])
    return run()


@case("ignores-tool-results")
def _ignores(tmp: str) -> str:
    """ツールの出力も user レコードとして落ちる。依頼に数えると往復数が壊れる。"""
    build(tmp, [ask("ほんとうの依頼"), tool_result(), tool_result(),
                reply("やりました")])
    return run()


@case("landmarks")
def _landmarks(tmp: str) -> str:
    """区切りになる操作（コミット・push・テスト）は名前で拾う。"""
    build(tmp, [ask("直して出して"),
                reply("直します", tools=[("Bash", "bash tests/run.sh"),
                                          ("Bash", "git commit -m x && git push")])])
    return run()


@case("tool-counts")
def _tools(tmp: str) -> str:
    """何のツールを何回使ったかを添える。作業の重さの手がかりになる。"""
    build(tmp, [ask("調べて"), reply("調べます", tools=[("Bash", "ls"),
                                                        ("Bash", "cat x"),
                                                        ("WebSearch", None)])])
    return run()


@case("first-reply-only")
def _first_reply(tmp: str) -> str:
    """返答は最初のひとまとまりだけ。全文を並べると記録の写しになる。"""
    build(tmp, [ask("お願い"), reply("さいしょの結論"), reply("あとの続き")])
    out = run()
    # 「出ない」ことは出力の突き合わせでは確かめられないので、判定を印にして出す
    ok = "さいしょの結論" in out and "あとの続き" not in out
    return out + ("\nONLY_FIRST_OK" if ok else "\nONLY_FIRST_NG")


@case("no-title")
def _no_title(tmp: str) -> str:
    build(tmp, [ask("題のないセッションでのお願い"), reply("はい")], title=None)
    return run()


@case("start-time")
def _start(tmp: str) -> str:
    """開始は記録の 1 件目から取る。ファイルの ctime は追記のたび動く。"""
    build(tmp, [ask("ふるいお願い", at="2026-01-05T00:00:00.000Z"), reply("はい")])
    return run()


@case("elide")
def _elide(tmp: str) -> str:
    recs: list[Rec] = []
    for i in range(30):
        recs += [ask(f"{i:02d} 番目のお願いです"), reply(f"{i:02d} に答えました")]
    build(tmp, recs)
    return run(["--limit", "9"])


@case("full")
def _full(tmp: str) -> str:
    recs: list[Rec] = []
    for i in range(30):
        recs += [ask(f"{i:02d} 番目のお願いです"), reply(f"{i:02d} に答えました")]
    build(tmp, recs)
    return run(["--full"])


@case("missing")
def _missing(tmp: str) -> str:
    cwd = pathlib.Path(tmp) / "empty"
    cwd.mkdir(parents=True, exist_ok=True)
    os.environ["CLAUDE_CONFIG_DIR"] = str(pathlib.Path(tmp) / "nowhere")
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    os.chdir(cwd)
    return run()


@case("dotted-cwd")
def _dotted(tmp: str) -> str:
    """作業場のパスに `.` を含む（herdr の `~/.herdr/worktrees/…`）ときも記録を見つける。
    置き場の名前は英数字以外が全部 `-` になるので、`/` だけを替えると外れていた（2026-10-19）。
    session id が有れば名前を作らずに探し、無ければ実物と同じ規則の名前で探す。"""
    build(tmp, [ask("ドットの作業場のお願い"), reply("はい")], work=".herdr/wt_1")
    with_sid = run()
    os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
    without = run()
    want = {
        "sid": "ドットの作業場のお願い" in with_sid and "注意:" not in with_sid,
        "no_sid": "ドットの作業場のお願い" in without
                  and "注意: CLAUDE_CODE_SESSION_ID がないので" in without,
    }
    return verdict("DOTTED", want, with_sid + "\n" + without)


@case("other-session")
def _other(tmp: str) -> str:
    """session id の記録が無いとき、同じ置き場の別の会話の記録へ黙って倒れない。
    並んだ会話の記録を、この会話の物として見せてしまう。"""
    build(tmp, [ask("並んだ別の会話のお願い"), reply("はい")],
          sid="99999999-0000-0000-0000-000000000000")
    try:
        out = run()
    except SystemExit as e:
        return "OTHER_OK" if "記録がない" in str(e) else f"OTHER_NG {e}"
    return "OTHER_NG 別の会話の記録を出した\n" + out


@case("dirty-paths")
def _dirty(tmp: str) -> str:
    """git status の行からパスを取るとき、位置で切らない。

    出力全体を strip すると 1 行目の先頭空白が消え、桁で切ると 1 文字欠ける。"""
    stripped = "M deploy/local/README.adoc\0 M hack/prune-disk.sh\0?? new.txt\0"
    ft = filetree
    got = [e.path for e in ft.entries_from_records(ft.porcelain_records(stripped))]
    want = ["deploy/local/README.adoc", "hack/prune-disk.sh", "new.txt"]
    return ("DIRTY_OK" if got == want else f"DIRTY_NG {got}")


@case("topic")
def _topic(tmp: str) -> str:
    """--topic はその語が出た往復だけを出す（/catchup が番号でない語で呼ばれたときの背骨）。
    大文字小文字は区別せず、返答の冒頭にしか無い語でも当てる。"""
    build(tmp, [ask("A の話"), reply("a に答えた"),
                ask("B の話"), reply("B に答えた"),
                ask("C の話"), reply("了解。A も見た")])
    out = run(["--topic", "A"])
    want = {
        "count": "往復 2 件だけを出す" in out,
        "kept": "A の話" in out and "C の話" in out,
        "dropped": "B の話" not in out,
        "none": "この話題が出た往復はない" in run(["--topic", "Z"]),
        # 複数の語は 1 つの語句として当てる（語ごとの OR だと「の」でほぼ全部残る）
        "phrase": "往復 1 件だけを出す" in run(["--topic", "A", "の話"]),
    }
    return verdict("TOPIC", want, out)


@case("unseen-wording")
def _unseen_wording(tmp: str) -> str:
    """「見ていないもの」は実際の状態に合わせる: 省いた往復と話題で外した往復は件数と、それで何を
    見落としうるかを書き、--full で省いていなければ書かない。返答は --full でも最初のひとまとまり
    なので「冒頭だけ」は常に言う。"""
    recs: list[Rec] = []
    for i in range(30):
        recs += [ask(f"{i:02d} 番目のお願いです"), reply(f"{i:02d} に答えました")]
    build(tmp, recs)
    plain, full, topic = run(["--limit", "9"]), run(["--full"]), run(["--topic", "07"])
    want = {
        "plain": "返答は各ターンの冒頭だけ" in plain and "間の 21 往復（--full で出る）" in plain,
        "full": "冒頭だけ" in full and "間の" not in full,
        "topic": "出なかった往復 29 件" in topic and "（全 30 往復）" in topic,
    }
    return verdict("UNSEEN", want, plain)


@case("stance")
def _stance(tmp: str) -> str:
    """立場の判定は lib/stance.py の純関数（/catchup と共用）。レビューを送った後は GitHub が
    依頼から外すので、送ったレビューも数える。「どちらでもない」とは言わない。"""
    s = stance
    got = [s("me", "me"), s("me", "me", is_pr=False), s("me", "x", requested=["me"]),
           s("me", "x", reviewed=True), s("me", "x", assignees=["me"]),
           s("me", "x", spoke=True), s("me", "x")]
    want = ["実装者（作者）", "起票者", "レビュアー", "レビュアー", "担当", "参加者", "未参加"]
    return "STANCE_OK" if got == want else f"STANCE_NG {got}"


@case("dirty-tree")
def _dirty_tree(tmp: str) -> str:
    """未コミットの変更が木で出る。周辺の追跡ファイルも薄く並び、新規は行頭 +、変更は ~。
    そのまま diff の枠に貼れる形（行頭 1 桁が印）。"""
    cwd = build(tmp, [ask("木を見せて"), reply("はい")])
    git(cwd, "init", "-q")
    (cwd / "docs").mkdir()
    (cwd / "src").mkdir()
    for rel, text in (("docs/a.md", "a\n"), ("docs/b.md", "b\n"), ("src/x.py", "x = 1\n")):
        (cwd / rel).write_text(text, encoding="utf-8")
    git(cwd, "add", ".")
    git(cwd, "commit", "-q", "-m", "init")
    (cwd / "docs" / "a.md").write_text("a\nmore\n", encoding="utf-8")
    (cwd / "docs" / "new.md").write_text("n\n", encoding="utf-8")
    (cwd / "newdir").mkdir()
    (cwd / "newdir" / "n.txt").write_text("n\n", encoding="utf-8")  # 未追跡の階層は中の file で出る
    out = run()
    lines = out.splitlines()
    want = {
        "root": any(l.startswith(" work/") for l in lines),
        "new": any(l.startswith("+") and l[1:].strip().startswith("new.md") and l.rstrip().endswith("新規") for l in lines),
        "mod": any(l.startswith("~") and l[1:].strip().startswith("a.md") and l.rstrip().endswith("+1") for l in lines),
        "sibling": any(l.startswith(" ") and l.strip() == "b.md" for l in lines),
        # 木の行の名前で見る（"src/" を行のどこかで探すと、見出しの一時フォルダの名前〔tmp…src など〕に当たる）
        "untouched_dir_hidden": not any(l[1:].strip().startswith(("src/", "x.py")) for l in lines),
        "untracked_dir_expanded": any(l.startswith("+") and l[1:].strip().startswith("n.txt") for l in lines),
        "no_nameless_row": not any(l.startswith("+") and l[1:].strip().startswith("新規") for l in lines),
    }
    return verdict("TREE", want, out)


def _frames_setup(cwd: pathlib.Path) -> None:
    """枠の試験の作業場: 初期の commit のあと、変更・未追跡・add 済み・バイナリ・改名＋変更を作る。"""
    git(cwd, "init", "-q")
    (cwd / "src").mkdir()
    # 変更行の後ろに変わらない行を 5 行置く——unified diff の既定の文脈は 3 行なので、-W が無いと
    # 関数の末尾が落ちて「関数まるごと」の検査が赤くなる。空行は実物の " " の文脈行を通すため
    tail = "\n    a = 1\n    b = 2\n    c = 3\n    d = 4\n    return x\n"
    (cwd / "src" / "x.py").write_text("def f():\n    x = 1\n" + tail, encoding="utf-8")
    (cwd / "img.bin").write_bytes(b"\x00\x01")
    (cwd / "src" / "old_name.py").write_text("def moved():\n    return 1\n" + tail, encoding="utf-8")
    # 散文（md）も枠で出る。-W だと関数の境目が無く文脈が file 全体に広がるので、機械は 10 行で切る——
    # 変更の 11 行下の「末尾」が枠に入らず、10 行下の「え」は入ることで、文脈 10 行が効いていることを見る
    filler = "".join(f"行{i}\n" for i in range(1, 9))  # 本文 + 8 行で、え が変更の 10 行下・末尾が 11 行下
    (cwd / "doc.md").write_text("# 見出し\n本文\n" + filler + "え\n末尾\n", encoding="utf-8")
    git(cwd, "add", ".")
    git(cwd, "commit", "-q", "-m", "init")
    (cwd / "src" / "x.py").write_text("def f():\n    x = 2\n    y = 3\n" + tail, encoding="utf-8")
    (cwd / "src" / "n.py").write_text('"""new one"""\ndef g():\n    pass\n', encoding="utf-8")
    (cwd / "src" / "s.py").write_text('"""staged"""\ndef h():\n    pass\n', encoding="utf-8")
    (cwd / "doc.md").write_text("# 見出し\n足した行\n本文\n" + filler + "え\n末尾\n", encoding="utf-8")
    git(cwd, "add", "src/s.py")
    (cwd / "img.bin").write_bytes(b"\x00\x02")
    # 改名 ＋ 中身の変更。git は変更 file を新側の path だけで挙げるので、それをそのまま pathspec に
    # 渡すと対が作れず「新規」に化けて中身の変更が消える（実測。新旧を同じ pathspec に入れて防ぐ）
    git(cwd, "mv", "src/old_name.py", "src/new_name.py")
    (cwd / "src" / "new_name.py").write_text("def moved():\n    return 99\n" + tail, encoding="utf-8")


def _frames_want(out: str, one: str, refused: str) -> dict[str, bool]:
    """枠の出力 out・--frame の出力 one・拒まれた文 refused から、枠の検査の真偽を返す。"""
    return {
        "heading": "変更の中身（" in out and "=== src/x.py" in out,
        "band": "    |     # ┏━━ 変更 ━━" in out,
        "old_is_marked": "    | #│  x = 1" in out,
        "new_lines": "    |     x = 2" in out and "    |     y = 3" in out,
        "whole_function": "    | def f():" in out and "    |     return x" in out,
        "untracked": "=== src/n.py （未追跡の新規" in out and '    | """new one"""' in out and "    | def g():" in out,
        "staged_new": "=== src/s.py （add 済みの新規" in out and "    | def h():" in out and "def h():" not in one,
        "binary": "=== img.bin （中身が diff にない" in out,
        "frame_option": "=== src/x.py" in one and "    | #│  x = 1" in one and "変更の中身" not in one,
        "frame_refuses_no_diff": "diff にない" in refused,
        "jump": "    ジャンプ先 src/x.py:1\n    | def f():" in out and "    ジャンプ先 src/x.py:1\n    | def f():" in one,
        "jump_in_heading": changeframe.JUMP_NOTE in out,
        "jump_for_new": "    ジャンプ先 src/n.py:1" in out and "    ジャンプ先 src/s.py:1" in out,
        "prose_framed": "=== doc.md" in out and "    ジャンプ先 doc.md:1" in out
                        and "    | 足した行" in out and "    | <!-- ┏━━ 追加 " in out,
        "prose_context_is_ten_lines": "    | 末尾" not in out and "    | え" in out,
        "lang_in_heading": "=== src/x.py （言語名 python）" in out and "=== doc.md （言語名 markdown）" in out
                           and "=== src/n.py （未追跡の新規" in out and "file を開く）（言語名 python）" in out
                           and "（言語名 python）" in one,
        "renamed_is_not_new": "=== src/new_name.py （言語名 python）\n    ジャンプ先 src/new_name.py:1\n    | def moved():" in out
                              and "    | #│  return 1" in out and "    |     return 99" in out,
    }


@case("frames")
def _frames(tmp: str) -> str:
    """未コミットの変更の中身は、今の姿に機械が帯を入れた枠で出る（関数まるごと、言語のコメント記法）。
    未追跡の新規 file は diff に無いので先頭と骨組みだけ。--frame path は 1 file を上限なしで出す。
    各枠の前の「飛び先 path:行」はローカルの file の行番号（-W なので関数の先頭。def f() は 1 行目）。"""
    cwd = build(tmp, [ask("中身を見せて"), reply("はい")])
    _frames_setup(cwd)
    out = run()
    one = run(["--frame", "src/x.py"])
    try:
        run(["--frame", "img.bin"])
        refused = ""
    except SystemExit as e:
        refused = str(e)
    want = _frames_want(out, one, refused)
    with swap(changemap, changemap.frame_diff)(lambda cwd=None, rev="HEAD", paths=(): None):
        failed = "\n".join(changemap.frames_section(cwd, ["src/x.py"]))
    # 文の言い回しは見ない。失敗と言い、file ごとの枠や「diff に無い」の断定（変更なしに読める）を出さないこと
    want["diff_failure_is_not_a_verdict"] = (
        "失敗" in failed and "===" not in failed and "diff にない" not in failed)
    return verdict("FRAMES", want, out + "\n" + failed + "\n---\n" + one)


@case("pick-reference")
def _pick(tmp: str) -> str:
    """立場の対象は、会話で一番呼ばれている番号を最優先にする。

    ブランチから引くと、別件のブランチに居るだけで別の PR を拾う。頻度が同じなら
    後に呼ばれた方（話題は後ろへ動く）。"""
    asks = ["#100 を見て", "#200 も #100 も", "#100 の続き", "#300 やって", "#300 まとめ"]
    got = wai.pick_reference(asks)
    want = ["100", "300", "200"]
    return "PICK_OK" if got == want else f"PICK_NG {got}"


@case("prompt-sources")
def _sources(tmp: str) -> str:
    """人の発言は transcript.prompt_source で見分ける。Claude Code が足した suggestion_accepted
    （出された次の発言の候補を人が受けて送った物）も依頼に数え、sdk・system は数えない。知らない値は数えずに
    注記で知らせ、返答が有るのに依頼が 0 件のときも知らせる"""
    def said(text: str, source: str) -> Rec:
        return {**ask(text), "promptSource": source}
    build(tmp, [said("打った依頼", "typed"), reply("はい"), said("候補を受けた依頼", "suggestion_accepted"),
                reply("続けます"), said("裏の知らせ", "system"), said("声の依頼", "voice_input"), reply("ok")])
    out = run()
    want = {"suggestion_counted": "候補を受けた依頼" in out, "system_not_counted": "裏の知らせ" not in out,
            "unknown_not_counted": "声の依頼" not in out, "unknown_told": "voice_input 1 件" in out,
            "two_turns": "やり取り 2 往復" in out}
    build(tmp, [said("x", "keyboard"), reply("ok")], work="none-human")
    zero = run()
    want["zero_told"] = "打った発言が 0 件" in zero and "keyboard 1 件" in zero
    return verdict("SOURCES", want, out + "\n---\n" + zero)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in CASES:
        sys.exit("使い方: what-am-i-doing-case.py <" + "|".join(CASES) + ">")
    # ケースは作業場へ chdir する。戻さずに片づけると、Windows は使用中の
    # ディレクトリを消せず PermissionError で落ちる（windows-latest で実測）。
    # 握り潰しは ignore_cleanup_errors に任せる（手で mkdtemp + try/finally を書いていたのは、この引数が
    # 3.10 からで配布の下限が 3.9 だったため——下限を 3.12 に上げた周に不要になった）。chdir だけは自分で戻す
    origin = os.getcwd()
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            print(CASES[sys.argv[1]](tmp))
    finally:
        os.chdir(origin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
