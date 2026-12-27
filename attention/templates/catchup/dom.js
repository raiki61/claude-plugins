// 要素を組む部品。/catchup の決まりを知らず、ページの材料も読まない（ライブラリの元）。
const svgNS = "http://www.w3.org/2000/svg";

function setAttr(e, k, v) {
  if (v == null || v === false) return;
  if (k === "class" && e.namespaceURI !== svgNS) e.className = v;
  else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
  else e.setAttribute(k, v === true ? "" : v);
}
// 要素を 1 つ作る。tag の頭が svg: なら SVG の要素。属性の on… は押したときなどの処理、null と false は付けない。
// 子は要素か字か、その並び（入れ子でもよい）。null と false は飛ばす
function el(tag, attrs = {}, ...kids) {
  const e = tag.startsWith("svg:") ? document.createElementNS(svgNS, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) setAttr(e, k, v);
  for (const kid of kids.flat(Infinity).filter(x => x != null && x !== false)) e.append(kid.nodeType ? kid : String(kid));
  return e;
}
// 空でない名前だけを並べた class
const classes = (...names) => names.filter(Boolean).join(" ");
// 押せる所の属性。hit でなければ何も付けない。Enter と空白のキーでも押せる
function pressable(hit, title, onpress) {
  if (!hit) return {};
  return { role: "button", tabindex: "0", title, onclick: onpress,
    onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onpress(e); } } };
}
// 字を re の当たりで切り、当たりは token(当たり)、間の字は plain(字)（並びを返す）に替えた並びを返す
function splitBy(text, re, token, plain) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) out.push(...plain(text.slice(last, m.index)));
    out.push(token(m));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(...plain(text.slice(last)));
  return out;
}
// 実物の要素を見えない所に置いて測る（字の幅を推し量らない）。cls は置く所の class（見えなくする CSS を持つ物）。
// run に測る関数を渡し、run の戻り値を返す
// （run が例外を投げても、測る所はページに残さない）
function measuring(cls, run) {
  const host = el("div", { class: cls });
  document.body.append(host);
  try {
    return run(e => {
      host.append(e);
      const size = { w: Math.ceil(e.offsetWidth) + 1, h: Math.ceil(e.offsetHeight) };
      e.remove();
      return size;
    });
  } finally {
    host.remove();
  }
}
