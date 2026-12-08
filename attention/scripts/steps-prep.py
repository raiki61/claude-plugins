#!/usr/bin/env python3
"""小さな Workflow（DW）の間の受け渡しの台本。今の DW は依頼の行（attention/workflows/dig-lines.js）と世界の解
（attention/workflows/dig-world.js）の 2 本。

使い方（PR の作業場〔cwd〕で打つ）:
  steps-prep.py --next lines <PR 番号> [--caller <起動の合図>]
      依頼の行の DW の args を組み、<git の共通の dir>/attention/my-turn/<PR>-steps/lines-args.json に書く。差分のファイルは
      重い版の下ごしらえ（my-turn-prep.py）と同じ範囲・同じ形で書き、PR の会話（題・本文・コメント・レビュー・閉じる issue）は
      gh で取って <PR>-steps/lines-thread.md に書く。作業場の HEAD が PR の先頭と違えば止める。
  steps-prep.py --save lines <PR 番号> <Workflow の出力のファイル>
      依頼の行の DW の返りを照合してから、重い版の記録と同じ形（purpose.purpose・purpose.means・structure.mechanisms）で
      <PR>-steps/lines.json に書く。外れたら書かずに止める。
  steps-prep.py --next world <PR 番号> [--record <記録.json>] [--lang Japanese] [--caller <起動の合図>]
      世界の解の DW の args を組み、<PR>-steps/world-args.json に書く。依頼の行・目的・手段は、--record の記録から写す。
      --record がなければ、今の HEAD と同じ head で仕組みの一覧を持つ記録を、重い版の記録（<PR>.json）・依頼の行の DW の記録（<PR>-steps/lines.json）
      の順に探す。どちらもなければ no-record で止める（スキルは --next lines から依頼の行の DW を回す）。依存の一覧は、記録の
      head のマニフェストとロックファイルから機械が取る。
  steps-prep.py --save world <PR 番号> <Workflow の出力のファイル>
      DW の返りの形を照合してから <PR>-steps/world.json に書く。外れたら書かずに止める。

出力は JSON 1 つ。終了の値は、続けてよいとき 0、止めるとき 1（ok: false）、使い方の誤りは 2。
設計は attention/docs/small-workflows-design.md の 2.2・2.3・3.2・8.1。
"""

import argparse
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "steps", "world", "copied"))
sys.path.insert(0, os.path.join(ROOT, "steps", "world"))
sys.path.insert(0, os.path.join(HERE, "lib"))
import atomic  # noqa: E402 — 書きかけを残さない書き方。/catchup と共用
import excerpts  # noqa: E402 — 依頼の行の識別子の取り出し（工場の excerpts.banned_tokens の写し。steps/world/excerpts.py）
import people  # noqa: E402 — 人の事実（login）の読み方。/catchup と共用
import steps_deps  # noqa: E402 — 依存の一覧
import steps_names  # noqa: E402 — PR の中の名前
from steps_io import LINES_SUM_KEYS, SUM_KEYS, Stop, args_sum, git, must_git, steps_dir, write_json  # noqa: E402,F401
from steps_shape import LINES_DW_KEYS, save_val, shape_problems, unwrap  # noqa: E402,F401

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# 試験（tests/dig-lines-dry.mjs・dig-world-dry.mjs）が入口から読む名前（args_sum・SUM_KEYS・LINES_SUM_KEYS・LINES_DW_KEYS・
# shape_problems）は、部品 steps_io・steps_shape が正本で、ここは出し直すだけ。
# dig-world.js・dig-lines.js の CALLERS と同じ値
CALLERS = ["attention:check-world"]
DWS = ["lines", "world"]


# ---- 依頼の行の DW の args（設計の 2.3 の 1 と 3）----

def heavy_prep():
    """重い版の下ごしらえ（my-turn-prep.py）を読み込む。差分の範囲（取り込み先が書き換わった PR の始まりの選び直しを含む）と
    差分のファイルの形を、重い版と 1 か所で持つため"""
    spec = importlib.util.spec_from_file_location("my_turn_prep", os.path.join(HERE, "my-turn-prep.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def gh_json(heavy, args, what):
    rc, out = heavy.my_turn_git.run(["gh", *args], timeout=60)
    try:
        val = json.loads(out)
        if rc != 0 or not isinstance(val, dict):
            raise ValueError
        return val
    except ValueError:
        raise Stop("gh-failed", "gh %s が失敗したか、読めない答えでした。gh auth status と番号を確かめてください" % what)


UNKNOWN = "?"


def login_of(v):
    """名前を出すときの字。login は people.login で読み（退会済みの作者は None）、名前を出す所でだけ UNKNOWN にする
    （catchup.py の name_of と同じ形。tests/people-suite.py の Readback が login に表示の字を直に埋める形を止める）"""
    return str(people.login((v or {}).get("author")) or UNKNOWN)


def write_thread(heavy, pr, path):
    """PR の題・本文・コメント・レビューと、PR が閉じる issue の題と本文を、目的の段が読む 1 枚に書く（gh の字のまま）"""
    v = gh_json(heavy, ["pr", "view", str(pr), "--json", "title,body,url,author,comments,reviews,closingIssuesReferences"],
                "pr view %s" % pr)
    out = ["# PR #%s: %s" % (pr, v.get("title") or ""), str(v.get("url") or ""), "author: %s" % login_of(v), "",
           "## Body", "", str(v.get("body") or "(empty)"), ""]
    for c in v.get("comments") or []:
        out += ["## Comment by %s at %s" % (login_of(c), c.get("createdAt") or "?"), "", str(c.get("body") or ""), ""]
    for r in v.get("reviews") or []:
        if str(r.get("body") or "").strip():
            out += ["## Review by %s (%s) at %s" % (login_of(r), r.get("state") or "?", r.get("submittedAt") or "?"), "",
                    str(r.get("body")), ""]
    issues = [i.get("url") for i in v.get("closingIssuesReferences") or [] if isinstance(i, dict) and i.get("url")]
    for url in issues[:5]:
        try:
            iv = gh_json(heavy, ["issue", "view", url, "--json", "title,body"], "issue view %s" % url)
        except Stop:
            out += ["## Closed issue %s" % url, "", "(could not read it with gh)", ""]
            continue
        out += ["## Closed issue %s: %s" % (url, iv.get("title") or ""), "", str(iv.get("body") or "(empty)"), ""]
    if len(issues) > 5:
        out += ["(%d more closed issues are left out)" % (len(issues) - 5), ""]
    atomic.write_text(path, "\n".join(out))
    return len(issues)


def next_lines(pr, caller):
    heavy = heavy_prep()
    try:
        # 重い版の第 3 の値（headless）は、全部の段を 1 つのモデルにする環境変数を止めるかで、依頼の行の DW には別のモデルを
        # 求める段がないので止めない
        p = heavy.prep(int(pr), None, True)
    except heavy.my_turn_git.Stop as e:
        msg = e.message.replace("/my-turn-deep を呼び直して", "/attention:check-world を打ち直して")
        raise Stop(e.code, msg)
    sdir = steps_dir(pr)
    thread = os.path.join(sdir, "lines-thread.md")
    issues = write_thread(heavy, pr, thread)
    args = {"caller": caller, "pr": int(pr), "head": p["head"], "base": p["base"], "diff": p["diff"], "thread": thread}
    args["sum"] = args_sum(args, LINES_SUM_KEYS)
    path = os.path.join(sdir, "lines-args.json")
    write_json(path, args)
    return {"ok": True, "argsFile": path, "head": p["head"], "base": p["base"], "changed": len(p["changed"]),
            "closedIssues": issues, "baseNote": p.get("baseNote") or "", "stage0Errors": p.get("stage0Errors") or []}


def pick_record(pr):
    """--record のない --next world の記録: 今の HEAD と同じ head で仕組みの一覧を持つ、重い版の記録か依頼の行の DW の記録"""
    now = must_git("rev-parse", "HEAD").strip()
    sdir = steps_dir(pr)
    stale = []
    for path, src in ((os.path.join(os.path.dirname(sdir), "%s.json" % pr), "deep"),
                      (os.path.join(sdir, "lines.json"), "lines")):
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            rec = None
        if not isinstance(rec, dict) or str(rec.get("pr")) != str(pr):
            stale.append("%s（読めないか、別の PR のもの）" % path)
            continue
        mech = (rec.get("structure") or {}).get("mechanisms") if isinstance(rec.get("structure"), dict) else None
        if not (isinstance(mech, list) and mech):
            stale.append("%s（仕組みの一覧なし）" % path)
        elif rec.get("head") == now:
            return path, src
        else:
            stale.append("%s（head %s）" % (path, str(rec.get("head"))[:7]))
    raise Stop("no-record", "今の HEAD（%s）の、仕組みの一覧を持つ記録がありません%s。steps-prep.py --next lines から依頼の行の DW を回してください"
               % (now[:7], "（head の違う記録: %s）" % "・".join(stale) if stale else ""))


# ---- 世界の解の DW の args（設計の 3.2・8.1）----

def lines_from_record(rec):
    mech = ((rec.get("structure") or {}).get("mechanisms")) if isinstance(rec, dict) else None
    if not isinstance(mech, list) or not mech:
        raise Stop("no-lines", "記録に structure.mechanisms がないので、依頼の行を組めません")
    out = []
    for i, m in enumerate(mech, 1):
        text = str((m or {}).get("mechanism") or "").strip()
        premise = str((m or {}).get("premise") or "").strip()
        if premise:
            text = "%s Premise: %s" % (text, premise)
        out.append({"n": i, "where": "mechanism %d" % i, "text": text, "kind": "mechanism"})
    return out


def next_world(pr, record, lang, caller, source="record"):
    try:
        with open(record, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        raise Stop("record", "記録 %s を読めません" % record)
    head, base = rec.get("head"), rec.get("base")
    if not (isinstance(head, str) and isinstance(base, str)):
        raise Stop("record", "記録に head と base がありません")
    now = must_git("rev-parse", "HEAD").strip()
    if now != head:
        raise Stop("head-mismatch", "作業場の HEAD（%s）が記録の head（%s）と違います。記録の head を出してから打ってください"
                   % (now[:7], head[:7]))
    if str(rec.get("pr")) != str(pr):
        raise Stop("record", "記録の PR（%s）が引数の PR（%s）と違います" % (rec.get("pr"), pr))
    purpose = rec.get("purpose") or {}
    touched = [p for p in must_git("-c", "core.quotepath=off", "diff", "--name-only", base, head).splitlines() if p]
    deps, note = steps_deps.collect_deps(head, touched)
    lines = lines_from_record(rec)
    args = {
        "caller": caller, "pr": int(pr), "head": head,
        "lines": lines,
        "purpose": str(purpose.get("purpose") or ""),
        "means": [m for m in (purpose.get("means") or []) if isinstance(m, str)],
        "deps": deps, "deps_note": note, "lang": lang,
        "own_names": steps_names.own_names(sorted(excerpts.banned_tokens(lines)), base, head),
        "excerptCheck": {"runPython": os.path.join(HERE, "run-python.sh"),
                         "script": os.path.join(ROOT, "steps", "world", "world-excerpts.py")},
    }
    args["sum"] = args_sum(args)
    path = os.path.join(steps_dir(pr), "world-args.json")
    write_json(path, args)
    return {"ok": True, "argsFile": path, "source": source, "record": record,
            "lines": len(args["lines"]), "means": len(args["means"]),
            "deps": len(deps), "depsImported": sum(1 for d in deps if d["imported_by_touched"]),
            "ownNames": len(args["own_names"]),
            "depsNote": note, "touched": len(touched)}


def save(dw, pr, out_file):
    try:
        with open(out_file, encoding="utf-8") as f:
            val = unwrap(json.load(f))
    except (OSError, ValueError):
        raise Stop("output", "出力のファイル %s を読めません" % out_file)
    return save_val(dw, pr, val)


def main(argv):
    ap = argparse.ArgumentParser(prog="steps-prep.py")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--next", choices=DWS)
    g.add_argument("--save", choices=DWS)
    ap.add_argument("pr")
    ap.add_argument("output", nargs="?")
    ap.add_argument("--record")
    ap.add_argument("--lang", default="Japanese")
    ap.add_argument("--caller", default=CALLERS[0], choices=CALLERS)
    a = ap.parse_args(argv)
    if not a.pr.isdigit():
        ap.error("PR 番号は数字")
    try:
        if a.next == "lines":
            out = next_lines(a.pr, a.caller)
        elif a.next == "world":
            record, source = (a.record, "record") if a.record else pick_record(a.pr)
            out = next_world(a.pr, record, a.lang, a.caller, source)
        else:
            if not a.output:
                ap.error("--save %s <PR> <出力のファイル>" % a.save)
            out = save(a.save, a.pr, a.output)
    except Stop as e:
        print(json.dumps({"ok": False, "code": e.code, "message": e.message}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
