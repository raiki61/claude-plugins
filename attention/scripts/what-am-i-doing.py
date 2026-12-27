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

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import pathlib
import sys
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import changeframe  # noqa: E402 — 変更の枠（--frame の 1 file）。/catchup と共用
import changemap  # noqa: E402 — 変更ファイルの木と変更の中身のセクション。/catchup と共用
from kit import extcmd  # noqa: E402 — 外のコマンドを上限の秒つきで走らせる下回り（attention で共用）
import filelang  # noqa: E402 — 枠の見出しの言語名
from kit import localgit  # noqa: E402 — ローカルの git（ブランチ・log・追跡の有無）
from vendor import claude_auth  # noqa: E402 — 設定のフォルダの決め方（リポジトリの libs/claude-auth/ の写し）
from stance import stance  # noqa: E402 — 立場の判定。/catchup と共用
import outfile  # noqa: E402 — 報告をファイルへ逃がす共通部。/catchup と共用
import transcript  # noqa: E402 — 会話の記録の置き場と区切りの操作
from ghtext import refs  # noqa: E402 — #番号の拾い方。/catchup・/whose-turn と共用

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


# 「会話に出てきた他の番号」に並べる数。超えた分は件数を書き、「見ていないもの」にも載せる
OTHERS_SHOWN = 7


@dataclasses.dataclass
class Turn:
    """往復 1 つ。返答とツールの数と目印は後の行で足す。"""

    at: object  # 依頼の行の timestamp
    ask: str
    reply: str = ""
    tools: dict[str, int] = dataclasses.field(default_factory=dict)
    marks: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class PullRequest:
    """扱っている PR と、そこでの自分の立場。"""

    number: str
    title: str
    state: str
    draft: bool
    url: str
    role: str


def pick_reference(asks: Iterable[str]) -> list[str]:
    """会話で呼ばれた番号を、本題である見込みの高い順に並べる。

    立場はブランチの PR ではなく会話の本題で決めたい。本題はたいてい依頼者が
    繰り返し番号で呼ぶので、頻度の高い順（同数なら後に呼ばれた方）にする。
    ブランチから引くと、別件のブランチに居るだけで別の PR を拾う（実測: レビューの
    セッションで、たまたま居たブランチの PR #1595 を本題として出した）。"""
    count: dict[str, int] = {}
    last: dict[str, int] = {}
    for i, text in enumerate(asks):
        for hit in map(str, refs(text)):
            count[hit] = count.get(hit, 0) + 1
            last[hit] = i
    return sorted(count, key=lambda n: (-count[n], -last[n]))


def gh(cwd: extcmd.Where, failures: list[str], *args: str) -> str:
    """gh を呼ぶ。認証切れ・ネットなし・PR なしは失敗であって異常ではないので、止めずに空文字を返し、
    呼び出し側でセクションごと落とす（材料が減るだけで、判定は壊れない）。ただし失敗は failures に
    「何を打って何と言われたか」で積み、報告の「見ていないもの」に出す——黙って落とすと、
    「読めなかった」が「扱っている PR はない」と同じに見える。失敗の文は読んで分岐しない（出すだけ）。"""
    done = extcmd.run(["gh", *args], cwd=cwd, timeout=20)
    if done.code != 0:
        why = done.err if done.code is None else (done.err.strip().splitlines() or [f"終了コード {done.code}"])[-1]
        failures.append(f"gh {' '.join(args[:3])}: {why}")
        return ""
    return done.out.strip()


def role_on(cwd: extcmd.Where, failures: list[str], number: str | None = None) -> PullRequest | None:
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
        pr: Any = json.loads(raw)
    except json.JSONDecodeError as e:
        failures.append(f"gh {' '.join(args[:3])}: 出力が JSON でない（{e}）")
        return None
    if not isinstance(pr, dict):
        failures.append(f"gh {' '.join(args[:3])}: 出力が JSON の object でない")
        return None
    me = gh(cwd, failures, "api", "user", "--jq", ".login")
    role = _role(pr, me) if me else "判定できない（gh の認証ユーザを取れない）"
    return PullRequest(number=str(pr.get("number")), title=str(pr.get("title", "")), state=str(pr.get("state", "")),
                       draft=bool(pr.get("isDraft")), url=str(pr.get("url", "")), role=role)


def _role(pr: dict[str, object], me: str) -> str:
    """gh pr view の答えと私の login から、立場の文を作る。"""
    author = _login(pr.get("author")) or ""
    requested = [_login(r) for r in _items(pr.get("reviewRequests"))]

    def mine(items: object) -> bool:
        return any(_login(x.get("author") if isinstance(x, dict) else None) == me for x in _items(items))

    reviewed = mine(pr.get("reviews"))
    label = stance(me, author, True, requested, reviewed,
                   [_login(a) for a in _items(pr.get("assignees"))],
                   reviewed or mine(pr.get("comments")))
    if author == me:
        return label
    # 作者と依頼先は、私が作者でないときに読む人が次に要る名前なので添える
    return (f"{label}（作者は {author}、レビュー依頼は "
            + (", ".join(r for r in requested if r) or "誰にも出ていない") + "）")


def _login(node: object) -> str | None:
    """GitHub の利用者の形の値の login。無ければ None。"""
    login = node.get("login") if isinstance(node, dict) else None
    return login if isinstance(login, str) else None


def _items(value: object) -> list[object]:
    """並びならそのまま、ほか（null など）は空。"""
    return value if isinstance(value, list) else []


def take_prompt(rec: transcript.Record, turns: list[Turn], unknown: dict[str, int]) -> None:
    """user のレコード 1 件から、依頼者が打った発言なら新しい往復を始め、知らない promptSource なら数える。"""
    source = transcript.prompt_source(rec.prompt_source)
    body = (transcript.content_text(rec.content) or "").strip() if source == "human" else ""
    if body:
        turns.append(Turn(at=rec.timestamp, ask=body))
    elif source == "unknown":
        value = str(rec.prompt_source)
        unknown[value] = unknown.get(value, 0) + 1


def read_notes(unknown: dict[str, int], replies: int, turns: list[Turn]) -> list[str]:
    """記録の形が変わったかもしれない印（知らない promptSource・返答だけで依頼が 0 件）の注記の並び。"""
    notes = [n for n in [transcript.unknown_sources_note(unknown)] if n]
    if replies and not turns:
        notes.append(f"返答が {replies} 件あるのに、打った発言が 0 件だった。コマンドだけの会話でなければ、"
                     "Claude Code が記録の形（promptSource の値）を変えたかもしれない")
    return notes


def _records(path: pathlib.Path) -> Iterator[transcript.Record]:
    """記録の行を 1 つずつ。書きかけ・壊れた行は飛ばす。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                raw: Any = json.loads(line)
            except json.JSONDecodeError:  # noqa: S112 書きかけ・壊れた行は飛ばす
                continue
            rec = transcript.record(raw)
            if rec is None:
                raise TypeError(f"記録の行が JSON の object でない: {type(raw).__name__}")
            yield rec


def read(path: pathlib.Path) -> tuple[str | None, list[Turn], object, dt.datetime, list[str]]:
    """記録を 1 度なめて、題と往復の並びを組み立てる。

    往復は「依頼者が打った発言」から次の発言までを 1 つとして数える。返答もツールの使用も
    その区間に属させる——どの依頼に対して何をしたかが、ここで結びつく。

    依頼者の発言は promptSource で拾う（tool_result も user レコードとして落ちるので、これで絞らないと
    ツールの出力が依頼に化ける。実測: 219 件中 189 件が tool_result）。見分け方は
    transcript.prompt_source で、知らない値と、返答が有るのに依頼が 0 件のことは注記の並びで返す。"""
    title: str | None = None
    first_ts: object = None
    turns: list[Turn] = []
    unknown: dict[str, int] = {}
    replies = 0
    for rec in _records(path):
        first_ts = first_ts or rec.timestamp
        if rec.kind == "ai-title":
            title = rec.title or title
        elif rec.kind == "user":
            take_prompt(rec, turns, unknown)
        elif rec.kind == "assistant":
            replies += 1
            if turns:
                add_reply(turns[-1], rec.content)
    notes = read_notes(unknown, replies, turns)
    return title, turns, first_ts, dt.datetime.fromtimestamp(path.stat().st_mtime), notes


def add_reply(turn: Turn, content: object) -> None:
    """返答 1 件（assistant のレコードの content）を、その往復の返答とツールの数と目印に足す。"""
    said = transcript.content_text(content) or ""
    # 返答は最初のひとまとまりだけ。以降はツールを挟んだ続きで、冒頭に結論が来る
    if said.strip() and not turn.reply:
        turn.reply = said.strip()
    if not isinstance(content, list):
        return
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "tool_use":
            continue
        name = str(b.get("name", "?"))
        turn.tools[name] = turn.tools.get(name, 0) + 1
        given = b.get("input")
        for key in transcript.landmarks(given.get("command") if isinstance(given, dict) else None):
            if key not in turn.marks:
                turn.marks.append(key)


def about(turn: Turn, phrase: str) -> bool:
    """往復が話題の語句を含むか（依頼と返答の冒頭で見る。大文字小文字と空白の連なりは区別しない）。
    語ごとの OR にはしない——「さっきの 4 件」を「4」「件」で当てると、ほぼ全往復が残る（実測）。"""
    text = " ".join((turn.ask + " " + turn.reply).split()).lower()
    return " ".join(phrase.split()).lower() in text


def stamp(raw: object) -> dt.datetime | None:
    t = transcript.timestamp(raw)
    return t.astimezone() if t else None


def squeeze(text: str, limit: int) -> str:
    s = " ".join(text.split())
    return s[:limit] + "…" if limit and len(s) > limit else s


def render(title: str | None, turns: list[Turn], started: dt.datetime, touched: dt.datetime, cwd: pathlib.Path,
           full: bool, limit: int, topic: str | None = None, note: str | None = None) -> str:
    out: list[str] = []
    w = out.append
    w(f"# このスレッド — {title or '（タイトルが付いていない）'}")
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


def turn_lines(out: list[str], turns: list[Turn], full: bool, limit: int, topic: str | None) -> int:
    """経過のセクション。上限を超えた往復は間を省く。戻り値は省いた往復の数。"""
    shown, elided = _elide(turns, len(turns) if full else limit)
    out.append("## 経過（依頼と、それに対して何をしたか）")
    if not turns:
        out.append("  この話題が出た往復はない" if topic else "  依頼の記録がまだない")
    for item in shown:
        out.append("")
        if item is None:
            out.append(f"  … 間の {elided} 往復は省いた（--full で全部出る）")
        else:
            out.extend(_turn_rows(item, full))
    out.append("")
    return elided


def _elide(turns: list[Turn], limit: int) -> tuple[list[Turn | None], int]:
    """上限を超えたら間の往復を省き、省いた所に None を置く。戻り値は (往復の並び, 省いた数)。"""
    if len(turns) <= limit:
        return [*turns], 0
    head = limit // 3
    return [*turns[:head], None, *turns[head - limit:]], len(turns) - limit


def _turn_rows(item: Turn, full: bool) -> list[str]:
    """往復 1 つ: 依頼・返答の冒頭・目印とツール。"""
    at = stamp(item.at)
    rows = [(f"  [{at:%m-%d %H:%M}] " if at else "  ") + squeeze(item.ask, 0 if full else 160)]
    if item.reply:
        rows.append("      → " + squeeze(item.reply, 0 if full else 200))
    detail = []
    if item.marks:
        detail.append("・".join(transcript.LANDMARK_LABELS[k] for k in item.marks))
    if item.tools:
        most = sorted(item.tools.items(), key=lambda kv: -kv[1])[:4]
        detail.append("ツール " + ", ".join(f"{k}×{v}" for k, v in most))
    if detail:
        rows.append("      " + " / ".join(detail))
    return rows


def item_lines(out: list[str], cwd: extcmd.Where, turns: list[Turn],
               branch: str) -> tuple[PullRequest | None, list[str], list[str]]:
    """扱っている件と私の立場のセクション。戻り値は (PR か None, 会話に出てきた他の番号, gh で引けなかった訳)。"""
    w = out.append
    numbers = pick_reference([turn.ask for turn in turns])
    # 呼ばれた頻度の高い番号から順に当てる。issue の番号や消えた PR は gh が
    # 失敗して None になるので次の候補へ、全部外れたらブランチの PR に落とす
    pr: PullRequest | None = None
    failures: list[str] = []
    others: list[str] = []
    for number in numbers[:3]:
        pr = role_on(cwd, failures, number)
        if pr:
            break
    if not pr and branch:
        pr = role_on(cwd, failures)
    if pr:
        w("## 扱っている件と、自分の立場")
        draft = "・下書き" if pr.draft else ""
        w(f"  #{pr.number} {pr.title}"
          f"（{pr.state.lower()}{draft}）")
        w(f"  {pr.url}")
        w(f"  **自分の立場: {pr.role}**")
        others = [n for n in numbers if n != pr.number]
        if others:
            w("  会話に出てきた他の番号: " + ", ".join("#" + n for n in others[:OTHERS_SHOWN])
              + (f" ほか {len(others) - OTHERS_SHOWN} 件" if len(others) > OTHERS_SHOWN else ""))
        w("")
    return pr, others, failures


def commit_lines(out: list[str], cwd: extcmd.Where, started: dt.datetime | None) -> None:
    """このセッションの間に入ったコミットのセクション（開始の時刻が分かり、コミットがあるときだけ）。"""
    if started:
        since = started.strftime("%Y-%m-%dT%H:%M:%S")
        log = (localgit.git("log", "--oneline", f"--since={since}", "-20", cwd=cwd) or "").strip()
        if log:
            lines = log.splitlines()
            out.append(f"## このセッションの間に入ったコミット — {len(lines)} 件")
            out.extend("  " + line for line in lines)
            out.append("")


def local_lines(out: list[str], cwd: extcmd.Where) -> None:
    """いまローカルに残っているもののセクション。"""
    w = out.append
    dirty, tree = changemap.working_tree(cwd)
    w("## いまローカルに残っているもの")
    if dirty is None or tree is None:
        w("  未コミットの変更: 読めなかった（git status が失敗した）")
    elif dirty:
        w(f"  未コミット {len(dirty)} 件: " + ", ".join(dirty[:8])
          + ("…" if len(dirty) > 8 else ""))
        # 木は「全体のどこを触っているか」を IDE の変更一覧と同じ形で見せる。周辺の追跡ファイルを
        # 薄く並べるので、変更ファイルの名前だけより場所が読める。そのまま diff の枠に貼れる
        w("  ツリー（行頭 + が新規・~ が変更・- が削除。そのまま diff のコードブロックに貼る）:")
        out.extend(tree)
        out.extend(changemap.frames_section(cwd, dirty))
    else:
        w("  未コミットの変更なし")
    w("")


def unseen_lines(out: list[str], turns: list[Turn], total: int, topic: str | None, elided: int,
                 pr: PullRequest | None, others: list[str], failures: list[str]) -> None:
    """見ていないもの。上限や話題で外した分は、件数と「それで何を見落としうるか」まで書く（/catchup と同じ）。
    件数だけでは、読む人がこの報告のどこを疑えばよいか分からない。"""
    w = out.append
    w("見ていないもの:")
    w("  - 自分の返答は各ターンの冒頭だけ。続きと、ツールに渡した中身は記録の側にある")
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
    w("  - タイトルは序盤に付いたまま更新されない。古い可能性がある")


def frame_one(cwd: extcmd.Where, path: str) -> list[str]:
    """--frame path: 1 file の未コミットの変更を枠で上限なしに（コードは関数まるごと、散文は前後 PROSE_CONTEXT 行）。
    追跡 file で diff に中身がなければ（変更なし・バイナリ・mode・改名だけ）止まる。未追跡の新規は先頭と
    骨組み。file がなければ []。"""
    text = changemap.frame_diff(cwd=cwd, rev="HEAD", paths=(path,))
    if text is None:
        sys.exit("ローカルの git diff が失敗した（コードブロックは出せない）")
    info = changeframe.framed_diff(text).get(path)
    if info:
        return [f"    === {path} " + ("（新規）" if info.new else f"（{changeframe.JUMP_NOTE}）")
                + filelang.lang_tag(path)] \
            + changeframe.frame_lines(path, info, cap=None)
    if path in localgit.tracked_set(cwd, [path]):
        sys.exit(f"{path} は追跡 file で、未コミットの変更が diff にない（変更なし・バイナリ・mode・改名だけ）")
    return changemap.new_file_rows(cwd, path, "未追跡の新規")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="このセッションで何が起きたかを、追いつける形で並べる")
    p.add_argument("--frame", metavar="path",
                   help="この file の未コミットの変更だけを、関数まるごとのコードブロックで全部出す（上限なし）。"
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


def main(argv: Sequence[str] | None = None) -> int:
    a = parser().parse_args(argv)

    if not a.out:
        return report(a)
    return outfile.run_to_file(lambda: report(a), "what-am-i-doing")


def report(a: argparse.Namespace) -> int:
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
