"""会社の形（.claude/company.toml）と dispatch の設定（dispatch.toml）の、読む鍵と外した鍵の一覧。一覧はここ 1 か所に持ち、読む側
（nodes/tree.py・roleload.py・nodes/land.py・config.py）は、ここで知らない鍵と外した鍵を拾う。

知らない鍵（書き間違い・新しい版の鍵）と外した鍵（前の版で読んでいた鍵）は、読み飛ばす前に注記に出す（壊れたら機械が知らせる標準
docs/standards/breakage-detection.md の決まり 3）。止めるかは読む側が決める。ゲートを持つ所（役の deliver_check・ask_check などと、
取り込みの決まり [land]）は止め、ほかは注記だけにする（Kubernetes のフィールドの検査の Strict と Warn。
https://kubernetes.io/docs/reference/using-api/api-concepts/#field-validation ）。消えた鍵や書き間違えた鍵がゲートだった場合、黙って
通すとチェックを緩めるため。

中を見ない表: 役の [roles.settings] と受け持ちの settings（Claude Code に渡す中身。ただし SETTINGS_OWN の鍵だけは works-dispatch が読む）、ツールの inputSchema（JSON Schema）、[[land.after]] と [[task.after]] の input（ツールに渡す中身）。
鍵を足す・外すときは、読む側と一緒にここを直す（試験 test_known_keys が今の会社の形の見本で、知らない鍵が 0 件かを確かめる）。
"""

from __future__ import annotations

import typing

if typing.TYPE_CHECKING:
    from collections.abc import Mapping

# 役の [roles.settings] と受け持ちの settings の中で、Claude Code の設定でなく works-dispatch が読む鍵。起動するときは外し、
# 中身に替えて渡す（autoCompactPercent は、その会話だけの環境変数 CLAUDE_AUTOCOMPACT_PCT_OVERRIDE。rolelaunch.chat_settings。
# 形は rolelaunch.compact_problem が見る）
SETTINGS_OWN = ("autoCompactPercent",)

# 会社の形の表ごとの、読む鍵。表の名前は TOML の書き方の表の名前（頂きは ""、[land.roles.<役>] は land.roles）
COMPANY = {
    "": ("name", "description", "desk", "gh_user", "shared_instructions", "default_role", "desk_role", "roles", "skills", "land",
           "task", "note_check"),
    "roles": ("name", "instructions", "model", "effort", "account", "settings", "deliver", "deliver_check", "holders", "ask_check",
              "ask_holders", "lifetime", "context", "rent_or_buy", "machine", "tools", "former_names"),
    "roles.tools": ("name", "title", "description", "inputSchema", "command", "fallback_role", "paths"),
    "skills": ("id", "name", "description", "role", "model", "effort", "settings", "account", "start", "lifetime", "rent_or_buy",
               "paths"),
    "skills.start": ("report_to", "brief", "text", "every", "by"),
    "land": ("mode", "gate", "check", "main", "pr_check", "queue", "batch", "roles", "after", "baselines"),
    "land.roles": ("mode", "gate", "check", "main", "pr_check"),
    "land.after": ("role", "tool", "input"),
    "task": ("after",),
    "task.after": ("role", "tool", "input"),
}
# 会社の形の外した鍵: 表 → {鍵: 行き先（読まなくなった訳と、代わりに書く所）}。読まずに注記を出すだけ（古い鍵を読む期間は置かない。
# 持ち主 2026-10-31「全部入れ替えたらいいでしょ？」）。外した鍵の役も --deliver・--ask を止める（roleload.load の odd）が、ゲートの鍵でない
# 寿命・会話・keepalive の鍵（RETIRED_UNGATED）は止めない（会社の形を書き直すまで、その会社の部署がタスクも結果報告もできなくなるため）
_LIFE = "部署の寿命は lifetime（per-ask・until-idle・always）に替えた"
_ROB = "keepalive と要約（compact）の判断は、書かなくても全部の部署で効く。切るときだけ rent_or_buy = false を書く"
_BUMP = ("main に入れるコマンドは版を上げなくなった。プラグインの版は commit の SHA に任せる（claude-plugins の "
         "docs/adr/0078-plugin-version-is-commit-sha.md）。会社の形から消してよい")
COMPANY_RETIRED = {
    "roles": {"persistent": f"{_LIFE}。persistent = true は lifetime = \"always\"",
              "fresh": "次のタスクのときの会話は context（new・carry）に替えた。fresh = true は context = \"new\"",
              "keepalive": _ROB},
    "skills": {"on_demand": f"{_LIFE}。on_demand = true は lifetime = \"until-idle\"",
               "per_ask": f"{_LIFE}。on_demand = true と per_ask = true は lifetime = \"per-ask\"",
               "keepalive": _ROB},
    "land": {"bump": _BUMP},
    "land.roles": {"bump": _BUMP},
}

RETIRED_UNGATED = ("persistent", "fresh", "keepalive")

# dispatch の設定の表ごとの、読む鍵
CONFIG = {
    "": ("limit_percent", "limits_dir", "move_early_percent", "move_early_reset_hours", "hours_margin_minutes",
         "accounts", "repos"),
    "accounts": ("name", "command", "config_dir", "keychain_service", "limits", "plan", "hours", "named_only", "max_open", "token_file"),
    "repos": ("repo", "second_prompt_file", "source", "copy_files", "copy_from", "gh_user"),
}
CONFIG_RETIRED = {
    "": {"reset_soon_hours": "週の切り替わりの近さは、アカウントを選ぶ点数（5 時間の残りの割合 ÷ 週の切り替わりまでの時間）に入ったので、"
                             "24 時間などの線は要らなくなった。設定から消してよい"},
    "repos": {"clone_root": "0.3.0 で外した。作業場はブランチごとの git worktree で作る。設定から消してよい",
              "task_cwd": "0.5.0 で外した。部署は自分の作業場で起動する。設定から消してよい"},
}


def odd(table: str, d: object, known: Mapping[str, tuple[str, ...]] = COMPANY, retired: Mapping[str, Mapping[str, str]] = COMPANY_RETIRED) -> list[tuple[str, str | None]]:
    """表 d（dict）の鍵のうち、知らない物と外した物。[(鍵, 外した鍵なら行き先・知らない鍵なら None)]。書いた順。d が表でなければ空。"""
    if not isinstance(d, dict):
        return []
    gone = retired.get(table, {})
    return [(k, gone.get(k)) for k in d if k not in known[table]]


def say(where: str, key: str, gone: str | None) -> str:
    """知らない鍵か外した鍵の注記の 1 行。外した鍵は、知らない鍵と分けて行き先を添える。"""
    if gone:
        return f"{where}: 外した鍵 {key} は読まない（{gone}）"
    return f"{where}: 知らない鍵 {key}（読まない。書き間違いか、この版の知らない鍵）"


def _rows(raw: Mapping[str, object], key: str) -> list[object]:
    got = raw.get(key, [])
    return got if isinstance(got, list) else []


def _notes(where: str, table: str, row: object) -> list[str]:
    """表 row（known_keys の表の名前 table）の、知らない鍵と外した鍵の注記の並び。"""
    return [say(where, k, g) for k, g in odd(table, row)]


def _entry(path: str, table: str, i: int, row: object) -> str:
    """並びの表の i 件目の、注記に書く場所（`<path>: roles[0]（調べ）`）。"""
    name = row.get("name") if isinstance(row, dict) else None
    return f"{path}: {table}[{i}]" + (f"（{name}）" if isinstance(name, str) else "")


def company(raw: Mapping[str, object], path: str) -> list[str]:
    """会社の形の全部の表の、知らない鍵と外した鍵の注記の並び。形の違う表（並びのはずが表など）は、読む側が problems に書くのでここでは見ない。"""
    out = _notes(path, "", raw)
    for i, r in enumerate(_rows(raw, "roles")):
        where = _entry(path, "roles", i, r)
        out += _notes(where, "roles", r)
        for j, t in enumerate(_rows(r, "tools") if isinstance(r, dict) else []):
            out += _notes(f"{where} の tools[{j}]", "roles.tools", t)
    for i, s in enumerate(_rows(raw, "skills")):
        where = _entry(path, "skills", i, s)
        out += _notes(where, "skills", s) + (_notes(f"{where} の start", "skills.start", s.get("start")) if isinstance(s, dict) else [])
    out += land(raw.get("land"), path)
    task = raw.get("task")
    if isinstance(task, dict):
        out += _notes(f"{path}: task", "task", task)
        for i, x in enumerate(_rows(task, "after")):
            out += _notes(f"{path}: task.after[{i}]", "task.after", x)
    return out


ALL = object()   # land の role に渡す、[land.roles.<役>] を全部見る印（会社の形の全体を見るとき）


def land(raw: object, path: str, role: object = ALL) -> list[str]:
    """[land] の表（raw）の、知らない鍵と外した鍵の注記の並び。role に役の名前を渡せば、[land.roles.<役>] はその役の物だけ見る（取り込みに
    効く物）。役の無い部署（None）は、どの役の物も見ない（land.read_rules がどの役の物も重ねないのと同じ）。"""
    if not isinstance(raw, dict):
        return []
    out = [say(f"{path}: land", k, g) for k, g in odd("land", raw)]
    roles = raw.get("roles", {})
    for name, layer in (roles.items() if isinstance(roles, dict) else ()):
        if role is ALL or name == role:
            out += [say(f"{path}: land.roles.{name}", k, g) for k, g in odd("land.roles", layer)]
    for i, x in enumerate(_rows(raw, "after")):
        out += [say(f"{path}: land.after[{i}]", k, g) for k, g in odd("land.after", x)]
    return out
