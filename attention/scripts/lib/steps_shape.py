"""/check-world の DW の返りの形の照合と保存（設計 attention/docs/small-workflows-design.md の 2.2・3.8）。

世界の解の DW（dig-world.js）の返りは `shape_problems`、依頼の行の DW（dig-lines.js）の返りは `lines_shape_problems` と、
記録の形（purpose・structure.mechanisms）にする `lines_record` で照合する。`save_val` が照合してから <PR>-steps/<DW の名>.json に書き、
外れたら書かずに steps_io.Stop を上げる（steps-prep.py の --save とヘッドレスの形 steps-headless.py が使う）。
前は steps-prep.py に在った（2026-12-08、タスク f641c7 で下ろした）。
"""

import json
import os

import steps_io

ROW_KEYS = {"n": int, "where": str, "class_id": str, "problem": str, "proposed": str, "comparisons": list}
CMP_KEYS = {"against": dict, "layer": str, "practice": str, "sources": list, "basis": str, "applies": str,
            "not_applies": str, "verdict": str, "challenge": str, "level": str}
CMP_ENUMS = (("verdict", ("same", "differs", "none")), ("level", ("line", "origin")), ("basis", ("web", "knowledge")))
TOP_KEYS = {"ok": bool, "status": str, "rows": list, "missing": list, "excerpts": dict, "counts": dict}
STATUSES = ("ok", "partial", "failed")
LINES_DW_KEYS = {"ok": bool, "status": str, "reason": str, "head": str, "base": str, "purpose": dict, "mechanisms": list,
                 "noParts": bool, "noPartsReason": str, "counts": dict}


def _not_object_or_stopped(val):
    """返りがオブジェクトでないか止まった回なら、その 1 件の訳。そうでなければ None"""
    if not isinstance(val, dict):
        return ["返りが JSON のオブジェクトでありません"]
    if "stopped" in val:
        return ["DW が止まった回です（stopped: %s）" % val.get("stopped")]
    return None


def _cmp_problems(i, j, c):
    c = c or {}
    out = ["rows[%d].comparisons[%d].%s がないか形が違います" % (i, j, k)
           for k, t in CMP_KEYS.items() if not isinstance(c.get(k), t)]
    out += ["rows[%d].comparisons[%d].%s は %s のどれか" % (i, j, k, "・".join(ok))
            for k, ok in CMP_ENUMS if c.get(k) not in ok]
    return out


def _row_problems(i, r):
    r = r or {}
    out = ["rows[%d].%s がないか形が違います" % (i, k) for k, t in ROW_KEYS.items() if not isinstance(r.get(k), t)]
    af = r.get("arises_from")
    if af is not None and not (isinstance(af, int) and not isinstance(af, bool) and af > 0):
        out.append("rows[%d].arises_from は null か依頼の行の番号" % i)
    ru = r.get("restate_unchecked")  # 前の版の結果にはない
    if ru is not None and not (isinstance(ru, list) and all(isinstance(x, str) for x in ru)):
        out.append("rows[%d].restate_unchecked は文字列の list" % i)
    for j, c in enumerate(r.get("comparisons") or []):
        out += _cmp_problems(i, j, c)
    return out


def shape_problems(val):
    first = _not_object_or_stopped(val)
    if first:
        return first
    out = ["%s がないか形が違います" % k for k, t in TOP_KEYS.items() if not isinstance(val.get(k), t)]
    if val.get("status") not in STATUSES:
        out.append("status は ok・partial・failed のどれか")
    for i, r in enumerate(val.get("rows") or []):
        out += _row_problems(i, r)
    out += ["missing[%d] は {n, why}" % i for i, m in enumerate(val.get("missing") or [])
            if not (isinstance(m, dict) and isinstance(m.get("n"), int) and isinstance(m.get("why"), str))]
    return out


def unwrap(val):
    """Workflow の出力のファイルの包み（result を持つもの）を外す"""
    if isinstance(val, dict) and "result" in val and "rows" not in val and "mechanisms" not in val and "stopped" not in val:
        val = val["result"]
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except ValueError:
                return None
    return val


def lines_shape_problems(val):
    first = _not_object_or_stopped(val)
    if first:
        return first
    out = ["%s がないか形が違います" % k for k, t in LINES_DW_KEYS.items() if not isinstance(val.get(k), t)]
    if val.get("status") not in STATUSES:
        out.append("status は ok・partial・failed のどれか")
    pur = val.get("purpose") if isinstance(val.get("purpose"), dict) else {}
    if not (isinstance(pur.get("purpose"), str) and isinstance(pur.get("means"), list)
            and all(isinstance(m, str) for m in pur.get("means"))):
        out.append("purpose は {purpose: 文字列, means: 文字列の list}")
    for i, m in enumerate(val.get("mechanisms") or []):
        if not (isinstance(m, dict) and isinstance(m.get("mechanism"), str) and m.get("mechanism").strip()
                and isinstance(m.get("premise"), str)):
            out.append("mechanisms[%d] は {mechanism, premise}" % i)
    return out


def lines_record(pr, val):
    """依頼の行の DW の返りを、記録の形（steps-prep.py の next_world が読む所）にする。返りが使えなければ止める"""
    bad = lines_shape_problems(val)
    if bad:
        raise steps_io.Stop("shape", "返りの形が違うので書きません: %s" % " / ".join(bad[:10]))
    if str(val.get("pr")) != str(pr):
        raise steps_io.Stop("shape", "返りの PR（%s）が引数の PR（%s）と違います" % (val.get("pr"), pr))
    if val["status"] == "failed" or not val["mechanisms"]:
        code = "no-parts" if val["noParts"] else "failed"
        raise steps_io.Stop(code, "依頼の行が出なかったので書きません: %s" % (val["reason"] or "訳なし"))
    pur = val["purpose"]
    return {"from": "dig-lines", "pr": int(pr), "head": val["head"], "base": val["base"], "status": val["status"],
            "reason": val["reason"],
            "purpose": {"purpose": pur["purpose"], "means": pur["means"], "leaked": pur.get("leaked") or []},
            "structure": {"mechanisms": val["mechanisms"]}, "counts": val["counts"]}


def save_val(dw, pr, val):
    """DW の返りを照合してから <PR>-steps/<DW の名>.json に書く。外れたら書かずに Stop（ヘッドレスの形も使う）"""
    if dw == "lines":
        rec = lines_record(pr, val)
        path = os.path.join(steps_io.steps_dir(pr), "lines.json")
        steps_io.write_json(path, rec)
        return {"ok": True, "saved": path, "status": rec["status"], "lines": len(rec["structure"]["mechanisms"]),
                "means": len(rec["purpose"]["means"]), "reason": rec["reason"]}
    bad = shape_problems(val)
    if bad:
        raise steps_io.Stop("shape", "返りの形が違うので書きません: %s" % " / ".join(bad[:10]))
    path = os.path.join(steps_io.steps_dir(pr), "world.json")
    steps_io.write_json(path, val)
    return {"ok": True, "saved": path, "status": val["status"], "rows": len(val["rows"]), "missing": len(val["missing"])}
