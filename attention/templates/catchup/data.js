// ページの材料。id="data" の 1 か所から読む: {"data": catchup.py が組んだ事実, "fields": AI が書いたフィールド, "code": 指したコードの差分}。
// 形は lib/catchup_html.py の見本と lib/catchup_fields.py の検査。無い物は空の並びか空の辞書にして、描く所が在るかを確かめずに読めるようにする
/** @type {Partial<PageData>} */
const D = JSON.parse(/** @type {HTMLElement} */ (document.getElementById("data")).textContent) || {};
/** @type {Partial<Page>} */
const M = D.data || {};
/** @type {Partial<PageFields>} */
const A = D.fields || {};
/** @type {Partial<Head>} */
const H = M.head || {};
/** @type {Partial<Turn>} */
const T = H.turn || {};
/** @type {PageCode} */
const CODE = { points: [], nodes: {}, edges: {}, ...D.code };
const repo = (H.url || "").replace(/\/(pull|issues)\/\d+.*$/, "");

const views = M.views || [];
const allView = views.find(v => v.id === "all") || views[views.length - 1];
const sinceView = views.find(v => v.id === "since");
const byPath = new Map(views.flatMap(v => v.files).map(f => [f.path, f]));
const threads = M.threads || [], ci = M.ci || [];

const next = A.next || [], explain = A.explain || [];
const POINTS = (A.points && A.points.items) || [];
const FIGS = /** @type {Figure[]} */ ([A.figure].flat().filter(f => f && typeof f === "object"));
// このセクションの語
const TERMS = (Array.isArray(A.terms) ? A.terms : []).filter(t => t && t.term && t.means);
