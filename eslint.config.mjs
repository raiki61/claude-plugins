// コードの汚れの照合（scripts/code-dirt.sh。軽い検査と CI が回す）の ESLint の線。JavaScript の関数の複雑さと文の数を、1 件でも赤にする。
// 規則は ESLint の本体の complexity（https://eslint.org/docs/latest/rules/complexity ）と
// max-statements（https://eslint.org/docs/latest/rules/max-statements ）だけ。線の数はルートの ruff.toml から読む（Python と
// JavaScript の線を 1 か所で決める。行が見つからなければ例外で止まり、照合は赤になる）。
// 超えた関数は、線を上げずに分ける。分けない訳の有る物だけ `// eslint-disable-next-line complexity -- <訳>` で外す。
// 版は scripts/code-dirt.sh の ESLINT。npx で取った ESLint だけで動くよう、ほかの部品を import しない。
import { readFileSync } from "node:fs";

const ruff = readFileSync(new URL("ruff.toml", import.meta.url), "utf8");
const line = (key) => {
  const found = ruff.match(new RegExp(`^${key} = (\\d+)`, "m"));
  if (!found) throw new Error(`eslint.config.mjs: ruff.toml に ${key} = <数> の行が無い`);
  return Number(found[1]);
};

export default [
  // 試験のファイル（ruff.toml・.jscpd.json の同じ形の glob と揃える）
  // 偽のブラウザー（board_page.js）だけは見る。試験の場面でなく、ページを動かす部品で、本体と同じに読まれ直される。行数と重なりは試験として扱う（タスク 0ee5f0）
  { ignores: ["**/tests/**/*", "**/test/**/*", "**/test_*.{js,mjs,cjs}", "!works-dispatch/dispatch/tests/board_page.js"] },
  {
    rules: {
      complexity: ["error", line("max-complexity")],
      "max-statements": ["error", line("max-statements")],
    },
  },
  // ページの部品（attention/templates/catchup/・works-dispatch/dispatch/templates/board/）は 1 つのスクリプトへ差し込まれ、VS Code の拡張と
  // 偽のブラウザーは CommonJS。どれも ES modules でない
  { files: ["**/*.js"], languageOptions: { sourceType: "script" } },
];
