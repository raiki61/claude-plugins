// ── 見出し（GitHub の PR の頭と同じ並び） ──
const views = M.views || [];
const allView = views.find(v => v.id === "all") || views[views.length - 1];
const sinceView = views.find(v => v.id === "since");
const sum = (fs, k) => fs.reduce((a, f) => a + f[k], 0);
const nFiles = H.files != null ? H.files : allView ? allView.files.length : 0;
const nAdd = H.additions != null ? H.additions : allView ? sum(allView.files, "add") : 0;
const nDel = H.deletions != null ? H.deletions : allView ? sum(allView.files, "del") : 0;
const STATE = { open: ["Open", ""], draft: ["Draft", "draft"], merged: ["Merged", "merged"], closed: ["Closed", "closed"] };
const stateKey = H.draft && H.state === "open" ? "draft" : H.state;
const KIND = { commit: "commit", range: "commit の範囲", local: "ローカルのブランチ" };
const pill = STATE[stateKey]
  ? el("span", { class: "state " + STATE[stateKey][1] }, icon(M.kind === "issue" ? "dot" : "pr"), STATE[stateKey][0])
  : el("span", { class: "state neutral" }, KIND[M.kind] || "会話の話題");
const closes = ((M.links || {}).closes || []);
const title = H.title || A.title || "";
app.append(el("header", { class: "pr-head" },
  el("h1", {}, title, " ", H.ref ? el("span", { class: "num" }, H.url ? el("a", { href: H.url, class: "num" }, H.ref) : H.ref) : null),
  el("div", { class: "pr-meta" }, pill,
    H.author ? [el("b", {}, H.author), nFiles ? "が" : M.kind === "issue" ? "が起票" : null] : null,
    nFiles ? [`${nFiles} 個のファイルを変更`, el("span", { class: "add" }, `+${nAdd}`), el("span", { class: "del" }, `−${nDel}`)] : null,
    closes.length ? ["· 閉じる", closes.map(c => rich(`#${c.number}`))] : null,
    (H.notes || []).map(n => el("span", {}, "· " + n)))));

// ── 5 秒: いまのターン ──
const T = H.turn || {};
const mineTurn = T.kind === "mine";
const next = A.next || [];
// 変更のセクションの file へ飛ぶ。「前回から」を選び、畳んでいれば開く
function jump(f, text, cls, viewId) {
  return el("a", { class: cls || "go", href: "#file-" + f.anchor, onclick: e => {
    e.preventDefault();
    if (window.__selectView) window.__selectView(viewId || (sinceView ? "since" : views[0].id));
    const w = document.getElementById("file-" + f.anchor);
    if (!w) return;
    if (w.classList.contains("collapsed")) w.querySelector(".d2h-file-header").click();
    w.scrollIntoView({ block: "start" });
  } }, text);
}
const sinceSha = sinceView && sinceView.sha;
const sinceTarget = sinceView && (sinceView.files.find(f => (M.threads || []).some(t => t.path === f.path && t.changed)) || sinceView.files[0]);
// 飛び先の印は、当たる最初の 1 手にだけ付ける（全部に付くと印が読めなくなる）
const firstHit = re => next.findIndex(s => re.test(s));
const toThreads = (M.threads || []).length ? firstHit(/返信|会話|指摘/) : -1;
const toCi = (M.ci || []).length ? firstHit(/CI|赤/) : -1;
const nextItem = (s, i) => el("li", {}, el("span", {}, rich(s),
  i === 0 && sinceSha && sinceTarget && s.includes(sinceSha.slice(0, 7)) ? jump(sinceTarget, "差分へ ↓", "go") : null,
  i === toThreads ? el("a", { class: "go", href: "#threads" }, "指摘へ ↓") : null,
  i === toCi ? el("a", { class: "go", href: "#ci" }, "CI へ ↓") : null));
// 最初の画面に置くのは誰のターンと次の 1 手だけ。主役は「この PR がすること」で、ターンの詳しくはその下のセクション
if (T.label || next.length) app.append(el("div", { class: "strip", "aria-label": "誰のターン" },
  T.label ? el("span", { class: "label" + (mineTurn ? " severe" : "") }, T.label) : null,
  H.role ? el("span", { class: "muted" }, `${H.role}として`) : null,
  next.length ? el("span", { class: "nx" }, "次: ", rich(next[0])) : null,
  el("a", { class: "go", href: "#now" }, "いまのターンへ ↓")));
// いまのターンと前回からを 1 つのセクションにまとめる。同じことを 2 回出さない——状態は右の短い表に 1 回、経緯は where の文に 1 回、
// 出来事の 1 件ずつは畳んだ記録に置く（2026-10-16「今の番とか前回からとかがかなり見にくい」。以前は状態の行 5 本・
// 縦の流れ・同じことを言う文が別々のセクションに並んでいた）
const statusRows = (M.status || []).filter(st => !(st.key === "assignees" && st.value === H.author));
// 1 枚目のカードに「一言と次の一手」、その下に状態の札を 1 列、さらに下に「止めているもの」と「前回から」を
// 同じ重さで左右に並べる（2026-10-16「今の番はまだまだ見にくい」。3 つの塊が同じ重さで文を詰めていた）
const NEXT_SHOWN = 3;  // カードに出す一手の数。残りは畳む
const chipText = v => String(v || "").replace(/（[A-Z_ ]+）/g, "").replace(/（うち人が入っているもの \d+ 件）\s*/, "").replace(/。.*$/, "").trim();
const sinceCol = el("div", { class: "nb-col", id: "since" });
const turnCol = A.turn ? el("div", { class: "nb-col" }, el("div", { class: "nb-h" }, "止めているもの"), facts(A.turn, "nb-turn")) : null;
const turnBox = el("section", { class: "sec", id: "now" }, el("div", { class: "sec-head" }, el("h2", {}, "いまのターン"),
    T.label ? el("span", { class: "label" + (mineTurn ? " severe" : "") }, T.label) : null,
    el("span", { class: "sub" }, [H.role ? `${H.role}として` : null, T.detail || null].filter(Boolean).join(" · "))),
  el("div", { class: "nb-card" },
    A.headline ? el("p", { class: "headline" }, rich(A.headline)) : null,
    next.length ? [el("div", { class: "nb-h" }, "次にやること"),
      el("ol", { class: "next", "aria-label": "次にやること" }, next.slice(0, NEXT_SHOWN).map(nextItem)),
      next.length > NEXT_SHOWN ? el("details", { class: "next-more" }, el("summary", {}, `ほかに ${next.length - NEXT_SHOWN} 手`),
        el("ol", { class: "next rest", start: NEXT_SHOWN + 1 }, next.slice(NEXT_SHOWN).map((s, k) => nextItem(s, k + NEXT_SHOWN)))) : null] : null),
  statusRows.length ? el("ul", { class: "chips", "aria-label": "マージを止めているもの" }, statusRows.map(st =>
    el("li", { class: st.tone || "neutral", title: `${st.label}: ${st.value}` }, el("i"), el("b", {}, st.label), el("span", {}, chipText(st.value))))) : null,
  el("div", { class: "nb-cols" }, turnCol, sinceCol));

// ── 前回から: 出来事を、続けて動いた同じ人ごとに塊にする ──
const TL_CAP = 12;  // 出来事の記録に並べる塊の数。古い方は省いて数を書く
// 担当の付け替えを除くのと、塊の作り方は CALC.groupEvents
const groupEvents = () => CALC.groupEvents([...(M.anchor === "mine" && M.mine ? [M.mine] : []), ...(M.events || [])], H.author);
// 前回からの出来事を、時刻・誰・何の 1 行ずつに（畳んで置く。経緯は where の文で読む）
function eventLog() {
  const all = groupEvents();
  if (!all.length) return null;
  const { rows, cut } = CALC.eventRows(all, TL_CAP);
  return el("details", { class: "evlog" }, el("summary", {}, `出来事を時刻の順に見る（${all.length} 件${cut ? `。古い ${cut} 件は省いた` : ""}）`),
    el("ol", {}, rows.map(r => el("li", { class: r.me ? "me" : null },
      el("span", { class: "t" }, r.when), el("b", {}, r.who), el("span", {}, rich(r.label))))));
}

