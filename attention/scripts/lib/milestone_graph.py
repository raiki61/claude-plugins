"""/milestone-map の地図の形の計算。blocked by の線・輪・クリティカルパス・描く線の削減・列と段・線の交差を減らす並べ替え。

milestone-map.py の build が組んだ事実（マイルストーンと issue と線）だけを読み、GitHub にもページの字にも触らない。
決まりの正本は milestone-map.py の冒頭の〈線〉〈粒度〉〈クリティカルパス〉。ページに渡す形は milestone_page.py が組む。
"""

import datetime as dt


def edges_of(ms):
    """カードからカードへの線 [止めている側, 待つ側]。相手も地図に載っている blocked by だけ。"""
    on_map = {i["number"] for m in ms for i in m["issues"]}
    out = set()
    for m in ms:
        for i in m["issues"]:
            for b in i["blocked_by"]:
                if not b["repo"] and b["number"] in on_map:
                    out.add((b["number"], i["number"]))
    return sorted([list(e) for e in out])


class _Tarjan:
    """Tarjan の方法の状態（番号・低い番号・積んだ点・手で積んだ再帰の鎖）。"""

    def __init__(self, succ):
        self.succ = succ
        self.index, self.low, self.on, self.stack, self.work = {}, {}, set(), [], []

    def visit(self, n):
        """n を初めて訪ねる。番号を振って積み、辿る先の一覧を鎖に積む。"""
        self.index[n] = self.low[n] = len(self.index)
        self.stack.append(n)
        self.on.add(n)
        self.work.append((n, iter(sorted(self.succ.get(n, [])))))

    def pop_component(self, n):
        """n をルートとする強連結成分を、積んだ点から取り出す。"""
        comp = []
        while True:
            x = self.stack.pop()
            self.on.discard(x)
            comp.append(x)
            if x == n:
                return comp

    def step(self):
        """鎖の先頭を 1 手進める。成分が閉じたらその点の組を、そうでなければ None を返す。"""
        n, it = self.work[-1]
        nxt = next(it, None)
        if nxt is not None:
            if nxt not in self.index:
                self.visit(nxt)
            elif nxt in self.on:
                self.low[n] = min(self.low[n], self.index[nxt])
            return None
        self.work.pop()
        if self.work:
            parent = self.work[-1][0]
            self.low[parent] = min(self.low[parent], self.low[n])
        return self.pop_component(n) if self.low[n] == self.index[n] else None


def cycles_of(edges):
    """輪（互いに行き来できる issue の組。強連結成分のうち 2 件以上か、自分を止める 1 件）を、小さい番号の順で返す。
    Tarjan の方法を、深い鎖でも再帰の上限に当たらないよう、手で積む形で書いた。"""
    succ = {}
    for a, b in edges:
        succ.setdefault(a, []).append(b)
    t, out = _Tarjan(succ), []
    for root in sorted({n for e in edges for n in e}):
        if root in t.index:
            continue
        t.visit(root)
        while t.work:
            n = t.work[-1][0]
            comp = t.step()
            if comp and (len(comp) > 1 or n in succ.get(n, [])):
                out.append(sorted(comp))
    return sorted(out)


def critical_path(edges):
    """issue の件数がいちばん多い鎖（止めている側から順）と、外した輪。線がなければ鎖は空。
    輪の中の線だけを外し、残りの線で鎖を測る（輪の手前や先の鎖は残す）。
    同じ長さの鎖が複数あるときは、番号の並びが小さい方を採る（毎回同じ答えにするため）。"""
    cycles = cycles_of(edges)
    comp = {n: k for k, c in enumerate(cycles) for n in c}
    dag = [(a, b) for a, b in edges if not (a in comp and comp[a] == comp.get(b))]
    succ, indeg = {}, {}
    for a, b in dag:
        succ.setdefault(a, []).append(b)
        indeg[b] = indeg.get(b, 0) + 1
    nodes = sorted({n for e in dag for n in e})
    # 待つ側から順に（後ろから）、その issue から始まるいちばん長い鎖を決める
    order, ready = [], [n for n in nodes if not indeg.get(n)]
    while ready:
        n = ready.pop()
        order.append(n)
        for m in succ.get(n, []):
            indeg[m] -= 1
            if not indeg[m]:
                ready.append(m)
    best = {}
    for n in reversed(order):
        tails = [best[m] for m in succ.get(n, [])]
        best[n] = [n] + (min(tails, key=lambda t: (-len(t), t)) if tails else [])
    path = min(best.values(), key=lambda p: (-len(p), p)) if best else []
    return {"path": path if len(path) > 1 else [], "cycles": [c + [c[0]] for c in cycles]}


def reduce_edges(edges):
    """描く線（推移的な削減。Graphviz の tred と同じ考え）。A → C は、ほかの線で A → … → C と辿れるなら描かない。
    削るのは輪の外の線だけで、輪の中の線（互いに行き来できる issue の間の線）はそのまま残す。辿れるかも輪の外の線だけで
    見る（輪を通り抜けて辿れる線は残す。少し多めに描く側へ倒す）。issue の件数で測るいちばん長い鎖の隣どうしは、
    ほかの道で辿れるならもっと長い鎖があることになるので、クリティカルパスの線は必ず残る。"""
    comp = {n: k for k, c in enumerate(cycles_of(edges)) for n in c}
    inner = [list(e) for e in edges if e[0] in comp and comp[e[0]] == comp.get(e[1])]
    dag = [tuple(e) for e in edges if not (e[0] in comp and comp[e[0]] == comp.get(e[1]))]
    succ = {}
    for a, b in dag:
        succ.setdefault(a, set()).add(b)
    keep = []
    for a, b in dag:
        todo = [m for m in succ[a] if m != b]
        seen = set(todo)
        while todo and b not in seen:
            for m in succ.get(todo.pop(), ()):
                if m not in seen:
                    seen.add(m)
                    todo.append(m)
        if b not in seen:
            keep.append([a, b])
    return sorted(keep + inner)


SWEEPS = 8  # 交差を減らす並べ替えの回数（左から右と右から左を交互に。2 回で 1 往復）
# ページの雛形（templates/milestone-map.html）のカード・枠の大きさ（px）。交差の目安を、ページと同じ置き方で測るため
CW, CH, G, PAD, HEAD, FGAP, CHIP = 280, 74, 12, 14, 104, 32, 34
ROW, RSTEP = CH + G, CW + 64
FAR = float("inf")


def part_rows(nodes, rank, pred, crit, order):
    """1 つの区画（枠 1 つの、期日の列 1 つの分）の、線の端にあるカードの行（上から 0, 1, …）。段（列の中の依存の順番）の
    小さい方から上へ詰め、止めている側が同じ区画にあれば、その行より上には置かない（鎖が横 1 本に並ぶ）。止めている側の
    行が同じカードの間は、クリティカルパスのカード → order（交差を減らす順番）→ 番号の順に上から並べる。"""
    row, free = {}, {}
    for r in sorted({rank[n] for n in nodes}):
        here = []
        for n in nodes:
            if rank[n] == r:
                ps = [row[m] for m in pred.get(n, ()) if m in row]
                here.append((min(ps) if ps else FAR, n))
        here.sort(key=lambda t: (t[0], t[1] not in crit, order[t[1]], t[1]))
        for p, n in here:
            y = max(free.get(r, 0), 0 if p == FAR else p)
            row[n] = y
            free[r] = y + 1
    return row


def crossings_of(segs):
    """線分 ((x1, y1), (x2, y2), 端の番号 a, 端の番号 b) の並びのうち、端を共有しない 2 本が交わる組の数。"""
    def side(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (v > 0) - (v < 0)

    out = 0
    for k, (p, q, a, b) in enumerate(segs):
        for r, s, c, d in segs[k + 1:]:
            if not {a, b} & {c, d} and side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0:
                out += 1
    return out


def card_order(data, col, rank, due_col):
    """線の端にあるカードの、区画の中の行と、線のある枠を上から置く順番。交差を減らすため、Sugiyama の方法の重心
    （barycenter）で並べ替える: カードを、線の相手（左から右へ見る回は止めている側、右から左へ見る回は待つ側）の高さの
    平均の順にし、枠は、枠のカードが行きたい高さの平均の順にする（クリティカルパスのある枠はいつも先に上へ置き、
    区画の中でもクリティカルパスのカードを先に上へ置く。ページは鎖を地図の上に横 1 本で通すため）。
    交差の数は、ページと同じ置き方（区画の行は part_rows、枠は列ごとに上から順に積む）で座標を出し、線を真っ直ぐな
    線分として数えた目安。枠の中の線のないカードの段の数・列の幅は大まかに見積もるので、ページの上の数とは合わない
    ことがある。最初の並び（前の版の順番: カードは番号の順、枠はクリティカルパス・帯の幅・左の列・高さの順）も候補に
    入れ、目安の交差がいちばん少ない並びを採る（同じなら先に見たもの）ので、目安の交差は前の版より増えない。
    同じ材料なら毎回同じ答え。戻り値は ({番号: 区画の中の行}, {マイルストーンの番号: 枠を置く順番}, 目安の交差 (前, 後))。"""
    edges = data["drawn"]
    nodes = sorted({n for e in edges for n in e})
    if not nodes:
        return {}, {}, (0, 0)
    lay = _CardLayout(data, col, rank, due_col, edges, nodes)
    # 前の版の並び: カードは番号の順、枠は前の版のページの順（クリティカルパス・帯の幅・左の列・高さ）
    order = {n: k for k, n in enumerate(nodes)}
    first = lay.place(order, {f: 0 for f in lay.span})
    key = lay.first_key(first[0])
    rows, ys, top, before = lay.place(order, key)
    best = (before, rows, key)
    for sweep in range(SWEEPS):
        order, key = lay.barycenter(pred_side=sweep % 2 == 0, ys=ys, top=top, order=order)
        rows, ys, top, got = lay.place(order, key)
        if got < best[0]:
            best = (got, rows, key)
    got, rows, key = best
    return rows, lay.frame_order(key), (before, got)


class _CardLayout:
    """card_order の材料（線の向き・区画・枠の帯の幅・線のないカードの高さの見積もり）と、並びから座標と交差を出す置き方。"""

    def __init__(self, data, col, rank, due_col, edges, nodes):
        self.col, self.rank, self.edges, self.nodes = col, rank, edges, nodes
        self.frame = {i["number"]: m["number"] for m in data["milestones"] for i in m["issues"]}
        self.crit = set(data["critical"]["path"])
        self.hot = {self.frame[n] for n in self.crit}
        self.pred, self.succ = {}, {}
        for a, b in edges:
            self.succ.setdefault(a, []).append(b)
            self.pred.setdefault(b, []).append(a)
        self.parts = {}
        for n in nodes:
            self.parts.setdefault((self.frame[n], col[n]), []).append(n)
        self.span, self.rest = self._spans_and_rest(data, due_col)
        self.width = (max(rank[n] for n in nodes) + 2) * RSTEP

    def _spans_and_rest(self, data, due_col):
        """枠の帯の幅（列）と、区画の中の線のないカードの高さの見積もり（畳まずに出る赤と緑と、期間の中で閉じたもの。
        2 枚ずつ並ぶとみる）。"""
        since = (dt.date.fromisoformat(data["today"]) - dt.timedelta(days=13)).isoformat()
        span, rest, linked = {}, {}, {self.frame[n] for n in self.nodes}
        for m in data["milestones"]:
            f = m["number"]
            if f not in linked:
                continue
            cs = {self.col[i["number"]] for i in m["issues"]} | {due_col[m["due"]]}
            span[f] = (min(cs), max(cs))
            for i in m["issues"]:
                if i["number"] not in self.pred and i["number"] not in self.succ:
                    c = self.col[i["number"]]
                    rest.setdefault((f, c), [0, 0])
                    rest[(f, c)][0 if i["state"] != "idle" else 1] += 1
            for d in m["done"]:
                if d["shut"] and d["shut"] >= since:
                    rest.setdefault((f, due_col[m["due"]]), [0, 0])[0] += 1
        return span, rest

    def place(self, order, key):
        """カードの順 order と枠の順の鍵 key で置き、(区画の中の行, カードの高さ, 枠の上端, 目安の交差) を返す。"""
        rows, height = {}, {}
        for p in set(self.parts) | set(self.rest):
            got = part_rows(self.parts.get(p, []), self.rank, self.pred, self.crit, order)
            rows.update(got)
            shown, folded = self.rest.get(p, (0, 0))
            hs = [h for h in ((max(got.values()) + 1) * ROW - G if got else 0, -(-shown // 2) * ROW - G if shown else 0,
                              CHIP if folded else 0) if h > 0]
            height[p] = PAD + sum(hs) + (len(hs) - 1) * G
        bottom, top = {}, {}
        for f in sorted(self.span, key=lambda f: (f not in self.hot, key[f], f)):
            c0, c1 = self.span[f]
            y = max([bottom.get(c, 0) for c in range(c0, c1 + 1)])
            top[f] = y
            for c in range(c0, c1 + 1):
                bottom[c] = y + HEAD + height.get((f, c), 0) + FGAP
        col, rank, width = self.col, self.rank, self.width
        ys = {n: top[self.frame[n]] + HEAD + rows[n] * ROW + CH / 2 for n in self.nodes}
        segs = [((col[a] * width + rank[a] * RSTEP + CW, ys[a]), (col[b] * width + rank[b] * RSTEP, ys[b]), a, b)
                for a, b in self.edges]
        return rows, ys, top, crossings_of(segs)

    def first_key(self, first_rows):
        """前の版の枠の順（帯の幅・左の列・高さ）の鍵。first_rows は枠の鍵をそろえて置いたときの区画の中の行。"""
        span, frame, nodes = self.span, self.frame, self.nodes

        def old_order(f):
            return span[f][1] - span[f][0], span[f][0], -max(first_rows[n] for n in nodes if frame[n] == f), f
        return {f: k for k, f in enumerate(sorted(span, key=old_order))}

    def barycenter(self, pred_side, ys, top, order):
        """重心で並べ替えた (カードの順, 枠の順の鍵)。pred_side が真なら止めている側、偽なら待つ側の高さの平均で見る。"""
        near = self.pred if pred_side else self.succ
        nodes = self.nodes
        bary = {n: sum(ys[m] for m in near[n]) / len(near[n]) if n in near else ys[n] for n in nodes}
        order = {n: k for k, n in enumerate(sorted(nodes, key=lambda n: (bary[n], order[n])))}
        key = {}
        for f in self.span:
            ws = [bary[n] for n in nodes if self.frame[n] == f and n in near]
            key[f] = sum(ws) / len(ws) if ws else top[f]
        return order, key

    def frame_order(self, key):
        """枠を置く順番（クリティカルパスのある枠が先）。"""
        return {f: k for k, f in enumerate(sorted(self.span, key=lambda f: (f not in self.hot, key[f], f)))}


def is_late(da, db):
    """止めている側の期日 da が、待つ側の期日 db より後ろか（期日なしは右の端に置くので、期日のある側を待たせれば後ろ）。"""
    return (da is None and db is not None) or bool(da and db and da > db)


def milestone_level(data):
    """引いて見たときの、マイルストーン 1 本を 1 つの点にした地図の材料。線はマイルストーンをまたぐ blocked by を
    （削る前の全部から）マイルストーンの組ごとに束ね、本数を添える。同じマイルストーンの中の線は束ねない。
    クリティカルパスは issue の鎖（critical_path）をマイルストーンに写したもので、鎖が通るマイルストーンを順に並べ、
    続けて同じマイルストーンに居る issue はまとめる（同じマイルストーンへ戻れば、もう一度並ぶ）。マイルストーンの組の
    線だけで鎖を測り直さない（組の線は輪になりやすく、issue の鎖とずれるため）。"""
    where = {i["number"]: m for m in data["milestones"] for i in m["issues"]}
    count = {}
    for a, b in data["edges"]:
        ma, mb = where[a]["number"], where[b]["number"]
        if ma != mb:
            count[(ma, mb)] = count.get((ma, mb), 0) + 1
    steps = []
    for n in data["critical"]["path"]:
        m = where[n]["number"]
        if steps and steps[-1]["m"] == m:
            steps[-1]["issues"].append(n)
        else:
            steps.append({"m": m, "issues": [n]})
    due = {m["number"]: m["due"] for m in data["milestones"]}
    return {"edges": [{"from": a, "to": b, "n": k, "late": is_late(due[a], due[b])} for (a, b), k in sorted(count.items())],
            "path": steps}


def columns(data):
    """issue の横の位置。左から右へ時間が流れる。基本は期日で、同じ期日の列の中は依存の順番。
    列は期日の順（期日なしは右の端）。issue はまず自分のマイルストーンの期日の列に置き、待たせている issue が
    もっと左の列にあれば、その列まで寄せる（間に合わせるには先に終える必要があるので。クリティカルパスの遅い開始と
    同じ考え方）。同じ列の中では、同じ列にある止めている側の段より 1 つ右の段に置く（段 = 列の中の依存の順番。0 から）。
    輪の中の線は数えない。戻り値は ({番号: 列}, {番号: 段}, {列: 見出しの期日（期日なしは None）}, 列の数)。"""
    dues = sorted({m["due"] for m in data["milestones"] if m["due"]})
    base_of = {d: k for k, d in enumerate(dues)}
    nodue = len(dues)
    base = {i["number"]: base_of.get(m["due"], nodue) for m in data["milestones"] for i in m["issues"]}
    comp = {n: k for k, c in enumerate(cycles_of(data["edges"])) for n in c}
    dag = [(a, b) for a, b in data["edges"] if not (a in comp and comp[a] == comp.get(b))]
    succ, pred, indeg = {}, {}, {n: 0 for n in base}
    for a, b in dag:
        succ.setdefault(a, []).append(b)
        pred.setdefault(b, []).append(a)
        indeg[b] += 1
    order, ready = [], sorted((n for n in base if not indeg[n]), reverse=True)
    while ready:
        n = ready.pop()
        order.append(n)
        for m in sorted(succ.get(n, []), reverse=True):
            indeg[m] -= 1
            if not indeg[m]:
                ready.append(m)
    col, rank = {}, {}
    for n in reversed(order):
        col[n] = min([base[n]] + [col[m] for m in succ.get(n, [])])
    for n in order:
        rank[n] = max([rank[p] + 1 for p in pred.get(n, []) if col[p] == col[n]] + [0])
    heads = {base_of[d]: d for d in dues}
    if any(m["due"] is None for m in data["milestones"]):
        heads[nodue] = None
    width = max(heads) + 1 if heads else 0
    return col, rank, heads, width

