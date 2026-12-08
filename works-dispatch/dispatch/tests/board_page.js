// Runs the inline scripts of the board page (templates/board.html) in node with a fake browser, for test_board_page.py and test_board_page_inbox.py.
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
// Scenario JSON: {"permission": "granted"|"denied"|"default", "storage": {key: value},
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
const sc = JSON.parse(fs.readFileSync(scenarioPath, "utf8"));

const out = {writes: [], notifications: [], requests: [], navigations: [], errors: [], storage: {}, eventSources: 0,
             notificationsAfter: []};
let step = -1;
const write = (kind, value) => out.writes.push({step, kind, value: String(value)});
const allListeners = [];
const allElements = [];
const fail = (where, e) => out.errors.push(`${where}: ${e && e.stack ? e.stack : e}`);

const HTML_PROPS = new Set(["innerHTML", "outerHTML"]);
const TEXT_PROPS = new Set(["textContent", "innerText", "nodeValue"]);
const ZERO_PROPS = new Set(["scrollTop", "scrollLeft", "scrollHeight", "scrollWidth", "clientHeight", "clientWidth",
                            "offsetTop", "offsetLeft", "offsetHeight", "offsetWidth", "length", "childElementCount"]);
const FALSE_PROPS = new Set(["open", "checked", "hidden", "disabled"]);
const EMPTY_PROPS = new Set(["innerHTML", "outerHTML", "textContent", "innerText", "value", "id", "className",
                             "tagName", "nodeName", "title"]);

function fakeElement(tag) {
  const store = {tagName: (tag || "div").toUpperCase(), style: {}, dataset: {}};
  const attrs = {};
  const listeners = [];
  const classes = new Set();
  const classList = {add: (...c) => c.forEach(x => classes.add(x)), remove: (...c) => c.forEach(x => classes.delete(x)),
                     toggle: (c, on) => { const v = on === undefined ? !classes.has(c) : !!on; v ? classes.add(c) : classes.delete(c); return v; },
                     contains: c => classes.has(c), replace: (a, b) => { classes.delete(a); classes.add(b); }};
  let self;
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
  };
  const target = () => self;
  self = new Proxy(target, {
    get(t, p) {
      if (p === Symbol.toPrimitive) return () => "";
      if (p === Symbol.iterator) return function* () {};
      if (typeof p === "symbol" || p === "then") return undefined;
      if (Object.prototype.hasOwnProperty.call(store, p)) return store[p];
      if (p === "classList") return classList;
      if (p === "children" || p === "childNodes") return [];
      if (p === "attributes") return [];
      if (p === "parentNode" || p === "parentElement" || p === "firstChild" || p === "lastChild"
          || p === "firstElementChild" || p === "nextSibling" || p === "previousSibling") return null;
      if (p === "isConnected") return true;
      if (p === "ownerDocument") return document;
      if (p in methods) return methods[p];
      if (ZERO_PROPS.has(p)) return 0;
      if (FALSE_PROPS.has(p)) return false;
      if (EMPTY_PROPS.has(p)) return "";
      return fakeElement();
    },
    set(t, p, v) {
      if (HTML_PROPS.has(p)) write("html", v);
      else if (TEXT_PROPS.has(p)) write("text", v);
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
const docListeners = [];
const document = fakeElement("#document");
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
  get(t, p) { return Object.prototype.hasOwnProperty.call(docExtra, p) ? docExtra[p] : t[p]; },
  set(t, p, v) { t[p] = v; return true; },
});

function storage(initial) {
  const m = new Map(Object.entries(initial || {}));
  return {getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => { m.set(String(k), String(v)); },
          removeItem: k => { m.delete(k); }, clear: () => m.clear(), key: i => [...m.keys()][i] ?? null,
          get length() { return m.size; }, _dump: () => Object.fromEntries(m)};
}
const localStorage = storage(sc.storage);

class Notification {
  constructor(title, options) { out.notifications.push({title: String(title), body: String((options && options.body) || "")}); }
  close() {}
  addEventListener() {}
  static requestPermission() { return Promise.resolve(Notification.permission); }
}
Notification.permission = sc.permission || "default";

const sources = [];
class EventSource {
  constructor(url) { this.url = String(url); this.listeners = []; this.readyState = 0; sources.push(this); out.eventSources++; }
  addEventListener(type, fn) { this.listeners.push([type, fn]); }
  removeEventListener() {}
  close() { this.readyState = 2; }
  fire(type, event) {
    for (const [t, fn] of this.listeners) if (t === type) call(`EventSource ${type}`, () => fn(event));
    const prop = this["on" + type];
    if (typeof prop === "function") call(`EventSource on${type}`, () => prop.call(this, event));
  }
}

function response(status, body) {
  return {ok: status >= 200 && status < 300, status,
          json: () => Promise.resolve(JSON.parse(JSON.stringify(body))), text: () => Promise.resolve(JSON.stringify(body))};
}
function fetch(url, init) {
  const u = String(url);
  out.requests.push({url: u, method: String((init && init.method) || "GET").toUpperCase()});
  const path = u.replace(/^https?:\/\/[^/]+/, "").replace(/^\.?\//, "");
  if (path === "data" || path.startsWith("data?")) return Promise.resolve(response(200, sc.data));
  if (path.startsWith("text?")) {
    const id = new URLSearchParams(path.slice(5)).get("id");
    const texts = sc.texts || {};
    return Promise.resolve(Object.prototype.hasOwnProperty.call(texts, id) ? response(200, texts[id]) : response(404, "not found"));
  }
  return Promise.resolve(response(404, "not found"));
}

const location = new Proxy({href: "http://localhost:18791/", origin: "http://localhost:18791", protocol: "http:",
                            host: "localhost:18791", hostname: "localhost", port: "18791", pathname: "/", search: "", hash: ""}, {
  get(t, p) {
    if (p === "assign" || p === "replace") return u => out.navigations.push(`location.${p} ${u}`);
    if (p === "reload") return () => out.navigations.push("location.reload");
    if (p === "toString") return () => t.href;
    return t[p];
  },
  set(t, p, v) { if (p !== "hash") out.navigations.push(`location.${String(p)} = ${v}`); t[p] = v; return true; },
});

function call(where, fn) {
  try { return fn(); } catch (e) { fail(where, e); return undefined; }
}
const winListeners = [];
const ctx = {
  document: documentProxy, localStorage, sessionStorage: storage({}), Notification, EventSource, fetch, location,
  navigator: {clipboard: {writeText: () => Promise.resolve()}, userAgent: "node", language: "ja"},
  history: {pushState: (s, t, u) => out.navigations.push(`history.pushState ${u}`),
            replaceState: (s, t, u) => out.navigations.push(`history.replaceState ${u}`)},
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
  CSS: {escape: s => String(s)}, alert: () => {}, confirm: () => false, prompt: () => null,
  console: {log: (...a) => console.error(...a), info: (...a) => console.error(...a), warn: (...a) => console.error(...a),
            error: (...a) => console.error(...a), debug: () => {}},
};
ctx.window = ctx;
ctx.self = ctx;
ctx.globalThis = ctx;
vm.createContext(ctx);

process.on("unhandledRejection", e => fail("unhandledRejection", e));
process.on("uncaughtException", e => fail("uncaughtException", e));

const unescapeHtml = s => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&#x27;/g, "'")
  .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

function clickTarget(attr, receipt) {
  const camel = attr.slice(5).replace(/-([a-z])/g, (m, c) => c.toUpperCase());
  const t = fakeElement("button");
  const mentions = sel => typeof sel === "string" && sel.includes(attr);
  const extra = {dataset: {[camel]: receipt}, getAttribute: k => (k === attr ? receipt : null), hasAttribute: k => k === attr,
                 closest: sel => (mentions(sel) ? proxy : null), matches: mentions};
  const proxy = new Proxy(t, {get: (o, p) => (Object.prototype.hasOwnProperty.call(extra, p) ? extra[p] : o[p]),
                              set: (o, p, v) => { o[p] = v; return true; }});
  return proxy;
}

async function clickReceipt(receipt) {
  const htmlWrites = out.writes.filter(w => w.kind === "html").map(w => w.value).join("\n");
  const quoted = receipt.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const attrs = new Set([...htmlWrites.matchAll(new RegExp(`(data-[\\w-]+)\\s*=\\s*["']${quoted}["']`, "g"))].map(m => m[1]));
  for (const attr of attrs) {
    const target = clickTarget(attr, receipt);
    const event = {type: "click", target, currentTarget: target, button: 0, preventDefault() {}, stopPropagation() {},
                   stopImmediatePropagation() {}};
    for (const [type, fn] of [...allListeners]) if (type === "click") call(`click ${attr}`, () => fn.call(target, event));
    for (const store of [...allElements]) if (typeof store.onclick === "function") call(`onclick ${attr}`, () => store.onclick.call(target, event));
    await flush();
  }
  for (const m of htmlWrites.matchAll(/\sonclick\s*=\s*"([^"]*)"/g)) {
    const code = unescapeHtml(m[1]);
    if (!code.includes(receipt) && !code.includes(receipt.slice(-6))) continue;
    const target = fakeElement("button");
    ctx.__event = {type: "click", target, currentTarget: target, preventDefault() {}, stopPropagation() {}};
    call("inline onclick", () => vm.runInContext(`(function (event) { ${code} }).call(__event.target, __event)`, ctx));
    await flush();
  }
}

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };

(async () => {
  const scripts = [...html.matchAll(/<script(\s[^>]*)?>([\s\S]*?)<\/script>/gi)];
  for (const m of scripts) {
    if (/\ssrc\s*=/.test(m[1] || "")) { fail("script", "external script"); continue; }
    call("page script", () => vm.runInContext(m[2], ctx, {filename: "board.html"}));
  }
  for (const [t, fn] of docListeners) if (t === "DOMContentLoaded" || t === "readystatechange") call(`document ${t}`, () => fn({}));
  for (const [t, fn] of winListeners) if (t === "load" || t === "DOMContentLoaded") call(`window ${t}`, () => fn({}));
  await flush();
  // The server sends the current JSON as the first "update" right after connecting (board.py _events), so the first
  // update repeats `data`; later updates are the scenario's changes.
  out.notificationsAfter.push(out.notifications.length);
  const updates = [sc.data, ...(sc.updates || [])];
  for (let i = 0; i < updates.length; i++) {
    step = i;
    for (const s of sources) {
      if (i === 0) { s.readyState = 1; s.fire("open", {type: "open"}); }
      s.fire("update", {type: "update", data: JSON.stringify(updates[i])});
    }
    await flush();
    out.notificationsAfter.push(out.notifications.length);
  }
  if (sc.click) {
    step = updates.length;
    await clickReceipt(String(sc.click));
    await flush();
  }
  out.storage = localStorage._dump();
  // The page's `document` is documentProxy, whose body is docExtra.body. The bare `document` here is the raw fake element,
  // and its `body` would be a new fake element on every read, so read the page's body through docExtra.
  const body = docExtra.body;
  out.body = {view: body.dataset.view ?? null, owner: body.dataset.owner ?? null};   // 選んだ表示と絞り込み（CSS が出し分ける）
  process.stdout.write(JSON.stringify(out));
  process.exit(0);
})();
