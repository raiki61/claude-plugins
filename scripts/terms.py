#!/usr/bin/env python3
"""リポジトリの文に、IT の定着語でない言い方が増えていないかを確かめる。

語の一覧と見つけ方は works-dispatch/dispatch/terms.py（持ち主の CLAUDE.md の「日本語は IT 業界の定着語を使う」を守らせる辞書）。
まだ直していないファイルがあるので、ファイルごとの件数を基準（scripts/terms-baseline.json）に控え、基準より増えたら止める。
減ったときも、基準を書き直すまで止める（減った分をそのまま残すと、後で同じ数まで増やせてしまう。betterer の CI の回と同じ
考え: https://phenomnomnominal.github.io/betterer/docs/running-betterer ）。

見ないもの: ADR（docs/adr/）・日付の付いた記録
（docs/specs・docs/trials などの 2026-… のファイル）と組織の改善の台帳（docs/reform/ledger.md）は当時の言葉の記録なので書き換えない、写しの部品（vendor/）、
辞書そのもの。

使い方:
    python3 scripts/terms.py            # 確かめる（会社の形 .claude/company.toml の [land] の check が呼ぶ）
    python3 scripts/terms.py --update   # 今の件数を基準に書く（直してファイルの件数が減ったとき）
    python3 scripts/terms.py --list <パス>...  # そのファイルの当たった行を出す（直すときは works-dispatch/dispatch/terms.py --fix）

終了コード: 0 = 基準どおり / 1 = 基準と違う・読めないファイルが在る
"""
import importlib.util
import json
import pathlib
import re
import sys
from collections.abc import Iterable, Mapping

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))   # 試験は importlib でこのファイルを読むので、隣を探せるようにする
import repofiles  # noqa: E402

BASELINE = ROOT / "scripts" / "terms-baseline.json"
_spec = importlib.util.spec_from_file_location("terms", ROOT / "works-dispatch" / "dispatch" / "terms.py")
if _spec is None or _spec.loader is None:
    raise ImportError("works-dispatch/dispatch/terms.py を読めない")
terms = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(terms)

SUFFIXES = (".md", ".py", ".toml", ".sh", ".json", ".yaml", ".yml", ".html", ".js")
SKIPPED = re.compile(r"(^|/)docs/adr/|(^|/)vendor/|/20\d\d-\d\d-\d\d[^/]*$|^docs/reform/ledger\.md$"
                     r"|^works-dispatch/dispatch/terms\.py$|^works-dispatch/dispatch/tests/test_terms\.py$|^scripts/terms")


def targets() -> list[str]:
    """見るファイルのパス（git の追っているファイルのうち、SUFFIXES で終わり SKIPPED に当たらない物）。"""
    return [x for x in repofiles.listed(ROOT, SUFFIXES) if not SKIPPED.search(x)]


def counts() -> tuple[dict[str, int], list[tuple[str, Exception]]]:
    """(ファイルごとの件数, 読めなかった [(パス, 訳)])。読めない物を 0 件と数えると、増えたかを確かめずに通してしまう。"""
    out: dict[str, int] = {}
    unread: list[tuple[str, Exception]] = []
    for path in targets():
        try:
            n = len(terms.text_problems((ROOT / path).read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as e:
            unread.append((path, e))
            continue
        if n:
            out[path] = n
    return out, unread


def show(paths: Iterable[str]) -> int:
    """ファイルの当たった行を出す（--list）。"""
    for p in paths:
        for n, found, expected in terms.text_problems((ROOT / p).read_text(encoding="utf-8")):
            print(f"{p}:{n}: {terms.describe(found, expected)}")
    return 0


def update(now: Mapping[str, int]) -> int:
    """今の件数を基準に書く（--update）。"""
    BASELINE.write_text(json.dumps(now, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"基準を書いた: {len(now)} ファイル・{sum(now.values())} 件")
    return 0


def compare(now: Mapping[str, int], base: Mapping[str, int]) -> list[str]:
    """今の件数と基準が違うファイルの、人に見せる行の並び（増えた物、減った物の順）。"""
    more = [f"増えた: {p}（基準 {base.get(p, 0)} 件 → {n} 件）。python3 scripts/terms.py --list {p} で行を見て、"
            f"python3 works-dispatch/dispatch/terms.py --fix {p} で直す" for p, n in now.items() if n > base.get(p, 0)]
    less = [f"減った: {p}（基準 {n} 件 → {now.get(p, 0)} 件）。python3 scripts/terms.py --update で基準を書き直して commit する"
            for p, n in base.items() if now.get(p, 0) < n]
    return more + less


def main(argv: list[str]) -> int:
    if argv[:1] == ["--list"]:
        return show(argv[1:])
    now, unread = counts()
    for p, e in unread:
        print(f"読めない: {p}（{type(e).__name__}: {e}）。件数を数えられないので止める")
    if unread:
        return 1
    if argv[:1] == ["--update"]:
        return update(now)
    differs = compare(now, json.loads(BASELINE.read_text(encoding="utf-8")))
    if differs:
        print("\n".join(differs))
        return 1
    print(f"TERMS_OK 基準どおり（{len(now)} ファイル・{sum(now.values())} 件が直し待ち）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
