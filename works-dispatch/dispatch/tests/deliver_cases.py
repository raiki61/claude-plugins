"""test_deliver*.py が分けて使う、結果報告の試験の部品（部署の行・会社の行・良い要約の例）。試験は持たない。"""

from deptattrs import Attrs


def dept_row(name=None, role=None, lifecycle=None, session=None, panes=(), branch="b", path="/x"):
    attrs = {k: v for k, v in (("name", name), ("role", role), ("lifecycle", lifecycle), ("session", session)) if v}
    return {"path": path, "branch": branch, "attrs": Attrs.of(attrs), "panes": list(panes)}


def company(name, root, *depts):
    return {"name": name, "root": root, "departments": list(depts), "desk_of": None}


def duty_shape(duty, role, lifetime):
    """受け持ち 1 つと、それを受ける always の役 1 つを書いた会社の形。"""
    return (f'[[roles]]\nname = "{role}"\nlifetime = "always"\n'
            f'[[skills]]\nname = "{duty}"\nrole = "{role}"\nlifetime = "{lifetime}"\n')


def recording_task(seen, start=lambda ns, extra_attrs: 1):
    """orders.ask などに渡す、部署の立て方の偽物。頼まれた (部署の名前, ブランチ, 役) を seen に足し、start が返す値（1 は立たなかった）で終わる。"""
    def task(rnd, extra_attrs=None, tail=None, refreshed=False):
        ns = rnd.a
        seen.append((ns.task, ns.branch, ns.role))
        return start(ns, extra_attrs)
    return task


GOOD = """+++
open = []
+++
## 結論
直した。
試験は緑。

## 決め手
「要約なしで終われない」 https://example.com/spec
"""
ONE_OPEN = '+++\n[[open]]\nquestion = "測り直す"\n+++'   # GOOD の頭書きを替える未解決の質問 1 件（担当者無し）
