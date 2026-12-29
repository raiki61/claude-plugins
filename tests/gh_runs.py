"""GitHub の workflow・run・job とそのログを gh で読む部品（tests/ci-watch.py と tests/ci-wait.py が使う）。

gh の JSON の形（フィールドの名前・無い値の書き方）を知るのはここだけで、読んだ所で値のクラス（Workflow・Run・Job）に直す。形の違う
答えは、gh を読めないのと同じ RuntimeError にする（呼ぶ側が、読めなかったと書いて続けるか止まる）。

runner は、argv を起動して (終了の値, 標準出力, 標準エラー) を返す関数（既定は run。試験は偽物を渡す）。
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import re
import subprocess
import typing
from collections.abc import Collection, Mapping, Sequence

import fail_lines

Runner = typing.Callable[[typing.List[str]], typing.Tuple[int, str, str]]
_T = typing.TypeVar("_T")

RED = ("failure", "timed_out", "startup_failure")
GREEN = ("success",)
RUNS = 100   # workflow ごとに読む run の数。この中に緑が無ければ、最後の緑を別に引く
NEW_SHOWN = 8   # 増えた落ちた試験の名前を、知らせの文に並べる上限
FIELDS = "databaseId,status,conclusion,event,headSha,createdAt,updatedAt,url,attempt"
# gh が GitHub に届かなかったときの文の字（小文字で照合）。Go の net/http の proxy への接続の失敗（"proxyconnect"）・接続の失敗
# （"dial tcp"、時間切れの "i/o timeout"、"connection refused"・"connection reset by peer"・"network is unreachable"・"no route to host"、
# 名前を引けない "no such host"・"temporary failure in name resolution"）・TLS の時間切れ・http.Client の時間切れと、
# gh が名前を引けなかったときに出す "error connecting to <host>"
NET = ("proxyconnect", "dial tcp", "i/o timeout", "connection refused", "connection reset by peer", "network is unreachable",
       "no route to host", "no such host", "temporary failure in name resolution", "tls handshake timeout", "client.timeout exceeded",
       "error connecting to")


class Limited(RuntimeError):
    """gh が GitHub の利用制限（1 次の "API rate limit exceeded" と 2 次の "secondary rate limit"）で断られた。"""
    what = "GitHub の利用制限（rate limit）に当たった"
    look = "gh api rate_limit で残りを見る"


class Unreachable(Limited):
    """gh が通信の失敗で GitHub に届かなかった（NET の字）。利用制限と同じく、今回は読まずに黙り、1 日続けば知らせる。"""
    what = "gh が GitHub に届かなかった（通信の失敗）"
    look = "この機械から gh api rate_limit が通るか（proxy・名前の引き）を見る"


def _need(raw: Mapping[str, typing.Any], key: str, kind: type[_T]) -> _T:
    """JSON の object の、必ず在るフィールド。無いか型が違えば RuntimeError。"""
    got = raw.get(key)
    if not isinstance(got, kind):
        raise RuntimeError(f"gh の答えの {key} が {kind.__name__} でない: {got!r}")
    return got


def _text(raw: Mapping[str, typing.Any], key: str) -> str:
    """JSON の object の、null になりうる字のフィールド（null は ""）。無いか字でなければ RuntimeError。"""
    return "" if key in raw and raw[key] is None else _need(raw, key, str)


def _objects(value: object) -> list[dict[str, typing.Any]]:
    """JSON の object の並び（null は空）。ほかの形なら RuntimeError。"""
    rows = [] if value is None else value
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        raise RuntimeError(f"gh の答えが object の並びでない: {str(value)[:300]}")
    return rows


def when(s: str) -> datetime.datetime:
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as e:
        raise RuntimeError(f"gh の答えの時刻を読めない（{e}）") from e


@dataclasses.dataclass(frozen=True)
class Workflow:
    """GitHub に登録された workflow 1 つ。"""

    id: str
    name: str
    path: str
    state: str

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> Workflow:
        return cls(str(_need(raw, "id", int)), _need(raw, "name", str), _need(raw, "path", str), _need(raw, "state", str))


@dataclasses.dataclass(frozen=True)
class Run:
    """workflow の run 1 回。"""

    id: int
    status: str
    conclusion: str   # 決着していなければ ""
    event: str
    sha: str
    created: datetime.datetime
    created_at: str   # created の、gh が返した字（文に出す）
    settled_at: datetime.datetime   # 最後に動いた時刻（updatedAt。決着した run では決着した時刻。無ければ created）
    url: str
    attempt: int   # 何回目の回し（gh run rerun で増える）

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> Run:
        at = _need(raw, "createdAt", str)
        return cls(_need(raw, "databaseId", int), _need(raw, "status", str), _text(raw, "conclusion"), _need(raw, "event", str),
                   _need(raw, "headSha", str), when(at), at, when(_text(raw, "updatedAt") or at), _need(raw, "url", str),
                   _need(raw, "attempt", int))

    @property
    def red(self) -> bool:
        return self.conclusion in RED

    @property
    def green(self) -> bool:
        return self.conclusion in GREEN

    @property
    def done(self) -> bool:
        """終わったか（取り消し・飛ばしも入る）。"""
        return self.status == "completed"

    @property
    def decided(self) -> bool:
        """緑か赤に決着したか（取り消し・飛ばしは入らない）。"""
        return self.done and (self.red or self.green)


@dataclasses.dataclass(frozen=True)
class Step:
    """job の step 1 つ。"""

    name: str
    conclusion: str


@dataclasses.dataclass(frozen=True)
class Job:
    """run の job 1 つ。steps が空なのは、step を 1 つも走らせなかった job。"""

    id: int
    name: str
    conclusion: str
    steps: tuple[Step, ...]

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> Job:
        steps = tuple(Step(_need(s, "name", str), _text(s, "conclusion")) for s in _objects(raw.get("steps")))
        return cls(_need(raw, "databaseId", int), _need(raw, "name", str), _text(raw, "conclusion"), steps)


def run(argv: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout or "", p.stderr or ""


def gh(argv: Sequence[str], runner: Runner) -> str:
    """gh の標準出力の字。落ちたら、利用制限は Limited・通信の失敗は Unreachable・ほかは RuntimeError。"""
    code, out, err = runner(["gh", *argv])
    if code != 0:
        # 長い文は頭と末尾を残す（2 次の制限の文は、訳の "secondary rate limit" が頭に在り、末尾の 300 字には残らない）
        err = err.strip()
        short = err if len(err) <= 300 else f"{err[:150]} … {err[-150:]}"
        low = err.lower()
        kind = Limited if "rate limit" in low else Unreachable if any(n in low for n in NET) else RuntimeError
        raise kind(f"gh {' '.join(argv)} が {code} で終わった: {short}")
    return out


def gh_json(argv: Sequence[str], runner: Runner) -> object:
    out = gh(argv, runner)
    try:
        return json.loads(out)
    except ValueError as e:
        raise RuntimeError(f"gh {' '.join(argv)} の出力を JSON として読めない（{e}）") from e


def workflows(runner: Runner) -> list[Workflow]:
    """GitHub に登録された全部の workflow（止められた物も）。"""
    return [Workflow.of(x) for x in _objects(gh_json(["workflow", "list", "--all", "--json", "id,name,path,state"], runner))]


def runs_of(workflow: str, runner: Runner, *extra: str, limit: int = RUNS) -> list[Run]:
    """workflow（id か、ファイルの名前）の main の run の並び（新しい順）。"""
    return [Run.of(x) for x in _objects(gh_json(
        ["run", "list", "--workflow", workflow, "--branch", "main", *extra, "--limit", str(limit), "--json", FIELDS], runner))]


def newest(runs: Sequence[Run]) -> Run | None:
    return max(runs, key=lambda r: r.created) if runs else None


def _at(attempt: int | None) -> list[str]:
    """gh run view に渡す、何回目の回しかの旗（None なら付けず、gh は一番新しい回を読む）。"""
    return [] if attempt is None else ["--attempt", str(attempt)]


def bad_jobs(run_id: int, runner: Runner, attempt: int | None = None) -> list[Job]:
    """run の attempt 回目（省けば一番新しい回）の落ちた job（success・skipped・neutral 以外）の並び。利用制限と通信の失敗は Limited（通信の失敗はその子の Unreachable）の
    まま上げ、ほかの読めない失敗は RuntimeError で上げる（呼ぶ側が文に書いて赤の知らせは続ける）。"""
    got = gh_json(["run", "view", str(run_id), "--json", "jobs", *_at(attempt)], runner)
    if not isinstance(got, dict):
        raise RuntimeError(f"gh の答えが object でない: {str(got)[:300]}")
    jobs = [Job.of(x) for x in _objects(got.get("jobs"))]
    return [j for j in jobs if j.conclusion not in ("success", "skipped", "neutral")]


def unstarted_count(bad: Sequence[Job]) -> int:
    """落ちた job の並び（bad_jobs）がどれも、step を 1 つも走らせずに取り消された（cancelled）物なら、その本数（そうでなければ 0。
    step の無い failure・timed_out などは、ランナーの都合と決められないので数えない）。"""
    return len(bad) if bad and all(j.conclusion == "cancelled" and not j.steps for j in bad) else 0


def job_tests(job: Job, runner: Runner, attempt: int | None = None) -> set[str]:
    """落ちた job のログに出た、落ちた試験の名前の集まり（試験の名前が無ければ空）。名前は tests/fail_lines.py の inner_names で拾う（unittest・
    pytest・tests/run.sh が落ちた試験を出す機械向けの口は無く、ログの字しか無い）。ログを読めなければ RuntimeError。"""
    # 1 行は「<job>\t<step>\t<時刻> <出力の行>」（gh run view --log-failed）
    log = re.sub(r"^[^\t\n]*\t[^\t\n]*\t\ufeff?(?:\S+Z )?", "",
                 gh(["run", "view", "--job", str(job.id), "--log-failed", *_at(attempt)], runner), flags=re.M).replace("\r\n", "\n")
    return set(fail_lines.inner_names(log) + fail_lines.odd_fails(log))


def failed_names(bad: Sequence[Job], runner: Runner) -> tuple[set[str], bool]:
    """落ちた job の並び（bad_jobs）から、落ちた試験の名前の (集まり, 全部を読めたか)。名前は job_tests の物（OS の job で
    同じ試験が落ちても 1 つに数える）。名前の無い落ちた job は「<job> の <落ちた step>」を 1 つの名前とする（どの job が落ちたかまでは分かる）。
    step の途中で取り消された job（時間切れなど）も同じに数える。取り消された job が在れば、そこで落ちるはずの試験が見えないので、
    全部を読めたとは言わない。ログを読めなければ RuntimeError。"""
    names: set[str] = set()
    whole = bool(bad)
    for job in bad:
        if job.conclusion == "cancelled":
            whole = False
            if not job.steps:   # ランナーを割り当てられなかった job（unstarted_count）
                continue
        steps = [s.name for s in job.steps if s.conclusion in (*RED, "cancelled")]
        names |= job_tests(job, runner) or {f"{job.name} の {'・'.join(steps) or '（落ちた step 無し）'}"}
    return names, whole


def shown(names: Collection[str]) -> str:
    """落ちた試験の名前の並び（多ければ NEW_SHOWN 件まで）。"""
    return ", ".join(n[:160] for n in sorted(names)[:NEW_SHOWN]) + (f" ほか {len(names) - NEW_SHOWN} 件" if len(names) > NEW_SHOWN else "")
