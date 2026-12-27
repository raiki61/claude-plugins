const ABOUT = { pr: "この PR がすること", issue: "この issue の中身", commit: "この commit がすること", range: "この範囲がすること", local: "このブランチでしていること" };
const FIGS = (Array.isArray(A.figure) ? A.figure : A.figure ? [A.figure] : []).filter(f => f && typeof f === "object");
// 窓が広ければ、左に目次を置き、説明の右に「このセクションの語」を並べる。語の置き方は描いた時の幅で決め、窓の幅を変えても
// 組み直さない（目次は fitToc が、凡例と図は CSS と mountFigures が窓の幅に追従する）
const WIDE_AT = 1200;
const WIDE = window.innerWidth >= WIDE_AT;
// 目次を折りたたんだかは localStorage に残す。HTML ビューア（VS Code の custom editor）は拡張と表示の種類ごとに同じ origin で
// ページを開くので、開き直しても、ほかの catchup のページでも同じ形で始まる。図の幅は本文の幅で決まるので、図を描く前に読む。
// 残せない所（保存を止めた窓など）では毎回開いた形で始め、開閉はできる
const TOC_KEY = "catchup.toc";
const tocSaved = () => { try { return localStorage.getItem(TOC_KEY); } catch (e) { return null; } };
const tocSave = v => { try { localStorage.setItem(TOC_KEY, v); } catch (e) { /* 残せなくても開閉はできる */ } };
// 目次の形を窓の幅に合わせる（形の決まりは CALC.tocClasses）。窓の幅が 1200px をまたいだ時だけ形を替え、またがない resize では
// 開閉を保つ
let tocWide = null;
const fitToc = () => {
  const wide = window.innerWidth >= WIDE_AT;
  if (wide === tocWide) return false;
  tocWide = wide;
  for (const [name, on] of Object.entries(CALC.tocClasses(wide, tocSaved()))) document.body.classList.toggle(name, on);
  return true;
};
fitToc();
// 図は、描く所（figSlots の 1 つずつ）をページに置いてから、その実の幅を測って描く。幅で形を決める図（BY_WIDTH。graph の
// 向き・前後の並べ方・倍率）は、幅が変わったら（窓の幅を変えた・目次を開け閉めした・VS Code で横に分けた）描き直す。
// 描いた時の幅のままだと、狭めた窓で図が枠からはみ出した（2026-12-08、PR3268 の図）。ほかの形は CSS で幅に沿うので描き直さない。
// 描く幅は枠の内側（figure.fig の左右の padding 16px と線 1px を引いた幅）
const FIG_INSET = 34;
const BY_WIDTH = new Set(["graph"]);
const figSlots = FIGS.map(() => el("div", { class: "fig-slot" }));
function mountFigures() {
  FIGS.forEach((f, i) => {
    const draw = FIGURES[f.kind], slot = figSlots[i];
    if (!draw) return;
    let drawnAt = null;
    const paint = () => {
      const room = Math.max(240, slot.clientWidth - FIG_INSET);
      if (room === drawnAt) return;
      drawnAt = room;
      // 外す図の箱から開いた札は閉じる（外れた箱に付いたまま残ると、同じ箱を押し直しても閉じない）
      if (pop && slot.contains(pop.anchor)) closePop();
      slot.replaceChildren(...[draw(f, room)].flat().filter(Boolean));
    };
    paint();
    if (BY_WIDTH.has(f.kind) && "ResizeObserver" in window) { let q = 0; new ResizeObserver(() => { cancelAnimationFrame(q); q = requestAnimationFrame(paint); }).observe(slot); }
  });
}
if (A.lead || (A.explain || []).length || FIGS.length || A.points) {
  app.append(section("about", ABOUT[M.kind] || "この話題", null,
    A.lead ? el("p", { class: "lead" }, rich(A.lead)) : null,
    // 凡例は窓が広ければ図が少し縮んでも右に置く（下に回すと、図と見比べられず、項を開くたびにページが飛んだ。2026-10-16）
    A.points && FIGS.length ? el("div", { class: "fig-key" }, el("div", { class: "fk-figs" }, figSlots),
      el("aside", { class: "fk-key" }, pointsKey(A.points)))
      : [figSlots, A.points ? pointsKey(A.points) : null],
    (() => {
      const terms = TERMS.length ? el("div", { class: "terms" }, el("div", { class: "terms-h" }, "このセクションに出てくる語"),
        el("dl", {}, TERMS.flatMap(t => [el("dt", {}, t.term), el("dd", {}, rich(t.means))]))) : null;
      const text = (A.explain || []).length ? el("div", { id: "explain" }, prose(...A.explain)) : null;
      return WIDE && terms && text ? el("div", { class: "ex-row" }, text, el("aside", { class: "ex-side" }, terms)) : [terms, text];
    })(),
    null));
  app.lastChild.classList.add("about");
  mountFigures();
}
// 前回からは、いまのターンのセクションの中の小見出しにする（別の大きなセクションにしない）
const since0 = M.anchor === "mine" && M.mine ? `${String(M.mine.when).replace(/^(\d{2})-(\d{2}) /, "$1/$2 ")} から` : null;
const evlog = eventLog();
if (A.where || evlog) sinceCol.append(
  el("div", { class: "nb-h" }, M.anchor_label || "前回から", since0 ? el("span", { class: "muted" }, `（${since0}）`) : null),
  facts(A.where, "nb-where"), evlog);
else sinceCol.remove();
app.append(turnBox);

