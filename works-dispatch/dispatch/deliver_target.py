"""結果報告・タスクの宛先と依頼元の窓を決める部品（宛先の字の読み、会社・部署・役・窓口への当て方、依頼元の会話とペインの結び方）。
受信箱の記録・頭書き・要約の検査は持たない（nodes/deliver.py と deliver_front.py）。ノードや流れは読まない共有の部品。
"""

from __future__ import annotations

import dataclasses
import os
import typing

from kit import filex
import deptattrs
import gitx
from ports import chat, term

if typing.TYPE_CHECKING:
    from taskcore.ids import PaneId, SessionId
    from collections.abc import Callable, Iterable, Sequence
    from asktypes import Target
    from companytypes import Company, Department, Skill
    from movetypes import SeenDept
    from porttypes import Pane, Session, Sessions

    Current = Callable[[Company, str], str]   # (会社, 役の名前) → 今の役の名前

# 頼まれたときだけ立てる受け持ちの lifetime（role.UNTIL_IDLE・role.PER_ASK。この部品は role を読まないので値を写す）
ASKED = ("until-idle", "per-ask")


class DeliverError(Exception):
    """宛先・依頼元・受信箱が決まらない。訳を 1 つの文で持つ。"""


def _as_is(_company: object, name: str) -> str:
    return name


@dataclasses.dataclass(frozen=True)
class Book:
    """宛先を引く名簿。宛先の名前がどこを指すかは、開いている会社の並び companies（tree.build の結果）と、頼む側の会社のルート here
    （会社を書かない宛先が指す会社。無ければ None）と、役の名前の引き直し current〔(会社, 役の名前) → 今の役の名前。会社の形の
    former_names で、前の役の名前で宛てても、前の名前を属性に持つ部署でも、今の役に当たる〕の 3 つで決まる。"""
    companies: Sequence[Company]
    here: str | None
    current: Current = _as_is

    def home(self) -> list[Company]:
        """頼む側の会社の並び（開いていなければ空）。"""
        return [c for c in self.companies if self.here and filex.same(c["root"], self.here)]


# ---- 宛先 ----

def parse_target(target: str) -> tuple[str | None, str]:
    """宛先の字から (会社の名前か None, 役か部署の名前)。「会社/役」の会社は最後の / の前。"""
    company, sep, rest = target.strip().rpartition("/")
    if not rest:
        raise DeliverError(f"宛先「{target}」に役か部署の名前が無い（「会社/役」か部署の名前で渡す）")
    return (company or None) if sep else None, rest


def company_pool(companies: Iterable[Company], company_name: str) -> list[Company]:
    """会社の名前（会社の形の name か、代表の clone のフォルダの名前）で当たる会社の並び。"""
    return [c for c in companies if c["name"] == company_name or os.path.basename(os.path.normpath(c["root"])) == company_name]


def slashed(companies: Sequence[Company], target: str, skip: Callable[[Company, Department, str], bool] = lambda company, dept, name: False) -> tuple[str | None, str] | None:
    """「/」を含む宛先を、名前に「/」を含む部署の名前として解いた (会社の名前か None, 部署の名前)。当たる部署が無ければ None
    （parse_target の「会社/役」で読む）。引く順は、宛先の全部を部署の名前として、次に左の「/」から順に、前を会社・後ろを部署の名前として。
    部署の名前は --task で人が付けるので「/」が入る（2026-11-23 に「ルートの scripts/ のリファクタリング（受け持ちの無いファイル）」を
    --retire が会社「ルートの scripts」と読んで断り、畳めなかった。タスク 6b548f）。skip(会社, 部署, 名前) が真の部署は当てない
    （find_target の ask の _stray と同じ除き方）。"""
    text = target.strip()
    tries = [(None, text)] + [(text[:i], text[i + 1:]) for i, ch in enumerate(text) if ch == "/"]
    for company_name, name in tries if "/" in text else ():
        pool = companies if company_name is None else company_pool(companies, company_name)
        if name and any((d["attrs"].name == name or name in gitx.former_names(d["attrs"])) and not skip(c, d, name)
                        for c in pool for d in c["departments"]):
            return company_name, name
    return None


def one_company(pool: Sequence[Company], name: str) -> Company:
    """同じ名前で当たった会社の並び pool から 1 つ。同じリポジトリの別の clone（作業用に clone しただけで部署を立てていない物）も、
    origin の会社の形を読むので同じ名前になる。部署（役の属性の在る worktree）を持つ clone を会社と見て、それでも 2 つ以上なら止める
    （先頭に頼むと、herdr の開いた順で宛先が替わる）。pool は空でない。"""
    if len(pool) > 1:
        # 2026-10-17、claude-plugins-work1 が数えられて --ask claude-plugins が止まった
        pool = [c for c in pool if any(d["attrs"].role for d in c["departments"])] or pool
    if len(pool) > 1:
        raise DeliverError(f"会社の名前「{name}」が 2 つ以上ある（{'、'.join(c['root'] for c in pool)}）。"
                           f"部署の名前で宛てるか、要らない方の clone を {term.NAME} から閉じる")
    return pool[0]


def pr_company(name: str | None, target: str, book: Book) -> Company:
    """PR の番号の宛先 target（「#番号」か「会社/#番号」。name は会社の部分か None）の会社。無ければ DeliverError。"""
    pool = company_pool(book.companies, name) if name else book.home()
    if not pool:
        raise DeliverError(f"「{target}」の会社が {term.NAME} に開いていない" + (
            "" if name else "（ほかの会社の PR なら「会社/#番号」で宛てる）"))
    return one_company(pool, pool[0]["name"])


def _stray(company: Company, dept: Department, name: str) -> bool:
    """name（今の名前か前の名前で当たった名前）が per-ask の受け持ちの素の名前で、dept が always でない部署か（per-ask の部署は
    「<受け持ち>：<タスク番号の終わり 6 字>」で立つので、素の名前で当たる物は前の版の周期の起動の誤り〔タスク番号 36ea2a〕か手で立てた物。
    --reorg で名前を替えても前の名前に残る）。タスク（find_target の ask）はそこへ積まず、タスクごとの部署を立てる。"""
    return dept["attrs"].lifecycle != gitx.PERSISTENT and any(
        s.get("name") == name and s.get("lifetime") == "per-ask" for s in company.get("skills", []))


def stray_duty(company: Company, dept: Department) -> str | None:
    """dept が per-ask の受け持ちの素の名前（今の名前か前の名前）で立った always でない部署（_stray）なら、その受け持ちの名前。
    ほかは None。--retire は、この部署の順番待ちのタスクを、受け持ちへ頼み直してタスクごとの部署に分ける（タスク番号 36ea2a）。"""
    names = [dept["attrs"].name, *gitx.former_names(dept["attrs"])]
    return next((n for n in names if n and _stray(company, dept, n)), None)


def find_target(book: Book, target: str, task: str | None = None, ask: bool = False) -> Target:
    """宛先 target を名簿 book（Book）から決める。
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
    companies = book.companies
    company_name, name = slashed(companies, target, lambda c, d, n: ask and _stray(c, d, n)) or parse_target(target)
    pool = companies if company_name is None else _named_pool(companies, company_name)
    hit = _by_name(pool, name, ask)
    if hit is None and company_name is None:
        hit = _company_desk(book, name)
    if hit is not None:
        return hit
    company = _home(book, name) if company_name is None else one_company(pool, company_name)
    duty = next((s for s in company.get("skills", []) if s.get("name") == name and s.get("lifetime") in ASKED), None)
    if task:
        return _named_department(company, task, duty, name, book.current)
    if duty and (owner := duty["role"]):
        # 頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask。tree.read_info が受け持ちの役の lifetime まで解いた物）で、
        # その名前の部署が今は無い: その名前の畳む部署を立てる（askflow.ask が部署の名前とブランチを決める）。until-idle の受け持ちで立つ
        # 部署は名前で 1 つに決まるので、立っている間の次のタスクはその部署の順番待ちに積む。per-ask の受け持ちは、タスクごとに別の部署
        # （「<受け持ち>：<タスク番号の終わり 6 字>」）を立てるので、積まずに並ぶ
        return {"company": company, "department": None, "role": book.current(company, owner), "asked": duty["name"],
                "per_ask": duty["lifetime"] == "per-ask"}
    return _by_role(company, name, book.current)


def find_standing(book: Book, written: str) -> tuple[Company, Department]:
    """会社の形に書いた会話の名前 written（[skills.start] の report_to・by と、頭の desk）が今指す (会社, 窓口か部署)。book の here は、その会社の形の
    会社のルート。引き方は --ask の宛先と同じ（find_target。部署の名前・前の名前・役の名前・役の前の名前・会社の名前）で、会社を書かない名前は、
    ほかの会社に同じ名前の部署が在っても、書いた会社の部署と役を先に見る。会社の形の名前は、今居る会話を指すために書くので、
    部署を新しく立てる答えは使わない。引けなければ、訳を持つ DeliverError（書いた名前のまま使わない）。"""
    home = book.home()
    got = _by_name(home, written, False) or (_by_role(home[0], written, book.current) if home else None)
    if got is None or got["department"] is None:
        got = find_target(book, written)
    dept = got["department"]
    if dept is None or not dept["attrs"].name:
        raise DeliverError(f"「{written}」に当たる、名付いた窓口も部署も {got['company']['name']} に立っていない")
    return got["company"], dept


def _named_pool(companies: Sequence[Company], company_name: str) -> list[Company]:
    """宛先に書いた会社の名前で当たる会社の並び。当たらなければ止める。"""
    pool = company_pool(companies, company_name)
    if not pool:
        known = "、".join(c["name"] for c in companies) or "なし"
        # 宛先は端末に開いている会社の部署と窓口から引く。会社の作業場は、その会社で最初の部署を --task で立てると開く
        # （2026-10-19 に works-factory の会社で、最初のタスクを --ask で出して止まり、訳が分からなかった）
        raise DeliverError(f"会社「{company_name}」が {term.NAME} に開いていない（開いている会社: {known}）。宛先は {term.NAME} に開いている"
                           "会社の部署と窓口から引く。その会社にまだ部署が無く、最初の部署を立てるなら --task <名前> --branch <ブランチ> "
                           f"--brief <タスクのファイル> --repo <代表の clone> を打つ（会社の作業場も開く）か、{term.NAME} にその代表の clone の"
                           "作業場を開いてから打ち直す")
    return pool


def _by_name(pool: Sequence[Company], name: str, ask: bool) -> Target | None:
    """部署の名前（今の名前、無ければ前の名前）で当たった宛先。当たらなければ None、2 つ以上なら止める。"""
    named = [(c, d) for c in pool for d in c["departments"] if d["attrs"].name == name and not (ask and _stray(c, d, name))]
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
        return {"company": named[0][0], "department": named[0][1], "role": named[0][1]["attrs"].role}
    return None


def _company_desk(book: Book, name: str) -> Target | None:
    """会社の名前（会社の形の在る会社だけ）だけで宛てたときの宛先（その会社の窓口）。会社の名前でなければ None、窓口が決まらなければ止める。"""
    whole = [c for c in book.companies if c.get("info_source") and name in (c["name"], os.path.basename(os.path.normpath(c["root"])))]
    if not whole:
        return None
    whole = [one_company(whole, name)]
    # 会社の名前だけで宛てたら、その会社の窓口（本社の、--desk で名付けた会話）に届ける（tree.contacts の窓口と同じ物）。部署で
    # ない会話がほかの会社に頼むとき、宛先の役の名前を会社ごとに知らなくてよいように
    head = next((d for d in whole[0]["departments"] if d.get("head_office") and d["attrs"].name), None) \
        or desk_heir(whole[0])
    if head is None and (desk_of := whole[0]["desk_of"]):
        return _far_desk(book, desk_of, name)
    if head is None:
        raise DeliverError(f"会社「{name}」の窓口が名付けられていない（その会社の本社で持ち主と話す会話が --desk を打つと名付く。"
                           "ほかの会社の窓口が兼ねるなら、会社の形の頭に desk = \"<会社>/<名前>\" と書く）。"
                           "--tree の「受ける仕事」の宛て方で、仕事ごとの部署に宛てる")
    return {"company": whole[0], "department": head, "role": head["attrs"].role}


def _far_desk(book: Book, desk_of: str, name: str) -> Target:
    """会社の形の desk に書いたほかの会社の窓口の宛先（返しに via を添える）。1 つに決まらなければ止める。"""
    # 本社に窓口が無く、会社の形の desk にほかの会社の窓口が書いてあれば、そこへ届ける（--tree の窓口と同じ物。claude-plugins の
    # 窓口は my_notes の段取り）。立っている会話に当たったときだけ使う（役の道に落として、ほかの会社に部署を立てない）
    try:
        if parse_target(desk_of)[0] is None:   # 会社の無い名前は、desk を書いた会社自身の名前にも当たり、同じ desk を引き続ける
            raise DeliverError("「会社/名前」の形でない")
        company, dept = find_standing(book, desk_of)
    except DeliverError as e:
        raise DeliverError(f"会社「{name}」の窓口は会社の形の desk で {desk_of} と書いてあるが、その窓口が見つからない（{e}）") from e
    return {"company": company, "department": dept, "role": dept["attrs"].role, "via": f"{name} の窓口（会社の形の desk）"}


def _home(book: Book, name: str) -> Company:
    """会社を書かずに役で宛てたときの会社（頼む側の会社）。開いていなければ止める。"""
    home = book.home()
    if not home:
        raise DeliverError(f"「{name}」という部署が無く、頼む側の会社も {term.NAME} に開いていないので役で宛てられない"
                           "（「会社/役」で渡す）")
    return home[0]


def _named_department(company: Company, task: str, duty: Skill | None, name: str, current: Current) -> Target:
    """役で宛てて部署の名前（--task）も渡したときの宛先。その名前の部署が無ければ department は None（新しく立てる）。"""
    # 役で宛てて部署の名前（--task）も渡したときは、その名前の部署に届け、無ければ新しく立てる。同じ役の always の部署が名前違いで
    # 1 つ居ても、そこへは届けない（受け持ちごとに担当が居る形で、ほかの受け持ちの担当に届いてしまうため）。受け持ちで宛てた
    # （「会社/受け持ち」と --task「<受け持ち>：…」）なら、立てる部署の役は受け持ちの役
    mine = [d for d in company["departments"] if d["attrs"].name == task] or \
        [d for d in company["departments"] if task in gitx.former_names(d["attrs"])]
    if len(mine) > 1:
        raise DeliverError(f"{company['name']} に部署の名前「{task}」が 2 つ以上ある"
                           f"（{'、'.join(d['branch'] or d['path'] for d in mine)}）")
    fresh = (duty["role"] if duty else None) or name
    return {"company": company, "department": mine[0] if mine else None,
            "role": current(company, (mine[0]["attrs"].role or name) if mine else fresh)}


def _by_role(company: Company, name: str, current: Current) -> Target:
    """役で宛てたときの宛先（その役の always の部署。無ければ department は None で新しく立てる。2 つ以上なら止める）。"""
    name = current(company, name)
    persistent = [d for d in company["departments"]
                  if d["attrs"].role and current(company, d["attrs"].role) == name
                  and d["attrs"].lifecycle == gitx.PERSISTENT]
    if len(persistent) > 1:
        raise DeliverError(f"{company['name']} に役「{name}」の always の部署が 2 つ以上ある"
                           f"（{'、'.join(d['attrs'].name or d['branch'] or d['path'] for d in persistent)}）。部署の名前で宛てる")
    return {"company": company, "department": persistent[0] if persistent else None, "role": name}


def desk_heir(company: Company) -> Department | None:
    """本社の窓口を --handover で継いだ部署（属性 company.inherited の desk）。本社に名付いた窓口が無いときの、会社の窓口。1 つに
    決まらなければ None。"""
    hits = [d for d in company["departments"] if not d.get("head_office") and gitx.inherited_desk(d["attrs"])]
    return hits[0] if len(hits) == 1 else None


def window(dept: SeenDept) -> PaneId | None:
    """部署の窓（会話の居るペイン）。無ければ None。"""
    return next((p["pane_id"] for p in dept["panes"] if p.get("agent")), None)


# ---- 依頼元 ----

def boss_session(attrs: deptattrs.Attrs, sessions: Sessions) -> tuple[SessionId | None, Session | None]:
    """依頼元の会話の (id, 一覧の 1 件か None)。sessions は アカウントの名 → 会話の並び。名前で引くのは、その名前の終わっていない
    会話が 1 つに決まるときだけ。一時停止したまま --resume で開き直した会話は、同じ id で古い処理と今の処理が並ぶので、今の処理
    （startedAt の新しい方）を 1 件とする。"""
    sid = attrs.boss_session
    pool = sessions.get(attrs.boss_account, []) if attrs.boss_account else \
        [s for items in sessions.values() for s in items]
    if sid:
        return sid, _latest(s for s in pool if s.get("sessionId") == sid)
    if not attrs.boss:
        return None, None
    alive: dict[SessionId | None, list[Session]] = {}
    for s in pool:
        if s.get("name") == attrs.boss and not chat.finished(s):
            alive.setdefault(s.get("sessionId"), []).append(s)
    return (next(iter(alive)), _latest(next(iter(alive.values())))) if len(alive) == 1 else (None, None)


def _latest(items: Iterable[Session]) -> Session | None:
    return max(items, key=lambda s: s.get("startedAt") or 0, default=None)


def _same_place(pane: Pane, cwd: str | None) -> bool:
    here = pane.get("cwd")
    return bool(cwd and here and filex.same(here, cwd))


def _talk_pane(sid: SessionId, cwd: str | None, panes: Iterable[Pane], companies: Iterable[Company]) -> tuple[PaneId, str] | None:
    """会話 sid の居るペインと結び方の組。部署の窓が先、無ければ会話の印の付いたペインが 1 つに決まるとき。どちらも無ければ None。"""
    for c in companies:
        for d in c["departments"]:
            if d["attrs"].session == sid and (pane := window(d)):
                return pane, "部署の窓"
    hits = [p for p in panes if p.get("agent_session") == sid and p.get("agent") and (not cwd or _same_place(p, cwd))]
    return (hits[0]["pane_id"], "会話の印") if len(hits) == 1 else None


def boss_window(attrs: deptattrs.Attrs, sid: SessionId | None, entry: Session | None, panes: Sequence[Pane], companies: Iterable[Company]) -> tuple[PaneId, str] | tuple[None, str]:
    """依頼元の窓のペイン。(ペイン, 結び方) か (None, 訳)。"""
    cwd = entry.get("cwd") if entry else None
    got = _talk_pane(sid, cwd, panes, companies) if sid else None
    if got:
        return got
    hint = attrs.boss_pane
    p = next((p for p in panes if p["pane_id"] == hint), None) if hint else None
    if p and p.get("agent") and (not cwd or _same_place(p, cwd)):
        return p["pane_id"], "頼んだときのペイン"
    if not sid and not hint:
        return None, "依頼元（company.boss-session か、company.boss とそのアカウントで 1 つに決まる会話）が分からない"
    return None, f"依頼元の会話の居るペインが {term.NAME} に見つからない（窓を閉じたか、会話が終わった）"

