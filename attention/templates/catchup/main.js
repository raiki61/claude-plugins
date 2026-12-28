// ページを上から順に組む。並びの訳は、雛形の頭のコメント（読者の仕事から組んだ 3 段）
const app = /** @type {HTMLElement} */ (document.getElementById("app"));
// セクションを 1 つ組むごとに足す（途中で描けない物が在って止まっても、その上のセクションは残る）
/** @param {...(() => HTMLElement | null)} makers */
function show(...makers) {
  for (const make of makers) {
    const section = make();
    if (section) app.append(section);
  }
}

fitToc();  // 目次の形で本文の幅が決まり、図はその幅で組むので、図を描く前に決める
show(pageHead, turnStrip, aboutSection);
mountFigures();  // 図は、置いた後の実の幅で描く
show(nowSection, threadsSection, ciSection, changesSection);
if (views.length) selectView(views[0]);
show(localSection, unseenFoot);

const items = tocItems([...app.querySelectorAll("section.sec")]);
document.body.append(tocNav(items));
followReading(items);
