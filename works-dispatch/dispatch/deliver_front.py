"""タスクと結果報告の書式の部品: 頭書き（本文の頭の TOML）の読み・形の検査と、タスクと要約の書き方の文、未解決の質問を字にすること、
見出しで分ける要約の本文の読み（parse）と項目の検査（check）。頭書きの無い古い物の読みは deliver_legacy.py が持つ。ノードや流れは読まない
共有の部品で、部署の属性・herdr・Claude Code の会話を知らない。
"""

from __future__ import annotations

import re
import tomllib
import typing

from taskcore.questions import OWNER_KEYS, SEVERITIES, SEVERITY_DEFAULT

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from collections.abc import Container, Iterable, Mapping, Sequence
    from companytypes import Role
    from delivertypes import FrontData, OpenQuestion
    from taskcore.viewtypes import HolderRow, Review

# 見直し役（頭書きの review の by）と判定（verdict）のキー → 見せる字（docs/standards/machine-readable-values.md の決まり 3）
REVIEWERS = {"inspector": "convergence-loops の inspector", "cold-reader": "初見の読み手（cold-reader）", "none": "見直し無し"}
NO_REVIEW = "none"
VERDICTS = {"pass": "通った", "needs_work": "直す所あり"}
PASS = "pass"
REVIEW_FIELDS = ("by", "verdict", "why")
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")   # CommonMark の ATX の見出し


def cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[:width] + "…"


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


def front(text: str | None) -> tuple[FrontData, str, list[str]]:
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
    return typing.cast("FrontData", data), "".join(lines[end + 1:]).lstrip("\n"), []   # 値の形の違反は front_problems が止める


def _open_problems(qs: object, fields: Sequence[str]) -> list[str]:
    """頭書きの open（未解決の質問の表の並び）の形の違反の並び。"""
    if not isinstance(qs, list) or not all(isinstance(q, dict) for q in qs):
        return ["頭書きの open は表の並び（[[open]] を 1 件ずつ。疑問が無ければ open = []）にする"]
    out: list[str] = []
    for n, q in enumerate(qs, 1):
        usable = QUESTION_FIELDS if "review" in fields else tuple(k for k in QUESTION_FIELDS if k not in ("of", "severity"))   # of・severity は結果報告だけ
        out += [f"頭書きの open の {n} 件目に知らないフィールド「{k}」がある（使えるフィールド: {'・'.join(usable)}）" for k in q if k not in usable]
        out += _question_problems(n, q, usable)
    return out


def _question_problems(n: int, q: Mapping[str, object], usable: Sequence[str]) -> list[str]:
    """頭書きの open の n 件目 q の、question・holder・severity・of の形の違反の並び。usable は q に使えるフィールド。"""
    out: list[str] = []
    question, holder, of = q.get("question"), q.get("holder"), q.get("of")
    if not (isinstance(question, str) and question.strip()):
        out.append(f"頭書きの open の {n} 件目の question が無いか空")
    if "holder" in q and not isinstance(holder, str):
        out.append(f"頭書きの open の {n} 件目の holder は文字列にする")
    if "severity" in q and "severity" in usable and not (isinstance(q["severity"], str) and q["severity"] in SEVERITIES):
        out.append(f"頭書きの open の {n} 件目の severity は {'・'.join(SEVERITIES)} のどれかにする（省けば {SEVERITY_DEFAULT}）")
    if "of" in q and "of" in usable and not (isinstance(of, str) and OF_RE.fullmatch(of.strip())):
        out.append(f"頭書きの open の {n} 件目の of は、元の問いの「結果報告かタスクの番号[#番号]」の文字列にする（例: "
                   f"\"20261205-221630-738b1a#1\"。番号は末尾の 6 文字でもよい）")
    elif "of" in q and "of" in usable and isinstance(holder, str) and holder.strip() not in OWNER_KEYS:
        out.append(f"頭書きの open の {n} 件目に of があるが、holder が {'・'.join(OWNER_KEYS)} でない（of は持ち主への問いを"
                   "上へ返すときの印。ほかの担当者へ回すなら of を消し、元の問いは --settle で閉じる）")
    return out


def front_problems(data: Mapping[str, object], fields: Sequence[str]) -> list[str]:
    """頭書き（front の dict）の形の違反の並び。fields はその文書で使えるフィールド（ASK_FIELDS か DELIVER_FIELDS）。"""
    out = [f"頭書きに知らないフィールド「{k}」がある（使えるフィールド: {'・'.join(fields)}）" for k in data if k not in fields]
    title = data.get("title")
    if "title" in data and not (isinstance(title, str) and title.strip() and "\n" not in title.strip()):
        out.append("頭書きの title は 1 行の空でない文字列にする")
    if "type" in data and "type" in fields and not (isinstance(data["type"], str) and data["type"] in ASK_TYPES):   # 並びや表は dict を引けない
        out.append(f"頭書きの type は {'・'.join(ASK_TYPES)} のどれかにする（省けば {ASK_TYPE}）")
    if "open" in data:
        out += _open_problems(data["open"], fields)
    if "review" in data and "review" in fields:
        out += review_problems(data["review"])
    return out


def review_problems(review: object) -> list[str]:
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


def render_review(review: Review) -> str:
    """頭書きの review（形は review_problems が先に確かめる）を、要約の本文の「見直し」の字にする。"""
    head = REVIEWERS[review["by"]] + (f": {VERDICTS[review['verdict']]}（{review['verdict']}）" if review["by"] != NO_REVIEW else "")
    why = " ".join(str(review.get("why") or "").split())
    return head + (f"。{why}" if why else "")


def ask_type_of(data: FrontData) -> str:
    """タスクの頭書き（front の dict）の種類（ASK_TYPES のキー）。省いていれば ASK_TYPE。形は front_problems が先に確かめる。"""
    return data.get("type", ASK_TYPE)


def holder_problems(questions: Iterable[OpenQuestion] | None, relays: Container[str] = (), requester: str | None = None) -> list[str]:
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


def unknown_asks(questions: Iterable[OpenQuestion] | None, known: Container[str]) -> list[str]:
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


def _head(q: OpenQuestion) -> str:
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


def holder_text(holder: str) -> str:
    """担当者の値の見せる字（持ち主の値は「持ち主（価値で選ぶ）」などに替える）。"""
    return OWNER_KEYS.get(holder, holder)


def severity_of(q: OpenQuestion) -> str:
    """未解決の質問 1 件（頭書きの open の 1 件）の重大度。書かないか、P0〜P2 でない値なら P2。"""
    s = q.get("severity")
    return s if isinstance(s, str) and s in SEVERITIES else SEVERITY_DEFAULT


SEVERITY_NOTE = " [severity: {}]"   # 持ち主の問いの行の、担当者の前に書き添える札
SEVERITY_TAIL_RE = re.compile(r"\s*\[severity: (P[0-2])\]\s*$")   # 担当者の前の部分の末尾に在る札（boardview.owner_questions_of が読む）
OF_NOTE = "（元の問い: {}）"   # 上へ写して返した問いの行の、問いの字の後ろに書き添える元の問い（open_holders が読み戻す）
OF_TAIL_RE = re.compile(rf"（元の問い: ({OF_RE.pattern})）(?=(?:\s*\[severity: P[0-2]\])?\s*$)")   # 担当者の前の部分の末尾の、元の問いの札


def render_open(questions: Iterable[OpenQuestion] | None) -> str:
    """未解決の質問（頭書きの open）を、要約の本文の「未解決の質問」の字にする（受信箱の要約・依頼元の窓・結果報告の検査に渡す）。無ければ「なし」。
    持ち主の問い（担当者が owner:choose・owner:confirm）の行には、担当者の前に重大度の札（「[severity: P0]」）を書き添える。担当者は行の末尾のまま
    （boardview.holder_at・HOLDER_RE が末尾の担当者を読む）。"""
    lines = []
    for q in questions or []:
        text = " ".join(str(q.get("question") or "").split())
        holder = (q.get("holder") or "").strip()
        written = q.get("of")
        of = written.strip() if isinstance(written, str) else ""
        level = SEVERITY_NOTE.format(severity_of(q)) if holder in OWNER_KEYS else ""
        lines.append(f"- {text}" + (OF_NOTE.format(of) if of else "") + level + (f" 担当者: {holder_text(holder)}" if holder else ""))
    return "\n".join(lines) or "なし"


def holders_of(questions: Iterable[OpenQuestion] | None) -> list[HolderRow]:
    """未解決の質問（頭書きの open）の担当者の並び [{"holder": 見せる字, "ask": タスク番号か None}]（結果報告のログの行の holders。担当者の
    タスク番号を、ログの射影がタスクの続きに結ぶ。docs/ledger.md）。担当者の無い件は数えない。of（上へ写して返した元の問い。--deliver が
    束の id に引いた物）が在れば "of" に入れる（taskcore/questions.groups が元と写しを 1 つの問いに束ねる）。持ち主の問い（担当者が owner:choose・
    owner:confirm）には "severity"（P0〜P2。書かなければ P2）を付ける。"""
    out: list[HolderRow] = []
    for q in questions or []:
        h = (q.get("holder") or "").strip()
        if h:
            written = q.get("of")
            of = written.strip() if isinstance(written, str) else None
            row: HolderRow = {"holder": holder_text(h), "ask": typing.cast("AskId", h) if ASK_ID.fullmatch(h) else None}
            if of:
                row["of"] = of
            if h in OWNER_KEYS:   # severity は持ち主の問いにだけ付ける
                row["severity"] = severity_of(q)
            out.append(row)
    return out


def ask_title_of(text: str, width: int = 60, one_line: bool = True) -> str | None:
    """--ask の本文の題（width 文字を超えれば切る）。頭書きの title、無ければ 1 行だけの本文そのもの（見出しの行は題にしない）。どちらも
    無ければ None（タスクを止める）。one_line が偽なら、1 行だけの本文も題にしない（ファイルで渡した本文。askflow の read_body）。"""
    data, body, _ = front(text)
    title = data.get("title")
    if isinstance(title, str) and title.strip():
        return cut(title.strip(), width)
    if not one_line:
        return None
    lines = [x.strip() for x in (body or "").strip().splitlines()]
    return cut(lines[0], width) if len(lines) == 1 and lines[0] and not HEADING.match(lines[0]) else None


def wrap(note: str, text: str | None) -> str:
    """回す側の添え書き（note）を、タスクの本文の前に置く。頭書きは本文の頭に残す（頭書きの後ろ、本文の前に置く）。"""
    lines = (text or "").lstrip("\ufeff").splitlines(keepends=True)
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == FRONT), None) if lines and lines[0].strip() == FRONT else None
    head, body = ("".join(lines[:end + 1]), "".join(lines[end + 1:]).lstrip("\n")) if end is not None else ("", text)
    return f"{head}{note.strip()}\n\n---\n\n{body}"

# ---- 要約の項目（頭書きの下の、見出しで分けた本文）----
# 結果報告の要約の本文の項目の名前・読み方（parse）・欠けの検査（check）・受信箱に置く形（summary_text）。nodes/deliver.py から移した。

DEFAULT_ITEMS = ("結論", "決め手", "未解決の質問", "ブランチ")
BRANCH_ITEM = "ブランチ"                 # 書かなければ部署のブランチを機械が足す項目
OPEN = "未解決の質問"                      # 頭書きの open から作る項目（本文に見出しで書かない）
# 頭書きの review から作る項目（本文に見出しで書かない）。既定の項目に入れず、会社の形の役の deliver に書いた役だけに求める（コードを
# 直さない調べものの役には要らない）。main に入れる前に、会話の文脈を持たない見直し役に変更を見せたかを、結果報告で機械が確かめる
# （Anthropic の evaluator の、作り手と別の見直し役が判定の語を 1 行目に返す形。https://github.com/anthropics/cwc-long-running-agents/blob/main/claude-code-config/.claude/agents/evaluator.md ）
REVIEW = "見直し"
# 項目の前の名前 → 今の名前（IT の定着語に替える前の名前。前の版の役の本文や会社の形の deliver に従って書いた要約も通す）
ITEM_ALIASES = {"枝": BRANCH_ITEM, "残った疑問": OPEN}
CONCLUSION_ITEM, CONCLUSION_LINES = "結論", 3
URL_ITEMS = ("決め手",)            # 原典の URL を含むこと
URL = re.compile(r"https?://\S+")


def unsure_problems(items: Mapping[str, str]) -> list[str]:
    """未解決の質問の外の項目に「要確認」が在れば、その違反の並び（頭書きの [[open]] に移して担当者を付ける。my_notes の決まりを移した）。"""
    return [f"「{name}」に「要確認」がある。頭書きの [[open]] に移して holder（担当者）を付ける" for name, body in items.items()
            if name != OPEN and "要確認" in (body or "")]


def required_items(role: Role | None) -> list[str]:
    """その役の必須の項目。role は会社の形の役の項目（role ノードが [[roles]] から読んだ物。無ければ None）で、deliver が有れば
    それを、無ければ既定の項目を使う。"""
    return [ITEM_ALIASES.get(x, x) for x in (role.get("deliver") if role else None) or DEFAULT_ITEMS]


# 既定の項目の英語の名前（見出しを英語で書いても同じ項目に当たる。大文字と小文字は見ない）
ENGLISH = {"conclusion": "結論", "evidence": "決め手", "open questions": OPEN, "branch": BRANCH_ITEM}
TIGHT = re.compile(r"^ {0,3}(#{1,6})(\S.*?)[ \t]*$")   # # の後ろに空白の無い行（CommonMark では見出しでない。決まった項目の名前のときだけ見出しに読む）
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
PREAMBLE = ""   # parse が返す、最初の見出しの前の字の鍵


def canon(name: str) -> str:
    """見出しの名前 → 項目の名前（飾りの ** と終わりの「:」を外し、前の名前・英語の名前を今の名前に替える）。"""
    name = name.strip().strip("*").strip().rstrip(":：").strip().strip("*").strip()
    return ITEM_ALIASES.get(name) or ENGLISH.get(name.casefold()) or name


def _fence_after(fence: str | None, line: str) -> str | None:
    """行 line を読んだ後の、開いているコードブロックの囲みの字（無ければ None）。fence は読む前の物。"""
    f = FENCE.match(line)
    if not fence:
        return f.group(1) if f else None
    return None if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) else fence


def _heading_of(line: str, items: Container[str]) -> tuple[int, str] | None:
    """見出しの行なら (深さ, 項目の名前)、そうでなければ None。# の後ろに空白の無い行は、決まった項目 items の名前のときだけ見出しに読む。"""
    h = HEADING.match(line)
    if h and h.group(2):
        return len(h.group(1)), canon(h.group(2))
    t = TIGHT.match(line)
    return (len(t.group(1)), canon(t.group(2))) if t and canon(t.group(2)) in items else None


def _label_of(names: Iterable[str]) -> re.Pattern[str] | None:
    """行の頭の札（`結論: …`）の正規表現。names（決まった項目）が無ければ None。"""
    known = set(names) | {old for old, new in ITEM_ALIASES.items() if new in names}
    if not known:
        return None
    alt = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    # 行の頭の札は日本語の名前だけ（英語の名前を札に読むと、本文の「Branch: …」の行で項目が切り替わる）
    return re.compile(rf"^\s*(?:[-*]\s+)?(?:\*\*)?({alt})(?:\*\*)?\s*[:：]\s*(.*)$")


def parse(text: str, names: Iterable[str] = ()) -> dict[str, str]:
    """要約の本文（頭書きを除いた物）から {項目: 本文}。項目は見出し（`## 結論`）で始まり、次の同じか浅い見出しまで続く（深い見出しと
    コードブロックの中は本文）。見出しの名前は決まった項目でなくても落とさない（決まった項目の外の見出しのセクションを、知らせずに落として
    送っていた。タスク番号 6a65a9）。names（決まった項目）だけは行の頭の札（`結論: …`）でも始められる。前の名前・英語の名前で書いた物は今の
    名前で返す。最初の項目の前に字が在れば、それを PREAMBLE の鍵で返す（送る側が止める）。"""
    label = _label_of(names)
    items = set(names) | {OPEN}   # 深さに依らず項目を始める見出し（「# 結果報告」の下の「## 結論」も、「### 未解決の質問」も項目にする）
    out: dict[str, list[str]] = {PREAMBLE: []}
    fence: str | None = None
    cur, level = PREAMBLE, 0
    for line in text.splitlines():
        before, fence = fence, _fence_after(fence, line)
        if not before and not fence:   # コードブロックの中と囲みの行は本文
            h = _heading_of(line, items)
            if h and (cur == PREAMBLE or h[0] <= level or h[1] in items):
                level, cur = h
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


def check(items: Mapping[str, str], required: Iterable[str]) -> list[str]:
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


def summary_text(items: Mapping[str, str], required: Sequence[str]) -> str:
    """受信箱に置く要約の本文（項目の順は必須の並び、その後に書かれた順）。"""
    order = list(required) + [k for k in items if k not in required]
    return "\n\n".join(f"## {k}" + (f"\n{items[k]}" if items[k] else "") for k in order if k in items)
