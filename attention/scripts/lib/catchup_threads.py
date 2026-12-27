"""/catchup の指摘と CI の入力データ。未解決スレッドの相手の発言と head のその行の前後、私の発言以降の変更、
落ちた step のログの末尾、CI の 1 行（ci_summary）。

入口の scripts/catchup.py が lib/ を sys.path に足してから読む。ほかの catchup_* の部品は `catchup_fetch.gh_try` のように
モジュール名を付けて呼ぶ（試験が置き場のモジュールの属性を差し替えると、どこからの呼び出しにも効くように）。"""

import re

import changeframe
import filelang
from kit import gitdiff
import catchup_fetch
import catchup_events
import catchup_judge
import catchup_since


def ci_unseen(node):
    """head のチェックのうち、取得の上限で取れなかった数。"""
    conn = (catchup_judge.head_rollup(node) or {}).get("contexts") or {}
    return max(0, (conn.get("totalCount") or 0) - len(conn.get("nodes") or []))


def ci_summary(red, running, green, unseen=0):
    """CI の 1 行の値。端末の「いまの状態」と HTML の札が同じ文を使う。unseen は取得の上限で取れなかったチェックの数で、
    あれば取った分だけで「全 pass」と言い切らない（残りに赤があっても見えていない）。"""
    # チェックが 1 本もない状態を「全 pass」と言うと、検査がないことが緑に化ける
    if not (red or running or green):
        return "報告なし"
    if not (red or running):
        if unseen:
            return f"取った {green} 件は全 pass（残り {unseen} 件は見ていない）"
        return f"全 pass（緑 {green}）"
    parts = []
    if red:
        names = ", ".join(n for n, _ in red[:3]) + ("…" if len(red) > 3 else "")
        parts.append(f"赤 {len(red)} 件（{names}）")
    if running:
        parts.append(f"実行中 {running} 件")
    if green:
        parts.append(f"緑 {green}")
    if unseen:
        parts.append(f"見ていない {unseen} 件")
    return "／".join(parts)


# 戻るとき「何を言われて、どこで止まっているか」も失われている——自分の PR でも、レビューで渡された
# PR で作者が返してきた件でも。人が入っている未解決スレッドが有れば、作者を問わず出す。
# 未解決スレッドごとに、相手の最後の発言の全文と head のその行の前後を出す。AI はこれを地図の
# file ごとのセクションと同じ「箇所」の形（見出し・誰が何を求めているか・実物の行・直すなら）に並べる。
# CI は落ちた step のログの末尾、ローカルのブランチは push していない commit と未コミットのツリー。
# どれも判断はせず、行は 1 文字も変えない。

THREAD_CONTEXT = 5    # 指摘の行の前後に出す行数
THREAD_CAP = 10       # 指摘の入力データに出すスレッド数の上限
THREAD_BODY_CAP = 40  # 相手の発言を出す行数の上限
CI_TAIL = 30          # 落ちた step のログの末尾の行数
RUN_URL = re.compile(r"/actions/runs/(\d+)/job/(\d+)")


FUNC_SPAN_CAP = 200   # 関数まるごとの上限。超えたら前後 THREAD_CONTEXT 行に戻す
THREAD_DIFF_CAP = 200  # 私の発言以降の変更のコードブロックの行数の上限（1 スレッドあたり。--full で外す）


DEF_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s")  # 字下げのある def / class（Python のメソッド等）


def func_span(lines, n, cap=FUNC_SPAN_CAP):
    """指摘の行 n を含む関数の範囲 (lo, hi, 関数まるごとか)。境目は git diff -W の既定の funcname と同じ
    「行頭が空白でない行」に、字下げのある def / class を足したもの（class の行まで遡ると Python のメソッドは
    class 全体になり、200 行超で前後 5 行に落ちる。実測: 指摘の行 264 の関数 200〜282 行を AI が head から
    足していた）。長すぎる（cap 超）・境目がない（散文）ときは前後 THREAD_CONTEXT 行（仕様の原則 4「前後は
    長めに」。指摘の行だけの数行では読む人が file を開いて前後を確かめに行く）。"""
    def top(i):
        s = lines[i - 1]
        return bool(s) and (not s[0].isspace() or bool(DEF_RE.match(s)))
    lo = n
    while lo > 1 and not top(lo):
        lo -= 1
    hi = n + 1
    while hi <= len(lines) and not top(hi):
        hi += 1
    hi -= 1
    while hi > n and not lines[hi - 1].strip():
        hi -= 1
    # 境目がない・長すぎる・関数が前後の窓より小さい（行頭に空白のない file——yaml・md・平らな設定——は
    # 1 行ごとが「関数」になる）ときは、前後 THREAD_CONTEXT 行の窓
    if not top(lo) or hi - lo + 1 > cap or hi - lo < 2 * THREAD_CONTEXT:
        return max(1, n - THREAD_CONTEXT), min(len(lines), n + THREAD_CONTEXT), False
    return lo, hi, True


def split_hunks(lines):
    """split_diff が返す 1 file の行（@@ と +/-/空白の行）を hunk ごとに [(新側の開始行, 新側の行数, 行の列)] に。"""
    out, cur = [], None
    for ln in lines:
        m = gitdiff.HUNK_RE.match(ln)
        if m:
            cur = (int(m.group(1)), int(m.group(2) or 1), [])
            out.append(cur)
        elif cur is not None:
            cur[2].append(ln or " ")
    return out


def since_differ(owner, name, head):
    """私の発言以降の変更の diff を取る関数 (path, base, head) → git diff -U0 の全文か None。ローカルの checkout が
    このリポジトリのときだけ作る（commit を持っていなければ git が失敗して None）。文脈 0 行で取り、関数の
    範囲は func_span（head の行）で決めて重ねる——-W の関数の境目は git の既定 funcname（行頭が空白でない行）
    で、Python のメソッドは class 全体になる。"""
    top = catchup_fetch.local_checkout(owner, name)
    if not top or not head:
        return None

    def diff(path, base, head_oid):
        return catchup_fetch.plain_diff(f"{base}..{head_oid}", top, [path], opts=("-U0",))
    return diff


def hunk_overlaps(hunk, lo, hi):
    """-U0 の hunk (新側の開始行, 行数, 行) が head の lo〜hi 行に掛かるか。行数 0（削除だけ）の hunk は
    「開始行の直後」に消えた行が有った印で、lo〜hi の中か直後なら掛かる。"""
    s, n, _ = hunk
    return (s <= hi and s + n - 1 >= lo) if n else (lo <= s + 1 <= hi + 1)


def framed_span(lines, lo, hi, hunks):
    """head の lo〜hi 行に -U0 の hunk を重ねて、frame_hunk の入力（印つきの行）にする。+ の行は head の行
    そのもの、- の行は消えた位置に前の行として挟む。範囲の外に掛かる分は落とす（単位は関数まるごと）。"""
    added, gone = set(), {}
    for s, n, body in hunks:
        added.update(range(s, s + n))
        gone.setdefault(s if n else s + 1, []).extend(ln[1:] for ln in body if ln.startswith("-"))
    items = []
    for k in range(lo, hi + 1):
        items.extend(("-", t) for t in gone.get(k, []))
        items.append(("+" if k in added else " ", lines[k - 1]))
    items.extend(("-", t) for t in gone.get(hi + 1, []))
    return items


def merge_spans(spans):
    out = []
    for lo, hi in sorted(spans):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def render_since_thread(th, node, lines, lo, hi, diff_since, full, frame=True):
    """私が返すターンで、私の発言の後に相手が返している件——私の発言以降にこの file がどう変わったかを、今の姿に
    帯を入れた関数まるごとで出す（相手が「直した」と言う件で確かめるのは関数の今の姿でなく、私の発言以降の
    差分。関数まるごとを head から写すと 1 行の修正に 83 行を読む——実測）。lo〜hi（指摘の行の関数）に掛かる
    hunk だけ。行のない指摘（file 全体）は、変わった所ごとにその関数。戻り値は (行の列, コードブロックを出したか)。出せない
    理由も行で返す（黙って落とさない）。frame が偽なら、変わったかどうかの行だけでコードブロックは出さない（削除された側の行への
    指摘。head に行がなく、どの関数かを決められない）。"""
    when = f"自分の発言（{catchup_events.hhmm(th['mine_t'])}）"

    def no(msg):
        return [f"  {when}{msg}"], False

    hunks, tally, why = _since_hunks(th, node, diff_since)
    if why:
        return no(why)
    if not frame:
        return no(f"以降、この file は {len(hunks)} か所変わっている（{tally}。削除された側の行への指摘なのでコードブロックにしない。"
                  "gh pr diff で見る）")
    if lines is None:
        return no(f"以降の変更: 変わっている（{tally}）が、head の file が読めないのでコードブロックにできない。gh pr diff で見る")
    if lo is None:
        spans = merge_spans(func_span(lines, min(max(s, 1), len(lines)))[:2] for s, _, _ in hunks)
    else:
        spans = [(lo, hi)]
    picked = [(a, b, [h for h in hunks if hunk_overlaps(h, a, b)]) for a, b in spans]
    picked = [p for p in picked if p[2]]
    if not picked:
        return no(f"以降、この関数は変わっていない（file の他の所に {len(hunks)} か所。{tally}）")
    return _since_blocks(th, lines, picked, f"  {when}以降のこの file の変更（{tally}）", full), True


def _since_hunks(th, node, diff_since):
    """私の発言以降のこの file の hunk と、commit の数の言い方。(hunks, tally, 出せない訳)。訳が在れば前の 2 つは使わない。"""
    found = catchup_since.since_base({"t": th["mine_t"]}, node)
    if not found:
        return None, None, "以降の変更: 基準の commit を置けない（発言が取った commit の全部より前）"
    base, _ = found
    authored, merges, missing = catchup_since.since_commits(node, base)
    if missing:
        return None, None, f"以降の変更: 基準の commit {base[:7]} が今の head の履歴にない（履歴の書き換えか、窓の外）"
    if not authored and not merges:
        return None, None, "以降、commit はない"
    tally = f"作者側の commit {len(authored)} 本" + (f"。取り込み {merges} 本の分も含む" if merges else "")
    head = node.get("headRefOid")
    text = diff_since(th["path"], base, head) if diff_since and head else None
    if text is None:
        return None, None, "以降の変更: 出せない（ローカルにこの PR の commit がない。gh pr diff で見る）"
    hunks = split_hunks(gitdiff.split_diff(text)[0].get(th["path"], []))
    if not hunks:
        return None, None, f"以降、この file は変わっていない（{tally}）"
    return hunks, tally, None


def _since_blocks(th, lines, picked, title, full):
    """変わった関数ごとに、今の姿に帯を入れたコードブロック。picked は [(頭の行, 末の行, 掛かる hunk)]。"""
    out = []
    w = out.append
    w(f"{title}。今の姿に帯（前の行は #│、色の行は今。`| ` の後ろをそのまま写す）:")
    total = 0
    for i, (a, b, hs) in enumerate(picked):
        items = framed_span(lines, a, b, hs)
        prefix = changeframe.common_indent([t for _, t in items])
        frame = changeframe.frame_hunk(th["path"], [m + t for m, t in zip((m for m, _ in items),
                                                                        changeframe.dedent([t for _, t in items], prefix))])
        if not full and total and total + len(frame) > THREAD_DIFF_CAP:   # 最初のコードブロックは上限を超えても出す（render_map と同じ）
            w(f"  （残り {len(picked) - i} 個のコードブロックは --full か gh pr diff で）")
            break
        w(f"  ジャンプ先 {th['path']}:{a}（head の {a}〜{b} 行" + (f"。共通のインデント {len(prefix)} 桁を落とした" if prefix else "") + "）")
        out.extend("  | " + ln for ln in frame)
        total += len(frame)
    return out


def thread_turn_label(th):
    """スレッドの見出しに添える、いま誰が返すターンか"""
    if th["my_turn"]:
        return "← 自分が返すターン"
    if th["side_last"]:
        return f"← 持ち主の側の {th['side_last']} が最後に返している（相手のターン）"
    if th["owes"]:
        return f"← {', '.join(th['owes'])} が返すターン（相手のターン）"
    if th["mine_last"]:
        return "← 自分が最後に発言している（相手のターン）"
    return "← 自分は入っていない（他の人同士の会話）"


def render_threads(node, me, read_lines, full=False, diff_since=None):
    threads = catchup_judge.unresolved_threads(node, me)
    out = []
    w = out.append
    w("## 指摘（入力データ。未解決スレッドごとに、相手の最後の発言の全文と head のその行の前後）")
    w("  `| ` の後ろは head の実物の行（行番号つき。共通のインデントは落としてある——インデント分は戻さない）。写すときはそのまま使う")
    if not threads:
        w("  人が入っている未解決スレッドはない")
        return "\n".join(out)
    for i, th in enumerate(threads if full else threads[:THREAD_CAP], 1):
        w(f"  === {i}/{len(threads)} {catchup_events.thread_where(th)}  {thread_turn_label(th)} {filelang.lang_tag(th['path'])}")
        c = th["last"]
        w(f"  {catchup_events.name_of(c['author'])}（{catchup_events.hhmm(catchup_events.ts(c['createdAt']))}）:")
        body = catchup_events.their_lines(c["body"])
        out.extend("    " + ln for ln in body[:THREAD_BODY_CAP])
        if len(body) > THREAD_BODY_CAP:
            w(f"    （発言はあと {len(body) - THREAD_BODY_CAP} 行。gh api で見る）")
        out.extend(_thread_code(th, node, read_lines, full, diff_since))
    if not full and len(threads) > THREAD_CAP:
        w(f"  （スレッドは他に {len(threads) - THREAD_CAP} 件。--full で全部）")
    return "\n".join(out)


def _thread_code(th, node, read_lines, full, diff_since):
    """スレッド 1 本の、指摘の行の head の姿（私が返すターンなら、私の発言以降の変更に帯を入れた姿）。"""
    out = []
    w = out.append
    # 削除された側の行への指摘は head に行がなく、どの関数かを決められない。私の発言以降に変わったかは出し、
    # コードブロックは出さない（file の変わった所ごとの関数を並べると、指摘と関係のない関数ばかりになる）
    since_turn = th["my_turn"] and bool(th["mine_t"])
    lines = read_lines(th["path"]) if (th["line"] or since_turn) and not th["left"] else None
    lo = hi = whole = None
    if th["line"] and not th["left"] and lines is not None and th["line"] <= len(lines):
        lo, hi, whole = func_span(lines, th["line"])
    if since_turn:
        since_out, framed = render_since_thread(th, node, lines, lo, hi, diff_since, full, frame=not th["left"])
        out.extend(since_out)
        if framed:
            return out  # 変更に帯を入れた関数まるごとが出た。今の姿だけの行を重ねない
    if not th["line"]:
        w("  行: 今の head にない（消えた行か、diff の外）")
        return out
    if th["left"]:
        w(f"  行: 削除された側の行 {th['line']}（base の版）への指摘。head にこの行はない（gh pr diff で見る）")
        return out
    if lines is None:
        w("  行: 取れない（ローカルにその commit がなく、GitHub からも読めなかった）")
        return out
    if lo is None:
        w(f"  行 {th['line']} は head のファイル（{len(lines)} 行）の外")
        return out
    span = lines[lo - 1:hi]
    prefix = changeframe.common_indent(span)
    w(f"  head の {lo}〜{hi} 行" + ("（指摘の行を含む関数まるごと）" if whole else f"（指摘の行の前後 {THREAD_CONTEXT} 行）")
      + (f"（共通のインデント {len(prefix)} 桁を落とした）" if prefix else "")
      + ("（指摘した時点から行がずれている。isOutdated）" if th["outdated"] else "") + ":")
    out.extend((f"  | {lo + k:4} {ln}" if k is not None else f"  |      {ln}")
               for k, ln in changeframe.fold_literals(changeframe.dedent(span, prefix), th["path"]))
    return out


def ci_excerpt(log, tail=CI_TAIL):
    """--log-failed の出力から、落ちた場所だけを残す。行頭の job・step・時刻と色の制御文字は落とし、
    最後の ##[error] までを出す——その後ろは後片付けのログで、落ちた理由ではない（実測: 末尾 30 行を
    そのまま出すと、理由の行が Post job cleanup の 20 行の上に埋もれた）。"""
    rows = []
    for ln in log.splitlines():
        parts = ln.split("\t", 2)
        body = parts[2] if len(parts) == 3 else ln
        body = re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ?", "", body)
        rows.append(re.sub(r"\x1b\[[0-9;]*m", "", body))
    errs = [i for i, r in enumerate(rows) if "##[error]" in r]
    end = errs[-1] + 1 if errs else len(rows)
    return rows[max(0, end - tail):end]


CI_RED_CAP = 3  # ログを取る赤の件数（--full で外す）


def ci_failures(node, owner, name, run_log=None, full=False):
    """赤いチェックごとに {name, url, log（落ちた step のログの末尾の行。取れなければ None）, note}。
    run_log は検査用の差し替え口。端末の報告（render_ci）と HTML の入力データが同じ取得を使う（ログを 2 回取らない）。"""
    red, _, _ = catchup_judge.check_state(node)
    out = []
    for cname, url in (red if full else red[:CI_RED_CAP]):
        m = RUN_URL.search(url or "")
        if not m:
            out.append({"name": cname, "url": url, "log": None,
                        "note": "GitHub Actions の run ではないのでログを取れない。URL を開く"})
            continue
        log = (run_log or (lambda run, job: catchup_fetch.gh_try(
            "run", "view", run, "-R", f"{owner}/{name}", "--job", job, "--log-failed")))(
            m.group(1), m.group(2))
        out.append({"name": cname, "url": url, "log": ci_excerpt(log) if log else None,
                    "note": "" if log else "ログを取れなかった。gh run view <run> --job <job> --log-failed で見る"})
    return out, max(0, len(red) - len(out))


def render_ci(node, owner, name, run_log=None, full=False, failures=None):
    """赤いチェックごとに、失敗した step のログの末尾。failures は ci_failures の戻り値（呼び手が取って
    あれば渡す）。"""
    fails, more = failures if failures is not None else ci_failures(node, owner, name, run_log, full)
    out = []
    w = out.append
    w("## CI が落ちた理由（入力データ。赤いチェックごとに、失敗した step のログの末尾）")
    if not fails:
        unseen = ci_unseen(node)
        # 取得の上限を超えた PR は、見ていない残りに赤がありうる（ci_summary と同じ断り）
        w(f"  取った分に赤いチェックはない（残り {unseen} 件は見ていない）" if unseen else "  赤いチェックはない")
        return "\n".join(out)
    for f in fails:
        w(f"  === {f['name']}  {f['url'] or '（URL なし）'} （言語名 plaintext）")
        if f["log"] is None:
            w(f"  | （{f['note']}）")
            continue
        out.extend("  | " + ln for ln in f["log"])
    if more:
        w(f"  （赤は他に {more} 件。--full で全部）")
    return "\n".join(out)
