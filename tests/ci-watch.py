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
2026-12-10 に run 48515718399 の直しの commit 920a1bda が main に入った後に、直しより前の commit 1ee6bba7 の run 48519642060 の赤を
タスク 6fbd8d に回した）。ログは clone ごとで、ほかの機械の clone から
回して直したタスクはこの clone のログに無いので、閉じたかをログでは見分けられない（2026-11-16 のタスク fefcc3。mutation の赤 run 42609686710 を
ほかの機械のタスク 4f82f4 が直し〔e8721ecb〕、その後の定期の run がまだ回らないうちに、この clone で同じ赤を頼み直した）。commit は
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
gh が GitHub に届かなかった回（proxy への接続・接続の時間切れ・名前を引けないなどの通信の失敗。NET の字で見分ける）も、利用制限と同じく
読まずに 0 で終わり、同じ時刻を覚えて REPEAT を過ぎても続けば知らせる（2026-11-19 に proxy への接続の時間切れ
「proxyconnect tcp: dial tcp …: i/o timeout」で 1 で終わり、点検にタスクが回った。その直後に gh は読めた。タスク 68e152）。
GitHub の答えが 4xx・5xx の回（HTTP 502 など）は届いた上での失敗なので、これまでどおり 1 で知らせる。

終了の値: 0 = 知らせる物が無いか、利用制限か通信の失敗で今回は読まなかったか、dry_run（知らせる物の行は出す） / 1 = 知らせる物が在る（その行を出す）か、gh・ログを読めない / 2 = 入力が読めない
dry_run は、知らせる物が在っても 0 で終わる（試運転は失敗でない。1 にすると gh・ログを読めない本物の失敗と見分けられない。持ち主 2026-11-01、タスク 76475f）。
gh・ログを読めない回は dry_run でも 1。
"""

import datetime
import importlib.util
import itertools
import json
import os
import pathlib
import re
import subprocess
import sys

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

_spec = importlib.util.spec_from_file_location("land_check", ROOT / "tests" / "land-check.py")
land_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(land_check)

TOOL = "ci-watch"   # 会社の形の [[roles.tools]] の name。works-dispatch の外れの行の tool と比べて、このツールのタスクを見分ける（handed_asks）
STATE = "ci-watch.json"
RED = ("failure", "timed_out", "startup_failure")
GREEN = ("success",)
RUNS = 100   # workflow ごとに読む run の数。この中に緑が無ければ、最後の緑を別に引く
SLACK = datetime.timedelta(days=1)
SCHEDULED = re.compile(r"^\s*schedule\s*:", re.M)   # workflow のファイルの定期の起動（on の schedule）。コメントの行（# で始まる）は当たらない
REPEAT = datetime.timedelta(days=1)   # 開いたタスクを回してから、同じ件を知らせ直すまでの長さ
WEEK = datetime.timedelta(days=7)
OFTEN_KEY = ":often"   # 「赤が多い」の件の鍵の末尾
KEYS_FIELD = "ci_watch_keys"   # 知らせた件の鍵の並びを、出力に 1 行の JSON で書くときのフィールド（keys_of が外れの行の tail から読む）
NEW_SHOWN = 8   # 増えた落ちた試験の名前を、知らせの文に並べる上限
OFTEN = 2   # docs/adr/0077-tests-run-only-in-ci.md の「見直す条件」: main の CI の赤が週に 2 回より多く出たら、持ち主に問い直す
FIELDS = "databaseId,status,conclusion,event,headSha,createdAt,updatedAt,url"
# gh が GitHub に届かなかったときの文の字（小文字で照合）。Go の net/http の proxy への接続の失敗（"proxyconnect"）・接続の失敗
# （"dial tcp"、時間切れの "i/o timeout"、"connection refused"・"connection reset by peer"・"network is unreachable"・"no route to host"、
# 名前を引けない "no such host"・"temporary failure in name resolution"）・TLS の時間切れ・http.Client の時間切れと、
# gh が名前を引けなかったときに出す "error connecting to <host>"
NET = ("proxyconnect", "dial tcp", "i/o timeout", "connection refused", "connection reset by peer", "network is unreachable",
       "no route to host", "no such host", "temporary failure in name resolution", "tls handshake timeout", "client.timeout exceeded",
       "error connecting to")


def run(argv):
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout or "", p.stderr or ""


def as_proc(runner):
    """このファイルの runner（(終了の値, 標準出力, 標準エラー) を返す）を、works-dispatch の gitx が受ける runner（CompletedProcess を返す）の形にする。"""
    return lambda argv: subprocess.CompletedProcess(argv, *runner(argv))


class Limited(RuntimeError):
    """gh が GitHub の利用制限（1 次の "API rate limit exceeded" と 2 次の "secondary rate limit"）で断られた。"""
    what = "GitHub の利用制限（rate limit）に当たった"
    look = "gh api rate_limit で残りを見る"


class Unreachable(Limited):
    """gh が通信の失敗で GitHub に届かなかった（NET の字）。利用制限と同じく、今回は読まずに黙り、1 日続けば知らせる。"""
    what = "gh が GitHub に届かなかった（通信の失敗）"
    look = "この機械から gh api rate_limit が通るか（proxy・名前の引き）を見る"


def gh(argv, runner):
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


def gh_json(argv, runner):
    out = gh(argv, runner)
    try:
        return json.loads(out)
    except ValueError as e:
        raise RuntimeError(f"gh {' '.join(argv)} の出力を JSON として読めない（{e}）") from e


def when(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def runs_of(wf, runner, *extra, limit=RUNS):
    return gh_json(["run", "list", "--workflow", str(wf["id"]), "--branch", "main", *extra, "--limit", str(limit), "--json", FIELDS],
                   runner)


def newest(runs):
    return max(runs, key=lambda r: when(r["createdAt"])) if runs else None


def bad_jobs(run_id, runner):
    """run の落ちた job（success・skipped・neutral 以外）の並び。利用制限と通信の失敗は Limited（通信の失敗はその子の Unreachable）の
    まま上げ、ほかの読めない失敗は RuntimeError で上げる（呼ぶ側が文に書いて赤の知らせは続ける）。"""
    got = gh_json(["run", "view", str(run_id), "--json", "jobs"], runner)
    return [j for j in (got.get("jobs") or []) if j.get("conclusion") not in ("success", "skipped", "neutral")]


def unstarted_count(bad):
    """落ちた job の並び（bad_jobs）がどれも、step を 1 つも走らせずに取り消された（cancelled）物なら、その本数（そうでなければ 0。
    step の無い failure・timed_out などは、ランナーの都合と決められないので数えない）。"""
    return len(bad) if bad and all(j.get("conclusion") == "cancelled" and not j.get("steps") for j in bad) else 0


def failed_names(bad, runner):
    """落ちた job の並び（bad_jobs）から、落ちた試験の名前の (集まり, 全部を読めたか)。名前は job のログから tests/land-check.py の
    inner_names で拾う（unittest・pytest・tests/run.sh が落ちた試験を出す機械向けの口は無く、ログの字しか無い。OS の job で同じ試験が
    落ちても 1 つに数える）。名前の無い落ちた job は「<job> の <落ちた step>」を 1 つの名前とする（どの job が落ちたかまでは分かる）。
    step の途中で取り消された job（時間切れなど）も同じに数える。取り消された job が在れば、そこで落ちるはずの試験が見えないので、
    全部を読めたとは言わない。ログを読めなければ RuntimeError。"""
    names, whole = set(), bool(bad)
    for job in bad:
        if job.get("conclusion") == "cancelled":
            whole = False
            if not job.get("steps"):   # ランナーを割り当てられなかった job（unstarted_count）
                continue
        # 1 行は「<job>\t<step>\t<時刻> <出力の行>」（gh run view --log-failed）
        log = re.sub(r"^[^\t\n]*\t[^\t\n]*\t\ufeff?(?:\S+Z )?", "", gh(["run", "view", "--job", str(job["databaseId"]), "--log-failed"], runner), flags=re.M)
        steps = [s["name"] for s in job.get("steps") or [] if s.get("conclusion") in (*RED, "cancelled")]
        log = log.replace("\r\n", "\n")
        names |= set(land_check.inner_names(log) + land_check.odd_fails(log)) or {f"{job['name']} の {'・'.join(steps) or '（落ちた step 無し）'}"}
    return names, whole


def red_starts(decided):
    """決着した run の並び（新しい順）のうち、赤が始まった run（1 つ古い決着した run が緑の赤）。続いた赤は 1 回に数える
    （赤の続く間の push の run は同じ壊れの続き）。一番古い run が赤なら、その前が分からないので始まりに数える。"""
    return [x for i, x in enumerate(decided)
            if x["conclusion"] in RED and (i + 1 == len(decided) or decided[i + 1]["conclusion"] in GREEN)]


def often(wf, runs, decided, runner, now):
    """ADR 0077 の見直す条件の件（当たらなければ None）。直近 WEEK に赤が始まった回が OFTEN より多い。読む数が WEEK を覆わなければ、
    WEEK の分を引き直す。落ちた job がどれも step 0 の取り消し（GitHub がランナーを割り当てられなかった回。unstarted_count）の赤は、
    commit が壊した赤でないので数えない。"""
    week = decided
    if len(runs) >= RUNS and when(runs[-1]["createdAt"]) > now - WEEK:
        week = [r for r in runs_of(wf, runner, "--created", f">={now - WEEK:%Y-%m-%d}", limit=1000)
                if r["status"] == "completed" and r["conclusion"] in RED + GREEN]
    starts = [x for x in red_starts(week) if now - when(x["createdAt"]) <= WEEK]
    if len(starts) <= OFTEN:
        return None

    def idle(x):
        try:
            return unstarted_count(bad_jobs(x["databaseId"], runner))
        except Limited:
            raise
        except RuntimeError:   # job を読めない赤は、commit が壊した赤とみて数える（見直しの問いを黙らせない側）
            return 0
    starts = [x for x in starts if not idle(x)]
    if len(starts) <= OFTEN:
        return None
    seen = "・".join(f"run {x['databaseId']}（{x['createdAt']}）" for x in reversed(starts))
    return {"key": wf["path"] + OFTEN_KEY, "since": max(when(x.get("updatedAt") or x["createdAt"]) for x in starts),
            "text": f"{wf['name']}（{wf['path']}）が main で直近 {WEEK.days} 日に {len(starts)} 回赤になった（緑から赤に変わった回: {seen}）。"
                    f"docs/adr/0077-tests-run-only-in-ci.md の「見直す条件」（週に {OFTEN} 回より多い）に当たった。ゲートに tests/land-check.py を"
                    f"戻すかを、持ち主に問う（dispatch.py --ask my_notes/司令塔）"}


def fixed_by(run_ids, sha, runner, root=ROOT):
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


def red_finding(wf, runs, decided, runner, root):
    """決着した最新の run が赤のときの、赤の件 1 つ（findings の段）。"""
    name, path = wf["name"], wf["path"]
    last = decided[0]
    green = next((r for r in decided if r["conclusion"] in GREEN), None) or newest(runs_of(wf, runner, "--status", "success", limit=1))
    span = (f"赤にした commit の候補は、最後の緑 {green['headSha'][:8]}（run {green['databaseId']}）から {last['headSha'][:8]} までの"
            f" commit（git log {green['headSha'][:8]}..{last['headSha'][:8]}）" if green
            else "main で 1 度も緑になっていないので、赤にした commit を絞れない")
    idle, names, whole = 0, None, False
    try:
        bad = bad_jobs(last["databaseId"], runner)
        idle = unstarted_count(bad)
        names, whole = failed_names(bad, runner)
    except Limited:
        raise
    except RuntimeError as e:   # job とそのログを読めないだけで赤の知らせは止めない（範囲は添えたまま、読めなかったと書く）
        span = f"{span}（落ちた job かそのログを読めなかった: {e}）"
    # ランナーの取り消しだけの赤の後に、後の push の run が途中なら、その run が赤の commit を含めて試す（手は待つことだけ）
    wait = next((x["databaseId"] for x in runs if idle and x["status"] != "completed"
                 and when(x["createdAt"]) > when(last["createdAt"])), None)
    if idle:
        span = (f"落ちた job {idle} 本はどれも step を 1 つも走らせずに取り消された（GitHub がランナーを割り当てられなかったなど。"
                f"commit の中身は試されていない）。gh run rerun {last['databaseId']} --failed で回し直すか、main の次の run が"
                f"緑で終わるかを見る")
    else:   # 回し直しで済む赤（上の idle）には、直す commit の手を添えない
        span += (f"。候補の commit を入れた部署がまだ結果報告していなければ（dispatch.py --todo で見る）、その部署が直すか、原因でないと言い切って結果報告する"
                 f"（docs/adr/0080-deliver-after-main-ci-green.md）ので、重ねて戻さずにターンを終え、その部署からの --note の知らせで再開する。直した知らせなら閉じ、原因でないという知らせなら点検が直す。直す commit のメッセージに run の番号 {last['databaseId']} を書く（ほかの機械の clone の見張りも、直し済みとみて"
                 f"知らせ直さない）")
    # 続いた赤の run（新しい順で最初の緑の手前まで）。直しの commit はこのどれかの番号を書く
    streak = [x["databaseId"] for x in itertools.takewhile(lambda x: x["conclusion"] in RED, decided)]
    # 鍵は最後の緑で決める（赤の続いた run が読む数を超えても、同じ赤の続きを別の件と数えない）
    return {"key": f"{path}:red:{green['databaseId'] if green else 'never-green'}", "since": when(last.get("updatedAt") or last["createdAt"]),
            "fixed": fixed_by(streak, last["headSha"], runner, root), "wait": wait, "names": names, "whole": whole,
            "text": f"{name}（{path}）が main で赤: run {last['databaseId']}（{last['conclusion']}・{last['event']}・"
                    f"{last['createdAt']}）{last['url']}。{span}"}


def stale_finding(wf, runner, now):
    """定期の run が止まっているときの件（止まっていなければ None。findings の段）。"""
    name, path = wf["name"], wf["path"]
    sched = sorted(when(r["createdAt"]) for r in runs_of(wf, runner, "--event", "schedule"))
    if len(sched) < 2:
        return None
    gap = max(b - a for a, b in zip(sched, sched[1:]))
    if now - sched[-1] <= gap + SLACK:
        return None
    return {"key": f"{path}:stale:{sched[-1].isoformat()}", "since": None,
            "text": f"{name}（{path}）の定期の run が止まっている: 最後は {sched[-1].isoformat()}（今まで "
                    f"{(now - sched[-1]).days} 日。今までの間隔は長くて {gap.days} 日）"}


def decided_runs(wf, runs, runner):
    """緑か赤に決着した run の並び（新しい順）。"""
    decided = [r for r in runs if r["status"] == "completed" and r["conclusion"] in RED + GREEN]
    if decided:
        return decided
    # 読む数の全部が取り消しか途中なら、決着ごとに最新を引く
    return sorted((r for c in RED + GREEN for r in runs_of(wf, runner, "--status", c, limit=1)),
                  key=lambda r: when(r["createdAt"]), reverse=True)


def workflow_findings(wf, runner, now, root):
    """workflow 1 つについて知らせる物の並び（findings の段）。"""
    name, path = wf["name"], wf["path"]
    found = []
    if wf["state"] != "active":
        found.append({"key": f"{path}:state:{wf['state']}", "since": None,
                      "text": f"{name}（{path}）の状態が {wf['state']}。戻すなら gh workflow enable {os.path.basename(path)}"})
    runs = runs_of(wf, runner)
    if not runs:
        return found + [{"key": f"{path}:never", "since": None,
                         "text": f"{name}（{path}）は main で 1 度も回っていない。起動するなら gh workflow run {os.path.basename(path)}"}]
    decided = decided_runs(wf, runs, runner)
    if decided and decided[0]["conclusion"] in RED:
        found.append(red_finding(wf, runs, decided, runner, root))
    found.append(often(wf, runs, decided, runner, now))
    if SCHEDULED.search((root / path).read_text(encoding="utf-8", errors="replace")):
        found.append(stale_finding(wf, runner, now))
    return [x for x in found if x]


def findings(runner, now, root=ROOT):
    """知らせる物の並び。1 件は {key, text, since, fixed, wait}。fixed は、続いた赤の run の番号を書いた、最新の赤の run の commit より後の main の commit の短い印（直し済み。
    知らせない。無ければ None）。wait は、落ちた job がどれもランナーの取り消し（unstarted_count）の赤の後に、まだ途中の run の
    番号（その run の決着を待つ。知らせない。無ければ None）。names と whole は、最新の赤の run の落ちた試験の名前の集まり（読めなければ
    None）と、その全部を読めたか（failed_names）。fixed・wait・names・whole は赤の件だけが持つ。since は赤の件の最新の赤の run が決着した時刻（タスクが閉じた後に知らせ直すかの
    見分け。始まった時刻で見ると、戻しの commit を push してすぐ結果報告し、その後に赤で決着した run を見落とす）で、ほかの件は None。
    gh を読めなければ RuntimeError。"""
    return [x for wf in gh_json(["workflow", "list", "--all", "--json", "id,name,path,state"], runner)
            if (root / wf["path"]).is_file() for x in workflow_findings(wf, runner, now, root)]


def common_dir(runner):
    code, out, err = runner(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"])
    if code != 0 or not out.strip():
        raise RuntimeError(f"git の共通のディレクトリが分からない: {err.strip()[-300:]}")
    return out.strip()


def stamp(at):
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc) if isinstance(at, (int, float)) else None


def handoff_lost(rows, own, still):
    """渡せなかったタスクが、渡せたタスクのどれより新しいか（covering の段。own はこのツールがその件を
    載せて回したタスクの番号、still は開いているタスク）。"""
    # 渡せなかったタスクが、渡せたタスクのどれより新しいか。渡せなかったのは、このツールが回したタスク（外れの行で見分けた物。生んだタスクは数えない。
    # 直しを回したタスクの失敗や送り出しで、知らせた件の渡し損ねを決めない）の最後の行が failed（開いても閉じてもいない）か、このツールの
    # 外れの行（kind miss。works-dispatch の calls.call が回す前に書く）の ask にタスクの行が 1 つも無い物（回す先の部署が引けない・
    # orders.ask が行を書かずに落ちた）。ただし、同じ出力の外れが開いているタスクに渡っていれば、orders.ask が同じ中身のタスクに重ねた
    # （行を書かずに 0 で返す）ので渡せたに数える（重ねた先のタスクが後で閉じても、外れの時刻に開いていれば渡せた）。知らせた件は
    # 覚えたので、渡せなかった後はタスクが開いていても閉じていても黙り続けた（前のタスクが閉じた時刻・開いているタスクで黙った）。渡せた
    # タスクより新しい間は、知らせた件も知らせ直す。渡せた時刻はタスクごとの最初の渡せた行の時刻（--take の回し直しが同じタスク番号で後に
    # 書く行で、渡し損ねより新しく見せない）
    last = {r["id"]: r for r in rows if r.get("kind") == "ask" and r.get("id") in own}
    shut, held = deliver.closed_ids(rows), {r["id"] for r in still}
    when = lambda r: r["at"] if isinstance(r.get("at"), (int, float)) else None
    opened, ended = {}, {}
    for r in rows:
        if (t := when(r)) is None:
            continue
        if r.get("kind") == "ask" and r.get("id") in own and r.get("status") != "failed":
            opened[r["id"]] = min(t, opened.get(r["id"], t))
        for i in deliver.closed_ids([r]):
            ended[i] = min(t, ended.get(i, t))
    misses = [r for r in rows if r.get("kind") == "miss" and r.get("tool") == TOOL and r.get("ask") in own]
    same = lambda r: json.dumps([r.get("role"), r.get("input"), r.get("code"), r.get("tail")], ensure_ascii=False, sort_keys=True)
    open_then = lambda i, t: i in held or (t is not None and opened.get(i, t + 1) <= t < ended.get(i, float("inf")))
    merged = lambda r: any(m is not r and same(m) == same(r) and open_then(m["ask"], when(r)) for m in misses)
    lost = [when(r) for r in last.values() if r.get("status") == "failed" and r["id"] not in shut | held]
    lost += [when(r) for r in misses if r["ask"] not in last and r["ask"] not in shut | held and not merged(r)]
    lost, handed = [t for t in lost if t is not None], list(opened.values())
    relay = bool(lost) and (not handed or max(lost) > max(handed))
    return relay


def keys_of(tail):
    """外れの行の tail（ツールの出力の末尾）から、知らせた件の鍵の集まり（KEYS_FIELD の 1 行の JSON）。その行が無ければ空（この行を
    書く前の版が回したタスク。どの件のタスクか分からないので、どの件も黙らせない）。"""
    for line in (tail or "").splitlines():
        if line.startswith("{"):
            try:
                got = json.loads(line)
            except ValueError:  # noqa: S112 tail には gh の誤りの文なども載るので、JSON でない { の行も在りうる
                continue
            if isinstance(got, dict) and isinstance(got.get(KEYS_FIELD), list):
                return set(got[KEYS_FIELD])
    return set()


def mine(inbox, place_common):
    """ログの、covering が件ごとに読む形: {rows, keys, open}。keys はこのツールから回したタスクの番号 → そのタスクに載せた件の鍵の集まりで、
    works-dispatch が回す前に書く外れの行で見分ける（nodes/tools.py の handed_asks。題は人が読む字なので読まない）。open は閉じていない
    タスクのログの行（積んだ順）。
    閉じたかは --todo と同じく、ログの行が指すほかの会社の受信箱まで足し合わせた行で見る（todo.inboxes_from。依頼元がほかの会社の会話なら、
    結果報告の行はその会社の受信箱にだけ在る。2026-10-19 のタスクは my_notes に結果報告されたのに、開いているとみて 10 日黙った）。place_common は
    作業場のパスから git の共通のディレクトリを引く物（git でなければ None）。"""
    _, rows = todo.inboxes_from([inbox], place_common)
    ids = tools.handed_asks(rows, TOOL)
    keys = {i: set() for i in ids}
    for r in rows:
        if r.get("kind") == "miss" and r.get("ask") in ids:
            keys[r["ask"]] |= keys_of(r.get("tail"))
    # 人の回答待ち（--wait・--wait --park）のタスクには、待つ訳を answer_wait に添える。開いたまま REPEAT を過ぎても、部署が止まったのでは
    # ないので --withdraw を勧めない（2026-12-05、タスク a58669。持ち主に選んでもらう問いのタスク 20b983 を、閉じよと知らせた）
    tasks = ledger.build(rows)["tasks"]
    still = [dict(r, answer_wait=" ".join(str(tasks[r["id"]].get("why") or "-").split())) if tasks.get(r["id"], {}).get("state") == "waiting" else r
             for r in deliver.open_asks(rows)]
    return {"rows": rows, "keys": keys, "open": still}


def family(rows, root):
    """タスク root と、それが生んだタスク（cause がそれを指すタスク。孫まで辿る）の番号の集まり。点検が直しをほかの部署へ回して結果報告すると、
    回したタスクは閉じても直しは開いたままで、閉じる前の push の run が後で赤で決着すると同じ赤を頼み直していた（2026-10-29、タスク 1e203a の
    30 分後のタスク 2bd197）。"""
    ids = {root}
    while more := {r["id"] for r in rows if r.get("kind") == "ask" and r.get("id") and r.get("cause") in ids} - ids:
        ids |= more
    return ids


def covering(log, key):
    """鍵 key の件を載せて回したタスクと、それが生んだタスクの (閉じていないタスクのログの行〔積んだ順〕, 最後に閉じた時刻〔無ければ None〕,
    渡せなかったタスクが渡せたタスクより新しいか)。log は mine の答え。ほかの件だけを載せたタスクは数えない（別の件の回答待ちが 1 件開いて
    いるだけで、main の赤を 10 日黙らせた。2026-12-12 からの赤と、試験の回し方を持ち主に問うタスク 1d3260）。
    赤と「赤が多い」を一緒に載せて回したタスクが生んだ、人の回答待ちのタスクは、「赤が多い」の問い（試験の回し方を持ち主に問う。ほかに手の
    無い件）と見て、赤のタスクには数えない。"""
    rows, own = log["rows"], {i for i, ks in log["keys"].items() if key in ks}
    ids, still = set(), {}
    for root in own:
        kin = family(rows, root)
        ids |= kin
        asks_often = not key.endswith(OFTEN_KEY) and any(k.endswith(OFTEN_KEY) for k in log["keys"][root])
        still.update({r["id"]: r for r in log["open"] if r["id"] in kin
                      and not (asks_often and r["id"] != root and "answer_wait" in r)})
    still = [r for r in log["open"] if r["id"] in still]
    # 閉じた時刻は、閉じたと数える行（deliver.closed_ids と同じ見分け。知らせられなかった結果報告と --for の返しは数えない）の時刻
    at = [r["at"] for r in rows if isinstance(r.get("at"), (int, float)) and deliver.closed_ids([r]) & ids]
    return still, stamp(max(at)) if at else None, handoff_lost(rows, own, still)


def load_state(path):
    """覚えた件。told は、知らせた件の鍵 → 知らせた時に落ちていた試験の名前の集まり（赤でない件と、読めなかった赤は None）。"""
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except FileNotFoundError:
        return {"told": {}}
    except (OSError, ValueError) as e:
        raise RuntimeError(f"覚えた件（{path}）を読めない（{e}）。消せば、今の件を全部知らせ直す") from e
    told = got.get("told") if isinstance(got, dict) else None
    if isinstance(told, list):   # 落ちた試験の名前を覚える前の形（鍵の並び）
        told = dict.fromkeys(told)
    if not isinstance(told, dict) or not isinstance(got.get("limited", 0), (int, float)):
        raise RuntimeError(f"覚えた件（{path}）の形が違う（told が無いか、limited が数でない）。消せば、今の件を全部知らせ直す")
    return {**got, "told": {k: None if names is None else set(names) for k, names in told.items()}}


def save_state(path, told, limited=None):
    """limited は利用制限か通信の失敗に当たり始めた時刻（読めた回は None で、覚えた時刻を消す）。"""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"told": {k: None if told[k] is None else sorted(told[k]) for k in sorted(told)}, **({"limited": limited.timestamp()} if limited else {})}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def limited(path, state, now, dry, e):
    """利用制限か通信の失敗で読めなかった回（e は Limited か Unreachable）。当たり始めてから REPEAT のうちは 0 で黙り、過ぎたら 1 で知らせて
    時刻を今に替える（知らせるのは REPEAT ごとに 1 回）。dry は知らせても 0 で、時刻を覚えない。時刻は 2 つの失敗で 1 つを分け合い、
    読めた回に消す（交互に続いても、読めないまま REPEAT を過ぎれば知らせる）。"""
    since = stamp(state.get("limited")) or now
    late = now - since > REPEAT
    if late:
        print(f"CI の見張りが読めなかった: {since:%Y-%m-%d %H:%M} UTC から {REPEAT.days} 日を過ぎても読めない。今回は{e.what}。"
              f"{e.look}: {e}")
    else:
        print(f"今回は読まなかった: {e.what}。次に main へ入れた後の合図で読み直す"
              f"（{since + REPEAT:%Y-%m-%d %H:%M} UTC を過ぎても続けば知らせる）: {e}")
    if not dry:
        save_state(path, state["told"], now if late else since)
    return 1 if late and not dry else 0


def read_dry(stdin):
    """入力を読んで (dry_run か, 止める終了の値)。読めれば止める終了の値は None（main の段）。"""
    raw = (sys.stdin if stdin is None else stdin).read().strip() or "{}"
    try:
        value = json.loads(raw)
        dry = bool(value.get("dry_run")) if isinstance(value, dict) else None
    except ValueError as e:
        print(f"止めた: 入力を JSON として読めない（{e}）")
        return None, 2
    if dry is None:
        print("止めた: 入力は JSON のオブジェクトにする")
        return None, 2
    return dry, None


def open_since(still):
    """回答待ちでない開いたタスクを回した時刻の並び（人の回答待ちのタスクは部署が止まったのではないので、知らせ直しの時刻に数えない）。"""
    return [t for t in (stamp(r.get("at")) for r in still if "answer_wait" not in r) if t]


def judge(x, told, log, now):
    """件 x に {tell: 知らせるか, late: 開いたタスクを回してから REPEAT を過ぎたか, still: その件の開いたタスク, more: 前に知らせた時に無かった
    落ちた試験の名前} を足した物。知らせ済みの件は、その件のタスクが開いている間は黙り、閉じた後は閉じた後に新しく決着した赤だけ知らせ直す
    （閉じた記録の無い件は、タスクになったかが分からないので知らせ直す）。開いている間も、落ちた試験の顔ぶれが増えたら（別の壊れが足された）
    知らせ、一番新しいタスクを回してから REPEAT を過ぎたら知らせ直す（回した時刻の分からないタスクは、古いと決められないので黙る）。
    タスクに渡せなかった後（relay）は、渡せたタスクが積まれるまで知らせ直す。"""
    still, closed_at, relay = covering(log, x["key"])
    sent = open_since(still)
    late = bool(sent) and now - max(sent) > REPEAT
    names, before = x.get("names"), told.get(x["key"])
    more = names - before if names and before is not None else set()   # 名前を読めなかった回とは比べられない
    tell = (x["key"] not in told or late or relay or bool(more)
            or (not still and (closed_at is None or (x["since"] is not None and x["since"] > closed_at))))
    return {**x, "tell": tell, "late": late, "still": still, "more": more}


def shown(names):
    """落ちた試験の名前の並び（多ければ NEW_SHOWN 件まで）。"""
    return ", ".join(n[:160] for n in sorted(names)[:NEW_SHOWN]) + (f" ほか {len(names) - NEW_SHOWN} 件" if len(names) > NEW_SHOWN else "")


def tell_line(x):
    """知らせる件の 1 行。"""
    return (f"- {x['text']}" + (f"。落ちた試験 {len(x['names'])} 件: {shown(x['names'])}" if x.get("names") else "")
            + (f"。うち前に知らせた時に無かった物 {len(x['more'])} 件: {shown(x['more'])}" if x["more"] else ""))


def quiet_message(quiet, fixed, waiting):
    """知らせる物が無いときの 1 行（main の段）。"""
    said = []
    for x in quiet:
        sent, asked = open_since(x["still"]), [r["id"] for r in x["still"] if "answer_wait" in r]
        until = (f"。{max(sent) + REPEAT:%Y-%m-%d %H:%M} UTC を過ぎても続けば知らせ直す" if sent else
                 f"。人の回答待ちのタスク {'・'.join(asked)} が開いている間は知らせ直さない" if asked else "")
        said.append(f"（{x['key']} は知らせ済みで、" + (f"そのタスクが開いている{until}）" if x["still"] else
                                                  "そのタスクが閉じた後に新しく決着した赤は無い）"))
    said += [f"（赤の run を直し済みとみた: その run の commit より後の commit {x['fixed']} が、続いた赤の run の番号を書いている。次の run が決着するまで知らせない）"
             for x in fixed]
    said += [f"（落ちた job がどれもランナーの取り消しの赤の後に、run {x['wait']} が途中。その run の決着まで知らせない）" for x in waiting]
    return "知らせる物は無い" + "".join(said)


def print_stuck(late, now):
    """REPEAT を過ぎて知らせ直す件（late）に、開いたままのタスクの扱いを添える（main の段）。"""
    still = {r["id"]: r for x in late for r in x["still"]}.values()
    stuck = [r for r in still if "answer_wait" not in r]
    if stuck:
        print(f"- 前に回したタスク {'・'.join(r['id'] for r in stuck)} が開いたまま、一番新しい物を回してから "
              f"{(now - max(open_since(stuck))).days} 日を過ぎた（受けた部署が止まったか畳まれた）。片付けたら、前のタスクを "
              f"dispatch.py --withdraw <タスク番号> で閉じる")
    for r in still:
        if "answer_wait" in r:
            print(f"- 前に回したタスク {r['id']} は人の回答待ち（{r['answer_wait']}）で開いている。部署が止まったのではないので、"
                  f"閉じずに答えを待つ")


def remember(told, found, seen):
    """覚え直す told。found は今在る件の全部で、直った件は忘れる（また壊れたら知らせ直す）。seen は知らせたか黙ると決めた件で、赤の件は
    今落ちている試験の名前を足し、全部の job を読めた回は直った試験の名前を忘れる（また落ちたら増えたと数える）。"""
    kept = {x["key"]: told[x["key"]] for x in found if x["key"] in told}
    for x in seen:
        names, before = x.get("names"), told.get(x["key"])
        kept[x["key"]] = before if names is None else names if x["whole"] else names | (before or set())
    return kept


def print_tell(tell, now):
    """知らせる件 tell の行を出す。"""
    print("\n".join(tell_line(x) for x in tell))
    print_stuck([x for x in tell if x["late"]], now)
    print(json.dumps({KEYS_FIELD: [x["key"] for x in tell]}, ensure_ascii=False))   # 次の回の mine が、回したタスクの件を読む行
    # 数の行は最後に出す（works-dispatch がタスクに載せるのは出力の末尾の行なので、件が多いと頭の行が落ちる）
    print(f"main の CI に、知らせる物が上の {len(tell)} 件ある（新しい件か、前に知らせた時より落ちた試験が増えた件か、前に知らせたタスクが閉じた後に"
          f"新しく赤になった件か、前に知らせたタスクが開いたまま {REPEAT.days} 日を過ぎた件か、前に知らせたがタスクに渡せなかった件）")


def main(stdin=None, runner=run, now=None):
    dry, stop = read_dry(stdin)
    if stop is not None:
        return stop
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
    fixed = [x for x in found if x.get("fixed")]
    waiting = [x for x in found if x.get("wait") and not x.get("fixed")]
    judged = [judge(x, state["told"], log, now) for x in found if not x.get("fixed") and not x.get("wait")]
    tell = [x for x in judged if x["tell"]]
    if not dry:
        save_state(state_path, remember(state["told"], found, judged))
    if not tell:
        print(quiet_message(judged, fixed, waiting))
        return 0
    print_tell(tell, now)
    return 0 if dry else 1


if __name__ == "__main__":
    sys.exit(main())
