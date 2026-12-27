"""herdr のタブバーに使用率を出す設定の部分。tab_bar_right の行を組み、タブバーが呼ぶ版に依らない入口（limits_entry.py）を
limits_dir に写し、写しが元の版とずれていれば直す。使用率の控えの中身（limits.py）や取り直し（limits_probe.py）は持たない。
タブバーから呼ぶ道が引くので、macOS 付属の Python 3.9 でも読める形で書く。
"""

from __future__ import annotations

import os
import pathlib
import shlex
import typing

from kit import filex
import limits_entry
import limits_store

if typing.TYPE_CHECKING:
    from accounttypes import AccountLike
    from collections.abc import Iterable, Sequence
    from _typeshed import StrPath

HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE / "templates" / "herdr-tab-bar.toml"
PICKER = HERE.parent / "hooks" / "run-python.sh"   # Python を選ぶ入口（フックと同じ決まり。Store へ誘う代わりの物を飛ばす）
# herdr-config が limits_dir に写すファイル: 写した先の名前（limits_dir からの相対）→ プラグインのルートからの元の path。
# run-python.sh は同じ置き場の vendor/pick-python.sh（選び方の本体）を読むので、同じ並びのまま一緒に写す。写す順はこの並びで、
# 読まれる側の vendor/pick-python.sh を先に置く（上げた直後に新しい run-python.sh だけが在り、まだ無い本体を読む間を作らない）。
# 本体が hooks/ の直下に在った版（2026-12-08 まで）が写した limits_dir/pick-python.sh は、その版の run-python.sh だけが読む
ENTRY_PARTS = {"limits-entry.py": "dispatch/limits_entry.py", "vendor/pick-python.sh": "hooks/vendor/pick-python.sh",
               "run-python.sh": "hooks/run-python.sh"}
ENTRY_COPIES = {name: HERE.parent / part for name, part in ENTRY_PARTS.items()}

# herdr の tab_bar_right は 16 個まで。アカウントの表示と、取り直しの 1 個
HERDR_MAX_ENTRIES = 16


def herdr_entries(accounts: Sequence[AccountLike], script: str, snapshot_path: StrPath, picker: StrPath = PICKER) -> list[str]:
    """herdr の tab_bar_right に並べる行。使用率の枠のあるアカウントごとに表示を 1 つ、最後に取り直しを 1 つ。"""
    shown = [a for a in accounts if a.limits]
    if len(shown) + 1 > HERDR_MAX_ENTRIES:
        raise ValueError(f"herdr のタブバーに並べられるのは {HERDR_MAX_ENTRIES - 1} アカウントまで（{len(shown)} ある）")
    show, probe = [line for line in TEMPLATE.read_text(encoding="utf-8").splitlines() if line.startswith("{{")]

    def fill(s: str) -> str:
        # 雛形の command は TOML の "…" の中なので、埋める値の \ と " をエスケープする（名前などに混じったとき）
        return shlex.quote(s).replace("\\", "\\\\").replace('"', '\\"')

    def path(p: StrPath) -> str:
        # パスは / 区切りで書く（bash が読む。Windows の \ 区切りは引用符と \\ に化けた。activity.settings と同じ形）
        return fill(pathlib.PurePath(p).as_posix())
    q = {"script": path(script), "accounts": path(snapshot_path), "picker": path(picker)}
    lines = [show.format(name=fill(a.name), **q) for a in shown] + [probe.format(**q)]
    # 組んだ行を TOML として読み直して確かめる（エスケープの漏れで herdr が設定ごと読めなくなるのを、書く前に止める）。
    # herdr-config は設定の TOML を読む道なので 3.11 以上で走る（tomllib はここでだけ読み込む。show・probe は 3.9 でも走る）
    import tomllib
    try:
        got = tomllib.loads("x = [\n" + "\n".join(lines) + "\n]")["x"]
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"herdr のタブバーの行が TOML として読めない（{e}）: {lines}") from e
    if len(got) != len(lines) or not all(isinstance(x, dict) and isinstance(x.get("command"), str) for x in got):
        raise ValueError(f"herdr のタブバーの行が 1 行 1 つの command の表になっていない: {lines}")
    return lines


def shown_accounts(entries: object) -> dict[str, dict[str, object]]:
    """herdr の設定の tab_bar_right の並びのうち、使用率の表示（show）の行の {アカウント: 打ち切りの秒の表}。
    打ち切りのフィールドは、雛形の行の、種類（type）・command・間隔（interval_seconds）のほかの物。"""
    out = {}
    for x in entries if isinstance(entries, list) else ():
        command = x.get("command") if isinstance(x, dict) else None
        try:
            words = shlex.split(command) if isinstance(command, str) else []
        except ValueError:   # 引用符の閉じていない command。使用率の行ではない
            words = []
        if "show" in words[:-1] and any(w.endswith(("/limits-entry.py", "/dispatch/limits.py")) for w in words):
            out[words[words.index("show") + 1]] = {k: v for k, v in x.items() if k not in ("type", "command", "interval_seconds")}
    return out


def copy_entry(limits_dir: StrPath) -> tuple[pathlib.Path, pathlib.Path]:
    """版に依らない入口（ENTRY_COPIES）を limits_dir に写し、(入口, Python を選ぶ入口) のパス。写せなければ OSError。"""
    d = pathlib.Path(limits_dir)
    d.mkdir(parents=True, exist_ok=True)
    for name, src in ENTRY_COPIES.items():
        filex.replace(str(d / name), src.read_text(encoding="utf-8"))
    return d / "limits-entry.py", d / "run-python.sh"


def entry_sources(limits_dir: StrPath) -> dict[str, pathlib.Path]:
    """limits_dir に写した入口の、比べる元: 写した入口が今起動する版（limits_entry.target）の中のファイル。その版が見つからなければ
    この版の中のファイル。版の違う dispatch を打っても同じ元に揃うので、版どうしで写し合わない。"""
    snapshot = pathlib.Path(limits_dir) / limits_store.SNAPSHOT_NAME
    try:
        # 設定のフォルダを書いていないアカウントは、タブバー（herdr）と同じく CLAUDE_CONFIG_DIR の無い既定（~/.claude）で読む。
        # 打った会話のアカウントの CLAUDE_CONFIG_DIR で読むと、アカウントごとに元の版が変わり、写し合う
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        script = limits_entry.target(str(snapshot), env) if snapshot.is_file() else None
    except (OSError, ValueError, AttributeError):
        script = None
    if not script:
        return ENTRY_COPIES
    root = pathlib.Path(script).parent.parent
    return {name: root / part for name, part in ENTRY_PARTS.items()}


def entry_drift(limits_dir: StrPath) -> list[str]:
    """limits_dir に写した入口のうち、元（entry_sources）と中身の違うファイルの名前の並び（写していなければ空）。"""
    d = pathlib.Path(limits_dir)
    out, srcs = [], entry_sources(d)
    copied = _copied(d, srcs)
    for name, src in srcs.items():
        if not copied or not src.is_file():
            continue   # 写していない（herdr-config を打っていない）か、元の版がこのファイルを持たない
        try:
            if (d / name).read_text(encoding="utf-8") != src.read_text(encoding="utf-8"):
                out.append(name)
        except FileNotFoundError:
            out.append(name)   # 前の版で写した後に、入口の組に足された物（vendor/pick-python.sh など）
        except OSError as e:
            out.append(f"{name}（読めない: {e.strerror or e}）")
    return out


def _copied(d: pathlib.Path, srcs: Iterable[str]) -> bool:
    """limits_dir に入口の組を写したことが在るか（どれか 1 つでも在る）。"""
    return any((d / name).exists() for name in srcs)


def sync_entry(limits_dir: StrPath) -> list[str]:
    """limits_dir に写した入口が元（entry_sources）と違えば写し直し、写し直した後も違う物を entry_drift の形で返す。
    入口は版に依らない物で、プラグインを上げるたびに中身だけ変わる。人が herdr-config を打ち直すのを待つと、打つまで注記が出続けた
    （2026-10-19、my_notes のタスク 50f263）。組を 1 つも写していなければ写さない（タブバーに入口を置くかは herdr-config で人が決める）。
    写していれば、組に後から足されたファイルも写す（run-python.sh は vendor/pick-python.sh を読むので、片方だけ新しくすると動かない）。"""
    d = pathlib.Path(limits_dir)
    srcs = entry_sources(d)
    if not _copied(d, srcs):
        return []
    for name, src in srcs.items():
        try:
            text = src.read_text(encoding="utf-8")
            if not (d / name).is_file() or (d / name).read_text(encoding="utf-8") != text:
                filex.replace(str(d / name), text)   # 組に後から足された物（前の版で写した後の vendor/pick-python.sh など）も写す
        except OSError:  # noqa: S112
            continue   # 元の版がこのファイルを持たないか、読めない・書けない。残った違いは entry_drift が言う
    return entry_drift(d)
