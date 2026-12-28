"""CI の設定（.github/workflows/）が、検査を黙って落とさない形のままか。

YAML の読み手で読む（docs/standards/machine-readable-values.md の決まり 2）。注記は読み手が捨てるので、語が注記に残っただけでは通らない。
"""
import json
import pathlib
import re
import shutil
import typing

import pytest
import yaml
from gate_hook import REPO

FLOWS = REPO / ".github" / "workflows"
SKIP_ALLOW = "${{ matrix.skip_allow }}"
INSTALL_CLAUDE = "./.github/actions/install-claude"
DEPENDENCY = "anthropics/claude-plugins-official"


Step = dict[str, typing.Any]   # 段（step）1 つか、段の入力（with）。形は GitHub Actions の書き方


class Flow:
    """workflow 1 つ。on（鍵の on は YAML 1.1 の真偽値の綴りなので、PyYAML は True の鍵として読む）・jobs・全部の段"""

    def __init__(self, name: str) -> None:
        self.text = (FLOWS / name).read_text(encoding="utf-8")
        self.doc = yaml.safe_load(self.text)
        self.on = self.doc.get("on", self.doc.get(True))
        self.jobs = self.doc["jobs"]
        self.steps = [step for job in self.jobs.values() for step in job["steps"]]
        self.runs = [str(step.get("run", "")) for step in self.steps]

    def step(self, name: str, job: str | None = None) -> Step:
        """名前が name の、ただ 1 つの段（job を渡せば、その job に在ること）"""
        found: Step
        [found] = [step for step in self.steps if step.get("name") == name]
        assert job is None or any(step is found for step in self.jobs[job]["steps"]), "%s が job %s に無い" % (name, job)
        return found

    def matrix(self, job: str) -> dict[str, typing.Any]:
        matrix: dict[str, typing.Any] = self.jobs[job]["strategy"]["matrix"]
        return matrix

    def uses(self, action: str, job: str) -> list[Step]:
        """job の段のうち、action を使う物の入力（版の @ から後ろは見ない）"""
        return [step.get("with") or {} for step in self.jobs[job]["steps"] if str(step.get("uses", "")).split("@")[0] == action]

    def checkouts(self, repository: str, job: str) -> list[Step]:
        return [given for given in self.uses("actions/checkout", job) if given.get("repository") == repository]


@pytest.fixture(scope="module")
def ci() -> Flow:
    return Flow("test.yml")


@pytest.fixture(scope="module")
def latest() -> Flow:
    return Flow("claude-latest.yml")


# ---- 起動と、落ちた job の見え方 ----
def test_ci_runs_on_main_and_by_hand(ci: Flow) -> None:
    """起動するのは main と release/** への push と手での起動だけ。main が外れると、--land で入った commit を誰も試さない"""
    assert ci.on == {"push": {"branches": ["main", "release/**"]}, "workflow_dispatch": None}


def test_ci_keeps_one_waiting_run(ci: Flow) -> None:
    """同じブランチで待つ run は 1 つまでで、走っている run は止めない（止めると、入れた後の赤を見つける run が次の push で毎回止まる）"""
    assert ci.doc["concurrency"] == {"group": "test-${{ github.ref }}", "cancel-in-progress": False}


def test_no_job_can_hide_its_failure(ci: Flow) -> None:
    """どの job の頭にも if: と continue-on-error: が無く、どの段にも continue-on-error: が無い（skipped の job も、落ちても緑の job も、失敗に数えられない）"""
    assert {"test", "pytest", "validate", "dep-names"} <= set(ci.jobs)
    assert not [name for name, job in ci.jobs.items() if {"if", "continue-on-error"} & set(job)]
    assert not [step for step in ci.steps if "continue-on-error" in step]


# ---- 静的検査の段 ----
PIP = r"python -m pip install -c scripts/lint-requirements\.txt "   # 静的検査のツールの版は、このファイル 1 か所から入れる


def test_ci_runs_shellcheck(ci: Flow) -> None:
    """shellcheck をローカルの検査と同じ深さで回し、どの OS にも版のファイルから入れる（条件 if: を付けると、外れた OS で見送りになる）"""
    runs = [run for run in ci.runs if re.search(r"(^|[\s|;&])shellcheck(\s|$)", run)]
    assert runs and all("-S warning" in run for run in runs)
    installs = [step for step in ci.steps if re.fullmatch(PIP + "shellcheck-py", str(step.get("run", "")))]
    assert installs and not any("if" in step for step in installs)


@pytest.mark.parametrize("name, tools", [
    ("actionlint", "actionlint-py"), ("tach", "tach"), ("zizmor", "zizmor"), ("typecheck", "mypy"), ("js-types", "pydantic"), ("code-dirt", "ruff vulture")])
def test_ci_runs_the_static_checks(ci: Flow, name: str, tools: str) -> None:
    """段が消えると、その検査をするのは、同じ版のツールが在る機械の軽い検査だけになる"""
    assert re.fullmatch(PIP + r"%s\nbash scripts/%s\.sh\n?" % (tools, name), ci.step(name)["run"])


# ---- 試験の段 ----
def test_ci_counts_skips_as_failures(ci: Flow) -> None:
    """tests/run.sh の段は、見送りを失敗に数えて OS ごとの許しの一覧を渡す。env の値・run: の頭の代入・if: のどれが違っても、見送りが黙って緑になる"""
    assert ci.step("tests/run.sh", "test") == {
        "name": "tests/run.sh", "shell": "bash", "env": {"FAIL_ON_SKIP": "1", "SKIP_ALLOW": SKIP_ALLOW}, "run": "bash tests/run.sh"}
    assert ci.step("root pytest", "pytest")["env"]["SKIP_ALLOW"] == SKIP_ALLOW


def test_every_os_names_what_it_may_skip(ci: Flow) -> None:
    """許しの一覧は OS ごとに 1 件ずつ在り、pytest の job は錨（*os・*skip_allow）で同じ物を引く（写しは片方だけ直る）"""
    here, there = ci.matrix("test"), ci.matrix("pytest")
    assert here["os"] and sorted(row["os"] for row in here["include"]) == sorted(here["os"])
    assert all(isinstance(row["skip_allow"], str) for row in here["include"])
    # 錨を引いた値は、PyYAML では錨の物と同じオブジェクトになる
    assert there["os"] is here["os"] and there["include"] is here["include"]


def test_ci_runs_every_declared_suite(ci: Flow) -> None:
    """.review-checks.json の段の名前が、CI の run を持つ段に在る。逆向き（CI だけの段）は許す"""
    declared = json.loads((REPO / ".review-checks.json").read_text(encoding="utf-8"))
    assert {suite["name"] for suite in declared["suite"]} <= {step.get("name") for step in ci.steps if "run" in step}


# ---- 配る形の検査と、依存先の名前の照合 ----
def test_ci_validates_with_a_pinned_claude(ci: Flow) -> None:
    """版を固定せずに入れると、Anthropic が警告を足した日に、commit と関わりなく main が赤になる"""
    assert ci.step("claude plugin validate", "validate")["run"] == "python tests/plugin-validate.py"
    [pinned] = ci.uses(INSTALL_CLAUDE, "validate")
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", pinned["version"])


def test_the_install_action_uses_the_given_version() -> None:
    action = yaml.safe_load((REPO / INSTALL_CLAUDE / "action.yml").read_text(encoding="utf-8"))["runs"]
    [install] = [step for step in action["steps"] if "npm install -g" in str(step.get("run", ""))]
    assert action["using"] == "composite" and install["env"]["CLAUDE_VERSION"] == "${{ inputs.version }}"
    assert re.search(r"npm install -g [^\n]*\"@anthropic-ai/claude-code@\$\{CLAUDE_VERSION\}\"", install["run"])


def test_ci_checks_names_against_a_pinned_dependency(ci: Flow) -> None:
    """依存先を commit の SHA で固定して取る（固定しないと、相手が改名した日に main が赤になる）"""
    assert re.fullmatch(r"python convergence-loops/scripts/dep-names\.py --toolkit \S+/plugins/pr-review-toolkit", ci.step("dep-names", "dep-names")["run"])
    [pinned] = ci.checkouts(DEPENDENCY, "dep-names")
    assert re.fullmatch(r"[0-9a-f]{40}", pinned["ref"])


def test_the_weekly_check_uses_the_latest(latest: Flow) -> None:
    """最新の claude で配る形の検査を回す workflow が、定期と手での起動だけで起き、読むだけの権限で、@latest の claude を入れて tests/plugin-validate.py を回し、依存先の今の main と呼んでいる名前を照合する"""
    assert set(latest.on) == {"schedule", "workflow_dispatch"} and latest.doc["permissions"] == {"contents": "read"}
    assert latest.uses(INSTALL_CLAUDE, "validate-latest") == [{"version": "latest"}]
    for script in (r"tests/plugin-validate\.py(\s|$)", r"convergence-loops/scripts/dep-names\.py --toolkit "):
        assert any(re.search(r"(^|\s)python " + script, run) for run in latest.runs), script
    dependency = latest.checkouts(DEPENDENCY, "dep-names-latest")
    assert dependency and not any("ref" in checkout for checkout in dependency)
    assert "secrets." not in latest.text


# ---- 宣言した Python の下限と、CI が測る版 ----
def floor_problems(root: pathlib.Path) -> list[tuple[str, str]]:
    """README の「**Required**」の行（1 つだけ）の下限と、全部の workflow の python-version の食い違い。版を読めない workflow も食い違いに数える"""
    declared = [line for line in (root / "convergence-loops" / "README.md").read_text(encoding="utf-8").splitlines() if "**Required**" in line]
    assert len(declared) == 1, declared
    [floor] = re.findall(r"\*\*([0-9.]+) or later\*\*", declared[0])
    found = []
    for path in sorted((root / ".github" / "workflows").glob("*.y*ml")):
        text = path.read_text(encoding="utf-8")
        written = re.findall(r"python-version:\s*(.+)", text) or (["(python-version なし)"] if "setup-python" in text else [])
        found += [(path.name, raw) for raw in written if set(re.findall(r"[0-9]+(?:\.[0-9]+)+", raw)) != {floor}]
    return found


def test_ci_measures_the_declared_floor(ci: Flow) -> None:
    """README が宣言した Python の下限と、CI が測る python-version が一致する（片方だけ動かすと赤）"""
    # 引用符の無い 3.10 は、YAML では小数の 3.1 になる
    versions = [given.get("python-version") for job in ("test", "pytest") for given in ci.uses("actions/setup-python", job)]
    assert versions and all(isinstance(version, str) for version in versions), versions
    assert floor_problems(REPO) == []


@pytest.mark.parametrize("name, version", [("other.yml", '"3.11"'), ("other.yml", "3.11"), ("m.yaml", "${{ matrix.py }}"), ("m.yaml", None)],
                         ids=["quoted", "bare", "expression", "no-version"])
def test_every_workflow_is_measured(tmp_path: pathlib.Path, name: str, version: str | None) -> None:
    """test.yml 以外の workflow の python-version も README の下限と突き合わせる
    引用符の無い python-version も拾う
    版を読めない workflow（.yaml・matrix の式）は黙って飛ばさず赤"""
    flows = tmp_path / ".github" / "workflows"
    flows.mkdir(parents=True)
    (tmp_path / "convergence-loops").mkdir()
    shutil.copy(REPO / "convergence-loops" / "README.md", tmp_path / "convergence-loops")
    shutil.copy(FLOWS / "test.yml", flows)
    assert floor_problems(tmp_path) == []
    step = "jobs:\n  m:\n    steps:\n      - uses: actions/setup-python@v5\n"
    (flows / name).write_text(step + ("        with:\n          python-version: %s\n" % version if version else ""), encoding="utf-8")
    assert [flow for flow, _ in floor_problems(tmp_path)] == [name]
