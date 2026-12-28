// ---- 本文のパネル（型と訳は docs/specs/2026-12-06-board-look-design.md の 8） ----
// 頭の帯（状態・題・番号・依頼元 → 宛先・時刻）は上に残し、本文だけを流す。タスクの本文と結果報告はタブで分け、結果報告が在ればそちらを先に開く。
// 結果報告は結論を先に色で囲み、未解決の質問は担当者の札にし、長いセクションは畳む。プレビューの HTML は boardsnap.py が作る
// 番号の写し（copyId）と、画面の下に短く出す知らせ（toast。answer も使う）もここに置く
// （mdview.render・outline。字は全部エスケープし、生の HTML は字で出す）。outline の題・見出しの字・担当者は生の字なので、ここで esc する
const PART_OPEN = 1400;   // 結果報告のセクションは、中身がこの字数以下なら開いて出す（長いセクションは畳み、見出しに字数を出す）
/** @type {TextKind[]} */
const PTABS = ["ask", "deliver"];
/** @type {string | null} */
let panelId = null;
/** @type {HTMLElement | null} */
let panelFrom = null;   // 閉じたときにフォーカスを戻す先（パネルを開いた番号のボタン）
/** @type {TextKind} */
let panelTab = "ask";
/** @param {string} id */
function openText(id) {
  panelId = id;
  // Safari はボタンを押してもフォーカスを移さないので、番号のボタンでなければ覚えない（閉じたら同じ番号のボタンを探す）
  const a = document.activeElement;
  panelFrom = a && a.getAttribute && a.getAttribute("data-text") === id ? /** @type {HTMLElement} */ (a) : null;
  const ask = askOf(id);
  panelHead(id, ask, []);
  $("panel-tabs").innerHTML = "";
  $("panel-body").innerHTML = `<div class="empty">読み込み中…</div>`;
  $("panel").hidden = false;
  $("scrim").hidden = false;
  $("panel-close").focus();
  fetch(`text?id=${encodeURIComponent(id)}`)
    .then(r => (r.ok ? r.json() : null))
    .then((/** @type {TextAnswer | null} */ j) => { if (panelId === id) showTexts(id, ask, (j && j.texts) || []); })
    .catch(e => { if (panelId === id) $("panel-body").innerHTML = `<div class="note">読み込めませんでした: ${esc(e)}</div>`; });
}
/** @param {string} id @param {AskEntry | null | undefined} ask @param {TextFile[]} texts */
function showTexts(id, ask, texts) {   // 届いた本文と結果報告（texts）を、頭の帯とタブに分けて描く
  if (!texts.length) {
    $("panel-body").innerHTML = `<div class="empty">このタスクの本文と結果報告のファイルが見つかりません</div>`;
    return;
  }
  panelHead(id, ask, texts);
  const by = {ask: texts.filter(x => x.kind !== "deliver"), deliver: texts.filter(x => x.kind === "deliver").sort((p, q) => (q.at || 0) - (p.at || 0))};
  $("panel-tabs").innerHTML = PTABS.map(k => `<button role="tab" id="ptab-${k}" data-ptab="${k}" aria-controls="pane-${k}" aria-selected="false" tabindex="-1">`
    + `${esc(TEXT_KIND[k])}${k === "deliver" ? `<span class="n">${by.deliver.length}</span>` : ""}</button>`).join("");
  const title = $("panel-title").textContent;
  $("panel-body").innerHTML = PTABS.map(k => `<section role="tabpanel" id="pane-${k}" data-pane="${k}" aria-labelledby="ptab-${k}" hidden>`
    + (k === "ask" ? askPane(by.ask, title) : deliverPane(by.deliver, title)) + `</section>`).join("");
  setPtab(by.deliver.length ? "deliver" : "ask", false);
}
/** @param {TextFile} x */
const party = x => (x.from || x.to ? `<span>${esc(`${x.from || "?"} → ${x.to || "?"}`)}</span>` : "");   // 依頼元 → 宛先
/** @param {number} sec */
const stamp = sec => `${esc(clock(sec))}（${esc(ago(sec))}）`;
// 頭の帯の題: ボードのタスクの題、無ければタスクの本文の頭の見出し
/** @param {string} id @param {AskEntry | null | undefined} ask @param {TextFile | undefined} askText */
const panelTitle = (id, ask, askText) => (ask && ask.title) || (askText && askText.outline && askText.outline.title) || `タスク ${short(id)}`;
/** @param {string} id @param {AskEntry | null | undefined} ask @param {TextFile[]} texts */
function panelHead(id, ask, texts) {   // 頭の帯
  const askText = texts.find(x => x.kind === "ask");
  const dl = texts.filter(x => x.kind === "deliver");
  $("panel-title").textContent = panelTitle(id, ask, askText);
  $("panel-state").innerHTML = ask ? badge(ask.state) : "";
  $("panel-id").textContent = id;
  drawPanelQs();
  $("panel-meta").innerHTML = (ask && ask.company ? `<span>${esc(ask.company)}</span>` : "")
    + (askText ? askMeta(askText) : "")
    + (dl.length ? `<span>結果報告 ${dl.length} 件・最新 ${stamp(Math.max(0, ...dl.map(x => x.at || 0)))}</span>` : "");
}
/** @param {TextFile} x */
function askMeta(x) {   // タスクの本文 x の依頼元 → 宛先と、受けた時刻
  return party(x) + (x.at ? `<span title="${esc(clock(x.at))}">受けた ${stamp(x.at)}</span>` : "");
}
/** @param {TextFile[]} list @param {string} title */
function askPane(list, title) {
  return list.length ? list.map(x => doc(x, title, true)).join("") : `<div class="empty">タスクの本文のファイルが見つかりません</div>`;
}
/** @param {TextFile[]} list @param {string} title */
function deliverPane(list, title) {   // 新しい結果報告を上に出し、前の物は 1 つの畳みに入れる
  if (!list.length) return `<div class="empty">まだ結果報告はありません</div>`;
  const [now, ...old] = list;
  return doc(now, title, false)
    + (old.length ? fold("older", `older:${panelId}`, `前の結果報告 ${old.length} 件`, old.map(x => doc(x, title, false)).join("")) : "");
}
/** @param {TextFile} x */
function docMeta(x) {   // ファイルの頭の小さな行: 番号・時刻・依頼元 → 宛先・置き場
  return `<div class="doc-meta"><span class="mono">${esc(short(x.id))}</span>${x.at ? `<span>${stamp(x.at)}</span>` : ""}${party(x)}`
    + `<span class="path mono">${esc(x.path || "")}</span></div>`;
}
/** @param {TextFile} x @param {string} title @param {boolean} ask */
function doc(x, title, ask) {   // 1 つのファイル
  const meta = docMeta(x);
  const raw = `<pre class="raw">${esc(x.text)}</pre>`;
  if (typeof x.html !== "string") return `<article class="doc">${meta}<pre>${esc(x.text)}</pre></article>`;
  if (!x.outline) return `<article class="doc">${meta}${x.html}${raw}</article>`;
  return `<article class="doc">${meta}<div class="md">${outlined(x, x.outline, title, ask)}</div>${raw}</article>`;
}
/** @param {Section} s */
const isConclusion = s => /^結論/.test(s.plain || "");
/** @param {Section} s */
const isNone = s => !s.items && /^(なし|無し|ありません|特になし)。?$/.test(String(s.html).replace(/<[^>]*>/g, "").trim());
/** @param {TextFile} x @param {Outline} o @param {string} title @param {boolean} ask */
function outlined(x, o, title, ask) {   // 見出しで分けた本文: 題・頭書き・結論の枠・残りのセクション
  const secs = o.sections || [];
  const top = secs.find(isConclusion);
  return (o.title && o.title !== title ? `<h3 class="doc-title">${esc(o.title)}</h3>` : "")
    + (o.front || "")
    + (top ? `<div class="callout"><div class="label">${top.title}</div>${top.html}</div>` : "")
    // 鍵に並びの番号を入れる（同じ名前の見出しが 2 つ在っても開閉を分ける）
    + secs.map((s, n) => (s === top ? "" : sectionHtml(s, `sec:${x.id}:${n}:${s.plain}`, ask || s.size <= PART_OPEN))).join("");
}
/** @param {Section} s @param {string} key @param {boolean} open */
function sectionHtml(s, key, open) {   // 結論でないセクション 1 つ。key は開け閉じを覚える鍵、open は覚えた物が無いときに開いて出すか
  if (!s.level) return s.html;   // 頭の見出しの前の字（見出しが空の ## は level が 1 以上なので枠を出す）
  const head = `<span class="sec-t"><span class="h">${s.title}</span></span>`;
  if (isNone(s)) return `<div class="part none">${head}<span class="sec-n">なし</span></div>`;
  if (s.items) {
    return fold("part", key, `${head}<span class="sec-n">${s.items.length} 件</span>`,
                `<div class="sec-b"><ul class="items">${s.items.map(itemHtml).join("")}</ul></div>`);
  }
  return fold("part", key, `${head}<span class="sec-n peek">約 ${s.size} 字</span>`, `<div class="sec-b">${s.html}</div>`, open);
}
/** @param {HolderItem} i */
function itemHtml(i) {   // 未解決の質問 1 件と、その担当者の札
  const owner = /^(owner:|持ち主)/.test(i.holder || "") ? " owner" : "";
  return `<li><div>${i.html}</div>`
    + (i.holder ? `<div class="chips"><span class="chip${owner}" title="担当者">${esc(i.holder)}</span></div>` : "") + `</li>`;
}
/** @param {TextKind} k @param {boolean} focus */
function setPtab(k, focus) {   // タスクの本文｜結果報告のタブ（WAI-ARIA の tabs の型。矢印で動かし、選んだタブだけ Tab で入る）
  panelTab = k;
  for (const t of PTABS) {
    const b = $(`ptab-${t}`), p = $(`pane-${t}`);
    if (b) { b.setAttribute("aria-selected", String(t === k)); b.tabIndex = t === k ? 0 : -1; }
    if (p) p.hidden = t !== k;
  }
  $("panel-body").scrollTop = 0;
  const tab = $(`ptab-${k}`);
  if (focus && tab) tab.focus();
}
/** @param {TextView} v */
function setTextView(v) {   // 本文のパネルの「プレビュー｜ソース」。選んだ方を覚え、開き直しても保つ
  ui.textView = v;
  $("panel").setAttribute("data-text-view", v);
  for (const b of document.querySelectorAll("button[data-text-view]")) b.setAttribute("aria-pressed", String(b.getAttribute("data-text-view") === v));
}
function closePanel() {
  if (panelId === null) return;
  const id = panelId;
  panelId = null;
  $("panel").hidden = true;
  $("scrim").hidden = true;
  // 開いている間に描き直すと押したボタンは消えているので、同じ番号の、見えているボタンを探して戻す
  /** @type {HTMLElement | null | undefined} */
  let back = panelFrom && panelFrom.isConnected ? panelFrom : null;
  if (!back) back = [.../** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-text]"))].find(b => b.getAttribute("data-text") === id && b.offsetParent !== null);
  if (back && back.focus) back.focus();
  panelFrom = null;
}
/** @param {KeyboardEvent} e */
function trapFocus(e) {   // パネルを開いている間は、Tab でパネルの外へ出さない（中の見えているボタン・リンク・畳みの間で回す）
  const f = [.../** @type {NodeListOf<HTMLElement>} */ ($("panel").querySelectorAll('button, a[href], summary, [tabindex="0"]'))].filter(x => x.tabIndex >= 0 && x.getClientRects().length);
  if (!f.length) return;
  const i = f.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  if (i === -1 || (e.shiftKey ? i === 0 : i === f.length - 1)) {
    e.preventDefault();
    f[i === -1 ? 0 : e.shiftKey ? f.length - 1 : 0].focus();
  }
}
/** @param {KeyboardEvent} e */
function tabKey(e) {   // タブの上の ← → Home End（Alt・Ctrl・Meta 付きはブラウザーの「戻る」などに渡す）
  if (e.altKey || e.ctrlKey || e.metaKey) return false;
  const i = PTABS.indexOf(panelTab);
  /** @type {Record<string, number | undefined>} */
  const to = {ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: PTABS.length - 1};
  const j = to[e.key];
  if (j === undefined) return false;
  e.preventDefault();
  setPtab(PTABS[(j + PTABS.length) % PTABS.length], true);
  return true;
}

/** @param {string} id */
function copyId(id) {
  const done = () => toast(`番号 ${id} をコピーしました`);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(id).then(done, () => copyByCommand(id, done));
  } else {
    copyByCommand(id, done);
  }
}
/** @param {string} id @param {() => void} done */
function copyByCommand(id, done) {   // クリップボードの API が使えない画面（http の転送など）向け
  const ta = document.createElement("textarea");
  ta.value = id;
  document.body.appendChild(ta);
  ta.select();
  const ok = document.execCommand("copy");
  ta.remove();
  if (ok) done(); else toast(`コピーできませんでした: ${id}`);
}
/** @type {number | undefined} */
let toastTimer;
/** @param {string} text */
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.className = "on";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = ""; }, 1500);
}
