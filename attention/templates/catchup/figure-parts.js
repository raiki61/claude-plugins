// 図のどの形でも使う部品: 前後の印の読み・枠と凡例・コマ送り。
// 自由に書く図（html）のほかは、AI は箱と関係だけを宣言し、座標は書かない。変更前だけに在る物は in: "before"、変更後だけに在る物は in: "after"、変わった物は was に前の字を持つ

// 前後の 2 枚に分けた図で、その枚（ph。分けない図は null）に出す物か
/** @param {Phased} x @param {Panel} ph */
const inPanel = (x, ph) => !ph || !x.in || x.in === ph;
/** @param {Panel} ph */
const phaseName = ph => ph === "before" ? "変更前" : "変更後";
// その枚に出す字。変更前の枚では前の字（was）
/** @template T @param {Phased} x @param {Panel} ph @param {T} now @returns {T | string} */
const textIn = (x, ph, now) => ph === "before" && x.was ? x.was : now;
// 物の色の class。AI の tone が先、次に増えた・消えた、次に変わった物（was）の前と後。names は {after, before, was: [前の枚, 後の枚]}
/** @param {Phased} x @param {Panel} ph @param {PhaseNames} names */
function phaseClass(x, ph, names) {
  if (x.tone) return x.tone;
  if (x.in && names[x.in]) return names[x.in];
  if (x.was && names.was) return names.was[ph === "before" ? 0 : 1];
  return "";
}
/** @type {PhaseNames} */
const BOX_CLASS = { after: "new", before: "gone", was: ["bad", "good"] };    // 箱・画面の部品・表の行
const LINE_CLASS = { after: "good", before: "bad" };                          // 線・やり取り
/** @param {Phased} x */
const lineClass = x => classes(phaseClass(x, null, LINE_CLASS), x.in === "before" && "gone");
// 増えた物に「新」、消えた物に「消」の札
/** @type {Record<string, string>} */
const PHASE_TAG = { new: "新", gone: "消" };
/** @param {string} cls @param {string} name */
const phaseTag = (cls, name) => PHASE_TAG[cls] ? el("span", { class: name }, PHASE_TAG[cls]) : null;

/** @param {Figure} F */
const figcaption = F => F.caption ? el("figcaption", {}, rich(F.caption)) : null;
/** @param {Figure} F @param {string} fallback @param {...Kid} kids */
const figure = (F, fallback, ...kids) => el("figure", { class: "fig", "aria-label": F.caption || fallback }, ...kids, figcaption(F));
// 凡例。項が 1 つも無ければ出さない
/** @param {boolean} when @param {string} cls @param {string} text */
const legendItem = (when, cls, text) => when ? el("span", {}, el("i", { class: cls }), text) : null;
/** @param {...(HTMLElement | null)} items */
function legend(...items) {
  const shown = items.filter(Boolean);
  return shown.length ? el("div", { class: "g-legend" }, shown) : null;
}

// コマ送り（play）: AI はコマごとに光らせるものと一言だけを書き、動き・ボタン・時間は機械が持つ。
// 図が画面に 6 割以上入ったら自動で始めてくり返す（2026-10-16「自動でスムーズに動かせないか」）。図が画面の外にある間は
// 止め、図の中を押したら（箱を押して変更を開いたときなど）自動を止める。マウスを乗せただけでは止めない（乗せると止まるのは
// 直感的でないと言われた）。動きを減らす設定なら自動で始めない
const REDUCED = /** @type {Partial<Window>} */ (window).matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
const FRAME_MS = 3200, REST_MS = 1800;  // 1 コマの長さと、一巡した後に全体を見せる長さ
// 読む人が止めたコマ送り（コマの並びで覚える）。窓の幅が変わって図を描き直しても、止めたままにする
const USER_STOPPED = new WeakSet();
// frames はコマ（text を持つ）の並び、apply(k) は k 番目のコマの物を光らせる手（-1 は全体）。操作の列の要素を返す
/** @param {{ text: string }[]} frames @param {(k: number) => void} apply */
function player(frames, apply) {
  /** @type {Animation | null} */
  let anim = null;
  let i = -1, playing = false, seen = false, userStopped = USER_STOPPED.has(frames);
  // 読む人が止めた・動かしたかは、描き直した図にも引き継ぐ（USER_STOPPED）。止めるのは読む人の操作の所だけで覚える
  /** @param {boolean} v */
  const hold = v => { userStopped = v; if (v) USER_STOPPED.add(frames); else USER_STOPPED.delete(frames); };
  /** @param {number} k */
  const stopAt = k => { hold(true); stop(); go(k); };
  const cap = el("span", { class: "pl-cap" });
  const bar = el("i");
  const dots = frames.map((f, k) => el("button", { type: "button", class: "pl-dot", title: f.text, onclick: () => stopAt(k) }, String(k + 1)));
  const btn = el("button", { type: "button", class: "pl-btn", onclick: () => { if (playing) { hold(true); stop(); } else { hold(false); start(); } } }, "▶ 順に見る");
  const all = el("button", { type: "button", class: "pl-btn ghost", onclick: () => stopAt(-1) }, "全体");
  const wholeText = () => playing ? "全体" : "図が見えると自動で動く。図をクリックすると止まる";
  /** @param {number} k */
  function go(k) {
    i = k; apply(k);
    dots.forEach((d, j) => d.classList.toggle("on", j === k));
    cap.replaceChildren(...(k < 0 ? [wholeText()] : [el("b", {}, `${k + 1} / ${frames.length}`), "　", ...rich(frames[k].text)]));
  }
  // 時間は進み具合の帯の動きで測る。止めると帯も止まり、続きから進む
  function tick() {
    if (!playing) return;
    // 描き直しで外れた古い図のコマ送りは止める（外れた後も時間で回り続けないように）
    if (!root.isConnected) { stop(); return; }
    const last = i >= frames.length - 1;
    go(last ? -1 : i + 1);
    if (anim) anim.cancel();
    anim = bar.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: last ? REST_MS : FRAME_MS, easing: "linear" });
    anim.onfinish = tick;
    if (!seen) anim.pause();
  }
  function start() { if (playing) return; playing = true; btn.textContent = "⏸ 止める"; if (i >= frames.length - 1) i = -1; tick(); }
  function stop() { playing = false; btn.textContent = "▶ 順に見る"; if (anim) { anim.cancel(); anim = null; } }
  // 図が見えたら動かし、見えなくなったら帯を止める
  /** @param {boolean} visible */
  function watch(visible) {
    seen = visible;
    if (!seen) { if (anim) anim.pause(); }
    else if (!playing && !userStopped && !REDUCED) start();
    else if (anim) anim.play();
  }
  go(-1);
  const root = el("div", { class: "player" }, btn, el("span", { class: "pl-dots" }, dots), all, cap, el("span", { class: "pl-bar" }, bar));
  requestAnimationFrame(() => {
    const fig = root.closest("figure") || root;
    fig.addEventListener("click", e => { if (playing && !root.contains(/** @type {Node} */ (e.target))) { hold(true); stop(); } });
    watchVisible(fig, root, watch, stop);
  });
  return root;
}
// fig が画面に見えているかが変わるたびに onchange(見えているか) を呼ぶ。root がページから外れたら ongone を呼んで見張りを終える
/** @param {Element} fig @param {Element} root @param {(visible: boolean) => void} onchange @param {() => void} ongone */
function watchVisible(fig, root, onchange, ongone) {
  if (!("IntersectionObserver" in window)) return;
  const io = new IntersectionObserver(es => {
    if (!root.isConnected) { ongone(); io.disconnect(); return; }
    // 画面より背の高い図は 6 割入ることがないので、画面の半分以上を占めたら見えているとする
    for (const e of es) onchange(e.isIntersecting && (e.intersectionRatio >= 0.6 || e.intersectionRect.height >= window.innerHeight * 0.5));
  }, { threshold: [0, 0.2, 0.4, 0.6, 0.8] });
  io.observe(fig);
}
