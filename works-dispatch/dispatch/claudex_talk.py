"""アカウントの設定のフォルダの中の読み方。設定のフォルダの決め方と、そこにある会話の記録（transcript）の読み方を持つ。
読むだけで、書かず、外のコマンドも起動しない。Claude Code を起動する・止める・消す・扱うのは claudex.py、信頼の印は claudex_trust.py。
"""

from __future__ import annotations

import json
import os
import re
import typing

from kit import filex

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from talktypes import Attachment, Content, TalkRow
    from collections.abc import Callable, Iterable, Iterator, Mapping
    from porttypes import Payload

PLUGINS_FILE = "installed_plugins.json"   # 設定のフォルダの plugins/ の下の、入れたプラグインの控え
TAIL_BYTES = 262144   # 会話の記録の終わりから読む大きさ（tail_lines。最後の答えの行が入る大きさ）


def settings_folder(config_dir: str | None, env: Mapping[str, str]) -> str:
    """そのアカウントの設定のフォルダ（config_dir、無ければ env の CLAUDE_CONFIG_DIR、無ければ ~/.claude。~ は広げない）。"""
    return config_dir or env.get("CLAUDE_CONFIG_DIR") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".claude")


def config_dirs(home: str) -> list[str]:
    """home の下の、このツールの設定のフォルダ（入れたプラグインの控え PLUGINS_FILE を持つ ~/.claude*）を ~/ からの名前で並べる。"""
    return sorted("~/" + n for n in os.listdir(home)
                  if n.startswith(".claude") and os.path.isfile(os.path.join(home, n, "plugins", PLUGINS_FILE)))


def transcript(payload: Payload) -> str | None:
    """会話の記録のファイルの場所（無ければ None）。"""
    return payload.get("transcript_path")


def payload_of(session: SessionId | None, path: str | None) -> Payload:
    """会話の id（session）と記録の場所（path）から、フックの入力の形（transcript・session_id で読める物）を作る。フックの入力を
    持たないコマンド（compacts.compact_here の --compact）が、フックと同じ判断の口を使うため。"""
    out: Payload = {}
    if session:
        out["session_id"] = session
    if path:
        out["transcript_path"] = path
    return out


def tail_lines(payload: Payload) -> list[str] | None:
    """会話の記録（transcript_path）の終わりの方（TAIL_BYTES）の行の並び。記録が無い・読めなければ None。頭の行は切れていることがある。"""
    path = transcript(payload)
    if not isinstance(path, str):
        return None
    try:
        return filex.tail(path, TAIL_BYTES).decode("utf-8", "replace").splitlines()
    except OSError:
        return None


def _texts(content: Content) -> list[str]:
    """行の message.content の text の塊の字の並び（字のままの content は 1 つの塊）。"""
    if isinstance(content, str):
        return [content]
    return [c["text"] for c in content or [] if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]


def _rows(lines: Iterable[str]) -> Iterator[TalkRow]:
    """会話の記録の行の字の並びのうち、読めた行（dict）。書きかけの最後の行と、終わりから読んだときの切れた頭の行は飛ばす。"""
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:  # noqa: S112 上の 2 つの行
            continue
        if isinstance(row, dict):
            yield typing.cast("TalkRow", row)


def _own_rows(lines: Iterable[str]) -> Iterator[TalkRow]:
    """_rows のうち、本体の会話の行（サブエージェントの行を除く）。"""
    return (row for row in _rows(lines) if not row.get("isSidechain"))


def _is_tool_result(content: Content) -> bool:
    """行の message.content がツールの結果か。"""
    return isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content)


def running_tasks(payload: Payload, shells: Callable[[], int | None]) -> int | None:
    """ターンの終わりに裏で動いている処理の数。分からなければ None。Stop フックの入力に裏の処理の一覧（background_tasks。
    run_in_background の Bash・裏で立てたサブエージェント〔Agent〕・Monitor など。https://code.claude.com/docs/en/hooks#stop-input）
    が在れば、その中の status が running の物を数える（2026-10-17 に 2.1.301 で、裏のサブエージェントが running で載り、終わった後のターンでは
    空なのを見た）。一覧の無い版では、裏の Bash を数える口 shells（background_shells。裏のサブエージェントは見えない）を呼ぶ。"""
    tasks = payload.get("background_tasks")
    if isinstance(tasks, list):
        return sum(1 for t in tasks if isinstance(t, dict) and t.get("status") == "running")
    return shells()


def running_ids(payload: Payload) -> list[str] | None:
    """ターンの終わりに裏で動いている処理の id の並び（並べ替えた物）。Stop フックの入力に裏の処理の一覧が無ければ None
    （running_tasks の一覧の無い版。そのときは数しか分からない）。"""
    tasks = payload.get("background_tasks")
    if not isinstance(tasks, list):
        return None
    return sorted(str(t.get("id")) for t in tasks if isinstance(t, dict) and t.get("status") == "running")


# 会話の記録の、入力の待ち行列の行（type が queue-operation）の operation のうち、取り出す物。ターンの終わりの後に次のターンの文として
# 渡す dequeue と、ターンの途中に添えて渡すか、渡さずに除く remove（2026-10-27 の Claude Code 2.1.311 の会話の記録で読んだ）
QUEUE_ROW = "queue-operation"
QUEUE_TAKE = ("dequeue", "remove")


def queued_inputs(payload: Payload) -> int:
    """会話の記録（transcript_path）の終わりの方で、入力の待ち行列に積まれて（enqueue）まだ取り出されていない物の数。読めなければ 0。
    積まれた物（裏の処理の終わりの知らせ・人の文など）は、ふつうはターンの終わりの直後に Claude Code が次のターンの文として渡し、会話を
    再開させる。裏の処理が会話の最後の答えの最中に終わると、その処理は Stop フックの入力の裏の処理の一覧（background_tasks）から消え、
    終わりの知らせはまだ待ち行列に在る（2026-10-27 に 2.1.311 で再現した。my_notes のタスク f1d5c5）。ただし、積まれたまま渡らない物も
    在り（会話の記録で、Monitor の知らせ〔<task-notification>〕の積んだ行が取り出されないままの物を見た。2.1.289。人が入力フィールドに
    書きかけている間に積まれた物も渡らないことがある）、取り出しの行を書かずに消えると、数は多いまま残る。
    なので、この数で会話が再開すると決めてかからない（Stop フックは差し戻さないが、待ち受けが確かめる。wake_warm.Late）。"""
    depth = 0
    for row in _rows(line for line in tail_lines(payload) or [] if QUEUE_ROW in line):   # 字で絞るのは速さのため
        if row.get("type") != QUEUE_ROW:
            continue
        if row.get("operation") == "enqueue":
            depth += 1
        elif row.get("operation") in QUEUE_TAKE:
            depth = max(0, depth - 1)   # 読み始めより前に積まれた物の取り出し（読み始めでは待ち行列を空と見る）
    return depth


def resumers(payload: Payload, shells: Callable[[], int | None]) -> int | None:
    """ターンの終わりの後に会話を再開させうる物の数: 裏で動いている処理（running_tasks）と、入力の待ち行列に積まれてまだ渡されていない物
    （queued_inputs）。裏で動いている処理が在れば記録を読まない。"""
    running = running_tasks(payload, shells)
    if running:
        return running
    return queued_inputs(payload) or running   # 裏の処理の数が分からず（None）、待ち行列も空なら None のまま返す


def talk_dir(config_dir: str | None, cwd: str, env: Mapping[str, str] | None = None) -> str:
    """その作業フォルダの会話の記録の置き場（<設定のフォルダ>/projects/<フォルダの字の英数字でない字を - にした物>。記録は
    その中の <会話の id>.jsonl）。設定のフォルダの決め方は settings_folder。"""
    env = os.environ if env is None else env
    folder = settings_folder(config_dir, env)
    return os.path.join(os.path.expanduser(folder), "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))


def talks(config_dir: str | None, cwd: str, env: Mapping[str, str] | None = None) -> list[tuple[float, str]] | None:
    """その作業フォルダの会話の記録（置き場は talk_dir）の (書いた時刻, 名前) の並び。置き場が無いか読めなければ None。"""
    try:
        return [(e.stat().st_mtime, e.name) for e in os.scandir(talk_dir(config_dir, cwd, env)) if e.name.endswith(".jsonl") and e.is_file()]
    except OSError:
        return None


def last_text(payload: Payload, limit: int = 400) -> str | None:
    """会話の記録（transcript_path）の終わりの方で、最後の答え（assistant の行）の字の部分の頭 limit 字。字の無い答え（ツールを呼ぶだけの
    行）は飛ばす。記録が無い・読めない・字の答えが無ければ None。--nudge が、問いを出して止まった部署の会話の問いを出すのに使う。"""
    for row in _rows(reversed(tail_lines(payload) or [])):
        content = (row.get("message") or {}).get("content") if row.get("type") == "assistant" else None
        text = " ".join(" ".join(_texts(content if isinstance(content, list) else None)).split())
        if text:
            return text if len(text) <= limit else text[:limit] + "…"
    return None


def last_model(payload: Payload) -> str | None:
    """会話の記録（transcript_path）の終わりの方で、最後に答えたモデルの名前。記録が無い・読めない・答えの行が無ければ None。"""
    for row in _rows(reversed(tail_lines(payload) or [])):   # 記録を読めなければモデルは分からない（呼んだ側は表に無いモデルの倍率で見る）
        model = (row.get("message") or {}).get("model") if row.get("type") == "assistant" else None
        if isinstance(model, str) and model.startswith("claude-"):
            return model
    return None


# compact の要約の行（compact の後の会話の最初の user の行。字は「This session is being continued from a previous conversation…」で
# 始まる）に Claude Code が付ける印（2026-10-24 の Claude Code 2.1.310 の会話の記録で読んだ）
COMPACT_SUMMARY = "isCompactSummary"


HUMAN: typing.Final = "human"   # 会話の記録の行の origin の kind: 人が入力フィールドに打った文


RESUMED_BY = ("<task-notification>", "<local-command-")


def _add_turn(turns: list[list[str]], row: TalkRow) -> None:
    """会話の記録の 1 行を、ターンの並び [[始めた文, 最後の答え]] に足す（turn_replies の読み方）。"""
    content = row["message"].get("content")
    if row.get("type") == "user":
        starts = not row.get("isMeta") and not row.get(COMPACT_SUMMARY) and not _is_tool_result(content)
        texts = _texts(content) if starts else []
        # RESUMED_BY の行は前のターンの続き。答えは前のターンの答えとして拾う（前のターンが無ければ捨てる）
        if texts and not texts[0].lstrip().startswith(RESUMED_BY):
            turns.append(["\n".join(texts), ""])
    elif row.get("type") == "assistant" and turns:
        reply = "\n".join(_texts(content)).strip()
        if reply:
            turns[-1][1] = reply


def turn_replies(path: str) -> list[tuple[str, str]]:
    """会話の記録のファイル（path）を頭から読み、本体の会話のターンごとの (そのターンを始めた文, そのターンの最後の答えの字) の並び。
    ターンを始めるのは、人の文かフックの知らせの行（字の塊を持つ user の行）。ツールの結果の行・会話が足した行（isMeta）・compact の
    要約の行と、裏の処理の終わりの知らせ・スラッシュコマンドの出力の行（RESUMED_BY の字で始まる行。前のターンの続き）はターンを始めない。
    サブエージェントの行は飛ばす。答えの字の無いターン（/exit など）は並べない。読めなければ空の並び。"""
    turns: list[list[str]] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for row in _own_rows(f):
                if isinstance(row.get("message"), dict):
                    _add_turn(turns, row)
    except OSError:
        return []
    return [(said, reply) for said, reply in turns if reply]


def last_reply(payload: Payload) -> tuple[str, str] | None:
    """会話の記録（transcript_path）の終わりの方の、本体の会話の最後のターンの (答えの字, そのターンを始めた文)。答えの字は最後の答えの行の
    text の塊をつないだ物、始めた文はその前の最後の文の行（人の文か、フックの知らせ。ツールの結果の行は飛ばす）の字。サブエージェントの行は
    飛ばす。compact の要約の行（COMPACT_SUMMARY が真の user の行。要約の中に前の文を引くので、引いた文で当たる）で始まったターンの始めた
    文は空の字にする。記録を読めなければ None（答えか文が無ければ、その分は空の字）。"""
    lines = tail_lines(payload)
    if lines is None:
        return None
    reply = ""
    for row in _own_rows(reversed(lines)):
        content = row["message"].get("content") if isinstance(row.get("message"), dict) else None
        if row.get("type") == "assistant" and not reply:
            reply = "\n".join(_texts(content if isinstance(content, list) else None)).strip()
        elif row.get("type") == "user":
            texts = _texts(content)
            if row.get(COMPACT_SUMMARY):
                return reply, ""
            if texts:
                return reply, "\n".join(texts)
    return reply, ""


def origin_kind(row: TalkRow) -> str | None:
    """本体の会話に届いた文の行の出どころ（origin の kind。人が打った文は HUMAN、知らせは task-notification）。ターンを始めた文は user の行に、
    ターンの途中に届いた文は attachment の行の queued_command に在る（2026-12-31 に 2.1.358 の会話の記録で読んだ）。origin を書かない行
    （/clear などのコマンド・ツールの結果）・文の行でない行・サブエージェントの行は None。"""
    if row.get("isSidechain"):
        return None
    holder: TalkRow | Attachment | None = row if row.get("type") == "user" else None
    if row.get("type") == "attachment":
        got = row.get("attachment")
        holder = got if isinstance(got, dict) and got.get("type") == "queued_command" else None
    origin = holder.get("origin") if holder else None
    return origin.get("kind") or "" if isinstance(origin, dict) else None


def human_times(path: str, mark: str) -> tuple[list[float], bool]:
    """会話の記録のファイル（path）の、人が打った文（origin_kind が HUMAN）の時刻の並び（古い順）と、最後の人の文より後に、字 mark を含む知らせが
    会話に届いたか。読めない・人の文が無い・origin を書かない版の Claude Code の記録なら ([], False)。長いターンでは最後の人の文が終わりの方
    （TAIL_BYTES）に無いので、頭から読む（字で絞ってから JSON を読む）。"""
    from kit import timex   # 窓口のターンの終わりだけが使う（毎回走るフックの起動で読む物を増やさない）
    times: list[float] = []
    told = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for row in _rows(line for line in f if f'"{HUMAN}"' in line or mark in line):
                kind = origin_kind(row)
                at = timex.epoch(row.get("timestamp")) if kind == HUMAN else None
                if at is not None:
                    times.append(at)
                    told = False
                elif kind:   # 人の文でない知らせ（ツールの結果や答えが mark を引いた行は、出どころが無いので数えない）
                    told = told or mark in json.dumps(row, ensure_ascii=False)
    except OSError:
        return [], False
    return sorted(times), told and bool(times)


TURN_ROWS = ("user", "assistant")   # 会話の記録の行のうち、ターンが動いた印の type（人の文・知らせ・ツールの結果と、答え）
# 窓に打った /reload-plugins・/compact などのコマンドの行の字の頭。user の行だが、Claude Code が自分で済ませてモデルに渡さず、ターンを始めない。
# origin の無い行をまとめて外さないのは、ターンを始める行（Stop フックの差し戻し・claude -p の文など）にも origin が無いため（2026-12-31 に、この機械の
# 会話の記録 500 本で読んだ。2.1 系）
COMMAND_ROWS = ("<command-name>", "<local-command-")


def _command_row(row: TalkRow) -> bool:
    """user の行が、モデルに渡らないコマンドの行（COMMAND_ROWS）か。"""
    message = row.get("message")
    texts = _texts(message.get("content")) if isinstance(message, dict) else []
    return bool(texts) and texts[0].lstrip().startswith(COMMAND_ROWS)


def turn_row(line: str | bytes) -> bool:
    """会話の記録（transcript_path の JSONL）の 1 行がターンの行（type が TURN_ROWS）か。読めない行はターンの行と見ない。
    ターンの行でない行（ターンの終わりのフックの要約・手が空いた会話の要約 away_summary など）と、コマンドの行（COMMAND_ROWS）は、会話が
    止まっていても足される。モデルに渡るコマンド（スキルなど）で始まったターンは、続く答えの行で分かる。
    サブエージェントの行（isSidechain）は本体の会話のターンでないので数えない。終えたターンの答えの行は Stop のフックより前に
    書かれる（2026-10-24 に my_notes の調べものの記録の 17 回のターンの終わりで、答えの行が stop_hook_summary より前に在るのを見た）。"""
    try:
        row = json.loads(line)
    except ValueError:
        return False
    if not isinstance(row, dict):
        return False
    talk = typing.cast("TalkRow", row)
    return talk.get("type") in TURN_ROWS and not talk.get("isSidechain") and not (talk.get("type") == "user" and _command_row(talk))


def project_places(home: str, folder: str) -> list[str]:
    """そのアカウントの設定のフォルダの projects の下の、プロジェクトごとのフォルダのパスの並び。会話の記録が無ければ空。"""
    root = os.path.join(home, folder[2:], "projects")
    try:
        return [e.path for e in os.scandir(root) if e.is_dir()]
    except OSError:   # このアカウントに会話の記録が無い
        return []


def talk_of(session: SessionId | None, home: str | None = None) -> str | None:
    """会話の id（session）の記録（アカウントごとの設定のフォルダ〔config_dirs〕の projects/<フォルダ>/<会話の id>.jsonl）のパス。
    同じ id の記録が複数のアカウントに在れば（部署が別のアカウントへ移ると写る）一番大きい物。無ければ None。フックの入力を持たない
    コマンド（compacts.compact_here）が、属性の会話の id から記録を引くのに使う。"""
    if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,180}", session):
        return None
    home = home or os.path.expanduser("~")
    best = None
    try:
        folders = config_dirs(home)
    except OSError:
        return None
    for folder in folders:
        for place in project_places(home, folder):
            path = os.path.join(place, session + ".jsonl")
            try:
                size = os.path.getsize(path)
            except OSError:   # noqa: S112 この会話の記録はこのフォルダに無い
                continue
            if best is None or size > best[0]:
                best = (size, path)
    return best and best[1]
