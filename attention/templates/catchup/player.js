// ── この PR がすること ──
// 図の形は AI が中身から選ぶ（graph・sequence・compare）。AI は箱と関係だけを宣言し、座標は書かない。
// 置き場所は機械が決める（graph は dagre。sequence と compare は等分の格子）。
const CODE = D.code || {};
const POINTS = (A.points && A.points.items) || [];
const inPanel = (x, ph) => !ph || !x.in || x.in === ph;

// 変更点の 1 行（変更点の並びと、図の箱を押したときに出るパネルで同じ形）
// コードは大きな窓で開く（画面の 9 割。Esc で閉じる）。凡例や箱の中で開くと幅が足りず、行が切れた（2026-10-16）
let codeDlg = null;
function openCode(title, code) {
  if (!codeDlg) {
    codeDlg = el("dialog", { class: "code-dlg", onclick: e => { if (e.target === codeDlg) codeDlg.close(); } });
    document.body.append(codeDlg);
  }
  const box = el("div", { class: "code-dlg-body" });
  const head = el("div", { class: "code-dlg-head" }, el("b", {}, rich(title)),
    el("span", { class: "muted" }, [...new Set(code.map(c => c.path))].join("・")),
    el("button", { type: "button", onclick: () => codeDlg.close() }, "閉じる（Esc）"));
  codeDlg.replaceChildren(head, box);
  codeDlg.showModal();
  fillCode(box, code);
  box.querySelectorAll("a.go").forEach(a => a.addEventListener("click", () => codeDlg.close()));
}

// コマ送り（play）: AI はコマごとに光らせるものと一言だけを書き、動き・ボタン・時間は機械が持つ。
// 図が画面に 6 割以上入ったら自動で始めてくり返す（2026-10-16「自動でスムーズに動かせないか」）。図が画面の外にある間は
// 止め、図の中を押したら（箱を押して変更を開いたときなど）自動を止める。マウスを乗せただけでは止めない（乗せると止まるのは
// 直感的でないと言われた）。動きを減らす設定なら自動で始めない
const REDUCED = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
const FRAME_MS = 3200, REST_MS = 1800;  // 1 コマの長さと、一巡した後に全体を見せる長さ
// 読む人が止めたコマ送り（コマの並びで覚える）。窓の幅が変わって図を描き直しても、止めたままにする
const USER_STOPPED = new WeakSet();
function player(frames, apply) {
  let i = -1, playing = false, anim = null, seen = false, userStopped = USER_STOPPED.has(frames);
  // 読む人が止めた・動かしたかは、描き直した図にも引き継ぐ（USER_STOPPED）。止めるのは読む人の操作の所だけで覚える
  const hold = v => { userStopped = v; if (v) USER_STOPPED.add(frames); else USER_STOPPED.delete(frames); };
  const cap = el("span", { class: "pl-cap" });
  const bar = el("i");
  const dots = frames.map((f, k) => el("button", { type: "button", class: "pl-dot", title: f.text, onclick: () => { hold(true); stop(); go(k); } }, String(k + 1)));
  const btn = el("button", { type: "button", class: "pl-btn", onclick: () => { if (playing) { hold(true); stop(); } else { hold(false); start(); } } }, "▶ 順に見る");
  const all = el("button", { type: "button", class: "pl-btn ghost", onclick: () => { hold(true); stop(); go(-1); } }, "全体");
  function go(k) {
    i = k; apply(k);
    dots.forEach((d, j) => d.classList.toggle("on", j === k));
    cap.replaceChildren(...(k < 0 ? [playing ? "全体" : "図が見えると自動で動く。図をクリックすると止まる"] : [el("b", {}, `${k + 1} / ${frames.length}`), "　", ...rich(frames[k].text)]));
  }
  // 時間は進み具合の帯の動きで測る。止めると帯も止まり、続きから進む
  function tick() {
    if (!playing) return;
    // 描き直しで外れた古い図のコマ送りは止める（外れた後も時間で回り続けないように）
    if (!root.isConnected) { stop(); return; }
    const last = i >= frames.length - 1;
    if (last) go(-1); else go(i + 1);
    const ms = last ? REST_MS : FRAME_MS;
    if (anim) anim.cancel();
    anim = bar.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], { duration: ms, easing: "linear" });
    anim.onfinish = () => { if (playing) tick(); };
    if (!seen) anim.pause();
  }
  function start() { if (playing) return; playing = true; btn.textContent = "⏸ 止める"; if (i >= frames.length - 1) i = -1; tick(); }
  function stop() { playing = false; btn.textContent = "▶ 順に見る"; if (anim) { anim.cancel(); anim = null; } }
  go(-1);
  const root = el("div", { class: "player" }, btn, el("span", { class: "pl-dots" }, dots), all, cap, el("span", { class: "pl-bar" }, bar));
  requestAnimationFrame(() => {
    const fig = root.closest("figure") || root;
    fig.addEventListener("click", e => { if (playing && !root.contains(e.target)) { hold(true); stop(); } });
    if (!("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver(es => {
      if (!root.isConnected) { stop(); io.disconnect(); return; }
      for (const e of es) {
        // 画面より背の高い図は 6 割入ることがないので、画面の半分以上を占めたら見えているとする
        seen = e.isIntersecting && (e.intersectionRatio >= 0.6 || e.intersectionRect.height >= window.innerHeight * 0.5);
        if (!seen) { if (anim) anim.pause(); continue; }
        if (!playing && !userStopped && !REDUCED) start();
        else if (anim) anim.play();
      }
    }, { threshold: [0, 0.2, 0.4, 0.6, 0.8] });
    io.observe(fig);
  });
  return root;
}
