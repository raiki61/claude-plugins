"""coldread-gate.py の部品: 読み手への依頼文・答えの形(JSON Schema)・指摘の並べ方と束ね方・通す(allow)と止める(deny)の出し方。
初見で読む観点の正本(COLD_PROMPT)はここに在る。"""
import difflib
import json
import re
import sys

from coldread_common import READER_NOTICES
from coldread_screen import clip
from coldread_log import _expiry_lines, VERSION_NOTE


# ---- 読み役 ----------------------------------------------------------------
# 観点と報告の形式は 2 つの依頼文で共通。違うのは読み手の立ち位置(文脈ゼロ/画面を見ている)と、
# 画面モードにだけ在る「冗長」フィールド——画面に有るものを本文で説明した箇所を、止めずに書き手へ返す。
# 文脈ゼロの依頼文には冗長を置かない(画面が無いので、冗長かどうかを読み手が決められない)。
_FORMAT_COMMON = """- (1)〜(4) に該当し、その箇所で意味が取れず次の文へ読み進められなかったもの → 詰まり(kind は stuck)。
  詰まりは次の 4 つのどれかだけ。cause に word・referent・flow・ask のどれかを入れる:
  word は語・略語・識別子の意味が取れない / referent は何・誰・どこを指すかが取れない / flow は文と文のつながり・この文が何を言っているかが取れない /
  ask は (1) の求めていることが言えない、または (2) の「急ぐか」が掴めない
  (2) のうち「急ぐか」のほかが掴めないのは flow として書く
  詰まりは quotes に、詰まった箇所の本文を 1 字も変えずに写した文を 1 つ以上入れる(本文の 1 行の中の続いた 4 字以上。言い換えた文・
  本文に無い文は入れない)
  この検査が見るのは通じやすさだけで、出してよいか・中身が正しいか・判断に足りるかは見ない。意味は取れたが、
  根拠・裏付け・出所・数字の出どころが欲しい、判断の材料が足りない、本当にそうか・ほかの場合はどうか・実例はあるかを
  確かめたい、というものは詰まりではなく疑問。迷ったら疑問にする
  書いている途中で意味が取れた・推測で埋められたと分かったら、詰まり(stuck)のまま text で取り消さず、疑問か補完として書く
- (5) のうち、理解はできたが答えが本文に無い疑問 → 疑問(kind は question)
- (4) のうち、推測で埋めて読み進められた箇所 → 補完(kind は guess)。
  text に「何をどう埋めたか」を書く(例:「障害は今起きていると読んだ」)。
  推測で埋めたなら、理解を妨げていなくても書く——書き手はここで初めて自分の誤読を知る
"""
# 依頼文の終わりの、本文の始まりの印。ローカルの文書の抜き出しは、この印の手前に補足を差し込む(doc_prompt)
BODY_MARK = "--- 本文 ---\n"
_RULES = """規則: 点数・総評・文体の好み・軽微な言い換え提案は書かない。読めば分かることへの確認は書かない。該当の無い種類は findings に要素を作らない(「なし」と書いた要素を作らない)。text は日本語で。

""" + BODY_MARK
# 初見の観点。(3) の「何と合わせて解くか」だけが、文脈ゼロと新しい PR/issue(画面あり)で違う
_COLD_VIEWS = """見る観点:
(1) この文章があなたに求めていること(読んで何をすべきか)が言えるか
(2) 冒頭 3 行で「何の話か・自分に関係あるか・急ぐか」が掴めるか
(3) %s意味を解決できない略語・識別子・参照は無いか
(4) 意味を推測で埋めた箇所と、埋めた推測の中身(特に時制・主体・範囲)
(5) 読み終えて残った疑問は何か

報告の形式: 指定の JSON の形で返し、findings に 1 件 1 要素で入れる。種類はこの 3 つだけ。問題の無かった観点は一切書かない:
""" + _FORMAT_COMMON + """- 詰まりも疑問も補完も 1 件も無いときは findings を空の配列にする
""" + _RULES
COLD_PROMPT = """あなたはこの文章について何も知らない初見の読者です。会話の経緯もリポジトリも見ていません。
以下の「本文」だけを読み、理解を実際に妨げた事実だけを報告してください。

""" + _COLD_VIEWS % "本文の中だけでは"
# GitHub の画面で読む本文の #番号。読み手が「#1234 が何か分からない」と止め、書き手が番号の中身を本文で説明し直していた
# (gates/docs/coldread-stop-cost-2026-10-29.md の型 C。持ち主 2026-10-31 に採った)。画面に題が無くても、GitHub はリンクにして開ける
_NUMBER_NOTE = "#番号の付いた参照(#123 など)は、GitHub がリンクにして開ける。指す先は分かっているものとして読み、指す先の詰まりにしない"
# スレッドの返信が「本文」とだけ書いて指すのは、画面に見えている PR・issue の本文。スレッドの読み手だけに渡す(tests/py/test_coldread_parts.py が引く)
_BODY_REF_NOTE = "本文が「本文」とだけ書いて指すのは、この PR・issue の本文(画面に見えている)。指す先の詰まりにしない"
# 新しい PR/issue を開いた読み手が、本文の周りに見ているもの(new_item_screen が組む物)
NEW_SCREEN_ITEMS = {"PR": "題・リポジトリ・取り込む先と元のブランチ・変更ファイルの一覧・本文が参照している番号の題と状態",
                    "issue": "題・リポジトリ・本文が参照している番号の題と状態"}
NEW_PROMPT = """あなたはこの {noun} を初めて開いた読者です。会話の経緯もリポジトリの中身も見ていません。
ただし GitHub はこの {noun} の本文の周りに次のものを表示していて、あなたはそれを見ています。

--- 画面に既に見えているもの ---
%s
--- 画面ここまで ---

以下の「本文」を読み、理解を実際に妨げた事実だけを報告してください。
画面に見えているもの({items})は「何を指しているか分かっている」ものとして読み、本文で説明されていなくても詰まりにしない。
画面が分からせるのは何を指しているかであって、語の意味ではない。画面の題に有る語でも、本文がそれを自分の言葉として使い、画面と本文を合わせても意味が取れなければ詰まりにする。
本文が参照している番号の題は、その番号の側の物で、本文の書き手には直せない。その題の中の語が分からなくても詰まりにしない(本文がその語を自分の言葉として使っているときだけ、本文の側の詰まりにする)。
""" + _NUMBER_NOTE + """
""" + _COLD_VIEWS % "画面と本文を合わせても"
# 読み手が画面で見ているものの列挙。依頼文(既知の範囲)と deny の直し方(説明しないもの)の両方がこれを使う
SCREEN_ITEMS = ("PR/issue の題と番号と状態・リポジトリ・相手の名前・元の指摘の文言と印・file と行・"
                "変更ファイルの一覧・これまでの返信の中身・参照されている番号の題")
SCREEN_PROMPT = """あなたはこの返信を受け取る側の人(スレッドの参加者)です。画面には次のものが既に表示されていて、新しい返信はその下に付きます。

--- 画面に既に見えているもの ---
%s
--- 画面ここまで ---

以下の「本文」(新しい返信)を読み、理解を実際に妨げた事実だけを報告してください。

前提:
- 画面に見えているもの(""" + SCREEN_ITEMS + """)は「何を指しているか分かっている」ものとして読む。それらが本文で説明されていなくても詰まりにしない
- 画面は語彙の辞書ではない。相手の言い回し・業界の外では通じない横文字・比喩(例: 北極星・ニアバイ・クロージング)を、本文が自分の地の文として使っている箇所は「なぞり」(kind は echo)として報告する——画面に同じ語が有っても、画面を持たずにこのスレッドを後から読む人には解けない。定着した技術用語・製品名・file 名・相手が付けた印は含めない。相手の語を引用して指す(「reviewer_x さんの言う『ニアバイ』は」「[block] の 2 件目は」)のはなぞりではない
- 参照されている番号の題は、その番号の側の物で、本文の書き手には直せない。その題の中の語が分からなくても詰まりにしない(本文がその語を自分の言葉として使っているときだけ、本文の側の詰まりにする)
- """ + _NUMBER_NOTE + """
- """ + _BODY_REF_NOTE + """
- 本文が、画面に見えているものを改めて説明している箇所(誰宛か・どの番号の PR か・PR が何をするものか・相手の印や語の意味・相手が何を書いたか)は「冗長」(kind は redundant)として報告する(読み手は既に見ている)

見る観点:
(1) この返信があなたに求めていること(何を確認し・何を返せばよいか)が言えるか
(2) 冒頭 3 行で「何をどう直したか・自分は何をすればよいか」が掴めるか
(3) 画面と本文を合わせても意味を解決できない略語・識別子・参照は無いか
(4) 意味を推測で埋めた箇所と、埋めた推測の中身(特に時制・主体・範囲)
(5) 読み終えて残った疑問は何か

報告の形式: 指定の JSON の形で返し、findings に 1 件 1 要素で入れる。種類はこの 5 つだけ。問題の無かった観点は一切書かない:
""" + _FORMAT_COMMON + """- 画面に有るものを本文で説明している箇所 → 冗長(kind は redundant)
- 相手の言い回しを本文が地の文に写している箇所 → なぞり(kind は echo。text にその語と、どの発言の語かを書く)
- 詰まりも疑問も補完も冗長もなぞりも 1 件も無いときは findings を空の配列にする
""" + _RULES


def reader_prompt(screen, noun=None):
    """読み手に渡す依頼文(本文の手前まで)。noun(PR/issue)が有れば新しく作る物の画面、
    画面だけ有ればスレッドの画面、どちらも無ければ文脈ゼロ。"""
    if screen and noun:
        return NEW_PROMPT.replace("{noun}", noun).replace("{items}", NEW_SCREEN_ITEMS[noun]) % screen
    return SCREEN_PROMPT % screen if screen else COLD_PROMPT


# 書き直しの 2 回目からの読み手に足す前置き。1 回目の読み手は本文の全体を読んで全部挙げ、2 回目からの読み手は、
# 前の回の指摘が解けたかと、直しが持ち込んだ物だけを止める理由にする。毎回まっさらな読み手に全体を読ませていた頃は、
# 前の回の指摘と直しを知らない読み手が逆の注文を出し(issue へのコメントで、2 回目が「前のコメントの言い直しだから
# 削れ」、3 回目が「前のコメントのどの案か言い換えられていない」)、前の読み手が言わなかった端の所を毎回新しく
# 拾って、同じ投稿が上限の 3 回まで止まり続けた(2026-10-17 の works-factory で 5 本。stuck.log)。持ち主の決め
# (2026-10-17、works-factory の計画の事前審査で同じ型が出た時):「指摘の内容が遷移するはず」「中央の致命的な
# バグから、端っこの細かいのに移るはず」「ある程度出たと判断したら進む形にしよう」「上限はいらないわ」。
# 書き換えていない所で新しく気づいた物は、前の回の読み手が全体を読んで詰まりに挙げなかった所(端に移った物)なので、
# 止めずに疑問か補完として書き手に返す。
FOLLOWUP_NOTE = """これは同じ投稿の書き直しの %d 回目の検査です。1 回目の読み手が本文の全体を読んで指摘を出し、書き手は回ごとに指摘を受けて本文を直しています。前の回に出た指摘と、前の回からの直しは次のとおりです。

--- 前の回の指摘 ---
%s
--- 書き手の直し(前の回の本文との差分。行頭の - は消した行、+ は足した行) ---
%s
--- ここまで ---

%s足した文の意味が取れていて、その中身(根拠・判断の材料・正しさ)を確かめたいだけなら、それも詰まりにせず疑問にする(書き手が答えようとして根拠を足すと、足した文がまた問われ、本文が膨らみ続ける)。
前の回の指摘に応えた直しを戻させる指摘(足した説明を冗長として削れ、など)は出さない。その直しで分かりにくくなったなら、そのことを詰まりとして書く。
詰まり・なぞりの要素には sure を付ける。推測でも埋められず、その箇所の意味は解けないと言い切れるときだけ sure を true にする。大筋は読めた・推測で埋められた・言い回しが引っかかるだけ、というときは sure を false にする(その指摘は投稿を止めず、書き手へ参考として返る)。

"""
# 2 回目は、前の回から残った物と、直しが新しく生んだ物で止める
FOLLOWUP_OPEN = """この回で詰まり(stuck)・なぞり(echo)として報告するのは、次の 2 つだけ:
- 前の回の詰まり・なぞりのうち、今の本文でまだ解けていないもの(どの指摘かが分かるように、前の指摘の要点を引く)
- 直しで足した・書き換えた所(差分の + の行)が新しく生んだ詰まり・なぞり
書き換えていない所で新しく気づいたことは、詰まりにもなぞりにもせず、疑問か補完として報告する(1 回目の読み手が全体を読み、詰まりに挙げなかった所)。
"""
# CARRY_ONLY_ROUND 回目からは、前の回から残った物だけで止める。直しが新しく生んだ物も止めずに返す
FOLLOWUP_CARRY = """この回で詰まり(stuck)・なぞり(echo)として報告するのは、前の回に投稿を止めた指摘(詰まり・なぞり)のうち、今の本文でまだ解けていないものだけ。
その要素は carried を true にし、text に、どの指摘かが分かるように前の指摘の要点を引く。解けた指摘は書かない。前の回に止めなかった指摘(疑問など)は、ここに挙げない。
直しで足した・書き換えた所が新しく生んだもの、書き換えていない所で新しく気づいたことは、詰まりにもなぞりにもせず、疑問か補完として報告する。
"""
FOLLOWUP_DIFF_MAX = 8000   # 差分の上限(字)。超えた分は切る(本文の全体は下に在る)


def carried_only(found, prev, changed):
    """CARRY_ONLY_ROUND 回目からの仕分け。止める種類の指摘は、前の回から残った印(carried)が有る物だけにし、
    ほかは疑問に移す。止める指摘の数は、本文を直していれば前の回の止めた数より 1 つ少ない数までにし(多い分は疑問に移す)、
    直していなければ前の回の数までにする。

    読み手が依頼文に従わず新しい物を印付きで書いても、止める数は直すたびに減り、0 になれば通る——ゲートが自分で収まる
    (持ち主 2026-10-17「ある程度出たと判断したら進む形にしよう」「人からパスを売ってもらう運用はやめて」)。
    直さずに打ち直した本文では減らさない(打ち直すだけで通る口にしない)。"""
    prev_found = prev.get("found", {})
    room = sum(len(prev_found.get(kind, [])) for kind in STOP_KINDS)
    if changed:
        room -= 1

    def keeps(item):
        nonlocal room
        kept = bool(item["carried"]) and room > 0
        room -= kept
        return kept
    return demote(found, keeps, "止めない")


def followup_prompt(prompt, prev, body):
    """読み手の依頼文に、前の回の指摘と書き手の直しを足す(本文の始まりの印の手前に差し込む)。"""
    found = prev.get("found", {})
    stopped = "\n".join(line for kind in STOP_KINDS for line in finding_lines(found, kind))
    kept = "\n".join(line for kind in KINDS if kind not in STOP_KINDS for line in finding_lines(found, kind))
    findings = ("投稿を止めた指摘(詰まり・なぞり):\n%s\n止めなかった指摘(前の回の詰まり・なぞりではない):\n%s"
                % (stopped or "(なし)", kept or "(なし)"))
    diff = "\n".join(line for line in difflib.unified_diff(
        prev.get("body", "").splitlines(), body.splitlines(), lineterm="", n=1)
        if not line.startswith(("---", "+++")))
    round_no = prev.get("round", 1) + 1
    note = FOLLOWUP_NOTE % (round_no, findings,
                            clip(diff, FOLLOWUP_DIFF_MAX) if diff else "(前の回と同じ本文。直していない)",
                            FOLLOWUP_CARRY if round_no >= CARRY_ONLY_ROUND else FOLLOWUP_OPEN)
    return prompt[:-len(BODY_MARK)] + note + BODY_MARK


# 読み手の答えの種類。比べるのは ASCII のキーで、表示の語はこの表から引く(docs/standards/machine-readable-values.md の決まり 3)。
# 依頼文が指示する種類と 1 対 1 なので隣に置く——種類を増やすときに、指示と仕分けと止める/止めないが同じ画面で目に入る形にしておく。
# 「なぞり」(相手の言い回しを地の文に写した箇所)は画面モードにだけ在り、詰まりと同じく投稿を止める——
# 画面が既知にするのは指す先であって語彙ではない。詰まりの条件文の中に「相手の語で書けば詰まり」と
# 埋めた形は、実物の読み手(sonnet)に 1 件も拾われなかった(2026-09-07 に実測: 北極星・ニアバイ・
# クロージングを地の文に写した返信が詰まり 0 件)。独立の種類として問う
KINDS = {"stuck": "詰まり", "echo": "なぞり", "question": "疑問", "guess": "補完", "redundant": "冗長"}
STOP_KINDS = ("stuck", "echo")
COLD_KINDS = ("stuck", "question", "guess")   # 文脈ゼロ・新しい PR/issue の読み手(画面の語を知らないので冗長・なぞりを問わない)
CAUSES = {"word": "語", "referent": "指す先", "flow": "筋", "ask": "求めること・急ぐか"}   # 詰まりの訳(依頼文の _FORMAT_COMMON)
# 読み手が詰まり(stuck・なぞり)の text を、書き出してから終わりで取り消した物(「…説明されているので意味は取れる。詰まりなし。」
# 「…推測可能。詰まりとしては扱わない。」)は、止める指摘ではない。依頼文で疑問か補完にせよと言っても書く
# (2026-10-19 に実測: ブランチのゲートの読み手〔haiku〕が詰まり 4 件のうち 3 件をこの形で出し、--land が止まった)。
# 中身は読み手の気づきなので落とさず、疑問に回す。見るのは text の最後の文だけで、その文の全体が取り消しの形のときに限る
# (頭の数文字〔ここは・ただし〕と決まった語尾だけを許す)。「見出し「詰まりなし」の意味が不明」のように語を引いた本物の
# 詰まりを回さないため。種類は schema のキーで受けるが、取り消しは読み手が text の地の文に書くので、ここだけは文で見る
RETRACT_RE = re.compile(r"^[^「」『』\"]{0,6}?(?:詰まり|なぞり)(?:は|では|とは|として(?:は)?|に(?:は)?)?\s*"
                        r"(?:なし|無し|ない|無い|ありません|扱わない|しない|当たらない|あたらない|ならない|入らない|"
                        r"数えない|該当しない|言えない|ではなく(?:疑問|補完)|というより(?:疑問|補完))"
                        r"(?:として扱う|と判断する|と判断|とする|と考える|です)?\s*[。．.]?$|^詰まらない[。．.]?$")


def retracted(text):
    """止める種類の指摘の text が、最後の文の全体で自分を取り消しているか(RETRACT_RE)。"""
    last = [s for s in re.split(r"(?<=[。．])", text.strip()) if s.strip()]
    return bool(last) and bool(RETRACT_RE.match(last[-1].strip()))


class ReaderShape(RuntimeError):
    """読み手の答えが決めた形をしていない(検査できていない)。起動の失敗(reader-down)と分けて記録する。"""


class ReaderAuth(RuntimeError):
    """読み手が認証の失敗か使用枠の上限の形で返した(claude_auth.auth_failed。検査できていない)。答えの形の違い
    (reader-shape)と分けて、読み手が読めなかった物として扱い、採った認証の段を添えて人に返す。"""


def reader_schema(kinds):
    """読み手に返させる答えの JSON Schema(claude -p --json-schema)。種類はキーで選ばせる(決まり 3)。"""
    return {
        "type": "object",
        "properties": {"findings": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(kinds)},
                "cause": {"type": "string", "enum": list(CAUSES)},
                "carried": {"type": "boolean"},
                "sure": {"type": "boolean"},
                "text": {"type": "string", "minLength": 1},
                "quotes": {"type": "array", "items": {"type": "string", "minLength": 1}},
            },
            "required": ["kind", "text"],
            "additionalProperties": False,
        }}},
        "required": ["findings"],
        "additionalProperties": False,
    }


def reader_reply(raw):
    """claude -p --output-format json の出力から structured_output を取り出す。形が違えば ReaderShape。

    **形が違う答えを「指摘ゼロ」と読まない。** 認証落ちは終了コード 0 で返ることがある(2026-09-15 に実測: 素で起動した
    claude が『Failed to authenticate: OAuth session expired …』の 1 行を標準出力に・終了コード 0 で返した)。
    JSON の形では is_error と result に出るので、それを見て止める。"""
    try:
        reply = json.loads(raw)
    except ValueError:
        raise ReaderShape("JSON でない: %r" % raw[:150])
    if not isinstance(reply, dict):
        raise ReaderShape("JSON の object でない: %r" % raw[:150])
    if reply.get("is_error") or reply.get("subtype", "success") != "success":
        raise ReaderShape("読み手がエラーを返した(%s): %r" % (reply.get("subtype"), str(reply.get("result"))[:150]))
    out = reply.get("structured_output")
    if not isinstance(out, dict):
        raise ReaderShape("structured_output が無い: %r" % raw[:150])
    return out


def sort_findings(reply, kinds=tuple(KINDS)):
    """読み手の答え(structured_output)を種類ごとの指摘の列にする。各指摘は {text, cause, carried, sure, quotes}。

    知らない種類・空の text・形の違う要素は読み飛ばさずに ReaderShape にする(決まり 4)。--json-schema が形を
    守らせるが、差し替えの読み手(COLDREAD_READER_CMD)と schema の外の版の claude はここで止める。"""
    items = reply.get("findings")
    if not isinstance(items, list):
        raise ReaderShape("findings が配列でない: %r" % str(reply)[:150])
    found = {kind: [] for kind in KINDS}
    for item in items:
        if not (isinstance(item, dict) and item.get("kind") in kinds and isinstance(item.get("text"), str)
                and item["text"].strip() and item.get("cause") in (None, *CAUSES)
                and isinstance(item.get("carried", False), bool) and isinstance(item.get("sure", False), bool)
                and isinstance(item.get("quotes", []), list) and all(isinstance(q, str) and q for q in item.get("quotes", []))):
            raise ReaderShape("指摘の形が違う: %r" % str(item)[:150])
        if item["kind"] in STOP_KINDS and retracted(item["text"]):
            found["question"].append({"text": "(読み手が取り消した%s) %s" % (KINDS[item["kind"]], item["text"].strip()),
                                      "cause": None, "carried": item.get("carried", False), "sure": False, "quotes": []})
            continue
        found[item["kind"]].append({"text": item["text"].strip(), "cause": item.get("cause"),
                                    "carried": item.get("carried", False), "sure": item.get("sure", False),
                                    "quotes": item.get("quotes", [])})
    return found


def demote(found, keeps, label):
    """止める種類の指摘のうち keeps(指摘 → bool)が偽の物を、label を頭に付けて疑問に移す(止めずに書き手へ返す)。
    keeps は指摘ごとに並びの順で 1 度だけ呼ぶ(carried_only は残りの数を数えながら決める)。"""
    for kind in STOP_KINDS:
        kept, moved = [], []
        for item in found[kind]:
            (kept if keeps(item) else moved).append(item)
        found[kind] = kept
        found["question"] += [dict(item, text="(%s) %s" % (label, finding_line(kind, item)), cause=None, carried=False)
                              for item in moved]
    return found


# 投稿の前の検査で、読み手が詰まりの根拠に引いた字(quotes)が本文に無い指摘は止めない。同じ本文が次の回には通る、読み手の揺れだった
# (gates/docs/coldread-stop-cost-2026-10-29.md の型 D。持ち主 2026-10-31 に採った)。引いた字の在る・無いは、空白を除いて比べ、
# 頭と終わりの括弧と、途中を省いた「…」は外して比べる(読み手の写し方の癖で、正しい指摘を落とさない向きに倒す)。quotes の無い指摘は今までどおり止める。
# 画面を添えて読んだ回は、画面(題・元の指摘など)の字を引いた詰まりも在る物として比べる。求めること・急ぐかの詰まり(cause の ask)は、
# 本文に書かれていない事への詰まりで写す字が無いので、引いた字では移さない
MISQUOTED_NOTE = "止めない。読み手が引いた字が本文に無い"
_QUOTE_EDGE = "「」『』\"'“”‘’"


def _squash(text):
    return re.sub(r"\s+", "", text)


def quote_parts(item):
    """指摘(item)の quotes を、空白を除き、頭と終わりの括弧を外し、途中を省いた「…」で切った字の列(空の切れは除く)。"""
    return [p for quote in item.get("quotes") or []
            for p in (_squash(q).strip(_QUOTE_EDGE) for q in re.split(r"…+|\.{3,}", quote)) if p]


def quoted_in(item, text):
    """指摘(item)の quotes が全部 text に在るか(quotes が無ければ真)。"""
    body = _squash(text)
    return all(p in body for p in quote_parts(item))


# 投稿の書き直しの 2 回目からは、読み手が sure(推測でも埋められず、解けないと言い切った印)を付けた指摘だけで止める。言い切っていない物は
# 止めずに書き手へ返す。2 回目以降の止めの多くは、読み手が自分で「大筋は読めた」と書いた言い回しの引っかかりで、中身は良くならなかった
# (gates/docs/coldread-stop-cost-2026-10-29.md の型 A。持ち主 2026-10-31 に採った)。印は依頼文(FOLLOWUP_NOTE)で頼む。印の無い指摘も
# 言い切っていない物として扱う(読み手の地の文を読まずに、キーで決める。docs/standards/machine-readable-values.md の決まり 3)
UNSURE_NOTE = "止めない。読み手が解けないと言い切っていない"


# 文書の検査(ターンの終わりのローカルの文書と、メインブランチに入れる前の branch-check)では、求めること・急ぐかの詰まり(cause の ask)で
# 止めない。CHANGELOG・設計書・テンプレートのような記録の文書は、読者に何かを求める文書ではない(gates/docs/coldread-stop-cost-2026-10-29.md
# の型 B。持ち主 2026-10-31 に採った)。投稿の前の検査では今までどおり止める
DOC_ASK_NOTE = "止めない。文書の検査は求めること・急ぐかで止めない"


def finding_line(kind, item):
    """指摘 1 件の表示の行(人が読む。機械はこの行を読み直さない)。"""
    return "%s: %s%s%s" % (KINDS[kind], "(前の回) " if item.get("carried") else "",
                           "(%s) " % CAUSES[item["cause"]] if item.get("cause") else "", item["text"])


def finding_lines(found, kind):
    return [finding_line(kind, item) for item in found.get(kind, [])]


def section(head: str, items: list) -> str:
    """見出し付きのセクション。中身が無ければ空文字("".join の側でセクションごと落ちる)。"""
    return head + "\n" + "\n".join(items) if items else ""


# 会話に返す指摘の字数の目安。超える分は項目の切れ目で切り、件数と全文の在り処を添える(標準 docs/standards/agent-output.md の
# 決まり 1・2)。前は止める訳を detail[:1500] で行の途中で切り、何件落としたかも言わなかった。1500 はその頃の切り所
INLINE_MAX = 1500


def clip_sections(parts, limit=INLINE_MAX):
    """(見出し, [項目]) の並びを、section を "\\n\\n" で繋いだ形で、limit 字までに収める。(文, 落とした件数)。
    項目は丸ごと入れるか落とすかで、途中で切らない。並びの先の物(止めている詰まり)を先に入れ、1 件が入らなくなったら
    残りは全部落とす(後ろの短い項目で先の項目を飛ばさない)。最初の 1 件は limit を超えても入れる(0 件では直せない)。"""
    out, used, dropped = [], 0, 0
    for head, items in parts:
        kept = []
        for item in items:
            cost = len(item) + 1 + (0 if kept else len(head) + 2)
            if dropped or (used and used + cost > limit):
                dropped += 1
                continue
            kept.append(item)
            used += cost
        if kept:
            out.append(section(head, kept))
    return "\n\n".join(out), dropped


def allow() -> None:
    sys.exit(0)


def notices():
    """人に知らせる注記(版のずれ・認証のトークンの期限・使用量記録の失敗)。持ち主の画面(owner_note の systemMessage)に出す。
    無ければ空文字。読み手を起動した後で、その出力を出す所でだけ呼ぶ(期限の注記は、呼んだときに今日知らせた物として覚える。
    _expiry_lines)。"""
    return "\n".join(filter(None, (VERSION_NOTE, *_expiry_lines(), *sorted(READER_NOTICES))))


def model_notices():
    """モデルへの理由・文脈に足す注記。notices から版のずれを除いた物。版のずれは持ち主が新しいセッションを開けば済む知らせで、
    モデルが何かをする物ではないので、持ち主の画面にだけ出す(前は止める訳・通した知らせ・ターンの終わりの知らせのたびに足していた。
    標準 docs/standards/agent-output.md の決まり 4。systemMessage を出せない裏の口は _version_once で会話に 1 回だけ足す)。"""
    return "\n".join(filter(None, (*_expiry_lines(), *sorted(READER_NOTICES))))


def owner_note():
    """持ち主の画面に出す注記(フックの出力の systemMessage。モデルの文脈に入る理由・文脈とは別に、人に見える)。
    無ければ {}。版のずれはモデルに言うだけでは持ち主に届かず、古い版の会話が開いたまま検査し続けた
    (2026-10-18 の denies.log に v=0.25.0 と v=0.31.0。標準 docs/standards/breakage-detection.md の決まり 1・4)。"""
    shown = notices()
    return {"systemMessage": shown} if shown else {}


def deny(reason: str) -> None:
    decide("deny", "\n".join(filter(None, (reason, model_notices()))))


def passed(context):
    """検査に通った投稿の答え。許可(permissionDecision の allow)は返さず、モデルへの知らせ(additionalContext)だけを出して終える。
    allow は権限の確認の画面を飛ばすので、利用者の設定なら確認を求める投稿(許可の規則に無い gh の投稿)まで確認なしで通していた
    (ask・deny の規則は allow でも効く)。このフックの役目は悪い投稿を止めることで、許すことではない。決めを返さなければ、Claude Code は利用者の権限の設定のとおりに進める
    (https://code.claude.com/docs/en/hooks の PreToolUse。permissionDecision は省ける。持ち主 2026-11-01、タスク 76475f)。"""
    print(json.dumps({
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context},
        **owner_note(),
    }, ensure_ascii=False))
    sys.exit(0)


def decide(decision, reason, **extra):
    """PreToolUse の答え(decision・reason と extra の項目)を出して終える。"""
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
            **extra,
        },
        **owner_note(),
    }, ensure_ascii=False))
    sys.exit(0)


CARRY_ONLY_ROUND = 3   # この回からは、前の回から残った詰まり・なぞりだけで止める(2 回目に直しが持ち込んだ物まで見た後)
