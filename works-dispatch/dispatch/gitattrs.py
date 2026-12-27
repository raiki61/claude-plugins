"""部署の属性（worktree ごとの git の設定 company.<名前>）を読む・書く。gitx.py が名前を出し直す口の一部。

読む（worktree_attrs・shape_attrs・継いだ物 inherited*・前の名前 former_names）と書く（enable_worktree_config・set_worktree_attr・
unset_worktree_attr・drop_copied_attrs）だけを持つ。ブランチや commit を読む git の口は gitx.py。
"""

from __future__ import annotations

import json
import os
import time
import typing

from kit import filex
import deptattrs
import gitcore

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Container, Mapping, Sequence
    from kit.cmdrun import Runner
    from porttypes import Inherited


ATTR = "company."


# 部署の寿命（属性 company.lifecycle の値）。always の部署は片付けで畳まず、畳む部署はタスクを済ませたら畳む（会社の形の設計 4.10 の 1）
PERSISTENT, EPHEMERAL = "persistent", "ephemeral"


# 属性を書いた worktree の id（git の worktree の管理の場所 .git/worktrees/<id> の <id>。本社〔代表の clone〕は "."）。部署の属性を
# 書くとき（provision.mark）に一緒に書き、読むとき（worktree_attrs）に、git が値を読んだ config.worktree のパスから分かる worktree の id と違えば写しとみて空として読む
OWN_ID = "worktree-id"


MAIN_ID = "."


# --desk だけが本社に書く属性（窓口の会話の処理の番号）。--desk はブランチの worktree で止まる（desks.desk）ので、本社でない worktree に
# 在れば、本社から写ったか前の版が残した物
DESK_ONLY = "pid"


def _id_of(admin: str) -> str:
    """worktree の管理の場所（git の git-dir）から、その worktree の id。管理の場所の中に commondir（共通の場所を指すファイル）が
    在るのは linked の worktree だけで、本社の .git には無い。"""
    return os.path.basename(os.path.normpath(admin)) if os.path.isfile(os.path.join(admin, "commondir")) else MAIN_ID


def worktree_id(cwd: str, runner: Runner = gitcore.default_runner) -> str | None:
    """その worktree の id（OWN_ID に書く値）。読めなければ None。"""
    admin = gitcore.run_git(cwd, ["rev-parse", "--absolute-git-dir"], runner)
    return _id_of(admin) if admin else None


def _read_attrs(cwd: str, runner: Runner) -> tuple[dict[str, str], str | None]:
    """その worktree の company.* を ({名前: 値}, 値を読んだ config.worktree のパスから分かる worktree の id) で。パスは --show-origin（linked の worktree なら
    絶対のパスの .git/worktrees/<id>/config.worktree、本社なら -C で中のフォルダを指しても相対のパスの .git/config.worktree）から。
    読めなければ ({}, None)。
    -z で読む（1 件は「file:パス NUL 鍵 改行 値 NUL」。-z 無しの「鍵 空白 値 改行」は、改行を含む値〔--wait の訳など〕で次の行を別の鍵と読む）。"""
    p = runner(["git", "-C", cwd, "config", "--worktree", "--show-origin", "-z", "--get-regexp", r"^company\."])
    attrs = {}
    origin = None
    items = (p.stdout or "").split("\0") if p.returncode == 0 else []
    for where, item in zip(items[0::2], items[1::2]):
        origin = origin or where
        key, _, value = item.partition("\n")
        if key.startswith(ATTR):
            attrs[key[len(ATTR):]] = value
    if not (origin and origin.startswith("file:")):
        return attrs, None
    here = origin[len("file:"):]
    return attrs, _id_of(os.path.dirname(here)) if os.path.isabs(here) else MAIN_ID


def copy_of(attrs: Mapping[str, str], here: str | None) -> bool:
    """読んだ属性が、ほかの worktree から git の worktree add で写った物か: 書いた worktree の id OWN_ID が、値を読んだ config.worktree の
    worktree の id と違うか、本社でない worktree の窓口の属性（DESK_ONLY を持つ）で id が無い。id を書く前の版の本社から写った窓口の属性が、
    example-app の本社でない worktree 2 か所に残っていた。処理の番号が使い回されると、そこで起きた会話が --desk の会話と同じ処理と
    見られて窓口の席に座りうる（my_notes のタスク 20261019-210027-55dd62）。id の在る物は読む（前の版で立てた部署に、本社から写った
    DESK_ONLY だけが残ることがある。部署の属性を書くたびに id も書くので、部署は id を持つ）。"""
    if here is None:
        return False
    if attrs.get(OWN_ID):
        return attrs[OWN_ID] != here
    return here != MAIN_ID and bool(attrs.get(DESK_ONLY))


def worktree_attrs(cwd: str, runner: Runner = gitcore.default_runner, copies: bool = False) -> dict[str, str]:
    """その worktree の git の設定 company.<名前> を {名前: 値} で（名前は git が小文字にそろえる）。
    extensions.worktreeConfig が入っていない・属性が無い・読めないときは空。
    属性の worktree の id（OWN_ID）が値を読んだ config.worktree の worktree の id と違えば、git の worktree add が別の worktree の属性を写した物なので、空として
    読む（copies が真なら、写しもそのまま返す。写しを消す側〔add_detached〕が使う）。git は extensions.worktreeConfig のとき、作った
    元の worktree の config.worktree を新しい worktree に写す。部署が自分の作業場から試しの一時の worktree を切ると、部署の属性が全部
    そのまま載り、名前で部署を探す --move・--ask・--land が「同じ名前の部署が 2 つ以上ある」で止まった（2026-10-19、説明書の部署の
    value-rules を回す一時の worktree。タスク番号 7d0ac0）。id を書く前の版で書いた属性（OWN_ID が無い）は今までどおり読む（窓口の属性は除く。copy_of）。
    返す属性に OWN_ID は含めない。"""
    return shape_attrs(*_read_attrs(cwd, runner), copies=copies)


def shape_attrs(attrs: Mapping[str, str], here: str | None, copies: bool = False) -> dict[str, str]:
    """読んだ属性（{名前: 値}、値を読んだ config.worktree の worktree の id）を、worktree_attrs の返す形にする（写しを空と読む・OWN_ID を外す）。
    git を起動しない（試験の git の偽物も同じ決め方で読む）。"""
    attrs = dict(attrs)
    if not copies and copy_of(attrs, here):
        return {}
    attrs.pop(OWN_ID, None)   # 読む側だけが見る印なので、呼ぶ側には渡さない（属性を写し直す --reorg などが、ほかの場所の id を書かない）
    return attrs


def former_names(attrs: deptattrs.Attrs, strict: bool = False) -> list[str]:
    """部署の前の名前の並び（属性 company.former-names。--reorg と --desk が名前を替えたときに JSON の並びで書く）。
    読めない（JSON でない・空でない文字列の並びでない）とき、strict なら AttrError（書き足す道が、空として上書きして前の名前を
    消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.former_names or "[]"
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if isinstance(got, list) and all(isinstance(n, str) and n for n in got):
        return got
    why = f"部署 {attrs.name or '?'} の属性 company.former-names が空でない文字列の JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitcore.AttrError(why + "。git config --worktree company.former-names で直してから打ち直す")
    filex.warn(f"注記: {why}。前の名前は無いものとして読んだ")
    return []


INHERITED = "inherited"   # 部署の属性: --handover で継いだ物の JSON の並び。1 件は {id, from, names〔宛先の並び〕, place, session, since, desk}


def _is_inherited(x: object) -> typing.TypeGuard[Inherited]:
    """継いだ物の 1 件の形（names の並びと、ログの位置 since を持つ）か。"""
    return isinstance(x, dict) and isinstance(x.get("names"), list) and isinstance(x.get("since"), int)


def inherited(attrs: deptattrs.Attrs) -> list[Inherited]:
    """部署の属性 company.inherited の並び（継いだ物）。読めない物は標準エラーに知らせて外す。"""
    raw = attrs.inherited or "[]"
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if not isinstance(got, list):
        filex.warn(f"注記: 部署 {attrs.name or '?'} の属性 company.{INHERITED} が JSON の並びでない（{raw[:120]}）。継いだ物は無いものとして読んだ")
        return []
    return [x for x in got if _is_inherited(x)]


def inherited_since(attrs: deptattrs.Attrs) -> dict[str, int]:
    """待ち受けに渡す {宛先: 位置}: 継いだ宛先は、ログのその位置より後の行だけを自分宛てと見る。同じ宛先を 2 度継いだら後の位置。"""
    out: dict[str, int] = {}
    for x in inherited(attrs):
        for to in x["names"]:
            if isinstance(to, str):
                out[to] = max(out.get(to, 0), x["since"])
    return out


def inherited_names(attrs: deptattrs.Attrs) -> list[str]:
    """継いだ名前（会社を外した物）の並び。"""
    return list(dict.fromkeys(to.partition("/")[2] or to for x in inherited(attrs) for to in x["names"] if isinstance(to, str)))


def inherited_desk(attrs: deptattrs.Attrs) -> bool:
    """本社の窓口を継いだ部署か（継いだ物のどれかが desk）。"""
    return any(x.get("desk") for x in inherited(attrs))


def enable_worktree_config(source: str, runner: Runner = gitcore.default_runner) -> str:
    """元の clone に extensions.worktreeConfig = true を入れ、その前提の形を保つ（部署ごとの設定を使う前提）。書く口。部署を立てる
    たびに呼ぶ。already（もう入っている）・enabled（入れた）のどちらか。
    git の文書（git help worktree の CONFIGURATION FILE のセクション）は、この拡張を使うリポジトリでは共通の設定に core.worktree と
    core.bare = true を置かず、元の clone の config.worktree へ移すよう求めている。共通の設定に在ると、拡張の下では全部の worktree が
    その値を継ぎ、部署の作業場が bare に見えて git status が断られる。入れる前に限らず毎回見て、在れば移す（_move_shared）。
    入れた後に共通の設定へ書き足されても、次に部署を立てるときに直る（部署の作業場〔linked worktree〕の中で git が渡す GIT_DIR
    〔コミットのフックの中など。指すのは .git/worktrees/<名前>〕を継いだまま、別の場所で git init を打つと、git は元の clone の共通の
    設定に core.bare = true を書く。元の clone の .git を指す GIT_DIR では false を書く。2026-12-15 に git 2.43.0 で確かめた）。"""
    _move_shared(source, runner)
    _rerere(source, runner)
    if (gitcore.run_git(source, ["config", "--local", "--type=bool", "--get", "extensions.worktreeConfig"], runner) or "") == "true":
        return "already"
    gitcore.must(["git", "-C", source, "config", "--local", "extensions.worktreeConfig", "true"], runner)
    return "enabled"


# 共通の設定に置かず、元の clone の config.worktree に置く設定と、共通に置いてよい値（None は、どの値も置かない）。git help worktree の
# CONFIGURATION FILE のセクションの「core.worktree should never be shared」「core.bare should not be shared if the value is core.bare=true」。
# 値は (共通に置いてよい値, 読むときの git config の型の引数)。core.bare は yes・1 なども真なので、型を付けて true・false にそろえて読む
UNSHARED = {"core.worktree": (None, []), "core.bare": ("false", ["--type=bool"])}


def _move_shared(source: str, runner: Runner) -> None:
    """共通の設定に在る UNSHARED の値を、元の clone の config.worktree へ移す。元の clone の側に同じ設定が既に在ればそちらを残す。
    元の clone から見た値は移す前と同じで、ほかの worktree だけが共通の値を継がなくなる。先に書いてから共通の側を消す（途中で
    止まっても値は消えない）。書けなければ GitError。"""
    common = gitcore.run_git(source, ["rev-parse", "--path-format=absolute", "--git-common-dir"], runner)
    if not common:
        raise gitcore.GitError(f"{source} の共通の .git の場所が読めない")
    own = os.path.join(common, "config.worktree")
    for key, (shareable, typed) in UNSHARED.items():
        value = gitcore.run_git(source, ["config", "--local", *typed, "--get", key], runner)
        if value is None or value == shareable:
            continue
        if gitcore.run_git(source, ["config", "--file", own, "--get", key], runner) is None:
            _config_write(["git", "-C", source, "config", "--file", own, key, value], runner)
        _config_write(["git", "-C", source, "config", "--local", "--unset-all", key], runner)


def _rerere(source: str, runner: Runner) -> None:
    """前に手で解いたぶつかりを git に覚えさせる（--land のリベースが使い直す。git rerere）。持ち主がどこか（local・global・
    system）に値を書いていれば替えない。"""
    for key in ("rerere.enabled", "rerere.autoUpdate"):
        if gitcore.run_git(source, ["config", "--get", key], runner) is None:
            gitcore.run_git(source, ["config", "--local", key, "true"], runner)


# 部署の属性を書く git config が、ほかの処理の書いている間の鍵（config.worktree.lock）で断ったときに打ち直す回数と間（秒）。同じ
# config.worktree には、部署の会話のフック（待ち受けなど）と dispatch の各コマンドが別々の処理から書く。git config は鍵を待たずに
# 「could not lock config file」で断るので、属性の書き込みはどれも鍵の断りだけを打ち直す（ほかの断りは打ち直さずに GitError）
CONFIG_LOCKED = "could not lock config file"


CONFIG_TRIES = 20


CONFIG_PAUSE = 0.1


def _config_write(argv: Sequence[str], runner: Runner, ok: Container[int] = (0,), pause: Callable[[float], object] = time.sleep) -> str:
    """設定を書く git config を打ち、鍵で断られたら打ち直す（最初の 1 回を含めて CONFIG_TRIES 回まで打つ）。ok の外の終了の値なら GitError。"""
    for i in range(CONFIG_TRIES):
        p = runner(argv, env={**os.environ, "LC_ALL": "C"})   # 断りの文を英語で読む（訳された git でも鍵と見分ける）
        if p.returncode in ok or CONFIG_LOCKED not in (p.stderr or "") or i == CONFIG_TRIES - 1:
            break
        pause(CONFIG_PAUSE)
    if p.returncode not in ok:
        raise gitcore.GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def unset_worktree_attr(cwd: str, name: str, runner: Runner = gitcore.default_runner) -> None:
    """その worktree の git の設定 company.<名前> を消す。書く口。もともと無ければ何もしない（git config は終了の値 5 を返す）。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", "--unset", f"{ATTR}{name}"], runner, ok=(0, 5))


def drop_copied_attrs(cwd: str, runner: Runner = gitcore.default_runner) -> bool:
    """その worktree の company.* が、ほかの worktree から写った物（worktree_attrs が空と読む物）なら、丸ごと消す。書く口。
    消したら真。写しの上に属性を書くと、書いた id が写しの残りまでこの worktree の物に見せる（provision.mark が書く前に呼ぶ）。"""
    if not copy_of(*_read_attrs(cwd, runner)):
        return False
    _config_write(["git", "-C", cwd, "config", "--worktree", "--remove-section", "company"], runner)
    return True


def set_worktree_attr(cwd: str, name: str, value: str, runner: Runner = gitcore.default_runner) -> None:
    """その worktree の git の設定 company.<名前> に値を書く（同じ値なら同じ結果）。書く口。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", f"{ATTR}{name}", value], runner)
