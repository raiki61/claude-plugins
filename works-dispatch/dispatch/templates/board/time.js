// ---- 時刻 ----
/** @param {Sec} sec */
function ago(sec) {
  if (!sec) return "";
  const m = Math.floor((Date.now() / 1000 - sec) / 60);
  if (m < 1) return "たった今";
  if (m < 60) return `${m} 分前`;
  if (m < 60 * 24) return `${Math.floor(m / 60)} 時間前`;
  return `${Math.floor(m / 60 / 24)} 日前`;
}
/** @param {number} sec */
function clock(sec) {
  const d = new Date(sec * 1000);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}
/** @param {string | null} due */
function dueHtml(due) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(due || "");
  if (!m) return due ? `<span class="due">${esc(due)}</span>` : "";
  const day = new Date(+m[1], +m[2] - 1, +m[3]);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const days = Math.round((day.getTime() - today.getTime()) / 86400000);
  const text = `${+m[2]}/${+m[3]}`;
  if (days < 0) return `<span class="due due-over" title="期限 ${esc(due)}">${text}（${-days} 日過ぎ）</span>`;
  if (days <= DUE_DAYS) return `<span class="due due-soon" title="期限 ${esc(due)}">${text}（${days ? `あと ${days} 日` : "今日"}）</span>`;
  return `<span class="due" title="期限 ${esc(due)}">期限 ${text}</span>`;
}
