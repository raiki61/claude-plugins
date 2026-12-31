"""待ち受けと順番待ちが使う名前の部品: 受信箱の置き場と場所の鍵、部署と窓口の属性（company.*）の名前、宛先の作り方。
名前だけを持ち、ファイルは読み書きしない（読み書きは wakestate・wakemark・wakequeue、渡す流れは nodes/wake.py）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import typing
from collections.abc import Iterable

import deptattrs
from kit import filex

if typing.TYPE_CHECKING:
    from taskcore.ids import SessionId
    from gitcore import GitDir
    from taskcore.logs import InboxDir

WAKE_DIR = "wake"   # 受信箱の下の、待ち受けの印と読んだ所の置き場
QUEUE_DIR = "queue"  # 受信箱の下の、部署ごとの順番待ちの置き場
LOG = "log.jsonl"   # 受信箱のログ（deliver ノードと同じ名前）
REST = "rest"       # 部署と窓口の属性 company.rest: 会話が自分で「今は空にしてよい区切り」と印した（--rest）。値は印した時の会話の id。
                    # ターンの終わりの待ち受けが窓に /clear を打って消す。人の文でターンが始まると外れる
COMPACT = "compact"   # 部署と窓口の属性 company.compact: 会話が自分で「ここで compact してよい区切り」と印した（--compact）。値は印した時の
                      # 会話の id。ターンの終わりの待ち受けが窓に /compact を打ち、compact の後の会話の始まりの待ち受けが印を外して会話を続けさせる。
                      # 人の文でターンが始まると外れる
COMPACT_FOCUS = "compact-focus"   # 部署と窓口の属性: --compact に渡した焦点（/compact の後ろに付けて、要約に残させる物）
# --compact で待ち受けが /compact を打つ下限の文脈（トークン）。これより小さい会話は compact の費用の元が取れない: Opus 5.5 の値段
# （https://platform.claude.com/docs/en/about-claude/pricing 。キャッシュの読み $0.20・出力 $20・1 時間の書き込み $8 / 100 万トークン）で、
# 10 万トークンの compact は約 $0.14（読み 10 万・要約の出力約 3 千・要約の書き込み約 8 千）、後の要求 1 回の読みは約 $0.018 安くなり、
# 約 8 回で元が取れる。5 万では約 16 回かかる。my_notes の 3.5 日の会話の記録（2026-10-17〜20）の、ターンの境目からの要求の数の中央値は 12〜45
COMPACT_FLOOR = 100000
FINISHED = "finished"   # 畳む部署の属性 company.finished: 会話が自分で「終わった、片付けてよい」と印した（--done）。値は印した時の
                        # 会話の id。ターンの終わりの待ち受けが印を外して --retire を裏で走らせる。人の文でターンが始まると外れる
RETIRE_KEPT = "retire-kept"   # 部署の属性: --retire が片付けずに残した訳（--clean の一覧に出す）
BARE_START = "bare-start"   # 部署の属性: 裏の会話を最初の文を付けずに起動する部署（値は 1。PR の部署。最初の文は開く回が窓に打つか、
                            # --open-only なら持ち主が打つ）。--task の道が起動のたびに書き直す。起動したばかりの会話の待ち受けは、
                            # この部署では来ない最初の文を待たない（wake_handoff.unready）
LAUNCHED = "launched"   # 部署と窓口の属性: 起動したときの会社の形の model・effort・起動の設定（rolelaunch.launch_key の字。--task と --move が書く）
LAUNCHING = "launching"   # 窓口の属性: --move が company.launched を書いて起動した会話が、まだ --desk を打っていない（--desk が外す）
RESTARTING = "restarting"   # 部署と窓口の属性: 待ち受けが --move --if-changed を走らせている間、その会話の id（--move が前の会話を止めたら外す）
RESTART_KEPT = "restart-kept"   # 部署と窓口の属性: 起動し直さずに残した今の値（rolelaunch.launch_key の字）。同じ値では起動し直しを試し直さない
MOVE_TO = "move-to"   # 部署と窓口の属性: 持ち主か窓口が --move を打ったが、ターンの途中で移せなかったときの予約（名指したアカウントか、名指さなければ accounts.ANY）。ほかのアカウントへは、そのターンの終わりに --if-changed が移す（今のアカウントなら、区切りでそのまま起動し直す）。待ち受けが always の部署の作業場を進めて役の定義などが替わったときも、今のアカウントを書く（wake_handoff.follow_main）
EARLY = "使用上限に当たる前の区切りで移す"   # ログの moved の行の why（--if-changed と待ち受けが、使用率・時間帯・予約で移した・移さなかった。字は前の記録と同じに残す）
MOVE_KEPT = "move-kept"   # 部署と窓口の属性: 区切りで早めに移そうとして移せなかった先のアカウント（, でつなぐ。accounts.kept）。早めに移す先に選ばない（起動し直すか、--move で名指し直すと外れる）
MOVE_SKIPPED = "move-skipped"   # 部署と窓口の属性: 早めに移さなかった訳の種類（<アカウント>/<種類>）。同じ訳ではログに重ねて書かない
# 部署と窓口の属性: 待ち受けの回が起動し直そうとして、今は起動し直さない（NOT_NOW）で終わった訳か、予約を試す前に止めた訳（wake_move.note_unmoved）の
# うち、最後にログの moved の行に書いた物（<アカウント>/<移る先>/<受けているタスク>/<行の detail>）。同じ訳ではログに重ねて書かない。起動し直すか、
# --move で予約し直すと外れる
MOVE_FAILED = "move-failed"
MOVE_TOLD = "move-told"   # 部署と窓口の属性: 今の予約（MOVE_TO）で移せなかった訳を、会話に知らせた印。予約ごとに 1 度だけ知らせる（起動し直すか、--move で予約し直すと外れる）
# 予約した移し（MOVE_TO）ができなかったことを、待ち受けが会話に知らせる文の頭（movetext.unmoved_text）。この文で始まるターンを、待ち受けが人の文と
# 取り違えない印にもする（wake_compact.sent）
UNMOVED = "知らせ（works-dispatch の待ち受けから）: 予約した移し（--move）ができなかった"
# 持ち主との話が途切れたので、話の間に届いた物を片付けるよう、待ち受けが窓口の会話に知らせる文の頭（talkpause.Pause）。この文で始まるターンを、
# 待ち受けが人の文と取り違えない印にもする（wake_compact.sent）。窓口だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
# terms: english-begin
PAUSED = "Notice from the works-dispatch waiter: the talk with the owner has paused"
# terms: english-end
# 部署と窓口の属性: 使用上限か時間帯で止まった会話を、--move --if-limited が移さずに待っている印（待つ処理ごとの字）。後から待ち始めた
# --move が書き替え、会話のターンが誤りなく終わると外れ（wake_hook.ended_well）、起動し直すと外れる。字が自分の物でなくなった処理は待つのをやめる
LIMIT_HOLD = "limit-hold"
# 部署か窓口の会話が、起動し直す前に書く引継ぎ（完了したこと・次の手）のファイル。作業場の git の場所（git rev-parse --git-dir）に置く。
# 起動し直した会話への最初の文（--move の move-brief.md）が、在れば指す（2026-10-19 に調べもの・割り振りが書いたのに最初の文が触れず、
# 移った先の会話が読み落としえた。タスク番号 20261019-004101-f39d00 の困りごと）
HANDOFF = "handoff.md"
# --move --if-changed が「今は起動し直さない」で終わる値（会話がターンの途中・入力フィールドに打ちかけの字）。訳がすぐ替わるので、待ち受けは
# 今の値を RESTART_KEPT に残さず、次の区切りで試し直す。sysexits の EX_TEMPFAIL（https://man.freebsd.org/cgi/man.cgi?query=sysexits ）
NOT_NOW = 75
HANDED_OVER = "WORKS_DISPATCH_WAKE_FROM"   # 環境変数: 前の版の待ち受けから替わった印（値は前の待ち受けの印の token。wake_wait.hop）
# 部署と窓口の属性: 機械が窓の会話にコマンドを打つ直前に書く、打った字の控え（typed_mark。打った字とその時の会話の id）。
# own_typed が、送られずに入力フィールドに残った字を機械の物と見分けるのに使う。控えは 1 件で、次に打つと書き替わる
TYPED = "typed"


def typed_mark(session: SessionId | None, text: str) -> str:
    """属性 TYPED に書く値: 会話 session の窓に、機械が text を打った控え（JSON の {"session", "text"}）。"""
    return json.dumps({"session": session, "text": text}, ensure_ascii=False)


def _typed_of(attrs: deptattrs.Attrs) -> tuple[typing.Any, str]:
    """属性 TYPED の控えの (会話の id, 打った字)。字は入力フィールドの読み（chat.typed）と同じく空白を 1 つに詰める。無い・読めなければ (None, "")。"""
    try:
        mark = json.loads(attrs.typed or "{}")
    except ValueError:
        return None, ""
    if not isinstance(mark, dict):
        return None, ""
    return mark.get("session"), " ".join(str(mark.get("text") or "").split())


def own_typed(box: str | None, attrs: deptattrs.Attrs, session: SessionId | None = None) -> str | None:
    """窓の入力フィールドの字 box（chat.typed）が、機械が打って送られずに残ったコマンドなら、その打った字。ほかは None。
    機械の物と見るのは、字が属性 TYPED の控えの字だけ（後ろに Claude Code の引数の候補の [..] が付いてもよい。候補は薄字〔SGR 2〕で
    描かれず、typed が除けない）で、控えの会話の id がその会話（session。省けば属性の会話 company.session）のときだけ。ほかの字
    （控えが無い・前の会話の控え・控えと違う字・後ろに打ち足した字）は人の打ちかけと見る（消さない・送らない）。残った字の扱いは呼ぶ側が
    決める（docs/internals.md の「機械が打った字が残ったとき」）。"""
    sid = session or attrs.session
    mark_sid, text = _typed_of(attrs)
    if not (box and text and sid and mark_sid == sid and box.startswith(text)):
        return None
    rest = box[len(text):]
    return text if not rest or re.fullmatch(r" \[[^\[\]]*\]", rest) else None


def address(company: str, name: str) -> str:
    return f"{company}/{name}"


def addresses(company: str, attrs: deptattrs.Attrs, former: Iterable[str] = ()) -> list[str]:
    """その場所が受ける宛先の並び（今の名前が先、前の名前が後）。名前が無ければ空（待ち受けを張らない）。"""
    names = [attrs.name] + list(former) if attrs.name else []
    return list(dict.fromkeys(address(company, n) for n in names if n))


def key(place: GitDir) -> str:
    """場所（worktree の .git の場所）の鍵。印と読んだ所のファイル名。"""
    return hashlib.sha1(filex.folded(place).encode("utf-8")).hexdigest()[:16]


def wake_dir(inbox: InboxDir) -> str:
    return os.path.join(inbox, WAKE_DIR)
