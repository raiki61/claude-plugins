"""部署の会話がターンを終えるときの差し戻しの判定。Stop フック（`python3 orders.py stop`。入口のパスは替えない）の本体の stop_hook と、
差し戻しの文と数え方（stop_reason。結果報告の後の文は stop_after）、差し戻しを使い切った部署を依頼元へ知らせる stalled、受けたタスクの取りを延ばす keep_claim を持つ。
待ち受け（wake_warm.Late）も、ターンの終わりに残った知らせで会話が再開しなかったとき、同じ stop_reason を呼ぶ。

orders.py から分けた（1 モジュール 1 役目。docs/standards/module-boundaries.md の決まり 5。依頼の流れと Stop フックの判定は変わる理由が
違い、待ち受けが依頼の流れ全部を読まずに済む。タスク 4f1797）。
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import shlex
import sys
import tempfile
import time
import typing

# どの会話のターンの終わりにも待たせて走るので、頭で読むのは部署か・裏の処理を待っているかを見分ける部品だけ。ほかは、要ると分かった後に
# 使う関数の中で読む（docs/internals.md の「起動で読む物」）
import deptattrs
import gitx
import installed
import placeattrs
import wakenames
from ports import chat_proc, chat_talk

if typing.TYPE_CHECKING:
    from collections.abc import Callable
    from delivertypes import CompanyOf
    from gittypes import Git
    from porttypes import Gh, Payload


def _gh() -> Gh:
    """gh の口。結果報告の後の部署だけが使うので、使う時に読む（試験は偽物に替える）。"""
    import ghx
    return ghx


def stalled(attrs: deptattrs.Attrs, settings_dir: str, company_of: CompanyOf | None = None, now: Callable[[], float] = time.time) -> bool:
    """差し戻しを使い切って止まった部署を、依頼元の待ち受けへログの知らせ（wake.NOTE）で知らせる。依頼元の受信箱か会社が分からなければ
    知らせない（真偽を返す）。依頼元の待ち受けが今いなくても、張られればログの知らせで届く（結果報告の知らせと同じ宛て方）。"""
    import convos
    from nodes import deliver, wake
    inbox, boss = attrs.boss_inbox, attrs.boss
    if not (inbox and boss and os.path.isdir(inbox)):
        return False
    company = (company_of or (lambda x: convos.inbox_company(x, settings_dir, gitx)))(inbox)
    if not company:
        return False
    at = now()   # 知らせの番号は新しく取る（タスク番号で書くと、--todo がそのタスクに足しが来たと数える。ledger.subject）
    deliver.log(inbox, wake.notice(wakenames.address(company, boss), wake.NOTE, wake.Letter(deliver.new_id(at), None, deliver.stall_line(attrs, installed.RUN)), at))
    return True


def read_sent_back(payload: Payload, key: str | None, tmp_dir: str | None) -> tuple[str, int]:
    """この会話・key（タスク番号）で差し戻した数の控えの (置き場, 数)。読めなければ数は 0。"""
    from nodes import deliver
    path = deliver.stop_count_path(tmp_dir or tempfile.gettempdir(), payload.get("session_id"), key)
    try:
        return path, int(pathlib.Path(path).read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        return path, 0


@dataclasses.dataclass(frozen=True)
class Site:
    """ターンを終えた部署の作業場: 場所 cwd・その部署の属性 attrs と、作業場が main に入ったかを読む git の口 g と gh の口 gh。"""

    cwd: str
    attrs: deptattrs.Attrs
    gh: Gh
    g: Git


def stop_after(payload: Payload, site: Site, count: int, settings: str, rearm: Callable[[], object] | None = None) -> str | None:
    """結果報告し終えた部署のターンの終わりに差し戻す訳（leftovers.leftover が unlanded か finish のとき）。差し戻さないなら None。site は部署の作業場
    （Site）、count はこの会話・このタスクで差し戻した回数（deliver.STOP_LIMIT まで）、rearm はそれを 0 に戻す口、settings は dispatch の設定の置き場。unlanded は --land を使う会社（会社の形の [land] の取り込み方が
    ff-after-ci）だけ（PR で入れる会社は、ブランチがメインブランチに入るのを人の見直しが待つ）。未解決の質問に担当者を書いただけでは、その担当者が
    タスクを受けていなければ誰も追わない。leftover が waiting（頼んだ返事を待つ）か handed（入れる手を別のタスクに預けた）なら、rearm() で
    差し戻した回数を 0 に戻す（預ける前に上限まで差し戻した部署にも、返事や預けた先の答えが出て入っていなければ、また差し戻す）。"""
    sid, attrs, g = payload.get("session_id"), site.attrs, site.g
    if attrs.session and sid and attrs.session != sid:
        return None
    import leftovers
    from nodes import deliver, land, tree
    got = leftovers.leftover(site.cwd, attrs, g, site.gh)
    if got is not None and got[0] in ("waiting", "handed") and rearm:
        rearm()
    if count >= deliver.STOP_LIMIT or got is None or got[0] in ("waiting", "handed"):
        return None
    kind, main = got
    name = attrs.name or "<department>"
    # 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    # terms: english-begin
    limit = f" (this send-back fires up to {deliver.STOP_LIMIT} times; this is #{count + 1})."
    if kind == "finish":
        return (f"Ask {attrs.ask} is delivered and the branch is in the main branch. This is a tmp department, so end the turn "
                f"with {installed.RUN} --done (the machine stops the conversation and cleans up the room). If you are in the middle of a talk "
                f"with the owner, you may end the turn without running --done{limit}")
    # terms: english-end
    common = g.common_dir(site.cwd)
    assert common is not None   # leftover が、ブランチを読めた作業場だけを unlanded と見る
    root = gitx.root_of(common)
    info = tree.read_info(root, settings, g)
    if land.read_rules(info.get("path"), attrs.role, info.get("text"))["mode"] != "ff-after-ci":
        return None
    # terms: english-begin
    return (f"Ask {attrs.ask} is delivered, but the branch is not in the main branch (the local copy of origin/{main}). Before "
            f"you stop, land it with {installed.RUN} --land {shlex.quote(name)} (if another conversation landed it, run git fetch origin and "
            f"then stop). If auto mode's permission check blocked --land, do not retry; ask the front desk (「窓口」) to land it with "
            f"{installed.RUN} --ask {shlex.quote(tree.company_name(root, info))} (this send-back stays off until that ask is answered; even "
            "after a reply, it counts as unanswered until the asks of the reply's open-question holders close; both show in "
            "--todo). Writing a holder in the open questions alone does not deliver an ask to that holder. If the ask was "
            "withdrawn and you will not land, push the branch to origin and end the turn (the asker cleans up with --retire). "
            f"If you are in the middle of a talk with the owner, you may end the turn without landing{limit}")
    # terms: english-end


def _may_rest(payload: Payload, cwd: str, attrs: deptattrs.Attrs) -> bool:
    """残した物が在ってもターンを終えてよいか。どちらも、後で待ち受けが会話を再開させる: 会話が compact の区切りと印した（--compact。
    待ち受けが compact し、続きをさせる）・窓口が持ち主と話している（話が途切れたら 1 度知らせる。talkpause.Pause）。"""
    if attrs.value(wakenames.COMPACT) and attrs.value(wakenames.COMPACT) == payload.get("session_id"):
        return True
    import talkpause
    return talkpause.talking(payload, cwd, attrs)


def stop_reason(payload: Payload, cwd: str, attrs: deptattrs.Attrs, tmp_dir: str | None = None, company_of: CompanyOf | None = None) -> str | None:
    """部署の会話がターンを終えるときの差し戻しの文か None（差し戻さない）。差し戻すなら、この会話・このタスクで差し戻した数を控えに
    1 つ進める。結果報告の前は deliver.stop_verdict、結果報告の後（ブランチをメインブランチに入れていない・畳む部署が終わりの印を
    打っていない）は stop_after が文を決める。結果報告の前の差し戻しを使い切ったときは、止まるのを通し、知られずに止まらないよう依頼元へ
    1 度だけ止まった知らせを置く（stalled）。窓口が持ち主と話している間（talkpause.talking）は、差し戻しも止まった知らせも出さず、数も進めない。呼ぶのは Stop フック（stop_hook）と、ターンの終わりに残った知らせで会話が再開しなかったときの
    待ち受け（wake_warm.Late）。"""
    if _may_rest(payload, cwd, attrs):
        return None
    import config
    from nodes import deliver
    relay = relay_reason(payload, cwd, attrs, tmp_dir)
    if relay:
        return relay
    path, count = read_sent_back(payload, attrs.ask, tmp_dir)
    reason = deliver.stop_verdict(payload, attrs, count, installed.RUN)
    if reason is None and count == deliver.STOP_LIMIT and deliver.stop_verdict(payload, attrs, 0, installed.RUN):
        # 差し戻しを使い切った: 止まるのは通すが、知られずに止まらないよう依頼元へ 1 度だけ知らせる（数を上限より 1 つ進めて、2 度は知らせない）
        try:
            stalled(attrs, config.folder_of(attrs.config, os.environ), company_of)
        except Exception as e:  # 知らせの誤りで Stop フックや待ち受けを落とさない（止まるのは通す）。訳は利用者に見せる
            print(f"works-dispatch が、止まった知らせを依頼元へ置けなかった: {e}", file=sys.stderr)
        pathlib.Path(path).write_text(str(count + 1), encoding="utf-8")
        return None
    if reason is None and attrs.delivered == attrs.ask:
        # 結果報告の後: ブランチをメインブランチに入れずに、か畳む部署が終わりの印を打たずに、ターンを終えて残らない（leftover）。数えるのは別の控え
        path, count = read_sent_back(payload, f"{attrs.ask}-after", tmp_dir)
        reason = stop_after(payload, Site(cwd, attrs, _gh(), gitx), count, config.folder_of(attrs.config, os.environ),
                            rearm=lambda: pathlib.Path(path).unlink(missing_ok=True))
    if reason is None:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pathlib.Path(path).write_text(str(count + 1), encoding="utf-8")
    return reason


def relay_reason(payload: Payload, cwd: str, attrs: deptattrs.Attrs, tmp_dir: str | None = None) -> str | None:
    """--forward で回したタスクの結果報告が届いたのに、依頼元へ返していない部署か窓口のターンの終わりに差し戻す文か None。受けている
    タスクの結果報告の有無に関わらず判じる（窓口は回した後に次のタスクを受ける）。数え方は結果報告の差し戻しと別の控えで、上限は同じ。"""
    if not placeattrs.own_talk(attrs, payload):
        return None   # 同じ作業場の別の会話
    import relays
    from nodes import deliver
    common = gitx.common_dir(cwd)
    owed = relays.relays_owed(deliver.inbox_of(common), attrs, gitx.toplevel(cwd) or cwd) if common else []
    if not owed:
        return None
    path, count = read_sent_back(payload, "relay-" + "-".join(sorted(r["id"] or "" for r in owed)), tmp_dir)
    if count >= deliver.STOP_LIMIT:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pathlib.Path(path).write_text(str(count + 1), encoding="utf-8")
    # 部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    # terms: english-begin
    return ("You forwarded these asks with --forward, and the results of the asks you forwarded them to have come back to you. "
            "The asker of each is still waiting: nothing reaches the asker until you relay. Review the result, do what it needs, "
            "and relay it before you stop:\n" + "\n".join(relays.relay_lines(owed, installed.RUN))
            + f"\n(this send-back fires up to {deliver.STOP_LIMIT} times; this is #{count + 1}).")
    # terms: english-end


@dataclasses.dataclass(frozen=True)
class Reads:
    """差し戻すかを決める前に外を読む口: 場所の属性 attrs_of（placeattrs.read）・裏で動いている処理の数 shells・依頼元の受信箱の会社の名前
    company_of（stalled。None なら受信箱から引く）。"""

    attrs_of: deptattrs.Reader = placeattrs.read
    shells: Callable[[], int | None] = chat_proc.background_shells
    company_of: CompanyOf | None = None


def stop_hook(stdin: typing.IO[str] = sys.stdin, out: typing.IO[str] = sys.stdout, reads: Reads = Reads(), tmp_dir: str | None = None) -> int:
    """プラグインの Stop フック。部署の会話で受けたタスクを結果報告していないか、結果報告の後に残ってはいけないまま止まるなら、止まるのを
    差し戻す（{"decision": "block"}。文と数え方は stop_reason）。
    部署の会話が裏の処理（run_in_background の Bash・裏で立てたサブエージェントなど）を待っている間は差し戻さない（裏の処理が
    終わると Claude Code が会話を再開させるので、結果報告はその後でよい。差し戻すと待つだけのターンを回数の上限まで繰り返した。裏の
    サブエージェントは 0.50.5 まで数えておらず、待つ手の無い会話が 1 つの返答で待つ字を出し続けた。2026-10-17 の割り振り）。裏の処理の
    終わりの知らせが入力の待ち行列に残っている間も差し戻さない（ターンの終わりの後に Claude Code がそれを渡して会話を再開させる。
    差し戻すと、差し戻しの文が先に渡り、知らせは待ち行列に残ったまま差し戻しを使い切った。2026-10-27、タスク番号 f1d5c5）。どちらも
    数え方は会話の口の resumers。待ち行列に残った知らせが会話を再開させないこともある（会話の記録で、積まれたまま渡らない知らせを
    見た）ので、そのときは待ち受けが少し待ってから同じ差し戻しを送る（wake_warm.Late）。動いているのを確かめられないとき
    （一覧も ps も無く、待ち行列も空）は差し戻す。待っている印を herdr に出すのは tiers の statusline
    （tiers-statusline setup で入れる。全部の会話に効き、30 秒ごとに描き直す）の受け持ちで、ここでは出さない。
    働くのは場所の属性の会話だけ（placeattrs.own_talk）。同じ作業場で動くほかの会話には何もしない。
    reads は外を読む口（Reads）、tmp_dir は差し戻した数の控えの置き場（read_sent_back）。"""
    payload: Payload = json.loads(stdin.read() or "{}")
    cwd = payload.get("cwd") or os.getcwd()
    attrs = reads.attrs_of(cwd)   # 場所の部署の属性（git の口は呼ぶ時に引く。試験は偽物に替える。tests/fakegit.wire）
    if not placeattrs.own_talk(attrs, payload):
        return 0   # 同じ作業場のほかの会話（部署の会話が起動した入れ子の claude -p など）。差し戻しも取りの延ばしもしない
    told = keep_claim(cwd, attrs) if attrs.role else None
    if not attrs.role or not attrs.ask or chat_talk.resumers(payload, reads.shells):
        if told:
            out.write(json.dumps({"systemMessage": told}, ensure_ascii=False))
        return 0
    reason = stop_reason(payload, cwd, attrs, tmp_dir, reads.company_of)
    if reason or told:
        out.write(json.dumps({**({"decision": "block", "reason": reason} if reason else {}),
                              **({"systemMessage": told} if told else {})}, ensure_ascii=False))
    return 0


def keep_claim(cwd: str, attrs: deptattrs.Attrs, now: Callable[[], float] = time.time) -> str | None:
    """部署の会話のターンの終わりに、受けたタスクの取り（属性 company.claim。taskclaim）を延ばし、属性を書き直す。持ち主に見せる訳か None。
    取りの印の無い場所では何も読まない。延ばせなくても会話は止めない。"""
    if not attrs.claim:
        return None
    try:
        import taskclaim   # 印の在る部署だけが読む
        from nodes import provision
        stamp, told = taskclaim.keep(attrs, cwd, gitx, clock=now)
        # 読んだ後に待ち受けが次のタスクを渡して印を書き替えていれば、古いタスクの印で上書きしない
        if stamp is not ... and placeattrs.read(cwd).value(taskclaim.ATTR) == attrs.value(taskclaim.ATTR):
            common = gitx.common_dir(cwd)
            assert common is not None   # 部署の属性が在る場所は git の作業場
            provision.mark(cwd, gitx.root_of(common), {taskclaim.ATTR: stamp}, gitx)
    except Exception as e:   # noqa: BLE001（取りの延ばしの外れで、ターンの終わりを止めない）
        return f"works-dispatch: 受けたタスクの取り（claim）を延ばせなかった（{e}）"
    return told
