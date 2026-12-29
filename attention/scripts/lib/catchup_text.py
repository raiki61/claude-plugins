"""/catchup の文字の報告（端末と --out の入力データ）を組む render。見出しと、セクション（私が最後にしたこと・私に求められて
いること・その後に起きたこと・いまの状態・つながっている先・見ていないもの）ごとの行。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Collection, Iterable, Sequence
from typing import Any, Literal, NamedTuple, Optional

import ghnode
import people
import catchup_events
import catchup_judge
import catchup_since
import catchup_body
import catchup_threads
from catchup_events import Anchor, Moment
from catchup_judge import Ask, OpenThread
from catchup_node import Node, PullRequest, StackedPr
from catchup_since import Since


# 末尾の入力データのうち、焦点で絞れる物（Tails のフィールドと同じ名前）
Focus = Literal["threads", "map", "ci"]


class Cap(NamedTuple):
    """取得の上限で切れた一覧。"""

    label: str
    total: int
    got: int


@dataclasses.dataclass(frozen=True)
class Tails:
    """末尾に付ける入力データ。"""

    map: bool = False
    threads: bool = False
    ci: bool = False


@dataclasses.dataclass(frozen=True)
class Report:
    """1 件の報告の材料。取得は全部済ませてあり、端末の報告（render）と HTML の入力データ（catchup_page.page_item）が同じ物から組む。"""

    node: Node
    me: str
    ev: Sequence[Moment]
    refs: Sequence[tuple[dt.datetime, str]]   # この番号を書いた PR・issue の (時刻, 文)
    unlinked: Sequence[str]            # 誰のものか決められなかった commit の author 名
    anchor: Optional[Anchor]           # 私が最後にしたこと（find_anchor）。なければ起点は作成時
    full: bool = False
    caps: Sequence[Cap] = ()
    tails: Tails = Tails()
    stacked: Optional[Sequence[StackedPr]] = ()  # このブランチを base にする open PR。gh が失敗すれば None
    since: Optional[Since] = None      # 「私の痕跡以降に変わった file」

    @property
    def anchor_t(self) -> dt.datetime:
        """「その後」の起点。"""
        return self.anchor.moment.t if self.anchor else catchup_events.ts(self.node.created_at)


def render(r: Report, branch_lines: Iterable[str] = ()) -> str:
    """branch_lines は --switch の結果（見出しの URL の行の後ろに足す。なければ何も足さない）。ここは gh も
    git も叩かない。セクションは下の *_lines が 1 つずつ書き、出さないセクションは None を返す。"""
    node, me = r.node, r.me
    red, running, green = catchup_judge.check_state(node)
    reasons, ask, spoke, own = catchup_judge.turn_reasons(node, me, r.ev, red)
    human = catchup_judge.unresolved_threads(node, me)
    sections = [
        head_lines(node, me, r.ev, reasons, branch_lines),
        last_done_lines(r),
        asked_lines(me, ask, spoke, own, r.full),
        after_lines(r),
        catchup_since.render_since(r.since) if r.since is not None else None,
        state_lines(node, me, red, running, green, human),
        linked_lines(node, r.refs, r.stacked),
    ]
    out: list[str] = []
    for lines in sections:
        if lines is not None:
            out.extend(lines)
            out.append("")
    out.extend(unseen_lines(r, ask, red, human))
    return "\n".join(out)


CHECKS = "CI のチェック"


def collect_caps(node: Node) -> list[Cap]:
    """取得の上限で切れた一覧。"""
    conns: list[tuple[str, Optional[ghnode.Conn[Any]]]] = [("コメント", node.comments)]
    if isinstance(node, PullRequest):
        # CI のチェックは先頭の 100 件だけ取る。切れていれば「全 pass」は取った分だけの話（/whose-turn の limits_of_pr と同じ）
        conns += [("レビュー", node.reviews), ("スレッド", node.threads), ("コミット", node.commits), (CHECKS, node.checks)]
    return [Cap(label, conn.total, len(conn.nodes)) for label, conn in conns if conn and conn.missing]


def cap_text(cap: Cap) -> str:
    label, total, got = cap
    # 上限は「何件切れたか」ではなく「それで何を見落としうるか」まで書く。件数だけでは、
    # 読む人がこの報告のどこを疑えばよいか分からない
    if label == CHECKS:
        return (f"{label}の残り {total - got} 件（{total} 件中、{got} 件だけ取った）。赤がそこにあれば見落とす"
                "（CI の判定は取った分だけで出している）")
    return (f"{label}の古い方 {total - got} 件（{total} 件中、新しい {got} 件だけ取った）。"
            "自分の痕跡や自分宛の依頼がそこにあれば見落とす")


def head_lines(node: Node, me: str, ev: Iterable[Moment], reasons: Sequence[str], branch_lines: Iterable[str]) -> list[str]:
    """見出し: 件名・立場と自分の番か・件の種別と大きさ・URL・ブランチの行。"""
    return [
        f"# #{node.number} {node.title}",
        *_turn_lines(node, me, catchup_judge.role_of(node, me, ev), reasons),
        "  " + " · ".join(_size_parts(node, me)),
        "  " + node.url,
        # ブランチの行は URL の後ろ——スキルの文書は「URL は見出しの下の行から写す」で、行が下がるとずれる
        *("  " + ln for ln in branch_lines),
    ]


def _turn_lines(node: Node, me: str, role: str, reasons: Sequence[str]) -> list[str]:
    """立場と、いま誰のターンか。"""
    # 理由が 1 つなら 1 行、複数なら箇条書き。／で繋ぐと 3 つで 100 文字を超え、端末で折り返して
    # 1 行目の役目（一目でターンと理由）を失う。閉じた件は誰のターンでもない——merged の PR で「作者 待ち」と
    # 出すと読む人が迷う（実走で実測）
    if node.state != "OPEN":
        return [f"  {role} · 済み — " + ("merge 済み。動くものはない" if node.state == "MERGED" else "close 済み。動くものはない")]
    if not reasons:
        return [f"  {role} · ○ 待ち — " + catchup_judge.waiting_on(node, me)]
    if len(reasons) == 1:
        return [f"  {role} · ● 自分の番 — " + reasons[0]]
    return [f"  {role} · ● 自分の番", *(f"    - {r}" for r in reasons)]


def _size_parts(node: Node, me: str) -> list[str]:
    """件の種別・状態・作者・大きさ。"""
    author = catchup_events.name_of(node.author)
    parts = [f"{'PR' if isinstance(node, PullRequest) else 'issue'} {node.state.lower()}"]
    if author != me:
        parts.append(f"作者 {author}")
    if isinstance(node, PullRequest):
        if node.draft:
            parts.append("下書き")
        parts.append(f"{node.size.files} ファイル +{node.size.additions}/-{node.size.deletions}")
    return parts


def last_done_lines(r: Report) -> list[str]:
    """「私が最後にしたこと」のセクション。"""
    heading, anchor, when = "## 自分が最後にしたこと", r.anchor, catchup_events.hhmm(r.anchor_t)
    if anchor and anchor.kind == "mine":
        text = catchup_events.excerpt(anchor.moment.text, 0 if r.full else 220, keep_quotes=r.full)
        return [heading, f"  {when}  {anchor.moment.kind}", "  " + text]
    got = f"{catchup_judge.me_or(anchor.moment.who, r.me)} の {anchor.moment.kind} で自分に渡された" if anchor else "作成"
    return [heading, "  この件で自分はまだ何もしていない", f"  {when}  {got}"]


def asked_lines(me: str, ask: Optional[Ask], spoke: Optional[Moment], own: bool, full: bool) -> list[str]:
    """「私に求められていること」のセクション。"""
    out: list[str] = []
    w = out.append
    w("## 自分に求められていること")
    if ask:
        note = "（名指しはない。自分の件への発言）" if ask.unaddressed else ""
        w(f"  {catchup_events.hhmm(ask.said.t)}  {catchup_judge.me_or(ask.said.who, me)} の {ask.said.kind}{note}")
        # 依頼の抜粋だけ長めに取る。220 文字だと結論の前で切れて用件が読めない（実測: 対象ファイルの
        # パスの途中で切れ、初見の読み手 2 人が「何を直せばよいか分からない」で止まった）
        w("  " + catchup_events.excerpt(ask.said.text, 0 if full else 400, keep_quotes=full))
        f = ask.followup
        if f:
            w(f"  （その後 {catchup_events.hhmm(f.t)} に {catchup_judge.me_or(f.who, me)} が {f.kind} を出している）")
    elif spoke:
        w(f"  自分の最後の発言（{catchup_events.hhmm(spoke.t)}）より後にはない"
          + ("（名指しも、自分の件への発言も）" if own else ""))
    else:
        w("  ない")
    return out


AFTER_CAP = 12  # 「その後に起きたこと」に出す件数（--full で外れる）


def after_lines(r: Report) -> list[str]:
    """「その後に起きたこと」のセクション。--full でなければ新しい方から AFTER_CAP 件。"""
    out: list[str] = []
    w = out.append
    after = [e for e in r.ev if e.t > r.anchor_t]
    shown = after if r.full else after[-AFTER_CAP:]
    w(f"## その後に起きたこと — {len(after)} 件"
      + ("" if len(shown) == len(after) else f"（新しい方から {len(shown)} 件だけ表示。--full で全部）"))
    if not after:
        w("  なし")
    for e in shown:
        who = f"{catchup_judge.me_or(e.who, r.me)} が " if e.who else ""
        tag = "[bot] " if e.bot else ""
        w(f"  {catchup_events.hhmm(e.t)}  {tag}{who}{e.kind}")
        body = catchup_events.excerpt(e.text, 0 if r.full else 110, keep_quotes=r.full)
        if body != "（本文なし）":
            w(f"      {body}")
    return out


def state_lines(node: Node, me: str, red: Sequence[ghnode.Check], running: int, green: int,
                human: Sequence[OpenThread]) -> Optional[list[str]]:
    """「いまの状態」のセクション。書く行がなければ None。human は unresolved_threads の戻り値。"""
    if isinstance(node, PullRequest):
        state = _pr_state_lines(node, me, red, running, green, human)
    else:
        state = ["  ラベル: " + ", ".join(node.labels)] if node.labels else []
    assignees = people.logins(node)
    # 自分だけが担当の行は、1 行目の立場と重なるので出さない
    if any(a != me for a in assignees):
        state.append("  担当: " + ", ".join(catchup_judge.me_or(a, me) for a in assignees))
    return ["## いまの状態", *state] if state else None


def _pr_state_lines(node: PullRequest, me: str, red: Sequence[ghnode.Check], running: int, green: int,
                    human: Sequence[OpenThread]) -> list[str]:
    """PR の、承認・取り込み・取り込み先・依頼先の候補・CI・未解決スレッド。"""
    unresolved = [t for t in node.threads.nodes if not t.resolved]
    return [
        "  承認: " + catchup_judge.approval(node.decision)
        + " ／ 取り込み: " + catchup_judge.MERGEABLE.get(node.mergeable, node.mergeable),
        *catchup_since.base_lines(node, me),
        # 決めるのは私で、機械は選ばない
        *(["  依頼先の候補（GitHub の提案" + ("。決めるのは自分" if node.suggested else "") + "）: " + catchup_since.suggested_names(node)]
          if catchup_judge.shows_candidates(node, me) else []),
        "  CI: " + catchup_threads.ci_summary(red, running, green, catchup_threads.ci_unseen(node)),
        # 赤の行き先を出す。「CI 赤は作者しか外せない」と告げておいて理由への道がないと、
        # 読む人は自分で探しに行くことになる
        *(f"      {c.name}  {c.url}" for c in red[:3] if c.url),
        # 「人が入っている」は指摘の入力データと同じ数え方（私以外の人の発言があるもの）。私だけの
        # スレッドや bot だけのスレッドを数えると、本体の数字と末尾の入力データが食い違う（実測）
        f"  未解決スレッド: {len(unresolved)} 件（うち人が入っているもの {len(human)} 件）",
    ]


def linked_lines(node: Node, refs: Sequence[tuple[dt.datetime, str]], stacked: Optional[Sequence[StackedPr]]) -> Optional[list[str]]:
    """「つながっている先」のセクション。閉じる issue・上に積む PR・参照のどれもなければ None。"""
    linked = catchup_body.closing_issues(node)
    if not (linked or refs or stacked or stacked is None):
        return None
    out: list[str] = []
    w = out.append
    w("## つながっている先")
    out.extend(f"  閉じる  #{i.number} {i.state.lower()}  {i.title}" for i in linked)
    head = node.head_ref if isinstance(node, PullRequest) else ""
    if stacked is None:
        w(f"  上に積む  （gh pr list --base {head} が失敗して読めなかった）")
    out.extend(f"  上に積む  #{s.number} {s.title}" for s in (stacked or ())[:catchup_since.STACKED_SHOWN])
    if stacked and len(stacked) > catchup_since.STACKED_SHOWN:
        # gh pr list は STACKED_SHOWN + 1 件までしか取っていないので、残りの数は言えない
        w(f"  （上に積む PR は他にもある。gh pr list --base {head} で見る）")
    # 参照は新しい 3 件だけ。5 件出したら初見の読み手 3 人中 2 人が「読まなくてよかった」と言った。
    # 残すのは、この PR から分かれた後続の PR がここに出るため
    out.extend(f"  参照    {catchup_events.hhmm(t)}  {text}" for t, text in refs[-3:])
    if len(refs) > 3:
        w(f"  （参照は他に {len(refs) - 3} 件）")
    return out


def unseen_lines(r: Report, ask: Optional[Ask], red: Collection[ghnode.Check], human: Collection[OpenThread]) -> list[str]:
    """報告の最後の「見ていないもの:」。後ろに空行を付けない。"""
    kind = "PR" if isinstance(r.node, PullRequest) else "issue"
    out = [cap_text(cap) for cap in r.caps] + catchup_judge.judge_cap_lines(r.node, r.me)
    out.append("GitHub の外（チャット・口頭・メール）でのやり取り")
    if isinstance(r.node, PullRequest):
        out.append(_unseen_diff_line(r.tails.map, bool(red) and not r.tails.ci))
        if human:
            out.append("スレッドの経緯（下の指摘は相手の最後の発言と、その行の前後だけ）" if r.tails.threads
                       else "未解決スレッドの中身（指摘 を付けて呼ぶと末尾に出る）")
    if r.since is not None:
        out.extend(catchup_since.since_unseen(r.since))
    # 本文は末尾の入力データに出る。上限で切れた分だけ申告する
    cut = 0 if r.full else max(0, len(catchup_body.body_rows(r.node.body)) - catchup_body.BODY_CAP)
    if cut:
        out.append(f"本文の残り {cut} 行（--full か gh {kind.lower()} view で見る）")
    if r.unlinked:
        out.append(f"GitHub の login に結び付いていない commit（名前: {', '.join(r.unlinked)}）が誰のものか。"
                   "自分のものなら「自分が最後にしたこと」は実際より古い（ローカルの git config の user.email と"
                   "一致すれば自分の push と数える）")
    out.append("名指しのない発言が自分への問いかどうか"
               + ("（自分の件なので、最後の 1 件だけは上に出した）" if ask and ask.unaddressed else ""))
    if not r.full:
        out.append("発言の全文。--full で出る")
    return ["見ていないもの:", *("  - " + line for line in out)]


def _unseen_diff_line(with_map: bool, hidden_red: bool) -> str:
    """diff と、出していない CI の赤（hidden_red）の 1 行。有るのに末尾にない入力データ（焦点で他に絞ったとき）は、出す口を添える。"""
    diff = ("diff の全文（下の地図は置き場所と骨組みと抜粋。gh pr diff で見る）" if with_map
            else "diff の中身（gh pr diff で見る。地図 を付けて呼ぶと末尾に出る）")
    return diff + ("、CI が落ちた理由（上の URL か gh pr checks で見る）。CI を付けて呼ぶと末尾に出る" if hidden_red else "")
