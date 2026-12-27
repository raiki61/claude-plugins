"""gates のフックの試験の部品: フックを本物と同じく別のプロセスで起動し、PreToolUse の入力（JSON）を渡して、出た JSON を読む。

- Desk: 1 つの設定の置き場（CLAUDE_CONFIG_DIR）で、フックを何度でも起動する机。読み手（claude -p）と gh は代役（hook_tools.py）に替え、
  読み手に届いた字を覚える
- Shown: フックが出した物。決め（SILENT・PASS・DENY）と、書き手に見える文と、読み手に届いた字
- Case と、その作り（stops・refused・passes・reads・silent）: 投稿のコマンド 1 本と期待の表の 1 行。was は試験の名前（pytest の id）
- load・load_gate: フックのファイルをモジュールとして読む（中の関数と定数を見る試験が使う）

コマンドの字の «BODY» などは、起動の前に WORDS と試験の置き場のパスで置き換える（fill）。印の形は、シェルの字にも本文にも現れない。
"""
import dataclasses
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import types
import typing
from collections.abc import Iterable, Mapping, Sequence

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
HOOKS = REPO / "gates" / "hooks"

SILENT, PASS, DENY = "何も出さない", "通して知らせる", "止める"

# 試験を回す側の環境で答えを変えない: ゲートが見る名前は継がせず、要る試験が自分で渡す
OWN = ("COLDREAD_", "GIT_", "GH_REPO", "CLAUDE_", "ANTHROPIC_", "WORKS_", "STUB_")

BODY = "これは検査対象の本文です。" * 20   # 投稿のゲートが読み手に回す長さ（200 字）を超える
PAD = "x" * 420
WORDS = {"BODY": BODY, "PAD": PAD, "LONG": BODY + " " + PAD}
POST = """gh issue comment 1 --body-file - <<'EOF'
«BODY»
«PAD»
EOF"""   # どの試験でもよいときの投稿

Places = Mapping[str, str] | Iterable[tuple[str, str]]   # 印の名前と、置き換える字
Env = Sequence[tuple[str, str]]                          # フックの環境に足す (名前, 値)
Gh = Mapping[str, str | Mapping[str, str]]               # gh の代役の表: 空白でつないだ引数 → 答えの字か {"here": <名前>}（hook_tools.py の gh）


def _of_a_plugin(module: types.ModuleType) -> bool:
    """このリポジトリの、試験でない所から読んだモジュールか"""
    places = [pathlib.Path(place) for place in (getattr(module, "__file__", None), *getattr(module, "__path__", ())) if place]
    return any(place.is_relative_to(REPO) and "tests" not in place.relative_to(REPO).parts for place in places)


def load(path: pathlib.Path, name: str | None = None) -> types.ModuleType:
    """path の Python のファイルを、新しいモジュールとして読む。前に読んだプラグインの部品は忘れさせる——プラグインは 1 つずつ配られ、
    別のプラグインが同じ名前の部品（vendor など）を持つので、1 つのプロセスで続けて読むと、前の物を使い回して取り違える"""
    for loaded in [loaded for loaded, module in list(sys.modules.items()) if _of_a_plugin(module)]:
        del sys.modules[loaded]
    spec = importlib.util.spec_from_file_location(name or path.stem.replace("-", "_"), path)
    assert spec and spec.loader, "Python のファイルとして読めない: %s" % path
    module = importlib.util.module_from_spec(spec)
    # dataclass は、定義するモジュールを sys.modules から引く（https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly ）
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_gate(monkeypatch: pytest.MonkeyPatch, config: pathlib.Path) -> types.ModuleType:
    """投稿の初見読みのゲート（coldread-gate.py）を、設定の置き場を config にして読む（部品は入口が読み直す）"""
    for name in [name for name in os.environ if name.startswith(OWN)]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setattr(sys, "path", list(sys.path))   # 入口が頭に足す hooks/ を、試験の後に戻す
    return load(HOOKS / "coldread-gate.py")


def fill(text: str, places: Places = ()) -> str:
    """text の «名前» を、WORDS と places の字に置き換える"""
    for name, value in {**WORDS, **dict(places)}.items():
        text = text.replace("«%s»" % name, value)
    assert "«" not in text, "置き換えていない印が残った: %s" % text
    return text


def shell_path(path: str | os.PathLike[str]) -> str:
    """path を、Claude Code の Bash が書く形にする（Windows の Git Bash は /c/Users/… と書き、フックが元の形に直して読む）"""
    if os.name != "nt":
        return str(path)
    got = subprocess.run([shutil.which("cygpath") or "cygpath", "-u", str(path)], capture_output=True, encoding="utf-8", check=True)
    return got.stdout.strip()


# ---- 読み手の代役の答え ----
_REPLY = load(REPO / "tests" / "coldread-reply.py")


@dataclasses.dataclass(frozen=True)
class Reader:
    """読み手の代役: 標準出力に出す答えと、終わりの値"""
    out: bytes
    code: int = 0


def says(*findings: str) -> Reader:
    """指摘 findings（tests/coldread-reply.py の KIND=TEXT の形）を返す読み手"""
    return Reader(_REPLY.encoded(list(findings)))


CLEAN = says()
STUCK = says("stuck=F3 が何か本文で解決できない", "question=期限はいつか")
DOWN = Reader(b"", 1)

DENIED = "がこの本文で詰まった("   # 読み手の詰まりで止めたときにだけ出る句
PASSED = "検査を通過"
UNREADABLE = "取り出せない"         # 本文を取り出せずに止めた
UNPARSED = "解析できない"
CANNOT_START = "coldreader(文脈ゼロの読み手)の起動に失敗"


@dataclasses.dataclass(frozen=True)
class Case:
    """投稿のコマンド 1 本と、フックに求める答え。reader が None の行は、読み手を起動しないことも求める"""
    was: str
    command: str
    want: str
    text: str = ""
    reader: Reader | None = None
    sees: tuple[str, ...] = ()    # 読み手に届くはずの字
    hides: tuple[str, ...] = ()   # 読み手に届いてはならない字
    gh: Gh | None = None          # None なら、どの呼び方も失敗する
    cwd: str = ""
    env: Env = ()


class Rest(typing.TypedDict, total=False):
    """表の行の作り（stops・reads など）が、Case にそのまま渡す残りのフィールド"""
    hides: tuple[str, ...]
    gh: Gh
    cwd: str
    env: Env


class More(Rest, total=False):
    """読み手に届く字も、そのまま渡す作りの分（reads は位置引数で受ける）"""
    sees: tuple[str, ...]


def stops(was: str, command: str, text: str = DENIED, reader: Reader = STUCK, **more: typing.Unpack[More]) -> Case:
    """読み手が読み、その答えで止める"""
    return Case(was, command, DENY, text, reader, **more)


def refused(was: str, command: str, text: str = UNREADABLE, **more: typing.Unpack[More]) -> Case:
    """読み手を起動せずに止める"""
    return Case(was, command, DENY, text, **more)


def passes(was: str, command: str, text: str = PASSED, reader: Reader = CLEAN, **more: typing.Unpack[More]) -> Case:
    """読み手が読み、通す"""
    return Case(was, command, PASS, text, reader, **more)


def reads(was: str, command: str, *marks: str, **more: typing.Unpack[Rest]) -> Case:
    """読み手に marks が届く（答えは指摘ゼロなので通る）"""
    return passes(was, command, sees=marks, **more)


def silent(was: str, command: str, **more: typing.Unpack[More]) -> Case:
    """投稿でないか短いので、読み手を起動せず、何も出さずに通す"""
    return Case(was, command, SILENT, **more)


@dataclasses.dataclass(frozen=True)
class Shown:
    """フックが出した物"""
    want: str
    text: str                    # 止めた理由か、通したときの知らせ
    out: dict[str, typing.Any]   # 標準出力の JSON（何も出さなければ空）
    prompts: tuple[str, ...]     # 読み手に届いた依頼文と本文（起動ごとに 1 つ）
    err: str


def judge(case: Case, shown: Shown) -> None:
    """フックが出した物が、表の行の求めるとおりかを確かめる"""
    told = "%s\n--- 出た物\n%s\n--- 標準エラー\n%s" % (case.was, shown.text, shown.err)
    assert shown.want == case.want, told
    assert case.text in shown.text, told
    assert bool(shown.prompts) == (case.reader is not None), "読み手の起動の有無が違う: %s" % told
    for mark in case.sees:
        assert mark in shown.prompts[-1], "読み手に %r が届いていない: %s" % (mark, told)
    for mark in case.hides:
        assert mark not in shown.prompts[-1], "読み手に %r が届いた: %s" % (mark, told)


class Desk:
    """1 つの設定の置き場で、フックを起動する机"""

    def __init__(self, folder: pathlib.Path) -> None:
        self.config, self.stubs = folder / "config", folder / "stubs"
        self.config.mkdir(parents=True)
        self.stubs.mkdir()

    def run(self, hook: str | os.PathLike[str], stdin: bytes, *args: str, env: Env = (), cwd: str | os.PathLike[str] = REPO) -> Shown:
        """フック hook（gates/hooks/ の下の名前かパス）に stdin の bytes を渡して起動し、出た物を読む"""
        base = {k: v for k, v in os.environ.items() if not k.startswith(OWN)}
        base.update(CLAUDE_CONFIG_DIR=str(self.config), STUB_DIR=str(self.stubs), STUB_PY=pathlib.Path(sys.executable).as_posix(),
                    STUB_TOOL=(HERE / "hook_tools.py").as_posix(), COLDREAD_READER_CMD='"$STUB_PY" "$STUB_TOOL" reader',
                    COLDREAD_GH_CMD='"$STUB_PY" "$STUB_TOOL" gh "$@"', **dict(env))
        for old in self.stubs.glob("prompt-*"):
            old.unlink()
        got = subprocess.run([sys.executable, str(HOOKS / hook), *args], input=stdin, capture_output=True, env=base, cwd=cwd)
        err = got.stderr.decode("utf-8", "replace")
        assert got.returncode == 0, "フックが %d で終わった: %s" % (got.returncode, err)
        prompts = tuple(p.read_bytes().decode("utf-8") for p in sorted(self.stubs.glob("prompt-*")))
        return _shown(got.stdout.decode("utf-8"), prompts, err)

    def answers(self, reader: Reader | None = None, gh: Gh | None = None) -> None:
        """読み手と gh の代役の答えを決める。reader が None なら読み手は失敗し、gh が None ならどの呼び方も失敗する"""
        reader = reader or DOWN
        (self.stubs / "reply").write_bytes(reader.out)
        (self.stubs / "exit").write_text(str(reader.code), encoding="ascii")
        (self.stubs / "gh.json").write_text(json.dumps(gh or {}), encoding="utf-8")

    def post(self, command: str, reader: Reader | None = None, gh: Gh | None = None, session: str | None = None, cwd: str | None = None,
             env: Env = (), gate: str | os.PathLike[str] = HOOKS / "coldread-gate.py") -> Shown:
        """投稿のゲートに Bash のコマンドを渡す。session を渡さなければ、起動ごとに別の会話にする（同じ会話の書き直しは前の回を引き継ぐ）。
        gate は、ゲートの写しを起動するときのパス"""
        self.answers(reader, gh)
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": session or os.urandom(8).hex()}
        return self.run(gate, _encoded({**payload, **({"cwd": cwd} if cwd else {})}), env=env)

    def send_to(self, command: str, cwd: str, gh: Gh | None = None, env: Env = (), started_in: str | os.PathLike[str] = REPO) -> Shown:
        """宛先のゲートに Bash のコマンドを渡す"""
        self.answers(gh=gh)
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
        return self.run("dest-gate.py", _encoded(payload), env=env, cwd=started_in)

    def log(self, name: str) -> list[str]:
        """投稿のゲートの記録 name の行（無ければ赤）"""
        return (self.config / "coldread-gate" / name).read_text(encoding="utf-8").splitlines()


def _encoded(payload: Mapping[str, object]) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _shown(out: str, prompts: tuple[str, ...], err: str) -> Shown:
    if not out.strip():
        return Shown(SILENT, "", {}, prompts, err)
    got = json.loads(out)
    answer = got["hookSpecificOutput"]
    if "permissionDecision" in answer:
        assert answer["permissionDecision"] == "deny", out
        return Shown(DENY, answer["permissionDecisionReason"], got, prompts, err)
    return Shown(PASS, answer["additionalContext"], got, prompts, err)
