"""部署の属性（worktree ごとの git の設定 company.<名前>）を読む・書く。gitx.py が名前を出し直す口の一部。

読む（worktree_attrs・shape_attrs・継いだ物 inherited*・前の名前 former_names）と書く（enable_worktree_config・set_worktree_attr・
unset_worktree_attr・drop_copied_attrs）だけを持つ。ブランチや commit を読む git の口は gitx.py。
"""

import json
import os
import time

import filex
import gitcore


ATTR = "company."


# 部署の寿命（属性 company.lifecycle の値）。always の部署は片付けで畳まず、畳む部署はタスクを済ませたら畳む（会社の形の設計 4.10 の 1）
PERSISTENT, EPHEMERAL = "persistent", "ephemeral"


# 属性を書いた worktree の id（git の worktree の管理の場所 .git/worktrees/<id> の <id>。本社〔代表の clone〕は "."）。部署の属性を
# 書くとき（provision.mark）に一緒に書き、読むとき（worktree_attrs）に、git が値を読んだ config.worktree のパスから分かる worktree の id と違えば写しとみて空として読む
OWN_ID = "worktree-id"


MAIN_ID = "."


# --desk だけが本社に書く属性（窓口の会話の処理の番号）。--desk はブランチの worktree で止まる（reorg.desk）ので、本社でない worktree に
# 在れば、本社から写ったか前の版が残した物
DESK_ONLY = "pid"


def _id_of(admin):
    """worktree の管理の場所（git の git-dir）から、その worktree の id。管理の場所の中に commondir（共通の場所を指すファイル）が
    在るのは linked の worktree だけで、本社の .git には無い。"""
    return os.path.basename(os.path.normpath(admin)) if os.path.isfile(os.path.join(admin, "commondir")) else MAIN_ID


def worktree_id(cwd, runner=gitcore.default_runner):
    """その worktree の id（OWN_ID に書く値）。読めなければ None。"""
    admin = gitcore.run_git(cwd, ["rev-parse", "--absolute-git-dir"], runner)
    return _id_of(admin) if admin else None


def _read_attrs(cwd, runner):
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


def copy_of(attrs, here):
    """読んだ属性が、ほかの worktree から git の worktree add で写った物か: 書いた worktree の id OWN_ID が、値を読んだ config.worktree の
    worktree の id と違うか、本社でない worktree の窓口の属性（DESK_ONLY を持つ）で id が無い。id を書く前の版の本社から写った窓口の属性が、
    guided-resolver の本社でない worktree 2 か所に残っていた。処理の番号が使い回されると、そこで起きた会話が --desk の会話と同じ処理と
    見られて窓口の席に座りうる（my_notes のタスク 20261019-210027-55dd62）。id の在る物は読む（前の版で立てた部署に、本社から写った
    DESK_ONLY だけが残ることがある。部署の属性を書くたびに id も書くので、部署は id を持つ）。"""
    if here is None:
        return False
    if attrs.get(OWN_ID):
        return attrs[OWN_ID] != here
    return here != MAIN_ID and bool(attrs.get(DESK_ONLY))


def worktree_attrs(cwd, runner=gitcore.default_runner, copies=False):
    """その worktree の git の設定 company.<名前> を {名前: 値} で（名前は git が小文字にそろえる）。
    extensions.worktreeConfig が入っていない・属性が無い・読めないときは空。
    属性の worktree の id（OWN_ID）が値を読んだ config.worktree の worktree の id と違えば、git の worktree add が別の worktree の属性を写した物なので、空として
    読む（copies が真なら、写しもそのまま返す。写しを消す側〔add_detached〕が使う）。git は extensions.worktreeConfig のとき、作った
    元の worktree の config.worktree を新しい worktree に写す。部署が自分の作業場から試しの一時の worktree を切ると、部署の属性が全部
    そのまま載り、名前で部署を探す --move・--ask・--land が「同じ名前の部署が 2 つ以上ある」で止まった（2026-10-19、説明書の部署の
    value-rules を回す一時の worktree。タスク番号 7d0ac0）。id を書く前の版で書いた属性（OWN_ID が無い）は今までどおり読む（窓口の属性は除く。copy_of）。
    返す属性に OWN_ID は含めない。"""
    return shape_attrs(*_read_attrs(cwd, runner), copies=copies)


def shape_attrs(attrs, here, copies=False):
    """読んだ属性（{名前: 値}、値を読んだ config.worktree の worktree の id）を、worktree_attrs の返す形にする（写しを空と読む・OWN_ID を外す）。
    git を起動しない（試験の git の偽物も同じ決め方で読む）。"""
    attrs = dict(attrs)
    if not copies and copy_of(attrs, here):
        return {}
    attrs.pop(OWN_ID, None)   # 読む側だけが見る印なので、呼ぶ側には渡さない（属性を写し直す --reorg などが、ほかの場所の id を書かない）
    return attrs


def former_names(attrs, strict=False):
    """部署の前の名前の並び（属性 company.former-names。--reorg と --desk が名前を替えたときに JSON の並びで書く）。
    読めない（JSON でない・空でない文字列の並びでない）とき、strict なら AttrError（書き足す道が、空として上書きして前の名前を
    消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.get("former-names") or "[]"
    try:
        got = json.loads(raw)
        ok = isinstance(got, list) and all(isinstance(n, str) and n for n in got)
    except ValueError:
        ok = False
    if ok:
        return got
    why = f"部署 {attrs.get('name') or '?'} の属性 company.former-names が空でない文字列の JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitcore.AttrError(why + "。git config --worktree company.former-names で直してから打ち直す")
    filex.warn(f"注記: {why}。前の名前は無いものとして読んだ")
    return []


INHERITED = "inherited"   # 部署の属性: --handover で継いだ物の JSON の並び。1 件は {id, from, names〔宛先の並び〕, place, session, since, desk}


def inherited(attrs):
    """部署の属性 company.inherited の並び（継いだ物）。読めない物は標準エラーに知らせて外す。"""
    raw = attrs.get(INHERITED) or "[]"
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if not isinstance(got, list):
        filex.warn(f"注記: 部署 {attrs.get('name') or '?'} の属性 company.{INHERITED} が JSON の並びでない（{raw[:120]}）。継いだ物は無いものとして読んだ")
        return []
    return [x for x in got if isinstance(x, dict) and isinstance(x.get("names"), list) and isinstance(x.get("since"), int)]


def inherited_since(attrs):
    """待ち受けに渡す {宛先: 位置}: 継いだ宛先は、ログのその位置より後の行だけを自分宛てと見る。同じ宛先を 2 度継いだら後の位置。"""
    out = {}
    for x in inherited(attrs):
        for to in x["names"]:
            if isinstance(to, str):
                out[to] = max(out.get(to, 0), x["since"])
    return out


def inherited_names(attrs):
    """継いだ名前（会社を外した物）の並び。"""
    return list(dict.fromkeys(to.partition("/")[2] or to for x in inherited(attrs) for to in x["names"] if isinstance(to, str)))


def inherited_desk(attrs):
    """本社の窓口を継いだ部署か（継いだ物のどれかが desk）。"""
    return any(x.get("desk") for x in inherited(attrs))


def enable_worktree_config(source, runner=gitcore.default_runner):
    """元の clone に extensions.worktreeConfig = true を入れる（部署ごとの設定を使う前提）。書く口。
    already（もう入っている）・enabled（入れた）のどちらか。git の文書は、入れる前に共通の設定の core.bare と core.worktree を
    元の clone の config.worktree へ移すよう求めている。そのどちらかが共通の設定に在れば入れずに GitError（移すのは持ち主）。"""
    if (gitcore.run_git(source, ["config", "--local", "--type=bool", "--get", "extensions.worktreeConfig"], runner) or "") == "true":
        _rerere(source, runner)
        return "already"
    moved = [k for k in ("core.bare", "core.worktree")
             if gitcore.run_git(source, ["config", "--local", "--get", k], runner) not in (None, "false")]
    if moved:
        raise gitcore.GitError(f"{source} の共通の設定に {', '.join(moved)} が有るので extensions.worktreeConfig を入れない"
                       "（git help worktree の CONFIGURATION FILE のセクションのとおり、先に元の clone の config.worktree へ移す）")
    _rerere(source, runner)
    gitcore.must(["git", "-C", source, "config", "--local", "extensions.worktreeConfig", "true"], runner)
    return "enabled"


def _rerere(source, runner):
    """前に手で解いたぶつかりを git に覚えさせる（--land のリベースが使い直す。git rerere）。持ち主がどこか（local・global・
    system）に値を書いていれば替えない。"""
    for key in ("rerere.enabled", "rerere.autoUpdate"):
        if gitcore.run_git(source, ["config", "--get", key], runner) is None:
            gitcore.run_git(source, ["config", "--local", key, "true"], runner)


# 部署の属性を書く git config が、ほかの処理の書いている間の鍵（config.worktree.lock）で断ったときに打ち直す回数と間（秒）。部署を
# 立てた直後は、起動した会話のフック（待ち受けなど）が同じ config.worktree に書き、--task が会話の id を書くのとぶつかる。git config は
# 鍵を待たずに「could not lock config file」で断る（2026-10-20、works-factory：PIN を作り直し後の main へ上げる。company.session が
# 書かれず、--done も --retire も断った）
CONFIG_LOCKED = "could not lock config file"


CONFIG_TRIES = 20


CONFIG_PAUSE = 0.1


def _config_write(argv, runner, ok=(0,), pause=time.sleep):
    """設定を書く git config を打ち、鍵で断られたら打ち直す（最初の 1 回を含めて CONFIG_TRIES 回まで打つ）。ok の外の終了の値なら GitError。"""
    for i in range(CONFIG_TRIES):
        p = runner(argv, env={**os.environ, "LC_ALL": "C"})   # 断りの文を英語で読む（訳された git でも鍵と見分ける）
        if p.returncode in ok or CONFIG_LOCKED not in (p.stderr or "") or i == CONFIG_TRIES - 1:
            break
        pause(CONFIG_PAUSE)
    if p.returncode not in ok:
        raise gitcore.GitError(f"{' '.join(argv[:4])}: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout.strip()


def unset_worktree_attr(cwd, name, runner=gitcore.default_runner):
    """その worktree の git の設定 company.<名前> を消す。書く口。もともと無ければ何もしない（git config は終了の値 5 を返す）。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", "--unset", f"{ATTR}{name}"], runner, ok=(0, 5))


def drop_copied_attrs(cwd, runner=gitcore.default_runner):
    """その worktree の company.* が、ほかの worktree から写った物（worktree_attrs が空と読む物）なら、丸ごと消す。書く口。
    消したら真。写しの上に属性を書くと、書いた id が写しの残りまでこの worktree の物に見せる（provision.mark が書く前に呼ぶ）。"""
    if not copy_of(*_read_attrs(cwd, runner)):
        return False
    _config_write(["git", "-C", cwd, "config", "--worktree", "--remove-section", "company"], runner)
    return True


def set_worktree_attr(cwd, name, value, runner=gitcore.default_runner):
    """その worktree の git の設定 company.<名前> に値を書く（同じ値なら同じ結果）。書く口。"""
    _config_write(["git", "-C", cwd, "config", "--worktree", f"{ATTR}{name}", value], runner)
