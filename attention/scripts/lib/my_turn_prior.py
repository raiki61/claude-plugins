"""/my-turn の下ごしらえ（my-turn-prep.py）が読む前の回の記録。

- 記録を読む（load_record）・どの段も欠けずに返した回か（record_complete）。
- 記録の中の path の読み（根拠・場所・ノードと反証が指すファイル）と、前の回が差分のファイルを読んだか（reads_diff）。
- 指紋の印（file_state）と、今の回に使い回せる答え（prior_reuse。読んだファイルが変わった答えと、GitHub の今の状態に頼った答えは外す）。
"""

import json
import posixpath
import re

import my_turn_git
import my_turn_record


def record_complete(rec):
    """前の回の記録に、何も返さなかったエージェントが 1 体もないか（段の一部だけ落ちた回も欠けに数える）。"""
    counts = rec.get("counts")
    stages = counts.get("stages") if isinstance(counts, dict) else None
    if not isinstance(stages, dict):
        return False
    return all(isinstance(e, dict) and not e.get("null") for e in stages.values())


def load_record(path):
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        raise my_turn_git.Stop("prior-unreadable", "記録 %s を読めません（ないか、JSON でない）。パスを確かめてください" % path)
    if not isinstance(rec, dict):
        raise my_turn_git.Stop("prior-unreadable", "記録 %s の形が違います（JSON のオブジェクトでない）" % path)
    return rec


def file_state(f):
    """指紋の組を、Workflow に渡す短い印にする（会話が args に写すので、sha の組を写させない）。
    same: 前の回の head と今の head で同じ中身。moved: 違う（前の回になく今あるも）。gone: 今の head にない（前の回はあった）。
    absent: どちらにもない。前の回の head がないときは、あるファイルは全部 moved。"""
    if f["then"] is not None and f["then"] == f["now"]:
        return "same"
    if f["now"] is None:
        return "gone" if f["then"] is not None else "absent"
    return "moved"


def record_paths(rec):
    """前の回の記録が読んだ・分けた・根拠にした path の全部: ノードの files と parts と、記録のどこかの根拠
    （ノード・反証・臭いの問いの evidence の path）と、指摘のあり処（priorFindings の at）。"""
    out = []

    def walk(v):
        if isinstance(v, dict):
            p = ev_path(v) if is_evidence(v) else loc_path(v.get("at"))
            if p:
                out.append(p)
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(rec)
    for node in rec.get("nodes") or []:
        if isinstance(node, dict):
            _, read, parts = node_paths(node)
            out += [p for p in read + parts if isinstance(p, str)]
    return out


def in_record_dir(p, top, record_dir):
    # リポジトリの相対の path（main の clone では .git/attention/my-turn/…）も記録のフォルダに数える
    return isinstance(p, str) and my_turn_git.abs_path(p, top).startswith(record_dir.replace("\\", "/").rstrip("/") + "/")


def is_record_diff(p, top, record_dir):
    return in_record_dir(p, top, record_dir) and p.strip().endswith(".diff")


def is_url(s):
    return isinstance(s, str) and s.strip().startswith(("http://", "https://"))


def is_evidence(v):
    """根拠の 1 件（{path, line, quote}。my-turn-dig.js の EVIDENCE）か。"""
    return isinstance(v, dict) and isinstance(v.get("path"), str) and "line" in v and "quote" in v


def ev_path(e):
    """根拠の 1 件が指すファイル。頭の commit の印（<base7>: や、使い回したノードの <前の base7>:）は版の印で
    path ではないので外す。URL は None（my-turn-dig.js の pathOf と同じ）。"""
    s = e.get("path").strip() if isinstance(e, dict) and isinstance(e.get("path"), str) else ""
    if not s or is_url(s):
        return None
    return re.sub(r"^[0-9a-f]{7,64}:(?=.)", "", s)


def loc_path(at):
    """文の中のあり処（[<commit の印>:]path:行）の path。前の指摘（priorFindings）の at に使う。URL は None。"""
    s = at.strip() if isinstance(at, str) else ""
    if not s or is_url(s):
        return None
    s = re.sub(r"^[0-9a-f]{7,64}:(?=.*:\d+(-\d+)?$)", "", s)
    return re.sub(r":\d+(-\d+)?$", "", s)


def node_paths(node):
    """ノードの urls と、読んだファイル（files と、根拠〔evidence〕の path）と部品（parts）。

    根拠の行が載るファイルを files に挙げていないノードもあるので、根拠の path も読んだに数える。"""
    ev = [ev_path(e) for e in node.get("evidence") or [] if isinstance(e, dict)]
    return (list(node.get("urls") or []), list(node.get("files") or []) + [p for p in ev if p],
            list(node.get("parts") or []))


def verdict_paths(node):
    """前の回の反証（verdict）の根拠の path。使い回す末端の判定を持ち越すかは、これらのファイルが同じかで決める。"""
    v = node.get("verdict")
    ev = v.get("evidence") if isinstance(v, dict) else None
    return [p for p in (ev_path(e) for e in ev or [] if isinstance(e, dict)) if p]


def reads_diff(rec, top, record_dir):
    """前の回の記録に、記録のフォルダの差分のファイル（*.diff）を読んだ・部品に挙げたノードがあるか。"""
    for node in rec.get("nodes") or []:
        if isinstance(node, dict):
            _, read, parts = node_paths(node)
            if any(is_record_diff(p, top, record_dir) for p in read + parts + verdict_paths(node)):
                return True
    return False


# GitHub の issue・PR・検索の URL。答えが gh で読んだ今の状態に頼っている印（ノードは gh で読んだものの URL を urls に書く）
LIVE_GITHUB_RE = re.compile(r"^https?://(api\.)?github\.com/(search|repos/[^/]+/[^/]+/(issues|pulls)|[^/]+/[^/]+/(issues|pulls?))([/?#]|$)", re.I)


def is_live_github(u):
    return isinstance(u, str) and bool(LIVE_GITHUB_RE.match(u.strip()))


REUSE_FIELDS = ("key", "question", "resultStatus", "answer", "files", "urls", "evidence", "parts", "premises",
                "children", "verdict", "worth", "findingKind", "locations", "cost", "finePremise")


class _ReuseJudge:
    """前の回のノード 1 件が、今の差分とファイルの上でも使い回せるかを決める（prior_reuse の判定の部分）。"""

    def __init__(self, fingerprints, top, record_dir, same_diff):
        self.fingerprints, self.top, self.record_dir, self.same_diff = fingerprints, top, record_dir, same_diff

    def is_diff(self, p):
        return is_record_diff(p, self.top, self.record_dir)

    def considered(self, paths):
        # 記録のフォルダの差分のファイルは、ファイルごとには数えない（same_diff〔本文が今と同じ、前の回の 1 本目の
        # 差分のファイルの名前。なければ None〕で見る）
        return [p for p in paths if not self.is_diff(p)]

    def same(self, p):
        # 記録のフォルダのほかのファイル（thread・justifications）は毎回書き直すので、同じとみなさない
        if not isinstance(p, str) or in_record_dir(p, self.top, self.record_dir):
            return False
        n = my_turn_git.norm_path(p, self.top)
        fp = self.fingerprints.get(n) if n else None
        return bool(fp) and fp["then"] is not None and fp["then"] == fp["now"]

    def same_d(self, p):
        return bool(self.same_diff) and posixpath.basename(p.strip().replace("\\", "/")) == self.same_diff

    def files_unchanged(self, paths):
        """paths のうち、記録のフォルダの差分でないものが全部同じで、差分のものは本文が同じ。"""
        return all(self.same(f) for f in self.considered(paths)) and all(self.same_d(f) for f in paths if self.is_diff(f))

    def reusable(self, node):
        """使い回せるなら (読んだ・部品のファイル, 反証の根拠のファイル)、使い回せないなら None。"""
        if node.get("resultStatus") not in ("leaf", "split", "unverified", "undecided"):
            return None
        urls, read, parts = node_paths(node)
        files = self.considered(read)
        # 差分のファイルを読んだノードは、files に挙げていないファイルの差分も読んでいる。
        # 差分の本文が前の回と同じときだけ使い回す
        diffs = [f for f in read + parts if self.is_diff(f)]
        if not (files or diffs) or not all(self.same(f) for f in files) or not all(self.same_d(f) for f in diffs):
            return None
        # GitHub の今の状態（open な issue・PR・検索の結果）に頼った答えは使い回さない（my-turn-dig.js の liveGitHub）
        if any(is_live_github(u) for u in urls + [e.get("path") for e in node.get("evidence") or [] if isinstance(e, dict)]):
            return None
        # web のページに頼った答えは、比べた PR の部品のファイルも同じときだけ
        if urls and not all(self.same(f) for f in self.considered(parts)):
            return None
        return verdict_paths(node)


def prior_reuse(rec, fingerprints, top, record_dir, same_diff):
    """前の回の記録から、使い回せるノードだけを抜いた小さい形（Workflow の args の priorRecord に渡す）。

    記録を丸ごと args に載せると、会話がその全部を Workflow の呼び出しに書き写すことになる。使い回せるかの
    判定は Workflow（my-turn-dig.js の reuse）も同じ条件でもう一度するので、ここは絞るだけ（設計の 7）。
    """
    judge = _ReuseJudge(fingerprints, top, record_dir, same_diff)
    nodes = []
    for node in rec.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        vread = judge.reusable(node)
        if vread is None:
            continue
        item = {k: node.get(k) for k in REUSE_FIELDS}
        # 反証が根拠にしたファイルが変わったら、判定は持ち越さない（もう一度反証する）
        if not judge.files_unchanged(vread):
            item["verdict"] = None
        nodes.append(item)
    return {"version": my_turn_record.RECORD_VERSION, "kind": rec.get("kind"), "purpose": rec.get("purpose"),
            "general": rec.get("general"), "nodes": nodes}
