"""graphloops の pytest の置き場（graphloops/tests/py/）の共通の支度。

- engine を import できるように graphloops/ を sys.path の先頭に足す。mutmut は graphloops/ を graphloops/mutants/ に
  写して走らせるので、この置き場から 2 つ上（写しの側の graphloops/）を足せば、壊した写しの engine を読む
- 検証器（リポジトリのルートの convergence-loops/scripts/review-record.py）は、ルートを上へ辿って探す（mutants/ の写しからも同じルートに届く）
- チェック（飛ばしは失敗・空のファイル・台本の到達）は fence.py。到達の数の定数はここに置く（tests/run.sh の ratchet.py が
  検査の置き場の大文字の整数の定数を拾い、突合の行が 1 か所で緩んでいないかを見る）
- 盤面を端から端まで回す台本（graphloops/tests/simulate.py・simulate_review.py）を pytest から回す土台（fixture・選択肢
  --gl-driver・大きさの印・check の数え方）は glharness.py、途中の盤面を控えて 1 手から始める fixture wave は waves.py、
  層 2 の筋書き（出来事の列と回し手）の fixture scene は scenes.py、台本の check から移した先の印 moved_from と台帳は ledger.py
  （4 つとも pytest_plugins で載せる）
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys

import fence
import pytest

HERE = pathlib.Path(__file__).resolve().parent
PLUGIN = HERE.parents[1]
sys.path.insert(0, str(PLUGIN))
REPO = next((p for p in PLUGIN.parents if (p / "convergence-loops" / "scripts" / "review-record.py").is_file()), None)
if REPO is None:
    raise RuntimeError(f"{PLUGIN} の上に convergence-loops/scripts/review-record.py が無い——リポジトリのルートが見つからない")
# mutmut の写し（graphloops/mutants/）の中で走るときは、engine が隣に並ぶ plugin を探す所（engine/validator.py の _sibling。
# graphloops の親）に convergence-loops が無い。engine の探す順の 1 つ前の <PLUGIN>_ROOT で本物を指す（役の定義と検証器が読める）
if PLUGIN.parent != REPO:
    os.environ.setdefault("CONVERGENCE_LOOPS_ROOT", str(REPO / "convergence-loops"))

pytest_plugins = ("pytester", "glharness", "waves", "scenes", "ledger")
# 止める猶予の環境変数（engine/role_run.py の GRACE_ENV）は外して走る——外の土台の下で engine がこの一式を走らせると値を継ぎ、
# 既定の 5 秒を前提に子を止める検査が、その下でだけ崩れる（読めない値なら engine の import で全部落ちる）
os.environ.pop("GL_KILL_GRACE", None)

# graphcheck を同じプロセスで呼ぶ口（変異のツール mutmut が差し替えた engine を見るため。別プロセスで走らせる検査は bash 側）
_spec = importlib.util.spec_from_file_location("graphcheck", PLUGIN / "scripts" / "graphcheck.py")
graphcheck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(graphcheck)
REVIEW_GRAPH_PATH = PLUGIN / "graphs" / "review-loop.json"
REVIEW_VALIDATOR = REPO / "convergence-loops" / "scripts" / "review-record.py"


def git(repo, *args):
    """repo で git を打ち、標準出力を返す。commit に要る名前とメールは -c で渡す（試験の機械の git の設定に頼らない）"""
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True, encoding="utf-8").stdout


@pytest.fixture
def plugin(tmp_path):
    """graph・prompts・rules・blocks の写し（graph はブロックのファイルを graph の置き場から相対で引く）"""
    for d in ("graphs", "prompts", "rules", "blocks"):
        shutil.copytree(PLUGIN / d, tmp_path / d)
    return tmp_path


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    """graphcheck はプロンプトと rules を graph の隣から読むので、graph を差し替える置き場に写しておく"""
    tmp = tmp_path_factory.mktemp("graphcheck")
    (tmp / "graphs").mkdir()
    shutil.copytree(PLUGIN / "prompts", tmp / "prompts")
    shutil.copytree(PLUGIN / "rules", tmp / "rules")
    shutil.copytree(PLUGIN / "blocks", tmp / "blocks")
    return tmp


def run_graphcheck(sandbox, g):
    """差し替えた review-loop の graph を置き場に書いて graphcheck に通す ——（通ったか, 出力の全文）"""
    path = sandbox / "graphs" / "review-loop.json"
    path.write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")
    lines = []
    ok = graphcheck.check(path, str(REVIEW_VALIDATOR), emit=lines.append)
    return ok, "\n".join(map(str, lines))

# 全件を回したときに届くはずの値の一覧（fence.py の 3。テストの数でなく、台本を回した口〔--gl-driver〕の種類。届くのは
# test_harness.py の test_drivers_agree が 2 つの口を回すから）。数でなく一覧と等しいかで見る（2026-12-05 に数の 2 から替えた。
# 頼み 613c1d）。集めたテストの数・走った check の数の定数は 2026-11-18 にやめた（fence.py の頭）
EXPECTED_SIM_REACHED = ["driver:cli", "driver:inproc"]


# 変異の実行器（リポジトリのルートの tests/mutate.py）の印の写しの pytest の回だけ立つ環境変数。立っていれば、各テストの間その値を
# テストの node id にする——印は行を通したテストをこの値で名指す（子のプロセスにも環境で届く）。名前の正本は tests/mutate.py の
# PYTEST_MARK（揃いは test_mutate_mark.py が縛る）
MUTATE_MARK = "GL_MARK_PYTEST"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if MUTATE_MARK not in os.environ:
        return (yield)
    os.environ[MUTATE_MARK] = item.nodeid
    try:
        return (yield)
    finally:
        os.environ[MUTATE_MARK] = "?"


# 変異のツール mutmut が今どの回かを示す環境変数。印を集める回（stats）だけ値が "stats" になる
MUTMUT_PHASE = "MUTANT_UNDER_TEST"


def keep_mutmut_stats_out_of_children():
    """mutmut の印を集める回（stats）だけ、MUTANT_UNDER_TEST=stats を環境から外す（子のプロセスに継がせない）。

    - 子（loop.py など）は環境を継ぎ、mutmut が写した engine の関数を呼ぶたびに、mutmut の設定を子の cwd の setup.cfg から読む
    - cwd が tmp_path の子には setup.cfg が無く、FileNotFoundError で落ちる
    - 子が数えた印は親へ戻らずに捨てられるので、外しても数える印は変わらない
    - 親は、環境に無いときプロセスの中の写し（_mutant_under_test）を読むので、stats のまま数える

    写しが stats でない mutmut（写しの無い版）では外さない——外すと親が印を 1 つも数えず、全部の変異が「試験が無い」に黙って落ちるので、
    今のとおり子で赤になる方を残す。わざと落とす回（fail）と変異の名前の回は外さない（子も変異を通って変異を殺す）。
    起きた所は 2026-10-31 の mutation.yml の run 41202847506。mutmut 3.8.0 の src/mutmut/stats.py の record_trampoline_hit が
    configuration.py の config() を呼び、写しを読むのは mutation/trampoline.py の get_mutant_under_test"""
    trampoline = sys.modules.get("mutmut.mutation.trampoline")
    if os.environ.get(MUTMUT_PHASE) == "stats" and getattr(trampoline, "_mutant_under_test", None) == "stats":
        del os.environ[MUTMUT_PHASE]


def pytest_configure(config):
    # mutmut は 1 つのプロセスで pytest.main を何度も呼ぶ（集める・印を数える・試験を走らせる）。モジュールの頭で外すと、
    # import の済んだ後の回で効かないことがある。pytest_configure は pytest.main ごとに呼ばれるので、ここで外す
    keep_mutmut_stats_out_of_children()
    fence.install(config, HERE)
    fence.expect_sim(config, EXPECTED_SIM_REACHED)
