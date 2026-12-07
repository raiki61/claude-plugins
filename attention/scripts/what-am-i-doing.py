#!/usr/bin/env python3
"""いま自分が居るセッションで何が起きたかを、記録から取り出して時系列に並べる。

〈目的〉並行して開いたセッションに戻ったとき、**その場に居なかった人でも同じ所まで
追いつける**材料を出す。判定（何のスレッドか・次の一手）はしない——それは読む人か
/what-am-i-doing の AI の仕事。

〈なぜ記録から取るか〉会話は長くなると要約されて前半が消える。記録の側には依頼も返答も
ツールの使用も全部残っていて、要約を挟まないので痩せない。**「何を頼まれたか」だけでは
追いつけない**——「それに対して何をしたか」が要る。だから往復で並べる。

〈返答は冒頭だけ〉各ターンの返答は全文ではなく冒頭を取る。全文を並べると記録の写しに
なり、読む方が会話を遡るのと変わらなくなる。冒頭には結論が来る書き方を前提にしている
（そうでない書き方のセッションでは、ここは弱い手がかりになる）。

〈題が古びること〉Claude Code は序盤に付けた題（aiTitle）を後から更新しない。実測: 話題が
PR の棚卸しからプラグイン作りへ移った後も題は「PR残件確認」のままだった。題は出すが頼らない。
"""

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import changeframe  # noqa: E402 — 変更の枠（--frame の 1 file）。/catchup と共用
import changemap  # noqa: E402 — 変更ファイルの木と変更の中身のセクション。/catchup と共用
import filelang  # noqa: E402 — 枠の見出しの言語名
import localgit  # noqa: E402 — 手元の git（ブランチ・log・追跡の有無）
import claude_auth  # noqa: E402 — 設定のフォルダの決め方（リポジトリの scripts/ の写し）
from stance import stance  # noqa: E402 — 立場の判定。/catchup と共用
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/catchup と共用
import transcript  # noqa: E402 — 会話の記録の置き場と区切りの操作。/reflect と共用
from ghtext import refs  # noqa: E402 — #番号の拾い方。/catchup・/whose-turn と共用

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


# 「会話に出てきた他の番号」に並べる数。超えた分は件数を書き、「見ていないもの」にも載せる
OTHERS_SHOWN = 7


def pick_reference(asks):
    """会話で呼ばれた番号を、本題である見込みの高い順に並べる。

    立場はブランチの PR ではなく会話の本題で決めたい。本題はたいてい依頼者が
    繰り返し番号で呼ぶので、頻度の高い順（同数なら後に呼ばれた方）にする。
    ブランチから引くと、別件のブランチに居るだけで別の PR を拾う（実測: レビューの
    セッションで、たまたま居たブランチの PR #1595 を本題として出した）。"""
    count, last = {}, {}
    for i, text in enumerate(asks):
        for hit in map(str, refs(text)):
            count[hit] = count.get(hit, 0) + 1
            last[hit] = i
    return sorted(count, key=lambda n: (-count[n], -last[n]))


def gh(cwd, failures, *args):
    """gh を呼ぶ。認証切れ・ネットなし・PR なしは失敗であって異常ではないので、止めずに空文字を返し、
    呼び出し側でセクションごと落とす（材料が減るだけで、判定は壊れない）。ただし失敗は failures に
    「何を打って何と言われたか」で積み、報告の「見ていないもの」に出す——黙って落とすと、
    「読めなかった」が「扱っている PR はない」と同じに見える。失敗の文は読んで分岐しない（出すだけ）。"""
    try:
        r = subprocess.run(  # noqa: S603 — 引数はこのファイル内のリテラルと数字だけ
            # encoding を明示する——Windows の既定は cp1252 で、日本語を含む子の出力が
            # UnicodeDecodeError で落ちる（実測 2026-09-13: CI の windows-latest）
            ["gh", *args], cwd=cwd, capture_output=True, text=True, timeout=20,
            encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        failures.append(f"gh {' '.join(args[:3])}: {type(e).__name__}: {e}")
        return ""
    if r.returncode != 0:
        why = (r.stderr.strip().splitlines() or [f"終了コード {r.returncode}"])[-1]
        failures.append(f"gh {' '.join(args[:3])}: {why}")
        return ""
    return r.stdout.strip()


def role_on(cwd, failures, number=None):
    """扱っている PR で私が何者か。判定は lib/stance.py（/catchup と共用）で、ここは gh から
    素の値（作者・レビュー依頼先・送ったレビュー・担当・発言）を取り出すだけ。

    「今どっちの立場か」は、戻ったときに真っ先に要る情報なのに、会話からは読み取りにくい
    （どちらの側でもレビューの話をするため）。GitHub に残っている事実から機械で決める。"""
    args = ["pr", "view"]
    if number:
        args.append(str(number))
    args += ["--json", "number,title,state,author,reviewRequests,reviews,assignees,comments,isDraft,url"]
    raw = gh(cwd, failures, *args)
    if not raw:
        return None
    try:
        pr = json.loads(raw)
    except json.JSONDecodeError as e:
        failures.append(f"gh {' '.join(args[:3])}: 出力が JSON でない（{e}）")
        return None
    me = gh(cwd, failures, "api", "user", "--jq", ".login")
    if not me:
        pr["role"] = "判定できない（gh の認証ユーザを取れない）"
        return pr
    author = (pr.get("author") or {}).get("login", "")
    requested = [(r or {}).get("login") for r in pr.get("reviewRequests") or []]

    def mine(items):
        return any(((x or {}).get("author") or {}).get("login") == me for x in items or [])

    reviewed = mine(pr.get("reviews"))
    label = stance(me, author, True, requested, reviewed,
                   [(a or {}).get("login") for a in pr.get("assignees") or []],
                   reviewed or mine(pr.get("comments")))
    if author == me:
        pr["role"] = label
    else:
        # 作者と依頼先は、私が作者でないときに読む人が次に要る名前なので添える
        pr["role"] = (f"{label}（作者は {author}、レビュー依頼は "
                      + (", ".join(r for r in requested if r) or "誰にも出ていない") + "）")
    return pr


def text_of(content):
    """message.content から人に見える文字列だけを取る。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = [b.get("text", "") for b in content
             if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(p for p in parts if p)


def read(path):
    """記録を 1 度なめて、題と往復の並びを組み立てる。

    往復は「依頼者が打った発言」から次の発言までを 1 つとして数える。返答もツールの使用も
    その区間に属させる——どの依頼に対して何をしたかが、ここで結びつく。

    依頼者の発言は promptSource で拾う（tool_result も user レコードとして落ちるので、これで絞らないと
    ツールの出力が依頼に化ける。実測: 219 件中 189 件が tool_result）。見分け方は /reflect と共用の
    transcript.prompt_source で、知らない値と、返答が有るのに依頼が 0 件のことは注記の並びで返す。"""
    title, first_ts, turns = None, None, []
    unknown, replies = {}, 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = o.get("type")
            if first_ts is None and o.get("timestamp"):
                first_ts = o["timestamp"]

            if kind == "ai-title" and o.get("aiTitle"):
                title = o["aiTitle"]
            elif kind == "user":
                source = transcript.prompt_source(o)
                body = text_of(o.get("message", {}).get("content")).strip() if source == "human" else ""
                if body:
                    turns.append({"at": o.get("timestamp"), "ask": body,
                                  "reply": "", "tools": {}, "marks": []})
                elif source == "unknown":
                    unknown[o["promptSource"]] = unknown.get(o["promptSource"], 0) + 1
            elif kind == "assistant":
                replies += 1
            if kind == "assistant" and turns:
                turn = turns[-1]
                content = o.get("message", {}).get("content", [])
                said = text_of(content)
                # 返答は最初のひとまとまりだけ。以降はツールを挟んだ続きで、冒頭に結論が来る
                if said.strip() and not turn["reply"]:
                    turn["reply"] = said.strip()
                if isinstance(content, list):
                    for b in content:
                        if not isinstance(b, dict) or b.get("type") != "tool_use":
                            continue
                        name = b.get("name", "?")
                        turn["tools"][name] = turn["tools"].get(name, 0) + 1
                        for key in transcript.landmarks((b.get("input") or {}).get("command")):
                            if key not in turn["marks"]:
                                turn["marks"].append(key)
    notes = [n for n in [transcript.unknown_sources_note(unknown)] if n]
    if replies and not turns:
        notes.append(f"返答が {replies} 件あるのに、打った発言が 0 件だった。コマンドだけの会話でなければ、"
                     "Claude Code が記録の形（promptSource の値）を変えたかもしれない")
    return title, turns, first_ts, dt.datetime.fromtimestamp(path.stat().st_mtime), notes


def about(turn, phrase):
    """往復が話題の語句を含むか（依頼と返答の冒頭で見る。大文字小文字と空白の連なりは区別しない）。
    語ごとの OR にはしない——「さっきの 4 件」を「4」「件」で当てると、ほぼ全往復が残る（実測）。"""
    text = " ".join((turn["ask"] + " " + turn["reply"]).split()).lower()
    return " ".join(phrase.split()).lower() in text


def stamp(raw):
    t = transcript.timestamp(raw)
    return t.astimezone() if t else None


def squeeze(text, limit):
    s = " ".join(text.split())
    return s[:limit] + "…" if limit and len(s) > limit else s


def render(title, turns, started, touched, cwd, full, limit, topic=None, note=None):
    out = []
    w = out.append
    w(f"# このスレッド — {title or '（題が付いていない）'}")
    branch = localgit.current_branch(cwd) or ""
    w(f"  {cwd}" + (f" · ブランチ {branch}" if branch else ""))
    span = f"開始 {started:%m-%d %H:%M}" if started else "開始 不明"
    w(f"  {span} · 最後の動き {touched:%m-%d %H:%M} · やり取り {len(turns)} 往復")
    if note:
        w(f"  注意: {note}")
    total = len(turns)
    if topic:
        # 話題で絞る（/catchup が番号でない語で呼ばれたとき）。会話にしかない話題は GitHub に
        # 見に行く先がないので、その語が出た往復だけを背骨として出す
        turns = [t for t in turns if about(t, topic)]
        w(f"  話題「{topic}」が出た往復 {len(turns)} 件だけを出す（全 {total} 往復）")
    w("")
    elided = turn_lines(out, turns, full, limit, topic)
    pr, others, failures = item_lines(out, cwd, turns, branch)
    commit_lines(out, cwd, started)
    local_lines(out, cwd)
    unseen_lines(out, turns, total, topic, elided, pr, others, failures)
    return "\n".join(out)


def turn_lines(out, turns, full, limit, topic):
    """経過のセクション。上限を超えた往復は間を省く。戻り値は省いた往復の数。"""
    w = out.append
    shown, elided = turns, 0
    if not full and len(turns) > limit:
        head = limit // 3
        shown = turns[:head] + [None] + turns[head - limit:]
        elided = len(turns) - limit
    w("## 経過（依頼と、それに対して何をしたか）")
    if not turns:
        w("  この話題が出た往復はない" if topic else "  依頼の記録がまだない")
    for item in shown:
        w("")
        if item is None:
            w(f"  … 間の {elided} 往復は省いた（--full で全部出る）")
            continue
        at = stamp(item["at"])
        head = f"  [{at:%m-%d %H:%M}] " if at else "  "
        w(head + squeeze(item["ask"], 0 if full else 160))
        if item["reply"]:
            w("      → " + squeeze(item["reply"], 0 if full else 200))
        detail = []
        if item["marks"]:
            detail.append("・".join(transcript.LANDMARK_LABELS[k] for k in item["marks"]))
        if item["tools"]:
            detail.append("ツール " + ", ".join(
                f"{k}×{v}" for k, v in sorted(item["tools"].items(),
                                              key=lambda kv: -kv[1])[:4]))
        if detail:
            w("      " + " / ".join(detail))
    w("")
    return elided


def item_lines(out, cwd, turns, branch):
    """扱っている件と私の立場のセクション。戻り値は (PR か None, 会話に出てきた他の番号, gh で引けなかった訳)。"""
    w = out.append
    numbers = pick_reference([turn["ask"] for turn in turns])
    # 呼ばれた頻度の高い番号から順に当てる。issue の番号や消えた PR は gh が
    # 失敗して None になるので次の候補へ、全部外れたらブランチの PR に落とす
    pr, failures, others = None, [], []
    for number in numbers[:3]:
        pr = role_on(cwd, failures, number)
        if pr:
            break
    if not pr and branch:
        pr = role_on(cwd, failures)
    if pr:
        w("## 扱っている件と、私の立場")
        draft = "・下書き" if pr.get("isDraft") else ""
        w(f"  #{pr.get('number')} {pr.get('title', '')}"
          f"（{str(pr.get('state', '')).lower()}{draft}）")
        w(f"  {pr.get('url', '')}")
        w(f"  **私の立場: {pr['role']}**")
        others = [n for n in numbers if n != str(pr.get("number"))]
        if others:
            w("  会話に出てきた他の番号: " + ", ".join("#" + n for n in others[:OTHERS_SHOWN])
              + (f" ほか {len(others) - OTHERS_SHOWN} 件" if len(others) > OTHERS_SHOWN else ""))
        w("")
    return pr, others, failures


def commit_lines(out, cwd, started):
    """このセッションの間に入ったコミットのセクション（開始の時刻が分かり、コミットがあるときだけ）。"""
    if started:
        since = started.strftime("%Y-%m-%dT%H:%M:%S")
        log = (localgit.git("log", "--oneline", f"--since={since}", "-20", cwd=cwd) or "").strip()
        if log:
            lines = log.splitlines()
            out.append(f"## このセッションの間に入ったコミット — {len(lines)} 件")
            out.extend("  " + line for line in lines)
            out.append("")


def local_lines(out, cwd):
    """いまローカルに残っているもののセクション。"""
    w = out.append
    dirty, tree = changemap.working_tree(cwd)
    w("## いまローカルに残っているもの")
    if dirty is None:
        w("  未コミットの変更: 読めなかった（git status が失敗した）")
    elif dirty:
        w(f"  未コミット {len(dirty)} 件: " + ", ".join(dirty[:8])
          + ("…" if len(dirty) > 8 else ""))
        # 木は「全体のどこを触っているか」を IDE の変更一覧と同じ形で見せる。周辺の追跡ファイルを
        # 薄く並べるので、変更ファイルの名前だけより場所が読める。そのまま diff の枠に貼れる
        w("  木（行頭 + が新規・~ が変更・- が削除。そのまま diff の枠に貼る）:")
        out.extend(tree)
        out.extend(changemap.frames_section(cwd, dirty))
    else:
        w("  未コミットの変更なし")
    w("")


def unseen_lines(out, turns, total, topic, elided, pr, others, failures):
    """見ていないもの。上限や話題で外した分は、件数と「それで何を見落としうるか」まで書く（/catchup と同じ）。
    件数だけでは、読む人がこの報告のどこを疑えばよいか分からない。"""
    w = out.append
    w("見ていないもの:")
    w("  - 私の返答は各ターンの冒頭だけ。続きと、ツールに渡した中身は記録の側にある")
    if elided:
        w(f"  - 間の {elided} 往復（--full で出る）。そこで決めたことがあれば見落とす")
    if topic and total > len(turns):
        w(f"  - 話題「{topic}」が出なかった往復 {total - len(turns)} 件。言い換えで呼ばれていれば見落とす")
    if pr and len(others) > OTHERS_SHOWN:
        w(f"  - 会話に出てきた他の番号のうち、呼ばれた回数の少ない（同じ回数なら前に呼ばれた） {len(others) - OTHERS_SHOWN} 件。その件が今の作業に効いていれば見落とす")
    if not pr and failures:
        # 扱っている件を出せなかった訳。番号が issue だった・ブランチに PR がない、もここに出る
        w("  - 扱っている件と立場（gh で引けなかった: " + " / ".join(failures[:4])
          + (f" ほか {len(failures) - 4} 件" if len(failures) > 4 else "") + "）")
    w("  - 記録に残らないやり取り（別のセッション・チャット・口頭）")
    w("  - 題は序盤に付いたまま更新されない。古い可能性がある")


def frame_one(cwd, path):
    """--frame path: 1 file の未コミットの変更を枠で上限なしに（コードは関数まるごと、散文は前後 PROSE_CONTEXT 行）。
    追跡 file で diff に中身がなければ（変更なし・バイナリ・mode・改名だけ）止まる。未追跡の新規は先頭と
    骨組み。file がなければ []。"""
    text = changemap.frame_diff(cwd=cwd, rev="HEAD", paths=(path,))
    if text is None:
        sys.exit("ローカルの git diff が失敗した（枠は出せない）")
    info = changeframe.framed_diff(text).get(path)
    if info:
        return [f"    === {path} " + ("（新規）" if info["new"] else f"（{changeframe.JUMP_NOTE}）")
                + filelang.lang_tag(path)] \
            + changeframe.frame_lines(path, info, cap=None)
    if path in localgit.tracked_set(cwd, [path]):
        sys.exit(f"{path} は追跡 file で、未コミットの変更が diff にない（変更なし・バイナリ・mode・改名だけ）")
    return changemap.new_file_rows(cwd, path, "未追跡の新規")


def parser():
    p = argparse.ArgumentParser(
        description="このセッションで何が起きたかを、追いつける形で並べる")
    p.add_argument("--frame", metavar="path",
                   help="この file の未コミットの変更だけを、関数まるごとの枠で全部出す（上限なし）。"
                        "セッション記録は読まない")
    p.add_argument("--limit", type=int, default=25,
                   help="出す往復の上限（既定 25。超えたら間を省く）")
    p.add_argument("--full", action="store_true",
                   help="全往復を省かず、依頼と返答も切り詰めずに出す（返答は最初のひとまとまりのまま）")
    p.add_argument("--topic", nargs="+", metavar="語",
                   help="この語句が出た往復だけを出す（/catchup が番号でない語で呼ばれたとき）。"
                        "複数の語は 1 つの語句として続けて当てる")
    outfile.add_flag(p)
    return p


def main(argv=None):
    a = parser().parse_args(argv)

    if not a.out:
        return report(a)
    return outfile.run_to_file(lambda: report(a), "what-am-i-doing")


def report(a):
    topic = " ".join(a.topic).strip() if a.topic else None
    if a.topic and not topic:
        sys.exit("--topic には話題の語句を渡す（空だった）")

    cwd = pathlib.Path.cwd()
    if a.frame:
        lines = frame_one(cwd, a.frame)
        if not lines:
            sys.exit(f"{a.frame} がない（path はリポジトリのルートからの相対）")
        print("\n".join(lines))
        return 0
    path, note = transcript.transcript_path(
        pathlib.Path(claude_auth.config_dir(os.environ)), os.environ.get("CLAUDE_CODE_SESSION_ID"), cwd)
    if not path:
        sys.exit(f"このディレクトリ（{cwd}）のセッション記録が見つからない: {note}")

    title, turns, first, touched, notes = read(path)
    print(render(title, turns, stamp(first) or touched, touched, cwd, a.full, a.limit,
                 topic=topic, note="。".join(n for n in [note, *notes] if n) or None))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"what-am-i-doing.py が想定外の例外で停止: {type(e).__name__}: {e}")
