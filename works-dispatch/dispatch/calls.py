#!/usr/bin/env python3
"""機械窓口の流れ（タスク番号の設計 docs/specs/2026-10-17-reception-design.md の 5 章）。入口の dispatch.py --call と、
メインブランチに入れた後の合図（aftercalls.py）から呼ぶ。ツールの中身（入力の確かめ・回すタスクの字）は nodes/tools.py、ツールの定義を読むのは role ノード。

--call <会社/役> <ツール>（call）: ツールを origin の既定のブランチの中身（一時の worktree。toolplace.place。ツールの paths が在ればそのフォルダだけ。無いツールは同時に走る本数に上限が在り、余りは順番を待つ）のルートで走らせ、入力の JSON を標準入力に渡す。終了の値 0 なら片づいた（答えを出して
0 で終わる）。0 以外なら外れを受信箱のログに残し、その入力を AI へのタスクに変えて回す（askflow.ask と同じ宛て方。回す役の always の部署が
在ればその順番待ちに積み、無ければ一度きりの部署を自動で立てる）。回したらタスク番号を出して 3 で終わる。ただし、打った部署が受けている
タスクが、同じツールの同じ入力が片づかずに回ったタスクなら（そのタスクの中での打ち直し）、回さずに失敗を出して 1 で終わる（rerun_of）。
入力の dry_run が true の呼び（空打ち）も、片づかなければ回さずに 1 で終わる（DRY_RUN）。
メインブランチに入れた後の合図（[[land.after]]）は aftercalls.py が、同じ走らせ方（invoke）で呼ぶ。
どの道でも依頼元が決まらない（窓口の会話が開いていない・会話の外から --call した）ときは、ツールの役の名前を依頼元にする（askflow.ask の tool_boss）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import pathlib
import subprocess
import sys
import typing

from kit.outcome import Refused
import config
import gitx
from ports import term
import askboss
import autoask
import roleload
import roster
import shaperole
import toolplace
import deliver_target
from nodes import deliver, role, tools, tree

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from taskcore.logs import InboxDir
    import argparse
    from asktypes import StartDept
    from collections.abc import Mapping
    from companytypes import Info, Shape, Tool
    from taskcore.viewtypes import LogRow
    from wiring import Ports

CALLED = 3   # 片づかず AI に回した --call の終了の値
# ツールの入力のうち、空打ち（知らせる物を出すだけで、覚えず何も打たない）を頼む鍵。この鍵が true の呼びは、片づかなくても AI に回さない
# （ツールは知らせる物が在ると 1 で終わるので、回すと空打ちのたびに部署が立つ）
DRY_RUN = "dry_run"
# ツールに渡す環境変数の名（ツールが works-dispatch を打ち返すため。docs/land.md の「外のツールが列に並ぶ」）
WORKS_DISPATCH, WORKS_DISPATCH_PYTHON = "WORKS_DISPATCH", "WORKS_DISPATCH_PYTHON"


@dataclasses.dataclass(frozen=True)
class Company:
    """ツールを持つ会社。root は代表の clone のルート、name は会社の名前、shape は会社の形の役（roleload.load の答え）。どの会社のツールかは、
    走らせる場所・役・回す先の宛先（会社/役）の 3 つを一度に決める。"""
    root: str
    name: str
    shape: Shape

    @classmethod
    def read(cls, root: str, info: Info) -> Company:
        """代表の clone のルートと、会社の形を読んだ答え info（tree.read_info）から。"""
        return cls(root, tree.company_name(root, info), roleload.load(info["path"], info["text"]))


@dataclasses.dataclass(frozen=True)
class Request:
    """ツールの呼び 1 つ: 役 role のツール tool に、入力 value を渡す。ログの行（call・miss）は、この 3 つで同じ呼びかを見分ける。"""
    role: str
    tool: str
    value: typing.Any

    def fields(self) -> LogRow:
        """ログの行に書く鍵。"""
        return {"role": self.role, "tool": self.tool, "input": self.value}

    def __str__(self) -> str:
        return f"{self.role}/{self.tool}"


@dataclasses.dataclass(frozen=True)
class Origin:
    """呼びの出どころ。cwd は打った場所（--call だけ。合図は会社のルートから呼ぶので None）。残りは合図だけ: boss は回すタスクの依頼元の属性の
    上書き、env はツールの環境に足す変数、causes は回すタスクのログの親に足すタスク番号の並び（束の合図。fire）。"""
    cwd: str | None = None
    boss: Mapping[str, str | None] | None = None
    env: Mapping[str, str] | None = None
    causes: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class Miss:
    """片づかなかった呼びの結果。tool はツールの定義（会社の形の [[roles.tools]]）、code は終了の値、tail は出力の終わり、ask_id は回すタスクの
    番号（外れの行の ask）。"""
    tool: Tool
    code: int
    tail: str
    ask_id: AskId


def tool_env() -> dict[str, str]:
    """ツールに渡す環境。ツールが works-dispatch を打ち返せるよう（--queue-run で --land と同じ列に並ぶなど）、今走っている dispatch.py の
    パスを WORKS_DISPATCH に、それを走らせている Python を WORKS_DISPATCH_PYTHON に入れる。"""
    return {**deliver.child_env(), WORKS_DISPATCH: str(pathlib.Path(__file__).resolve().with_name("dispatch.py")),
            WORKS_DISPATCH_PYTHON: sys.executable}


def run_tool(command: str, cwd: str, value: object, env: Mapping[str, str] | None = None) -> tuple[int, str, str]:
    """ツールを cwd で走らせる（シェルの字）。入力の JSON を標準入力に渡す。env はツールの環境に足す変数。
    (終了の値, 標準出力, 標準出力と標準エラー)。"""
    p = subprocess.run(command, shell=True, cwd=cwd, input=json.dumps(value, ensure_ascii=False), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env={**tool_env(), **(env or {})})
    return p.returncode, p.stdout or "", (p.stdout or "") + (p.stderr or "")


def _company_root(target: str, ports: Ports, cwd: str, config_path: str | None) -> tuple[str, str, str, Info] | Refused:
    """「会社/役」の会社の (代表の clone のルート, 会社の名前, 役) か、止める訳。会社を省けば打った場所の会社。"""
    company, sep, name = target.strip().rpartition("/")
    if not name:
        return Refused(f"宛先「{target}」に役が無い（「会社/役」か役で渡す）")
    settings = config.folder_of(config_path, os.environ)
    if sep and company:
        try:
            companies = roster.survey(config_path, ports).companies
        except term.Error as e:
            return Refused(f"{term.NAME} を読めないので会社「{company}」を探せない（{e}）")
        hit = deliver_target.company_pool(companies, company)
        if not hit:
            return Refused(f"会社「{company}」が {term.NAME} に開いていない")
        try:
            root = deliver_target.one_company(hit, company)["root"]
        except deliver_target.DeliverError as e:
            return Refused(str(e))
    else:
        common = ports.git.common_dir(cwd)
        if not common:
            return Refused(f"{cwd} が git でないので会社が決まらない（「会社/役」で渡す）")
        root = gitx.root_of(common)
    info = tree.read_info(root, settings, ports.git)
    return root, tree.company_name(root, info), name, info


def _input(text: str | None) -> object | Refused:
    """--input の字（JSON の字か @ファイル。省けば {}）を読む。読めなければ訳。"""
    raw = text or "{}"
    try:
        if raw.startswith("@"):
            raw = pathlib.Path(os.path.expanduser(raw[1:])).read_text(encoding="utf-8")
        value: object = json.loads(raw)
        return value
    except (OSError, ValueError) as e:
        return Refused(f"入力を JSON として読めない（{e}）")


def _unlogged(inbox: InboxDir, row: LogRow) -> list[str]:
    """呼びの結果の行 row をログに足す。書けなければ（ディスクの空きが無いなど）、それを打った会話に知らせる行の並び。書ければ空。ここで
    誤りを投げると、走り終えたツールの出力が会話に出ず、合図（fire）の残りのツールも止まる。"""
    try:
        deliver.log(inbox, row)
    except OSError as e:
        return [f"この呼びの結果の行を受信箱のログに書けなかった（{e}）"]
    return []


def _place_failed(inbox: InboxDir, req: Request, ports: Ports, error: Exception) -> tuple[int, list[str]]:
    """ツールを走らせる場所を作れなかった (終了の値 1, 出す行の並び)。失敗の行をログに残す。"""
    why = f"ツールを走らせる場所を作れない（{error}）"
    return 1, [f"止めた: {why}", *_unlogged(inbox, {"kind": "call", "status": "failed", **req.fields(), "why": why, "at": ports.now()})]


def _find(company: Company, req: Request) -> Tool | Refused:
    """呼び req のツールの定義。役にそのツールが無い・入力が形に合わないなら、止める訳。"""
    tool = tools.find(company.shape["roles"], req.role, req.tool)
    if isinstance(tool, Refused):
        return tool
    bad = tools.check_input(tool["inputSchema"], req.value)
    return Refused(f"ツール {req} の入力が形に合わない: " + "、".join(bad)) if bad else tool


def invoke(company: Company, req: Request, asks: autoask.AutoAsk, origin: Origin = Origin()) -> tuple[int, list[str]]:
    """会社 company（Company）のツールを 1 つ、呼び req（Request）で走らせ、片づかなければ asks（autoask.AutoAsk）で回す。
    (終了の値 0・3・1・2, 出す行の並び)。origin（Origin）は呼びの出どころ。"""
    tool = _find(company, req)
    if isinstance(tool, Refused):
        return 2, [f"止めた: {tool.why}"]
    ports, cwd = asks.ports, origin.cwd or company.root
    common = ports.git.common_dir(company.root)
    assert common is not None   # 代表の clone なので git の場所
    inbox = deliver.inbox_of(common)
    try:
        with toolplace.place(company.root, inbox, tool, ports) as (here, note):
            code, out, both = run_tool(tool["command"], here, req.value, origin.env)
    except (gitx.GitError, OSError) as e:
        # 一時の worktree を作れない（残ったパス・index.lock など）。--land の後の合図（fire）も、残りのツールと片付けまで進める。
        # ツールは走っていないので外れ（miss）とは数えず、ほかの部署へも回さない。後から追えるように失敗の行だけログに残す
        return _place_failed(inbox, req, ports, e)
    if code == 0:
        lost = _unlogged(inbox, {"kind": "call", "status": "done", "role": req.role, "tool": req.tool, "at": ports.now()})
        return 0, [x for x in [note, out.rstrip("\n"), *lost] if x and x.strip()]
    if isinstance(req.value, dict) and req.value.get(DRY_RUN) is True:
        # 空打ちの外れは回さず、外れとも数えない（ログに残さない。ツールは何も打っていない）
        return 1, [x for x in [note, out.rstrip("\n")] if x and x.strip()] + [
            f"ツール {req} は片づかなかった（終了の値 {code}）が、空打ち（入力の {DRY_RUN} が true）なので AI に回さない"]
    out_tail = tools.tail(both)
    again = rerun_of(inbox, cwd, req, asks) if origin.boss is None else None
    ask_id = deliver.new_id(ports.now())
    tied: LogRow = {"rerun_of": again} if again else {"ask": ask_id}
    lost = _unlogged(inbox, {"kind": "miss", **req.fields(), "code": code, "tail": out_tail, "at": ports.now(), **tied})
    if lost:   # 外れの行が無いと、回したタスクの中の打ち直し（rerun_of）を見分けられず、回すタスクの行も書けない
        return 1, [f"ツール {req} は片づかなかった（終了の値 {code}）。ログに書けないので、AI に回していない", *lost, "ツールの出力の終わり:", out_tail]
    if again:
        # 片づかずに回ったタスクを受けた部署が、そのタスクの中で同じ入力を打ち直した: 回すと同じタスクがもう 1 つ積まれるので、失敗を打った会話に返す
        return 1, [f"ツール {req} は片づかなかった（終了の値 {code}）。この会話が受けているタスク（タスク番号 {again}）が、"
                   "同じ入力でこのツールが片づかずに回ったタスクなので、もう一度は回さない。ツールの出力の終わり:", out_tail]
    return hand_over(company, req, Miss(tool, code, out_tail, ask_id), asks, dataclasses.replace(origin, cwd=cwd))


def rerun_of(inbox: InboxDir, cwd: str, req: Request, asks: autoask.AutoAsk) -> AskId | None:
    """打った場所 cwd が受けている、まだ結果報告していないタスク（ログの cause と同じ物）が、呼び req が片づかずに回ったタスク
    （外れの行の ask がその番号で、role・tool・input が同じ）なら、その番号。でなければ None。入力は JSON の値で比べる（鍵の順は見ない）。"""
    held = askboss.cause_of(asks.args, cwd, asks.ports)
    if not held:
        return None
    hit = any(r.get("kind") == "miss" and r.get("ask") == held and (r.get("role"), r.get("tool"), r.get("input")) == (req.role, req.tool, req.value)
              for r in deliver.records(inbox))
    return held if hit else None


def _hand_to(company: Company, req: Request, tool: Tool, asks: autoask.AutoAsk) -> tuple[str, str | None]:
    """片づかなかったツールの仕事の宛て方。(--ask の宛先, 立てる部署の名前。立っている部署に積むか、名前を askflow.ask が決めるなら None)。
    herdr を読めない・宛先が決まらなければ term.Error か DeliverError。"""
    to, ports = tool["fallback_role"], asks.ports
    found = roster.survey(asks.args.config, ports)
    # 前の役の名前（former_names）を属性に持つ部署にも当たるように、--ask と同じく今の役の名前に引き直して探す
    book = deliver_target.Book(found.companies, company.root, shaperole.current_role(found.settings, ports.git))
    target = deliver_target.find_target(book, f"{company.name}/{to}")
    if target["department"] is not None or target.get("asked"):
        return f"{company.name}/{to}", None   # until-idle の受け持ちは askflow.ask が部署の名前とブランチを決める
    duty = next((s for s in target["company"].get("skills", []) if s.get("name") == to), None)
    if duty and duty.get("role"):
        # 立っていない受け持ちの部署には、--tree の宛て方（--ask 会社/<役> --task <受け持ち>）と同じく、受け持ちの役でその名前の部署を立てる
        return f"{company.name}/{duty['role']}", to
    return f"{company.name}/{to}", tools.auto_name(req.role, tool)


def hand_over(company: Company, req: Request, miss: Miss, asks: autoask.AutoAsk, origin: Origin) -> tuple[int, list[str]]:
    """片づかなかった呼び req の仕事を、回す役へのタスクに変えて --ask に渡す。(終了の値, 出す行)。miss（Miss）は片づかなかった結果。
    origin.causes はタスクの行の causes（ログの親のタスク〔cause〕に並べて結ぶタスク）。"""
    tool, git = miss.tool, asks.ports.git
    assert origin.cwd is not None   # invoke が打った場所か会社のルートを入れて渡す
    common = git.common_dir(origin.cwd) or git.common_dir(company.root)
    assert common is not None   # 代表の clone なので git の場所
    caller_inbox = deliver.inbox_of(common)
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
            asked, ns = asks.send(origin.cwd, ask, **fields)
    except BaseException:
        sys.stdout.write(said.getvalue())   # 誤りで抜けても、そこまでに書いた物を捨てない
        raise
    told = [x for x in said.getvalue().splitlines() if x.strip()]
    if asked.id is None:
        return 1, [f"{head}が、タスクが通らなかった（終了の値 {asked.code}）。--ask の出力:"] + [f"  {x}" for x in told]
    return CALLED, [f"{head}: タスク番号 {miss.ask_id}" + (f"（部署 {ns.task} を立てた）" if dept else "")] + [f"  {x}" for x in told]


def call(a: argparse.Namespace, ports: Ports, cwd: str, task: StartDept) -> int:
    """--call。終了の値（0 片づいた・3 AI に回した・1 回せなかったか、打ち直しか空打ちなので回さなかった・2 使い方の誤り）。"""
    target, tool_name = a.call
    got = _company_root(target, ports, cwd, a.config)
    if isinstance(got, Refused):
        print(f"止めた: {got.why}")
        return 2
    root, _, role_name, info = got
    value = _input(a.input)
    if isinstance(value, Refused):
        print(f"止めた: {value.why}")
        return 2
    company = Company.read(root, info)
    role_name = role.current(company.shape, role_name)   # 前の名前（former_names）で呼んでも今の役のツールを引く
    notes = [f"注記: {p}" for p in info.get("problems", []) + company.shape["problems"]]
    if a.dry_run:
        tool = tools.find(company.shape["roles"], role_name, tool_name)
        if isinstance(tool, Refused):
            print("\n".join(notes + [f"止めた: {tool.why}"]))
            return 2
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


