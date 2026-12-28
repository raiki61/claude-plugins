// scripts/js-types.sh が works-dispatch/dispatch/mdtypes.py の TextAnswer から作った。手で直さない（作り直すのは bash scripts/js-types.sh --write）。

/**
 * /text の答え。id は要求のタスク番号。
 */
export interface TextAnswer {
  id: string;
  texts: TextFile[];
}
/**
 * /text が返すファイル 1 つ（タスクの本文か結果報告）。html は text を Markdown として描いた物、outline は見出しで分けられなければ None。
 */
export interface TextFile {
  from: string | null;
  kind: "ask" | "deliver";
  id: string | null;
  at: number | null;
  path: string;
  to: string | null;
  text: string;
  html: string;
  outline: Outline | null;
}
/**
 * Markdown 1 枚の分け方。
 */
export interface Outline {
  title: string;
  front: string;
  sections: Section[];
}
/**
 * 見出しで分けたセクション 1 つ。
 */
export interface Section {
  title: string;
  plain: string;
  level: number;
  html: string;
  size: number;
  items: HolderItem[] | null;
}
/**
 * 担当者つきの箇条の 1 項目（中身の HTML と担当者の名前）。
 */
export interface HolderItem {
  html: string;
  holder: string | null;
}
