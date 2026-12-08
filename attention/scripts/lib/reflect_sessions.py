"""/reflect の材料のうち、期間・読む設定のフォルダ・会話の記録を読む所（reflect.py から分けた。分け方は
attention/docs/code-layout.md）。

〈トークンの数え方〉記録は 1 つの返答を内容のまとまりごとに何行にも分けて書き、行ごとに同じ使用量を
繰り返す。返答（message.id）ごとに 1 回だけ数える（2026-10-16 実測: 行ごとに足すと約 2 倍になった）。
"""

import collections
import datetime as dt
import json
import os
import pathlib
import re
import statistics

from vendor import claude_auth  # 設定のフォルダの決め方（リポジトリの libs/claude-auth/ の写し）
import transcript  # 区切りの操作の表。/what-am-i-doing と共用

DIRS_ENV = "ATTENTION_REFLECT_CONFIG_DIRS"
PASTED = re.compile(r"</?pasted_content[^>]*>")  # 貼り付けの囲み。中身は人の発言として残し、印だけ外す
COMMAND = re.compile(r"<command-name>(.*?)</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)

ASK_CHARS = 300          # 発言 1 件の上限
ASKS_KEEP = 6            # 1 会話の発言は前と後ろからこの数ずつ
FIRST_PROMPT_KEY = 40    # 裏の会話を起動した元を見分ける依頼文の頭


# ---- 期間 ----------------------------------------------------------------------


def period(spec, today=None):
    """期間の語を (始まりの日, 終わりの日)（両端を含む）に。読めなければ ValueError。"""
    today = today or dt.date.today()
    spec = (spec or "week").strip()
    named = {"today": (0, 0), "yesterday": (1, 1), "week": (6, 0), "month": (29, 0)}
    if spec in named:
        back, end = named[spec]
        return today - dt.timedelta(days=back), today - dt.timedelta(days=end)
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:\.\.(\d{4}-\d{2}-\d{2}))?", spec)
    if not m:
        raise ValueError(f"期間が読めない: {spec}（today・yesterday・week・month・YYYY-MM-DD・YYYY-MM-DD..YYYY-MM-DD）")
    start = dt.date.fromisoformat(m.group(1))
    end = dt.date.fromisoformat(m.group(2)) if m.group(2) else start
    if end < start:
        raise ValueError(f"期間の終わりが始まりより前: {spec}")
    return start, end


def bounds(start, end):
    """日の境はローカルの時刻帯の 0 時。戻り値は時刻帯付きの [始まり, 終わり)。"""
    return (dt.datetime.combine(start, dt.time()).astimezone(),
            dt.datetime.combine(end + dt.timedelta(days=1), dt.time()).astimezone())


def when(entry):
    return transcript.timestamp(entry.get("timestamp"))


# ---- 読む設定のフォルダ -----------------------------------------------------------


def named_dirs(env, extra=()):
    """足すと言われた設定のフォルダ（ATTENTION_REFLECT_CONFIG_DIRS と --config-dir）。あるかは見ない。"""
    return [p.strip() for p in (env.get(DIRS_ENV) or "").split(os.pathsep) if p.strip()] + list(extra)


def config_dirs(env, extra=()):
    """今の設定のフォルダと、足すと言われたフォルダ（あるものだけ、重なりを除いて）。"""
    out, seen = [], set()
    for p in [claude_auth.config_dir(env), *named_dirs(env, extra)]:
        path = pathlib.Path(os.path.expanduser(p.strip()))
        try:
            key = path.resolve()
        except OSError:  # noqa: S112 解けないパスは飛ばす
            continue
        if key in seen or not path.is_dir():
            continue
        seen.add(key)
        out.append(path)
    return out


def dir_notes(env, dirs, extra=()):
    """読む設定のフォルダの欠け。足すと言われたのにないフォルダと、あるのに読んでいないフォルダと、読んでいるかを
    確かめられなかったフォルダの注記の文。

    あるのに読んでいないフォルダは、ホームの `.claude*` のうち会話の記録（projects/）を持つもの。アカウントを
    足しても ATTENTION_REFLECT_CONFIG_DIRS を書き足し忘れると、その会話が黙って数えられない"""
    notes = []
    gone = [p for p in named_dirs(env, extra) if not pathlib.Path(os.path.expanduser(p)).is_dir()]
    if gone:
        notes.append("読むと言われた設定のフォルダがない: " + "・".join(home_short(os.path.expanduser(p)) for p in gone))
    home = pathlib.Path(env.get("HOME") or os.path.expanduser("~"))
    read = set()
    for d in dirs:
        try:
            read.add(d.resolve())
        except OSError:  # noqa: S110 既定の resolve はパスがなくても投げず、投げるのは symlink のループなど。外したフォルダは「読んでいない」側に多めに出るだけで、黙って欠けない
            pass
    unread, unknown = [], []
    for p in sorted(home.glob(".claude*")):
        try:
            if p.is_dir() and (p / "projects").is_dir() and p.resolve() not in read:
                unread.append(p)
        except OSError:
            unknown.append(p)
    if unread:
        notes.append("会話の記録を持つのに読んでいない設定のフォルダ: " + "・".join(home_short(str(p)) for p in unread)
                     + f"（読むなら {DIRS_ENV} か --config-dir で足す）")
    if unknown:
        notes.append("読んでいるかを確かめられなかった設定のフォルダ: " + "・".join(home_short(str(p)) for p in unknown)
                     + "（権限などで調べられなかった。中を確かめる）")
    return notes


def records_from(dirs, start):
    """設定のフォルダごとの、残っている一番古い会話の記録の時刻（ファイルを最後に書いた時刻）と、期間の始まりより
    新しければその注記。Claude Code は最後の動きから cleanupPeriodDays（既定 30 日）を過ぎた記録を消すので、
    それより前に終わった会話は、記録にないまま数えられない"""
    rows, notes = [], []
    for d in dirs:
        oldest, unreadable = None, 0
        for path in (d / "projects").glob("*/*.jsonl"):
            try:
                t = path.stat().st_mtime
            except FileNotFoundError:  # noqa: S112 glob の後に消えた記録は、もう残っていないので「残っている一番古い記録」の対象から外れる
                continue
            except OSError:
                unreadable += 1
                continue
            oldest = t if oldest is None or t < oldest else oldest
        if unreadable:
            notes.append(f"会話の記録: {home_short(str(d))} の {unreadable} 件は時刻を読めず、一番古い時刻に入っていない")
        when_ = dt.datetime.fromtimestamp(oldest).astimezone() if oldest is not None else None
        rows.append({"config_dir": d.name, "from": when_.isoformat(timespec="minutes") if when_ else None})
        if when_ is None:
            notes.append(f"会話の記録: {home_short(str(d))} に会話の記録が 1 つもない")
        elif when_ > start:
            notes.append(f"会話の記録: {home_short(str(d))} は {when_:%Y-%m-%d %H:%M} から"
                         "（それより前に終わった会話は残っていない。Claude Code は古い記録を消す）")
    return rows, notes


def source_notes(human, background):
    """人の発言の見分けが外の形の変化で崩れたかの注記。知らない promptSource の値と、記録の形の変わった見込み。"""
    every = human + background
    unknown = collections.Counter()
    for s in every:
        unknown.update(s["unknown_sources"])
    notes = [n for n in [transcript.unknown_sources_note(dict(unknown))] if n]
    replies = sum(len(s["out"]) for s in every)
    if replies and not any(s["sourced"] for s in every):
        notes.append(f"返答が {replies} 件あるのに、promptSource（発言の出どころ）の付いた行が 1 つもない。"
                     "Claude Code が記録の形を変えたかもしれない（人の発言はコマンドの行しか数えていない）")
    elif not human and any(s["interactive"] and s["out"] for s in background):
        n = sum(1 for s in background if s["interactive"] and s["out"])
        notes.append(f"手で開いた会話（entrypoint が cli）が {n} 本あり返答もあるのに、人の発言が 0 件だった。"
                     "Claude Code が promptSource の値を変えたかもしれない")
    return notes


# ---- 会話 ------------------------------------------------------------------------


def text_of(entry):
    """user の行の文字。ツールの結果なら None。"""
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def human_ask(entry, text):
    """人の発言なら、その文（コマンドは「/名前 引数」に直す）。そうでなければ None。

    打った発言には promptSource が付くが、コマンド（/attention:catchup など）の行には付かない
    （2026-10-16 実測）。コマンドの形の行も人の発言として拾う。"""
    if entry.get("isMeta") or text is None:
        return None
    m = COMMAND.search(text)
    if m:
        return f"{m.group(1).strip()} {(m.group(2) or '').strip()}".strip()
    if transcript.prompt_source(entry) == "human":
        return PASTED.sub("", text).strip()
    return None


def _scan_user(s, o):
    """人（または裏）の発言 1 行を s に数える。"""
    source = transcript.prompt_source(o)
    if source is not None:
        s["sourced"] += 1
    if source == "unknown":
        s["unknown_sources"][o["promptSource"]] += 1
    s["interactive"] = s["interactive"] or o.get("entrypoint") == "cli"
    text = text_of(o)
    ask = human_ask(o, text)
    if ask is not None:
        s["asks"].append(ask)
    if s["first_prompt"] is None and text and not o.get("isMeta"):
        s["first_prompt"] = ask or text


def _scan_assistant(s, o):
    """AI の返答 1 行の出力量・モデル・エラー・ツールの使用を s に数える。"""
    msg = o.get("message") or {}
    mid = msg.get("id") or f"line{len(s['out'])}"
    usage = msg.get("usage") or {}
    s["out"][mid] = max(s["out"].get(mid, 0), int(usage.get("output_tokens") or 0))
    if msg.get("model"):
        s["models"][mid] = msg["model"]
    if o.get("isApiErrorMessage"):
        s["errors"] += 1
    for b in msg.get("content") or []:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            _scan_tool_use(s, b)


def _scan_tool_use(s, b):
    """ツールの使用 1 件を数える。Bash は、コマンドの目印も数える。"""
    s["tools"][b.get("name") or "?"] += 1
    if b.get("name") == "Bash":
        for key in transcript.landmarks((b.get("input") or {}).get("command")):
            s["marks"][key] += 1


def scan(path, start, end):
    """1 つの会話の記録から期間の中の分を数える。期間に 1 行もなければ None。記録を読めなければ OSError。"""
    s = {"id": path.stem, "cwd": None, "first": None, "last": None, "asks": [], "first_prompt": None,
         "tools": collections.Counter(), "marks": collections.Counter(), "out": {}, "models": {}, "errors": 0,
         "unknown_sources": collections.Counter(), "sourced": 0, "interactive": False}
    with open(path, encoding="utf-8", errors="replace") as f:  # 開けない・読めない記録の OSError は呼ぶ側（sessions）が数える
        for line in f:
            try:
                o = json.loads(line)
            except ValueError:  # noqa: S112 書きかけ・壊れた行は飛ばす
                continue
            if not isinstance(o, dict):
                continue
            t = when(o)
            if t is None or not (start <= t < end):
                continue
            s["cwd"] = s["cwd"] or o.get("cwd")
            s["first"] = s["first"] or t
            s["last"] = t
            kind = o.get("type")
            if kind == "user":
                _scan_user(s, o)
            elif kind == "assistant":
                _scan_assistant(s, o)
    return s if s["first"] else None


def clip(text, n=ASK_CHARS):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[:n] + "…"


def sessions(dirs, start, end, notes=None):
    """(人の会話の並び, 裏の会話の並び)。両方とも scan の結果に、どのフォルダかを足したもの。
    読めなかった会話の記録は、フォルダごとの件数を notes に足す（渡されたときだけ）"""
    human, background = [], []
    floor = start.timestamp()
    for d in dirs:
        unreadable = 0
        for path in sorted((d / "projects").glob("*/*.jsonl")):
            try:
                if path.stat().st_mtime < floor:
                    continue
                s = scan(path, start, end)
            except FileNotFoundError:  # noqa: S112 glob の後に消えた記録は、もう残っていないので数える対象から外れる
                continue
            except OSError:
                unreadable += 1
                continue
            if not s:
                continue
            s["config_dir"] = d.name
            (human if s["asks"] else background).append(s)
        if unreadable and notes is not None:
            notes.append(f"会話の記録: {home_short(str(d))} の読めなかった記録が {unreadable} 件あり（権限など）、ふり返りに数えていない")
    return human, background


def home_short(p):
    home = str(pathlib.Path.home())
    return ("~" + p[len(home):]) if p and p.startswith(home) else p


def tokens_by_model(group):
    """出力のトークンをモデルごとに足す（モデルの分からない返答は "?"）。単価がモデルで数十倍違うので、モデルをまたいで足さない。"""
    out = collections.Counter()
    for s in group:
        for mid, n in s["out"].items():
            out[s["models"].get(mid, "?")] += n
    return {m: n for m, n in out.most_common() if n}  # 失敗の返答（<synthetic>）のような 0 の行は出さない


def human_rows(human, days=1):
    """会話ごとの行。期間が長いほど 1 会話の発言を減らす（AI が読む量を 1 日分と同じくらいに保つ）。"""
    keep = ASKS_KEEP if days <= 1 else max(2, ASKS_KEEP // 2)
    chars = ASK_CHARS if days <= 1 else ASK_CHARS * 2 // 3
    rows = []
    for s in sorted(human, key=lambda s: s["first"]):
        asks = s["asks"]
        kept = asks if len(asks) <= 2 * keep else asks[:keep] + asks[-keep:]
        rows.append({
            "id": s["id"], "config_dir": s["config_dir"], "cwd": home_short(s["cwd"]),
            "start": s["first"].astimezone().isoformat(timespec="minutes"),
            "end": s["last"].astimezone().isoformat(timespec="minutes"),
            "asks_total": len(asks), "asks": [clip(a, chars) for a in kept],
            "asks_cut": len(asks) - len(kept),
            "tools": dict(s["tools"].most_common(8)), "marks": dict(s["marks"]),
            "output_tokens": sum(s["out"].values()), "output_by_model": tokens_by_model([s]),
            "errors": s["errors"],
        })
    return rows


def origin_key(s):
    head = re.sub(r"\s+", " ", s["first_prompt"] or "").strip()[:FIRST_PROMPT_KEY]
    return home_short(s["cwd"] or "?"), head


def background_rows(background):
    groups = collections.defaultdict(list)
    for s in background:
        groups[origin_key(s)].append(s)
    rows = []
    for (cwd, head), group in groups.items():
        per = [sum(s["out"].values()) for s in group]
        rows.append({
            "cwd": cwd, "prompt_head": head, "runs": len(group),
            "config_dirs": sorted({s["config_dir"] for s in group}),
            "output_tokens": sum(per), "median_output_tokens": int(statistics.median(per)) if per else 0,
            "max_output_tokens": max(per) if per else 0,
            "models": tokens_by_model(group), "errors": sum(s["errors"] for s in group),
        })
    rows.sort(key=lambda r: (-r["output_tokens"], -r["runs"]))
    return rows


def normalize(ask):
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", ask).strip().lower())


def repeats(human):
    """2 回以上出た発言（正規化した形）と、コマンドの回数。"""
    seen = collections.defaultdict(set)
    count = collections.Counter()
    commands = collections.Counter()
    for s in human:
        for ask in s["asks"]:
            if ask.startswith("/"):
                commands[ask.split()[0]] += 1  # コマンドは名前で数える。発言の繰り返しには並べない
                continue
            key = normalize(ask)
            if len(key) < 2:
                continue
            count[key] += 1
            seen[key].add(s["id"])
    asks = [{"text": clip(k, 160), "count": n, "sessions": len(seen[k])}
            for k, n in count.most_common() if n >= 2][:30]
    return asks, dict(commands.most_common(20))
