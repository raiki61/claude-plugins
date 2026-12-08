'use strict';
// attention の描いたページ（/catchup・/reflect・/milestone-map）を、フォーカスを取らずに VS Code で開く拡張。
//
// 〈なぜ拡張か〉code の CLI には、フォーカスを取らずに開く選択肢が無い（attention/docs/catchup-spec.md の 5.10）。
// 拡張の API の vscode.open・vscode.openWith は TextDocumentShowOptions を受け、preserveFocus が true なら
// エディタはフォーカスを取らない（https://code.visualstudio.com/api/references/commands ）。
//
// 〈受け渡し〉ページを描く側（attention/scripts/lib/vscode_opener.py）と、~/.cache/attention/opener/ の下のファイルで話す。
// - alive/<pid>.json: この拡張が動いている印。BEAT_MS ごとに書き直す。描く側は新しい印が有る窓の数だけ返事を待つ
// - requests/<id>.json: 開いてほしいページ（{id, path, view_type, at}）。描く側が書き、古くなったら描く側が消す
// - acks/<id>.<pid>.json: 開いたかの返事（{ok, error, window}）
// 拡張は Remote-SSH の先のマシン（ページを描くのと同じマシン）で動く（package.json の extensionKind: workspace）。
// 窓ごとに拡張のプロセスが別に在り、それぞれが同じ頼みを開く。

const vscode = require('vscode');
const fs = require('fs');
const os = require('os');
const path = require('path');

const ROOT = path.join(os.homedir(), '.cache', 'attention', 'opener');
const PAGES = path.join(os.homedir(), '.cache', 'attention'); // 開くのはこの下の .html だけ
const POLL_MS = 500;
const BEAT_MS = 10000;
const FRESH_SEC = 10; // これより古い頼みは開かない（窓を開き直したときに、前の頼みをまとめて開かない）

function writeAtomic(file, text) {
  const tmp = `${file}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, text);
  fs.renameSync(tmp, file);
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (e) {
    return null; // 書きかけか消えた。次の回に読む
  }
}

// 同じページのタブがもう在れば、そのグループで前に出す（描き直しは Simple HTML Viewer の autoRefresh が映す）
function findTab(uri) {
  for (const group of vscode.window.tabGroups.all) {
    for (const tab of group.tabs) {
      const input = tab.input;
      if ((input instanceof vscode.TabInputCustom || input instanceof vscode.TabInputText)
          && input.uri.toString() === uri.toString()) {
        return tab;
      }
    }
  }
  return undefined;
}

async function openQuietly(uri, viewType) {
  const tab = findTab(uri);
  const options = {
    preserveFocus: true,
    preview: tab ? tab.isPreview : true,
    viewColumn: tab ? tab.group.viewColumn : vscode.ViewColumn.Beside,
  };
  let editor = viewType;
  if (tab) {
    editor = tab.input instanceof vscode.TabInputCustom ? tab.input.viewType : 'default';
  }
  if (editor) {
    try {
      await vscode.commands.executeCommand('vscode.openWith', uri, editor, options);
      return;
    } catch (e) {
      // その view type の拡張が無い。下の既定の開き方（設定の紐付けに従う）へ
    }
  }
  await vscode.commands.executeCommand('vscode.open', uri, options);
}

// 生きている印（pid・窓の名前・時刻）を書き直す
function writeBeat(alive) {
  try {
    writeAtomic(alive, JSON.stringify({ pid: process.pid, window: vscode.workspace.name || '', beat: Date.now() / 1000 }));
  } catch (e) {
    // 書けなければ描く側は「動いていない」と見て path を出す
  }
}

// 頼み 1 件を開き、返事を書く
async function handleRequest(req, host) {
  let ok = true;
  let error = '';
  try {
    const page = path.resolve(req.path);
    if (!page.startsWith(PAGES + path.sep) || !page.endsWith('.html')) {
      throw new Error(`attention の置き場（${PAGES}）の下の .html でない: ${page}`);
    }
    await openQuietly(vscode.Uri.file(page), req.view_type);
  } catch (e) {
    ok = false;
    error = String((e && e.message) || e);
  }
  try {
    writeAtomic(path.join(ROOT, 'acks', `${req.id}.${host}.json`),
                JSON.stringify({ ok, error, window: vscode.workspace.name || '' }));
  } catch (e) {
    // 返事を書けなければ、描く側は待ちきって「応えなかった」と出す
  }
}

// まだ見ていない新しい頼みを、古い順に返す。seen（見た頼みのファイル名）を書き換える
function takeRequests(seen) {
  let names = [];
  try {
    names = fs.readdirSync(path.join(ROOT, 'requests')).filter((n) => n.endsWith('.json'));
  } catch (e) {
    return [];
  }
  const now = Date.now() / 1000;
  const todo = [];
  for (const name of names) {
    if (seen.has(name)) {
      continue;
    }
    const req = readJson(path.join(ROOT, 'requests', name));
    if (!req || typeof req.path !== 'string' || typeof req.id !== 'string') {
      continue;
    }
    seen.add(name);
    if (typeof req.at === 'number' && now - req.at <= FRESH_SEC) {
      todo.push(req);
    }
  }
  for (const name of [...seen]) {
    if (!names.includes(name)) {
      seen.delete(name); // 描く側が消した頼みは覚えておかない
    }
  }
  todo.sort((a, b) => a.at - b.at);
  return todo;
}

function activate(context) {
  const host = String(process.pid);
  for (const d of ['alive', 'requests', 'acks']) {
    fs.mkdirSync(path.join(ROOT, d), { recursive: true });
  }
  const alive = path.join(ROOT, 'alive', `${host}.json`);
  const seen = new Set();
  let busy = false;

  const beat = () => writeBeat(alive);
  const poll = async () => {
    if (busy) {
      return;
    }
    busy = true;
    try {
      for (const req of takeRequests(seen)) {
        await handleRequest(req, host);
      }
    } finally {
      busy = false;
    }
  };

  beat();
  const timers = [setInterval(beat, BEAT_MS), setInterval(poll, POLL_MS)];
  context.subscriptions.push({
    dispose() {
      timers.forEach(clearInterval);
      try {
        fs.unlinkSync(alive);
      } catch (e) {
        // 消えていればよい
      }
    },
  });
}

function deactivate() {}

module.exports = { activate, deactivate };
