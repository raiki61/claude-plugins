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


def _of_a_plugin(module):
    """このリポジトリの、試験でない所から読んだモジュールか"""
    places = [pathlib.Path(place) for place in (getattr(module, "__file__", None), *getattr(module, "__path__", ())) if place]
    return any(place.is_relative_to(REPO) and "tests" not in place.relative_to(REPO).parts for place in places)


def load(path, name=None):
    """path の Python のファイルを、新しいモジュールとして読む。前に読んだプラグインの部品は忘れさせる——プラグインは 1 つずつ配られ、
    別のプラグインが同じ名前の部品（vendor など）を持つので、1 つのプロセスで続けて読むと、前の物を使い回して取り違える"""
    for loaded in [loaded for loaded, module in list(sys.modules.items()) if _of_a_plugin(module)]:
        del sys.modules[loaded]
    spec = importlib.util.spec_from_file_location(name or path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    # dataclass は、定義するモジュールを sys.modules から引く（https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly ）
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_gate(monkeypatch, config):
    """投稿の初見読みのゲート（coldread-gate.py）を、設定の置き場を config にして読む（部品は入口が読み直す）"""
    for name in [name for name in os.environ if name.startswith(OWN)]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setattr(sys, "path", list(sys.path))   # 入口が頭に足す hooks/ を、試験の後に戻す
    return load(HOOKS / "coldread-gate.py")


def fill(text, places=()):
    """text の «名前» を、WORDS と places の字に置き換える"""
    for name, value in {**WORDS, **dict(places)}.items():
        text = text.replace("«%s»" % name, value)
    assert "«" not in text, "置き換えていない印が残った: %s" % text
    return text


def shell_path(path):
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


def says(*findings):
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
    sees: tuple = ()     # 読み手に届くはずの字
    hides: tuple = ()    # 読み手に届いてはならない字
    gh: object = None    # gh の代役の表（None なら、どの呼び方も失敗する）
    cwd: str = ""
    env: tuple = ()      # フックの環境に足す (名前, 値)


def stops(was, command, text=DENIED, reader=STUCK, **more):
    """読み手が読み、その答えで止める"""
    return Case(was, command, DENY, text, reader, **more)


def refused(was, command, text=UNREADABLE, **more):
    """読み手を起動せずに止める"""
    return Case(was, command, DENY, text, **more)


def passes(was, command, text=PASSED, reader=CLEAN, **more):
    """読み手が読み、通す"""
    return Case(was, command, PASS, text, reader, **more)


def reads(was, command, *marks, **more):
    """読み手に marks が届く（答えは指摘ゼロなので通る）"""
    return passes(was, command, sees=marks, **more)


def silent(was, command, **more):
    """投稿でないか短いので、読み手を起動せず、何も出さずに通す"""
    return Case(was, command, SILENT, **more)


@dataclasses.dataclass(frozen=True)
class Shown:
    """フックが出した物"""
    want: str
    text: str        # 止めた理由か、通したときの知らせ
    out: object      # 標準出力の JSON（何も出さなければ None）
    prompts: tuple   # 読み手に届いた依頼文と本文（起動ごとに 1 つ）
    err: str


def judge(case, shown):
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

    def __init__(self, folder):
        self.config, self.stubs = folder / "config", folder / "stubs"
        self.config.mkdir(parents=True)
        self.stubs.mkdir()

    def run(self, hook, stdin, *args, env=(), cwd=REPO):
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

    def answers(self, reader=None, gh=None):
        """読み手と gh の代役の答えを決める。reader が None なら読み手は失敗し、gh が None ならどの呼び方も失敗する"""
        reader = reader or DOWN
        (self.stubs / "reply").write_bytes(reader.out)
        (self.stubs / "exit").write_text(str(reader.code), encoding="ascii")
        (self.stubs / "gh.json").write_text(json.dumps(gh or {}), encoding="utf-8")

    def post(self, command, reader=None, gh=None, session=None, cwd=None, env=(), gate=HOOKS / "coldread-gate.py"):
        """投稿のゲートに Bash のコマンドを渡す。session を渡さなければ、起動ごとに別の会話にする（同じ会話の書き直しは前の回を引き継ぐ）。
        gate は、ゲートの写しを起動するときのパス"""
        self.answers(reader, gh)
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "session_id": session or os.urandom(8).hex()}
        return self.run(gate, _encoded({**payload, **({"cwd": cwd} if cwd else {})}), env=env)

    def send_to(self, command, cwd, gh=None, env=(), started_in=REPO):
        """宛先のゲートに Bash のコマンドを渡す"""
        self.answers(gh=gh)
        payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
        return self.run("dest-gate.py", _encoded(payload), env=env, cwd=started_in)

    def log(self, name):
        """投稿のゲートの記録 name の行（無ければ赤）"""
        return (self.config / "coldread-gate" / name).read_text(encoding="utf-8").splitlines()


def _encoded(payload):
    return json.dumps(payload).encode("utf-8")


def _shown(out, prompts, err):
    if not out.strip():
        return Shown(SILENT, "", None, prompts, err)
    got = json.loads(out)
    answer = got["hookSpecificOutput"]
    if "permissionDecision" in answer:
        assert answer["permissionDecision"] == "deny", out
        return Shown(DENY, answer["permissionDecisionReason"], got, prompts, err)
    return Shown(PASS, answer["additionalContext"], got, prompts, err)
