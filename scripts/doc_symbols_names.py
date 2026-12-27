"""文書の名指しの検査 scripts/doc-symbols.py が、コードに定義が無くても赤にしない名の表。

- EXTERNAL_PREFIX・EXTERNAL_NAMES: このリポジトリのコードが定めない外の名（接頭辞と、名そのもの）。新しい外の名はここに足さず、文書に出典の
  URL で印を付ける（決まりは scripts/doc-symbols.py の頭）。
- GONE_NAMES: 前はコードに在り、記録の文書が名指したまま残る名。
どの文書も名指さなくなった項目と、定義の在る名に重なった項目は、検査が赤にする。
"""

__all__ = ["EXTERNAL_NAMES", "EXTERNAL_PREFIX", "GONE_NAMES"]

# **除外は明示の表で持つ**——表に無い名前を名指しした瞬間に赤くなるので、足し忘れは
# fail-closed 側に倒れる。接頭辞はホストの環境変数、名前は git の用語。
# WORKS_FACTORY_ は外のリポジトリ raiki61/works-factory（2026-12-06 にアーカイブ）の殻が読んだ環境変数で、工場の版の見張りの設計の記録が名指す（定義はこのリポジトリに無い）
# TASK_STATE_ は A2A の仕様の TaskState の値（https://a2a-protocol.org/latest/specification/ 。works-dispatch の用語集が、タスクの状態を標準と照合するときに名指す）
EXTERNAL_PREFIX = ("CLAUDE_CODE_", "COLDREAD_", "WORKS_FACTORY_", "TASK_STATE_")
EXTERNAL_NAMES = {"PYTHONOPTIMIZE",
                  # A2A の仕様の TaskState の値の後ろ半分（https://a2a-protocol.org/latest/specification/ 。works-dispatch のタスク管理の芯の
                  # 設計が、芯に持たない状態として名指す。run 47620822955 で main の CI を赤にした）
                  "AUTH_REQUIRED",
                  # works-dispatch の電話への通知と MCP の設計が名指す、まだ作っていない設定の名（ntfy のサーバーの URL）と環境変数
                  # （stdio の MCP の範囲）。CLAUDE_KEYCHAIN_SERVICE と同じく os.environ や設定のファイルから読み、モジュールの定数ではない
                  "NTFY_BASE", "WORKS_DISPATCH_SCOPE",
                  # Claude Code の会話のキャッシュの寿命の環境変数（works-dispatch と attention の文書が名指す）
                  "FORCE_PROMPT_CACHING_5M",
                  # 同じ寿命と、キャッシュを切る環境変数（works-dispatch の keepalive が読み、受付の設計が名指す）
                  "ENABLE_PROMPT_CACHING_1H", "DISABLE_PROMPT_CACHING",
                  # 一時フォルダの環境変数
                  "TMPDIR",
                  # Python の tempfile が TMPDIR の次に一時フォルダの候補に見る環境変数（gates の coldread-gate.py が同じ順に読む）
                  "TEMP", "TMP",
                  # 外のツール（gh・herdr のインストーラ）の設定の環境変数
                  "GH_TOKEN", "HERDR_INSTALL_DIR",
                  # gh が GH_TOKEN の次に読む鍵の環境変数（multi-account の gh-exec が、子に古い鍵を渡さないよう消す）
                  "GITHUB_TOKEN",
                  # Claude Code がフックに渡す、Bash のコマンドごとに先に走らせるファイルの環境変数（works-dispatch の role_hook.py が読む）
                  "CLAUDE_ENV_FILE",
                  # Claude Code が会話とその子に渡す環境変数（works-dispatch が effort の継ぎと待ち受けの窓の確かめに読む）
                  "CLAUDE_EFFORT", "CLAUDE_JOB_DIR",
                  # Claude Code の自動の compact の線を窓に対する割合で決める環境変数（works-dispatch が役の autoCompactPercent を起動の env に
                  # 替えて渡し、claudex.py は AUTO_COMPACT_PCT_ENV の値に持つ。https://code.claude.com/docs/en/env-vars 。run 47638430237 で main の CI を赤にした）
                  "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
                  # gates の reader_source が書き手の会話番号の補助に読む環境変数。モジュールの定数ではなく os.environ.get から読む
                  "CLAUDE_SESSION_ID",
                  # Claude Code がプラグインのスキルの本文で置き換える、プラグインの入った場所の変数（スキルがコマンドの中のパスに書く。
                  # https://code.claude.com/docs/en/plugins-reference#environment-variables）
                  "CLAUDE_PLUGIN_ROOT",
                  # Claude Code がフックに渡す、プロジェクトのフォルダの環境変数（gates の初見読みのゲートが、入っている版を決めるときに読む。
                  # https://code.claude.com/docs/en/plugins-reference#environment-variables）
                  "CLAUDE_PROJECT_DIR",
                  # Claude Code のモデルの別名の読み替え先と既定のモデルの環境変数（works-dispatch の claudex.py が各アカウントの settings.json の env から読む。
                  # https://code.claude.com/docs/en/model-config）
                  "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                  "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_MODEL",
                  # 小さく速いモデルの読み替え先（gates の coldread-gate.py が、会話がモデルを読み替えたかを見る名の 1 つ）
                  "ANTHROPIC_SMALL_FAST_MODEL",
                  # herdr がペインの中の殻に渡す環境変数（works-dispatch は HERDR_SOCKET_PATH を herdr への問い合わせに読み、HERDR_PANE_ID は
                  # 「継いだ値が別のペインを指すことがあるので使わない」と文書で名指す）・OS の PATH
                  "HERDR_PANE_ID", "HERDR_SOCKET_PATH", "PATH",
                  # プロキシの環境変数（works-dispatch の limits.py の問い合わせが urllib の既定で従う）
                  "HTTPS_PROXY",
                  # 端末が殻に渡す、端末の種類の環境変数（attention の /whose-turn の返答の手引き reply.md が、Claude Code が
                  # リンクに対応する端末かを決める材料として名指す。このリポジトリのコードは読まない）
                  "TERM_PROGRAM",
                  # works-dispatch の設定の置き場を替える環境変数（CLAUDE_KEYCHAIN_SERVICE と同じく、モジュールの定数でなく os.environ から読む）
                  "WORKS_DISPATCH_CONFIG",
                  # 共通の認証の部品（libs/claude-auth/claude_auth.py）が読む、利用者の鍵の窓口の環境変数（CLAUDE_KEYCHAIN_SERVICE と同じく
                  # このリポジトリが定める名で、モジュールの定数は HELPER_ENV。os.environ の写しから読む）
                  "CLAUDE_TOKEN_HELPER",
                  # 前の arsenal-auth のフックが読んだ、arsenal の clone の置き場の環境変数（docs/reform/ledger.md の記録が名指す。2026-12-10 に launch-auth へ替えて読まなくなった）
                  "ARSENAL_ROOT",
                  # 写しの台帳のファイル名（写した元の commit を書く。ADR と語の一覧が名指す）
                  "COPIED_FROM",
                  # Claude Code の設定の置き場の環境変数（https://code.claude.com/docs/en/settings ）と XDG Base Directory の環境変数
                  # （https://specifications.freedesktop.org/basedir-spec/latest/ ）。どれも多くの文書が名指す。前は works のコードが同じ名を
                  # 定数に持っていたので表から外していたが、2026-12-09 に works を消したので戻した
                  "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                  # HTTP のメソッド（https://www.rfc-editor.org/rfc/rfc9110#name-get 。works-dispatch のタスクの API の設計が名指す）。
                  # 印の決まりを入れる前に main に入り、CI を赤にした最後の名（9dc1aa16）。新しい外の名は表に足さず、文書に印を付ける
                  "GET"}
# 2026-12-06 に消した graphloops のプラグインが定めていた名（消す前の最後の形 https://github.com/raiki61/claude-plugins/tree/9c730dea/graphloops ）。
# graphloops の記録の文書は 2026-12-22 に消した。ここに残るのは、ほかの文書（ADR・改善の台帳）が名指したまま残る名。
# 未使用の検査（doc-symbols.py の stale_exceptions）で、どの文書も名指さなくなった名と、また定義された名は赤にする（run 47600938709 で main の CI を赤にした）
GONE_NAMES = {"VOCAB_REACHED", "EXPECTED_SIM_REACHED"}
# 版の番号を消したとき（docs/adr/0078-plugin-version-is-commit-sha.md）に消した名。ADR は何を消したかの記録として名指し、
# works/CLAUDE.md（どの部署も直さない）と works-dispatch の受付の設計の記録も名指したまま残る（run 47609325835 で main の CI を赤にした）
GONE_NAMES |= {"VERSION_BUMP_OK", "BUMPS"}
# 2026-12-09 に消した works（https://github.com/raiki61/claude-plugins/tree/77d4e1fa/works ）のコードにだけ在った名。ADR が、記録として
# 名指したまま残る
GONE_NAMES |= {"GRAPHLOOPS_ENGINE_CHILD"}
# 2026-12-14 に消した attention の /check-world（消す前の形 https://github.com/raiki61/claude-plugins/tree/47c69ebb/attention ）のコードにだけ
# 在った名。attention/docs/code-layout.md の「分けた物」の記録が名指したまま残る
GONE_NAMES |= {"BLIND_JUDGE_PROMPT", "CALLERS", "LINES_DW_KEYS", "LINES_SUM_KEYS", "RULE_UNSAFE", "SUM_KEYS"}
# 2026-12-22 に消した attention の /milestone-map（消す前の形 https://github.com/raiki61/claude-plugins/tree/c2eafca8/attention ）のコードにだけ
# 在った名。attention/docs/code-layout.md の「分けた物」の記録が名指したまま残る
GONE_NAMES |= {"SINCE_DAYS"}
# 2026-12-27 にルートの台本から tests/py/ へ移した検査の合格の印（移す前の形
# https://github.com/raiki61/claude-plugins/blob/e4954bd3/tests/run/80-repo-lint.sh ）。docs/standards/README.md のずれの台帳が名指したまま残る
GONE_NAMES |= {"TABLE_COPIES_OK"}
