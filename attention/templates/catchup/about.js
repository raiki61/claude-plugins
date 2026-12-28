// 「この PR がすること」のセクション: ひとこと → 図と変えたこと → 語と説明。

/** @type {Record<string, string>} */
const ABOUT = { pr: "この PR がすること", issue: "この issue の中身", commit: "この commit がすること", range: "この範囲がすること", local: "このブランチでしていること" };
// 図は、描く所（figSlots の 1 つずつ）をページに置いてから、その実の幅を測って描く。幅で形を決める図（BY_WIDTH。graph の
// 向き・前後の並べ方・倍率）は、幅が変わったら（窓の幅を変えた・目次を開け閉めした・VS Code で横に分けた）描き直す。
// 描いた時の幅のままだと、狭めた窓で図が枠からはみ出した（2026-12-08、PR3268 の図）。ほかの形は CSS で幅に沿うので描き直さない。
// 描く幅は枠の内側（figure.fig の左右の padding 16px と線 1px を引いた幅）
const FIG_INSET = 34;
const BY_WIDTH = new Set(["graph"]);
const figSlots = FIGS.map(() => el("div", { class: "fig-slot" }));
// 図を 1 枚描く。描く途中で例外が出たら、その図の枠に描けなかったことを書いて返す（ほかの図と下のセクションは続けて描く）。
// 例外は握りつぶさず、受け止めていない例外と同じ所（ブラウザのコンソール）へ出す
/** @param {Figure} f @param {number} room */
function drawFigure(f, room) {
  try {
    return /** @type {(F: Figure, room: number) => HTMLElement} */ (FIGURES[f.kind])(f, room);
  } catch (e) {
    reportError(e);
    return figure(f, "図", el("p", { class: "note" }, "この図は描けなかった（訳はブラウザのコンソールに出ている）。"));
  }
}
/** @param {Figure} f @param {HTMLElement} slot */
function mountFigure(f, slot) {
  if (!FIGURES[f.kind]) return;
  /** @type {number | null} */
  let drawnAt = null;
  const paint = () => {
    const room = Math.max(240, slot.clientWidth - FIG_INSET);
    if (room === drawnAt) return;
    drawnAt = room;
    // 外す図の箱から開いた札は閉じる（外れた箱に付いたまま残ると、同じ箱を押し直しても閉じない）
    if (pop && slot.contains(pop.anchor)) closePop();
    slot.replaceChildren(...[drawFigure(f, room)].flat());
  };
  paint();
  if (!BY_WIDTH.has(f.kind) || !("ResizeObserver" in window)) return;
  let queued = 0;
  new ResizeObserver(() => { cancelAnimationFrame(queued); queued = requestAnimationFrame(paint); }).observe(slot);
}
const mountFigures = () => FIGS.forEach((f, i) => mountFigure(f, figSlots[i]));

// 図と変えたこと。凡例は窓が広ければ図が少し縮んでも右に置く（下に回すと、図と見比べられず、項を開くたびにページが飛んだ。2026-10-16）
function figuresWithKey() {
  if (!A.points) return figSlots;
  const key = pointsKey(A.points);
  return FIGS.length ? el("div", { class: "fig-key" }, el("div", { class: "fk-figs" }, figSlots), el("aside", { class: "fk-key" }, key)) : key;
}
// 説明と、このセクションの語。窓が広ければ語を説明の右に並べる。置き方は描いた時の幅で決め、窓の幅を変えても組み直さない
// （目次は fitToc が、凡例と図は CSS と mountFigures が窓の幅に追従する）
function explainWithTerms() {
  const terms = TERMS.length ? el("div", { class: "terms" }, el("div", { class: "terms-h" }, "このセクションに出てくる語"),
    el("dl", {}, TERMS.map(t => [el("dt", {}, t.term), el("dd", {}, rich(t.means))]))) : null;
  const text = explain.length ? el("div", { id: "explain" }, el("div", { class: "prose" }, explain.map(p => el("p", {}, rich(p))))) : null;
  return isWide() && terms && text ? el("div", { class: "ex-row" }, text, el("aside", { class: "ex-side" }, terms)) : [terms, text];
}
function aboutSection() {
  if (!A.lead && !explain.length && !FIGS.length && !A.points) return null;
  const sec = section("about", ABOUT[String(M.kind)] || "この話題", null,
    A.lead ? el("p", { class: "lead" }, rich(A.lead)) : null, figuresWithKey(), explainWithTerms());
  sec.classList.add("about");
  return sec;
}
