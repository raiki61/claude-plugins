"""test_deliver*.py が分けて使う、結果報告の試験の部品（部署の行・会社の行・良い要約の例）。試験は持たない。"""


def dept_row(name=None, role=None, lifecycle=None, session=None, panes=(), branch="b", path="/x"):
    attrs = {k: v for k, v in (("name", name), ("role", role), ("lifecycle", lifecycle), ("session", session)) if v}
    return {"path": path, "branch": branch, "attrs": attrs, "panes": list(panes)}


def company(name, root, *depts):
    return {"name": name, "root": root, "departments": list(depts)}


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
