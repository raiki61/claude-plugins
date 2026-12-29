#!/usr/bin/env python3
"""受け持ちを起動する流れ。入口の dispatch.py --start と --due から呼ぶ。起動方法のフィールド（[skills.start]）の中身は nodes/start.py。

--start <受け持ち>（start_now）: 受け持ちを今起動する（コマンド）。受け持ちは名前か「会社/名前」。会社を省けば打った場所の会社。
--due（due_all）: herdr に開いている会社の、周期（every）の来た受け持ちを全部起動する。何度打っても、周期の来た物だけを 1 回起動する。
  見る時の来たリマインダー（--remind）は担当者に、返事の期限を過ぎたタスクは依頼元に、1 度だけ知らせる（reminds.notify・notify_late）。
  途中で落ちた処理が残した、ログと食い違う属性も直す（_mend_company）。
  結果報告して main に入ったのに終わりの印（--done）の無い畳む部署も、引数なしの dispatch と同じ決まり（catchup_fold.fold_departments）で片付ける。
  刻むのはタスクと結果報告（due_later）: 入口の --ask と --deliver が通るたびに、--due を会話から切り離して裏で打つ（タスク番号の設計の 9 章）。
  タスクも結果報告も来ない間も刻みたい人は、ローカルの OS の予定（macOS の launchd・Linux の cron か systemd の timer・Windows のタスク
  スケジューラ）に、例えば 10 分ごとに --due を打たせる。

起動するのは askflow.ask と同じ宛て方（宛先「会社/受け持ちの役」、部署の名前は受け持ちの名前。per-ask の受け持ちはタスクと同じく
「<受け持ち>：<タスク番号の終わり 6 字>」。受け持ちの名前の always の部署が立っていれば受け持ちの名前）: その名前の always の部署が
在ればその順番待ちに積み、無ければその名前の部署を立てる。
結果報告の返り先（依頼元の属性）は起動した者でなく report_to。report_to と by の名前は --ask の宛先と同じ引き方で今の会話に当て
（deliver_target.find_standing）、report_to を引けなければ起動しない（結果報告が誰にも届かないため）。
一度きりの受け持ち（役が always でない）で、前の回の部署（受け持ちの名前の部署か、per-ask なら前の起動のタスク番号の名前の部署）が
まだ立っている（結果報告していない・畳まれていない）なら起動しない（Kubernetes の CronJob の concurrencyPolicy: Forbid と同じ。
回が重なって進まないように。同じ名前の部署が 2 つ立つと、名前で宛てられなくもなる）。
起動したかどうかは、会社の受信箱のログに kind start の行で残す（周期の数えもこの行で）。--due が同じ間に 2 つ走っても（タスクと結果報告が
続けて通る）、会社ごとの錠を持つ方だけが数えて起動し、もう一方はその会社を待たずに飛ばすので、同じ受け持ちを 2 度起動しない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import os
import sys
import typing

from kit import filex, timex
from kit.outcome import Refused
import gitx
from ports import chat, term
import autoask
import roleload
import roster
import reminds
import startrows
import taskmarks
import deliver_target
import shaperole
from nodes import deliver, role, start, tree

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from collections.abc import Callable, Iterable, Iterator, Sequence
    from companytypes import Company, Department, Info, Role, Skill, Start
    from gittypes import Git
    from porttypes import Sessions
    from wiring import Ports

    Fold = Callable[[str], Iterable[str]]   # 会社の代表の clone → 片付けの行（catchup_fold.fold_company）
    TaskWay = Callable[..., int]            # 部署を立てる道（deptstart._task）

DISPATCH_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dispatch.py")
DUE_LOG = "due.log"   # 受信箱の下の、タスクと結果報告が裏で打った --due の出力の置き場（打つたびに書き足す）
DUE_LOCK = "due.lock"   # 受信箱の下の、--due が会社ごとに掛ける錠（_due_lock）
CALLER_ENV = (chat.SESSION_ENV, term.PANE_ENV, chat.EFFORT_ENV, chat.JOB_ENV)   # 打った会話の印（id・窓・effort・裏の処理の置き場）。裏の --due には渡さない（due_later）


def _skill(info: Info, name: str) -> Skill | None:
    return next((s for s in info.get("skills", []) if s["name"] == name), None)


def _text(root: str, info: Info, st: Start, g: Git) -> str | Refused:
    """タスクの本文の字か、読めない訳。brief は会社の形と同じ所（origin の既定のブランチ、無ければ代表の clone の作業ツリー）から読む。"""
    text, rel = st.get("text"), st.get("brief")
    if text:
        return text
    assert rel is not None   # 起動方法は brief か text のどちらかを持つ（nodes/start.py の parse）
    ref = g.origin_head(root) if info.get("source") == "origin" else None
    if ref:
        got = g.file_at(root, ref, rel)
        return got if got is not None else Refused(f"タスクの本文 {ref}:{rel} が無い")
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        return Refused(f"タスクの本文 {rel} を読めない（{e}）")


def _book(company: Company, found: roster.Survey, ports: Ports) -> deliver_target.Book:
    """会社 company の会社の形に書いた会話の名前（report_to・by）を引く名簿。"""
    return deliver_target.Book(found.companies, company["root"], shaperole.current_role(found.settings, ports.git))


def _boss(report_to: str, book: deliver_target.Book, ports: Ports) -> tuple[dict[str, str | None], str]:
    """report_to が今指す会話から (依頼元の属性, 返す先の今の名前〔ほかの会社なら「会社/名前」〕)。引けなければ deliver_target.DeliverError。"""
    company, dept = deliver_target.find_standing(book, report_to)
    name = dept["attrs"].name
    assert name is not None   # find_standing は名付いた会話だけを返す
    return {"boss": name, "boss-account": None, "boss-session": None, "boss-pane": None,
            "boss-inbox": deliver.inbox_at(company["root"], ports.git)}, name if book.here and filex.same(company["root"], book.here) else f"{company['name']}/{name}"


def _refusal(name: str, by: Sequence[str], caller: str, book: deliver_target.Book, common: str | None) -> str | None:
    """会話 caller が、受け持ち name を --start で起動してよい会話（会社の形の by）でないときの訳。よければ None。by に書いた名前のほかに、
    その名前が今指す窓口か部署の名前でも通す（会話の名前が替わっても、前の名前のままの by で止めない）。common は打った場所の git の共通の
    場所で、ほかの会社の会話を指す名前では通さない（打った会話は名前だけで比べるので、別の会社の同じ名前の会話を通してしまう）。"""
    if caller in by:
        return None
    lost = []
    for written in by:
        try:
            company, dept = deliver_target.find_standing(book, written)
        except deliver_target.DeliverError:
            lost.append(written)
            continue
        if dept["attrs"].name == caller and common and filex.same(company["root"], gitx.root_of(common)):
            return None
    return (f"受け持ち「{name}」をコマンドで起動できるのは {'・'.join(by)}（会社の形の by）。打った会話は {caller}"
            + (f"。by の {'・'.join(lost)} は、今立っている窓口にも部署にも当たらない" if lost else ""))


def _the_role(name: str, info: Info) -> Role | None:
    """受け持ちの役を会社の形から引く。無いか、AI の部署を持たない役なら None。"""
    shape = roleload.load(info["path"], info["text"])
    the_role = shape["roles"].get(role.current(shape, name))
    if the_role is None or the_role.get("machine"):
        return None
    return the_role


def _earlier_departments(company: Company, name: str, inbox: InboxDir | None, ports: Ports) -> list[Department]:
    """前の回の部署: 受け持ちの名前の部署と、per-ask の受け持ちの前の起動が立てた「<受け持ち>：<タスク番号の終わり 6 字>」の部署
    （同じ受け持ちへのふつうのタスクが立てた部署は数えない）。"""
    earlier = {role.per_ask_name(name, i) for r in (deliver.records(inbox) if inbox else ())
               if r.get("kind") == "start" and r.get("skill") == name and (i := r.get("id"))}
    return [d for d in company["departments"] if d["attrs"].name == name] + \
        [d for d in company["departments"] if d["attrs"].name in earlier]


def _still_running_line(skill: Skill, name: str, running: Sequence[Department]) -> str:
    """前の回の部署がまだ立っているときの、起動しなかった行。"""
    stray = skill.get("lifetime") == role.PER_ASK and running[0]["attrs"].name == name
    return (f"起動しなかった: 受け持ち「{name}」の前の回の部署がまだ立っている（{running[0]['path']}）。"
            + (f"per-ask の受け持ちの素の名前で立った部署（前の版の起動が立てた物）なので、--retire {name} で畳む（順番待ちのタスクは"
               "畳む前にタスクごとの部署へ回る）" if stray else
               "結果報告して畳まれて（--done・--clean --apply）から起動する"))


@dataclasses.dataclass(frozen=True)
class _Start:
    """受け持ちの起動 1 回の中身（起動すると決めてから送るまでに決まる物）。by は起動した者、body は会話に渡すタスクの本文、ask_id はタスク番号、
    dept は立てる（か積む先の）部署の名前、boss は依頼元の属性、report_to は結果報告を返す先の名前。"""
    by: str
    body: str
    ask_id: AskId
    dept: str
    boss: dict[str, str | None]
    report_to: str


def _send_start(company: Company, skill: Skill, made: _Start, asks: autoask.AutoAsk) -> tuple[int, list[str]]:
    """起動 made（_Start）のタスクの本文を受信箱に置いて --ask で送り、起動の記録を足す。(終了の値, 出す行)。"""
    name, report_to = skill["name"], made.report_to
    common = asks.ports.git.common_dir(company["root"])
    assert common is not None   # 会社の代表の clone なので、git の場所が在る
    inbox = deliver.inbox_of(common)
    brief = deliver.put(inbox, f"{made.ask_id}-start.md", made.body)
    asked, ns = asks.send(company["root"], f"{company['name']}/{skill['role']}", brief=brief, task=made.dept, branch=start.branch(skill, made.ask_id),
                          ask_id=made.ask_id, from_boss=made.boss, forward=False, title=f"受け持ち「{name}」の起動（{made.by}）")
    deliver.log(inbox, {"kind": "start", "skill": name, "id": made.ask_id, "by": made.by, "report_to": report_to,
                        "status": "sent" if asked.id else "failed", "at": asks.ports.now()})
    if asked.id is None:
        return 1, [f"受け持ち「{name}」を起動しようとしたが、タスクが通らなかった（終了の値 {asked.code}。上の出力を見る）"]
    return 0, [f"起動した: {company['name']}/{ns.task}（{made.by}）タスク番号 {made.ask_id}。結果報告は {report_to} に返る"]


def fire(company: Company, skill: Skill, by: str, found: roster.Survey, asks: autoask.AutoAsk) -> tuple[int, list[str]]:
    """受け持ちを 1 つ起動する。(終了の値 0 起動した・1 起動できなかった・2 起動しなかった〔形の誤りか前の回が立っている〕, 出す行)。
    by は本文の頭とログに書く、起動した者（周期かコマンド）。found は会社と部署を読んだ答え（roster.Survey）、asks は送る口（autoask.AutoAsk）。"""
    ports = asks.ports
    name, st = skill["name"], skill["start"]
    assert st is not None   # 起動方法の無い受け持ちは、呼ぶ側（start_now・due_all）が外す
    info = tree.read_info(company["root"], found.settings, ports.git)
    role_name = skill.get("role")
    if not role_name:
        return 2, [f"止めた: 受け持ち「{name}」に役（role）が無いので起動できない"]
    the_role = _the_role(role_name, info)
    if the_role is None:
        return 2, [f"止めた: 受け持ち「{name}」の役「{skill['role']}」が会社の形に無いか、AI の部署を持たない役"]
    life = role.lifetime_at(the_role, info["skills"], name)
    common = ports.git.common_dir(company["root"])
    assert common is not None   # 会社の代表の clone なので、git の場所が在る
    inbox = deliver.inbox_of(common)
    running = _earlier_departments(company, name, inbox, ports)
    resident = bool(running) and running[0]["attrs"].name == name and running[0]["attrs"].lifecycle == gitx.PERSISTENT
    if running and life != role.ALWAYS and not resident:
        return 2, [_still_running_line(skill, name, running)]
    # per-ask の受け持ちは、タスクと同じく起動ごとに「<受け持ち>：<タスク番号の終わり 6 字>」の部署を立てる。前は素の受け持ちの名前で
    # 立て、後から同じ受け持ちへ頼んだ物がみなその部署の順番待ちに積まれた（タスク番号 36ea2a）。受け持ちの名前の always の部署が立って
    # いれば、今までどおりその順番待ちに積む。per-ask かはタスクと同じく、tree.read_info が解いた受け持ちの lifetime（deliver_target.find_target の per_ask）
    per_ask = skill.get("lifetime") == role.PER_ASK and not resident
    text = _text(company["root"], info, st, ports.git)
    if isinstance(text, Refused):
        return 1, [f"止めた: {text.why}"]
    try:
        boss, report_to = _boss(st["report_to"], _book(company, found, ports), ports)
    except deliver_target.DeliverError as e:
        return 1, [f"止めた: 受け持ち「{name}」の結果報告を返す先「{st['report_to']}」（会社の形の report_to）を引けない（{e}）。"
                   "起動しても結果報告が誰にも届かないので起動しない。会話の名前が替わったなら、会社の形を今の名前に直してメインブランチに入れる"]
    ask_id = deliver.new_id(ports.now())
    made = _Start(by, start.body(name, by, text), ask_id, role.per_ask_name(name, ask_id) if per_ask else name, boss, report_to)
    if asks.args.dry_run:
        return 0, [f"起動する: {company['name']}/{made.dept}（役 {skill['role']}、{by}）→ 結果報告は {report_to} に返す",
                   f"- タスクの本文の頭: {made.body.splitlines()[0]}"]
    return _send_start(company, skill, made, asks)


def _caller(a: argparse.Namespace, ports: Ports, cwd: str, sessions_: Sessions) -> str | None:
    """--start を打った会話の名前。Claude Code の外（会話の id が無い）は None。"""
    sid = chat.session_of(ports.env)
    if not sid:
        return None
    return a.from_name or roster.place_name(cwd, sid, ports) or ports.caller(sessions_).name or "名の無い会話"


def _company_to_start(target: str, companies: Sequence[Company], ports: Ports, cwd: str) -> tuple[Company, str] | Refused:
    """--start の宛先（「会社/受け持ち」か、打った場所の会社の受け持ちの名前）の (会社, 受け持ちの名前)。会社が決まらなければ止める訳。"""
    where, sep, name = target.strip().rpartition("/")
    if sep and where:
        pool = deliver_target.company_pool(companies, where)
    else:
        common = ports.git.common_dir(cwd)
        here = gitx.root_of(common) if common else None
        pool = [c for c in companies if here and filex.same(c["root"], here)]
    if not pool:
        return Refused(f"受け持ち「{target}」の会社が {term.NAME} に開いていない（「会社/受け持ち」で渡すか、会社の場所から打つ）")
    try:
        return deliver_target.one_company(pool, where or pool[0]["name"]), name
    except deliver_target.DeliverError as e:
        return Refused(str(e))


def start_now(a: argparse.Namespace, ports: Ports, cwd: str, task: TaskWay) -> int:
    """--start。終了の値（0 起動した・1 起動できなかった・2 使い方の誤りか起動しなかった）。"""
    try:
        found = roster.survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    notes = found.notes
    target = _company_to_start(a.start, found.companies, ports, cwd)
    if isinstance(target, Refused):
        print("\n".join(notes + [f"止めた: {target.why}"]))
        return 2
    company, name = target
    info = tree.read_info(company["root"], found.settings, ports.git)
    skill = _skill(info, name)
    st = skill.get("start") if skill else None
    if skill is None or not st:
        print("\n".join(notes + [f"注記: {p}" for p in info["problems"]]
                        + [f"止めた: {company['name']} の会社の形に、起動方法（[skills.start]）の有る受け持ち「{name}」が無い"]))
        return 2
    caller = _caller(a, ports, cwd, found.sessions)
    by = st["by"] or []
    said = _refusal(name, by, caller, _book(company, found, ports), ports.git.common_dir(cwd)) if by and caller is not None else None
    if said:
        if not a.dry_run:
            print("\n".join(notes + [f"止めた: {said}"]))
            return 2
        # 試し打ちは止めずに、本当に打てば止まることを書いて、部署を立てる所まで見立てる（c52730 の 2。d9e752）
        notes.append(f"注記: 本当に打てばここで止まる（{said}）。試し打ちなので、この先も見立てる")
    rc, lines = fire(company, skill, f"コマンド（{caller or '人'}）", found, autoask.AutoAsk(a, ports, task))
    print("\n".join(notes + lines))
    # 本当に打てば by で止まる試し打ちは、先を見立てても 2 を返す（--land --dry-run と同じく、本当に打った時の終了の値を返す）
    return 2 if said else rc


@contextlib.contextmanager
def _due_lock(inbox: InboxDir | None) -> Iterator[bool]:
    """その会社の --due の錠を、待たずに取る。取れたら True、ほかが持っていれば False を渡す。受信箱が無ければ True（数えるログも
    無い）。錠は受信箱の下の due.lock に掛け、持つ処理が落ちれば OS が外す。"""
    if not inbox:
        yield True
        return
    with filex.lock(os.path.join(inbox, DUE_LOCK), wait=False) as got:
        yield got


def _fold_company(fold: Fold, company: Company) -> list[str]:
    """終わりの印を打てずに止まった部署を、引数なしの dispatch を待たずに拾う（2026-11-28 に my_notes の部署が、ディスクが満杯の
    間に --done を打てずに 1 時間半残った。my_notes のタスク 7eb034 の足し deae42）。片付けの行を返す。"""
    try:
        return [f"{company['name']}: {x}" for x in fold(company["root"])]
    except Exception as e:  # 片付けを読めなくても、周期の起動とリマインダーの報告は止めない
        return [f"注記: {company['name']} の、終わりの印の無い部署を片付けるかを読めなかった（{e}）"]


def _due_company(inbox: InboxDir | None, company: Company, now: float, found: roster.Survey, asks: autoask.AutoAsk) -> tuple[list[str], int]:
    """会社 1 つの、周期の来た受け持ちを起動し、見る時の来たリマインダーを担当者に知らせる（docs/ledger.md の「リマインダー」。呼ぶ側の
    錠の中なので 2 度は知らせない）。(報告の行, 起動できないか知らせられない物が在れば 1・無ければ 0)。"""
    records = deliver.records(inbox) if inbox else []
    lines: list[str] = []
    failed = False
    for skill in company["skills"]:
        st = skill.get("start")
        if st and start.due(st, start.last_started(records, skill["name"]), now):
            rc, out = fire(company, skill, f"周期（{st['every']} ごと）", found, asks)
            lines += out
            failed = failed or rc == 1
    if inbox:
        try:
            common_dir, dry_run, reach = asks.ports.git.common_dir, asks.args.dry_run, reminds.asker(company, found, asks)
            lines += reminds.notify(inbox, common_dir, now, dry_run, reach)
            lines += reminds.notify_late(inbox, company["name"], common_dir, now, dry_run, reach)
        except (OSError, ValueError) as e:
            lines.append(f"注記: {company['name']} のリマインダーか返事の期限を知らせられなかった（{e}）")
            failed = True
    return lines, int(failed)


def _mend_company(inbox: InboxDir | None, company: Company, asks: autoask.AutoAsk) -> list[str]:
    """途中で処理が落ちて食い違ったまま残った写しを、ログに合わせる（docs/ledger.md の「正本を先に書き、写しは作り直す」）: 部署を立てる途中で落ちたタスクに
    結末の行を書き（startrows.recover）、部署の受けているタスクの属性を作り直す（taskmarks）。会話の動いていない部署は待ち受けが居ないので、ここで直す。
    試し打ち（--dry-run）では何もしない。書いた物の行を返す。"""
    if not inbox or asks.args.dry_run:
        return []
    steps = [functools.partial(startrows.recover, inbox, asks.ports)]
    steps += [functools.partial(_mend_dept, d, taskmarks.Receiver(d["path"], company["root"], inbox, asks.ports.git)) for d in company["departments"]]
    lines = list[str]()
    for step in steps:
        try:
            lines += step()
        except Exception as e:  # 1 つが直せなくても、残りの部署の直しと、周期の起動とリマインダーの報告は止めない（次の --due がまた直す）
            lines.append(f"注記: ログと食い違う写しを直せなかった（{type(e).__name__}: {e}）")
    return [f"{company['name']}: {x}" for x in lines]


def _mend_dept(d: Department, here: taskmarks.Receiver) -> list[str]:
    """部署 d の、受けているタスクの属性をログから作り直す。書いた物の行（合っていれば空）。"""
    with here.lock():
        marks = here.rebuild()
    return [f"{d['attrs'].name or d['path']} の属性をログに合わせた（{taskmarks.told(marks)}）"] if marks else []


def due_all(a: argparse.Namespace, ports: Ports, task: TaskWay, fold: Fold | None = None) -> int:
    """--due。周期の来た受け持ちを全部起動する。終了の値（0 起動できなかった物が無い・1 1 つでも起動できなかった）。
    fold（会社の代表の clone を受けて報告の行を返す関数。catchup_fold.fold_company）が在れば、同じ錠の中で、結果報告して main に入ったのに
    終わりの印（--done）の無い畳む部署を、引数なしの dispatch と同じ決まりで片付ける（片付けの行は報告の最後に足すだけで、終了の値を変えない）。"""
    try:
        found = roster.survey(a.config, ports)
    except term.Error as e:
        print(f"止めた: {term.NAME} を読めない（{e}）")
        return 1
    lines, worst, now = list(found.notes), 0, ports.now()
    asks = autoask.AutoAsk(a, ports, task)
    folded: list[str] = []   # 写しの直しと部署の片付けの行（周期の起動とリマインダーの「無い」の報告には数えない）
    for company in found.companies:
        inbox = deliver.inbox_at(company["root"], ports.git)
        # ログを読んでから起動した行を書くまで、ほかの --due に数えさせない（タスクと結果報告が続けて通ると、裏の --due が並んで走る）。
        # ほかの --due が錠を持っていれば、待たずにその会社を飛ばす（持っている方が、周期の来た物を起動する。待つ処理を積まない）
        with _due_lock(inbox) as got:
            if not got:
                lines.append(f"飛ばした: {company['name']} はほかの --due が数えている")
                continue
            out, rc = _due_company(inbox, company, now, found, asks)
            lines += out
            worst = max(worst, rc)
            folded += _mend_company(inbox, company, asks)
            if fold:
                folded += _fold_company(fold, company)
    if len(lines) == len(found.notes):
        lines.append("周期の来た受け持ちも、見る時の来たリマインダーも無い")
    print("\n".join(lines + folded))
    return worst


def config_args(a: argparse.Namespace) -> list[str]:
    """裏で打つ dispatch.py に、打ったコマンドの設定の置き場を継がせる引数の並び。"""
    return ["--config", a.config] if a.config else []


def dispatch_later(ports: Ports, cwd: str, args: Sequence[str], log: str, head: str) -> None:
    """dispatch.py を引数 args で、会話から切り離して裏で打つ。出力は log に、時刻と head の行の後に書き足す。打った会話の印
    （CALLER_ENV）は渡さない。"""
    argv = [sys.executable, DISPATCH_PY, *args]
    env = {k: v for k, v in ports.env.items() if k not in CALLER_ENV}
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(f"--- {timex.utc(ports.now())} {head}\n")
    ports.spawn(argv, cwd, log, env)


def due_later(a: argparse.Namespace, ports: Ports, cwd: str, trigger: str) -> None:
    """入口の --ask か --deliver が通った後に、--due を会話から切り離して裏で打つ（タスクと結果報告が周期を刻む。終わりを待たない）。
    出力は打った場所の会社の受信箱の due.log に書き足す。trigger は出力の頭に書く、打たせた物（タスクか結果報告）。
    裏の --due には打った会話の印（会話の id・窓・effort・裏の処理の置き場）を渡さない。effort を渡すと、effort = "inherit" の受け持ちが
    最後に頼んだ会話の effort で起動する。渡すと --due が打った会話から頼んだことになり、打った部署自身の
    受け持ちを起動するタスクが「宛先はこの会話自身」で止まる（OS の予定から打つ --due と同じく、Claude Code の外から打った形にする）。"""
    try:
        common = ports.git.common_dir(cwd)
        if not common:
            return
        dispatch_later(ports, cwd, ["--due", *config_args(a)], os.path.join(deliver.inbox_of(common), DUE_LOG), f"{trigger}の後")
    except Exception as e:  # タスクと結果報告はもう通った。裏の --due を打てなくても、その終了の値を変えない
        print(f"注記: 周期の来た受け持ちを起動する --due を裏で打てなかった（{e}）。要れば --due を手で打つ")
