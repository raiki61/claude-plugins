#!/usr/bin/env python3
"""workflow（.github/workflows/ の .yml・.yaml）の外の action が、commit の SHA（40 桁）で固定され、行末の注に元のタグを残しているかを見る。

タグ（@v5 など）は action の持ち主が後から別の commit へ付け替えられ、付け替えた中身がこちらの変更なしに CI で走る。GitHub は
「Pinning an action to a full-length commit SHA is currently the only way to use an action as an immutable release.」と書く
（https://docs.github.com/en/actions/reference/security/secure-use#using-third-party-actions）。形は Anthropic の buffa の
scripts/check-action-pins.sh（https://github.com/anthropics/buffa/blob/main/scripts/check-action-pins.sh）と同じで、行末の注
（`# v5.1.0` など）は人が版を読むための物。版を上げるときは、新しいタグの指す commit の SHA と注の両方を書き替える。

行で読む（YAML の読み手は注を捨て、注の版を見られない。機械向けの形が無いので行を読む。docs/standards/machine-readable-values.md の決まり 2）。
見ない物: 同じリポジトリの action（`uses: ./…`）と docker の image（`uses: docker://…`）。
回すのは軽い検査（scripts/light-check.sh）と tests/run.sh の ACTION_PINS_OK。
終わりの値: 0 は全部固定してある、1 は固定していない行が在る（その行を出す）、2 は workflow の置き場が無い。
"""

import pathlib
import re
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([^'\"\s#]+)['\"]?\s*(#.*)?$")
PINNED = re.compile(r"[^@\s]+@[0-9a-f]{40}")
NOTE = re.compile(r"#\s*v?\d+(?:\.\d+)*\S*")


def problem(line):
    """1 行の問題（無い・uses: の行でない・見ない物なら None）。"""
    m = USES.match(line)
    if not m or m.group(1).startswith(("./", "docker://")):
        return None
    ref, note = m.group(1), (m.group(2) or "").strip()
    if not PINNED.fullmatch(ref):
        return f"commit の SHA（40 桁）で固定していない: {ref}"
    if not NOTE.fullmatch(note):
        return f"行末の注に元のタグ（# v1.2.3 など）が無い: {ref}"
    return None


# **チェックそのものを標本で測る**（違反が今 0 件でも、チェックが生きていることを毎回踏む）
_SHA = "a" * 40
assert problem("      - uses: actions/checkout@v5") and problem("        uses: actions/checkout@main") \
    and problem(f"      - uses: actions/checkout@{_SHA}") and problem(f"      - uses: actions/checkout@{_SHA} # 注") \
    and problem(f"      - uses: actions/checkout@{_SHA[:39]} # v5.1.0") and problem('      - uses: "actions/checkout@v5"'), \
    "固定のチェックが、タグ・ブランチ・注の欠け・短い SHA を拾えていない"
assert problem(f"      - uses: actions/checkout@{_SHA} # v5.1.0") is None and problem(f"  uses: astral-sh/setup-uv@{_SHA}  # v10.2.0") is None \
    and problem("      - uses: ./.github/actions/x") is None and problem("      - uses: docker://alpine:3") is None \
    and problem("      # uses: actions/checkout@v5") is None, "固定のチェックが、正しい固定・同じリポジトリの action・注の行まで拾っている"


def main(root):
    wf = root / ".github" / "workflows"
    files = sorted([*wf.glob("*.yml"), *wf.glob("*.yaml")])
    if not files:
        print(f"action-pins: workflow が 1 本も無い（{wf}。置き場の探し方が壊れている）")
        return 2
    bad = [f"{f.relative_to(root).as_posix()}:{n}: {why}" for f in files
           for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if (why := problem(line))]
    if bad:
        print("\n".join(bad))
        print(f"action-pins: 外の action を commit の SHA で固定していない行が {len(bad)} 件（gh api repos/<持ち主>/<名前>/git/ref/tags/<タグ>"
              f" で SHA を引き、`uses: <action>@<SHA> # <タグ>` の形に書く。注釈付きのタグは git/tags/<SHA> の object.sha を使う）")
        return 1
    print("ACTION_PINS_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(pathlib.Path(__file__).resolve().parents[1]))
