"""電話への通知（ntfy）。設計 docs/specs/2026-12-06-task-api-and-phone-notify-design.md の 4 と、6 の「足した後の口」。

--board の見張り（boardsnap.Snapshot.watch）が射影を作り直すたびに、今知らせる出来事の並び（events）を受け、送った物の控えに無い物を送る。
ログは書き換えず、--deliver や --ask の中では送らない（ネットワークが切れても、結果報告とタスクの書きは止めない）。外の実行ファイルを
差す口は作らない。

- 知らせる出来事と ntfy の優先度（X-Priority の 1〜5。https://docs.ntfy.sh/publish/ ）: 持ち主の問いが開いた（P0 は 5・P1 は 4・P2 は 3）、
  タスクが失敗した（4）、持ち主の目標の下の結果報告（2）、外の口から来たタスク（ask の行の via が api・mcp・cli）の結果報告（3）。
  ほかの結果報告（部署どうしの物）は知らせない。
- 中身を流さない: 送るのは出来事の種類と、タスク番号の短い 6 字だけ。タスクの題・問いの文・結果報告の本文は送らない（ntfy には
  端から端までの暗号が無く、サーバーを持つ者は文を読める）。Click と操作のボタン（view だけ）は、設定の click_base を書いたときだけ付ける。
- 送り方は JSON で 1 通ずつ（https://docs.ntfy.sh/publish/#publish-as-json ）。日本語の題を HTTP のヘッダーに載せると latin-1 の外で
  送れないので、ヘッダーの X-Priority・Title・Click と同じ値を JSON の priority・title・click で渡す。トークンは Authorization の Bearer だけに載せ、
  画面にもログにも出さない。
- 送った物の控え（<状態の置き場>/notify-sent.jsonl。会社の外の 1 か所で、複数の会社と複数の --board が共有する）: 送る前に錠
  （notify-sent.lock。filex.lock）を取り、控えに無いことを錠の中で確かめてから送って足す。出来事の鍵は立て直しても変わらない字
  （question:<問いの番号>・failed:<タスク番号>・deliver:<結果報告の番号>）。控えのファイルが無いとき（初めて通知を有効にしたとき）だけ、
  その時の出来事を送らずに控えへ入れる（過去の物が一度に鳴らない）。控えが在れば、--board が止まっていた間の物も立てたときに送る。
- 送れなかったとき: 送れなかった物は次の差分（と RETRY_GAP 秒ごと）にもう 1 度送る。続けて MAX_FAILURES 回送れなければ、そのサーバーへの
  送りを止め（Gas Town のスケジューラーの maxDispatchFailures = 3。https://github.com/gastownhall/gastown/blob/main/docs/design/scheduler.md ）、
  /health に出す。止めた後は PROBE_GAP 秒（10 分）ごとに 1 通だけ試し、通ったら控えに無い物を優先度の高い順（P0 から）に送る。
  1 度に送る物が SUMMARY_OVER 件を超えるなら、1 通にまとめる（「問い 3 件・失敗 4 件」。電話が続けて鳴らないため）。
- 待ちの上限: 1 通を SEND_WAIT 秒で打ち切る（期限を足さない決まり D5 の狭い例外。設計 docs/specs/2026-10-14-catchup-dispatch-design.md の D5）。
  上限が無いと、届かないサーバーを OS の接続の時間切れまで待ち、その間ほかの会社の --board も控えの錠で待つ。

設定は <設定の置き場>/notify.toml（api_tokens.config_dir。トークンの設定ファイルと同じ所）。

    base = "https://ntfy.example.ts.net"   # ntfy のサーバーの URL。環境変数 NTFY_BASE が在ればそちらを使う
    topic = "works-xxxxxxxx"                # トピック
    token = "tk_..."                        # 任意。送る側の利用者のアクセストークン（トピックへの書きだけを許した利用者の物）
    click_base = "https://<機械>.<tailnet>.ts.net"   # 任意。押すとページを開く URL の頭。既定は付けない

ファイルが無い・base か topic が無い・形が外れている物は、通知を出さない（--board は止めない）。click_base は、自前の ntfy を
Tailscale Serve の後ろに立てたときだけ書く（公開のサーバーに送ると tailnet の名前が漏れる）。押した先の Serve の口（設計の 3 の
8791 番）とページの ?id= は、まだ作っていない。
公開の ntfy.sh のような外のサーバーを base に書くと、出来事の種類とタスク番号の短い 6 字が外へ出る。書く前に持ち主に確かめる
（設計の 4 の「サーバー」。既定は自前の ntfy を Tailscale Serve の後ろに立て、auth-default-access を deny-all にする形）。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import tomllib
import typing
import urllib.error
import urllib.parse
import urllib.request

import api_core
import api_tokens
from kit import filex
from kit.outcome import Refused
from taskcore import goal as G
from taskcore import questions as Q
from taskcore import views as V

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from notifytypes import NoticeEvent, NotifyConfig, NtfyBody
    from taskcore.viewtypes import Goal, LedgerView, LogRow, Question
    Send = Callable[[str, bytes, dict[str, str]], object]

PRIORITY = {"P0": 5, "P1": 4, "P2": 3}   # 持ち主の問いの重大度 → ntfy の優先度
FAILED_PRIORITY = 4
GOAL_PRIORITY = 2   # 持ち主の目標の下の結果報告
API_PRIORITY = 3    # API・MCP から来たタスクの結果報告
MAX_FAILURES = 3    # 続けて送れなければ送りを止める数（Gas Town の maxDispatchFailures）
PROBE_GAP = 600     # 止めた後に 1 通だけ試す間隔（秒）
RETRY_GAP = 60      # 止める前の、ログが変わらなくても送れなかった物を送り直す間隔（秒）
SUMMARY_OVER = 5    # 1 度に送る物がこの数を超えたら 1 通にまとめる
SEND_WAIT = 10      # 1 通の待ちの上限（秒。urlopen の 3 つ目の引数）
CONFIG = "notify.toml"
RECORD = "notify-sent.jsonl"
LOCK = "notify-sent.lock"   # 控えの錠（控えに足す filex.append_line は <控え>.lock を取るので、別の名前にする）
WORDS = {"question": "問い", "failed": "失敗", "deliver": "結果報告"}   # 出来事の種類 → 画面の字
TOPIC_RE = re.compile(r"[-_A-Za-z0-9]{1,64}\Z")   # ntfy のトピックの名前に使える字
PUBLIC = ("ntfy.sh",)   # 誰でもトピックを読み書きできる公開のサーバー


def config_path(env: Mapping[str, str] = os.environ) -> str:
    return os.path.join(api_tokens.config_dir(env), CONFIG)


def record_path(env: Mapping[str, str] = os.environ) -> str:
    return os.path.join(api_core.state_dir(env), RECORD)


def _url(value: object) -> typing.TypeGuard[str]:
    return isinstance(value, str) and urllib.parse.urlsplit(value).scheme in ("http", "https") and bool(urllib.parse.urlsplit(value).netloc)


def load(env: Mapping[str, str] = os.environ, path: str | None = None) -> NotifyConfig | Refused | None:
    """notify.toml と NTFY_BASE から設定 {"base", "topic", "token", "click_base"}。ファイルが無ければ None
    （通知を使わない人に毎回知らせない）。形の外れた物は、訳（知らせの字）。訳にトークンの値は入れない。"""
    path = path or config_path(env)
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        return None
    except (OSError, tomllib.TOMLDecodeError):
        return Refused(f"注記: 通知の設定 {path} が TOML として読めないので、通知を出さない")
    base = env.get("NTFY_BASE") or raw.get("base")
    topic, token, click = raw.get("topic"), raw.get("token"), raw.get("click_base")
    if not _url(base):
        return Refused(f"注記: 通知の設定 {path} の base（か NTFY_BASE）が http か https の URL でないので、通知を出さない")
    if not isinstance(topic, str) or not TOPIC_RE.match(topic):
        return Refused(f"注記: 通知の設定 {path} の topic が無いか、英数字と - _ の 64 字までの名前でないので、通知を出さない")
    if token is not None and (not isinstance(token, str) or not token.strip()):
        return Refused(f"注記: 通知の設定 {path} の token が字でないので、通知を出さない")
    if click is not None and not _url(click):
        return Refused(f"注記: 通知の設定 {path} の click_base が http か https の URL でないので、通知を出さない")
    return {"base": base.rstrip("/"), "topic": topic, "token": token.strip() if token else None,
            "click_base": click.rstrip("/") if click else None}


def describe(conf: NotifyConfig) -> str:
    """--board の起動の 1 行（トピックとトークンは出さない。公開のサーバーのトピックは読み書きの鍵になるので）。"""
    host = urllib.parse.urlsplit(conf["base"]).hostname or conf["base"]
    out = f"通知: ntfy（{host}）へ送る（送るのは出来事の種類とタスク番号の短い 6 字だけ。状態は /health の notify）"
    if host in PUBLIC:
        out += "。公開のサーバーなので、トピックの名前を知る者は誰でも読める。Click は付けない"
    return out


# ---- 知らせる出来事（射影から。I/O は無い） ----

def _owner_goal(goals: Mapping[str, Goal], gid: str) -> bool:
    """目標 gid が持ち主の目標か（自分か親が source owner）。"""
    g = goals.get(gid)
    if g is None:
        return False
    parent = g.get("parent")
    top = goals.get(parent) if parent else None
    return g.get("source") == G.OWNER or bool(top and top.get("source") == G.OWNER)


def _event(key: str, priority: int, task: str | None, title: str, text: str) -> NoticeEvent:
    """知らせる出来事 1 つ。種類は鍵 key の頭（「種類:番号」）。"""
    short = task[-6:] if isinstance(task, str) else "------"
    return {"key": key, "kind": key.partition(":")[0], "priority": priority, "task": task, "short": short, "title": title, "text": f"{text}: {short}"}


def _question_events(out: dict[str, NoticeEvent], qs: Sequence[Question]) -> None:
    """閉じていない持ち主の問いごとの知らせを out に足す。"""
    for q in qs:
        if q.get("settled") or not q.get("id"):
            continue
        sev = Q.severity_value(q.get("severity"))
        out[f"question:{q['id']}"] = _event(f"question:{q['id']}", PRIORITY[sev], q.get("ask"), f"問い（{sev}）",
                                            f"問い 1 件（{sev}）")


def _failed_events(out: dict[str, NoticeEvent], view: LedgerView) -> None:
    """失敗したタスクごとの知らせを out に足す。"""
    for i, t in view["tasks"].items():
        if t.get("state") == "failed":
            out[f"failed:{i}"] = _event(f"failed:{i}", FAILED_PRIORITY, i, "失敗", "失敗")


def _deliver_events(out: dict[str, NoticeEvent], rows: Sequence[LogRow], view: LedgerView) -> None:
    """API 経由か持ち主の目標のタスクの結果報告ごとの知らせを out に足す。"""
    via: dict[str, str] = {}
    for r in rows:
        if r.get("kind") == "ask" and isinstance(rid := r.get("id"), str) and r.get("via") in api_core.VIA:
            via.setdefault(rid, r["via"])
    goals = G.project(rows)
    owned = {i for i, gid in V.assign(view["tasks"], G.links(rows, goals)).items() if _owner_goal(goals, gid)}
    for r in rows:
        if r.get("kind") != "deliver" or isinstance(r.get("to"), str) or r.get("status") == "failed" or not isinstance(r.get("id"), str):
            continue
        tid, key = r.get("ask"), f"deliver:{r['id']}"
        if tid in via:
            out[key] = _event(key, API_PRIORITY, tid, "結果報告", f"結果報告（{via[tid].upper()}）")
        elif tid in owned:
            out[key] = _event(key, GOAL_PRIORITY, tid, "結果報告", "結果報告（持ち主の目標）")


def events(rows: Sequence[LogRow], view: LedgerView, qs: Sequence[Question]) -> list[NoticeEvent]:
    """今知らせる出来事の並び（優先度の高い順、同じなら鍵の順）。各々 {"key", "kind"（question・failed・deliver）, "priority", "task"（タスク番号）,
    "short"（その末尾の 6 字）, "title", "text"}。title と text は送る字で、種類・重大度・短い番号のほかを入れない。
    rows はログの行（ledger.merge した物）、view はその射影（ledger.build）、qs は持ち主の問い（taskcore.questions.questions）。"""
    out: dict[str, NoticeEvent] = {}
    _question_events(out, qs)
    _failed_events(out, view)
    _deliver_events(out, rows, view)
    return sorted(out.values(), key=lambda e: (-e["priority"], e["key"]))


def summary(evs: Sequence[NoticeEvent]) -> NoticeEvent:
    """まとめの 1 通（「問い 3 件・失敗 4 件」）。優先度は一番高い物。番号は入れない。"""
    counts: dict[str, int] = {}
    for e in evs:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    text = "・".join(f"{WORDS[k]} {counts[k]} 件" for k in WORDS if k in counts)
    return {"key": None, "kind": "summary", "priority": max(e["priority"] for e in evs), "task": None, "short": None, "title": "まとめ",
            "text": text}


def payload(conf: NotifyConfig, ev: NoticeEvent) -> tuple[str, bytes, dict[str, str]]:
    """1 通の (URL, 本文のバイト, ヘッダー)。JSON で送る（https://docs.ntfy.sh/publish/#publish-as-json ）。Click と view のボタンは click_base を
    書いたときだけで、まとめの 1 通にはページの頭を付ける。"""
    body: NtfyBody = {"topic": conf["topic"], "title": ev["title"], "message": ev["text"], "priority": ev["priority"]}
    if conf.get("click_base"):
        click = f"{conf['click_base']}/?id={ev['short']}" if ev.get("short") else f"{conf['click_base']}/"
        body["click"] = click
        body["actions"] = [{"action": "view", "label": "開く", "url": click}]
    headers = {"Content-Type": "application/json"}
    if conf.get("token"):
        headers["Authorization"] = f"Bearer {conf['token']}"
    return conf["base"], json.dumps(body, ensure_ascii=False).encode("utf-8"), headers


def post(url: str, body: bytes, headers: Mapping[str, str]) -> None:
    """1 通を POST する。2xx でなければ HTTPError、届かなければ URLError（OSError）で上がる。"""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, None, SEND_WAIT) as r:
        r.read()


# ---- 送った物の控え ----

class Record:
    """送った物の控え（JSON Lines。各行 {"key", "at", "how"〔sent 送った・summary まとめて送った・seeded 初めに送らずに入れた〕}）。"""

    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = os.path.join(os.path.dirname(path), LOCK)

    def exists(self) -> bool:
        return os.path.exists(self.path)

    def keys(self, err: typing.TextIO | None = None) -> set[str]:
        got = filex.read_jsonl(self.path)
        if got.bad:
            filex.warn(filex.bad_text(self.path, got.bad, "通知の控え") + "（読めない行の出来事は、もう 1 度送りうる）", err)
        return {r["key"] for r in got.rows if isinstance(r.get("key"), str)}

    def add(self, keys: Iterable[str | None], how: str, at: float | None) -> None:
        for k in keys:
            filex.append_line(self.path, json.dumps({"key": k, "at": at, "how": how}, ensure_ascii=False))

    def seed(self, keys: Iterable[str | None], at: float) -> None:
        filex.replace(self.path, "".join(json.dumps({"key": k, "at": at, "how": "seeded"}, ensure_ascii=False) + "\n" for k in keys))


# ---- 送り手 ----

class Notifier:
    """足した後の口に載せる通知。observe(events) を見張りの糸から呼ぶ（ページの要求を止めないよう、board の錠の外で）。
    conf が None なら何もしない（enabled が偽）。send・now・record_path は試験で差し替える。"""

    def __init__(self, conf: NotifyConfig | None, record_path: str, send: Send = post, now: Callable[[], float] = time.time, err: typing.TextIO | None = None) -> None:
        self.conf, self.send, self.now, self.err = conf, send, now, err
        self.record = Record(record_path)
        self.failures, self.pending = 0, 0
        self.last_try: float | None = None
        self.last_ok: float | None = None
        self.last_error: str | None = None

    @property
    def enabled(self) -> bool:
        return self.conf is not None

    @property
    def stopped(self) -> bool:
        return self.failures >= MAX_FAILURES

    def _say(self, text: str) -> None:
        print(text, file=self.err or sys.stderr, flush=True)

    def due(self) -> bool:
        """ログが変わらなくても送り直す時か（送れなかった物が残り、止める前なら RETRY_GAP 秒、止めた後なら PROBE_GAP 秒たった）。"""
        if not self.enabled or not self.pending or self.last_try is None:
            return False
        return self.now() - self.last_try >= (PROBE_GAP if self.stopped else RETRY_GAP)

    def state(self) -> dict[str, object]:
        """/health に出す状態。止めていれば next_try に次に 1 通だけ試す時刻（UNIX 秒）。"""
        if not self.enabled:
            return {"enabled": False}
        return {"enabled": True, "stopped": self.stopped, "failures": self.failures, "pending": self.pending, "last_ok": self.last_ok,
                "last_error": self.last_error, "next_try": self.last_try + PROBE_GAP if self.stopped and self.last_try is not None else None}

    def _try(self, ev: NoticeEvent) -> bool:
        """1 通を送る。通れば True。送れなければ数えて False（例外は上げない。見張りの糸を落とさない）。"""
        self.last_try = self.now()
        assert self.conf is not None   # 呼ぶ observe が enabled を見た後にだけ呼ぶ
        try:
            self.send(*payload(self.conf, ev))
        except Exception as e:   # どの失敗も同じに数える（ネットワーク・HTTP の答え・差し替えた送り手の誤り）
            was = self.stopped
            self.failures += 1
            self.last_error = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
            if self.stopped and not was:
                self._say(f"注記: 通知を {MAX_FAILURES} 回続けて送れなかった（{self.last_error}）ので、ntfy への送りを止めた。"
                          f"{PROBE_GAP // 60} 分ごとに 1 通だけ試す")
            return False
        if self.stopped:
            self._say("注記: 通知が送れるようになったので、送りを戻した")
        self.failures, self.last_ok, self.last_error = 0, self.last_try, None
        return True

    def observe(self, evs: Sequence[NoticeEvent]) -> None:
        """今の出来事の並び（events。優先度の高い順）のうち、控えに無い物を送る。"""
        if not self.enabled:
            return
        if self.stopped and self.last_try is not None and self.now() - self.last_try < PROBE_GAP:
            sent = self.record.keys(self.err)   # 止めている間は送らず、残りの数だけ数え直す（錠は要らない。読むだけ）
            self.pending = sum(1 for e in evs if e["key"] not in sent)
            return
        with filex.lock(self.record.lock):
            if not self.record.exists():
                self.record.seed([e["key"] for e in evs], self.now())   # 初めて: 送らずに控えへ入れる（過去の物が一度に鳴らない）
                self.pending = 0
                return
            sent = self.record.keys(self.err)
            left = sorted((e for e in evs if e["key"] not in sent), key=lambda e: -e["priority"])   # 優先度の高い順（P0 から）
            if len(left) > SUMMARY_OVER:
                if self._try(summary(left)):
                    self.record.add([e["key"] for e in left], "summary", self.last_try)
                    left = []
            else:
                while left and self._try(left[0]):   # 送れなければ、この回は残りを送らない（止めた後の試しも 1 通だけ）
                    self.record.add([left[0]["key"]], "sent", self.last_try)
                    left.pop(0)
            self.pending = len(left)


def from_env(env: Mapping[str, str] = os.environ) -> tuple[Notifier, str | None]:
    """(Notifier, 起動の時に出す字か None)。設定が無い・外れていれば、enabled が偽の Notifier。"""
    conf = load(env)
    if conf is None or isinstance(conf, Refused):
        return Notifier(None, record_path(env)), conf.why if conf else None
    if (urllib.parse.urlsplit(conf["base"]).hostname or "") in PUBLIC and conf.get("click_base"):
        conf = {**conf, "click_base": None}   # 公開のサーバーには Click を付けない（tailnet の名前が漏れる。設計の 4）
    return Notifier(conf, record_path(env)), describe(conf)
