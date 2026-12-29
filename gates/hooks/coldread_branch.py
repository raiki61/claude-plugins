"""coldread-gate.py の部品: main に入れる前のゲート(branch-check)。ブランチが書いた文書を読み、詰まりが在れば止める。
どの文書のどの版がブランチの書いた物かは coldread_branchdocs、判定の控えは coldread_branchmarks が決める。"""
from __future__ import annotations

import concurrent.futures
import hashlib
import importlib.util
import os
from collections.abc import Sequence
from typing import Callable

from coldread_lib import Commit, git_text, GitRoot, RelPath
from coldread_common import READER_NOTICES
from coldread_log import log_line
from coldread_findings import Finding, finding_line, finding_lines
from coldread_reader import mark_source
from coldread_doc_state import _remember, _write_findings, DOC_LOG, DOC_WORKERS
from coldread_doc_excerpt import doc_excerpt
from coldread_doc_pick import _generated, DOC_MIN_LEN, DOC_SKIP_MARK
from coldread_doc_read import _down_reason, doc_feedback, doc_prompt, read_cmd, skill_premise
from coldread_branchdocs import _branch_docs, _branch_text, _branch_where, _moved_base, _moved_lines, _restored, Unusable, Where
from coldread_branchmarks import _branch_verdict, BranchDoc, _cache_key, Last, _last_path, _load_last, _save_last, Verdict

Fixer = Callable[[str], str]   # 語の置き換え(本文 → 置き換えた本文)


# ---- メインブランチに入れる前のゲート: ブランチが書いた文書を読む ----
# 部署はターンの中でメインブランチに入れるコマンド(works-dispatch の --land)まで済ませ、ローカルの文書の読み(coldread_docs)はターンの終わりに裏で
# 走るので、指摘はいつもメインブランチに入った後に届いた(2026-10-17 に 8 件。担当の決まり「初見読みの指摘は入れる前に直す」が
# 守れなかった)。この口は --land のゲート(会社の形の [land] の check)から、入れる候補の commit を置いた一時の作業ツリーで
# 呼ばれ、メインブランチ(既定は origin/HEAD の指すブランチ)とブランチの分かれ目からブランチが足した・変えた文書を、ローカルの文書と同じ読み手と観点で読む。
# 前から在る文書は分かれ目の版と比べて書き換えたセクションだけを読ませる。詰まりが 1 件でもあれば 1 で終わって止め(分かれ目の版にも
# 同じ理由で在った詰まりは止めない。coldread_branchmarks の BASE_CHECK_HEAD)、推測で埋めた
# 箇所と疑問だけなら通す(ローカルの文書のゲートと同じ重さ: 直すのは詰まり、推測は意図と違うときだけ)。読めなかった文書が在っても
# 1 で終わる(読まずに通すと、ゲートが黙って空になる)。指摘の全文は findings/ に書き、--land が部署の窓に返す末尾の行に
# 詰まりと全文の場所を出す。メインブランチが先に進むたびにリベースして打ち直すので、同じ依頼文の判定は branch/ に覚えて読み直さない


# 語の置き換えだけの行は読み直さない(--fixer <Python のファイル>)。リポジトリの文を IT の定着語にそろえる置き換え(持ち主 2026-10-18)は
# 文書のほぼ全部のセクションに散るので、書き換えたセクションの抜き出しが 8 割(DOC_WHOLE_RATIO)を超えて文書を丸ごと読ませ、元からある
# 書き方の詰まりで --land が止まった(2026-10-19、graphloops・convergence-loops の 108 本のうち 80 本に詰まり 394 件。置き換えた語に
# 当たる詰まりは無かった)。そのファイルの fix_text(本文) を前の版に当て、置き換えが変えた語の所だけが違う今の行は書き換えに数えない
# (片仮名・英数字の別の語を手で選んだ所も含む。_same_words)。語の所の外も変えた行は今までどおり読む。語の選び方の取り違えは、初見の読み手でなく
# 置き換えた側が照合する(置き換えた語の意味が合うかは、語の前後だけを読む初見の読み手より、元の語と並べて見る側が分かる)
def _load_fixer(path: str) -> Fixer:
    """path の Python のファイルの fix_text を、例外を出さない置き換え(出せば本文をそのまま返す)にして返す。読めなければ例外。"""
    spec = importlib.util.spec_from_file_location("coldread_fixer", os.path.abspath(path))
    if spec is None or spec.loader is None:
        raise ImportError("Python のファイルとして読めない")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fix_text = getattr(mod, "fix_text", None)
    if not callable(fix_text):
        raise ImportError("fix_text(本文) が無い")

    def fixer(text: str) -> str:
        try:
            out = fix_text(text)
        except Exception as exc:
            log_line(DOC_LOG, "fixer-down\t%s" % str(exc)[:150].replace("\n", " "))
            return text
        if not isinstance(out, str):
            log_line(DOC_LOG, "fixer-down\tfix_text が文字列でない %s を返した" % type(out).__name__)
            return text
        return out
    return fixer


def branch_check(argv: list[str]) -> int:
    """--land のゲート: ブランチが書いた文書を読み、詰まりが在れば 1、読めない文書が在れば 1、無ければ 0。"""
    try:
        root, base, fixer = _branch_args(argv)
        got = _branch_docs(root, base)
        if got is None:
            raise Unusable("%s との分かれ目が取れない(--base <メインブランチの ref> で渡す)" % base)
        mb, docs = got
        where = _branch_where(root, mb)
    except Unusable as exc:
        print("coldread branch-check: %s" % exc)
        return 2
    mark_source(cwd=root, branch=where.branch)
    picked, unread, back = _branch_picked(root, mb, docs, where, fixer)
    result = _branch_read(picked)
    # ターンの終わりの読みと重ねない。覚えるのは読み終えた文書だけ(読み手が落ちた文書を覚えると、ターンの終わりの読みも
    # 読んだ物として飛ばし、どこでも読まれない。_read_claimed が読めなかった物を _forget するのと同じ)
    _remember([hashlib.sha256(doc.text.encode("utf-8")).hexdigest() for doc in picked if doc.rel not in result.failed])
    head = "coldread が、メインブランチに入れる前にブランチの文書を読んだ指摘(分かれ目 %s)。" % mb[:8]
    findings = _write_findings("branch", "\n\n".join((head, *result.notes))) if result.notes else None
    _branch_report(len(picked), result, unread, back, findings)
    return 1 if result.stuck or result.down or unread else 0


def _branch_args(argv: list[str]) -> tuple[GitRoot, str, Fixer | None]:
    """branch-check の引数と走らせた場所から (作業ツリーのルート, メインブランチの ref, 語の置き換えか None)。"""
    fixer = _fixer_arg(argv)
    top = git_text(["rev-parse", "--show-toplevel"], os.getcwd())
    if not top:
        raise Unusable("git の作業ツリーの中で走らせる")
    root = GitRoot(top.strip())
    base = _flag_arg(argv, "--base")
    if not base:
        head = git_text(["rev-parse", "--abbrev-ref", "origin/HEAD"], root)
        base = head.strip() if head else "origin/main"
    return root, base, fixer


def _flag_arg(argv: list[str], flag: str) -> str | None:
    """argv の旗 flag の次の語。旗が無いか、次の語が無ければ None。"""
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


def _fixer_arg(argv: list[str]) -> Fixer | None:
    """--fixer が在れば、そのファイルの語の置き換え(_load_fixer)。無ければ None。"""
    if "--fixer" not in argv:
        return None
    path = _flag_arg(argv, "--fixer") or ""
    try:
        return _load_fixer(path)
    except Exception as exc:
        raise Unusable("--fixer の %s から fix_text を読めない(%s)" % (path or "(パスが無い)", str(exc)[:150]))


def _branch_picked(root: GitRoot, mb: Commit, docs: Sequence[tuple[RelPath, str]], where: Where,
                   fixer: Fixer | None) -> tuple[list[BranchDoc], list[str], int]:
    """ブランチの文書 docs のうち読む物の並びと、開けなかった文書の訳の並びと、メインブランチに前に在った版へ戻しただけなので外した
    文書の数。生成物の印・短い・読まない印・分かれ目から書き換えの無い物と、前の回から変わらない物も外す。"""
    generated = _generated([full for _, full in docs]) if docs else set()
    moved = _moved_lines(root, mb) if docs else set()
    restored = _restored(root, mb, where.tip, [rel for rel, _ in docs])
    picked, unread, back = [], [], 0
    for rel, full in docs:
        try:
            text = _branch_text(root, where.tip, rel, full)
        except FileNotFoundError:  # noqa: S112
            continue   # ブランチが書いた後に作業ツリーで消した文書(main へは入らない)
        except (OSError, UnicodeDecodeError) as exc:
            unread.append("%s: %s" % (rel, str(exc)[:80]))   # 数えずに飛ばすと、読めない文書が読んだ文書の数から黙って消える
            continue
        if full in generated or len(text) < DOC_MIN_LEN or DOC_SKIP_MARK in text.split("\n", 1)[0]:
            continue
        if restored.get(rel) == text:   # 作業ツリーに commit していない書き足しが在れば、字が違うので読む
            log_line(DOC_LOG, "skip\tメインブランチに前に在った版と同じ\tbranch\t%s" % rel)
            back += 1
            continue
        old = git_text(["show", "%s:%s" % (mb, rel)], root)
        part = doc_excerpt(full, text, old if old is not None else _moved_base(text, moved), fixer)
        if part != "":
            picked.append(_branch_doc(rel, full, text, old, part, _last_path(where.key, rel), fixer))
    return picked, unread, back


def _branch_doc(rel: RelPath, full: str, text: str, old: str | None, part: str | None, lpath: str | None, fixer: Fixer | None) -> BranchDoc:
    """読むと決めた文書 1 本の BranchDoc。part は分かれ目の版からの抜き出し(None なら全体)で、前の回の控え(lpath)が在れば、そこからの
    抜き出しに替える。"""
    last = _load_last(lpath) if lpath else None
    if last is not None:
        part = "" if last.text == text else doc_excerpt(full, text, last.text, fixer)
    body = None if part == "" else text if part is None else part
    premise = skill_premise(full)
    key = _cache_key(doc_prompt(body, bool(part), premise)) if body is not None else ""
    return BranchDoc(rel, text, body, bool(part), key, old, premise, last, lpath)


class _BranchResult:
    """ブランチの文書を読んだ結果のまとめ。"""

    def __init__(self) -> None:
        self.notes: list[str] = []      # 指摘のセクション
        self.stuck: list[str] = []      # 止める詰まりの行
        self.guess = 0                  # 推測で埋めた箇所の数
        self.carried = 0                # メインブランチの版にも在ったので止めない詰まりの数
        self.down: list[str] = []       # 読めなかった文書の訳
        self.failed: set[RelPath] = set()   # 読めなかった文書の rel
        self.fresh = 0                  # 覚えた判定を使わずに読んだ数

    def add_down(self, rel: RelPath, exc: Exception) -> None:
        """文書 rel を読めなかった。"""
        log_line(DOC_LOG, "reader-down\t%s\tbranch\t%s" % (str(exc)[:150].replace("\n", " "), rel))
        self.down.append("%s: %s" % (rel, _down_reason(exc)))
        self.failed.add(rel)

    def add(self, doc: BranchDoc, verdict: Verdict) -> None:
        """文書 doc の判定。"""
        found = verdict.found
        log_line(DOC_LOG, "%s\tbranch%s\t%s" % ("finding" if found.stuck or found.guess else "clean",
                                                  "(覚えた判定)" if verdict.cached else "", doc.rel))
        carried = [finding_line("stuck", item) for k, item in enumerate(found.stuck) if k in verdict.old]
        found = found.with_stuck(_kept(verdict))
        note = doc_feedback(doc.rel, found, doc.focus, carried)
        if note:
            self.notes.append(note)
        self.stuck += ["%s — %s" % (doc.rel, line) for line in finding_lines(found, "stuck")]
        self.fresh += not verdict.cached
        self.guess += len(found.guess)
        self.carried += len(carried)


def _kept(verdict: Verdict) -> list[Finding]:
    """判定の詰まりのうち、止める物(メインブランチの版に無かった物)。"""
    return [item for k, item in enumerate(verdict.found.stuck) if k not in verdict.old]


def _branch_read(picked: Sequence[BranchDoc]) -> _BranchResult:
    """picked を DOC_WORKERS 本ずつ並べて判定させ、_BranchResult にまとめる。判定は _branch_verdict(覚えた判定が在れば読み直さない)。"""
    result = _BranchResult()
    with concurrent.futures.ThreadPoolExecutor(max_workers=DOC_WORKERS) as pool:
        futures = [pool.submit(_branch_verdict, doc) for doc in picked]
    for doc, fut in zip(picked, futures):
        try:
            verdict = fut.result()
        except Exception as exc:
            result.add_down(doc.rel, exc)
            continue
        if doc.lpath and verdict.asked:
            kept = _kept(verdict)
            _save_last(doc.lpath, Last(doc.text, doc.premise, verdict.found.with_stuck(kept),
                                       tuple(item for item in verdict.quoted if item in kept)))
        result.add(doc, verdict)
    return result


def _branch_report(total: int, result: _BranchResult, unread: Sequence[str], back: int, findings: str | None) -> None:
    """--land が部署の窓に返す末尾の行を出す(止める詰まり・読めなかった文書・注記・まとめの 1 行)。back は前の版へ戻しただけなので読まなかった
    文書の数、findings は指摘の全文の場所か None。"""
    for line in result.stuck:
        print(line)
    if result.down:
        print("読めなかった文書(読み手を起動できない。手で読ませるなら %s <パス>): %s"
              % (read_cmd(), "・".join(result.down)))
    for note in sorted(READER_NOTICES):
        print(note)
    if unread:
        print("開けなかった文書(UTF-8 の文書として開けない。文書でなければ拡張子を変える): %s" % "・".join(unread))
    print("coldread branch-check: ブランチの文書 %d 本を読んだ(新しく読んだ %d 本)%s。詰まり %d 件%s・推測で埋めた箇所 %d 件%s。%s"
          % (total, result.fresh, "(ほかに、メインブランチに前に在った版と同じ %d 本は読まない)" % back if back else "", len(result.stuck),
             "(ほかにメインブランチの版にも在った詰まり %d 件は止めない)" % result.carried if result.carried else "",
             result.guess, "・読めなかった %d 本" % (len(result.down) + len(unread)) if result.down or unread else "",
             ("全文: " + findings) if findings else "指摘なし"))
