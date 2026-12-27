#!/usr/bin/env python3
"""scripts/spread-plugins.py（役「配布」のツール。本体は scripts/spread_run.py）を、claude・herdr・git を偽物の runner にして回す。

使い方: python3 tests/spread-plugins-case.py <場合>
- only-company-talks: /reload-plugins は部署と窓口の会話（company.role の在る場所）にだけ打ち、入力フィールドに字の在る会話とローカルの
  設定で除いた作業場は飛ばす（薄字の候補だけの入力フィールドは空と見て打つ）。入っている自分の marketplace のプラグインだけ更新する
- bad-config: 設定の accounts と skip に形の違う物が混ざれば、黙って飛ばさずに 2 で止める
- entry: 入口 scripts/spread-plugins.py を起動すると本体が回り、本体の終了の値で終わる（読めない入力を渡すので、何も配らない）
- failure-is-nonzero: 1 つでも失敗したら 1 で終わる（works-dispatch が AI の部署に回す）。marketplace の更新は落ちたら 1 回だけ打ち直し、
  それでも落ちても入った版が全部メインブランチとそろえば失敗に数えない。プラグインの更新が落ちたアカウントは 1 回だけ配り直す
- local-accounts: ローカルの設定の accounts（部署を起動しないアカウント）にも配り、works-dispatch の設定と同じ設定のフォルダは 1 回だけ
- broken-copy: 更新が 0 で終わっても、入った写しに .claude-plugin/plugin.json が無いか、版がメインブランチ（origin/main）とそろわなければ
  失敗に数え（version の無いプラグインは commit の SHA の頭 12 字で比べ、main の commit とフォルダを最後に触った commit のどちらでも済）、失敗の行を出力の終わりに並べ直す。メインブランチの版を読めなくても失敗に数える。メインブランチは全アカウントに配った後に読み、
  版のずれたアカウントだけ 1 回配り直して照合し直す（配る間にメインブランチが進んだとき）
- mend-clone: marketplace の clone の作業ツリーから消えたファイルが在れば、プラグインの更新の前に戻す。clone の置き場が無いとき
  （別の会話が取り直している間）は失敗に数えずに進む
- real-shapes: claude plugin list --json と herdr pane list の実物から採った見本（tests/fixtures/spread-plugins/）で、使うフィールドが
  読めて配れる（Claude Code 2.1.303・herdr 0.9.3 で採った。版が上がって形が変わったら採り直す）
- install-missing: marketplace の clone に載っているのに入っていないプラグインは claude plugin install で入れ、入れた写しと版も
  照合する（ローカルの設定の no_install の物は入れない）。入っているのに clone の一覧に無い物（marketplace から外した物）は update しない。入っている物を読めないときは入れない。clone の一覧の形が違えば失敗に数える
- prune-unused: 配った後の古い版の片付け（scripts/spread_prune.py）は、前の版の印から 1 時間を超え、生きている会話のいま読む版でなく、
  どのプロセスも場所を持たない版だけを消す（終わった会話・pid の使い回し・より新しい版へ移った会話の印は使用中と見ない。書きかけの印も見る）。
  空打ちは消さず、印を読めない版の在るプラグインは 1 つも消さない。前の回の消しかけの残りも消す。/proc の無い OS では消さずに 1 行出す
- shape-changed: 外のツールの形が変わったら（id の名前・この marketplace の物が 0 件・claude の窓が 0 件・知らない状態）、何も
  更新せずに「配った」と出さず、失敗に数える
"""

import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import typing
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import spread_account  # noqa: E402
import spread_procs  # noqa: E402
import spread_prune  # noqa: E402
import spread_run  # noqa: E402
from spread_config import Target  # noqa: E402
from spread_steps import Runner  # noqa: E402
from spread_types import PruneStep, Step  # noqa: E402

if typing.TYPE_CHECKING:
    from kit.cmdrun import Runner as HerdrRunner

RULE = "─" * 20
EMPTY = f"{RULE}\n❯ \n{RULE}\n"
TYPED = f"{RULE}\n❯ 打ちかけ\n{RULE}\n"
SUGGESTED = f"{RULE}\n❯ \x1b[2m消していいよ\x1b[22m\n{RULE}\n"   # Claude Code が薄字で出す次の文の候補（打った字ではない）
MARKET = spread_run.marketplace_name()


def plugin_dir(whole: bool = True) -> str:
    d = pathlib.Path(tempfile.mkdtemp())
    if whole:
        (d / ".claude-plugin").mkdir()
        (d / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    return str(d)


FIXTURES = ROOT / "tests" / "fixtures" / "spread-plugins"
SHA = object()   # world の main に渡す、メインブランチの plugin.json に version が無い印（版は commit の SHA。ADR 0078）
HEAD = "1234567890ab" + "c" * 28     # origin/main の commit
FOLDER = "abcdef012345" + "d" * 28   # origin/main でプラグインのフォルダを最後に触った commit


Row = dict[str, typing.Any]   # JSON の object 1 つ
DEFAULT_PANES: list[Row] = [{"pane_id": "a:1", "workspace_id": "a", "agent": "claude", "agent_status": "idle", "cwd": "/dept"},
                 {"pane_id": "b:1", "workspace_id": "b", "agent": "claude", "agent_status": "idle", "cwd": "/mine"},
                 {"pane_id": "c:1", "workspace_id": "c", "agent": "claude", "agent_status": "done", "cwd": "/typed"},
                 {"pane_id": "d:1", "workspace_id": "d", "agent": "claude", "agent_status": "idle", "cwd": "/skipped"},
                 {"pane_id": "e:1", "workspace_id": "e", "agent": None, "cwd": "/dept"},
                 {"pane_id": "f:1", "workspace_id": "f", "agent": "claude", "agent_status": "working", "cwd": "/busy"},
                 {"pane_id": "g:1", "workspace_id": "g", "agent": "claude", "agent_status": "idle", "cwd": "/suggested"}]
LABELS = {"a": "割り振り", "b": "作業の会話", "c": "点検", "d": "plugins1", "e": "シェル", "f": "説明書", "g": "見渡し"}


Env = Mapping[str, str] | None
Answer = tuple[int, str]                       # (終了の値, 出力)
Call = tuple[list[typing.Any], object]         # 打った argv と、そのときの設定のフォルダ（片付けの偽物は (["prune", 空打ちか], アカウントの並び)）
Listed = Callable[[str, str], list[Row]]       # (入った場所, 入った版) → claude plugin list --json の並び
Version = str | Callable[[int], str]           # 入った版か、plugin update を打った数から版を返す関数


class FakeWorld:
    """claude・herdr・git の偽物の runner。呼ばれた argv を順に calls に記録し、コマンドの種類ごとの段に回す。"""

    def __init__(self, fail: Collection[str], installed: str, gone: str, version: Version, main: object, flaky: Collection[str], listed: Listed | None, panes: list[Row], offered: list[str] | None) -> None:
        self.calls: list[Call] = []
        self.fail, self.installed, self.gone, self.version = fail, installed, gone, version
        self.main, self.flaky, self.listed, self.panes, self.offered = main, flaky, listed, panes, offered

    def __call__(self, argv: list[str], env: Env = None) -> Answer:
        self.calls.append((argv, (env or {}).get("CLAUDE_CONFIG_DIR")))
        for step in (self._clone_offered, self._plugin_list, self._marketplace_list, self._claude, self._herdr,
                     self._root_git, self._clone_git, self._work_git):
            got = step(argv, env)
            if got is not None:
                return got
        raise AssertionError(argv)

    def _clone_offered(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:4] != ["git", "-C", "/m/mine", "show"]:
            return None
        assert argv[4] == "HEAD:.claude-plugin/marketplace.json", argv
        if self.offered is not None:
            return 0, json.dumps({"plugins": [{"name": n, "source": f"./{n}"} for n in self.offered]})
        code, out = self(["claude", "plugin", "list", "--json"], env)
        self.calls.pop()
        return 0, json.dumps({"plugins": [{"name": p["id"].rsplit("@", 1)[0]} for p in json.loads(out)
                                          if p.get("id", "").endswith("@" + MARKET) and p.get("scope") == "user"]})

    def _plugin_list(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:3] != ["claude", "plugin", "list"]:
            return None
        v = self.version(sum(1 for a, e in self.calls if a[:3] == ["claude", "plugin", "update"] and e == (env or {}).get(
            "CLAUDE_CONFIG_DIR"))) if callable(self.version) else self.version
        if self.listed:
            return 0, json.dumps(self.listed(self.installed, v))
        return 0, json.dumps([{"id": f"a@{MARKET}", "scope": "user", "installPath": self.installed, "version": v},
                              {"id": "x@other", "scope": "user"}, {"id": f"p@{MARKET}", "scope": "project"}])

    def _marketplace_list(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:4] != ["claude", "plugin", "marketplace", "list"]:
            return None
        return 0, json.dumps([{"name": "other", "installLocation": "/m/other"},
                              {"name": MARKET, "installLocation": "/m/mine"}])

    def _claude(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:1] != ["claude"]:
            return None
        line = " ".join(argv)
        first = line in self.flaky and sum(1 for a, _ in self.calls if " ".join(a) == line) == 1
        return (1, "network") if line in self.fail or first else (0, "")

    def _herdr(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:3] == ["herdr", "workspace", "list"]:
            return 0, json.dumps({"result": {"workspaces": [{"workspace_id": k, "label": v} for k, v in LABELS.items()]}})
        if argv[:3] == ["herdr", "pane", "list"]:
            return 0, json.dumps({"result": {"panes": self.panes}})
        if argv[:3] == ["herdr", "pane", "read"]:
            assert "--ansi" in argv, argv   # 薄字を見分けるには制御の字ごと読む
            return 0, {"c:1": TYPED, "g:1": SUGGESTED}.get(argv[3], EMPTY)
        if argv[:3] == ["herdr", "agent", "prompt"]:
            return 0, json.dumps({"result": {}})
        return None

    def _root_git(self, argv: list[str], env: Env) -> Answer | None:
        if not (argv[:2] == ["git", "-C"] and argv[2] == str(spread_run.ROOT)):
            return None
        if argv[3] == "fetch":
            return 0, ""
        if argv[3] == "show":
            return self._root_show(argv)
        if argv[3:] == ["rev-parse", "origin/main"]:
            return 0, HEAD + "\n"
        if argv[3:7] == ["log", "-1", "--format=%H", "origin/main"]:
            assert argv[7:8] == ["--"] and argv[8] in ("a", "gone", "attention"), argv
            return 0, FOLDER + "\n"
        return None

    def _root_show(self, argv: list[str]) -> Answer:
        if self.main is None:
            return 128, "fatal: invalid object name 'origin/main'"
        if argv[4] == "origin/main:.claude-plugin/marketplace.json":
            return 0, json.dumps({"plugins": [{"name": "a", "source": "./a"}, {"name": "gone", "source": "./gone"},
                                              {"name": "attention", "source": "./attention"},
                                              # ほかのリポジトリを指す項目は版を照合しない（plugin.json を読みに来れば下の AssertionError で落ちる）
                                              {"name": "elsewhere", "source": {"source": "github", "repo": "o/elsewhere"}}]})
        if argv[4] in ("origin/main:a/.claude-plugin/plugin.json", "origin/main:gone/.claude-plugin/plugin.json",
                       "origin/main:attention/.claude-plugin/plugin.json"):
            return 0, json.dumps({} if self.main == SHA else {"version": self.main})
        raise AssertionError(argv)

    def _clone_git(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:4] == ["git", "-C", "/m/mine", "ls-files"]:
            return 0, self.gone
        if argv[:4] == ["git", "-C", "/m/mine", "checkout"]:
            return 0, ""
        return None

    def _work_git(self, argv: list[str], env: Env) -> Answer | None:
        if argv[:1] != ["git"]:
            return None
        return (0, "作業\n") if argv[2] in ("/dept", "/typed", "/skipped", "/busy", "/suggested") else (1, "")


def world(fail: Collection[str] = (), installed: str | None = None, gone: str = "", version: Version = "1.0.0", main: object = "1.0.0", flaky: Collection[str] = (), listed: Listed | None = None, panes: list[Row] | None = None, offered: list[str] | None = None) -> tuple[FakeWorld, list[Call]]:
    """(runner, 打ったコマンドの並び)。flaky は最初の 1 回だけ落ちるコマンド。installed は入った写しの場所（省けば plugin.json の在る場所）、gone は clone から消えたファイル。
    version は入った版（関数なら、その設定のフォルダで打った plugin update の数から版を返す）、main はメインブランチ（origin/main）の
    plugin.json の版（None ならメインブランチを読めない。SHA なら version が無く、版は commit の SHA の頭 12 字）。listed は claude plugin list --json の並びを返す関数（入った場所と版を受ける）、
    panes は herdr pane list の窓の並び（どちらも省けば手で書いた見本）。offered は marketplace の clone に載っている
    プラグインの名前の並び（省けば、claude plugin list --json に user の scope で入っている物と同じ。入っていない物が無い）。"""
    runner = FakeWorld(fail, installed or plugin_dir(), gone, version, main, flaky, listed,
                       panes if panes is not None else list(DEFAULT_PANES), offered)
    return runner, runner.calls


def herdr_runner(runner: Runner) -> "HerdrRunner":
    """偽物の runner（(終了の値, 出力)）を、works-dispatch の herdr の口が呼ぶ形（argv → CompletedProcess）にする。"""
    def call(argv: Sequence[str], env: Env = None) -> subprocess.CompletedProcess[str]:
        code, out = runner(list(argv), env)
        return subprocess.CompletedProcess(argv, code, stdout=out, stderr="")
    return call


def run(runner: Runner, value: Row, local: str = 'skip = ["plugins1"]\n', calls: list[Call] | None = None) -> tuple[int, str]:
    """配るツールを回す。古い版の片付け（spread_prune）は本物の置き場に触らないよう偽物にし、calls が在れば呼ばれた形を
    (["prune", 空打ちか], アカウントの並び) で足す（読み直しの後に呼ぶかを順で見る）。"""
    def prune(accs: Iterable[Target], dry: bool) -> list[Step]:
        if calls is not None:
            calls.append((["prune", dry], accs))
        return []
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "dispatch.toml").write_text('accounts = [{ name = "main", command = "claude" },'
                                     ' { name = "p1", command = "claude-p1", config_dir = "/c/p1" }]\n', encoding="utf-8")
    (d / "spread.toml").write_text(local, encoding="utf-8")
    out = io.StringIO()
    old = sys.stdout
    sys.stdout = out
    try:
        rc = spread_run.main(io.StringIO(json.dumps(value)), runner, {"WORKS_DISPATCH_CONFIG": str(d / "dispatch.toml")},
                     str(d / "spread.toml"), herdr_runner(runner), prune)
    finally:
        sys.stdout = old
    return rc, out.getvalue()


def only_company_talks() -> None:
    runner, calls = world()
    rc, out = run(runner, {}, calls=calls)
    assert rc == 0, out
    pruned = [(a, env) for a, env in calls if a[0] == "prune"]
    assert pruned == [(["prune", False], [("main", None), ("p1", "/c/p1")])] and calls[-1][0][0] == "prune", calls   # 配った全アカウントを、読み直しの後に片付ける
    prompts = [a[3] for a, _ in calls if a[:3] == ["herdr", "agent", "prompt"]]
    assert prompts == ["a:1", "g:1"], prompts   # 手の空いた部署だけ（作業の会話・打ちかけ・ローカルの除外・会話の居ないペイン・ターンの途中は飛ばす。薄字の候補は打ちかけでない）
    updates = [(a[3], env) for a, env in calls if a[:3] == ["claude", "plugin", "update"]]
    assert updates == [(f"a@{MARKET}", None), (f"a@{MARKET}", "/c/p1")], updates
    assert "点検（c:1）: 入力フィールドに字が在るので飛ばす" in out and "plugins1（d:1）: ローカルの設定で除く" in out, out
    assert "説明書（f:1）: ターンの途中なので飛ばす（ターンの終わりに替わる）" in out, out
    assert not [a for a, _ in calls if a[:4] == ["herdr", "pane", "read", "f:1"]], calls   # ターンの途中の画面は読みもしない
    print("ONLY_COMPANY_TALKS_OK")


def bad_config() -> None:
    for local in ('skip = ["plugins1", 3]\n', 'accounts = ["p9"]\n', 'accounts = { name = "p9" }\n'):
        runner, calls = world()
        rc, out = run(runner, {}, local)
        assert rc == 2 and "止めた" in out and not calls, (local, rc, out)
    runner, calls = world()
    rc, out = run(runner, {}, 'accounts = [{ name = "p9", config_dir = 3 }]\n')
    assert rc == 2 and "止めた" in out and not calls, (rc, out)
    print("BAD_CONFIG_OK")


def entry() -> None:
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "spread-plugins.py")], input="[]", capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 2 and p.stdout and not p.stderr, p   # Python が入口を読めずに 2 で終わったときは、標準エラーに出る
    print("ENTRY_OK")


def _update_retries() -> None:
    runner, calls = world(fail={f"claude plugin update a@{MARKET}"})
    rc, out = run(runner, {})
    updates = [env for a, env in calls if a[:3] == ["claude", "plugin", "update"]]
    assert rc == 1 and "失敗 2 件" in out and updates == [None, "/c/p1", None, "/c/p1"], (rc, out, updates)   # 配り直してもなお落ちれば失敗
    runner, calls = world(flaky={f"claude plugin update a@{MARKET}"})   # 別の会話が clone を取り直している間に打った
    rc, out = run(runner, {})
    updates = [env for a, env in calls if a[:3] == ["claude", "plugin", "update"]]
    assert rc == 0 and updates == [None, "/c/p1", None], (rc, out, updates)   # 落ちたアカウントだけ 1 回配り直す
    runner, calls = world(flaky={f"claude plugin update a@{MARKET}"})
    def mid_clone(argv: list[str], env: Env = None, runner: Runner = runner, calls: list[Call] = calls) -> Answer:   # 取り直しの途中で clone の欠けも戻せなかった
        first = not [a for a, _ in calls if a[:4] == argv[:4]]
        if argv[:4] == ["git", "-C", "/m/mine", "ls-files"] and first:
            calls.append((argv, None))
            return 0, "a/.claude-plugin/plugin.json\n"
        if argv[:4] == ["git", "-C", "/m/mine", "checkout"] and first:
            calls.append((argv, None))
            return 1, "fatal: index.lock"
        return runner(argv, env)
    rc, out = run(mid_clone, {})
    assert rc == 0 and [a for a, _ in calls if a[:4] == ["git", "-C", "/m/mine", "checkout"]], (rc, out)   # 配り直して通れば、1 回目の clone の欠けの戻し損ねも数えない


def _marketplace_update_fails() -> None:
    runner, calls = world(fail={f"claude plugin marketplace update {MARKET}"}, version="0.9.0")
    rc, out = run(runner, {})
    tries = [a for a, _ in calls if a[:4] == ["claude", "plugin", "marketplace", "update"]]
    assert rc == 1 and "- main: claude plugin marketplace update" in out and len(tries) == 8, (rc, out, tries)   # 打ち直しても落ち、版も古ければ失敗（配り直しを含めアカウントごとに 2 回まで）
    runner, calls = world(fail={f"claude plugin marketplace update {MARKET}"})   # 別の会話が先に取り直して版はそろった
    rc, out = run(runner, {}, local='skip = ["plugins1"]\nno_install = ["gone", "attention"]\n')
    tries = [a for a, _ in calls if a[:4] == ["claude", "plugin", "marketplace", "update"]]
    assert rc == 0 and len(tries) == 4 and "main: marketplace の更新は落ちたが、入った版は main とそろったので失敗に数えない" in out, (rc, out, tries)
    # 入った版がそろっても、main に在るのに入っていない物（更新の落ちた clone は main で足した物を載せない）が在れば失敗のまま
    runner, calls = world(fail={f"claude plugin marketplace update {MARKET}"})
    rc, out = run(runner, {})
    assert rc == 1 and "- main: claude plugin marketplace update" in out and "gone@" in out and "attention@" in out, (rc, out)


def _marketplace_update_unconfirmed() -> None:
    runner, _ = world(fail={f"claude plugin marketplace update {MARKET}"})
    def stale(argv: list[str], env: Env = None) -> Answer:   # fetch が落ちるとローカルの origin/main は古いかもしれず、そろったと言えない
        return (1, "network") if argv[:2] == ["git", "-C"] and argv[3:4] == ["fetch"] else runner(argv, env)
    rc, out = run(stale, {}, local='skip = ["plugins1"]\nno_install = ["gone", "attention"]\n')
    assert rc == 1 and "- main: claude plugin marketplace update" in out, (rc, out)
    runner, _ = world(fail={f"claude plugin marketplace update {MARKET}"})
    def twin(argv: list[str], env: Env = None) -> Answer:   # 同じ名前で設定のフォルダの違うアカウントは、別に数える（片方の入った物で、もう片方の欠けを隠さない）
        code, out = runner(argv, env)
        if argv[:3] == ["claude", "plugin", "list"] and (env or {}).get("CLAUDE_CONFIG_DIR") != "/c/twin":
            got = json.loads(out)
            out = json.dumps(got + [dict(got[0], id=f"gone@{MARKET}")])
        return code, out
    rc, out = run(twin, {}, local='skip = ["plugins1"]\nno_install = ["attention"]\n'
                  'accounts = [{ name = "main", config_dir = "/c/twin" }]\n')
    assert rc == 1 and "main（/c/twin）: marketplace の更新が落ち、main に在る gone@" in out, (rc, out)
    assert "main: marketplace の更新は落ちたが、入った版は main とそろった" in out, (rc, out)
    runner, _ = world(fail={f"claude plugin marketplace update {MARKET}"}, main=None)   # メインブランチを読めなければそろったと言えない
    rc, out = run(runner, {})
    assert rc == 1 and "- main: claude plugin marketplace update" in out, (rc, out)
    runner, calls = world(flaky={f"claude plugin marketplace update {MARKET}"})   # 別の会話の取り直しとぶつかった
    rc, out = run(runner, {})
    tries = [a for a, _ in calls if a[:4] == ["claude", "plugin", "marketplace", "update"]]
    assert rc == 0 and len(tries) == 3, (rc, out, tries)   # 落ちた 1 回だけ打ち直す


def _herdr_failures() -> None:
    for broken in ({"herdr", "pane", "list"}, {"herdr", "agent", "prompt"}):   # herdr が落ちても配った結果を出し、失敗に数える
        runner, _ = world()
        def failing(argv: list[str], env: Env = None, runner: Runner = runner, broken: set[str] = broken) -> Answer:
            return (1, "boom") if broken <= set(argv[:3]) else runner(argv, env)
        rc, out = run(failing, {})
        assert rc == 1 and "boom" in out.strip().splitlines()[-1], (broken, rc, out)


def failure_is_nonzero() -> None:
    _update_retries()
    _marketplace_update_fails()
    _marketplace_update_unconfirmed()
    _herdr_failures()
    print("FAILURE_IS_NONZERO_OK")


def local_accounts() -> None:
    runner, calls = world()
    rc, out = run(runner, {}, 'skip = ["plugins1"]\n'
                  'accounts = [{ name = "ollama", config_dir = "/c/ollama" }, { name = "p1", config_dir = "/c/p1/" }]\n')
    assert rc == 0, out
    updates = [(a[3], env) for a, env in calls if a[:3] == ["claude", "plugin", "update"]]
    assert updates == [(f"a@{MARKET}", None), (f"a@{MARKET}", "/c/p1"), (f"a@{MARKET}", "/c/ollama")], updates
    print("LOCAL_ACCOUNTS_OK")


def _failed_lines(out: str) -> list[str]:
    """出力の終わりに並べ直した「失敗 2 件」の、2 つの行。"""
    tail = out.strip().splitlines()
    assert tail[-3] == "失敗 2 件:", out
    return tail[-2:]


def _updates(calls: list[Call]) -> list[object]:
    """claude plugin update を打ったアカウントの設定のフォルダの並び。"""
    return [env for a, env in calls if a[:3] == ["claude", "plugin", "update"]]


def _reads_root(call: Call) -> bool:
    """メインブランチの版の読み（リポジトリのルートへの git）か。"""
    return call[0][:1] == ["git"] and call[0][2] == str(spread_run.ROOT)


def _copy_without_manifest() -> None:
    runner, _ = world(installed=plugin_dir(whole=False))
    rc, out = run(runner, {})
    assert rc == 1, (rc, out)
    assert all(x.startswith("- ") and "plugin.json が無い" in x for x in _failed_lines(out)), out
    assert f"claude plugin update a@{MARKET} 済" not in out, out


def _copy_of_old_version() -> None:
    runner, _ = world(version="1.0.0", main="1.1.0")   # 古い版が入った（marketplace の clone が古いままなど）
    rc, out = run(runner, {})
    assert rc == 1, (rc, out)
    assert all("版が main とそろわない: 入った版 1.0.0・main 1.1.0" in x for x in _failed_lines(out)), out
    runner, _ = world()   # 版がそろえば済
    rc, out = run(runner, {})
    assert rc == 0 and out.count(f"claude plugin update a@{MARKET} 済（1.0.0）") == 2, out


def _main_moves_while_spreading() -> None:
    runner, calls = world(version=lambda n: "1.1.0" if n >= 2 else "1.0.0", main="1.1.0")   # 配る間にメインブランチが進んだ
    rc, out = run(runner, {})
    assert rc == 0 and _updates(calls) == [None, "/c/p1", None, "/c/p1"], (rc, out, calls)   # ずれたアカウントだけ 1 回配り直す
    assert out.count(f"claude plugin update a@{MARKET} 済（1.1.0）") == 2, out
    runner, calls = world(version=lambda n: "1.1.0" if n >= 1 else "1.0.0", main="1.1.0")
    rc, out = run(runner, {})
    assert rc == 0 and len(_updates(calls)) == 2, out   # そろえば配り直さない


def _main_read_after_all_accounts() -> None:
    """メインブランチは全アカウントに配った後に読む（配る間にメインブランチへ入った版を、入った版が新しいのにそろわないと数えない）。"""
    runner, calls = world()
    run(runner, {})
    seq = [i for i, (a, _) in enumerate(calls) if a[:2] == ["claude", "plugin"] and a[2] in ("update", "marketplace")
           and "list" not in a]
    reads = [i for i, call in enumerate(calls) if _reads_root(call)]
    assert reads and min(reads) > max(seq), calls


def _copy_without_version() -> None:
    """version の無いプラグインは、main の commit とフォルダを最後に触った commit のどちらに合っても済。"""
    for got in (HEAD[:12], FOLDER[:12]):
        runner, _ = world(version=got, main=SHA)
        rc, out = run(runner, {})
        assert rc == 0 and out.count(f"claude plugin update a@{MARKET} 済（{got}）") == 2, out
    runner, _ = world(version="0123456789ab", main=SHA)   # どちらとも違えば（古い SHA が入った）失敗
    rc, out = run(runner, {})
    assert rc == 1, (rc, out)
    want = f"版が main とそろわない: 入った版 0123456789ab・main {min(HEAD[:12], FOLDER[:12])} か "
    assert all(want in x for x in _failed_lines(out)), out


def _main_unreadable() -> None:
    runner, _ = world(main=None)   # メインブランチの版を読めなければ、照合できないので失敗に数える
    rc, out = run(runner, {})
    assert rc == 1 and "main の版を読めない" in out.strip().splitlines()[-1], out
    runner, calls = world(main=None)
    rc, out = run(runner, {"dry_run": True})   # 空打ちではメインブランチを読みに行かない
    assert rc == 0 and not [call for call in calls if _reads_root(call)], out


def broken_copy() -> None:
    _copy_without_manifest()
    _copy_of_old_version()
    _main_moves_while_spreading()
    _main_read_after_all_accounts()
    _copy_without_version()
    _main_unreadable()
    print("BROKEN_COPY_OK")


def _mends_before_update() -> None:
    runner, calls = world(gone="attention/README.md\ntiers/README.md\n")
    rc, out = run(runner, {})
    assert rc == 0, out
    seq = [a for a, _ in calls if a[:1] == ["git"] and a[2] == "/m/mine" and a[3] != "show" or a[:3] == ["claude", "plugin", "update"]]
    assert seq[:3] == [["git", "-C", "/m/mine", "ls-files", "--deleted"], ["git", "-C", "/m/mine", "checkout", "--", "."],
                       ["claude", "plugin", "update", f"a@{MARKET}"]], seq   # 戻してから更新する
    assert "main: marketplace の clone の作業ツリーに 2 個のファイルが無いので戻す 済" in out, out


def _mends_only_when_needed() -> None:
    runner, calls = world()
    run(runner, {})
    assert not [a for a, _ in calls if a[:4] == ["git", "-C", "/m/mine", "checkout"]], calls   # 欠けが無ければ触らない
    runner, calls = world(gone="a\n")
    rc, out = run(runner, {"dry_run": True})
    assert rc == 0 and "無いので戻す（空打ち）" in out and not [a for a, _ in calls if "checkout" in a], out


def _clone_at(runner: Runner, where: str) -> Runner:
    """marketplace の clone の置き場が where で、そこで git が落ちる runner。ほかは runner に回す。"""
    def call(argv: list[str], env: Env = None) -> Answer:
        if argv[:4] == ["claude", "plugin", "marketplace", "list"]:
            return 0, json.dumps([{"name": MARKET, "installLocation": where}])
        if argv[:4] == ["git", "-C", where, "ls-files"]:
            return 128, f"fatal: cannot change to '{where}': No such file or directory"
        return runner(argv, env)
    return call


def _clone_unreadable(where: str, missing: bool, whole: bool) -> None:
    """置き場 where の clone の欠けを確かめられない回。missing は置き場が無いか、whole は入った写しが欠けていないか。"""
    runner, calls = world(installed=plugin_dir(whole=whole))
    rc, out = run(_clone_at(runner, where), {}, local='skip = ["plugins1"]\nno_install = ["gone", "attention"]\n')
    assert rc == (0 if missing and whole else 1), (where, out)
    assert ("clone が無いので欠けを確かめずに進む" in out) == missing, (where, out)
    assert ("clone の欠けを確かめられない 失敗" in out) != missing, (where, out)
    assert ("plugin.json が無い" in out) != whole, (where, out)   # 置き場が無くても欠けた写しは失敗に数える
    assert _updates(calls), calls   # どちらでもプラグインの更新は打つ


def _clone_missing() -> None:
    """別の会話が取り直している間で clone の置き場が無いときは、失敗に数えずに進む。置き場が在って git が落ちたときは失敗に数える。"""
    gone = tempfile.mkdtemp()
    os.rmdir(gone)   # どの機械でも無い置き場
    _clone_unreadable(gone, missing=True, whole=True)
    _clone_unreadable(plugin_dir(), missing=False, whole=True)
    _clone_unreadable(gone, missing=True, whole=False)
    # clone が無い間は main で足したプラグインを入れられないので、main に在って入っていない物は失敗に数える
    runner, _ = world()
    rc, out = run(_clone_at(runner, gone), {})
    assert rc == 1 and "marketplace の clone が無く、main に在る" in out and "gone@" in out, out


def mend_clone() -> None:
    _mends_before_update()
    _mends_only_when_needed()
    _clone_missing()
    print("MEND_CLONE_OK")


def real_list(installed: str, version: str) -> list[Row]:
    """実物から採った claude plugin list --json の見本。この marketplace の 1 件の入った場所と版だけ、試験の物に替える。"""
    got: list[Row] = json.loads((FIXTURES / "claude-plugin-list.json").read_text(encoding="utf-8"))
    for p in got:
        if p["id"].endswith("@" + MARKET):
            p.update(installPath=installed, version=version)
    return got


def real_panes() -> list[Row]:
    """実物から採った herdr pane list の窓の並び（claude の手の空いた会話 1 つと、会話の居ない窓 1 つ）。"""
    panes: list[Row] = json.loads((FIXTURES / "herdr-pane-list.json").read_text(encoding="utf-8"))["result"]["panes"]
    return panes


def _company_at(runner: Runner, dept: str | None = None) -> Runner:
    """場所 dept の会話を部署と見る runner（省けば、どの場所も部署）。ほかは runner に回す。"""
    def call(argv: list[str], env: Env = None) -> Answer:
        if argv[:2] == ["git", "-C"] and dept in (None, argv[2]) and "company.role" in argv:
            return 0, "作業\n"
        return runner(argv, env)
    return call


def real_shapes() -> None:
    panes = real_panes()
    runner, calls = world(listed=real_list, panes=panes)
    rc, out = run(_company_at(runner, panes[0]["cwd"]), {})   # 見本の会話の場所を部署と見る
    assert rc == 0 and out.strip().endswith("配った"), out
    updates = [(a[3], env) for a, env in calls if a[:3] == ["claude", "plugin", "update"]]
    assert updates == [(f"attention@{MARKET}", None), (f"attention@{MARKET}", "/c/p1")], updates   # 別の marketplace・project の scope は触らない
    assert [a[3] for a, _ in calls if a[:3] == ["herdr", "agent", "prompt"]] == [panes[0]["pane_id"]], calls
    print("REAL_SHAPES_OK")


def _installs(calls: list[Call]) -> list[tuple[str, object]]:
    """claude plugin install を打った (プラグイン, アカウントの設定のフォルダ) の並び。"""
    return [(a[3], env) for a, env in calls if a[:3] == ["claude", "plugin", "install"]]


def _installs_new_plugin() -> None:
    new = plugin_dir()
    runner, calls = world(offered=["a", "new", "skipme"])
    def installing(argv: list[str], env: Env = None) -> Answer:   # 入れた後の一覧に、そのアカウントで入れた物が載る
        code, out = runner(argv, env)
        here = (env or {}).get("CLAUDE_CONFIG_DIR")
        if argv[:3] == ["claude", "plugin", "list"] and [e for _, e in _installs(calls) if e == here]:
            out = json.dumps(json.loads(out) + [{"id": f"new@{MARKET}", "scope": "user", "installPath": new, "version": "1.0.0"}])
        return code, out
    rc, out = run(installing, {}, 'skip = ["plugins1"]\nno_install = ["skipme"]\n')
    assert rc == 0, out
    assert _installs(calls) == [(f"new@{MARKET}", None), (f"new@{MARKET}", "/c/p1")], calls   # 入っている a と、除いた skipme は入れない
    assert out.count(f"claude plugin install new@{MARKET} 済（1.0.0）") == 2, out


def _withdrawn_not_updated() -> None:
    runner, calls = world(offered=["skipme"])   # marketplace から外した a は update しない（打つと「Plugin not found」で落ちる）
    rc, out = run(runner, {}, 'skip = ["plugins1"]\nno_install = ["skipme"]\n')
    assert rc == 0 and f"main: a@{MARKET} は marketplace の一覧から外れたので update しない" in out, out
    assert not _updates(calls), calls


def _dry_run_installs_nothing() -> None:
    runner, calls = world(offered=["a", "new"])
    rc, out = run(runner, {"dry_run": True})
    assert rc == 0 and f"main: claude plugin install new@{MARKET}（空打ち）" in out, out
    assert not _installs(calls), calls


def _install_fails() -> None:
    runner, _ = world(offered=["a", "new"], installed=plugin_dir(whole=False))   # 入れても写しが欠けていれば済と数えない
    rc, out = run(runner, {})
    assert rc == 1 and f"claude plugin install new@{MARKET} 失敗（入った写しに .claude-plugin/plugin.json が無い" in out, out
    runner, calls = world(offered=["a", "new"], fail={f"claude plugin install new@{MARKET}"})
    rc, out = run(runner, {})
    assert rc == 1 and [env for _, env in _installs(calls)] == [None, "/c/p1", None, "/c/p1"], (out, calls)   # 落ちたら 1 回だけ配り直す


def _installed_list_unreadable() -> None:
    runner, calls = world(listed=lambda installed, version: [{"plugin_id": f"a@{MARKET}", "scope": "user"}],
                          offered=["a", "new"])   # 入っている物を読めなければ、全部を入れ直さない
    rc, _ = run(runner, {})
    assert rc == 1 and not _installs(calls), calls


def _offered_by(runner: Runner) -> tuple[list[str], Step]:
    """アカウント main の、marketplace の一覧に載っているプラグインの名前と、読めなかったときの行。"""
    names, line = spread_account.Account("main", MARKET, {}, runner).offered()
    assert line is not None, names
    return names, line


def _offered_list_unreadable() -> None:
    runner, _ = world()
    def shapeless(argv: list[str], env: Env = None) -> Answer:
        return (0, json.dumps({"entries": []})) if argv[:4] == ["git", "-C", "/m/mine", "show"] else runner(argv, env)
    rc, out = run(shapeless, {})
    names, line = _offered_by(shapeless)
    assert rc == 1 and names == [] and line["failed"], out   # 一覧の形が違えば、入れずに失敗に数える
    names, line = _offered_by(world(offered=[])[0])
    assert names == [] and line["failed"], line   # 空の一覧で全部を外れたと見ない
    def no_location(argv: list[str], env: Env = None) -> Answer:   # marketplace list が落ちて clone の置き場を読めない（取り直しの間と別に、失敗に数える）
        return (1, "boom") if argv[:4] == ["claude", "plugin", "marketplace", "list"] else runner(argv, env)
    names, line = _offered_by(no_location)
    assert names == [] and line["failed"] and "置き場を読めない" in line["text"], line


def install_missing() -> None:
    _installs_new_plugin()
    _withdrawn_not_updated()
    _dry_run_installs_nothing()
    _install_fails()
    _installed_list_unreadable()
    _offered_list_unreadable()
    print("INSTALL_MISSING_OK")


def _renamed_id(installed: str, version: str) -> list[Row]:   # id の名前が変わった
    return [{("plugin_id" if k == "id" else k): v for k, v in p.items()} for p in real_list(installed, version)]


def _other_scope(installed: str, version: str) -> list[Row]:    # この marketplace の物が 1 つも見えない（scope の値が変わったなど）
    return [dict(p, scope="global") for p in real_list(installed, version)]


def _no_scope(installed: str, version: str) -> list[Row]:   # scope が消えた（全部を user と見て project の物まで更新しない）
    return [{k: v for k, v in p.items() if k != "scope"} for p in real_list(installed, version)]


def _plugin_list_changed() -> None:
    for listed, want in ((_renamed_id, "id か scope が無い"), (_other_scope, "1 つも無い"), (_no_scope, "id か scope が無い")):
        runner, calls = world(listed=listed, panes=real_panes())
        rc, out = run(runner, {})
        assert rc == 1 and want in out.strip().splitlines()[-1], (want, out)
        assert not _updates(calls), calls
    lists: list[int] = []
    def vanished(installed: str, version: str) -> list[Row]:   # 最初の一覧には在り、更新の後の取り直しで消えた
        lists.append(1)
        return real_list(installed, version) if len(lists) == 1 else []
    runner, _ = world(listed=vanished, panes=real_panes())
    rc, out = run(runner, {})
    assert rc == 1 and "失敗（入った写しを確かめられない: main: この marketplace" in out, out


def _pane_list_changed() -> None:
    panes = [{("kind" if k == "agent" else k): v for k, v in p.items()} for p in real_panes()]   # agent の名前が変わった
    runner, _ = world(listed=real_list, panes=panes)
    rc, out = run(runner, {})
    assert rc == 1 and "claude の会話が 1 つも無い" in out.strip().splitlines()[-1], out
    runner, calls = world(listed=real_list, panes=[dict(real_panes()[0], agent_status="thinking")])   # 知らない状態
    rc, out = run(_company_at(runner), {})
    assert rc == 1 and "知らない状態 'thinking'" in out.strip().splitlines()[-1], out
    assert not [a for a, _ in calls if a[:3] == ["herdr", "agent", "prompt"]], calls


def shape_changed() -> None:
    _plugin_list_changed()
    _pane_list_changed()
    print("SHAPE_CHANGED_OK")


def _put_version(v: pathlib.Path, mark: str | None, users: Iterable[tuple[str, str]]) -> pathlib.Path:
    """プラグインの版 1 つ分の置き場 v を作る。mark は古い版の印の中身（無ければ印を置かない）、users はいま読む会話の印 (名前, 中身) の並び。"""
    (v / ".claude-plugin").mkdir(parents=True)
    (v / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    if mark is not None:
        (v / spread_prune.ORPHANED).write_text(mark, encoding="utf-8")
    if users:
        (v / spread_prune.IN_USE).mkdir()
    for file, body in users:
        (v / spread_prune.IN_USE / file).write_text(body, encoding="utf-8")
    return v


def _prune_procs(plug: pathlib.Path, now: int, home: pathlib.Path) -> None:
    """prune_unused の、プロセスの一覧（/proc）の読みの段。plug は版 inst・cur の在るプラグインの置き場。"""
    hidden = pathlib.Path(tempfile.mkdtemp())   # pid 1 と親の見えない /proc（hidepid・別の pid の名前空間）は信じない
    for pid in ("self", str(os.getpid())):
        (hidden / pid).mkdir()
        (hidden / pid / "stat").write_text(f"{os.getpid()} (python3) S 1 " + " ".join(["0"] * 30), encoding="utf-8")
    assert spread_procs.read_procs(str(hidden)) is None
    linked = spread_procs.Procs({}, [f"/elsewhere/{pathlib.Path(*(plug / 'inst').parts[-6:])}/hooks/x.sh"])
    assert linked.uses(plug / "inst") and not linked.uses(plug / "cur")   # 設定のフォルダより上が symlink を通った字でも使うと見る

    real = spread_procs.read_procs()
    if real is not None:   # Linux（pid 1 と親の見える /proc）: 自分のプロセスの起動の時刻が読め、生きていると見る
        assert real.starts[os.getpid()].isdigit() and real.alive(os.getpid(), real.starts[os.getpid()]), real.starts.get(os.getpid())
        assert not real.alive(os.getpid(), str(int(real.starts[os.getpid()]) + 1))
    else:   # /proc の無い OS（とほかのプロセスを隠す /proc）では消さずに 1 行出す（失敗に数えない）
        lines = spread_prune.prune([("main", None)], False, None, now, home)
        assert len(lines) == 1 and lines[0]["skipped"] and not lines[0]["failed"], lines


def _version_places(plug: pathlib.Path, now: int) -> pathlib.Path:
    """片付けの決まりの 1 つずつに当たる版を、プラグインの置き場 plug と隣のプラグイン other に作り、other を返す。"""
    older, old, young = str(now - 3 * spread_prune.GRACE_MS), str(now - 2 * spread_prune.GRACE_MS), str(now - spread_prune.GRACE_MS // 6)

    def version(name: str, mark: str | None = None, users: Iterable[tuple[str, str]] = (), root: pathlib.Path = plug) -> pathlib.Path:
        return _put_version(root / name, mark, users)

    def lease(pid: int, start: str) -> tuple[str, str]:
        return str(pid), json.dumps({"pid": pid, "procStart": start})
    version("inst", users=[lease(10, "100")])                          # 入っている版（会話 10 がいま読む）
    version("cur", old, [lease(20, "200")])                             # 会話 20 はこの前の版のまま読み直していない
    version("reloaded", older, [lease(10, "100"), lease(20, "200")])    # 会話 10・20 とも、より新しい版（inst・cur）へ移った
    version("dead", old, [lease(30, "300")])                            # 会話 30 は終わった
    version("reused", old, [lease(40, "999")])                          # pid 40 は別のプロセスが使い回している
    version("young", young)                                             # 印から 1 時間に満たない
    version("held", old)                                                # 裏の待ち受けが中のファイルを起動の引数に持つ
    version("half", old, [("50.tmp.ab", "{")])                          # 書きかけの印でも、生きている会話 50 がいま読む
    (plug / f"{spread_prune.PRUNING}gone-77").mkdir()                             # 前の回の残り（pid 77 は居ない）
    (plug / f"{spread_prune.PRUNING}busy-10").mkdir()                             # 片付けの途中（pid 10 が生きている）
    other = plug.parent / "other"
    version("bad", "abc", root=other)                                   # 印を読めない版が在るプラグインは 1 つも消さない
    version("stale", old, root=other)
    return other


def _prune_marked(plug: pathlib.Path, other: pathlib.Path, prune: Callable[[bool], list[PruneStep]]) -> None:
    """空打ちは消さず、本番は使われていない古い版だけを消す。prune(空打ちか) は片付けを 1 回回す。"""
    def names(root: pathlib.Path) -> list[str]:
        return sorted(d.name for d in root.iterdir())
    before = names(plug)
    lines = prune(True)
    assert names(plug) == before and len(lines) == 1 and not lines[0]["failed"] and lines[0]["removed"] == 4, lines   # 空打ちは消さない
    lines = prune(False)
    assert names(plug) == sorted(["inst", "cur", "young", "held", "half", f"{spread_prune.PRUNING}busy-10"]), names(plug)
    assert names(other) == ["bad", "stale"], names(other)
    assert len(lines) == 1 and not lines[0]["failed"] and lines[0]["removed"] == 4 and lines[0]["freed"] > 0, lines
    assert lines[0]["kept"] == {"session": 2, "young": 1, "process": 1, "unreadable": 2}, lines


def prune_unused() -> None:
    """古い版の片付け（scripts/spread_prune.py）の決まりを、一時の置き場と偽物のプロセスの一覧で確かめる。"""
    now = 10 ** 13
    home = pathlib.Path(tempfile.mkdtemp())
    plug = spread_prune.cache_root(None, home) / "m" / "plug"
    other = _version_places(plug, now)
    procs = spread_procs.Procs({10: "100", 20: "200", 40: "123", 50: "500"}, ["bash", "-c", f'"{plug / "held"}"/hooks/wait.sh'])
    _prune_marked(plug, other, lambda dry: spread_prune.prune([("main", None)], dry, procs, now, home))

    again = _put_version(plug / "again", None, ())   # 片付けが決めた後に Claude Code が同じ版を入れ直した（印が無い）
    assert spread_prune.remove(again) is None and again.is_dir()
    assert spread_prune.prune([("none", str(home / "nothing"))], False, procs, now) == []   # 置き場の無いアカウントは何も出さない
    _prune_procs(plug, now, home)
    print("PRUNE_UNUSED_OK")


if __name__ == "__main__":
    {"only-company-talks": only_company_talks, "bad-config": bad_config, "entry": entry, "failure-is-nonzero": failure_is_nonzero,
     "local-accounts": local_accounts, "broken-copy": broken_copy, "mend-clone": mend_clone,
     "real-shapes": real_shapes, "install-missing": install_missing, "shape-changed": shape_changed,
     "prune-unused": prune_unused}[sys.argv[1]]()
