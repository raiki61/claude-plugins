// 偽のブラウザー（board_page.js）の中で使う型。型の検査（scripts/js-types.sh）だけが読む。
// 試験の Python と受け渡す JSON の形は browser-data.d.ts（browsertypes から作る）。

type Scenario = import("./browser-data").Scenario;
type Browsed = import("./browser-data").Browsed;
type WriteKind = import("./browser-data").Write["kind"];
type FakeResponse = { ok: boolean; status: number; json: () => Promise<unknown>; text: () => Promise<string> };

/** 偽の要素。どのプロパティもメソッドも在るように答える作りなので（board_page.js の頭）、形を決められない。any はこのファイルのここと次の型だけに置く */
type Fake = any;
/** 名前 → 偽の物（メソッド・中の物・値）。引数はページが渡すので、形を決められない */
type Fakes = Record<string, ((...args: any[]) => unknown) | object | string | number | boolean>;
type Listener = [type: string, fn: Function];
/** 偽の要素に書かれた値。名前はページが決める */
interface Store { tagName: string; onclick?: unknown; [name: string | symbol]: unknown }
