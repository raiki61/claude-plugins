// scripts/js-types.sh が works-dispatch/dispatch/tests/browsertypes.py の Run から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * 1 回の受け渡し（渡す物と返る物）。JS の側の型を、この 1 つから作る。
 */
export interface Run {
  scenario: Scenario;
  browsed: Browsed;
}
/**
 * ページに見せる物と、する操作。data・updates・texts の中身は、偽のブラウザーは見ずにページへ渡す。
 */
export interface Scenario {
  data: unknown;
  updates: unknown[];
  permission: "granted" | "denied" | "default";
  storage: {
    [k: string]: string;
  };
  texts: {
    [k: string]: unknown;
  };
  click: string | null;
  key: string;
}
/**
 * 偽のブラウザーで見た結果。notificationsAfter は、読み込みと更新ごとの、その時までの通知の数。
 */
export interface Browsed {
  writes: Write[];
  notifications: Notified[];
  notificationsAfter: number[];
  requests: Request[];
  navigations: string[];
  errors: string[];
  storage: {
    [k: string]: string;
  };
  body: BodyMarks;
  eventSources: number;
}
/**
 * ページが書いた字 1 つ。
 */
export interface Write {
  step: number;
  kind: "html" | "text";
  value: string;
}
/**
 * ページが出したブラウザーの通知 1 つ。
 */
export interface Notified {
  title: string;
  body: string;
}
/**
 * ページの要求 1 つ。
 */
export interface Request {
  url: string;
  method: string;
}
/**
 * 終わりの時の body の属性（選んだ表示と絞り込み）。
 */
export interface BodyMarks {
  view: string | null;
  owner: string | null;
}
