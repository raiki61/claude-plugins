// ページの頭（件名と状態）・誰のターンの 1 行・「いまのターン」のセクション。

// ── 見出し（GitHub の PR の頭と同じ並び） ──
/** @type {Record<string, [string, string]>} */
const STATE = { open: ["Open", ""], draft: ["Draft", "draft"], merged: ["Merged", "merged"], closed: ["Closed", "closed"] };
/** @type {Record<string, string>} */
const KIND = { commit: "commit", range: "commit の範囲", local: "ローカルのブランチ" };
function statePill() {
  const state = STATE[H.draft && H.state === "open" ? "draft" : String(H.state)];
  if (!state) return el("span", { class: "state neutral" }, KIND[String(M.kind)] || "会話の話題");
  const [name, cls] = state;
  return el("span", { class: "state " + cls }, icon(M.kind === "issue" ? "dot" : "pr"), name);
}
// 変えたファイルの数と、増えた行・減った行。GitHub の答え（H）に無ければ、全体の差分から数える
function changeSize() {
  const files = allView ? allView.files : [];
  /** @param {"add" | "del"} k */
  const sum = k => files.reduce((n, f) => n + f[k], 0);
  return { files: H.files ?? files.length, add: H.additions ?? sum("add"), del: H.deletions ?? sum("del") };
}
const refLink = () => H.ref ? el("span", { class: "num" }, H.url ? el("a", { href: H.url, class: "num" }, H.ref) : H.ref) : null;
// 「hanako が 3 個のファイルを変更 +4 −1」。issue は「hanako が起票」
function whoDidWhat() {
  const { files, add, del } = changeSize(), did = files ? "が" : M.kind === "issue" ? "が起票" : null;
  return [H.author ? [el("b", {}, H.author), did] : null, files ? [`${files} 個のファイルを変更`, plusMinus(add, del)] : null];
}
function pageHead() {
  const closes = (M.links || {}).closes || [];
  return el("header", { class: "pr-head" },
    el("h1", {}, H.title || A.title || "", " ", refLink()),
    el("div", { class: "pr-meta" }, statePill(), whoDidWhat(), closes.length ? ["· 閉じる", closes.map(c => rich(`#${c.number}`))] : null,
      (H.notes || []).map(n => el("span", {}, "· " + n))));
}

// ── 5 秒: いまのターン ──
const turnLabel = () => T.label ? el("span", { class: "label" + (T.kind === "mine" ? " severe" : "") }, T.label) : null;
// 最初の画面に置くのは誰のターンと次の 1 手だけ。主役は「この PR がすること」で、ターンの詳しくはその下のセクション
function turnStrip() {
  if (!T.label && !next.length) return null;
  return el("div", { class: "strip", "aria-label": "誰のターン" }, turnLabel(), H.role ? el("span", { class: "muted" }, `${H.role}として`) : null,
    next.length ? el("span", { class: "nx" }, "次: ", rich(next[0])) : null, el("a", { class: "go", href: "#now" }, "いまのターンへ ↓"));
}

// ── 次にやること ──
const NEXT_SHOWN = 3;  // カードに出す一手の数。残りは畳む
// 最初の一手が前回からの commit を名指していれば、指摘のあった file（無ければ先頭の file）の差分へのリンク
/** @param {string} s */
function diffLink(s) {
  if (!sinceView || !sinceView.sha || !s.includes(sinceView.sha.slice(0, 7))) return null;
  /** @param {FileRow} f */
  const answered = f => threads.some(t => t.path === f.path && t.changed);
  const f = sinceView.files.find(answered) || sinceView.files[0];
  return f ? jump(f, "差分へ ↓") : null;
}
function nextSteps() {
  if (!next.length) return null;
  // 飛び先の印は、当たる最初の 1 手にだけ付ける（全部に付くと印が読めなくなる）
  const toThreads = threads.length ? next.findIndex(s => /返信|会話|指摘/.test(s)) : -1;
  const toCi = ci.length ? next.findIndex(s => /CI|赤/.test(s)) : -1;
  const items = next.map((s, i) => el("li", {}, el("span", {}, rich(s), i === 0 ? diffLink(s) : null,
    i === toThreads ? el("a", { class: "go", href: "#threads" }, "指摘へ ↓") : null, i === toCi ? el("a", { class: "go", href: "#ci" }, "CI へ ↓") : null)));
  const rest = items.slice(NEXT_SHOWN);
  return [el("div", { class: "nb-h" }, "次にやること"), el("ol", { class: "next", "aria-label": "次にやること" }, items.slice(0, NEXT_SHOWN)),
    rest.length ? el("details", { class: "next-more" }, el("summary", {}, `ほかに ${rest.length} 手`), el("ol", { class: "next rest", start: NEXT_SHOWN + 1 }, rest)) : null];
}
// マージを止めているものの短い札。作者だけが担当なら、見出しの作者と同じことなので出さない
/** @param {string} v */
const chipText = v => String(v || "").replace(/（[A-Z_ ]+）/g, "").replace(/（うち人が入っているもの \d+ 件）\s*/, "").replace(/。.*$/, "").trim();
function blockerChips() {
  const rows = (M.status || []).filter(st => !(st.key === "assignees" && st.value === H.author));
  return rows.length ? el("ul", { class: "chips", "aria-label": "マージを止めているもの" }, rows.map(st =>
    el("li", { class: st.tone || "neutral", title: `${st.label}: ${st.value}` }, el("i"), el("b", {}, st.label), el("span", {}, chipText(st.value))))) : null;
}

// ── 前回から ──
const TL_CAP = 12;  // 出来事の記録に並べる塊の数。古い方は省いて数を書く
// 前回からの出来事を、続けて動いた同じ人ごとの塊（CALC.groupEvents）にし、時刻・誰・何の 1 行ずつに（畳んで置く。経緯は where の文で読む）
function eventLog() {
  const all = CALC.groupEvents([...(M.anchor === "mine" && M.mine ? [M.mine] : []), ...(M.events || [])], H.author);
  if (!all.length) return null;
  const { rows, cut } = CALC.eventRows(all, TL_CAP);
  return el("details", { class: "evlog" }, el("summary", {}, `出来事を時刻の順に見る（${all.length} 件${cut ? `。古い ${cut} 件は省いた` : ""}）`),
    el("ol", {}, rows.map(r => el("li", { class: r.me ? "me" : null },
      el("span", { class: "t" }, r.when), el("b", {}, r.who), el("span", {}, rich(r.label))))));
}
function sinceColumn() {
  const log = eventLog();
  if (!A.where && !log) return null;
  const from = M.anchor === "mine" && M.mine ? el("span", { class: "muted" }, `（${CALC.shortDay(M.mine.when)} から）`) : null;
  return el("div", { class: "nb-col", id: "since" }, el("div", { class: "nb-h" }, M.anchor_label || "前回から", from), facts(A.where, "nb-where"), log);
}
const blockersColumn = () => A.turn ? el("div", { class: "nb-col" }, el("div", { class: "nb-h" }, "止めているもの"), facts(A.turn, "nb-turn")) : null;

// いまのターンと前回からを 1 つのセクションにまとめる。同じことを 2 回出さない——状態は短い札に 1 回、経緯は where の文に 1 回、
// 出来事の 1 件ずつは畳んだ記録に置く（2026-10-16「今の番とか前回からとかがかなり見にくい」。以前は状態の行 5 本・
// 縦の流れ・同じことを言う文が別々のセクションに並んでいた）。1 枚目のカードに「一言と次の一手」、その下に状態の札を 1 列、
// さらに下に「止めているもの」と「前回から」を同じ重さで左右に並べる（2026-10-16「今の番はまだまだ見にくい」。3 つの塊が同じ重さで文を詰めていた）
function nowSection() {
  return el("section", { class: "sec", id: "now" },
    el("div", { class: "sec-head" }, el("h2", {}, "いまのターン"), turnLabel(),
      el("span", { class: "sub" }, [H.role && `${H.role}として`, T.detail].filter(Boolean).join(" · "))),
    el("div", { class: "nb-card" }, A.headline ? el("p", { class: "headline" }, rich(A.headline)) : null, nextSteps()),
    blockerChips(), el("div", { class: "nb-cols" }, blockersColumn(), sinceColumn()));
}
