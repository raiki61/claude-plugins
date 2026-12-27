"""coldread-gate.py の部品: 記録の書き方・続けて止まった回数・同じ投稿の見分け(指紋)・
入っている版との違いの知らせ・アカウントの期限の知らせ。"""
from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
import typing
from collections.abc import Mapping
from typing import Any, Literal

from vendor import claude_auth

from coldread_lib import drop_oldest, locked, read_dict, replace_text, rotate, safe_name, tail_lines
from coldread_common import _lost, DENY_LOG, DENY_STREAK_WINDOW, Fingerprint, STATE_DIR, Target
from hook_input import SessionId, ShortSid


# 1 本のログの上限(バイト)。超えたら <名前>.1 に替えて新しく書き始める(前の .1 は消える)。上限が無かった頃は、
# denies.log と docs.log が足し続けるだけで、deny_streak が投稿のたびに全体を読んでいた(標準 docs/standards/breakage-detection.md の
# 決まり 5)。2 MB は、2026-10-19 に一番育っていた denies.log(約 1 MB)の 2 倍
LOG_MAX = 2 << 20


def log_line(path: str, text: str) -> None:
    """path の置き場のフォルダも作る(searchgate・waitgate・destgate の記録は coldread と別のフォルダに在る)。"""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rotate(path, LOG_MAX, _lost)
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s\t%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError as exc:
        _lost("記録を書けない(%s)" % path, exc)


class _DenyRow(typing.NamedTuple):
    """止めた記録の 1 行。後ろの 4 つは行の末尾の <名前>=<値> の列で、無ければ None。"""
    at: float
    verdict: str
    kind: str
    size: int | None   # 本文の長さ
    sid: ShortSid | None
    version: str | None
    target: Target | None
    fp: Fingerprint | None


def _deny_row(line: str) -> _DenyRow | None:
    """止めた記録の 1 行。行の形でなければ None。"""
    parts = line.split("\t")
    if len(parts) < 2:
        return None
    try:
        ts = time.mktime(time.strptime(parts[0], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None
    cols = dict(p.split("=", 1) for p in parts[2:] if "=" in p)
    size = int(parts[3]) if len(parts) >= 4 and parts[3].isdigit() else None
    sid, version, target, fp = map(cols.get, ("sid", "v", "to", "fp"))
    return _DenyRow(ts, parts[1], parts[2] if len(parts) > 2 else "-", size, None if sid is None else ShortSid(sid), version,
                    None if target is None else Target(target), None if fp is None else Fingerprint(fp))


def _streak_step(row: _DenyRow, session: ShortSid, target: Target, fp: Fingerprint | None, inspected: bool) -> Literal["skip", "stop", "count"]:
    """deny_streak が辿る止めた記録の 1 行 row を、飛ばす("skip")・連続を切る("stop")・数える
    ("count")のどれにするか。見る順は deny_streak の注の決まりの順。"""
    if (row.sid or "") != session:
        return "skip"
    if row.verdict != "deny" or row.version != GATE_VERSION:
        return "stop"
    if ("-" if row.target is None else row.target) != target or (row.kind == "finding") != inspected:
        return "skip"
    # 本文の近さは、読んで止めた回どうしでだけ比べる。読めなかった回は指紋の有る物(読み手が動かない)と無い物
    # (本文を取り出せない)が混ざるので、投稿先だけで数える(比べると並び方しだいで数が変わる)
    if not inspected:
        return "count"
    if not row.fp:
        return "skip"
    return "count" if same_post(fp, row.fp) else "stop"


def deny_streak(session: ShortSid, target: Target, fp: Fingerprint | None = None, inspected: bool = True) -> tuple[int, list[int], list[str]]:
    """同じ書き手(session)の同じ投稿が直近に続けて止められた (回数, その間の本文の長さの列, 止めた種別の列)。列は古い順。

    log は profile で共有なので、他の session の行は無いものとして飛ばす——数えると並行セッションの
    deny が自分の連続数を増やし、他所の skip が自分の案内を消す(2026-09-07 に実測)。同じ書き手でも
    別の投稿先の deny は数えない(長さの列が別の本文の混ざりになる)が、allow は投稿先に関わらず
    連続を切る。同じ投稿先でも、本文の指紋(fp)が似ていない deny に当たったら、そこで別の投稿と見て切る。
    session の無い入力は、同じく session の無い行だけを数える。
    別の版の deny に当たったら切る——前の版の回は読み方も前の回の記録(rounds/)の扱いも違うので、書き直しの回に
    足さない(0.22.3 の 1 回が 0.23.0 の回に足され、新しい版の 2 回目で「3 回続けて」と出た。2026-10-17 の works-factory)。
    inspected は読み手が本文を読んで止めた回(finding)を数えるか、読めずに止めた回(長すぎる・解析できない・本文を
    取り出せない・読み手が動かない・読み手の出力が報告の形でない)を数えるか。もう片方の回は飛ばす(切らない)。
    読めなかった回は書き直しの回ではない——前は、読んで止めた回が 3 回続いた後に本文を同じコマンドの中で書き換えて
    止まった回が、前の 3 回に足されて「4 回続けて止まった」と出た(2026-10-17)。読み手が動かない回も読んで止めた回に足されていた。
    """
    try:
        lines = tail_lines(DENY_LOG, 400)
    except OSError:
        return 0, [], []
    n = 0
    lens: list[int] = []
    kinds: list[str] = []
    now = time.time()
    for line in reversed(lines):
        row = _deny_row(line)
        if row is None or now - row.at > DENY_STREAK_WINDOW:
            break
        step = _streak_step(row, session, target, fp, inspected)
        if step == "skip":
            continue
        if step == "stop":
            break
        n += 1
        kinds.append(row.kind)
        if row.size is not None:
            lens.append(row.size)  # 逆順に辿っているので後で戻す
    lens.reverse()
    kinds.reverse()
    return n, lens, kinds


PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def plugin_version() -> str:
    """このプラグインの版。plugin.json に version が在ればそれ、無ければ置き場(~/.claude/plugins/cache/<マーケット>/<プラグイン>/<版>)の
    フォルダの名前(版を書かないプラグインは commit の SHA が入る。https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version )。
    置き場の外(clone から直に読む --plugin-dir など)は "?"。"""
    got = (read_dict(os.path.join(PLUGIN_DIR, ".claude-plugin", "plugin.json")) or {}).get("version")
    if got:
        return str(got)
    in_cache = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(PLUGIN_DIR)))) == "cache"
    return os.path.basename(PLUGIN_DIR) if in_cache else "?"


GATE_VERSION = plugin_version()


SCOPES = ("local", "project", "user")   # installed_plugins.json の行の scope。狭い順——狭い scope の行が先に効く


def _here() -> set[str]:
    """installed_plugins.json の project・local の行が効く場所: 今の作業フォルダと、それを含む git の作業ツリーのルートと、
    linked worktree なら主の作業ツリー(Claude Code は主の clone で入れた行の projectPath に主の clone を書く)と、
    CLAUDE_PROJECT_DIR。git は呼ばない(.git を上へたどり、linked worktree は .git のファイルの gitdir と commondir を読む)"""
    cur = os.path.realpath(os.getcwd())
    out = {cur}
    top = cur
    while not os.path.exists(os.path.join(top, ".git")) and os.path.dirname(top) != top:
        top = os.path.dirname(top)
    dot = os.path.join(top, ".git")
    if os.path.exists(dot):
        out.add(top)
        try:
            with open(dot, encoding="utf-8") as f:
                line = f.read().strip()
            gd = os.path.join(top, line[len("gitdir:"):].strip()) if line.startswith("gitdir:") else None
            if gd:
                with open(os.path.join(gd, "commondir"), encoding="utf-8") as f:
                    common = os.path.realpath(os.path.join(gd, f.read().strip()))
                if os.path.basename(common) == ".git":
                    out.add(os.path.dirname(common))
        except (OSError, ValueError):  # noqa: S110
            pass   # .git がフォルダ(主の作業ツリー)か、読めない: 主の作業ツリーは足さない
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        out.add(os.path.realpath(os.environ["CLAUDE_PROJECT_DIR"]))
    return {os.path.normcase(p) for p in out}


@dataclasses.dataclass(frozen=True)
class _Installed:
    """入っているプラグインの控え(installed_plugins.json)の 1 行。無いフィールドは ""。"""
    scope: str
    project: str   # projectPath
    path: str      # installPath
    version: str

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> _Installed:
        return cls(*(str(row.get(k) or "") for k in ("scope", "projectPath", "installPath", "version")))


def installed_elsewhere() -> str | None:
    """入っている gates の版が、この会話のフックの版と違えばその版名。同じか、分からなければ None。

    ${CLAUDE_PLUGIN_ROOT} はセッション開始時に固定されるので、更新の後も開いたままのセッションは
    古い版で検査し続ける(2026-09-07 に実測: 16 時間 0.8.0 のまま)。入っている版は、Claude Code の控え
    <設定>/plugins/installed_plugins.json の installPath で決める(フォルダの名前の版の大小では決めない。消す印
    .orphaned_at の付いた場所は入っている物に数えない。標準 docs/standards/breakage-detection.md の決まり 4)。
    効く行は scope が user の行と、project・local で projectPath が今の場(_here)に当たる行で、狭い scope の行を取る
    (別のプロジェクトにだけ入れた版は、この会話の次のセッションでも効かないので数えない)。
    フックの場所が <設定>/plugins/cache/<marketplace>/<プラグイン>/<版> の形でない(開発 checkout)なら None。
    半端に入った版を拾わないよう、フック本体が在る場所だけを見る。
    """
    here = os.path.realpath(PLUGIN_DIR)
    # 狭い行の場所が無い・消す印が付いていても、広い行の版には倒さない(その場所は今の場で効いていない)
    row = min(_live_rows(_installed_rows(here)), key=lambda r: SCOPES.index(r.scope), default=None)
    if row is None or not row.path:
        return None
    path = os.path.realpath(row.path)
    if os.path.normcase(path) == os.path.normcase(here) or os.path.exists(os.path.join(path, ".orphaned_at")):
        return None   # 自分が効いている版か、消す印の付いた場所
    if not os.path.isfile(os.path.join(path, "hooks", "coldread-gate.py")):
        return None   # 入りかけ
    return row.version or os.path.basename(path)


def _installed_rows(here: str) -> list[_Installed]:
    """入っているプラグインの控えの、フックの場所 here のプラグインの行。here が cache の下でないか、控えを読めなければ空。"""
    plugin_dir = os.path.dirname(here)
    market_dir = os.path.dirname(plugin_dir)
    cache = os.path.dirname(market_dir)
    if os.path.basename(cache) != "cache":
        return []
    installed = read_dict(os.path.join(os.path.dirname(cache), "installed_plugins.json")) or {}
    rows = (installed.get("plugins") or {}).get("%s@%s" % (os.path.basename(plugin_dir), os.path.basename(market_dir)))
    return [_Installed.of(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _live_rows(rows: list[_Installed]) -> list[_Installed]:
    """控えの行のうち、今の場(_here)で効く物。scope は SCOPES のどれか。"""
    places = _here() if rows else set()
    return [row for row in rows if row.scope == "user" or (
        row.scope in SCOPES and row.project and os.path.normcase(os.path.realpath(row.project)) in places)]


_INSTALLED = installed_elsewhere()
VERSION_NOTE = ("この検査は gates %s で走った(入っている版は %s。フックの版はセッション開始時に"
                "固定されるので、新しいセッションから反映される)" % (GATE_VERSION, _INSTALLED)) if _INSTALLED else ""
# 裏の口(systemMessage を出せない)で版のずれをモデルに伝えた印。会話と入っている版の組ごとに空のファイルを 1 つ置く
VERSION_TOLD = os.path.join(STATE_DIR, "version-told")
VERSION_TOLD_KEEP = 200   # 残す印の数(古いものから消す)


def _version_once(session: SessionId) -> str:
    """裏の口で、版のずれの注記を会話に 1 回だけ返す(入っている版が替われば、また 1 回)。印を置けなければ毎回返す
    (知らせを落とすより、繰り返すほうがまし)。ずれが無ければ空文字。"""
    if not (_INSTALLED and VERSION_NOTE):
        return ""
    note = "持ち主に 1 行で伝える: " + VERSION_NOTE
    try:
        os.makedirs(VERSION_TOLD, exist_ok=True)
        os.close(os.open(os.path.join(VERSION_TOLD, "%s-%s" % (safe_name(session)[:64], safe_name(_INSTALLED)[:32])),
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        return ""
    except OSError as exc:
        _lost("版のずれを伝えた印を置けない(%s。次の終わりにも伝える)" % VERSION_TOLD, exc)
        return note
    try:
        drop_oldest(VERSION_TOLD, VERSION_TOLD_KEEP)
    except OSError:  # noqa: S110
        pass   # 古い印を消せなければ次の回にまた消す
    return note


# 読み手の認証のトークンの期限の注記。読み手を Keychain の段で起動したとき、その項目の書き換えた日から決める
# (claude_auth.expiry_note。setup-token のトークンは 1 年で切れ、切れると読み手は黙って 0 で終わる)。gates は
# works-dispatch の受信箱(--ask・--todo)に頼らずに配るので、知らせの口は版のずれと同じ notices(持ち主の画面と、
# モデルへの理由・文脈)にする。同じ項目は 1 日に 1 度だけ出す。今日出した事は、出力を出す所(notices)で覚える
# (読み手を起動した所で覚えると、出力の捨てられる口〔--land のゲートの branch-check は緑なら出力を捨てる〕や、
# 出す前に切られた読みで、出さずに今日の分が済む)
EXPIRY_TOLD = os.path.join(STATE_DIR, "expiry-told.json")
_EXPIRY: dict[str, str | None] = {}   # 項目の名 → 期限の注記(遠ければ None)。1 回の起動で security を 1 度だけ引く
_EXPIRY_SHOWN: dict[str, str | None] = {}   # 項目の名 → この起動で出す注記(今日もう出していれば None)。同じ出力の中で何度呼んでも同じ物を返す
_EXPIRY_LOCK = threading.Lock()   # 読み手は並べて起動する(DOC_WORKERS)


def _expiry(service: str) -> None:
    """Keychain の項目 service のトークンの期限が近ければ、_EXPIRY に注記を置く(出すのは notices)。"""
    with _EXPIRY_LOCK:
        if service not in _EXPIRY:
            try:
                note = claude_auth.expiry_note(service)
            except Exception as exc:   # 期限が分からないだけで、読み手は止めない
                _lost("Keychain の項目 %s の期限を読めない(注記を出さない)" % service, exc)
                note = None
            _EXPIRY[service] = "coldread の読み手の認証(持ち主に 1 行で伝える): " + note if note else None


def _expiry_lines(today: str | None = None) -> list[str]:
    """今の出力で出す期限の注記の並び。今日まだ出していない項目だけを出し、出した日を EXPIRY_TOLD に覚える。"""
    with _EXPIRY_LOCK:
        due = [svc for svc, note in sorted(_EXPIRY.items()) if note and svc not in _EXPIRY_SHOWN]
        if due:
            today = today or time.strftime("%Y-%m-%d")
            with locked(EXPIRY_TOLD, _lost):
                told = read_dict(EXPIRY_TOLD, _lost, "期限を知らせた日を読めない(%s。今日も知らせる)" % EXPIRY_TOLD) or {}
                for svc in due:
                    _EXPIRY_SHOWN[svc] = None if told.get(svc) == today else _EXPIRY[svc]
                    told[svc] = today
                try:
                    replace_text(EXPIRY_TOLD, json.dumps(told, ensure_ascii=False))
                except OSError as exc:
                    _lost("期限を知らせた日を書けない(%s。次の起動でも知らせる)" % EXPIRY_TOLD, exc)
        return [note for _, note in sorted(_EXPIRY_SHOWN.items()) if note]


FP_SAME = 3        # 指紋が 16 個中これ以上一致すれば同じ投稿の書き直しと見る(推定の Jaccard ≥ 0.19)


def same_post(fp_a: Fingerprint | None, fp_b: Fingerprint | None, need: int = FP_SAME) -> bool:
    if not fp_a or not fp_b or len(fp_a) != len(fp_b):
        return True   # 指紋の無い行(本文を取り出せなかった deny)は、宛先だけで同じ投稿と見る
    return sum(fp_a[i:i + 4] == fp_b[i:i + 4] for i in range(0, len(fp_a), 4)) >= need
