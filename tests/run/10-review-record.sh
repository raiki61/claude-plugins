# shellcheck shell=bash disable=SC2154,SC2034
# tests/run.sh が頭の番号の順にこの同じシェルで読む部品（置き場の決まりは tests/layout.md）。変数は tests/run.sh の頭・前後の部品と
# 受け渡す（ROOT・WORK・PY_BIN を読み、fail に書く）ので、1 本ずつ見る shellcheck に見えない代入の指摘（SC2154）と読む側の指摘（SC2034）は外す
# ---- convergence-loops/scripts/review-record.py: レビューの記録の検証器（壊した記録を作る write_broken_records と、検証器の検査） ----
# 記録の一部を壊した JSON を**まとめて 1 プロセスで**書き出す。「壊すと落ちる」ことまで
# 確かめないと、検証が空振りしても合格になる（fail-open）。
#
# **束ねてよいのは素材の生成だけ。** 検査そのものはケースごとに分けたまま——合否が個別に
# 報告されることが要件で、束ねると失敗の切り分けができなくなる。生成を 1 ケース 1 プロセスに
# すると Python の起動コストだけで 26 秒かかる（実測。まとめて 1.2 秒）。
write_broken_records() {
    "$PY_BIN" - "$ROOT" "$WORK" <<'PY'
import json, sys, pathlib
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# 手書きの deep copy を 1 本に寄せる（同じ形が 20 箇所に散っていた）。`copy.deepcopy` でなく
# JSON 往復にするのは、**JSON にできない値をここで落とすためではなく、そこで失敗させるため**
# ——固定具は記録として書き出されるので、JSON 化できない値が混ざったら複製の時点で
# TypeError で止まる方がよい（deepcopy は通してしまい、書き出しの段で初めて落ちる）。
def clone(x):
    return json.loads(json.dumps(x))

root, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
templates = {
    n: json.loads((root / "convergence-loops" / f"templates/{n}.example.json").read_text(encoding="utf-8"))
    for n in ("round-1", "round-2", "round-3")
}


def defer_unit(rec):
    return next(u for u in rec["units"] if u.get("disposition") == "defer")


# 値を書き換えるだけの mutation（round-2 を壊し、round-1 と突合する）。個別のフィールドの検査を発火させる。
VALUE = {
    "drop-material": lambda r: r["materials"].pop("hygiene"),
    "drop-defer-reason": lambda r: defer_unit(r).pop("reason"),
    "drop-base": lambda r: r.pop("base"),
    "drop-round": lambda r: r.pop("round"),
    "bad-base": lambda r: r.update(base="1" * 40),
    "bad-round": lambda r: r.update(round=9),
    "bad-status": lambda r: r["materials"]["hygiene"].update(status="probably-fine"),
    "clean-without-checked": lambda r: r["materials"]["hygiene"].pop("checked"),
    # ラベルと key の検査は、消えても記録が「阻害要因なし（exit 0）」で通ってしまう
    # ——[block] が黙って数えられなくなる、このツールの存在理由そのものの穴。
    "bad-label": lambda r: r["units"][0].update(label="blocker"),
    "drop-key": lambda r: r["units"][0].pop("key"),
    # R1〜R4 の verdict。フィールドごと無い・1 つ欠ける・語彙外・役に許されない値。
    "drop-reviews": lambda r: r.pop("reviews"),
    "drop-review-R3": lambda r: r["reviews"].pop("R3"),
    "bad-review-status": lambda r: r["reviews"]["R1"].update(status="looks-fine"),
    "review-only-R2": lambda r: r["reviews"]["R1"].update(status="premise-invalid"),
    "review-only-R34": lambda r: r["reviews"]["R1"].update(status="not_applicable"),
    "pass-without-reason": lambda r: r["reviews"]["R3"].pop("reason"),
    # 持ち越し。from_round が無い・今ラウンド以降を指す・前ラウンドに判定が無い素材から持ち越す。
    "carry-without-from": lambda r: r["materials"]["prior_decisions"].pop("from_round"),
    "carry-from-future": lambda r: r["materials"]["prior_decisions"].update(from_round=2),
    "carry-from-not-applicable": lambda r: r["materials"]["procedure_trace"].update(
        status="carried_over", from_round=1, reason="前と同じ"
    ),
    # P1 の前後の作業ツリーの突合。書かない・語彙の外・戻したのに何を戻したかが無い。
    "drop-worktree-check": lambda r: r.pop("worktree_check"),
    "bad-worktree-status": lambda r: r["worktree_check"].update(status="probably-same"),
    "restored-without-what": lambda r: r.update(worktree_check={"status": "restored"}),
}
# 「型が違う」系。値の書き換えだけでは個別の型検査が一度も発火しない。
TYPE = {
    "bad-round-type": lambda r: r.update(round="2"),
    "bad-round-bool": lambda r: r.update(round=True),
    "round-below-one": lambda r: r.update(round=-100),
    "bad-materials-type": lambda r: r.update(materials=[]),
    "bad-units-type": lambda r: r.update(units={}),
    "bad-unit-type": lambda r: r["units"].__setitem__(0, "not-an-object"),
    "bad-reviews-type": lambda r: r.update(reviews=[]),
    "bad-from-round-type": lambda r: r["materials"]["prior_decisions"].update(from_round="1"),
    "bad-worktree-type": lambda r: r.update(worktree_check=True),
}
# 個別の検査を通り抜け、末尾の例外境界だけが受け止めるもの。
BOUNDARY = {
    "bad-scalars-type": lambda r: r.update(scalars=["oops"]),
    # `"scalars": null` は JSON として正当なので、falsy 正規化をやめた後は境界の
    # 「想定外の例外」に倒れていた。書き手に何を直せばよいかを伝える診断が要る。
    "null-scalars": lambda r: r.update(scalars=None),
    "unhashable-status": lambda r: r["materials"]["hygiene"].update(status=["found"]),
}


def write(name, rec, num=2, prevs=None):
    """壊した記録を、記録のディレクトリ 1 つとして書き出す（入口はディレクトリだけ）。

    前のラウンドを無傷のテンプレートで埋めるのは、突合（base の一致・持ち越しの連鎖・
    defer 台帳・残存）を発火させる mutation があるため。`prevs` を渡すとその番号だけ差し替える。
    round フィールドそのものを壊した mutation も、ファイル名は round-<num> に置く——load_dir が
    「ファイル名の番号と中身の round が違う」で落とす前に validate が走るので、狙った検査は
    変わらず発火する。
    """
    d = work / name
    d.mkdir(exist_ok=True)
    for i in range(1, num):
        r = (prevs or {}).get(i, templates[f"round-{i}"])
        (d / f"round-{i}.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    (d / f"round-{num}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")


for name, mutate in {**VALUE, **TYPE, **BOUNDARY}.items():
    rec = clone((templates["round-2"]))
    mutate(rec)
    write(name, rec)

# 最上位が object でない記録は mutate 関数の形（rec を書き換える）に乗らないので別に書く。
write("not-object", ["not", "an", "object"], num=1)

# round-1 単独。初回に持ち越しは書けない（from_round が指せるラウンドが無い）。
r1 = clone((templates["round-1"]))
r1["reviews"]["R1"].update(status="carried_over", from_round=1, reason="前と同じ")
write("r1-carry", r1, num=1)

# round-3 を壊し、round-2 と突合する——連鎖・defer 台帳・P-R の飛ばし・停止条件は
# 2 ラウンド目以降の記録でしか発火しない。
def r3(mutate):
    rec = clone((templates["round-3"]))
    mutate(rec)
    return rec

for name, mutate in {
    # 前ラウンドが round 1 から持ち越しているのに、今ラウンドが round 2 からと書く。
    "carry-chain-broken": lambda r: r["materials"]["prior_decisions"].update(from_round=2),
    # R1 は「台帳に問いが載った周」なので round-3 の実例では pass。持ち越しの連鎖は R2 で見る。
    "review-carry-chain-broken": lambda r: r["reviews"]["R2"].update(from_round=1),
    # 前ラウンドで defer と確定したキーが、新証拠なしに [block] へ上がる。
    "reopen-without-evidence": lambda r: defer_unit(r).update(label="block"),
    # 新証拠つきの再審は記録として正しく、阻害要因（exit 1）として出る。
    "reopen-with-evidence": lambda r: defer_unit(r).update(
        label="block", reopen_evidence="本番ログで上限超過のクエリを 3 件観測"
    ),
    # 阻害要因ゼロなのに R3 が未実施——P-R を飛ばした形。
    "skip-PR": lambda r: r["reviews"]["R3"].update(status="not_applicable", reason="到達せず"),
    "redesign": lambda r: r["reviews"]["R2"].update(status="redesign-needed", reason="機構の規模が実態に対して大きい"),
    # 人に諮る verdict は台帳に問いとして載っていること（載っていない形は q-review-unlisted）。
    "premise-invalid": lambda r: (r["reviews"]["R2"].update(status="premise-invalid", reason="1 デプロイ 1 リポジトリなので記録する問いが無い"),
        r["questions"].append({"key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2",
                               "status": "held", "reason": "judge が仮定を検算中"})),
    "unverifiable": lambda r: (r["reviews"]["R2"].update(status="unverifiable", reason="目的テキストの出典が無い"),
        r["questions"].append({"key": "元の目的をどこから取るか", "kind": "unverifiable", "origin": "R2",
                               "status": "held", "reason": "出典が無い"})),
    "review-not-run": lambda r: r["reviews"]["R4"].update(status="not_run", reason="時間切れ"),
    # 前ラウンドの [block] キーがそのまま残る（stuck）。3 周続くので台帳への記載も要る（無い形は q-stuck-unlisted）。
    "stuck": lambda r: (r["units"].append({"key": templates["round-1"]["units"][0]["key"], "label": "block"}),
        r["questions"].append({"key": "分岐の統合が 2 周直しても残る——処方の誤りか設計か", "kind": "stuck",
                               "origin": templates["round-1"]["units"][0]["key"], "status": "held",
                               "reason": "2 周連続で残った"})),
    # defer のキーが今ラウンドの記録から消えた——台帳には残ることを出力で知らせる。
    "defer-dropped": lambda r: r["units"].remove(defer_unit(r)),
    # 素材の「人の起動待ち」「やるべきだったが飛ばした」。このループが塞いだと主張する穴
    # （無言の省略を「なし」と誤認する）の当の腕で、記録の実例が 1 件も無かった。
    "material-awaiting": lambda r: (r["materials"]["consistency"].update(
        status="awaiting_human", reason="grader が権限エラーで起動できなかった"),
        r["questions"].append({"key": "整合性の grader を誰が起動するか", "kind": "awaiting",
                               "origin": "consistency", "status": "held", "reason": "権限エラー"})),
    "material-not-run": lambda r: r["materials"]["hygiene"].update(
        status="not_run", reason="時間切れで飛ばした"),
    # 突合を取らなかった周は、ほかに阻害が無くても収束しない（round-3 の雛形は阻害 0 なので、exit 1 はこの 1 件だけから来る）。
    "worktree-not-run": lambda r: r.update(worktree_check={"status": "not_run", "reason": "P1 の前に取り忘れた"}),
    # 同じ key が 1 ラウンドに 2 つ在ると、履歴も台帳も後勝ちで潰れる。
    "dup-key": lambda r: r["units"].append(clone((r["units"][0]))),
    # 「見つけた」と書いた素材が在るのに units が空。
    "found-no-units": lambda r: (
        r["materials"]["local_review"].update(
            status="found", count=3, detail="欠陥レビューが 3 件返した"),
        r["units"].clear(),
        # units を空にすると、今ラウンドに初出の defer（split の origin）は台帳にも無くなる。
        # 見たいのは「found なのに units が空」なので、その問いだけ外す（前ラウンドから
        # 続く fork は defer 台帳に origin が在るので残せる）。
        r["questions"].__setitem__(slice(None), [q for q in r["questions"] if q["kind"] != "split"])),
}.items():
    # stuck は round-2 側にも同じ [block] が在ることが前提なので、そこだけ差し替える。
    r2 = clone((templates["round-2"]))
    r2["units"].append({"key": templates["round-1"]["units"][0]["key"], "label": "block"})
    write(name, r3(mutate), num=3, prevs={2: r2} if name == "stuck" else None)

# 問いの台帳（1 ラウンド内）。何が不正かは下の CASES 表と、検証器の review_checks.py の診断文が持つ。
def add_q(r, **q):
    r["questions"].append(q)
# このセクションと、下の周またぎのセクションの両方で使う（同じ値を 2 度定義しない）。
BK = "src/api/limit.py:apply — 上限が効かない"
NIT_KEY = next(u["key"] for u in templates["round-2"]["units"] if u["label"] == "nit")
for name, mutate in {
    "q-split-on-do-now": lambda r: (add_q(r, key="別 PR に積むか", kind="split", origin=defer_unit(r)["key"],
                                          status="held", reason="目的の外"),
                                    defer_unit(r).update(disposition="do-now")),
    # do-now でなく **label が block** の腕。上の q-split-on-do-now は suggest/do-now しか通さない。
    "q-split-on-block": lambda r: (r["units"].append({"key": BK, "label": "block"}),
        add_q(r, key="別 PR に積むか", kind="split", origin=BK, status="held", reason="目的の外")),
    "q-bad-kind": lambda r: add_q(r, key="x", kind="skip", origin=NIT_KEY, status="held", reason="r"),
    "q-bad-status": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY, status="pending", reason="r"),
    "q-without-reason": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held"),
    "q-fork-one-option": lambda r: add_q(r, key="x", kind="fork", origin=defer_unit(r)["key"],
                                         status="held", reason="r", options=["(A) だけ"]),
    "q-resolved-without-resolution": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY,
                                                     status="resolved", reason="r"),
    "q-origin-missing": lambda r: add_q(r, key="x", kind="fork", origin="src/none.py — 無い",
                                        status="held", reason="r", options=["(A) a", "(B) b"]),
    "q-awaiting-unlisted": lambda r: (r["questions"].clear(),
        r["materials"]["main_path_observation"].update(status="awaiting_human", reason="実機が要る")),
    "q-awaiting-origin-clean": lambda r: add_q(r, key="x", kind="awaiting", origin="hygiene", status="held", reason="r"),
    "q-review-unlisted": lambda r: r["reviews"]["R1"].update(status="unverifiable", reason="出典が無い"),
    "q-premise-origin-mismatch": lambda r: add_q(r, key="x", kind="premise", origin="R2", status="held", reason="r"),
    "q-dup-key": lambda r: (add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held", reason="r"),
                            add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held", reason="r")),
    "q-unit-unknown-field": lambda r: next(u for u in r["units"] if u["label"] == "nit").update(dispositon="defer"),
    "q-not-list": lambda r: r.update(questions={}),
    "q-drop": lambda r: r.pop("questions"),
    # 以下は 0.28 で足した検査のうち、腕が無かったもの。腕が無いと、検査を消しても全件緑になる
    # （実測で 6 本がそうだった）。どれも「記録を静かに間違わせる」向きなので、1 本ずつ赤を見る。
    "q-not-object": lambda r: r["questions"].append("問い"),
    "q-no-key": lambda r: add_q(r, kind="rule", origin=NIT_KEY, status="held", reason="r"),
    "q-empty-reason": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held", reason=""),
    "q-depends-type": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held",
                                      reason="r", depends="まとめて 1 本の文字列"),
    "q-fork-options-type": lambda r: add_q(r, key="x", kind="fork", origin=defer_unit(r)["key"],
                                           status="held", reason="r", options="(A) と (B)"),
    "q-origin-field-missing": lambda r: add_q(r, key="x", kind="stuck", status="held", reason="r"),
    "q-awaiting-origin-not-material": lambda r: add_q(r, key="x", kind="awaiting",
                                                      origin="main_path", status="held", reason="r"),
    "q-review-origin-not-r": lambda r: add_q(r, key="x", kind="premise", origin="R9",
                                             status="held", reason="r"),
    # thrash は出どころを持たない種類。origin を許すと、帰属と stuck の縛りをそこから外せる。
    # **depends も同じ入口**——origin だけ塞いでいたとき、ここから開いた [block] 全件に帰属が付いた。
    "q-thrash-with-origin": lambda r: add_q(r, key="x", kind="thrash", origin=NIT_KEY,
                                            status="held", reason="r"),
    "q-thrash-with-depends": lambda r: (r["units"].append({"key": BK, "label": "block"}),
        add_q(r, key="x", kind="thrash", status="held", reason="r", depends=[BK])),
    # 非 unit 域の depends も実在検査に掛かる（綴り違いが黙って無効にならない）。
    # options / depends の「要素の型・空文字」（len < 2 と「配列でない」には腕が在った）。
    "q-fork-options-empty-item": lambda r: add_q(r, key="x", kind="fork", origin=defer_unit(r)["key"],
                                                 status="held", reason="r", options=["(A) a", ""]),
    "q-depends-item-type": lambda r: add_q(r, key="x", kind="rule", origin=NIT_KEY, status="held",
                                           reason="r", depends=[1]),
    # 逆向きの掲載要求の premise 側（unverifiable 側だけ腕が在った。表 1 つに畳んだのは
    # 「逆向きだけ直し忘れたときに落ちない穴」を塞ぐためなのに、順方向の片腕が空いていた）。
    "q-premise-unlisted": lambda r: r["reviews"]["R2"].update(
        status="premise-invalid", reason="解くべき問いが立っていない"),
    "q-awaiting-depends-missing": lambda r: (
        r["materials"]["main_path_observation"].update(status="awaiting_human", reason="実機が要る"),
        add_q(r, key="主経路を誰がどこで動かすか", kind="awaiting", origin="main_path_observation",
              status="held", reason="動かせない", depends=["src/typo.py — 存在しないキー"])),
    # 逆向きの対応表のうち unverifiable 側（premise 側は q-premise-origin-mismatch が見ている）。
    "q-review-origin-status-unverifiable": lambda r: add_q(r, key="x", kind="unverifiable",
                                                           origin="R2", status="held", reason="r"),
    # 開いたユニットへの帰属禁止は origin だけでなく depends にも当たる。origin を許される先
    # （nit）にしておいて depends から開いた [block] を掴むのが、塞ぎ残しの当の形。
    "q-no-open-via-depends": lambda r: (r["units"].append({"key": BK, "label": "block"}),
        add_q(r, key="どの観点を見直すか", kind="rule", origin=NIT_KEY, status="held",
              reason="同じ指摘が新証拠なく再燃", depends=[BK])),
    # 逆向きの掲載要求も未決で数える。閉じた問いを置いても、素材が人の起動待ちなら満たされない。
    "q-awaiting-listed-resolved": lambda r: (
        r["materials"]["main_path_observation"].update(status="awaiting_human", reason="実機が要る"),
        add_q(r, key="主経路を誰がどこで動かすか", kind="awaiting", origin="main_path_observation",
              status="resolved", reason="起動できなかった", resolution="テスト用設定で起動できる")),
}.items():
    rec = clone((templates["round-2"]))
    mutate(rec)
    write(name, rec)

# ディレクトリ渡し（履歴）。何を見る組かは各 expect_output の説明文が持つ。
def hist(name, recs):
    d = work / name
    d.mkdir()
    for rec in recs:
        (d / f"round-{rec['round']}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")

hist("tmpl-1", [templates["round-1"]])
hist("tmpl-12", [templates["round-1"], templates["round-2"]])
full = [templates["round-1"], templates["round-2"], templates["round-3"]]
hist("hist", full)
hist("hist-gap", [templates["round-1"], templates["round-3"]])
back = clone((templates["round-3"]))
back["units"].append({"key": templates["round-1"]["units"][0]["key"], "label": "nit"})
hist("hist-return", [templates["round-1"], templates["round-2"], back])

def r1_at(n, units):
    r = clone((templates["round-1"]))
    r["round"] = n
    r["units"] = units
    # 中立な土台にする。round-1 の実例が持つ「人の起動待ちの素材と、その問い」を外し、
    # **found の素材も落とす**——found が残ると、units を空にした fixture に「素材が found なのに
    # units が空」という 2 つ目の阻害が常に立ち、帰属を狙った検査が狙いの分岐に決して入らない
    # （実測: その形で、当の欠陥を注入しても全件緑のままだった）。
    for name, m in r["materials"].items():
        if m["status"] in ("found", "awaiting_human"):
            r["materials"][name] = {"status": "clean", "checked": "見たが無かった"}
    r["questions"] = []
    return r

LK = "src/db/pool.py — 接続プールの上限を設定に出す"
# 別のレビュー（基準点が違う）の記録が同じディレクトリに残っている。
mixed = clone((templates["round-2"]))
mixed["base"] = "f" * 40
hist("mixed-base", [templates["round-1"], mixed])

hist("block-dropped", [r1_at(1, [{"key": BK, "label": "block"}]), r1_at(2, [])])

# `human-repeat` と、下の問いのセクションの `q-review-attribution` は同一内容だった（定数 QU / RUQ も
# 全フィールド一致）。実体が 1 つなので、1 つのディレクトリに腕を 2 本掛ける形に畳んである。
QU = {"key": "元の目的をどこから取るか", "kind": "unverifiable", "origin": "R1",
      "status": "held", "reason": "出典①②③のどれも無い"}
ch = r1_at(1, [])
ch["reviews"]["R1"] = {"status": "unverifiable", "reason": "目的テキストの出典が取れない"}
ch["questions"] = [QU]
ch2 = r1_at(2, [])
ch2["reviews"]["R1"] = {"status": "carried_over", "from_round": 1,
                        "reason": "再発火条件に当たらないので round 1 の判定を流用"}
hist("carry-from-human", [ch, ch2])
# 正直な書き方＝同じ値をもう一度書く。諮る義務が続いていることが毎ラウンド数えられる。
ch3 = r1_at(2, [])
ch3["reviews"]["R1"] = {"status": "unverifiable", "reason": "出典は今ラウンドも取れていない"}
ch3["questions"] = [QU]
hist("human-repeat", [ch, ch3])

# 問いの台帳の周またぎと帰属。
def with_q(rec, *qs):
    rec["questions"] = list(qs)
    return rec
FQ = {"key": "上限をどこで掛けるか", "kind": "fork", "origin": BK, "status": "held",
      "reason": "共有面に及ぶ", "options": ["(A) 入口 → 全経路に効く", "(B) 各経路 → 漏れる"]}
BK2 = "src/api/sort.py:order — 並び順が指定を無視する"
TWO = [{"key": BK, "label": "block"}, {"key": BK2, "label": "block"}]
STUCK3 = [{"key": BK, "label": "block"}]
hist("q-dropped", [with_q(r1_at(1, [{"key": BK, "label": "block"}]), FQ),
                   r1_at(2, [{"key": BK, "label": "block"}])])
hist("q-dropped-escalate", [
    with_q(r1_at(1, [{"key": BK, "label": "block"}]), dict(FQ, status="escalate")),
    r1_at(2, [{"key": BK, "label": "block"}])])
hist("q-depends-missing", [
    with_q(r1_at(1, TWO), dict(FQ, depends=["src/api/typo.py — 存在しないキー"])),
    with_q(r1_at(2, TWO), dict(FQ, depends=["src/api/typo.py — 存在しないキー"]))])
# 決着しても出どころが開いているうちは `decided`。**これは台帳から降りていないので要求を満たす**
# （判断の付いた問いを「未決」と書かされる形が、2 軸に割ったことで消えた）。
hist("q-stuck-decided", [
    r1_at(1, STUCK3), r1_at(2, STUCK3),
    with_q(r1_at(3, STUCK3), dict(FQ, status="decided", resolution="入口に寄せると決めた"))])
# 出どころが開いたまま `resolved` と書くのは記録の不正（2 軸目は記録から判定する）。
hist("q-resolved-while-open", [
    r1_at(1, STUCK3), r1_at(2, STUCK3),
    with_q(r1_at(3, STUCK3), dict(FQ, status="resolved", resolution="入口に寄せると決めた"))])
hist("q-stuck-other-kind", [
    r1_at(1, STUCK3), r1_at(2, STUCK3),
    with_q(r1_at(3, STUCK3), {"key": "新規が出続ける", "kind": "thrash",
                              "status": "held", "reason": "件数が落ちない"})])
# ここだけ検査がゼロだと、unverifiable だけが残る周が永久に聞かれない形を誰も止められない。
# `human-repeat` と同じ内容の固定具がここにもう 1 つ在った（定数まで全フィールド一致）。実体が
# 1 つなので、1 つのディレクトリに腕を 2 本掛ける形に畳んである（片方だけ直しても検査が
# 変わらない形を残さない）。
# awaiting は雛形に実在する最も普通の問いなのに、ここだけ腕が無かった。
am1 = r1_at(1, [])
am1["materials"]["main_path_observation"] = {"status": "awaiting_human", "reason": "実機が要る"}
am2 = r1_at(2, [])
am2["materials"]["main_path_observation"] = {"status": "awaiting_human", "reason": "今も実機が要る"}
AMQ = {"key": "主経路を誰がどこで動かすか", "kind": "awaiting", "origin": "main_path_observation",
       "status": "held", "reason": "この環境では動かせない"}
hist("q-material-attribution", [with_q(am1, AMQ), with_q(am2, AMQ)])
# 2 周目以降だけに掛けると初回が素通りする。
hist("q-origin-missing-round1", [with_q(r1_at(1, [{"key": BK, "label": "block"}]),
                                        dict(FQ, origin="src/none.py — 無い"))])
PMQ = {"key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2",
       "status": "held", "reason": "judge が仮定を検算中"}
def premise_round(n):
    r = r1_at(n, [{"key": BK, "label": "block"}])
    r["reviews"]["R2"] = {"status": "premise-invalid", "reason": "問いが立っていない"}
    return with_q(r, PMQ)
# 短絡すると文言が「前提不成立が確定（escalate）」に変わるので、この期待で status 条件を縛れる。
hist("q-premise-not-escalate", [premise_round(1), premise_round(2)])
def esc_round(n):
    return with_q(r1_at(n, [{"key": BK, "label": "block"}]), dict(FQ, status="escalate"))
hist("q-escalate-not-premise", [esc_round(1), esc_round(2)])
hist("q-stuck-unlisted", [r1_at(n, [{"key": BK, "label": "block"}]) for n in (1, 2, 3)])
# 帰属は前の周から持ち越した保留にだけ付くので、聞く時を見る fixture は 2 周以上にする。
hist("q-stuck-listed", [r1_at(1, [{"key": BK, "label": "block"}]),
                        with_q(r1_at(2, [{"key": BK, "label": "block"}]), FQ),
                        with_q(r1_at(3, [{"key": BK, "label": "block"}]), FQ)])
hist("q-mixed", [with_q(r1_at(n, TWO), FQ) for n in (1, 2)])
hist("q-depends", [with_q(r1_at(n, TWO), dict(FQ, depends=[BK2])) for n in (1, 2)])
# 立った周には聞かない。同じ形を 1 周だけにすると、帰属でなく「今ラウンドに立った問い」の印が付く。
hist("q-fresh", [with_q(r1_at(1, TWO), dict(FQ, depends=[BK2]))])
pe = r1_at(1, [{"key": BK2, "label": "block"}])
pe["reviews"]["R2"] = {"status": "premise-invalid", "reason": "1 デプロイ＝1 リポジトリなら識別子は要らない"}
hist("q-premise-escalate", [with_q(pe, {"key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2",
                                        "status": "escalate", "reason": "judge が仮定を実態で確かめた——真"})])
# ループが決めた問い（resolved）は帰属しない＝その阻害は「仕事」。**肯定の文言で確かめる**——
# 「出ないこと」を見る形にすると、対象が消えても異常終了しても緑になる（実測でそうなった）。
# 2 周とも held の Q1 は帰属するので、resolved の Q2 が帰属したら「帰属しない 0 件」になって
# 文言が変わる。つまりこの 1 本で、resolved を数えたら赤くなる。
RQ = {"key": "並び順をどう直すか", "kind": "fork", "origin": BK2,
      "reason": "候補が 2 つ", "options": ["(A) 入口", "(B) 各経路"]}
hist("q-resolved-is-work", [
    with_q(r1_at(1, TWO), FQ, dict(RQ, status="held")),
    with_q(r1_at(2, TWO), FQ, dict(RQ, status="decided", resolution="入口に寄せると決めた")),
])

# 出どころの域が違えば、値が文字列として同じでも別物である。unit の key をリテラル "R2" に
# しても、別の域の問い（premise の origin="R2"）はそのユニットを指したことにならない。
# 平坦な文字列で突き合わせていたとき、これが 3 周続いた [block] の振り分け要求を黙らせる
# 逃げ道だった（実測で再現）。名前を禁じるチェックでなく、域を持ち回る構造で保証している。
kc = [r1_at(n, [{"key": "R2", "label": "block"}]) for n in (1, 2, 3)]
kc[2]["reviews"]["R2"] = {"status": "premise-invalid", "reason": "解くべき問いが立っていない"}
kc[2]["questions"] = [{"key": "前提が立っているか", "kind": "premise", "origin": "R2",
                       "status": "held", "reason": "judge が検算中"}]
hist("domain-separation", kc)

nq1 = r1_at(1, [{"key": BK, "label": "block"}])
nq2 = r1_at(2, [{"key": BK, "label": "block"}])
nq2["questions"] = [FQ]
nq2["reviews"]["R1"] = {"status": "carried_over", "from_round": 1, "reason": "機構の追加なし"}
hist("q-new-r1-carried", [nq1, nq2])
nq2b = clone((nq2))
nq2b["reviews"]["R1"] = {"status": "pass", "reason": "台帳に問いが載ったので再発火。監査した"}
hist("q-new-r1-ran", [nq1, nq2b])
nq1c = clone((nq1)); nq1c["questions"] = [FQ]
hist("q-carried-r1-carried", [nq1c, nq2])
# 同じ key のまま kind / origin / options を総取り替えする（key の新規性では捕まらない形）。
sw2 = clone((nq2))
sw2["questions"] = [dict(FQ, kind="stuck", origin=BK)]
sw2["questions"][0].pop("options")
hist("q-swap-r1-carried", [nq1c, sw2])
# ループが決めた問いが次の周に未決へ戻る（再燃。key は既出なので「新規」では捕まらない）。
rp1 = clone((nq1))
rp1["questions"] = [dict(FQ, status="decided", resolution="入口に寄せると決めた")]
hist("q-reopen-r1-carried", [rp1, nq2])

nc = work / "name-case"; nc.mkdir()
(nc / "round-1.json").write_text(json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")
(nc / "round-2.JSON").write_text(json.dumps(r1_at(2, []), ensure_ascii=False), encoding="utf-8")
# 同じ欠陥の鏡像。受理側を ASCII に狭めただけだと、桁の異体字は「そもそも記録でない」として
# 黙って捨てられる側へ移るだけで、欠陥が入口を移動して残る。
nu = work / "name-unidigit"; nu.mkdir()
(nu / "round-\u0661.json").write_text(json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")
# 持ち越しの from_round は 1 以上・今の周より前（上限の例は VALUE の carry-from-future、これは下限の例）。
# 下限が無いと、素材を一度も見ずに「round 0 の判定を流用」で連続 2 ラウンドが成り立つ。
fz = work / "from-round-zero"; fz.mkdir()
fz1 = r1_at(1, []); fz2 = r1_at(2, [])
fz2["materials"]["consistency"] = {"status": "carried_over", "from_round": 0, "reason": "流用"}
(fz / "round-1.json").write_text(json.dumps(fz1, ensure_ascii=False), encoding="utf-8")
(fz / "round-2.json").write_text(json.dumps(fz2, ensure_ascii=False), encoding="utf-8")
# 3 周の窓の**幅**。連鎖が r2・r3 だけなので、窓が 3 周なら要求は立たない（exit 1）。
# 窓を 2 周に狭めると要求が立って exit 2 になる＝この 1 本が幅を測る。
ww = [r1_at(1, []), r1_at(2, [{"key": BK, "label": "block"}]),
      r1_at(3, [{"key": BK, "label": "block"}])]
hist("stuck-window-width", ww)
# 窓は滑る。同じ連鎖を 1 周のばすと、4 周目の組で初めて要求が立つ。
hist("stuck-window-slide", ww + [r1_at(4, [{"key": BK, "label": "block"}])])
# UTF-8 として読めない記録（「開けない」「JSON でない」と別の診断になることを縛る）。
(work / "badenc").mkdir()
(work / "badenc" / "round-1.json").write_bytes(b'{"base": "\xff\xfe"}')
# 記録の名前は round-<ASCII の桁>.json だけ。区切り・語・拡張子の軸でずれた綴りも黙って捨てない
# （最新ラウンドがこの形だと、記録が 1 つ短いまま「連続 2 ラウンド」の判定に乗る）。
nt = work / "name-tail"; nt.mkdir()
(nt / "round-1.json").write_text(json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")
(nt / "round_2.json").write_text(json.dumps(r1_at(2, []), ensure_ascii=False), encoding="utf-8")
# 退避先のディレクトリとドットファイルは鳴らさない（下位は読まない規約・OS の成果物）。
nok = work / "name-ok"; nok.mkdir()
(nok / "round-1.json").write_text(json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")
(nok / "archive-deadbeef").mkdir()
(nok / ".DS_Store").write_text("x", encoding="utf-8")

# 暴走ガード。毎周べつの [block] が 1 件ずつ残る周を並べる（同じキーが続かないので stuck の振り分け要求は立たない）。
def churn(n):
    return r1_at(n, [{"key": f"src/api/churn.py:step{n} — 周 {n} に出た欠陥", "label": "block"}])
# 阻害 0 で P-R まで済んだ周（r1_at の R3 / R4 は not_applicable なので、そのままだと P-R の飛ばしが阻害に立つ）。
def settled(n):
    r = r1_at(n, [])
    r["reviews"]["R3"] = r["reviews"]["R4"] = {"status": "pass", "reason": "見た"}
    return r
hist("runaway-4", [churn(n) for n in range(1, 5)])
hist("runaway-5", [churn(n) for n in range(1, 6)])
hist("runaway-6", [churn(n) for n in range(1, 7)])
# 5 周目に阻害は消えたが、前の周に在ったので連続 2 ラウンドが立たない（収束していない）。
hist("runaway-5-accounting", [churn(n) for n in range(1, 5)] + [settled(5)])
# 残る阻害が全部、前の周から持ち越した保留の問いに帰属している周でも、上限の周の止める訳は暴走ガード。
hist("runaway-5-waiting", [with_q(r1_at(n, [{"key": BK, "label": "block"}]), FQ) for n in range(1, 6)])
hist("runaway-5-converged", [churn(n) for n in range(1, 4)] + [settled(4), settled(5)])
hist("runaway-6-converged", [churn(n) for n in range(1, 5)] + [settled(5), settled(6)])
# 上限を越えた周に前提不成立が確定した。止める訳は前提不成立が先で、越えた知らせも落とさない。
pe6 = churn(6)
pe6["reviews"]["R2"] = {"status": "premise-invalid", "reason": "1 デプロイ＝1 リポジトリなら識別子は要らない"}
hist("runaway-6-premise", [churn(n) for n in range(1, 6)] + [with_q(pe6, {
    "key": "解くべき問いが立っているか", "kind": "premise", "origin": "R2",
    "status": "escalate", "reason": "judge が仮定を実態で確かめた——真"})])

th2 = r1_at(2, [{"key": BK, "label": "block"}])
th2["questions"] = [{"key": "新規が出続ける", "kind": "thrash", "status": "held", "reason": "件数が落ちない"}]
hist("q-thrash-silent", [r1_at(1, [{"key": BK, "label": "block"}]), th2])

sd = [r1_at(n, TWO) for n in (1, 2, 3)]
sd[2]["questions"] = [dict(FQ, origin=BK2, depends=[BK])]
hist("q-stuck-via-depends", sd)

# 縛るのは「まだ聞く気がある問い」だけで、resolved には何も要求しない（緩める向きの 2 本）。
rog = r1_at(1, [{"key": BK, "label": "block"}])
rog["questions"] = [dict(FQ, origin="src/gone.py — 直って消えたキー", status="resolved",
                         resolution="修正で形が変わり岐路が消えた")]
hist("q-resolved-origin-gone", [rog])
rso = r1_at(1, [{"key": BK, "label": "block"}])
rso["questions"] = [{"key": "別 PR に積むか", "kind": "split", "origin": BK, "status": "decided",
                     "reason": "目的の外に見えた", "resolution": "目的の内側と分かったので本 PR で直す"}]
hist("q-resolved-split-open", [rso])

mid = [r1_at(n, TWO) for n in (1, 2, 3)]
mid[1]["questions"] = [dict(FQ, origin="src/none.py — 無い")]
mid[2]["questions"] = [dict(FQ, origin="src/none.py — 無い")]
hist("q-origin-missing-mid", mid)

hist("round-zero", [r1_at(1, [])])
hist("round-dup", [r1_at(1, []), r1_at(2, [])])
(work / "round-dup" / "round-01.json").write_text(
    json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")
(work / "round-zero" / "round-0.json").write_text(
    json.dumps(r1_at(1, []), ensure_ascii=False), encoding="utf-8")

cz = clone((templates["round-1"]))
cz["materials"]["local_review"] = {"status": "found", "count": 0, "detail": "0 件だった"}
write("count-zero", cz, num=1)
ce = clone((templates["round-1"]))
ce["materials"]["consistency"] = {"status": "clean", "checked": ""}
write("checked-empty", ce, num=1)
cf = clone((templates["round-1"]))
# **整数は別**——`count: 0` は「見たが 0 件」で正当（その腕は count-zero）。
cf["materials"]["consistency"] = {"status": "clean", "checked": False}
cn = clone((templates["round-1"]))
cn["materials"]["consistency"] = {"status": "clean", "checked": 0}
write("checked-number", cn, num=1)
write("checked-false", cf, num=1)

# defer が 1 ラウンド記録から消えてから [block] で戻る。台帳が隣の 1 ラウンドしか見ないと
# 新証拠なしで素通りし、しかも「（新規）」と事実に反する注記が付いていた。
hist("ledger-gap", [
    r1_at(1, [{"key": LK, "label": "suggest", "disposition": "defer",
               "reason": "共有面を触るので別の変更で扱う"}]),
    r1_at(2, []),
    r1_at(3, [{"key": LK, "label": "block"}]),
])

# JSON として読めない記録と、深いネスト（json モジュールが JSONDecodeError 以外を投げる例）。
for nm, body in (("truncated", '{ "base": '), ("deep", "[" * 100000 + "]" * 100000)):
    (work / nm).mkdir(exist_ok=True)
    (work / nm / "round-1.json").write_text(body, encoding="utf-8")
# 研究記録・診断記録はファイル渡しなので、同じ深いネストを**単体のファイルとしても**置く。
# `$WORK/deep.json` はどこでも作られておらず、それを渡す 2 本の腕は「開けない」で exit 2 に
# なって緑だった——名乗った性質（深いネストでも 1 と区別して落ちる）を一度も測っていない。
(work / "deep.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
# 「開けない」の腕。round-1.json がディレクトリだと open が OSError を投げる。
(work / "unreadable" / "round-1.json").mkdir(parents=True)
PY
}

echo "review-record.py"
R1="$CL/templates/round-1.example.json"   # 下の「引数が多すぎる」の腕で 2 つ目の引数に使う
# 変数に詰めて展開すると、python のパスにスペースがあるだけで壊れる（Windows で起きる）。
RECORD="$CL/scripts/review-record.py"


write_broken_records || { echo "  FAIL 壊した記録を作れない"; fail=1; }

expect_output 1 "前ラウンドの記録が無い" "round-1 だけの記録は、比較の欠落を阻害要因に数える" \
    "$PY_BIN" "$RECORD" "$WORK/tmpl-1"
expect_output 1 "前ラウンドに阻害要因が 4 件あった" "解消した直後のラウンドは連続 2 ラウンドの 1 ラウンド目" \
    "$PY_BIN" "$RECORD" "$WORK/tmpl-12"
# 人に聞く時は機械が帰属で決める。**立った周には帰属しない**ので、round-1 だけの記録では
# 「聞く時」の行がどれも出ず、問いが指している阻害要因に「今ラウンドに立った問い」の印が付く。
expect_output 1 "（今ラウンドに立った問い——再審は次の周）" \
    "問いが立った周には帰属せず、印だけが付く" "$PY_BIN" "$RECORD" "$WORK/tmpl-1"
# **セクションごと、行数まで縛る。** 「scalar 'doc_lines': 120 → 135」という綴りは `scalar_changes` と
# `history` の 2 経路から出るので、その 1 行だけを見る形は**どちらを殺しても緑**だった（実測:
# scalar_changes を丸ごと無効化しても、`now > before` を `>=` や `!=` にしても全件緑）。セクションの
# 見出しは片方しか出さず、直後の 2 行までを期待に含めれば「増えていないものが混ざる」退行も赤になる。
expect_output 1 $'増えた scalar（阻害要因ではない。相殺する削除があるか R1 に見せろ）:\n  - scalar \'doc_lines\': 120 → 135\n  - scalar \'comment_ratio_pct\': 18 → 21\n持ち越し' \
    "増えた scalar だけを、増えた scalar のセクションに出す" "$PY_BIN" "$RECORD" "$WORK/tmpl-12"
expect_output 0 "連続 2 ラウンド" "2 ラウンド続けて阻害なしなら exit 0" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "これは収束の宣言ではない" "阻害なしを収束と名乗らない" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "素材 prior_decisions: round 1 の判定を流用（2 ラウンド前）" "持ち越しは実際に見たラウンドと古さを見せる" \
    "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 '"exit": 0, "stop": null, "text": "' "--json は exit 0 で stop が null" "$PY_BIN" "$RECORD" --json "$WORK/hist"
expect_output 1 '"exit": 1, "stop": null, "text": "' "--json は仕事が残る周で stop が null" \
    "$PY_BIN" "$RECORD" --json "$WORK/tmpl-1"
expect_output 1 "前ラウンドの記録が無い" "--json でも人向けの文を落とさず text に入れる（標準出力は JSON だけ）" \
    "$PY_BIN" "$RECORD" --json "$WORK/tmpl-1"


# 記録が不正（exit 2）。1 と混ざると「非収束」と誤読され、収束を永久に宣言できなくなる。
# **期待メッセージまで検査する**（理由は冒頭の expect_output の段）。
while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 2 "$msg" "不正な記録は 1 と区別して落ちる: $m" "$PY_BIN" "$RECORD" "$WORK/$m"
done <<'CASES'
drop-material|素材 'hygiene' の返答が無い
drop-defer-reason|defer に構造的理由が無い
drop-base|必須のフィールド 'base' が無い
drop-round|必須のフィールド 'round' が無い
bad-base|base が違う
bad-round|ファイル名の番号と違う
bad-status|status が不正
clean-without-checked|'checked' が要る
bad-label|label が不正
drop-key|key が無い
drop-reviews|必須のフィールド 'reviews' が無い
drop-review-R3|R3 の verdict が無い
bad-review-status|R1 の status が不正
review-only-R2|R1 は premise-invalid にできない
review-only-R34|R1 は not_applicable にできない
pass-without-reason|R3 は status=pass なので 'reason' が要る
carry-without-from|'from_round' が要る
carry-from-future|今ラウンド（2）より前でない
carry-from-not-applicable|前ラウンドが not_applicable なので持ち越せない
not-object|記録の最上位が object でない
bad-round-type|'round' が整数でない
bad-round-bool|'round' が整数でない
round-below-one|'round' が 1 以上でない
bad-materials-type|'materials' が object でない
bad-units-type|'units' が配列でない
bad-unit-type|units[0] が object でない
bad-reviews-type|'reviews' が object でない
bad-from-round-type|'from_round' は数で書け
bad-scalars-type|'scalars' が object でない
null-scalars|'scalars' が object でない
unhashable-status|想定外の例外（TypeError）
drop-worktree-check|必須のフィールド 'worktree_check' が無い
bad-worktree-status|worktree_check の status が不正
restored-without-what|worktree_check は status=restored なので 'restored' が要る
bad-worktree-type|'worktree_check' が object でない
CASES
expect_output 2 '"exit": 2, "stop": null, "text": ' "--json は不正な記録でも exit 2 と stop null の JSON を出す" \
    "$PY_BIN" "$RECORD" --json "$WORK/drop-base"

expect_output 2 "今ラウンド（1）より前でない" "初回ラウンドに持ち越しは書けない" \
    "$PY_BIN" "$RECORD" "$WORK/r1-carry"

# 2 ラウンド目以降でしか発火しない突合（round-3 を壊し round-2 と比べる）。
while IFS='|' read -r code m msg; do
    [ -n "$m" ] || continue
    expect_output "$code" "$msg" "前ラウンドとの突合: $m" "$PY_BIN" "$RECORD" "$WORK/$m"
done <<'CASES'
2|carry-chain-broken|持ち越しが連鎖していない
2|review-carry-chain-broken|R2 の from_round（1）が前ラウンド（2）でない
2|reopen-without-evidence|reopen_evidence が無い
1|reopen-with-evidence|既受容 defer の再審。新証拠: 本番ログで上限超過のクエリを 3 件観測
1|skip-PR|R3 が not_applicable だが、P-R への到達を妨げる阻害要因が記録に無い
1|redesign|R2 が redesign-needed
1|premise-invalid|収束を宣言せずユーザーに諮れ
1|unverifiable|収束を宣言せずユーザーに諮れ
1|review-not-run|R4 が not_run
0|defer-dropped|台帳には残る
0|defer-dropped|[人へ] fork
1|material-awaiting|素材 'consistency' が人の起動待ち
1|material-not-run|素材 'hygiene' が未実施
2|dup-key|突合の識別子なので 1 ラウンドに 1 つ
1|found-no-units|素材が found なのに units が空
CASES
expect_output 1 "P1 の前後の作業ツリーの突合が未実施: P1 の前に取り忘れた" \
    "P1 の前後の作業ツリーの突合を取らなかった周は、ほかに阻害が無くても収束しない" "$PY_BIN" "$RECORD" "$WORK/worktree-not-run"
expect_output 1 "残存——過去のラウンドにも在った" "同じ [block] キーが 2 ラウンド残れば残存の印を出す" \
    "$PY_BIN" "$RECORD" "$WORK/stuck"

# 問いの台帳（1 ラウンド内）。
while IFS='|' read -r m msg; do
    [ -n "$m" ] || continue
    expect_output 2 "$msg" "問いの台帳: $m" "$PY_BIN" "$RECORD" "$WORK/$m"
done <<'CASES'
q-split-on-do-now|split の origin / depends が [block] / do-now
q-split-on-block|split の origin / depends が [block] / do-now
q-bad-kind|kind が不正
q-bad-status|status が不正
q-without-reason|'reason' が要る
q-fork-one-option|options は選択肢 2 つ以上の配列
q-resolved-without-resolution|'resolution' が要る
q-origin-missing|origin が今ラウンドの units にも defer 台帳にも無い
q-awaiting-unlisted|素材 'main_path_observation' が awaiting_human なのに問いの台帳に無い
q-awaiting-origin-clean|awaiting の origin 'hygiene' が awaiting_human でない
q-review-unlisted|R1 が unverifiable なのに問いの台帳に無い
q-premise-origin-mismatch|premise の origin R2 が premise-invalid でない
q-dup-key|の key が重複: x
q-unit-unknown-field|知らないフィールドが在る: dispositon
q-not-list|'questions' が配列でない
q-drop|必須のフィールド 'questions' が無い
q-not-object|questions[2] が object でない
q-no-key|に key が無い（周をまたぐ突合に使う
q-empty-reason|'reason' が空（きっかけ・根拠を書け）
q-depends-type|depends は、この答え待ちで手を止めるユニットの key の配列
q-fork-options-type|options は選択肢 2 つ以上の配列
q-origin-field-missing|なので origin が要る（origin は当該ユニットの key
q-awaiting-origin-not-material|なので origin は素材名
q-review-origin-not-r|なので origin は R1〜R4
q-thrash-with-origin|なので origin / depends を持てない
q-thrash-with-depends|なので origin / depends を持てない
q-awaiting-depends-missing|depends が今ラウンドの units にも defer 台帳にも無い
q-fork-options-empty-item|options は選択肢 2 つ以上の配列
q-depends-item-type|depends は、この答え待ちで手を止めるユニットの key の配列
q-premise-unlisted|R2 が premise-invalid なのに問いの台帳に無い
q-review-origin-status-unverifiable|の origin R2 が unverifiable でない
q-no-open-via-depends|rule の origin / depends が [block] / do-now
q-awaiting-listed-resolved|が awaiting_human なのに問いの台帳に無い
CASES
# 問いの台帳（周またぎ）と、人に聞く時の判定。
expect_output 2 "前ラウンドの問い（held）が今ラウンドの台帳に無い" "保留した問いは黙って落とせない" \
    "$PY_BIN" "$RECORD" "$WORK/q-dropped"
expect_output 2 "前ラウンドの問い（escalate）が今ラウンドの台帳に無い" "人へ回した問いも黙って落とせない" \
    "$PY_BIN" "$RECORD" "$WORK/q-dropped-escalate"
expect_output 2 "depends が今ラウンドの units にも defer 台帳にも無い" \
    "出どころの実在検査は depends にも当たる（綴り違いが黙って無効にならない）" \
    "$PY_BIN" "$RECORD" "$WORK/q-depends-missing"
# 期待は長い文言で。「問いの台帳に無い」は「素材が awaiting_human なのに」「R が … なのに」の
# 2 つの診断にも出るので、短いままだと別の理由で落ちても通る（実測: 中立化を止めた記録では、
# stuck の検査を完全に殺しても exit 2 かつこの語を含んで検査が通った）。
expect_output 1 "[block] 未解消" \
    "決着しても出どころが開いているうちは decided で、台帳から降りない（要求を満たす）" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-decided"
expect_output 2 "出どころが [block] / do-now のまま resolved" \
    "出どころが開いたまま resolved と書けない（1 件置いて要求を永久に黙らせる形を塞ぐ）" \
    "$PY_BIN" "$RECORD" "$WORK/q-resolved-while-open"
# この腕が落ちる理由は「kind が違う」ではなく「出どころを持たない種類は origin を書けない」。
# **種類による絞りは機械にもう無い**——出どころの key 空間を分けたので恒真になり、削ってある。
expect_output 2 "2 ラウンド連続の残存＝stuck）のに問いの台帳に無い" \
    "出どころを持たない種類を置いても stuck の振り分け要求は満たされない" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-other-kind"
expect_output 1 "残る阻害要因は保留の問いに帰属するものだけ（1 件）" \
    "R1〜R4 の人に諮る verdict も保留の問いに帰属する" \
    "$PY_BIN" "$RECORD" "$WORK/human-repeat"
expect_output 1 "（保留の問いに帰属——答えを待っている）" \
    "人の起動待ちの素材も保留の問いに帰属する" \
    "$PY_BIN" "$RECORD" "$WORK/q-material-attribution"
expect_output 2 "origin が今ラウンドの units にも defer 台帳にも無い" \
    "出どころの実在検査は round 1 にも掛かる" \
    "$PY_BIN" "$RECORD" "$WORK/q-origin-missing-round1"
# 前提不成立の短絡は「premise」かつ「escalate」の両方が要る。**載せた周には聞かない**が
# ここでも効く——held のうちは出さない。これはこの設計の要で、どちらの条件も腕が無かった。
expect_output 1 "保留の問いに帰属する阻害要因 1 件は聞くのを待て——帰属しない 1 件を先に直せ" \
    "前提不成立でも、問いが held のうちは短絡しない（載せた周には聞かない）" \
    "$PY_BIN" "$RECORD" "$WORK/q-premise-not-escalate"
expect_output 1 "残る阻害要因は保留の問いに帰属するものだけ（1 件）" \
    "premise 以外の escalate では前提不成立を出さない" \
    "$PY_BIN" "$RECORD" "$WORK/q-escalate-not-premise"
expect_output 2 "2 ラウンド連続の残存＝stuck）のに問いの台帳に無い" "同じ [block] が 3 周続けば台帳への記載を要求する" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-unlisted"
expect_output 1 "残る阻害要因は保留の問いに帰属するものだけ（1 件）" "残る阻害が保留の問いだけなら「聞く時」を出す" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-listed"
expect_output 1 "（今ラウンドに立った問い——再審は次の周）" \
    "同じ形でも、問いが立った周には帰属せず印だけが付く（立った周には聞かない）" \
    "$PY_BIN" "$RECORD" "$WORK/q-fresh"
expect_output 1 "帰属しない 1 件を先に直せ" \
    "ループが決めた問い（decided）の阻害要因は仕事であって、聞く時ではない" \
    "$PY_BIN" "$RECORD" "$WORK/q-resolved-is-work"
expect_output 1 "（保留の問いに帰属——答えを待っている）" "帰属する阻害要因の行に印が付く" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-listed"
expect_output 1 "帰属しない 1 件を先に直せ" "帰属しない阻害が残るうちは聞かない" \
    "$PY_BIN" "$RECORD" "$WORK/q-mixed"
# do-now の見出しを縛る腕が 1 本も無く、[block] の見出しに潰しても全件緑だった。
expect_output 1 "[suggest] do-now 未対応" "do-now の行は [block] と別の見出しで出る" \
    "$PY_BIN" "$RECORD" "$WORK/tmpl-1"
expect_output 1 "残る阻害要因は保留の問いに帰属するものだけ（2 件）" "depends に挙げたユニットの阻害も問いに帰属する" \
    "$PY_BIN" "$RECORD" "$WORK/q-depends"
expect_output 1 "前提不成立が確定（escalate）" "premise の escalate は他の阻害の帰属を問わず「聞く時」" \
    "$PY_BIN" "$RECORD" "$WORK/q-premise-escalate"
# --json は止める訳を ASCII のキーで出す（プログラムの読み手は文言でなくこのキーで周の分岐を決める）
expect_output 1 '"exit": 1, "stop": "premise_escalate", "text": ' "--json は前提不成立の確定を stop のキーで出す" \
    "$PY_BIN" "$RECORD" --json "$WORK/q-premise-escalate"
expect_output 1 '"exit": 1, "stop": "work_exhausted", "text": ' "--json は答え無しに進める仕事が無いことを stop のキーで出す" \
    "$PY_BIN" "$RECORD" --json "$WORK/q-depends"
# 暴走ガード（上限 5 周）。上限の周に収束していなければ止める合図を出し、上限の手前と、上限の周の収束では出さない。
expect_output 1 '"exit": 1, "stop": null, "text": ' "暴走ガードは上限の手前の周では止める合図を出さない" \
    "$PY_BIN" "$RECORD" --json "$WORK/runaway-4"
expect_output 1 "暴走ガード（総ラウンドの上限）に達した（round 5・上限 5）" "上限の周に阻害が残れば暴走ガードとして止める" \
    "$PY_BIN" "$RECORD" "$WORK/runaway-5"
expect_output 1 '"exit": 1, "stop": "round_limit", "text": ' "--json は暴走ガードを stop のキーで出す" \
    "$PY_BIN" "$RECORD" --json "$WORK/runaway-5"
expect_output 1 '"exit": 1, "stop": "round_limit", "text": ' "上限の周に阻害が消えても、連続 2 ラウンドが立たなければ暴走ガードで止める" \
    "$PY_BIN" "$RECORD" --json "$WORK/runaway-5-accounting"
expect_output 1 '"exit": 1, "stop": "round_limit", "text": ' "上限の周は、残る阻害が保留の問いに帰属するだけでも止める訳を暴走ガードにする" \
    "$PY_BIN" "$RECORD" --json "$WORK/runaway-5-waiting"
# 台本は出力を $(...) で捕るので末尾の改行が落ち、末尾の改行を含む期待は当たらない。「後ろに何も続かない」は pytest の側
# （review_record_cases.py の runaway-5-converged）が見る
expect_output 0 "持ち越しが古すぎないかは人が見ろ。" "上限の周に収束したら暴走ガードの知らせを足さない" \
    "$PY_BIN" "$RECORD" "$WORK/runaway-5-converged"
expect_output 1 "上限を 1 周越えている——人が続けると決めた周でないなら" "上限を越えた周の記録は不正にせず、止める合図に越えた周の数を添える" \
    "$PY_BIN" "$RECORD" "$WORK/runaway-6"
expect_output 0 "上限を 1 周越えている——人が続けると決めた周でないなら" "上限を越えた周に収束しても、越えたことを知らせる" \
    "$PY_BIN" "$RECORD" "$WORK/runaway-6-converged"
expect_output 1 $'ここで止めて聞け（最終報告の冒頭）。\n上限を 1 周越えている' \
    "上限を越えた周に前提不成立が確定したら、止める訳は前提不成立にして、越えた知らせも出す" "$PY_BIN" "$RECORD" "$WORK/runaway-6-premise"
expect_output 2 "2 ラウンド連続の残存＝stuck）のに問いの台帳に無い: R2" \
    "unit の key が R の名前と同じでも、別の域の問いはそのユニットを指したことにならない" \
    "$PY_BIN" "$RECORD" "$WORK/domain-separation"
# 台帳を監査する経路は R1 しか無いので、問いが新しく載った周に R1 を持ち越すと監査が走らない。
expect_output 2 "台帳の未決の問いが前ラウンドから変わったのに R1 が carried_over" \
    "問いが載った周に R1 を持ち越した記録は不正" "$PY_BIN" "$RECORD" "$WORK/q-new-r1-carried"
# **key の新規性だけを見ていたとき素通りした 2 形。** どちらも台帳の中身は動いている。
expect_output 2 "台帳の未決の問いが前ラウンドから変わったのに R1 が carried_over" \
    "同じ key のまま中身を総取り替えした周も、R1 を持ち越せない" \
    "$PY_BIN" "$RECORD" "$WORK/q-swap-r1-carried"
expect_output 2 "台帳の未決の問いが前ラウンドから変わったのに R1 が carried_over" \
    "ループが決めた問いが未決に戻った周も、R1 を持ち越せない" \
    "$PY_BIN" "$RECORD" "$WORK/q-reopen-r1-carried"
expect_output 1 "[block] 未解消" "同じ形でも R1 を走らせていれば通る（対照）" \
    "$PY_BIN" "$RECORD" "$WORK/q-new-r1-ran"
expect_output 1 "[block] 未解消" "持ち越した問いだけの周は R1 も持ち越してよい（縛るのは新しく載った問い）" \
    "$PY_BIN" "$RECORD" "$WORK/q-carried-r1-carried"
expect_output 2 "は記録の名前でない" "大小が違うだけのファイルを黙って捨てない" \
    "$PY_BIN" "$RECORD" "$WORK/name-case"
# 受理は厳しく（ASCII の桁だけ）、見逃しの検知は広く（Unicode の桁も拾う）。入口の片方を
# 狭めただけだと、欠陥はもう片方の入口へ移動して残る。
expect_output 2 "は記録の名前でない" "桁の異体字のファイル名も黙って受理せず、黙って捨てもしない" \
    "$PY_BIN" "$RECORD" "$WORK/name-unidigit"
# **最新ラウンドが消える形。** 欠番検査は 1..max しか見ないので、末尾の欠落は赤くならない。
expect_output 2 "は記録の名前でない" "正規表現の軸に載らない綴りでも、最新ラウンドを黙って捨てない" \
    "$PY_BIN" "$RECORD" "$WORK/name-tail"
expect_output 1 "前ラウンドの記録が無い" "退避先のディレクトリと OS の成果物では鳴らさない（対照）" \
    "$PY_BIN" "$RECORD" "$WORK/name-ok"
# 「聞く時」の 3 分岐はどれも通らない周。台帳の数え直しが exit 1 側にも要る。
expect_output 1 "台帳に未決の問いが 1 件（うち人へ 0 件）" \
    "出どころで手を止めない問いだけが残る周も、台帳が黙って終わらない" \
    "$PY_BIN" "$RECORD" "$WORK/q-thrash-silent"
expect_output 2 "2 ラウンド連続の残存＝stuck）のに問いの台帳に無い" \
    "連鎖のキーを depends に並べても stuck の振り分け要求は満たされない（見るのは origin）" \
    "$PY_BIN" "$RECORD" "$WORK/q-stuck-via-depends"
expect_output 2 "round 4: 同じ [block] が 3 ラウンドの記録に続けて在る" \
    "3 周の窓は滑る（連鎖が 1 周のびると、次の組で要求が立つ）" \
    "$PY_BIN" "$RECORD" "$WORK/stuck-window-slide"
# 未決だけを縛る絞りを、緩める向きで 2 本。resolved はループが決めた跡なので、機械は縛らない。
expect_output 1 "[block] 未解消" "ループが決めた問いの出どころは、記録から消えていてよい" \
    "$PY_BIN" "$RECORD" "$WORK/q-resolved-origin-gone"
expect_output 1 "[block] 未解消" "ループが決めた split（decided）は、開いた [block] を指していてよい" \
    "$PY_BIN" "$RECORD" "$WORK/q-resolved-split-open"
expect_output 2 "round 2: questions[0] の origin" "出どころの実在検査は中間のラウンドにも掛かる" \
    "$PY_BIN" "$RECORD" "$WORK/q-origin-missing-mid"

# 前のレビューの記録が同じディレクトリに残っている形。手順書は消すなと言っているので、
# 止まるだけでなく退避先を案内できていることまで縛る。
expect_output 2 "混ざっていないか" "別レビューの記録が混ざったら、退避の案内を出して止まる" \
    "$PY_BIN" "$RECORD" "$WORK/mixed-base"
# 消えた [block] の報告。defer 側にだけ在って block 側に無いと、未解消の [block] を
# 記録から落とすだけで阻害要因が 0 になり、収束の分岐に乗る。
expect_output 1 "過去のラウンドの [block] で今ラウンドの記録に無いキー" \
    "前ラウンドの [block] が記録から消えたら報告する（defer 側との非対称を消す）" \
    "$PY_BIN" "$RECORD" "$WORK/block-dropped"
expect_output 2 "前ラウンドが unverifiable なので持ち越せない" \
    "人に諮る verdict を持ち越すと記録の不正になる（阻害要因から消えるため）" \
    "$PY_BIN" "$RECORD" "$WORK/carry-from-human"
# 正直な書き方＝同じ値をもう一度書く。これなら毎ラウンド阻害要因として数えられる。
expect_output 1 "R1 が unverifiable（収束を宣言せずユーザーに諮れ）" \
    "人に諮る verdict は、同じ値を書き直せば毎ラウンド数えられる" \
    "$PY_BIN" "$RECORD" "$WORK/human-repeat"
expect_output 2 "1 から始まる番号でない" "round-0.json を黙って捨てない" \
    "$PY_BIN" "$RECORD" "$WORK/round-zero"
expect_output 2 "同じ番号" "ゼロ詰めの別名が同じ番号に潰れるのを落とす" \
    "$PY_BIN" "$RECORD" "$WORK/round-dup"
expect_output 1 "収束を妨げるもの" "count: 0 を「値が無い」と言わない" \
    "$PY_BIN" "$RECORD" "$WORK/count-zero"
expect_output 2 "が空（何を見たかを書け）" "空文字は欠落と分けて診断する" \
    "$PY_BIN" "$RECORD" "$WORK/checked-empty"
expect_output 2 "from_round が 1 以上でない" \
    "存在しないラウンド 0 からの流用を落とす（外すと素材を一度も見ずに収束できる）" \
    "$PY_BIN" "$RECORD" "$WORK/from-round-zero"
expect_output 1 "（残存——過去のラウンドにも在った）" \
    "連鎖が 2 周ぶんなら、3 周の窓では台帳への記載を要求しない（窓の幅を測る）" \
    "$PY_BIN" "$RECORD" "$WORK/stuck-window-width"
expect_output 2 "UTF-8 として読めない" "UTF-8 でない記録は「開けない」「JSON でない」と別の診断で落ちる" \
    "$PY_BIN" "$RECORD" "$WORK/badenc"
expect_output 2 "が空（何を見たかを書け）" "縮退値（false / [] / {}）で明示返答のフィールドを埋められない" \
    "$PY_BIN" "$RECORD" "$WORK/checked-false"
# 免除を**型**（整数なら通す）で持っていたとき、文を要求するフィールドに 0 を書いて全部素通りした。
# 免除の単位はフィールドの名前（NUMERIC_FIELDS）で、count / from_round だけが数で埋まる。
expect_output 2 "が空（何を見たかを書け）" "文を要求するフィールドに数を書いても「埋まっている」にならない" \
    "$PY_BIN" "$RECORD" "$WORK/checked-number"
expect_output 2 "reopen_evidence が無い" "1 ラウンド記録から落としても、台帳は全ラウンドの和なので再審を止める" \
    "$PY_BIN" "$RECORD" "$WORK/ledger-gap"
expect_output 0 "履歴（round 1〜3" "ディレクトリを渡すと全ラウンドの履歴を出す" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "問いの台帳（人に聞く候補。載せた周には聞かない" "台帳の問いは阻害要因にせず、人に聞く候補として出す" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "r1:held(awaiting) → r2:resolved(awaiting) → r3:—" "問いの推移を履歴に出す（決めた問いは次の周から消えてよい）" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "問いの台帳の件数（保留・人へ・ループが決めた）: 1・0・0 → 1・0・1 → 1・1・0" "台帳の件数の推移を出す" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 1 "問いの台帳の件数（保留・人へ・ループが決めた）: 0・0・0 → 0・0・0 → 0・0・1" \
    "出どころが開いたままの decided も「ループが決めた」に数える（件数から黙って消さない）" "$PY_BIN" "$RECORD" "$WORK/q-stuck-decided"
expect_output 0 "台帳に未決の問いが 2 件（うち人へ 1 件）" \
    "阻害要因が 0 でも、台帳に未決が残っていれば判定行がそう言う" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 0 "要対応（[block]＋do-now）の件数: 3 → 0 → 0" "要対応の件数の推移を出す" "$PY_BIN" "$RECORD" "$WORK/hist"
expect_output 2 "round-2.json が無い" "連番に穴があれば履歴を出さずに落ちる" "$PY_BIN" "$RECORD" "$WORK/hist-gap"
expect_output 0 "r1:block → r2:— → r3:nit（消えて 1 回戻った）" "直したはずのキーが戻れば履歴に印を付ける" \
    "$PY_BIN" "$RECORD" "$WORK/hist-return"
# 2 ラウンド目に初出しただけのキーは「戻った」ではない。**行末の改行まで期待に含める**ことで
# 「注記が付いていない」を肯定で言う——「出ないこと」を grep で見る形は、対象が消えても
# 異常終了しても緑になる（このセクションでもう 1 本が実際にそうなっていた）。
# **引用は ANSI-C（$'…'）でなければならない。** `"$(printf '…\n')"` はコマンド置換が末尾の
# 改行を落とすので期待からも改行が消え、注記が付いた出力にも一致する——実測: この形にして
# いたとき、初出を「戻った」と数える変異を当てても全件緑のままだった（肯定形に直したつもりが、
# 同じ恒真をもう 1 本作っていた）。
expect_output 0 $'r1:— → r2:suggest/defer → r3:suggest/defer\n' \
    "初出のキーを「戻った」と数えない（注記が付かない）" "$PY_BIN" "$RECORD" "$WORK/hist"

# 記録に到達できない場合も 2（契約は冒頭 `review-record.py` の docstring が正本）。
expect_output 2 "JSON として読めない" "壊れた JSON は 1 と区別して落ちる" \
    "$PY_BIN" "$RECORD" "$WORK/truncated"
expect_output 2 "ディレクトリでない" "記録のディレクトリでないものを渡したら 1 と区別して落ちる" \
    "$PY_BIN" "$RECORD" "$WORK/does-not-exist"
expect_output 2 "開けない" "読めない記録は 1 と区別して落ちる" \
    "$PY_BIN" "$RECORD" "$WORK/unreadable"
expect_exit 2 "引数なしは 1 と区別して落ちる" "$PY_BIN" "$RECORD"
expect_exit 2 "引数が多すぎる場合も 1 と区別して落ちる" "$PY_BIN" "$RECORD" "$WORK/tmpl-12" "$R1"
# **ここは終了コードだけを見る。** どの経路で 2 になるかは環境で変わる——再帰上限に達すれば
# 境界が受け、達しなければ最上位の型検査が受ける（macOS は 10 万段でも読み切る）。例外名を
# 検査すると、緑が環境の性質を映すだけになる。境界そのものは上の BOUNDARY の unhashable-status が例外名（TypeError）まで検査している。
expect_exit 2 "深いネストの JSON も 1 と区別して落ちる（経路は環境で変わる）" \
    "$PY_BIN" "$RECORD" "$WORK/deep"

