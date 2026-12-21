"""ページの雛形（attention/templates/*.html）の中の JS を、ブラウザ無しに node で呼ぶ試験の部品。

- calc(雛形, 式): 雛形の `<script id="calc">`（DOM に触らない計算の塊。`const CALC = {...}`）だけを node の vm で読み、
  CALC を使う JS の式の値を JSON で返す。式の中で作った物の同一性（`a === b`）も見られる。
- body(雛形, 関数の名前): ページの関数の字。計算を呼ぶか（配線）だけを見るのに使う。

node が無ければ NODE は None。使う試験は `@unittest.skipUnless(page_js.NODE, "node が無い")` を付ける。
"""

import json
import pathlib
import re
import shutil
import subprocess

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


def _scripts(template):
    return [(attrs, body) for attrs, body in SCRIPT_RE.findall(pathlib.Path(template).read_text(encoding="utf-8"))]


def _run(job):
    got = subprocess.run([NODE, "-e", RUNNER], input=json.dumps(job), capture_output=True, text=True, encoding="utf-8")
    if got.returncode != 0:
        raise AssertionError(f"node が落ちた: {got.stderr.strip()}")
    return json.loads(got.stdout)


def body(template, name):
    """雛形の中の関数 name（`function name(` の行から、同じ字下げの `}` の行まで）の字を返す。

    計算は calc で呼んで確かめ、ページがその計算を本当に呼ぶか（配線）だけをこの字で見る。無ければ AssertionError。
    """
    lines = pathlib.Path(template).read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)(?:async )?function " + re.escape(name) + r"\(", line)
        if m:
            end = next((j for j in range(i + 1, len(lines)) if lines[j] == m.group(1) + "}"), None)
            if end is None:
                raise AssertionError(f"{template} の関数 {name} の閉じが見つからない")
            return "\n".join(lines[i:end + 1])
    raise AssertionError(f"{template} に関数 {name} が無い")


def calc(template, expr):
    """雛形の計算の塊（`<script id="calc">`）を読み、JS の式 expr の値を返す。"""
    blocks = [body for attrs, body in _scripts(template) if 'id="calc"' in attrs]
    if len(blocks) != 1:
        raise AssertionError(f'{template} に <script id="calc"> がちょうど 1 つ無い（{len(blocks)} 個）')
    return _run({"scripts": blocks, "expr": expr})
