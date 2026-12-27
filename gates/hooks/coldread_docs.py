"""coldread-gate.py の部品: ローカルの文書の初見読みの、書いた役の終わりの読み(docs-check)と知らせ。
待ちの一覧を取り、読む文書を選んで並べて読ませ、指摘を書いた役(サブエージェント)か親の会話に返す。
置き場と帳面は coldread_doc_state、記録は coldread_doc_record、1 本の読みは coldread_doc_read に在る。"""
import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
import time

from coldread_lib import git_text, locked
from coldread_common import _lost, READER_NOTICES
from coldread_log import _expiry_lines, _version_once, log_line
from coldread_verdict import demote, INLINE_MAX, model_notices, notices, quote_parts
from coldread_reader import READER_SOURCE, reader_source
from coldread_doc_state import (
    DOC_DIR, DOC_LOG, DOC_PENDING_LOCK, DOC_READ_MAX, DOC_READ_TIMEOUT, DOC_WORKERS, _forget, _ledger, _note, _pending, _remember, _role,
    _seen, _tell, _told, _who, _write_findings,
)
from coldread_doc_base import _base_dir, _bases, _keep_base
from coldread_doc_excerpt import doc_excerpt
from coldread_doc_pick import doc_to_read, _generated, GENERATED_ATTR, SKIP_ATTR
from coldread_doc_queue import _claim_parts, DOC_DONE_MARK, DOC_READING, DOC_SEEN_MARK, _drop_claim, _take_pending
from coldread_doc_read import DOC_EFFORT, doc_feedback, DOC_FOCUS_MARK, DOC_MODEL, _down_reason, read_cmd, skill_premise, _timed_read
from coldread_doc_record import DOC_CLAIMS, _drop_snaps


# ---- ローカルの文書(書いた後に記録し、書いた役の終わりにまとめて読む) -----------------------------
# gh への投稿は出したら取り消せないので、書く前に止める(coldread_post の main)。ローカルの文書は書いた後でも直せるので止めない。
# 書くたびに読み手を起動すると、Edit のたびに待たされ、同じ文書を何度も読む(Vale も書いた後に走らせ、止めずに指摘を返す)。
# だから書いた後(PostToolUse)は書いた文書の名前を記録するだけにし、書いた役が終わるときに、その役が書いた
# 文書を 1 本 1 回だけ読ませる。読み手と観点は投稿と同じ COLD_PROMPT で、正本はこの 1 か所。
#
# 記録は書いた役ごとに分ける。サブエージェントの中のフックの入力には、その役を指す agent_id が付く(公式の hooks の
# 文書「the input carries the `agent_id` and `agent_type` common input fields that identify the subagent」。2026-10-15 に
# claude 2.1.300 で実測: サブエージェントの Write の PostToolUse と、その役の SubagentStop に同じ agent_id が付き、親の
# Write と Stop には付かない。Stop はサブエージェントの終わりでは撃たれず、親の終わりに 1 回だけ撃たれた)。
# - サブエージェントが書いた文書は、その役の SubagentStop で読み、指摘の全文をその役に返して直させる(SubagentStop の
#   additionalContext はその役を続けさせる)。前は親の Stop で読んでいたので、指摘が親に届き、親は書いた役へ送り直すしか
#   なく、親の文脈を食った。書き手が書き終える前の書きかけを読む空振りもした。
# - 親(agent_id が無い)が書いた文書は親の Stop で読むが、指摘の全文は親の文脈に積まない。ファイルに書き出し、本数・件数・
#   ファイルの場所と、新しいサブエージェントに渡して直させるという短い知らせだけを返す。親の Stop はサブエージェントの記録を読まない。
# 直した文書は次の終わりにまた読まれ、同じ中身はハッシュで読み直さないので、直さなければ終わる(Claude Code も連続 8 回で打ち切る)。
# 文書のほかの所を書き換えて読み直したときも、前に詰まりとして返した文が変わっていなければ、その文への詰まりでは呼び起こさない(下の _drop_told)。
# 投稿より読む数が多いので、読み手は速く安いモデル(既定 haiku)を effort high で走らせる。Anthropic の Effort の文書は
# Haiku 5.5 に「Use high for knowledge work, longer agent tasks, and strict instruction following. Use xhigh or max only
# where your evals show a quality gain」と書く(https://platform.claude.com/docs/en/build-with-claude/effort)。初見読みは
# 決まった書式の指示に従って文書を読む知識の仕事なので high。少数の測定では決めない(持ち主の決まり)。
#
# 前から在る文書は、書き換えた所を含むセクションだけを読ませる(新しく作った文書は全体)。全体を読ませていた頃は、約 200 行の
# 設計の文書に数行足しただけで読み手が時間切れ(210 秒)になり、AGENTS.md の 1 文を直すたびに直していないセクションの前からの
# 疑問が 6〜14 件返って、直させるサブエージェントが「対象の文に指摘なし」で終わった(2026-10-16 に持ち主の会話で実測)。
# 前の版は、書いた役のその回で最初に記録したときの、書く前の中身にする(Write・Edit は PostToolUse の tool_response の
# originalFile。2026-10-16 に claude 2.1.300 で実測: Edit と Write の上書きは文字列、Write の新規は null と type "create")。
# 取れないツール(Bash・MCP)は、書く前の HEAD の版を指す(Bash は走る前の控えの HEAD)。HEAD に無い文書は新しい文書として全体を読む。
# 人が書いていない文書(.gitattributes の linguist-generated。GitHub Linguist の印で、Graphite も AI のレビューから外すのに
# 使う)は読まない。スクリプトがウェブから取った原文の写しを読んで、時間切れと指摘を出していた(2026-10-16 の docs.log)。
# 人が書いた文書でも、ほかの検査が受け持つ所(原文と照合する写しのノートなど)は .gitattributes の -coldread で外せる。
# 生成物の印は意味が違うので付けさせない。my_notes の reference/primary/ は 5 時間で 799 本読まれていた(2026-10-17 の測り)。
#
# 書いた役を呼び起こす(続けさせる・会話を呼び起こす)のは詰まりが在るときだけ。推測で埋めた箇所と疑問だけなら返さず、docs.log に
# 件数だけ残す(投稿のゲートもメインブランチに入れる前のゲートも、止めるのは詰まりだけで、ローカルの文書のゲートだけが推測で埋めた箇所でも
# 呼び起こしていた)。読み手は推測で埋めた箇所を理解を妨げなくても書くので、ほとんどの文書が CLEAN にならず、直すたびに直した
# セクションがまた読まれた(2026-10-17 の 5 時間で、詰まり 12 件に推測で埋めた箇所 395 件。直す回りが全体の使う量の 17%)。
# 詰まりが在るときは、推測で埋めた箇所と疑問も一緒に返す(書いた役はどのみち呼び起こされるので、誤読を知る機会は残る)。


# これより古い待ちの一覧・読みかけは、書いた役が終わったまま読まれずに残った物(サブエージェントが切られた・会話を閉じた)。
# 1 度だけ親の会話の終わりに知らせる(2026-10-18 に、ある会話の待ちの一覧に 38 本が読まれずに残っていた)
DOC_LEFT_AGE = 24 * 3600
DOC_LEFT_TOLD = os.path.join(DOC_DIR, "left-told")   # 知らせた残り物の帳面


def _left_old(entries, now):
    """フォルダの項目 entries のうち、DOC_LEFT_AGE より古い待ちの一覧・読みかけの (更新時刻, パス) の列。"""
    old = []
    for e in entries:
        if e.name.endswith(".pending") or e.name.endswith(DOC_READING):
            try:
                mtime = e.stat().st_mtime
            except OSError:  # noqa: S112
                continue   # 見ている間に消えた(ほかの口が読み終えた): 残った物に数えない
            if now - mtime > DOC_LEFT_AGE:
                old.append((mtime, e.path))
    return old


def _forget_left(new):
    """知らせる残り物 new((更新時刻, パス) の列)のうち読みかけの物が、読む前に覚えた中身を忘れる。"""
    for _, p in new:   # 切られた読みかけが読む前に覚えた中身は、読まれていないので忘れる(書き直さなくても、ほかの口がまた読める)
        if p.endswith(DOC_READING):
            try:
                with open(p, encoding="utf-8") as f:
                    _forget(_claim_parts(f.read().splitlines())[1])
            except OSError:  # noqa: S112
                continue   # 消えたか読めない: 忘れる中身が分からない(覚えは残る)


def _left_behind():
    """書いた役が終わったまま読まれずに残った待ちの一覧・読みかけのうち、まだ知らせていない物の知らせの文。無ければ ""。"""
    try:
        entries = list(os.scandir(DOC_DIR))
    except OSError:
        return ""
    now = time.time()
    old = _left_old(entries, now)
    if not old:
        return ""
    told = {(r.get("p"), r.get("m")) for r in _ledger(DOC_LEFT_TOLD)}
    new = sorted((m, p) for m, p in old if (p, m) not in told)
    if not new:
        return ""
    _note(DOC_LEFT_TOLD, [{"p": p, "m": m, "t": now} for m, p in new])
    _forget_left(new)
    shown = [p for _, p in new[:5]]
    return ("初見読みの待ちの一覧 %d 本が、書いた会話が終わったまま読まれずに残っている(一番古い物は %d 日前。ほかの会話か、"
            "切られたサブエージェントの物)。一覧の各行(# で始まる行を除く)が読まれていない文書のパス。読むなら %s <文書のパス>、要らなければ"
            "一覧のファイルを消す。持ち主に 1 行で伝え、この会話の作業では読まない: %s%s"
            % (len(new), (now - new[0][0]) // 86400, read_cmd(), "、".join(shown),
               "(ほか %d 本)" % (len(new) - len(shown)) if len(new) > len(shown) else ""))


def _read_pending(session, agent, limit=DOC_READ_MAX, timeout=DOC_READ_TIMEOUT):
    """書いた役の待ちの一覧を取り(読みかけに替える)、読ませる文書を limit 本まで読ませ(None なら全部)、読み終えてから読みかけを消す。
    (指摘のセクション, 件数, 読めなかった文書, 次の終わりに回した文書の数) を返す。"""
    claim, paths = _take_pending(_pending(session, agent))
    if claim is None:
        return [], {"stuck": 0, "guess": 0}, [], 0
    got = _read_claimed(session, agent, claim, paths, timeout, limit)
    _drop_claim(claim)
    return got


def _read_claimed(session, agent, claim, paths, timeout, limit=DOC_READ_MAX):
    """読みかけ claim に取った文書 paths を読ませる。段は、ほかの役が後から書いた物を外す・前の版を取り出す・読む物を選ぶ・
    上限を超えた分を次の終わりに回す・読む中身を覚える・並べて読む・結果を数える、の順。返す物は _read_pending と同じ。"""
    # 同じ文書が別の綴り(Write の abspath と Bash の実パス)で載っていても 1 回だけ読む
    paths = list({os.path.realpath(p): p for p in paths}.values())
    who = "sid=%s" % session[:8] + ("\taid=%s" % agent[:17] if agent else "")
    paths = _written_last_by(_role(session, agent), paths, who)
    where = _base_dir(session, agent)
    bases = _bases(where, paths)
    shutil.rmtree(where, ignore_errors=True)
    picked = _to_read(paths, bases, who)
    if not picked:
        return [], {"stuck": 0, "guess": 0}, [], 0
    later, picked = (picked[limit:], picked[:limit]) if limit else ([], picked)
    if later:
        _put_back(session, agent, where, bases, later, who)
    _mark_seen(claim, picked)
    notes, counts, down = _tally(_read_all(claim, picked, timeout), who)
    return notes, counts, down, len(later)


def _written_last_by(role, paths, who):
    """paths のうち、最後に書いた印(DOC_CLAIMS)が role の物か、印の無い物。ほかの役が後から書いた物は記録に残して外す。"""
    last = {}
    for c in _ledger(DOC_CLAIMS):
        if c.get("t", 0) >= last.get(c.get("p"), {}).get("t", 0):
            last[c.get("p")] = c
    for path in [p for p in paths if last.get(os.path.realpath(p), {}).get("r", role) != role]:
        log_line(DOC_LOG, "skip\t後からほかの役が書いた(%s)\t%s\t%s" % (last[os.path.realpath(path)]["r"][:26], who, path))
        paths.remove(path)
    return paths


def _to_read(paths, bases, who):
    """読む物 [(パス, 本文, 中身のハッシュ, 抜き出し)]。抜き出しは None なら全体を読む。読まない物は訳を記録に残して外す。"""
    seen = _seen()
    todo = []
    for path in paths:
        text, why = doc_to_read(path, seen)
        if text is None:
            log_line(DOC_LOG, "skip\t%s\t%s\t%s" % (why, who, path))
        else:
            todo.append((path, text, why))
    generated = _generated([path for path, _, _ in todo]) if todo else set()
    picked = []
    for path, text, digest in todo:
        if path in generated:
            log_line(DOC_LOG, "skip\t読まない印(%s か -%s)\t%s\t%s" % (GENERATED_ATTR, SKIP_ATTR, who, path))
            continue
        part = doc_excerpt(path, text, bases.get(path))
        if part == "":
            log_line(DOC_LOG, "skip\t書く前と同じ中身\t%s\t%s" % (who, path))
            continue
        picked.append((path, text, digest, part))
    return picked


def _put_back(session, agent, where, bases, later, who):
    """上限を超えた分は、前の版の控えを置き直して待ちの一覧に戻す(次の終わりに、書き換えた所だけを読む)。控えは _read_claimed が
    消した後に置き直すので、その間に次のターンの書き込みが同じ文書の控えを先に置くと、そちらが残る(_read_claimed の rmtree が
    裏の読みの間に置かれた控えを消すのと同じ、前からの隙間)"""
    for path, _, _, _ in later:
        _keep_base(where, path, {"text": bases[path]} if bases.get(path) is not None else {})
    pending = _pending(session, agent)
    try:
        with locked(DOC_PENDING_LOCK, _lost), open(pending, "a", encoding="utf-8") as f:
            f.write("".join(path + "\n" for path, _, _, _ in later))
    except OSError as exc:
        _lost("読みきれない文書を待ちの一覧に戻せない(%s。書き直すまで読まれない)" % pending, exc)
    log_line(DOC_LOG, "defer\t%d\t%s" % (len(later), who))


def _mark_seen(claim, picked):
    """読む前に、読む中身を読んだ物として覚えておき、読めなかった物だけ後で外す。読み終えてから覚えていた頃は、裏の読み
    (1 回 2〜4 分)の間に同じ文書が commit で記録し直され、次のターンの終わりの読みが同じ中身をもう一度読んだ
    (2026-10-17 に説明書の部署で実測: 同じ 11 本を 05:29:04 と 05:30:23 に同じ字数で 2 回読んだ)"""
    # 読みかけに先に書く(覚えてから書くまでの間に切られると、覚えた中身を忘れる手がかりが無い)
    try:   # 読みの途中で切られたら、次の口が読みかけから覚えた物を忘れて読み直す
        with open(claim, "a", encoding="utf-8") as f:
            f.write("".join(DOC_SEEN_MARK + digest + "\n" for _, _, digest, _ in picked))
    except OSError as exc:
        _lost("読みかけに覚えた中身を書けない(%s。切られたら、その中身は読み直されない)" % claim, exc)
    _remember([digest for _, _, digest, _ in picked])


def _read_all(claim, picked, timeout):
    """picked を DOC_WORKERS 本ずつ並べて読ませる。{読み終えた future: (パス, 本文, 中身のハッシュ, 抜き出し)}。
    返す指摘の無かった物から、読みかけに読み終えた印を付ける(切られても読み直さない)。"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=DOC_WORKERS) as pool:
        futures = {pool.submit(_timed_read, text if part is None else part, part is not None, timeout, skill_premise(path)): (path, text, digest, part)
                   for path, text, digest, part in picked}
        for fut in concurrent.futures.as_completed(futures):   # 読み終えた物から印を付ける(切られても読み直さない)
            (found, exc), _ = fut.result()
            if exc is None and not found["stuck"]:
                try:
                    with open(claim, "a", encoding="utf-8") as f:
                        f.write("%s%s\n" % (DOC_DONE_MARK, futures[fut][2]))
                except OSError:  # noqa: S110
                    pass   # 印が無ければ、切られたときに読み直すだけ
    return futures


# ---- 変わっていない文へ、同じ詰まりを返し直さない ----
# 中身のハッシュ(_seen)は文書の全体で比べるので、文書のほかの所を書き換えると、前に詰まりとして返して書き手が直さなかった文も
# また読まれ、同じ詰まりで書き手を呼び起こしていた。my_notes で書き手に指摘が返った 633 回のうち 417 回(66 %)は直されず、
# 多くは変えられない文への同じ指摘の返し直しだった(持ち主の採否待ちのファイルに 145 回。2026-11-14〜12-12 の docs.log と会話の測り、
# my_notes の業務改革の回 75。タスク 253822)。
# 書き手に返した詰まりは、読み手が引いた字(quotes)を含む行を文書と組んで覚え(DOC_TOLD)、次に読んだときに、引いた字の行が全部
# 覚えた行のままの詰まりは止めない側(疑問)に移す。同じ指摘かは読み手の書いた文でなく引いた行で見る: 読み手(haiku)は回ごとに
# 同じ所への詰まりを違う言い回し・違う訳(cause)で書く。引いた字が無い・どの行にも見つからない詰まりは、今までどおり返す。
# 文書は、リポジトリの共通の .git と作業ツリーの頭からのパスの組で見分ける(同じリポジトリの別の worktree で同じ文書を書いても、同じ文として扱い、
# 別のリポジトリの同じパスの文書とは分ける)。
TOLD_NOTE = "止めない。前に書き手へ返した詰まりで、引いた文が変わっていない"


def _doc_key(path, tops):
    """文書の見分けの名前。git の作業ツリーの中なら、リポジトリの共通の .git の実パスと、作業ツリーの頭からのパスの組。外なら実パス。
    tops はフォルダごとの (共通の .git, 頭) の控え(呼ぶ側が持つ)。"""
    real = os.path.realpath(path)
    d = os.path.dirname(real)
    if d not in tops:
        got = (git_text(["rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel"], d) or "").split("\n")
        tops[d] = (os.path.realpath(got[0]), os.path.realpath(got[1])) if len(got) > 1 and got[0] and got[1] else None
    if not tops[d]:
        return real
    common, top = tops[d]
    return "%s\0%s" % (common, os.path.relpath(real, top).replace(os.sep, "/"))


def _told_keys(doc, text, item):
    """詰まり item が引いた字を含む行(空白を除いた字)を、文書 doc と組んだハッシュの集まり。引いた字が無い・どれかが行に無いなら空。"""
    lines = [_squash_line(line) for line in text.split("\n")]
    keys = set()
    for part in quote_parts(item):
        hit = [line for line in lines if part in line]
        if not hit:
            return set()
        keys.update(hashlib.sha256(("%s\0%s" % (doc, line)).encode("utf-8")).hexdigest() for line in hit)
    return keys


def _squash_line(line):
    return "".join(line.split())


def _drop_told(doc, text, found, told):
    """found の詰まりのうち、引いた字の行が全部 told(前に返した文)に在る物を疑問に移す。(移した数, 残った詰まりの行のハッシュ)。"""
    keys = {id(item): _told_keys(doc, text, item) for item in found["stuck"]}
    before = len(found["stuck"])
    demote(found, lambda item: not (keys.get(id(item)) and keys[id(item)] <= told), TOLD_NOTE)
    return before - len(found["stuck"]), set().union(*(keys[id(item)] for item in found["stuck"]))


def _tally(futures, who):
    """読んだ結果を記録に残し、(指摘のセクション, 件数, 読めなかった文書) にする。読めなかった中身は忘れる(次の終わりにまた読む)。
    前に返した、変わっていない文への詰まりは返さない(_drop_told)。返した詰まりの文は覚える。"""
    notes, counts, down = [], {"stuck": 0, "guess": 0}, []
    unread, told, telling, tops = [], _told(), set(), {}
    for fut, (path, text, digest, part) in futures.items():
        (found, exc), secs = fut.result()
        if exc is not None:
            log_line(DOC_LOG, "reader-down\t%s\t%ds\te=%s\t%s\t%s" % (str(exc)[:150].replace("\n", " "), secs, DOC_EFFORT, who, path))
            down.append("%s: %s" % (path, _down_reason(exc)))
            unread.append(digest)
            continue
        repeats, keys = _drop_told(_doc_key(path, tops), text, found, told)
        if repeats:   # 返し直さなかった詰まりの数(空回りが減ったかを、指摘の行と合わせて数えるため)
            log_line(DOC_LOG, "told-before\t%d\t%s\t%s" % (repeats, who, path))
        # 書いた役を呼び起こすのは詰まりが在るときだけ(上の「書いた役を呼び起こす」)。推測で埋めた箇所だけなら guess で件数を残す
        note = doc_feedback(path, found, part is not None) if found["stuck"] else ""
        # 長さのフィールドは読み手に渡した字数。抜き出しなら「渡した字数/全体の字数」
        size = "%d" % len(text) if part is None else "%d/%d" % (len(part), len(text))
        kind = "finding" if note else "guess=%d" % len(found["guess"]) if found["guess"] else "clean"
        # e= は読み手の effort。アカウントごとに effort を替えて、詰まりの在る文書の割合を同じ時期の記録で比べるために残す
        log_line(DOC_LOG, "%s\t%s\t%ds\te=%s\t%s\t%s" % (kind, size, secs, DOC_EFFORT, who, path))
        if note:
            notes.append(note)
            telling |= keys
            for label in counts:
                counts[label] += len(found[label])
    _forget(unread)   # 読めなかった中身は、次の終わりにまた読む
    _tell(sorted(telling))
    return notes, counts, down


def _clip_notes(notes, limit=INLINE_MAX):
    """文書ごとの指摘(doc_feedback)を、先頭から limit 字までに収める。(返す物, 落とした物)。1 本は途中で切らず、
    最初の 1 本は limit を超えても返す。"""
    used = 0
    for n, note in enumerate(notes):
        used += len(note) + 2
        if n and used > limit:
            return notes[:n], notes[n:]
    return notes, []


# ---- ターンの終わりを塞がない ----
# 親の Stop で読み終えるまで待たせていた頃は、ターンの終わりごとに持ち主と部署が読み役 1 回ぶん(xhigh で数十秒〜210 秒)
# 待った(持ち主 2026-10-16「coldreadがながいな」)。対話の会話では、Stop のフックを asyncRewake(公式の hooks の文書
# 「runs in the background and wakes Claude on exit code 2. The hook's stderr … is shown to Claude as a system reminder」)
# で裏で走らせ、ターンは待たずに終える。指摘が在れば終了コード 2 と標準エラーで会話を呼び起こして返す。2026-10-16 に
# claude 2.1.301 で実測: Stop の asyncRewake のフックが 8 秒後に 2 で終わると、終えたターンの後に会話が起きて標準エラーの
# 文に答えた。
# 画面の無い会話(claude -p)では、裏のフックは終わりに切られる(同じ文書「kills any async hook still running at
# teardown」)ので、今までどおり待って読む。見分けは Claude Code がフックに渡す環境の CLAUDE_CODE_ENTRYPOINT(実測:
# 対話と agent view の会話は cli、-p は sdk-cli)。無いか sdk で始まるときは待って読む側に倒す(読み落とすより待つ)。
# hooks.json の Stop には同じ読みを 2 つの口(待つ docs-check と裏の docs-check-async)で置き、この見分けでどちらか
# 片方だけが読む。サブエージェントの終わり(SubagentStop)は、指摘をその役に返して直させるので待って読む
# 裏の読みの間に /clear が打たれると、読み終えた知らせは /clear の後の空の会話を呼び起こす(公式の hooks の文書の asyncRewake は
# 窓の会話を呼び起こす)。受けた会話は書いたときの意図を持たないのに、自分が書いた物かが分からず、意図と照合できない推測の扱いに迷う
# (2026-10-17 10:35 ごろに my_notes の本社で、前の会話が書いた 2 本の指摘を受けた会話が、意図を確かめずにサブエージェントへ任せた)。
# /clear で終わる会話は SessionEnd のフック(reason が clear)で覚え、その会話の分の知らせには、前の会話の id と、意図を
# 確かめられない推測の扱いを書く
DOC_CLEARED = os.path.join(DOC_DIR, "cleared")   # /clear で終わった会話の帳面
# 直させるサブエージェントのモデルと作業量(effort)は、使う側のリポジトリが決める(安い後始末は能力の低い側のモデルに回す、など)。
# 決まりは使う側の指示ファイルに在り、知らせが何も言わないと、止められた会話は自分のモデルをサブエージェントに継がせやすい
# (2026-10-19 のタスク ca284c)。モデルの名前はここに書かず、直させるその場で、使う側の決まりに従うことだけを言う
DOC_FIXER = ("そのサブエージェントのモデルと作業量(effort)は、このリポジトリの指示ファイル(CLAUDE.md・AGENTS.md など)に決まりが在れば、"
             "そのとおりに Agent のツールに渡す(決まりが無ければ指定しない)。")


def docs_session_end(payload):
    """SessionEnd: /clear で終わった会話の id を覚える。"""
    if payload.get("reason") == "clear" and payload.get("session_id"):
        _note(DOC_CLEARED, [{"s": payload["session_id"], "t": time.time()}])


def _cleared(session):
    """この会話が /clear で終わっているか。"""
    return any(r.get("s") == session for r in _ledger(DOC_CLEARED))


def rewakes():
    """この会話の親の Stop を裏で読むか(対話の会話)。"""
    entry = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    return bool(entry) and not entry.startswith("sdk")


def docs_check(payload, background=False):
    """Stop・SubagentStop: 終わろうとしている役が書いた文書を 1 本 1 回だけ読ませ、指摘が在れば止めずに返して直させる。

    サブエージェント(agent_id が有る)には指摘の全文を返す。親には全文をファイルに書き、短い知らせだけを返す。
    background は Stop の裏の口(asyncRewake)。知らせは標準エラーに書いて 2 で終わり、終えたターンの後に会話を呼び起こす。
    """
    session, agent = _who(payload)
    _drop_snaps(_role(session, agent))
    if not agent and background != rewakes():
        return   # 親の Stop はもう片方の口が読む
    if agent and background:
        return
    # 上限で回した残りを次の終わりに読めるのは、知らせで終わりがもう 1 度来る役(サブエージェントと、会話を呼び起こす裏の口)だけ。
    # 待って読む親の Stop(claude -p)は知らせで次のターンが始まらないので、上限を掛けずに全部読む(切られたら、読み終えた印の無い
    # 物が残り、1 日の後に残り物として知らされる)
    READER_SOURCE.update(reader_source(payload))
    notes, counts, down, later = _read_pending(session, agent, DOC_READ_MAX if agent or background else None)
    left = "" if agent else _left_behind()
    if not notes and not down and not left and not later and not READER_NOTICES and not _expiry_lines():   # 期限の注記は今日の 1 度きりなので落とさない
        return
    event = payload.get("hook_event_name") or ("SubagentStop" if agent else "Stop")
    reader = "coldread(文脈を持たない初見の読み手 coldreader、モデル %s・effort %s)" % (DOC_MODEL, DOC_EFFORT)
    tail = _unread_tail(down, later)
    if agent:
        context = _agent_context(reader, notes, tail)
    else:
        context = _parent_context(session, reader, notes, counts, tail, background)
        context = "\n\n".join(filter(None, (context, left, model_notices(), _version_once(session) if background else "")))
    # 裏の口(asyncRewake)は終了コード 2 と標準エラーで返し、systemMessage を出せない(標準エラーはモデルにだけ渡る)。残り物は
    # 文の中の「持ち主に 1 行で伝え」でモデルに伝えさせ、版の注記は会話に 1 回だけモデルに伝えさせる(_version_once。持ち主の画面に
    # 直に出すのは待って読む口だけ)
    if background:
        sys.stderr.write(context + "\n")
        sys.stderr.flush()
        sys.exit(2)
    shown = "\n".join(filter(None, (left, notices())))   # 持ち主の画面にも出す(モデルの文脈だけでは届かない)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": context},
                      **({"systemMessage": shown} if shown else {})}, ensure_ascii=False))


def _unread_tail(down, later):
    """知らせの末尾: 読み手が読めなかった文書と、次の終わりに回した文書の数。どちらも無ければ ""。"""
    tail = ("読み手が読めなかった文書(%s)。手で読ませるなら %s <パス>。"
            % ("・".join(down), read_cmd())) if down else ""
    if later:   # 知らせて終わりをもう 1 度呼ぶ(サブエージェントは続き、裏の口は会話を呼び起こす)。次の終わりに残りを読む
        tail = "\n\n".join(filter(None, (tail, "書いた文書が 1 回の終わりに読める数(%d 本)を超えたので、残りの %d 本は次の終わりに読む。"
                                                 "読ませるために、この知らせの後はそのまま終えてよい" % (DOC_READ_MAX, later))))
    return tail


def _agent_context(reader, notes, tail):
    """サブエージェントに返す知らせ。指摘の全文を返し、その役に直させる。"""
    head = (reader + "が、この役が書いた文書を読んだ。"
            + ("詰まった箇所を直すこと(直した文書はこの役の終わりにまた読まれる。直さずに残すと判断したものは、"
               "そのまま終えてよい——同じ中身は読み直さず、変わっていない文への同じ詰まりは返し直さない):" if notes else ""))
    return "\n\n".join(filter(None, (head, *notes, tail, model_notices())))


def _parent_context(session, reader, notes, counts, tail, background):
    """親の会話に返す知らせ(残り物・注記を足す前)。指摘の全文はファイルに書き、その場所と直させ方だけを返す。
    書き出せないときは、先頭の文書の指摘だけを返す(_inline_context)。"""
    if not notes:
        return tail
    turn = "直前のターン" if background else "このターン"
    try:
        where = _write_findings(session, "\n\n".join((reader + "が、親の会話で書いた文書を読んだ指摘。", *notes)))
    except OSError as exc:
        where, unwritten = None, exc
        log_line(DOC_LOG, "findings-unwritten\t%s\tsid=%s" % (type(exc).__name__, session[:8]))
    if where and background and _cleared(session):
        return "\n\n".join(filter(None, ((
            "%sが、/clear で終わった前の会話(id %s)が書いた文書 %d 本に指摘を出した(詰まり %d 件・推測で埋めた箇所 %d 件)。"
            "この会話が書いた物ではなく、書いたときの意図はこの会話に無い。全文は %s 。"
            "新しいサブエージェントにこのファイルを渡して詰まりを直させ、全文をこの会話に読み込まない(詰まりは意図が無くても直せる)。%s"
            "推測で埋めた箇所は、文書のほかの所・commit の記録・タスクのファイルで意図が確かめられるものだけを直させ、"
            "確かめられないものは直さずに残す(推測を別の推測で書き換えない)。"
            "直さずに残すと判断したものは、そのまま終えてよい——同じ中身は読み直さず、変わっていない文への同じ詰まりは返し直さない。"
            % (reader, session[:8], len(notes), counts["stuck"], counts["guess"], where, DOC_FIXER)), tail)))
    if where:
        return "\n\n".join(filter(None, ((
            "%sが、%sで書いた文書 %d 本に指摘を出した(詰まり %d 件・推測で埋めた箇所 %d 件)。全文は %s 。"
            "新しいサブエージェントにこのファイルを渡して直させ、全文をこの会話に読み込まない。%s"
            "推測で埋めた箇所のうち書き手の意図と違うものだけは、この会話で見て、正しい意図をサブエージェントに伝える。"
            "直さずに残すと判断したものは、そのまま終えてよい——同じ中身は読み直さず、変わっていない文への同じ詰まりは返し直さない。"
            % (reader, turn, len(notes), counts["stuck"], counts["guess"], where, DOC_FIXER)), tail)))
    return _inline_context(reader, turn, notes, tail, unwritten)


def _inline_context(reader, turn, notes, tail, unwritten):
    """指摘をファイルに書き出せないときの知らせ。先頭の文書の指摘を INLINE_MAX 字まで返し、残りは文書の名前と読み直させる
    コマンドを返す(前は全部を返していた。文書が多いと会話を食う。標準 docs/standards/agent-output.md の決まり 1・2)。"""
    shown_notes, rest = _clip_notes(notes)
    more = ""
    if rest:
        paths = [note.split("\n", 1)[0].removeprefix("■ ").removesuffix(DOC_FOCUS_MARK) for note in rest]
        more = ("ほか %d 本の文書にも指摘が在る(全文をファイルに書けなかった: %s): %s%s。"
                "それらは %s <パス> で 1 本ずつ読み直させる。"
                % (len(rest), type(unwritten).__name__, "・".join(paths[:10]),
                   " ほか %d 本" % (len(paths) - 10) if len(paths) > 10 else "", read_cmd()))
    return "\n\n".join(filter(None, (reader + "が、%sで書いた文書を読んだ。詰まった箇所を直すこと:" % turn,
                                     *shown_notes, more, tail)))
