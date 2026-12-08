"""/my-turn の下ごしらえ（my-turn-prep.py）の、根拠の写しの照合（--quotes）。

記録か Workflow の写しの照合の段が渡した根拠（path・行・写し）が、その行に実際に在るかを確かめる。
Workflow（my-turn-dig.js）の写しの照合の段が打つ --b64 の行は、写し違いを見つける印（fnv）も照合する。
"""

import base64
import binascii
import json
import os
import re

import fnv  # my-turn-dig.js の fnv と同じ値（steps-prep.py・world-excerpts.py と共用）
import my_turn_git
import my_turn_prior


def walk_quotes(node, found):
    """記録の中の根拠（{path, line, quote}）の全部。照合できるのは、行の番号があり写しが空でないものだけ。"""
    if isinstance(node, dict):
        if my_turn_prior.is_evidence(node) and isinstance(node.get("quote"), str) and node["quote"].strip():
            found.append(node)
        for v in node.values():
            walk_quotes(v, found)
    elif isinstance(node, list):
        for v in node:
            walk_quotes(v, found)


# Workflow（my-turn-dig.js の CTRL）が段の返した字から外す字。引用も外されて記録に載るので、ファイルの行からも外して比べる
CTRL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def lines_of(text):
    """行に分ける。区切りは \n だけ（splitlines は \f や U+2028 でも切り、エージェントの数える行とずれる）。"""
    text = text.replace("\r\n", "\n")
    return (text[:-1] if text.endswith("\n") else text).split("\n")


class QuoteReader:
    """根拠の 1 件（path・行・写し）を、その版のファイルのその 1 行と比べる。

    path の頭の commit の印は版を選ぶ: base の印なら base、ほかの印は解いた commit（使い回したノードの前の回の
    base）。解けなければ、名前が 16 進の字だけのファイルかもしれないので head の path として読む。記録のフォルダ
    （差分・会話・正当化のファイル）は commit にないので、ディスクのファイルを読む。"""

    def __init__(self, base, head, top, record_dir):
        self.base, self.head, self.top, self.record_dir = base, head, top, record_dir
        self.cache, self.revs = {}, {}

    def lines(self, rev, path):
        key = (rev, path)
        if key not in self.cache:
            if rev == "disk":
                try:
                    with open(path, encoding="utf-8", errors="replace", newline="") as f:
                        self.cache[key] = lines_of(f.read())
                except OSError:
                    self.cache[key] = None
            else:
                rc, out = my_turn_git.git_bytes("show", "%s:%s" % (rev, path))  # テキストの読みは単独の \r も行の区切りに変える
                self.cache[key] = lines_of(out.decode("utf-8", "replace")) if rc == 0 else None
        return self.cache[key]

    def resolve_rev(self, spec):
        """path の頭の commit の印を版に解く。(版, 印を外した path, 解けなかった印) を返す。"""
        m = re.match(r"^([0-9a-f]{7,64}):(.+)$", spec)
        if not m:
            return self.head, spec, None
        sha, rest = m.groups()
        if self.base and self.base.startswith(sha):
            return self.base, rest, None
        if sha not in self.revs:
            rc_r, out_r = my_turn_git.git("rev-parse", "--verify", "--quiet", sha + "^{commit}")
            self.revs[sha] = out_r.strip() if rc_r == 0 and out_r.strip() else None
        if self.revs[sha]:
            return self.revs[sha], rest, None
        return self.head, spec, sha

    def why_missing(self, path, line, quote):
        """合えば None、合わなければ訳。"""
        rev, spec, unresolved = self.resolve_rev(path.strip())
        disk = os.path.realpath(my_turn_git.abs_path(spec, self.top))
        if rev == self.head and disk.startswith(self.record_dir + os.sep):
            where, lines = "記録のフォルダ", self.lines("disk", disk)
            shown = disk
        else:
            shown = my_turn_git.norm_path(spec, self.top)
            if not shown:
                return "場所がリポジトリの外です"
            if rev is None:
                return "base か head がなく、どの版を読むか決まりません"
            where, lines = rev[:7], self.lines(rev, shown)
        if lines is None:
            return ("%s に %s がない" % (where, shown)
                    + ("（%s は commit の印としても解けない。短い印が曖昧か、force-push の後に消えた）" % unresolved
                       if unresolved else ""))
        if line > len(lines):
            return "行 %d が範囲外（%s は %d 行）" % (line, shown, len(lines))
        if CTRL_RE.sub("", quote.strip()) not in CTRL_RE.sub("", lines[line - 1]):
            return "その行に引用が見つからない（文字が違う）"
        return None


def bad_shape(path, line, quote):
    if not isinstance(path, str) or not path.strip():
        return "path が空です"
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        return "line が 1 以上の整数でない"
    if not isinstance(quote, str) or not quote.strip():
        return "quote が空です"
    return None


def check_quotes(record_path):
    """記録の中の根拠の写しの全部を照合する（報告の後に、反証〔W10〕の根拠も含めて確かめる形）。"""
    rec = my_turn_prior.load_record(record_path)
    base, head = rec.get("base"), rec.get("head")
    found = []
    walk_quotes(rec, found)
    top = my_turn_git.must_git("rev-parse", "--show-toplevel").strip()  # あり処が作業場の絶対の path でも読む（Workflow の norm と同じ）
    record_dir = os.path.dirname(os.path.realpath(record_path))  # 記録は <記録のフォルダ>/<番号>.json にある
    reader = QuoteReader(base if isinstance(base, str) and base else None,
                         head if isinstance(head, str) and head else None, top, record_dir)
    checked, missing = 0, []
    for q in found:
        path, line, quote = q["path"], q.get("line"), q["quote"]
        if my_turn_prior.is_url(path) or line == 0:
            continue  # web のページと行のないあり処は、照合の外
        checked += 1
        why = bad_shape(path, line, quote) or reader.why_missing(path, line, quote)
        if why:
            missing.append({"path": path, "line": line, "quote": quote, "why": why})
    return {"ok": True, "checked": checked, "missing": missing}


def b64_rows(words):
    """--b64 の引数を行に戻す。1 語目は頭の行の base64、続く語は <id>:<1 件の行の base64>。
    1 行のコマンドにするのは、ヘッドレスの許しの規則 Bash(bash <run-python.sh> <この台本> --quotes --b64 *) に
    当てるため（here-document の複数行は規則に当たらず、dontAsk で拒まれた。PR 2574・2594 のヘッドレスの回）。
    戻せない語と、id が中の行と違う語は、id だけの切れた行にして garbled に数えさせる。id も読めない語は捨てる
    （checked に数えないので、Workflow は数の違う束を丸ごと確かめていないものにする）。"""
    def unb64(word):
        try:
            return base64.b64decode(word, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
    rows = [(unb64(words[0]) or "") if words else ""]
    for w in words[1:]:
        m = re.match(r"^(Q\d+):(.*)$", w)
        if not m:
            continue
        row = unb64(m.group(2))
        if row is None or not re.match(r'^\s*\["%s"' % m.group(1), row):
            row = '["%s"' % m.group(1)
        rows.append(row)
    return rows


def _reader_of_head_row(rows):
    """照合の入力の 1 行目から、作業場に移って QuoteReader を作る。入力が悪ければ Stop。"""
    try:
        head_row = json.loads(rows[0]) if rows else None
    except ValueError:
        head_row = None
    if not isinstance(head_row, dict) or not isinstance(head_row.get("workdir"), str):
        raise my_turn_git.Stop("quotes-input", "1 行目が {workdir, base, head, recordDir} の JSON でありません")
    try:
        os.chdir(head_row["workdir"])
    except OSError:
        raise my_turn_git.Stop("quotes-input", "作業場 %s に移れません" % head_row["workdir"])
    rc, top = my_turn_git.git("rev-parse", "--show-toplevel")
    if rc != 0 or not top.strip():
        raise my_turn_git.Stop("quotes-input", "%s は git の作業場でありません" % head_row["workdir"])
    rd = head_row.get("recordDir")
    return QuoteReader(head_row.get("base") or None, head_row.get("head") or None, top.strip(),
                       os.path.realpath(rd) if isinstance(rd, str) and rd else os.path.join(top.strip(), ".no-record-dir"))


def _row_garbled(item):
    """[id, path, line, quote, sum] の形か、sum が合うかを見て、壊れていれば True。"""
    return (len(item) != 5 or not isinstance(item[1], str) or not isinstance(item[3], str) or not isinstance(item[4], str)
            or not isinstance(item[2], int) or fnv.fnv32("%s\n%s\n%s\n%s" % (item[0], item[1], item[2], item[3])) != item[4])


def _row_id(row):
    """読めない行から id だけ取る。取れなければ None。"""
    m = re.match(r'^\s*\["(Q\d+)"', row)
    return m.group(1) if m else None


def check_rows(rows):
    """根拠の行を照合する（Workflow の写しの照合の段が打つ形）。

    1 行目は {workdir, base, head, recordDir}、続く行は 1 件ずつ [id, path, line, quote, sum]。sum が合わない行と
    読めない行は照合せず garbled に数える。id も読めない行と、前の行と同じ id の行は checked に数えない（Workflow は
    数の違う束を丸ごと確かめていないものにする。同じ id を数えると、1 件を重ねて別の 1 件を落とした写しの数が合い、
    落ちた件が照合済みに数わる）。"""
    rows = [l for l in (x.rstrip("\r\n") for x in rows) if l.strip()]
    reader = _reader_of_head_row(rows)
    checked, missing, garbled, seen = 0, [], [], set()
    for row in rows[1:]:
        try:
            item = json.loads(row)
        except ValueError:
            item = None
        readable = isinstance(item, list) and item and isinstance(item[0], str)
        rid = item[0] if readable else _row_id(row)
        if rid is None or rid in seen:
            continue
        seen.add(rid)
        checked += 1
        if not readable or _row_garbled(item):
            garbled.append(rid)
            continue
        why = bad_shape(item[1], item[2], item[3]) or reader.why_missing(item[1], item[2], item[3])
        if why:
            missing.append({"id": rid, "why": why})
    return {"ok": True, "checked": checked, "missing": missing, "garbled": garbled}
