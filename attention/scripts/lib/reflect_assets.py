"""/reflect の材料のうち、/insights の控えと持ち物（入れたプラグインのコマンドとスキル・指示のファイル）を読む所
（reflect.py から分けた。分け方は attention/docs/code-layout.md）。
"""

import datetime as dt
import json
import pathlib

import reflect_github  # 作業フォルダのリポジトリ（repo_tops）
import reflect_sessions  # 文の切り詰めとホームの略記（clip・home_short）


# ---- /insights の控えと持ち物 --------------------------------------------------------


def insights(dirs, session_ids):
    facets, reports = [], []
    for d in dirs:
        base = d / "usage-data"
        for sid in session_ids:
            p = base / "facets" / f"{sid}.json"
            if not p.is_file():
                continue
            try:
                f = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):  # noqa: S112 読めない・壊れた JSON のファイルは飛ばす
                continue
            if isinstance(f, dict):
                facets.append({k: f.get(k) for k in ("session_id", "brief_summary", "outcome", "friction_counts",
                                                      "friction_detail", "underlying_goal")})
        found = sorted(base.glob("report*.html"), key=lambda p: p.stat().st_mtime) if base.is_dir() else []
        if found:
            newest = found[-1]
            reports.append({"config_dir": d.name, "path": str(newest),
                            "at": dt.datetime.fromtimestamp(newest.stat().st_mtime).astimezone().isoformat(timespec="minutes")})
    return {"facets": facets, "reports": reports}


def first_line(path):
    """コマンド・スキルの説明（先頭の `---` の間の `description:`）。ファイルが読めなければ読めなかったと、
    説明が書かれていなければないと書いた文を返す（空にすると 2 つが「説明が空」と同じに見える）。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return f"（読めなかった: {type(e).__name__}）"
    about = frontmatter_description(text)
    return reflect_sessions.clip(about, 160) if about is not None else "（説明がない: 先頭の --- の間に description がない）"


def frontmatter_description(text):
    """先頭の `---` の間の `description:` の値。なければ None。

    YAML を読むものが標準ライブラリになく、プラグインは pip のものを持てない（docs/standards/machine-readable-values.md
    の決まり 5）。ここで要るのは説明の 1 項目だけなので、この 1 か所で読む。本文の中の `description:` は拾わない。
    折り返し（`>`・`|`）と、次の行へ続く字下げの値は、続きの行を空白でつないで 1 行にする。"""
    head = _frontmatter_head(text)
    if head is None:
        return None
    for i, line in enumerate(head):
        if line.startswith("description:"):
            return _description_value(line[len("description:"):].strip(), head[i + 1:])
    return None


def _frontmatter_head(text):
    """先頭の `---` と閉じの `---` の間の行。frontmatter でなければ None。"""
    lines = text.lstrip("\ufeff").splitlines()  # 先頭の BOM は frontmatter の --- の前に来る
    if not lines or lines[0].strip() != "---":
        return None
    head = []
    for line in lines[1:]:
        if line.strip() == "---":
            return head
        head.append(line)
    return None  # 閉じの --- がない。frontmatter でない


def _description_value(value, following):
    """`description:` の同じ行の値と、その後の行から、続きの字下げの行をつないだ 1 行の値（外側の引用符は外す）。"""
    rest = []
    for more in following:
        if more[:1] not in (" ", "\t"):
            break
        rest.append(more.strip())
    if value in (">", "|", ">-", "|-", ">+", "|+") or not value:
        value = " ".join(rest)
    elif rest:
        value = " ".join([value, *rest])
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


def assets(dirs, cwds):
    plugins, seen = [], set()
    for d in dirs:
        try:
            installed = json.loads((d / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            installed = {}
        for name, entries in (installed.get("plugins") or {}).items():
            for e in entries if isinstance(entries, list) else []:
                root = pathlib.Path(e.get("installPath") or "")
                # 同じプラグインが入れた範囲（user・project）の数だけ並ぶので、名前で 1 つにする
                if name in seen:
                    continue
                seen.add(name)
                cmds = [{"name": p.stem, "about": first_line(p)} for p in sorted(root.glob("commands/*.md"))]
                skills = [{"name": p.parent.name, "about": first_line(p)} for p in sorted(root.glob("skills/*/SKILL.md"))]
                plugins.append({"plugin": name, "version": e.get("version"), "commands": cmds, "skills": skills})
    files = [str(d / "CLAUDE.md") for d in dirs if (d / "CLAUDE.md").is_file()]
    for top in reflect_github.repo_tops(cwds).values():
        files += [str(pathlib.Path(top) / n) for n in ("CLAUDE.md", "AGENTS.md") if (pathlib.Path(top) / n).is_file()]
    return {"plugins": plugins, "instructions": [reflect_sessions.home_short(f) for f in files]}
