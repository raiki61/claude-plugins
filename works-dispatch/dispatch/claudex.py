"""Claude Code への口。dispatch で Claude Code を呼ぶ・その設定を触るのはこの 1 か所だけ。書くのは、裏の会話（claude --bg）を
止める stop と消す rm の 2 つ。フォルダの信頼の印は claudex_trust.py、会話の処理を ps で読むのは claudex_proc.py、設定のフォルダと
会話の記録を読むのは claudex_talk.py に分けてある。

開いている会話は `claude agents --json` で読む。Claude Code の文書は、これを外から会話の状態を読む公式の口としている。
返る 1 件の形は、2026-10-14 に 2.1.299 で見た `{"pid", "cwd", "kind", "startedAt", "sessionId", "name", "status"}`。
アカウントごとの一覧は、そのアカウントの設定のフォルダを CLAUDE_CONFIG_DIR に入れて呼ぶ。
起動するのはシェルの関数ではなく PATH の claude の実体（subprocess はシェルを通らない）。一覧を読むだけなので、認証のラッパは要らない。
"""

import json
import os
import re
import sys

import claudex_talk
import cmdrun
from vendor import claude_auth


NAME = "Claude Code"   # 使う人に見せる文で、この口の向こうのツールを呼ぶ名前（口の外の文はこれを差し込み、ツールの名前を書かない）
COMMAND = "claude"     # アカウントに起動のコマンドを書かないときの、会話を起動するコマンド
AGENT = "claude"       # 端末の口（herdr）が、ペインの前のこのツールの会話に付ける名前（ペインの agent）
CLEAR = "/clear"       # 会話を空にする打ち込み
COMPACT = "/compact"   # 会話を要約に置き換えて続ける打ち込み（後ろに焦点を付けられる）
EXIT = "/exit"         # 前の会話を終えてシェルに戻す打ち込み
RELOAD = "/reload-plugins"   # 起きている会話にプラグインを読み直させる打ち込み
CONFIG_ENV = "CLAUDE_CONFIG_DIR"   # アカウントの設定のフォルダを渡す環境変数
# rm・stop・attach が、その id の裏の会話が無いときに返す言葉の頭。2.1.303 は「No job matching」、2.1.340 は「No session matching」
# （2026-12-09 に rm・stop・attach で見た）。どちらも見分ける（no_session）
NO_JOB = ("No job matching", "No session matching")
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"   # Bash のツールの子に渡る、打った会話の id
PROJECT_ENV = "CLAUDE_PROJECT_DIR"   # stdio の MCP のサーバーに渡る、プロジェクトのルート（https://code.claude.com/docs/en/mcp ）
PID_ENV = "CLAUDE_PID"   # フックと Bash のツールの子に渡る、その会話の処理（Claude Code）の番号（v2.1.214 から。https://code.claude.com/docs/en/env-vars ）
JOB_ENV = "CLAUDE_JOB_DIR"   # 裏の会話の処理に渡る、その処理の置き場（名前が短い id）
EFFORT_ENV = "CLAUDE_EFFORT"   # Bash のツールの子に渡る、打った会話の今の effort
ENV_FILE = "CLAUDE_ENV_FILE"   # SessionStart のフックに渡る、Bash のツールのコマンドごとに先に走らせるシェルのファイル
LIST_COMMAND = "claude agents --json"   # 開いている会話の一覧を読むコマンド（使う人に見せる文で名指す）
REMOVE_COMMAND = "claude rm"            # 裏の会話を消すコマンド（同じ）
# 部署の裏の会話の設定に必ず重ねる値（会話に worktree を作らせず、先に作った作業場で働かせる）
FIXED_SETTINGS = {"worktree": {"bgIsolation": "none"}}
# 会話の本体のプロンプトキャッシュの寿命を選ぶ設定の名前と、受ける値の秒（ほかの値は無視される）。書かなければ、サブスクリプションの
# 含まれる使用量の中では 1 時間（https://code.claude.com/docs/en/prompt-caching の「Cache lifetime」）
CACHE_TTL_SETTING = "promptCacheTtl"
CACHE_TTLS = {"5m": 300, "1h": 3600}
CACHE_TTL_UNSET = 3600
# 寿命を選ぶ環境変数（同じ文書の「Choose the TTL yourself」。先に効く順に、5 分に決める物・寿命を値で選ぶ物。設定 promptCacheTtl はその
# 次で、1 時間を頼む物はさらにその次）と、キャッシュを切る物（「Disable prompt caching」。値が 1 で効く）
CACHE_TTL_FORCE_5M, CACHE_TTL_ENV, CACHE_TTL_ASK_1H = "FORCE_PROMPT_CACHING_5M", "CLAUDE_CODE_PROMPT_CACHE_TTL", "ENABLE_PROMPT_CACHING_1H"
CACHE_OFF_ENV = "DISABLE_PROMPT_CACHING"
# 自動の compact が打つ文脈の量（トークン）を選ぶ設定の名前と、それより先に効く環境変数と、受ける値の幅（値は 1000 倍の k・100 万倍の M を
# 後ろに付けてもよい）。どれも書かなければモデルに合わせた量で、1M の窓のモデルは約 967K（https://code.claude.com/docs/en/settings-reference の
# 「autoCompactWindow」、https://code.claude.com/docs/en/model-config の「Set the auto-compact window」。2026-10-24 に読んだ）
AUTO_COMPACT_SETTING, AUTO_COMPACT_ENV = "autoCompactWindow", "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
AUTO_COMPACT_RANGE = (100000, 1000000)
# 自動の compact を窓の何 % で打つか。会社の形の [roles.settings] と受け持ちの settings に書く works-dispatch の鍵（Claude Code の設定には
# 無い）で、起動するときに外し、その会話の --settings の env の環境変数 AUTO_COMPACT_PCT_ENV に替える（rolelaunch.chat_settings）。
# 環境変数は「Set the percentage (1-100) of the auto-compact window at which auto-compaction triggers. Lower values compact earlier in
# that window, and higher ones stop at its default threshold」「On native 1M models outside cloud sessions, it makes the default window
# 1M」（https://code.claude.com/docs/en/env-vars 。2026-12-06 に読んだ）。窓を書かなければ窓はモデルの文脈の上限になるので、モデルの
# 窓が広がっても割合を書き直さずに済む
AUTO_COMPACT_PCT_SETTING, AUTO_COMPACT_PCT_ENV = "autoCompactPercent", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"
AUTO_COMPACT_PCT_RANGE = (1, 100)
AUTO_COMPACT_PCT_DEFAULT = 50   # 会社の形の見本（inits）と、記録から線を読めないときの下の端（rentfx.BASE_AUTO_LINE）に使う割合
# 窓を書いていない会話の窓（モデルの文脈の上限）。今のモデル（Fable・Sonnet 5 以降・Haiku 5.5・Opus 4.7 以降）は 1M で、
# NO_1M_ENV が 1 なら 200K（https://code.claude.com/docs/en/model-config の「Default auto-compact thresholds」「Turn off 1M context」）。
# Claude Code は書いた窓もモデルの窓で頭を打つ。モデルの窓が替わったら、直すのはここ 1 か所。役の model は見ないので、1M の窓でない
# モデルの役は会社の形に autoCompactWindow でそのモデルの窓を書く（references/roles.md の autoCompactPercent）
MODEL_WINDOW, NO_1M_ENV, NO_1M_WINDOW = 1000000, "CLAUDE_CODE_DISABLE_1M_CONTEXT", 200000
# 自動の compact は窓のこの量だけ手前で打つ（同じ文書の「On auto at 400K, compaction runs at about 367K」「compaction runs at about
# 967K」）。割合が窓からこの量を引いた所より上なら、その所で止まる（「higher ones stop at its default threshold」）
AUTO_COMPACT_BUFFER = 33000
# キャッシュの書き込みと読みの値段の、ふつうの入力の値段への倍率（寿命の秒 → 書き込みの倍率）。読みはモデルで違い、表に無いモデルは
# 0.1 倍（https://platform.claude.com/docs/en/about-claude/pricing の「Model pricing」の表と注。2026-10-23 に読んだ）。表の鍵はモデルの名前の頭
CACHE_WRITE_RATE = {300: 1.25, 3600: 2.0}
CACHE_READ_RATE = 0.1
CACHE_READ_RATES = {"claude-opus-5-5": 0.05, "claude-sonnet-5-5": 0.05, "claude-fable-5-1": 0.025, "claude-mythos-5-1": 0.025}
LOCAL_SETTINGS = ".claude/settings.local.json"   # リポジトリの中の、会話が書くローカルだけの設定（許可の記録など。commit しない）
AGENT_WORKTREES = (".claude", "worktrees")   # リポジトリの中の、isolation: worktree のサブエージェントの作業場を切る置き場（https://code.claude.com/docs/en/worktrees ）
# 会話が起動するときにしか読まないファイル（/clear では読み直さない）。.claude/ の下（役の定義・設定・フックなど）と、ルートのこれら
STARTUP_DIR, STARTUP_FILES = ".claude/", ("CLAUDE.md", "CLAUDE.local.md", ".mcp.json")
# フックの入力の、会話の始まり・人の文の出来事の名前（hook_event_name）
START, PROMPT = "SessionStart", "UserPromptSubmit"
# フックが会話に足す文（additionalContext）の上限の字数と、超えたときに会話に入る頭の字数（https://code.claude.com/docs/en/hooks
# 「capped at 10,000 characters」「a preview of up to the first 2,000 characters」。上限を上げる設定は無い）
CONTEXT_LIMIT, CONTEXT_PREVIEW = 10000, 2000


class ClaudeError(Exception):
    pass


Error = ClaudeError   # 口の外が受ける名前（ports.chat.Error）


_default_runner = cmdrun.run   # 外のコマンドの既定の起動（出力を字で受ける。中身は cmdrun.py の 1 か所）


def _env(config_dir, base_env):
    env = dict(os.environ if base_env is None else base_env)
    # config_dir が無い（アカウントを切り替えない人）なら、その人の CLAUDE_CONFIG_DIR（有れば）をそのまま使う
    if config_dir:
        env["CLAUDE_CONFIG_DIR"] = os.path.expanduser(config_dir)
    return env


def sessions(config_dir, runner=_default_runner, base_env=None, include_done=False):
    """そのアカウントの会話の並び。include_done なら、終わった裏の会話（claude --bg）も入れる（--all）。
    裏の会話の 1 件は id（短い id）と state（working・blocked・done・failed・stopped）も持つ（2026-10-16 に 2.1.301 で見た）。"""
    env = _env(config_dir, base_env)
    argv = ["claude", "agents", "--json"] + (["--all"] if include_done else [])
    p = runner(argv, env=env)
    try:
        listed = json.loads(p.stdout)
    except ValueError:
        listed = None
    if p.returncode != 0 or not isinstance(listed, list):
        raise ClaudeError(f"claude agents --json（{config_dir or '既定のフォルダ'}）: "
                          f"{(p.stderr or p.stdout).strip()[:300]}")
    return listed


# 会話の一覧の 1 件の status（対話の会話のターン）と state（裏の会話）の、読み方を知っている値。None はフィールドの無い物（対話の会話に
# state は無く、終わった裏の会話に status は無い）。2026-10-19 に 2.1.303 で見た値（tests/samples/claude-agents.json。waiting の 1 件は
# 2026-10-31 に 2.1.314 で見た物の id と時刻を伏せた写し）と、文書の値（https://code.claude.com/docs/en/agent-view の「List sessions as
# JSON」の表。status は busy・waiting・idle のどれか）
KNOWN_STATUS = ("busy", "waiting", "idle", None)
KNOWN_STATE = ("working", "blocked", "done", "failed", "stopped", None)
# status のうち、ターンの途中の物。動いている busy と、確かめの画面（許可・Claude の問い・sandbox など）を開いて人の答えを待つ
# waiting（何を待つかはフィールド waitingFor に入る。同じ表の「What the session is blocked on」。2026-10-31 に 2.1.314 で、許可の確認で止まった裏の
# 会話が status=waiting・waitingFor=permission prompt・state=blocked なのを見た）。waiting の会話の窓に字を打つと、確かめの画面が受ける
MID_TURN = ("busy", "waiting")
WAITING = "waiting"


def unknown_values(listed):
    """会話の一覧（sessions の返り）の、読み方を知らない status と state の値の {"status=値": 件数}。コードは知っている値だけを
    名指しで比べるので、知らない値の会話は止まっても動いてもいないように見える（壊れの見つけ方の標準の決まり 3）。"""
    out = {}
    for item in listed:
        for key, known in (("status", KNOWN_STATUS), ("state", KNOWN_STATE)):
            v = item.get(key) if isinstance(item, dict) else None
            if v not in known:
                out[f"{key}={v}"] = out.get(f"{key}={v}", 0) + 1
    return out


# モデルの別名と、その読み替え先を決める環境変数（https://code.claude.com/docs/en/model-config 。settings.json の env に書ける）。
# default は別名でなく、--model を付けずに起動した会話のモデル（ANTHROPIC_MODEL。無ければ settings.json の model）。subagent はサブエージェントのモデル
MODEL_ENV = (("opus", "ANTHROPIC_DEFAULT_OPUS_MODEL"), ("sonnet", "ANTHROPIC_DEFAULT_SONNET_MODEL"),
             ("haiku", "ANTHROPIC_DEFAULT_HAIKU_MODEL"), ("fable", "ANTHROPIC_DEFAULT_FABLE_MODEL"),
             ("subagent", "CLAUDE_CODE_SUBAGENT_MODEL"), ("default", "ANTHROPIC_MODEL"))


def config_folder(config_dir, env):
    """そのアカウントの設定のフォルダの実の路（claudex_talk.settings_folder の ~ を広げ、リンクを解いた物）。2 つのアカウントが同じフォルダかを
    比べるときに使う。env に {} を渡せば、config_dir が無いときは環境変数を見ずに ~/.claude になる。"""
    return os.path.realpath(os.path.expanduser(claudex_talk.settings_folder(config_dir, env)))


def model_aliases(config_dir, env):
    """そのアカウントの設定のフォルダの settings.json に書いた、モデルの別名の読み替え先。{別名: モデルの名前}（MODEL_ENV の順）。
    書いていない別名は入れない（その別名は Anthropic のモデルのまま）。正本は settings.json で、dispatch の設定には写さない。
    中継（LiteLLM など）がその名前をさらに別のモデルへ送るか（付け替え）は、ここでは読まない。読めない・JSON でなければ {}。"""
    folder = claudex_talk.settings_folder(config_dir, env)
    try:
        with open(os.path.join(os.path.expanduser(folder), "settings.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    got = raw.get("env") if isinstance(raw.get("env"), dict) else {}
    out = {alias: got[key] for alias, key in MODEL_ENV if isinstance(got.get(key), str) and got[key]}
    if "default" not in out and isinstance(raw.get("model"), str) and raw["model"]:
        out["default"] = raw["model"]
    return out


# /catchup のコマンドのファイルの置き場。どちらでも呼び名は /<プラグイン名>:catchup で変わらない
CATCHUP_FILES = (("skills", "catchup", "SKILL.md"), ("commands", "catchup.md"))


def catchup_commands(config_dir):
    """そのアカウントで /catchup を受けるコマンドの名前（例 /attention:catchup）を、入っているプラグインから組み立てて返す。

    プラグインのコマンドは「/<plugin.json の名前>:<コマンドのファイル名>」で呼ぶ。人が画面で /catchup と打つと補完がプラグイン名を足すが、
    herdr は文字をそのまま送るので、名前を組み立てて送る。プラグイン名を固定の文字で持たず、/catchup のコマンドのファイル（スキルの skills/catchup/SKILL.md か、
    コマンドの commands/catchup.md。attention は 2026-10-18 に前者へ移した）を持つものを探す。
    数えるのはアカウント全体に入れたもの（scope が user）だけ。project の入れ方は、その projectPath の中の会話にしか効かない。
    """
    try:
        with open(os.path.join(os.path.expanduser(config_dir), "plugins", "installed_plugins.json"), encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError, TypeError):
        return []
    found = set()
    for entries in (record.get("plugins") or {}).values() if isinstance(record, dict) else ():
        for e in entries if isinstance(entries, list) else [entries]:
            if not isinstance(e, dict) or e.get("scope") != "user":
                continue
            path = e.get("installPath") or ""
            if not any(os.path.isfile(os.path.join(path, *p)) for p in CATCHUP_FILES):
                continue
            try:
                with open(os.path.join(path, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
                    name = json.load(f).get("name")
            except (OSError, ValueError, AttributeError):  # noqa: S112 plugin.json の読めない置き場は飛ばす
                continue
            if name:
                found.add(f"/{name}:catchup")
    return sorted(found)


def auth_env(env):
    """子に渡す環境（認証だけを足した写し）・足した段の名前・足せたか。会話の Bash の子には認証が渡らないので、会話から別の処理に
    Claude Code を起動させるときに使う。正本はリポジトリの libs/claude-auth/claude_auth.py の auth_env（写しは vendor/claude_auth.py）。"""
    out, note = claude_auth.auth_env(env)
    return out, note, claude_auth.added(note)


TASK_FLAGS = ("--name", "--bg", "--settings")


def missing_flags(runner=_default_runner, flags=TASK_FLAGS):
    """PATH の claude の `claude --help` に無い旗の並び。部署（--task）は、会話に名前を付け（--name。SendMessage の宛先になる）、
    裏の会話として起動し（--bg）、その会話にだけ効く設定を渡す（--settings）。起動できなければ全部。"""
    try:
        p = runner(["claude", "--help"])
    except OSError:
        return list(flags)
    text = p.stdout or "" if p.returncode == 0 else ""
    return [f for f in flags if f not in text]


def attach_id(entry, session_id=None):
    """`claude attach` に渡す会話の id。会話の一覧（claude agents --json）の短い `id`（8 字）を使う。Claude Code 2.1.301 の attach は
    長い id（sessionId。UUID）を「No job matching」と断る（まっさらな環境での 6 回目の試し）。一覧に無ければ、長い id の頭の 8 字
    （短い id は長い id の頭と同じ字だった）。"""
    if entry and entry.get("id"):
        return entry["id"]
    full = (entry or {}).get("sessionId") or session_id or ""
    return full.split("-")[0][:8] if full else None


def remove_session(config_dir, session_id, runner=_default_runner, base_env=None):
    """そのアカウントの裏の会話を消す（`claude rm <id>`）。書く口。(消えたか, claude の言葉)。
    rm は、どのリモートにも無い commit や確かめられないファイルのある worktree なら、消さずに断る（2026-10-16 に 2.1.301 で見た。
    会話が作った worktree でなければ、worktree は残して会話だけを消した）。鍵は要らず、設定のフォルダだけで通った。
    rm がその id の会話を見つけない（「No job matching」。2.1.303 で見た言葉）ときは、消す会話がもう無いので消えたとみなす（2026-10-20 に
    claude-plugins の部署の --retire が、一覧に在った止まった会話をこの言葉で断られて残った）。"""
    return _end_job(["claude", "rm", session_id], config_dir, runner, base_env)


def _end_job(argv, config_dir, runner, base_env):
    """裏の会話を終える claude のコマンド（rm・stop）を打つ。(通ったか、その id の会話がもう無いか, claude の言葉)。"""
    p = runner(argv, env=_env(config_dir, base_env))
    said = ((p.stdout or "") + (p.stderr or "")).strip()[:500]
    return p.returncode == 0 or no_session(said), said


def no_session(said):
    """claude の言葉が、その id の裏の会話が無いという断り（NO_JOB）か。"""
    return any(x in (said or "") for x in NO_JOB)


def stop_session(config_dir, job, runner=_default_runner, base_env=None):
    """そのアカウントの裏の会話を止める（`claude stop <id>`。会話の記録は残り、attach で戻せる）。書く口。(止まったか, claude の言葉)。
    窓に attach の画面が開いたままだと、attach が会話を再開させるので、先に窓をシェルに戻す（launch.to_shell）。
    stop がその id の裏の会話を見つけない（no_session）ときは、止める会話がもう無いので止まったとみなす（rm と同じ。2026-12-09 に、VM が
    落ちて裏の処理が消えた部署を手で --resume した窓で、/exit の後の stop がこの言葉で断られ、--move が止まる形だった）。"""
    return _end_job(["claude", "stop", job], config_dir, runner, base_env)


def job_tmp(config_dir, session_id, env=None):
    """裏の会話の一時の置き場（<設定のフォルダ>/jobs/<短い id>/tmp）。会話が残すと書いた物もここに在り、claude rm は会話と一緒に
    ここも消す（2026-10-17 に 2.1.301 で、--clean が消した部署の測りのツールがここと一緒に消えた）。設定のフォルダの決め方は
    claudex_talk.settings_folder と同じ（config_dir、無ければ env の CLAUDE_CONFIG_DIR、無ければ ~/.claude）。"""
    env = os.environ if env is None else env
    folder = claudex_talk.settings_folder(config_dir, env)
    return os.path.join(os.path.expanduser(folder), "jobs", attach_id({"sessionId": session_id}), "tmp")


def same_talk(entry, ids):
    """会話の一覧（sessions の返り）の 1 件が、ids（会話の長い id か、裏の会話の短い id の並び）のどれかの会話か。名前では見分けない
    （同じ名前の別の会話と、止めて終わりかけの同じ会話を取り違えない）。"""
    found = {x for x in ids if x}
    return bool(found) and (entry.get("sessionId") in found or entry.get("id") in found)


def latest(items, session_id, ancestors=()):
    """一覧のうち、その識別子の 1 件か None。同じ会話を一時停止したまま --resume で開き直すと、同じ sessionId の項目が古い処理と
    今の処理の 2 つ並ぶ（2026-10-16 に 2.1.301 で見た。古い方は状態 T のまま古い名前を持つ）。そのときは ancestors（呼んだ
    処理の親の pid）に当たる方、当たらなければ startedAt の新しい方を取る。"""
    hits = [s for s in items if s.get("sessionId") == session_id]
    mine = [s for s in hits if s.get("pid") in ancestors]
    return max(mine or hits, key=lambda s: s.get("startedAt") or 0, default=None)


def caller_pid(listed, session_id, ancestors=()):
    """呼んだ会話の処理（Claude Code）の番号（一覧の 1 件の pid）。見つからなければ None。選び方は caller と同じ。"""
    for items in listed.values() if session_id else ():
        s = latest(items, session_id, ancestors)
        if s:
            return s.get("pid") if isinstance(s.get("pid"), int) else None
    return None


def caller(listed, session_id, ancestors=()):
    """呼んだ会話（このコマンドを走らせている Claude Code の会話）の (アカウントの名, 会話の名前)。見つからなければ (None, None)。

    listed は アカウントの名 → そのアカウントの `claude agents --json` の並び。session_id は Claude Code が Bash のツールの子に渡す
    CLAUDE_CODE_SESSION_ID（文書は、フックに渡す session_id と同じ値で、外のツールと会話を結ぶのに使うと書く）。一覧はアカウントの
    設定のフォルダごとなので、その識別子が載っている一覧のアカウントが、呼んだ会話のアカウントである。同じ識別子が複数並ぶときの
    選び方は latest。"""
    if not session_id:
        return None, None
    for account, items in listed.items():
        s = latest(items, session_id, ancestors)
        if s:
            return account, s.get("name") or None
    return None, None


def session_of(env):
    """打った会話の id（SESSION_ENV）。Claude Code の外から打てば None。"""
    return env.get(SESSION_ENV)


def effort_of(env):
    """打った会話の今の effort（EFFORT_ENV）。分からなければ None。"""
    return env.get(EFFORT_ENV) or None


def job_of(env=os.environ):
    """この会話の裏の処理の短い id（`claude attach` に渡す物）。Claude Code は裏の会話（claude --bg）の処理に、置き場
    <設定のフォルダ>/jobs/<短い id> を CLAUDE_JOB_DIR で渡し、フックはそれを継ぐ。短い id は会話の id の頭と同じとは限らない
    （2026-10-17 に割り振りで、会話 081f72dd を短い id 8c4a1102 の処理が続けていた）。裏の会話でなければ None。"""
    d = (env.get(JOB_ENV) or "").rstrip("/\\")
    return os.path.basename(d) or None


def attached(argv, jobs):
    """その処理（起動の argv）が、jobs のどれかの裏の会話を開いた `claude attach <短い id>` か。"""
    return any(a == "attach" and i + 1 < len(argv) and argv[i + 1] in jobs for i, a in enumerate(argv))


def attach_view(commands):
    """窓の前で動くコマンドの並び（herdr の foreground）に、裏の会話（claude --bg）を開いた `claude attach` が居るか。その窓に打つ /exit は
    attach だけを閉じ、裏の会話は残って、窓には会話の一覧の画面（claude agents）が残る（タスク番号 6d442b・9dccfe）。"""
    return any(" attach " in f" {c} " for c in commands or ())


def attach_command(command, job):
    """そのアカウントの起動のコマンド（アカウントが無く None なら COMMAND）で、裏の会話 job を窓に開く 1 行。"""
    return f"{COMMAND if command is None else command} attach {job}"


def accounts_draft(found):
    """dispatch の設定の下書き（--init）の、アカウントの書き方の行。found は config_dirs の並び。"""
    return [
        "# アカウントを切り替えないなら accounts は書かない（claude を 1 つだけ使う）。",
        "# 切り替えるなら、名前・そのアカウントで Claude Code を起動するコマンド・そのコマンドが CLAUDE_CONFIG_DIR に入れるフォルダを並べる。",
        "# 鍵を自分で決めた名前の Keychain の項目に置いたなら keychain_service、使用率の枠の無いアカウント（Ollama など）は limits = false。",
        "# setup-token の鍵を、中身がその鍵だけのファイルに置いて起動するなら（Keychain の無い Linux・WSL など）、そのパスを token_file に書く（使用率の問い合わせが読む）。",
        "# 使える時間帯の決まったアカウントは hours に始まり・終わり・時刻の基準を書く（例 hours = \"08:00-16:00 UTC\"。基準は UTC か Asia/Tokyo などで、書き落とすと止まる）。",
        "# 名指しのときだけ使うアカウント（弱いモデルへ読み替わる中継など）は named_only = true（会社の形の account か --move --account で名指したときだけ使う）。",
        "# 会社の形の account で名指して部署を同時に何件まで立てるかは max_open（既定 1。同時に 1 件しか走らない口に合わせた数）。",
        "# setup-token の鍵だけで動かすアカウントは、プランを plan に書く（例 plan = \"default_claude_max_20x\"。limits.py plan がログインの記録からプランを読めないため）。",
        "# CLAUDE_CONFIG_DIR をシェルの環境でだけ入れて claude を起動する人も、そのフォルダを config_dir に書く（書かないと ~/.claude を見る）:",
        "# accounts = [",
        '#   { name = "main", command = "claude" },',
        '#   { name = "sub",  command = "<別のアカウントで起動するコマンド>", config_dir = "~/.claude-sub" },',
        '#   { name = "mine", command = "<コマンド>", config_dir = "~/.claude-mine", keychain_service = "<Keychain の項目の名前>" },',
        '#   { name = "wsl",  command = "<コマンド>", config_dir = "~/.claude-wsl", token_file = "~/.config/claude-tokens/wsl" },',
        '#   { name = "local", command = "<Ollama などで起動するコマンド>", limits = false },',
        '#   { name = "relay", command = "<中継で起動するコマンド>", config_dir = "~/.claude-relay", limits = false, named_only = true },',
        "# ]",
        f"# この機械で見つかった Claude Code の設定のフォルダ: {', '.join(found) or '無し'}",
    ]


def account_env(env, found):
    """アカウントの設定のフォルダを決めるための環境。CONFIG_ENV だけを found（ペインの新しいログインのシェルの値。無ければ消す）に替える。"""
    out = {k: v for k, v in env.items() if k != CONFIG_ENV}
    if found:
        out[CONFIG_ENV] = os.path.expanduser(found)
    return out


# ---- 会話の画面（端末の口の read の字）の読み方。Claude Code の入力フィールドの描き方に縛られるので、ここに置く ----

def _rule(x):
    """会話の画面の横の罫線の行か（入力フィールドの上と下に引かれる「────」。上の罫線には部署の名前が入ることがある）。"""
    return x.count("─") >= 10


def input_box(screen):
    """会話の画面の入力フィールドの字（下から 2 本の罫線の間の行をつないだ物）。罫線が 2 本無ければ None（字を受けられる形でない）。"""
    lines = (screen or "").splitlines()
    rules = [i for i, x in enumerate(lines) if _rule(x)]
    if len(rules) < 2:
        return None
    return " ".join(" ".join(lines[rules[-2] + 1:rules[-1]]).split())


_ESC = re.compile(r"\x1b\[([0-9;:?<=>]*)[ -/]*([@-~])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|[\x0e\x0f]")


def _solid(screen):
    """ANSI の画面の字を、行ごとに (制御の字を除いた字, そのうち薄字〔SGR 2〕でない字) の組にする。薄字は Claude Code が入力フィールドに
    出す次の文の候補と、空の入力フィールドの例の字（打てば消える。https://code.claude.com/docs/en/interactive-mode#prompt-suggestions ）。
    人が打った字と貼った字（[Pasted text …]）は薄字でない（2026-10-18 に claude を端末で起動して見た）。"""
    out, faint = [], False
    for line in (screen or "").splitlines():
        plain, solid, at = [], [], 0
        for m in _ESC.finditer(line):
            piece = line[at:m.start()]
            plain.append(piece)
            if not faint:
                solid.append(piece)
            at = m.end()
            if m.group(2) == "m":
                codes = (m.group(1) or "0").split(";")
                while codes:
                    code = codes.pop(0)
                    if code in ("38", "48", "58"):   # 色の指定の続き（5;n か 2;r;g;b）は薄字の 2 と読まない
                        del codes[:2 if codes[:1] == ["5"] else 4]
                    elif code in ("", "0", "22"):
                        faint = False
                    elif code == "2":
                        faint = True
        plain.append(line[at:])
        if not faint:
            solid.append(line[at:])
        out.append(("".join(plain), "".join(solid)))
    return out


def typed(screen):
    """会話の画面（herdr.read の ansi の字）の入力フィールドに、人が打った字（薄字の候補と頭の ❯ を除く）。入力フィールドが空なら ""、
    罫線が 2 本無ければ None（字を受けられる形でない）。打ちかけの字を消さないための見分け（/clear・/exit・1 行を打つ前に見る）。
    2026-10-18 に my_notes の段取りで、入力フィールドの候補「消していいよ」を打ちかけと見て、区切りの /clear と起動し直しを 1 時間打たなかった。"""
    rows = _solid(screen)
    rules = [i for i, (x, _) in enumerate(rows) if _rule(x)]
    if len(rules) < 2:
        return None
    return " ".join(" ".join(x for _, x in rows[rules[-2] + 1:rules[-1]]).split()).lstrip("❯").strip()


# ---- フックの入出力（Claude Code のフックが標準入力に渡す JSON と、会話に字を足す答えの形） ----

def event(payload):
    """フックの出来事の名前（START・PROMPT・Stop など）。"""
    return payload.get("hook_event_name")


def in_subagent(payload):
    """フックがサブエージェントの中で動いたか（agent_id が在る）。サブエージェントが compact すると、その中で SessionStart の compact が
    会話の id と場所を本体と同じにして動く（2026-10-24、my_notes のタスク 5ccb69 の部署の記録で、サブエージェントの compact の 1〜2 秒後に
    待ち受けが立ち直っていた）。"""
    return bool(payload.get("agent_id"))


def read_rate(model):
    """そのモデルのキャッシュの読みの値段の、入力の値段への倍率（CACHE_READ_RATES。表に無い・分からなければ CACHE_READ_RATE）。"""
    return next((r for k, r in CACHE_READ_RATES.items() if (model or "").startswith(k)), CACHE_READ_RATE)


PRE_TOOL = "PreToolUse"   # ツールを使う前のフック（部署が人に PR を渡す gh のコマンドを止める selfreview_hook.py・レビューの起動を止める reviewlaunch_hook.py）


def tool_command(payload):
    """ツールを使う前のフックの入力のうち、Bash のツールが打つコマンドの字（無ければ空）。"""
    got = payload.get("tool_input")
    return (got.get("command") or "") if isinstance(got, dict) else ""


def pre_tool_hook(verdict, what, stdin):
    """使う前のフックの芯: stdin の JSON を verdict（止める訳か None）に渡し、訳を答えに出す。誤りは会話を止めず stderr に出す。"""
    try:
        payload = json.loads(stdin.read() or "{}") or {}
        why = verdict(payload if isinstance(payload, dict) else {})
        if why:
            print(denied(PRE_TOOL, why))
    except Exception as e:  # フックの誤りで会話を止めない
        print(f"works-dispatch: {what}が誤りで止まった（{e}）。このコマンドは止めていない", file=sys.stderr)
    return 0


def denied(event_name, text):
    """ツールを使わせないフックの答え（標準出力に 1 行で出す JSON。text は会話に見せる訳。
    https://code.claude.com/docs/en/hooks の PreToolUse の permissionDecision）。"""
    return json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "permissionDecision": "deny",
                                              "permissionDecisionReason": text}}, ensure_ascii=False)


def added_context(event_name, text):
    """会話に text を足すフックの答え（標準出力に 1 行で出す JSON）。"""
    return json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": text}}, ensure_ascii=False)
