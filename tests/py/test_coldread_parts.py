"""投稿の初見読みのゲートの部品を、モジュールとして読んで直に見る試験: 依頼文の決まり・画面の組み方・パスの直し・読んだ中身の一覧。

フックを起動して出た JSON を見る試験は test_coldread_commands.py・test_coldread_screens.py・test_coldread_bodies.py・test_coldread_rounds.py。
"""
import io
import json
import os
import pathlib
import shutil
import threading
import types
import typing
from collections.abc import Callable, Iterator

import pytest
from gate_hook import BODY, HOOKS, PAD, UNPARSED
from typed_fakes import swap


# ---- 依頼文の決まり ----
def test_the_prompt_stops_on_clarity_only(gate: types.ModuleType) -> None:
    """依頼文は詰まりを語・指す先・筋・求めることの 4 つに絞り、中身の審査の問いを疑問に回す

    前は 3 回目の読み手が「許していない範囲は前の点検と同じか」で止め、根拠を足すたびに足した文がまた問われて、本文が 473 → 1,351 字に
    膨らんだ（2026-10-17 の works-factory の PR #677）"""
    # 「判断の材料」は中身の審査の問いを疑問に回す決まりの句で、定義が無いので字のまま見る
    words = (*gate.CAUSES, gate.KINDS["question"], "判断の材料")
    for prompt in (gate.COLD_PROMPT, gate.reader_prompt("画面", "PR"), gate.reader_prompt("画面")):
        assert not [word for word in words if word not in prompt]
    assert "判断の材料" in gate.FOLLOWUP_NOTE


def test_the_prompt_asks_for_no_empty_findings(gate: types.ModuleType) -> None:
    """依頼文は、無い種類の要素を作らないよう頼む"""
    assert "findings" in gate._RULES
    assert gate._RULES in gate.COLD_PROMPT and gate._RULES in gate.SCREEN_PROMPT


def test_the_screen_readers_are_told_what_numbers_point_to(gate: types.ModuleType) -> None:
    """スレッドと新しい PR・issue の読み手に #番号の読み方を、スレッドの読み手に「本文」の指す先を渡す"""
    assert gate._NUMBER_NOTE in gate.SCREEN_PROMPT and gate._NUMBER_NOTE in gate.NEW_PROMPT
    assert gate._NUMBER_NOTE not in gate.COLD_PROMPT
    assert gate._BODY_REF_NOTE in gate.SCREEN_PROMPT


def test_the_owner_has_no_mouth_to_pass(gate: types.ModuleType) -> None:
    """持ち主の許しの口はゲートにもフックの設定にも無い"""
    assert not hasattr(gate, "owner_pass_main")
    assert "UserPromptSubmit" not in (HOOKS / "hooks.json").read_text(encoding="utf-8")


# ---- 画面の組み方 ----
def test_a_long_screen_drops_the_oldest_comments(gate: types.ModuleType) -> None:
    """画面が予算を超えたら古いコメントから落とし、最後の 1 件(答える相手)と本文は残る"""
    comments = [["[c%d]" % n, "x" * gate.SCREEN_BODY_MAX] for n in range(20)]
    screen = gate.assemble(["title", "[本文]"], "b" * 3000, comments, ["tail"])
    assert len(screen) <= gate.SCREEN_MAX
    assert "[c19]" in screen and "[c0]" not in screen and "省略" in screen
    assert "tail" in screen and "b" * 3000 in screen


def test_a_cut_list_of_pages_says_so(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """ページ送りが上限で切れたら、画面に取っていないと書く"""
    screen = gate.Screen(None)
    monkeypatch.setattr(screen, "json", lambda argv: [{"id": 1}] * 100)
    assert len(screen.pages("repos/o/r/issues/1/comments")) == gate.GH_PAGES * 100
    assert screen.cut and screen.cut_lines()


# ---- 読んだ中身の一覧 ----
def test_parallel_writers_do_not_lose_each_other(gate: types.ModuleType) -> None:
    """読んだ中身の一覧は、並んで覚えても片方の分を消さない"""
    writers = [threading.Thread(target=gate._remember, args=(["d%03d" % n],)) for n in range(40)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    assert len(gate._seen()) == 40


def test_a_vanishing_file_does_not_stop_the_cleanup(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """控えの掃除は、見て回る間にほかの口が消した物を飛ばし、残りを新しい順に keep 個だけ残す

    前は、並んだ読み手の一時のファイルの名前が替わるのに当たると、覚えた後なのに「結果を覚えられない」と知らせた"""
    for n in range(5):
        kept = tmp_path / ("%d.json" % n)
        kept.write_text("{}", encoding="utf-8")
        os.utime(kept, (n, n))
    passing = tmp_path / "0.json.1.1.tmp"
    passing.write_text("{}", encoding="utf-8")
    os.utime(passing, (0, 0))   # Windows の DirEntry.stat は一覧の時の値を返し、消えていても落ちない。消す側に入れて、消す所で当てる
    real = os.scandir

    def scandir(folder: str | os.PathLike[str]) -> Iterator[os.DirEntry[str]]:
        entries = list(real(folder))
        passing.unlink()
        return iter(entries)
    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", scandir)
        gate.drop_oldest(str(tmp_path), 2)
    assert sorted(os.listdir(tmp_path)) == ["3.json", "4.json"]


# ---- ファイルに残した JSON の読み ----
Native = Callable[..., list[str | None]]   # on_windows(*パス) → Windows の Python が直した形
WRONG = [None, 1, "x", [1], {"a": 1}]


@pytest.mark.parametrize("wrong", WRONG, ids=repr)
def test_a_broken_field_of_a_kept_row_reads_as_empty(gate: types.ModuleType, wrong: object) -> None:
    """帳面の行と控えは、どのフィールドの形が違っても例外にせず、そのフィールドを空と読む。残したままの控えはそのまま戻る"""
    kept = [gate.Snap("/r", {"/r/a.md": (1, 2)}, "abc", gate.Move("abc", "HEAD@{0}", "commit: x"), "s1", 3.5, ("a.md",), True),
            gate.Window("/r", "s1", 1.5, 2.5, ("a.md",), True), gate.Claim("/r/a.md", "s1", 1.5)]
    for row in kept:
        raw = json.loads(json.dumps(row.raw()))
        assert type(row).of(raw) == row
        for key in raw:
            type(row).of({**raw, key: wrong})


@pytest.mark.parametrize("wrong", WRONG, ids=repr)
def test_a_broken_kept_judgement_is_told_apart(gate: types.ModuleType, wrong: object) -> None:
    """覚えた判定は、どの種類の形が違っても ReaderShape（呼ぶ側が捨てて出し直す）で、残したままの判定はそのまま戻る"""
    kept = gate.Findings(stuck=(gate.Finding("分からない", "word", quotes=("引いた文",)),), guess=(gate.Finding("推した"),))
    raw = json.loads(json.dumps(kept.raw()))
    assert gate.Findings.of(raw, gate.COLD_KINDS) == kept
    for kind in raw:
        with pytest.raises(gate.ReaderShape):
            gate.Findings.of({**raw, kind: wrong}, gate.COLD_KINDS)


# ---- Windows のパスの直し ----
@pytest.fixture
def on_windows(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> Native:
    """os.name を差し替えて、Windows の Python で走るときの答えをどの OS でも見る口"""
    def native(*paths: str) -> list[str | None]:
        gate._native_cache.clear()
        with monkeypatch.context() as patch:   # pytest 自身がパスを作る前に戻す
            patch.setattr(os, "name", "nt")
            return [gate.native_path(path) for path in paths]
    return native


def test_a_git_bash_path_is_turned_into_a_native_one(on_windows: Native) -> None:
    """Windows では Git Bash の形のパスを cygpath で直し、無ければドライブの形だけを直して、ほかは止める側に倒す"""
    assert on_windows("/c/Users/a b/x.md", "/d") == ["C:\\Users\\a b\\x.md", "D:\\"]
    kept = ["C:/x.md", "rel/x.md", "//srv/share/x.md"]
    assert on_windows(*kept) == kept
    # /tmp のような割り当ては、cygpath が無ければ推し量らずに止める側（None）へ
    [in_tmp] = on_windows("/tmp/x.md")
    assert in_tmp is None if shutil.which("cygpath") is None else in_tmp and not in_tmp.startswith("/")


def test_a_path_is_left_alone_outside_windows(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(os, "name", "posix")
        paths = ["/tmp/x.md", "C:/x.md", "rel/x.md"]
        assert [gate.native_path(path) for path in paths] == paths


# ---- 検査に失敗したときの倒れ方 ----
def test_an_exception_in_the_analysis_stops_the_post(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path) -> None:
    """解析が例外で落ちても deny(fail-closed)
    解析の例外の検査は、本物の設定フォルダに記録を書かない

    実物の入力で ValueError でない例外を出す手段は Python の版に依るので、解析を必ず落ちる物に替えて倒れ先だけを固定する"""
    from coldread_body import analyze   # ゲートが試験ごとに読み直す部品

    def always_raises(command: str, cwd: str | None = None, prepared: tuple[str | None, list[str]] | None = None, depth: int = 0) -> typing.NoReturn:
        raise RuntimeError("代役: 想定外の例外")
    command = "gh issue comment 1 --body '%s%s'" % (BODY, PAD)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})))
    with swap(gate, analyze)(always_raises), pytest.raises(SystemExit):
        gate.main()
    answer = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert answer["permissionDecision"] == "deny" and UNPARSED in answer["permissionDecisionReason"]
    assert "parse-fail" in (tmp_path / "gate-config" / "coldread-gate" / "denies.log").read_text(encoding="utf-8")


def test_a_failing_refusal_still_refuses(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """gates の殻: 渡した deny が落ちても、検査の失敗を止める

    例外のまま終えると、Claude Code は止めずに通す"""
    monkeypatch.syspath_prepend(str(HOOKS))
    import gate_shell

    def fail(text: str) -> Callable[..., typing.NoReturn]:
        def raises(*args: object) -> typing.NoReturn:
            raise RuntimeError(text)
        return raises
    with swap(gate_shell, gate_shell.keep_traceback)(lambda: None):
        gate_shell.run(fail("main"), lambda why: "failed: " + why, fail("deny"))
    answer = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert answer["permissionDecision"] == "deny" and "failed: main" in answer["permissionDecisionReason"]
