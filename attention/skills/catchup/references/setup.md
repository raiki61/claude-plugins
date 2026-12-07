# /catchup の準備（`/catchup setup` と打たれたときに読む）

/catchup（1 件の PR などについて、前回から何が起きたかを 1 枚の HTML のページに描くコマンド）のページ（`~/.cache/attention/` の下の HTML）は、VS Code の Remote-SSH の窓で、拡張 Simple HTML Viewer が描く。描いた後にページを開くのは、このプラグインの小さな拡張（フォーカスを取らずに開く拡張。元は `${CLAUDE_PLUGIN_ROOT}/vscode-opener/`）で、打っていた端末からフォーカスを取らない。この文書はその準備の中身。

1. `bash "${CLAUDE_PLUGIN_ROOT}/scripts/run-python.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/catchup.py" --setup` を走らせる（`${CLAUDE_PLUGIN_ROOT}` はこのプラグインの置き場）。何も変えずに確かめるだけなら `--setup --check`。
2. 出力をそのまま返す。窓が繋がっていない（VS Code を閉じている）と拡張は入れられないので、そのときは繋いでからもう一度と返す。窓の読み直し（Developer: Reload Window）を求める行が有れば、それも返す。

機械がすること:

1. 生きている VS Code の窓を探す（`code --status` が通る socket）。このマシンに `~/.vscode-server` がなければ（Remote-SSH で繋いだことのないマシン）、何も書かずに訳を返して終わる。
2. 拡張 Simple HTML Viewer が `~/.vscode-server/extensions` になければ、`code --install-extension austin-spagnolo.simple-html-viewer` で入れる。
3. フォーカスを取らずに開く拡張（`raiki61.attention-page-opener`）が、元と同じ中身で入っていなければ、元を vsix に詰めて `~/.cache/attention/opener/attention-page-opener.vsix` に置き、`code --install-extension <vsix> --force` で入れる（marketplace には出さない）。プラグインが更新されて元が変わったときも、同じく入れ直す。
4. `~/.vscode-server/data/Machine/settings.json` に 2 つを足す: `workbench.editorAssociations` の `"**/.cache/attention/**/*.html": "simpleHtmlViewer.preview"` と、`"simpleHtmlViewer.autoRefresh": "onFileChange"`。ほかのキーは消さず、書く前に同じ階層へ控え（`settings.json.bak-<日時>`）を置く。注記（`//`）の有るファイルは、注記を残したまま足りないキーだけを文字で差し込む（同じキーに別の値が有れば書かずに、足す行を示す）。
5. 見本のページを描き、フォーカスを取らずに開く拡張で開く。入れたばかりの拡張が 10 秒のうちに動き出さなければ、窓の読み直しを求める行を出す（読み直してから `/catchup setup` をもう一度打てば見本が開く）。
6. したことと、まだ足りないものを並べる。

紐付けがないと、VS Code は /catchup のページを開いてもソースのまま出す。/catchup はページの path の後の、開いたかを言う行に、このマシンの設定に紐付けがないことを添える。フォーカスを取らずに開く拡張が無いか動いていないときは、開かずに path を出し、クリックして開くよう添える（`ATTENTION_CATCHUP_OPEN=0` なら、拡張が有っても開かない）。
