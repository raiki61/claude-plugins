"""フォルダの信頼の印（Claude Code の全体の設定のファイル .claude.json の projects）を読む・付ける。元の clone の信頼を作業場へ
引き継ぐ。会話の一覧や起動は claudex.py。
"""

from __future__ import annotations

import json
import os
import typing

from kit import filex

if typing.TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from talktypes import Project


def trust_file(config_dir: str | None, env: Mapping[str, str]) -> str:
    """Claude Code がフォルダの信頼を記録するファイル（全体の設定のファイル .claude.json）。
    CLAUDE_CONFIG_DIR を入れて起動するなら <そのフォルダ>/.claude.json、入れなければ ~/.claude.json
    （2026-10-14 にローカルの 4 アカウントで、信頼したフォルダの記録がこの形で分かれているのを見た）。"""
    folder = config_dir or env.get("CLAUDE_CONFIG_DIR")
    if folder:
        return os.path.join(os.path.expanduser(folder), ".claude.json")
    return os.path.join(env.get("HOME") or os.path.expanduser("~"), ".claude.json")


def _same_folder(a: str, b: str) -> bool:
    """2 つのパスが同じフォルダか。Claude Code が .claude.json の projects に書く字は、区切りや記号のリンクの解き方が dispatch の
    持つ字と違うことがある（Windows は区切りを / で書き、dispatch は逆スラッシュで書いた物を持つ。macOS の /tmp は
    /private/tmp の記号のリンク）。リンクを解き、OS の決まりで大文字小文字と区切りを揃えて比べる。"""
    def norm(p: str) -> str:
        return filex.folded(os.path.expanduser(p))
    return norm(a) == norm(b)


def _project(projects: Mapping[str, Project], folder: str) -> tuple[str | None, Project | None]:
    """projects の中の、そのフォルダの (鍵, 項目)。字が同じ物を先に、無ければ同じフォルダを指す物（_same_folder）。無ければ (None, None)。"""
    if folder in projects:
        return folder, projects[folder]
    for key, entry in projects.items():
        if isinstance(key, str) and _same_folder(key, folder):
            return key, entry
    return None, None


def key_like(found_key: str | None, path: str) -> str:
    """新しく書く鍵の字を、見つけた鍵（Claude Code が書いた物）の区切りに揃える（Windows で / の物なら / にする）。"""
    if found_key and "/" in found_key and "\\" not in found_key and "\\" in path:
        return path.replace("\\", "/")
    return path


def inherit_trust(path_of_file: str, source: str, clone: str, vouchers: Iterable[str] = ()) -> str:
    """元の clone が信頼済みなら、そこから作った作業場（clone は、元の clone の worktree のパス）にも信頼の印を付ける。結末の語を返す:
    inherited（付けた）・already（もう付いている）・source_untrusted（元が信頼されていない。確認がふつうに出る）・no_file。

    元の clone の信頼は、このアカウントの物（path_of_file）か、vouchers（同じ持ち主のほかのアカウントの .claude.json のパス）の
    どれかの物を数える。ほかのアカウントでだけ信頼済みなら、このアカウントにも元の clone の印を写してから作業場に付ける（持ち主が
    どこかで一度信頼したリポジトリは、アカウントを替えても確認を出さない。2026-10-17 に p3 が元の clone の印を持たず、作業場ごとに
    確認が出た）。どのアカウントも信頼していない元には付けない（確認は、知らないリポジトリの設定やフックが動くのを止める安全の確認）。

    Claude Code の文書は、確認を出さずに信頼する手として、.claude.json の projects["<リポジトリのルート>"].hasTrustDialogAccepted を
    true にすることを書いている。信頼はリポジトリのルートごとで、親のフォルダの信頼は中の checkout に効かない。
    同じアカウントのほかの会話もこのファイルを書くので、一時ファイルに書いてから差し替える（壊さない）。
    ほかの会話が古い中身で上書きして印が消えても、確認がふつうに出るだけで済む。"""
    try:
        with open(path_of_file, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return "no_file"
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return "no_file"
    found, entry = _project(projects, source)
    vouched = not (entry or {}).get("hasTrustDialogAccepted")
    if vouched:
        if not any(is_trusted(v, source) for v in vouchers if v != path_of_file):
            return "source_untrusted"
        found = found or key_like(next(iter(projects), None), os.path.realpath(source))
        projects[found] = {**(entry or {}), "hasTrustDialogAccepted": True}
    mine, have = _project(projects, clone)
    if (have or {}).get("hasTrustDialogAccepted"):
        if not vouched:
            return "already"
    else:
        # 新しく書く鍵は、記号のリンクを解いた形（Claude Code は解いた形で引く。macOS で /tmp/… の鍵は効かず、/private/tmp/… の
        # 鍵は効いた。2026-10-16 に 2.1.301 で確かめた）を、Claude Code が書いた区切りに揃えて書く
        key = mine or key_like(found, os.path.realpath(clone))
        projects[key] = {**(have or {}), "hasTrustDialogAccepted": True}
    filex.write_json(path_of_file, data, indent=2)   # 前のファイルの権限を引き継ぐ
    return "inherited"


def is_trusted(path_of_file: str, folder: str) -> bool:
    """そのアカウントがフォルダ（リポジトリのルート）を信頼済みか。ファイルが読めなければ偽。"""
    try:
        with open(path_of_file, encoding="utf-8") as f:
            projects = json.load(f).get("projects") or {}
    except (OSError, ValueError, AttributeError):
        return False
    return bool((_project(projects, folder)[1] or {}).get("hasTrustDialogAccepted"))
