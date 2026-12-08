"""待ち受けと順番待ちが使う名前の部品: 受信箱の置き場と場所の鍵、部署と窓口の属性（company.*）の名前、宛先の作り方。
名前だけを持ち、ファイルは読み書きしない（読み書きは wakestate・wakemark・wakequeue、渡す流れは nodes/wake.py）。
"""

import hashlib
import os
import re

from ports import chat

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
LAUNCHED = "launched"   # 部署と窓口の属性: 起動したときの会社の形の model・effort・起動の設定（rolelaunch.launch_key の字。--task と --move が書く）
LAUNCHING = "launching"   # 窓口の属性: --move が company.launched を書いて起動した会話が、まだ --desk を打っていない（--desk が外す）
RESTARTING = "restarting"   # 部署と窓口の属性: 待ち受けが --move --if-changed を走らせている間、その会話の id（--move が前の会話を止めたら外す）
RESTART_KEPT = "restart-kept"   # 部署と窓口の属性: 起動し直さずに残した今の値（rolelaunch.launch_key の字）。同じ値では起動し直しを試し直さない
MOVE_TO = "move-to"   # 部署と窓口の属性: 持ち主か窓口が --move で名指したが、ターンの途中で移せなかったアカウント。区切りで --if-changed が移す（今のアカウントなら、そのまま起動し直す）。待ち受けが always の部署の作業場を進めて役の定義などが替わったときも、今のアカウントを書く（wake_handoff.follow_main）
EARLY = "使用上限に当たる前の区切りで移す"   # ログの moved の行の why（--if-changed と待ち受けが、早めに移した・移さなかった）
MOVE_KEPT = "move-kept"   # 部署と窓口の属性: 区切りで早めに移そうとして起動できなかったアカウント（, でつなぐ。accounts.kept）。早めに移す先に選ばない（起動し直すと外れる）
MOVE_SKIPPED = "move-skipped"   # 部署と窓口の属性: 早めに移さなかった訳の種類（<アカウント>/<種類>）。同じ訳ではログに重ねて書かない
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
# 部署と窓口の属性: 待ち受けが窓に /clear を打つ直前に書く、その時の会話の id（own_clear が見分けに使う。空にしたら外す）
CLEAR_TYPED = "clear-typed"


def own_clear(box, attrs, session=None):
    """窓の入力フィールドの字 box（chat.typed）が、待ち受けが打って送られずに残った /clear か: 字が /clear だけ（後ろに Claude Code の
    引数の候補の [..] が付いてもよい。候補は薄字〔SGR 2〕でなく描かれ、typed が除けない）で、属性 CLEAR_TYPED がその会話の id
    （session。省けば属性の会話 company.session）。ほかの字は人の打ちかけと見る（消さない・送らない）。2026-10-20 に my_notes の
    調べもので、待ち受けが打った /clear が、会話がまた動き出したターンの間に送られずに残り、待ち受けも --move も --nudge もその字を
    人の打ちかけと見て、順番待ちの 5 件が 3 時間渡らなかった。"""
    head, _, rest = (box or "").partition(" ")
    sid = session or attrs.get("session")
    return (head == chat.CLEAR and (not rest or re.fullmatch(r"\[[^\[\]]*\]", rest))
            and bool(sid) and attrs.get(CLEAR_TYPED) == sid)


def address(company, name):
    return f"{company}/{name}"


OPENED = "opened"   # 場所の属性 company.opened: dispatch が --pr・--issue・一覧の回で開いた、役の無い会話の作業場（値は pr か issue）


def place_address(place):
    """役の無い作業場（OPENED の場所）が受ける宛先。名前が無いので、場所の鍵で宛てる（--say。ログは会社ごとなので会社の名前は付けない）。"""
    return "@" + key(place)


def addresses(company, attrs, former=()):
    """その場所が受ける宛先の並び（今の名前が先、前の名前が後）。名前が無ければ空（待ち受けを張らない）。"""
    names = [attrs.get("name")] + list(former) if attrs.get("name") else []
    return list(dict.fromkeys(address(company, n) for n in names if n))


def key(place):
    """場所（worktree の .git の場所）の鍵。印と読んだ所のファイル名。"""
    return hashlib.sha1(os.path.normcase(os.path.realpath(place)).encode("utf-8")).hexdigest()[:16]


def wake_dir(inbox):
    return os.path.join(inbox, WAKE_DIR)
