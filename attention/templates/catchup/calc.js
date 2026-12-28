"use strict";
// DOM に触らない計算（数え方・並べ方・置き場所・class の付け方）。下のページのスクリプトがこれを呼び、
// 試験（tests/page_js.py）はこの塊だけを node で読んで呼ぶ。ここでは document・window・要素に触らない
const CALC = {
  // 図（graph）の形の候補を組む。dims は向きごとに組んだ大きさ {w, h}（0 番が AI の dir、1 番がもう一方。同じくらいなら
  // 0 番が勝つ）、room は描く幅、phased は前後の 2 枚を描くか。2 枚は上下に積む（左に「変更前」の札の列。3.5em と間 8px を
  // 多めに見て 64px）か、左右に並べる（間 48px。間は拡げ縮めしない）。倍率は 0.7〜1.35 倍で幅に合わせる
  /** @param {Size[]} dims @param {number} room @param {boolean} phased @returns {LayoutCand[]} */
  graphCands(dims, room, phased) {
    const ROW_HEAD = 64, SIDE_GAP = 48;
    /** @param {number} need @param {number} r */
    const zoomFit = (need, r) => { const fit = r / need; return fit < 1 ? Math.max(0.7, fit) : Math.min(1.35, fit); };
    /** @type {LayoutCand[]} */
    const out = [];
    dims.forEach(({ w, h }, k) => {
      const pen = k ? 1.25 : 1;
      const rs = room - (phased ? ROW_HEAD : 0), zs = zoomFit(w, rs);
      out.push({ k, side: false, zoom: zs, over: w * zs - rs, cost: h * zs * (phased ? 2 : 1) * pen });
      if (phased) {
        const rl = room - SIDE_GAP, zl = zoomFit(2 * w, rl);
        out.push({ k, side: true, zoom: zl, over: 2 * w * zl - rl, cost: h * zl * pen });
      }
    });
    return out;
  },
  // 描くものの座標の並び vals の範囲に margin px の余白を付けた [lo, hi]。何も無ければ [0, 0]（前後の片方の枚に箱が
  // 1 つも無い図。空の並びの Math.min は Infinity で、枚の高さが -Infinity になる）
  /** @param {number[]} vals @param {number} margin @returns {[number, number]} */
  extent(vals, margin) {
    return vals.length ? [Math.min(...vals) - margin, Math.max(...vals) + margin] : [0, 0];
  },
  // 囲みの矩形（左上の角と大きさ）。boxes は中の箱（真ん中の座標 x・y と大きさ w・h）、nameWidth は囲みの名前の幅。中に箱が無ければ null。
  // 幅は囲みの名前の字も包む（字は折り返さないので、狭い囲みでは字が囲みの外へ出た）
  /** @param {Rect[]} boxes @param {number} nameWidth @returns {Rect | null} */
  groupBox(boxes, nameWidth) {
    if (!boxes.length) return null;
    const x = Math.min(...boxes.map(b => b.x - b.w / 2)) - 14, y = Math.min(...boxes.map(b => b.y - b.h / 2)) - 28;
    const right = Math.max(...boxes.map(b => b.x + b.w / 2)) + 14, bottom = Math.max(...boxes.map(b => b.y + b.h / 2)) + 12;
    return { x, y, w: Math.max(right - x, nameWidth + 16), h: bottom - y };
  },
  // 点の並びを滑らかにつないだ線（SVG の path の d）。角は、次の点との真ん中までの曲線で丸める
  /** @param {Spot[]} pts */
  curve(pts) {
    return pts.map((p, i) => {
      if (!i) return `M${p.x},${p.y}`;
      if (i === pts.length - 1) return `L${p.x},${p.y}`;
      const q = pts[i + 1];
      return `Q${p.x},${p.y} ${(p.x + q.x) / 2},${(p.y + q.y) / 2}`;
    }).join(" ");
  },
  // 図の形の候補（向きと並べ方ごと）から 1 つを選ぶ。候補は zoom（倍率）・cost（描いた高さ。低いほど良い）・
  // over（その倍率で窓の幅から出る px。0 以下なら入る）を持つ。窓に入る形のうち、文字が等倍以上で読める形を先に取り、
  // その中で高さが一番低いもの。入る形がどれも縮めてあれば、縮め方が一番小さいもの。高さだけで選ぶと、縮めた形ほど
  // 低くなって勝ち、横に長い図の文字が 9px まで小さくなった（2026-10-16）。どれも入らなければ、窓から出る幅が一番
  // 小さいもの（横に送る量が一番少ない）。入らない形どうしを倍率で比べると、どれも下限の倍率で並び、前後の 2 枚を
  // 横に並べた形（幅が 2 倍）が低さで勝って、窓の 2 倍の幅を横に送らせた（2026-12-08、PR3268 の図）
  /** @param {LayoutCand[]} cands */
  pickLayout(cands) {
    const fits = cands.filter(c => c.over <= 1), readable = fits.filter(c => c.zoom >= 1);
    if (readable.length) return readable.reduce((a, b) => (b.cost < a.cost ? b : a));
    if (fits.length) return fits.reduce((a, b) => (b.zoom > a.zoom || (b.zoom === a.zoom && b.cost < a.cost) ? b : a));
    return cands.reduce((a, b) => (b.over < a.over || (b.over === a.over && b.cost < a.cost) ? b : a));
  },
  // 押した所の横の札の置き場所（画面の中の座標）。押した所の右に置き、入らなければ左、それも無理なら下。
  // 画面の外へははみ出さない。r は押した所の矩形（left・right・top・bottom）、w・h は札の大きさ、vw・vh は画面の大きさ
  /** @param {{ left: number, right: number, top: number, bottom: number }} r @param {number} w @param {number} h @param {number} vw @param {number} vh */
  popPlace(r, w, h, vw, vh) {
    const gap = 10;
    let x = r.right + gap;
    if (x + w > vw - 8) x = r.left - gap - w;
    if (x < 8) x = Math.max(8, Math.min(vw - w - 8, r.left));
    let y = x === r.right + gap || x === r.left - gap - w ? r.top : r.bottom + gap;
    y = Math.max(8, Math.min(y, vh - h - 8));
    return { x, y };
  },
  // 同じ所をもう一度押したか。押した所（要素）で比べる。題で比べると、同じ言葉の別の線・箱（「呼ぶ」が 2 本など）で開かずに閉じる
  /** @param {Pop | null} pop @param {Element} anchorEl */
  isAgain(pop, anchorEl) { return !!pop && pop.anchor === anchorEl; },
  // 変更点を束ね（group）ごとに並べる。同じ束ねの項は、その束ねが最初に出た所へ寄せる。戻り値は {name, points} の並びで、
  // points は変更点の番号（1 から。図と合わせるので付け直さない）、束ねの無い項の name は空の字
  /** @param {Point[]} items */
  groupPoints(items) {
    /** @type {Map<string, number[]>} */
    const groups = new Map();
    items.forEach((it, i) => { const g = it.group || ""; groups.set(g, [...(groups.get(g) || []), i + 1]); });
    return [...groups].map(([name, points]) => ({ name, points }));
  },
  // 差分の file の箱（名前の並び）と v.files を組む。両方とも同じ diff の同じ順（v.files は parse_diff）なので、数が合えば順で組む。
  // 名前の後ろ一致で組むと、package.json が packages/web/package.json の箱を取り、同じ階層の改名（src/{a.py → b.py}）は
  // どれにも当たらない。数が合わないときだけ、後ろ一致の一番長いもの。当たらなければ null
  /** @param {string[]} names @param {FileRow[]} files @returns {(FileRow | null)[]} */
  pairFiles(names, files) {
    /** @param {string} name */
    const named = name => files.filter(x => name.endsWith(x.path)).sort((a, b) => b.path.length - a.path.length)[0];
    return names.map((name, i) => (names.length === files.length ? files[i] : named(name)) || null);
  },
  // 出来事を、続けて動いた同じ人ごとに塊にする（20 分以内）。担当の付け替えはターンを動かさないので入れない。
  // author は PR の作者（作者のスレッドは「返信」、ほかの人のは「指摘」と数える）
  /** @param {PageEvent[]} evs @param {string | undefined} author @returns {EventGroup[]} */
  groupEvents(evs, author) {
    /** @type {EventGroup[]} */
    const groups = [];
    for (const e of evs.filter(e => !/^担当/.test(e.kind))) {
      const g = groups[groups.length - 1];
      if (g && g.who === e.who && e.min - g.lastMin <= 20) { g.items.push(e); g.last = e.when; g.lastMin = e.min; }
      else groups.push({ who: e.who, first: e.when, last: e.when, lastMin: e.min, items: [e], label: "" });
    }
    for (const g of groups) g.label = CALC.eventLabel(g.items, g.who === author);
    return groups;
  },
  // 塊 1 つでしたこと（push・スレッド・コメントは数でまとめ、ほかは種類を 1 回ずつ）
  /** @param {PageEvent[]} items @param {boolean} byAuthor */
  eventLabel(items, byAuthor) {
    /** @param {PageEvent} e */
    const kindOf = e => e.cat === "push" ? "push" : /^スレッド/.test(e.kind) ? "thread" : e.kind === "コメント" ? "comment" : "other";
    /** @param {string} kind */
    const of = kind => items.filter(e => kindOf(e) === kind);
    const push = of("push"), threads = of("thread").length, comments = of("comment").length;
    return [push.length && `push ${push[push.length - 1].sha}${push.length > 1 ? ` ほか ${push.length - 1}` : ""}`,
      threads && `${threads} 件に${byAuthor ? "返信" : "指摘"}`, comments && (comments > 1 ? `コメント ${comments}` : "コメント"),
      ...new Set(of("other").map(e => e.kind))].filter(Boolean).join(" · ");
  },
  // 「10-15 09:41」を「10/15 09:41」にした字
  /** @param {string} when */
  shortDay(when) { return String(when || "").replace(/^(\d{2})-(\d{2}) /, "$1/$2 "); },
  // 出来事の記録の行（時刻・誰・何）。新しい方の cap 個だけを並べ、省いた数を cut に返す。me は私の行（色を変える）
  /** @param {EventGroup[]} groups @param {number} cap */
  eventRows(groups, cap) {
    const rows = groups.slice(-cap).map(g => ({ when: CALC.shortDay(g.first) + (g.first === g.last ? "" : `–${CALC.shortDay(g.last).slice(-5)}`),
      who: g.who, label: g.label, me: g.who === "自分" }));
    return { rows, cut: groups.length - rows.length };
  },
  // スレッドの発言の並び。発言は GitHub と同じく古い順。私が返すターンか、持ち主の側の人が最後に返しているか、
  // 私でない人が返すターン（人の最後の発言が私でない）なら私が先、ほかの相手のターンなら私が後（私が最後に発言している）
  /** @param {PageThread} th */
  threadOrder(th) { return th.my_turn || th.side_last || (th.owes && th.owes.length) ? "mine-first" : "theirs-first"; },
  // スレッドの見出しのターンの印。端末の thread_where と同じ言葉。severe は私が返すターン（赤の印）
  /** @param {PageThread} th @returns {{ text: string, severe: boolean }} */
  threadTurnLabel(th) {
    /** @param {string} text */
    const theirs = text => ({ text, severe: false });
    if (th.my_turn) return { text: "自分が返すターン", severe: true };
    if (th.side_last) return theirs(`持ち主の側の ${th.side_last} が最後に返している（相手のターン）`);
    if (th.owes && th.owes.length) return theirs(`${th.owes.join(", ")} が返すターン（相手のターン）`);
    return theirs(th.mine ? "自分が最後に発言している（相手のターン）" : "自分は入っていない（他の人同士の会話）");
  },
  // 目次の形（body の class）。wide は窓が広いか、saved は残した開閉（"shut"・"open"・残せなかった時は null）。
  // 広ければ本文の左に並べ（toc-on）、残した開閉で始める。狭ければ閉じた形で始め、開くと本文に重ねる（toc-narrow）。
  // どの幅でも目次を作り、閉じた形でも左の端に開閉のボタンを残す（形の見た目は CSS の toc-on・toc-narrow・toc-shut）
  /** @param {boolean} wide @param {string | null} saved */
  tocClasses(wide, saved) { return { "toc-on": wide, "toc-narrow": !wide, "toc-shut": !wide || saved === "shut" }; },
  // 押した後の開閉のうち残す値。残すのは広い時だけ（狭い時に開いても、広い時の形を書き換えない）。残さなければ null
  /** @param {boolean} wide @param {boolean} shut */
  tocKeep(wide, shut) { return wide ? (shut ? "shut" : "open") : null; },
  // 開閉のボタンの字・説明・aria-expanded の値
  /** @param {boolean} wide @param {boolean} shut */
  tocButton(wide, shut) {
    return { text: shut ? "目次を開く" : wide ? "折りたたむ" : "閉じる",
      title: shut ? (wide ? "左に目次を出す" : "目次を本文に重ねて出す") : wide ? "目次を閉じて本文を広く使う" : "目次を閉じる",
      expanded: String(!shut) };
  },
};
