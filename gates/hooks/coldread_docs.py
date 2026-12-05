"""coldread-gate.py の部品: 手元の文書の初見読み。書いた後に記録し(docs-record)、書いた役の終わりにまとめて読む(docs-check)。
書き換えた所の抜き出し・並べた役の書き分け・ターンの終わりを塞がない裏の読みも含む。"""
import bisect
import concurrent.futures
import difflib
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from coldread_common import _git, _locked, _lost, _safe, CONFIG_DIR, GIT_TIMEOUT, READER_NOTICES, STATE_DIR
from coldread_shell import prepare, shield_heredocs, split_commands, tokenize
from coldread_classify import command_start
from coldread_body import BodyFiles, WRITE_OPS
from coldread_log import _drop_oldest, _expiry_lines, _replace_text, _version_once, log_line
from coldread_verdict import (
    BODY_MARK, COLD_KINDS, COLD_PROMPT, demote, DOC_ASK_NOTE, finding_lines, INLINE_MAX, model_notices, notices,
    reader_schema, ReaderAuth, section, sort_findings,
)
from coldread_reader import READER_SOURCE, reader_source, run_reader


# ---- 手元の文書(書いた後に記録し、書いた役の終わりにまとめて読む) -----------------------------
# gh への投稿は出したら取り消せないので、書く前に止める(上の main)。手元の文書は書いた後でも直せるので止めない。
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
# 投稿より読む数が多いので、読み手は速く安いモデル(既定 haiku)を effort high で走らせる。Anthropic の Effort の文書は
# Haiku 5.5 に「Use high for knowledge work, longer agent tasks, and strict instruction following. Use xhigh or max only
# where your evals show a quality gain」と書く(https://platform.claude.com/docs/en/build-with-claude/effort)。初見読みは
# 決まった書式の指示に従って文書を読む知識の仕事なので high。手元の測りでは決めない(持ち主の決まり)。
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
# 件数だけ残す(投稿のゲートもメインブランチに入れる前のゲートも、止めるのは詰まりだけで、手元の文書のゲートだけが推測で埋めた箇所でも
# 呼び起こしていた)。読み手は推測で埋めた箇所を理解を妨げなくても書くので、ほとんどの文書が CLEAN にならず、直すたびに直した
# セクションがまた読まれた(2026-10-17 の 5 時間で、詰まり 12 件に推測で埋めた箇所 395 件。直す回りが全体の使う量の 17%)。
# 詰まりが在るときは、推測で埋めた箇所と疑問も一緒に返す(書いた役はどのみち呼び起こされるので、誤読を知る機会は残る)。
DOC_EXTS = (".md", ".mdx", ".adoc", ".asciidoc", ".rst", ".txt")
DOC_MIN_LEN = int(os.environ.get("COLDREAD_DOC_MIN_LEN", "300"))   # これ未満の文書は読まない(字)
DOC_MODEL = os.environ.get("COLDREAD_DOC_MODEL", "haiku")
DOC_EFFORT = os.environ.get("COLDREAD_DOC_EFFORT", "high")
DOC_WORKERS = 4      # 1 回の終わりに読む文書を並べる数
# 手元の文書の読み役 1 回の上限。裏で読む口も待って読む口(サブエージェントの終わり・claude -p の終わり・手の read・ブランチのゲート)も同じにする。
# 待って読む口だけ投稿の読み役と同じ 210 秒で切っていた頃は、xhigh の読みが 210 秒を超える文書をサブエージェントが何度書き直しても
# 時間切れで指摘が出なかった(2026-10-17 に my_notes の約 8 千字のメモで、待って読む口は 210 秒で 6 回続けて切れ、裏の口は
# 同じメモを 299 秒・333 秒で読み終えた。docs.log の時間切れ 95 件は全部 210 秒の上限で、読み終えた読みの最長は 412 秒)。
# hooks.json の Stop・SubagentStop の timeout(900s)に、DOC_WORKERS 本ずつ 2 巡で収める
DOC_READ_TIMEOUT = 420
DOC_STOP_TIMEOUT = 900   # hooks.json の Stop・SubagentStop の timeout。変えたら合わせる(tests/run.sh の DOCS_CLAIM_OK が照合する)
# 1 回の終わりに読む文書の数の上限。超えた分は待ちの一覧に戻し、次の終わりに読む。上限が無かった頃は、多く書いた役の終わりの
# 読みが Stop の timeout を超えて切られ、切られた読みを次の終わりに全部読み直してまた切られる回りになりえた(タスク f18e0a の
# 見直しの指摘)。上限は、DOC_WORKERS 本ずつ並べた読みが、読みの外の手間の 60 秒を残して timeout に収まる巡の数
DOC_READ_MAX = DOC_WORKERS * ((DOC_STOP_TIMEOUT - 60) // DOC_READ_TIMEOUT)
DOC_SEEN_KEEP = 5000  # 読んだ中身のハッシュを覚える数
DOC_FINDINGS_KEEP = 200  # 親に返す指摘を書き出したファイルを残す数(古いものから消す)
DOC_DIR = os.path.join(STATE_DIR, "docs")
DOC_LOG = os.path.join(STATE_DIR, "docs.log")
DOC_SEEN = os.path.join(DOC_DIR, "seen")
DOC_FINDINGS = os.path.join(DOC_DIR, "findings")
# 1 行目にこの印が在る文書は読まない(書き手が意図して置く逃げ道。印がファイルに残るので記録は要らない)。
# coldwrite(このゲートに移る前の、書く前に止めるゲート)の印もそのまま効かせる
DOC_SKIP_MARKS = ("coldread:skip", "coldwrite:skip")
DOC_BASE_DIR = os.path.join(DOC_DIR, "base")   # 書いた役ごとの、文書の前の版(またはその在り処)の控え
DOC_CONTEXT = 5        # 見出しの無い文書で、変えた行の前後に添える行数(さらに段落の切れ目まで広げる)
DOC_LEAD_MAX = 30      # 何の文書かを知るために添える冒頭(題と最初の段落)の行数の上限
DOC_WHOLE_RATIO = 0.8  # 抜き出しが全体の行数のこの割合以上なら、抜き出さずに全体を読ませる
# 書き換えた所を含むセクション(またぐなら、どれか 1 つのセクション)がこの字数を超えるなら、セクションを丸ごとでなく、セクションの見出しと、書き換えた段落・箇条だけを読ませる。
# 長いセクションを丸ごと読ませていた頃は、約 1 万 4 千字のセクション(works-dispatch の SKILL.md の「頼む・納品する」)の 2〜3 か所を
# 直しただけで、ブランチのゲートが回すたびに同じセクションの書き換えていない箇条から新しい詰まりを 1〜2 件出し、6 回目でやっと通った
# (2026-10-17。読み手の haiku は回ごとに拾う所が替わる)。2000 字はこのリポジトリの文書のセクションの 9 割が収まる長さ
# (2026-10-17 の測り: 3956 個のセクションの中央値 380 字・9 割 2019 字)で、短いセクションは今までどおり丸ごと読ませる
DOC_SECTION_MAX = 2000
GENERATED_ATTR = "linguist-generated"
SKIP_ATTR = "coldread"   # .gitattributes で -coldread(unset)にした文書は読まない
# 抜き出しを読ませるときに、依頼文の本文の印の手前に足す補足。観点(COLD_PROMPT)は変えず、読む範囲だけを言う。
# 省いたセクションで説明されている語まで詰まりに出すと、直していない所の前からの疑問が毎回返る形に戻るので、疑問に回させる
DOC_LEAD_LABEL = "【冒頭】"
DOC_HEAD_LABEL = "【セクションの見出し】"
DOC_PART_LABEL = "【書き換えた所】"
DOC_FOCUS_NOTE = ("補足: この本文は、長い文書のうち今回書き換えた所だけを抜き出したもの。「" + DOC_LEAD_LABEL
                  + "」の下は、何の文書かを知るために添えた文書の頭で、「" + DOC_HEAD_LABEL
                  + "」の下は、長いセクションから書き換えた段落・箇条だけを抜いたときに、どのセクションかを知るために添えた見出し。"
                  "どちらへの指摘も書かない。「" + DOC_PART_LABEL
                  + "」の下だけについて報告する。「(略)」は省いた所。省いた所で説明されているかもしれない語や参照が"
                  "分からないときは、詰まりではなく疑問にする。\n\n")


def docs_off():
    """手元の文書のゲートだけを切る(投稿のゲートは残す)。"""
    return os.environ.get("COLDREAD_DOCS_OFF") == "1"


def _pending(session, agent=""):
    """書いた役ごとの待ちの一覧。親は <session>.pending、サブエージェントは <session>.<agent_id>.pending。

    区切りの「.」は _safe が両方の名前から消すので、親の名前とサブエージェントの名前は重ならない。
    """
    name = _safe(session or "nosession") + ("." + _safe(agent) if agent else "")
    return os.path.join(DOC_DIR, "%s.pending" % name)


# 読みかけ。読む口は、待ちの一覧を読む前に <一覧>.<pid>-<時刻>.reading へ替えて取り、読み終えてから消す。一覧を読む前に消し、読む前に
# 中身を読んだ物として覚えていた頃は、読みの途中で口が切られる(Stop の timeout・会話を閉じたときに切られる裏の口)と、一覧も
# 読み直す手がかりも消え、その文書は読まれないままになった(タスク f18e0a。標準 docs/standards/breakage-detection.md の決まり 2)。
# 読む前に覚えた中身のハッシュは、読みかけに DOC_SEEN_MARK の行で書き足す。切られて残った読みかけは、同じ役の次の終わりに取り戻し、
# 覚えた中身を忘れてから読み直す
DOC_READING = ".reading"
DOC_READING_STALE = DOC_STOP_TIMEOUT + 60   # これより古い読みかけは、取った口が切られた物
DOC_SEEN_MARK = "#seen "       # 読みかけの、覚えた中身のハッシュの行の頭(パスの行は絶対パスなので重ならない)
# 読みかけの、読み終えて返す指摘の無かった中身のハッシュの行の頭。切られた読みを取り戻すとき、この中身は覚えたままにする
# (読み直さない)。詰まりを返す中身は印を付けない(切られると指摘が届かないので、読み直して返す)
DOC_DONE_MARK = "#done "
# これより古い待ちの一覧・読みかけは、書いた役が終わったまま読まれずに残った物(サブエージェントが切られた・会話を閉じた)。
# 1 度だけ親の会話の終わりに知らせる(2026-10-18 に、ある会話の待ちの一覧に 38 本が読まれずに残っていた)
DOC_LEFT_AGE = 24 * 3600
DOC_LEFT_TOLD = os.path.join(DOC_DIR, "left-told")   # 知らせた残り物の帳面
# 待ちの一覧に書き足す・一覧を取る・一覧に戻すときのロック(全部の役で 1 つ。役ごとに置くと、ロックのファイルが会話の数だけ残る)
DOC_PENDING_LOCK = os.path.join(DOC_DIR, "pending")


def _claim_name(pending):
    """この口の読みかけの名前。pid に時刻を添える(同じ pid が後で使い回されても、前の読みかけと重ならない)。"""
    return "%s.%d-%d%s" % (pending, os.getpid(), time.time_ns(), DOC_READING)


def _claim_parts(lines):
    """読みかけの行を (パスの並び, 覚えた中身のハッシュのうち読み終えていない物) に分ける。"""
    paths, seen, done = [], [], set()
    for line in lines:
        if line.startswith(DOC_SEEN_MARK):
            seen.append(line[len(DOC_SEEN_MARK):].strip())
        elif line.startswith(DOC_DONE_MARK):
            done.add(line[len(DOC_DONE_MARK):].strip())
        elif line.strip():
            paths.append(line.strip())
    return paths, [d for d in seen if d not in done]


def _take_pending(pending):
    """待ちの一覧を、この口の読みかけに替えて取る。同じ役の前の口が切られて残した読みかけ(DOC_READING_STALE より古い物)も
    取り戻して足し、その口が覚えた中身のうち読み終えていない物を忘れる(もう一度読む)。(読みかけの場所, パスの並び)。
    取る物が無ければ (None, [])。"""
    claim = _claim_name(pending)
    lines = []
    try:
        # 書き足す口(docs_record)と同じロックで替える。開いてから書くまでの間に替えると、書いた行が読み終えた読みかけに落ちる
        with _locked(DOC_PENDING_LOCK):
            os.replace(pending, claim)
        os.utime(claim)
        with open(claim, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        pass   # 待ちの一覧が無い(ほかの口が先に受けた): 読む物は無い
    except OSError as exc:
        _lost("待ちの一覧を取れない(%s)" % pending, exc)
        return None, []
    head, tail = os.path.split(pending)
    left = []
    try:
        names = os.listdir(head)
    except OSError:
        names = []
    for name in names:
        old = os.path.join(head, name)
        if not (name.startswith(tail + ".") and name.endswith(DOC_READING)) or old == claim:
            continue
        try:
            if time.time() - os.path.getmtime(old) < DOC_READING_STALE:
                continue   # 取った口がまだ読んでいる
            took = _claim_name(pending)   # 先に名前を替えた口だけが取る(並ぶ口が同じ読みかけを 2 度取り戻さない)
            os.replace(old, took)
        except FileNotFoundError:
            continue   # ほかの口が先に取った
        except OSError as exc:
            _lost("残った読みかけを取れない(%s)" % old, exc)
            continue
        try:
            with open(took, encoding="utf-8") as f:
                left.append((took, old, f.read().splitlines()))
        except OSError as exc:
            _lost("残った読みかけを読めない(%s)" % took, exc)
    if left:
        for took, old, got in left:   # 読み終えた中身は覚えたままなので、パスを足しても読み直さない
            lines += _claim_parts(got)[0]
        try:
            _replace_text(claim, "".join(line + "\n" for line in lines), "%s.tmp" % claim)
        except OSError as exc:
            _lost("残った読みかけを取り戻せない(%s)" % claim, exc)
            return None, []
        for took, old, got in left:
            _forget(_claim_parts(got)[1])
            try:
                os.remove(took)
            except OSError:
                pass   # 取り戻した中身は claim に在る。消せなかった物は次にまた足すが、同じパスは 1 回だけ読む
            log_line(DOC_LOG, "reclaim\t%s" % os.path.basename(old))
    paths = _claim_parts(lines)[0]
    if not paths:
        _drop_claim(claim)
        return None, []
    return claim, paths


def _drop_claim(claim):
    try:
        os.remove(claim)
    except FileNotFoundError:
        pass   # もう消えている: 消す物は無い
    except OSError as exc:
        _lost("読みかけを消せない(%s。次の終わりにもう一度読む)" % claim, exc)


def _left_behind():
    """書いた役が終わったまま読まれずに残った待ちの一覧・読みかけのうち、まだ知らせていない物の知らせの文。無ければ ""。"""
    try:
        entries = list(os.scandir(DOC_DIR))
    except OSError:
        return ""
    now, old = time.time(), []
    for e in entries:
        if e.name.endswith(".pending") or e.name.endswith(DOC_READING):
            try:
                mtime = e.stat().st_mtime
            except OSError:
                continue   # 見ている間に消えた(ほかの口が読み終えた): 残った物に数えない
            if now - mtime > DOC_LEFT_AGE:
                old.append((mtime, e.path))
    if not old:
        return ""
    told = {(r.get("p"), r.get("m")) for r in _ledger(DOC_LEFT_TOLD)}
    new = sorted((m, p) for m, p in old if (p, m) not in told)
    if not new:
        return ""
    _note(DOC_LEFT_TOLD, [{"p": p, "m": m, "t": now} for m, p in new])
    for _, p in new:   # 切られた読みかけが読む前に覚えた中身は、読まれていないので忘れる(書き直さなくても、ほかの口がまた読める)
        if p.endswith(DOC_READING):
            try:
                with open(p, encoding="utf-8") as f:
                    _forget(_claim_parts(f.read().splitlines())[1])
            except OSError:
                continue   # 消えたか読めない: 忘れる中身が分からない(覚えは残る)
    shown = [p for _, p in new[:5]]
    return ("初見読みの待ちの一覧 %d 本が、書いた会話が終わったまま読まれずに残っている(一番古い物は %d 日前。ほかの会話か、"
            "切られたサブエージェントの物)。一覧の各行(# で始まる行を除く)が読まれていない文書のパス。読むなら %s <文書のパス>、要らなければ"
            "一覧のファイルを消す。持ち主に 1 行で伝え、この会話の作業では読まない: %s%s"
            % (len(new), (now - new[0][0]) // 86400, read_cmd(), "、".join(shown),
               "(ほか %d 本)" % (len(new) - len(shown)) if len(new) > len(shown) else ""))


def _who(payload):
    """(session_id, agent_id)。agent_id はサブエージェントの中のフックにだけ付く(親では空)。"""
    return str(payload.get("session_id") or ""), str(payload.get("agent_id") or "")


# Bash・MCP のツールで書いた文書も拾う(持ち主の方針「防ぐより、ひっかける幅を増やす」)。Write・Edit の記録だけでは、
# cat > x.md <<EOF・tee・sed -i・python で書く文書が 1 本も読まれなかった。
# - Bash: 走る前(PreToolUse。投稿のゲートの main が呼ぶ)に、cwd の git の作業ツリーの変更一覧のうち文書の (mtime, 大きさ) を
#   控え、走った後(PostToolUse・PostToolUseFailure)に取り直して、増えた・変わった文書を記録に載せる。git の外と、git が
#   見ない文書(.gitignore の中)のために、中身をコマンドの字面に持つ書き込み先(ヒアドキュメント・echo・printf の行き先、
#   sed -i)も静的に拾う。ほかのコマンドの出力のリダイレクト先と cp/mv の行き先は写しなので、git の中の差からも外す(下の AUTHOR_CMDS)
# - MCP のツール: 名前が書くツールらしいもの(write・edit・create…)の入力の path のフィールドを拾う
# 同じ checkout を並行の会話が触っていると、その間の他人の書き込みも拾いうる。読むのは中身のハッシュで 1 回だけなので、
# 同じ中身を 2 つの会話が読むことは無いが、先に終わった方に指摘が返る(gates/README.md の射程)。
DOC_SNAP_DIR = os.path.join(DOC_DIR, "snap")
DOC_SNAP_KEEP = 24 * 3600   # 控えを残す秒数。投稿のゲートに止められた Bash は後のフックが走らないので、古い控えを消す
# 名前で推すのは、フックの入力に MCP のツールの注記(readOnlyHint など)が載らないから。外れた名前の書くツールは拾い漏れる
# (書いた文書を読まないだけで、投稿のゲートには関わらない)
MCP_WRITE_RE = re.compile(r"write|edit|create|update|save|put|append|move|copy|rename|replace|insert", re.I)
PATH_KEYS = ("file_path", "path", "filePath", "notebook_path", "filename", "destination", "target")


def _git_docs(root):
    """git の作業ツリー root の変更一覧(追跡外も含む)のうち文書 → {実パス: [mtime_ns, 大きさ]}。取れなければ None。"""
    out = _git(["status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"], root)
    if out is None:
        return None
    docs = {}
    for ent in out.decode("utf-8", "replace").split("\0"):
        if len(ent) < 4 or not ent[3:].lower().endswith(DOC_EXTS) or ent[:2] in UNMERGED:
            continue
        full = os.path.realpath(os.path.join(root, ent[3:]))   # porcelain のパスは作業ツリーのルートから
        try:
            st = os.stat(full)
        except OSError:
            continue   # 消された文書
        if stat.S_ISREG(st.st_mode):
            docs[full] = [st.st_mtime_ns, st.st_size]
    return docs


def _snap_file(payload):
    return os.path.join(DOC_SNAP_DIR, _safe(str(payload.get("tool_use_id") or "")) + ".json")


# 書いた役が書いた文書と、git が作業ツリーに持ち込んだ文書(リベース・merge・pull・checkout など)を分ける。
# フックの入力はツールの入力と出力だけで、Bash が変えたファイルは載らない(公式の hooks の文書の入力のフィールド)。だから git の記録で分ける:
# HEAD の移動の記録(reflog)の 1 件ごとの見出しは、移したコマンドが書く。git commit は「commit」「commit (initial)」
# 「commit (amend)」で、merge の後の commit は「commit (merge)」、cherry-pick・rebase の途中の commit は「commit (cherry-pick)」
# 「commit (rebase)」、rebase・pull・checkout などは呼んだコマンドの名前(GIT_REFLOG_ACTION。git 2.50.1 の builtin/commit.c)。
# 書いた役の書いた物と見るのは、前の 3 つの見出しの commit が変えた文書だけにする。前(0.18.0 まで)は走る前と後の HEAD の差を
# 丸ごと拾ったので、origin/main の上にリベースするとメインブランチから入った文書 6 本まで書いた文書として読み、書いていない役に直せない
# 指摘が積もった(2026-10-16 に割り振りの部署で実測。15 本のうち 6 本)。git が作業ツリーに書くコマンド(下の GIT_TREE_CMDS)を
# 走らせたか、HEAD を commit 以外で動かしたコマンドでは、変更一覧の差も git の持ち込みと見て拾わない(字面に中身の在る書き込み先は拾う)。
# 衝突して止まった文書(変更一覧の印 UU・AA など)は、いつも拾わない。書いた役が直して git add した後に、変わった文書として拾う
# **見出しを読むのは、機械向けの形が無いから**(docs/standards/machine-readable-values.md の決まり 2 の最後)。どのコマンドが HEAD を
# 動かしたかを porcelain の形で出す口を git は持たない。見出しの「commit」「commit (amend)」などは git が訳さずに書く ASCII の語で
# (builtin/commit.c の reflog_msg。_() で囲まない)、_git は LC_ALL=C で読む。知らない見出しは commit 以外の移動と見て、
# 変更一覧の差を拾わない側(書いていない文書を読まない側)に倒れる
OWN_COMMIT_MSGS = ("commit", "commit (initial)", "commit (amend)")
GIT_TREE_CMDS = ("checkout", "restore", "reset", "rebase", "merge", "pull", "cherry-pick", "revert", "am", "apply", "stash")
GIT_VALUE_OPTS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env")   # 値を次の語に取る git の旗
UNMERGED = ("DD", "AU", "UD", "UA", "DU", "AA", "UU")   # git status --porcelain の衝突の印(git-status の文書の Short Format)
REFLOG_MAX = 500   # 1 回のコマンドの間に足された移動を探す上限(長いリベースでも 1 commit に 1 件と数件)


def _reflog(root, n):
    """HEAD の移動の記録を新しい順に n 件まで [[移した先の commit, 時刻つきの位置, 見出し], …]。無い・取れなければ []。"""
    out = _git(["log", "-g", "-n", str(n), "--date=raw", "--format=%H%x1f%gd%x1f%gs%x1e", "HEAD", "--"], root)
    rows = [r.lstrip("\n").split("\x1f") for r in (out or b"").decode("utf-8", "replace").split("\x1e")]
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


def _git_subcommand(args):
    """git の単純コマンドの引数(コマンド名の後)から、下位のコマンドの名前。無ければ ""。"""
    i = 0
    while i < len(args):
        a = args[i]
        if a in GIT_VALUE_OPTS:
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return a
    return ""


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
LEDGER_MAX = 1 << 20   # 帳面がこの大きさ(バイト)を超えたら、DOC_SNAP_KEEP より古い行を捨てて書き直す
COMMIT_RE = re.compile(r"\bgit\b[^\n;&|]*\bcommit\b")
DOC_NAME_RE = re.compile(r"[^\s'\"`<>|;&()=,]+")


def _role(session, agent):
    """役の名前(待ちの一覧と同じ)。"""
    return os.path.basename(_pending(session, agent))[:-len(".pending")]


def _ledger(path):
    """帳面の行(JSON)を読む。大きくなりすぎたら古い行を捨てる。帳面が無ければ []。

    読み書きは _locked の中でする(並ぶ役のフックが足した行を、古い行を捨てる書き直しで消さない)。読めない行は
    _lost で知らせて飛ばす(帳面の行は見分けの材料で、欠けると見分けずに拾う側に倒れる)。"""
    with _locked(path):
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line for line in f if line.strip()]
        except FileNotFoundError:
            return []
        except (OSError, UnicodeDecodeError) as exc:
            _lost("帳面を読めない(%s)" % path, exc)
            return []
        rows, bad = [], 0
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError as exc:
                _lost("帳面の行を読めない(%s)" % path, exc)
                bad += 1
                continue
            if isinstance(row, dict):
                rows.append(row)
            else:
                _lost("帳面の行が object でない(%s)" % path, line[:80])
                bad += 1
        try:
            if os.path.getsize(path) > LEDGER_MAX:
                cut = time.time() - DOC_SNAP_KEEP
                rows = [r for r in rows if (r.get("t1") or r.get("t") or 0) >= cut]
                _replace_text(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "%s.%d" % (path, os.getpid()))
                if bad:   # 書き直しは読めた行だけを残す。読めなかった行も消えたことを、消えた後に分かるように残す
                    _lost("帳面の古い行を捨てるときに、読めない行も捨てた(%s)" % path, "%d 行" % bad)
        except OSError as exc:
            _lost("帳面の古い行を捨てられない(%s)" % path, exc)
    return rows


def _note(path, rows):
    try:
        os.makedirs(DOC_DIR, exist_ok=True)
        with _locked(path), open(path, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    except OSError as exc:
        _lost("帳面に書けない(%s)" % path, exc)   # 書けなければ見分けずに拾う側(前と同じ)に倒れる


def _named(command):
    """コマンドの字面に現れた文書の名前(小文字)。"""
    return sorted({os.path.basename(w).lower() for w in DOC_NAME_RE.findall(command) if w.lower().endswith(DOC_EXTS)})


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
            try:
                with open(e.path, encoding="utf-8") as f:
                    w = json.load(f)
            except (OSError, ValueError):
                continue   # ほかの役が消した・書きかけの控え(並ぶ役の控えは書いた役の終わりに消える)
            if w.get("root") == root and w.get("r") is not None and later.get(w["r"], 0) <= w.get("t0", 0):
                live.append(dict(w, t1=None))
    except FileNotFoundError:
        pass   # 控えの置き場がまだ無い: 走っている役は無い
    return done + live


def _drop_snaps(role):
    """終わった役の走る前の控えを消す。後のフックが来なかった控え(投稿のゲートや利用者に止められた Bash)を、走っている窓と
    見続けないため。"""
    try:
        for e in os.scandir(DOC_SNAP_DIR):
            try:
                with open(e.path, encoding="utf-8") as f:
                    mine = json.load(f).get("r") == role
                if mine:
                    os.remove(e.path)
            except (OSError, ValueError):
                continue   # ほかの役が先に消した・書きかけの控え(残った物は DOC_SNAP_KEEP の秒で消える)
    except FileNotFoundError:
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
    top = _git(["rev-parse", "--show-toplevel"], cwd) if os.path.isdir(cwd) else None
    root = top.decode("utf-8", "replace").strip() if top else None
    docs = _git_docs(root) if root else None
    head = _git(["rev-parse", "--verify", "-q", "HEAD"], root) if docs is not None else None   # 書く前の版の在り処
    last = _reflog(root, 1) if docs is not None else []   # 走る前の HEAD の移動の記録の頭(走った間に足された分を見分ける)
    os.makedirs(DOC_SNAP_DIR, exist_ok=True)
    now = time.time()
    for e in os.scandir(DOC_SNAP_DIR):
        try:
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                os.remove(e.path)
        except OSError:
            pass   # 消せない古い控えは次の回にまた消す(古い控えは時刻で外れるので、残っても見分けを崩さない)
    command = (payload.get("tool_input") or {}).get("command") or ""
    with open(_snap_file(payload), "w", encoding="utf-8") as f:
        json.dump({"root": root if docs is not None else None, "docs": docs or {},
                   "head": head.decode("ascii", "replace").strip() if head else None,
                   "reflog": last[0] if last else None,
                   "r": _role(*_who(payload)), "t0": t0, "w": _named(command), "c": bool(COMMIT_RE.search(command))}, f)


# Bash の書き込み先のうち、人(書いた役)が書いた文書と見るのは、中身がコマンドの字面に在るものだけにする:
# ヒアドキュメント・ヒア文字列を受けたコマンドの書き込み先、echo・printf の書き込み先、それらをパイプで受けた tee・cat の行き先、
# sed -i の書き換え。ほかのコマンドの出力をリダイレクトした先(`sed -n … ci.log > x.txt`・`git log > x.txt`)と cp・mv・install の
# 行き先は、中身がコマンドの外から来る写しなので読まない。git の作業ツリーの中でも、変更一覧の差から外す。
# 前(0.14.0)は書き込み先を全部拾い、CI のログの抜粋を一時の置き場に書いた .txt を読み手が文書として読んで、詰まりを返した
# (2026-10-16 に窓口の会話で実測)。字面に書き込み先が現れない書き方(python の中で書く)は、git の中の差でだけ拾う
AUTHOR_CMDS = ("echo", "printf")   # 引数が中身
PASS_CMDS = ("cat", "tee")         # 受けた中身をそのまま書く
CLOSE_WORDS = ("}", "done", "fi", "esac")   # 複合コマンドを閉じる語(リダイレクトは中のコマンド全部の出力に掛かる)


def _drop_comments(text):
    """語の頭(行の頭・空白・; & | ( ) の後)の # から行末までを落とす。引用の中と \\ の後の # は残す。改行は残す。
    注釈を落とす前処理(normalize_shell)が読めない形と見たコマンドの書き込み先を、記録を足す側に拾い直すためだけに使う。"""
    out, i, n, quote, start = [], 0, len(text), None, 0
    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            i += 1
        elif quote == '"':
            if c == '"':
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            nl = text.find("\n", i)
            nl = n if nl < 0 else nl
            out.append(text[start:i])
            start = i = nl
            continue
        i += 1
    out.append(text[start:])
    return "".join(out)


def _written_by_command(command, cwd):
    """コマンドの書き込み先の文書の実パスを、(書いた文書, 外から来た中身の写し, git が作業ツリーを書くコマンドが在るか) に分ける。

    書いた文書は在るものだけ。
    """
    norm, heredoc_bodies = prepare(command)
    # 注釈を落とす前処理が読めない形と見たコマンド(`case $x in a)# c` の後の `echo a > x.md`・`$[1+1]` を含む物)も、
    # 書き込み先は拾う(前は何も拾わず、一時の置き場に書いた文書が検査から漏れた)。ここは記録を足す側にだけ倒し、
    # 読み違いで拾い損ねないよう、ヒアドキュメントを抜いただけの写しを注釈を落とさずに読む。外から来た中身の写しと
    # git の作業ツリーを書くコマンドは、読み違えると変更一覧の差から文書を外してしまうので、読めないときは返さない
    lenient = norm is None
    if lenient:
        norm = shield_heredocs(command)[0] or command
    # 置換(`$(…)`・`<(…)`)の中の書き込みも拾うよう、置換の中も単純コマンドに割る(前の割り方。tokenize の words)
    tokens = tokenize(norm, words=False)
    if tokens is None and lenient:
        # 注釈の中の引用符(`a)# don't`)で字句解析が止まる形は、語の頭の # から行末を落として読み直す(前は何も拾わなかった)
        norm = _drop_comments(norm)
        tokens = tokenize(norm, words=False)
    if tokens is None:
        return [], [], False
    cmds = split_commands(tokens)
    files = BodyFiles(cmds, cwd, heredoc_bodies, norm, tokens)
    wrote, copied, git_tree = [], [], False
    authored_prev = False   # パイプの前のコマンドが、中身を字面に持つコマンドだったか
    for k, c in enumerate(cmds):
        at = command_start(c.args)
        f = files.at(k, c.args[:at])
        name = os.path.basename(c.args[at]) if at < len(c.args) else ""
        rest = [a for a in c.args[at + 1:] if not a.startswith("-")]
        piped = bool(c.ops) and c.ops[-1][0] == "|"
        git_tree = git_tree or (name == "git" and _git_subcommand(c.args[at + 1:]) in GIT_TREE_CMDS)
        # ヒアドキュメントを受けても、python・sh などはそれを台本として走らせるので、出力は台本の書いた中身ではない
        fed = (any("__HEREDOC" in a for a in c.args) or any(op == "<<<" for op, _ in c.redirects)
               or (piped and authored_prev))
        authored = name in AUTHOR_CMDS or (name in PASS_CMDS and fed)
        mine, theirs = [], []
        dests = [d for op, d in c.redirects if op in WRITE_OPS]
        if name == "tee":
            dests += [a for a in rest if "__HEREDOC" not in a]
        if name in CLOSE_WORDS:
            # `{ echo …; } > x.md`・`for …; done > x.md` の書き込み先は、中の複数のコマンドの出力をまとめた物で、
            # 書いた物か写しかを 1 つに決められない。写しに分けると変更一覧の差からも外れて読まれないので、
            # どちらにも入れず、git の作業ツリーの差で拾わせる
            dests = []
        (mine if authored else theirs).extend(dests)
        if name in ("sed", "gsed") and any(a.startswith(("-i", "--in-place")) for a in c.args[at + 1:]):
            mine += [a for a in rest if a.lower().endswith(DOC_EXTS)]
        elif name in ("cp", "mv", "install") and len(rest) >= 2:
            theirs += [rest[-1]] + [os.path.join(rest[-1], os.path.basename(s)) for s in rest[:-1]]
        for d in mine:
            p = f.path(d)
            if p and p.lower().endswith(DOC_EXTS) and os.path.isfile(p):
                wrote.append(p)
        for d in theirs:
            p = f.path(d)
            if p and p.lower().endswith(DOC_EXTS):
                copied.append(os.path.realpath(p))
        authored_prev = authored
    return (wrote, [], False) if lenient else (wrote, copied, git_tree)


def _bash_docs(payload):
    """PostToolUse(Bash): (書いた文書, 走る前の控え, {書いた役の commit で拾った文書: その commit の前の版})。

    書いた文書は、控えと取り直しの差で増えた・変わった文書と、走った間の書いた役の commit が変えた文書と、
    コマンドの書き込み先の文書。git が作業ツリーに持ち込んだ分は外す(上の OWN_COMMIT_MSGS の注)。
    """
    found, commits, snap, bases, moved, items = [], [], None, {}, False, []
    try:
        with open(_snap_file(payload), encoding="utf-8") as f:
            snap = json.load(f)
        os.remove(_snap_file(payload))
    except FileNotFoundError:
        pass   # 走る前の控えが無い(走る前のフックが来なかった): git の差を取らず、書き込み先の読みだけで拾う
    except (OSError, ValueError) as exc:
        _lost("走る前の文書の控えを読めない", exc)
    if snap and snap.get("root"):
        now = _git_docs(snap["root"])
        if now is not None:
            before = snap.get("docs") or {}
            found += [p for p, st in now.items() if before.get(p) != st]
            items += [(p, now[p][0] / 1e9, snap.get("t0") or 0, False) for p in found]
        # 同じコマンドの中で書いて commit した文書は、変更一覧から消えている。HEAD が動いたなら、動いた間の書いた役の
        # commit ごとの差の文書も拾う(リベース・merge・checkout などで動いた分は拾わない)
        head = _git(["rev-parse", "--verify", "-q", "HEAD"], snap["root"])
        if (head or b"").decode("ascii", "replace").strip() != (snap.get("head") or "") or snap.get("reflog") is None:
            steps, moved = _head_moves(snap)
            for old, new, when, lo in steps:
                diff = (_git(["diff", "--name-only", "-z", "--no-renames", old, new, "--"], snap["root"]) if old else
                        _git(["diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "-z", "--no-renames", new],
                             snap["root"]))
                for rel in (diff or b"").decode("utf-8", "replace").split("\0"):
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
    command = (payload.get("tool_input") or {}).get("command") or ""
    try:
        wrote, copied, git_tree = _written_by_command(command, payload.get("cwd") or None)
    except Exception:
        wrote, copied, git_tree = [], [], False   # 静的な読みの失敗で記録の口を落とさない(手元の文書は止めない側)
    if moved or git_tree:
        found = []   # 変更一覧の差は git の持ち込みと見る
    skip = set(copied) - {os.path.realpath(p) for p in wrote}
    if snap and snap.get("root"):
        now_t = time.time()
        live = set(found + commits)
        try:
            skip |= _theirs(snap, snap.get("r") or _role(*_who(payload)), [i for i in items if i[0] in live], now_t)
        except Exception:
            pass   # 見分けの失敗で記録の口を落とさない(見分けずに拾う)
        _note(DOC_WINDOWS, [{"root": snap["root"], "r": snap.get("r") or _role(*_who(payload)), "t0": snap.get("t0") or 0,
                             "t1": now_t, "w": snap.get("w") or [], "c": bool(snap.get("c"))}])
    found = [p for p in found + commits if os.path.realpath(p) not in skip] + wrote
    return found, snap, bases


def _tool_docs(payload):
    """Write・Edit・NotebookEdit と MCP の書くツールの入力の path のフィールド。"""
    tool = str(payload.get("tool_name") or "")
    ti = payload.get("tool_input") or {}
    if tool.startswith("mcp__") and not MCP_WRITE_RE.search(tool.rsplit("__", 1)[-1]):
        return []
    if tool.startswith("mcp__"):
        return [os.path.realpath(v) for v in (ti.get(k) for k in PATH_KEYS) if isinstance(v, str) and v]
    return [os.path.abspath(v) for v in (ti.get(k) for k in ("file_path", "notebook_path")) if isinstance(v, str) and v]


def _base_dir(session, agent):
    """書いた役ごとの、前の版の控えの置き場(待ちの一覧と同じ名前)。"""
    return os.path.join(DOC_BASE_DIR, _role(session, agent))


def _base_file(where, path):
    return os.path.join(where, hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()[:40] + ".json")


def _rev_entry(path, root=None, head=None):
    """文書の HEAD の版の在り処 {"rev", "root", "rel"}。git の外・HEAD の無い checkout・作業ツリーの外なら {}(全体を読む)。"""
    if not (root and head):
        out = _git(["rev-parse", "--show-toplevel", "--verify", "-q", "HEAD"], os.path.dirname(path) or ".")
        lines = out.decode("utf-8", "replace").split("\n") if out else []
        if len(lines) < 2 or not lines[1].strip():
            return {}
        root, head = lines[0].strip(), lines[1].strip()
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    except ValueError:   # Windows で別のドライブ
        return {}
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return {}
    return {"rev": head, "root": root, "rel": rel.replace(os.sep, "/")}


def _keep_base(where, path, entry):
    """前の版の控えを、その回で最初に記録したときのものだけ残す(後から書いた分で上書きしない。O_EXCL なので並行でも 1 つ)。"""
    try:
        os.makedirs(where, exist_ok=True)
        with open(_base_file(where, path), "x", encoding="utf-8") as f:
            json.dump(entry, f, ensure_ascii=False)
    except OSError:
        pass   # 在る(先に記録した版が勝つ)か、書けない(全体を読む側に倒れる)


def _prune_bases():
    """終わりが来ずに残った控え(会話を閉じた等)を、走る前の控えと同じ秒数で消す。"""
    now = time.time()
    try:
        for e in os.scandir(DOC_BASE_DIR):
            if now - e.stat().st_mtime > DOC_SNAP_KEEP:
                shutil.rmtree(e.path, ignore_errors=True)
    except OSError:
        pass   # 置き場が無い・消せない古い控えは次の回にまた消す(控えは役ごとの置き場で、残っても今の回の読みを崩さない)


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
    if not paths:
        return
    try:
        os.makedirs(DOC_DIR, exist_ok=True)
        pending = _pending(*_who(payload))
        with _locked(DOC_PENDING_LOCK), open(pending, "a", encoding="utf-8") as f:   # 読む口が一覧を取るのと同じロック(_take_pending)
            f.write("".join(p + "\n" for p in paths))
    except OSError as exc:
        _lost("待ちの一覧に書けない(この文書はターンの終わりに読まれない)", exc)
        return
    now = time.time()
    _note(DOC_CLAIMS, [{"p": os.path.realpath(p), "r": _role(*_who(payload)), "t": now} for p in paths])
    _prune_bases()
    where = _base_dir(*_who(payload))
    resp = payload.get("tool_response") if isinstance(payload.get("tool_response"), dict) else {}
    for p in paths:
        if os.path.exists(_base_file(where, p)):
            continue   # この回の前の版はもう控えてある(git を呼ばずに済ませる)
        if isinstance(resp.get("originalFile"), str):
            entry = {"text": resp["originalFile"]}
        elif resp.get("type") == "create":
            entry = {}   # Write で新しく作った文書
        elif p in bases:
            entry = _rev_entry(p, snap["root"], bases[p]) if bases[p] else {}   # 書いた役の commit の前の版(最初の commit なら全体)
        elif snap and snap.get("root") and snap.get("head"):
            entry = _rev_entry(p, snap["root"], snap["head"])
        else:
            entry = _rev_entry(p)
        _keep_base(where, p, entry)


def _seen():
    return set(_seen_list())


def _remember(digests):
    if digests:
        _rewrite_seen(lambda old: [*old, *digests][-DOC_SEEN_KEEP:], "読んだ中身の一覧に書けない(同じ中身をまた読む)")


def _forget(digests):
    """覚えた中身のハッシュから digests を外す(読む前に覚えたが、読めなかった物)。"""
    if digests:
        drop = set(digests)
        _rewrite_seen(lambda old: [d for d in old if d not in drop], "読んだ中身の一覧から外せない(読めなかった中身を次も読まない)")


def _rewrite_seen(new_lines, failed):
    """覚えた中身の一覧を new_lines(今の一覧) に書き直す。書けなければ failed を残す。"""
    try:
        with _locked(DOC_SEEN):   # 並んだ読みどうしで、片方が覚えた分を書き直しで消さない
            lines = new_lines(_seen_list())
            # 一時のファイルは口ごとに分ける(並んだ読みどうしで同じ一時のファイルを取り合わない)
            _replace_text(DOC_SEEN, "\n".join(lines) + ("\n" if lines else ""), "%s.%d.tmp" % (DOC_SEEN, os.getpid()))
    except OSError as exc:
        _lost(failed, exc)


def _seen_list():
    try:
        with open(DOC_SEEN, encoding="utf-8") as f:
            return f.read().split()
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as exc:
        _lost("読んだ中身の一覧を読めない(全部を読み直す)", exc)
        return []


def _tmp_roots():
    """一時の置き場のルートの集合(正規化した綴りと実パスの両方)。

    既定は Python の tempfile が一時フォルダを選ぶ候補(環境変数 TMPDIR・TEMP・TMP と OS の決まった場所。最後の候補の
    カレントディレクトリは除く)と、実際に選んだ tempfile.gettempdir()。gettempdir() だけでは足りない: macOS では
    TMPDIR が /var/folders/… を指し、Claude Code の scratchpad(/private/tmp/claude-<uid>/…)は /tmp の下にある
    (2026-10-16 に実測)。macOS の /tmp → /private/tmp・/var → /private/var のように綴りと実体が違うので、両方を持つ。
    COLDREAD_TMP_DIRS(os.pathsep 区切り)が在れば、既定の代わりにそれを使う(試験は一時フォルダの下で走るので)。
    """
    raw = os.environ.get("COLDREAD_TMP_DIRS")
    if raw is not None:
        dirs = raw.split(os.pathsep)
    else:
        dirs = [tempfile.gettempdir()] + [os.environ.get(k) for k in ("TMPDIR", "TEMP", "TMP")]
        if os.name == "nt":
            dirs += [os.path.expanduser(r"~\AppData\Local\Temp"), os.path.expandvars(r"%SYSTEMROOT%\Temp")]
        else:
            dirs += ["/tmp", "/var/tmp", "/usr/tmp"]
    return {os.path.normcase(f(d)) for d in dirs if d for f in (os.path.abspath, os.path.realpath)}


def _job_tmp(p, jobs_roots):
    """正規化したパス p が、Claude Code の会話ごとの一時の置き場 <jobs>/<会話の id>/tmp の下か。

    場所の決まりは公式の文書(agent-view「Where state is stored」の `~/.claude/jobs/<id>/tmp/`「Per-session scratch
    directory」と、env-vars の CLAUDE_JOB_DIR。2026-10-16 に確認)。jobs は設定の置き場(CLAUDE_CONFIG_DIR)の下。
    0.16.0 の一時の置き場のルートはこれを含まず、部署が結果報告のために書く要約(jobs/<id>/tmp/summary.md など)を読んでいた
    (2026-10-16 の docs.log)。会話の id ごとに置き場が在るので、ルートの集合でなく形で見る。
    """
    for jobs in jobs_roots:
        try:
            rel = os.path.relpath(p, jobs)
        except ValueError:   # Windows で別のドライブ
            continue
        parts = rel.split(os.sep)
        if parts[0] != os.pardir and len(parts) >= 3 and parts[1] == "tmp":
            return True
    return False


def _scratch(path):
    """git の作業ツリーの外で、一時の置き場の下に在るファイルか(書いた役が自分のために置いた写し・タスクの文書。読まない)。"""
    roots = _tmp_roots()
    job_dir = os.environ.get("CLAUDE_JOB_DIR")   # 会話が jobs の外に置かれても、その会話の分はルートとして見る
    if job_dir:
        roots |= {os.path.normcase(f(os.path.join(job_dir, "tmp"))) for f in (os.path.abspath, os.path.realpath)}
    jobs = os.path.join(CONFIG_DIR, "jobs")
    jobs_roots = {os.path.normcase(f(jobs)) for f in (os.path.abspath, os.path.realpath)}
    under = False
    for p in {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}:
        under = under or _job_tmp(p, jobs_roots)
        for r in roots:
            try:
                under = under or os.path.commonpath([p, r]) == r
            except ValueError:   # Windows で別のドライブ
                pass
    if not under:
        return False
    # 一時の置き場の下でも、git の作業ツリーの中なら人に見せる文書として読む。git が無い・時間切れなら外と見る
    d = os.path.dirname(os.path.abspath(path))
    return not (os.path.isdir(d) and _git(["rev-parse", "--show-toplevel"], d))


def _in_git_dir(path):
    """.git の下のファイルか(リポジトリの管理の場所。worktree の git の場所 .git/worktrees/<名前>/ も含む)。

    git は .git の名前を持つパスを索引に入れない(https://github.com/git/git/blob/master/read-cache.c の verify_path。手元の git でも
    update-index が「Invalid path」で断る)ので、
    ここのファイルは commit も push もされず、書いた会話と AI だけが読む: 部署へのタスクの下書き(--brief)・窓口の台帳
    (works-factory の .git/wf-briefs/decisions.md)・段取りのメモ(my_notes の .git/company/desk-backlog.md)など。外へ出す文は
    投稿の前の検査が、持ち主への問いは結果報告の前の検査が、送る時に読む。前は読んでいて、p2 の docs.log(2026-10-16〜11-04)では
    読んだ回の 13%(211 回)・読みの秒数の 20% が .git の下で、decisions.md は 39 回読んで 39 回とも窓口を呼び起こした(タスク e27b1f)。
    """
    for p in {os.path.abspath(path), os.path.realpath(path)}:
        if ".git" in (part.lower() for part in os.path.dirname(p).split(os.sep)):
            return True
    return False


def doc_to_read(path, seen):
    """読むなら (本文, 中身のハッシュ)、読まないなら (None, 理由)。"""
    if _scratch(path):
        return None, "一時の置き場(git の外)"
    if _in_git_dir(path):
        return None, "git の管理の場所(.git の下)"
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return None, "読めない(%s)" % type(e).__name__
    first = text.split("\n", 1)[0]
    if any(mark in first for mark in DOC_SKIP_MARKS):
        return None, "1 行目に逃げ道の印"
    if len(text) < DOC_MIN_LEN:
        return None, "%d 字(%d 字未満は読まない)" % (len(text), DOC_MIN_LEN)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if digest in seen:
        return None, "同じ中身を前に読んだ"
    return text, digest


# スキルのフォルダの文書は、AI がそれより先に読む物を補足として添える。スキル(<プラグイン>/skills/<名前>/)を使う AI は SKILL.md を
# 先に読み、同じフォルダの別ファイル(references/*.md など)は SKILL.md が指す場面で開く(スキルの書き方の標準
# docs/standards/skill-authoring.md の決まり 3・4)。別ファイルを 1 本だけ読ませると SKILL.md で説明した語(機械・材料など)が取れず、
# SKILL.md を 1 本だけ読ませると指した別ファイルの中身が無いと詰まり、直すたびに別の所で詰まって --land が止まった(2026-10-18、
# attention の 3 本の分けで詰まり 7 → 19 件)。別ファイルには SKILL.md を前提として添える(標準では SKILL.md の本文は 500 行未満)。SKILL.md には
# 指した先の中身を添えず、指した先は開く場面で読む物だと言うだけにする: AI は別ファイルを開く前に SKILL.md で詰まるので、SKILL.md の語は
# SKILL.md の中で取れるかを今までどおり見る。中身まで添えると、12 本を指す SKILL.md(works-dispatch の dispatch)を 1 行直すだけで
# フォルダのほぼ全部を読ませ、抜き出しで縮めた意味が無くなる。前提は作業ツリーの今の中身
DOC_PREMISE_NOTE = ("補足: 本文は、AI が使う手順書(スキル)の別ファイル。AI はスキルの本文(SKILL.md)を先に読み、SKILL.md が指す場面で"
                    "この文書を開く。下の「前提」はその SKILL.md で、AI は読み終えている。SKILL.md で説明している語・手順は分かっているものとして読む。"
                    "前提への指摘は書かない。本文についてだけ報告する。\n\n")
PREMISE_MARK = "--- 前提: %s ---\n"
PREMISE_END = "--- 前提ここまで ---\n\n"
DOC_POINTED_NOTE = ("補足: 本文は、AI が使う手順書(スキル)の本文(SKILL.md)。本文が指す同じフォルダのファイル(%s)は、AI が本文の指す場面で"
                    "開いて読む物で、ここには添えていない。指した先の中身が本文に無いことは詰まりにしない。ただし、いつ開くか・何が入っているかが"
                    "本文から分からない指し方と、本文の語・手順が本文の中だけで取れない所は、今までどおり報告する。\n\n")


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def _skill_dir(full):
    """full を含むスキルのフォルダ(skills/<名前>/ で、名前が大文字小文字まで SKILL.md のファイルの在るフォルダ)。無ければ None。"""
    d = os.path.dirname(full)
    while True:
        if os.path.basename(os.path.dirname(d)) == "skills":
            try:
                if "SKILL.md" in os.listdir(d):
                    return d
            except OSError as exc:
                _lost("スキルのフォルダを読めない(%s。スキルの外の文書として読む)" % d, exc)
        if os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)


def skill_premise(path):
    """path がスキルのフォルダの文書なら、依頼文の本文の印の手前に足す補足(上の DOC_PREMISE_NOTE か DOC_POINTED_NOTE)。ほかは空。"""
    full = os.path.abspath(path)
    d = _skill_dir(full)
    skill = _read_text(os.path.join(d, "SKILL.md")) if d else None
    if skill is None:
        return ""
    rel = os.path.relpath(full, d).replace(os.sep, "/")
    if rel != "SKILL.md":
        return DOC_PREMISE_NOTE + PREMISE_MARK % "SKILL.md" + skill.rstrip("\n") + "\n" + PREMISE_END
    pointed = []
    for top, dirs, files in os.walk(d):
        dirs.sort()
        for name in sorted(files):
            r = os.path.relpath(os.path.join(top, name), d).replace(os.sep, "/")
            # パスとして書いた所だけ(references/a.md の a.md や、x.md を含む index.md には当てない)
            if r != "SKILL.md" and re.search(r"(?<![\w./-])" + re.escape(r) + r"(?![\w/-])", skill):
                pointed.append(r)
    return DOC_POINTED_NOTE % "・".join(pointed) if pointed else ""


def doc_prompt(body, focus=False, premise=""):
    """読み手に渡す依頼文+本文。スキルのフォルダの補足(skill_premise)と、抜き出し(focus)なら読む範囲の補足を、本文の印の手前に足す。"""
    if not (focus or premise):
        return COLD_PROMPT + body
    return COLD_PROMPT[:-len(BODY_MARK)] + premise + (DOC_FOCUS_NOTE if focus else "") + BODY_MARK + body


def read_doc(text, focus=False, premise="", timeout=DOC_READ_TIMEOUT):
    """文書を 1 本、投稿と同じ観点(COLD_PROMPT)で読ませて、種類ごとの指摘を返す。答えの形が違えば例外。premise はスキルのフォルダの補足(skill_premise)。
    求めること・急ぐかの詰まりは止めない側に移す(DOC_ASK_NOTE)。"""
    found = sort_findings(run_reader(doc_prompt(text, focus, premise), reader_schema(COLD_KINDS),
                                     model=DOC_MODEL, effort=DOC_EFFORT, timeout=timeout), COLD_KINDS)
    return demote(found, lambda item: item["cause"] != "ask", DOC_ASK_NOTE)


# ---- 書き換えた所の抜き出し ----
# セクションは見出しから次の見出しの手前まで(深さは見ない。いちばん内側のセクション)。見出しの書き方は拡張子で決める:
# md・mdx は ATX(# 〜 ######。コードの囲みと冒頭の frontmatter の中は見ない)、adoc は = 〜 ======、rst は下線
# (と上線)付きの行。txt と、見出しの無い文書は、変えた行の前後 DOC_CONTEXT 行を段落の切れ目まで広げる。
# DOC_SECTION_MAX 字を超えるセクションは、セクションの見出しと、変えた行を含む段落・箇条だけにする(_block)
_MD_HEAD = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_MD_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_ADOC_HEAD = re.compile(r"={1,6}[ \t]+\S")
_RST_RULE = re.compile(r"""([=\-~^"'`#*+:.])\1+[ \t]*$""")
_ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])[ \t]")   # 字下げの無い箇条の頭(字下げした箇条は、何の箇条かが分かるよう親の箇条に含める)


def _front_end(lines):
    """冒頭の frontmatter(--- で挟んだ行)の次の行。無ければ 0。"""
    if lines and lines[0].strip() == "---":
        for k in range(1, len(lines)):
            if lines[k].strip() in ("---", "..."):
                return k + 1
    return 0


def _sections(lines, ext):
    """(セクションの始まりの行の並び, 見出しを成す行の集まり)。"""
    starts, marks = [], set()
    if ext in (".md", ".mdx"):
        fence = None
        for k in range(_front_end(lines), len(lines)):
            m = _MD_FENCE.match(lines[k])
            if m:
                mark = m.group(1)[0]
                fence = mark if fence is None else (None if fence == mark else fence)
            elif fence is None and _MD_HEAD.match(lines[k]):
                starts.append(k)
                marks.add(k)
    elif ext in (".adoc", ".asciidoc"):
        for k, line in enumerate(lines):
            if _ADOC_HEAD.match(line):
                starts.append(k)
                marks.add(k)
    elif ext == ".rst":
        for k in range(len(lines) - 1):
            title, rule = lines[k], lines[k + 1]
            if (title.strip() and not _RST_RULE.match(title) and _RST_RULE.match(rule)
                    and len(rule.rstrip()) >= len(title.rstrip())):
                over = k > 0 and _RST_RULE.match(lines[k - 1]) and lines[k - 1].strip()[:1] == rule.strip()[:1]
                start = k - 1 if over else k
                if not starts or starts[-1] < start:
                    starts.append(start)
                    marks.update((start, k, k + 1))
    return starts, marks


WORD_SWAP_MAX = 12   # 語の置き換えだけの行と見る、手で選んだ語の 1 か所の字数の上限(「fast-forward」が 12 字)
# 手で選んだ語に使える字(片仮名・英数字・ハイフン・空白)。漢字と仮名を許すと「ブランチ以外」「ではなく」のように意味を足せる
WORD_SWAP_CHARS = re.compile(r"[\u30a1-\u30faー\uff66-\uff9fA-Za-z0-9\- ]+")


def _script(ch):
    """字の種類(漢字は 1、片仮名は 2、ほかは 0)。"""
    return 1 if "\u3400" <= ch <= "\u9fff" else 2 if "\u30a1" <= ch <= "\u30ff" else 0


def _word_span(text, a, b):
    """置き換えが変えた字の範囲 [a, b) を、両端と同じ種類(漢字・片仮名)の字の続く所まで広げた範囲。字の単位の比べは前後の版に
    共通の字を残す(「旧語」→「新語」は「旧」だけが変わる)ので、語の単位にそろえる。"""
    if a < b:
        while a > 0 and _script(text[a]) and _script(text[a - 1]) == _script(text[a]):
            a -= 1
        while b < len(text) and _script(text[b - 1]) and _script(text[b]) == _script(text[b - 1]):
            b += 1
    return a, b


def _same_words(old, fixed, new):
    """今の行 new が、前の行 old のうち置き換え(old を置き換えた fixed)が変えた語の所だけを、別の語にした行か。置き換えの結果と違う
    語を手で選んだ行(グラフの「節」を、置き換えの「セクション」でなく「ノード」にした)も、語の所の外を変えず、選んだ語が片仮名・英数字
    だけ(WORD_SWAP_CHARS)なら同じと見る。語を消しただけの所と、漢字・仮名を足した所は書き換えに数える。"""
    if fixed == new:
        return True
    spans = [_word_span(old, i1, i2) for tag, i1, i2, _j1, _j2
             in difflib.SequenceMatcher(None, old, fixed, autojunk=False).get_opcodes() if tag != "equal"]
    if not spans:
        return False
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        word = new[j1:j2]
        if tag != "equal" and (len(word) > WORD_SWAP_MAX or not WORD_SWAP_CHARS.fullmatch(word)
                               or not any(a <= i1 and i2 <= b for a, b in spans)):
            return False
    return True


def _changed(base_lines, lines, fixed=None):
    """今の版で書き換えた行の範囲 [(始め, 終わり)]。消しただけの所は、その前後の行。fixed は base_lines を語の置き換え
    (branch-check の --fixer)に通した行の並び(base_lines と同じ数)で、語の置き換えだけの行(_same_words)は書き換えに数えない。"""
    n, out = len(lines), []

    def mark(j1, j2):
        out.append((j1, j2) if j2 > j1 else (max(0, j1 - 1), min(n, j1 + 1)))

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base_lines, lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if fixed is None or tag != "replace":
            mark(j1, j2)
            continue
        # 書き換えた所の中を、置き換えた前の行ともう一度比べ、行の数がそろう所は 1 行ずつ語の置き換えだけの行かを見る
        sub = difflib.SequenceMatcher(None, fixed[i1:i2], lines[j1:j2], autojunk=False)
        for t, a1, a2, b1, b2 in sub.get_opcodes():
            if t == "replace" and a2 - a1 == b2 - b1:
                for k in range(a2 - a1):
                    if not _same_words(base_lines[i1 + a1 + k], fixed[i1 + a1 + k], lines[j1 + b1 + k]):
                        mark(j1 + b1 + k, j1 + b1 + k + 1)
            elif t != "equal":
                mark(j1 + b1, j1 + b2)
    return [(a, b) for a, b in out if b > a]


def _paragraph(lines, a, b):
    """[a, b) を前後 DOC_CONTEXT 行広げ、さらに段落の切れ目(空行)まで広げる(広げるのは片側 20 行まで)。"""
    n = len(lines)
    a, b = max(0, a - DOC_CONTEXT), min(n, b + DOC_CONTEXT)
    for _ in range(20):
        if a > 0 and lines[a - 1].strip():
            a -= 1
    for _ in range(20):
        if b < n and lines[b].strip():
            b += 1
    return a, b


def _block(lines, marks, a, b, sa, sb):
    """セクション [sa, sb) の中で、書き換えた行 [a, b) を含む段落・箇条の範囲。見出し・字下げの無い箇条の頭と、空行の後の
    字下げの無い行で切る(空行の後でも字下げした行は、前の箇条の続き)。コードの囲みの中では切らない。"""
    starts, fence, cut = [], None, True
    for k in range(sa, sb):
        line = lines[k]
        m = _MD_FENCE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence:
                fence = None
            continue
        if not line.strip():
            cut = True
            continue
        if (cut and not line[:1].isspace()) or k in marks or _ITEM.match(line):
            starts.append(k)
        cut = k in marks
        if m:
            fence = m.group(1)[0]
    i, j = bisect.bisect_right(starts, a) - 1, bisect.bisect_right(starts, b - 1)
    return starts[i] if i >= 0 else sa, starts[j] if j < len(starts) else sb


def _lead(lines, marks):
    """何の文書かを知るために添える冒頭(frontmatter の後の、題と最初の段落)。"""
    start = j = _front_end(lines)
    n = len(lines)
    while j < n and (not lines[j].strip() or j in marks):
        j += 1
    while j < n and lines[j].strip() and j not in marks:
        j += 1
    return start, min(j, start + DOC_LEAD_MAX)


def doc_excerpt(path, text, base, fixer=None):
    """前の版 base から書き換えた所を含むセクション(長いセクションはセクションの見出しと書き換えた段落・箇条)と冒頭を抜き出した本文。全体を読ませるなら None、書き換えが無ければ ""。
    fixer は語の置き換え(本文を受けて置き換えた本文を返す。branch-check の --fixer)で、前の行を置き換えた結果と同じ行は書き換えに数えない。"""
    if not base:
        return None
    base = base.replace("\r\n", "\n")
    lines, base_lines = text.split("\n"), base.split("\n")
    fixed = fixer(base).split("\n") if fixer else None
    if fixed is not None and len(fixed) != len(base_lines):
        log_line(DOC_LOG, "fixer-lines\t%d → %d 行で、置き換えを当てない\t%s" % (len(base_lines), len(fixed), path))
        fixed = None
    touched = _changed(base_lines, lines, fixed)
    if not touched:
        return ""
    n = len(lines)
    starts, marks = _sections(lines, os.path.splitext(path)[1].lower())
    spans = []   # (始め, 終わり, 種類)。種類は 0 が冒頭、1 がセクションの見出し、2 が書き換えた所
    for a, b in touched:
        if starts:   # 範囲の頭の行が入るセクションの始めから、尻の行が入るセクションの終わりまで
            i, j = bisect.bisect_right(starts, a) - 1, bisect.bisect_right(starts, b - 1) - 1
            sa, sb = starts[i] if i >= 0 else 0, starts[j + 1] if j + 1 < len(starts) else n
            bounds = [sa] + [s for s in starts if sa < s < sb] + [sb]
            if max(len("\n".join(lines[x:y])) for x, y in zip(bounds, bounds[1:])) <= DOC_SECTION_MAX:
                spans.append((sa, sb, 2))
                continue
            # 長いセクションは、書き換えた段落・箇条と、どのセクションかを知るための見出しだけ(上の DOC_SECTION_MAX)
            spans.append(_block(lines, marks, a, b, sa, sb) + (2,))
            hb = sa
            while hb < sb and hb in marks:
                hb += 1
            if hb > sa:
                spans.append((sa, hb, 1))
        else:
            spans.append(_paragraph(lines, a, b) + (2,))
    la, lb = _lead(lines, marks)
    if lb > la:
        spans.append((la, lb, 0))
    parts = []   # 重なるか接する範囲を合わせる。合わせた範囲の種類は、書き換えた所・セクションの見出し・冒頭の順に強い物
    for a, b, kind in sorted(spans):
        if parts and a <= parts[-1][1]:
            parts[-1] = [parts[-1][0], max(parts[-1][1], b), max(parts[-1][2], kind)]
        else:
            parts.append([a, b, kind])
    if sum(b - a for a, b, _ in parts) >= DOC_WHOLE_RATIO * n:
        return None
    out, pos = [], 0
    for a, b, kind in parts:
        if a > pos and any(line.strip() for line in lines[pos:a]):
            out.append("(略: %d 行)" % (a - pos))
        out.append((DOC_LEAD_LABEL, DOC_HEAD_LABEL, DOC_PART_LABEL)[kind] + "\n" + "\n".join(lines[a:b]).strip("\n"))
        pos = max(pos, b)
    if pos < n and any(line.strip() for line in lines[pos:]):
        out.append("(略: %d 行)" % (n - pos))
    return "\n\n".join(out) + "\n"


def _cat_blobs(root, specs):
    """git cat-file --batch で <rev>:<path> の中身を読む。読めない(HEAD に無い・UTF-8 でない)ものは None。"""
    try:
        r = subprocess.run(["git", "-C", root, "cat-file", "--batch"], input="".join(s + "\n" for s in specs).encode("utf-8"),
                           capture_output=True, timeout=GIT_TIMEOUT, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.SubprocessError):
        return [None] * len(specs)
    out, pos, data = [], 0, r.stdout if r.returncode == 0 else b""
    for _ in specs:
        nl = data.find(b"\n", pos)
        if nl < 0:
            out.append(None)
            continue
        head = data[pos:nl].split()
        pos = nl + 1
        if len(head) == 3 and head[1] == b"blob" and head[2].isdigit():
            size = int(head[2])
            try:
                out.append(data[pos:pos + size].decode("utf-8"))
            except UnicodeDecodeError:
                out.append(None)
            pos += size + 1
        else:
            out.append(None)   # missing(追跡外・新しい文書)
    return out


def _bases(where, paths):
    """{パス: 前の版の本文}。控えの無い・前の版の無い(新しい)文書は None(全体を読む)。"""
    out, revs = {}, {}
    for p in paths:
        try:
            with open(_base_file(where, p), encoding="utf-8") as f:
                e = json.load(f)
        except (OSError, ValueError):
            e = {}
        if isinstance(e.get("text"), str):
            out[p] = e["text"]
        elif e.get("rev") and e.get("root") and e.get("rel") and "\n" not in e["rel"]:
            revs.setdefault(e["root"], []).append((p, "%s:%s" % (e["rev"], e["rel"])))
        else:
            out[p] = None
    for root, items in revs.items():
        for (p, _), blob in zip(items, _cat_blobs(root, [spec for _, spec in items])):
            out[p] = blob
    return out


def _generated(paths):
    """読まない印の付いた文書。git の属性 linguist-generated(GitHub Linguist の、人が書いていない生成物の印)か -coldread。

    linguist-generated の値の読み方は Linguist に合わせる(lib/linguist/lazy_blob.rb の boolean_attribute: 付いていて
    "false" でなければ生成物)。git check-attr は付いていない・-linguist-generated を unspecified・unset と返す。
    coldread は unset(-coldread)だけを外す印にする。git の外の文書は印が無い側。
    """
    by_dir, out = {}, set()
    for p in paths:
        by_dir.setdefault(os.path.dirname(p) or ".", []).append(p)
    for d, ps in by_dir.items():
        try:
            r = subprocess.run(["git", "-C", d, "check-attr", "-z", "--stdin", GENERATED_ATTR, SKIP_ATTR],
                               input=b"".join(os.path.basename(p).encode("utf-8") + b"\0" for p in ps),
                               capture_output=True, timeout=GIT_TIMEOUT, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
        except (OSError, subprocess.SubprocessError):
            continue   # 印を引けない: 生成物と見ずに読む側に倒す(読まずに通す側には倒さない)
        if r.returncode != 0:
            continue
        f = r.stdout.decode("utf-8", "replace").split("\0")
        for k in range(0, len(f) - 2, 3):
            if (f[k + 2] not in ("unspecified", "unset", "false") if f[k + 1] == GENERATED_ATTR else f[k + 2] == "unset"):
                out.update(p for p in ps if os.path.basename(p) == f[k])
    return out


DOC_FOCUS_MARK = "(書き換えたセクションだけを読んだ)"   # doc_feedback の 1 行目のパスの後ろに付ける印


def doc_feedback(path, found, focus=False, carried=()):
    """1 本の文書の指摘を、直してほしい順のセクションにする(詰まりも補完も前からの詰まりも無ければ空)。focus は書き換えた所だけを
    読ませたとき。carried はブランチのゲートで、メインブランチの版にも在ったので止めなかった詰まり。"""
    if not (found["stuck"] or found["guess"] or carried):
        return ""
    return "\n".join(filter(None, (
        "■ %s%s" % (path, DOC_FOCUS_MARK if focus else ""),
        section("詰まり(直す):", finding_lines(found, "stuck")),
        section("メインブランチの版にも在った詰まり(このブランチでは止めない。直すかは判断してよい):", list(carried)),
        section("coldreader が推測で埋めた箇所(意図と違うなら直す):", finding_lines(found, "guess")),
        section("残った疑問(反映するかは判断してよい):", finding_lines(found, "question")),
    )))


def _down_reason(exc):
    """読めなかった訳を、書き手に返す短い言葉にする。"""
    if isinstance(exc, subprocess.TimeoutExpired):
        return "読み手が %d 秒で時間切れ" % exc.timeout
    if isinstance(exc, ReaderAuth):
        return "読み手の認証が切れたか使用枠が尽きた(%s)" % str(exc)[:120].replace("\n", " ")
    return "読み手を起動できなかった(%s)" % str(exc)[:80].replace("\n", " ")


def _timed_read(text, focus, timeout, premise=""):
    """read_doc に、かかった秒を添える。((結果, 例外), 秒)。秒は docs.log に残し、次に重さを測れるようにする。"""
    start = time.monotonic()
    try:
        got = (read_doc(text, focus, premise, timeout), None)
    except Exception as exc:
        got = (None, exc)
    return got, time.monotonic() - start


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
    # 同じ文書が別の綴り(Write の abspath と Bash の実パス)で載っていても 1 回だけ読む
    paths = list({os.path.realpath(p): p for p in paths}.values())
    who = "sid=%s" % session[:8] + ("\taid=%s" % agent[:17] if agent else "")
    last = {}
    for c in _ledger(DOC_CLAIMS):
        if c.get("t", 0) >= last.get(c.get("p"), {}).get("t", 0):
            last[c.get("p")] = c
    role = _role(session, agent)
    for path in [p for p in paths if last.get(os.path.realpath(p), {}).get("r", role) != role]:
        log_line(DOC_LOG, "skip\t後からほかの役が書いた(%s)\t%s\t%s" % (last[os.path.realpath(path)]["r"][:26], who, path))
        paths.remove(path)
    where = _base_dir(session, agent)
    bases = _bases(where, paths)
    shutil.rmtree(where, ignore_errors=True)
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
    notes, counts, down = [], {"stuck": 0, "guess": 0}, []
    if not picked:
        return notes, counts, down, 0
    later, picked = (picked[limit:], picked[:limit]) if limit else ([], picked)
    # 上限を超えた分は、前の版の控えを置き直して待ちの一覧に戻す(次の終わりに、書き換えた所だけを読む)。控えは上で消した後に
    # 置き直すので、その間に次のターンの書き込みが同じ文書の控えを先に置くと、そちらが残る(上の rmtree が裏の読みの間に置かれた
    # 控えを消すのと同じ、前からの隙間)
    if later:
        for path, _, _, _ in later:
            _keep_base(where, path, {"text": bases[path]} if bases.get(path) is not None else {})
        pending = _pending(session, agent)
        try:
            with _locked(DOC_PENDING_LOCK), open(pending, "a", encoding="utf-8") as f:
                f.write("".join(path + "\n" for path, _, _, _ in later))
        except OSError as exc:
            _lost("読みきれない文書を待ちの一覧に戻せない(%s。書き直すまで読まれない)" % pending, exc)
        log_line(DOC_LOG, "defer\t%d\t%s" % (len(later), who))
    # 読む前に、読む中身を読んだ物として覚えておき、読めなかった物だけ後で外す。読み終えてから覚えていた頃は、裏の読み
    # (1 回 2〜4 分)の間に同じ文書が commit で記録し直され、次のターンの終わりの読みが同じ中身をもう一度読んだ
    # (2026-10-17 に説明書の部署で実測: 同じ 11 本を 05:29:04 と 05:30:23 に同じ字数で 2 回読んだ)
    # 読みかけに先に書く(覚えてから書くまでの間に切られると、覚えた中身を忘れる手がかりが無い)
    try:   # 読みの途中で切られたら、次の口が読みかけから覚えた物を忘れて読み直す
        with open(claim, "a", encoding="utf-8") as f:
            f.write("".join(DOC_SEEN_MARK + digest + "\n" for _, _, digest, _ in picked))
    except OSError as exc:
        _lost("読みかけに覚えた中身を書けない(%s。切られたら、その中身は読み直されない)" % claim, exc)
    _remember([digest for _, _, digest, _ in picked])
    with concurrent.futures.ThreadPoolExecutor(max_workers=DOC_WORKERS) as pool:
        futures = {pool.submit(_timed_read, text if part is None else part, part is not None, timeout, skill_premise(path)): (path, text, digest, part)
                   for path, text, digest, part in picked}
        for fut in concurrent.futures.as_completed(futures):   # 読み終えた物から印を付ける(切られても読み直さない)
            (found, exc), _ = fut.result()
            if exc is None and not found["stuck"]:
                try:
                    with open(claim, "a", encoding="utf-8") as f:
                        f.write("%s%s\n" % (DOC_DONE_MARK, futures[fut][2]))
                except OSError:
                    pass   # 印が無ければ、切られたときに読み直すだけ
    unread = []
    for fut, (path, text, digest, part) in futures.items():
        (found, exc), secs = fut.result()
        if exc is not None:
            log_line(DOC_LOG, "reader-down\t%s\t%ds\te=%s\t%s\t%s" % (str(exc)[:150].replace("\n", " "), secs, DOC_EFFORT, who, path))
            down.append("%s: %s" % (path, _down_reason(exc)))
            unread.append(digest)
            continue
        # 書いた役を呼び起こすのは詰まりが在るときだけ(上の「書いた役を呼び起こす」)。推測で埋めた箇所だけなら guess で件数を残す
        note = doc_feedback(path, found, part is not None) if found["stuck"] else ""
        # 長さのフィールドは読み手に渡した字数。抜き出しなら「渡した字数/全体の字数」
        size = "%d" % len(text) if part is None else "%d/%d" % (len(part), len(text))
        kind = "finding" if note else "guess=%d" % len(found["guess"]) if found["guess"] else "clean"
        # e= は読み手の effort。アカウントごとに effort を替えて、詰まりの在る文書の割合を同じ時期の記録で比べるために残す
        log_line(DOC_LOG, "%s\t%s\t%ds\te=%s\t%s\t%s" % (kind, size, secs, DOC_EFFORT, who, path))
        if note:
            notes.append(note)
            for label in counts:
                counts[label] += len(found[label])
    _forget(unread)   # 読めなかった中身は、次の終わりにまた読む
    return notes, counts, down, len(later)


def _clip_notes(notes, limit=INLINE_MAX):
    """文書ごとの指摘(doc_feedback)を、先頭から limit 字までに収める。(返す物, 落とした物)。1 本は途中で切らず、
    最初の 1 本は limit を超えても返す。"""
    used = 0
    for n, note in enumerate(notes):
        used += len(note) + 2
        if n and used > limit:
            return notes[:n], notes[n:]
    return notes, []


def _write_findings(session, body):
    """親に返す指摘の全文をファイルに書き、その場所を返す。古いものは DOC_FINDINGS_KEEP 本を残して消す。"""
    os.makedirs(DOC_FINDINGS, exist_ok=True)
    path = os.path.join(DOC_FINDINGS, "%s-%s-%d.txt" % (time.strftime("%Y%m%d-%H%M%S"), _safe(session)[:8], os.getpid()))
    # 指摘は本文を引くので本人だけが読める(回の記録 save_round と同じ)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(body + "\n")
    try:
        _drop_oldest(DOC_FINDINGS, DOC_FINDINGS_KEEP)
    except OSError:
        pass   # 古い指摘のファイルを消せなければ次の回にまた消す(今の指摘は上で書けている)
    return path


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
    turn = "直前のターン" if background else "このターン"
    reader = "coldread(文脈を持たない初見の読み手 coldreader、モデル %s・effort %s)" % (DOC_MODEL, DOC_EFFORT)
    tail = ("読み手が読めなかった文書(%s)。手で読ませるなら %s <パス>。"
            % ("・".join(down), read_cmd())) if down else ""
    if later:   # 知らせて終わりをもう 1 度呼ぶ(サブエージェントは続き、裏の口は会話を呼び起こす)。次の終わりに残りを読む
        tail = "\n\n".join(filter(None, (tail, "書いた文書が 1 回の終わりに読める数(%d 本)を超えたので、残りの %d 本は次の終わりに読む。"
                                                 "読ませるために、この知らせの後はそのまま終えてよい" % (DOC_READ_MAX, later))))
    if agent:
        head = (reader + "が、この役が書いた文書を読んだ。"
                + ("詰まった箇所を直すこと(直した文書はこの役の終わりにまた読まれる。直さずに残すと判断したものは、"
                   "そのまま終えてよい——同じ中身は読み直さない):" if notes else ""))
        context = "\n\n".join(filter(None, (head, *notes, tail, model_notices())))
    else:
        context = tail
        if notes:
            try:
                where = _write_findings(session, "\n\n".join((reader + "が、親の会話で書いた文書を読んだ指摘。", *notes)))
            except OSError as exc:
                where, unwritten = None, exc
                log_line(DOC_LOG, "findings-unwritten\t%s\tsid=%s" % (type(exc).__name__, session[:8]))
            if where and background and _cleared(session):
                context = "\n\n".join(filter(None, ((
                    "%sが、/clear で終わった前の会話(id %s)が書いた文書 %d 本に指摘を出した(詰まり %d 件・推測で埋めた箇所 %d 件)。"
                    "この会話が書いた物ではなく、書いたときの意図はこの会話に無い。全文は %s 。"
                    "新しいサブエージェントにこのファイルを渡して詰まりを直させ、全文をこの会話に読み込まない(詰まりは意図が無くても直せる)。%s"
                    "推測で埋めた箇所は、文書のほかの所・commit の記録・タスクのファイルで意図が確かめられるものだけを直させ、"
                    "確かめられないものは直さずに残す(推測を別の推測で書き換えない)。"
                    "直さずに残すと判断したものは、そのまま終えてよい——同じ中身は読み直さない。"
                    % (reader, session[:8], len(notes), counts["stuck"], counts["guess"], where, DOC_FIXER)), tail)))
            elif where:
                context = "\n\n".join(filter(None, ((
                    "%sが、%sで書いた文書 %d 本に指摘を出した(詰まり %d 件・推測で埋めた箇所 %d 件)。全文は %s 。"
                    "新しいサブエージェントにこのファイルを渡して直させ、全文をこの会話に読み込まない。%s"
                    "推測で埋めた箇所のうち書き手の意図と違うものだけは、この会話で見て、正しい意図をサブエージェントに伝える。"
                    "直さずに残すと判断したものは、そのまま終えてよい——同じ中身は読み直さない。"
                    % (reader, turn, len(notes), counts["stuck"], counts["guess"], where, DOC_FIXER)), tail)))
            else:
                # 書き出せないときは、先頭の文書の指摘を INLINE_MAX 字まで返し、残りは文書の名前と読み直させるコマンドを返す
                # (前は全部を返していた。文書が多いと会話を食う。標準 docs/standards/agent-output.md の決まり 1・2)
                shown_notes, rest = _clip_notes(notes)
                more = ""
                if rest:
                    paths = [note.split("\n", 1)[0].removeprefix("■ ").removesuffix(DOC_FOCUS_MARK) for note in rest]
                    more = ("ほか %d 本の文書にも指摘が在る(全文をファイルに書けなかった: %s): %s%s。"
                            "それらは %s <パス> で 1 本ずつ読み直させる。"
                            % (len(rest), type(unwritten).__name__, "・".join(paths[:10]),
                               " ほか %d 本" % (len(paths) - 10) if len(paths) > 10 else "", read_cmd()))
                context = "\n\n".join(filter(None, (reader + "が、%sで書いた文書を読んだ。詰まった箇所を直すこと:" % turn,
                                                    *shown_notes, more, tail)))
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


def read_cmd():
    """知らせの文が人に打たせる、手で 1 本を読ませるコマンド(後ろに <パス> を足して打つ)。SKILL.md と同じく run-python.sh を
    通す。素の python3 は、Windows で python.org から Python を入れた機械では Microsoft Store へ誘う代わりの物に当たって終わる
    (終了の値 49。docs/trials/2026-10-26-cross-os.md・docs/standards/cross-os.md の決まり 1)。パスは / で書き、Git Bash でも
    そのまま打てる形にする。"""
    here = pathlib.Path(__file__).resolve().parent
    return "bash %s %s read" % (shlex.quote((here / "run-python.sh").as_posix()),
                                shlex.quote((here / "coldread-gate.py").as_posix()))
