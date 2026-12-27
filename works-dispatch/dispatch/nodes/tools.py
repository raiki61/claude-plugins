#!/usr/bin/env python3
"""tools ノード: 機械窓口のツール（タスク番号の設計 docs/specs/2026-10-17-reception-design.md の 5 章）の中身。ツールの定義は会社の形の
[[roles.tools]]（読むのは role ノード）。流れ（--call・合図・回す）は calls.py が持つ。

- 入力の確かめ（check_input）: 物であること・required の鍵が在ること・additionalProperties = false なら知らない鍵が無いこと・
  properties の各鍵の type だけを見る。ほかの決まりはツールが自分で確かめる。
- 片づいたか: ツールの終了の値が 0 なら片づいた、0 以外なら片づかなかった（外れ）。
- 回すタスクの本文と題（miss_text・miss_title）と、ツールが回したタスクの見分け（handed_asks。外れの行で見る）と、回す先の部署を
  自動で立てるときの名前とブランチ（auto_name・auto_branch）。
- 走らせる場所（place）: 一時の worktree（<置き場（base）>/works-dispatch-tool-<字>/tree）。作るときに、作った処理の pid を訳にした
  鍵を掛け（OWNER）、走らせ終えたら消す。処理が殺される（Bash の持ち時間切れなど）と消す所まで行かずに残るので、次にツールを走らせる
  ときと --clean が、作った処理がもう居ない物を消す（leftovers・sweep）。2026-10-17 に my_notes で、消えずに残った一時の worktree と、
  場所がもう無いのに鍵だけ残った行が、--tree に「（ブランチ無し）」で並んでいた。ツールはその場所で commit を作ることがある（写しのツールが
  来歴を commit して push する）ので、先頭の commit がどのブランチにも無ければ ref（KEPT_REF）に残してから消す（その残り物には、push
  できずに殺された commit が載っていた）。未コミットの変更か git に足していないファイルが在る場所は、先頭の commit の上にその中身の
  commit を作って KEPT_REF に残してから消す（settle。git stash -u が変更を commit にして残すのと同じ考え。消さずに残すと、ツールが
  走るたびに場所が 1 つずつ増える。2026-11-11 に my_notes で、写しのツールが書きかけの写しを残した約 2.2 GB の場所が 5〜6 個たまって
  tmpfs の /tmp〔13 GB〕を埋め、部署が書けなくなった。タスク e90405）。置き場は一時のフォルダ（TMPDIR。WSL や systemd の既定では
  メモリの上の小さい tmpfs のことがある）でなく、ディスクの上のキャッシュの置き場（base）。--call と合図のツールは、同時に走る本数と
  ディスクの空きを toolplace.py が絞ってから place を呼ぶ。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import typing

from kit import filex, procx
from kit.outcome import Refused

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from companytypes import Role, Tool, ToolSchema
    from gittypes import Git
    from landtypes import ToolLeft, ToolSpot
    from porttypes import Worktree
    from taskcore.viewtypes import LogRow

TAIL_LINES = 20   # 外れの記録と回すタスクに載せる、ツールの出力の終わりの行数
PREFIX = "works-dispatch-tool-"   # 走らせる場所の親のフォルダの名前の頭（tempfile.mkdtemp の prefix）
OWNER = "works-dispatch-tool pid "   # 走らせる場所の鍵の訳。後ろに作った処理の pid
KEPT_REF = "refs/company/kept-tools/"   # 消した場所の先頭の commit がどのブランチにも無いか、未コミットの変更が在ったとき、残す ref の頭（後ろに commit の id）
SAVED = "saved.json"   # 場所の隣（親の一時のフォルダ）に置く、中身を残し終えた控え（残した commit と、書きかけだったか）
LET_GO = "let-go"   # 場所の隣に置く、作った処理が片付けを終えられずに手放した印。在れば、鍵の pid を見ずに残り物とみる
TYPES: dict[str, type] = {"string": str, "boolean": bool, "array": list, "object": dict}


def find(roles: Mapping[str, Role], role_name: str, tool_name: str) -> Tool | Refused:
    """会社の形の役のツールの定義。使える物が見つからなければ訳。"""
    the_role = roles.get(role_name)
    if the_role is None:
        return Refused(f"役「{role_name}」が会社の形に無い（在る役: {'、'.join(roles) or 'なし'}）")
    tool = next((t for t in the_role.get("tools") or [] if t["name"] == tool_name), None)
    if tool is None:
        names = "、".join(t["name"] for t in the_role.get("tools") or []) or "なし"
        return Refused(f"役「{role_name}」にツール「{tool_name}」が無い（在るツール: {names}）")
    unchecked = schema_problems(tool["inputSchema"])
    if unchecked:   # 書いた制約が黙って効かないまま走らせない
        return Refused(f"役「{role_name}」のツール「{tool_name}」の inputSchema の {', '.join(unchecked)} は入力の検査が確かめないので走らせない。"
                       f"使えるのは {', '.join(sorted(SCHEMA_KEYS))} と、各鍵の {', '.join(sorted(PROPERTY_KEYS))}")
    return tool


def _typed(value: object, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "null":
        return value is None
    want = TYPES.get(kind)
    return want is None or isinstance(value, want)


# check_input が確かめる inputSchema の keyword。ここに無い keyword（enum・pattern・minimum など）を書いたツールは、書いた制約が
# 黙って効かないので、会社の形を読むとき（roleload._tools）に外す。JSON Schema の検査の全部は標準ライブラリに無く、要るのは
# 鍵の有る無しと型だけなので、自作の検査を広げず、受ける keyword を絞る
SCHEMA_KEYS = {"type", "properties", "required", "additionalProperties", "title", "description", "$schema"}
PROPERTY_KEYS = {"type", "description", "title"}


def schema_problems(schema: Mapping[str, object]) -> list[str]:
    """inputSchema のうち check_input が確かめない書き方の並び（空なら全部確かめる）。"""
    out = [f"keyword {k}" for k in schema if k not in SCHEMA_KEYS]
    req = schema.get("required", [])
    if not (isinstance(req, list) and all(isinstance(k, str) for k in req)):
        out.append("required（文字列の並び）")
    if not isinstance(schema.get("additionalProperties", True), bool):
        out.append("additionalProperties（true か false）")
    props = schema.get("properties", {})
    if not isinstance(props, dict):
        return out + ["properties（表）"]
    known = set(TYPES) | {"integer", "number", "null"}
    for name, p in props.items():
        if not isinstance(p, dict):
            out.append(f"properties.{name}（表）")
            continue
        out += [f"properties.{name} の keyword {k}" for k in p if k not in PROPERTY_KEYS]
        kind = p.get("type")
        kinds = kind if isinstance(kind, list) else [kind] if kind is not None else []
        if not all(isinstance(x, str) and x in known for x in kinds):
            out.append(f"properties.{name} の type（{'・'.join(sorted(known))} のどれか）")
    return out


def check_input(schema: ToolSchema, value: object) -> list[str]:
    """入力がツールの inputSchema に合わない訳の並び（空なら合う）。"""
    if not isinstance(value, dict):
        return ["入力が JSON の物（{...}）で無い"]
    out = [f"要る鍵 {k} が無い" for k in schema.get("required") or [] if k not in value]
    props = schema.get("properties") or {}
    if schema.get("additionalProperties") is False:
        out += [f"知らない鍵 {k}" for k in value if k not in props]
    for k, v in value.items():
        kind = (props.get(k) or {}).get("type")
        kinds = kind if isinstance(kind, list) else [kind] if kind else []
        if kinds and not any(_typed(v, x) for x in kinds):
            out.append(f"鍵 {k} の型が {'・'.join(kinds)} で無い")
    return out


def base(env: Mapping[str, str] | None = None, home: str | None = None) -> str:
    """ツールを走らせる場所を作る親のフォルダ: <XDG_CACHE_HOME>/works-dispatch/tools（XDG_CACHE_HOME が無いか絶対のパスでなければ
    ~/.cache。XDG Base Directory の決まりのとおり）。場所は origin の既定のブランチの中身を全部出すので大きい（2026-12-23 の my_notes で約 0.7 GB）。
    一時のフォルダ（TMPDIR・/tmp）はメモリの上の tmpfs のことがあり、数個で埋まるので使わない。読む口。"""
    env = os.environ if env is None else env
    cache = env.get("XDG_CACHE_HOME") or ""
    if not os.path.isabs(cache):
        cache = os.path.join(home or os.path.expanduser("~"), ".cache")
    return os.path.join(cache, "works-dispatch", "tools")


@contextlib.contextmanager
def place(root: str, g: Git, parent: str | None = None, paths: Sequence[str] = ()) -> Iterator[tuple[str, str | None]]:
    """ツールを走らせる場所: origin の既定のブランチ（会社の形を読むのと同じ ref）の中身を、一時の worktree に出したもの。代表の clone の
    作業ツリーは、持ち主がほかのブランチを開いていることがあり、そのブランチにツールの台本が在るとは限らないため。origin/HEAD が無ければ
    代表の clone のルート（(場所, 注記) を渡す）。作る前に、前に殺された処理が残した場所を消す（sweep）。作るのは parent（省けば base）の
    下。paths（ルートからのフォルダの並び）を渡せば、ルートのファイルとそのフォルダだけを出す。走らせ終えたら（ツールが落ちても、例外でも）settle で消す。書く口（一時の worktree を作って消す）。"""
    ref = g.origin_head(root)
    sha = g.rev(root, ref) if ref else None
    if not sha:
        yield root, "origin の既定のブランチが分からないので、代表の clone の作業ツリーで走らせた"
        return
    sweep(root, g)
    parent = parent or base()
    os.makedirs(parent, exist_ok=True)
    path = os.path.join(tempfile.mkdtemp(prefix=PREFIX, dir=parent), "tree")
    try:
        g.add_detached(root, path, sha, lock=f"{OWNER}{os.getpid()}", paths=paths)
    except BaseException:
        filex.rmtree(os.path.dirname(path))
        raise
    try:
        yield path, None
    finally:
        # 残り物を消すとき（sweep）と同じく、どのブランチにも無い先頭の commit と未コミットの変更を KEPT_REF に残してから消す。
        # 残せないか消し切れなければ、git の記録と手放した印が残り、次の sweep と --clean が続きをする
        try:
            settle({"path": path, "head": g.rev(path, "HEAD")}, g, root)
        except (g.GitError, OSError) as e:
            filex.warn(f"注記: ツールの一時の場所 {path} を片付けられずに残した（{e}）。--clean で見る")


def is_place(path: str | None) -> bool:
    """ツールを走らせる場所（place が作る一時の worktree）のパスの形か。"""
    return os.path.basename(path or "") == "tree" and os.path.basename(os.path.dirname(path or "")).startswith(PREFIX)


def leftovers(entries: Iterable[Worktree], alive: Callable[[int], bool] = procx.alive, exists: Callable[[str], bool] = os.path.exists) -> list[str]:
    """git の worktree の並び（gitx.listed_worktrees）のうち、ツールを走らせる場所で、作った処理がもう居ない物のパスの並び。
    手放した印（LET_GO）の在る物は、鍵に依らず残り物とみる（処理が居るかを確かめない Windows でも、消し残しを続きから消せる）。
    鍵の訳が OWNER と pid の物はその pid の処理が居なければ、ほかの物は親のフォルダがもう無ければ、残り物とみる。ほかの物は、鍵の無い
    物（この版より前の place が作った。この版の place は作っている途中から鍵が在る）と、ほかの訳の鍵（git が作る途中に掛ける
    initializing・人が掛けた物）。鍵の無い物を残り物とみないのは、アカウントごとに入っている版が違う間、前の版のツールが今走っている
    場所かもしれないため（2026-10-18 に my_notes で、前の版の写しのツールが走っている最中の鍵の無い場所を見た）。"""
    out = []
    for e in entries:
        if not is_place(e["path"]):
            continue
        if exists(os.path.join(os.path.dirname(e["path"]), LET_GO)):
            out.append(e["path"])
            continue
        why = e.get("locked")
        pid = why[len(OWNER):].strip() if why is not None and why.startswith(OWNER) else ""
        if pid.isascii() and pid.isdigit():
            if alive(int(pid)):
                continue
        elif exists(os.path.dirname(e["path"])):
            continue
        out.append(e["path"])
    return out


# 残り物の場所を消せなかった訳のキー（呼ぶ側は文でなくこれで比べる。文は語の置き換えで替わりうる）
GIT_FAILED = "git"   # 残すか消す git のコマンドが失敗した
IN_THE_WAY = "files"   # 中身は残したが、場所のファイルを消し切れなかった（使用中・権限が無い）


def judge(entry: ToolSpot, g: Git, root: str) -> ToolLeft:
    """残り物の場所 1 つの扱い（消す前に並べる・手で消す手順を書く口）。{path, keep, dirty, saved}。dirty は未コミットの変更か git に足して
    いないファイルが在るか（.gitignore に当たる物は数えない。読めなければ在るとみる）。在れば消す前にその中身の commit を作って残す
    （settle）。keep は、消す前に KEPT_REF に残す先頭の commit（どのブランチにも在れば None）。saved は、前の settle が中身を残し終えて
    いるか（控え SAVED が在る。keep と dirty はその控えの値で、消しかけの中身は見ない）。読む口。"""
    path, head = entry["path"], entry.get("head")
    note = filex.read_dict(os.path.join(os.path.dirname(path), SAVED))
    if note is not None:
        return {"path": path, "keep": note.get("keep"), "dirty": bool(note.get("dirty")), "saved": True}
    keep = head if head and not g.on_some_ref(root, head) else None
    return {"path": path, "keep": keep, "dirty": os.path.isdir(path) and not g.is_clean(path), "saved": False}


def settle(entry: ToolSpot, g: Git, root: str) -> ToolLeft:
    """場所 1 つを、中身を残してから消す: 未コミットの変更が在れば先頭の commit の上にその中身の commit を作り（gitx.save_changes。
    親を辿れば先頭の commit も残る）、無ければどのブランチにも無い先頭の commit を、KEPT_REF の下に残してから、場所と git の worktree の
    記録と親の一時のフォルダを消す。judge に、残した commit（keep。残さなければ None）を入れた物を返す。書く口。
    中身を残せなければ GitError で、消さない。中身を消し切れなければ OSError。どちらも git の記録は残り、手放した印（LET_GO）を置くので、
    sweep と --clean がまた見つけて続きをする。git の記録は、中身が消え切ってから消す。git worktree remove に中身ごと消させると、git は
    中身を消し切れなくても記録を消す（git の builtin/worktree.c の remove_worktree の "continue on even if ret is non-zero"）ので、
    残った場所をどこからも辿れなくなる。"""
    try:
        got = judge(entry, g, root)
        if not got["saved"]:
            _save(got, g, root)
        if not filex.rmtree(entry["path"]):
            raise OSError("中身を消し切れない（ほかの処理が使っているか、消す権限が無い）"
                          + (f"。残す物は {KEPT_REF}{got['keep']} に残した" if got["keep"] else ""))
        g.remove_detached(root, entry["path"])
    except (g.GitError, OSError):
        _put_beside(entry["path"], LET_GO, "")
        raise
    filex.rmtree(os.path.dirname(entry["path"]))
    return got


def _save(got: ToolLeft, g: Git, root: str) -> None:
    """judge の返した場所の中身を KEPT_REF に残し、残した commit を got の keep に入れて、控え（SAVED）を書く。"""
    if got["dirty"]:
        got["keep"] = g.save_changes(got["path"], f"works-dispatch: ツールの一時の場所 {got['path']} に残った変更（消す前に残した）")
    if got["keep"]:
        g.keep_commit(root, KEPT_REF + got["keep"], got["keep"])
    _put_beside(got["path"], SAVED, json.dumps({"keep": got["keep"], "dirty": got["dirty"]}))


def _put_beside(path: str, name: str, text: str) -> None:
    """場所 path の隣（親の一時のフォルダ）に、控えか印のファイルを置く。フォルダがもう無ければ作らない（ほかの処理が片付け終えた後に
    作り直すと、git の記録の無いフォルダが残り、誰も消さない）。書けなくても（ディスクが満杯など）片付けは止めない。そのとき消し残しが
    出ると、続きは鍵の pid と場所の中身だけで決まり、機械が消せずに --clean の並びに残ることがある（中身は KEPT_REF に在る）。"""
    with contextlib.suppress(OSError), open(os.path.join(os.path.dirname(path), name), "w", encoding="utf-8") as f:
        f.write(text)


def sweep(root: str, g: Git, alive: Callable[[int], bool] = procx.alive) -> tuple[list[ToolLeft], list[tuple[str, str, str]]]:
    """leftovers を settle で消す。(消した settle の並び, 消せなかった (パス, 訳のキー〔GIT_FAILED・IN_THE_WAY〕, 人向けの訳) の並び)。書く口。"""
    done, failed = [], []
    entries = g.listed_worktrees(root)
    stale = set(leftovers(entries, alive))
    for e in (e for e in entries if e["path"] in stale):
        try:
            done.append(settle(e, g, root))
        except g.GitError as err:
            failed.append((e["path"], GIT_FAILED, str(err)))
        except OSError as err:
            failed.append((e["path"], IN_THE_WAY, str(err)))
    return done, failed


def tail(text: str | None, lines: int = TAIL_LINES) -> str:
    return "\n".join((text or "").rstrip().splitlines()[-lines:])


def label(tool: Tool) -> str:
    return tool.get("title") or tool["name"]


def miss_text(role_name: str, tool: Tool, value: object, code: int, out_tail: str) -> str:
    """片づかなかったツールの仕事を、AI の部署へのタスクに変えた本文。"""
    return (f"機械のツール「{label(tool)}」（{role_name}/{tool['name']}）が片づけられなかった（終了の値 {code}）。\n\n"
            f"入力: {json.dumps(value, ensure_ascii=False)}\n\nツールの出力の終わり:\n```\n{out_tail}\n```\n\n"
            "この入力の仕事を進める。")


def miss_title(role_name: str, tool_name: str) -> str:
    """片づかなかったツールの仕事を回すタスクの題（「ツール <役>/<name> が片づけられなかった仕事」。ログの行の title）。人が読む字なので、
    ツールが自分の回したタスクを見分けるのには使わない（見分けるのは handed_asks）。"""
    return f"ツール {role_name}/{tool_name} が片づけられなかった仕事"


def handed_asks(rows: Iterable[LogRow], tool_name: str) -> set[str]:
    """ログの行から、ツール tool_name が片づかずに回したタスク番号の集まり。calls.invoke が回す前に書く外れの行（kind miss）の tool と
    ask で見る（題は人が読む字なので読まない。docs/standards/machine-readable-values.md の決まり 1・3）。役の名前は見ない（役の名前を
    替えても、前の名前で回したタスクを同じツールの物と数える）。同じ入力の打ち直しで回さなかった外れ（rerun_of）は ask を持たないので
    数えない。タスクの行を書く前に落ちた外れの番号も入る（タスクの行の無いタスク番号。tests/ci-watch.py は渡し損ねに数える）。"""
    return {r["ask"] for r in rows if r.get("kind") == "miss" and r.get("tool") == tool_name and isinstance(r.get("ask"), str) and r["ask"]}


def auto_name(role_name: str, tool: Tool) -> str:
    """回す先の部署を自動で立てるときの名前（「<ツールを持つ役>：<ツールの title、無ければ name>」）。"""
    return f"{role_name}：{label(tool)}"


def auto_branch(tool: Tool, ask_id: AskId) -> str:
    """回す先の部署を自動で立てるときのブランチ（work/<ツールの name を英小文字にし、英数字でない字を - にした物>-<タスク番号の末尾 6 字>）。"""
    slug = re.sub(r"-+", "-", re.sub(r"[^a-z0-9]", "-", tool["name"].lower())).strip("-") or "tool"
    return f"work/{slug}-{ask_id[-6:]}"
