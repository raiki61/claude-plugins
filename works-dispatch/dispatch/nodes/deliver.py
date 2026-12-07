#!/usr/bin/env python3
"""deliver ノード: 依頼と結果報告（会社の形の設計 4.5・4.10 の 3・9.2）の中身。宛先と依頼元の窓を決め、要約の項目を確かめ、受信箱に
記録を残し、会話に渡す 1 行を作る（窓には打たず、ログの知らせとして待ち受けが渡す）。流れ（どの順に呼ぶか）は orders.py が持つ。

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
  stall_line の知らせを 1 度置く。orders.stalled）。裏の処理（裏の Bash・サブエージェント）が
  動いている間と、その終わりの知らせが会話に渡る前は差し戻さない（どう見るかは claudex.resumers。知らせで会話が再開しなければ、待ち受けが少し待って同じ差し戻しを送る。wake_hook.Late）。結果報告した後の差し戻し（メインブランチに入れていない・終わりの印が無い）は
  endings.stop_after が持つ。
"""

import contextlib
import hashlib
import json
import os
import pathlib
import re
import shlex
import time
import tomllib
import uuid

import filex
import gitx
from ports import chat, term

from taskcore.ledger import INBOX, LOG, closed_ids, common_of_inbox, inbox_of, open_asks  # noqa: F401  芯へ移した名前を、呼ぶ側のため読み直して出す
from taskcore.questions import OWNER_KEYS, SEVERITIES, SEVERITY_DEFAULT  # noqa: F401
DEFAULT_ITEMS = ("結論", "決め手", "未解決の質問", "ブランチ")
BRANCH_ITEM = "ブランチ"                 # 書かなければ部署のブランチを機械が足す項目
OPEN = "未解決の質問"                      # 頭書きの open から作る項目（本文に見出しで書かない）
# 頭書きの review から作る項目（本文に見出しで書かない）。既定の項目に入れず、会社の形の役の deliver に書いた役だけに求める（コードを
# 直さない調べものの役には要らない）。main に入れる前に、会話の文脈を持たない見直し役に変更を見せたかを、結果報告で機械が確かめる
# （Anthropic の evaluator の、作り手と別の見直し役が判定の語を 1 行目に返す形。https://github.com/anthropics/cwc-long-running-agents/blob/main/claude-code-config/.claude/agents/evaluator.md ）
REVIEW = "見直し"
# 見直し役（頭書きの review の by）と判定（verdict）のキー → 見せる字（docs/standards/machine-readable-values.md の決まり 3）
REVIEWERS = {"inspector": "convergence-loops の inspector", "cold-reader": "初見の読み手（cold-reader）", "none": "見直し無し"}
NO_REVIEW = "none"
VERDICTS = {"pass": "通った", "needs_work": "直す所あり"}
PASS = "pass"
REVIEW_FIELDS = ("by", "verdict", "why")
# 項目の前の名前 → 今の名前（IT の定着語に替える前の名前。前の版の役の本文や会社の形の deliver に従って書いた要約も通す）
ITEM_ALIASES = {"枝": BRANCH_ITEM, "残った疑問": OPEN}
# 頼まれたときだけ立てる受け持ちの lifetime（role.UNTIL_IDLE・role.PER_ASK。このノードは role を読まないので値を写す）
ASKED = ("until-idle", "per-ask")
CONCLUSION_ITEM, CONCLUSION_LINES = "結論", 3
URL_ITEMS = ("決め手",)            # 原典の URL を含むこと
URL = re.compile(r"https?://\S+")
SHORT_TEXT = 400                  # これより長いか改行を含むタスクの文は、本文を窓に打たず受信箱のファイルを指す
STOP_LIMIT = 3                    # 同じ会話・同じタスクで Stop フックが差し戻す上限


class DeliverError(Exception):
    """宛先・依頼元・受信箱が決まらない。訳を 1 つの文で持つ。"""


# ---- 宛先 ----

def parse_target(target):
    """宛先の字から (会社の名前か None, 役か部署の名前)。「会社/役」の会社は最後の / の前。"""
    company, sep, rest = target.strip().rpartition("/")
    if not rest:
        raise DeliverError(f"宛先「{target}」に役か部署の名前が無い（「会社/役」か部署の名前で渡す）")
    return (company or None) if sep else None, rest


def _company_pool(companies, company_name):
    """会社の名前（会社の形の name か、代表の clone のフォルダの名前）で当たる会社の並び。"""
    return [c for c in companies if c["name"] == company_name or os.path.basename(os.path.normpath(c["root"])) == company_name]


def slashed(companies, target, skip=lambda company, dept, name: False):
    """「/」を含む宛先を、名前に「/」を含む部署の名前として解いた (会社の名前か None, 部署の名前)。当たる部署が無ければ None
    （parse_target の「会社/役」で読む）。引く順は、宛先の全部を部署の名前として、次に左の「/」から順に、前を会社・後ろを部署の名前として。
    部署の名前は --task で人が付けるので「/」が入る（2026-11-23 に「ルートの scripts/ のリファクタリング（受け持ちの無いファイル）」を
    --retire が会社「ルートの scripts」と読んで断り、畳めなかった。タスク 6b548f）。skip(会社, 部署, 名前) が真の部署は当てない
    （find_target の ask の _stray と同じ除き方）。"""
    text = target.strip()
    tries = [(None, text)] + [(text[:i], text[i + 1:]) for i, ch in enumerate(text) if ch == "/"]
    for company_name, name in tries if "/" in text else ():
        pool = companies if company_name is None else _company_pool(companies, company_name)
        if name and any((d["attrs"].get("name") == name or name in gitx.former_names(d["attrs"])) and not skip(c, d, name)
                        for c in pool for d in c["departments"]):
            return company_name, name
    return None


def one_company(pool, name):
    """同じ名前で当たった会社の並び pool から 1 つ。同じリポジトリの別の clone（作業用に clone しただけで部署を立てていない物）も、
    origin の会社の形を読むので同じ名前になる。部署（役の属性の在る worktree）を持つ clone を会社と見て、それでも 2 つ以上なら止める
    （先頭に頼むと、herdr の開いた順で宛先が替わる）。pool は空でない。"""
    if len(pool) > 1:
        # 2026-10-17、claude-plugins-work1 が数えられて --ask claude-plugins が止まった
        pool = [c for c in pool if any(d["attrs"].get("role") for d in c["departments"])] or pool
    if len(pool) > 1:
        raise DeliverError(f"会社の名前「{name}」が 2 つ以上ある（{'、'.join(c['root'] for c in pool)}）。"
                           f"部署の名前で宛てるか、要らない方の clone を {term.NAME} から閉じる")
    return pool[0]


def _stray(company, dept, name):
    """name（今の名前か前の名前で当たった名前）が per-ask の受け持ちの素の名前で、dept が always でない部署か（per-ask の部署は
    「<受け持ち>：<タスク番号の終わり 6 字>」で立つので、素の名前で当たる物は前の版の周期の起動の誤り〔タスク番号 36ea2a〕か手で立てた物。
    --reorg で名前を替えても前の名前に残る）。タスク（find_target の ask）はそこへ積まず、タスクごとの部署を立てる。"""
    return dept["attrs"].get("lifecycle") != gitx.PERSISTENT and any(
        s.get("name") == name and s.get("lifetime") == "per-ask" for s in company.get("skills", []))


def stray_duty(company, dept):
    """dept が per-ask の受け持ちの素の名前（今の名前か前の名前）で立った always でない部署（_stray）なら、その受け持ちの名前。
    ほかは None。--retire は、この部署の順番待ちのタスクを、受け持ちへ頼み直してタスクごとの部署に分ける（タスク番号 36ea2a）。"""
    names = [dept["attrs"].get("name"), *gitx.former_names(dept["attrs"])]
    return next((n for n in names if n and _stray(company, dept, n)), None)


def find_target(companies, here_root, target, task=None, current=lambda company, name: name, ask=False):
    """宛先を決める。companies は tree.build の結果、here_root は頼む側の会社のルート。current は (会社, 役の名前) → 今の役の名前
    （会社の形の former_names で、前の役の名前で宛てても、前の名前を属性に持つ部署でも、今の役に当たる）。
    返すのは {company, department（在れば tree の部署の 1 行）, role（役で宛てたとき）}。
    部署の名前（今の名前、無ければ前の名前）が先に当たる（会社を書けばその会社の中だけ）。会社を書かずに会社の名前（会社の形の在る会社だけ）
    だけで宛てれば、その会社の本社の名付いた会話（窓口）に届け、名付いていなければ、本社の窓口を --handover で継いだ部署（desk_heir）、
    会社の形の desk に書いた窓口（ほかの会社の窓口か、同じ会社の部署）に
    届け（返しに via を添える）、それも無ければ止める。頼む側の会社の役の名前より先に当たる。役で宛てて task（--task の部署の名前）を
    渡せば、その名前の部署に届け、無ければ department は None（新しく立てる。同じ役の always の部署が名前違いで居ても
    使わない）。task が無く、役で宛てて always の部署が無ければ department は None（新しく立てる）。
    ask（--ask・--take の頼み直し）なら、per-ask の受け持ちの素の名前を今の名前か前の名前に持つ always でない部署（_stray）は名前で当てず、
    受け持ちへのタスクとして解く（その部署を畳む --retire・--move は名前で当てる）。
    名前に「/」を含む部署（例「ルートの scripts/ のリファクタリング」）は、「/」を会社の区切りと読む前に、部署の名前として引く（slashed）。"""
    company_name, name = slashed(companies, target, lambda c, d, n: ask and _stray(c, d, n)) or parse_target(target)
    if company_name is None:
        pool = companies
    else:
        pool = _company_pool(companies, company_name)
        if not pool:
            known = "、".join(c["name"] for c in companies) or "なし"
            # 宛先は端末に開いている会社の部署と窓口から引く。会社の作業場は、その会社で最初の部署を --task で立てると開く
            # （2026-10-19 に works-factory の会社で、最初のタスクを --ask で出して止まり、訳が分からなかった）
            raise DeliverError(f"会社「{company_name}」が {term.NAME} に開いていない（開いている会社: {known}）。宛先は {term.NAME} に開いている"
                               "会社の部署と窓口から引く。その会社にまだ部署が無く、最初の部署を立てるなら --task <名前> --branch <ブランチ> "
                               f"--brief <タスクのファイル> --repo <代表の clone> を打つ（会社の作業場も開く）か、{term.NAME} にその代表の clone の"
                               "作業場を開いてから打ち直す")
    named = [(c, d) for c in pool for d in c["departments"] if d["attrs"].get("name") == name and not (ask and _stray(c, d, name))]
    if not named:
        # 名前を替えた部署（--reorg・--desk）は、前の名前でも引く（今の名前が先）
        named = [(c, d) for c in pool for d in c["departments"] if name in gitx.former_names(d["attrs"]) and not (ask and _stray(c, d, name))]
    if len(named) > 1:
        where = "、".join(f"{c['name']}/{d['branch'] or '（ブランチ無し）'} {d['path']}" for c, d in named)
        if len({c["root"] for c, _ in named}) > 1:
            hint = "会社を添えて「会社/名前」で宛てる"
        else:   # 同じ会社の中の重なりは、宛て方では分けられない
            hint = ("同じ会社の中で重なっているので、宛て方では分けられない。--tree で場所を見て、要らない方の部署を片づけるか、"
                    "名前を替える（--reorg）")
        raise DeliverError(f"部署の名前「{name}」が 2 つ以上ある（{where}）。{hint}")
    if named:
        return {"company": named[0][0], "department": named[0][1], "role": named[0][1]["attrs"].get("role")}
    whole = [c for c in companies if company_name is None and c.get("info_source")
             and name in (c["name"], os.path.basename(os.path.normpath(c["root"])))]
    if whole:
        whole = [one_company(whole, name)]
        # 会社の名前だけで宛てたら、その会社の窓口（本社の、--desk で名付けた会話）に届ける（tree.contacts の窓口と同じ物）。部署で
        # ない会話がほかの会社に頼むとき、宛先の役の名前を会社ごとに知らなくてよいように
        head = next((d for d in whole[0]["departments"] if d.get("head_office") and d["attrs"].get("name")), None) \
            or desk_heir(whole[0])
        if head is None and whole[0].get("desk_of"):
            # 本社に窓口が無く、会社の形の desk にほかの会社の窓口が書いてあれば、そこへ届ける（--tree の窓口と同じ物。claude-plugins の
            # 窓口は my_notes の段取り）。書いた先は部署の名前で当たったときだけ使う（役の道に落として、ほかの会社に部署を立てない）
            far, far_name = parse_target(whole[0]["desk_of"])
            hits = [(c, d) for c in companies if c["name"] == far for d in c["departments"]
                    if d["attrs"].get("name") == far_name or far_name in gitx.former_names(d["attrs"])]
            if len({d["path"] for _, d in hits}) != 1:
                raise DeliverError(f"会社「{name}」の窓口は会社の形の desk で {whole[0]['desk_of']} と書いてあるが、その窓口が"
                                   + (f"見つからない（その会社が {term.NAME} に開いていないか、その名前の窓口が無い）" if not hits else "2 つ以上ある"))
            c, d = hits[0]
            return {"company": c, "department": d, "role": d["attrs"].get("role"), "via": f"{name} の窓口（会社の形の desk）"}
        if head is None:
            raise DeliverError(f"会社「{name}」の窓口が名付けられていない（その会社の本社で持ち主と話す会話が --desk を打つと名付く。"
                               "ほかの会社の窓口が兼ねるなら、会社の形の頭に desk = \"<会社>/<名前>\" と書く）。"
                               "--tree の「受ける仕事」の宛て方で、仕事ごとの部署に宛てる")
        return {"company": whole[0], "department": head, "role": head["attrs"].get("role")}
    if company_name is None:
        home = [c for c in companies if os.path.realpath(c["root"]) == os.path.realpath(here_root)] if here_root else []
        if not home:
            raise DeliverError(f"「{name}」という部署が無く、頼む側の会社も {term.NAME} に開いていないので役で宛てられない"
                               "（「会社/役」で渡す）")
        company = home[0]
    else:
        company = one_company(pool, company_name)
    duty = next((s for s in company.get("skills", []) if s.get("name") == name and s.get("lifetime") in ASKED), None)
    if task:
        # 役で宛てて部署の名前（--task）も渡したときは、その名前の部署に届け、無ければ新しく立てる。同じ役の always の部署が名前違いで
        # 1 つ居ても、そこへは届けない（受け持ちごとに担当が居る形で、ほかの受け持ちの担当に届いてしまうため）。受け持ちで宛てた
        # （「会社/受け持ち」と --task「<受け持ち>：…」）なら、立てる部署の役は受け持ちの役
        mine = [d for d in company["departments"] if d["attrs"].get("name") == task] or \
            [d for d in company["departments"] if task in gitx.former_names(d["attrs"])]
        if len(mine) > 1:
            raise DeliverError(f"{company['name']} に部署の名前「{task}」が 2 つ以上ある"
                               f"（{'、'.join(d['branch'] or d['path'] for d in mine)}）")
        fresh = (duty or {}).get("role") or name
        return {"company": company, "department": mine[0] if mine else None,
                "role": current(company, (mine[0]["attrs"].get("role") or name) if mine else fresh)}
    if duty and duty.get("role"):
        # 頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask。tree.read_info が受け持ちの役の lifetime まで解いた物）で、
        # その名前の部署が今は無い: その名前の畳む部署を立てる（orders.ask が部署の名前とブランチを決める）。until-idle の受け持ちで立つ
        # 部署は名前で 1 つに決まるので、立っている間の次のタスクはその部署の順番待ちに積む。per-ask の受け持ちは、タスクごとに別の部署
        # （「<受け持ち>：<タスク番号の終わり 6 字>」）を立てるので、積まずに並ぶ
        return {"company": company, "department": None, "role": current(company, duty["role"]), "asked": duty["name"],
                "per_ask": duty["lifetime"] == "per-ask"}
    name = current(company, name)
    persistent = [d for d in company["departments"]
                if d["attrs"].get("role") and current(company, d["attrs"]["role"]) == name
                and d["attrs"].get("lifecycle") == gitx.PERSISTENT]
    if len(persistent) > 1:
        raise DeliverError(f"{company['name']} に役「{name}」の always の部署が 2 つ以上ある"
                           f"（{'、'.join(d['attrs'].get('name') or d['branch'] for d in persistent)}）。部署の名前で宛てる")
    return {"company": company, "department": persistent[0] if persistent else None, "role": name}


def desk_heir(company):
    """本社の窓口を --handover で継いだ部署（属性 company.inherited の desk）。本社に名付いた窓口が無いときの、会社の窓口。1 つに
    決まらなければ None。"""
    hits = [d for d in company["departments"] if not d.get("head_office") and gitx.inherited_desk(d["attrs"])]
    return hits[0] if len(hits) == 1 else None


def window(dept):
    """部署の窓（会話の居るペイン）。無ければ None。"""
    return next((p["pane_id"] for p in dept["panes"] if p.get("agent")), None)


# ---- 依頼元 ----

def boss_session(attrs, sessions):
    """依頼元の会話の (id, 一覧の 1 件か None)。sessions は アカウントの名 → 会話の並び。名前で引くのは、その名前の終わっていない
    会話が 1 つに決まるときだけ。一時停止したまま --resume で開き直した会話は、同じ id で古い処理と今の処理が並ぶので、今の処理
    （startedAt の新しい方）を 1 件とする。"""
    sid = attrs.get("boss-session")
    pool = sessions.get(attrs.get("boss-account"), []) if attrs.get("boss-account") else \
        [s for items in sessions.values() for s in items]
    if sid:
        return sid, _latest(s for s in pool if s.get("sessionId") == sid)
    if not attrs.get("boss"):
        return None, None
    alive = {}
    for s in pool:
        if s.get("name") == attrs["boss"] and s.get("state") not in ("done", "failed", "stopped"):
            alive.setdefault(s.get("sessionId"), []).append(s)
    return (next(iter(alive)), _latest(next(iter(alive.values())))) if len(alive) == 1 else (None, None)


def _latest(items):
    return max(items, key=lambda s: s.get("startedAt") or 0, default=None)


def _same_place(pane, cwd):
    return bool(cwd and pane.get("cwd")) and os.path.realpath(pane["cwd"]) == os.path.realpath(cwd)


def boss_window(attrs, sid, entry, panes, companies):
    """依頼元の窓のペイン。(ペイン, 結び方) か (None, 訳)。"""
    cwd = entry.get("cwd") if entry else None
    if sid:
        for c in companies:
            for d in c["departments"]:
                if d["attrs"].get("session") == sid and window(d):
                    return window(d), "部署の窓"
        hits = [p for p in panes if p.get("agent_session") == sid and p.get("agent")]
        good = [p for p in hits if _same_place(p, cwd)] if cwd else hits
        if len(good) == 1:
            return good[0]["pane_id"], "会話の印"
    hint = attrs.get("boss-pane")
    if hint:
        p = next((p for p in panes if p["pane_id"] == hint), None)
        if p and p.get("agent") and (not cwd or _same_place(p, cwd)):
            return hint, "頼んだときのペイン"
    if not sid and not hint:
        return None, "依頼元（company.boss-session か、company.boss とそのアカウントで 1 つに決まる会話）が分からない"
    return None, f"依頼元の会話の居るペインが {term.NAME} に見つからない（窓を閉じたか、会話が終わった）"


# ---- 受信箱と記録 ----

def digest(text):
    """タスクの本文の指紋（前後の空白を除いた字の sha256）。同じ中身のタスクを 2 度積まない見分けに使う。"""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def new_id(now, rand=None):
    """タスク番号。時刻（UTC）と短い乱数。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    return f"{stamp}-{rand or uuid.uuid4().hex[:6]}"


def put(inbox, name, text):
    """受信箱に本文を 1 件置き、そのパスを返す。"""
    os.makedirs(inbox, exist_ok=True)
    path = os.path.join(inbox, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    return path


def log(inbox, record):
    """受信箱のログ（log.jsonl）に 1 行足す（ロックを持って足す。filex.append_line）。"""
    filex.append_line(os.path.join(inbox, LOG), json.dumps(record, ensure_ascii=False, sort_keys=True))


def records(inbox):
    """受信箱のログの行の並び。書きかけの最後の行（改行の前）は読まない（待ち受けが読む間に書かれることがある）。読めない行は飛ばし、
    標準エラーに知らせる（filex.read_jsonl。黙って飛ばすと、その行のタスクや結果報告が無かったのと同じに見える）。"""
    path = os.path.join(inbox, LOG)
    got = filex.read_jsonl(path)
    if got.bad:
        filex.warn("注記: " + filex.bad_text(path, got.bad) + "（その行を飛ばして読んだ）")
    return got.rows


# 保留にしたタスク（--wait <訳> --park）: JSON の並び。1 件は {id, why, at, boss, boss-session, boss-account, boss-pane, boss-inbox}
PARKED = "parked"


def parked_of(attrs, strict=False):
    """部署の属性 company.parked の並び（保留にしたタスク）。読めない（JSON でない・id の在る物の並びでない）とき、strict なら
    gitx.AttrError（書き足す道が、空として上書きして保留のタスクを消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.get(PARKED) or "[]"
    try:
        got = json.loads(raw)
        ok = isinstance(got, list) and all(isinstance(x, dict) and isinstance(x.get("id"), str) and x["id"] for x in got)
    except ValueError:
        ok = False
    if ok:
        return got
    why = f"部署 {attrs.get('name') or '?'} の属性 company.{PARKED} が保留のタスクの JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitx.AttrError(why + f"。git config --worktree company.{PARKED} で直してから打ち直す")
    filex.warn(f"注記: {why}。保留のタスクは無いものとして読んだ")
    return []


# 依頼元の属性（--ask が部署に書き、保留の件にも写す 5 つ）
BOSS_KEYS = ("boss", "boss-session", "boss-account", "boss-pane", "boss-inbox")
WAITING, WAITING_WHY = "waiting", "waiting-why"   # 人の回答待ちの印（--wait）。値はタスク番号と訳


def park_marks(attrs, why, at):
    """部署の今のタスク（属性 company.ask）を回答待ちのまま保留にする属性の書き換え（--wait <訳> --park と、回答待ちのタスクを持つ部署に
    順番待ちが来たときの待ち受け〔wake_hook〕が使う）。(書く属性, 保留の件)。受けたタスクと依頼元を company.parked に移し、今のタスクを空ける
    （次のタスクを受けられる）。結果報告済みの印は書かない（タスクはログで回答待ちのまま閉じない）。保留の並びを読めなければ gitx.AttrError。"""
    entry = {"id": attrs["ask"], "why": why, "at": at, **{k: attrs.get(k) for k in BOSS_KEYS}}
    kept = [p for p in parked_of(attrs, strict=True) if p["id"] != entry["id"]]
    return ({PARKED: json.dumps(kept + [entry], ensure_ascii=False), "ask": None, "ask-digest": None, WAITING: None,
             WAITING_WHY: None, **{k: None for k in BOSS_KEYS}}, entry)


def park_record(attrs, cwd, why, at, auto=None):
    """保留にしたことをログに残す kind waiting の行（parked が true）。auto は、待ち受けが自分で保留にしたときの訳。"""
    return {"id": attrs["ask"], "kind": "waiting", "at": at, "why": why, "parked": True,
            "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd}, **({"auto": auto} if auto else {})}


# ---- 頭書き（機械が読むフィールド）----
# タスクと結果報告の、機械が読むフィールド（題・未解決の質問と担当者）は、本文の頭の TOML の頭書き（Hugo の front matter と同じく、1 行目と閉じの行が
# +++）に書く。本文の文から日本語の語で拾わない（言い方や言語で崩れ、崩れても知らせなかった。タスク番号 b0df65）。知らないフィールド・形の違う値は、
# 送る前に止めて訳を返す。

FRONT = "+++"
ASK_ID_RE = re.compile(r"\b\d{8}-\d{6}-[0-9a-f]{6}\b")
ASK_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
OF_RE = re.compile(r"(?:\d{8}-\d{6}-)?[0-9a-f]{6}(?:#\d+)?")   # 結果報告の [[open]] の of（元の問いの「結果報告かタスクの番号[#番号]」）
ASK_FIELDS = ("title", "type", "open")     # タスクの頭書きのフィールド
# タスクの種類（頭書きの type）→ 見せる字。省けば task。受ける会社のゲート（役の ask_check）に JSON の type で渡し、問いだけを受ける役
# （my_notes の社長室の役「相談」など）は文の語でなくこの値で見分ける（言語で崩れない。Zendesk の ticket の type の question・task と同じ値の名前。
# タスク番号 5e6029）
ASK_TYPES = {"task": "仕事を頼む", "question": "答えか判断を求める問い"}
ASK_TYPE = "task"
DELIVER_FIELDS = ("open", "review")   # 結果報告の頭書きのフィールド
QUESTION_FIELDS = ("question", "holder", "of", "severity")   # of・severity は結果報告だけ（of は上へ写して返す問いの元の問いの番号、severity は持ち主の問いの重大度）


def front(text):
    """本文から (頭書きの dict, 頭書きを除いた本文, 訳の並び)。1 行目が +++ でなければ頭書きは無い（{}）。閉じの +++ が無いか、TOML として
    読めなければ訳に書く。"""
    text = (text or "").lstrip("\ufeff")   # Windows のメモ帳などが頭に付ける BOM（str.strip は消さない）
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != FRONT:
        return {}, text, []
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == FRONT), None)
    if end is None:
        return {}, text, [f"頭書きの閉じの {FRONT} の行が無い（1 行目の {FRONT} から、次の {FRONT} の行までが頭書き）"]
    try:
        data = tomllib.loads("".join(lines[1:end]))
    except tomllib.TOMLDecodeError as e:
        return {}, text, [f"頭書きが TOML として読めない（{e}）"]
    return data, "".join(lines[end + 1:]).lstrip("\n"), []


def front_problems(data, fields):
    """頭書き（front の dict）の形の違反の並び。fields はその文書で使えるフィールド（ASK_FIELDS か DELIVER_FIELDS）。"""
    out = [f"頭書きに知らないフィールド「{k}」がある（使えるフィールド: {'・'.join(fields)}）" for k in data if k not in fields]
    if "title" in data and not (isinstance(data["title"], str) and data["title"].strip() and "\n" not in data["title"].strip()):
        out.append("頭書きの title は 1 行の空でない文字列にする")
    if "type" in data and "type" in fields and not (isinstance(data["type"], str) and data["type"] in ASK_TYPES):   # 並びや表は dict を引けない
        out.append(f"頭書きの type は {'・'.join(ASK_TYPES)} のどれかにする（省けば {ASK_TYPE}）")
    if "open" in data:
        qs = data["open"]
        if not isinstance(qs, list) or not all(isinstance(q, dict) for q in qs):
            out.append("頭書きの open は表の並び（[[open]] を 1 件ずつ。疑問が無ければ open = []）にする")
        else:
            for n, q in enumerate(qs, 1):
                usable = QUESTION_FIELDS if "review" in fields else tuple(k for k in QUESTION_FIELDS if k not in ("of", "severity"))   # of・severity は結果報告だけ
                out += [f"頭書きの open の {n} 件目に知らないフィールド「{k}」がある（使えるフィールド: {'・'.join(usable)}）" for k in q if k not in usable]
                if not (isinstance(q.get("question"), str) and q["question"].strip()):
                    out.append(f"頭書きの open の {n} 件目の question が無いか空")
                if "holder" in q and not isinstance(q["holder"], str):
                    out.append(f"頭書きの open の {n} 件目の holder は文字列にする")
                if "severity" in q and "severity" in usable and not (isinstance(q["severity"], str) and q["severity"] in SEVERITIES):
                    out.append(f"頭書きの open の {n} 件目の severity は {'・'.join(SEVERITIES)} のどれかにする（省けば {SEVERITY_DEFAULT}）")
                if "of" in q and "of" in usable and not (isinstance(q["of"], str) and OF_RE.fullmatch(q["of"].strip())):
                    out.append(f"頭書きの open の {n} 件目の of は、元の問いの「結果報告かタスクの番号[#番号]」の文字列にする（例: "
                               f"\"20261205-221630-738b1a#1\"。番号は末尾の 6 文字でもよい）")
                elif "of" in q and "of" in usable and isinstance(q.get("holder"), str) and q["holder"].strip() not in OWNER_KEYS:
                    out.append(f"頭書きの open の {n} 件目に of があるが、holder が {'・'.join(OWNER_KEYS)} でない（of は持ち主への問いを"
                               "上へ返すときの印。ほかの担当者へ回すなら of を消し、元の問いは --settle で閉じる）")
    if "review" in data and "review" in fields:
        out += review_problems(data["review"])
    return out


def review_problems(review):
    """頭書きの review（main に入れる前の見直し。by・verdict・why）の形の違反の並び。by は REVIEWERS のキー、verdict は by が none でなければ
    VERDICTS のキー、why は by が none か verdict が pass でないときに要る（見直さなかった訳か、直す所ありと言われた所をどうしたか）。"""
    if not isinstance(review, dict):
        return ["頭書きの review は表（[review] の下に by・verdict・why）にする"]
    out = [f"頭書きの review に知らないフィールド「{k}」がある（使えるフィールド: {'・'.join(REVIEW_FIELDS)}）"
           for k in review if k not in REVIEW_FIELDS]
    by, verdict, why = review.get("by"), review.get("verdict"), review.get("why")
    if not (isinstance(by, str) and by in REVIEWERS):
        out.append(f"頭書きの review の by は {'・'.join(REVIEWERS)} のどれかにする（誰が見たか。見ていなければ {NO_REVIEW}）")
    elif by == NO_REVIEW and verdict is not None:
        out.append(f"頭書きの review の by が {NO_REVIEW} なら verdict を書かない（見ていないので判定は無い）")
    elif by != NO_REVIEW and not (isinstance(verdict, str) and verdict in VERDICTS):
        out.append(f"頭書きの review の verdict は {'・'.join(VERDICTS)} のどれかにする（見直し役が最後に返した判定）")
    if why is not None and not isinstance(why, str):
        out.append("頭書きの review の why は文字列にする")
    elif (by == NO_REVIEW or isinstance(verdict, str) and verdict in VERDICTS and verdict != PASS) and not (why or "").strip():
        out.append(f"頭書きの review の why が無いか空（by が {NO_REVIEW} なら見直さなかった訳、verdict が {PASS} でなければ"
                   "指摘をどうしたかを書く）")
    return out


def render_review(review):
    """頭書きの review（形は review_problems が先に確かめる）を、要約の本文の「見直し」の字にする。"""
    head = REVIEWERS[review["by"]] + (f": {VERDICTS[review['verdict']]}（{review['verdict']}）" if review["by"] != NO_REVIEW else "")
    why = " ".join(str(review.get("why") or "").split())
    return head + (f"。{why}" if why else "")


def ask_type_of(data):
    """タスクの頭書き（front の dict）の種類（ASK_TYPES のキー）。省いていれば ASK_TYPE。形は front_problems が先に確かめる。"""
    return data.get("type", ASK_TYPE)


def holder_problems(questions, relays=(), requester=None):
    """未解決の質問（頭書きの open の並び）の 1 件ごとの担当者の違反の並び（役の holders・ask_holders の検査。my_notes の
    tools/deliver_check.py から移した）。担当者に書けるのは、タスク番号（--ask で回したタスクか、--remind で立てたリマインダー。--todo が追う）・owner:choose・owner:confirm
    （持ち主に向ける物）・requester（依頼元が自分で持つ物）の 4 つで、relays（持ち主への中継の会話）は書けない。部署の名前は、閉じる
    出来事がログに無く --todo が追えないので書けない（--ask で回してタスク番号を書く。タスク番号 b6778d）。"""
    out = []
    for q in questions or []:
        head = _head(q)
        holder = (q.get("holder") or "").strip()
        if not holder:
            out.append(f"担当者（holder）が無い: {head}")
        elif not (ASK_ID.fullmatch(holder) or holder in OWNER_KEYS or holder == requester and holder not in relays):
            allowed = ["タスク番号", *OWNER_KEYS] + ([requester] if requester and requester not in relays else [])
            out.append(f"担当者「{holder}」は {'・'.join(allowed)} のどれでもない: {head}")
    return out


def unknown_asks(questions, known):
    """未解決の質問の担当者のうち、タスク番号の形なのに known（ログの、届いたタスクと閉じていないリマインダーの番号）に無い物の違反の並び
    （役の holders の検査で、holder_problems の後に見る）。ログに無いタスク・届かなかったタスク・閉じたリマインダーは --todo が追えない
    （--ask の出力を待たずに番号を書いた結果報告が送られた。my_notes のタスク 20261019-022419-b50f85）。"""
    out = []
    for q in questions or []:
        holder = (q.get("holder") or "").strip()
        if ASK_ID.fullmatch(holder) and holder not in known:
            out.append(f"担当者の番号 {holder} は、たどった受信箱のログのどれにも無いか、届かなかったタスクか、閉じたリマインダー"
                       f"（--ask か --remind の出力のタスク番号を写す）: {_head(q)}")
    return out


def _head(q):
    """未解決の質問の 1 件の、違反の訳に添える頭の字。"""
    return " ".join(str(q.get("question") or "").split())[:40]


OPEN_IN_BODY = "「未解決の質問」を本文の見出しで書いた。頭書きの [[open]] に 1 件ずつ書く（疑問が無ければ open = []）"
REVIEW_IN_BODY = ("「見直し」を本文の見出しで書いた。頭書きの [review] に by（誰が見たか）・verdict（判定）・why（訳）で書く")
_OPEN_EXAMPLE = ('[[open]]\n'
                 'question = "…を決める"\n'
                 'holder = "20261018-120448-b6778d"   # タスク番号（--ask で回したタスクか --remind のリマインダー）・owner:choose・owner:confirm・依頼元の名前のどれか\n'
                 '# of = "20261205-221630-738b1a#1"   # 結果報告だけ: 下のタスクの結果報告の持ち主の問いを上へ返すとき、元の問い（結果報告の番号#何番目の持ち主の問いか）を指す\n')
_SEVERITY_EXAMPLE = ('# severity = "P2"   # 結果報告だけ・持ち主の問い（owner:choose・owner:confirm）だけ: ' + "・".join(SEVERITIES)
                    + "（P0 は部署が止まっていて答えまで進めない物、P1 は今日中に答えが要る物、P2 はそれ以外）。省けば " + SEVERITY_DEFAULT + "\n")
ASK_FORMAT = ("- タスクの本文の書き方（1 行目と閉じの行が +++ の TOML の頭書きに機械が読むフィールド、その下に本文）:\n"
              "+++\ntitle = \"一覧に出す題（1 行）\"\n"
              + f"type = \"{ASK_TYPE}\"   # タスクの種類: " + "・".join(f"{k}（{v}）" for k, v in ASK_TYPES.items())
              + f"。省けば {ASK_TYPE}\n# 宛先の役が問いを受ける役なら、未解決の質問をここに:\n" + _OPEN_EXAMPLE
              + "+++\n## 困りごと\n…")
_REVIEW_EXAMPLE = ("# 役の必須の項目に「見直し」が在れば、main に入れる前に変更を見せた見直し役と判定を書く:\n[review]\n"
                   f"by = \"inspector\"   # {'・'.join(REVIEWERS)}（見せていなければ {NO_REVIEW}）\n"
                   f"verdict = \"{PASS}\"   # {'・'.join(VERDICTS)}（見直し役が最後に返した判定。by が {NO_REVIEW} なら書かない）\n"
                   f"# why = \"…\"   # by が {NO_REVIEW} なら見せなかった訳、verdict が {PASS} でなければ指摘をどうしたか\n")
DELIVER_FORMAT = ("- 要約の書き方（1 行目と閉じの行が +++ の TOML の頭書きに未解決の質問、その下に見出しで項目。見出しは決まった項目の外も"
                  "そのまま送る）:\n+++\n# 疑問が無ければ [[open]] の代わりに open = []（[review] より前に書く）\n" + _OPEN_EXAMPLE
                  + _SEVERITY_EXAMPLE
                  + _REVIEW_EXAMPLE + "+++\n## 結論\n…\n## 決め手\n… https://…")

# 送らなかったときの最後の行。直しと打ち直しを 1 つのコマンドにすると、初見の読み手のゲート（gates の coldread-gate）は送る要約の中身を
# 確かめられずに止める（sed・python で書き換えた後の中身を、走らせる前に読めない）。2026-10-20〜27 に止められた --deliver の
# 419 回のうち 150 回がこの形だった（my_notes のタスク 8cac6e）
REDO = ("- 要約を直したら、直しと --deliver の打ち直しは別の Bash のコマンドに分ける（同じコマンドの中で sed・python などで直すと、"
        "初見の読み手のゲートが送る中身を確かめられずに止める）")


def holder_text(holder):
    """担当者の値の見せる字（持ち主の値は「持ち主（価値で選ぶ）」などに替える）。"""
    return OWNER_KEYS.get(holder, holder)


def severity_of(q):
    """未解決の質問 1 件（頭書きの open の 1 件）の重大度。書かないか、P0〜P2 でない値なら P2。"""
    s = q.get("severity")
    return s if isinstance(s, str) and s in SEVERITIES else SEVERITY_DEFAULT


SEVERITY_NOTE = " [severity: {}]"   # 持ち主の問いの行の、担当者の前に書き添える札
SEVERITY_TAIL_RE = re.compile(r"\s*\[severity: (P[0-2])\]\s*$")   # 担当者の前の部分の末尾に在る札（board.owner_questions_of が読む）
OF_NOTE = "（元の問い: {}）"   # 上へ写して返した問いの行の、問いの字の後ろに書き添える元の問い（open_holders が読み戻す）
OF_TAIL_RE = re.compile(rf"（元の問い: ({OF_RE.pattern})）(?=(?:\s*\[severity: P[0-2]\])?\s*$)")   # 担当者の前の部分の末尾の、元の問いの札


def render_open(questions):
    """未解決の質問（頭書きの open）を、要約の本文の「未解決の質問」の字にする（受信箱の要約・依頼元の窓・結果報告の検査に渡す）。無ければ「なし」。
    持ち主の問い（担当者が owner:choose・owner:confirm）の行には、担当者の前に重大度の札（「[severity: P0]」）を書き添える。担当者は行の末尾のまま
    （board.holder_at・HOLDER_RE が末尾の担当者を読む）。"""
    lines = []
    for q in questions or []:
        text = " ".join(str(q.get("question") or "").split())
        holder = (q.get("holder") or "").strip()
        of = (q.get("of") or "").strip() if isinstance(q.get("of"), str) else ""
        level = SEVERITY_NOTE.format(severity_of(q)) if holder in OWNER_KEYS else ""
        lines.append(f"- {text}" + (OF_NOTE.format(of) if of else "") + level + (f" 担当者: {holder_text(holder)}" if holder else ""))
    return "\n".join(lines) or "なし"


def holders_of(questions):
    """未解決の質問（頭書きの open）の担当者の並び [{"holder": 見せる字, "ask": タスク番号か None}]（結果報告のログの行の holders。担当者の
    タスク番号を、ログの射影がタスクの続きに結ぶ。docs/ledger.md）。担当者の無い件は数えない。of（上へ写して返した元の問い。--deliver が
    束の id に引いた物）が在れば "of" に入れる（taskcore/questions.groups が元と写しを 1 つの問いに束ねる）。持ち主の問い（担当者が owner:choose・
    owner:confirm）には "severity"（P0〜P2。書かなければ P2）を付ける。"""
    out = []
    for q in questions or []:
        h = (q.get("holder") or "").strip()
        if h:
            of = q.get("of").strip() if isinstance(q.get("of"), str) and q.get("of").strip() else None
            out.append({"holder": holder_text(h), "ask": h if ASK_ID.fullmatch(h) else None, **({"of": of} if of else {}),
                        **({"severity": severity_of(q)} if h in OWNER_KEYS else {})})   # severity は持ち主の問いにだけ付ける
    return out


def ask_title_of(text, width=60):
    """--ask の本文の題（width 文字を超えれば切る）。頭書きの title、無ければ 1 行だけの本文そのもの（見出しの行は題にしない）。どちらも
    無ければ None（タスクを止める）。"""
    data, body, _ = front(text)
    if isinstance(data.get("title"), str) and data["title"].strip():
        return _cut(data["title"].strip(), width)
    lines = [x.strip() for x in (body or "").strip().splitlines()]
    return _cut(lines[0], width) if len(lines) == 1 and lines[0] and not HEADING.match(lines[0]) else None


def wrap(note, text):
    """回す側の添え書き（note）を、タスクの本文の前に置く。頭書きは本文の頭に残す（頭書きの後ろ、本文の前に置く）。"""
    lines = (text or "").lstrip("\ufeff").splitlines(keepends=True)
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == FRONT), None) if lines and lines[0].strip() == FRONT else None
    head, body = ("".join(lines[:end + 1]), "".join(lines[end + 1:]).lstrip("\n")) if end is not None else ("", text)
    return f"{head}{note.strip()}\n\n---\n\n{body}"


# ---- 頭書きの無い古いタスクと結果報告を読む（ログに今ある物のため。新しく受けたタスクと結果報告には使わない）----

# タスクの本文の頭によく置く決まり文句（題にしない）
BOILERPLATE = ("前提が違う", "段取りからの添え書き", "---")
# 誰からの何かだけを言う頭の文（「社長室からの頼みです（穴の直し）」「知らせです（返事は要りません）」「段取りから社長室へ」など。題にしない）
COVER_RE = re.compile(r"^(?:\S{0,12}?(?:タスク|頼み|差し戻し|返し|問い|知らせ)です(?:[（(].*[)）])?|[^\x00-\x7f\s]{1,8}から[^\x00-\x7f\s]{1,8}へ)$")
# タスクの書き方の項目名を行の頭に置いた形（「困っていること: …」「タスク: …」。項目名は外して題にする）
LABEL_RE = re.compile(r"^(?:困りごと|困っていること|タスク|頼み|目的|制約)(?:[（(][^）)]*[)）])?\s*[:：]\s*")
# 題の頭の箇条の印（ITEM_RE と同じ印。ただし - * + は後ろに空白があるときだけ、番号は後ろに数字が続かないときだけ。「--todo の…」の - や
# 「0.66.2 の…」の 0. を印に取らない）
TITLE_ITEM_RE = re.compile(r"^(?:[-*+]\s+|(?:[・•]|\d+[.)．）](?!\d)|[(（]\d+[)）]|[①-⑳])\s*)")
# 持ち主の言葉の「」の閉じのすぐ後ろに来てよい字（無いか、次の言葉の「・括弧の補足・読点・句点。「「困りごと」が題になる」のように
# ほかの字が続けば「」は言葉の一部なので外さない）
QUOTE_END = ("", "「", "（", "(", "、", "。", ",")
# 持ち主の言葉のセクション（「## 持ち主の言葉」）か、見出しにしない書き方の行（「持ち主の言葉（そのまま）:」。同じ行に言葉が続くこともある）
OWNER_WORDS_HEAD = re.compile(r"^(?:#+\s*持ち主の言葉.*|持ち主の言葉(?:[（(][^）)]*[)）])?\s*[:：]\s*(.*))$")


def sentences(line):
    """行を文に分ける（括弧〔（）「」『』〕の外の「。」で切り、「。」は外す。空の文は捨てる）。"""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        if ch in "（「『(":
            depth += 1
        elif ch in "）」』)" and depth:
            depth -= 1
        elif ch == "。" and not depth:
            out.append(line[start:i])
            start = i + 1
    out.append(line[start:])
    return [x.strip() for x in out if x.strip()]


def _lines(path):
    try:
        return [x.strip() for x in pathlib.Path(path).read_text(encoding="utf-8").splitlines()]
    except (OSError, UnicodeDecodeError, TypeError):
        return None


def ask_title(path, width=60):
    """タスクの本文のファイルの題。頭書きが在れば、その title。無ければ、回した側の添え書き（「…が回した:」と区切りの ---）の後の、
    見出し（# の行）・決まり文句の行と、誰からの何かだけを言う文を飛ばした、最初の文（文の頭の項目名「困っていること:」などは外す）。
    見出しは「困りごと」「タスク」のように中身を言わないので題にしない（飛ばした後に何も残らなければ、最初の行の頭の # を外す）。
    読めなければ None。"""
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, TypeError):
        return None
    data, text, _ = front(text)
    if isinstance(data.get("title"), str) and data["title"].strip():
        return _cut(data["title"].strip(), width)
    lines = [x.strip() for x in text.splitlines()]
    if "---" in lines and any("回した" in x for x in lines[:lines.index("---")]):
        lines = lines[lines.index("---") + 1:]
    lines = [x for x in lines if x and not x.startswith(BOILERPLATE)]
    said = (y for line in lines if not line.startswith("#") for x in sentences(TITLE_ITEM_RE.sub("", line, count=1))
            if not COVER_RE.match(x) for y in [LABEL_RE.sub("", x, count=1)] if y)
    head = next(said, None) or next((x.lstrip("# ") for x in lines), None)
    return None if head is None else _cut(head, width)


def _cut(text, width):
    return text if len(text) <= width else text[:width] + "…"


def task_title(path, width=60):
    """タスクの木（--todo）と --html に出す題（頭書きの title が無い古いタスクのため。新しいタスクはログの行の title を使う）。本文に持ち主の
    言葉（「## 持ち主の言葉」のセクションか「持ち主の言葉（そのまま）:」の行）が在れば、その最初の言葉（箇条の印を外す。頭が「で、閉じの
    後ろに文が続かなければ、その「」の中）。無ければ ask_title。窓口が回すタスクの頭の行は「持ち主のタスクです（社長室から）。」のような
    定型で、題にならないため。読めなければ None。"""
    lines = _lines(path)
    if lines is None:
        return None
    at = next(((i, m) for i, x in enumerate(lines) if (m := OWNER_WORDS_HEAD.match(x))), None)
    head = None
    if at is not None:
        i, m = at
        head = (m.group(1) or "").strip() or next((x for x in lines[i + 1:] if x and not x.startswith("#")), None)
    if not head:
        return ask_title(path, width)
    head = TITLE_ITEM_RE.sub("", head, count=1).strip()
    if head.startswith("「"):
        depth = 0
        for i, ch in enumerate(head):
            depth += {"「": 1, "」": -1}.get(ch, 0)
            if not depth:
                if head[i + 1:i + 2] in QUOTE_END:
                    head = head[1:i]
                break
        else:
            head = head[1:]   # 閉じの無い「
    return _cut(head, width)


# 古い要約の担当者の札（前の名前「持ち手」も読む）
HOLDER_WORDS = ("担当者", "持ち手")
HOLDER_RE = re.compile(rf"(?:{'|'.join(HOLDER_WORDS)})[:：]\s*([^。、\n]+)")
# 箇条の頭（- * ・ • + と、1. 1) 1． 1） (1) ① の番号）。字下げした子の項目は親に続ける
ITEM_RE = re.compile(r"^\s{0,1}(?:[-*・•+]|\d+[.)．）]|[(（]\d+[)）]|[①-⑳])\s*")
NONE_RE = re.compile(r"(?:特に)?(?:無し|なし|無い|ない|ありません)(?:です|でした)?(?:$|[。．.、，,（()）「」『』【】：:；;！!→—/\s])")
# 問いの印を探す前に消す URL（\S+ だと URL のすぐ後ろの全角の「？」まで消える）
ASCII_URL = re.compile(r"https?://[\x21-\x7e]+")


def open_items(text):
    """古い要約の未解決の質問を 1 件ずつに割る。箇条書きが無ければ全体で 1 件。箇条でない段落は、箇条を導く札（「次の 2 件：」など）だけを
    件に数えず、ほかは 1 件に数える。"""
    blocks, gap = [], True   # 箇条の 1 件は字、段落は行の並び
    for line in (text or "").splitlines():
        if not line.strip():
            gap = True
            continue
        if ITEM_RE.match(line):
            blocks.append(line.strip())
        elif blocks and not (gap and (isinstance(blocks[-1], list) or not line[:1].isspace())):
            if isinstance(blocks[-1], list):
                blocks[-1].append(line.strip())
            else:
                blocks[-1] += " " + line.strip()
        else:
            blocks.append([line.strip()])
        gap = False
    if not any(isinstance(b, str) for b in blocks):
        return [" ".join(" ".join(b) for b in blocks)] if blocks else []
    return [b if isinstance(b, str) else " ".join(b) for i, b in enumerate(blocks)
            if isinstance(b, str) or not (_intro(b) and i + 1 < len(blocks) and isinstance(blocks[i + 1], str))]


def _intro(lines):
    """箇条でない段落（行の並び）が、箇条を導くだけの札か（最後の行が「：」で終わり、ほかの行が文の終わりで終わらない）。"""
    return lines[-1].endswith((":", "：")) and not any(x.endswith(("。", "？", "?")) for x in lines[:-1])


def _none(text):
    """古い要約で、疑問が無いと書いた物か（「なし」「無い。<理由>」など。問いの印の在る物は数えない）。"""
    body = ITEM_RE.sub("", text.strip(), count=1).strip()
    return bool(NONE_RE.match(body)) and not any(w in body for w in HOLDER_WORDS) and not any(q in ASCII_URL.sub("", body) for q in "？?")


def open_holders(text):
    """古い要約の未解決の質問（text）の 1 件ごとの担当者の並び（holders_of と同じ形。render_open が書いた元の問いの札は of に戻す）。holders のフィールドの無い古い結果報告の行を
    --todo が読むときだけ使う。担当者の無い件と「無し」は数えない。"""
    text = (text or "").strip()
    out = []
    for item in open_items(text) if text else []:
        found = HOLDER_RE.search(item)
        if found and not _none(item):
            holder = found.group(1).strip()
            got = ASK_ID_RE.search(holder)
            level = SEVERITY_TAIL_RE.search(item[:found.start()])   # 持ち主の問いの行の重大度の札（render_open）。無ければ P2
            of = OF_TAIL_RE.search(item[:found.start()])   # 上へ写して返した問いの元の問いの札（render_open）。holders_of の of に戻す
            out.append({"holder": holder, "ask": got.group(0) if got else None, **({"of": of.group(1)} if of else {}),
                        **({"severity": level.group(1) if level else SEVERITY_DEFAULT} if holder in OWNER_KEYS.values() else {})})
    return out


def unsure_problems(items):
    """未解決の質問の外の項目に「要確認」が在れば、その違反の並び（頭書きの [[open]] に移して担当者を付ける。my_notes の決まりを移した）。"""
    return [f"「{name}」に「要確認」がある。頭書きの [[open]] に移して holder（担当者）を付ける" for name, body in items.items()
            if name != OPEN and "要確認" in (body or "")]


# ---- 要約の項目 ----

def required_items(role):
    """その役の必須の項目。role は会社の形の役の項目（role ノードが [[roles]] から読んだ物。無ければ None）で、deliver が有れば
    それを、無ければ既定の項目を使う。"""
    return [ITEM_ALIASES.get(x, x) for x in (role or {}).get("deliver") or DEFAULT_ITEMS]


# 既定の項目の英語の名前（見出しを英語で書いても同じ項目に当たる。大文字と小文字は見ない）
ENGLISH = {"conclusion": "結論", "evidence": "決め手", "open questions": OPEN, "branch": BRANCH_ITEM}
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")   # CommonMark の ATX の見出し
TIGHT = re.compile(r"^ {0,3}(#{1,6})(\S.*?)[ \t]*$")   # # の後ろに空白の無い行（CommonMark では見出しでない。決まった項目の名前のときだけ見出しに読む）
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
PREAMBLE = ""   # parse が返す、最初の見出しの前の字の鍵


def canon(name):
    """見出しの名前 → 項目の名前（飾りの ** と終わりの「:」を外し、前の名前・英語の名前を今の名前に替える）。"""
    name = name.strip().strip("*").strip().rstrip(":：").strip().strip("*").strip()
    return ITEM_ALIASES.get(name) or ENGLISH.get(name.casefold()) or name


def parse(text, names=()):
    """要約の本文（頭書きを除いた物）から {項目: 本文}。項目は見出し（`## 結論`）で始まり、次の同じか浅い見出しまで続く（深い見出しと
    コードブロックの中は本文）。見出しの名前は決まった項目でなくても落とさない（決まった項目の外の見出しのセクションを、知らせずに落として
    送っていた。タスク番号 6a65a9）。names（決まった項目）だけは行の頭の札（`結論: …`）でも始められる。前の名前・英語の名前で書いた物は今の
    名前で返す。最初の項目の前に字が在れば、それを PREAMBLE の鍵で返す（送る側が止める）。"""
    known = set(names) | {old for old, new in ITEM_ALIASES.items() if new in names}
    alt = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    # 行の頭の札は日本語の名前だけ（英語の名前を札に読むと、本文の「Branch: …」の行で項目が切り替わる）
    label = re.compile(rf"^\s*(?:[-*]\s+)?(?:\*\*)?({alt})(?:\*\*)?\s*[:：]\s*(.*)$") if known else None
    items = set(names) | {OPEN}   # 深さに依らず項目を始める見出し（「# 結果報告」の下の「## 結論」も、「### 未解決の質問」も項目にする）
    out, cur, level, fence = {PREAMBLE: []}, PREAMBLE, 0, None
    for line in text.splitlines():
        f = FENCE.match(line)
        if fence:
            fence = None if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) else fence
        elif f:
            fence = f.group(1)
        else:
            h = HEADING.match(line)
            h = h if h and h.group(2) else (t if (t := TIGHT.match(line)) and canon(t.group(2)) in items else None)
            if h and (cur == PREAMBLE or len(h.group(1)) <= level or canon(h.group(2)) in items):
                cur, level = canon(h.group(2)), len(h.group(1))
                out.setdefault(cur, [])
                continue
            m = label.match(line) if label else None
            if m:
                cur, level = canon(m.group(1)), 6
                out.setdefault(cur, []).append(m.group(2))
                continue
        out[cur].append(line)
    got = {k: "\n".join(v).strip() for k, v in out.items()}
    if not got[PREAMBLE]:
        del got[PREAMBLE]
    return got


def check(items, required):
    """欠けている項目の訳の並び（空ならそろっている）。"""
    out = []
    for name in required:
        body = items.get(name, "")
        if not body:
            out.append(f"{name}（頭書きの open が無い。疑問が無ければ open = []）" if name == OPEN else
                       f"{name}（頭書きの [review] が無い。まだなら、main に入れる前の見直しとして今ブランチの差分を見直し役に見せ、"
                       "直しを main に入れてから書く。見せないなら by = \"none\" と why に訳）" if name == REVIEW else f"{name}（無いか空）")
        elif name == CONCLUSION_ITEM and len([x for x in body.splitlines() if x.strip()]) > CONCLUSION_LINES:
            out.append(f"{name}（{CONCLUSION_LINES} 行を超える）")
        elif name in URL_ITEMS and not URL.search(body):
            out.append(f"{name}（原典の URL が無い）")
    return out


GATE_TAIL = 20   # 結果報告の検査が通らなかったとき、部署に返す検査の出力の終わりの行数


def child_env(env=None):
    """シェルの字で走らせる子に渡す環境。子の Python の標準入出力を UTF-8 にする（入力の JSON を UTF-8 で渡し、出力を UTF-8 で読むので、
    Windows の既定の符号〔cp1252・cp932〕のままだと日本語の入力を読み違え、日本語を print して UnicodeEncodeError で落ちる）。"""
    return {**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"}


def gate(command, place, payload, runner):
    """結果報告の検査。command（シェルの字）を place（部署の作業場のルート）で走らせ、payload（role・ask・boss・branch・place・items・open・summary・
    version。boss は返し先の依頼元の名前で、--handover で移した依頼元は後継に読み替えた後の物）を JSON で標準入力に渡す。(終了の値, 標準出力と標準エラーの終わりの GATE_TAIL 行)。0 なら通った、0 以外なら送らない。
    runner は subprocess.run（このノードは subprocess を持たないので、流れの orders.py が渡す）。"""
    p = runner(command, shell=True, cwd=place, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
               text=True, encoding="utf-8", errors="replace", env=child_env())
    both = (p.stdout or "") + (p.stderr or "")
    return p.returncode, "\n".join(both.rstrip().splitlines()[-GATE_TAIL:])


def absent_files(command, place):
    """結果報告の検査のコマンドの字のうち、place からの相対のファイルの名に見えて（/ を含むか拡張子を持つ）place に無い物の並び。会社の形は
    origin のメインブランチから読むが、検査は部署の作業場で走るので、台本の入る前のメインブランチから切ったブランチでは台本が無い（2026-10-17 に my_notes の
    調べものの結果報告が tools/deliver_check.py が無くて止まった）。"""
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    return [w for w in words if not w.startswith("-") and not os.path.isabs(w) and ("/" in w or os.path.splitext(w)[1])
            and not os.path.exists(os.path.join(place, w))]


def summary_text(items, required):
    """受信箱に置く要約の本文（項目の順は必須の並び、その後に書かれた順）。"""
    order = list(required) + [k for k in items if k not in required]
    return "\n\n".join(f"## {k}" + (f"\n{items[k]}" if items[k] else "") for k in order if k in items)


def flat(text):
    return " / ".join(x.strip() for x in text.splitlines() if x.strip())


# ---- 会話に渡す 1 行（ログの知らせの文） ----

def deliver_command(run):
    """run は dispatch.py を起動する字（引用符付きの Python と dispatch.py のパス。roster.RUN）。"""
    return f"{run} --deliver <要約のファイル>"


def rules_of(required):
    """要る項目に付く決まりの短い文の並び（返し方の文に添えて、部署が送り返されてから知ることを減らす）。"""
    out = []
    if OPEN in required:
        out.append(f"{OPEN}は見出しでなく、頭書き（1 行目と閉じの行が +++ の TOML）の [[open]] に question と holder で 1 件ずつ書く"
                   "（無ければ open = []）")
    if REVIEW in required:
        out.append(f"{REVIEW}は見出しでなく、頭書きの [review] に by（{'・'.join(REVIEWERS)}）と verdict（{'・'.join(VERDICTS)}）で書く"
                   f"（{NO_REVIEW} と {PASS} でない判定には why に訳）")
    if CONCLUSION_ITEM in required:
        out.append(f"{CONCLUSION_ITEM}は {CONCLUSION_LINES} 行以内")
    out += [f"{name}には原典の http(s) の URL が要る（無い URL や、決め手でない URL を足さない）" for name in required if name in URL_ITEMS]
    if BRANCH_ITEM in required:
        out.append(f"{BRANCH_ITEM}は書かなければ機械が足す")
    return out


def tail(required, run):
    """タスクの後ろに付ける、返し方の 1 文。要る項目と、その項目に付く決まり（URL が要るか など）を書く。"""
    rules = rules_of(required)
    return (f" 終わったら、要約を {'・'.join(required)} の項目で書いたファイルにして、{deliver_command(run)} で"
            "依頼元へ返す（項目が足りなければ送られずに返ってくる" + (f"。{'・'.join(rules)}" if rules else "") + "）。")


def ask_line(ask_id, sender, text, file, required, run):
    """宛先の部署の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。
    「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。タスクの文がそれを打ち消さないように）。"""
    head = f"タスクです（タスク番号 {ask_id}、{sender} から）: "
    body = text if text and "\n" not in text and len(text) <= SHORT_TEXT else f"{file} を読んで進めてください。"
    return head + body + tail(required, run)


def deliver_line(ask_id, sender, branch, items, required, path):
    """依頼元の会話に渡す 1 行（要約を本文ごと。全文は受信箱）。"""
    order = list(required) + [k for k in items if k not in required]
    body = " ".join(f"【{k}】{flat(items[k])}" for k in order if items.get(k))
    return f"結果報告です（タスク番号 {ask_id or '-'}、{sender}・ブランチ {branch or '-'} から）: {body} （全文: {path}）"


# 窓に打った /clear の確かめで画面を見る回数（1 回ごとに pause）
CONFIRM_LOOKS = 8


CLEAR = chat.CLEAR   # 会話を空にする打ち込み（会話の口の物。前の名前を残す）


def clear_talk(pane, h, pause, cleared, left=False):
    """窓の会話に /clear を打ち、会話が空になった（cleared() が真。会話の一覧の id が変わった）のを見てから返す。書く口。
    (cleared・unconfirmed・failed, 訳)。入力フィールドに /clear が残っていれば Enter を 1 回足す（残ったままタスクを打つと、タスクの頭に
    /clear が付いて届く）。見えなくても打ち直さない（2 度打っても害は無いが、空になったかは一覧でしか分からない）。left なら、前に打って
    入力フィールドに残った /clear（wake.own_clear）を Enter で送るだけで、打ち足さない（打ち足すと /clear/clear になる）。"""
    try:
        if left:
            h.send_keys(pane, "enter")
        else:
            h.prompt(pane, CLEAR, False)
    except h.Error as e:
        return "failed", str(e)
    entered = left
    for _ in range(CONFIRM_LOOKS):
        pause()
        if cleared():
            return "cleared", None
        try:
            box = chat.input_box(h.read(pane, 40)) or ""
        except h.Error:
            continue
        if CLEAR in box and not entered:
            press_enter(h, pane)
            entered = True
    return "unconfirmed", f"{CLEAR} を打ったが、会話の id が変わったのを見られなかった（前の会話のままタスクが届いたかもしれない）"


def compact_talk(pane, h, pause, compacted, text, looks):
    """窓の会話に text（/compact <焦点>）を打ち、完了した（compacted() が真。compact の後の会話の始まりの待ち受けが印を外した）のを見たら
    None。書く口。打てない・looks 回見ても完了したのを見られない訳を返す。入力フィールドに /compact が残っていれば Enter を 1 回足す
    （clear_talk の /clear と同じ。残ったまま次の字を打つと、/compact に連なって届く）。"""
    try:
        h.prompt(pane, text, False)
    except h.Error as e:
        return f"打てない（{e}）"
    entered = False
    for _ in range(looks):
        pause()
        if compacted():
            return None
        if entered:
            continue
        try:
            if chat.COMPACT in (chat.input_box(h.read(pane, 40)) or ""):
                h.send_keys(pane, "enter")
                entered = True
        except h.Error:  # 読めない回は次の拍で見直す
            continue
    return "打ったが、完了したのを見られない"


def wipe_box(pane, h, pause):
    """待ち受けが打って送られずに残った /clear（wake.own_clear）を Ctrl+U で消し、1 拍おいて読み直した入力フィールドの字を返す（空なら
    消えた）。書く口。窓を読めなければ h.Error。"""
    h.send_keys(pane, "ctrl+u")
    pause()   # 画面の書き直しを待ってから読み直す
    return chat.typed(h.read(pane, 40, ansi=True))


def press_enter(h, pane):
    """入力フィールドに残った文に Enter を足す。Enter は足しの手なので、herdr の誤りは捨てる（届かなければ文は入力フィールドに
    残ったままになり、見直す呼び元はその末に failed か unconfirmed を返す）。"""
    with contextlib.suppress(h.Error):
        h.send_keys(pane, "enter")


# 前の会話を終えるコマンドと、シェルに戻るのを見る回数（1 回ごとに pause）
EXIT = chat.EXIT
EXIT_LOOKS = 20


def exit_talk(pane, h, pause, looks=EXIT_LOOKS):
    """窓の前の会話（持ち主の前で動く窓口など）に /exit を打ち、シェルが前に戻ったら None、戻らなければ訳。書く口。
    前が裏の会話（claude --bg）を開いた attach なら打たない（/exit は attach だけを閉じ、裏の会話を残して窓に会話の一覧の画面が残る）。"""
    try:
        if chat.attach_view(h.foreground(pane)):
            return f"窓 {pane} は裏の会話を開いた attach の窓なので {EXIT} を打たない（{EXIT} は attach だけを閉じ、会話の一覧の画面が残る）"
        h.prompt(pane, EXIT, False)
    except h.Error as e:
        return f"窓 {pane} に {EXIT} を打てない（{e}）"
    for _ in range(looks):
        pause()
        try:
            if h.shell_in_front(pane):
                return None
        except h.Error as e:
            return f"窓 {pane} を読めない（{e}）"
    return f"窓 {pane} に {EXIT} を打ったが、シェルに戻らない"


# ---- Stop フック ----

# 外の状態（PR の検査・マージキュー・ほかの PR のマージ）を待つ部署への、待つ仕掛けの置き方。部署だけが読む文なので英語。
# 2026-11-28 に guided-resolver の部署が、gates の waitgate に until と sleep の待ちのループを止められて「待つ仕掛けが置けない」と読み、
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


def stop_verdict(payload, attrs, count, run):
    """差し戻すなら、その訳の文。差し戻さないなら None。count はこの会話・このタスクで差し戻した回数。
    部署が --wait で人の回答待ちにしたタスク（company.waiting が今のタスク）は促さない（人がその会話に打つと印が外れ、また促す）。"""
    if not attrs.get("role"):
        return None
    ask = attrs.get("ask")
    if not ask or attrs.get("delivered") == ask or attrs.get("waiting") == ask:
        return None
    sid = payload.get("session_id")
    if attrs.get("session") and sid and attrs["session"] != sid:
        return None   # 同じ作業場の別の会話（部署の会話ではない）
    if count >= STOP_LIMIT:
        return None
    boss = attrs.get("boss") or "the asker"
    # 本文の場所も添える。タスクを渡した字が会話に届かなくても、この差し戻しで本文へたどれる（my_notes のタスク 4bae53 は、起動し直した
    # 会話がタスク番号だけを見て、本文を読まずに「受けているタスクは無い」と結果報告した）。部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    file = os.path.join(attrs.get("boss-inbox") or "", f"{ask}-ask.md")
    # terms: english-begin
    body = f"The ask's text is at {file} (read it first if you have not). " if attrs.get("boss-inbox") and os.path.isfile(file) else ""
    return (f"You have not delivered ask {ask} yet. {body}Before you stop, write a summary to a file and send it to {boss} with "
            f"{run} --deliver <summary-file> (the command names any missing sections). If something keeps you from finishing, "
            "write it as an open question in the summary and deliver anyway "
            f"(this send-back fires up to {STOP_LIMIT} times; this is #{count + 1}). If you are only waiting for background work "
            "(run_in_background Bash or Agent) to finish, you may end the turn (this send-back does not fire while it runs, and its "
            "completion notification wakes the conversation). " + OUTSIDE_WAIT)
    # terms: english-end


def stall_line(attrs, run):
    """部署がタスクを結果報告しないまま Stop フックの差し戻しを使い切ってターンを終えたとき、依頼元へ渡す知らせの 1 行。差し戻しの後は
    会話を再開させる物が無く、部署は知られずに止まる（2026-10-26 の見渡し。順番待ちのタスクが 45 分渡らなかった。タスク番号 3ddd8e）。"""
    ask, name = attrs.get("ask"), attrs.get("name") or "部署"
    return (f"止まった知らせです: {name} はタスク番号 {ask} のタスクを結果報告しないまま、止まる前の差し戻し（{STOP_LIMIT} 回）を使い切って"
            f"ターンを終えた。部署の会話を再開させる物はもう無い。続けさせるなら {run} --note {ask} --text '<続けてほしいこと>' で足しを"
            "送ると、部署の会話が再開する。")


def stop_count_path(tmp_dir, session_id, ask):
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", f"{session_id}-{ask}")
    return os.path.join(tmp_dir, "works-dispatch-stop", safe)
