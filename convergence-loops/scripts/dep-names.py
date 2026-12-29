#!/usr/bin/env python3
"""手順書が名前で呼ぶ pr-review-toolkit のエージェントとコマンドが、相手のプラグインに今も在るかを照合する。

convergence-loops は plugin.json の dependencies で pr-review-toolkit（claude-plugins-official）に版の指定無しで
依存し、/review-loop の手順書は `pr-review-toolkit:<名前>` の形で相手のエージェントとコマンドを呼ぶ。相手が名前を
変えた・消したときに気づく物が無かったので、この台本が手順書の中の名前を全部拾い、相手の置き場の中身と突き合わせる。

版の指定（dependencies の version）で止める道は採らない: 相手の marketplace は相対パスで配り、git のタグを
打っていない（2026-11-30 に `git ls-remote --tags` で 0 本）。この形で版の範囲を書くと、範囲の外の版が入ったときに
convergence-loops ごと無効になる（https://code.claude.com/docs/en/plugins/dependencies の「How a constraint
resolves against tags」）うえ、同じ版の中の名前の変更は止められない。

使い方:
    python3 dep-names.py --toolkit <pr-review-toolkit の置き場>

`--toolkit` は相手のプラグインのルート（`agents/`・`commands/`・`skills/` を持つフォルダ）。ローカルに入っていれば
`~/.claude/plugins/cache/claude-plugins-official/pr-review-toolkit/<版>/`（`CLAUDE_CONFIG_DIR` を設定しているなら
その下の `plugins/cache/...`）、無ければ
https://github.com/anthropics/claude-plugins-official の `plugins/pr-review-toolkit/` を clone した物を渡す。
名前を拾うのは、このプラグインのルートの中の全部。CHANGELOG.md は過去の記録なので、在れば除く。

終わりの値: 0 = 全部在る ／ 1 = 無い名前が在る ／ 2 = 照合できなかった（相手の置き場に何も無い・呼んでいる名前が
1 件も見つからない・ファイルが読めない）。
試験は走らせない数秒の照合で、ネットワークも使わない。
"""
import argparse
import pathlib
import re
import sys

# 検証器と同じく、自分の在り処から明示でパスに足して、隣の下回りを読む。
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cli_base import InputError, utf8_output  # noqa: E402

PLUGIN = "pr-review-toolkit"
REF = re.compile(re.escape(PLUGIN) + r":([a-z0-9][a-z0-9-]*)")
ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_NAMES = {"CHANGELOG.md"}   # 過去の版の記録。消えた名前が残っていて正しい
TEXT_SUFFIXES = {".md", ".json", ".py", ".js", ".sh", ".toml", ".yaml", ".yml"}


def read_lines(path: pathlib.Path) -> list[str]:
    """ファイルの行。UTF-8 で読み、読めないバイトは置き換える（照合するのは ASCII の名前だけ）。開けなければ InputError"""
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        raise InputError(f"{path}: 読めない（{e}）") from e


def frontmatter_name(path: pathlib.Path) -> str | None:
    """md の頭の frontmatter の name。frontmatter が無い・閉じの --- が無い・name が無いなら None"""
    lines = read_lines(path)
    if not lines or lines[0].strip() != "---":
        return None
    name = None
    for line in lines[1:]:
        if line.strip() == "---":
            return name
        m = re.match(r"name:\s*['\"]?([^'\"\s]+)", line)
        if m and name is None:
            name = m.group(1)
    return None


def provided(toolkit: pathlib.Path) -> set[str]:
    """相手のプラグインが出す呼び名。エージェントとスキルは frontmatter の name（無ければファイル名・フォルダ名）、
    コマンドはファイル名。name だけを変えてファイル名を残す改名を見逃さないよう、両方は足さない"""
    names = {p.stem for p in (toolkit / "commands").glob("*.md")}
    names |= {frontmatter_name(p) or p.stem for p in (toolkit / "agents").glob("*.md")}
    names |= {frontmatter_name(p) or p.parent.name for p in (toolkit / "skills").glob("*/SKILL.md")}
    return names


def referenced() -> dict[str, list[str]]:
    """このプラグインの中の `pr-review-toolkit:<名前>` を {名前: [ファイル:行]} で集める"""
    refs: dict[str, list[str]] = {}
    for f in sorted(ROOT.rglob("*")):
        if f.name in SKIP_NAMES or f.suffix not in TEXT_SUFFIXES or ".git" in f.parts or not f.is_file():
            continue
        for n, line in enumerate(read_lines(f), 1):
            for m in REF.finditer(line):
                refs.setdefault(m.group(1), []).append(f"{f}:{n}")
    return refs


def main() -> int:
    # 照合できない入力（終わりの値 2）は、InputError をここ 1 か所で受けて、訳を標準エラーに出して終わる
    utf8_output()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--toolkit", required=True, type=pathlib.Path, help="pr-review-toolkit のプラグインのルート")
    try:
        return compare(ap.parse_args().toolkit)
    except InputError as e:
        print(e, file=sys.stderr)
        return 2


def compare(toolkit: pathlib.Path) -> int:
    """相手が出す名前と、このプラグインが呼んでいる名前を照合して、終わりの値（0 か 1）を返す。照合できなければ InputError"""
    have = provided(toolkit)
    if not have:
        raise InputError(f"{toolkit}: agents/・commands/・skills/ に何も無い（{PLUGIN} のルートを渡したか確かめる）")
    refs = referenced()
    if not refs:
        raise InputError(f"{PLUGIN}:<名前> の形が 1 件も見つからない（調べた置き場: {ROOT}）。照合していないので 0 にしない")
    gone = {k: v for k, v in sorted(refs.items()) if k not in have}
    for name, where in gone.items():
        print(f"{PLUGIN}:{name} が相手に無い（呼んでいる所: {', '.join(where)}）")
    print(f"呼んでいる名前 {len(refs)} 件のうち、相手に無い物 {len(gone)} 件（相手が出す名前: {', '.join(sorted(have))}）")
    return 1 if gone else 0


if __name__ == "__main__":
    sys.exit(main())
