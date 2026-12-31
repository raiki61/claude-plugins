#!/usr/bin/env python3
"""main の CI の赤・止まった定期の workflow・1 度も回っていない workflow を、直す担当（点検）の受信箱に届ける（会社の形
.claude/company.toml の役「CI の見張り」のツール。標準 docs/standards/breakage-detection.md の決まり 1・2・6）。

works-dispatch の機械窓口のツールとして、main に入れた後の合図（[[land.after]]）か `dispatch.py --call` で呼ばれる。持ち主は定期の
起動（cron）を置かないと決めているので、main へ入れる動きに乗せる（main へ誰も入れない間は、この見張りも止まる）。知らせる物が在れば、
その行を出して 1 で終わる。works-dispatch がその出力を添えて役の fallback_role（点検）へのタスクに変える（新しい通知の仕組みは作らない）。

見る物（GitHub に登録された全部の workflow。gh workflow list と gh run list --branch main の JSON で読む）:
- 赤: main の最新の決着した run（成功か失敗。取り消し・飛ばしは数えない。読む数の中に決着した run が無ければ、決着ごとに最新を
  引く）が失敗。最後の緑から最新の赤までの commit の範囲を添える
  （main の run は後の push に替えられて取り消されることが多く、どの commit が赤にしたか 1 つに決まらないため）。
  赤の run の落ちた job がどれも、step を 1 つも走らせずに取り消された（cancelled）物なら、commit の範囲の代わりにそう書く（GitHub が
  ランナーを割り当てられずに job を落とした回で、commit の中身は試されていない。step の無い failure などが 1 本でも在れば範囲のまま。2026-11-04 の run 41853036922 は macOS の job 4 本が
  "The job was not acquired by Runner" で段 0 のまま取り消され、run が赤になった。タスク b163a1）。その赤の後に、後の push の run が
  まだ途中なら、その run の決着まで知らせない（後の run が赤の commit を含めて試すので、手は待つことだけ。main へ入れた後の合図で
  呼ばれると、入れたばかりの commit の run は必ず途中なので、待てば済む赤をタスクにしていた。2026-12-07 の run 47784705804 は macOS の
  job 3 本がランナー不足で取り消され、後の run 47927553556 が途中のうちにタスク 7c3b0f が回った）。後の run が決着しないまま
  残る間（承認待ちなど）は黙り続けるが、GitHub は待ちの run を期限で落とすので、決着した後の合図で知らせる
- 止まった定期: schedule の run の間隔（過去の schedule の run の間の、一番長い間）と 1 日を足した長さより、最後の schedule の run が古い。
  GitHub は動きの無いリポジトリの定期の workflow を 60 日で止める。schedule の run は別に引く（push の run が多いと読む数から外れる）。
  schedule の run が 1 件しか無い間は、間隔が分からないので見ない。workflow のファイルの on に schedule が無い物も見ない（定期の起動を
  外した workflow の、外す前の run を止まったと読まない。2026-12-05 に mutation.yml の schedule を外した。タスク 613c1d）
- 回っていない: main に 1 度も run が無い（文書が「回す」と書いた workflow を、誰も起動していない）
- 止められた: workflow の状態が active でない（disabled_inactivity など）
- 赤が多い: 直近 7 日に main で赤が始まった回（緑の次の赤。続いた赤は 1 回）が 2 回より多い。docs/adr/0077-tests-run-only-in-ci.md の
  「見直す条件」で、持ち主に問い直す合図（Anthropic の claude-for-legal の playbook-monitor と同じ、決めの見直す条件を数えて知らせる形:
  https://github.com/anthropics/claude-for-legal/blob/main/commercial-legal/agents/playbook-monitor.md ）。ランナーを割り当てられなかった赤は数えない

同じ件を何度も頼まない: 知らせた件の鍵（workflow と種類と、赤なら最後の緑の run）を覚え（代表の clone の git の共通の
ディレクトリの ci-watch.json）、覚えた件は、このツールからその件を載せて回したタスクが閉じていないうちは知らせない（閉じたかは、ログの行が指す
ほかの会社の受信箱まで足し合わせて見る）。黙らせるのは同じ件のタスクだけで、ほかの件のタスクは数えない（covering。知らせた件の鍵は、
出力の 1 行の JSON で works-dispatch の外れの行に残す。「赤が多い」件の持ち主の答え待ちが、別の原因の赤を 2026-12-12 から 10 日黙らせた。
タスク 74f6ff）。赤が続く間に落ちた試験の顔ぶれが増えたら、同じ赤のタスクが開いていても、増えた名前を添えて知らせる（続く赤に別の直しが
新しい赤を足しても、前は鍵が同じなので黙った）。ただし、開いたタスクのうち一番新しい
物を回してから REPEAT（1 日）を過ぎても同じ件が続いていれば、開いたタスクのタスク番号を添えて知らせ直す（受けた部署が畳まれて結果報告の来ないタスクで、
赤が誰にも届かないまま黙り続けないため。2026-10-19 のタスクが開いたまま 10 日黙った）。人の回答待ち（--wait）のタスクは、部署が止まったの
ではなく答えを待つ物なので、REPEAT を過ぎても知らせ直さない（知らせ直しの時刻に数えない。2026-12-09 に持ち主へ問うたタスク 1d3260 が
答え待ちの間、同じ「赤が多い」件を 1 日ごとに点検へ回し直した。タスク 61c244・6d2315・d70993）。新しい件は、開いたタスクが在っても
知らせる。回したタスクが生んだタスク（ログの行の cause がそれを指すタスク。直しをほかの部署へ回して結果報告した物）も同じ件のタスクに数え、
それが開いている間も黙る。タスクが閉じた後は、閉じた後に新しく決着した赤の run が在るときだけ知らせ直す（戻しの commit の run が決着する前に同じ赤を
頼み直さない。決着した時刻で見る）。最新の赤の run の commit より後に main へ入った commit のメッセージが、続いた赤（最後の緑より後の赤の
run）のどれかの番号を書いていれば、直し済みとみて知らせない（直しより前の commit の run は、直しの前の中身を試しただけなので、直しの後に
決着した赤でも同じ壊れを重ねて知らせない。直しを含む commit の run が赤で決着すれば、その commit より後に番号を書いた commit が無いので知らせる。
2026-12-10 に run 48515718399 の直しの commit 0b021292 が main に入った後に、直しより前の commit 9a4e8000 の run 48519642060 の赤を
タスク 6fbd8d に回した）。ログは clone ごとで、ほかの機械の clone から
回して直したタスクはこの clone のログに無いので、閉じたかをログでは見分けられない（2026-11-16 のタスク fefcc3。mutation の赤 run 42609686710 を
ほかの機械のタスク 4f82f4 が直し〔80d81b98〕、その後の定期の run がまだ回らないうちに、この clone で同じ赤を頼み直した）。commit は
origin/main までを git log で読み、fetch はしない（main へ入れた後の合図では push したばかりなので揃っている。ほかの契機でローカルが古ければ、
直しを見落として知らせる側に倒れる。読めなければ、直し済みとみずに知らせる）。番号に触れただけの commit（戻しを見送った旨など）も直し済みと
読むので、番号を書くのは直した commit だけにする。同じ run を gh run rerun で回し直すと番号が変わらないので、直し済みとみたまま黙る
（同じ commit を回し直しても直しは試されない。直しを確かめるのは、直しを含む commit の新しい run）。赤が多い件は、閉じた後に新しく赤が始まったときだけ知らせ直す（赤の件と同じく決着した時刻で見る）。回っていない・止められた・止まった定期の件は、閉じた後は知らせ直さない（担当が見て閉じた物。直って消えた後に
また起きれば、新しい件として知らせる）。タスクに渡せなかった（ログの最後の行が failed か、外れの行のタスク番号にタスクの行が無い）後は、渡せたタスクが新しく積まれるまで、タスクが開いていても閉じていても知らせ直す。リポジトリに workflow のファイルが無い物（GitHub が足す物・消した物）は見ない。

使い方: python3 tests/ci-watch.py < 入力の JSON（省けば {}。{"dry_run": true} なら、知らせる物を出すだけで覚えない）
GitHub の利用制限（rate limit）で gh が断られた回は、読まずに 0 で終わり、当たり始めた時刻を覚える（次に main へ入れた後の合図で読み直す）。
GitHub は、制限に当たった間は打ち直さずに待つよう求めている（https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api
の「Exceeding the rate limit」）。一時の制限を CI の赤と同じタスクにしない（2026-10-28 に 2 次の制限で 1 で終わり、点検にタスクが回った。
タスク 6a9f37）。当たり始めてから REPEAT を過ぎても続けば、黙らずに 1 で知らせる（知らせた後は REPEAT ごとに 1 回）。
gh が GitHub に届かなかった回（proxy への接続・接続の時間切れ・名前を引けないなどの通信の失敗。tests/gh_runs.py の NET の字で見分ける）も、利用制限と同じく
読まずに 0 で終わり、同じ時刻を覚えて REPEAT を過ぎても続けば知らせる（2026-11-19 に proxy への接続の時間切れ
「proxyconnect tcp: dial tcp …: i/o timeout」で 1 で終わり、点検にタスクが回った。その直後に gh は読めた。タスク 68e152）。
GitHub の答えが 4xx・5xx の回（HTTP 502 など）は届いた上での失敗なので、これまでどおり 1 で知らせる。

終了の値: 0 = 知らせる物が無いか、利用制限か通信の失敗で今回は読まなかったか、dry_run（知らせる物の行は出す） / 1 = 知らせる物が在る（その行を出す）か、gh・ログを読めない / 2 = 入力が読めない
dry_run は、知らせる物が在っても 0 で終わる（試運転は失敗でない。1 にすると gh・ログを読めない本物の失敗と見分けられない。持ち主 2026-11-01、タスク 76475f）。
gh・ログを読めない回は dry_run でも 1。
"""
from __future__ import annotations

import dataclasses
import datetime
import itertools
import json
import os
import pathlib
import re
import subprocess
import sys
import typing
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet

import gh_runs
from gh_runs import Limited, Run, Runner, Workflow, bad_jobs, runs_of, shown, unstarted_count

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
# 開いたタスクの見分けは works-dispatch の物をそのまま使う（scripts/spread-plugins.py と同じ形。写すと割れる）
sys.path.insert(0, str(ROOT / "works-dispatch" / "dispatch"))
import gitx  # noqa: E402
import todo  # noqa: E402
from nodes import deliver, tools  # noqa: E402
from taskcore import ledger  # noqa: E402

if typing.TYPE_CHECKING:
    from kit import cmdrun
    from taskcore.logs import InboxDir
    from taskcore.viewtypes import LogRow

TOOL = "ci-watch"   # 会社の形の [[roles.tools]] の name。works-dispatch の外れの行の tool と比べて、このツールのタスクを見分ける（handed_asks）
STATE = "ci-watch.json"
SLACK = datetime.timedelta(days=1)
SCHEDULED = re.compile(r"^\s*schedule\s*:", re.M)   # workflow のファイルの定期の起動（on の schedule）。コメントの行（# で始まる）は当たらない
REPEAT = datetime.timedelta(days=1)   # 開いたタスクを回してから、同じ件を知らせ直すまでの長さ
WEEK = datetime.timedelta(days=7)
OFTEN_KEY = ":often"   # 「赤が多い」の件の鍵の末尾
KEYS_FIELD = "ci_watch_keys"   # 知らせた件の鍵の並びを、出力に 1 行の JSON で書くときのフィールド（keys_of が外れの行の tail から読む）
OFTEN = 2   # docs/adr/0077-tests-run-only-in-ci.md の「見直す条件」: main の CI の赤が週に 2 回より多く出たら、持ち主に問い直す


class BadInput(ValueError):
    """標準入力の JSON が、このツールの入力の形をしていない。"""


@dataclasses.dataclass(frozen=True)
class Finding:
    """知らせる物 1 件。fixed・wait・names・whole は赤の件だけが持つ。"""

    key: str
    text: str
    since: datetime.datetime | None = None   # 赤の件の、最新の赤の run が決着した時刻（ほかの件は None）
    fixed: str | None = None                 # 続いた赤を直した commit の短い印（直し済み。知らせない）
    wait: int | None = None                  # 決着を待つ、途中の run の番号（知らせない）
    names: AbstractSet[str] | None = None    # 最新の赤の run の落ちた試験の名前（読めなければ None）
    whole: bool = False                      # names が全部を読めたか（gh_runs.failed_names）


@dataclasses.dataclass(frozen=True)
class OpenAsk:
    """閉じていないタスク 1 件。"""

    id: str
    at: datetime.datetime | None   # 回した時刻（分からなければ None）
    answer_wait: str | None        # 人の回答待ちなら、待つ訳（回答待ちでなければ None）


@dataclasses.dataclass(frozen=True)
class LogLine:
    """受信箱のログの行 1 つの、このツールが読むフィールド。無いか字でないフィールドは ""。"""

    kind: str
    id: str
    ask: str
    cause: str
    status: str
    tool: str
    tail: str
    at: float | None
    closes: AbstractSet[str]   # この行が閉じるタスク（見分けは deliver.closed_ids。知らせられなかった結果報告と --for の返しは数えない）
    said: str                  # 外れの行の中身（役・入力・終了の値・出力）の字。同じ中身の外れを見分ける。ほかの行は ""

    @classmethod
    def of(cls, row: LogRow) -> LogLine:
        def text(key: str) -> str:
            got = row.get(key)
            return got if isinstance(got, str) else ""
        kind, at = text("kind"), row.get("at")
        said = json.dumps([row.get(k) for k in ("role", "input", "code", "tail")], ensure_ascii=False, sort_keys=True) if kind == "miss" else ""
        return cls(kind, text("id"), text("ask"), text("cause"), text("status"), text("tool"), text("tail"),
                   at if isinstance(at, (int, float)) else None, deliver.closed_ids([row]), said)


@dataclasses.dataclass(frozen=True)
class Log:
    """受信箱のログの、covering が件ごとに読む形（mine が作る）。"""

    rows: Sequence[LogLine]
    keys: Mapping[str, AbstractSet[str]]   # このツールから回したタスクの番号 → そのタスクに載せた件の鍵の集まり
    open: Sequence[OpenAsk]                # 閉じていないタスク（積んだ順）


class Cover(typing.NamedTuple):
    """ある件を載せて回したタスクと、それが生んだタスクの様子（covering）。"""

    still: list[OpenAsk]                  # 閉じていないタスク（積んだ順）
    closed_at: datetime.datetime | None   # 最後に閉じた時刻
    relay: bool                           # 渡せなかったタスクが、渡せたタスクより新しいか


@dataclasses.dataclass(frozen=True)
class Judged:
    """知らせるかを決めた件（judge）。"""

    item: Finding
    tell: bool
    late: bool   # 開いたタスクを回してから REPEAT を過ぎたか
    still: Sequence[OpenAsk]
    more: AbstractSet[str]   # 前に知らせた時に無かった、落ちた試験の名前


Told = Mapping[str, typing.Optional[AbstractSet[str]]]   # 知らせた件の鍵 → 知らせた時に落ちていた試験の名前（赤でない件と、読めなかった赤は None）


@dataclasses.dataclass(frozen=True)
class State:
    """覚えた件（STATE のファイル）。"""

    told: Told
    limited: datetime.datetime | None = None   # 利用制限か通信の失敗に当たり始めた時刻


def as_proc(runner: Runner) -> cmdrun.Runner:
    """このファイルの runner（(終了の値, 標準出力, 標準エラー) を返す）を、works-dispatch の gitx が受ける runner（CompletedProcess を返す）の形にする。
    環境（env）は、このツールの呼ぶ gitx の関数が渡さないので読まない。"""
    def run(argv: Sequence[str], /, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), *runner(list(argv)))
    return run


def red_starts(decided: Sequence[Run]) -> list[Run]:
    """決着した run の並び（新しい順）のうち、赤が始まった run（1 つ古い決着した run が緑の赤）。続いた赤は 1 回に数える
    （赤の続く間の push の run は同じ壊れの続き）。一番古い run が赤なら、その前が分からないので始まりに数える。"""
    return [x for i, x in enumerate(decided)
            if x.red and (i + 1 == len(decided) or decided[i + 1].green)]


def often(wf: Workflow, runs: Sequence[Run], decided: Sequence[Run], runner: Runner, now: datetime.datetime) -> Finding | None:
    """ADR 0077 の見直す条件の件（当たらなければ None）。直近 WEEK に赤が始まった回が OFTEN より多い。読む数が WEEK を覆わなければ、
    WEEK の分を引き直す。落ちた job がどれも step 0 の取り消し（GitHub がランナーを割り当てられなかった回。unstarted_count）の赤は、
    commit が壊した赤でないので数えない。"""
    week = decided
    if len(runs) >= gh_runs.RUNS and runs[-1].created > now - WEEK:
        week = [r for r in runs_of(wf.id, runner, "--created", f">={now - WEEK:%Y-%m-%d}", limit=1000) if r.decided]
    starts = [x for x in red_starts(week) if now - x.created <= WEEK]
    if len(starts) <= OFTEN:
        return None

    def idle(x: Run) -> int:
        try:
            return unstarted_count(bad_jobs(x.id, runner))
        except Limited:
            raise
        except RuntimeError:   # job を読めない赤は、commit が壊した赤とみて数える（見直しの問いを黙らせない側）
            return 0
    starts = [x for x in starts if not idle(x)]
    if len(starts) <= OFTEN:
        return None
    seen = "・".join(f"run {x.id}（{x.created_at}）" for x in reversed(starts))
    return Finding(
        wf.path + OFTEN_KEY,
        f"{wf.name}（{wf.path}）が main で直近 {WEEK.days} 日に {len(starts)} 回赤になった（緑から赤に変わった回: {seen}）。"
        f"docs/adr/0077-tests-run-only-in-ci.md の「見直す条件」（週に {OFTEN} 回より多い）に当たった。ゲートに tests/land-check.py を"
        f"戻すかを、持ち主に問う（dispatch.py --ask my_notes/相談）",
        since=max(x.settled_at for x in starts))


def fixed_by(run_ids: Iterable[int], sha: str, runner: Runner, root: pathlib.Path = ROOT) -> str | None:
    """sha より後に main（origin/main）へ入った commit のうち、メッセージに run の番号 run_ids のどれかを書いた物の短い印（無ければ None）。
    git log が読めない（sha がローカルに無いなど）なら None で、直し済みとみない。番号は前後に数字の続かない形で探す（桁の違う番号に当てない）。"""
    code, out, _ = runner(["git", "-C", str(root), "log", "--format=%h%x00%B%x1e", f"{sha}..origin/main"])
    if code != 0:
        return None
    hit = re.compile(rf"(?<!\d)(?:{'|'.join(str(x) for x in run_ids)})(?!\d)")
    for chunk in out.split("\x1e"):
        head, _, body = chunk.strip().partition("\x00")
        if head and hit.search(body):
            return head
    return None


def red_finding(wf: Workflow, runs: Sequence[Run], decided: Sequence[Run], runner: Runner, root: pathlib.Path) -> Finding:
    """決着した最新の run が赤のときの、赤の件 1 つ（findings の段）。"""
    last = decided[0]
    green = next((r for r in decided if r.green), None) or gh_runs.newest(runs_of(wf.id, runner, "--status", "success", limit=1))
    span = (f"赤にした commit の候補は、最後の緑 {green.sha[:8]}（run {green.id}）から {last.sha[:8]} までの"
            f" commit（git log {green.sha[:8]}..{last.sha[:8]}）" if green
            else "main で 1 度も緑になっていないので、赤にした commit を絞れない")
    idle, whole = 0, False
    names: AbstractSet[str] | None = None
    try:
        bad = bad_jobs(last.id, runner)
        idle = unstarted_count(bad)
        names, whole = gh_runs.failed_names(bad, runner)
    except Limited:
        raise
    except RuntimeError as e:   # job とそのログを読めないだけで赤の知らせは止めない（範囲は添えたまま、読めなかったと書く）
        span = f"{span}（落ちた job かそのログを読めなかった: {e}）"
    # ランナーの取り消しだけの赤の後に、後の push の run が途中なら、その run が赤の commit を含めて試す（手は待つことだけ）
    wait = next((x.id for x in runs if idle and not x.done and x.created > last.created), None)
    if idle:
        span = (f"落ちた job {idle} 本はどれも step を 1 つも走らせずに取り消された（GitHub がランナーを割り当てられなかったなど。"
                f"commit の中身は試されていない）。gh run rerun {last.id} --failed で回し直すか、main の次の run が"
                f"緑で終わるかを見る")
    else:   # 回し直しで済む赤（上の idle）には、直す commit の手を添えない
        span += (f"。候補の commit を入れた部署がまだ結果報告していなければ（dispatch.py --todo で見る）、その部署が直すか、原因でないと言い切って結果報告する"
                 f"（docs/adr/0080-deliver-after-main-ci-green.md）ので、重ねて戻さずにターンを終え、その部署からの --note の知らせで再開する。直した知らせなら閉じ、原因でないという知らせなら点検が直す。直す commit のメッセージに run の番号 {last.id} を書く（ほかの機械の clone の見張りも、直し済みとみて"
                 f"知らせ直さない）")
    # 続いた赤の run（新しい順で最初の緑の手前まで）。直しの commit はこのどれかの番号を書く
    streak = [x.id for x in itertools.takewhile(lambda x: x.red, decided)]
    # 鍵は最後の緑で決める（赤の続いた run が読む数を超えても、同じ赤の続きを別の件と数えない）
    return Finding(
        f"{wf.path}:red:{green.id if green else 'never-green'}",
        f"{wf.name}（{wf.path}）が main で赤: run {last.id}（{last.conclusion}・{last.event}・{last.created_at}）{last.url}。{span}",
        since=last.settled_at, fixed=fixed_by(streak, last.sha, runner, root), wait=wait, names=names, whole=whole)


def stale_finding(wf: Workflow, runner: Runner, now: datetime.datetime) -> Finding | None:
    """定期の run が止まっているときの件（止まっていなければ None。findings の段）。"""
    sched = sorted(r.created for r in runs_of(wf.id, runner, "--event", "schedule"))
    if len(sched) < 2:
        return None
    gap = max(b - a for a, b in zip(sched, sched[1:]))
    if now - sched[-1] <= gap + SLACK:
        return None
    return Finding(f"{wf.path}:stale:{sched[-1].isoformat()}",
                   f"{wf.name}（{wf.path}）の定期の run が止まっている: 最後は {sched[-1].isoformat()}（今まで "
                   f"{(now - sched[-1]).days} 日。今までの間隔は長くて {gap.days} 日）")


def decided_runs(wf: Workflow, runs: Sequence[Run], runner: Runner) -> list[Run]:
    """緑か赤に決着した run の並び（新しい順）。"""
    decided = [r for r in runs if r.decided]
    if decided:
        return decided
    # 読む数の全部が取り消しか途中なら、決着ごとに最新を引く
    return sorted((r for c in gh_runs.RED + gh_runs.GREEN for r in runs_of(wf.id, runner, "--status", c, limit=1)),
                  key=lambda r: r.created, reverse=True)


def workflow_findings(wf: Workflow, runner: Runner, now: datetime.datetime, root: pathlib.Path) -> list[Finding]:
    """workflow 1 つについて知らせる物の並び（findings の段）。"""
    file = os.path.basename(wf.path)
    found: list[Finding | None] = []
    if wf.state != "active":
        found.append(Finding(f"{wf.path}:state:{wf.state}", f"{wf.name}（{wf.path}）の状態が {wf.state}。戻すなら gh workflow enable {file}"))
    runs = runs_of(wf.id, runner)
    if runs:
        decided = decided_runs(wf, runs, runner)
        if decided and decided[0].red:
            found.append(red_finding(wf, runs, decided, runner, root))
        found.append(often(wf, runs, decided, runner, now))
        if SCHEDULED.search((root / wf.path).read_text(encoding="utf-8", errors="replace")):
            found.append(stale_finding(wf, runner, now))
    else:
        found.append(Finding(f"{wf.path}:never", f"{wf.name}（{wf.path}）は main で 1 度も回っていない。起動するなら gh workflow run {file}"))
    return [x for x in found if x]


def findings(runner: Runner, now: datetime.datetime, root: pathlib.Path = ROOT) -> list[Finding]:
    """知らせる物の並び。fixed は、続いた赤の run の番号を書いた、最新の赤の run の commit より後の main の commit の短い印。wait は、落ちた
    job がどれもランナーの取り消し（unstarted_count）の赤の後に、まだ途中の run の番号（その run の決着を待つ）。since は、タスクが閉じた後に
    知らせ直すかの見分けで、始まった時刻でなく決着した時刻にする（始まった時刻で見ると、戻しの commit を push してすぐ結果報告し、その後に赤で
    決着した run を見落とす）。gh を読めなければ RuntimeError。"""
    return [x for wf in gh_runs.workflows(runner) if (root / wf.path).is_file() for x in workflow_findings(wf, runner, now, root)]


def common_dir(runner: Runner) -> str:
    code, out, err = runner(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"])
    if code != 0 or not out.strip():
        raise RuntimeError(f"git の共通のディレクトリが分からない: {err.strip()[-300:]}")
    return out.strip()


def stamp(at: object) -> datetime.datetime | None:
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc) if isinstance(at, (int, float)) else None


def handoff_lost(rows: Sequence[LogLine], own: AbstractSet[str], still: Sequence[OpenAsk]) -> bool:
    """渡せなかったタスクが、渡せたタスクのどれより新しいか（covering の段。own はこのツールがその件を
    載せて回したタスクの番号、still は開いているタスク）。"""
    # 渡せなかったタスクが、渡せたタスクのどれより新しいか。渡せなかったのは、このツールが回したタスク（外れの行で見分けた物。生んだタスクは数えない。
    # 直しを回したタスクの失敗や送り出しで、知らせた件の渡し損ねを決めない）の最後の行が failed（開いても閉じてもいない）か、このツールの
    # 外れの行（kind miss。works-dispatch の calls.call が回す前に書く）の ask にタスクの行が 1 つも無い物（回す先の部署が引けない・
    # askflow.ask が行を書かずに落ちた）。ただし、同じ出力の外れが開いているタスクに渡っていれば、askflow.ask が同じ中身のタスクに重ねた
    # （行を書かずに 0 で返す）ので渡せたに数える（重ねた先のタスクが後で閉じても、外れの時刻に開いていれば渡せた）。知らせた件は
    # 覚えたので、渡せなかった後はタスクが開いていても閉じていても黙り続けた（前のタスクが閉じた時刻・開いているタスクで黙った）。渡せた
    # タスクより新しい間は、知らせた件も知らせ直す。渡せた時刻はタスクごとの最初の渡せた行の時刻（--take の回し直しが同じタスク番号で後に
    # 書く行で、渡し損ねより新しく見せない）
    last = {r.id: r for r in rows if r.kind == "ask" and r.id in own}
    ended_or_open = {i for r in rows for i in r.closes} | {r.id for r in still}
    opened, ended = _spans(rows, own)
    misses = [r for r in rows if r.kind == "miss" and r.tool == TOOL and r.ask in own]
    held = {r.id for r in still}

    def open_then(i: str, t: float | None) -> bool:
        return i in held or (t is not None and opened.get(i, t + 1) <= t < ended.get(i, float("inf")))

    def merged(r: LogLine) -> bool:
        return any(m is not r and m.said == r.said and open_then(m.ask, r.at) for m in misses)

    failed = [r.at for r in last.values() if r.status == "failed" and r.id not in ended_or_open]
    failed += [r.at for r in misses if r.ask not in last and r.ask not in ended_or_open and not merged(r)]
    lost, handed = [t for t in failed if t is not None], list(opened.values())
    return bool(lost) and (not handed or max(lost) > max(handed))


def _spans(rows: Sequence[LogLine], own: AbstractSet[str]) -> tuple[dict[str, float], dict[str, float]]:
    """(own のタスクの番号 → 最初に渡せた時刻, タスクの番号 → 最初に閉じた時刻)（handoff_lost の段。時刻の無い行は数えない）。"""
    opened: dict[str, float] = {}
    ended: dict[str, float] = {}
    for r in rows:
        if r.at is None:
            continue
        if r.kind == "ask" and r.id in own and r.status != "failed":
            opened[r.id] = min(r.at, opened.get(r.id, r.at))
        for i in r.closes:
            ended[i] = min(r.at, ended.get(i, r.at))
    return opened, ended


def keys_of(tail: str) -> set[str]:
    """外れの行の tail（ツールの出力の末尾）から、知らせた件の鍵の集まり（KEYS_FIELD の 1 行の JSON）。その行が無ければ空（この行を
    書く前の版が回したタスク。どの件のタスクか分からないので、どの件も黙らせない）。"""
    for line in tail.splitlines():
        if line.startswith("{"):
            try:
                got = json.loads(line)
            except ValueError:  # noqa: S112 tail には gh の誤りの文なども載るので、JSON でない { の行も在りうる
                continue
            if isinstance(got, dict) and isinstance(got.get(KEYS_FIELD), list):
                return set(got[KEYS_FIELD])
    return set()


def mine(inbox: InboxDir, place_common: Callable[[str], str | None]) -> Log:
    """ログの、covering が件ごとに読む形。このツールから回したタスクは、works-dispatch が回す前に書く外れの行で見分ける（nodes/tools.py の
    handed_asks。題は人が読む字なので読まない）。
    閉じたかは --todo と同じく、ログの行が指すほかの会社の受信箱まで足し合わせた行で見る（todo.inboxes_from。依頼元がほかの会社の会話なら、
    結果報告の行はその会社の受信箱にだけ在る。2026-10-19 のタスクは my_notes に結果報告されたのに、開いているとみて 10 日黙った）。place_common は
    作業場のパスから git の共通のディレクトリを引く物（git でなければ None）。"""
    raw: Sequence[LogRow] = todo.inboxes_from([inbox], place_common).rows
    rows = [LogLine.of(r) for r in raw]
    keys: dict[str, set[str]] = {i: set() for i in tools.handed_asks(raw, TOOL)}
    for r in rows:
        if r.kind == "miss" and r.ask in keys:
            keys[r.ask] |= keys_of(r.tail)
    # 人の回答待ち（--wait・--wait --park）のタスクには、待つ訳を answer_wait に添える。開いたまま REPEAT を過ぎても、部署が止まったのでは
    # ないので --withdraw を勧めない（2026-12-05、タスク a58669。持ち主に選んでもらう問いのタスク 20b983 を、閉じよと知らせた）
    waits = {i: " ".join(str(t["why"] or "-").split()) for i, t in ledger.build(raw)["tasks"].items() if t["state"] == "waiting"}
    return Log(rows, keys, [OpenAsk(i, stamp(r.get("at")), waits.get(i)) for r in deliver.open_asks(raw) if (i := r["id"])])


def family(rows: Sequence[LogLine], root: str) -> set[str]:
    """タスク root と、それが生んだタスク（cause がそれを指すタスク。孫まで辿る）の番号の集まり。点検が直しをほかの部署へ回して結果報告すると、
    回したタスクは閉じても直しは開いたままで、閉じる前の push の run が後で赤で決着すると同じ赤を頼み直していた（2026-10-29、タスク 1e203a の
    30 分後のタスク 2bd197）。"""
    ids = {root}
    while more := {r.id for r in rows if r.kind == "ask" and r.id and r.cause in ids} - ids:
        ids |= more
    return ids


def covering(log: Log, key: str) -> Cover:
    """鍵 key の件を載せて回したタスクと、それが生んだタスクの、閉じていないタスク・最後に閉じた時刻（無ければ None）・
    渡せなかったタスクが渡せたタスクより新しいか。log は mine の答え。ほかの件だけを載せたタスクは数えない（別の件の回答待ちが 1 件開いて
    いるだけで、main の赤を 10 日黙らせた。2026-12-12 からの赤と、試験の回し方を持ち主に問うタスク 1d3260）。
    赤と「赤が多い」を一緒に載せて回したタスクが生んだ、人の回答待ちのタスクは、「赤が多い」の問い（試験の回し方を持ち主に問う。ほかに手の
    無い件）と見て、赤のタスクには数えない。"""
    own = {i for i, ks in log.keys.items() if key in ks}
    ids: set[str] = set()
    found: set[str] = set()
    for root in own:
        kin = family(log.rows, root)
        ids |= kin
        asks_often = not key.endswith(OFTEN_KEY) and any(k.endswith(OFTEN_KEY) for k in log.keys[root])
        found |= {r.id for r in log.open if r.id in kin and not (asks_often and r.id != root and r.answer_wait is not None)}
    still = [r for r in log.open if r.id in found]
    # 閉じた時刻は、閉じたと数える行（LogLine の closes）の時刻
    at = [r.at for r in log.rows if r.at is not None and r.closes & ids]
    return Cover(still, stamp(max(at)) if at else None, handoff_lost(log.rows, own, still))


def load_state(path: str) -> State:
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except FileNotFoundError:
        return State({})
    except (OSError, ValueError) as e:
        raise RuntimeError(f"覚えた件（{path}）を読めない（{e}）。消せば、今の件を全部知らせ直す") from e
    told = got.get("told") if isinstance(got, dict) else None
    if isinstance(told, list):   # 落ちた試験の名前を覚える前の形（鍵の並び）
        told = dict.fromkeys(told)
    limited = got.get("limited") if isinstance(got, dict) else None
    if not isinstance(told, dict) or ("limited" in got and not isinstance(limited, (int, float))):
        raise RuntimeError(f"覚えた件（{path}）の形が違う（told が無いか、limited が数でない）。消せば、今の件を全部知らせ直す")
    return State({k: None if names is None else set(names) for k, names in told.items()}, stamp(limited))


def save_state(path: str, told: Told, limited: datetime.datetime | None = None) -> None:
    """limited は利用制限か通信の失敗に当たり始めた時刻（読めた回は None で、覚えた時刻を消す）。"""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"told": {k: None if names is None else sorted(names) for k, names in sorted(told.items())},
                   **({"limited": limited.timestamp()} if limited else {})}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def limited(path: str, state: State, now: datetime.datetime, dry: bool, e: Limited) -> int:
    """利用制限か通信の失敗で読めなかった回（e は Limited か Unreachable）。当たり始めてから REPEAT のうちは 0 で黙り、過ぎたら 1 で知らせて
    時刻を今に替える（知らせるのは REPEAT ごとに 1 回）。dry は知らせても 0 で、時刻を覚えない。時刻は 2 つの失敗で 1 つを分け合い、
    読めた回に消す（交互に続いても、読めないまま REPEAT を過ぎれば知らせる）。"""
    since = state.limited or now
    late = now - since > REPEAT
    if late:
        print(f"CI の見張りが読めなかった: {since:%Y-%m-%d %H:%M} UTC から {REPEAT.days} 日を過ぎても読めない。今回は{e.what}。"
              f"{e.look}: {e}")
    else:
        print(f"今回は読まなかった: {e.what}。次に main へ入れた後の合図で読み直す"
              f"（{since + REPEAT:%Y-%m-%d %H:%M} UTC を過ぎても続けば知らせる）: {e}")
    if not dry:
        save_state(path, state.told, now if late else since)
    return 1 if late and not dry else 0


def read_dry(stdin: typing.TextIO | None) -> bool:
    """入力を読んで、dry_run か。読めなければ BadInput（main の段）。"""
    raw = (sys.stdin if stdin is None else stdin).read().strip() or "{}"
    try:
        value = json.loads(raw)
    except ValueError as e:
        raise BadInput(f"入力を JSON として読めない（{e}）") from e
    if not isinstance(value, dict):
        raise BadInput("入力は JSON のオブジェクトにする")
    return bool(value.get("dry_run"))


def open_since(still: Iterable[OpenAsk]) -> list[datetime.datetime]:
    """回答待ちでない開いたタスクを回した時刻の並び（人の回答待ちのタスクは部署が止まったのではないので、知らせ直しの時刻に数えない）。"""
    return [r.at for r in still if r.answer_wait is None and r.at]


def judge(x: Finding, told: Told, log: Log, now: datetime.datetime) -> Judged:
    """件 x を知らせるか。知らせ済みの件は、その件のタスクが開いている間は黙り、閉じた後は閉じた後に新しく決着した赤だけ知らせ直す
    （閉じた記録の無い件は、タスクになったかが分からないので知らせ直す）。開いている間も、落ちた試験の顔ぶれが増えたら（別の壊れが足された）
    知らせ、一番新しいタスクを回してから REPEAT を過ぎたら知らせ直す（回した時刻の分からないタスクは、古いと決められないので黙る）。
    タスクに渡せなかった後（relay）は、渡せたタスクが積まれるまで知らせ直す。"""
    still, closed_at, relay = covering(log, x.key)
    sent = open_since(still)
    late = bool(sent) and now - max(sent) > REPEAT
    before = told.get(x.key)
    more = x.names - before if x.names and before is not None else frozenset()   # 名前を読めなかった回とは比べられない
    tell = (x.key not in told or late or relay or bool(more)
            or (not still and (closed_at is None or (x.since is not None and x.since > closed_at))))
    return Judged(x, tell, late, still, more)


def tell_line(x: Judged) -> str:
    """知らせる件の 1 行。"""
    names = x.item.names
    return (f"- {x.item.text}" + (f"。落ちた試験 {len(names)} 件: {shown(names)}" if names else "")
            + (f"。うち前に知らせた時に無かった物 {len(x.more)} 件: {shown(x.more)}" if x.more else ""))


def quiet_message(quiet: Iterable[Judged], fixed: Iterable[Finding], waiting: Iterable[Finding]) -> str:
    """知らせる物が無いときの 1 行（main の段）。"""
    said = []
    for x in quiet:
        sent, asked = open_since(x.still), [r.id for r in x.still if r.answer_wait is not None]
        until = (f"。{max(sent) + REPEAT:%Y-%m-%d %H:%M} UTC を過ぎても続けば知らせ直す" if sent else
                 f"。人の回答待ちのタスク {'・'.join(asked)} が開いている間は知らせ直さない" if asked else "")
        said.append(f"（{x.item.key} は知らせ済みで、" + (f"そのタスクが開いている{until}）" if x.still else
                                                  "そのタスクが閉じた後に新しく決着した赤は無い）"))
    said += [f"（赤の run を直し済みとみた: その run の commit より後の commit {x.fixed} が、続いた赤の run の番号を書いている。次の run が決着するまで知らせない）"
             for x in fixed]
    said += [f"（落ちた job がどれもランナーの取り消しの赤の後に、run {x.wait} が途中。その run の決着まで知らせない）" for x in waiting]
    return "知らせる物は無い" + "".join(said)


def print_stuck(late: Iterable[Judged], now: datetime.datetime) -> None:
    """REPEAT を過ぎて知らせ直す件（late）に、開いたままのタスクの扱いを添える（main の段）。"""
    still = {r.id: r for x in late for r in x.still}.values()
    stuck = [r for r in still if r.answer_wait is None]
    if stuck:
        print(f"- 前に回したタスク {'・'.join(r.id for r in stuck)} が開いたまま、一番新しい物を回してから "
              f"{(now - max(open_since(stuck))).days} 日を過ぎた（受けた部署が止まったか畳まれた）。片付けたら、前のタスクを "
              f"dispatch.py --withdraw <タスク番号> で閉じる")
    for r in still:
        if r.answer_wait is not None:
            print(f"- 前に回したタスク {r.id} は人の回答待ち（{r.answer_wait}）で開いている。部署が止まったのではないので、"
                  f"閉じずに答えを待つ")


def remember(told: Told, found: Iterable[Finding], seen: Iterable[Finding]) -> dict[str, AbstractSet[str] | None]:
    """覚え直す told。found は今在る件の全部で、直った件は忘れる（また壊れたら知らせ直す）。seen は知らせたか黙ると決めた件で、赤の件は
    今落ちている試験の名前を足し、全部の job を読めた回は直った試験の名前を忘れる（また落ちたら増えたと数える）。"""
    kept = {x.key: told[x.key] for x in found if x.key in told}
    for x in seen:
        before = told.get(x.key)
        kept[x.key] = before if x.names is None else x.names if x.whole else x.names | (before or set())
    return kept


def print_tell(tell: Sequence[Judged], now: datetime.datetime) -> None:
    """知らせる件 tell の行を出す。"""
    print("\n".join(tell_line(x) for x in tell))
    print_stuck([x for x in tell if x.late], now)
    print(json.dumps({KEYS_FIELD: [x.item.key for x in tell]}, ensure_ascii=False))   # 次の回の mine が、回したタスクの件を読む行
    # 数の行は最後に出す（works-dispatch がタスクに載せるのは出力の末尾の行なので、件が多いと頭の行が落ちる）
    print(f"main の CI に、知らせる物が上の {len(tell)} 件ある（新しい件か、前に知らせた時より落ちた試験が増えた件か、前に知らせたタスクが閉じた後に"
          f"新しく赤になった件か、前に知らせたタスクが開いたまま {REPEAT.days} 日を過ぎた件か、前に知らせたがタスクに渡せなかった件）")


def main(stdin: typing.TextIO | None = None, runner: Runner = gh_runs.run, now: datetime.datetime | None = None) -> int:
    try:
        dry = read_dry(stdin)
    except BadInput as e:
        print(f"止めた: {e}")
        return 2
    now = now or datetime.datetime.now(datetime.timezone.utc)
    try:
        cdir = common_dir(runner)
        state_path = os.path.join(cdir, STATE)
        state = load_state(state_path)
        try:
            found = findings(runner, now)
        except Limited as e:
            return limited(state_path, state, now, dry, e)
        log = mine(deliver.inbox_of(cdir), lambda place: gitx.common_dir(place, as_proc(runner)))
    except RuntimeError as e:
        print(f"CI の見張りが読めなかった: {e}")
        return 1
    fixed = [x for x in found if x.fixed]
    waiting = [x for x in found if x.wait and not x.fixed]
    judged = [judge(x, state.told, log, now) for x in found if not x.fixed and not x.wait]
    tell = [x for x in judged if x.tell]
    if not dry:
        save_state(state_path, remember(state.told, found, [x.item for x in judged]))
    if not tell:
        print(quiet_message(judged, fixed, waiting))
        return 0
    print_tell(tell, now)
    return 0 if dry else 1


if __name__ == "__main__":
    sys.exit(main())
