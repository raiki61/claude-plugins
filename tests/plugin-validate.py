#!/usr/bin/env python3
"""配る形の標準（docs/standards/plugin-manifest.md）を CI で守らせる。

公式の検査 `claude plugin validate <ルート> --json` を回して JSON を読み、決まり 1（対象のプラグインの誤り・警告・助言を 0 にする）を見る。
ただし plugin.json に version が無い警告は、受け入れる警告（ACCEPTED_WARNINGS）として数えない。版は commit の SHA に任せ、
plugin.json に version を書かない決め（docs/adr/0078-plugin-version-is-commit-sha.md の決定 1）を採ったので、この警告は消せない。
公式の検査は `--strict` で警告を失敗にできるが、助言（README の入れ方の行など）は `--strict` でも 0 で終わる（2.1.332 で実測）うえ、
外す一覧（EXEMPT）の物の警告も失敗にするので、終了の値でなく JSON の中身で判じる。
公式の検査が見ない、このリポジトリだけの決まり（決まり 2〜4 のうち公式の検査と重ならない所）は、下の手書きのチェックで見る:
- 決まり 2: author.name が marketplace の owner.name と同じ（公式の検査は author の欠けと形の違いだけを見て、名前は見ない）
- 決まり 3: marketplace の項目が description・version を持たない（公式の検査は、項目の version が plugin.json と食い違うときだけ警告し、
  同じ値や description は見ない）。plugin.json の description が空白だけでない（公式の検査は欠けだけを見る）
- 決まり 4: README に、この marketplace を足す行と `<名前>@<marketplace>` で入れる行が在る（公式の検査は、名前を入れる行が在るかだけを
  見て、marketplace を足す行も、どの marketplace から入れるかも見ない。README が無いときも助言を出さない）

標準の対象の外の物（docs/standards/README.md の「対象」）は EXEMPT に載せ、公式の検査の警告・助言と手書きのチェックの両方から外す。
載せた物が標準を満たしたら赤で知らせるので、EXEMPT から消す（残すと、後で崩れても見えない）。公式の検査の誤りは外さない
（誤りの在る marketplace は読み込めない）。

使い方: python3 tests/plugin-validate.py（リポジトリのどこからでも。PATH に claude が要る。CI は test.yml の validate の job が入れる）
"""
from __future__ import annotations

import dataclasses
import json
import pathlib
import re
import shutil
import subprocess
import sys
import typing
from collections.abc import Mapping, Sequence

from marketplace_plugins import Entry, Market, read_market

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = "raiki61/claude-plugins"   # README で marketplace を足す行の宛先（標準の決まり 4 の例）
# 標準の対象から外す物（docs/standards/README.md の「対象」）。今は無い（最後の works は 2026-12-09 にプラグインごと消した）
EXEMPT: set[str] = set()
# 受け入れる公式の検査の警告（path の終わり, message の頭）。version の無い plugin.json の警告は、版を commit の SHA に任せる決め
# （docs/adr/0078-plugin-version-is-commit-sha.md の決定 1）の結果なので数えない（版を消した後の CI の run 47609325835 で赤になった）
ACCEPTED_WARNINGS = [("plugin.json → version", "No version specified")]


class Gap(typing.NamedTuple):
    """標準との食い違い 1 件。"""

    name: str | None   # プラグインの名前。どのプラグインの物でもなければ None
    kind: str          # error・warning・advice（公式の検査）か repo（このリポジトリの決まり）
    text: str


@dataclasses.dataclass(frozen=True)
class Notice:
    """公式の検査が出す誤り・警告・助言の 1 件。where は path（助言は file）で、フィールドが無ければ None。"""

    where: str | None
    message: str | None


def _notices(rows: Sequence[Mapping[str, typing.Any]] | None, where: str = "path") -> tuple[Notice, ...]:
    return tuple(Notice(x.get(where), x.get("message")) for x in rows or ())


@dataclasses.dataclass(frozen=True)
class Report:
    """公式の検査 claude plugin validate --json の結果。"""

    success: bool
    errors: tuple[Notice, ...]
    warnings: tuple[Notice, ...]
    advice: tuple[Notice, ...]

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> Report:
        manifest = raw.get("manifest") or {}
        return cls(bool(raw.get("success")), _notices(manifest.get("errors")), _notices(manifest.get("warnings")), _notices(raw.get("advice"), "file"))


@dataclasses.dataclass(frozen=True)
class PluginJson:
    """plugin.json のうち、このチェックが見るフィールド。無いか形の違う物は None（欠けと形の違いは公式の検査が見る）。"""

    description: str | None
    author: str | None   # author.name

    @classmethod
    def of(cls, raw: Mapping[str, typing.Any]) -> PluginJson:
        text, author = raw.get("description"), raw.get("author")
        name = author.get("name") if isinstance(author, dict) else None
        return cls(text if isinstance(text, str) else None, name if isinstance(name, str) else None)


def accepted(w: Notice) -> bool:
    """公式の検査の警告 w が、受け入れる警告（ACCEPTED_WARNINGS）に当たるか。"""
    path, msg = w.where or "", w.message or ""
    return any(path.endswith(p) and msg.startswith(m) for p, m in ACCEPTED_WARNINGS)


def official_gaps(report: Report, plugins: Sequence[Entry], root: pathlib.Path) -> list[Gap]:
    """公式の検査の結果 report の、誤り・警告・助言の並び。

    受け入れる警告（ACCEPTED_WARNINGS）は返さない。plugins は marketplace.json の plugins の並び。警告の path の頭の plugins[<番号>] と、助言の file の置き場から、どのプラグインの物かを引く。
    どのプラグインの物でもない物（marketplace の誤り・警告）は名前を None にする。誤りは名前を引かない（外す一覧でも外さない）。
    """
    errors = report.errors
    if not report.success and not errors:
        errors = (Notice("", "success が false（誤りの一覧は空）"),)
    out = [Gap(None, "error", f"誤り {e.where}: {e.message}") for e in errors]
    for w in report.warnings:
        if accepted(w):
            continue
        m = re.match(r"plugins\[(\d+)\]", w.where or "")
        name = plugins[int(m.group(1))].name if m and int(m.group(1)) < len(plugins) else None
        out.append(Gap(name, "warning", f"警告 {w.where}: {w.message}"))
    dirs = {(root/p.folder).resolve(): p.name for p in plugins if p.folder is not None}
    for a in report.advice:
        f = (root/(a.where or "")).resolve()   # 相対のパスはルートから引く（絶対のパスは root/ を付けても変わらない）
        name = next((n for d, n in dirs.items() if f.is_relative_to(d)), None)
        out.append(Gap(name, "advice", f"助言 {a.where}: {a.message}"))
    return out


def entry_gap(entry: Entry) -> str | None:
    """marketplace の項目が、説明か版を自分で持つ理由（無ければ None）。決まり 3。"""
    return f"項目が {'・'.join(entry.held)} を持つ（plugin.json の 1 か所に書く）" if entry.held else None


def manifest_gap(d: PluginJson) -> str | None:
    """plugin.json の説明が空白だけの理由（そうでなければ None）。欠けは公式の検査が警告する。決まり 3。"""
    return "plugin.json の description が空白だけ" if d.description is not None and not d.description.strip() else None


def author_gap(d: PluginJson, owner: str) -> str | None:
    """plugin.json の作者の名前が owner と違う理由（同じか、欠け・形の違いなら None。欠けと形の違いは公式の検査が見る）。決まり 2。"""
    return f"author.name が {d.author!r}（marketplace の owner.name {owner!r} と揃える）" if d.author and d.author != owner else None


def install_gap(name: str, mk_name: str, text: str) -> str | None:
    """README の本文 text に、入れ方の 2 行の欠け（揃えば None）。/plugin の形とシェルの形の両方を認める。決まり 4。"""
    lines = [
        ("marketplace を足す行", rf"(?<![\w./-])(?:/plugin|claude\s+plugin)\s+marketplace\s+add\s+{re.escape(REPO)}(?![\w./-])"),
        (f"{name}@{mk_name} で入れる行", rf"(?<![\w./-])(?:/plugin|claude\s+plugin)\s+install\s+{re.escape(name)}@{re.escape(mk_name)}(?![\w.@-])"),
    ]
    miss = [what for what, pat in lines if not re.search(pat, text)]
    return f"README に {'・'.join(miss)} が無い" if miss else None


def _kinds(report: Mapping[str, typing.Any], plugins: Sequence[Entry]) -> list[tuple[str | None, str]]:
    """自己検査の手伝い: 公式の検査の JSON report から取れた食い違いの (名前, 種別) の並び。"""
    return [(g.name, g.kind) for g in official_gaps(Report.of(report), plugins, pathlib.Path("/r"))]


def _check_official() -> None:
    """公式の検査の JSON の読み取りを標本で測る。"""
    pl = [Entry.of({"name": "a", "source": "./a"}), Entry.of({"name": "w", "source": "./w"})]
    got = _kinds({"success": False,
                  "manifest": {"errors": [{"path": "owner", "message": "m"}],
                               "warnings": [{"path": "plugins[1] plugin.json → author", "message": "m"},
                                            {"path": "plugins", "message": "m"}, {"path": "plugins[9] x", "message": "m"}]},
                  "advice": [{"file": "/r/a/README.md", "message": "m"}, {"file": "/elsewhere/README.md", "message": "m"}]}, pl)
    assert got == [(None, "error"), ("w", "warning"), (None, "warning"), (None, "warning"), ("a", "advice"), (None, "advice")], f"公式の検査の読み取りが、誤り・警告・助言をプラグインへ割り当て損ねている: {got}"
    assert _kinds({"success": False, "manifest": {}}, pl) == [(None, "error")], \
        "公式の検査の読み取りが、誤りの一覧の無い失敗を見落としている"
    assert _kinds({"success": True, "manifest": {"errors": [], "warnings": []}, "advice": []}, pl) == [], \
        "公式の検査の読み取りが、何も無い結果から何かを拾っている"
    ver = {"path": "plugins[0] plugin.json → version", "message": "No version specified. Consider adding a version"}
    assert _kinds({"success": True, "manifest": {"warnings": [ver]}}, pl) == [], \
        "公式の検査の読み取りが、受け入れる version の無い警告を拾っている"
    assert _kinds({"success": True, "manifest": {"warnings": [
        {**ver, "message": "Invalid version"}, {**ver, "path": "plugins[0] plugin.json → author"}]}}, pl) == \
        [("a", "warning"), ("a", "warning")], "公式の検査の読み取りが、version の無い警告と違う警告まで捨てている"
    ext = [*pl, Entry.of({"name": "g", "source": {"source": "github", "repo": "o/g"}})]
    assert _kinds({"success": True, "manifest": {"warnings": [{"path": "plugins[2] x", "message": "m"}]},
                   "advice": [{"file": "/r/a/README.md", "message": "m"}]}, ext) == \
        [("g", "warning"), ("a", "advice")], "公式の検査の読み取りが、ほかのリポジトリを指す項目の在る一覧で割り当てを損ねている"


def self_check() -> None:
    """**チェックそのものを標本で測る**（違反が今 0 件でも、チェックが生きていることを毎回踏む）。"""
    _check_official()
    assert entry_gap(Entry.of({"name": "a", "source": "./a", "description": "x"})) and entry_gap(Entry.of({"name": "a", "source": "./a", "version": "1.0.0"})), \
        "配る形のチェックが、項目の説明・版を拾えていない"
    assert entry_gap(Entry.of({"name": "a", "source": "./a", "strict": False})) is None, "配る形のチェックが、説明の無い項目まで拾っている"
    assert Entry.of({"name": "a", "source": "./a"}).folder == "./a" and Entry.of({"name": "g", "source": {"source": "github", "repo": "o/g"}}).folder is None, \
        "配る形のチェックが、このリポジトリの中の項目とほかのリポジトリを指す項目を見分けられていない"
    blank, filled, none = (manifest_gap(PluginJson.of(d)) for d in ({"description": " "}, {"description": "x"}, {}))
    assert blank and filled is None and none is None, "配る形のチェックが、plugin.json の空白だけの説明を見分けられていない"
    assert author_gap(PluginJson.of({"author": {"name": "x"}}), "o"), "配る形のチェックが、別の名前の作者を拾えていない"
    assert author_gap(PluginJson.of({"author": {"name": "o", "email": "e"}}), "o") is None and author_gap(PluginJson.of({}), "o") is None, \
        "配る形のチェックが、正しい作者か、公式の検査が見る欠けまで拾っている"
    ok_slash = f"```\n/plugin marketplace add {REPO}\n/plugin install g@m\n```\n"
    ok_shell = f"1. 足す\n   claude plugin marketplace add {REPO}\n   claude  plugin install g@m\n"
    assert install_gap("g", "m", ok_slash) is None and install_gap("g", "m", ok_shell) is None, \
        "配る形のチェックが、/plugin の形かシェルの形の正しい入れ方まで拾っている"
    assert all(install_gap("g", "m", t) for t in (
        "", "/plugin install g@m\n", f"/plugin marketplace add {REPO}\n",
        f"/plugin marketplace add {REPO}\n/plugin install gx@m\n", f"/plugin marketplace add {REPO}\n/plugin install g@mx\n",
        f"/plugin marketplace add {REPO}\n/plugin install h@m\n", f"/plugin marketplace add {REPO}x\n/plugin install g@m\n",
        f"/plugin marketplace add {REPO}\nfoo/plugin install g@m\n", f"claude plugin marketplace add {REPO}\nx-claude plugin install g@m\n")), \
        "配る形のチェックが、入れ方の行の欠け・別の名前・別の marketplace を拾えていない"


def official_report(claude: str) -> Report:
    """公式の検査 claude plugin validate の結果。JSON でなければ、出力を添えて 1 で終わる。"""
    run = subprocess.run([claude, "plugin", "validate", str(ROOT), "--json"], capture_output=True, text=True, encoding="utf-8")
    try:
        return Report.of(json.loads(run.stdout))
    except json.JSONDecodeError:
        sys.exit(f"公式の検査の出力が JSON でない（終了の値 {run.returncode}）:\n{run.stdout}{run.stderr}")


def repo_gaps(entry: Entry, mk: Market) -> list[str]:
    """marketplace.json(mk)の項目 entry の、このリポジトリの決まりの欠けの並び。

    ほかのリポジトリを指す項目（folder が None。arsenal）は、ファイルがこのリポジトリに無いので、決まり 2〜4 の手書きのチェックで見ない。
    その物の形はその物のリポジトリが守る（標準の「対象」）。項目そのもの（決まり 3 の description・version）は見る。
    """
    found = [entry_gap(entry)]
    if entry.folder is not None:
        sub = ROOT/entry.folder
        d = PluginJson.of(json.loads((sub/".claude-plugin/plugin.json").read_text(encoding="utf-8")))
        readme = sub/"README.md"
        text = readme.read_text(encoding="utf-8") if readme.is_file() else ""
        found += [manifest_gap(d), author_gap(d, mk.owner), install_gap(entry.name, mk.name, text)]
    return [g for g in found if g]


def main() -> int:
    self_check()
    claude = shutil.which("claude")
    if not claude:
        print("PATH に claude（Claude Code）が無い。CI は test.yml の validate の job が入れる", file=sys.stderr)
        return 2
    report = official_report(claude)
    mk = read_market(ROOT)
    listed = {p.name: p for p in mk.entries}
    assert EXEMPT <= set(listed), f"外す物 {sorted(EXEMPT - set(listed))} が marketplace.json に無い（外す一覧から消す）"
    gaps = official_gaps(report, mk.entries, ROOT)
    gaps += [Gap(name, "repo", g) for name, entry in sorted(listed.items()) for g in repo_gaps(entry, mk)]
    bad = [f"{name or 'marketplace'}: {g}（docs/standards/plugin-manifest.md）"
           for name, kind, g in gaps if name not in EXEMPT or kind == "error"]
    # 外した物が標準を満たしたら、外す一覧に残る理由が無い
    bad += [f"{n} は配る形の標準を満たしたので、外す一覧 EXEMPT から消す" for n in sorted(EXEMPT - {n for n, _, _ in gaps})]
    if bad:
        print("\n".join(bad), file=sys.stderr)
        return 1
    print("PLUGIN_VALIDATE_OK", len(set(listed) - EXEMPT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
