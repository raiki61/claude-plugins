#!/usr/bin/env python3
"""review-record.py の語彙の表（正本）と、表だけで決まる述語。

置くのは、記録のフィールドが取れる値・値の性質（阻害要因になるか・持ち越せるか など）・問いの台帳の種類と状態と、
それらの表だけを読んで答えを出す小さな述語（`targets`・`is_open`・`settled_state_errors` など）。記録を読む・落とす（exit 2）・
阻害要因を数える（exit 1）・印字するのは、隣の review_checks.py・review_across.py・review_blockers.py・review_history.py・review_report.py と入口の review-record.py の仕事で、ここは持たない。

語の並びは record_types.py の閉じた型と同じ物で、表の側は語ごとの意味と性質を持つ。型に語を足すと、行の無い表と、書き忘れた分岐が止まる
（表は import の時に record_common の table_rows と require_words が、分岐は mypy が見る）。表の組み立ての失敗は record_common.fail で
記録の不正（2）に倒れる（理由は record_common.py の冒頭）。
"""
import typing
from collections.abc import Iterable, Mapping, Sequence

from record_common import require_words, table_rows
from record_types import (
    Disposition, MaterialName, MaterialReply, MaterialStatus, Question, QuestionKind, QuestionStatus, ReviewName, ReviewStatus, Round, Unit, UnitKey,
    UnitLabel, WorktreeStatus,
)


# 明示返答を要求する素材。ここが正本で、手順書は列挙を持たない。
# **P1 の観点だけでなく、P0 の各段のうち他に検査経路を持たないものも含める**——
# 手順書に「報告しろ」と書くだけでは、writer が省略しても誰も気づかない（④注記）。
# フィールドを要求すれば欠落が exit 2 になる（③仕組み）。P0-3（前提の実測）と P0-4（目的テキスト）は
# 既に別の検査経路を持つので入れない: 前者は R2 が所与として理想解を導くことで露見し、
# 後者は grader のレビューと `unverifiable` の分岐がある。
MATERIALS: tuple[MaterialName, ...] = (
    "base_determination",  # BASE をどの規則で決めたか（P0-1）
    "local_checks",  # CI のテスト・lint のローカル実行（P0-2）
    "parallel_pr",  # 並行 PR 衝突チェック（P0-5）
    "prior_decisions",  # 先行議論の突合（P0-6）——決着済み論点の蒸し返し防止
    "local_review",  # 局所レビュー（公式 skill）
    "consistency",
    "bypass",  # 標準機構の迂回
    "hygiene",  # コード衛生（文脈遮断）
    "external_standards",  # 外部標準照合＋インストール済みの依存
    "procedure_trace",  # 手順トレース
    "gate_efficacy",  # 新設ゲートの赤の確認
    "test_double_fidelity",  # 代役の忠実性
    "main_path_observation",  # 主経路の実行観測
    "provenance",  # 根拠の出所検査
    "fix_closure",  # 修正の閉鎖実証（P3）——直したと書くだけでなく閉じたことを確かめたか
)
require_words("素材", MATERIALS, typing.get_args(MaterialName))

# 素材の状態と、その状態で追加に要求するフィールド。
# **属性は行に持つ。** 以前は「収束を妨げるか」「持ち越しの元になれるか」「どの俯瞰で使えるか」を
# 表の外の 5 本のリストで持っていた。**リストへの追記を忘れると、その状態は黙って緩む側に倒れる**
# ——実測: 状態を 1 つ足して「妨げる」リストへの追記だけ忘れた版で、記録に「主経路は外部都合で
# 動かせない」と書いてあるのに「阻害要因は無い」と出て exit 0 になり、検査 529 件も全部通った。
# 行に持てば、**属性の書き忘れを mypy が止め、起動しても namedtuple の生成が必ず落ちる**
# （記録がその状態を使うまで待たない）。同じ形の直しは問いの種類の表で 1 度効いている。
class Rule(typing.NamedTuple):
    """素材の状態 1 つの性質"""
    fields: tuple[str, ...]  # 追加に要求するフィールド
    blocks: bool  # 収束を妨げるか
    carryable: bool  # 次の周の持ち越しの元になれるか


# 「やらなかった」を 3 値に割ってあるのが要点——散文だと awaiting_human（手順どおりの停止）と
# not_run（逸脱）が同じ「未実施」に潰れ、さらに not_applicable にまで化ける。
# not_applicable は持ち越しでなく not_applicable と書く（条件に当たらないのは今ラウンドの
# 事実で、前ラウンドの判定の流用ではない）。
STATUS: dict[MaterialStatus, Rule] = table_rows("素材の状態", typing.get_args(MaterialStatus), lambda: {
    "found": Rule(("count", "detail"), blocks=False, carryable=True),
    # 今ラウンドに見たが無かった（何を見たかを要求する）。
    "clean": Rule(("checked",), blocks=False, carryable=True),
    # 前ラウンドの判定を流用した。**`clean` と分ける**——`clean` は「今回見た」で、
    # 持ち越しを `clean` に入れると最後に実際に見たラウンドが誰にも見えなくなる
    # （実例: 持ち越しを `clean` で書いた記録が 3 素材あった）。
    "carried_over": Rule(("from_round", "reason"), blocks=False, carryable=True),
    "not_applicable": Rule(("reason",), blocks=False, carryable=False),
    "awaiting_human": Rule(("reason",), blocks=True, carryable=False),  # 人の起動待ちで止まっている（blocks=True なので黙らない）
    "not_run": Rule(("reason",), blocks=True, carryable=False),  # やるべきだったが飛ばした（blocks=True なので黙らない）
})

# P1 の局所レビュー全体の前後で取る作業ツリーの突合（手順書 references/p1-materials.md の「局所」の項）。**素材と別のフィールドに
# 持つ**——素材の状態の carried_over（前の周の判定の流用）と not_applicable（条件に当たらない）はこの突合に無い。P1 は毎周
# grader を走らせ直し、指摘だけ返すはずの役がファイルを書き換えて戻し忘れることがあるので、前の周の一致は今の周の一致を何も言わない。
# doctor の記録の mod_check と同じ役目で、差が出て戻したときは何を戻したかを残させる
# （戻した事実が記録に無いと、P2 が汚れた作業ツリーを見た素材を読んだかどうかが後から追えない）。
# 前後で取る 3 つ（手順書が正本。検証器の案内の文はここを読む——診断と阻害要因の行に別々に書くと片方だけ直る）
WORKTREE_COMMANDS = "git status --short・git stash list・git diff --shortstat <BASE>"


class WRule(typing.NamedTuple):
    """作業ツリーの突合の状態 1 つの性質（意味は Rule の同じ名前の属性と同じ）"""
    fields: tuple[str, ...]
    blocks: bool


WORKTREE_CHECK: dict[WorktreeStatus, WRule] = table_rows("作業ツリーの突合", typing.get_args(WorktreeStatus), lambda: {
    "match": WRule((), blocks=False),  # 前後が一致した
    "restored": WRule(("restored",), blocks=False),  # 差が出たので戻した（何を戻したか・分かればどの役が書いたか）
    "not_run": WRule(("reason",), blocks=True),  # 取らなかった（blocks=True なので黙らない）
})

# 暴走ガード: 総ラウンドの上限（手順書 references/stop.md の「収束以外で止まるのは 3 つだけ」の ③。連続 2 ラウンドと同じ
# カウンタ＝記録の round）。この周を終えて阻害要因が残っていれば、止める合図（--json の stop の "round_limit"）を出す。
# **上限を越えた周の記録は不正にしない**——記録は読めて事実どおりで、直して済む物ではない（exit 2 は記録を直せば済む
# 状態だけに使う）。人が続けると決めた周もこの形になるので、止めず続けたことは止める合図と知らせの文で見せる。
RUNAWAY_ROUNDS = 5

# P-R の俯瞰。収束条件の半分がここに載る。以前は「人が見る」として記録の外に置いていたが、
# それは手順書自身が禁じる形——書いてあるだけの約束は writer が省略しても誰も気づかない。
REVIEWS: tuple[ReviewName, ...] = ("R1", "R2", "R3", "R4")
require_words("俯瞰", REVIEWS, typing.get_args(ReviewName))


class RRule(typing.NamedTuple):
    """俯瞰の判定 1 つの性質（fields・blocks・carryable の意味は Rule と同じ）"""
    fields: tuple[str, ...]
    blocks: bool
    carryable: bool
    # この判定を使える俯瞰。R1 / R2 は第 1 ラウンドで必ず走り以降は再発火条件で回る、R3 / R4 は P-R でのみ走る
    # ——「条件に当たらない」の意味が役ごとに違うので値を絞る
    only_for: tuple[ReviewName, ...]


# **`carryable` に `unverifiable` / `premise-invalid` を入れるな**——blockers() はその回の
# status しか見ないので、1 度持ち越した時点で人に諮る義務が阻害要因から消え、2 ラウンド目に
# exit 0 が出る（実測: round 1 を unverifiable、round 2・3 を carried_over(from_round=1) にした
# 記録で「阻害要因は、今ラウンドにも前ラウンドにも無い」）。諮る義務が続く限り、同じ値を
# そのラウンドにもう一度書けばよい（それが「今も諮っている」の正直な記録である）。
REVIEW_STATUS: dict[ReviewStatus, RRule] = table_rows("俯瞰の判定", typing.get_args(ReviewStatus), lambda: {
    "pass": RRule(("reason",), blocks=False, carryable=True, only_for=REVIEWS),
    "redesign-needed": RRule(("reason",), blocks=True, carryable=False, only_for=REVIEWS),
    # 独立に確かめられない——収束でも再設計でもなく人へ。
    "unverifiable": RRule(("reason",), blocks=True, carryable=False, only_for=REVIEWS),
    # R2 だけ。解くべき問いが立っていない——judge が根拠を検算してから人へ。
    "premise-invalid": RRule(("reason",), blocks=True, carryable=False, only_for=("R2",)),
    "carried_over": RRule(("from_round", "reason"), blocks=False, carryable=True, only_for=("R1", "R2")),
    # R3 / R4 だけ。[block] が残り P-R に到達していない。
    "not_applicable": RRule(("reason",), blocks=False, carryable=False, only_for=("R3", "R4")),
    "not_run": RRule(("reason",), blocks=True, carryable=False, only_for=REVIEWS),  # やるべきだったが飛ばした
})
# 収束を宣言せずユーザーに諮る値 → それを載せる台帳の種類。同じ対応が集合・順方向・逆方向の
# 3 表現に散っていると、逆向きだけ直し忘れたときに落ちない穴になる（表 1 つに畳む）。
KIND_FOR_REVIEW_STATUS: dict[ReviewStatus, QuestionKind] = {"unverifiable": "unverifiable", "premise-invalid": "premise"}
REVIEW_STATUS_FOR_KIND = {k: s for s, k in KIND_FOR_REVIEW_STATUS.items()}
# 逆引きは値が重複すると**後勝ちで黙って 1 件に潰れる**。今は 1:1 なので壊れていないが、
# 潰れた側の status は台帳の縛りから外れ、しかも何も鳴らない。生成の直後に長さで落とす。
assert len(REVIEW_STATUS_FOR_KIND) == len(KIND_FOR_REVIEW_STATUS), \
    "KIND_FOR_REVIEW_STATUS の値が重複している（逆引きが後勝ちで潰れる）"
# 阻害要因として数える（exit 1）が、見出しを分ける。上の表で blocks=True になっていることが
# 前提で、両方が要る——blocks が行を出し、ここが見出しを選ぶ。
REVIEW_TO_HUMAN = tuple(KIND_FOR_REVIEW_STATUS)
assert all(REVIEW_STATUS[st].blocks for st in REVIEW_TO_HUMAN), \
    "人に諮る値が blocks=False になっている（阻害要因の行が出ない）"

# nit / question / info は**意図的に**阻害要因にしない。ここを塞ぐと、受容して
# 再修正を止めるという連鎖の断ち方が使えなくなる。
LABELS: tuple[UnitLabel, ...] = ("block", "suggest", "nit", "question", "info")
require_words("ラベル", LABELS, typing.get_args(UnitLabel))
DISPOSITIONS: tuple[Disposition, ...] = typing.get_args(Disposition)   # suggest のユニットの処置

# 種類 → (origin の域, その種類で追加に要求するフィールド)。**域を表の中に持つ**のが要点——
# 以前は域を ORIGIN_UNIT / ORIGIN_MATERIAL / ORIGIN_REVIEW の 3 タプルに分けて if/elif で
# 振り分けていたが、3 本が全種類を覆っているかを誰も検査しておらず、覆いが崩れたときの
# 倒れ方が「制限なし」ではなく**全検査を素通り**（origin の型も実在も NO_OPEN_ORIGIN も
# 一度に外れる）だった。実測: thrash が 3 本のどこにも属さず、origin に何を書いても通り、
# 帰属と stuck の縛りを同時に外せた。表なら、種類を足して域を書き忘れた時点で mypy が止め、起動しても落ちる。
# 域: unit=units の key ／ material=素材名 ／ review=R1〜R4 ／ none=出どころを持たない。
OriginDomain = typing.Literal["unit", "material", "review", "none"]


class Kind(typing.NamedTuple):
    """問いの種類 1 つの性質"""
    domain: OriginDomain
    fields: tuple[str, ...]  # 追加に要求するフィールド


QUESTION_KINDS: dict[QuestionKind, Kind] = table_rows("問いの種類", typing.get_args(QuestionKind), lambda: {
    # 設計の岐路——処方が機構の新設・共有面の拡大に及び、候補が複数で、世界の解（標準仕様・著名 OSS の定番）を当たっても
    # 決まらない（手順書 P2「処方の列挙」・REVIEW.md「処方の最小性」）。世界の解で決まるなら岐路ではなく処方として採る。
    # 選択肢は 2 つ以上、帰結まで書く。零処方（取り下げ・既存の機構 1 つ）が落ちる理由は reason に
    "fork": Kind("unit", ("options",)),
    # 修正が露呈させた既存の欠陥で、凍結した目的の外。別 PR に積むかを人が決める。
    # 露呈の回収は既定のまま（REVIEW.md「別 Issue への先送りを既定にするな」）で、これは例外の申請
    "split": Kind("unit", ()),
    # 同じ指摘が新証拠なく再燃し、原因がコードでなく観点の誤発火。REVIEW.md のどの観点かを reason に書く
    "rule": Kind("unit", ()),
    # 処方の誤りか設計の問題か（発火の条件と要求は stuck_unlisted が持つ）
    "stuck": Kind("unit", ()),
    # 新規 [block] が出続けて収束に向かわない。件数の推移で見えるもので、特定のユニットに紐づかない
    "thrash": Kind("none", ()),
    # R2 が premise-invalid。別 context の judge が仮定を実態で検算したかが再審の中身
    "premise": Kind("review", ()),
    # R が独立に確かめる材料を取れない
    "unverifiable": Kind("review", ()),
    # 素材が awaiting_human（未観測・打ち切られた一覧・洗えなかった決定記録・走らせられない CI）
    "awaiting": Kind("material", ()),
    # 人が実地で確かめるまで決まらない（実機・外部の環境・権限の要る操作）で、どの素材も awaiting_human でない。周を止めず、最終報告の
    # 冒頭に載る。**素材を出どころにしない人の確かめ**で、素材のフィールドを借りるな。awaiting しか無かった頃、判定者は「Windows の実機で
    # 試していない」の出どころに近い素材（CI のフィールド）を借り、CI を再実行する後の工程が毎周そのフィールドを clean で上書きして、周の最後の
    # 検証で弾かれた（実走の申し送り: 5 周で 8 回の手の書き戻し）。人の承認を機械の検査と別のフィールドで持つのは
    # GitHub Actions の environment の required reviewers（status check と別の保護規則）と同じ形
    "field": Kind("none", ()),
})
ORIGIN_NOTE: dict[OriginDomain, str] = {"unit": "origin は当該ユニットの key", "material": "origin は素材名",
                                         "review": "origin は R1〜R4", "none": "origin も depends も持てない"}
require_words("出どころの域", ORIGIN_NOTE, typing.get_args(OriginDomain))

# **書けるフィールドを閉じる。** `depends` を `depend` と書くと、帰属も実在検査も開き禁止も**全部
# 黙って効かなくなる**（実測。exit 1 で素通りした）。**知らないフィールドは落とす**——
# 綴り違いが黙って無効になる側でなく、書いた本人に返る側へ倒す。
QUESTION_FIELDS = ("key", "kind", "status", "reason", "resolution", "options", "depends", "origin")
UNIT_FIELDS = ("key", "label", "disposition", "reason", "reopen_evidence")


def origin_not_awaiting(q: Question, origin: MaterialReply) -> bool:
    """素材を出どころにする問いが未決なのに、その素材の返答 `origin` が今 awaiting_human でないか"""
    return q["status"] in ASKING and origin["status"] != "awaiting_human"


# **状態は 2 軸である**——「決着したか」と「出どころの欠陥がまだ記録に開いて残っているか」。
# 1 つの平坦な値に潰していたとき、**判断も処方も付いた問いを「保留」と書き続けるほか無かった**
# （review_across.stuck_unlisted が未決の記載を要求し、P3 は「見つけた周の記録は直していても判定どおり
# 書け」と要求するので、同じ周に必ず衝突する）。その結果 `held` が帰属に乗り、決着済みしか
# 残らない周に「答え無しに進める仕事は無い——ここで止めて聞け」が偽で出て、最終報告の冒頭
# （人が決めること）にも決着済みが並んだ。**2 軸目はフィールドにせず記録から判定する**——書き手の
# 自己申告にすると、また 1 つ書くだけで縛りが外れる。
QUESTION_STATUS: dict[QuestionStatus, tuple[str, ...]] = {
    "held": (),
    # 決着済みなので帰属にも「人が決めること」にも乗らないが、台帳からは降りない（下の TRACKED）。
    "decided": ("resolution",),
    # 何を根拠に決めてよいか（答えた材料か、零処方が落ちない／目的の内側／実測で優越のいずれかの
    # 規律）は手順書 P2「履歴との突合」が正本。
    "resolved": ("resolution",),
    "escalate": (),
}
require_words("問いの状態", QUESTION_STATUS, typing.get_args(QuestionStatus))

# 状態の意味:
# - held: 未決——次の周の judge が再審する（fork で出どころの [block] を待たせられるのは 1 周だけ）
# - decided: ループが決めたが、出どころの欠陥がまだ開いている
# - resolved: ループが決め、出どころも閉じた——次の周の台帳から落としてよい
# - escalate: 再審の結果、人でないと決められない（好み・方針・可逆性の低い合意・目的の書き換え）
# 状態を人に見せる短い語（検証器が出す問いの台帳の行の印）。鍵は QUESTION_STATUS と同じで、足し忘れはインポート時に落ちる
QUESTION_STATUS_LABEL: dict[QuestionStatus, str] = {"held": "未決", "escalate": "人へ", "decided": "ループが決めた（欠陥は残存）", "resolved": "ループが決めた"}
require_words("問いの状態の表示", QUESTION_STATUS_LABEL, QUESTION_STATUS)

# 決着した状態＝ `resolution`（何をどう決めたか）を要求する状態。**2 語を手で並べない**
# ——状態を足した周に、その 1 値だけ「決着した問い」の一覧から静かに漏れる。
DECIDED_STATUS = tuple(k for k, extra in QUESTION_STATUS.items() if "resolution" in extra)
# split / rule は [block] と do-now のユニットに付けられない——人に聞く前に直す義務が消えると
# 逃げ道になる。fork / stuck は [block] に付く。**問いは阻害要因を消さない**——当のユニットは
# [block] のまま阻害要因に数え、「保留の問いに帰属」の印が付くだけ。答えが出るまで収束しない。
# **origin だけでなく depends にも当てる**——帰属の入口は 2 つで、片方だけ塞ぐと開いた [block]
# を depends に書くだけで同じ逃げ道が通る（実測で再現した）。
NO_OPEN_ORIGIN: tuple[QuestionKind, ...] = ("split", "rule")
# **まだ人に聞く気がある**（帰属・「聞く時」・最終報告の冒頭はこれで絞る）。`decided` を
# 入れるな——決着済みが「あなたが決めること」として報告の冒頭に並ぶ。
ASKING: tuple[QuestionStatus, ...] = ("held", "escalate")
# **台帳から降りていない**（連続性・出どころの実在・stuck の振り分け・R1 の再発火はこれ）。
# `resolved` を入れるな——1 件置くだけで stuck の振り分け要求が永久に黙った（実測）。
# `decided` を入れないと、判断の付いた問いを `held` と書くほか無くなる（上の 2 軸）。
TRACKED: tuple[QuestionStatus, ...] = ("held", "escalate", "decided")
# 数で埋めるフィールド。**フィールドの名前で持つ**——「整数なら空でない」と型だけで免除すると、文を要求する
# フィールドに `0` を書けてしまい、`素材 'x' が未実施: 0` のような診断が出る（実測）。`count: 0` は
# 「見たが 0 件」で正当、`from_round: 0` は範囲外で validate_carry が別の診断を出す。
NUMERIC_FIELDS = ("count", "from_round")


class Target(typing.NamedTuple):
    """問いが指す出どころ 1 つ"""
    field: typing.Literal["origin", "depends"]
    domain: OriginDomain
    value: str


def targets(q: Question) -> list[Target]:
    """この問いが指す出どころ全部を **(フィールド名, 域, 値)** の組 Target で返す。**帰属・実在検査・開き禁止・
    stuck の振り分けの 4 箇所が必ず同じ集合を見る**ための 1 本。以前は 3 箇所が別々に走査していて、`depends` を足した
    修正が 2 箇所にしか当たらず、残った 1 箇所（帰属）から同じ逃げ道がそのまま通った——
    しかもその修正は「不変条件を共有する箇所を先に全部挙げた」と書いていた（実測で再現）。
    入口が増えたときに 1 箇所だけ直し忘れる形を、走査を 1 本にして構造で消す。

    **値だけでなく域を返す。** 出どころの名前空間は 4 つ（units の key ／素材名 ／R 名 ／
    無し）在るのに、以前は平坦な文字列の集合で突き合わせていた。unit の key をリテラル
    `"R2"` にすると、別の域の問いがそのユニットを指したことになり、3 ラウンド続いた [block]
    の振り分け要求を黙らせられた。**名前を禁じるのでなく、域を持ち回って組で照合する**——
    禁じる形は、禁じる集合（素材名・R 名）が増えるたびに過去の記録の意味が変わる。

    消費者は 4 つで、**`stuck_unlisted` の `listed` だけは `origin` かつ域が unit のものに
    絞る**——stuck の振り分けた跡は「その問いがそのユニットを出どころとして立っている」
    ことで、`depends`（答え待ちで手が止まるユニット）では成立しないから。"""
    domain = QUESTION_KINDS[q["kind"]].domain
    out = [Target("origin", domain, q["origin"])] if "origin" in q else []
    # **`depends` は域に依らずユニットの key**（手順書 P2「履歴との突合」が正本）。問いの
    # key でも素材名でもない——ここを域と同じに扱うと、綴り違いが黙って無効になる。
    out.extend(Target("depends", "unit", d) for d in q.get("depends", []))
    return out


def is_open(u: Unit) -> bool:
    """今の周で直す義務の在るユニットか"""
    match u["label"]:
        case "block":
            return True
        case "suggest":
            return u.get("disposition") == "do-now"
        case "nit" | "question" | "info":
            return False
        case never:
            typing.assert_never(never)


def origin_unit(q: Question, units: Mapping[UnitKey, Unit]) -> Unit | None:
    """問いの出どころのユニット。出どころがユニットでない種類か、`units` に無いなら None"""
    if QUESTION_KINDS[q["kind"]].domain != "unit" or "origin" not in q:
        return None
    return units.get(UnitKey(q["origin"]))


# **判定役が書くフィールド（units と questions）だけで決まる規則は、違反の文の一覧を返す述語にして置く。** 検証器は周の最後に
# 1 度だけ当たるので、式が関数の本文に埋まっていると、読む側（2026-12-06 に消した graphloops の rules）が判定の受け付け（役に返させ直せる時点）で
# 同じ規則を当てられず、判定のノードを済ませた後の記録の段で初めて止まった（実測 2026-09-24 の stuck_unlisted）。
# 判定の時点で当てる述語の一覧（JUDGE_TIME_RULES）と当てない規則の理由の表（FAIL_LAYERS）は、読む側の graphloops の rules と
# pytest を 2026-12-06 に消したので外した（読む者の無い表は 2 つ目の正本として腐る）。述語の形は残す。
def settled_state_errors(q: Question, units: Mapping[UnitKey, Unit]) -> list[str]:
    """決着した問い（decided / resolved）の状態が、出どころのユニットがまだ開いているかと食い違っていないか。
    2 軸目（出どころの欠陥が開いて残っているか）はフィールドにせず記録から判定する（QUESTION_STATUS の注記）——書き手の申告に
    任せると、resolved を 1 件置いて stuck の振り分け要求を黙らせる形（実測で再現した穴）がそのまま戻る"""
    unit = origin_unit(q, units)
    if unit is None:
        return []
    match q["status"]:
        case "held" | "escalate":
            return []
        case "resolved":
            return ["出どころが [block] / do-now のまま resolved（決着したが欠陥が"
                    "残っているなら decided。resolved は出どころも閉じた問いだけ）"] if is_open(unit) else []
        case "decided":
            return [] if is_open(unit) else ["出どころが閉じているのに decided（欠陥が記録から消えたなら"
                                             "resolved にして、次の周の台帳から降ろせ）"]
        case never:
            typing.assert_never(never)


class Deferred(typing.NamedTuple):
    """defer 台帳の 1 件（台帳は key → この値）"""
    reason: object
    at: int  # defer と確定した周


Ledger = Mapping[UnitKey, Deferred]   # defer 台帳


def reopened_without_evidence(units: Iterable[Unit], ledger: Ledger) -> list[str]:
    """前の周までに defer と確定したキー（`ledger`）が、新しい根拠（reopen_evidence）なしに
    [block] / do-now へ戻っていないか"""
    out = []
    for u in units:
        if u["key"] in ledger and is_open(u) and not u.get("reopen_evidence"):
            deferred = ledger[u["key"]]
            out.append(f"既受容（defer）のキーが再び {u['label']} になったが "
                       f"reopen_evidence が無い: {u['key']}（round {deferred.at} の defer 理由: {deferred.reason}）")
    return out


def dropped_questions(prev_questions: Iterable[Question], questions: Sequence[Question]) -> list[str]:
    """前の周に台帳から降りていなかった問い（TRACKED）が、今の周の台帳から黙って消えていないか"""
    now_q = {q["key"] for q in questions}
    return [f"前ラウンドの問い（{q['status']}）が今ラウンドの台帳に"
            f"無い: {q['key']}（再審して held / resolved / escalate のどれかで書け）"
            for q in prev_questions if q["status"] in TRACKED and q["key"] not in now_q]


def ledger_shape(rec: Round) -> set[tuple[object, ...]]:
    """未決の問いの中身（`reason` を除く）。R1 の再発火条件に使う——**中身が同じ周だけが
    監査を持ち越せる**。`reason` を外すのは、書き足しただけの周で毎回再発火させないため。"""
    return {
        (q["key"], q["kind"], q.get("origin"), tuple(q.get("depends", [])),
         q["status"], tuple(q.get("options", [])))
        for q in rec["questions"] if q["status"] in TRACKED
    }
