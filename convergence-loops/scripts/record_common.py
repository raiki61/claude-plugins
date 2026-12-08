#!/usr/bin/env python3
"""検証器 4 本（<loop>-record.py）が共有する土台——契約の 3 値を守る口と、出力を UTF-8 にする口と、記録を読む口と、型を確かめる部品。

**なぜ共有できるか。** 検証器は手順書が `scripts/<loop>-record.py` としてプラグインの中のパスで呼ぶ
（2026-12-06 に消した graphloops の find_validator も、同じ置き場から解決していた）。どの入れ方でも `scripts/` ごと在るので、
隣を import できる。
以前は「1 本ずつ配る前提で共有モジュールを持たない」として写していたが、**写しは黙って割れた**
（実測 2026-09-14: `fail` が `_rows` より後ろに在る本が 1 つあり、契約の 3 値のうち exit 2 が潰れて
未処理例外の exit 1 になっていた）。順序の不変条件はここに 1 回だけ在ればよい。

**代償**（承知の上で受ける）: `--validator /どこか/自作.py` で外のファイルを指すときは、この本文も
隣に置くことになる。単体で持ち出せる性質が 1 つ減る。検証器でない `dep-names.py`・`comment_ratio.py` も出力を UTF-8 にする
関数だけをここから読むので、`scripts/` ごと在ることを前提にする（隣に無いと import の時に exit 1 で落ちる）。

契約の 3 値: 0 = 収束 / 1 = 阻害要因あり / 2 = 記録が不正。**`fail` はこのファイルの先頭に置く**
——`_rows` と `_tables` はインポート時に呼ばれるので、`fail` が後ろに在ると属性の書き忘れが
NameError（未処理例外の exit 1）になり、「記録が不正」と「阻害要因あり」の区別が付かなくなる。
"""
import collections
import json
import sys

def fail(msg):
    print(f"記録が不正: {msg}", file=sys.stderr)
    sys.exit(2)

# 阻害要因の一覧を会話に出す上限（docs/standards/agent-output.md の決まり 1・2）。全部は記録に在り、出した分を直して
# 打ち直せば次が出る。判定（終了コード・止める訳）は全件で数えるので、上限は出す量だけを絞る
BLOCKERS_SHOWN = 20

def run(main):
    """`main` を走らせる。**終了コードの契約を担保するのはここ 1 箇所**——想定外の例外は未処理のままだと exit 1
    （阻害要因あり）になるので、記録の不正（2）に倒す。

    訳には、記録の誤りか検証器の欠陥かを機械が分けられないことと、次の手と、traceback を残した場所を書く
    （docs/standards/agent-output.md の決まり 3。型の名前だけでは、直して打ち直すのか止めて知らせるのかが決まらない）。"""
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        fail(f"想定外の例外（{type(e).__name__}）: {e}——記録の誤り（形や型の違う値）か、この検証器の欠陥かは機械に分けられない。"
             f"{_save_traceback()}。traceback で落ちた行を見て、その行が読む記録の値を確かめ、誤りなら直して打ち直す。"
             "記録が正しいなら検証器の欠陥なので、打ち直さずに止めて人に知らせる（traceback のファイルを添える）")

def _save_traceback():
    """処理中の例外の traceback を一時ファイルに書き、在り処を言う句を返す。書けなければ例外の場所だけを言う。
    **ここから例外を出さない**——例外の口の中で上がると契約の 2 が 1 に化けるので、何が起きても握る（記録の孤立サロゲートが
    traceback に載っても書けるよう errors="replace"）。検証器は記録を書き換えないので、残す物はこれだけ。ファイルは消さない
    （人に知らせるときに添える物なので、OS の一時の置き場の掃除に任せる）"""
    import os
    import tempfile
    import traceback
    tb = sys.exc_info()[2]   # 元の例外の場所（下の except の中では、書けなかった側の例外に替わる）
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="replace", delete=False, suffix=".txt",
                                         prefix=os.path.basename(sys.argv[0] or "record") + "-traceback-") as f:
            f.write(traceback.format_exc())
        return f"traceback は {f.name} に書いた"
    except Exception:
        try:
            frames = traceback.extract_tb(tb)
            at = f"（例外の場所: {frames[-1].filename}:{frames[-1].lineno}）" if frames else ""
        except Exception:
            at = ""
        return f"traceback はファイルに書けなかった{at}"

def utf8_output():
    """標準出力と標準エラーを UTF-8 に固定する。各本が import の直後（例外境界 `run` より前）に 1 回呼ぶ。

    Windows の既定コンソールは cp932 等で、本文の記号（—）を encode できずに落ちる。落ちると終了コードが 1 になり
    「阻害要因あり」と区別が付かないため、収束を永久に宣言できなくなる。

    **try で包む。** ここは例外境界より前（インポート時）に走る。`hasattr` で守ってもメソッドの有無しか見ないので、
    detach 済み・クローズ済みのストリームでは `reconfigure` が例外を投げ、未捕捉のまま終了コード 1 になる
    ——塞ごうとしている当の状態を、塞ぐ処理自体が作る。出力の文字化けは致命ではないので、失敗したら黙って諦める。
    以前は 4 本が同じ try/except を 1 つずつ写していた（2026-10-26、タスク 0ed9d5 で寄せた）。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):  # noqa: S110
            pass   # 出力の文字化けは致命でないので諦める（1 で落とすより良い）

def load(path):
    """記録を読む。**読めないことは記録の不正（2）で、発行阻害（1）ではない。**"""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except OSError as e:
        fail(f"{path}: 開けない（{e.strerror}）")
    except json.JSONDecodeError as e:
        fail(f"{path}: JSON として読めない（{e}）")
    except UnicodeDecodeError as e:
        fail(f"{path}: UTF-8 として読めない（{e}）")

def _rows(what, cls, rows):
    """状態の表を組む。**属性の書き忘れをここで落とす。** 素の namedtuple で組むと、書き忘れは TypeError に
    なるが**末尾の例外境界より前（インポート時）**なので未処理例外の exit 1 になり、「阻害要因あり」と
    区別が付かない——契約の 3 値が 1 つ潰れる。

    3 本の検証器（firstread・research・review）が同じ物を呼ぶ（以前は本ごとの写しで、順序が割れて実際に潰れた）。
    """
    out = {}
    for name, args in rows.items():
        try:
            out[name] = cls(*args)
        except TypeError as e:
            fail(f"{what} の '{name}' の行が不完全（属性の書き忘れ）: {e}")
    return out

def _tables(what, build):
    """プロンプトに貼る表を組む。**組み立ての失敗をここで落とす。**

    module 直下で素に組むと、`v.fields[0]` の IndexError や `ORIGIN_NOTE[…]` の KeyError が
    **末尾の例外境界より前（インポート時）**に起き、未処理例外の exit 1 になる——契約の 3 値
    （0 収束・1 阻害要因あり・2 記録が不正）のうち exit 2 が潰れ、「記録が不正」と「阻害要因あり」の
    区別が付かない。`_rows` が表の行について既にやっていることを、表の**組み立て**にも当てる。
    """
    try:
        return build()
    except (IndexError, KeyError, TypeError) as e:
        fail(f"{what} の組み立てに失敗（正本の表と写しが割れている）: {e!r}")

def is_int(v):
    """bool でない int。bool は int の派生なので、素の isinstance では True が 1 として通る"""
    return isinstance(v, int) and not isinstance(v, bool)

def is_str_list(v):
    """空でない文字列だけの配列（配列そのものは空でよい）"""
    return isinstance(v, list) and all(isinstance(s, str) and s.strip() for s in v)

def require_record(rec, path, keys):
    """記録の最上位が object で、必須のフィールド `keys` が全部在ること"""
    if not isinstance(rec, dict):
        fail(f"{path}: 記録の最上位が object でない")
    for key in keys:
        if key not in rec:
            fail(f"{path}: 必須のフィールド '{key}' が無い")

def require_round(rec, path):
    """周の番号。連番検査（`rec["round"] != prev["round"] + 1`）は間隔しか見ないので、基点を
    押さえないと負値から始めて連番のまま永久に素通りできる。手順書は「1 から 1 ずつ」。"""
    if not is_int(rec["round"]):
        fail(f"{path}: 'round' が整数でない: {rec['round']!r}")
    if rec["round"] < 1:
        fail(f"{path}: 'round' が 1 以上でない: {rec['round']!r}")

def require_labels(name, labels, keys):
    """表示の語の表 `labels` が、キー `keys` を全部持つこと（インポート時に呼ぶ）"""
    missing = [k for k in keys if k not in labels]
    if missing:
        fail(f"表示の語の表 {name} にキーが無い: {missing}")

def choices(keys, labels=None):
    """診断の文に出す、許す値の一覧。表示の語の表 `labels` に在るキーは「キー（語）」の組で、無いキーはキーのまま書く。
    以前は doctor の関数と firstread のその場の式が別々に書き、厚みの一覧は check_thickness の呼ぶ側が組んで渡していた
    （research は語を添えずにキーだけを渡していた）。2026-12-08 にここへ寄せた"""
    labels = labels or {}
    return "/".join(f"{k}（{labels[k]}）" if k in labels else k for k in keys)

def print_list(header, lines, item=lambda s: f"  - {s}", limit=None, rest=""):
    """見出しと項目の行。項目が無ければ何も出さない。

    `limit` を渡すと先頭の `limit` 件だけを出し、切った件数と残りの在り処 `rest` を最後の項目に書く
    （docs/standards/agent-output.md の決まり 2。項目の切れ目で切り、黙って切らない）"""
    if lines:
        print(header)
        shown = lines if limit is None else lines[:limit]
        for line in shown:
            print(item(line))
        if len(lines) > len(shown):
            print(item(f"ほか {len(lines) - len(shown)} 件（{rest}）"))

def exit_on_blockers(found, heading, path):
    """阻害要因 `found` が在れば、見出し（`heading` に件数を付ける）と BLOCKERS_SHOWN 件までの項目を出して 1 で終わる。
    無ければ何もしない。`path` は全部が在る記録の在り処（切った項目の行に書く）。review-record.py は帰属と「聞く時」を
    添えるので、これを使わず review_report.print_blockers が同じ上限で出す"""
    if found:
        print_list(f"{heading} {len(found)} 件:", found, limit=BLOCKERS_SHOWN,
                   rest=f"全部は記録 {path} に在る。出した分を直して打ち直すと次が出る")
        sys.exit(1)

def require_dict(v, what, note=""):
    if not isinstance(v, dict):
        fail(f"{what} が object でない{note}")
    return v

def require_list(v, what, note=""):
    if not isinstance(v, list):
        fail(f"{what} が配列でない{note}")
    return v

def require_str_list(v, what):
    if not is_str_list(v):
        fail(f"{what} が文字列の配列でない")
    return v

# **フィールドの検査は、欠落と中身の誤りを別の診断に分ける。** `rec.get(key)` で 1 つにまとめて見ると、無いフィールドに
# 「空か文字列でない」と出て書き手が値を探し、入れてあるフィールドに「要る」「無い」と出て書き手が足す先を探す——
# どちらも探す先を間違える（review の `from_round: 0` に「要る」と出たのが実測。2026-12-08 に検証器 4 本の全部へ広げた。タスク f79cb2）。
# `why` は診断の末尾に足す訳（括弧ごと渡す）。値の型だけを見る部品（`require_dict`・`require_list`・`require_str_list`）に
# フィールドを渡すときは、`rec.get(key)` でなく `require_key(rec, key, ...)` を通す（無いフィールドを「配列でない」と言わない）。

def require_key(rec, key, where, why=""):
    if key not in rec:
        fail(f"{where}: '{key}' が無い{why}")
    return rec[key]

def require_str(rec, key, where, why=""):
    v = require_key(rec, key, where, why)
    if not isinstance(v, str) or not v.strip():
        fail(f"{where}: '{key}' が空か文字列でない: {v!r}{why}")
    return v

def require_int(rec, key, where, minimum=0, why=""):
    v = require_key(rec, key, where, why)
    if not is_int(v) or v < minimum:
        fail(f"{where}: '{key}' が {minimum} 以上の整数でない: {v!r}{why}")
    return v

def require_bool(rec, key, where, why=""):
    v = require_key(rec, key, where, why)
    if not isinstance(v, bool):
        fail(f"{where}: '{key}' が bool でない: {v!r}{why}")
    return v

def require_fields(obj, fields, what, why, cond, numeric=()):
    """`what` が `cond` なので `fields` が要る、を検査する。**欠落と空を別の診断に分ける**（上の注記）。
    状態ごとに要るフィールドを表に持つ検査（review の素材・俯瞰・問いの台帳と、firstread の素材）が共有する。
    以前は本ごとに写していて、firstread だけが `not m.get(...)` のまま「要る」の誤りを残していた。

    `numeric` は数で書くフィールドの名前。**縮退値を「埋まっている」と扱わない**ために、空の判定は
    型でなくフィールドの名前で免除する（0 が正しい値になるのは数のフィールドだけ。review の表は
    review_rules.NUMERIC_FIELDS）。"""
    for field in fields:
        if field not in obj:
            fail(f"{what} は {cond} なので '{field}' が要る")
        v = obj[field]
        if field in numeric:
            if not is_int(v):
                fail(f"{what} の '{field}' は数で書け: {v!r}")
        elif not v:   # 縮退値（""・[]・false・0・{}・null）は中身が無いので「空」と言う
            fail(f"{what} の '{field}' が空（{why}）")
        elif not isinstance(v, (str, list)):
            fail(f"{what} の '{field}' は文か配列で書け: {v!r}（{why}）")

def check_material(materials, name, path, statuses, why, numeric=()):
    """素材 1 つの明示返答: 在ること・object であること・`status` が表 `statuses` に在ること・その状態で要るフィールド。
    返答と状態を返す。review と firstread の素材の検査が共有する（以前は本ごとに同じ 8 行を写していた）。
    `statuses` は状態の名前 → 要るフィールドを `fields` に持つ行の表、`why` は空のフィールドへの訳。"""
    if name not in materials:
        fail(f"{path}: 素材 '{name}' の返答が無い（明示返答は全素材に要る）")
    m = require_dict(materials[name], f"{path}: 素材 '{name}' の返答")
    status = require_key(m, "status", f"{path}: 素材 '{name}'")
    if status not in statuses:
        fail(f"{path}: 素材 '{name}' の status が不正: {status!r}（{'/'.join(statuses)}）")
    require_fields(m, statuses[status].fields, f"{path}: 素材 '{name}'", why, f"status={status}", numeric)
    return m, status

def not_applicable(v):
    """「該当なし」の共通形。理由なしの該当なしは認めない。"""
    return (
        isinstance(v, dict)
        and v.get("status") == "not_applicable"
        and isinstance(v.get("reason"), str)
        and v["reason"].strip()
    )

# ---- doctor と research の記録が同じ形で持つ物（厚みの三段・ゲート・抜き取り・収束）。値はキー、表示の語は各本の LABELS ----
THICKNESS = ("light", "standard", "heavy")
DECIDERS = ("requester", "default")
GATE_VERDICTS = ("pass", "redesign-needed", "unverifiable")

def check_thickness(rec, path, labels):
    """厚みとその決め手。`labels` はその本の表示の語の表（診断の文の許す値に添える）"""
    if rec["thickness"] not in THICKNESS:
        fail(f"{path}: 'thickness' が不正: {rec['thickness']!r}（{choices(THICKNESS, labels)}）")
    if rec["thickness_decider"] not in DECIDERS:
        fail(f"{path}: 'thickness_decider' が不正: {rec['thickness_decider']!r}")

# ゲートの表の行。**名前で分岐せず、行の属性で分ける**——以前は「cartographer なら重厚だけ必須」「cold_reader なら周の並び」を
# 本ごとに名前の if で持ち、止まった run の飛ばし（not_run）は research にだけ足されて doctor には無かった（片側にだけ当てた直し）。
# from_: 必須になる最も薄い段（THICKNESS のキー。None は必須にしない）／rounds: 判定を周ごとの並びで持つか（cold-reader）／
# ints: 走ったときに要る 0 以上の整数のフィールド／why: 必須なのに省略したときの訳
Gate = collections.namedtuple("Gate", "from_ rounds ints why")

def gate_required(row, thickness):
    """その厚みの段で、ゲートが必須か（厚みの三段の表が正本で、段は薄い順に並ぶ）"""
    return row.from_ is not None and THICKNESS.index(thickness) >= THICKNESS.index(row.from_)

def gate_verdict(row, v):
    """走ったゲートの判定（周の並びなら最後の周）"""
    return v["rounds"][-1]["verdict"] if row.rounds else v["verdict"]

def check_gates(rec, path, table, outcome):
    """ゲートの表 `table`（名前 → Gate）の全部: 省略（not_applicable）は必須でない段だけ、飛ばし（not_run と理由）は止まった記録の必須のゲートだけ、
    走ったゲートは形を見る。**not_run は not_applicable と別の値**——収束を名乗る記録で受けると、走らなかったゲートが緑と区別できなくなる"""
    gates = require_dict(rec["gates"], f"{path}: 'gates'")
    for g, row in table.items():
        if g not in gates:
            fail(f"{path}: gates に '{g}' が無い")
        v = gates[g]
        required = gate_required(row, rec["thickness"])
        if not_applicable(v):
            if required:
                fail(f"{path}: {rec['thickness']} 段でゲート '{g}' を省略している——{row.why}"
                     "（止まった run で走らなかったなら status=not_run と reason）")
            continue
        if isinstance(v, dict) and v.get("status") == "not_run":
            require_str(v, "reason", f"{path}: gates.{g}（not_run）")
            if outcome != "stopped":
                fail(f"{path}: outcome={outcome} の記録でゲート '{g}' を飛ばしている（not_run は outcome=stopped の記録でだけ受ける）")
            if not required:
                fail(f"{path}: {rec['thickness']} 段で走らせないゲート '{g}' を飛ばしたと名乗っている（not_applicable と reason で書け）")
            continue
        check_gate(g, v, path, row)

def gates_ran(rec, table):
    """走ったゲートの (名前, 行, 返答) の並び（省略と飛ばしを除く。blockers が読む）"""
    return [(g, row, rec["gates"][g]) for g, row in table.items()
            if not not_applicable(rec["gates"][g]) and rec["gates"][g].get("status") != "not_run"]

def gate_blockers(rec, table, claim):
    """走ったのに pass していないゲートの阻害要因。`claim` は名乗っているもの（収束・飽和）"""
    return [f"{g} が pass していないのに{claim}を名乗っている（{gate_verdict(row, v)}）"
            for g, row, v in gates_ran(rec, table) if gate_verdict(row, v) != "pass"]

def check_gate(g, v, path, row):
    """走ったゲート 1 つの形。周の並び（row.rounds）なら周ごとの判定と指摘の数、他は判定と理由。row.ints の整数も要る"""
    require_dict(v, f"{path}: gates.{g}")
    if row.rounds:
        rounds = require_key(v, "rounds", f"{path}: gates.{g}")
        if not isinstance(rounds, list) or not rounds:
            fail(f"{path}: {g} の rounds が空か配列でない: {rounds!r}")
        for i, r in enumerate(rounds):
            require_dict(r, f"{path}: {g} rounds[{i}]")
            if require_key(r, "verdict", f"{path}: {g} rounds[{i}]") not in GATE_VERDICTS:
                fail(f"{path}: {g} rounds[{i}] の verdict が不正: {r['verdict']!r}")
            require_int(r, "findings", f"{path}: {g} rounds[{i}]")
    else:
        if require_key(v, "verdict", f"{path}: gates.{g}") not in GATE_VERDICTS:
            fail(f"{path}: {g} の verdict が不正: {v['verdict']!r}")
        require_str(v, "reason", f"{path}: gates.{g}")
    for k in row.ints:
        require_int(v, k, f"{path}: gates.{g}")

def check_sampling(smp, path, field, known, noun):
    """抜き取りは status=done か「該当なし+理由」。`field` は抜いた物の一覧の鍵、`known` はその母集団、`noun` は診断の呼び名"""
    if not_applicable(smp):
        return
    if isinstance(smp, dict) and smp.get("status") == "done":
        sampled = require_key(smp, field, f"{path}: sampling")
        if not isinstance(sampled, list) or not sampled:
            fail(f"{path}: sampling.{field} が空か配列でない: {sampled!r}")
        unknown = [s for s in sampled if s not in known]
        if unknown:
            fail(f"{path}: sampling.{field} に無い{noun}: {unknown}")
        require_int(smp, "overturned", f"{path}: sampling")
    else:
        fail(f"{path}: 'sampling' は status=done か「該当なし+理由」のどちらかの形")

def check_lists(rec, path, specs):
    """`(フィールド名, 各項に要る文字列のフィールド)` の組ごとに、配列で、各項が object で文字列が埋まっていること"""
    for name, fields in specs:
        for i, item in enumerate(require_list(rec[name], f"{path}: '{name}'")):
            require_dict(item, f"{path}: {name}[{i}]")
            for k in fields:
                require_str(item, k, f"{path}: {name}[{i}]")

def check_convergence(conv, path, outcomes):
    """周の数・連続ゼロの数・結末と、止まったときの理由"""
    require_int(conv, "rounds_total", f"{path}: convergence", 1)
    require_int(conv, "consecutive_zero", f"{path}: convergence")
    if require_key(conv, "outcome", f"{path}: convergence") not in outcomes:
        fail(f"{path}: convergence.outcome が不正: {conv['outcome']!r}（{'/'.join(outcomes)}）")
    if conv["outcome"] == "stopped":
        require_str(conv, "stopped_reason", f"{path}: convergence（outcome=stopped）")

def publish_main(doc, validate, blockers, unsettled, closing):
    """doctor と research の main。`unsettled` は停止の申告の括弧の中の語、`closing` は阻害が無いときの結びの文"""
    if len(sys.argv) != 2:
        print(doc, file=sys.stderr)
        fail(f"引数は 1 個（受け取った数: {len(sys.argv) - 1}）")

    rec = load(sys.argv[1])
    validate(rec, sys.argv[1])

    exit_on_blockers(blockers(rec), "発行を妨げるもの", sys.argv[1])
    if rec["convergence"]["outcome"] == "stopped":
        print(
            f"停止（{unsettled}）の申告つきで発行できる: {rec['convergence']['stopped_reason']}——"
            "諮りたかった内容は散文の冒頭に「要人間判断」として列挙しろ。"
        )
        return
    print("機械で見つけられる発行の阻害は無い。**これは品質・飽和の宣言ではない**——" + closing)
