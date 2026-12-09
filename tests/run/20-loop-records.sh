# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- convergence-loops の記録の検証器 research-record.py・doctor-record.py・firstread-record.py と、review-loop の手順書と comment-ratio.sh ----
echo "research-record.py"
RR="$CL/scripts/research-record.py"
RR_EX="$CL/templates/research-record.example.json"

expect_output 0 "これは品質・飽和の宣言ではない" "阻害なしを品質・飽和と名乗らない" \
    "$PY_BIN" "$RR" "$RR_EX"

# 記録の一部を壊した JSON をまとめて 1 プロセスで書き出す。束ねてよいのは素材の生成だけで、検査はケースごとに分けたままにする
# （合否が個別に報告されることが要件で、束ねると失敗の切り分けができなくなる。生成を 1 ケース 1 プロセスにすると Python の起動の費用が積もる）。
"$PY_BIN" - "$ROOT" "$WORK" <<'PY' || { echo "  FAIL 壊した研究記録を作れない"; fail=1; }
import json, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# 手書きの deep copy を 1 本に寄せる。`copy.deepcopy` でなく JSON 往復にするのは、JSON にできない値が混ざったら
# 複製の時点で TypeError で止めるため（deepcopy は通してしまい、書き出しの段で初めて落ちる）。
def clone(x):
    return json.loads(json.dumps(x))
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
base = json.loads((root / "convergence-loops" / "templates/research-record.example.json").read_text(encoding="utf-8"))

NOT_RUN = {"status": "not_run", "reason": "収束しないまま報告の仕上げに来た"}


def all_unloaded(r):
    for c in r["claims"]:
        c["load_bearing"] = False
    r["process"]["unrefuted_load_bearing"] = []
    r["process"].pop("reason", None)


def before_claims(r, gaps, outcome="stopped"):
    """主張とクラスタを作る工程より前に止まった記録。空のフィールドを gaps（フィールド → 理由）で申告する"""
    r.update(claims=[], clusters=[], sampling={"status": "not_applicable", "reason": "主張が無い"})
    r["process"].update(unrefuted_load_bearing=[], stopped_gaps=gaps)
    r["process"].pop("reason", None)
    r["convergence"].update(outcome=outcome, stopped_reason="照合の前に止めた")


GAPS = {"claims": "照合の前に止めた", "clusters": "照合の前に止めた"}


MUT = {
    # 記録の不正（exit 2）
    "rr-drop-claims": lambda r: r.pop("claims"),
    "rr-bad-verdict": lambda r: r["claims"][0].update(verdict="たぶん確証"),
    "rr-conf-without-conditions": lambda r: r["claims"][0].pop("conditions"),
    # 入れてあるのに空のフィールドは、無いと別の診断で落ちる（無いと言うと、書き手が足す先を探す）
    "rr-conf-empty-conditions": lambda r: r["claims"][0].update(conditions=""),
    "rr-count-mismatch": lambda r: r["clusters"][0].update(claims_submitted=3),
    "rr-corrections-gap": lambda r: r.update(
        corrections=[{"no": 7, "text": "a"}, {"no": 9, "text": "b"}]
    ),
    "rr-corrections-bool": lambda r: r["corrections"][0].update(no=True),
    "rr-undeclared-unrefuted": lambda r: r["process"].update(unrefuted_load_bearing=[]),
    "rr-na-without-reason": lambda r: r.update(sampling={"status": "not_applicable"}),
    "rr-number-without-source": lambda r: r["numbers"][0].pop("source"),
    "rr-origin-missing": lambda r: r["constraints"][0].pop("origin"),
    "rr-heavy-without-cartographer": lambda r: r.update(thickness="heavy"),
    "rr-stopped-without-reason": lambda r: r["convergence"].update(outcome="stopped"),
    "rr-load-zero-undeclared": all_unloaded,
    "rr-decisions-empty": lambda r: r.update(
        decisions={"decide_now": [], "poc": [], "human_only": []}
    ),
    # 個別の検査を通り抜け、末尾の例外境界だけが受け止めるもの
    "rr-unhashable-declared": lambda r: r["process"].update(unrefuted_load_bearing=[["L2"]]),
    # 発行の阻害（exit 1）——記録としては正しいが、収束を名乗ったまま出してはいけない状態
    "rr-overturned": lambda r: r["sampling"].update(overturned=1),
    "rr-rederiver-fail": lambda r: r["gates"]["rederiver"].update(verdict="redesign-needed"),
    "rr-unrefuted-disagreement": lambda r: r["claims"][1].update(verdict="contradicted"),
    "rr-coldreader-fail": lambda r: r["gates"]["cold_reader"].update(
        rounds=[
            {"verdict": "redesign-needed", "findings": 8},
            {"verdict": "redesign-needed", "findings": 7},
        ]
    ),
    # 停止（未収束）の正直な申告は発行できる（exit 0）——収束の偽装だけを塞ぐ
    "rr-stopped-ok": lambda r: (
        r["gates"]["rederiver"].update(verdict="unverifiable"),
        r["convergence"].update(
            outcome="stopped", stopped_reason="独立出典が取れず rederiver が unverifiable"
        ),
    ),
    # 一度も走らずに止まった必須のゲートは not_run と理由で書ける（exit 0）。受けるのは止まった記録の必須のゲートだけ
    "rr-stopped-not-run-ok": lambda r: (
        r["gates"].update(cold_reader=dict(NOT_RUN)),
        r["convergence"].update(outcome="stopped", stopped_reason="上限に達した"),
    ),
    "rr-converged-not-run": lambda r: r["gates"].update(cold_reader=dict(NOT_RUN)),
    "rr-not-run-without-reason": lambda r: (
        r["gates"].update(cold_reader={"status": "not_run"}),
        r["convergence"].update(outcome="stopped", stopped_reason="上限に達した"),
    ),
    "rr-not-run-unrequired": lambda r: (
        r["gates"].update(cartographer=dict(NOT_RUN)),
        r["convergence"].update(outcome="stopped", stopped_reason="上限に達した"),
    ),
    # outcome の語彙は not_run の腕より先に確かめる（語彙外の outcome を「収束を名乗る」と読み違えない）
    # 空のフィールドの申告（process.stopped_gaps）も not_run と同じ線: 止まった記録でだけ、理由つきで、本当に空のフィールドだけ受ける
    "rr-stopped-gaps-ok": lambda r: before_claims(r, dict(GAPS)),
    "rr-converged-gaps": lambda r: before_claims(r, dict(GAPS), outcome="converged"),
    "rr-gaps-rotten": lambda r: before_claims(r, dict(GAPS, question="まだ書いていない")),
    "rr-gaps-unknown-field": lambda r: before_claims(r, dict(GAPS, terms="無かった")),
    "rr-stopped-empty-undeclared": lambda r: before_claims(r, {"clusters": "照合の前に止めた"}),
    "rr-outcome-unknown-with-not-run": lambda r: (
        r["gates"].update(cold_reader=dict(NOT_RUN)),
        r["convergence"].update(outcome="done"),
    ),
    # 結末の決まっていない記録（主張もクラスタも作りかけ）は、作りかけのフィールドより先に結末の不正で落ちる
    "rr-outcome-undecided-midway": lambda r: (
        r.update(claims=[], clusters=[]),
        r["convergence"].update(outcome=None),
    ),
    # convergence とゲートの形の検査。形が崩れた記録を末尾の例外境界（想定外の例外）に落とさず、名指しで落とす
    "rr-convergence-not-object": lambda r: r.update(convergence=[]),
    "rr-rounds-total-zero": lambda r: r["convergence"].update(rounds_total=0),
    "rr-consecutive-zero-missing": lambda r: r["convergence"].pop("consecutive_zero"),
    "rr-gate-not-object": lambda r: r["gates"].update(rederiver="pass"),
    # ゲートと抜き取りの中のフィールドが無いときは、無いと言う（値の誤りと別の診断）
    "rr-gate-without-reason": lambda r: r["gates"]["rederiver"].pop("reason"),
    "rr-coldreader-without-rounds": lambda r: r["gates"]["cold_reader"].pop("rounds"),
    "rr-sampling-without-overturned": lambda r: r["sampling"].pop("overturned"),
}
for name, mutate in MUT.items():
    rec = clone((base))
    mutate(rec)
    (work / f"{name}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
# 深いネストの JSON（json モジュールが JSONDecodeError 以外を投げる例）。研究記録と診断記録の両方の検査が読む
(work / "deep.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
PY

# 記録の不正（exit 2）。終了コードだけでなく期待の文言まで見る（終了 2 になる経路が別の不正でも緑になるのを防ぐ）。
while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 2 "$msg" "不正な研究記録は 1 と区別して落ちる: $m" "$PY_BIN" "$RR" "$WORK/$m.json"
done <<'CASES'
rr-drop-claims|必須のフィールド 'claims' が無い
rr-bad-verdict|verdict が不正
rr-conf-without-conditions|'conditions' が無い
rr-conf-empty-conditions|'conditions' が空か文字列でない: ''
rr-count-mismatch|判定の欠落を「なし」と読むな
rr-corrections-gap|連番でない
rr-corrections-bool|'no' が 1 以上の整数でない
rr-undeclared-unrefuted|申告も無い
rr-na-without-reason|「該当なし+理由」
rr-number-without-source|'source' が無い
rr-origin-missing|constraints[0]: 'origin' が無い
rr-heavy-without-cartographer|盲点ゼロを名乗るな
rr-stopped-without-reason|'stopped_reason' が無い
rr-load-zero-undeclared|'load_zero_reason' が無い
rr-decisions-empty|3 分類に仕分けろ
rr-unhashable-declared|想定外の例外（TypeError）
rr-converged-not-run|outcome=converged の記録でゲート 'cold_reader' を飛ばしている
rr-not-run-without-reason|'reason' が無い
rr-not-run-unrequired|走らせないゲート 'cartographer' を飛ばしたと名乗っている
rr-outcome-unknown-with-not-run|convergence.outcome が不正
rr-converged-gaps|収束を名乗りながら空のフィールドを申告している
rr-gaps-rotten|空でないフィールドを空と申告している
rr-gaps-unknown-field|process.stopped_gaps は
rr-stopped-empty-undeclared|'claims' が空
rr-outcome-undecided-midway|convergence.outcome が不正: None
rr-convergence-not-object|'convergence' が object でない
rr-rounds-total-zero|convergence: 'rounds_total' が 1 以上の整数でない
rr-consecutive-zero-missing|convergence: 'consecutive_zero' が無い
rr-gate-not-object|gates.rederiver が object でない
rr-gate-without-reason|gates.rederiver: 'reason' が無い
rr-coldreader-without-rounds|gates.cold_reader: 'rounds' が無い
rr-sampling-without-overturned|sampling: 'overturned' が無い
CASES

# 発行の阻害（exit 1）。記録の不正（2）と混ぜない——直すべき対象が違う。
while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 1 "$msg" "発行を妨げる状態は 2 と区別して報せる: $m" "$PY_BIN" "$RR" "$WORK/$m.json"
done <<'CASES'
rr-overturned|飽和ではない
rr-rederiver-fail|収束を名乗っている
rr-unrefuted-disagreement|反証を経ていない
rr-coldreader-fail|cold_reader が pass していない
CASES

expect_output 0 "停止（未収束）の申告つきで発行できる" "非収束の停止は記録を偽らずに出せる" \
    "$PY_BIN" "$RR" "$WORK/rr-stopped-ok.json"
expect_output 0 "停止（未収束）の申告つきで発行できる" "止まった記録は走らなかった必須のゲートを not_run と理由で出せる" \
    "$PY_BIN" "$RR" "$WORK/rr-stopped-not-run-ok.json"
expect_output 0 "停止（未収束）の申告つきで発行できる" "止まった記録は、作る前に止めて空のフィールドを理由つきで申告すれば出せる" \
    "$PY_BIN" "$RR" "$WORK/rr-stopped-gaps-ok.json"

expect_output 2 "引数は 1 個（受け取った数: 0）" "引数なしは 1 と区別して落ちる（研究記録）" "$PY_BIN" "$RR"
expect_output 2 "引数は 1 個（受け取った数: 2）" "引数が多すぎる場合も 1 と区別して落ちる（研究記録）" "$PY_BIN" "$RR" "$RR_EX" "$RR_EX"
expect_output 2 "開けない" "存在しない研究記録は 1 と区別して落ちる" \
    "$PY_BIN" "$RR" "$WORK/rr-does-not-exist.json"
expect_exit 2 "深いネストの研究記録も 1 と区別して落ちる（経路は環境で変わる）" \
    "$PY_BIN" "$RR" "$WORK/deep.json"

echo "doctor-record.py"
DR="$CL/scripts/doctor-record.py"
DR_EX="$CL/templates/doctor-record.example.json"

expect_output 0 "これは品質・飽和の宣言ではない" "阻害なしを品質・飽和と名乗らない（診断記録）" \
    "$PY_BIN" "$DR" "$DR_EX"

"$PY_BIN" - "$ROOT" "$WORK" <<'PY' || { echo "  FAIL 壊した診断記録を作れない"; fail=1; }
import json, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

def clone(x):
    return json.loads(json.dumps(x))
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
base = json.loads((root / "convergence-loops" / "templates/doctor-record.example.json").read_text(encoding="utf-8"))

NOT_RUN = {"status": "not_run", "reason": "飽和しないまま報告の仕上げに来た"}
STOPPED = {"outcome": "stopped", "stopped_reason": "上限に達した"}

UNVERIFIED = {
    "key": "断面から生えた新候補（次ラウンド対象）",
    "height": 1,
    "verdict": "unverified",
    "confidence": "hypothesis",
    "weight": None,
    "parent": None,
    "evidence": "走査の断面で観測",
}

MUT = {
    # 記録の不正（exit 2）
    "dr-drop-nodes": lambda r: r.pop("nodes"),
    "dr-bad-verdict": lambda r: r["nodes"][0].update(verdict="たぶん推奨"),
    "dr-conditional-without-condition": lambda r: r["nodes"][1].pop("condition"),
    "dr-parent-missing": lambda r: r["nodes"][1].update(parent="存在しない親"),
    "dr-scout-unreturned-not-unseen": lambda r: r["scouts"][0].update(candidates_returned=False),
    "dr-height-five": lambda r: r["nodes"][0].update(height=5),
    "dr-oneshot-on-rejected": lambda r: r["oneshot"].update(
        key="sample_service/logger 置換案: 例外の握り潰しを logger 化する"
    ),
    "dr-votes-two": lambda r: r["oneshot"].update(votes=["票1", "票2"]),
    "dr-votes-missing": lambda r: r["oneshot"].pop("votes"),
    "dr-escalation-stale": lambda r: r["nodes"][0].update(weight="library"),
    "dr-modcheck-restored-without-note": lambda r: r.update(mod_check={"status": "restored"}),
    "dr-rescan-empty": lambda r: r["rescan"].update(coverage=" "),
    # ゲートの省略・飛ばしは research と同じ表の決まり（record_common.check_gates）: 省略は必須でない段だけ、飛ばしは止まった記録の必須のゲートだけ
    "dr-standard-without-coldreader": lambda r: r["gates"].update(
        cold_reader={"status": "not_applicable", "reason": "省いた"}),
    "dr-heavy-without-rederiver": lambda r: r.update(thickness="heavy"),
    "dr-converged-not-run": lambda r: r["gates"].update(cold_reader=dict(NOT_RUN)),
    "dr-not-run-unrequired": lambda r: (r["gates"].update(rederiver_comparison=dict(NOT_RUN)), r["convergence"].update(STOPPED)),
    "dr-stopped-not-run-ok": lambda r: (r["gates"].update(cartographer_comparison=dict(NOT_RUN)), r["convergence"].update(STOPPED)),
    # 発行の阻害（exit 1）——飽和を名乗ったまま出してはいけない状態
    "dr-unverified-node": lambda r: r["nodes"].append(dict(UNVERIFIED)),
    "dr-sampling-na": lambda r: r.update(
        sampling={"status": "not_applicable", "reason": "新規ゼロが自明なので省いた"}
    ),
    "dr-cart-fail": lambda r: r["gates"]["cartographer_comparison"].update(verdict="redesign-needed"),
    # 走ったゲートは段に依らず pass が要る（標準段で任意に走らせた rederiver の突合も、落ちたまま飽和を名乗れない）
    "dr-rederiver-fail-standard": lambda r: r["gates"].update(
        rederiver_comparison={"verdict": "redesign-needed", "reason": "構造差が在る"}),
    "dr-overturned": lambda r: r["sampling"].update(overturned=2),
    # 停止（未飽和）の正直な申告は発行できる（exit 0）
    "dr-stopped-ok": lambda r: (
        r["gates"]["cold_reader"]["rounds"].append({"verdict": "redesign-needed", "findings": 4}),
        r["convergence"].update(outcome="stopped", stopped_reason="軽量段の 1 ラウンド打ち切り（設計どおり）"),
    ),
}
for name, mutate in MUT.items():
    rec = clone((base))
    mutate(rec)
    (work / f"{name}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
PY

while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 2 "$msg" "不正な診断記録は 1 と区別して落ちる: $m" "$PY_BIN" "$DR" "$WORK/$m.json"
done <<'CASES'
dr-drop-nodes|必須のフィールド 'nodes' が無い
dr-bad-verdict|verdict が不正
dr-conditional-without-condition|'condition' が無い
dr-parent-missing|が nodes に無い
dr-scout-unreturned-not-unseen|「見つからなかった」と読むな
dr-height-five|高さは固定 4 段
dr-oneshot-on-rejected|一撃に選べるのは推奨・条件付きのノードだけ
dr-votes-two|3 票
dr-votes-missing|oneshot: 'votes' が無い
dr-escalation-stale|申告の腐り
dr-modcheck-restored-without-note|'note' が無い
dr-rescan-empty|'coverage' が空か文字列でない
dr-standard-without-coldreader|standard 段でゲート 'cold_reader' を省略している
dr-heavy-without-rederiver|heavy 段でゲート 'rederiver_comparison' を省略している
dr-converged-not-run|outcome=saturated の記録でゲート 'cold_reader' を飛ばしている
dr-not-run-unrequired|走らせないゲート 'rederiver_comparison' を飛ばしたと名乗っている
CASES

while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 1 "$msg" "飽和の偽装は 2 と区別して報せる: $m" "$PY_BIN" "$DR" "$WORK/$m.json"
done <<'CASES'
dr-unverified-node|飽和は全ノードに判定が付いてから
dr-sampling-na|抜き取り検査が要る
dr-cart-fail|pass していないのに飽和を名乗っている
dr-rederiver-fail-standard|rederiver_comparison が pass していないのに飽和を名乗っている
dr-overturned|飽和ではない
CASES

expect_output 0 "停止（未飽和）の申告つきで発行できる" "非飽和の停止は記録を偽らずに出せる" \
    "$PY_BIN" "$DR" "$WORK/dr-stopped-ok.json"
expect_output 0 "停止（未飽和）の申告つきで発行できる" "止まった記録は走らなかった必須のゲートを not_run と理由で出せる（診断記録）" \
    "$PY_BIN" "$DR" "$WORK/dr-stopped-not-run-ok.json"
expect_output 2 "引数は 1 個（受け取った数: 0）" "引数なしは 1 と区別して落ちる（診断記録）" "$PY_BIN" "$DR"
expect_exit 2 "深いネストの診断記録も 1 と区別して落ちる（経路は環境で変わる）" \
    "$PY_BIN" "$DR" "$WORK/deep.json"

echo "firstread-record.py"
FR="$CL/scripts/firstread-record.py"

# `pre_answers` は実在パスを要求する（**頭の中に置くのを許さない**のがこのフィールドの趣旨）。
# テンプレートは雛形であって実行可能な記録ではないので、ここで実在パスへ差し替える。
"$PY_BIN" - "$ROOT" "$WORK" <<'PY' || { echo "  FAIL 壊した初読記録を作れない"; fail=1; }
import json, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

def clone(x):
    return json.loads(json.dumps(x))
root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])

pre = work / "pre-answers.md"
pre.write_text("先に書いた答え（読み役の答えを見る前に書いたもの）\n", encoding="utf-8")

def read(n):
    r = json.loads((root / "convergence-loops" / f"templates/firstread-round-{n}.example.json").read_text(encoding="utf-8"))
    r["pre_answers"] = str(pre)
    return r

r1, r2 = read(1), read(2)
(work / "fr-1.json").write_text(json.dumps(r1, ensure_ascii=False), encoding="utf-8")
(work / "fr-2.json").write_text(json.dumps(r2, ensure_ascii=False), encoding="utf-8")

MUT = {
    # 記録の不正（exit 2）
    "fr-drop-materials": lambda r: r.pop("materials"),
    "fr-drop-skipped": lambda r: r["materials"].pop("skipped"),
    "fr-none-without-asked": lambda r: r["materials"].__setitem__("ideas", {"status": "none"}),
    "fr-item-no-key": lambda r: r["materials"]["stopped"]["items"][0].pop("key"),
    # 入れてあるのに空のフィールドは、無いと別の診断で落ちる（以前は items: [] に「'items' が要る」と出た）
    "fr-found-empty-items": lambda r: r["materials"]["stopped"].update(items=[]),
    "fr-item-empty-key": lambda r: r["materials"]["stopped"]["items"][0].update(key=""),
    # 中身の在る値でも、文か配列でなければ「空」と言わずに型を言う
    "fr-asked-object": lambda r: r["materials"].__setitem__("ideas", {"status": "none", "asked": {"何を": "聞いた"}}),
    "fr-item-no-verbatim": lambda r: r["materials"]["stopped"]["items"][0].pop("verbatim"),
    "fr-pre-answers-gone": lambda r: r.update(pre_answers=str(work / "書いていない.md")),
    "fr-no-profile": lambda r: r.update(reader_profile=""),
    "fr-no-scope": lambda r: r.update(scope=[]),
    "fr-no-in-scope": lambda r: r["materials"]["stopped"]["items"][0].pop("in_scope"),
    "fr-outside-no-disposition": lambda r: r["materials"]["stopped"]["items"][1].pop("disposition"),
    "fr-bad-verdict": lambda r: r["unresolved"][0].update(verdict="たぶん書き落とし"),
    "fr-round-zero": lambda r: r.update(round=0),
    "fr-no-size": lambda r: r.pop("size"),
    "fr-empty-errands": lambda r: r.update(errands=[]),
    "fr-writeup-no-written": lambda r: r["unresolved"][0].update(verdict="missing_writeup"),
    # 収束の阻害（exit 1）
    "fr-not-asked": lambda r: r["materials"].__setitem__(
        "skipped", {"status": "not_asked", "reason": "聞き忘れた"}
    ),
    "fr-errand-lost": lambda r: r["errands"][0].update(found=False, reached=""),
    "fr-writeup-unwritten": lambda r: r["unresolved"][0].update(
        verdict="missing_writeup", written=False
    ),
    "fr-git-unchecked": lambda r: r.update(git_status_match=False),
}
for name, mutate in MUT.items():
    rec = clone((r1))
    mutate(rec)
    (work / f"{name}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

# 周をまたぐ検査は 2 周目の側を壊す。
same = clone((r1)); same["round"] = 2
(work / "fr-same-stuck.json").write_text(json.dumps(same, ensure_ascii=False), encoding="utf-8")

new = clone((r2))
new["materials"]["stopped"]["items"].append(
    {"key": "rollback/前提が逆順", "verbatim": "戻す手順が、出す手順を読んだ前提で書かれていた",
     "in_scope": True}
)
(work / "fr-new-stuck.json").write_text(json.dumps(new, ensure_ascii=False), encoding="utf-8")

# 削除も移動も無いまま行数だけ増えた周。**阻害要因ではないが報せる。**
grew = clone((r2))
grew["size"] = {"lines_before": 138, "lines_after": 150}
grew["removed"] = []
grew["moved"] = []
(work / "fr-grew-only.json").write_text(json.dumps(grew, ensure_ascii=False), encoding="utf-8")
PY

expect_output 0 "これは収束の宣言ではない" "阻害なしを収束と名乗らない（初読記録）" \
    "$PY_BIN" "$FR" "$WORK/fr-2.json" "$WORK/fr-1.json"

while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 2 "$msg" "不正な初読記録は 1 と区別して落ちる: $m" "$PY_BIN" "$FR" "$WORK/$m.json"
done <<'CASES'
fr-drop-materials|必須のフィールド 'materials' が無い
fr-drop-skipped|素材 'skipped' の返答が無い
fr-none-without-asked|status=none なので 'asked' が要る
fr-item-no-key|'key' が無い（周をまたぐ突合に使う
fr-found-empty-items|素材 'stopped' の 'items' が空
fr-item-empty-key|'key' が空か文字列でない: ''
fr-asked-object|'asked' は文か配列で書け
fr-item-no-verbatim|読み役の原文
fr-pre-answers-gone|'pre_answers' の指す先が無い
fr-no-profile|前提の線を引かない
fr-no-scope|'scope' が空
fr-no-in-scope|'in_scope' が無い
fr-outside-no-disposition|'disposition' が無い（行き先
fr-bad-verdict|verdict が不正
fr-round-zero|'round' が 1 以上でない
fr-no-size|'size' が無い
fr-empty-errands|'errands' が空
fr-writeup-no-written|'written' が無い（書き足したか
CASES

while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 1 "$msg" "収束の偽装は 2 と区別して報せる: $m" "$PY_BIN" "$FR" "$WORK/$m.json"
done <<'CASES'
fr-not-asked|素材 'skipped' を聞いていない
fr-errand-lost|用事が片づいていない
fr-writeup-unwritten|書き落としのまま
fr-git-unchecked|書き換えていないことを確かめていない
CASES

expect_output 0 "範囲の外へ出したもの" "範囲外の詰まりは 2 周続いても収束を妨げない（行き先だけ報せる）" \
    "$PY_BIN" "$FR" "$WORK/fr-2.json" "$WORK/fr-1.json"
expect_output 1 "同じ場所でまた詰まった" "直し方が効いていないことを報せる" \
    "$PY_BIN" "$FR" "$WORK/fr-same-stuck.json" "$WORK/fr-1.json"
expect_output 1 "新しい詰まり" "新規の詰まりは収束を妨げる" \
    "$PY_BIN" "$FR" "$WORK/fr-new-stuck.json" "$WORK/fr-1.json"
expect_output 0 "足す側に偏っている" "削除も移動も無い増加を報せる（阻害要因にはしない）" \
    "$PY_BIN" "$FR" "$WORK/fr-grew-only.json" "$WORK/fr-1.json"
expect_output 2 "引数は 1 個か 2 個（受け取った数: 0）" "引数なしは 1 と区別して落ちる（初読記録）" "$PY_BIN" "$FR"

# review-loop の手順書は、本文（skills/review-loop/SKILL.md）と段ごとの別ファイル（references/）に分けてある。
# 文言のチェックは、全部を繋いだ写しに当てる（どの段のファイルに在っても落ちたら赤）。
cat "$CL/skills/review-loop/SKILL.md" "$CL"/skills/review-loop/references/*.md > "$WORK/review-loop-all.md"
expect_output 0 "ok" "閉鎖の実証とゲートの赤の確認が、腕ごと・箇所ごとを要求している" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '不変条件を共有する箇所を先に全部挙げ' in t, '閉鎖の実証が「1 つ」で止まってよい文面に戻っている'
assert '条件の腕ごとに 1 つずつ' in t, 'ゲートの赤の確認が腕ごとを要求していない'
print('ok')" "$WORK/review-loop-all.md"
# どれも「空振りが合格に見える」形を塞ぐ決まり: 隔離の役にツールを渡さず貼る側を割る・品質のツールは P1 で指摘だけ返す・
# 壊していない写しで対照の緑を確かめる。
expect_output 0 "ok" "貼れない差分は貼る側を割り、品質のツールは P1 で指摘だけ返し、対照の緑を確かめる決まりが手順書に在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert 'この役にツールを渡して解決するな——貼る側を割れ' in t, '貼り切れない差分の扱いが無い（道具を渡す形に倒れる）'
assert 'P1 では指摘だけ返す形で呼べ' in t, '品質のツールが P1 で木を動かす形のまま'
assert '壊していない写しでも 1 本走らせて緑を確認しろ' in t, '対照の緑が無い（仕掛けの空振りを合格と読める）'
print('ok')" "$WORK/review-loop-all.md"
# 「見つけた周に直したものをどう書くか」が無いと、実行者は「直したのに阻害が残る」を不具合と読んで
# ラベルを軽い側へ倒す＝writer が採点する形になる（実測: 別の実行者が、どこにも書かれていない慣習として
# その倒し方を踏襲していた）。設計どおりだと明記した一文が落ちないよう縛る。
expect_output 0 "ok" "見つけた周に直しても記録は判定どおり書く、と手順書が言っている" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '見つけた周の記録は、その周に直していても判定どおり書け' in t, '直した周の記録の書き方が無い'
assert '直した周が阻害要因ありで終わるのは設計どおり' in t, '阻害が残るのが設計どおりだと書かれていない'
print('ok')" "$WORK/review-loop-all.md"
# 入口の説明（README）と手順書がずれると、読者はもう無い検証を信じたまま使う。README も手順書と同じ前段を説明していることを見る。
expect_output 0 "ok" "README の入口の説明が、今の前段（名指しさせる形）と揃っている" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert 'name where the same content already lives' in t, 'README が今の前段を説明していない'
print('ok')" "$CL/README.md"
# 前段が取れないと R1 の verdict ごと not_run に倒す形は、not_run が阻害要因なので収束できなくなる。前段の仕掛けに依らない一般の形で縛る。
expect_output 0 "ok" "前段が取れなくても R1 の verdict までは倒さない規定が在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert 'verdict まで \`not_run\` に倒すな' in t, '前段の失敗で verdict ごと倒す形に戻っている'
print('ok')" "$WORK/review-loop-all.md"
# 「差分だけを見るな」は依頼者の逐語（「差分にしか触れないのはダメ」）に対する規定で、0.22.0 まで
# R1 前段に在った。自作の仕掛けを消したときに一文ごと落ちた——**視野を狭めるなと書いた同じ差分で、
# 視野を狭める削除をしていた**。落ちても何も赤くならなかったので、ここで縛る。
expect_output 0 "ok" "対象差分が視野の線でないこと（差分だけを貼るな）が手順書に在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '「どこまで見るか」の線ではない' in t, '対象差分を視野の線と読める状態に戻っている'
assert '差分だけを貼って済ませるな' in t, 'リポジトリを読める役に差分だけを渡す禁止が無い'
assert '理解に要る限り依存先・近傍・呼び元まで読ませろ' in t, '差分の外まで読ませる指示が無い'
print('ok')" "$WORK/review-loop-all.md"
# 集める側で範囲を切ると、切った外は判定役の目に一度も入らない。線を引かず、見た範囲と見ていない範囲を申告させる決まりを縛る。
expect_output 0 "ok" "探す役に見るなの線を引かず、見た範囲と見ていない範囲を返させる規律が在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '探す役に「ここは見るな」の線を writer が引くな' in t, '集める側で範囲を切らない規律が無い'
assert '見た範囲と、見ていない範囲を返させろ' in t, '範囲の申告を求めていない'
print('ok')" "$WORK/review-loop-all.md"
# 人はラウンドの間ずっと別の作業をしていて、報告を読む時点で文脈を持っていない。内部の語彙で
# 書かれた問いは決められないし、急ぎと後回しを混ぜて並べるとどれも決まらない。この規定が
# 落ちると、聞く側は書けたつもりで出し、聞かれた側は初見で読めないまま放置になる。
expect_output 0 "ok" "人に聞くところを、初見で決められる形にする規定が手順書に在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert 'ループを見ていない人が初見で読んで決められる形' in t, '初見で決められる形にする要求が無い'
assert '急ぐものと後でよいものを分け、件数を先に言え' in t, '急ぎと後回しを分ける要求が無い'
assert '内部の語彙を使わずに言えないなら、まだ問いになっていない' in t, '内部語彙の禁止が無い'
assert 'cold-reader' in t and '人に聞くところの本文だけ' in t, '出す前に文脈ゼロの読み手に当てる検査が無い'
print('ok')" "$WORK/review-loop-all.md"
# この規定が落ちると、writer が「もう聞くしかない」と決めてループを止める形に戻る
# （なぜ立った周に聞かないかの実測は、手順書の「停止条件」が正本）。
expect_output 0 "ok" "人に聞く候補を立った周に聞かず、台帳に載せて次の周の judge に再審させる規定が手順書に在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '問いの台帳の再審' in t, '保留した問いを次の周の judge が再審する段が無い'
assert '答え無しに進める仕事' in t, '人に聞く時を機械の帰属で決める規定が無い'
assert 'ループが自分で決めたこと' in t, 'ループが決めた問いを人が覆せる形で見せる規定が無い'
assert '台帳全体を並べてブランチ同士を見ろ' in t, '問い同士のシナジー（横断の突合）を見る段が無い'
print('ok')" "$WORK/review-loop-all.md"
# **観点の正本（REVIEW.md）も対象に入れる。** 0.28.0 ではここだけチェックの外で、手順書が split の正本として
# 名指ししている段が 0.27 の機構（人に諮る印・ループは止めず最終報告で聞く）のまま残っていた——
# 正本どおりに書くと記録が不正になる形が、唯一見られていないファイルに残っていた。
expect_output 0 "ok" "README・customize・観点の正本が、問いの台帳（立った周に聞かない）を説明している" "$PY_BIN" -c "
import sys, pathlib
# 対象が 0 件なら本体が一度も回らず ok を出す形（隣のチェックは sys.argv[1] を直接引くので
# 引数欠落で落ちる）。同じ差分の中で防御の向きを揃える。
assert sys.argv[1:], '検査の対象が渡されていない'
for f in sys.argv[1:]:
    t = pathlib.Path(f).read_text(encoding='utf-8')
    assert '問いの台帳' in t, f + ' が問いの台帳を説明していない'
print('ok')" "$CL/README.md" "$CL/docs/customize.md" "$CL/REVIEW.md"
# R1 の前段は、既に依存に入っている comment-analyzer に寄せた。呼び出し時に足す 3 つが
# 落ちると、削除の提案が意見のままになり（在り処を名指ししない）、迷ったときに残す側へ倒れる
# （残す判断に義務が無い）。
expect_output 0 "ok" "R1 の前段が comment-analyzer に寄せてあり、足すべき 3 つが落ちていない" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert 'comment-analyzer' in t, 'R1 の前段が既存の役に寄せられていない'
assert '同じ内容がどこにあるかを名指しさせる' in t, '削除候補に在り処を名指しさせる要求が無い'
assert '運んでいる事実を一文で言わせる' in t, '残す判断の側に義務が無い（残す側に倒れる）'
print('ok')" "$WORK/review-loop-all.md"
# 「過去の [block] が記録から消えた」は機械が数えられない（和なら永久に残り、隣接なら 1
# ラウンドで会計から落ちる。どちらも実測）。数えない代わりに judge に振り分けさせる義務が
# 手順書から落ちると、未閉鎖の [block] が無言で記録から抜ける（実測 3 件）。
expect_output 0 "ok" "過去ラウンドの [block] の一覧を、台帳と同じルーターに掛ける義務が手順書に在る" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '同じルーターを、過去ラウンドの \`[block]\` キーにも課せ' in t, '過去の [block] の振り分けが judge の義務になっていない'
assert '機械はこの一覧を数えない' in t, '数えない理由が書かれていない（次に「積め」と直される）'
print('ok')" "$WORK/review-loop-all.md"
# ゲートの赤の確認を共有の木でやると、同時に読んでいる役が壊れた瞬間を踏む。写しの上で壊す決まりを縛る。
expect_output 0 "ok" "ゲートの赤の確認が、本物でなく写しの上で壊すことを要求している" "$PY_BIN" -c "
import sys, pathlib
t = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')
assert '腕ごとにリポジトリの写しを' in t and 'の下に作り、写しの上で壊して' in t, '写しの上で壊す指示が無い'
assert 'mktemp -d' in t, '写しの置き場所が指定されていない（リポジトリ内に作ると突合が汚れる）'
print('ok')" "$WORK/review-loop-all.md"

# Python の docstring 判定を、綴りでなく**判定結果**で突く。以前は剥がす側（自作の
# strip-comments.py）と条件が同じかを正規表現で見ていたが、剥がす側ごと落としたので、
# 数える側の挙動そのものを固定する。
DSREPO="$WORK/docstring-cross"
mkdir -p "$DSREPO"
(
    cd "$DSREPO" || exit 1
    git init -q . && git config user.email t@t && git config user.name t
    : > .keep && git add -A && git commit -qm base
    printf '"""mod doc"""\ndef f():\n    """doc\n    two"""\n    s = """not doc"""\n    return s\n# tail comment\n' > d.py
    git add -A
) >/dev/null 2>&1
DSBASE=$(git -C "$DSREPO" rev-parse HEAD)
# 数える側: 追加 7 行のうち注釈は 4 行（module docstring 1・関数 docstring 2・# 行 1）。
# 代入の右辺の文字列は注釈ではない。
expect_output 0 "追加行 7 / 注釈 4 (57%)" "数える側の docstring 判定（代入の文字列は注釈にしない）" \
    bash -c "cd '$DSREPO' && bash '$CL/scripts/comment-ratio.sh' '$DSBASE'"

echo "comment-ratio.sh"
REPO="$WORK/repo"
mkdir -p "$REPO"
(
    cd "$REPO" || exit 1
    git init -q . && git config user.email t@t && git config user.name t
    echo "x = 1" > a.py
    git add -A && git commit -qm base
    # Python は tokenize、Go は C 系コメントとして数える。既存行 x = 1 は差分に載らない。
    printf '"""docstring は注釈。"""\n# 行コメントも注釈。\nx = 1\n' > a.py
    printf '// Go の行コメント\nfunc f() {}\n' > b.go
    git add -A
) >/dev/null 2>&1
BASE=$(git -C "$REPO" rev-parse HEAD)
expect_output 0 "追加行 4 / 注釈 3 (75%)" "Python と C 系の注釈を数える" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' '$BASE'"
expect_output 0 "scalars: added_lines=4 comment_lines=3 comment_ratio_pct=75" "規模の数値を名前つきで出す（写す側が名付けない）" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' '$BASE'"
expect_output 0 '{"scalars": {"added_lines": 4, "comment_lines": 3, "comment_ratio_pct": 75}, "unmeasured": []}' \
    "--json はプログラムが読む JSON の 1 個だけを出す" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' --json '$BASE'"

# 対象言語の追加行が無い正常系。**$ROOT でなく使い捨てリポジトリで測る**——$ROOT だと
# 開発中の未コミット変更の有無で結果が変わり、検査が環境依存になる。
git -C "$REPO" commit -qm change >/dev/null 2>&1
expect_output 0 "追加行なし" "対象言語の追加行が無ければそう言う" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD"
expect_output 0 "scalars: added_lines=0 comment_lines=0" "追加行が無い回も規模の数値を名前つきで出す（比は定義できないので出さない）" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD"

# 未追跡の対象言語ファイルは計測漏れ。**止めるのは「計測漏れの 0」と「本当に 0」が
# 原理的に区別できない場合だけ**——数えられているなら列挙して見せる（無関係な下書きで
# P4 が毎回止まると、手順そのものが成立しない）。
printf 'y = 2\n' > "$REPO/untracked.py"
expect_output 2 "計測漏れと区別できない" "追加行が無く未追跡の対象ファイルがあれば落ちる" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD"
expect_output 0 "未計測（未追跡・差分に載っていない）: untracked.py" \
    "数えられるなら止めずに未計測分を列挙する" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' '$BASE'"
# ref 間比較は作業ツリーを見ないので、未追跡ファイルが在っても対象外（短絡が効いているか）。
expect_output 0 "追加行なし" "ref を指定した比較では未追跡ファイルを見ない" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD HEAD"
rm -f "$REPO/untracked.py"

# 計測不成立は必ず 2。**旧版はここが exit 1 だった**（`raise SystemExit(str)` の既定）ので、
# 「測れなかった」と「注釈 0%」が終了コードで区別できなかった。
# 引数の誤りも計測不成立なので 2。bash の `${1:?...}` は exit 1 になるため使えない。
expect_output 2 "usage" "引数なしは 1 と区別して落ちる（comment-ratio.sh）" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh'"
expect_output 2 "usage" "引数が多すぎる場合も 1 と区別して落ちる（comment-ratio.sh）" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD HEAD extra"
expect_output 2 "が失敗" "不正な ref は 1 と区別して落ちる" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
printf 'def f(\n' > "$REPO/broken.py"
git -C "$REPO" add -A >/dev/null 2>&1
expect_output 2 "解析できない（構文エラー）" "解析できない Python は 1 と区別して落ちる" \
    bash -c "cd '$REPO' && bash '$CL/scripts/comment-ratio.sh' HEAD"
git -C "$REPO" rm -q -f --cached broken.py >/dev/null 2>&1
rm -f "$REPO/broken.py"

