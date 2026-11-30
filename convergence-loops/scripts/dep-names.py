#!/usr/bin/env python3
"""手順書が名前で呼ぶ pr-review-toolkit のエージェントとコマンドが、相手のプラグインに今も在るかを照合する。

convergence-loops は plugin.json の dependencies で pr-review-toolkit（claude-plugins-official）に版の指定無しで
依存し、/review-loop の手順書は `pr-review-toolkit:<名前>` の形で相手のエージェントとコマンドを呼ぶ。相手が名前を
変えた・消したときに気づく物が無かったので、この台本が手順書の中の名前を全部拾い、相手の置き場の中身と突き合わせる。

版の指定（dependencies の version）で止める道は採らない: 相手の marketplace は相対パスで配り、git のタグを
打っていない（2026-11-30 に `git ls-remote --tags` で 0 本）。この形で範囲を外れると、範囲の外の版が入ったときに
convergence-loops ごと無効になる（https://code.claude.com/docs/en/plugins/dependencies の「How a constraint
resolves against tags」）うえ、同じ版の中の名前の変更は止められない。

使い方:
    python3 dep-names.py --toolkit <pr-review-toolkit の置き場> [調べる置き場 ...]

`--toolkit` は相手のプラグインの根（`agents/`・`commands/`・`skills/` を持つフォルダ）。手元に入っていれば
`~/.claude/plugins/cache/claude-plugins-official/pr-review-toolkit/<版>/`、無ければ
https://github.com/anthropics/claude-plugins-official の `plugins/pr-review-toolkit/` を clone した物を渡す。
調べる置き場を省くと、このプラグインの根（CHANGELOG.md は過去の記録なので除く）を調べる。

終わりの値: 0 = 全部在る ／ 1 = 無い名前が在る ／ 2 = 使い方の誤り（相手の置き場に何も無い、など）。
試験は走らせない数秒の照合で、ネットワークも使わない。
"""
import argparse
import pathlib
import re
import sys

PLUGIN = "pr-review-toolkit"
REF = re.compile(re.escape(PLUGIN) + r":([a-z0-9][a-z0-9-]*)")
ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_NAMES = {"CHANGELOG.md"}   # 過去の版の記録。消えた名前が残っていて正しい
TEXT_SUFFIXES = {".md", ".json", ".py", ".js", ".sh", ".toml", ".yaml", ".yml"}


def frontmatter_name(path):
    """md の頭の frontmatter の name。無ければ None（そのときはファイル名で呼ばれる）"""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            return None
        m = re.match(r"name:\s*['\"]?([^'\"\s]+)", line)
        if m:
            return m.group(1)
    return None


def provided(toolkit):
    """相手のプラグインが出す名前（エージェント・コマンド・スキル）"""
    names = set()
    for sub in ("agents", "commands"):
        for p in (toolkit / sub).glob("*.md"):
            names.add(p.stem)
            names.add(frontmatter_name(p) or p.stem)
    for p in (toolkit / "skills").glob("*/SKILL.md"):
        names.add(p.parent.name)
        names.add(frontmatter_name(p) or p.parent.name)
    return names


def referenced(paths):
    """調べる置き場の中の `pr-review-toolkit:<名前>` を {名前: [ファイル:行]} で集める"""
    refs = {}
    for base in paths:
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        for f in files:
            if f.name in SKIP_NAMES or f.suffix not in TEXT_SUFFIXES or ".git" in f.parts:
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                for m in REF.finditer(line):
                    refs.setdefault(m.group(1), []).append(f"{f}:{n}")
    return refs


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--toolkit", required=True, type=pathlib.Path, help="pr-review-toolkit のプラグインの根")
    ap.add_argument("paths", nargs="*", type=pathlib.Path, help="調べる置き場（省くとこのプラグインの根）")
    a = ap.parse_args()
    have = provided(a.toolkit)
    if not have:
        print(f"{a.toolkit}: agents/・commands/・skills/ に何も無い（{PLUGIN} の根を渡したか確かめる）", file=sys.stderr)
        return 2
    paths = a.paths or [ROOT]
    missing = [p for p in paths if not p.exists()]
    if missing:
        print(f"調べる置き場が無い: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2
    refs = referenced(paths)
    gone = {k: v for k, v in sorted(refs.items()) if k not in have}
    for name, where in gone.items():
        print(f"{PLUGIN}:{name} が相手に無い（呼んでいる所: {', '.join(where)}）")
    print(f"呼んでいる名前 {len(refs)} 件のうち、相手に無い物 {len(gone)} 件（相手が出す名前: {', '.join(sorted(have))}）")
    return 1 if gone else 0


if __name__ == "__main__":
    sys.exit(main())
