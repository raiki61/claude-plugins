"""今入っている版の dispatch.py へ乗り換える。

タスクの行と結果報告の返し方は、送った側の dispatch.py のパス（プラグインの版の置き場 cache/<マーケット>/<プラグイン>/<版>/ の中）を
そのまま書く（RUN）。プラグインを上げた後も、Claude Code は前の版の置き場を 14 日残すので、部署がその字で打つと古い版が
動く。古い版は新しい版で足した決まり（会社の形の [[land.after]] など）を知らずに黙って飛ばす（2026-10-17、0.25.0 を入れた
--land を 0.23.0 の dispatch.py で打ち、配布の合図が走らなかった）。

版の置き場の中で動いていて、Claude Code の入れた物の控え（打った会話のアカウントの物があればそれ、無ければ置き場のルートの
installed_plugins.json）が、このプラグインの今の置き場を別の所と言っていれば、そちらの dispatch.py を同じ引数で起動して、その終了の値で終わる。控えを読めない・置き場の外（リポジトリの
checkout など）・乗り換えた先から起動された（HOPPED）ときは乗り換えない。置き場の中なのに控えの形が違って探せないときは、
その訳を標準エラーに出してから、そのまま動く（壊れの見つけ方の標準 docs/standards/breakage-detection.md の決まり 3）。

このプラグインの版を読む plugin_version も置く（同じ置き場の読み方。orders と board に在った同じ処理を寄せた。タスク 4f1797）。
ほかのプラグイン（tiers・rent-or-buy）の入口を探す plugin_bin も置く（同じ控えの読み方。tierx と rentx に在った同じ処理を寄せた。タスク 8a91a7）。
動いているこの版の dispatch.py のパス DISPATCH_PY と、それを打つコマンドの字 RUN もここの 1 か所に置く（roster・wake_spawn・role_hook に同じ 2 行が在った。タスク a54539）。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import typing

from kit import procx
from kit.outcome import Refused

if typing.TYPE_CHECKING:
    from accounttypes import InstallEntry
    from collections.abc import Mapping, Sequence
    from _typeshed import StrPath

HOPPED = "WORKS_DISPATCH_HOPPED"   # 乗り換えた先の印（行ったり来たりを止める）
RECORD = "installed_plugins.json"   # 置き場のルート（<設定のフォルダ>/plugins）の、入れた物の控え
DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")
# 部署に「この字で返せ」と渡す dispatch.py の起動コマンド。今動いている Python で、パスは / 区切りで引用符を付ける
# （Windows の Claude Code の Bash のツールは Git Bash で、\ と空白のパスがそのままでは崩れ、python3 が無いこともある）
RUN = procx.command_text((sys.executable, DISPATCH_PY))


def plugin_version(root: StrPath | None = None) -> str | None:
    """この works-dispatch の版（タスクの行・結果報告・ボードの版。orders と board に在った同じ読み方を 1 か所に寄せた。タスク 4f1797）。plugin.json に version が在ればそれ、無ければ入った置き場のフォルダの名前（Claude Code は version の無い
    プラグインを commit の SHA で版を付け、~/.claude/plugins/cache/<マーケット>/<プラグイン>/<版> に置く。
    https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version ）。どちらも無ければ None（作業場から直に動かすとき）。
    ゲート（deliver_check・ask_check）に JSON の version で渡す。表示にだけ使う値で、SHA は大小を比べられないので版の下限の確かめには使えない
    （claude-plugins の docs/adr/0078-plugin-version-is-commit-sha.md）。"""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    try:
        got = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        got = None
    if got:
        return typing.cast("str", got)   # plugin.json の version は字（Claude Code の決まり）
    return root.name if root.parent.parent.parent.name == "cache" else None


def entries_of(record: StrPath, key: str) -> list[InstallEntry]:
    """入れた物の控え record の key（<プラグイン>@<マーケット>）の、installPath の有る物の並び。同じプラグインを user と project の
    両方に入れていれば、アカウント全体に効く user の物を先にする。控えが読めない・形が違えば OSError・ValueError・AttributeError。"""
    with open(record, encoding="utf-8") as f:
        got = (json.load(f).get("plugins") or {}).get(key) or []
    # isinstance と installPath の有無を確かめた項目を、読む形として扱う
    entries = [typing.cast("InstallEntry", e) for e in (got if isinstance(got, list) else [got]) if isinstance(e, dict) and e.get("installPath")]
    return sorted(entries, key=lambda e: e.get("scope") != "user")


def plugin_bin(name: str, root: StrPath) -> str | None:
    """root（このプラグインのルート）から見た、ほかのプラグイン name の入口 bin/<name> のパス（無ければ None）。探す順:
    1. リポジトリの checkout の隣の <name>/bin/<name>（試験・開発）
    2. root が置き場（<設定のフォルダ>/plugins/cache/<マーケット>/<プラグイン>/<版>）なら、入れた物の控えが指す、同じマーケットの
       name の置き場の bin/<name>（控えが読めなければ None）
    tierx（tiers）と rentx（rent-or-buy）が使う。tierx は前に PATH を、後に置き場のフォルダの時刻を足して探す（tierx.locate）。"""
    root = pathlib.Path(root)
    sibling = root.parent / name / "bin" / name
    if sibling.is_file():
        return str(sibling)
    if len(root.parts) < 5 or root.parts[-4] != "cache":
        return None
    try:
        entries = entries_of(root.parents[3] / RECORD, f"{name}@{root.parts[-3]}")
    except (OSError, ValueError, AttributeError):
        return None
    return next((str(p) for p in (pathlib.Path(e["installPath"]) / "bin" / name for e in entries) if p.is_file()), None)


def _same(a: StrPath, b: StrPath) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _caller_entries(env: Mapping[str, str], root: pathlib.Path, key: str) -> tuple[pathlib.Path, list[InstallEntry]] | None:
    """打った会話のアカウント（環境変数 CLAUDE_CONFIG_DIR。Claude Code の設定のフォルダ）が script の置き場のアカウント（root の親）と違えば、
    そのアカウントの入れた物の控えと key の物の並び (控え, 並び)。同じアカウント・変数が無い・控えが読めない・key が無いときは None
    （script のアカウントの控えで探す）。"""
    cfg = env.get("CLAUDE_CONFIG_DIR")
    if not cfg or _same(os.path.join(cfg, "plugins"), root):
        return None
    record = pathlib.Path(cfg) / "plugins" / RECORD
    try:
        entries = entries_of(record, key)
    except (OSError, ValueError, AttributeError):
        return None
    return (record, entries) if entries else None


def _entries_for(env: Mapping[str, str], root: pathlib.Path, key: str) -> tuple[pathlib.Path, list[InstallEntry]] | Refused:
    """key のプラグインの入れた物の (控え, 並び)。読めないか無ければ訳。打った会話のアカウントの控えを先に、無ければ root（script の置き場の
    アカウント）の控えを読む。"""
    mine = _caller_entries(env, root, key)
    if mine:
        return mine
    record = root / RECORD
    try:
        entries = entries_of(record, key)
    except (OSError, ValueError, AttributeError) as e:
        return Refused(f"入れた物の控え {record} が読めない（{e}）")
    return (record, entries) if entries else Refused(f"入れた物の控え {record} に {key} の installPath が無い")


def _odd_place(here: pathlib.Path) -> Refused | None:
    """版の置き場の形でない here がプラグインの置き場の中なら、乗り換えられない訳。置き場の外なら None。"""
    if "cache" in here.parts and "plugins" in here.parts:
        return Refused(f"{here} はプラグインの置き場の中だが、<設定のフォルダ>/plugins/cache/<マーケット>/<プラグイン>/<版>/ の形でない")
    return None


def look(script: StrPath, env: Mapping[str, str] = os.environ) -> str | Refused | None:
    """script の代わりに起動する dispatch.py のパス。乗り換えないのが正しい（今の版・置き場の外・乗り換えた先）なら None。版の置き場の中なのに控えの形が思っていたのと違って乗り換えられなければ、
    訳を返す（黙って前の版のまま動くと、新しい版の決まりを飛ばしても誰も気づかない）。
    控えは、打った会話のアカウント（CLAUDE_CONFIG_DIR）にこのプラグインが入っていればその物を先に読む。別のアカウントの会話が書いた
    コマンドの字（ほかのアカウントの置き場のパス）を打っても、打った会話のアカウントに今入っている版で動く（2026-12-17、p1 の会話が渡した
    p1 の置き場のパスを、p3 の窓口が打った。タスク 0e4a5d）。"""
    if env.get(HOPPED):
        return None
    here = pathlib.Path(script).resolve()
    if len(here.parents) < 6 or here.parents[4].name != "cache":
        return _odd_place(here)
    version_dir, plugin, market, root = here.parents[1], here.parents[2].name, here.parents[3].name, here.parents[5]
    found = _entries_for(env, root, f"{plugin}@{market}")
    if isinstance(found, Refused):
        return found
    record, entries = found
    if any(_same(e["installPath"], version_dir) for e in entries):
        return None
    for e in entries:
        there = pathlib.Path(e["installPath"]) / here.parent.name / here.name
        if there.is_file():
            return str(there)
    return Refused(f"入れた物の控え {record} の指す置き場（{'、'.join(e['installPath'] for e in entries)}）に {here.parent.name}/{here.name} が無い")


def target(script: StrPath, env: Mapping[str, str] = os.environ) -> str | None:
    """script（動いている dispatch.py）の代わりに起動する dispatch.py のパス。乗り換えないなら None。"""
    there = look(script, env)
    return None if isinstance(there, Refused) else there


def hop(script: str, argv: Sequence[str], env: Mapping[str, str] = os.environ) -> int | None:
    """乗り換えるなら、今の版を起動して終了の値を返す。乗り換えないなら None。exec でなく子として起動するのは、Windows の os.execv が
    呼んだ側のシェルに先に戻ってしまうため。"""
    there = look(script, env)
    if isinstance(there, Refused):
        print(f"works-dispatch: 今入っている版を探せないので、{script} のまま動く（{there.why}）", file=sys.stderr)
        return None
    if there is None:
        return None
    print(f"works-dispatch: {script} は前の版なので、今入っている版 {there} で打ち直す", file=sys.stderr)
    return subprocess.call([sys.executable, there, *argv], env={**env, HOPPED: "1"})
