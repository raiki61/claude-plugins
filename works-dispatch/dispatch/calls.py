#!/usr/bin/env python3
"""機械窓口の流れ（タスク番号の設計 docs/specs/2026-10-17-reception-design.md の 5 章）。入口の dispatch.py --call と、--land の合図
（会社の形の [[land.after]]）と、部署を立てた後の合図（[[task.after]]）から呼ぶ。ツールの中身（入力の確かめ・回すタスクの字）は nodes/tools.py、ツールの定義を読むのは role ノード。

--call <会社/役> <ツール>（call）: ツールを origin の既定のブランチの中身（一時の worktree。toolplace.place。ツールの paths が在ればそのフォルダだけ。無いツールは同時に走る本数に上限が在り、余りは順番を待つ）のルートで走らせ、入力の JSON を標準入力に渡す。終了の値 0 なら片づいた（答えを出して
0 で終わる）。0 以外なら外れを受信箱のログに残し、その入力を AI へのタスクに変えて回す（orders.ask と同じ宛て方。回す役の always の部署が
在ればその順番待ちに積み、無ければ一度きりの部署を自動で立てる）。回したらタスク番号を出して 3 で終わる。ただし、打った部署が受けている
タスクが、同じツールの同じ入力が片づかずに回ったタスクなら（そのタスクの中での打ち直し）、回さずに失敗を出して 1 で終わる（rerun_of）。
入力の dry_run が true の呼び（空打ち）も、片づかなければ回さずに 1 で終わる（DRY_RUN）。
合図（fire）: --land がメインブランチへ push し終えた後に、[[land.after]] の並びの順に同じ走らせ方で呼ぶ。回したタスクの依頼元は、メインブランチに入れた
部署の依頼元。
部署を立てた後の合図（task_later・after_task）: 部署を新しく立てたら（deptstart._task）、[[task.after]] の並びを --after-task で会話から
切り離して裏で同じ走らせ方で呼ぶ。回したタスクの依頼元は、その会社の窓口（askboss.lent_boss）。
どの道でも依頼元が決まらない（窓口の会話が開いていない・会話の外から --call した）ときは、ツールの役の名前を依頼元にする（orders.ask の tool_boss）。
"""

import collections
import contextlib
import dataclasses
import io
import json
import os
import pathlib
import subprocess
import sys
import time
import typing
import tomllib

import cleankeep
import config
from kit import filex
import gitx
from ports import term
import askboss
import autoask
import orders
import rolelaunch
import roleload
import roster
import health
import starts
import toolplace
import unstick
import deliver_target
import deliver_legacy
import wakequeue
import wakestate
from nodes import deliver, land, role, tools, tree

CALLED = 3   # 片づかず AI に回した --call の終了の値
# ツールの入力のうち、空打ち（知らせる物を出すだけで、覚えず何も打たない）を頼む鍵。この鍵が true の呼びは、片づかなくても AI に回さない
# （ツールは知らせる物が在ると 1 で終わるので、回すと空打ちのたびに部署が立つ）
DRY_RUN = "dry_run"
TASK_AFTER_LOG = "task-after.log"     # 受信箱の下の、部署を立てた後の合図の出力の置き場（打つたびに書き足す。task_later）
TASK_AFTER_LOCK = "task-after.lock"   # 受信箱の下の、部署を立てた後の合図が会社ごとに掛ける錠（after_task）
WORKS_LAND_MEMBERS = "WORKS_LAND_MEMBERS"   # 束の合図でツールに渡す、束の部署の名前の並び（改行で区切る。束の設計 9）
# ツールに渡す環境変数の名（ツールが works-dispatch を打ち返すため。docs/land.md の「外のツールが列に並ぶ」）
WORKS_DISPATCH, WORKS_DISPATCH_PYTHON = "WORKS_DISPATCH", "WORKS_DISPATCH_PYTHON"


@dataclasses.dataclass(frozen=True)
class Company:
    """ツールを持つ会社。root は代表の clone のルート、name は会社の名前、shape は会社の形の役（roleload.load の答え）。どの会社のツールかは、
    走らせる場所・役・回す先の宛先（会社/役）の 3 つを一度に決める。"""
    root: str
    name: str
    shape: dict

    @classmethod
    def read(cls, root, info):
        """代表の clone のルートと、会社の形を読んだ答え info（tree.read_info）から。"""
        return cls(root, tree.company_name(root, info), roleload.load(info["path"], info["text"]))


@dataclasses.dataclass(frozen=True)
class Request:
    """ツールの呼び 1 つ: 役 role のツール tool に、入力 value を渡す。ログの行（call・miss）は、この 3 つで同じ呼びかを見分ける。"""
    role: str
    tool: str
    value: typing.Any

    def fields(self):
        """ログの行に書く鍵。"""
        return {"role": self.role, "tool": self.tool, "input": self.value}

    def __str__(self):
        return f"{self.role}/{self.tool}"


@dataclasses.dataclass(frozen=True)
class Origin:
    """呼びの出どころ。cwd は打った場所（--call だけ。合図は会社のルートから呼ぶので None）。残りは合図だけ: boss は回すタスクの依頼元の属性の
    上書き、env はツールの環境に足す変数、causes は回すタスクのログの親に足すタスク番号の並び（束の合図。fire）。"""
    cwd: str = None
    boss: dict = None
    env: dict = None
    causes: tuple = ()


@dataclasses.dataclass(frozen=True)
class Miss:
    """片づかなかった呼びの結果。tool はツールの定義（会社の形の [[roles.tools]]）、code は終了の値、tail は出力の終わり、ask_id は回すタスクの
    番号（外れの行の ask）。"""
    tool: dict
    code: int
    tail: str
    ask_id: str


def tool_env():
    """ツールに渡す環境。ツールが works-dispatch を打ち返せるよう（--queue-run で --land と同じ列に並ぶなど）、今走っている dispatch.py の
    パスを WORKS_DISPATCH に、それを走らせている Python を WORKS_DISPATCH_PYTHON に入れる。"""
    return {**deliver.child_env(), WORKS_DISPATCH: str(pathlib.Path(__file__).resolve().with_name("dispatch.py")),
            WORKS_DISPATCH_PYTHON: sys.executable}


def run_tool(command, cwd, value, env=None):
    """ツールを cwd で走らせる（シェルの字）。入力の JSON を標準入力に渡す。env はツールの環境に足す変数。
    (終了の値, 標準出力, 標準出力と標準エラー)。"""
    p = subprocess.run(command, shell=True, cwd=cwd, input=json.dumps(value, ensure_ascii=False), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env={**tool_env(), **(env or {})})
    return p.returncode, p.stdout or "", (p.stdout or "") + (p.stderr or "")


def _company_root(target, ports, cwd, config_path):
    """「会社/役」の会社の (代表の clone のルート, 会社の名前, 役) か、止める訳。会社を省けば打った場所の会社。"""
    company, sep, name = target.strip().rpartition("/")
    if not name:
        return None, f"宛先「{target}」に役が無い（「会社/役」か役で渡す）"
    settings = config.folder_of(config_path, os.environ)
    if sep and company:
        try:
            companies = roster.survey(config_path, ports).companies
        except term.Error as e:
            return None, f"{term.NAME} を読めないので会社「{company}」を探せない（{e}）"
        hit = deliver_target.company_pool(companies, company)
        if not hit:
            return None, f"会社「{company}」が {term.NAME} に開いていない"
        try:
            root = deliver_target.one_company(hit, company)["root"]
        except deliver_target.DeliverError as e:
            return None, str(e)
    else:
        common = ports.git.common_dir(cwd)
        if not common:
            return None, f"{cwd} が git でないので会社が決まらない（「会社/役」で渡す）"
        root = gitx.root_of(common)
    info = tree.read_info(root, settings, ports.git)
    return (root, tree.company_name(root, info), name, info), None


def _input(text):
    """--input の字（JSON の字か @ファイル。省けば {}）を読む。(値, 訳か None)。"""
    raw = text or "{}"
    try:
        if raw.startswith("@"):
            raw = pathlib.Path(os.path.expanduser(raw[1:])).read_text(encoding="utf-8")
        return json.loads(raw), None
    except (OSError, ValueError) as e:
        return None, f"入力を JSON として読めない（{e}）"


def _place_failed(inbox, req, ports, error):
    """ツールを走らせる場所を作れなかった (終了の値 1, 出す行の並び)。失敗の行をログに残す。"""
    lines = [f"止めた: ツールを走らせる場所を作れない（{error}）"]
    try:   # ログにも書けないときは行で知らせ、合図の残りのツールを止めない
        deliver.log(inbox, {"kind": "call", "status": "failed", **req.fields(),
                            "why": f"ツールを走らせる場所を作れない（{error}）", "at": ports.now()})
    except OSError as e2:
        lines.append(f"失敗の行をログに書けなかった（{e2}）")
    return 1, lines


def _find(company, req):
    """呼び req のツールの定義。(定義か None, 止める訳か None)。役にそのツールが無い・入力が形に合わないなら止める。"""
    found, why = tools.find(company.shape["roles"], req.role, req.tool)
    if why:
        return None, why
    _, tool = found
    bad = tools.check_input(tool["inputSchema"], req.value)
    return tool, f"ツール {req} の入力が形に合わない: " + "、".join(bad) if bad else None


def invoke(company, req, asks, origin=Origin()):
    """会社 company（Company）のツールを 1 つ、呼び req（Request）で走らせ、片づかなければ asks（autoask.AutoAsk）で回す。
    (終了の値 0・3・1・2, 出す行の並び)。origin（Origin）は呼びの出どころ。"""
    tool, why = _find(company, req)
    if why:
        return 2, [f"止めた: {why}"]
    ports, cwd = asks.ports, origin.cwd or company.root
    inbox = deliver.inbox_of(ports.git.common_dir(company.root))
    try:
        with toolplace.place(company.root, inbox, tool, ports) as (here, note):
            code, out, both = run_tool(tool["command"], here, req.value, origin.env)
    except (gitx.GitError, OSError) as e:
        # 一時の worktree を作れない（残ったパス・index.lock など）。--land の後の合図（fire）も、残りのツールと片付けまで進める。
        # ツールは走っていないので外れ（miss）とは数えず、ほかの部署へも回さない。後から追えるように失敗の行だけログに残す
        return _place_failed(inbox, req, ports, e)
    if code == 0:
        deliver.log(inbox, {"kind": "call", "status": "done", "role": req.role, "tool": req.tool, "at": ports.now()})
        return 0, [x for x in [note, out.rstrip("\n")] if x and x.strip()]
    if isinstance(req.value, dict) and req.value.get(DRY_RUN) is True:
        # 空打ちの外れは回さず、外れとも数えない（ログに残さない。ツールは何も打っていない）
        return 1, [x for x in [note, out.rstrip("\n")] if x and x.strip()] + [
            f"ツール {req} は片づかなかった（終了の値 {code}）が、空打ち（入力の {DRY_RUN} が true）なので AI に回さない"]
    out_tail = tools.tail(both)
    again = rerun_of(inbox, cwd, req, asks) if origin.boss is None else None
    ask_id = None if again else deliver.new_id(ports.now())
    deliver.log(inbox, {"kind": "miss", **req.fields(), "code": code, "tail": out_tail,
                        "at": ports.now(), **({"rerun_of": again} if again else {"ask": ask_id})})
    if again:
        # 片づかずに回ったタスクを受けた部署が、そのタスクの中で同じ入力を打ち直した: 回すと同じタスクがもう 1 つ積まれるので、失敗を打った会話に返す
        return 1, [f"ツール {req} は片づかなかった（終了の値 {code}）。この会話が受けているタスク（タスク番号 {again}）が、"
                   "同じ入力でこのツールが片づかずに回ったタスクなので、もう一度は回さない。ツールの出力の終わり:", out_tail]
    return hand_over(company, req, Miss(tool, code, out_tail, ask_id), asks, dataclasses.replace(origin, cwd=cwd))


def rerun_of(inbox, cwd, req, asks):
    """打った場所 cwd が受けている、まだ結果報告していないタスク（ログの cause と同じ物）が、呼び req が片づかずに回ったタスク
    （外れの行の ask がその番号で、role・tool・input が同じ）なら、その番号。でなければ None。入力は JSON の値で比べる（鍵の順は見ない）。"""
    held = askboss.cause_of(asks.args, cwd, asks.ports)
    if not held:
        return None
    hit = any(r.get("kind") == "miss" and r.get("ask") == held and Request(r.get("role"), r.get("tool"), r.get("input")) == req
              for r in deliver.records(inbox))
    return held if hit else None


def _hand_to(company, req, tool, asks):
    """片づかなかったツールの仕事の宛て方。(--ask の宛先, 立てる部署の名前。立っている部署に積むか、名前を orders.ask が決めるなら None)。
    herdr を読めない・宛先が決まらなければ term.Error か DeliverError。"""
    to, ports = tool["fallback_role"], asks.ports
    found = roster.survey(asks.args.config, ports)
    # 前の役の名前（former_names）を属性に持つ部署にも当たるように、--ask と同じく今の役の名前に引き直して探す
    book = deliver_target.Book(found.companies, company.root, orders.current_role(found.settings, ports.git))
    target = deliver_target.find_target(book, f"{company.name}/{to}")
    if target["department"] is not None or target.get("asked"):
        return f"{company.name}/{to}", None   # until-idle の受け持ちは orders.ask が部署の名前とブランチを決める
    duty = next((s for s in target["company"].get("skills", []) if s.get("name") == to), None)
    if duty and duty.get("role"):
        # 立っていない受け持ちの部署には、--tree の宛て方（--ask 会社/<役> --task <受け持ち>）と同じく、受け持ちの役でその名前の部署を立てる
        return f"{company.name}/{duty['role']}", to
    return f"{company.name}/{to}", tools.auto_name(req.role, tool)


def hand_over(company, req, miss, asks, origin):
    """片づかなかった呼び req の仕事を、回す役へのタスクに変えて --ask に渡す。(終了の値, 出す行)。miss（Miss）は片づかなかった結果。
    origin.causes はタスクの行の causes（ログの親のタスク〔cause〕に並べて結ぶタスク）。"""
    tool, git = miss.tool, asks.ports.git
    caller_inbox = deliver.inbox_of(git.common_dir(origin.cwd) or git.common_dir(company.root))
    brief = deliver.put(caller_inbox, f"{miss.ask_id}-call.md", tools.miss_text(req.role, tool, req.value, miss.code, miss.tail))
    said_miss = f"ツール {req} は片づかなかった（終了の値 {miss.code}）"
    try:
        ask, dept = _hand_to(company, req, tool, asks)
    except (term.Error, deliver_target.DeliverError) as e:
        return 1, [f"{said_miss}が、{tool['fallback_role']} に回せなかった（{e}）"]
    fields = {"brief": brief, "dry_run": False, "task": dept, "branch": tools.auto_branch(tool, miss.ask_id) if dept else None,
              "ask_id": miss.ask_id, "from_boss": origin.boss, "tool_boss": req.role, "causes": list(origin.causes), "self_queue": True,
              "title": tools.miss_title(req.role, req.tool)}
    head = f"{said_miss}。{tool['fallback_role']} に回した"
    # --ask の出す行（止めた訳・積んだ先）は、この行の下に並べて返す。そのまま書かせると、--land の合図では合図の行より前の、
    # 離れた所に出て、「タスクが通らなかった」の訳が読めなかった（タスク番号 20261031-122658-baff87。タスク c02eef）
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            rc, ns = asks.send(origin.cwd, ask, **fields)
    except BaseException:
        sys.stdout.write(said.getvalue())   # 誤りで抜けても、そこまでに書いた物を捨てない
        raise
    told = [x for x in said.getvalue().splitlines() if x.strip()]
    if rc != 0:
        return 1, [f"{head}が、タスクが通らなかった（終了の値 {rc}）。--ask の出力:"] + [f"  {x}" for x in told]
    return CALLED, [f"{head}: タスク番号 {miss.ask_id}" + (f"（部署 {ns.task} を立てた）" if dept else "")] + [f"  {x}" for x in told]


def call(a, ports, cwd, task):
    """--call。終了の値（0 片づいた・3 AI に回した・1 回せなかったか、打ち直しか空打ちなので回さなかった・2 使い方の誤り）。"""
    target, tool_name = a.call
    got, why = _company_root(target, ports, cwd, a.config)
    if why:
        print(f"止めた: {why}")
        return 2
    root, _, role_name, info = got
    value, why = _input(a.input)
    if why:
        print(f"止めた: {why}")
        return 2
    company = Company.read(root, info)
    role_name = role.current(company.shape, role_name)   # 前の名前（former_names）で呼んでも今の役のツールを引く
    notes = [f"注記: {p}" for p in info.get("problems", []) + company.shape["problems"]]
    if a.dry_run:
        found, why = tools.find(company.shape["roles"], role_name, tool_name)
        if why:
            print("\n".join(notes + [f"止めた: {why}"]))
            return 2
        _, tool = found
        bad = tools.check_input(tool["inputSchema"], value)
        print("\n".join(notes + [f"呼ぶツール: {company.name}/{role_name} の {tool_name}（{tools.label(tool)}）",
                                 f"- 走らせる: {tool['command']}（origin の既定のブランチの中身を一時の worktree に出し、そのルートで。"
                                 f"入力 {json.dumps(value, ensure_ascii=False)}）",
                                 f"- 片づかなければ回す役: {tool['fallback_role']}"]
                         + [f"- 入力が形に合わない: {'、'.join(bad)}"] * bool(bad)))
        return 0
    rc, lines = invoke(company, Request(role_name, tool_name, value), autoask.AutoAsk(a, ports, task), Origin(cwd=cwd))
    print("\n".join(notes + lines))
    return rc


def _tool_rows(shape, skills, records):
    """会社の形 shape の役のツールの行（--tree に出す）。外れの回数は受信箱のログ records の kind miss の行で数える。"""
    misses = collections.Counter((r.get("role"), r.get("tool")) for r in records if r.get("kind") == "miss")
    return [{"role": r["name"], "name": t["name"], "title": t["title"], "fallback_role": t["fallback_role"],
             "machine": r["machine"], "misses": misses[(r["name"], t["name"])],
             "account": _fallback_account(shape, skills, t["fallback_role"])}
            for r in shape["roles"].values() for t in r["tools"]]


def _annotate_dept(d, inbox, here, now):
    """部署の行 d に、順番待ちと今の形を足す（annotate）。here は部署の git ディレクトリ（受信箱が無ければ None）。"""
    attrs = d.get("attrs") or {}
    d["queue"] = len(wakequeue.queued(inbox, here)) if here else 0
    d["queue_dir"] = wakequeue.queue_dir(inbox, here) if here else None
    d["dept_state"] = unstick.dept_state(d, {**unstick.stuck_facts(wakequeue.Spot.of(inbox, here), d), "talk_away": d.get("talk_away"), "queue": d["queue"]})
    d["no_talk_id"] = bool(attrs.get("role")) and not d.get("head_office") and not attrs.get("session")
    d["long_wait"] = wakestate.long_wait(inbox, here, attrs, now) if here else None
    d["finish_stuck"] = wakestate.finish_stuck(inbox, here, attrs, now) if here else None


def annotate(companies, settings, g):
    """--tree にタスク番号を足す: 会社ごとにツール（役・名前・title・外れの回数）を tools に、部署ごとに順番待ちの件数と置き場を queue・
    queue_dir に、部署の今の形（順番待ちが止まっているか・窓に会話が居ないか・受けたタスクを結果報告していないか。unstick.dept_state の
    (種類, 値)。窓に会話が居ないかは、先に置いた talk_away を見る）を dept_state に、部署の属性に会話の id（company.session）が無いかを
    no_talk_id に、裏の処理を残したターンの終わりから同じタスクのまま
    長く動いていないか（wakestate.long_wait）を long_wait に、終わりの印（--done）を持ったまま畳まれずに残っているか（wakestate.finish_stuck）を
    finish_stuck に。
    会社ごとの壊れの注記（裏の処理の失敗・誰も受けないタスク・ログの大きさ・周期の遅れ・一時の置き場の控え。health.py）を health に。
    会社の形の役を読んで外した物（roleload.load の problems）を problems に足す。"""
    for c in companies:
        common = g.common_dir(c["root"])
        inbox = deliver.inbox_of(common) if common else None
        info = tree.read_info(c["root"], settings, g)
        shape = roleload.load(info["path"], info["text"])
        # 会社の形の役で外した物（回す先の無いツールなど）も注記に出す。外しただけでは --land の合図が黙って呼ばれなくなるため
        c["problems"] = c.get("problems", []) + [p for p in shape["problems"] if p not in c.get("problems", [])]
        records = deliver.records(inbox) if inbox else []
        c["tools"] = _tool_rows(shape, c.get("skills", []), records)
        tree.contacts(c, shape)   # 受ける仕事ごとの宛て方と窓口
        c["inbox"] = inbox
        now = time.time()
        c["health"] = (health.inbox_notes(inbox, now) + health.due(c["skills"], records, now)
                       + (health.kept_tmp(os.path.join(common, *cleankeep.KEPT_TMP), now) if common else []))
        for d in c["departments"]:
            _annotate_dept(d, inbox, g.git_dir(d["path"]) if inbox else None, now)
    asks_of(companies)
    return companies


def _fallback_account(shape, skills, to):
    """片づかなかった仕事を回す先 to（役か受け持ちの名前）の部署を立てるときに、先に使うアカウント（rolelaunch.launch_account）。hand_over と
    同じく、to が役を持つ受け持ちの名前ならその受け持ちとその役、ほかは役で引く（役の無い受け持ちへは hand_over が役 to で
    ツールの名前の部署を立てるので、受け持ちの値は効かない）。--tree のツールの行に出す。"""
    duty = next((s for s in skills if s.get("name") == to and s.get("role")), None)
    the_role = shape["roles"].get(role.current(shape, duty["role"] if duty and duty.get("role") else to))
    return rolelaunch.launch_account(the_role, duty)[0]


def _held_asks(companies):
    """部署が受けていて、まだ結果報告していないタスク番号の集まり。"""
    attrs = [d.get("attrs") or {} for c in companies for d in c["departments"]]
    return {x["ask"] for x in attrs if x.get("ask") and x.get("delivered") != x["ask"]}


def _receiver(companies, to):
    """タスクの宛先 to の (会社。無ければ None, 宛先の部署がもう無い〔畳まれた・消えた〕か)。同じ名前の会社（同じリポジトリの別の clone）が
    並ぶので、宛先の部署の場所を持つ会社を先に、無ければ名前の合う最初の会社。"""
    named = [c for c in companies if c["name"] == to.get("company")]
    here = os.path.realpath(to["path"]) if to.get("path") else None
    c = next((c for c in named if here and any(os.path.realpath(d["path"]) == here for d in c["departments"])), None)
    return c or (named[0] if named else None), c is None and bool(here)


def _ask_state(company, ask_id, gone):
    """まだ閉じていないタスク 1 件の、宛先の会社での状態の字。"""
    item = wakequeue.find(company["inbox"], ask_id) if company.get("inbox") else None
    if not item:
        return "宛先の部署が無い（畳まれたか消えた。閉じる記録が無い）" if gone else "渡った"
    line = [q.get("id") for q in wakequeue.listed(os.path.dirname(item["path"]))]
    return f"順番待ち {line.index(ask_id) + 1} 件目" if ask_id in line else "順番待ち"


def asks_of(companies):
    """会社ごとに、まだ閉じていないタスク（deliver.open_asks。依頼元と宛先の会社のログを足し合わせて見るので、会社をまたぐタスクも
    出る）を、宛先の会社の asks に足す。1 件は {id, at, from, to, state, title}。state は「順番待ち n 件目」か「渡った」か、宛先の
    部署がもう無いときはそう書く（結果報告も中止も無いまま部署が畳まれたタスク。窓口が見て、要れば頼み直す）。"""
    inboxes = list(dict.fromkeys(c["inbox"] for c in companies if c.get("inbox")))
    records = sorted((r for x in inboxes for r in deliver.records(x)), key=lambda r: r.get("at") or 0)
    for c in companies:
        c["asks"] = []
    for r in deliver.open_asks(records, _held_asks(companies)):
        to = r.get("to") or {}
        c, gone = _receiver(companies, to)
        if c is not None:
            c["asks"].append({"id": r["id"], "at": r.get("at"), "from": (r.get("from") or {}).get("name"), "to": to.get("name"),
                              "state": _ask_state(c, r["id"], gone), "title": r.get("title") or deliver_legacy.ask_title(r.get("file"))})


def fire(after, root, asks, attrs, members=()):
    """--land の合図: メインブランチに入れた後に [[land.after]] のツールを順に呼ぶ。出す行の並び（終了の値は --land に響かせない）。
    root は代表の clone のルート、asks（autoask.AutoAsk）は片づかない仕事を回す口。attrs はメインブランチに入れた部署の属性で、その依頼元を
    回すタスクの依頼元に、そのタスク（ask）を回すタスクの親（ログの cause）にする。
    members は束（束の設計 9）で一緒に入れた部署の属性の並び。ツールに部署の名前の並び（$WORKS_LAND_MEMBERS。改行で区切る）を渡し、
    どの部署の変更が原因か分からないので、乗った部署の受けているタスクも回すタスクの親に並べる（タスクの行の causes）。"""
    if not after:
        return []
    company = Company.read(root, tree.read_info(root, config.folder_of(asks.args.config, os.environ), asks.ports.git))
    boss = {k: attrs.get(k) for k in ("ask", "boss", "boss-account", "boss-session", "boss-pane", "boss-inbox")}
    env = {WORKS_LAND_MEMBERS: "\n".join(m.get("name") or "" for m in [attrs, *members])} if members else None
    causes = tuple(m["ask"] for m in members if m.get("ask") and m.get("delivered") != m["ask"] and m["ask"] != attrs.get("ask"))
    return _signal(after, "メインブランチに入れた後", company, asks, Origin(boss=boss, env=env, causes=causes))


def _signal(after, when, company, asks, origin):
    """合図の並び after のツールを順に呼んだ出す行の並び。when は行の頭に書く、いつの合図か。"""
    lines = []
    for x in after:
        rc, out = invoke(company, Request(role.current(company.shape, x["role"]), x["tool"], x.get("input") or {}), asks, origin)
        # 1 は、ツールが片づけず（知らせる物が在る、など。ツールの正しい終わり方）AI に回そうとして回せなかったか、空打ちなので回さなかったか、
        # ツールを走らせる場所を作れなかった。どれも訳は下の行に在る。前は 1 も「呼べなかった」と出し、ツールが壊れたように読めた（タスク c02eef）
        state = {0: "片づいた", CALLED: "AI に回した", 2: "呼べなかった"}.get(rc, "AI に回さなかったか回せなかった（訳は下の行）")
        lines.append(f"合図（{when}）: {x['role']}/{x['tool']} {state}")
        lines += [f"  {line}" for item in out for line in item.splitlines()]
    return lines


def task_rules(info):
    """会社の形の [[task.after]]（部署を立てた後に呼ぶツールの並び。形は [[land.after]] と同じ）。(並び, 注記の並び)。
    info は tree.read_info の答え。形の違う項目は注記に書いて外す。"""
    try:
        raw = tomllib.loads(info["text"]).get("task") if info.get("text") else None
    except tomllib.TOMLDecodeError:
        return [], []   # 読めない会社の形は tree.read_info が problems に書いている
    if raw is None:
        return [], []
    if not isinstance(raw, dict):
        return [], [f"{info.get('path')}: task が表で無い"]
    problems = []
    return land._after(raw.get("after", []), info.get("path"), problems, "task.after"), problems


def task_later(a, ports, source, place):
    """部署を新しく立てた後に、会社の形の [[task.after]] を、--after-task <部署の場所> で会話から切り離して裏で呼ぶ（終わりを待たない。
    ツールが --land まで打つと何分もかかるので、部署を立てる --task・--ask を待たせない。starts.due_later と同じ形）。出力は会社の受信箱の
    task-after.log に書き足す。打てなければ注記の 1 行、打てたら None を返す。"""
    try:
        common = ports.git.common_dir(source)
        starts.dispatch_later(ports, source, ["--after-task", place, *starts.config_args(a)], os.path.join(deliver.inbox_of(common), TASK_AFTER_LOG),
                              f"部署 {os.path.basename(place)} を立てた後")
    except Exception as e:  # 部署はもう立った。合図を打てなくても、--task の終了の値を変えない
        return f"注記: 部署を立てた後の合図（[[task.after]]）を裏で打てなかった（{e}）。要れば dispatch.py --after-task {place} を手で打つ"
    return None


def after_task(a, ports, task):
    """--after-task <部署の場所>: その部署の会社の [[task.after]] のツールを順に呼ぶ。終了の値（0 呼んだか呼ぶ物が無い・2 場所が違う）。
    回したタスクの依頼元はその会社の窓口（依頼元を空で渡し、askboss.lent_boss が窓口に決める。立った部署の依頼元は、この合図を頼んでいない）。
    同じ会社の合図が裏で並んだら、待たずに後の方を飛ばす（先の方が同じツールを呼んでいる）。"""
    place = os.path.abspath(a.after_task)
    common = ports.git.common_dir(place)
    if not common:
        print(f"止めた: {place} は git の作業場で無い")
        return 2
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(a.config, os.environ), ports.git)
    after, notes = task_rules(info)
    lines = [f"注記: {n}" for n in notes]
    if not after:
        print("\n".join(lines + ["呼ぶ物は無い（会社の形に [[task.after]] が無い）"]))
        return 0
    inbox = deliver.inbox_of(common)
    os.makedirs(inbox, exist_ok=True)
    with filex.lock(os.path.join(inbox, TASK_AFTER_LOCK), wait=False) as got:
        if not got:
            print("\n".join(lines + ["飛ばした: 同じ会社の、部署を立てた後のほかの合図が呼んでいる"]))
            return 0
        company = Company.read(root, info)
        name = (ports.attrs(place) or {}).get("name") or os.path.basename(place)
        lines += _signal(after, f"部署 {name} を立てた後", company, autoask.AutoAsk(a, ports, task), Origin(boss={"boss": None}))
    print("\n".join(lines))
    return 0
