"""ページの雛形の字（部品を差し込んだ 1 枚。catchup_html.page_template()）の中の JS を、ブラウザ無しに node で呼ぶ試験の部品。

- calc(雛形, 式): 雛形の `<script id="calc">`（DOM に触らない計算の塊。`const CALC = {...}`）だけを node の vm で読み、
  CALC を使う JS の式の値を JSON で返す。式の中で作った物の同一性（`a === b`）も見られる。
- body(雛形, 関数の名前): ページの関数の字。計算を呼ぶか（配線）だけを見るのに使う。
- render(ページの字, 調べる JS, 窓の幅): ページを DOM の実装 jsdom の中で本当に描き、調べる JS の値を JSON で返す。

node が無ければ NODE は None。calc を使う試験は `@unittest.skipUnless(page_js.NODE, "node が無い")` を付ける。
render は、npm の global に入れた jsdom を使う（CI は .github/workflows/test.yml の段が入れる）。使う試験は、呼ぶ側（tests/run/）が
先に has_jsdom で見て、無ければ見送りにする。jsdom は配置を計算しない
（https://github.com/jsdom/jsdom#unimplemented-parts-of-the-web-platform ）ので、大きさは仮の値（要素の幅は字の数から・高さは 24px・
描く所の幅は窓の幅から 100px と、本文の左に並べた目次の 236px を引いた物）で、置き場所の良し悪しは CALC の試験が見る。
"""
from __future__ import annotations

import dataclasses
import functools
import json
import os
import re
import shutil
import subprocess
import typing
from collections.abc import Mapping

NODE = shutil.which("node")

SCRIPT_RE = re.compile(r"<script(?![^>]*application/json)([^>]*)>(.*?)</script>", re.S)

# 標準入力の JSON（{"scripts", "expr"}）を読み、結果の JSON を 1 行で出す
RUNNER = r"""
const vm = require('vm');
let raw = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', c => { raw += c; });
process.stdin.on('end', () => {
  const job = JSON.parse(raw);
  const got = vm.runInNewContext(job.scripts.join('\n;\n') + '\n;(' + job.expr + '\n)', {});
  process.stdout.write(JSON.stringify(got === undefined ? null : got));
});
"""

# 標準入力の JSON（{"page", "probe", "width"}）を読み、ページを描いた後に probe（async の関数の中身。return で値を返す）を走らせて、
# {"value", "errors"} を 1 行で出す。errors は、ページのスクリプトと、押した後の処理が投げた例外と、ページが
# 受け止めて reportError に渡した例外。jsdom に無い窓の機能は、ここで小さく足す: 要素の大きさ（仮の値）・幅の変わりの知らせ（ResizeObserver。setRoom(px) で描く所の幅を替えて知らせる）・dialog の開け閉め・帯の動き（animate）・飛び先（scrollIntoView。scrolled に id を残す）・CSS.escape・
# structuredClone・reportError
DOM_RUNNER = r"""
const { JSDOM, VirtualConsole } = require('jsdom');
let raw = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', c => { raw += c; });
process.stdin.on('end', async () => {
  const job = JSON.parse(raw), errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => { if (e.type !== 'css parsing') errors.push(String((e.detail && e.detail.stack) || e.stack || e)); });
  const dom = new JSDOM(job.page, { runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc, url: 'https://viewer.invalid/page.html',
    beforeParse(w) {
      w.innerWidth = job.width;
      w.scrolled = [];
      w.structuredClone = structuredClone;
      w.reportError = e => { errors.push(String((e && e.stack) || e)); };
      w.CSS = { escape: s => String(s).replace(/[^\w-]/g, c => '\\' + c) };
      const size = (name, get) => Object.defineProperty(w.HTMLElement.prototype, name, { configurable: true, get });
      size('offsetWidth', function () { return 20 + 8 * this.textContent.length; });
      size('offsetHeight', () => 24);
      let room = job.width - 100;
      const watching = [];
      Object.defineProperty(w.Element.prototype, 'clientWidth', { configurable: true, get: () => room - (w.document.body.matches('.toc-on:not(.toc-shut)') ? 236 : 0) });
      w.ResizeObserver = class { constructor(run) { this.run = run; } observe() { watching.push(this); } };
      w.setRoom = px => { room = px; watching.forEach(o => o.run([])); };
      w.Element.prototype.scrollIntoView = function () { w.scrolled.push(this.id); };
      w.Element.prototype.animate = () => ({ pause() {}, play() {}, cancel() {} });
      w.HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
      w.HTMLDialogElement.prototype.close = function () { this.removeAttribute('open'); };
    } });
  const w = dom.window;
  await new Promise(done => (w.document.readyState === 'complete' ? done() : w.addEventListener('load', done)));
  await new Promise(done => w.requestAnimationFrame(() => w.requestAnimationFrame(done)));
  const value = await w.eval('(async () => {' + job.probe + '\n})()').catch(e => { errors.push('probe: ' + ((e && e.stack) || e)); });
  process.stdout.write(JSON.stringify({ value: value === undefined ? null : value, errors }));
  w.close();
});
"""


@dataclasses.dataclass(frozen=True)
class Drawn:
    """DOM_RUNNER が出す 1 行の JSON。"""

    value: typing.Any   # probe が return した値（形は probe ごと）
    errors: list[str]


def _scripts(template: str) -> list[tuple[str, str]]:
    return [(attrs, body) for attrs, body in SCRIPT_RE.findall(template)]


def _run(job: Mapping[str, object], runner: str = RUNNER, env: Mapping[str, str] | None = None) -> typing.Any:
    if NODE is None:
        raise AssertionError("node が無い")
    got = subprocess.run([NODE, "-e", runner], input=json.dumps(job), capture_output=True, text=True, encoding="utf-8", env=env)
    if got.returncode != 0:
        raise AssertionError(f"node が落ちた: {got.stderr.strip()}")
    return json.loads(got.stdout)


def body(template: str, name: str) -> str:
    """雛形の中の関数 name（`function name(` の行から、同じ字下げの `}` の行まで）の字を返す。

    計算は calc で呼んで確かめ、ページがその計算を本当に呼ぶか（配線）だけをこの字で見る。無ければ AssertionError。
    """
    lines = template.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)(?:async )?function " + re.escape(name) + r"\(", line)
        if m:
            end = next((j for j in range(i + 1, len(lines)) if lines[j] == m.group(1) + "}"), None)
            if end is None:
                raise AssertionError(f"雛形の関数 {name} の閉じが見つからない")
            return "\n".join(lines[i:end + 1])
    raise AssertionError(f"雛形に関数 {name} が無い")


def calc(template: str, expr: str) -> typing.Any:
    """雛形の計算の塊（`<script id="calc">`）を読み、JS の式 expr の値を返す。"""
    blocks = [body for attrs, body in _scripts(template) if 'id="calc"' in attrs]
    if len(blocks) != 1:
        raise AssertionError(f'雛形に <script id="calc"> がちょうど 1 つ無い（{len(blocks)} 個）')
    return _run({"scripts": blocks, "expr": expr})


@functools.cache
def _dom_env() -> dict[str, str] | None:
    """npm の global のモジュールを require で読める環境変数の並び。npm が無ければ None。"""
    npm = shutil.which("npm")
    if not (NODE and npm):
        return None
    got = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, encoding="utf-8")
    return {**os.environ, "NODE_PATH": got.stdout.strip()} if got.returncode == 0 else None


def has_jsdom() -> bool:
    """render が使う jsdom を読めるか。"""
    env = _dom_env()
    return NODE is not None and env is not None and subprocess.run([NODE, "-e", "require('jsdom')"], capture_output=True, env=env).returncode == 0


def render(page: str, probe: str, width: int = 1400, broken: bool = False) -> typing.Any:
    """ページの字 page を幅 width の窓に描き、JS の probe（async の関数の中身）が return した値を返す。

    描く間か probe の間にページのスクリプトが例外を投げたら、受け止めて reportError に渡した物も含めて AssertionError
    （broken が真なら、例外の後に残ったページを見る）。"""
    got = Drawn(**_run({"page": page, "probe": probe, "width": width}, DOM_RUNNER, _dom_env()))
    if got.errors and not broken:
        raise AssertionError("ページのスクリプトが例外を投げた:\n" + "\n".join(got.errors))
    return got.value
