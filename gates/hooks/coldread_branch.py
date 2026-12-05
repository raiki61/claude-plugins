"""coldread-gate.py の部品: main に入れる前のゲート(branch-check)。ブランチが書いた文書を読み、詰まりが在れば止める。"""
import concurrent.futures
import hashlib
import importlib.util
import json
import os

from coldread_common import _git, _lost, READER_NOTICES
from coldread_log import _drop_oldest, _replace_text, log_line
from coldread_verdict import COLD_KINDS, COLD_PROMPT, finding_line, finding_lines, ReaderShape
from coldread_reader import READER_SOURCE, reader_source, run_reader
from coldread_docs import (
    _cat_blobs, _down_reason, _generated, _remember, _write_findings, DOC_DIR, DOC_EFFORT, doc_excerpt, DOC_EXTS,
    doc_feedback, DOC_FOCUS_NOTE, DOC_LOG, DOC_MIN_LEN, DOC_MODEL, doc_prompt, DOC_READ_TIMEOUT, DOC_SKIP_MARKS,
    DOC_WORKERS, read_cmd, read_doc, skill_premise,
)


# ---- メインブランチに入れる前のゲート: ブランチが書いた文書を読む ----
# 部署はターンの中でメインブランチに入れるコマンド(works-dispatch の --land)まで済ませ、上の手元の文書の読みはターンの終わりに裏で
# 走るので、指摘はいつもメインブランチに入った後に届いた(2026-10-17 に 8 件。担当の決まり「初見読みの指摘は入れる前に直す」が
# 守れなかった)。この口は --land のゲート(会社の形の [land] の check)から、入れる候補の commit を置いた一時の作業ツリーで
# 呼ばれ、メインブランチ(既定は origin/HEAD の指すブランチ)とブランチの分かれ目からブランチが足した・変えた文書を、手元の文書と同じ読み手と観点で読む。
# 前から在る文書は分かれ目の版と比べて書き換えたセクションだけを読ませる。詰まりが 1 件でもあれば 1 で終わって止め(分かれ目の版にも
# 同じ理由で在った詰まりは止めない。下の BASE_CHECK_HEAD)、推測で埋めた
# 箇所と疑問だけなら通す(手元の文書のゲートと同じ重さ: 直すのは詰まり、推測は意図と違うときだけ)。読めなかった文書が在っても
# 1 で終わる(読まずに通すと、ゲートが黙って空になる)。指摘の全文は findings/ に書き、--land が部署の窓に返す末尾の行に
# 詰まりと全文の場所を出す。メインブランチが先に進むたびにリベースして打ち直すので、同じ依頼文の判定は branch/ に覚えて読み直さない
DOC_BRANCH = os.path.join(DOC_DIR, "branch")   # 依頼文・モデル・effort のハッシュごとの判定(読み直さない。_cache_key)
DOC_BRANCH_KEEP = 2000   # 覚える判定の数(古いものから消す)


def _branch_docs(root, base):
    """(分かれ目の commit, [(作業ツリーのルートからのパス, 実パス)])。ブランチが足した・変えた文書だけ。分かれ目が取れなければ None。"""
    mb = _git(["merge-base", "HEAD", base], root)
    if not mb:
        return None
    mb = mb.decode("ascii", "replace").strip()
    return mb, [(r, os.path.join(root, r)) for r in _diff_docs(root, mb, "AM") if os.path.isfile(os.path.join(root, r))]


def _diff_docs(root, mb, kinds):
    """分かれ目 mb から HEAD までに、kinds(git diff の --diff-filter の字)の変わり方をした文書の、作業ツリーのルートからのパス。"""
    out = _git(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=" + kinds, mb, "HEAD", "--"], root) or b""
    return [r for r in out.decode("utf-8", "replace").split("\0") if r.lower().endswith(DOC_EXTS)]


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


def _cache_key(prompt):
    """覚えた判定(DOC_BRANCH)の鍵: 依頼文とモデル・effort。モデルか effort を替えたら(COLDREAD_DOC_MODEL・
    COLDREAD_DOC_EFFORT)前のモデルの判定を使わない(前は依頼文だけで、替えても前の判定を使い回していた)。"""
    return hashlib.sha256("\0".join((DOC_MODEL, DOC_EFFORT, prompt)).encode("utf-8")).hexdigest()[:40]


def _branch_cached(key, compute, valid):
    """覚えた結果か、compute() で出して覚えた結果。(結果, 覚えた結果か)。compute の例外はそのまま出す。
    覚えた結果が valid(結果) で真でない(形の違う覚え・前の版の形)ときは捨てて出し直す(形の違う覚えで止まり続けない)。"""
    where = os.path.join(DOC_BRANCH, key + ".json")
    try:
        with open(where, encoding="utf-8") as f:
            got = json.load(f)
        if valid(got):
            return got, True
        _lost("ブランチの読みの覚えの形が違う(出し直す)", where)
    except FileNotFoundError:
        pass   # 覚えた結果が無い: 出す(下の compute)
    except (OSError, ValueError) as exc:
        _lost("ブランチの読みの覚えを読めない(出し直す)", exc)
    found = compute()
    try:
        os.makedirs(DOC_BRANCH, exist_ok=True)
        with open(where, "w", encoding="utf-8") as f:
            json.dump(found, f, ensure_ascii=False)
        _drop_oldest(DOC_BRANCH, DOC_BRANCH_KEEP)
    except OSError as exc:
        _lost("ブランチの読みの結果を覚えられない(次も読み直す)", exc)
    return found, False


# ブランチの文書の詰まりのうち、メインブランチの版にも同じ理由で在った物は止めない(一覧には残す)。語の置き換え(持ち主 2026-10-18
# 「節とかITになじみのない言葉を使ってる箇所を置き換えておいて」)は文書の全体に散るので、書き換えたセクションだけを読ませても
# 長く専門語の多い文書はほぼ全体が読まれ、前からの読みにくさが詰まりとして出て、直すたびに別の所で詰まった(2026-10-19、説明書の
# 頼みで 36 → 17 → 23 件と減らず、main に入れられなかった。指摘の詰まりの引用の多くは分かれ目の版にそのまま在った)。
# 分かれ目の版も読ませて指摘を突き合わせる形は採らない: 読み手は回ごとに拾う所が替わる(上の DOC_SECTION_MAX)ので、前からの
# 詰まりでも 2 回の読みの指摘は合わない。出た詰まりを 1 件ずつ、分かれ目の版でも同じ理由で詰まるかを問う。前の版で語を説明して
# いた文をブランチが消したなら、前の版では詰まらないので止める。迷えば新しい詰まり、問えなければ全部を新しい詰まりにする
# (どちらも今までどおり止める)。ブランチが足した文書は全部がブランチの文なので問わない
BASE_CHECK_HEAD = """あなたは文書の 2 つの版を比べる係です。初見の読み手が文書の新しい版を読み、下の「詰まり」を報告しました。
詰まりごとに、前の版を初見で読んでも、同じ箇所で同じ理由で詰まるかを判定してください。
- old: 前の版にも同じ箇所(言い回しが少し違っても中身が同じ文)が在り、前の版のほかの所にも説明が無く、同じ理由で意味が取れない
- new: 前の版にその箇所が無い・前の版では意味が取れる(説明が在る・言い方が違って分かる)・新しい版で書き換えた語や文が詰まりの原因
- 迷ったら new
答えは指定の JSON の形で返し、verdicts に詰まり 1 件ごとに番号(n)と old か new(verdict)を入れる。
"""


def _verdict_schema(words):
    """比べる係・問い直す係の答えの JSON Schema。詰まり 1 件ごとに番号(n)と words のどれか(verdict)。"""
    return {
        "type": "object",
        "properties": {"verdicts": {"type": "array", "items": {
            "type": "object",
            "properties": {"n": {"type": "integer", "minimum": 1}, "verdict": {"type": "string", "enum": list(words)}},
            "required": ["n", "verdict"],
            "additionalProperties": False,
        }}},
        "required": ["verdicts"],
        "additionalProperties": False,
    }


BASE_WORDS = ("old", "new")


def _verdict_marks(reply, words):
    """比べる係・問い直す係の答え(structured_output)を {番号: words のどれか} にする。形が違えば例外(呼び元が止める側に倒す)。"""
    items = reply.get("verdicts")
    if not (isinstance(items, list) and items and all(
            isinstance(v, dict) and type(v.get("n")) is int and v.get("verdict") in words for v in items)):
        raise ReaderShape("番号と %s の verdicts が無い: %r" % ("・".join(words), str(reply)[:150]))
    if len({v["n"] for v in items}) != len(items):   # 同じ番号の答えが 2 つあれば、どちらが答えか決まらない
        raise ReaderShape("verdicts の番号が重なる: %r" % str(reply)[:150])
    return {v["n"]: v["verdict"] for v in items}


def _asked_marks(prompt, words):
    """prompt を係に問い、{"番号": 答え} を覚えた物か出して覚えた物で返す(番号は覚えの JSON の鍵なので文字列)。"""
    key = _cache_key(prompt)
    marks, _ = _branch_cached(key, lambda: {str(n): v for n, v in _verdict_marks(
        run_reader(prompt, _verdict_schema(words), model=DOC_MODEL, effort=DOC_EFFORT, timeout=DOC_READ_TIMEOUT), words).items()},
        lambda d: isinstance(d, dict) and all(v in words for v in d.values()))
    return marks


def _carried_from_base(stuck, body, base):
    """(詰まり(stuck)のうち、メインブランチの版(base)にも同じ理由で在った物の番号(0 から), 問えたか)。問えなければ空(全部を新しい詰まりにする)と False。"""
    prompt = (BASE_CHECK_HEAD + "\n--- 詰まり ---\n" + "".join("%d. %s\n" % (k, finding_line("stuck", item))
                                                               for k, item in enumerate(stuck, 1))
              + "\n--- 新しい版(読み手が読んだ本文) ---\n" + body + "\n--- 前の版 ---\n" + base)
    try:
        marks = _asked_marks(prompt, BASE_WORDS)
    except Exception as exc:
        log_line(DOC_LOG, "base-check-down\t%s" % str(exc)[:150].replace("\n", " "))
        return set(), False
    return {k for k in range(len(stuck)) if marks.get(str(k + 1)) == "old"}, True


# 同じブランチで打ち直したときは、前の回に読んだ版から変えたセクションだけを新しく読む(GitHub の「前のレビューからの変更」・
# CodeRabbit の incremental review と同じ形)。前の回の版と比べずにメインブランチとの分かれ目から読み直していた頃は、1 行の直しで
# 同じ抜き出しの直していない段落まで読み手が読み直し、読み手は回ごとに拾う所が替わるので、詰まりが直した所と別の段落から出続けた
# (2026-10-19、works のスキルの分けで --land を 4 回打ち、詰まり 10 → 2 → 約 10 → 7 件)。前の回の詰まり(止めた物)は、字か前提が
# 変わったときだけ、今の版でもまだ詰まるかを 1 件ずつ問い(RECHECK_HEAD)、まだ詰まる物は止める。別のセクションや SKILL.md に語の
# 説明を足した直しも見えるよう、問う係には今の版の全体と前提を渡す。問えなければ前の回の詰まりは全部まだ詰まる物にする。
# 字も前提も同じなら問い直さない(問うたびに読み手の揺れで、直していない詰まりが通りうる)。前の回の版は、ブランチと文書ごとに読み終えた
# 版を覚える。読めなかった回と、問い直しかメインブランチの版との比べを問えなかった回は覚えず、次の回にその前の版から読み直して問い直す
# (覚えた判定で読み直しは只)。読み手への依頼文かモデルが替われば(gates を上げたときなど)前の回を使わない
DOC_BRANCH_LAST = os.path.join(DOC_DIR, "branch-last")
RECHECK_HEAD = """あなたは文書の直しを確かめる係です。前の回に初見の読み手がこの文書を読んで下の「詰まり」を報告し、書き手はその後に文書を直しました。
詰まりごとに、今の版を初見で読んでも、同じ箇所で同じ理由でまだ詰まるかを判定してください。
- still: 今の版にも同じ箇所(言い回しが少し違っても中身が同じ文)が在り、今の版のほかの所にも説明が無く、同じ理由で意味が取れない
- fixed: その箇所が消えた・書き換えられて意味が取れる・語の説明や指す先が今の版のどこかに足された
- 迷ったら still
答えは指定の JSON の形で返し、verdicts に詰まり 1 件ごとに番号(n)と still か fixed(verdict)を入れる。
"""
RECHECK_WORDS = ("still", "fixed")
QUOTE_MIN = 4   # 引いた文として数える字数の下限(短い語は本文のほかの所にも在り、消えたかの見分けにならない)


def _quoted(item, text):
    """詰まり(item)の quotes(読み手が本文から写した文)が、その詰まりを出した版(text)に字のとおり全部在るか(読み手が言い換えて
    写した物・短すぎる物・quotes の無い前の版の覚えは False で、問い直しに回る)。"""
    quotes = item.get("quotes") or []
    return bool(quotes) and all(len(q) >= QUOTE_MIN and q in text for q in quotes)


def _said(item):
    """詰まりが言った事(同じ詰まりかの見分け)。写した文(quotes)は回ごとに写し方が揺れるので見分けに入れない。"""
    return item["text"], item.get("cause"), item.get("carried", False)


def _rewritten(item, now):
    """字のとおり引いた詰まり(item)の引いた所が、今の版(now)から全部消えたか。消えたなら、その所のセクションは書き換わって今回
    新しく読んだので、問い直さない(2026-10-19、引いた文を書き換えた詰まりに、問う係が「まだ詰まる」と答えた)。一部が残る物は問い直す"""
    return not any(q in now for q in item.get("quotes") or [])


def _still_stuck(stuck, text, premise=""):
    """前の回の詰まり(stuck)のうち、今の版(text)でもまだ詰まる物と、問えたか。問えなければ全部と False。"""
    prompt = (RECHECK_HEAD + "\n--- 詰まり ---\n" + "".join("%d. %s\n" % (k, finding_line("stuck", item))
                                                           for k, item in enumerate(stuck, 1))
              + premise + "\n--- 今の版 ---\n" + text)
    try:
        marks = _asked_marks(prompt, RECHECK_WORDS)
    except Exception as exc:
        log_line(DOC_LOG, "recheck-down\t%s" % str(exc)[:150].replace("\n", " "))
        return list(stuck), False
    return [item for k, item in enumerate(stuck) if marks.get(str(k + 1)) != "fixed"], True


# --land(works-dispatch)が check を回すときに渡す環境変数(works-dispatch/docs/specs/2026-10-26-land-batch-design.md の 5.3)。在れば推し量り
# (_guess_where)より先に使う。束(複数のブランチを重ねて 1 回のゲートで入れる)では、HEAD から辿れるブランチの頭が乗った部署の変更を
# 含まないので、推し量りでは乗った部署の文書をメインブランチと同じ字で読んで通してしまう
LAND_TIP = "WORKS_LAND_TIP"         # 文書を読む commit(版上げの前の先頭)。HEAD の祖先でなければ 2 で止める
LAND_KEY = "WORKS_LAND_KEY"         # 前の回の控えの鍵だけに使う字(束なら「束ね役のブランチ batch」で、実在のブランチの鍵とぶつからない)
LAND_BRANCH = "WORKS_LAND_BRANCH"   # 読み手の呼び出しの記録の帰属を引く、実在のブランチ


class WhereError(Exception):
    """--land が渡した文書を読む commit を使えない(作業ツリーに黙って戻さず、branch-check を 2 で止める)。"""


MARKETPLACE = ".claude-plugin/marketplace.json"


def _bump_file(rel):
    """版上げの commit(works-dispatch の bump.make)が書き換えるファイルか: 目録 .claude-plugin/marketplace.json と、各プラグインの
    <フォルダ>/.claude-plugin/plugin.json と <フォルダ>/CHANGELOG.md。"""
    return rel == MARKETPLACE or rel.endswith("/.claude-plugin/plugin.json") or rel.endswith("/CHANGELOG.md")


def _branch_where(root, mb, env=None):
    """(前の回の控えを分ける鍵, 文書を読む commit, 帰属を引くブランチ)。鍵は共通の .git の場所と、ブランチ(か --land が渡した鍵)の
    名前で、取れなければ None(前の回を使わず、分かれ目から読む)。文書を読む commit が None なら作業ツリーから読む。--land の環境変数
    (LAND_TIP・LAND_KEY・LAND_BRANCH)が 1 つでも在れば、それだけを使う。読む commit が HEAD の祖先でなければ WhereError。"""
    env = os.environ if env is None else env
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], root)
    if not common:
        return None, None, None
    common = common.decode("utf-8", "replace").strip()
    if not any(env.get(k) for k in (LAND_TIP, LAND_KEY, LAND_BRANCH)):
        name, tip = _guess_where(root, mb)
        return ("%s\0%s" % (common, name) if name else None), tip, name
    tip = env.get(LAND_TIP) or None
    if tip:
        got = _git(["rev-parse", "--verify", "-q", tip + "^{commit}"], root)
        sha = got.decode("ascii", "replace").strip() if got else None
        if not sha or _git(["merge-base", "--is-ancestor", sha, "HEAD"], root) is None:
            raise WhereError("$%s の %s が HEAD の祖先でない(--land が渡した文書を読む commit を使えない)" % (LAND_TIP, tip))
        head = _git(["rev-parse", "HEAD"], root)
        tip = None if head and head.decode("ascii", "replace").strip() == sha else sha   # HEAD なら作業ツリーから(今までと同じ)
    key = env.get(LAND_KEY) or None
    return ("%s\0%s" % (common, key) if key else None), tip, env.get(LAND_BRANCH) or None


def _guess_where(root, mb):
    """環境変数の無いときの推し量り: (ブランチの名前, 文書を読む commit)。今のブランチの名前か、ブランチに居ない HEAD(--land は版を
    上げた一時の作業場で回す)なら HEAD から辿れて分かれ目(mb)から辿れないブランチが 1 本だけのときのそのブランチ。取れなければ
    (None, None)。ブランチに居ない HEAD は、そのブランチの頭と同じか、頭のちょうど 1 commit 先でその commit が目録を変え、版上げの変える
    ファイル(_bump_file)だけを変えたときに限り、後者なら頭の名前を読む commit にする(版上げの commit が書き換える CHANGELOG.md を読まないため。
    タスク 9d73b4)。ほかの形(束で重ねた先頭など)は (None, None) で、作業ツリーから読む。commit の数だけで見ると、版上げの付かない束で
    乗った部署が 1 commit だけのとき、その commit を版上げと取り違えて乗った部署の文書を読まずに通す。"""
    name = _git(["symbolic-ref", "-q", "--short", "HEAD"], root)
    if name is not None:
        names = name.decode("utf-8", "replace").split()
        return (names[0], None) if len(names) == 1 else (None, None)
    name = _git(["for-each-ref", "--format=%(refname:short)", "--merged", "HEAD", "--no-merged", mb, "refs/heads/"], root)
    names = name.decode("utf-8", "replace").split() if name else []
    if len(names) != 1:
        return None, None
    heads = _git(["rev-parse", "HEAD", names[0]], root)
    heads = heads.decode("ascii", "replace").split() if heads else []
    if len(heads) != 2:
        return None, None
    if heads[0] == heads[1]:
        return names[0], None
    parent = _git(["rev-parse", "-q", "--verify", "HEAD^"], root)
    if not parent or parent.decode("ascii", "replace").strip() != heads[1]:
        return None, None
    changed = _git(["diff", "--name-only", "-z", "--no-renames", "HEAD^", "HEAD", "--"], root)
    rels = [r for r in (changed or b"").decode("utf-8", "replace").split("\0") if r]
    return (names[0], names[0]) if changed is not None and MARKETPLACE in rels and all(_bump_file(r) for r in rels) \
        else (None, None)


def _tip_text(root, tip, rel):
    """ブランチの頭(tip)の文書(rel)の字。tip に無い・UTF-8 でなければ None(作業ツリーから読む)。"""
    got = _git(["show", "%s:%s" % (tip, rel)], root)
    try:
        return got.decode("utf-8").replace("\r\n", "\n") if got is not None else None
    except UnicodeDecodeError:
        return None   # 作業ツリーから読み、読めなければ開けなかった文書に数える


def _last_path(where, rel):
    """ブランチ(where)の文書(rel)の、前の回に読み終えた版の控えの置き場。where が None なら None。"""
    if where is None:
        return None
    return os.path.join(DOC_BRANCH_LAST, hashlib.sha256(("%s\0%s" % (where, rel)).encode("utf-8")).hexdigest()[:40] + ".json")


def _last_sig():
    """控えを使ってよいかの印: 読み手と問い直しの依頼文・モデル・effort。"""
    return hashlib.sha256("\0".join((COLD_PROMPT, DOC_FOCUS_NOTE, RECHECK_HEAD, DOC_MODEL, DOC_EFFORT)).encode("utf-8")).hexdigest()[:40]


def _load_last(path):
    """前の回の控え {"text": 読んだ版, "premise": 前提, "found": 判定(止めた詰まりだけ), "quoted": 出した版の字のとおりに引いた詰まり}。
    無い・読めない・形が違う・印(_last_sig)が違えば None。"""
    try:
        with open(path, encoding="utf-8") as f:
            last = json.load(f)
        ok = (last.get("sig") == _last_sig() and isinstance(last.get("text"), str) and isinstance(last.get("premise"), str)
              and isinstance(last.get("found"), dict) and isinstance(last.get("quoted"), list)
              and all(isinstance(last["found"].get(k), list) for k in COLD_KINDS))
        if not ok:
            _lost("前の回の控えの形か印が違う(分かれ目から読む)", path)
        return last if ok else None
    except FileNotFoundError:
        return None   # 前の回が無い: 分かれ目から読む
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        _lost("前の回の控えを読めない(分かれ目から読む)", exc)
        return None


def _save_last(path, text, premise, found, quoted):
    try:
        os.makedirs(DOC_BRANCH_LAST, exist_ok=True)
        _replace_text(path, json.dumps({"sig": _last_sig(), "text": text, "premise": premise, "found": found, "quoted": quoted},
                                       ensure_ascii=False), "%s.%d.tmp" % (path, os.getpid()))
        _drop_oldest(DOC_BRANCH_LAST, DOC_BRANCH_KEEP)
    except OSError as exc:
        _lost("前の回の控えを書けない(次の回は分かれ目から読む)", exc)


def _branch_verdict(key, body, focus, base, premise="", text=None, last=None):
    """(判定, 覚えた判定か, メインブランチの版にも在った詰まりの番号, 問い直しと比べを問えたか, 字のとおりに引いた詰まり)。判定は覚えた物か、読んで覚えた物
    (sort_findings の形)。読めなければ例外。base はメインブランチの版(ブランチが足した文書は None で、問わない)。
    premise はスキルのフォルダの補足(skill_premise)。last は同じブランチの前の回の控え(_load_last)で、その詰まりのうち今の版(text)でも
    まだ詰まる物を判定の詰まりの後ろに足す。body が None(前の回から字が変わらない)なら読まない。メインブランチの版と比べるのは
    今回読んで出た詰まりだけ(前の回の詰まりは比べて止めた物)"""
    if body is None:
        found, cached = dict(last["found"], stuck=[]), True
    else:
        found, cached = _branch_cached(key, lambda: read_doc(body, focus, premise=premise),
                                       lambda d: isinstance(d, dict) and all(isinstance(d.get(k), list) for k in COLD_KINDS))
    old, asked = _carried_from_base(found["stuck"], body, base) if found["stuck"] and base is not None else (set(), True)
    quoted = [item for item in found["stuck"] if _quoted(item, text)]
    seen = {_said(item) for item in found["stuck"]}
    prev = [item for item in (last["found"]["stuck"] if last else []) if _said(item) not in seen   # 読み直した所で同じ字で出た物は 1 件に
            and not (item in last["quoted"] and _rewritten(item, text))]
    if prev and (body is not None or premise != last["premise"]):
        prev, rechecked = _still_stuck(prev, text, premise)
        asked = asked and rechecked
    return dict(found, stuck=found["stuck"] + prev), cached, old, asked, quoted + [item for item in prev if item in last["quoted"]]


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


def branch_check(argv):
    """--land のゲート: ブランチが書いた文書を読み、詰まりが在れば 1、読めない文書が在れば 1、無ければ 0。"""
    base = argv[argv.index("--base") + 1] if "--base" in argv[:-1] else None
    fixer = None
    if "--fixer" in argv:
        where = argv[argv.index("--fixer") + 1] if "--fixer" in argv[:-1] else ""
        try:
            fixer = _load_fixer(where)
        except Exception as exc:
            print("coldread branch-check: --fixer の %s から fix_text を読めない(%s)" % (where or "(パスが無い)", str(exc)[:150]))
            return 2
    top = _git(["rev-parse", "--show-toplevel"], os.getcwd())
    if not top:
        print("coldread branch-check: git の作業ツリーの中で走らせる")
        return 2
    root = top.decode("utf-8", "replace").strip()
    if not base:
        head = _git(["rev-parse", "--abbrev-ref", "origin/HEAD"], root)
        base = head.decode("utf-8", "replace").strip() if head else "origin/main"
    got = _branch_docs(root, base)
    if got is None:
        print("coldread branch-check: %s との分かれ目が取れない(--base <メインブランチの ref> で渡す)" % base)
        return 2
    mb, docs = got
    try:
        where, tip, branch = _branch_where(root, mb)
    except WhereError as exc:
        print("coldread branch-check: %s" % exc)
        return 2
    READER_SOURCE.update(reader_source(cwd=root, branch=branch))
    generated = _generated([full for _, full in docs]) if docs else set()
    moved = _moved_lines(root, mb) if docs else set()
    picked, unread = [], []
    for rel, full in docs:
        # 版上げの commit を足した一時の作業場では、ブランチの頭の版を読んで控える。版上げした版を控えると、ブランチの作業場で打ち直した
        # 回が版上げで動いた見出しだけを書き換えとして読ませ、読み手が「見出しだけで中身が読めない」と詰まりにした(2026-10-19、タスク 9d73b4。
        # CHANGELOG の [Unreleased] が版の見出しに替わった)。版上げは --land が機械で足す物で、書き手の書いた所はブランチの頭に在る
        text = _tip_text(root, tip, rel) if tip else None
        try:
            if text is None:
                with open(full, encoding="utf-8") as f:
                    text = f.read()
        except FileNotFoundError:
            continue   # ブランチが書いた後に作業ツリーで消した文書(main へは入らない)
        except (OSError, UnicodeDecodeError) as exc:
            unread.append("%s: %s" % (rel, str(exc)[:80]))   # 数えずに飛ばすと、読めない文書が読んだ文書の数から黙って消える
            continue
        if full in generated or len(text) < DOC_MIN_LEN or any(m in text.split("\n", 1)[0] for m in DOC_SKIP_MARKS):
            continue
        old = _git(["show", "%s:%s" % (mb, rel)], root)
        old = old.decode("utf-8", "replace") if old is not None else None
        part = doc_excerpt(full, text, old if old is not None else _moved_base(text, moved), fixer)
        if part == "":
            continue
        lpath = _last_path(where, rel)
        last = _load_last(lpath) if lpath else None
        if last is not None:
            part = "" if last["text"] == text else doc_excerpt(full, text, last["text"], fixer)
        body = None if part == "" else text if part is None else part
        premise = skill_premise(full)
        key = _cache_key(doc_prompt(body, bool(part), premise)) if body is not None else None
        picked.append((rel, text, body, bool(part), key, old, premise, last, lpath))
    notes, stuck, counts, down, fresh, failed = [], [], {"stuck": 0, "guess": 0, "carried": 0}, [], 0, set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=DOC_WORKERS) as pool:
        futures = [(pool.submit(_branch_verdict, key, body, focus, old, premise, text, last), rel, text, focus, lpath, premise)
                   for rel, text, body, focus, key, old, premise, last, lpath in picked]
    for fut, rel, text, focus, lpath, premise in futures:
        try:
            found, cached, old, asked, quoted = fut.result()
        except Exception as exc:
            log_line(DOC_LOG, "reader-down\t%s\tbranch\t%s" % (str(exc)[:150].replace("\n", " "), rel))
            down.append("%s: %s" % (rel, _down_reason(exc)))
            failed.add(rel)
            continue
        kept = [item for k, item in enumerate(found["stuck"]) if k not in old]
        if lpath and asked:
            _save_last(lpath, text, premise, dict(found, stuck=kept), [item for item in quoted if item in kept])
        fresh += not cached
        log_line(DOC_LOG, "%s\tbranch%s\t%s" % ("finding" if found["stuck"] or found["guess"] else "clean",
                                                  "(覚えた判定)" if cached else "", rel))
        carried = [finding_line("stuck", item) for k, item in enumerate(found["stuck"]) if k in old]
        found = dict(found, stuck=kept)
        note = doc_feedback(rel, found, focus, carried)
        if note:
            notes.append(note)
        stuck += ["%s — %s" % (rel, line) for line in finding_lines(found, "stuck")]
        counts["stuck"] += len(found["stuck"])
        counts["guess"] += len(found["guess"])
        counts["carried"] += len(carried)
    # ターンの終わりの読みと重ねない。覚えるのは読み終えた文書だけ(読み手が落ちた文書を覚えると、ターンの終わりの読みも
    # 読んだ物として飛ばし、どこでも読まれない。_read_claimed が読めなかった物を _forget するのと同じ)
    _remember([hashlib.sha256(text.encode("utf-8")).hexdigest() for rel, text, *_ in picked if rel not in failed])
    where = _write_findings("branch", "\n\n".join(("coldread が、メインブランチに入れる前にブランチの文書を読んだ指摘(分かれ目 %s)。" % mb[:8], *notes))) \
        if notes else None
    for line in stuck:
        print(line)
    if down:
        print("読めなかった文書(読み手を起動できない。手で読ませるなら %s <パス>): %s"
              % (read_cmd(), "・".join(down)))
    for note in sorted(READER_NOTICES):
        print(note)
    if unread:
        print("開けなかった文書(UTF-8 の文書として開けない。文書でなければ拡張子を変える): %s" % "・".join(unread))
    print("coldread branch-check: ブランチの文書 %d 本を読んだ(新しく読んだ %d 本)。詰まり %d 件%s・推測で埋めた箇所 %d 件%s。%s"
          % (len(picked), fresh, counts["stuck"],
             "(ほかにメインブランチの版にも在った詰まり %d 件は止めない)" % counts["carried"] if counts["carried"] else "",
             counts["guess"], "・読めなかった %d 本" % len(down + unread) if down or unread else "",
             ("全文: " + where) if where else "指摘なし"))
    return 1 if stuck or down or unread else 0
