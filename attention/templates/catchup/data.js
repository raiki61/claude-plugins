// ページの材料。id="data" の 1 か所から読む: {"data": catchup.py が組んだ事実, "fields": AI が書いたフィールド, "code": 指したコードの差分}。
// 形は lib/catchup_html.py の見本と lib/catchup_fields.py の検査。無い物は空の並びか空の辞書にして、描く所が在るかを確かめずに読めるようにする
const D = JSON.parse(document.getElementById("data").textContent) || {};
const M = D.data || {}, A = D.fields || {}, H = M.head || {}, T = H.turn || {};
const CODE = { points: [], nodes: {}, edges: {}, ...D.code };
const repo = (H.url || "").replace(/\/(pull|issues)\/\d+.*$/, "");

const views = M.views || [];
const allView = views.find(v => v.id === "all") || views[views.length - 1];
const sinceView = views.find(v => v.id === "since");
const byPath = new Map(views.flatMap(v => v.files).map(f => [f.path, f]));
const threads = M.threads || [], ci = M.ci || [];

const next = A.next || [], explain = A.explain || [];
const POINTS = (A.points && A.points.items) || [];
const FIGS = [A.figure].flat().filter(f => f && typeof f === "object");
// このセクションの語
const TERMS = (Array.isArray(A.terms) ? A.terms : []).filter(t => t && t.term && t.means);
