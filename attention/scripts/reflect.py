#!/usr/bin/env python3
"""/reflect の機械の側。ある期間の材料を集め（--out）、AI の書いたフィールドをページに描く（--render）。

〈目的〉手で打てば、その期間の作業から改善の提案と、持ち主の仕事の仕方についての気づきを出す。
判断（何を提案するか・何に気づくか）は AI の仕事で、ここは数えて並べるだけ。仕様の正本は
attention/docs/reflect-spec.md。

〈決め打ちしない〉持ち主の環境の値（ノートの場所・アカウントのフォルダ・gh のアカウント名・探す
リポジトリの範囲）は持たない。読む設定のフォルダは今の Claude Code のもの（足すなら
ATTENTION_REFLECT_CONFIG_DIRS か --config-dir）、リポジトリは会話の作業フォルダから、gh の
アカウントは gh auth status から、日記の置き場は ATTENTION_REFLECT_DIARY_DIR から引く。

〈分け方〉このファイルは入口と、材料を 1 つにまとめる collect と、ページ・台帳・日記を書く render だけを持つ。
材料を読む所とフィールドの検査は scripts/lib/reflect_*.py に在る（attention/docs/code-layout.md）: 期間と会話は
reflect_sessions、commit と GitHub は reflect_github、/insights の控えと持ち物は reflect_assets、非公開の名前と番号は
reflect_privacy、台帳と提案の並べ方は reflect_ledger、フィールドの検査は reflect_fields。
"""

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import atomic  # noqa: E402 — 書きかけを残さない書き方。/catchup と共用
import pagefile  # noqa: E402 — ページの置き場・埋める JSON・file 名の字。/catchup・/milestone-map と共用
import vscode_view  # noqa: E402 — 描いたページを VS Code で開く口。/catchup・/milestone-map と共用
import reflect_assets  # noqa: E402
import reflect_fields  # noqa: E402
import reflect_github  # noqa: E402
import reflect_ledger  # noqa: E402
import reflect_privacy  # noqa: E402
import reflect_sessions  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

SCHEMA = 1  # 材料の形の版
HERE = pathlib.Path(__file__).resolve().parent
TEMPLATE = HERE.parent / "templates" / "reflect.html"
DATA_SLOT = "/*__DATA__*/null"
TITLE_SLOT = "<title>reflect</title>"

DIARY_ENV = "ATTENTION_REFLECT_DIARY_DIR"
DIARY_START = "<!-- reflect:start -->"
DIARY_END = "<!-- reflect:end -->"


# ---- 材料をまとめる ----------------------------------------------------------------


def collect(spec, env=None, extra_dirs=(), with_github=True, today=None):
    env = dict(os.environ if env is None else env)
    first, last = reflect_sessions.period(spec, today)
    start, end = reflect_sessions.bounds(first, last)
    days = (last - first).days + 1
    dirs = reflect_sessions.config_dirs(env, extra_dirs)
    session_notes = []
    human, background = reflect_sessions.sessions(dirs, start, end, session_notes)
    records, record_notes = reflect_sessions.records_from(dirs, start)
    cwds = sorted({s["cwd"] for s in human if s["cwd"]})
    asks, cmds = reflect_sessions.repeats(human)
    gh_unseen = []
    gh = reflect_github.github(start, end, gh_unseen) if with_github else []
    commit_rows = reflect_github.commits(cwds, start, end)
    usage = reflect_assets.insights(dirs, {s["id"] for s in human})
    private = reflect_privacy.privacy(commit_rows, gh, reflect_privacy.repo_private if with_github else (lambda _label: True),
                                      reflect_github.local_repos(human, background, usage["facets"]))
    for g in gh:
        g.pop("all_events", None)
    try:
        ledger, ledger_error = reflect_ledger.read_ledger(reflect_ledger.ledger_path(env)), None
    except ValueError as e:
        ledger, ledger_error = {"proposals": []}, str(e)
    return {
        "schema": SCHEMA,
        "period": {"spec": spec or "week", "start": first.isoformat(), "end": last.isoformat(), "days": days},
        "config_dirs": [str(d) for d in dirs],
        "counts": _counts(human, background),
        "sessions": reflect_sessions.human_rows(human, days),
        "background": reflect_sessions.background_rows(background),
        "repeats": {"asks": asks, "commands": cmds},
        "commits": commit_rows,
        "github": gh,
        "private": private,
        "insights": usage,
        "assets": reflect_assets.assets(dirs, cwds),
        "ledger": ledger["proposals"],
        "diary_dir": env.get(DIARY_ENV) or None,
        # 見た範囲の欠け。ページの頭に出す（AI が unseen に写さなくても読み手に届くように）
        "coverage": {"records": records, "notes": [
            *reflect_sessions.dir_notes(env, dirs, extra_dirs), *session_notes, *record_notes,
            *reflect_sessions.source_notes(human, background), *reflect_github.github_notes(gh)]},
        "unseen": ["サブエージェントの記録は、親の会話のトークンに足していない",
                   *([ledger_error] if ledger_error else []),
                   *([] if with_github else ["GitHub の動きは読んでいない（--no-github）"]), *gh_unseen],
    }


def _counts(human, background):
    """人の会話と裏の会話の本数・発言の数・出力のトークン（モデルごとも）。"""
    return {
        "human_sessions": len(human), "asks": sum(len(s["asks"]) for s in human),
        "background_sessions": len(background),
        "human_output_tokens": sum(sum(s["out"].values()) for s in human),
        "background_output_tokens": sum(sum(s["out"].values()) for s in background),
        "human_output_by_model": reflect_sessions.tokens_by_model(human),
        "background_output_by_model": reflect_sessions.tokens_by_model(background),
    }


# ---- 描く ------------------------------------------------------------------------


def reflect_root():
    """ページと材料の置き場（/catchup のキャッシュの隣）。"""
    return pagefile.cache_dir("reflect")


def page_path(data, root=None):
    root = pathlib.Path(root) if root else reflect_root()
    p = data["period"]
    return root / f"{p['start']}_{p['end']}.html"


def build_html(template, data, fields):
    if DATA_SLOT not in template or TITLE_SLOT not in template:
        raise ValueError("雛形に差し込み口がない")
    title = f"reflect {data['period']['start']}〜{data['period']['end']}"
    payload = pagefile.script_json({"data": data, "fields": fields})
    # 差し込みは 1 回だけ。中身に差し込み口の字が有っても 2 度目の置き換えに巻き込まない
    head, tail = template.split(DATA_SLOT, 1)
    return head.replace(TITLE_SLOT, f"<title>{pagefile.safe_name(title)}</title>", 1) + payload + tail


def write_diary(diary_dir, data, text):
    """1 日の期間なら、その日の日記の末尾のセクションを置き換える。戻り値は人に見せる 1 行。"""
    p = data["period"]
    if p["start"] != p["end"]:
        return "日記には書いていない（1 日の期間のときだけ書く）"
    folder = pathlib.Path(os.path.expanduser(diary_dir))
    if not folder.is_dir():
        return f"日記には書いていない（{DIARY_ENV} のフォルダがない: {folder}）"
    path = folder / f"{p['start']}.md"
    try:
        body = path.read_text(encoding="utf-8") if path.exists() else f"# {p['start']}\n"
    except OSError as e:
        return f"日記には書いていない（読めない: {e}）"
    block = f"{DIARY_START}\n## 振り返り（自動）\n\n{text.strip()}\n{DIARY_END}\n"
    pat = re.compile(re.escape(DIARY_START) + r".*?" + re.escape(DIARY_END) + r"\n?", re.S)
    if pat.search(body):
        body = pat.sub(lambda _m: block, body, count=1)
    else:
        body = body.rstrip("\n") + "\n\n" + block
    atomic.write_text(path, body)
    return f"日記のセクションを書いた: {path}"


def render(data_path, fields_path, env=None, root=None, template=None, today=None):
    """ページを描き、台帳と日記を更新する。戻り値は (終了コード, 人に見せる行)。"""
    env = dict(os.environ if env is None else env)
    try:
        data = json.loads(pathlib.Path(data_path).read_text(encoding="utf-8"))
        fields = json.loads(pathlib.Path(fields_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return 2, [f"入力データかフィールドの JSON が読めない（{e}）"]
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return 2, [f"入力データの形が違う（schema {SCHEMA} の reflect.py --out で集め直す）"]
    errs = reflect_fields.validate_fields(fields) or reflect_privacy.leaks(fields, data)
    if errs:
        return 2, ["フィールドの JSON を直す:"] + [f"- {e}" for e in errs]
    today_s = (today or dt.date.today()).isoformat()
    lpath = reflect_ledger.ledger_path(env)
    try:
        ledger = reflect_ledger.read_ledger(lpath)
    except ValueError as e:
        return 2, [str(e)]
    kept, dropped = reflect_ledger.merge_ledger(ledger, fields["proposals"], today_s)
    fields = {**fields, "proposals": reflect_ledger.rank(kept), "dropped": dropped}
    template = template if template is not None else TEMPLATE.read_text(encoding="utf-8")
    path = page_path(data, root)
    atomic.write_text(path, build_html(template, data, fields))
    reflect_ledger.write_ledger(lpath, ledger)
    lines = [str(path), fields["headline"]]
    if dropped:
        lines.append("却下済みなので落とした提案: " + ", ".join(dropped))
    diary_dir = env.get(DIARY_ENV)
    if fields.get("diary") and diary_dir:
        lines.append(write_diary(diary_dir, data, fields["diary"]))
    lines.append(vscode_view.open_in_vscode(path, env))
    return 0, lines


# ---- 入口 ------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description="/reflect の入力データを集め、ページを描く。仕様は attention/docs/reflect-spec.md")
    ap.add_argument("period", nargs="?", default="week", help="today・yesterday・week（既定）・month・YYYY-MM-DD・YYYY-MM-DD..YYYY-MM-DD")
    ap.add_argument("--out", action="store_true", help="入力データを JSON の file に書き、その path を出す")
    ap.add_argument("--render", nargs=2, metavar=("入力データ", "フィールド"), help="入力データとフィールドの JSON からページを描く")
    ap.add_argument("--decide", nargs=2, metavar=("id", "状態"), help="台帳の提案の状態を変える（open・adopted・dismissed・held）")
    ap.add_argument("--note", default="", help="--decide に添える一言")
    ap.add_argument("--config-dir", action="append", default=[], help="読む設定のフォルダを足す（重ねてよい）")
    ap.add_argument("--no-github", action="store_true", help="GitHub を読まない")
    a = ap.parse_args(argv)
    if a.decide:
        try:
            p = reflect_ledger.decide(reflect_ledger.ledger_path(), a.decide[0], a.decide[1], a.note)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        print(f"{p['id']}: {p['status']}（{p['title']}）")
        return 0
    if a.render:
        code, lines = render(*a.render)
        print("\n".join(lines))
        return code
    try:
        data = collect(a.period, extra_dirs=a.config_dir, with_github=not a.no_github)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    text = json.dumps(data, ensure_ascii=False, indent=1)
    if not a.out:
        print(text)
        return 0
    out = reflect_root() / "materials" / f"{data['period']['start']}_{data['period']['end']}.json"
    atomic.write_text(out, text + "\n")
    c = data["counts"]
    print(f"{out}\n人の会話 {c['human_sessions']} 本・発言 {c['asks']} 件・裏の会話 {c['background_sessions']} 本・"
          f"commit {sum(r['count'] for r in data['commits'])} 件・GitHub の動き {sum(g['count'] for g in data['github'])} 件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
