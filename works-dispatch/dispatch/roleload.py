"""会社の形のファイルを読んで、役の項目（roles）と gh のアカウントなどの表（load の結果）にする。形の違う役は problems に書いて外す。
役の項目の引き方（current・pick・duty_of など）と、起動の設定を組み立てる部品は nodes/role.py と rolelaunch.py に在り、ここは読むだけ。
role ノードから分けた（フィールドの一覧は nodes/role.py の説明）。
"""

from __future__ import annotations

import re
import tomllib
import typing

import known_keys
import rolelaunch
from nodes import role

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from companytypes import Role, Shape, Tool

    _Table = dict[str, typing.Any]       # 形を確かめる前の TOML の表。この部品の中だけで引く
    _Former = dict[str, list[str]]       # 前の役の名前 → それを名のる今の役の名前の並び（1 つに決める前）

# ツールの名前（MCP の Tool.name の決まり: 英数字・_・-・. の 1〜128 字）
TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
# ツールの paths の 1 件（git sparse-checkout の cone のフォルダ）。/ で始まる物・.. と空の段・型の字（*?[]!\\）・- で始まる物は受けない
_FOLDER = re.compile(r"(?!-)(?!(?:.*/)?\.{1,2}(?:/|$))[^/*?\[\]!\\\n]+(?:/[^/*?\[\]!\\\n]+)*")


def _bad_fields(t: _Table) -> list[str]:
    """[[roles.tools]] の 1 件の、形の違うフィールドの並び。"""
    bad = []
    if not (isinstance(t.get("name"), str) and TOOL_NAME.fullmatch(t["name"])):
        bad.append("name（英数字・_・-・. の 1〜128 字）")
    schema = t.get("inputSchema")
    if not (isinstance(schema, dict) and schema.get("type") == "object"):
        bad.append("inputSchema（ルートに type = \"object\" の表）")
    if not (isinstance(t.get("command"), str) and t["command"].strip()):
        bad.append("command（空でない文字列）")
    bad += [k for k in ("title", "description", "fallback_role") if k in t and not (isinstance(t[k], str) and t[k].strip())]
    paths = t.get("paths", [])
    if not (isinstance(paths, list) and all(isinstance(x, str) and _FOLDER.fullmatch(x) for x in paths) and (paths or "paths" not in t)):
        bad.append("paths（リポジトリのルートからのフォルダの、空でない並び）")
    return bad


def _tools(r: _Table, where: str, problems: list[str]) -> list[Tool]:
    """役の [[roles.tools]] を読む。形の違うツールは problems に書いて外す。"""
    raw = r.get("tools", [])
    if not isinstance(raw, list):
        problems.append(f"{where}（{r['name']}）: tools が表の並び（[[roles.tools]]）で無い")
        return []
    out: list[Tool] = []
    for j, t in enumerate(raw):
        at = f"{where}（{r['name']}）の tools[{j}]"
        if not isinstance(t, dict):
            problems.append(f"{at} が表で無い")
            continue
        bad = _bad_fields(t)
        if bad:
            problems.append(f"{at}: {', '.join(bad)} の形が違うので外す")
            continue
        if r.get("machine") is True and not t.get("fallback_role"):
            problems.append(f"{at}（{t['name']}）: 機械だけの役（machine = true）のツールなのに、片づかなかったときに回す役（fallback_role）が"
                            "無いので外す")
            continue
        if any(x["name"] == t["name"] for x in out):
            problems.append(f"{at}: ツール {t['name']} が 2 度書かれている（先の物を使う）")
            continue
        out.append({"name": t["name"], "title": (t.get("title") or "").strip() or None,
                    "description": (t.get("description") or "").strip() or None, "inputSchema": t["inputSchema"],
                    "command": t["command"].strip(), "paths": t.get("paths", []), "fallback_role": (t.get("fallback_role") or "").strip() or r["name"]})
    return out


# 組み込みの役「PR」の本文（dispatch が開く PR・issue の部署の会話に、フックが足す。AI だけが読むので英語）
# terms: english-begin
PR_INSTRUCTIONS = (
    "This department holds one pull request or issue that dispatch opened; the department name is #<number> and the worktree is "
    "its head branch. Its work comes from the catchup command and the follow-up turn dispatch typed, and from what the owner says "
    "here. It has no ask, so do not run dispatch.py --deliver, --land or --done. dispatch closes its window when the pull request "
    "leaves the owner's queue and folds the department when the pull request is closed or merged. Before you mark the pull request "
    "ready for review or ask a person to review it, commit and push. If the company shape sets a check to pass before a pull request "
    "goes to people (pr_check in [land]), a hook runs it on gh pr ready and review requests and refuses with its output when it "
    "fails; do what the output says, push, and run the command again.")
# terms: english-end


# 組み込みの役「PR」の起動の設定（--settings。部署の FIXED が上に重なる）。選択肢の画面で問うツールを外す（その画面で問われると、
# 窓を開いてキーを押すまで会話が進まず、窓口の会話からは答えられない。2026-10-23、example-app の issue #1895。
# docs/prerequisites.md の 13）。/catchup のページを会話ごとに VS Code の窓に開かせない（attention の旗。開く回が送り終えた件をまとめて開く）。
# 環境変数は設定の env で渡す（裏の会話は、起動したシェルの環境を継がない）
PR_SETTINGS = {"permissions": {"deny": ["AskUserQuestion"]}, "env": {"ATTENTION_CATCHUP_OPEN": "0"}}


def builtin_roles() -> dict[str, Role]:
    """組み込みの役（名前 → load の roles と同じ形の項目）。会社の形に同じ名前の役が書かれていれば、そちらが先に効く（role.entry）。
    [[roles]] には入れない（入れると、役を書いていない会社も「役を書いた会社」になり、role.default が既定の役を止める）。"""
    return {role.PR: _role_entry({"name": role.PR, "instructions": PR_INSTRUCTIONS, "lifetime": role.PER_ASK,
                                  "settings": PR_SETTINGS}, "builtin", [])}


def _empty() -> Shape:
    return {"roles": {}, "builtin": builtin_roles(), "gh_user": None, "shared": None, "default_role": None, "desk_role": None,
            "note_check": None, "note_check_bad": None, "former": {}, "problems": []}


def load(path: str | None, text: str | None = None) -> Shape:
    """会社の形のファイルから {roles: 名前 → {name, instructions, model, effort, account, settings, deliver, deliver_check, lifetime, context, rent_or_buy, odd}, builtin（組み込みの役。builtin_roles）, gh_user, shared, default_role, desk_role, note_check, note_check_bad, former, problems}。
    path が None なら空。
    text を渡せば、それを中身として読む（tree.read_info が読んだ物。path は注記に出す場所の札）。
    形の違う役は problems に書いて外し、ほかの役は読む。"""
    out = _empty()
    if not path:
        return out
    raw = _read_toml(path, text, out)
    if raw is None:
        return out
    _read_head(raw, path, out)
    roles = _role_list(raw, path, out)
    if roles is None:
        return out
    former: _Former = {}
    for i, r in enumerate(roles):
        _read_role(r, f"{path}: roles[{i}]", out, former)
    _settle_former(path, former, out)
    _drop_bad_tool_targets(raw, path, out)
    _read_head_role(raw, "default_role", path, out)
    _read_head_role(raw, "desk_role", path, out)
    return out


def _read_toml(path: str, text: str | None, out: Shape) -> _Table | None:
    """会社の形の TOML を読んだ表。読めなければ problems に書いて None。"""
    try:
        if text is None:
            with open(path, "rb") as f:
                return tomllib.load(f)
        return tomllib.loads(text)
    except (OSError, tomllib.TOMLDecodeError) as e:
        out["problems"].append(f"{path}: TOML として読めない（{e}）")
        return None


def _read_head(raw: _Table, path: str, out: Shape) -> None:
    """会社の形の頭の gh_user・shared_instructions・note_check を読む。形が違えば problems に書く。"""
    gh_user = raw.get("gh_user")
    if gh_user is not None and not (isinstance(gh_user, str) and gh_user):
        out["problems"].append(f"{path}: gh_user が文字列で無い")
    elif gh_user:
        out["gh_user"] = gh_user
    shared = raw.get("shared_instructions")
    if shared is not None and not isinstance(shared, str):
        out["problems"].append(f"{path}: shared_instructions が文字列で無い")
    elif shared and shared.strip():
        out["shared"] = shared.strip()
    check = raw.get("note_check")
    if check is not None and not (isinstance(check, str) and check.strip()):
        out["note_check_bad"] = bad = f"{path}: note_check が空でない文字列で無い"
        out["problems"].append(bad)
    elif check:
        out["note_check"] = check.strip()


def _role_list(raw: _Table, path: str, out: Shape) -> list[typing.Any] | None:
    """[[roles]] の並び。[roles."役"] の形か、並びでなければ problems に書いて None（役を 1 つも読まない）。"""
    roles = raw.get("roles", [])
    if isinstance(roles, dict):
        out["problems"].append(f"{path}: 役を [roles.\"役\"] の形で書いている（{', '.join(roles)}）。この形は読まないので、"
                               f"[[roles]] の項目（name = \"役\"）に移す")
        return None
    if not isinstance(roles, list):
        out["problems"].append(f"{path}: roles が表の並び（[[roles]]）で無い")
        return None
    return roles


def _settings_problems(r: _Table, where: str) -> list[str]:
    """[[roles]] の 1 件の [roles.settings] の中身の問題の行の並び（役は外さない）。"""
    found = [f"{where}（{r['name']}）: {k} が [roles.settings] の中に入っている（{k} は [roles.settings] より前に書く）"
             for k in ("deliver", "deliver_check") if isinstance(r.get("settings"), dict) and k in r["settings"]]
    odd_pct = rolelaunch.compact_problem(r.get("settings"), f"{where}（{r['name']}）の [roles.settings]")
    return found + [odd_pct] if odd_pct else found


def _read_role(r: object, where: str, out: Shape, former: _Former) -> None:
    """[[roles]] の 1 件を読み、out の roles と、前の名前の表 former に足す。形が違えば problems に書いて外す。"""
    if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not r["name"]:
        out["problems"].append(f"{where} に name が無い")
        return
    bad = _bad_role_keys(r)
    if bad:
        out["problems"].append(f"{where}（{r['name']}）: {', '.join(bad)} の形が違う（instructions・model は文字列、account は空でない文字列、settings は表、"
                               f"deliver は空でない文字列の並び、deliver_check・ask_check は空でない文字列、machine・rent_or_buy は true か false、"
                               f"lifetime は {role.PER_ASK}・{role.ALWAYS}（{role.UNTIL_IDLE} は受け持ちに書く）、context は {'・'.join(role.CONTEXTS)}、"
                               f"holders・ask_holders は true・false か名前の並び、"
                               f"effort は {'・'.join(role.EFFORTS + (role.INHERIT,))} のどれか）")
        return
    if r.get("model") == role.INHERIT:
        out["problems"].append(f"{where}（{r['name']}）: model の inherit は作っていない（依頼元の会話の今のモデルを外から読む口が"
                               f"無い）。モデルの名前を書くか、省いてアカウントの既定で起動する")
        return
    out["problems"].extend(_settings_problems(r, where))
    if r["name"] in out["roles"]:
        out["problems"].append(f"{where}: 役 {r['name']} が 2 度書かれている（先の物を使う）")
        return
    out["roles"][r["name"]] = _role_entry(r, where, out["problems"])
    _read_former_names(r, where, former, out["problems"])


def _filled(v: object) -> bool:
    """空白だけでない文字列か。"""
    return isinstance(v, str) and bool(v.strip())


def _is_holders(v: object) -> bool:
    """担当者の決まり（holders・ask_holders）の形か。真偽値か、空でない文字列の並び。"""
    return isinstance(v, bool) or isinstance(v, list) and all(isinstance(x, str) and x for x in v)


# 役のフィールド → 書いてあるときに合っていなければならない形。並びは problems に出す順
_ROLE_KEYS: dict[str, Callable[[typing.Any], bool]] = {
    "instructions": lambda v: isinstance(v, str), "model": lambda v: isinstance(v, str),
    "account": _filled, "deliver_check": _filled, "ask_check": _filled,
    "settings": lambda v: isinstance(v, dict),
    "machine": lambda v: isinstance(v, bool), "rent_or_buy": lambda v: isinstance(v, bool),
    "lifetime": lambda v: v in (role.PER_ASK, role.ALWAYS), "context": lambda v: v in role.CONTEXTS,
    "holders": _is_holders, "ask_holders": _is_holders,
    "effort": lambda v: v in role.EFFORTS + (role.INHERIT,),
    "deliver": lambda v: isinstance(v, list) and bool(v) and all(_filled(x) for x in v),
}


def _bad_role_keys(r: _Table) -> list[str]:
    """役の 1 件のうち、形の違うフィールドの名前の並び。"""
    return [k for k, fits in _ROLE_KEYS.items() if k in r and not fits(r[k])]


def _role_entry(r: _Table, where: str, problems: list[str]) -> Role:
    """形を確かめた役の 1 件から、load の roles の項目を作る（ツールの形の違いは problems に書く）。"""
    return {"name": r["name"], "instructions": (r.get("instructions") or "").strip() or None,
            "model": r.get("model") or None, "effort": r.get("effort"),
            "account": r["account"].strip() if "account" in r else None, "settings": r.get("settings") or None,
            "deliver": [x.strip() for x in r["deliver"]] if "deliver" in r else None,
            "deliver_check": (r.get("deliver_check") or "").strip() or None,
            "ask_check": (r.get("ask_check") or "").strip() or None,
            "lifetime": r.get("lifetime"), "context": r.get("context"), "rent_or_buy": r.get("rent_or_buy"),
            "machine": r.get("machine") is True, "tools": _tools(r, where, problems),
            "holders": _holders(r.get("holders")), "ask_holders": _holders(r.get("ask_holders")),
            # 外した寿命・会話・keepalive の鍵（known_keys.RETIRED_UNGATED）は、--deliver・--ask を止めない
            "odd": [k for k, gone in known_keys.odd("roles", r) if not (gone and k in known_keys.RETIRED_UNGATED)]}


def _read_former_names(r: _Table, where: str, former: _Former, problems: list[str]) -> None:
    """役の former_names を、前の名前 → 今の役の名前の並びとして former に足す（重なりは _settle_former が見る）。"""
    olds = r.get("former_names", [])
    if not (isinstance(olds, list) and all(isinstance(x, str) and x.strip() for x in olds)):
        problems.append(f"{where}（{r['name']}）: former_names が空でない文字列の並びで無いので外す")
        olds = []
    for old in (x.strip() for x in olds):
        if old != r["name"]:
            former.setdefault(old, []).append(r["name"])


def _settle_former(path: str, former: _Former, out: Shape) -> None:
    """前の名前を 1 つの今の役に決めて out の former に入れる。今の役の名前か、2 つ以上の役の前の名前なら problems に書いて入れない。"""
    for old, now in former.items():
        if old in out["roles"] or len(now) > 1:
            why = "今の役の名前" if old in out["roles"] else f"2 つ以上の役（{', '.join(now)}）の前の名前"
            out["problems"].append(f"{path}: 前の名前 {old} が{why}なので、前の名前としては引かない")
        else:
            out["former"][old] = now[0]


def _duties_by_name(raw: _Table) -> dict[str, _Table]:
    """会社の形の受け持ち（[[skills]]）を名前で引く表。同じ名前なら先の物。"""
    duties: dict[str, _Table] = {}
    for s in raw.get("skills", []) if isinstance(raw.get("skills", []), list) else []:
        if isinstance(s, dict) and isinstance(s.get("name"), str):
            duties.setdefault(s["name"], s)
    return duties


def _tool_target(name: str, duty: _Table | None, out: Shape) -> tuple[Role | None, str]:
    """ツールの回す先の名前 name が当たる役と、その役で受けられないときの訳。duty は同じ名前の受け持ち（無ければ None）。"""
    # 引く順は deliver_target.find_target と同じ（until-idle の受け持ちが役より先）
    owner = out["roles"].get(role.current(out, duty["role"])) if duty is not None and isinstance(duty.get("role"), str) else None
    life = (duty.get("lifetime") if duty is not None and duty.get("lifetime") in role.LIFETIMES else None) or (owner["lifetime"] if owner else None)
    if duty is not None and (life in (role.UNTIL_IDLE, role.PER_ASK) or name not in out["roles"]):
        return owner, f"受け持ち {name} の役" + ("が無い" if owner is None else "が機械だけの役（AI の部署を持たない）")
    to = out["roles"].get(role.current(out, name))   # 前の名前でも、--ask 会社/<前の名前> と同じく今の役に引く
    return to, "会社の形の役にも受け持ちにも無い" if to is None else "機械だけの役（AI の部署を持たない）"


def _drop_bad_tool_targets(raw: _Table, path: str, out: Shape) -> None:
    """役のツールのうち、回す先（fallback_role）が AI の部署を持つ役に当たらない物を problems に書いて外す。"""
    # 回す先は --ask 会社/<名前> と同じ宛て方なので、受け持ちの名前（[[skills]] の name）でも書ける。その受け持ちの役で確かめる
    duties = _duties_by_name(raw)
    for r in out["roles"].values():
        keep = []
        for t in r["tools"]:
            to, why = _tool_target(t["fallback_role"], duties.get(t["fallback_role"]), out)
            if to is None or to["machine"]:
                out["problems"].append(f"{path}: 役 {r['name']} のツール {t['name']} の回す先 {t['fallback_role']} が{why}ので外す")
            else:
                keep.append(t)
        r["tools"] = keep


def _read_head_role(raw: _Table, key: typing.Literal['default_role', 'desk_role'], path: str, out: Shape) -> None:
    """会社の形の頭の default_role か desk_role（key）を読み、今の役の名前で out[key] に入れる。形が違うか役が無ければ problems に書く。"""
    name = raw.get(key)
    if name is not None and not (isinstance(name, str) and name):
        out["problems"].append(f"{path}: {key} が文字列で無い")
    elif name and role.current(out, name) not in out["roles"]:
        out["problems"].append(f"{path}: {key} の役 {name} が [[roles]] に無い（在る役: {', '.join(out['roles']) or 'なし'}）")
    elif name:
        out[key] = role.current(out, name)


def _holders(value: object) -> list[str] | None:
    """役の holders・ask_holders の値を、検査しないなら None、するなら持ち主の側とみなす名前の並び（空でもよい）にする。"""
    if value is True:
        return []
    return list(value) if isinstance(value, list) else None
