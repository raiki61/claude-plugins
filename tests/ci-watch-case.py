#!/usr/bin/env python3
"""tests/ci-watch.py（役「CI の見張り」のツール）を、gh と git を偽物の runner にし、受信箱のログを一時の階層に作って回す。

使い方: python3 tests/ci-watch-case.py <場合>
- red-range: main の最新の決着した run が赤なら 1 で終わり（dry_run は 0）、run の URL と、最後の緑から最新の赤までの commit の範囲を出す。取り消しの
  run は決着に数えない。読む数の中に緑が無ければ、成功の run を別に引く。1 度も緑が無ければそう書く。dry_run は覚えない
  読む数の全部が取り消しなら、決着ごとに最新を引いて赤を見る。リポジトリにファイルの無い workflow は見ない。
  赤の run の落ちた job がどれも step を 1 つも走らせずに取り消された物なら、範囲の代わりにそう書いて回し直しの手を添える（step の
  有る落ちた job や、step の無い failure が 1 つでも在れば範囲のまま）。その赤より後の run が途中なら、決着まで 0 で黙り、前に知らせた
  記録は消さない（範囲のままの赤と、後の run が決着した後は知らせる）。job を読めない回は範囲を添えたまま読めなかったと書き、利用制限と通信の失敗なら黙る
- told-while-open: 知らせた件は、このツールから回したタスクが開いているうちは知らせない（0 で終わる）。新しい件だけは知らせる。
  開いたタスクのうち一番新しい物を回してから REPEAT を過ぎたら、開いたタスクのタスク番号を添えて知らせ直す（回した時刻の無いタスクでは黙る）
- by-cause: 黙らせるのは同じ件を載せたタスクだけ。ほかの件だけのタスク・鍵の行の無いタスク・「赤が多い」の持ち主の答え待ちは、赤を黙らせない
- grown: 赤が続く間に落ちた試験の名前が増えたら、タスクが開いていても増えた名前を添えて知らせる。同じ顔ぶれ・減った顔ぶれ・ログを
  読めない回は黙る。全部の job を読めた回に消えた名前は忘れ、また落ちたら増えたと数える
- cross: 依頼元がほかの会社の会話で、結果報告の行がその会社の受信箱にだけ在るタスクは、--todo と同じくログの行が指す受信箱まで足し合わせて
  閉じたとみる（自分の受信箱だけ見て開いているとみて黙り続けない）
- reopen-after-close: タスクが閉じた（結果報告された）後は、閉じた後に決着した赤の run が在るときだけ知らせ直す（戻しの run が決着する
  前は黙る）。閉じた記録の無い件は知らせ直す。緑に戻った件は忘れる。タスクが直しをほかの部署へ回して閉じたら（cause がそのタスクを
  指すタスク。孫まで）、回したタスクが開いている間は黙り、全部閉じた後に決着した赤だけ知らせ直す
- age: 1 度も回っていない workflow・止められた workflow・間隔と 1 日より古い定期の run を知らせる。定期の run は、push の run が
  読む数を埋めても別に引く
- unreadable: gh が落ちたら黙らず 1 で知らせる（dry_run でも 1）。入力が JSON のオブジェクトでなければ 2
- limited: gh が GitHub の利用制限で断られた回は 0 で黙り、当たり始めた時刻を覚える（覚えた件は消さない。dry_run は覚えない）。
  REPEAT を過ぎても続けば 1 で知らせて時刻を替え（dry_run は 0 で替えない）、読めた回は時刻を消す
- unreachable: gh が通信の失敗（proxy への接続の時間切れなど）で GitHub に届かなかった回も、利用制限と同じく 0 で黙って時刻を覚え、
  REPEAT を過ぎても続けば 1 で知らせる。利用制限と交互に続いても時刻は替えない。HTTP 502 のような届いた上での失敗は 1 のまま。
  NET の字のどれでも黙り、赤の run の job を読む所で届かなかった回も黙る
- fixed-by-commit: 最新の赤の run の commit より後の main の commit のメッセージが、続いた赤（最後の緑より後の赤の run）のどれかの
  番号を書いていれば、知らせた記録もタスクも無い clone でも直し済みとみて 0 で黙る（ほかの機械の clone から直した赤と、直しより前の
  commit の run が直しの後に赤で決着した回）。桁の違う番号と、最後の緑より前の赤の番号には当てない。git log が読めなければ知らせる。
  直しを含む commit の run が赤で決着すれば（その commit より後に番号を書いた commit が無い）、その run の commit から読み直して知らせる。直し済みとみた赤は知らせ済みに足さず、
  前に知らせた記録も消さない。ほかの workflow の直していない赤と並べば、そちらだけを知らせる
- often: 直近 7 日に main で赤が始まった回（緑の次の赤。続いた赤は 1 回）が 2 回より多ければ、ADR 0077 の見直す条件として知らせる。
  2 回まで・7 日より前の赤・落ちた job がどれも step 0 の取り消しの赤は数えない。読む数が 7 日を覆わなければ、7 日の分を引き直す
- title: このツールのタスクは、題でなく works-dispatch の外れの行（tool と ask）で見分ける。同じ題でも外れの行の無いタスクと、ほかの
  ツールの外れのタスクは数えない
"""

import atexit
import datetime
import io
import json
import os
import pathlib
import sys
import tempfile
import typing
from collections.abc import Iterable, Sequence

import gh_runs
import module_file

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
cw = module_file.load(ROOT / "tests" / "ci-watch.py", "ci_watch")

Row = dict[str, typing.Any]     # JSON の object 1 つ（gh の答えの workflow・run・job と、受信箱のログの行）。中の形は、読む本体の側が確かめる
Log = tuple[int, str]           # git log の答え（終了の値, 出力）
Look = tuple[int, str, dict[str, list[str] | None]]   # 見張り 1 回の (終わりの値, 出力, 知らせた件の鍵 → 覚えた名前)

NOW = datetime.datetime(2026, 10, 19, 12, 0, tzinfo=datetime.timezone.utc)
TEST = {"id": 1, "name": "test", "path": ".github/workflows/test.yml", "state": "active"}
TITLE = cw.tools.miss_title("CI の見張り", cw.TOOL)   # works-dispatch が回すタスクの題（定義は nodes/tools.py の miss_title）


KEY = f"{TEST['path']}:red:6"   # 下の場合の多くが使う赤（最後の緑の run が 6）の鍵


def tail(ask_id: str, *keys: str) -> str:
    """外れの行の tail（ツールの出力の末尾）。keys は、そのタスクに載せた件の鍵。"""
    return f"- {ask_id}\n{json.dumps({cw.KEYS_FIELD: list(keys)})}"


def handed(*asks: Row, keys: Sequence[str] = (KEY, f"{TEST['path']}:state:disabled_manually")) -> list[Row]:
    """works-dispatch がこのツールの外れを回したタスクのログの行。タスクの行の前に、calls.invoke が回す前に書く外れの行（tool と ask）を
    置く（ツールは題でなく外れの行で自分のタスクを見分ける。nodes/tools.py の handed_asks）。外れの tail はタスクごとに変え、同じ出力の
    外れの重ね（handoff_lost の merged）に混ざらないようにする。keys はタスクに載せた件の鍵。"""
    return [x for a in asks for x in ({"kind": "miss", "role": "CI の見張り", "tool": cw.TOOL, "ask": a["id"], "code": 1, "tail": tail(a["id"], *keys)}, a)]
# この回の一時の場所の親（RUN）。場合ごとの一時の場所は RUN の下に作り、回の終わりに RUN ごと消す（check が sys.exit で止めた回・
# 例外で落ちた回も消える）。場合ごとに TMPDIR の直下へ mkdtemp で作って消さずにいたとき、/private/tmp に 5 日で 1,500 余り残った
# （タスク 24f62a）。TemporaryDirectory の片づけは読み取り専用のファイル（Windows の git のオブジェクト）も書けるように直して消す
_RUN = tempfile.TemporaryDirectory(prefix="ci-watch-", ignore_cleanup_errors=True)
atexit.register(_RUN.cleanup)
RUN = _RUN.name


def r(i: int, conclusion: str | None, sha: str, at: str = "2026-10-18T10:00:00Z", event: str = "push", status: str = "completed", updated: str | None = None) -> Row:
    return {"databaseId": i, "attempt": 1, "status": status, "conclusion": conclusion, "event": event, "headSha": sha * 8, "createdAt": at,
            "updatedAt": updated or at, "url": f"https://example.invalid/runs/{i}"}


class Fake:
    """gh と git の偽物。workflows は gh workflow list の答え、runs は workflow の id ごとの run（新しい順）、jobs は run の id ごとの
    gh run view --json jobs の job の並び（無い run は空）、logs_of は job の id ごとの落ちた step のログ（gh run view --job --log-failed の
    出力。無い job は空）。view_err は gh run view だけを落とす文。log は git log の答え
    （(終了の値, 出力)。既定は commit の無い 0。範囲〔<sha>..origin/main〕ごとに替えるなら、範囲から答えへの dict で、無い範囲は
    commit の無い 0）で、logs は受けた git log の argv の並び。"""

    def __init__(self, gitdir: str, workflows: list[Row], runs: dict[int, list[Row]], broken: bool = False, err: str = "HTTP 502", jobs: dict[int, list[Row]] | None = None, view_err: str | None = None, log: Log | dict[str, Log] = (0, "")) -> None:
        self.gitdir, self.workflows, self.runs, self.broken, self.err = gitdir, workflows, runs, broken, err
        self.jobs, self.view_err, self.log = jobs or {}, view_err, log
        self.logs: list[list[str]] = []
        self.logs_of: dict[int, str] = {}
        self.places: dict[str, str] = {}   # git -C <場所> の共通のディレクトリの答えを場所ごとに替える物（無い場所は gitdir）

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        if argv[0] == "git":
            return self._git(argv)
        if self.broken:
            return 1, "", self.err
        answer = {"workflow list": self._workflow_list, "run view": self._run_view}.get(" ".join(argv[1:3]), self._run_list)
        return answer(argv)

    def _git(self, argv: list[str]) -> tuple[int, str, str]:
        if "log" not in argv:
            return 0, self.places.get(argv[2], self.gitdir) + "\n", ""
        self.logs.append(argv)
        code, out = self.log.get(argv[-1], (0, "")) if isinstance(self.log, dict) else self.log
        return code, out, "" if code == 0 else "fatal: bad revision"

    def _workflow_list(self, argv: list[str]) -> tuple[int, str, str]:
        return 0, json.dumps(self.workflows), ""

    def _run_view(self, argv: list[str]) -> tuple[int, str, str]:
        if self.view_err:
            return 1, "", self.view_err
        if argv[3] == "--job":
            return 0, self.logs_of.get(int(argv[4]), ""), ""
        return 0, json.dumps({"jobs": self.jobs.get(int(argv[3]), [])}), ""

    def _run_list(self, argv: list[str]) -> tuple[int, str, str]:
        """gh run list。--status と --event で絞り、--limit 件まで返す。"""
        given = {flag: value for flag, value in zip(argv, argv[1:]) if flag.startswith("--")}
        status, event = given.get("--status"), given.get("--event")
        got = [x for x in self.runs.get(int(given["--workflow"]), [])
               if status in (None, x["conclusion"]) and event in (None, x["event"])]
        return 0, json.dumps(got[:int(given["--limit"])]), ""


def setup(asks: Iterable[Row] = ()) -> str:
    """一時の git の共通のディレクトリ。asks はログの行（kind ask などの dict）の並び。"""
    d = tempfile.mkdtemp(dir=RUN)
    inbox = os.path.join(d, *cw.deliver.INBOX)
    os.makedirs(inbox)
    with open(os.path.join(inbox, cw.deliver.LOG), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(a, ensure_ascii=False) + "\n" for a in asks)
    return d


def go(fake: Fake, value: str = "{}", now: datetime.datetime = NOW) -> tuple[int, str]:
    runner: gh_runs.Runner = fake
    out = io.StringIO()
    old, sys.stdout = sys.stdout, out
    try:
        code = cw.main(stdin=io.StringIO(value), runner=runner, now=now)
    finally:
        sys.stdout = old
    return code, out.getvalue()


def state_of(d: str) -> dict[str, typing.Any]:
    """見張りが覚えたファイルの中身。"""
    with open(os.path.join(d, cw.STATE), encoding="utf-8") as f:
        got: dict[str, typing.Any] = json.load(f)
    return got


def told(d: str) -> dict[str, list[str] | None]:
    """知らせた件の鍵 → 落ちていた試験の名前。"""
    got: dict[str, list[str] | None] = state_of(d)["told"]
    return got


def check(cond: bool, msg: str) -> None:
    if not cond:
        print(f"NG {msg}")
        sys.exit(1)


def red_range() -> None:
    d = setup()
    runs = {1: [r(9, None, "c", status="queued"), r(8, "cancelled", "b"), r(7, "failure", "a"), r(6, "success", "0")]}
    code, out = go(Fake(d, [TEST], runs), '{"dry_run": true}')
    check(code == 0 and "run 7" in out and "https://example.invalid/runs/7" in out, f"赤の run を出さない: {code} {out}")
    check(out.strip().splitlines()[-1].startswith("main の CI に、知らせる物が"), f"数の行が最後に無い: {out}")
    check("git log 00000000..aaaaaaaa" in out, f"最後の緑から赤までの範囲が無い: {out}")
    check(not os.path.exists(os.path.join(d, cw.STATE)), "dry_run なのに覚えた")
    many = {1: [r(100 + i, "failure", "f") for i in range(gh_runs.RUNS)] + [r(5, "success", "5")]}
    code, out = go(Fake(d, [TEST], many))
    check(code == 1 and "git log 55555555..ffffffff" in out, f"読む数の外の緑を引かない: {out}")
    check(list(told(d)) == [".github/workflows/test.yml:red:5"], f"鍵が最後の緑で決まらない: {told(d)}")
    code, out = go(Fake(setup(), [TEST], {1: [r(7, "failure", "a")]}))
    check(code == 1 and "1 度も緑になっていない" in out, f"緑の無い赤を書かない: {out}")
    hidden = {1: [r(200 + i, "cancelled", "c") for i in range(gh_runs.RUNS)] + [r(7, "failure", "a"), r(6, "success", "0")]}
    code, out = go(Fake(setup(), [TEST], hidden))
    check(code == 1 and "run 7" in out and "git log 00000000..aaaaaaaa" in out, f"取り消しに埋もれた赤を見ない: {code} {out}")
    gone = {"id": 9, "name": "pages", "path": "dynamic/pages/pages-build-deployment", "state": "active"}
    code, out = go(Fake(setup(), [gone], {9: [r(7, "failure", "a")]}))
    check(code == 0, f"リポジトリに無い workflow を見た: {out}")
    red_range_idle()
    red_range_later()
    print("RED_RANGE_OK")


def job(name: str, conclusion: str, steps: int, i: int = 0) -> Row:
    return {"databaseId": i, "name": name, "conclusion": conclusion, "steps": [{"name": "s", "conclusion": conclusion}] * steps}


IDLE_JOBS = [job("test", "success", 12), job("works 0", "cancelled", 0), job("works 1", "cancelled", 0)]
RED_ONLY = {1: [r(7, "failure", "a"), r(6, "success", "0")]}


def red_range_idle() -> None:
    """落ちた job がどれも step 0 の取り消し（ランナーを割り当てられなかった回。2026-11-04 の run 41853036922 の形）なら範囲の代わりにそう書く。"""
    idle, red = IDLE_JOBS, RED_ONLY
    code, out = go(Fake(setup(), [TEST], red, jobs={7: idle}))
    check(code == 1 and "job 2 " in out and "gh run rerun 7 --failed" in out and "git log" not in out,
          f"step 0 の取り消しだけの赤を commit の赤と書いた: {out}")
    code, out = go(Fake(setup(), [TEST], red, jobs={7: idle + [job("test 2", "failure", 12)]}))
    check(code == 1 and "git log 00000000..aaaaaaaa" in out and "rerun" not in out, f"step の有る落ちた job の赤を範囲で書かない: {out}")
    for odd in ([job("works 2", "failure", 0)], [{"databaseId": 0, "name": "works 3", "conclusion": "cancelled"}]):
        code, out = go(Fake(setup(), [TEST], red, jobs={7: odd}))
        want = "rerun" in out if "steps" not in odd[0] else "rerun" not in out
        check(code == 1 and want, f"step の無い failure を取り消しと見たか、steps の無い取り消しを見分けない: {odd} {out}")


def red_range_later() -> None:
    """その赤より後の push の run が途中のときの見分けと、job を読めない回・job を読む所の利用制限の回の扱い。"""
    idle, red = IDLE_JOBS, RED_ONLY
    # その赤より後の push の run が途中なら、その run が赤の commit を含めて試すので決着まで黙る（2026-12-07 の run 47784705804 の形）
    later = {1: [r(8, None, "b", at="2026-10-18T11:00:00Z", status="in_progress"), r(7, "failure", "a"), r(6, "success", "0")]}
    d = setup()
    with open(os.path.join(d, cw.STATE), "w", encoding="utf-8") as f:
        json.dump({"told": [".github/workflows/test.yml:red:6"]}, f)
    code, out = go(Fake(d, [TEST], later, jobs={7: idle}))
    check(code == 0 and "run 8" in out and "rerun" not in out, f"後の run が途中なのに、ランナーの取り消しの赤を知らせた: {code} {out}")
    check(list(told(d)) == [KEY], f"後の run を待つ間に、前に知らせた記録を消した: {told(d)}")
    code, out = go(Fake(setup(), [TEST], later, jobs={7: idle + [job("test 2", "failure", 12)]}))
    check(code == 1 and "git log 00000000..aaaaaaaa" in out, f"後の run が途中でも、commit の赤は知らせる: {out}")
    done = {1: [r(8, "cancelled", "b", at="2026-10-18T11:00:00Z"), r(7, "failure", "a"), r(6, "success", "0")]}
    code, out = go(Fake(setup(), [TEST], done, jobs={7: idle}))
    check(code == 1 and "gh run rerun 7 --failed" in out, f"後の run が途中でないのに、ランナーの取り消しの赤を黙った: {out}")
    code, out = go(Fake(setup(), [TEST], red, view_err="HTTP 502"))
    check(code == 1 and "git log 00000000..aaaaaaaa" in out and "HTTP 502" in out, f"job を読めない回に赤を黙った: {out}")
    code, out = go(Fake(setup(), [TEST], red, view_err="gh: API rate limit exceeded (HTTP 403)"))
    check(code == 0 and "API rate limit" in out, f"job を読む所の利用制限を赤の知らせにした: {code} {out}")


def _second_look(rows: Iterable[Row]) -> tuple[int, str]:
    """受信箱のログが rows の置き場で、同じ赤（KEY）を 2 度見たときの、2 度目の (終わりの値, 出力)。"""
    fake = Fake(setup(rows), [TEST], RED_ONLY)
    go(fake)
    return go(fake)


# 回したまま開いているタスク。OLD は回してから REPEAT を過ぎ、NEW は REPEAT の内。STALE は、後から来たのに REPEAT を過ぎた物
OLD: Row = {"kind": "ask", "status": "queued", "id": "20261017-000000-bbbbbb", "title": TITLE,
       "at": (NOW - cw.REPEAT - datetime.timedelta(hours=2)).timestamp()}
NEW: Row = dict(OLD, id="20261019-000000-cccccc", at=(NOW - cw.REPEAT + datetime.timedelta(hours=2)).timestamp())
STALE = NEW | {"at": OLD["at"]}


def _told_only_new_item() -> None:
    """タスクが開いている間は黙り、新しい件が出れば、その件だけを知らせる。"""
    ask = {"kind": "ask", "status": "queued", "id": "20261019-000000-aaaaaa", "title": TITLE}
    fake = Fake(setup(handed(ask)), [TEST], dict(RED_ONLY))
    check(go(fake)[0] == 1, "最初の赤を知らせない")
    code, out = go(fake)
    check(code == 0 and "知らせ済み" in out, f"タスクが開いているのに知らせ直した: {code} {out}")
    fake.workflows.append({"id": 2, "name": "cover-moved", "path": ".github/workflows/cover-moved.yml", "state": "active"})
    fake.runs[2] = [r(20, "failure", "d", event="schedule")]
    code, out = go(fake)
    check(code == 1 and "cover-moved" in out and "test.yml" not in out, f"新しい件だけを知らせない: {out}")


def _told_again_after_repeat() -> None:
    """回した時刻が在り、REPEAT の内なら黙り、過ぎたら同じ件を、開いたタスクのタスク番号を添えて知らせ直す。"""
    code, out = _second_look(handed(OLD, NEW))
    check(code == 0 and f"{datetime.datetime.fromtimestamp(NEW['at'], datetime.timezone.utc) + cw.REPEAT:%Y-%m-%d %H:%M} UTC" in out,
          f"回してから REPEAT の内のタスクが開いているのに知らせ直した: {code} {out}")
    code, out = _second_look(handed(STALE, OLD))
    check(code == 1 and "run 7" in out and OLD["id"] in out and NEW["id"] in out and "--withdraw" in out,
          f"開いたまま REPEAT を過ぎたタスクの件を知らせ直さない: {code} {out}")
    check("--withdraw" not in out.strip().splitlines()[-1], f"数の行が最後に無い: {out}")


def _told_while_waiting() -> None:
    """人の回答待ち（--wait）のタスクは、REPEAT を過ぎても閉じよと言わず、回答待ちと訳を添える（タスク a58669）。"""
    wait = {"kind": "waiting", "id": OLD["id"], "why": "持ち主の答え", "parked": True, "at": OLD["at"] + 60}
    code, out = _second_look(handed(STALE, OLD) + [wait])
    check(code == 1 and "run 7" in out and f"回答待ち（{wait['why']}）" in out and OLD["id"] in out and NEW["id"] in out,
          f"回答待ちのタスクを、開いたまま REPEAT を過ぎた件として知らせない: {code} {out}")
    check(OLD["id"] not in "".join(x for x in out.splitlines() if "--withdraw" in x),
          f"回答待ちのタスクを --withdraw で閉じよと言った: {out}")
    # 開いているのが人の回答待ちのタスクだけなら、REPEAT を過ぎても同じ件を知らせ直さず、待つ訳を添えて黙る（部署は止まっていない）
    code, out = _second_look(handed(OLD) + [wait])
    check(code == 0 and f"回答待ちのタスク {OLD['id']}" in out,
          f"開いているのが回答待ちのタスクだけなのに、REPEAT を過ぎた件として知らせ直した: {code} {out}")


def told_while_open() -> None:
    _told_only_new_item()
    _told_again_after_repeat()
    _told_while_waiting()
    print("TOLD_WHILE_OPEN_OK")


OFTEN = f"{TEST['path']}{cw.OFTEN_KEY}"


def _at(hm: tuple[int, int]) -> float:
    return datetime.datetime(2026, 10, 19, *hm, tzinfo=datetime.timezone.utc).timestamp()


def waiting(ask_id: str) -> Row:
    """人の回答待ち（--wait）の行。台帳は行を時刻の順に読むので、下のタスク（9:05 まで）を回した後の時刻にする。"""
    return {"kind": "waiting", "id": ask_id, "why": "持ち主の答え", "parked": True, "at": _at((9, 6))}


def _told_dir(rows: Iterable[Row], *keys: str) -> str:
    """受信箱のログが rows で、件 keys を前に知らせた（落ちた試験の名前は読めなかった）置き場。"""
    d = setup(rows)
    cw.save_state(os.path.join(d, cw.STATE), dict.fromkeys(keys))
    return d


BOTH_ASK = {"kind": "ask", "status": "queued", "id": "20261019-000000-aaaaaa", "title": TITLE, "at": _at((9, 0))}


def _other_cause_is_not_quiet() -> None:
    """ほかの件（前の緑からの赤・赤が多い）だけを載せたタスクと、鍵の行の無い前の版のタスクは、開いていても黙らせない。"""
    for keys in ((f"{TEST['path']}:red:1", OFTEN), (OFTEN,), ()):
        check(_second_look(handed(BOTH_ASK, keys=keys) + [waiting(BOTH_ASK["id"])])[0] == 1,
              f"ほかの件のタスク {keys} が開いているだけで、赤を黙った")


def _question_of_closed_ask() -> None:
    """赤と「赤が多い」を一緒に載せたタスクが、持ち主への問いを生んで閉じた: 問いが答え待ちでも、閉じた後に決着した赤は知らせる。"""
    child = {"kind": "ask", "status": "queued", "id": "20261019-000000-bbbbbb", "title": "問い", "cause": BOTH_ASK["id"], "at": _at((9, 5))}
    closed = {"kind": "deliver", "ask": BOTH_ASK["id"], "at": _at((9, 10))}
    d = _told_dir(handed(BOTH_ASK, keys=(KEY, OFTEN)) + [child, waiting(child["id"]), closed], KEY, OFTEN)
    fake = Fake(d, [TEST], {1: list(RED_ONLY[1])})
    code, out = go(fake)
    check(code == 0, f"閉じる前に決着した赤を知らせ直した: {code} {out}")
    fake.runs[1].insert(0, r(8, "failure", "b", "2026-10-19T11:00:00Z"))
    code, out = go(fake)
    check(code == 1 and "run 8" in out, f"「赤が多い」の回答待ちが、閉じた後に決着した赤を黙らせた: {code} {out}")
    # 「赤が多い」の件そのものは、その問いの答えを待つ間は黙る
    log = cw.mine(os.path.join(d, *cw.deliver.INBOX), lambda place: None)
    got = {key: [x.id for x in cw.covering(log, key).still] for key in (KEY, OFTEN)}
    check(got == {KEY: [], OFTEN: [child["id"]]}, f"回答待ちの問いを、「赤が多い」の件のタスクとして数えない: {got}")


def by_cause() -> None:
    """黙らせるのは同じ件のタスクだけ。"""
    _other_cause_is_not_quiet()
    _question_of_closed_ask()
    # 赤を直すタスクそのもの（回したタスク）が答え待ちなら、同じ赤は黙る
    d = _told_dir(handed(BOTH_ASK, keys=(KEY, OFTEN)) + [waiting(BOTH_ASK["id"])], KEY, OFTEN)
    code, out = go(Fake(d, [TEST], RED_ONLY))
    check(code == 0, f"回したタスクそのものが答え待ちなのに、同じ赤を知らせ直した: {code} {out}")
    # 出力の鍵の行が、次の回の見分けに通る
    out = go(Fake(setup(), [TEST], RED_ONLY))[1]
    check(cw.keys_of(out) == {KEY}, f"知らせた件の鍵を出力から読めない: {out}")
    print("BY_CAUSE_OK")


def _log_of(name: str, *lines: str) -> str:
    """gh run view --job --log-failed の形（<job>\t<step>\t<時刻> <行>）。"""
    return "".join(f"{name}\ttests/run.sh\t2026-10-18T10:00:00.1234567Z {x}\n" for x in lines)


class _GrowingRed:
    """最後の緑（run 6）の後に赤が続く workflow の見張り。タスクは開いたまま。"""

    def __init__(self) -> None:
        self.d = setup(handed({"kind": "ask", "status": "queued", "id": "20261019-000000-aaaaaa", "title": TITLE}))
        self.fake = Fake(self.d, [TEST], {1: [r(6, "success", "0")]})

    def look(self) -> Look:
        """見張りを 1 回回した (終わりの値, 出力, 知らせた件の鍵 → 覚えた名前)。"""
        code, out = go(self.fake)
        return code, out, told(self.d)

    def later(self, i: int, *jobs: tuple[str, str, list[str] | None]) -> Look:
        """赤の run i が足された後の look。jobs は (job の名前, 結論, 落ちた step のログの行。step が無ければ None) の並び。"""
        self.fake.runs[1].insert(0, r(i, "failure", "b"))
        self.fake.jobs[i] = [job(name, how, 0 if lines is None else 1, i * 10 + n) for n, (name, how, lines) in enumerate(jobs)]
        self.fake.logs_of.update({i * 10 + n: _log_of(name, *(lines or [])) for n, (name, _, lines) in enumerate(jobs)})
        return self.look()


def _grown_names(red: _GrowingRed) -> None:
    """試験の名前の読める赤。増えた名前だけを知らせ、直った名前は忘れる。"""
    a, b, c = "ERROR: test_a (m.A.test_a)", "FAIL: m.B.test_b", "FAIL: test_c (m.C.test_c) (spelled='/tmp/x')"
    code, out, names = red.later(7, ("ubuntu", "failure", [a]))
    check(code == 1 and "m.A.test_a" in out and names == {KEY: ["m.A.test_a"]}, f"落ちた試験の名前を出して覚えない: {code} {out} {names}")
    code, out, _ = red.later(8, ("ubuntu", "failure", [a]), ("windows", "failure", [a]))
    check(code == 0, f"顔ぶれの同じ赤（ほかの OS の同じ試験）を知らせ直した: {code} {out}")
    # 増えた名前は、落ちた試験の一覧と、増えた物の一覧に 2 度出る
    code, out, _ = red.later(9, ("ubuntu", "failure", [a, b]))
    check(code == 1 and (out.count("m.A.test_a"), out.count("m.B.test_b")) == (1, 2), f"落ちた試験が増えたのに、増えた名前を添えて知らせない: {code} {out}")
    code, out, names = red.later(10, ("ubuntu", "failure", [b]), ("windows", "cancelled", None))
    check(code == 0 and names == {KEY: ["m.A.test_a", "m.B.test_b"]}, f"取り消された job の在る回に、見えない試験を直ったと見た: {code} {out} {names}")
    code, out, names = red.later(11, ("ubuntu", "failure", [b]))
    check(code == 0 and names == {KEY: ["m.B.test_b"]}, f"直った試験を忘れない: {code} {out} {names}")
    code, out, _ = red.later(12, ("ubuntu", "failure", [a, b, c]))
    check(code == 1 and out.count("m.B.test_b") == 1 and out.count("m.A.test_a, m.C.test_c") == 1, f"直った後にまた落ちた試験を、増えたと数えない: {code} {out}")


def _grown_without_names(red: _GrowingRed) -> None:
    """試験の名前を読めない赤。job と step・行の字を名前の代わりにする。"""
    code, out, _ = red.later(13, ("lint", "failure", ["名前の無い失敗"]))
    check(code == 1 and ": lint " in out, f"試験の名前の無い job は、job と落ちた step を名前にする: {code} {out}")
    code, out, _ = red.later(14, ("lint", "failure", ["名前の無い失敗"]), ("windows", "cancelled", []))
    check(code == 1 and ": windows " in out, f"step の途中で打ち切られた job を、増えたと数えない: {code} {out}")
    code, out, _ = red.later(15, ("ubuntu", "failure", ["ERROR: test_a (m.A.test_a)", "  FAIL shellcheck x"]))
    check(code == 1 and "shellcheck x" in out, f"名前の区切りの無い赤の行を、落ちた物に数えない: {code} {out}")


def grown() -> None:
    """赤が続く間の、落ちた試験の顔ぶれ。タスクは開いたまま。"""
    red = _GrowingRed()
    _grown_names(red)
    _grown_without_names(red)
    # ログを読めない回は、覚えた名前を消さず、増えたとも見ない
    before, red.fake.view_err = told(red.d), "HTTP 502"
    code, out, names = red.look()
    check(code == 0 and names == before, f"ログを読めない回に、覚えた名前を替えたか知らせ直した: {code} {out} {names}")
    print("GROWN_OK")


def cross() -> None:
    # 依頼元の会社の受信箱を、行の boss.inbox（受信箱を直に指す）と from.place（作業場から git で引く）の 2 つの道で指す
    for via in ("boss", "place"):
        place = tempfile.mkdtemp(prefix="place-", dir=RUN)   # 依頼元の会社の作業場
        other = cw.deliver.inbox_of(os.path.join(place, ".git"))
        os.makedirs(other)
        ask = {"kind": "ask", "status": "queued", "id": "20261019-000000-aaaaaa", "title": TITLE,
               "at": datetime.datetime(2026, 10, 19, 11, 0, tzinfo=datetime.timezone.utc).timestamp()}
        ask.update({"boss": {"inbox": other}} if via == "boss" else {"from": {"place": place}})
        d = setup(handed(ask))
        fake = Fake(d, [TEST], {1: [r(7, "failure", "a", "2026-10-18T10:00:00Z"), r(6, "success", "0")]})
        fake.places[place] = os.path.dirname(os.path.dirname(other))
        go(fake)
        code, out = go(fake)
        check(code == 0 and "run 7" not in out, f"{via}: 結果報告の無いタスクを閉じたとみた: {code} {out}")
        with open(os.path.join(other, cw.deliver.LOG), "w", encoding="utf-8") as f:   # 結果報告の行は依頼元の会社の受信箱にだけ在る
            f.write(json.dumps({"kind": "deliver", "ask": ask["id"], "at": ask["at"] + 600}) + "\n")
        fake.runs[1].insert(0, r(8, "failure", "b", "2026-10-19T11:30:00Z"))
        code, out = go(fake)
        check(code == 1 and "run 8" in out, f"{via}: ほかの会社の受信箱にだけ結果報告が在るタスクを開いているとみた: {code} {out}")
    print("CROSS_OK")


REOPEN_ASK = {"kind": "ask", "status": "queued", "id": "20261019-000000-aaaaaa", "title": TITLE}


def _log(d: str, *rows: Row) -> None:
    with open(os.path.join(d, *cw.deliver.INBOX, cw.deliver.LOG), "a", encoding="utf-8") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)


HELD = {"kind": "ask", "status": "sent", "id": "20261019-000000-cccccc", "title": TITLE, "at": _at((8, 0))}


def reopen_closed() -> None:
    """タスクが閉じた後に、同じ赤を知らせ直すかの見分け。"""
    ask = REOPEN_ASK
    d = setup(handed(ask))
    fake = Fake(d, [TEST], {1: [r(7, "failure", "a", "2026-10-18T10:00:00Z"), r(6, "success", "0")]})
    go(fake)
    closed = datetime.datetime(2026, 10, 18, 11, 0, tzinfo=datetime.timezone.utc).timestamp()
    with open(os.path.join(d, *cw.deliver.INBOX, cw.deliver.LOG), "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "deliver", "ask": ask["id"], "at": closed}) + "\n")
    fake.runs[1].insert(0, r(8, None, "b", "2026-10-18T10:50:00Z", status="in_progress"))
    code, out = go(fake)
    check(code == 0, f"閉じた後に、戻しの run の決着を待たずに同じ赤を知らせ直した: {code} {out}")
    # 閉じる前に始まり、閉じた後に赤で決着した run(戻しを push してすぐ結果報告した)。知らせられなかった結果報告は閉じたに数えない
    with open(os.path.join(d, *cw.deliver.INBOX, cw.deliver.LOG), "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "deliver", "ask": ask["id"], "status": "failed", "at": closed + 2700}) + "\n")
        f.write(json.dumps({"kind": "deliver", "ask": ask["id"], "for": "x", "at": closed + 2800}) + "\n")
    fake.runs[1][0] = r(8, "failure", "b", "2026-10-18T10:50:00Z", updated="2026-10-18T11:30:00Z")
    code, out = go(fake)
    check(code == 1 and "run 8" in out, f"閉じた後に決着した赤を知らせ直さない: {code} {out}")
    fake.runs[1].insert(0, r(9, "success", "c", "2026-10-18T12:00:00Z"))
    code, out = go(fake)
    check(code == 0 and not told(d), f"緑に戻った件を忘れない: {code} {out} {told(d)}")
    d = setup()
    fake = Fake(d, [TEST], {1: [r(7, "failure", "a"), r(6, "success", "0")]})
    go(fake)
    check(go(fake)[0] == 1, "タスクになった記録の無い件を知らせ直さない")


def reopen_spawned() -> None:
    """閉じたタスクが直しをほかの部署へ回していれば（cause がそのタスクを指すタスク。孫まで）、回したタスクが開いている間は、閉じた後に決着した
    赤も黙る。回したタスクが全部閉じた後は、その後に決着した赤だけ知らせ直す。"""
    ask = REOPEN_ASK
    d = setup(handed(ask))
    fake = Fake(d, [TEST], {1: [r(7, "failure", "a", "2026-10-18T10:00:00Z"), r(6, "success", "0")]})
    go(fake)
    child = {"kind": "ask", "status": "sent", "id": "20261019-000000-bbbbbb", "title": "直しの頼み", "cause": ask["id"], "at": _at((9, 0))}
    grand = {"kind": "ask", "status": "queued", "id": "20261019-000000-cccccc", "title": "直しの続き", "cause": child["id"], "at": _at((9, 5))}
    _log(d, child, grand, {"kind": "deliver", "ask": ask["id"], "at": _at((9, 0))})
    fake.runs[1].insert(0, r(8, "failure", "b", "2026-10-19T08:00:00Z", updated="2026-10-19T09:30:00Z"))
    code, out = go(fake)
    check(code == 0, f"直しを回したタスクが開いているのに、閉じた後に決着した赤を知らせ直した: {code} {out}")
    _log(d, {"kind": "deliver", "ask": child["id"], "at": _at((9, 10))})
    code, out = go(fake)
    check(code == 0, f"孫のタスクが開いているのに、知らせ直した: {code} {out}")
    _log(d, {"kind": "deliver", "ask": grand["id"], "at": _at((11, 0))})
    code, out = go(fake)
    check(code == 0, f"回したタスクが閉じる前に決着した赤を、閉じた後に知らせ直した: {code} {out}")
    fake.runs[1].insert(0, r(9, "failure", "c", "2026-10-19T11:00:00Z", updated="2026-10-19T11:30:00Z"))
    code, out = go(fake)
    check(code == 1 and "run 9" in out, f"回したタスクが全部閉じた後に決着した赤を知らせ直さない: {code} {out}")


def reopen_unhanded() -> None:
    """知らせた件をタスクに渡せなかったときの見分け（渡せなかった後は、渡せたタスクが積まれるまで知らせ直す）。"""
    # 前のタスクが閉じた後、知らせた件をタスクに渡せなかった（最後の行が failed）なら、閉じた時刻で黙らずに知らせ直す。渡せたら黙る
    old = {"kind": "ask", "status": "sent", "id": "20261001-000000-aaaaaa", "title": TITLE, "at": 1.0}
    d = setup(handed(old) + [{"kind": "deliver", "ask": old["id"], "at": 2.0}])
    fake = Fake(d, [dict(TEST, state="disabled_manually")], {1: [r(6, "success", "0")]})
    check(go(fake)[0] == 1, "止められた workflow を知らせない")
    lost = {"kind": "ask", "status": "failed", "id": "20261019-000000-bbbbbb", "title": TITLE, "at": _at((9, 0))}
    _log(d, *handed(lost))
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"タスクに渡せなかった件を、前のタスクが閉じた時刻で黙った: {code} {out}")
    _log(d, {**lost, "status": "sent", "at": _at((9, 5))})
    code, out = go(fake)
    check(code == 0, f"渡し直せたタスクが開いているのに知らせ直した: {code} {out}")
    # 別のタスクが開いている間に渡せなかった件は、そのタスクが開いていても、後で閉じても知らせ直す
    held = {"kind": "ask", "status": "sent", "id": "20261019-000000-cccccc", "title": TITLE, "at": _at((8, 0))}
    d = setup(handed(held))
    fake = Fake(d, [dict(TEST, state="disabled_manually")], {1: [r(6, "success", "0")]})
    check(go(fake)[0] == 1, "止められた workflow を知らせない")
    _log(d, *handed({**lost, "at": _at((9, 0))}))
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"渡せなかった件を、開いている別のタスクで黙った: {code} {out}")
    _log(d, {**held, "take": "X0", "at": _at((9, 30))})
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"開いているタスクの回し直しの行を、渡せたタスクと見て黙った: {code} {out}")
    _log(d, {"kind": "deliver", "ask": held["id"], "at": _at((10, 0))})
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"渡せなかった件を、後で閉じた別のタスクの時刻で黙った: {code} {out}")


def reopen_missing_row() -> None:
    """タスクの行を書く前に落ちた外れと、生んだタスクの失敗・送り出しの見分け。"""
    held = HELD
    # タスクの行を書く前に落ちた（回す先の部署を引けない・部署が埋まっている）ときは、外れの行のタスク番号にタスクの行が無い
    d = setup(handed(held))
    fake = Fake(d, [dict(TEST, state="disabled_manually")], {1: [r(6, "success", "0")]})
    go(fake)
    _log(d, {"kind": "miss", "role": "点検", "tool": cw.TOOL, "ask": "20261019-000000-dddddd", "code": 1, "at": _at((9, 0)),
             "tail": tail("d", f"{TEST['path']}:state:disabled_manually")})
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"タスクの行の無い外れを、渡せたと見て黙った: {code} {out}")
    _log(d, *handed({"kind": "ask", "status": "sent", "id": "20261019-000000-eeeeee", "title": TITLE, "at": _at((9, 30))}))
    code, out = go(fake)
    check(code == 0, f"渡し直せたタスクが開いているのに知らせ直した: {code} {out}")
    # 回したタスクが生んだタスク（直しのタスク）の失敗は、知らせた件の渡し損ねではない。生んだタスクを送り出しても、渡し損ねは消えない
    d = setup(handed(held))
    fake = Fake(d, [dict(TEST, state="disabled_manually")], {1: [r(6, "success", "0")]})
    go(fake)
    _log(d, {"kind": "ask", "status": "failed", "id": "20261019-000000-ffffff", "title": "直しの頼み", "cause": held["id"], "at": _at((9, 0))})
    code, out = go(fake)
    check(code == 0, f"生んだタスクの失敗を、知らせた件の渡し損ねと見た: {code} {out}")
    _log(d, {"kind": "miss", "role": "点検", "tool": cw.TOOL, "ask": "20261019-000000-dddddd", "code": 1, "at": _at((9, 10)),
             "tail": tail("d", f"{TEST['path']}:state:disabled_manually")},
         {"kind": "ask", "status": "sent", "id": "20261019-000000-gggggg", "title": "直しの頼み", "cause": held["id"], "at": _at((9, 30))})
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"生んだタスクを送り出したので、渡し損ねを渡せたと見た: {code} {out}")


def reopen_merged_miss() -> None:
    """同じ出力の外れが開いているタスクに渡っていれば、askflow.ask は同じ中身のタスクに重ねてタスクの行を書かない。渡し損ねに数えない。"""
    held = HELD
    d = setup(handed(held))
    fake = Fake(d, [dict(TEST, state="disabled_manually")], {1: [r(6, "success", "0")]})
    go(fake)
    miss = {"kind": "miss", "role": "点検", "tool": cw.TOOL, "input": {}, "code": 1, "tail": tail("止められた", f"{TEST['path']}:state:disabled_manually")}
    _log(d, {**miss, "ask": held["id"], "at": _at((8, 0))}, {**miss, "ask": "20261019-000000-hhhhhh", "at": _at((9, 0))})
    code, out = go(fake)
    check(code == 0, f"開いているタスクに重ねた外れを、渡し損ねと見た: {code} {out}")
    _log(d, {"kind": "deliver", "ask": held["id"], "at": _at((9, 20))})
    code, out = go(fake)
    check(code == 0, f"重ねた先のタスクが後で閉じたので、重ねた外れを渡し損ねと見た: {code} {out}")
    _log(d, {**miss, "tail": tail("別の件", f"{TEST['path']}:state:disabled_manually"), "ask": "20261019-000000-iiiiii", "at": _at((9, 10))})
    code, out = go(fake)
    check(code == 1 and "disabled_manually" in out, f"出力の違う外れを、重ねたと見て黙った: {code} {out}")


def reopen_after_close() -> None:
    reopen_closed()
    reopen_spawned()
    reopen_unhanded()
    reopen_missing_row()
    reopen_merged_miss()
    print("REOPEN_AFTER_CLOSE_OK")


def age() -> None:
    d = setup()
    # 定期の run を見るのは、リポジトリのファイルの on に schedule が在る workflow（claude-latest.yml）だけ
    wfs = [{"id": 3, "name": "cover-moved", "path": ".github/workflows/cover-moved.yml", "state": "active"},
           {"id": 2, "name": "claude-latest", "path": ".github/workflows/claude-latest.yml", "state": "disabled_inactivity"}]
    weekly = [r(22, "success", "c", "2026-10-05T03:17:00Z", "schedule"), r(21, "success", "b", "2026-09-28T03:17:00Z", "schedule"),
              r(20, "success", "a", "2026-09-21T03:17:00Z", "schedule")]
    code, out = go(Fake(d, wfs, {2: weekly}))
    check(code == 1 and "gh workflow run cover-moved.yml" in out, f"回っていない workflow を知らせない: {out}")
    check("disabled_inactivity" in out and "gh workflow enable claude-latest.yml" in out, f"止められた workflow を知らせない: {out}")
    check("定期の run が止まっている" in out, f"古い定期の run を知らせない: {out}")
    # ファイルの on から schedule を外した workflow（test.yml は push の起動だけ）は、外す前の定期の run が古くても止まったと読まない
    # （2026-12-05 に mutation.yml の schedule を外した。タスク 613c1d）
    code, out = go(Fake(setup(), [TEST], {1: weekly}))
    check(code == 0, f"schedule の無い workflow の古い定期の run を止まったと見た: {code} {out}")
    fresh = [r(23, "success", "d", "2026-10-12T03:17:00Z", "schedule")] + weekly
    code, out = go(Fake(setup(), [dict(wfs[1], state="active")], {2: fresh}))
    check(code == 0, f"間隔の内の定期の run を止まったと見た: {out}")
    pushes = [r(300 + i, "success", "e", "2026-10-19T00:00:00Z") for i in range(gh_runs.RUNS)]
    code, out = go(Fake(setup(), [dict(wfs[1], state="active")], {2: pushes + weekly}))
    check(code == 1 and "定期の run が止まっている" in out, f"push の run に埋もれた定期の run を見ない: {out}")
    print("AGE_OK")


def unreadable() -> None:
    code, out = go(Fake(setup(), [TEST], {}, broken=True))
    check(code == 1 and "読めなかった" in out and "HTTP 502" in out, f"gh の失敗を黙った: {code} {out}")
    code, out = go(Fake(setup(), [TEST], {}, broken=True), '{"dry_run": true}')
    check(code == 1 and "HTTP 502" in out, f"dry_run の gh の失敗を 1 で知らせない: {code} {out}")
    for bad in ("[1]", "{"):
        code, out = go(Fake(setup(), [TEST], {}), bad)
        check(code == 2, f"読めない入力 {bad} を 2 で止めない: {code} {out}")
    print("UNREADABLE_OK")


def limited() -> None:
    # 2 次の制限の文は GitHub の答えの形（頭に "rate limit" が在り、末尾の 300 字には残らない長さ）
    err = ("gh: You have exceeded a secondary rate limit. Please wait a few minutes before you try again. If you reach out to GitHub "
           "Support for help, please include the request ID 0000:0000:0000000:0000000:00000000 and timestamp 2026-10-28 23:45:16 UTC. "
           "For more on scraping GitHub and how it may affect your rights, please review our Terms of Service "
           "(https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) (HTTP 403)")
    d = setup()
    with open(os.path.join(d, cw.STATE), "w", encoding="utf-8") as f:
        json.dump({"told": {"a:red:1": ["t"]}}, f)
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err), '{"dry_run": true}')
    check(code == 0 and "limited" not in state_of(d), f"dry_run の利用制限で時刻を覚えた: {code} {out} {state_of(d)}")
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err))
    check(code == 0 and "secondary rate limit" in out and state_of(d) == {"told": {"a:red:1": ["t"]}, "limited": NOW.timestamp()},
          f"利用制限を黙って覚えない: {code} {out} {state_of(d)}")
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err), now=NOW + cw.REPEAT)
    check(code == 0 and state_of(d)["limited"] == NOW.timestamp(), f"REPEAT のうちに知らせたか、当たり始めた時刻を替えた: {code} {out} {state_of(d)}")
    later = NOW + cw.REPEAT + datetime.timedelta(hours=1)
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err), '{"dry_run": true}', now=later)
    check(code == 0 and "secondary rate limit" in out and state_of(d)["limited"] == NOW.timestamp(),
          f"dry_run の REPEAT を過ぎた利用制限を 0 で出さないか、時刻を替えた: {code} {out} {state_of(d)}")
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err), now=later)
    check(code == 1 and "secondary rate limit" in out and state_of(d)["limited"] == later.timestamp(), f"REPEAT を過ぎた利用制限を黙った: {code} {out} {state_of(d)}")
    code, out = go(Fake(d, [TEST], {}, broken=True, err="HTTP 403: Resource not accessible by integration"), now=later)
    check(code == 1 and "HTTP 403" in out and state_of(d)["limited"] == later.timestamp(), f"利用制限でない 403 を黙った: {code} {out}")
    code, out = go(Fake(d, [], {}), now=later)
    check(code == 0 and "limited" not in state_of(d), f"読めた回に利用制限の時刻を消さない: {code} {out} {state_of(d)}")
    print("LIMITED_OK")


def unreachable() -> None:
    # 2026-11-19 にタスク 68e152 を生んだ文の形（gh の run list が proxy への接続の時間切れで落ちた）
    err = ('Get "https://api.github.com/repos/o/r/actions/workflows/1": proxyconnect tcp: dial tcp 192.0.2.10:8080: i/o timeout')
    d = setup()
    with open(os.path.join(d, cw.STATE), "w", encoding="utf-8") as f:
        json.dump({"told": {"a:red:1": ["t"]}}, f)
    code, out = go(Fake(d, [TEST], {}, broken=True, err=err))
    check(code == 0 and "i/o timeout" in out and state_of(d) == {"told": {"a:red:1": ["t"]}, "limited": NOW.timestamp()},
          f"通信の失敗を黙って覚えない: {code} {out} {state_of(d)}")
    code, out = go(Fake(d, [TEST], {}, broken=True, err="gh: API rate limit exceeded (HTTP 403)"), now=NOW + cw.REPEAT)
    check(code == 0 and state_of(d)["limited"] == NOW.timestamp(), f"利用制限に替わったら時刻を替えた: {code} {out} {state_of(d)}")
    later = NOW + cw.REPEAT + datetime.timedelta(hours=1)
    code, out = go(Fake(d, [TEST], {}, broken=True, err="error connecting to api.github.com"), now=later)
    check(code == 1 and "error connecting to" in out and state_of(d)["limited"] == later.timestamp(), f"REPEAT を過ぎた通信の失敗を黙った: {code} {out} {state_of(d)}")
    code, out = go(Fake(setup(), [TEST], {}, broken=True, err="HTTP 502: Bad Gateway"))
    check(code == 1 and "HTTP 502" in out, f"届いた上での 502 を黙った: {code} {out}")
    code, out = go(Fake(d, [], {}), now=later)
    check(code == 0 and "limited" not in state_of(d), f"読めた回に時刻を消さない: {code} {out} {state_of(d)}")
    for word in gh_runs.NET:
        code, out = go(Fake(setup(), [TEST], {}, broken=True, err=f"gh: something: {word.upper()}"))
        check(code == 0, f"通信の失敗の字 {word} を黙らない: {code} {out}")
    red = {1: [r(2, "failure", "b"), r(1, "success", "a")]}
    code, out = go(Fake(setup(), [TEST], red, view_err="dial tcp 140.82.112.6:443: i/o timeout"))
    check(code == 0 and "i/o timeout" in out, f"job を読む所の通信の失敗を赤の知らせにした: {code} {out}")
    print("UNREACHABLE_OK")


def commits(*pairs: tuple[str, str]) -> str:
    """git log --format=%h%x00%B%x1e の出力の形。pairs は (短い印, メッセージ) の並び。"""
    return "".join(f"{h}\x00{body}\n\x1e\n" for h, body in pairs)


FIX = commits(("80d81b98", "fix(tests): 腕に os を足す\n\n週 1 回の mutation の CI（run 42609686710）で赤だった"), ("1558311f", "chore: 版を上げる"))
FIXED_RED = {1: [r(42609686710, "failure", "a"), r(6, "success", "0")]}   # FIX が番号を書いた赤


def _fixed_is_quiet() -> None:
    """赤の run の番号を書いた commit が後に在れば、直し済みとみて黙る。"""
    d = setup()
    fake = Fake(d, [TEST], FIXED_RED, log=(0, FIX))
    code, out = go(fake)
    check(code == 0 and "80d81b98" in out and "/runs/42609686710" not in out, f"run の番号を書いた commit が在るのに知らせた: {code} {out}")
    check(bool(fake.logs) and fake.logs[0][-1] == "aaaaaaaa..origin/main", f"赤の run の commit から origin/main までを読んでいない: {fake.logs}")
    check(not told(d), f"直し済みとみた赤を知らせ済みに覚えた: {told(d)}")
    # この clone で前に知らせた赤が直し済みになっても、知らせた記録は消さない（直った件を忘れるのは、赤が見えなくなったときだけ）
    d = _told_dir((), KEY)
    code, out = go(Fake(d, [TEST], FIXED_RED, log=(0, FIX)))
    check(code == 0 and list(told(d)) == [KEY], f"知らせた赤が直し済みになったら、知らせた記録を消した: {code} {out} {told(d)}")


def _fixed_beside_other_red() -> None:
    """直し済みの赤と、ほかの workflow の直していない赤が並べば、直していない方だけを知らせて覚える。"""
    moved = {"id": 2, "name": "cover-moved", "path": ".github/workflows/cover-moved.yml", "state": "active"}
    both = {**FIXED_RED, 2: [r(42609686720, "failure", "c"), r(5, "success", "0")]}
    d = setup()
    code, out = go(Fake(d, [TEST, moved], both, log={"aaaaaaaa..origin/main": (0, FIX)}))
    check(code == 1 and "/runs/42609686720" in out and "/runs/42609686710" not in out and list(told(d)) == [f"{moved['path']}:red:5"],
          f"直し済みの赤とほかの赤が並ぶ回に、直していない赤だけを知らせて覚えない: {code} {out} {told(d)}")


def _not_fixed() -> None:
    """番号の桁が違うか、git log を読めなければ、直し済みとみない。"""
    near = commits(("1111111a", "run 426096867101 と 142609686710 の話"))
    code, out = go(Fake(setup(), [TEST], FIXED_RED, log=(0, near)))
    check(code == 1 and "/runs/42609686710" in out, f"桁の違う番号を直し済みと読んだ: {code} {out}")
    code, out = go(Fake(setup(), [TEST], FIXED_RED, log=(128, "")))
    check(code == 1 and "/runs/42609686710" in out, f"git log が読めない回に直し済みとみて黙った: {code} {out}")


def _fixed_then_red_again() -> None:
    """直しの commit が在る後に、別の run が赤で決着した。直しがその run の commit より後かどうかで見分ける。"""
    last = r(42609686799, "failure", "b", "2026-10-19T03:00:00Z")
    newer = {1: [last, *FIXED_RED[1]]}
    # 直しより後の commit b の run が赤で決着した: b より後に番号を書いた commit は無い
    fake = Fake(_told_dir((), KEY), [TEST], newer, log={"aaaaaaaa..origin/main": (0, FIX)})
    code, out = go(fake)
    check(code == 1 and "/runs/42609686799" in out and fake.logs[0][-1] == "bbbbbbbb..origin/main",
          f"直しを含む commit の赤の run を、その run の commit から読み直して知らせない: {code} {out} {fake.logs}")
    # 直しより前の commit b の run が、直しの後に赤で決着した: b より後の直しの commit が、続いた赤の前の run の番号を書いている
    code, out = go(Fake(setup(), [TEST], newer, log={"bbbbbbbb..origin/main": (0, FIX)}))
    check(code == 0 and "80d81b98" in out and "/runs/42609686799" not in out,
          f"直しより前の commit の赤の run を、続いた赤の番号を書いた直しが後に在るのに知らせた: {code} {out}")
    # 最後の緑より前の赤（終わった赤の続き）の番号は、今の赤の直しと読まない
    old = {1: [last, r(6, "success", "0"), r(42609686710, "failure", "a")]}
    code, out = go(Fake(setup(), [TEST], old, log={"bbbbbbbb..origin/main": (0, FIX)}))
    check(code == 1 and "/runs/42609686799" in out, f"最後の緑より前の赤の番号を、今の赤の直しと読んだ: {code} {out}")


def fixed_by_commit() -> None:
    _fixed_is_quiet()
    _fixed_beside_other_red()
    _not_fixed()
    _fixed_then_red_again()
    print("FIXED_BY_COMMIT_OK")


def often() -> None:
    def ago(**kw: float) -> str:
        return (NOW - datetime.timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 新しい順。赤が始まったのは 10・7（8 と続いた赤は 1 回）・5 の 3 回で、どれも 7 日の内。最新は緑なので、赤の件は出ない
    three = [r(11, "success", "f", ago(hours=1)), r(10, "failure", "e", ago(days=1)), r(9, "success", "d", ago(days=1, hours=1)),
             r(8, "failure", "c", ago(days=2)), r(7, "failure", "b", ago(days=2, hours=1)), r(6, "success", "6", ago(days=3)),
             r(5, "failure", "5", ago(days=4)), r(4, "success", "4", ago(days=8))]
    key = f"{TEST['path']}:often"
    starts = [x.id for x in cw.red_starts([gh_runs.Run.of(x) for x in three])]
    check(starts == [10, 7, 5], f"赤の始まりを、続いた赤を 1 回にして数えない: {starts}")
    d = setup()
    code, out = go(Fake(d, [TEST], {1: three}))
    check(code == 1 and "0077" in out and "example.invalid" not in out and list(told(d)) == [key],
          f"7 日に 3 回始まった赤を、見直す条件の件（workflow ごとに 1 つの鍵）だけで知らせない: {code} {out}")
    two = three[:5] + [r(6, "success", "6", ago(days=3)), r(5, "failure", "5", ago(days=9)), r(4, "success", "4", ago(days=10))]
    code, out = go(Fake(setup(), [TEST], {1: two}))
    check(code == 0 and "0077" not in out, f"7 日の内に 2 回だけ始まった赤（7 日より前の 1 回は数えない）を知らせた: {code} {out}")
    idle = [{"databaseId": 0, "name": "works 0", "conclusion": "cancelled", "steps": []}]
    code, out = go(Fake(setup(), [TEST], {1: three}, jobs={5: idle}))
    check(code == 0 and "0077" not in out, f"ランナーを割り当てられなかった赤を数えた: {code} {out}")
    # 読む数（RUNS）が緑の run で埋まって 7 日を覆わなければ、7 日の分を引き直す（偽物の gh は --created を見ずに全部を返す）
    full = [r(1000 + i, "success", "9", ago(minutes=i + 1)) for i in range(gh_runs.RUNS)] + three[1:]
    d = setup()
    code, out = go(Fake(d, [TEST], {1: full}))
    check(code == 1 and list(told(d)) == [key], f"読む数の外の 7 日の赤を引き直さない: {code} {out}")
    print("OFTEN_OK")


def title() -> None:
    # このツールのタスクは、題（nodes/tools.py の miss_title。人が読む字）でなく、works-dispatch が回す前に書く外れの行で見分ける。
    # 題が同じでも外れの行の無いタスク（人が同じ題で打ったタスク）と、ほかのツールの外れが回したタスクは数えない
    ours = {"kind": "ask", "status": "queued", "id": "20261026-000000-cccccc", "title": TITLE, "at": 5.0}
    same = dict(ours, id="20261026-000000-dddddd")
    other = dict(ours, id="20261026-000000-eeeeee", title=cw.tools.miss_title("CI の見張り", "other-tool"))
    d = setup(handed(ours) + [same, {"kind": "miss", "role": "CI の見張り", "tool": "other-tool", "ask": other["id"], "code": 1}, other])
    inbox = os.path.join(d, *cw.deliver.INBOX)
    got = list(cw.mine(inbox, lambda place: None).keys)
    check(got == [ours["id"]], f"tests/ci-watch.py の mine が、外れの行でこのツールのタスクを見分けない: {got}")
    print("TITLE_OK")


if __name__ == "__main__":
    {"red-range": red_range, "told-while-open": told_while_open, "by-cause": by_cause, "grown": grown, "cross": cross, "reopen-after-close": reopen_after_close, "age": age,
     "unreadable": unreadable, "limited": limited, "unreachable": unreachable, "fixed-by-commit": fixed_by_commit, "often": often, "title": title}[sys.argv[1]]()
