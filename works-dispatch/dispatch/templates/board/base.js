// TODO ボードのページ（docs/specs/2026-12-05-goals-board-design.md の 5・6、見た目は docs/specs/2026-12-06-board-look-design.md）。
// boardview.py の model が返す JSON を /data と /events（SSE）で受けて描く。ログに書くのは、持ち主の質問に答える小窓（answer）だけ。
// この部品は、ボードの決まりを知らない物だけを置く（ライブラリの元）: 要素を引く・字を逃がす・localStorage と JSON の読み書き
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const isRecord = v => v !== null && typeof v === "object" && !Array.isArray(v);

// localStorage の字。無い・読めないときは null
function saved(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}
function store(key, v) {
  try { localStorage.setItem(key, v); } catch (e) { console.warn("localStorage に書けない", e); }
}
// 覚えた値が allowed のどれかならその値、ほかは null
function stored(key, allowed) {
  const v = saved(key);
  return allowed.includes(v) ? v : null;
}
// JSON の字を値にする。空と読めない字は null
function parsed(text) {
  try { return JSON.parse(text || "null"); } catch (e) { return null; }
}
