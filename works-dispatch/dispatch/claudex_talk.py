"""アカウントの設定のフォルダの中の読み方。設定のフォルダの決め方と、そこにある会話の記録（transcript）の読み方を持つ。
読むだけで、書かず、外のコマンドも起動しない。Claude Code を起動する・止める・消す・扱うのは claudex.py、信頼の印は claudex_trust.py。
"""

import calendar
import json
import os
import re
import time


PLUGINS_FILE = "installed_plugins.json"   # 設定のフォルダの plugins/ の下の、入れたプラグインの控え
TAIL_BYTES = 262144   # 会話の記録の終わりから読む大きさ（tail_lines。最後の答えの行が入る大きさ）


def settings_folder(config_dir, env):
    """そのアカウントの設定のフォルダ（config_dir、無ければ env の CLAUDE_CONFIG_DIR、無ければ ~/.claude。~ は広げない）。"""
    return config_dir or env.get("CLAUDE_CONFIG_DIR") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".claude")


def config_dirs(home):
    """home の下の、このツールの設定のフォルダ（入れたプラグインの控え PLUGINS_FILE を持つ ~/.claude*）を ~/ からの名前で並べる。"""
    return sorted("~/" + n for n in os.listdir(home)
                  if n.startswith(".claude") and os.path.isfile(os.path.join(home, n, "plugins", PLUGINS_FILE)))


def transcript(payload):
    """会話の記録のファイルの場所（無ければ None）。"""
    return payload.get("transcript_path")


def payload_of(session, path):
    """会話の id（session）と記録の場所（path）から、フックの入力の形（transcript・session_id で読める物）を作る。フックの入力を
    持たないコマンド（compacts.compact_here の --compact）が、フックと同じ判断の口を使うため。"""
    return {"session_id": session, "transcript_path": path}


def tail_lines(payload):
    """会話の記録（transcript_path）の終わりの方（TAIL_BYTES）の行の並び。記録が無い・読めなければ None。頭の行は切れていることがある。"""
    path = transcript(payload)
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - TAIL_BYTES))
            return f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None


def running_tasks(payload, shells):
    """ターンの終わりに裏で動いている処理の数。分からなければ None。Stop フックの入力に裏の処理の一覧（background_tasks。
    run_in_background の Bash・裏で立てたサブエージェント〔Agent〕・Monitor など。https://code.claude.com/docs/en/hooks#stop-input）
    が在れば、その中の status が running の物を数える（2026-10-17 に 2.1.301 で、裏のサブエージェントが running で載り、終わった後のターンでは
    空なのを見た）。一覧の無い版では、裏の Bash を数える口 shells（background_shells。裏のサブエージェントは見えない）を呼ぶ。"""
    tasks = payload.get("background_tasks")
    if isinstance(tasks, list):
        return sum(1 for t in tasks if isinstance(t, dict) and t.get("status") == "running")
    return shells()


def running_ids(payload):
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


def queued_inputs(payload):
    """会話の記録（transcript_path）の終わりの方で、入力の待ち行列に積まれて（enqueue）まだ取り出されていない物の数。読めなければ 0。
    積まれた物（裏の処理の終わりの知らせ・人の文など）は、ふつうはターンの終わりの直後に Claude Code が次のターンの文として渡し、会話を
    再開させる。裏の処理が会話の最後の答えの最中に終わると、その処理は Stop フックの入力の裏の処理の一覧（background_tasks）から消え、
    終わりの知らせはまだ待ち行列に在る（2026-10-27 に 2.1.311 で再現した。my_notes のタスク f1d5c5）。ただし、積まれたまま渡らない物も
    在り（会話の記録で、Monitor の知らせ〔<task-notification>〕の積んだ行が取り出されないままの物を見た。2.1.289。人が入力フィールドに
    書きかけている間に積まれた物も渡らないことがある）、取り出しの行を書かずに消えると、数は多いまま残る。
    なので、この数で会話が再開すると決めてかからない（Stop フックは差し戻さないが、待ち受けが確かめる。wake_warm.Late）。"""
    depth = 0
    for line in tail_lines(payload) or []:
        if QUEUE_ROW not in line:
            continue   # 速さのための絞り込み。読むのは type が待ち行列の行の物だけ
        try:
            row = json.loads(line)
        except ValueError:  # noqa: S112
            continue   # 読み始めの切れた行や書きかけの行は飛ばす
        if not isinstance(row, dict) or row.get("type") != QUEUE_ROW:
            continue
        if row.get("operation") == "enqueue":
            depth += 1
        elif row.get("operation") in QUEUE_TAKE:
            depth = max(0, depth - 1)   # 読み始めより前に積まれた物の取り出し（読み始めでは待ち行列を空と見る）
    return depth


def resumers(payload, shells):
    """ターンの終わりの後に会話を再開させうる物の数: 裏で動いている処理（running_tasks）と、入力の待ち行列に積まれてまだ渡されていない物
    （queued_inputs）。裏で動いている処理が在れば記録を読まない。"""
    running = running_tasks(payload, shells)
    if running:
        return running
    return queued_inputs(payload) or running   # 裏の処理の数が分からず（None）、待ち行列も空なら None のまま返す


def talk_dir(config_dir, cwd, env=None):
    """その作業フォルダの会話の記録の置き場（<設定のフォルダ>/projects/<フォルダの字の英数字でない字を - にした物>。記録は
    その中の <会話の id>.jsonl）。設定のフォルダの決め方は settings_folder。"""
    env = os.environ if env is None else env
    folder = settings_folder(config_dir, env)
    return os.path.join(os.path.expanduser(folder), "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd)))


def talks(config_dir, cwd, env=None):
    """その作業フォルダの会話の記録（置き場は talk_dir）の (書いた時刻, 名前) の並び。置き場が無いか読めなければ None。"""
    try:
        return [(e.stat().st_mtime, e.name) for e in os.scandir(talk_dir(config_dir, cwd, env)) if e.name.endswith(".jsonl") and e.is_file()]
    except OSError:
        return None


def last_text(payload, limit=400):
    """会話の記録（transcript_path）の終わりの方で、最後の答え（assistant の行）の字の部分の頭 limit 字。字の無い答え（ツールを呼ぶだけの
    行）は飛ばす。記録が無い・読めない・字の答えが無ければ None。--nudge が、問いを出して止まった部署の会話の問いを出すのに使う。"""
    for line in reversed(tail_lines(payload) or []):
        try:
            row = json.loads(line)
        except ValueError:  # noqa: S112
            continue   # 読み始めの切れた行や書きかけの行は飛ばす
        content = (row.get("message") or {}).get("content") if isinstance(row, dict) and row.get("type") == "assistant" else None
        texts = [x.get("text") for x in content if isinstance(x, dict) and x.get("type") == "text" and x.get("text")] \
            if isinstance(content, list) else []
        text = " ".join(" ".join(texts).split())
        if text:
            return text if len(text) <= limit else text[:limit] + "…"
    return None


def last_model(payload):
    """会話の記録（transcript_path）の終わりの方で、最後に答えたモデルの名前。記録が無い・読めない・答えの行が無ければ None。"""
    for line in reversed(tail_lines(payload) or []):   # 記録を読めなければモデルは分からない（呼んだ側は表に無いモデルの倍率で見る）
        try:
            row = json.loads(line)
        except ValueError:  # noqa: S112
            continue   # 読み始めの切れた行や書きかけの行は飛ばす
        model = (row.get("message") or {}).get("model") if isinstance(row, dict) and row.get("type") == "assistant" else None
        if isinstance(model, str) and model.startswith("claude-"):
            return model
    return None


# compact の要約の行（compact の後の会話の最初の user の行。字は「This session is being continued from a previous conversation…」で
# 始まる）に Claude Code が付ける印（2026-10-24 の Claude Code 2.1.310 の会話の記録で読んだ）
COMPACT_SUMMARY = "isCompactSummary"


def _texts(content):
    """行の message.content の text の塊の字の並び（字のままの content は 1 つの塊）。"""
    if isinstance(content, str):
        return [content]
    return [c["text"] for c in content or [] if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]


RESUMED_BY = ("<task-notification>", "<local-command-")


def turn_replies(path):
    """会話の記録のファイル（path）を頭から読み、本体の会話のターンごとの (そのターンを始めた文, そのターンの最後の答えの字) の並び。
    ターンを始めるのは、人の文かフックの知らせの行（字の塊を持つ user の行）。ツールの結果の行・会話が足した行（isMeta）・compact の
    要約の行と、裏の処理の終わりの知らせ・スラッシュコマンドの出力の行（RESUMED_BY の字で始まる行。前のターンの続き）はターンを始めない。
    サブエージェントの行は飛ばす。答えの字の無いターン（/exit など）は並べない。読めなければ空の並び。"""
    turns = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:  # noqa: S112
                    continue   # 書きかけの行は飛ばす
                if not isinstance(row, dict) or row.get("isSidechain") or not isinstance(row.get("message"), dict):
                    continue
                content = row["message"].get("content")
                if row.get("type") == "user":
                    starts = not row.get("isMeta") and not row.get(COMPACT_SUMMARY) and not (
                        isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content))
                    texts = _texts(content) if starts else []
                    if texts and texts[0].lstrip().startswith(RESUMED_BY):
                        continue   # 前のターンの続き。答えは前のターンの答えとして拾う（前のターンが無ければ捨てる）
                    if texts:
                        turns.append(["\n".join(texts), ""])
                elif row.get("type") == "assistant" and turns:
                    reply = "\n".join(_texts(content)).strip()
                    if reply:
                        turns[-1][1] = reply
    except OSError:
        return []
    return [(said, reply) for said, reply in turns if reply]


def last_reply(payload):
    """会話の記録（transcript_path）の終わりの方の、本体の会話の最後のターンの (答えの字, そのターンを始めた文)。答えの字は最後の答えの行の
    text の塊をつないだ物、始めた文はその前の最後の文の行（人の文か、フックの知らせ。ツールの結果の行は飛ばす）の字。サブエージェントの行は
    飛ばす。compact の要約の行（COMPACT_SUMMARY が真の user の行。要約の中に前の文を引くので、引いた文で当たる）で始まったターンの始めた
    文は空の字にする。記録を読めなければ None（答えか文が無ければ、その分は空の字）。"""
    lines = tail_lines(payload)
    if lines is None:
        return None
    reply = None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:  # noqa: S112
            continue   # 記録の終わりから読むので、頭の切れた行と書きかけの行は読み飛ばす（答えが読めなければ空を返す）
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content") if isinstance(row.get("message"), dict) else None
        if row.get("type") == "assistant" and reply is None:
            texts = [c["text"] for c in content or [] if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]
            reply = "\n".join(texts).strip() or None
        elif row.get("type") == "user":
            if row.get(COMPACT_SUMMARY):
                return reply or "", ""
            if isinstance(content, str):
                return reply or "", content
            texts = [c["text"] for c in content or [] if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)]
            if texts:
                return reply or "", "\n".join(texts)
    return reply or "", ""


# 会話の記録の、フックが会話に渡した文（止まる前のフックの差し戻しと、待ち受けが会話に送った文）の印。字は
# `Stop hook blocking error from command "<出来事>": <フックの文>`（2026-10-25 の 2.1.31x の記録で読んだ。<task-notification> と
# <system-reminder> に包まれて届く）と、前の版の `Stop hook feedback:\n<フックの文>`
HOOK_SAID = re.compile(r'hook blocking error from command "([^"]*)":\s*')
HOOK_FEEDBACK = "Stop hook feedback:\n"
HOOK_SAID_WITHIN = 400   # 印は文の頭から 400 字の内に在る（包みの <task-notification> などの後。2026-10-28 の記録の 386 件はどれも 100〜199 字目）
_COMMAND_NAME = re.compile(r"<command-name>([^<]*)</command-name>")


def project_places(home, folder):
    """そのアカウントの設定のフォルダの projects の下の、プロジェクトごとのフォルダのパスの並び。会話の記録が無ければ空。"""
    root = os.path.join(home, folder[2:], "projects")
    try:
        return [e.path for e in os.scandir(root) if e.is_dir()]
    except OSError:   # このアカウントに会話の記録が無い
        return []


def talk_of(session, home=None):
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


def talk_files(home=None, since=None):
    """アカウントごとの設定のフォルダ（config_dirs）の会話の記録（projects/<フォルダ>/<会話の id>.jsonl。サブエージェントの記録は
    入らない）を、会話の id → パスの表で返す。同じ id の記録が複数のアカウントに在れば（部署が別のアカウントへ移ると写る）一番大きい物。
    since（秒）より前に最後に書いた記録は入れない。"""
    home = home or os.path.expanduser("~")
    found = {}
    for folder in config_dirs(home):
        for place in project_places(home, folder):
            try:
                entries = [e for e in os.scandir(place) if e.name.endswith(".jsonl") and e.is_file()]
            except OSError:   # noqa: S112 読む間に消えたフォルダは飛ばす
                continue
            for e in entries:
                st = e.stat()
                if since is not None and st.st_mtime < since:
                    continue
                sid = e.name[:-6]
                if sid not in found or st.st_size > found[sid][0]:
                    found[sid] = (st.st_size, e.path)
    return {sid: path for sid, (_, path) in found.items()}


def _epoch_of(text):
    try:
        return calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")) + float("0" + text[19:].rstrip("Z")[:4])
    except (TypeError, ValueError):
        return None


def _said(content):
    """user の行の字から (by, event, text)。by は hook（フックの文。event はその出来事）・notice（裏の処理の知らせ）・command（打ち込んだ
    スラッシュコマンド。text はその名前）・person（人の文）。コマンドの出力の行は None。"""
    text = "\n".join(_texts(content))
    if not text.strip():
        return None
    m = HOOK_SAID.search(text, 0, HOOK_SAID_WITHIN)   # 人の文が引いた印は、頭から離れた所に在るので拾わない
    if m:
        body = text[m.end():]
        return "hook", m.group(1), body.split("</system-reminder>", 1)[0].strip()
    if text.startswith(HOOK_FEEDBACK):
        return "hook", "Stop", text[len(HOOK_FEEDBACK):].strip()
    stripped = text.lstrip()
    if stripped.startswith("<task-notification>"):
        return "notice", None, stripped
    m = _COMMAND_NAME.search(stripped[:200])
    if m:
        return "command", None, m.group(1).strip()
    if stripped.startswith("<local-command-"):
        return None
    return "person", None, text


def _compact_event(row, at):
    """compact_boundary の行を、会話の要約の出来事（compact）にする。"""
    meta = row.get("compactMetadata") or {}
    return {"type": "compact", "at": at, "trigger": meta.get("trigger"),
            "pre": int(meta.get("preTokens") or 0), "post": int(meta.get("postTokens") or 0)}


def _add_request(events, by_id, row, at):
    """assistant の行の使用量を、要求の出来事（request）に足す。同じ要求の行は最後の行の値で上書きし、使用量の無い行は飛ばす。"""
    msg = row["message"]
    u, model = msg.get("usage"), msg.get("model")
    if not isinstance(u, dict) or not isinstance(model, str) or model.startswith("<"):
        return
    rid = row.get("requestId") or msg.get("id") or object()   # 鍵の無い行は、ほかの行とまとめない
    c = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w1 = int(c.get("ephemeral_1h_input_tokens") or 0)
    got = {"model": model, "input": int(u.get("input_tokens") or 0), "write_1h": w1,
           "write_5m": int(c.get("ephemeral_5m_input_tokens", (u.get("cache_creation_input_tokens") or 0) - w1) or 0),
           "read": int(u.get("cache_read_input_tokens") or 0), "output": int(u.get("output_tokens") or 0)}
    if rid in by_id:
        by_id[rid].update(got)
    else:
        by_id[rid] = {"type": "request", "at": at, **got}
        events.append(by_id[rid])


def _said_event(row, at):
    """user の行を、ターンを始めた文の出来事（said）にする。ツールの結果の行・コマンドの出力の行は None。"""
    content = row["message"].get("content")
    if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
        return None
    said = _said(content)
    if not said:
        return None
    return {"type": "said", "at": at, "by": said[0], "event": said[1], "text": said[2]}


def talk_events(path, marks=()):
    """会話の記録のファイルを、本体の会話（サブエージェントの行を除く）の出来事の並びに読み替える。marks を渡せば、記録の字にそのどれも
    無いときは読まずに None を返す（集計で関わりの無い会話を飛ばす）。読めなければ None。出来事は表で、type ごとに:
    - request: 要求 1 回（同じ要求の行は最後の行の使用量を採る）。at（最初の行の時刻の秒）・model・input・write_5m・write_1h・read・output
      （トークン）
    - said: ターンを始めた文。at・by（_said）・event（フックの出来事の名前。フックでなければ None）・text
    - compact: 会話の要約。at・trigger（auto か manual）・pre・post（前と後のトークン）
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return None
    if marks and not any(m in raw for m in marks):
        return None
    events, by_id = [], {}
    for line in raw.splitlines():
        try:
            row = json.loads(line)
        except ValueError:   # noqa: S112 書きかけの最後の行など、読めない行は飛ばす
            continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        kind, at = row.get("type"), _epoch_of(row.get("timestamp"))
        if kind == "system" and row.get("subtype") == "compact_boundary":
            events.append(_compact_event(row, at))
        elif kind == "assistant" and isinstance(row.get("message"), dict):
            _add_request(events, by_id, row, at)
        elif kind == "user" and isinstance(row.get("message"), dict) and not row.get("isMeta") and not row.get(COMPACT_SUMMARY):
            said = _said_event(row, at)
            if said:
                events.append(said)
    return events
