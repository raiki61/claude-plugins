"""coldread-gate.py の部品: 書いた文書の記録(docs-record)。Bash が走る前の変更一覧の控え(docs_snapshot)・走った後の差と
書いた役の commit からの拾い・並べた役の書き分け・待ちの一覧への書き足しを持つ。読まない・止めない。"""
import json
import os
import re
import stat
import time

from coldread_lib import git_bytes, git_text, locked, read_dict, replace_text, safe_name
from coldread_common import _lost
from coldread_doc_state import DOC_DIR, DOC_EXTS, DOC_PENDING_LOCK, DOC_SNAP_KEEP, docs_off, _ledger, _note, _pending, _role, _who
from coldread_doc_writes import _named, _tool_docs, _written_by_command
from coldread_doc_base import _base_dir, _base_file, _keep_base, _prune_bases, _rev_entry


# Bash・MCP のツールで書いた文書も拾う(持ち主の方針「防ぐより、ひっかける幅を増やす」)。Write・Edit の記録だけでは、
# cat > x.md <<EOF・tee・sed -i・python で書く文書が 1 本も読まれなかった。
# - Bash: 走る前(PreToolUse。投稿のゲートの main が呼ぶ)に、cwd の git の作業ツリーの変更一覧のうち文書の (mtime, 大きさ) を
#   控え、走った後(PostToolUse・PostToolUseFailure)に取り直して、増えた・変わった文書を記録に載せる。git の外と、git が
#   見ない文書(.gitignore の中)のために、中身をコマンドの字面に持つ書き込み先(ヒアドキュメント・echo・printf の行き先、
#   sed -i)も静的に拾う。ほかのコマンドの出力のリダイレクト先と cp/mv の行き先は写しなので、git の中の差からも外す(coldread_doc_writes の AUTHOR_CMDS)
# - MCP のツール: 名前が書くツールらしいもの(write・edit・create…)の入力の path のフィールドを拾う
# 同じ checkout を並行の会話が触っていると、その間の他人の書き込みも拾いうる。読むのは中身のハッシュで 1 回だけなので、
# 同じ中身を 2 つの会話が読むことは無いが、先に終わった方に指摘が返る(gates/README.md の射程)。
DOC_SNAP_DIR = os.path.join(DOC_DIR, "snap")


def _git_docs(root):
    """git の作業ツリー root の変更一覧(追跡外も含む)のうち文書 → {実パス: [mtime_ns, 大きさ]}。取れなければ None。"""
    out = git_text(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], root)
    if out is None:
        return None
    docs = {}
    for ent in out.split("\0"):
        if len(ent) < 4 or not ent[3:].lower().endswith(DOC_EXTS) or ent[:2] in UNMERGED:
            continue
        full = os.path.realpath(os.path.join(root, ent[3:]))   # porcelain のパスは作業ツリーのルートから
        try:
            st = os.stat(full)
        except OSError:  # noqa: S112
            continue   # 消された文書
        if stat.S_ISREG(st.st_mode):
            docs[full] = [st.st_mtime_ns, st.st_size]
    return docs


def _snap_file(payload):
    return os.path.join(DOC_SNAP_DIR, safe_name(str(payload.get("tool_use_id") or "")) + ".json")


# 書いた役が書いた文書と、git が作業ツリーに持ち込んだ文書(リベース・merge・pull・checkout など)を分ける。
# フックの入力はツールの入力と出力だけで、Bash が変えたファイルは載らない(公式の hooks の文書の入力のフィールド)。だから git の記録で分ける:
# HEAD の移動の記録(reflog)の 1 件ごとの見出しは、移したコマンドが書く。git commit は「commit」「commit (initial)」
# 「commit (amend)」で、merge の後の commit は「commit (merge)」、cherry-pick・rebase の途中の commit は「commit (cherry-pick)」
# 「commit (rebase)」、rebase・pull・checkout などは呼んだコマンドの名前(GIT_REFLOG_ACTION。git 2.50.1 の builtin/commit.c)。
# 書いた役の書いた物と見るのは、前の 3 つの見出しの commit が変えた文書だけにする。前(0.18.0 まで)は走る前と後の HEAD の差を
# 丸ごと拾ったので、origin/main の上にリベースするとメインブランチから入った文書 6 本まで書いた文書として読み、書いていない役に直せない
# 指摘が積もった(2026-10-16 に割り振りの部署で実測。15 本のうち 6 本)。git が作業ツリーに書くコマンド(coldread_doc_writes の GIT_TREE_CMDS)を
# 走らせたか、HEAD を commit 以外で動かしたコマンドでは、変更一覧の差も git の持ち込みと見て拾わない(字面に中身の在る書き込み先は拾う)。
# 衝突して止まった文書(変更一覧の印 UU・AA など)は、いつも拾わない。書いた役が直して git add した後に、変わった文書として拾う
# **見出しを読むのは、機械向けの形が無いから**(docs/standards/machine-readable-values.md の決まり 2 の最後)。どのコマンドが HEAD を
# 動かしたかを porcelain の形で出す口を git は持たない。見出しの「commit」「commit (amend)」などは git が訳さずに書く ASCII の語で
# (builtin/commit.c の reflog_msg。_() で囲まない)、git_bytes は LC_ALL=C で読む。知らない見出しは commit 以外の移動と見て、
# 変更一覧の差を拾わない側(書いていない文書を読まない側)に倒れる
OWN_COMMIT_MSGS = ("commit", "commit (initial)", "commit (amend)")
UNMERGED = ("DD", "AU", "UD", "UA", "DU", "AA", "UU")   # git status --porcelain の衝突の印(git-status の文書の Short Format)
REFLOG_MAX = 500   # 1 回のコマンドの間に足された移動を探す上限(長いリベースでも 1 commit に 1 件と数件)


def _reflog(root, n):
    """HEAD の移動の記録を新しい順に n 件まで [[移した先の commit, 時刻つきの位置, 見出し], …]。無い・取れなければ []。"""
    out = git_text(["log", "-g", "-n", str(n), "--date=raw", "--format=%H%x1f%gd%x1f%gs%x1e", "HEAD", "--"], root)
    rows = [r.lstrip("\n").split("\x1f") for r in (out or "").split("\x1e")]
    return [r for r in rows if len(r) == 3]


def _reflog_time(row):
    """HEAD の移動の記録の 1 件の時刻(秒)。位置は --date=raw で「HEAD@{1792183593 +0900}」。読めなければ 0。"""
    m = re.search(r"@\{(\d+)", row[1]) if row else None
    return int(m.group(1)) if m else 0


def _head_moves(snap):
    """走った間の HEAD の移動を ([(前, 後, 後の時刻, 前の時刻) — 書いた役の commit], commit 以外の移動が在ったか) に分ける。

    走る前の記録の頭(控えの reflog)より新しい分だけを見る。頭が見つからない(記録を消した・上限を超えた)ときと、
    走る前に HEAD は在ったのに記録の頭を読めなかった(git log -g の失敗・時間切れ)ときは、分けられないので commit は拾わず、
    HEAD が動いていれば commit 以外の移動が在ったと見る(メインブランチの文書を読むより、読まない側に倒す。前は後の方を
    最初の commit と取り違え、古い commit を最大 REFLOG_MAX 件まで書いた物として拾っていた)。
    """
    root, top = snap.get("root"), snap.get("reflog")
    rows = _reflog(root, REFLOG_MAX + 1)
    if top is None and not snap.get("head"):
        new, before = rows, None   # 走る前は HEAD も記録も無かった(最初の commit)
    elif top is not None and top in rows:
        new, before = rows[:rows.index(top)], top[0]
    else:
        return [], bool(rows) and rows[0][0] != snap.get("head")
    steps, other = [], False
    for k, (sha, _, msg) in enumerate(new):
        old = new[k + 1][0] if k + 1 < len(new) else before
        if msg.split(": ", 1)[0] in OWN_COMMIT_MSGS:
            steps.append((old, sha, _reflog_time(new[k]), _reflog_time(new[k + 1] if k + 1 < len(new) else top)))
        else:
            other = True
    return steps[::-1], other


# ---- 並べた役の書き分け ----
# 同じ checkout で役(同じ会話のサブエージェントどうし・親・並行の会話)が並んで動くと、ある役の Bash が走る間に、ほかの役が書いた
# 文書も変更一覧の差に出る。差で拾った物をそのまま走った役の物にしていた頃は、サブエージェント 7 本を並べた調べものの部署で、3 分
# かかる検査(python3 tools/check.py)を走らせたサブエージェントに、その間にほかの 4〜5 本が書いたノートの指摘が届き、受けた役は
# 受け持ちの外として直さずに終えた(2026-10-17 の docs.log とサブエージェントの記録で実測)。差は誰が書いたかを持たないので、二つの
# 帳面で見分ける:
# - 書いた印(DOC_CLAIMS): 記録に載せるたびに、役・文書・時刻を残す。Write・Edit・MCP のツール・字面に書き込み先の在る
#   Bash は書いた役が確かな印、差で拾って下の見分けを通った物も印にする
# - Bash の窓(DOC_WINDOWS と、走っている間の控え DOC_SNAP_DIR): 役・走り始めと終わり・字面に現れた文書の名前・
#   git commit を含むか
# 差で拾った文書は、(1) 走った間にほかの役の印が付いていれば、その役の物として外す。(2) 変わった時刻(mtime。commit で拾った
# 物は reflog の時刻)を含む窓がほかの役にも在れば、字面にその文書の名前が在る窓(commit で拾った物は git commit を含む窓)を
# 先に、次に後から走り始めた窓を選び、選んだ窓の役の物にする。同じ文書をどの役が見ても同じ窓が選ばれるので、届くのは 1 役だけ。
# 印が後から付く隙間(ほかの役の Write の後のフックが走る前に、この役が差を取った)のために、読む前にもう一度印を見て、
# 最後の印がほかの役なら読まない(最後に書いた役が読む)。
DOC_CLAIMS = os.path.join(DOC_DIR, "claims")
DOC_WINDOWS = os.path.join(DOC_DIR, "windows")
COMMIT_RE = re.compile(r"\bgit\b[^\n;&|]*\bcommit\b")


def _windows(root):
    """root で走った・走っている Bash の窓。走っている窓のうち、同じ役が後から走り始めて終えた窓が在るもの(投稿のゲートに
    止められて後のフックが来なかった控え。役が終われば _drop_snaps が消す)は外す。"""
    done = [w for w in _ledger(DOC_WINDOWS) if w.get("root") == root]
    later = {}
    for w in done:
        later[w.get("r")] = max(later.get(w.get("r"), 0), w.get("t0", 0))
    live = []
    try:
        for e in os.scandir(DOC_SNAP_DIR):
            w = None if e.name.endswith(".tmp") else read_dict(e.path)   # .tmp は書きかけの一時のファイル(replace_text)
            if w is None:
                continue   # ほかの役が消した・書きかけの控え(並ぶ役の控えは書いた役の終わりに消える)
            if w.get("root") == root and w.get("r") is not None and later.get(w["r"], 0) <= w.get("t0", 0):
                live.append(dict(w, t1=None))
    except FileNotFoundError:  # noqa: S110
        pass   # 控えの置き場がまだ無い: 走っている役は無い
    return done + live


def _drop_snaps(role):
    """終わった役の走る前の控えを消す。後のフックが来なかった控え(投稿のゲートや利用者に止められた Bash)を、走っている窓と
    見続けないため。"""
    try:
        for e in os.scandir(DOC_SNAP_DIR):
            w = read_dict(e.path)
            try:
                if w is not None and w.get("r") == role:
                    os.remove(e.path)
            except OSError:  # noqa: S112
                continue   # ほかの役が先に消した(読めない・書きかけの控えは残し、DOC_SNAP_KEEP の秒で消える)
    except FileNotFoundError:  # noqa: S110
        pass   # 控えの置き場がまだ無い: 消す物も無い


def _theirs(snap, role, items, now):
    """差で拾った文書 items [(実パス, 変わった時刻, 印を見る下限, commit で拾ったか)] のうち、ほかの役が書いたと見る物の集合。"""
    if not items:
        return set()
    claims = _ledger(DOC_CLAIMS)
    me = {"r": role, "t0": snap.get("t0") or 0, "t1": now, "w": snap.get("w") or [], "c": bool(snap.get("c"))}
    wins = [me] + [w for w in _windows(snap["root"]) if w.get("r") != role]
    out = set()
    for path, when, lo, commit in items:
        if any(c.get("p") == path and c.get("r") != role and c.get("t", 0) >= lo for c in claims):
            out.add(path)
            continue
        span = 1 if commit else 0   # reflog の時刻は秒で切り捨て
        over = [w for w in wins if w.get("t0", 0) <= when + span and (w.get("t1") is None or w["t1"] >= when)]
        name = os.path.basename(path).lower()
        pick = max(over, key=lambda w: (bool(w.get("c")) if commit else name in (w.get("w") or ()), w.get("t0", 0)), default=me)
        if pick["r"] != role:
            out.add(path)
    return out


def docs_snapshot(payload):
    """PreToolUse(Bash): 走る前の、cwd の git の変更一覧の文書の状態を控える。git の外ならルートは None で、静的な読みだけになる。"""
    if docs_off() or payload.get("tool_name") != "Bash" or not payload.get("tool_use_id"):
        return
    t0 = time.time()   # 変更一覧を取る前の時刻。差に出る書き込みは、この後に起きている
    cwd = payload.get("cwd") or ""
    top = git_text(["rev-parse", "--show-toplevel"], cwd) if os.path.isdir(cwd) else None
    root = top.strip() if top else None
    docs = _git_docs(root) if root else None
    head = git_bytes(["rev-parse", "--verify", "-q", "HEAD"], root) if docs is not None else None   # 書く前の版の在り処
    last = _reflog(root, 1) if docs is not None else []   # 走る前の HEAD の移動の記録の頭(走った間に足された分を見分ける)
    os.makedirs(DOC_SNAP_DIR, exist_ok=True)
    now = time.time()
    for e in os.scandir(DOC_SNAP_DIR):
        try:
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                os.remove(e.path)
        except OSError:  # noqa: S110
            pass   # 消せない古い控えは次の回にまた消す(古い控えは時刻で外れるので、残っても見分けを崩さない)
    command = (payload.get("tool_input") or {}).get("command") or ""
    replace_text(_snap_file(payload), json.dumps({
        "root": root if docs is not None else None, "docs": docs or {},
        "head": head.decode("ascii", "replace").strip() if head else None,
        "reflog": last[0] if last else None,
        "r": _role(*_who(payload)), "t0": t0, "w": _named(command), "c": bool(COMMIT_RE.search(command))}))


def _load_snap(payload):
    """走る前の控え(_snap_file。読めなければ None)。読んだ控えは消す。"""
    # 無ければ None(走る前のフックが来なかった): git の差を取らず、書き込み先の読みだけで拾う
    snap = read_dict(_snap_file(payload), _lost, "走る前の文書の控えを読めない")
    if snap is not None:
        try:
            os.remove(_snap_file(payload))
        except OSError as exc:
            _lost("読んだ走る前の文書の控えを消せない(古い控えは時刻で消える)", exc)
    return snap


def _commit_docs(snap, commits, bases, items):
    """HEAD が走る前の控え(snap)から動いたなら、動いた間の書いた役の commit が変えた文書を commits に、その commit の前の版を
    bases に、(文書, 時刻, 窓の始め, commit で拾ったか) を items に足す。返すのは、HEAD の動きに commit 以外の移動
    (リベース・merge・checkout など)が在ったか(_head_moves の moved)。"""
    head = git_bytes(["rev-parse", "--verify", "-q", "HEAD"], snap["root"])
    if (head or b"").decode("ascii", "replace").strip() == (snap.get("head") or "") and snap.get("reflog") is not None:
        return False   # HEAD が動いていない
    steps, moved = _head_moves(snap)
    for old, new, when, lo in steps:
        diff = (git_text(["diff", "--name-only", "-z", "--no-renames", old, new, "--"], snap["root"]) if old else
                git_text(["diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", "--no-renames", new],
                          snap["root"]))
        for rel in (diff or "").split("\0"):
            full = os.path.realpath(os.path.join(snap["root"], rel)) if rel.lower().endswith(DOC_EXTS) else ""
            if full and os.path.isfile(full):
                commits.append(full)
                bases.setdefault(full, old)
                # 走った間に書き換わった文書は、変更一覧の差と同じに見る(mtime と走り始め)。前から在った変更を
                # commit しただけなら、前の HEAD の移動からの印と、commit の時刻を含む窓で見る
                t0 = snap.get("t0") or 0
                try:
                    mt = os.stat(full).st_mtime
                except OSError:
                    mt = 0
                items.append((full, mt, t0, False) if mt >= t0 else (full, when, lo, True))
    return moved


def _bash_docs(payload):
    """PostToolUse(Bash): (書いた文書, 走る前の控え, {書いた役の commit で拾った文書: その commit の前の版})。

    書いた文書は、控えと取り直しの差で増えた・変わった文書と、走った間の書いた役の commit が変えた文書と、
    コマンドの書き込み先の文書。git が作業ツリーに持ち込んだ分は外す(上の OWN_COMMIT_MSGS の注)。
    """
    found, commits, bases, moved, items = [], [], {}, False, []
    snap = _load_snap(payload)
    tracked = bool(snap and snap.get("root"))
    if tracked:
        found = _changed_docs(snap, items)
        # 同じコマンドの中で書いて commit した文書は、変更一覧から消えている。HEAD が動いたなら、動いた間の書いた役の
        # commit ごとの差の文書も拾う(リベース・merge・checkout などで動いた分は拾わない)
        moved = _commit_docs(snap, commits, bases, items)
    command = (payload.get("tool_input") or {}).get("command") or ""
    try:
        wrote, copied, git_tree = _written_by_command(command, payload.get("cwd") or None)
    except Exception:
        wrote, copied, git_tree = [], [], False   # 静的な読みの失敗で記録の口を落とさない(ローカルの文書は止めない側)
    if moved or git_tree:
        found = []   # 変更一覧の差は git の持ち込みと見る
    skip = set(copied) - {os.path.realpath(p) for p in wrote}
    if tracked:
        live = set(found + commits)
        skip |= _others_docs(payload, snap, [i for i in items if i[0] in live])
    found = [p for p in found + commits if os.path.realpath(p) not in skip] + wrote
    return found, snap, bases


def _changed_docs(snap, items):
    """走る前の控え snap と取り直しの差で、増えた・変わった文書。(文書, 時刻, 窓の始め, commit で拾ったか) を items に足す。"""
    now = _git_docs(snap["root"])
    before = snap.get("docs") or {}
    found = [p for p, st in (now or {}).items() if before.get(p) != st]
    items += [(p, now[p][0] / 1e9, snap.get("t0") or 0, False) for p in found]
    return found


def _others_docs(payload, snap, items):
    """items のうち、同じ時に走ったほかの役が書いた文書(_theirs)。この Bash の走った窓を DOC_WINDOWS に残す。"""
    role, now = snap.get("r") or _role(*_who(payload)), time.time()
    try:
        theirs = _theirs(snap, role, items, now)
    except Exception:
        theirs = set()   # 見分けの失敗で記録の口を落とさない(見分けずに拾う)
    _note(DOC_WINDOWS, [{"root": snap["root"], "r": role, "t0": snap.get("t0") or 0, "t1": now,
                         "w": snap.get("w") or [], "c": bool(snap.get("c"))}])
    return set(theirs)


def _queue(pending, paths):
    """paths を待ちの一覧 pending に書き足す。書けなければ知らせて False。"""
    try:
        os.makedirs(DOC_DIR, exist_ok=True)
        with locked(DOC_PENDING_LOCK, _lost), open(pending, "a", encoding="utf-8") as f:   # 読む口が一覧を取るのと同じロック(_take_pending)
            f.write("".join(p + "\n" for p in paths))
    except OSError as exc:
        _lost("待ちの一覧に書けない(この文書はターンの終わりに読まれない)", exc)
        return False
    return True


def _base_entry(path, resp, snap, bases):
    """文書 path の書く前の版の控え(_keep_base に渡す形)。前の版が無ければ {}(全体を読む)。resp は書くツールの答え、snap は
    Bash が走る前の控え、bases は書いた役の commit ごとの前の版(_bash_docs)。"""
    if isinstance(resp.get("originalFile"), str):
        return {"text": resp["originalFile"]}
    if resp.get("type") == "create":
        return {}   # Write で新しく作った文書
    if path in bases:
        return _rev_entry(path, snap["root"], bases[path]) if bases[path] else {}   # 書いた役の commit の前の版(最初の commit なら全体)
    if snap and snap.get("root") and snap.get("head"):
        return _rev_entry(path, snap["root"], snap["head"])
    return _rev_entry(path)


def docs_record(payload):
    """PostToolUse: 書いた文書のパスを書いた役の待ちの一覧に足し、書く前の版(の在り処)を控える。読まない・止めない。"""
    tool = payload.get("tool_name")
    snap = None
    bases = {}
    if tool == "Bash":
        paths, snap, bases = _bash_docs(payload)
    else:
        paths = _tool_docs(payload)
    paths = [p for p in dict.fromkeys(paths) if p.lower().endswith(DOC_EXTS)]
    if not paths or not _queue(_pending(*_who(payload)), paths):
        return
    now = time.time()
    _note(DOC_CLAIMS, [{"p": os.path.realpath(p), "r": _role(*_who(payload)), "t": now} for p in paths])
    _prune_bases()
    where = _base_dir(*_who(payload))
    resp = payload.get("tool_response") if isinstance(payload.get("tool_response"), dict) else {}
    for p in paths:
        if os.path.exists(_base_file(where, p)):
            continue   # この回の前の版はもう控えてある(git を呼ばずに済ませる)
        _keep_base(where, p, _base_entry(p, resp, snap, bases))
