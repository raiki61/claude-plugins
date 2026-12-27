"""coldread-gate.py の部品: main に入れる前のゲート(branch-check)。ブランチが書いた文書を読み、詰まりが在れば止める。"""
import concurrent.futures
import hashlib
import importlib.util
import os
import typing

from coldread_lib import git_bytes, git_text
from coldread_common import READER_NOTICES
from coldread_log import log_line
from coldread_verdict import finding_line, finding_lines
from coldread_reader import READER_SOURCE, reader_source
from coldread_doc_state import _remember, _write_findings, DOC_EXTS, DOC_LOG, DOC_WORKERS
from coldread_doc_base import _cat_blobs
from coldread_doc_excerpt import doc_excerpt
from coldread_doc_pick import _generated, DOC_MIN_LEN, DOC_SKIP_MARKS
from coldread_doc_read import _down_reason, doc_feedback, doc_prompt, read_cmd, skill_premise
from coldread_branchmarks import _branch_verdict, _cache_key, _last_path, _load_last, _save_last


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


def _branch_docs(root, base):
    """(分かれ目の commit, [(作業ツリーのルートからのパス, 実パス)])。ブランチが足した・変えた文書だけ。分かれ目が取れなければ None。"""
    mb = git_bytes(["merge-base", "HEAD", base], root)
    if not mb:
        return None
    mb = mb.decode("ascii", "replace").strip()
    return mb, [(r, os.path.join(root, r)) for r in _diff_docs(root, mb, "AM") if os.path.isfile(os.path.join(root, r))]


def _diff_docs(root, mb, kinds):
    """分かれ目 mb から HEAD までに、kinds(git diff の --diff-filter の字)の変わり方をした文書の、作業ツリーのルートからのパス。"""
    out = git_text(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=" + kinds, mb, "HEAD", "--"], root) or ""
    return [r for r in out.split("\0") if r.lower().endswith(DOC_EXTS)]


# ブランチが足した文書のうち、ブランチが消した・変えた文書の分かれ目の版に在った行は、移しただけの行として読み直さない(git の copy の
# 検出を行の単位でする形)。スキルの書き方の標準(docs/standards/skill-authoring.md)で SKILL.md のセクションを字を変えずに
# references/ へ移すと、前からメインブランチに在った文が新しい文書として丸ごと読まれ、元の本文の前のセクションで説明していた語が 1 本だけでは
# 取れないという詰まりが、読むたびに別の文書へ移りながら出続けた(2026-10-18、works-dispatch の dispatch の分けで
# references/ の 12 本に約 70 件。convergence-loops・graphloops の 6 本は .gitattributes の -coldread で逃がしていた)。
# 行は前後の空白と見出しの # を除いて比べる(移すとセクションの深さが変わる)。新しく書いた行(題・書き換えた指し先)を含むセクションは読む
def _line_key(line):
    return line.strip().lstrip("#").strip()


def _moved_lines(root, mb):
    """ブランチが消した・変えた文書の、分かれ目の版の行(_line_key で比べる形)の集まり。"""
    rels = _diff_docs(root, mb, "DM")
    keys = set()
    for blob in _cat_blobs(root, ["%s:%s" % (mb, r) for r in rels]) if rels else ():
        keys.update(_line_key(line) for line in (blob or "").replace("\r\n", "\n").split("\n"))
    keys.discard("")
    return keys


def _moved_base(text, moved):
    """足した文書の前の版の代わり: 空行と、移した元に在った行だけを残した本文。移した行が 1 つも無ければ None(全体を読む)。"""
    lines = text.split("\n")
    kept = [line for line in lines if not _line_key(line) or _line_key(line) in moved]
    return "\n".join(kept) if any(_line_key(line) for line in kept) else None


# --land(works-dispatch)が check を回すときに渡す環境変数(works-dispatch/docs/specs/2026-10-26-land-batch-design.md の 5.3)。在れば推し量り
# (_guess_where)より先に使う。束(複数のブランチを重ねて 1 回のゲートで入れる)では、HEAD から辿れるブランチの頭が乗った部署の変更を
# 含まないので、推し量りでは乗った部署の文書をメインブランチと同じ字で読んで通してしまう
LAND_TIP = "WORKS_LAND_TIP"         # 文書を読む commit(部署のブランチの先頭)。HEAD の祖先でなければ 2 で止める
LAND_KEY = "WORKS_LAND_KEY"         # 前の回の控えの鍵だけに使う字(束なら「束ね役のブランチ batch」で、実在のブランチの鍵とぶつからない)
LAND_BRANCH = "WORKS_LAND_BRANCH"   # 読み手の呼び出しの記録の帰属を引く、実在のブランチ


class WhereError(Exception):
    """--land が渡した文書を読む commit を使えない(作業ツリーに黙って戻さず、branch-check を 2 で止める)。"""


def _branch_where(root, mb, env=None):
    """(前の回の控えを分ける鍵, 文書を読む commit, 帰属を引くブランチ)。鍵は共通の .git の場所と、ブランチ(か --land が渡した鍵)の
    名前で、取れなければ None(前の回を使わず、分かれ目から読む)。文書を読む commit が None なら作業ツリーから読む。--land の環境変数
    (LAND_TIP・LAND_KEY・LAND_BRANCH)が 1 つでも在れば、それだけを使う。読む commit が HEAD の祖先でなければ WhereError。"""
    env = os.environ if env is None else env
    common = git_text(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    if not common:
        return None, None, None
    common = common.strip()
    if not any(env.get(k) for k in (LAND_TIP, LAND_KEY, LAND_BRANCH)):
        name, tip = _guess_where(root, mb)
        return ("%s\0%s" % (common, name) if name else None), tip, name
    tip = env.get(LAND_TIP) or None
    if tip:
        got = git_bytes(["rev-parse", "--verify", "-q", tip + "^{commit}"], root)
        sha = got.decode("ascii", "replace").strip() if got else None
        if not sha or git_bytes(["merge-base", "--is-ancestor", sha, "HEAD"], root) is None:
            raise WhereError("$%s の %s が HEAD の祖先でない(--land が渡した文書を読む commit を使えない)" % (LAND_TIP, tip))
        head = git_bytes(["rev-parse", "HEAD"], root)
        tip = None if head and head.decode("ascii", "replace").strip() == sha else sha   # HEAD なら作業ツリーから(今までと同じ)
    key = env.get(LAND_KEY) or None
    return ("%s\0%s" % (common, key) if key else None), tip, env.get(LAND_BRANCH) or None


def _guess_where(root, mb):
    """環境変数の無いときの推し量り: (ブランチの名前, 文書を読む commit)。今のブランチの名前か、ブランチに居ない HEAD なら、HEAD から
    辿れて分かれ目(mb)から辿れないブランチが 1 本だけで、その頭が HEAD と同じときのそのブランチ。文書を読む commit はいつも None(作業
    ツリーから読む)。ほかの形(束で重ねた先頭など)は (None, None) で、前の回を使わず作業ツリーから読む。頭と HEAD が違う形を受けると、
    束で乗った部署の文書を、そのブランチの頭と同じ字として読まずに通す。--land は版を上げる commit を足さなくなった(claude-plugins の
    docs/adr/0078-plugin-version-is-commit-sha.md)ので、頭の 1 commit 先を頭として読む形は消した。"""
    name = git_text(["symbolic-ref", "-q", "--short", "HEAD"], root)
    if name is not None:
        names = name.split()
        return (names[0], None) if len(names) == 1 else (None, None)
    name = git_text(["for-each-ref", "--format=%(refname:short)", "--merged", "HEAD", "--no-merged", mb, "refs/heads/"], root)
    names = name.split() if name else []
    if len(names) != 1:
        return None, None
    heads = git_bytes(["rev-parse", "HEAD", names[0]], root)
    heads = heads.decode("ascii", "replace").split() if heads else []
    return (names[0], None) if len(heads) == 2 and heads[0] == heads[1] else (None, None)


def _tip_text(root, tip, rel):
    """ブランチの頭(tip)の文書(rel)の字。tip に無い・UTF-8 でなければ None(作業ツリーから読む)。"""
    got = git_bytes(["show", "%s:%s" % (tip, rel)], root)
    try:
        return got.decode("utf-8").replace("\r\n", "\n") if got is not None else None
    except UnicodeDecodeError:
        return None   # 作業ツリーから読み、読めなければ開けなかった文書に数える


# 語の置き換えだけの行は読み直さない(--fixer <Python のファイル>)。リポジトリの文を IT の定着語にそろえる置き換え(持ち主 2026-10-18)は
# 文書のほぼ全部のセクションに散るので、書き換えたセクションの抜き出しが 8 割(DOC_WHOLE_RATIO)を超えて文書を丸ごと読ませ、元からある
# 書き方の詰まりで --land が止まった(2026-10-19、graphloops・convergence-loops の 108 本のうち 80 本に詰まり 394 件。置き換えた語に
# 当たる詰まりは無かった)。そのファイルの fix_text(本文) を前の版に当て、置き換えが変えた語の所だけが違う今の行は書き換えに数えない
# (片仮名・英数字の別の語を手で選んだ所も含む。_same_words)。語の所の外も変えた行は今までどおり読む。語の選び方の取り違えは、初見の読み手でなく
# 置き換えた側が照合する(置き換えた語の意味が合うかは、語の前後だけを読む初見の読み手より、元の語と並べて見る側が分かる)
def _load_fixer(path):
    """path の Python のファイルの fix_text を、例外を出さない置き換え(出せば本文をそのまま返す)にして返す。読めなければ例外。"""
    spec = importlib.util.spec_from_file_location("coldread_fixer", os.path.abspath(path))
    if spec is None or spec.loader is None:
        raise ImportError("Python のファイルとして読めない")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fix_text = getattr(mod, "fix_text", None)
    if not callable(fix_text):
        raise ImportError("fix_text(本文) が無い")

    def fixer(text):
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


class _Unusable(Exception):
    """渡された引数か、走らせた場所では、ブランチの文書を読めない(branch-check を 2 で止める)。"""


def branch_check(argv):
    """--land のゲート: ブランチが書いた文書を読み、詰まりが在れば 1、読めない文書が在れば 1、無ければ 0。"""
    try:
        root, base, fixer = _branch_args(argv)
        got = _branch_docs(root, base)
        if got is None:
            raise _Unusable("%s との分かれ目が取れない(--base <メインブランチの ref> で渡す)" % base)
        mb, docs = got
        where, tip, branch = _branch_where(root, mb)
    except (_Unusable, WhereError) as exc:
        print("coldread branch-check: %s" % exc)
        return 2
    READER_SOURCE.update(reader_source(cwd=root, branch=branch))
    picked, unread = _branch_picked(root, mb, docs, where, tip, fixer)
    result = _branch_read(picked)
    # ターンの終わりの読みと重ねない。覚えるのは読み終えた文書だけ(読み手が落ちた文書を覚えると、ターンの終わりの読みも
    # 読んだ物として飛ばし、どこでも読まれない。_read_claimed が読めなかった物を _forget するのと同じ)
    _remember([hashlib.sha256(doc.text.encode("utf-8")).hexdigest() for doc in picked if doc.rel not in result.failed])
    head = "coldread が、メインブランチに入れる前にブランチの文書を読んだ指摘(分かれ目 %s)。" % mb[:8]
    findings = _write_findings("branch", "\n\n".join((head, *result.notes))) if result.notes else None
    _branch_report(len(picked), result, unread, findings)
    return 1 if result.stuck or result.down or unread else 0


def _branch_args(argv):
    """branch-check の引数と走らせた場所から (作業ツリーのルート, メインブランチの ref, 語の置き換えか None)。"""
    fixer = _fixer_arg(argv)
    top = git_text(["rev-parse", "--show-toplevel"], os.getcwd())
    if not top:
        raise _Unusable("git の作業ツリーの中で走らせる")
    root = top.strip()
    base = _flag_arg(argv, "--base")
    if not base:
        head = git_text(["rev-parse", "--abbrev-ref", "origin/HEAD"], root)
        base = head.strip() if head else "origin/main"
    return root, base, fixer


def _flag_arg(argv, flag):
    """argv の旗 flag の次の語。旗が無いか、次の語が無ければ None。"""
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


def _fixer_arg(argv):
    """--fixer が在れば、そのファイルの語の置き換え(_load_fixer)。無ければ None。"""
    if "--fixer" not in argv:
        return None
    path = _flag_arg(argv, "--fixer") or ""
    try:
        return _load_fixer(path)
    except Exception as exc:
        raise _Unusable("--fixer の %s から fix_text を読めない(%s)" % (path or "(パスが無い)", str(exc)[:150]))


class _BranchDoc(typing.NamedTuple):
    """ブランチの文書のうち、読むと決めた 1 本。"""
    rel: str       # ルートからのパス
    text: str      # 今の版の字
    body: object   # 読み手に読ませる本文(前の回から字が変わらなければ None)
    focus: bool    # body が、書き換えた所の抜き出しか
    key: object    # 判定を覚える鍵(body が None なら None)
    old: object    # 分かれ目の版の字(ブランチが足した文書は None)
    premise: str   # スキルのフォルダの補足(skill_premise)
    last: object   # 前の回の控え(_load_last。無ければ None)
    lpath: object  # 前の回の控えの場所(覚えないブランチは None)


def _branch_text(root, tip, rel, full):
    """文書の今の版の字。--land が文書を読む commit(WORKS_LAND_TIP)を HEAD と別に渡したとき(tip)は、その commit の字を読んで控える。"""
    text = _tip_text(root, tip, rel) if tip else None
    if text is None:
        with open(full, encoding="utf-8") as f:
            text = f.read()
    return text


def _branch_picked(root, mb, docs, where, tip, fixer):
    """ブランチの文書 docs のうち読む物(_BranchDoc)の並びと、開けなかった文書の訳の並び。生成物の印・短い・読まない印・分かれ目から
    書き換えの無い物と、前の回から変わらない物は外す。"""
    generated = _generated([full for _, full in docs]) if docs else set()
    moved = _moved_lines(root, mb) if docs else set()
    picked, unread = [], []
    for rel, full in docs:
        try:
            text = _branch_text(root, tip, rel, full)
        except FileNotFoundError:  # noqa: S112
            continue   # ブランチが書いた後に作業ツリーで消した文書(main へは入らない)
        except (OSError, UnicodeDecodeError) as exc:
            unread.append("%s: %s" % (rel, str(exc)[:80]))   # 数えずに飛ばすと、読めない文書が読んだ文書の数から黙って消える
            continue
        if full in generated or len(text) < DOC_MIN_LEN or any(m in text.split("\n", 1)[0] for m in DOC_SKIP_MARKS):
            continue
        old = git_text(["show", "%s:%s" % (mb, rel)], root)
        part = doc_excerpt(full, text, old if old is not None else _moved_base(text, moved), fixer)
        if part != "":
            picked.append(_branch_doc(rel, full, text, old, part, _last_path(where, rel), fixer))
    return picked, unread


def _branch_doc(rel, full, text, old, part, lpath, fixer):
    """読むと決めた文書 1 本の _BranchDoc。part は分かれ目の版からの抜き出し(None なら全体)で、前の回の控え(lpath)が在れば、そこからの
    抜き出しに替える。"""
    last = _load_last(lpath) if lpath else None
    if last is not None:
        part = "" if last["text"] == text else doc_excerpt(full, text, last["text"], fixer)
    body = None if part == "" else text if part is None else part
    premise = skill_premise(full)
    key = _cache_key(doc_prompt(body, bool(part), premise)) if body is not None else None
    return _BranchDoc(rel, text, body, bool(part), key, old, premise, last, lpath)


class _BranchResult:
    """ブランチの文書を読んだ結果のまとめ。"""

    def __init__(self):
        self.notes = []      # 指摘のセクション
        self.stuck = []      # 止める詰まりの行
        self.counts = {"stuck": 0, "guess": 0, "carried": 0}
        self.down = []       # 読めなかった文書の訳
        self.failed = set()  # 読めなかった文書の rel
        self.fresh = 0       # 覚えた判定を使わずに読んだ数

    def add_down(self, rel, exc):
        """文書 rel を読めなかった。"""
        log_line(DOC_LOG, "reader-down\t%s\tbranch\t%s" % (str(exc)[:150].replace("\n", " "), rel))
        self.down.append("%s: %s" % (rel, _down_reason(exc)))
        self.failed.add(rel)

    def add(self, doc, found, cached, old):
        """文書 doc の判定 found。old は、分かれ目の版にも在った詰まり(止めない)の番号の集まり。"""
        log_line(DOC_LOG, "%s\tbranch%s\t%s" % ("finding" if found["stuck"] or found["guess"] else "clean",
                                                  "(覚えた判定)" if cached else "", doc.rel))
        carried = [finding_line("stuck", item) for k, item in enumerate(found["stuck"]) if k in old]
        found = dict(found, stuck=_kept(found, old))
        note = doc_feedback(doc.rel, found, doc.focus, carried)
        if note:
            self.notes.append(note)
        self.stuck += ["%s — %s" % (doc.rel, line) for line in finding_lines(found, "stuck")]
        self.fresh += not cached
        self.counts["stuck"] += len(found["stuck"])
        self.counts["guess"] += len(found["guess"])
        self.counts["carried"] += len(carried)


def _kept(found, old):
    """判定 found の詰まりのうち、止める物(番号が old に無い物)。"""
    return [item for k, item in enumerate(found["stuck"]) if k not in old]


def _branch_read(picked):
    """picked を DOC_WORKERS 本ずつ並べて判定させ、_BranchResult にまとめる。判定は _branch_verdict(覚えた判定が在れば読み直さない)。"""
    result = _BranchResult()
    with concurrent.futures.ThreadPoolExecutor(max_workers=DOC_WORKERS) as pool:
        futures = [pool.submit(_branch_verdict, d.key, d.body, d.focus, d.old, d.premise, d.text, d.last) for d in picked]
    for doc, fut in zip(picked, futures):
        try:
            found, cached, old, asked, quoted = fut.result()
        except Exception as exc:
            result.add_down(doc.rel, exc)
            continue
        if doc.lpath and asked:
            kept = _kept(found, old)
            _save_last(doc.lpath, doc.text, doc.premise, dict(found, stuck=kept), [item for item in quoted if item in kept])
        result.add(doc, found, cached, old)
    return result


def _branch_report(total, result, unread, findings):
    """--land が部署の窓に返す末尾の行を出す(止める詰まり・読めなかった文書・注記・まとめの 1 行)。findings は指摘の全文の場所か None。"""
    counts = result.counts
    for line in result.stuck:
        print(line)
    if result.down:
        print("読めなかった文書(読み手を起動できない。手で読ませるなら %s <パス>): %s"
              % (read_cmd(), "・".join(result.down)))
    for note in sorted(READER_NOTICES):
        print(note)
    if unread:
        print("開けなかった文書(UTF-8 の文書として開けない。文書でなければ拡張子を変える): %s" % "・".join(unread))
    print("coldread branch-check: ブランチの文書 %d 本を読んだ(新しく読んだ %d 本)。詰まり %d 件%s・推測で埋めた箇所 %d 件%s。%s"
          % (total, result.fresh, counts["stuck"],
             "(ほかにメインブランチの版にも在った詰まり %d 件は止めない)" % counts["carried"] if counts["carried"] else "",
             counts["guess"], "・読めなかった %d 本" % len(result.down + unread) if result.down or unread else "",
             ("全文: " + findings) if findings else "指摘なし"))
