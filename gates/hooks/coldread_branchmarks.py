"""coldread-gate.py の部品: main に入れる前のゲート(branch-check)の判定の控えと問い直し。依頼文ごとの判定の控え(_branch_cached)・
メインブランチの版にも同じ理由で在った詰まりの見分け(_carried_from_base)・前の回の詰まりがまだ詰まるかの問い直し(_still_stuck)・
前の回に読んだ版の控え(_load_last・_save_last)と、1 本の文書の判定の決め方(_branch_verdict)。"""
import hashlib
import json
import os

from coldread_common import _lost
from coldread_log import _drop_oldest, _replace_text, log_line
from coldread_verdict import COLD_KINDS, COLD_PROMPT, finding_line, ReaderShape
from coldread_reader import run_reader
from coldread_doc_state import DOC_DIR, DOC_LOG, DOC_READ_TIMEOUT
from coldread_doc_excerpt import DOC_FOCUS_NOTE
from coldread_doc_read import DOC_EFFORT, DOC_MODEL, read_doc


DOC_BRANCH = os.path.join(DOC_DIR, "branch")   # 依頼文・モデル・effort のハッシュごとの判定(読み直さない。_cache_key)
DOC_BRANCH_KEEP = 2000   # 覚える判定の数(古いものから消す)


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
    except FileNotFoundError:  # noqa: S110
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
# 分かれ目の版も読ませて指摘を突き合わせる形は採らない: 読み手は回ごとに拾う所が替わる(coldread_doc_excerpt の DOC_SECTION_MAX の注)ので、前からの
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
