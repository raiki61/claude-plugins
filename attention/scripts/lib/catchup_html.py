"""/catchup の報告を 1 枚の HTML に描く部品。catchup.py の --render と --setup が使う。

〈なぜ HTML か〉端末の返答は 4,000〜28,000 文字（中央値は約 15,000 文字）で、その約 9 割は AI が機械の
枠を写しただけのコードだった（2026-10-15 実測）。AI が自分で書いた部分は約 1,000 文字しかない。
写すだけの部分は機械が描けば割れず、AI の手間も減る。そこで、機械が決まった雛形
（attention/templates/catchup.html）に入力データを流し込み、AI は小さなフィールドの JSON（headline・where・turn・
next・unseen・explain・figure）だけを書く。端末に出すのはページの path と 1 行の要約だけ。

〈置き場〉~/.cache/attention/catchup/<owner>-<repo>/<番号>.html。同じ件は上書きする。同じ置き場の
index.html が、ページごとに 1 行（件・件名・誰のターン・次の一手・更新・相対リンク）を並べる。index は
各ページの頭に埋めた小さな JSON から毎回組み直す（並行して描くセッションが互いの行を消さない）。

〈開き方〉持ち主は VS Code の Remote-SSH で、拡張 Simple HTML Viewer を使って見る。描いた後は、フォーカスを取らずに開く
拡張（attention/vscode-opener/。/catchup setup が入れる）に、動いている窓のすべてで開かせる。code の CLI で開くと持ち主が
打っていた端末から入力が奪われる（2026-12-01）ので CLI では開かない。拡張が無い・窓が無いときは開かず、path を出すだけ
（持ち主が端末でクリックして開く）。ATTENTION_CATCHUP_OPEN=0 なら開かない。開けなくても catchup は失敗にしない（path は必ず出す）。

〈分け方〉このファイルはページを書く・index を組み直す・/catchup setup の入口で、部品は役目ごとに別のファイルに在る
（attention/docs/code-layout.md）: 差分の解析と抜粋は catchup_diff、変更点と図の箱が指すコードは
catchup_code、AI のフィールドの検査は catchup_fields（図の形の検査は catchup_figure）、VS Code で開く所と setup の VS Code の側は vscode_view。
呼び手（catchup.py・catchup_page）と試験は今までどおり catchup_html の名前で読むので、部品の公開の名前をここから
出し直す。ページの置き場・埋める JSON・file 名の字は pagefile に在る。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, cast

from kit import atomic  # 書きかけを残さない書き方
import pagefile  # ページの置き場・埋める JSON・file 名の字
import vscode_view
# 呼び手と試験が catchup_html の名前で読む部品の名前（下の各ファイルが正本）
from catchup_code import Json, ReadLines, point_code
from catchup_diff import anchor, context_excerpt, excerpt, filter_diff, parse_diff, summary, view
from catchup_fields import Fields, parse_fields, validate_fields
from catchup_figure import EDGE_TEXT_CAP
from vscode_view import (ASSOC_GLOB, ASSOC_KEY, AUTO_REFRESH, VIEW_TYPE,
                         code_cli, ipc_sockets, merge_settings, open_in_vscode, read_settings, run_code, settings_gaps,
                         settings_path)

if TYPE_CHECKING:
    from catchup_pagetypes import IndexEntry, Page, PageData, PageFields

# ほかのファイルが読む、部品の名前の出し直し（このファイルが自分で決める名前は書かない）
__all__ = ["ASSOC_GLOB", "ASSOC_KEY", "AUTO_REFRESH", "EDGE_TEXT_CAP", "VIEW_TYPE", "anchor", "code_cli", "context_excerpt",
           "excerpt", "filter_diff", "ipc_sockets", "merge_settings", "open_in_vscode", "parse_diff", "parse_fields",
           "point_code", "read_settings", "run_code", "settings_gaps", "settings_path", "summary", "validate_fields", "view"]

SCHEMA = 1
HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE.parent.parent / "templates" / "catchup.html"
PARTS = TEMPLATE.with_suffix("")  # ページの JS の部品（templates/catchup/*.js）
PART_SLOT = re.compile(r"^/\*__PART__ ([\w-]+\.js)\*/\n", re.M)
DATA_SLOT = "/*__DATA__*/null"
INDEX_SLOT = "/*__INDEX__*/null"
TITLE_SLOT = "<title>catchup</title>"
INDEX_HEAD_BYTES = 16384  # ページの頭のこの量だけを読んで index の行を拾う（ページ全体は数百 KB ある）


def cache_root(home: str | os.PathLike[str] | None = None) -> pathlib.Path:
    return pagefile.cache_dir("catchup", home)


# ---- ページを書く ----------------------------------------------------------------


def page_rel(data: Page | None, fields: Fields) -> str:
    """置き場からの相対 path（index のリンクにそのまま使う）。入力データがない（会話の話題）なら件名から。"""
    if data and data.get("page"):
        return data["page"] + ".html"
    return "topics/" + hashlib.sha1(fields.title.encode("utf-8")).hexdigest()[:10] + ".html"


def index_entry(data: Page | None, fields: Fields, rel: str, now: dt.datetime) -> IndexEntry:
    entry: IndexEntry = {"page": rel, "repo": (data.get("repo") if data else None) or "", "ref": "", "title": fields.title,
                         "turn": "", "turn_kind": "", "next": fields.next_step, "updated": now.isoformat(timespec="seconds")}
    head = data.get("head") if data else None
    if not head:
        return entry
    entry["ref"], entry["title"] = head.get("ref") or "", head.get("title") or fields.title
    turn = head.get("turn")
    if turn:
        # 待ちは誰を待っているかまで（「待ち」だけでは一覧で次の手が決まらない）
        waiting = turn["kind"] == "wait" and turn["detail"]
        entry["turn"], entry["turn_kind"] = waiting or turn["label"], turn["kind"]
    return entry


def page_template() -> str:
    """雛形の字。JS の部品の差し込み口（PART_SLOT の行）を、部品のファイルの中身に替えて 1 枚にする。"""
    return PART_SLOT.sub(lambda m: (PARTS / m.group(1)).read_text(encoding="utf-8"), TEMPLATE.read_text(encoding="utf-8"))


def build_html(template: str, data: Page | None, fields: Json, entry: IndexEntry, read: ReadLines | None = None) -> str:
    title = " ".join(x for x in (entry["ref"], entry["title"]) if x) or "catchup"
    for slot in (DATA_SLOT, INDEX_SLOT, TITLE_SLOT):
        if slot not in template:
            raise ValueError(f"雛形に差し込み口 {slot} がない")
    # fields は、呼び手が validate_fields で形を確かめた物
    material: PageData = {"data": data, "fields": cast("PageFields", fields), "code": point_code(data, fields, read)}
    # 3 つを 1 回の走査で差し込む。順に replace すると、先に入れた件名などに後の差し込み口の文字列が
    # 含まれていたとき、そちらに当たって本物の口が空のまま残る
    filled = {TITLE_SLOT: f"<title>{html.escape(title)}</title>", INDEX_SLOT: pagefile.script_json(entry),
              DATA_SLOT: pagefile.script_json(material)}
    pattern = re.compile("|".join(re.escape(slot) for slot in filled))
    return pattern.sub(lambda m: filled.pop(m.group(0), m.group(0)), template)


def summary_line(entry: IndexEntry) -> str:
    head = " ".join(x for x in (entry["ref"], entry["title"]) if x)
    if len(head) > 48:
        head = head[:47] + "…"
    turn = f" — {entry['turn']}" if entry["turn"] else ""
    return f"{head}{turn}。次: {entry['next']}"


def write_page(data: Page | None, fields: Json, root: str | os.PathLike[str] | None = None, template: str | None = None,
               now: dt.datetime | None = None, read: ReadLines | None = None) -> tuple[pathlib.Path, str]:
    """ページを書き、index を組み直す。戻り値は (ページの path, 1 行の要約)。"""
    root = pathlib.Path(root) if root else cache_root()
    now = now or dt.datetime.now().astimezone()
    template = template if template is not None else page_template()
    parsed = parse_fields(fields)
    rel = page_rel(data, parsed)
    entry = index_entry(data, parsed, rel, now)
    path = root / rel
    atomic.write_text(path, build_html(template, data, fields, entry, read))
    rebuild_index(root)
    return path, summary_line(entry)


# ---- index ---------------------------------------------------------------------

ENTRY_RE = re.compile(r'<script type="application/json" id="catchup-index">(.*?)</script>', re.S)


def _entry(raw: object) -> IndexEntry | None:
    """ページの頭から読んだ JSON を index の行にする。文字列でない項は空、ページの path が無ければ None。"""
    if not isinstance(raw, dict):
        return None

    def text(k: str) -> str:
        v = raw.get(k)
        return v if isinstance(v, str) else ""
    entry: IndexEntry = {"page": text("page"), "repo": text("repo"), "ref": text("ref"), "title": text("title"),
                         "turn": text("turn"), "turn_kind": text("turn_kind"), "next": text("next"), "updated": text("updated")}
    return entry if entry["page"] else None


def read_entry(path: str | os.PathLike[str]) -> IndexEntry | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(INDEX_HEAD_BYTES)
    except OSError:
        return None
    m = ENTRY_RE.search(head)
    if not m:
        return None
    try:
        return _entry(json.loads(m.group(1)))
    except ValueError:
        return None


def collect_entries(root: str | os.PathLike[str]) -> list[IndexEntry]:
    """置き場の下のページ（1 階層下の *.html）から index の行を拾う。頭に行のないページ（試しの見本など）は並べない。"""
    root = pathlib.Path(root)
    out = []
    for p in sorted(root.glob("*/*.html")):
        e = read_entry(p)
        if e:
            e["page"] = p.relative_to(root).as_posix()  # 動かされたページでも今の置き場を指す
            out.append(e)
    out.sort(key=lambda e: e["updated"], reverse=True)
    return out


def rebuild_index(root: str | os.PathLike[str]) -> pathlib.Path:
    root = pathlib.Path(root)
    path = root / "index.html"
    atomic.write_text(path, index_html(collect_entries(root)))
    return path


INDEX_CSS = """
:root { --bg: #ffffff; --muted-bg: #f6f8fa; --fg: #1f2328; --muted: #59636e; --accent: #0969da;
  --border: #d1d9e0; --severe: #bc4c00; --severe-bg: #fff1e5; --done: #8250df;
  --font: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Helvetica, Arial, "Hiragino Sans", "Noto Sans JP", "Meiryo", sans-serif;
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, "Liberation Mono", monospace; }
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]):not(:has(body.vscode-light)) {
  --bg: #0d1117; --muted-bg: #151b23; --fg: #f0f6fc; --muted: #9198a1; --accent: #4493f8; --border: #3d444d;
  --severe: #db6d28; --severe-bg: #db6d281a; --done: #ab7df8; color-scheme: dark; } }
:root[data-theme="dark"], :root:has(body.vscode-dark) { --bg: #0d1117; --muted-bg: #151b23; --fg: #f0f6fc;
  --muted: #9198a1; --accent: #4493f8; --border: #3d444d; --severe: #db6d28; --severe-bg: #db6d281a; --done: #ab7df8;
  color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 14px/1.5 var(--font); }
main { max-width: 1012px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 20px; font-weight: 600; margin: 0 0 4px; }
.sub { color: var(--muted); font-size: 13px; margin: 0 0 16px; }
a { color: var(--accent); text-decoration: none; } a:hover { text-decoration: underline; }
ul { list-style: none; margin: 0; padding: 0; border: 1px solid var(--border); border-radius: 6px; }
li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 12px; padding: 10px 16px; }
li + li { border-top: 1px solid var(--border); }
.ref { font: 12px/1.6 var(--mono); color: var(--muted); }
.title { font-weight: 600; overflow-wrap: anywhere; }
.next { grid-column: 1 / -1; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.when { color: var(--muted); font-size: 12px; white-space: nowrap; text-align: right; }
.turn { display: inline-block; font-size: 12px; line-height: 20px; padding: 0 8px; border-radius: 2em;
  border: 1px solid var(--border); color: var(--muted); margin-right: 6px; white-space: nowrap; }
.turn.mine { background: var(--severe); border-color: transparent; color: #fff; font-weight: 600; }
.turn.done { color: var(--done); border-color: var(--done); }
.empty { color: var(--muted); }
"""


def index_html(entries: Sequence[IndexEntry]) -> str:
    def row(e: IndexEntry) -> str:
        cls = {"mine": " mine", "done": " done"}.get(e["turn_kind"], "")
        ref = " ".join(x for x in (e["repo"], e["ref"]) if x)
        turn = f'<span class="turn{cls}">{html.escape(e["turn"])}</span>' if e["turn"] else ""
        when = e["updated"][:16].replace("T", " ")
        return (f'<li><div><div class="ref">{html.escape(ref)}</div>'
                f'<a class="title" href="{html.escape(e["page"], quote=True)}">{html.escape(e["title"] or e["page"])}</a></div>'
                f'<div class="when">{turn}{html.escape(when)}</div>'
                f'<div class="next">次: {html.escape(e["next"])}</div></li>')
    body = ("<ul>" + "".join(row(e) for e in entries) + "</ul>") if entries else \
        '<p class="empty">まだページがない。/catchup を打つと、ここに 1 件ずつ並ぶ。</p>'
    # 雛形と同じく外から何も読まない。一覧はスクリプトを持たないが、HTML ビューアの拡張が body の末尾に足す zoom の
    # スクリプトを止めないよう、ページの中のスクリプトは許す
    return ("<!doctype html>\n<html lang=\"ja\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; script-src 'unsafe-inline'; "
            "style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>catchup の一覧</title>\n<style>{INDEX_CSS}</style>\n</head>\n<body>\n<main>\n"
            f"<h1>catchup の一覧</h1>\n<p class=\"sub\">{len(entries)} 件。新しく描いた順。"
            "同じ件は描き直すたびに上書きされる。</p>\n"
            f"{body}\n</main>\n</body>\n</html>\n")


def setup(check: bool = False, home: str | os.PathLike[str] | None = None, env: Mapping[str, str] | None = None,
          root: str | os.PathLike[str] | None = None, run: Callable[[Sequence[str], Mapping[str, str]], int | None] = run_code,
          which: Callable[[str], str | None] = shutil.which, now: dt.datetime | None = None,
          sleep: Callable[[float], object] | None = None) -> tuple[int, list[str]]:
    """準備を確かめ、check でなければ足りないものを入れる。戻り値は (終了コード, 人に見せる行)。
    終了コードは、全部揃えば 0、足りないものが残れば 1。sleep は入れたばかりの拡張が動き出すのを待つ間（試験が差し替える）。"""
    env = dict(os.environ if env is None else env)
    did: list[str] = []
    missing: list[str] = []
    cli, live = vscode_view.check_windows(home, env, run, which, did, missing)
    if vscode_view.no_server(home, cli, missing):
        return _setup_report(did, missing)
    vscode_view.ensure_extension(check, home, env, run, cli, live, did, missing)
    fresh = vscode_view.ensure_opener(check, home, env, run, cli, live, did, missing)
    vscode_view.ensure_settings(check, home, now, did, missing)
    if not check:
        _draw_sample(root, home, now, env, fresh, sleep, did, missing)
    return _setup_report(did, missing)


def _draw_sample(root: str | os.PathLike[str] | None, home: str | os.PathLike[str] | None, now: dt.datetime | None, env: Mapping[str, str],
                 fresh: bool, sleep: Callable[[float], object] | None, did: list[str], missing: list[str]) -> None:
    """見本のページを描き、フォーカスを取らずに開く拡張が動いていれば開かせる。入れたばかりなら動き出すのを少し待つ。"""
    root = pathlib.Path(root) if root else cache_root(home)
    sample = root / "setup-sample.html"
    entry = index_entry(SAMPLE_DATA, parse_fields(SAMPLE_FIELDS), sample.name, now or dt.datetime.now().astimezone())
    atomic.write_text(sample, build_html(page_template(), SAMPLE_DATA, SAMPLE_FIELDS, {**entry, "page": ""}))
    rebuild_index(root)
    did.append(f"見本のページを {sample} に描いた")
    if fresh and not vscode_view.wait_for_opener(home, sleep=sleep or time.sleep):
        missing.append(f"入れた{vscode_view.OPENER}がまだ動いていない。{vscode_view.RELOAD}（見本が開けば準備は済み）")
        return
    opened, line = vscode_view.open_page(sample, env, home)
    if opened:
        line += ("。色付きのページが出れば準備は済み（ソースのまま出たら、拡張 Simple HTML Viewer が入っていないか設定が効いていない）。"
                 "打っていた端末からフォーカスが動かず、VS Code の窓も前に出なければ、フォーカスを取らない開き方も効いている")
    did.append(f"見本: {line}")


def _setup_report(did: Sequence[str], missing: Sequence[str]) -> tuple[int, list[str]]:
    lines = ["した・確かめたこと:"] + [f"  - {x}" for x in did]
    lines += (["まだ足りないもの:"] + [f"  - {x}" for x in missing]) if missing else ["まだ足りないもの: なし"]
    return (1 if missing else 0), lines


# 見本のページ（/catchup setup が描く）。実在の件ではない
SAMPLE_DIFF = """diff --git a/app/retry.py b/app/retry.py
--- a/app/retry.py
+++ b/app/retry.py
@@ -10,7 +10,9 @@ def exit_code(err):
     \"\"\"終わるときの数字を決める。\"\"\"
-    if isinstance(err, TimeoutError):
+    while err is not None:
+        if isinstance(err, TimeoutError):
+            return 4
+        err = err.__cause__
-        return 4
     return 1
"""
SAMPLE_DATA: Page = {
    "schema": SCHEMA, "kind": "pr", "page": "", "repo": "example/app", "generated": "",
    "head": {"kind": "pr", "ref": "#1", "title": "見本: 包まれた切断も終了コード 4 にする", "url": "",
             "state": "open", "draft": False, "author": "hanako", "role": "レビュアー",
             "turn": {"kind": "mine", "label": "自分の番", "reasons": ["レビュー依頼が自分に来ている"], "detail": ""},
             "files": 1, "additions": 3, "deletions": 1, "notes": ["これは /catchup setup が描いた見本"]},
    "anchor": "mine", "anchor_label": "前回から",
    "mine": {"when": "10-15 09:41", "min": 0, "who": "自分", "kind": "スレッド app/retry.py:12（未解決）", "cat": "spoken",
             "sha": "", "text": "包まれた例外も見てほしい"},
    "events": [{"when": "10-15 15:32", "min": 351, "who": "hanako", "kind": "push", "cat": "push", "sha": "4cf1df3",
                "text": "4cf1df3 原因の連鎖をたどる"},
               {"when": "10-15 15:44", "min": 363, "who": "hanako", "kind": "スレッド app/retry.py:12（未解決）",
                "cat": "spoken", "sha": "", "text": "直しました"}],
    "status": [{"key": "threads", "label": "未解決の会話", "value": "1 件 · 自分が返すターン 1 件", "tone": "mine"},
               {"key": "ci", "label": "CI", "value": "全 pass（緑 3）", "tone": "ok"},
               {"key": "approval", "label": "承認", "value": "まだ承認されていない（REVIEW_REQUIRED）", "tone": "warn"}],
    "links": {"closes": [], "stacked": [], "refs": []},
    "unseen": ["GitHub の外（チャット・口頭・メール）でのやり取り"],
    "threads": [{"path": "app/retry.py", "line": 12, "left": False, "my_turn": True, "side_last": None, "owes": [], "who": "hanako", "when": "10-15 15:44",
                 "quote": "直しました。原因の連鎖をたどります。", "mine": {"when": "10-15 09:41", "quote": "包まれた例外も見てほしい"},
                 "href": "", "outdated": False, "excerpt": SAMPLE_DIFF, "changed": True}],
    "ci": [], "local": "", "scale": "1 ファイル +3/-1",
    "views": [{"id": "all", "name": "PR 全体（1 files）", "text": SAMPLE_DIFF, "url": "", "note": "",
               "files": summary(parse_diff(SAMPLE_DIFF))}],
}
SAMPLE_FIELDS: PageFields = {
    "headline": "自分の指摘に作者が直して返してきた。自分が確かめて返すターン。",
    "where": ["09:41 に、包まれた例外も見てほしいと指摘した", "作者が 15:32 に push し、15:44 に返信した"],
    "turn": ["止めているのは自分の返事だけ"],
    "next": ["差分を読み、包まれた切断が 4 になるかを確かめる", "返信して解決にする"],
    "unseen": ["これは見本で、実在の件ではない"],
    "lead": "包まれた切断も、終了コード 4（切断）で終わるようにする。",
    "explain": ["このページは /catchup setup が描いた見本です。色が付いて差分が出ていれば、拡張と設定が効いています。"],
    "points": {"items": [{"title": "原因の連鎖をたどる", "before": "いちばん外の例外だけを見ていた",
                          "after": "原因の連鎖をたどり、どこかに切断があれば 4 にする",
                          "code": [{"path": "app/retry.py"}]}]},
    "figure": {"kind": "graph", "caption": "見本の図", "nodes": [
        {"id": "err", "text": "例外"},
        {"id": "walk", "text": "原因の連鎖をたどる", "was": "いちばん外だけを見る", "points": [1], "code": [{"path": "app/retry.py"}]},
        {"id": "four", "text": "4 で終わる（切断）"},
        {"id": "one", "text": "1 で終わる"}],
        "edges": [{"from": "err", "to": "walk"}, {"from": "walk", "to": "four", "text": "外が切断"},
                  {"from": "walk", "to": "four", "text": "中に切断", "in": "after", "points": [1]},
                  {"from": "walk", "to": "one", "text": "中に切断", "in": "before", "tone": "bad", "points": [1]},
                  {"from": "walk", "to": "one", "text": "切断がない"}]},
}


def save_data(data: Page, stem: str = "catchup-data") -> str:
    """catchup.py が組んだ入力データを一時ファイル（0600）に書き、path を返す。--out の報告と同じ置き場。"""
    fd, path = tempfile.mkstemp(prefix=f"{stem}-{dt.datetime.now():%Y%m%d-%H%M%S}-", suffix=".json")
    with open(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    return path
