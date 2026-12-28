// Runs the inline scripts of the board page (templates/board.html with the parts of templates/board/ put in) in node with a fake browser, for test_board_page.py and test_board_page_inbox.py.
// Usage: node board_page.js <page.html> <scenario.json>  -> prints one JSON object on stdout.
//
// The fake browser is permissive: any element property or method that is not modelled returns another fake element,
// so the page may build its DOM with innerHTML strings or with createElement. What is observed:
// - writes: every string the page puts into the document (innerHTML/outerHTML/insertAdjacentHTML as "html";
//   textContent/innerText/nodeValue/createTextNode/append(string) as "text"), in order, with the step index.
// - notifications: every `new Notification(title, options)`.
// - requests: every fetch (url, method). navigations: location writes, window.open, history.pushState/replaceState.
// - storage: localStorage at the end. errors: exceptions thrown by the page script or its handlers.
//
// Scenario JSON (the types of it and of the output are in browsertypes.py): {"permission": "granted"|"denied"|"default", "storage": {key: value},
//                 "data": <JSON served at data>, "texts": {receipt: <JSON served at text?id=receipt>},
//                 "updates": [<JSON sent as an SSE "update" event>, ...], "click": <receipt or absent>,
//                 "key": <content of <meta name="works-dispatch-key"> (the page key board.py writes in), or absent for "">}
// "click": after the updates, for every data-* attribute whose value is the receipt in the written HTML, a fake click
// target carrying only that attribute is sent to every click listener (document, window, elements, onclick properties,
// and inline onclick="..." attributes that mention the receipt). The clicks are written as the last step.
"use strict";
const fs = require("fs");
const vm = require("vm");

const [pagePath, scenarioPath] = process.argv.slice(2);
const html = fs.readFileSync(pagePath, "utf8");
/** @type {Scenario} */
const sc = JSON.parse(fs.readFileSync(scenarioPath, "utf8"));

/** @type {Browsed} */
const out = {writes: [], notifications: [], requests: [], navigations: [], errors: [], storage: {}, eventSources: 0,
             notificationsAfter: [], body: {view: null, owner: null}};
let step = -1;
/** @param {WriteKind} kind @param {unknown} value */
const write = (kind, value) => out.writes.push({step, kind, value: String(value)});
/** @type {Listener[]} */
const allListeners = [];
/** @type {Store[]} */
const allElements = [];
// What the page throws is an Error of the vm context, so `instanceof Error` is false here
/** @param {string} where @param {unknown} thrown */
function fail(where, thrown) {
  const e = /** @type {{stack?: string} | null | undefined} */ (thrown);
  out.errors.push(`${where}: ${e && e.stack ? e.stack : e}`);
}

const HTML_PROPS = new Set(["innerHTML", "outerHTML"]);
const TEXT_PROPS = new Set(["textContent", "innerText", "nodeValue"]);
const ZERO_PROPS = new Set(["scrollTop", "scrollLeft", "scrollHeight", "scrollWidth", "clientHeight", "clientWidth",
                            "offsetTop", "offsetLeft", "offsetHeight", "offsetWidth", "length", "childElementCount"]);
const FALSE_PROPS = new Set(["open", "checked", "hidden", "disabled"]);
const EMPTY_PROPS = new Set(["innerHTML", "outerHTML", "textContent", "innerText", "value", "id", "className",
                             "tagName", "nodeName", "title"]);

const NULL_PROPS = new Set(["parentNode", "parentElement", "firstChild", "lastChild", "firstElementChild", "nextSibling", "previousSibling"]);
const LIST_PROPS = new Set(["children", "childNodes", "attributes"]);
/** @type {[Set<string>, () => unknown][]} */
const VALUES = [[LIST_PROPS, () => []], [NULL_PROPS, () => null], [ZERO_PROPS, () => 0], [FALSE_PROPS, () => false], [EMPTY_PROPS, () => ""]];
/** @param {object} o @param {PropertyKey} p */
const has = (o, p) => Object.prototype.hasOwnProperty.call(o, p);

// What a symbol (or `then`, so that awaiting an element does not treat it as a promise) reads as.
/** @param {string | symbol} p */
function symbolValue(p) {
  if (p === Symbol.toPrimitive) return () => "";
  if (p === Symbol.iterator) return function* () {};
  return undefined;
}
// The value of a property the page never wrote: a method, a plain default, or another fake element when it is not modelled.
/** @param {string} p @param {Record<string, unknown>} methods */
function unwritten(p, methods) {
  if (p in methods) return methods[p];
  const known = VALUES.find(([names]) => names.has(p));
  return known ? known[1]() : fakeElement();
}

function fakeClassList() {
  /** @type {Set<string>} */
  const classes = new Set();
  /** @type {Fakes} */
  const list = {add: (...c) => c.forEach(x => classes.add(x)), remove: (...c) => c.forEach(x => classes.delete(x)),
          toggle: (c, on) => { const v = on === undefined ? !classes.has(c) : !!on; v ? classes.add(c) : classes.delete(c); return v; },
          contains: c => classes.has(c), replace: (a, b) => { classes.delete(a); classes.add(b); }};
  return list;
}

/** @param {string} [tag] @returns {Fake} */
function fakeElement(tag) {
  /** @type {Store} */
  const store = {tagName: (tag || "div").toUpperCase(), style: {}, dataset: {}};
  /** @type {Record<string, string>} */
  const attrs = {};
  /** @type {Listener[]} */
  const listeners = [];
  /** @type {Fake} */
  let self;
  /** @type {Fakes} */
  const methods = {
    getAttribute: k => (k in attrs ? attrs[k] : null), setAttribute: (k, v) => { attrs[k] = String(v); },
    removeAttribute: k => { delete attrs[k]; }, hasAttribute: k => k in attrs, toggleAttribute: k => { attrs[k] = ""; return true; },
    addEventListener: (type, fn) => { listeners.push([type, fn]); allListeners.push([type, fn]); }, removeEventListener: () => {},
    insertAdjacentHTML: (pos, s) => write("html", s), insertAdjacentText: (pos, s) => write("text", s),
    append: (...xs) => xs.forEach(x => { if (typeof x === "string") write("text", x); }),
    prepend: (...xs) => xs.forEach(x => { if (typeof x === "string") write("text", x); }),
    replaceChildren: (...xs) => xs.forEach(x => { if (typeof x === "string") write("text", x); }),
    appendChild: x => x, insertBefore: x => x, removeChild: x => x, replaceChild: x => x, remove: () => {},
    querySelectorAll: () => [], getElementsByClassName: () => [], getElementsByTagName: () => [],
    querySelector: () => null, closest: () => null, matches: () => false, contains: () => false,
    focus: () => {}, blur: () => {}, click: () => {}, select: () => {}, scrollIntoView: () => {}, scrollTo: () => {},
    getBoundingClientRect: () => ({top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0}),
    showModal: () => { store.open = true; }, show: () => { store.open = true; }, close: () => { store.open = false; },
    cloneNode: () => fakeElement(tag), forEach: () => {},
    classList: fakeClassList(), isConnected: true, get ownerDocument() { return /** @type {Fake} */ (document); },
  };
  const target = () => self;
  self = new Proxy(target, {
    get(t, p) {
      if (typeof p === "symbol" || p === "then") return symbolValue(p);
      return has(store, p) ? store[p] : unwritten(p, methods);
    },
    set(t, p, v) {
      if (HTML_PROPS.has(String(p))) write("html", v);
      else if (TEXT_PROPS.has(String(p))) write("text", v);
      store[p] = v;
      return true;
    },
    apply() { return fakeElement(); },
    has() { return true; },
  });
  allElements.push(store);
  return self;
}

const byId = new Map();
const bySelector = new Map();
/** @type {Listener[]} */
const docListeners = [];
const document = fakeElement("#document");
/** @type {Fakes} */
const docExtra = {
  getElementById: id => { if (!byId.has(id)) byId.set(id, fakeElement()); return byId.get(id); },
  querySelector: s => {
    if (!bySelector.has(s)) {
      const el = fakeElement();
      if (String(s).includes("works-dispatch-key")) el.setAttribute("content", sc.key || "");
      bySelector.set(s, el);
    }
    return bySelector.get(s);
  },
  querySelectorAll: () => [],
  createElement: t => fakeElement(t),
  createDocumentFragment: () => fakeElement("#fragment"),
  createTextNode: s => { write("text", s); return fakeElement("#text"); },
  addEventListener: (type, fn) => { docListeners.push([type, fn]); allListeners.push([type, fn]); }, removeEventListener: () => {},
  execCommand: () => true, hasFocus: () => true,
  body: fakeElement("body"), documentElement: fakeElement("html"), head: fakeElement("head"),
  hidden: false, visibilityState: "visible", readyState: "complete",
};
const documentProxy = new Proxy(document, {
  get(t, p) { return has(docExtra, p) ? docExtra[String(p)] : t[p]; },
  set(t, p, v) { t[p] = v; return true; },
});

/** @param {Record<string, string>} initial */
function storage(initial) {
  const m = new Map(Object.entries(initial || {}));
  return {getItem: (/** @type {string} */ k) => m.get(k) ?? null, setItem: (/** @type {unknown} */ k, /** @type {unknown} */ v) => { m.set(String(k), String(v)); },
          removeItem: (/** @type {string} */ k) => { m.delete(k); }, clear: () => m.clear(), key: (/** @type {number} */ i) => [...m.keys()][i] ?? null,
          get length() { return m.size; }, _dump: () => Object.fromEntries(m)};
}
const localStorage = storage(sc.storage);

class Notification {
  /** @param {unknown} title @param {{body?: unknown}} [options] */
  constructor(title, options) { out.notifications.push({title: String(title), body: String((options && options.body) || "")}); }
  close() {}
  addEventListener() {}
  static requestPermission() { return Promise.resolve(Notification.permission); }
}
Notification.permission = sc.permission || "default";

/** @type {EventSource[]} */
const sources = [];
class EventSource {
  /** @param {unknown} url */
  constructor(url) {
    this.url = String(url);
    /** @type {Listener[]} */
    this.listeners = [];
    this.readyState = 0;
    sources.push(this);
    out.eventSources++;
  }
  /** @param {string} type @param {Function} fn */
  addEventListener(type, fn) { this.listeners.push([type, fn]); }
  removeEventListener() {}
  close() { this.readyState = 2; }
  /** @param {string} type @param {object} event */
  fire(type, event) {
    for (const [t, fn] of this.listeners) if (t === type) call(`EventSource ${type}`, () => fn(event));
    const prop = /** @type {Record<string, unknown>} */ (/** @type {unknown} */ (this))["on" + type];
    if (typeof prop === "function") call(`EventSource on${type}`, () => prop.call(this, event));
  }
}

/** @param {number} status @param {unknown} body @returns {FakeResponse} */
function response(status, body) {
  return {ok: status >= 200 && status < 300, status,
          json: () => Promise.resolve(JSON.parse(JSON.stringify(body))), text: () => Promise.resolve(JSON.stringify(body))};
}
/** @param {string} path */
function answer(path) {   // The response of a GET path of --board
  if (path === "data" || path.startsWith("data?")) return response(200, sc.data);
  const texts = sc.texts || {};
  const id = path.startsWith("text?") ? new URLSearchParams(path.slice(5)).get("id") : null;
  return id !== null && has(texts, id) ? response(200, texts[id]) : response(404, "not found");
}
/** @param {unknown} url @param {{method?: unknown}} [init] */
function fetch(url, init) {
  const u = String(url);
  out.requests.push({url: u, method: String((init && init.method) || "GET").toUpperCase()});
  return Promise.resolve(answer(u.replace(/^https?:\/\/[^/]+/, "").replace(/^\.?\//, "")));
}

const location = new Proxy(/** @type {Record<string | symbol, unknown>} */ ({href: "http://localhost:18791/", origin: "http://localhost:18791", protocol: "http:",
                            host: "localhost:18791", hostname: "localhost", port: "18791", pathname: "/", search: "", hash: ""}), {
  get(t, p) {
    if (p === "assign" || p === "replace") return (/** @type {unknown} */ u) => out.navigations.push(`location.${p} ${u}`);
    if (p === "reload") return () => out.navigations.push("location.reload");
    if (p === "toString") return () => t.href;
    return t[p];
  },
  set(t, p, v) { if (p !== "hash") out.navigations.push(`location.${String(p)} = ${v}`); t[p] = v; return true; },
});

/** @param {string} where @param {() => unknown} fn */
function call(where, fn) {
  try { return fn(); } catch (e) { fail(where, e); return undefined; }
}
/** @type {Listener[]} */
const winListeners = [];
/** @type {Fakes} */
const ctx = {
  document: documentProxy, localStorage, sessionStorage: storage({}), Notification, EventSource, fetch, location,
  navigator: {clipboard: {writeText: () => Promise.resolve()}, userAgent: "node", language: "ja"},
  history: /** @type {Fakes} */ ({pushState: (s, t, u) => out.navigations.push(`history.pushState ${u}`),
            replaceState: (s, t, u) => out.navigations.push(`history.replaceState ${u}`)}),
  open: u => { out.navigations.push(`window.open ${u}`); return null; },
  scrollX: 0, scrollY: 0, pageXOffset: 0, pageYOffset: 0, innerHeight: 800, innerWidth: 1200,
  scrollTo: () => {}, scroll: () => {}, scrollBy: () => {},
  addEventListener: (type, fn) => { winListeners.push([type, fn]); allListeners.push([type, fn]); }, removeEventListener: () => {},
  matchMedia: () => ({matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}}),
  getComputedStyle: () => fakeElement(), getSelection: () => ({removeAllRanges() {}, addRange() {}}),
  requestAnimationFrame: f => setTimeout(() => call("requestAnimationFrame", () => f(0)), 0), cancelAnimationFrame: () => {},
  setTimeout: (f, ms, ...a) => (typeof f === "function" && (ms || 0) <= 50 ? setTimeout(() => call("setTimeout", () => f(...a)), 0) : 0),
  clearTimeout: id => clearTimeout(id), setInterval: () => 0, clearInterval: () => {},
  queueMicrotask, structuredClone, URL, URLSearchParams, TextEncoder, TextDecoder, AbortController,
  CSS: {escape: String}, alert: () => {}, confirm: () => false, prompt: () => null,
  console: /** @type {Fakes} */ ({log: (...a) => console.error(...a), info: (...a) => console.error(...a), warn: (...a) => console.error(...a),
            error: (...a) => console.error(...a), debug: () => {}}),
};
ctx.window = ctx;
ctx.self = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);

process.on("unhandledRejection", e => fail("unhandledRejection", e));
process.on("uncaughtException", e => fail("uncaughtException", e));

/** @param {string} s */
const unescapeHtml = s => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&#x27;/g, "'")
  .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

/** @param {string} attr @param {string} receipt @returns {Fake} */
function clickTarget(attr, receipt) {
  const camel = attr.slice(5).replace(/-([a-z])/g, (/** @type {string} */ m, /** @type {string} */ c) => c.toUpperCase());
  const t = fakeElement("button");
  const mentions = (/** @type {unknown} */ sel) => typeof sel === "string" && sel.includes(attr);
  /** @type {Fakes} */
  const extra = {dataset: {[camel]: receipt}, getAttribute: k => (k === attr ? receipt : null), hasAttribute: k => k === attr,
                 closest: sel => (mentions(sel) ? proxy : null), matches: mentions};
  const proxy = new Proxy(t, {get: (o, p) => (has(extra, p) ? extra[String(p)] : o[p]),
                              set: (o, p, v) => { o[p] = v; return true; }});
  return proxy;
}

// The data-* attributes whose value is the receipt in the HTML the page has written.
/** @param {string} receipt @param {string} htmlWrites */
function attrsNaming(receipt, htmlWrites) {
  const quoted = receipt.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new Set([...htmlWrites.matchAll(new RegExp(`(data-[\\w-]+)\\s*=\\s*["']${quoted}["']`, "g"))].map(m => m[1]));
}
/** @param {string} attr @param {string} receipt */
async function clickAttr(attr, receipt) {
  const target = clickTarget(attr, receipt);
  const event = {type: "click", target, currentTarget: target, button: 0, preventDefault() {}, stopPropagation() {},
                 stopImmediatePropagation() {}};
  for (const [, fn] of allListeners.filter(([type]) => type === "click")) call(`click ${attr}`, () => fn.call(target, event));
  for (const store of allElements.filter(x => typeof x.onclick === "function")) call(`onclick ${attr}`, () => /** @type {Function} */ (store.onclick).call(target, event));
  await flush();
}
/** @param {string} code */
async function clickInline(code) {
  const target = fakeElement("button");
  ctx.__event = {type: "click", target, currentTarget: target, preventDefault() {}, stopPropagation() {}};
  call("inline onclick", () => vm.runInContext(`(function (event) { ${code} }).call(__event.target, __event)`, ctx));
  await flush();
}
/** @param {string} receipt */
async function clickReceipt(receipt) {
  const htmlWrites = out.writes.filter(w => w.kind === "html").map(w => w.value).join("\n");
  for (const attr of attrsNaming(receipt, htmlWrites)) await clickAttr(attr, receipt);
  const inline = [...htmlWrites.matchAll(/\sonclick\s*=\s*"([^"]*)"/g)].map(m => unescapeHtml(m[1]));
  for (const code of inline.filter(c => c.includes(receipt) || c.includes(receipt.slice(-6)))) await clickInline(code);
}

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };

function runScripts() {
  for (const m of html.matchAll(/<script(\s[^>]*)?>([\s\S]*?)<\/script>/gi)) {
    if (/\ssrc\s*=/.test(m[1] || "")) fail("script", "external script");
    else call("page script", () => vm.runInContext(m[2], ctx, {filename: "board.html"}));
  }
}
/** @param {string} where @param {Listener[]} listeners @param {string[]} types */
function fireLoaded(where, listeners, types) {
  for (const [t, fn] of listeners) if (types.includes(t)) call(`${where} ${t}`, () => fn({}));
}
// The server sends the current JSON as the first "update" right after connecting (board.py _events), so the first
// update repeats `data`; later updates are the scenario's changes.
/** @param {unknown} data @param {boolean} first */
async function sendUpdate(data, first) {
  for (const s of sources) {
    if (first) { s.readyState = 1; s.fire("open", {type: "open"}); }
    s.fire("update", {type: "update", data: JSON.stringify(data)});
  }
  await flush();
  out.notificationsAfter.push(out.notifications.length);
}

(async () => {
  runScripts();
  fireLoaded("document", docListeners, ["DOMContentLoaded", "readystatechange"]);
  fireLoaded("window", winListeners, ["load", "DOMContentLoaded"]);
  await flush();
  out.notificationsAfter.push(out.notifications.length);
  const updates = [sc.data, ...(sc.updates || [])];
  for (step = 0; step < updates.length; step++) await sendUpdate(updates[step], step === 0);
  step = updates.length - 1;
  if (sc.click) {
    step = updates.length;
    await clickReceipt(String(sc.click));
    await flush();
  }
  out.storage = localStorage._dump();
  // The page's `document` is documentProxy, whose body is docExtra.body. The bare `document` here is the raw fake element,
  // and its `body` would be a new fake element on every read, so read the page's body through docExtra.
  const body = /** @type {Fake} */ (docExtra.body);
  out.body = {view: body.dataset.view ?? null, owner: body.dataset.owner ?? null};   // 選んだ表示と絞り込み（CSS が出し分ける）
  // Exit only when the write is done: a write to a pipe is asynchronous on POSIX and process.exit() drops what is still pending
  // (https://nodejs.org/api/process.html#a-note-on-process-io). Exit explicitly, so a timer the page keeps rearming cannot hold node.
  process.stdout.write(JSON.stringify(out), () => process.exit(0));
})();
