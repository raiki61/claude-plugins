"""/reflect の AI が書くフィールドの JSON の検査（reflect.py から分けた。分け方は attention/docs/code-layout.md）。
形の正本は attention/docs/reflect-spec.md。
"""

import re

PROPOSALS_CAP = 7
INSIGHTS_CAP = 7
DIARY_CHARS = 2000
KINDS = ("stop", "automate", "config", "adopt", "fix")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,59}$")


def _str(v, at, errs, cap=None, empty=False):
    if not isinstance(v, str) or (not empty and not v.strip()):
        errs.append(f"{at} は空でない文字列")
        return
    if cap and len(v) > cap:
        errs.append(f"{at} は {cap} 文字まで（{len(v)} 文字）")


def _num(v, at, errs):
    if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
        errs.append(f"{at} は 0 以上の数か null")


def validate_fields(obj):
    """フィールドの JSON の誤りを並べる（空なら通る）。"""
    if not isinstance(obj, dict):
        return ["フィールドは {…} の JSON"]
    errs = []
    extra = set(obj) - {"headline", "proposals", "insights", "unseen", "diary"}
    if extra:
        errs.append("知らない key: " + ", ".join(sorted(extra)))
    _str(obj.get("headline"), "headline", errs, 200)
    props = obj.get("proposals")
    if not isinstance(props, list) or len(props) > PROPOSALS_CAP:
        errs.append(f"proposals は {PROPOSALS_CAP} 件までの並び")
        props = []
    ids = set()
    for i, p in enumerate(props):
        _proposal(p, f"proposals[{i}]", ids, errs)
    ins = obj.get("insights")
    if not isinstance(ins, list) or len(ins) > INSIGHTS_CAP:
        errs.append(f"insights は {INSIGHTS_CAP} 件までの並び")
        ins = []
    for i, x in enumerate(ins):
        _insight(x, f"insights[{i}]", errs)
    unseen = obj.get("unseen", [])
    if not isinstance(unseen, list) or not all(isinstance(u, str) for u in unseen):
        errs.append("unseen は文字列の並び")
    if "diary" in obj:
        _str(obj.get("diary"), "diary", errs, DIARY_CHARS)
    return errs


def _proposal(p, at, ids, errs):
    """提案 1 件の誤りを errs に足す。通った id は ids に足す（重なりを見る）。"""
    if not isinstance(p, dict):
        errs.append(f"{at} は {{…}}")
        return
    if not isinstance(p.get("id"), str) or not ID_RE.match(p["id"]):
        errs.append(f"{at}.id は [a-z0-9-] の 3〜60 文字")
    elif p["id"] in ids:
        errs.append(f"{at}.id が重なっている: {p['id']}")
    else:
        ids.add(p["id"])
    if p.get("kind") not in KINDS:
        errs.append(f"{at}.kind は {'・'.join(KINDS)} のどれか")
    for k in ("title", "evidence", "where", "action"):
        _str(p.get(k), f"{at}.{k}", errs)
    if "existing" in p:
        _str(p.get("existing"), f"{at}.existing", errs, empty=True)
    _num(p.get("count"), f"{at}.count", errs)
    _num(p.get("minutes"), f"{at}.minutes", errs)
    extra = set(p) - {"id", "title", "kind", "evidence", "count", "minutes", "where", "existing", "action"}
    if extra:
        errs.append(f"{at} の知らない key: " + ", ".join(sorted(extra)))


def _insight(x, at, errs):
    """気づき 1 件の誤りを errs に足す。"""
    if not isinstance(x, dict):
        errs.append(f"{at} は {{…}}")
        return
    for k in ("title", "body", "evidence"):
        _str(x.get(k), f"{at}.{k}", errs)
