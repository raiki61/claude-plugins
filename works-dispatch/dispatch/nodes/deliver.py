#!/usr/bin/env python3
"""deliver ノード: 依頼と結果報告（会社の形の設計 4.5・4.10 の 3・9.2）の中身。宛先と依頼元の窓を決め、要約の項目を確かめ、受信箱に
記録を残し、会話に渡す 1 行を作る（窓には打たず、ログの知らせとして待ち受けが渡す）。流れ（どの順に呼ぶか）は askflow.py が持つ。
宛先と依頼元の窓の決め方は deliver_target.py、タスクと要約の書式（頭書き・書き方の文・要約の項目の読みと検査）は deliver_front.py、
受信箱と台帳の読み書きは inboxio.py、頭書きの無い古い物の読みは deliver_legacy.py に分けた（このファイルは部署の属性の読み書き・結果報告の検査・
会話に渡す 1 行・Stop フックの判定を持ち、分けた名前を呼ぶ側のため読み直して出す）。

- 宛先: 「会社/役」か部署の名前か会社の名前。会社を省けば頼む側の会社。部署の名前（属性 company.name）が先に当たる。会社の名前
  だけなら、その会社の窓口（本社の、--desk で名付けた会話）に届ける。役で宛てたときは、その役の
  always の部署（company.lifecycle=persistent）に届け、無ければ新しく立てる（4.10 の 1・2。畳む部署はタスクごとに立てる）。
- 依頼元の窓: 部署の属性 company.boss-session（頼んだ会話の id）、無ければ company.boss と company.boss-account から会話の一覧で
  引いた会話を、herdr のペインと結ぶ。結び方は、その会話を持つ部署の窓、ペインの会話の印（agent_session）と場所が合うもの、
  頼んだときのペイン（company.boss-pane）の順。ペインの会話の印は裏の会話の attach の窓では別の会話の id を指すことがある
  （2026-10-16 に herdr 0.9.3 で見た）ので、場所が合わない物は使わない。
- 要約の項目: 既定は「結論」「決め手」「未解決の質問」「ブランチ」。会社の形（.claude/company.toml か設定の置き場の同じ書き方のファイル）の
  [[roles]] の deliver で役ごとに替えられる（読むのは role ノード）。項目は見出し（`## 結論`）か行の頭の札（`結論: …`）で書く。結論は 3 行以内、
  決め手は原典の URL を含むこと、ほかは空でないこと。ブランチは書かなければ部署のブランチを機械が足す。
- 結果報告の検査: 役の deliver_check（会社の形）のコマンドを、項目を確かめた後に部署の作業場のルートで走らせる（gate）。何を確かめるかは会社の
  側のスクリプトが持ち、ここは決め打ちしない。0 以外で終われば送らない。
- 受信箱: 依頼元の会社の共通の .git の中の company/inbox（INBOX）。commit されず、部署の worktree を消しても残り（4.10 の 1。
  部署ごとの .git/worktrees/<部署> は git worktree remove で一緒に消える）、勤め先のリポジトリの .gitignore も触らない。
  タスクと結果報告の本文を 1 件 1 ファイルで置き、log.jsonl に誰が誰に何を頼み何が返ったかを 1 行ずつ足す。
- Stop フック: 部署（company.role の在る場所）の会話で、受けたタスク（company.ask）の結果報告（company.delivered）が完了していなければ、
  止まる前に結果報告のコマンドで返すよう差し戻す（外の状態を待つ部署へは、待つ仕掛けの置き方 OUTSIDE_WAIT も足す）。同じ会話・同じタスクで差し戻すのは STOP_LIMIT 回まで（使い切って止まるときは、依頼元へ
  stall_line の知らせを 1 度置く。stops.stalled）。裏の処理（裏の Bash・サブエージェント）が
  動いている間と、その終わりの知らせが会話に渡る前は差し戻さない（どう見るかは claudex_talk.resumers。知らせで会話が再開しなければ、待ち受けが少し待って同じ差し戻しを送る。wake_warm.Late）。結果報告した後の差し戻し（メインブランチに入れていない・終わりの印が無い）は
  stops.stop_after が持つ。
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shlex
import typing

import deliver_front
from kit import filex
import deptattrs
import gitx
from deliver_front import (  # noqa: F401  要約の項目の書式は deliver_front.py へ分けた。呼ぶ側のため名前を読み直して出す
    BRANCH_ITEM, CONCLUSION_ITEM, CONCLUSION_LINES, DEFAULT_ITEMS, ENGLISH, FENCE, ITEM_ALIASES, OPEN, PREAMBLE, REVIEW, TIGHT, URL,
    URL_ITEMS, canon, check, parse, required_items, summary_text, unsure_problems)
from inboxio import digest, log, log_each, new_id, put, records, rows_about  # noqa: F401  inboxio.py へ分けた名前を、呼ぶ側のため読み直して出す
from taskcore.ledger import INBOX, LOG, closed_ids, common_of_inbox, inbox_of, open_asks  # noqa: F401  芯へ移した名前を、呼ぶ側のため読み直して出す
from taskcore.questions import OWNER_KEYS  # noqa: F401

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId, SessionId
    from taskcore.logs import InboxDir
    from collections.abc import Callable, Mapping, Sequence
    from delivertypes import OpenQuestion, Parked, ShellRun
    from gittypes import Git
    from porttypes import Payload
    from taskcore.viewtypes import LogRow, Review
    from wakequeue import Item

SHORT_TEXT = 400                  # これより長いか改行を含むタスクの文は、本文を窓に打たず受信箱のファイルを指す
STOP_LIMIT = 3                    # 同じ会話・同じタスクで Stop フックが差し戻す上限


# ---- 受信箱と記録（読み書きは inboxio.py に分けた。呼ぶ側のため名前を読み直して出す） ----

# 保留にしたタスク（--wait <訳> --park）: JSON の並び。1 件は {id, why, at, boss, boss-session, boss-account, boss-pane, boss-inbox}
PARKED = "parked"


def parked_of(attrs: deptattrs.Attrs, strict: bool = False) -> list[Parked]:
    """部署の属性 company.parked の並び（保留にしたタスク）。読めない（JSON でない・id の在る物の並びでない）とき、strict なら
    gitx.AttrError（書き足す道が、空として上書きして保留のタスクを消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.parked or "[]"
    try:
        got: list[Parked] = json.loads(raw)
        ok = isinstance(got, list) and all(isinstance(x, dict) and isinstance(x.get("id"), str) and x["id"] for x in got)
    except ValueError:
        ok = False
    if ok:
        return got
    why = f"部署 {attrs.name or '?'} の属性 company.{PARKED} が保留のタスクの JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitx.AttrError(why + f"。git config --worktree company.{PARKED} で直してから打ち直す")
    filex.warn(f"注記: {why}。保留のタスクは無いものとして読んだ")
    return []


# 依頼元の属性（--ask が部署に書き、保留の件にも写す 5 つ）
BOSS_KEYS = ("boss", "boss-session", "boss-account", "boss-pane", "boss-inbox")

# その作業場が結果報告の行を書いた受信箱の並び（JSON）。結果報告の行は依頼元の受信箱にだけ在り、作業場の会社のログからは、ほかの行が
# その受信箱を指していないとたどれない。依頼の無い結果報告（ask が null）や、後で別の会社の依頼を受けて company.boss-inbox が
# 替わった後も、その作業場の結果報告を引けるよう、--deliver が書いた先を控える（2026-12-06、arsenal の部署が my_notes へ出した結果報告の
# 持ち主の問いが、その部署の会話に 1 度も添えられなかった。タスク 7e5ec5）
DELIVERED_TO = "delivered-to"


def delivered_to(attrs: deptattrs.Attrs, strict: bool = False) -> list[InboxDir]:
    """部署の属性 company.delivered-to の受信箱の並び。読めない（JSON の字の並びでない）とき、strict なら gitx.AttrError（書き足す道が、
    空として上書きして前の控えを消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.delivered_to or "[]"
    try:
        got: list[InboxDir] | None = json.loads(raw)
    except ValueError:
        got = None
    if isinstance(got, list) and all(isinstance(x, str) and x for x in got):
        return got
    why = f"部署 {attrs.name or '?'} の属性 company.{DELIVERED_TO} が受信箱の JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitx.AttrError(why + f"。git config --worktree company.{DELIVERED_TO} で直してから打ち直す")
    filex.warn(f"注記: {why}。結果報告を書いた受信箱は無いものとして読んだ")
    return []


def inbox_at(place: str, g: Git) -> InboxDir | None:
    """場所 place の会社の受信箱のパス（g は git の口）。git の場所でなければ None。"""
    common = g.common_dir(place)
    return inbox_of(common) if common else None


def place_inboxes(common: str | None, attrs: deptattrs.Attrs) -> list[InboxDir]:
    """その作業場の行（出した結果報告・頼んだタスク）を引く起点の受信箱の並び: 作業場の会社の受信箱、依頼元の受信箱（company.boss-inbox）、
    結果報告を書いた受信箱（company.delivered-to）。ここから todo.inboxes_from で行が指すほかの受信箱へたどる。common が無ければ作業場の会社の物は除く。"""
    got = ([inbox_of(common)] if common else []) + ([attrs.boss_inbox] if attrs.boss_inbox else []) + delivered_to(attrs)
    return list(dict.fromkeys(got))


# 人の回答待ちの印（--wait。部署の属性）。値はタスク番号と訳。A2A の input-required（人の入力が要って止まっているタスク）に当たる
WAITING, WAITING_WHY = "waiting", "waiting-why"


def park_marks(attrs: deptattrs.Attrs, why: str, at: float) -> tuple[dict[str, str | None], Parked]:
    """部署の今のタスク（属性 company.ask）を回答待ちのまま保留にする属性の書き換え（--wait <訳> --park と、回答待ちのタスクを持つ部署に
    順番待ちが来たときの待ち受け〔wake_hook〕が使う）。(書く属性, 保留の件)。受けたタスクと依頼元を company.parked に移し、今のタスクを空ける
    （次のタスクを受けられる）。結果報告済みの印は書かない（タスクはログで回答待ちのまま閉じない）。保留の並びを読めなければ gitx.AttrError。"""
    assert attrs.ask is not None   # 呼ぶ側（--wait と待ち受け）が、今のタスクが在るのを見てから呼ぶ
    entry: Parked = {"id": attrs.ask, "why": why, "at": at, "boss": attrs.boss, "boss-session": attrs.boss_session,
                     "boss-account": attrs.boss_account, "boss-pane": attrs.boss_pane, "boss-inbox": attrs.boss_inbox}
    kept = [p for p in parked_of(attrs, strict=True) if p["id"] != entry["id"]]
    return ({PARKED: json.dumps(kept + [entry], ensure_ascii=False), "ask": None, "ask-digest": None, WAITING: None,
             WAITING_WHY: None, **{k: None for k in BOSS_KEYS}}, entry)


def park_record(attrs: deptattrs.Attrs, cwd: str, why: str, at: float, auto: str | None = None) -> LogRow:
    """保留にしたことをログに残す kind waiting の行（parked が true）。auto は、待ち受けが自分で保留にしたときの訳。"""
    row: LogRow = {"id": attrs.ask, "kind": "waiting", "at": at, "why": why, "parked": True,
                   "from": {"name": attrs.name, "session": attrs.session, "place": cwd}}
    if auto:
        row["auto"] = auto
    return row


GATE_TAIL = 20   # 結果報告の検査が通らなかったとき、部署に返す検査の出力の終わりの行数


def child_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """シェルの字で走らせる子に渡す環境。子の Python の標準入出力を UTF-8 にする（入力の JSON を UTF-8 で渡し、出力を UTF-8 で読むので、
    Windows の既定の符号〔cp1252・cp932〕のままだと日本語の入力を読み違え、日本語を print して UnicodeEncodeError で落ちる）。"""
    return {**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"}


def gate(command: str, place: str, payload: Mapping[str, object], runner: ShellRun) -> tuple[int, str]:
    """結果報告の検査。command（シェルの字）を place（部署の作業場のルート）で走らせ、payload（role・ask・boss・branch・place・items・open・summary・
    version。boss は返し先の依頼元の名前で、--handover で移した依頼元は後継に読み替えた後の物）を JSON で標準入力に渡す。(終了の値, 標準出力と標準エラーの終わりの GATE_TAIL 行)。0 なら通った、0 以外なら送らない。
    runner は subprocess.run（このノードは subprocess を持たないので、流れの askflow.py が渡す）。"""
    p = runner(command, shell=True, cwd=place, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
               text=True, encoding="utf-8", errors="replace", env=child_env())
    both = (p.stdout or "") + (p.stderr or "")
    return p.returncode, "\n".join(both.rstrip().splitlines()[-GATE_TAIL:])


def absent_files(command: str, place: str) -> list[str]:
    """結果報告の検査のコマンドの字のうち、place からの相対のファイルの名に見えて（/ を含むか拡張子を持つ）place に無い物の並び。会社の形は
    origin のメインブランチから読むが、検査は部署の作業場で走るので、台本の入る前のメインブランチから切ったブランチでは台本が無い（2026-10-17 に my_notes の
    調べものの結果報告が tools/deliver_check.py が無くて止まった）。"""
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    return [w for w in words if not w.startswith("-") and not os.path.isabs(w) and ("/" in w or os.path.splitext(w)[1])
            and not os.path.exists(os.path.join(place, w))]


def flat(text: str) -> str:
    return " / ".join(x.strip() for x in text.splitlines() if x.strip())


# ---- 会話に渡す 1 行（ログの知らせの文） ----

def deliver_command(run: str) -> str:
    """run は dispatch.py を起動する字（引用符付きの Python と dispatch.py のパス。installed.RUN）。"""
    return f"{run} --deliver <要約のファイル>"


def rules_of(required: Sequence[str]) -> list[str]:
    """要る項目に付く決まりの短い文の並び（返し方の文に添えて、部署が送り返されてから知ることを減らす）。"""
    out = []
    if OPEN in required:
        out.append(f"{OPEN}は見出しでなく、頭書き（1 行目と閉じの行が +++ の TOML）の [[open]] に question と holder で 1 件ずつ書く"
                   "（無ければ open = []）")
    if REVIEW in required:
        out.append(f"{REVIEW}は見出しでなく、頭書きの [review] に by（{'・'.join(deliver_front.REVIEWERS)}）と verdict（{'・'.join(deliver_front.VERDICTS)}）で書く"
                   f"（{deliver_front.NO_REVIEW} と {deliver_front.PASS} でない判定には why に訳）")
    if CONCLUSION_ITEM in required:
        out.append(f"{CONCLUSION_ITEM}は {CONCLUSION_LINES} 行以内")
    out += [f"{name}には原典の http(s) の URL が要る（無い URL や、決め手でない URL を足さない）" for name in required if name in URL_ITEMS]
    if BRANCH_ITEM in required:
        out.append(f"{BRANCH_ITEM}は書かなければ機械が足す")
    return out


def tail(required: Sequence[str], run: str) -> str:
    """タスクの後ろに付ける、返し方の 1 文。run は渡す会話のアカウントの dispatch.py を起動する字にする。要る項目と、その項目に付く決まり（URL が要るか など）を書く。"""
    rules = rules_of(required)
    return (f" 終わったら、要約を {'・'.join(required)} の項目で書いたファイルにして、{deliver_command(run)} で"
            "依頼元へ返す（項目が足りなければ送られずに返ってくる" + (f"。{'・'.join(rules)}" if rules else "") + "）。")


def ask_head(ask_id: AskId, sender: str | None, text: str | None, file: str | None) -> str:
    """宛先の部署の会話に渡す 1 行の、返し方（tail）の前まで。短い文は本文ごと、長い物は受信箱のファイルを指す。コマンドの字を含まないので、
    どのアカウントの会話にもそのまま渡せる。「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。
    タスクの文がそれを打ち消さないように）。"""
    head = f"タスクです（タスク番号 {ask_id}、{sender} から）: "
    return head + inline(text, f"{file} を読んで進めてください。")


def inline(text: str | None, pointer: str) -> str:
    """会話に渡す 1 行に入れる中身: 短い 1 行の文（SHORT_TEXT 字まで）は文のまま、長いか改行を含む物と空の物は、受信箱のファイルを指す文 pointer。"""
    return text if text and "\n" not in text and len(text) <= SHORT_TEXT else pointer


def queued_text(item: Item, run: str, plain: Callable[[list[Item]], str]) -> str:
    """順番待ちの件 item を会話に渡す字。返し方のコマンドの字は、渡す側（受ける部署の待ち受けか --take を打った会話）の run で
    ここで組む。積む側が組むと、積んだ会話のアカウントのプラグインの置き場のパスが、別のアカウントの部署に渡った（2026-12-17、p1 の
    会話が積んだタスクが p3 の窓口に p1 のパスで渡った。タスク 0e4a5d）。件は、返し方の前までの 1 行 line・要る項目 required・
    積んだ後の足しの行 added を持つ。required の無い前の版の件は、積む側が組んだ line をそのまま渡す（line も無ければ plain([item])）。"""
    base = item.get("line") or plain([item])
    if isinstance(item.get("required"), list):
        base += tail(item["required"], run)
    return "\n".join([base] + [x for x in item.get("added") or [] if isinstance(x, str)])


@dataclasses.dataclass(frozen=True)
class Report:
    """1 通の結果報告の中身: 部署のブランチ branch・項目の名前ごとの文 items・役が求める項目の並び required と、要約の頭書きから読んだ
    未解決の質問 questions（open の並び）・見直しの結果 review。受信箱のファイル・ログの行・会話に渡す 1 行は、どれもここから作る。"""
    branch: str | None
    items: dict[str, str]
    required: list[str]
    questions: list[OpenQuestion] | None
    review: Review | None

    def text(self) -> str:
        """受信箱に置く要約の全文。"""
        return summary_text(self.items, self.required)


def deliver_line(ask_id: AskId | None, sender: str, report: Report, path: str) -> str:
    """依頼元の会話に渡す 1 行（要約を本文ごと。全文は受信箱）。"""
    items, required = report.items, report.required
    order = list(required) + [k for k in items if k not in required]
    body = " ".join(f"【{k}】{flat(items[k])}" for k in order if items.get(k))
    return f"結果報告です（タスク番号 {ask_id or '-'}、{sender}・ブランチ {report.branch or '-'} から）: {body} （全文: {path}）"


# ---- Stop フック ----

# 外の状態（PR の検査・マージキュー・ほかの PR のマージ）を待つ部署への、待つ仕掛けの置き方。部署だけが読む文なので英語。
# 2026-11-28 に example-app の部署が、gates の waitgate に until と sleep の待ちのループを止められて「待つ仕掛けが置けない」と読み、
# 待ちを依頼元へ渡す結果報告をして止まった（my_notes のタスク 7eb034）。waitgate が止めるのは sleep を回す while・until で、回数の決まった for は通す
# terms: english-begin
OUTSIDE_WAIT = (
    "If you are waiting for an outside state (a PR's checks, the merge queue, another PR's merge), nothing wakes you unless you "
    "place a waiter before you end the turn: run a command that ends when the state changes with run_in_background, e.g. "
    "`gh pr checks <N> --watch` for checks, or a bounded loop for a state with no waiting command, e.g. "
    "`for i in $(seq 1 120); do s=$(gh pr view <N> --json state -q .state); [ -n \"$s\" ] && [ \"$s\" != OPEN ] && break; sleep 60; done; echo $s` "
    "(the waitgate hook blocks while/until loops that sleep, not a for loop with a fixed count; if the loop runs out, check and "
    "place it again). Do not deliver only to hand the waiting over to the asker."
)
# terms: english-end


def stop_verdict(payload: Payload, attrs: deptattrs.Attrs, count: int, run: str) -> str | None:
    """差し戻すなら、その訳の文。差し戻さないなら None。count はこの会話・このタスクで差し戻した回数。
    部署が --wait で人の回答待ちにしたタスク（company.waiting が今のタスク）は促さない（人がその会話に打つと印が外れ、また促す）。"""
    if not attrs.role:
        return None
    ask = attrs.ask
    if not ask or attrs.delivered == ask or attrs.waiting == ask:
        return None
    sid = payload.get("session_id")
    if attrs.session and sid and attrs.session != sid:
        return None   # 同じ作業場の別の会話（部署の会話ではない）
    if count >= STOP_LIMIT:
        return None
    boss = attrs.boss or "the asker"
    # 本文の場所も添える。タスクを渡した字が会話に届かなくても、この差し戻しで本文へたどれる（my_notes のタスク 4bae53 は、起動し直した
    # 会話がタスク番号だけを見て、本文を読まずに「受けているタスクは無い」と結果報告した）。部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    file = os.path.join(attrs.boss_inbox or "", f"{ask}-ask.md")
    # terms: english-begin
    body = f"The ask's text is at {file} (read it first if you have not). " if attrs.boss_inbox and os.path.isfile(file) else ""
    return (f"You have not delivered ask {ask} yet. {body}Before you stop, write a summary to a file and send it to {boss} with "
            f"{run} --deliver <summary-file> (the command names any missing sections). If something keeps you from finishing, "
            "write it as an open question in the summary and deliver anyway "
            f"(this send-back fires up to {STOP_LIMIT} times; this is #{count + 1}). If you are only waiting for background work "
            "(run_in_background Bash or Agent) to finish, you may end the turn (this send-back does not fire while it runs, and its "
            "completion notification wakes the conversation). " + OUTSIDE_WAIT)
    # terms: english-end


def stall_line(attrs: deptattrs.Attrs, run: str) -> str:
    """部署がタスクを結果報告しないまま Stop フックの差し戻しを使い切ってターンを終えたとき、依頼元へ渡す知らせの 1 行。差し戻しの後は
    会話を再開させる物が無く、部署は知られずに止まる（2026-10-26 の見渡し。順番待ちのタスクが 45 分渡らなかった。タスク番号 3ddd8e）。"""
    ask, name = attrs.ask, attrs.name or "部署"
    return (f"止まった知らせです: {name} はタスク番号 {ask} のタスクを結果報告しないまま、止まる前の差し戻し（{STOP_LIMIT} 回）を使い切って"
            f"ターンを終えた。部署の会話を再開させる物はもう無い。続けさせるなら {run} --note {ask} --text '<続けてほしいこと>' で足しを"
            "送ると、部署の会話が再開する。")


def stop_count_path(tmp_dir: str, session_id: SessionId | None, key: str | None) -> str:
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", f"{session_id or '-'}-{key}")
    return os.path.join(tmp_dir, "works-dispatch-stop", safe)
