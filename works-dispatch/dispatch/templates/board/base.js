// TODO ボードのページ（docs/specs/2026-12-05-goals-board-design.md の 5・6、見た目は docs/specs/2026-12-06-board-look-design.md）。
// boardview.py の model が返す JSON を /data と /events（SSE）で受けて描く。ログに書くのは、持ち主の質問に答える小窓（answer）だけ。
// この部品は、ボードの決まりを知らない物だけを置く（ライブラリの元）: 要素を引く・字を逃がす・localStorage と JSON の読み書き
/** @template {keyof PageElements} K @param {K} id @returns {PageElements[K]} */
const $ = id => /** @type {PageElements[K]} */ (document.getElementById(id));
/** @type {Record<string, string>} */
const ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
/** @param {unknown} s */
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ESCAPES[c]);
/** @param {unknown} v @returns {v is Record<string, unknown>} */
const isRecord = v => v !== null && typeof v === "object" && !Array.isArray(v);

// localStorage の字。無い・読めないときは null
/** @param {string} key */
function saved(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}
/** @param {string} key @param {string} v */
function store(key, v) {
  try { localStorage.setItem(key, v); } catch (e) { console.warn("localStorage に書けない", e); }
}
/** @template {string} T @param {readonly T[]} allowed @param {string | null} v @returns {v is T} */
const oneOf = (allowed, v) => allowed.includes(/** @type {T} */ (v));
// 覚えた値が allowed のどれかならその値、ほかは null
/** @template {string} T @param {string} key @param {readonly T[]} allowed */
function stored(key, allowed) {
  const v = saved(key);
  return oneOf(allowed, v) ? v : null;
}
// JSON の字を値にする。空と読めない字は null
/** @param {string | null} text @returns {unknown} */
function parsed(text) {
  try { return JSON.parse(text || "null"); } catch (e) { return null; }
}
