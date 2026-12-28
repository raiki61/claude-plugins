// ---- 持ち主の質問に答える（docs/board.md の「持ち主の問いにボードから答える」） ----
// ログに書くのはここだけで、/api/v1/ の質問を閉じる道（答えを届けて閉じるか、閉じるだけ）を、meta に埋まった鍵を Authorization の Bearer で
// 付けて呼ぶ。cookie を使わないので、ほかのサイトのページから要求を偽れない（CSRF）。鍵が空なら答える口を出さない
const KEY = String((document.querySelector('meta[name="works-dispatch-key"]') || {getAttribute: () => ""}).getAttribute("content") || "");
/** @param {AskEntry} a @param {OpenQuestion} q */
const answerButton = (a, q) => (KEY && q && q.id
  ? `<button class="answer" data-answer="${esc(q.id)}" data-ask="${esc(a.id)}" title="この質問に答えを書いて送る">答える</button>` : "");
/** @type {Answering | null} */
let answering = null;   // 開いている小窓: {ask: タスク番号, qid: 質問の番号, sending: 送っている間}
function drawPanelQs() {   // パネルの頭に、そのタスクのまだ閉じていない質問と「答える」を出す
  const ask = askOf(panelId);
  const qs = (ask && ask.questions) || [];
  $("panel-qs").innerHTML = qs.length
    ? `<div class="pq-head">あなたへの質問 ${qs.length} 件</div>` + qs.map(q => `<div class="pq">${sevChip(q)}`
      + `<span class="pq-text">${esc(questionText(q))}</span>${answerButton(/** @type {AskEntry} */ (ask), q)}</div>`).join("")
    : "";
}
/** @param {string} askId @param {string} qid */
function openAnswer(askId, qid) {
  const ask = askOf(askId);
  const q = ask && (ask.questions || []).find(x => x.id === qid);
  if (!q) { toast("この質問はもう閉じています"); return; }
  answering = {ask: askId, qid};
  $("answer-task").textContent = `${questionWord(q)}・${taskLine(ask)}`;
  $("answer-q").textContent = questionText(q);
  $("answer-help").textContent = `「送る」は、答えを${q.reply ? ` ${q.reply}（この質問の結果報告を受けた会話）` : "質問の結果報告を受けた会話"}に届け、`
    + "質問を閉じます（--settle --answer と同じ。閉じた理由に答えを書きます）。Ctrl+Enter でも送れます。";
  $("answer-text").value = "";
  answerSay("");
  $("answer").showModal();
  $("answer-text").focus();
}
/** @param {string} text @param {boolean} [bad] */
function answerSay(text, bad) {
  $("answer-status").textContent = text;
  $("answer-status").className = bad ? "bad" : "";
}
/** @param {string} path @param {{answer: string} | {why: string}} body */
async function post(path, body) {   // 書き込みの道を呼ぶ。2xx でなければ、答えの said と状態の番号（status）を添えて投げる
  const r = await fetch(path, {method: "POST", headers: {"Authorization": `Bearer ${KEY}`, "Content-Type": "application/json"},
                               body: JSON.stringify(body)});
  /** @type {ApiAnswer | null} */
  let j = null;
  try { j = await r.json(); } catch (e) { j = null; }
  if (r.ok) return j;
  const e = /** @type {SendError} */ (new Error(r.status === 401 ? "鍵が合いません。--board を起動し直した後なら、ページを読み直してください"
                                       : `${r.status} ${(j && (j.said || j.reason)) || r.statusText}`));
  e.status = r.status;
  throw e;
}
/** @param {Answering} s @param {boolean} on */
function answerBusy(s, on) {   // 送っている間は、小窓のボタンを押せなくする
  s.sending = on;
  /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll(".answer-acts button")).forEach(b => { b.disabled = on; });
}
/** @param {boolean} withAnswer @param {string} text */
const settleBody = (withAnswer, text) => (withAnswer ? {answer: text} : {why: text || "ボードから答えずに閉じた"});
/** @param {ApiAnswer | null} got @param {boolean} withAnswer */
function settledText(got, withAnswer) {   // 質問を閉じた後の知らせ。got はサーバーの答え
  const {already, answer_to: to, answer_status: status} = got || /** @type {ApiAnswer} */ ({});
  if (already) return "質問はもう閉じていました（答えは届けていません）";
  if (!withAnswer) return "質問を閉じました";
  const place = to ? ` ${to} ` : "";
  return status === "posted" ? `答えを${place}宛てにログへ置き、質問を閉じました（宛先の会話の待ち受けが知らせを読んだときに届きます）`
    : `答えを${place}に届け、質問を閉じました`;
}
/** @param {SendError} e */
function unsentText(e) {   // 送れなかった訳と、次の手
  // 断られた（4xx）なら同じ要求を送り直しても同じに断られるので、送り直しを勧めない。届いたか分からない失敗（5xx・つながらない）だけ勧める
  const refused = e.status !== undefined && e.status >= 400 && e.status < 500;
  return `送れませんでした（${e.message}）。` + (refused ? "理由を直すか、答えを会話で伝えてから「答えずに閉じる」を使ってください"
                                             : "もう一度押すと送り直します（前の送信で届いていれば、届け直さずに閉じます）");
}
/** @param {boolean} withAnswer */
async function sendAnswer(withAnswer) {   // 送る: 答えを結果報告を受けた会話へ届けて閉じる。答えずに閉じる: 閉じるだけ
  // 届けると閉じるは 1 つの要求（--settle --answer）。サーバーは問いごとのロックの中で届けて閉じ、答えの番号を問いから決めるので、
  // 送り直しや 2 つのタブからの送信でも、1 つの問いに届く答えは 1 本だけ
  const s = answering;
  const text = $("answer-text").value.trim();
  if (!s || s.sending) return;   // 送っている間の Ctrl+Enter と二度押しは受けない
  if (withAnswer && !text) { answerSay("答えを書いてから送ってください", true); return; }
  answerBusy(s, true);
  answerSay(withAnswer ? "答えを届けて、質問を閉じています…" : "質問を閉じています…");
  try {
    const got = await post(`api/v1/questions/${encodeURIComponent(s.qid)}/settle`,
                           settleBody(withAnswer, text));
    answering = null;
    $("answer").close();
    toast(settledText(got, withAnswer));
  } catch (e) {
    answerSay(unsentText(/** @type {SendError} */ (e)), true);
  } finally {
    answerBusy(s, false);
  }
}
