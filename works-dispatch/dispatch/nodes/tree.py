#!/usr/bin/env python3
"""tree ノード: herdr に開いている会社（リポジトリ）ごとに、会社の情報と部署（git worktree）の様子を組み立てる。外には書かない。

会社の形の設計（docs/specs/2026-10-16-company-shape-design.md）の 4.1・4.2・4.4 に当たる。
- 会社 = git のリポジトリ 1 つ。本社は元の clone、部署は元の clone の git worktree（ブランチ 1 本）。
- 問い合わせられる会社 = herdr に開いている作業場が指すリポジトリ。herdr がリポジトリを持たない作業場は、そのペインの場所から
  git の共通の .git を問うて決める（入口が渡す common_of）。同じリポジトリの別の clone は、別の会社として並べる。
- 部署の属性（役・アカウント・会話の名前と id・依頼元〔結果報告を返す先。属性 company.boss〕）は、部署ごとの git の設定 company.<名前>（入口が読んで渡す）。
- 部署の会話とその状態は、全アカウントの claude agents --json --all を合わせて見る（一覧はアカウントごとに分かれる。
  会社の形の設計 9.1）。会話は、属性の company.session（会話の id）で結び、無ければ会話の作業フォルダの場所で結ぶ。
  状態は裏の会話の state（作業中・止まっている・終わった など）、手前の会話（kind が interactive）は status から取る。
- 窓は、部署の作業場か部署の場所のペイン（attach の画面など）が herdr に在るか。
- 会社の情報（名前と受ける仕事）は、リポジトリの中の INFO_FILE を先に読み、無ければ設定の置き場の companies/ の中の、その
  リポジトリの分を読む（書き方は同じ。Claude Code の settings.json と settings.local.json の分け方と同じ考え）。リポジトリの中の
  物は、origin の既定のブランチ（origin/HEAD が指すローカルの ref）に commit された物を先に読み、無ければ元の clone の作業ツリーの物を読む
  （read_info）。元の clone の作業ツリーはほかの会話が古いブランチで使っていることがあり、部署のブランチは部署が書き換えうるので、どちらにも
  頼らない。会社の形を読む所（--tree・--task・--ask・--deliver・--land・役を足すフック）は全部 read_info を通る。origin は在るのに
  origin/HEAD が無い clone では既定のブランチを決められないので、作業ツリーから読み、直し方（HEAD_FIX）を注記に出す（head_note）。
  書き方は TOML で、フィールドの名前は A2A の Agent Card（name・description・skills〔id・name・description〕）に合わせ、受ける役の
  role と、その受け持ちの部署を起動するときの model・effort・account（役の値より先に効く）と、起動方法の start（start ノード）だけをここで
  足した。知らないフィールドと外したフィールドは、読み飛ばす前に注記（notes）に出す（一覧は known_keys。read_info）。

入口の dispatch.py --tree が、herdr・git・claude から読んだ物を渡して build を呼ぶ。人の読む形にするのは treelines.lines。
"""

from __future__ import annotations

import dataclasses
import os
import tomllib
import typing
import urllib.parse

from kit import filex
import deptattrs
import gitx
import known_keys
import rolelaunch
import roleload
from nodes import role, start
from ports import chat

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from companytypes import Company, Department, Desk, Info, Lifetime, Shape, Skill
    from gittypes import Git
    from porttypes import Pane, Place, Session, Sessions, Workspace

    _Table = dict[str, typing.Any]   # 形を確かめる前の TOML の表。この部品の中だけで引く
    Committed = Callable[[str], tuple[str, str] | None]   # 会社のルート → committed_info と同じ (場所の札, 中身) か None

INFO_FILE = (".claude", "company.toml")  # リポジトリの中の会社の情報（commit する側）
SETTINGS_DIR = "companies"  # 設定の置き場の下の、リポジトリの外の会社の情報（commit しない側）

# 部署の状態（会話の state、無ければ status から）と、その字
STATES = {"working": "作業中", "blocked": "止まっている", "done": "終わった", "failed": "失敗した", "stopped": "止めた",
          "idle": "待機中", "no_session": "会話なし"}
STATUS = {"busy": "working", "waiting": "blocked", "idle": "idle"}  # 手前の会話の status → 状態


def settings_info_path(settings_dir: str, root: str) -> str:
    """設定の置き場の中の、そのリポジトリ（元の clone のルート）の会社の情報のファイル。名前はルートの実際のパスを字の符号にしたもの
    （Windows でもファイル名に使えない字が残らない）。"""
    return os.path.join(settings_dir, SETTINGS_DIR, urllib.parse.quote(os.path.realpath(root), safe="") + ".toml")


def _skill_launch(s: _Table, label: str, got: Skill, problems: list[str]) -> None:
    """受け持ち 1 件の、起動のときに効く値（model・effort・account）を got に足す。形が違う値は、そのフィールドだけ外して知らせる。"""
    # その部署を起動するときの --model と --effort。役の値より先に効く（rolelaunch.launch_flags）。形の違う値はそのフィールドだけ外し、役の値で起動する
    if "model" in s and not (isinstance(s["model"], str) and s["model"] and s["model"] != role.INHERIT):
        problems.append(f"{label}の model は空でないモデルの名前（inherit は作っていない。依頼元の会話の"
                        f"今のモデルを外から読む口が無い）。外して、役の model で起動する")
    elif "model" in s:
        got["model"] = s["model"]
    if "effort" in s and s["effort"] not in role.EFFORTS + (role.INHERIT,):
        problems.append(f"{label}の effort は {'・'.join(role.EFFORTS + (role.INHERIT,))} のどれか。"
                        f"外して、役の effort で起動する")
    elif "effort" in s:
        got["effort"] = s["effort"]
    # その部署を新しく立てるときに先に使うアカウント。役の値より先に効く（rolelaunch.launch_account）。形が違えば外し、役の値で選ぶ
    if "account" in s and not (isinstance(s["account"], str) and s["account"].strip()):
        problems.append(f"{label}の account は空でないアカウントの名前。外して、役の account で選ぶ")
    elif "account" in s:
        got["account"] = s["account"].strip()


def _skill_settings(s: _Table, label: str, got: Skill, problems: list[str]) -> None:
    """受け持ち 1 件の settings（部署を起動するときの Claude Code の設定）を got に足す。表でなければ外して知らせる。"""
    # その部署を起動するときの --settings に、役の [roles.settings] の上から重ねる Claude Code の設定（rolelaunch.settings_for）。表でなければ外す
    if "settings" in s and not isinstance(s["settings"], dict):
        problems.append(f"{label}の settings は表。外して、役の settings だけで起動する")
    elif s.get("settings"):
        got["settings"] = s["settings"]
        # 自動の compact の割合（autoCompactPercent）の形が違えば知らせる（起動するときは外す。rolelaunch.chat_settings）
        odd_pct = rolelaunch.compact_problem(s["settings"], f"{label}の settings")
        if odd_pct:
            problems.append(odd_pct)


def _skill_life(s: _Table, label: str, got: Skill, problems: list[str], lifetimes: Mapping[str, Lifetime | None]) -> None:
    """受け持ち 1 件の起動方法（start）と部署の寿命（lifetime）を got に足す。形が違えば外して知らせる。"""
    # 起動方法（周期かコマンド・返す先。start ノード）。形が違えば外し、その受け持ちは起動しない
    got["start"] = start.parse(s.get("start"), label, problems)
    # lifetime（部署の寿命）: until-idle は受け持ちの名前の部署を頼まれたときだけ立て（--ask が立て、手が空いたら --done で畳む）、
    # per-ask はタスクごとに別の一度きりの部署（「<受け持ち>：<タスク番号の終わり 6 字>」。role.per_ask_name）で受けて並べて進め、
    # always はいつも立てておく。書かなければ受け持ちの役の lifetime（lifetimes。無ければ per-ask）。形が違えば外して役の値で扱う
    own = role.lifetime_of(s.get("lifetime"), label, problems)
    got["lifetime"] = own or (lifetimes.get(got["role"]) if got["role"] else None) or role.PER_ASK


def _skill_rules(s: _Table, label: str, got: Skill, problems: list[str]) -> None:
    """受け持ち 1 件の rent_or_buy と paths を got に足す。形が違えば外して知らせる。"""
    # rent_or_buy = false: この受け持ちの部署に借りるか買うかの判断（keepalive と compact）を効かせない。役の値より先に効く（role.rent_or_buy_of）
    if "rent_or_buy" in s and not isinstance(s["rent_or_buy"], bool):
        problems.append(f"{label}の rent_or_buy は true か false。外して、役の値で扱う")
    else:
        got["rent_or_buy"] = s.get("rent_or_buy")
    # paths: この受け持ちが預かるファイル（/ で終わればフォルダ、ほかは fnmatch の形）。--land が受け持ちの外の変更を知らせる（landcheck.outside）。形が違えば外す
    if "paths" in s and not (isinstance(s["paths"], list) and all(isinstance(x, str) and x.strip() for x in s["paths"])):
        problems.append(f"{label}の paths は空でないパスの並び。外して、受け持ちの外の照合をしない")
    elif s.get("paths"):
        got["paths"] = [x.strip() for x in s["paths"]]


def _str(table: _Table, key: str) -> str | None:
    """表のフィールドの字。字でなければ None。"""
    value = table.get(key)
    return value if isinstance(value, str) else None


def _skills(raw: object, where: str, problems: list[str], lifetimes: Mapping[str, Lifetime | None] | None = None) -> list[Skill]:
    """会社の形の受け持ち（[[skills]]）の並びを読む。lifetimes は役の名前 → 役の lifetime（受け持ちに lifetime が無いときに使う。前の
    名前でも引ける）。"""
    lifetimes = lifetimes or {}
    out: list[Skill] = []
    if not isinstance(raw, list):
        problems.append(f"{where}: skills が表の並びで無い")
        return out
    for i, s in enumerate(raw):
        if not isinstance(s, dict) or not isinstance(s.get("name"), str):
            problems.append(f"{where}: skills[{i}] に name が無い")
            continue
        label = f"{where}: skills[{i}]（{s['name']}）"
        got: Skill = {"id": _str(s, "id"), "name": s["name"], "description": _str(s, "description"), "role": _str(s, "role"),
                      "model": None, "effort": None, "settings": None, "account": None, "rent_or_buy": None, "paths": None,
                      "start": None, "lifetime": role.PER_ASK}
        _skill_launch(s, label, got, problems)
        _skill_settings(s, label, got, problems)
        _skill_life(s, label, got, problems, lifetimes)
        _skill_rules(s, label, got, problems)
        out.append(got)
    return out


def committed_info(root: str, g: Git = gitx) -> tuple[str, str] | None:
    """origin の既定のブランチに commit された INFO_FILE。(場所の札 例 origin/main:.claude/company.toml, 中身) か None。
    ローカルの ref を読むだけで fetch しない（毎回の会話の始まりに走るフックも通るので、外へ問い合わせない）。"""
    ref = g.origin_head(root)
    rel = "/".join(INFO_FILE)
    text = g.file_at(root, ref, rel) if ref else None
    return (f"{ref}:{rel}", text) if text is not None else None


HEAD_FIX = "remote set-head origin --auto"  # origin/HEAD を origin の今の既定のブランチに向ける git のコマンド（git -C <ルート> の後ろ）


def head_note(root: str, g: Git = gitx) -> str | None:
    """origin は在るのに origin/HEAD が無い clone なら、会社の形の読み方が落ちる訳と直し方の注記。それ以外（git でない・origin が
    無い・origin/HEAD が在る）は None。ローカルの ref を読むだけ。"""
    if not g.origin_url(root) or g.origin_head(root):
        return None
    return (f"{root} に origin/HEAD（origin の既定のブランチを指すローカルの印）が無いので、origin の既定のブランチに commit された会社の形を読めず、"
            f"元の clone の作業ツリー（古いブランチなら古い形）か設定の置き場の物で読む。直すには: git -C {root} {HEAD_FIX}")


def blank(source: str | None = None, path: str | None = None, notes: Iterable[str] = ()) -> Info:
    return {"source": source, "path": path, "text": None, "name": None, "description": None, "desk": None, "skills": [],
            "problems": [], "notes": list(notes), "keys": []}


def company_name(root: str, info: Info) -> str:
    """会社の名前: 会社の形の name、無ければ元の clone のフォルダの名前（宛先の「会社/名前」の会社。--ask と待ち受けが同じ物を使う）。"""
    return info.get("name") or os.path.basename(os.path.normpath(root))


class _Located(typing.NamedTuple):
    """見つけて中身を読んだ会社の情報（source・path・notes は Info のフィールドと同じ）。"""
    source: str
    path: str
    text: str
    notes: list[str]


def _locate_info(root: str, settings_dir: str | None, g: Git, committed: Committed | None) -> _Located | Info:
    """会社の情報を読む場所を決めて中身を読む。情報が無いか読めなければ、そこで止める read_info の結果を返す。"""
    got = committed(root) if committed else committed_info(root, g)
    if got:
        return _Located("origin", got[0], got[1], [])
    notes = [n for n in [head_note(root, g)] if n]
    places = [("repo", os.path.join(root, *INFO_FILE))]
    if settings_dir:
        places.append(("settings", settings_info_path(settings_dir, root)))
    for source, path in places:
        if os.path.isfile(path):
            break
    else:
        return blank(notes=notes)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        out = blank(source, path, notes)
        out["problems"].append(f"{path}: 読めない（{e}）")
        return out
    return _Located(source, path, text, notes)


def _info_header(raw: _Table, path: str, out: Info) -> None:
    """会社の情報の頭の項目（name・description・desk）を out に読む。形の違う物は problems に書く。"""
    out["name"], out["description"] = _str(raw, "name"), _str(raw, "description")
    out["problems"] += [f"{path}: {k} が文字列で無い" for k in ("name", "description") if k in raw and not isinstance(raw[k], str)]
    desk = (_str(raw, "desk") or "").strip()
    if desk.count("/") == 1 and all(desk.split("/")):
        out["desk"] = desk   # ほかの会社の窓口が兼ねる（「会社/名前」）。本社に窓口が立っていないときの窓口
    elif "desk" in raw:
        out["problems"].append(f"{path}: desk は「会社/名前」の文字列で書く（ほかの会社の窓口が兼ねるとき）")


def read_info(root: str, settings_dir: str | None, g: Git = gitx, committed: Committed | None = None) -> Info:
    """その会社の情報。{source: origin|repo|settings|None, path, text, name, description, skills, problems, notes}。会社の形を読む場所を
    決めるのはこの 1 か所で、読む順は origin の既定のブランチに commit された物（committed。path は ref:パス の札）、元の clone の作業
    ツリーの物、設定の置き場の物。text は読んだ中身（roleload.load・land.read_rules に渡す。同じ物を読み直さない）。
    読めない・形の違うファイルは problems に書き、そこで止める（次の置き場へ落とさない。書いた物が効いていないことを隠さない）。
    notes は、止めずに知らせる事（origin/HEAD が無い clone の直し方〔head_note〕と、会社の形の知らない鍵・外した鍵〔keys にも入れる。
    --tree の会社の注記に出す〕）。知らない鍵で止めるのは、ゲートを持つ所（役の項目〔roleload.load の odd〕と [land]〔land.read_rules〕）だけ。
    g は git の口（ports.git）。committed を渡せば、origin の既定のブランチの物をそれで読む（既定は committed_info を g で）。"""
    found = _locate_info(root, settings_dir, g, committed)
    if not isinstance(found, _Located):
        return found
    path, text = found.path, found.text
    out = blank(found.source, path, found.notes)
    out["text"] = text
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        out["problems"].append(f"{path}: TOML として読めない（{e}）")
        return out
    _info_header(raw, path, out)
    shape = roleload.load(path, text)
    lifetimes = {**{old: shape["roles"][now]["lifetime"] for old, now in shape["former"].items()},
                 **{name: r["lifetime"] for name, r in shape["roles"].items()}}
    out["skills"] = _skills(raw.get("skills", []), path, out["problems"], lifetimes)
    out["keys"] = known_keys.company(raw, path)
    out["notes"] += out["keys"]
    return out


def roots(workspaces: Iterable[Workspace], panes: Sequence[Pane], common_of: Callable[[str], str | None], cwds: Iterable[str] = ()) -> list[str]:
    """会社（元の clone のルート）を、herdr の作業場の並びの順、その後に会話の作業フォルダ（cwds）の順で、重なり無しで。
    herdr が repo_root を持たない作業場は、その作業場の最初のペインの場所を common_of（場所 → 元の clone のルート。git でなければ None）
    に渡す。会話の作業フォルダも common_of に渡す（herdr に開いていない会社の裏の会話も拾う）。"""
    seen, out = set(), []

    def add(root: str | None) -> None:
        if root and os.path.realpath(root) not in seen:
            seen.add(os.path.realpath(root))
            out.append(root)

    for w in workspaces:
        root = w.get("repo_root")
        if not root:
            cwd = next((p.get("cwd") for p in panes if p.get("workspace_id") == w["workspace_id"] and p.get("cwd")), None)
            root = common_of(cwd) if cwd else None
        add(root)
    for cwd in cwds:
        add(common_of(cwd))
    return out


def _deepest(places: Iterable[Place], cwd: str | None) -> Place | None:
    hits = [p for p in places if cwd and filex.inside(cwd, p["path"])]
    return max(hits, key=lambda p: len(os.path.realpath(p["path"])), default=None)


def _owner(places: Sequence[Place], pane: Pane) -> Place | None:
    """ペインがどの部署の物か。部署の作業場の中のペインならその部署、そうでなければ場所の一番深く当たる部署。無ければ None。"""
    by_ws = next((p for p in places if p.get("workspace") and p["workspace"] == pane.get("workspace_id")), None)
    return by_ws or _deepest(places, pane.get("cwd"))


def session_state(s: Session | None) -> str:
    """会話の 1 件から、部署の状態（STATES の鍵）。"""
    if s is None:
        return "no_session"
    state = s.get("state")
    if state in STATES:
        return state
    return STATUS.get(s.get("status") or "", "idle")


def talk_gone(attrs: deptattrs.Attrs, sessions: Sessions | None) -> bool:
    """部署の属性の会話（company.session）がもう居ないと分かるか: 属性のアカウント（company.account）の会話の一覧を読めていて、どの
    アカウントの一覧にも、その会話が落ちていない形（chat.fallen でない状態）で無い。窓口の会話は手前の会話なので、終われば一覧から消える
    （2026-10-31 に example-app の本社で、10-19 の席の会話 a0bb7898 が一覧に無く、受けたままのタスクを持ったまま順番待ちを 4 日止めた）。
    会話の id かアカウントが属性に無いか、そのアカウントの一覧を読めていなければ、分からないので False。待ち受けが起動し直している間
    （属性 restarting。wakenames.py の RESTARTING）は、前の会話を止めて次を起動する途中なので False。"""
    sid = attrs.session
    if not (sid and sessions and attrs.account in sessions) or attrs.restarting:
        return False
    return not any(s.get("sessionId") == sid and not chat.fallen(s) for items in sessions.values() for s in items)


def copied_from(office: deptattrs.Attrs, attrs: deptattrs.Attrs) -> bool:
    """部署の場所の属性 attrs が、本社の属性 office を git の worktree add が写した物か。git は extensions.worktreeConfig が入って
    いると、作った worktree に元の worktree の config.worktree を写すので、代表の clone から作った worktree（ツールの一時の場所・
    --land の束の一時の場所・herdr が作る部署の場所）は、作ってから属性を消すか書き直すまで、本社と同じ名前の部署に見える。
    git は中身を出す前に写すので、その間には出し終えるまでの時間が入る（my_notes の写しで出すのに 1.2 秒かかった。2026-10-18 に
    --ask 段取り がツールの一時の場所と本社の「2 つ以上ある」で止まった。タスク番号 596ed5）。名前と役が本社と同じで、部署の立て方が書く
    メインブランチを知った位置（company.base）が無い物を写しとみる。会話の id（company.session）では見ない。本社の窓口が会話を替えると本社の
    id だけが書き換わり、写しの方は古い id のまま残るため。base を持つ部署は、本社と同じ名前でも隠さない（前と同じく「2 つ以上ある」で止まる）。"""
    if not attrs.name or attrs.base:
        return False
    return (attrs.name, attrs.role) == (office.name, office.role)


def _owned_panes(flat: Sequence[Place], panes: Iterable[Pane]) -> dict[int, list[Pane]]:
    """部署（id）→ その部署の物のペインの並び（_owner で決める）。"""
    owned: dict[int, list[Pane]] = {}
    for pane in panes:
        got = _owner(flat, pane)
        if got is not None:
            owned.setdefault(id(got), []).append(pane)
    return owned


def _place_attrs(company_roots: Iterable[str], every: Sequence[tuple[str, Place]], attrs_of: deptattrs.Reader) -> dict[int, deptattrs.Attrs]:
    """部署（id）→ その部署の git の属性。本社の属性の写しを載せた worktree は部署に数えず、属性を空にする（copied_from）。"""
    attrs = {id(p): attrs_of(p["path"]) for _, p in every}
    for root in company_roots:
        # 本社の属性の写しを載せた worktree は部署に数えない（copied_from）
        office = next((attrs[id(p)] for r, p in every if r == root and not p.get("linked")), deptattrs.NONE)
        for p in (p for r, p in every if r == root and p.get("linked") and copied_from(office, attrs[id(p)])):
            attrs[id(p)] = deptattrs.NONE
    return attrs


def _found_sessions(flat: Sequence[Place], attrs: dict[int, deptattrs.Attrs], sessions: Sessions | None) -> dict[int, list[Session]]:
    """部署（id）→ その部署の会話の並び。会話は属性の会話の id で結び、無ければ会話の作業フォルダの場所で結ぶ。"""
    by_id = {a.session: p for p in flat for a in [attrs[id(p)]] if a.session}
    found: dict[int, list[Session]] = {}
    for account, items in (sessions or {}).items():
        for s in items:
            sid = s.get("sessionId")
            got = (by_id.get(sid) if sid else None) or _deepest(flat, s.get("cwd"))
            if got is not None:
                found.setdefault(id(got), []).append({**s, "account": account})
    return found


@dataclasses.dataclass(frozen=True)
class Seen:
    """今見えている物: herdr のペインの並び（panes）と、アカウントの名 → そのアカウントの claude agents --json --all の並び（sessions。無ければ
    会話を見ない）。"""
    panes: Sequence[Pane]
    sessions: Sessions | None = None


class _Found:
    """並べた部署（worktree）ごとの、git の属性・その部署のペイン・その部署の会話。部署は worktree の 1 件（場所）で引く。"""

    def __init__(self, company_roots: Iterable[str], every: Sequence[tuple[str, Place]], attrs_of: deptattrs.Reader, seen: Seen) -> None:
        flat = [p for _, p in every]
        self.sessions = seen.sessions
        self._panes = _owned_panes(flat, seen.panes)
        self._attrs = _place_attrs(company_roots, every, attrs_of)
        self._talks = _found_sessions(flat, self._attrs, seen.sessions)

    def attrs(self, p: Place) -> deptattrs.Attrs:
        return self._attrs[id(p)]

    def panes(self, p: Place) -> list[Pane]:
        return self._panes.get(id(p), [])

    def talks(self, p: Place) -> list[Session]:
        """その部署の会話（新しい順）。"""
        return sorted(self._talks.get(id(p), []), key=lambda s: -(s.get("startedAt") or 0))


def _department_row(p: Place, seat: str | None, found: _Found) -> Department:
    """部署 1 件の行。p は herdr.worktrees の 1 件、seat は役の席、found は _Found。"""
    a, mine, talks = found.attrs(p), found.panes(p), found.talks(p)
    main = next((s for s in talks if a.session and s.get("sessionId") == a.session), None) or \
        next(iter(talks), None)
    return {
        "path": p["path"], "branch": p.get("branch"), "head_office": not p.get("linked"),
        "workspace": p.get("workspace") or next((x.get("workspace_id") for x in mine), None),
        "state": session_state(main),
        "session": None if main is None else {
            "id": main.get("id"), "sessionId": main.get("sessionId"), "name": main.get("name"), "account": main.get("account"),
            "kind": main.get("kind"), "state": main.get("state"), "status": main.get("status"), "cwd": main.get("cwd")},
        "sessions": len(talks),
        "talk_gone": talk_gone(a, found.sessions),
        "panes": [{"pane_id": x["pane_id"], "label": x.get("label"), "agent": x.get("agent"),
                   "agent_status": x.get("agent_status"),
                   "agent_session": x.get("agent_session")} for x in mine],
        "attrs": a,
        "role": a.role, "seat": seat,
        "account": a.account or (main.get("account") if main else None),
        "name": a.name or (main.get("name") if main else None), "boss": a.boss,
    }


def _company_rows(info: Info, places: Iterable[Place], found: _Found) -> list[Department]:
    """会社 1 件の部署の行の並び。places はその会社の worktree の並び、found は _Found。本社（元の clone）を頭に、部署は herdr の作業場の並びと同じ仕事の流れの順（role.flow_rank）、同じ順の中は
    ブランチの名前。"""
    duties = [x["name"] for x in info["skills"]]
    shape = roleload.load(info["path"], info["text"])
    seats = {id(p): role.seat(found.attrs(p), info["skills"], shape) for p in places}
    order = sorted(places, key=lambda p: (p.get("linked", False), *role.flow_rank(seats[id(p)], found.attrs(p).name, duties),
                                          p.get("branch") or ""))
    return [_department_row(p, seats[id(p)], found) for p in order]


def build(company_roots: Sequence[str], places_of: Mapping[str, Sequence[Place]], seen: Seen, attrs_of: deptattrs.Reader, info_of: Callable[[str], Info]) -> list[Company]:
    """会社の並び。places_of は 元の clone のルート → herdr.worktrees の並び（元の clone 自身は linked=False）。seen は Seen。
    attrs_of は 部署の場所 → その部署の git の属性。info_of は ルート → read_info の結果。"""
    every = [(root, p) for root in company_roots for p in places_of.get(root, []) if not p.get("prunable")]
    found = _Found(company_roots, every, attrs_of, seen)
    companies: list[Company] = []
    for root in company_roots:
        info = info_of(root)
        rows = _company_rows(info, [p for r, p in every if r == root], found)
        companies.append({"root": root, "name": company_name(root, info),
                          "info_source": info["source"], "info_path": info["path"],
                          "description": info["description"], "skills": info["skills"], "desk_of": info["desk"],
                          "problems": info["problems"] + info["keys"], "departments": rows})
    return companies


def contacts(company: Company, shape: Shape) -> Company:
    """--tree に宛て方を足す: 受ける仕事ごとに頼むコマンドの宛先を ask に、会社に窓口（本社の会話）を desk に。shape は roleload.load の結果。
    外の会社の部署も中の部署も、仕事が決まれば受ける仕事の宛先へ、決まらない件と部署をまたぐ件は窓口へ頼む。窓口は会社の部署すべてを
    見渡す本社の会話で、部署をまたぐ件の上げ先を関わる部署すべてを見渡す段とする組織論の原典（Galbraith 1974）と、外の入口を 1 つに
    する形（ITIL のサービスデスク）に当たる。受ける仕事ごとの宛先は働きごとに宛先を分ける形（RFC 2142）に当たる。
    宛先の決まりは deliver_target.find_target と同じ: always の受け持ちと、頼まれたときだけ立てる受け持ち（until-idle・per-ask）は部署の名前（＝受け持ちの名前。役を足す
    フックが同じ名前で結ぶ）で宛て、always の受け持ちの部署がまだ立っていなければ役で宛てて --task に受け持ちの名前を添える（その名前で立つ）。役の無い受け持ちは役で宛てて --task に
    部署の名前を添える。立てるときはブランチ（--branch）も要る（askflow.ask）。依頼元（属性 company.boss）は結果報告の返し先で、ここでは使わない。"""
    plain = company["name"]
    named = {d["attrs"].name for d in company["departments"]}
    for s in company["skills"]:
        r = shape["roles"].get(role.current(shape, owner)) if (owner := s.get("role")) else None
        # 先に使うアカウント（受け持ちの値、無ければ役の値。rolelaunch.launch_account）。--tree の受ける仕事の行に出す
        s["account_wish"] = rolelaunch.launch_account(r, s)[0]
        s["ask"] = (None if r is None or r["machine"] else
                    f"--ask {plain}/{s['name']}" if role.asked(s) or s["name"] in named else
                    f"--ask {plain}/{r['name']} --task {s['name']} --branch <ブランチ>")
    company["desk"] = _desk(company, shape)
    return company


def _desk(company: Company, shape: Shape) -> Desk | None:
    """会社の窓口。本社の会話、無ければ --handover で継いだ部署、無ければ会社の形の頭の desk。"""
    head = next((d["attrs"] for d in company["departments"] if d["head_office"] and d["attrs"].name), None)
    if head is None:
        # 本社の窓口を --handover で継いだ部署が窓口（deliver_target.find_target の会社の名前だけの宛先と同じ物）
        heirs = [d["attrs"] for d in company["departments"] if not d["head_office"] and gitx.inherited_desk(d["attrs"])]
        head = heirs[0] if len(heirs) == 1 else None
    if head is not None and head.name:
        # 窓口の会話が起きるときに効く model と effort（役のフィールドの旗が [roles.settings] より先。rolelaunch.desk_spec）
        model, effort = rolelaunch.desk_spec(shape["roles"].get(role.current(shape, head.role)) if head.role else None)
        return {"name": head.name, "role": head.role, "ask": f"--ask {company['name']}/{head.name}", "model": model, "effort": effort}
    # 会社の形の頭の desk（「会社/名前」）: ほかの会社の窓口がこの会社の窓口を兼ねる（claude-plugins の窓口は my_notes の段取り）
    elsewhere = company["desk_of"]
    return {"name": elsewhere, "role": None, "ask": f"--ask {elsewhere}"} if elsewhere else None


def as_json(companies: Iterable[Company]) -> list[dict[str, typing.Any]]:
    """会社の並びを、JSON に出す形（schemas/tree.schema.json の companies）に直した写し。部署の属性は {名前: 値} の物に戻す。"""
    return [{**c, "departments": [{**d, "attrs": d["attrs"].raw()} for d in c["departments"]]} for c in companies]
