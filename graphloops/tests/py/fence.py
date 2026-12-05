"""pytest のチェック。黙って走らなかったテストに、手で保つ件数の定数を使わずに気づく。
置き場の conftest.py が pytest_configure で install(config, 置き場) を呼んで載せる。

件数の定数（集めたテストの数を手で書いて突き合わせる形）は 2026-11-18 にやめた（持ち主の決め。docs/reform/ledger.md）——テストを
消した本人が同じ commit で数を下げれば通るので、わざと消したテストは止められず、テストを足すたびに数の直しと、並行の部署どうしの
衝突だけが残った。テストが消えたことは、止めずに見えるようにする（ルートの tests/removed-tests.py が、ブランチが消したテストを一覧にする）。

bash の台本は、環境にツールや OS の機能が無くて走らない検査を「# SKIP <能力>: <理由>」の印つきの行で出して件数に入れ、root の
tests/run.sh が合格と別に一覧にする（TAP 14 の SKIP 指示子。FAIL_ON_SKIP=1 で、SKIP_ALLOW に能力の名前が無い見送りを失敗に数える）。
ここでの飛ばしは既定で失敗に数える——この置き場のテストは CI のどの OS でも全部走る前提で、黙った飛ばしはテストが消えた印になる。
OS に無い能力を見るテスト（POSIX の信号でプロセスグループを止める等）だけは、bash の側と同じ宣言で見送れる: 飛ばしの理由を
「SKIP <能力>: <理由>」の形で書き、その能力が環境変数 SKIP_ALLOW（CI が OS ごとに渡す許しの一覧。正本は CI の設定の
matrix の skip_allow で、tests/run.sh の見送りと同じ値を読む。既定は空）に在るときだけ許す。許した見送りは一覧で出す。

1. **飛ばしは失敗（宣言して許した見送りを除く）。** テスト単位の skip・skipif・xfail（pytest_runtest_logreport）と、モジュール丸ごとの
   skip(allow_module_level=True)・importorskip（pytest_collectreport）の両方を拾う。後者を見ないと、import できない
   モジュールがテストごと消えても緑になる。xfail も「走らせたが結果を見ない」ので飛ばしに数え、許しの対象にしない。
2. **空のファイルは失敗。** 置き場のテストのファイル（python_files の形で glob）を全部集めた回は、どのファイルも 1 件以上のテストを
   持つことを見る。テストが 0 件になったファイルもモジュールとしては集まるので、pytest は緑と報告する（全部が 0 件なら pytest 自身が
   終わりの値 5 で止める）。数えるのは pytest_itemcollected（-k・-m・--deselect・--sw・testmon の選び直しより前）なので、集めた後で
   絞る回もチェックを付けたまま見てよい。引数のパス・node id・--ignore・--lf・testmon がファイルを集めない回は、集めたモジュールの
   集合が置き場のファイルの集合と食い違うので、チェックを外して理由を 1 行出す。絞り方を選択肢の表で推し量らない——手で並べた表は、
   pytest や plugin が集める段の選択肢を足した周に黙って外れる。
   集める段の誤り（import の失敗・構文の誤り）は pytest 自身が止める（--continue-on-collection-errors を渡さない限り「errors during
   collection」で終わりの値 2）。置き場の pytest.ini の --strict-markers が、登録の無い印を集める段の誤りにする。
3. **到達のチェック**（盤面を回す台本を載せる土台の分。expect_sim で届くはずの値の一覧を渡した置き場だけ）。到達した値（reach）の
   集合を一覧と等しいかで突き合わせる（数でなく値で見る。数の期待値は、1 つ届かなくなり別の 1 つが新しく届くと数が合ったまま
   通った。2026-12-05 に替えた）——bash の台本の VOCAB_REACHED・DELIVERY_SEEN と同じ意図（テストの数でなく、筋書きが
   どの値まで届いたかを見る）。当てるのは 2 と同じ全件の回で、しかも -k・-m・--deselect で 1 件も選び外さず、集めるだけ
   （--collect-only）でもない回だけ（選び外すと届く値が減るのは正しい。集めるだけの回は 1 件も走らない）。外した回は理由を 1 行出す。
   台本の check が 1 件も走らないテストは、ここでなく glharness.py の pytest_runtest_call がテストごとに赤にする。

**pytest-xdist（-n）の下でも同じ数え方にする。** controller は自分で集めず、worker が集めて走らせる（xdist の How it works）。
worker では今の数え方（collectstart・itemcollected・reach）をそのまま動かし、結果を config.workeroutput に入れる。controller は
pytest_testnodedown で node.workeroutput を受け取り、集めたモジュールの集合とテストを持つモジュールの集合は 1 つの worker の値を
（全 worker が同じ物を集める——違えばそれ自体を失敗にする）、到達は和集合を使う。worker から届く node id の一覧で数えないのは、
テストが 0 件のモジュールが id に現れず、上の 2 の「テストを全部消したファイル」を見落とすから。
飛ばしの見張りは controller に届く報告（xdist が運ぶ）で見る。worker は判定しない。

状態は config ごとの登録物に持つ（モジュールの大域に置くと、pytester で内側に回した pytest と数が混ざる）。
"""
import os
import pathlib
import re

import pytest


NAME = "graphloops-fence"
# 宣言つきの見送りの理由の頭（bash の側の「# SKIP <能力>:」と同じ能力の名前の形。skipif の理由は「Skipped: 」が前に付く）
SKIP_DECL = re.compile(r"^(?:Skipped: )?SKIP ([a-z0-9][a-z0-9-]*): ")


def install(config, root):
    config.pluginmanager.register(Fence(pathlib.Path(root).resolve()), NAME)


def expect_sim(config, values):
    """盤面を回す台本が届くはずの値の一覧を渡す（渡さない置き場では到達のチェックは付かない）"""
    config.pluginmanager.get_plugin(NAME).expected_reached = {str(v) for v in values}


def collected_all(config):
    """この session（-n の回は worker ごと）が置き場のテストのファイルを全部集めたか——空のファイルのチェックを当てる回と同じ判定"""
    f = config.pluginmanager.get_plugin(NAME)
    return f.modules == f.files(config)


def reach(config, value):
    config.pluginmanager.get_plugin(NAME).reached.add(str(value))


class Fence:
    def __init__(self, root):
        self.root = root
        self.expected_reached = None
        self.modules = set()   # 集めたモジュール
        self.filled = set()    # テストを 1 件以上持つモジュール
        self.reached = set()
        self.deselected = 0
        self.workers = []   # controller が受け取った worker ごとの結果（-n の回だけ）
        self.skipped = []
        self.allowed = []   # 宣言して許した見送り（SKIP_ALLOW に能力が在る）
        self.skip_allow = set(os.environ.get("SKIP_ALLOW", "").split())
        self.notes = []
        self.problems = []

    def _inside(self, path):
        return pathlib.Path(path).resolve().is_relative_to(self.root)

    def files(self, config):
        """置き場のテストのファイル（python_files の形で glob）"""
        return {p.resolve() for pat in config.getini("python_files") for p in self.root.rglob(pat)}

    def pytest_collectstart(self, collector):
        if isinstance(collector, pytest.Module) and self._inside(collector.path):
            self.modules.add(pathlib.Path(collector.path).resolve())

    def pytest_itemcollected(self, item):
        if self._inside(item.path):
            self.filled.add(pathlib.Path(item.path).resolve())

    def pytest_deselected(self, items):
        self.deselected += len(items)

    @pytest.hookimpl(optionalhook=True)   # pytest-xdist の hook（入っていない回は呼ばれない）
    def pytest_testnodedown(self, node, error):
        got = getattr(node, "workeroutput", {}).get(NAME)
        self.workers.append(got if got is not None else {"lost": str(error or "結果が届かない")})

    def _skip(self, report):
        why = _why(report)
        m = None if hasattr(report, "wasxfail") else SKIP_DECL.match(why)
        (self.allowed if m and m.group(1) in self.skip_allow else self.skipped).append(f"{report.nodeid}: {why}")

    def pytest_collectreport(self, report):
        # モジュール丸ごとの飛ばしは収集の段で起き、テストの報告（runtest_logreport）には現れない
        if report.skipped:
            self._skip(report)

    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self._skip(report)

    def pytest_sessionfinish(self, session):
        if hasattr(session.config, "workerinput"):   # worker は数えて controller へ渡すだけ（判定は controller）
            session.config.workeroutput[NAME] = {
                "modules": sorted(map(str, self.modules)), "filled": sorted(map(str, self.filled)),
                "reached": sorted(self.reached), "deselected": self.deselected}
            return
        modules, filled, reached, deselected = self._totals()
        if self.skipped:
            self.problems.append(f"飛ばされたテストが {len(self.skipped)} 件（飛ばしは失敗扱い。見送るなら理由を SKIP <能力>: の形にし、"
                                 "その OS の SKIP_ALLOW に能力を足す）: " + " / ".join(self.skipped[:5]))
        if self.allowed:
            self.notes.append(f"見送り {len(self.allowed)} 件（SKIP_ALLOW で許した）: " + " / ".join(self.allowed))
        files = self.files(session.config)
        full = modules == files
        if not full:
            self.notes.append(f"空のファイルのチェックを外した（置き場のテストのファイル {len(files)} 本のうち {len(modules & files)} 本だけを集めた）")
        else:
            empty = sorted(f.relative_to(self.root).as_posix() for f in files - filled)
            if empty:
                self.problems.append(f"テストが 1 件も無いファイルが {len(empty)} 本（テストを消したなら、ファイルも消す）: " + " / ".join(empty[:5]))
        if self.expected_reached is not None and full:
            if session.config.option.collectonly:
                self.notes.append("到達のチェックを外した（集めるだけの回——テストを走らせていない）")
            elif deselected:
                self.notes.append(f"到達のチェックを外した（{deselected} 件のテストを選び外した）")
            elif reached != self.expected_reached:
                missing, extra = sorted(self.expected_reached - reached), sorted(reached - self.expected_reached)
                self.problems.append(f"到達した値が一覧と違う（一覧に在って届かない値 {len(missing)} 個: {' / '.join(missing)}。"
                                     f"届いたが一覧に無い値 {len(extra)} 個: {' / '.join(extra)}）")
        if self.problems and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def _totals(self):
        """(集めたモジュール, テストを持つモジュール, 到達, 選び外した件数)。-n の回は worker から届いた値で組む"""
        if not self.workers:
            return self.modules, self.filled, self.reached, self.deselected
        lost = [w["lost"] for w in self.workers if "lost" in w]
        got = [w for w in self.workers if "lost" not in w]
        if lost:
            self.problems.append(f"worker {len(lost)} 本の数えた結果が届かない（{lost[0]}）——空のファイルのチェックを当てられない")
        if not got:
            return set(), set(), set(), 0
        shapes = {(tuple(w["modules"]), tuple(w["filled"]), w["deselected"]) for w in got}
        if len(shapes) > 1:
            self.problems.append(f"worker ごとに集めた物が違う（{len(shapes)} 通り）——空のファイルのチェックを当てられない")
        first = got[0]
        return ({pathlib.Path(m) for m in first["modules"]}, {pathlib.Path(m) for m in first["filled"]},
                set().union(*(w["reached"] for w in got)), first["deselected"])

    def pytest_terminal_summary(self, terminalreporter):
        for n in self.notes:
            terminalreporter.write_line(n)
        for p in self.problems:
            terminalreporter.write_line(p, red=True)


def _why(report):
    if hasattr(report, "wasxfail"):
        return f"xfail（{report.wasxfail}）"
    lr = report.longrepr
    return str(lr[2] if isinstance(lr, tuple) and len(lr) == 3 else lr)
