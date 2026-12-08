#!/usr/bin/env python3
"""文書とコメントが `` ` `` で囲んで名指す大文字の名（機械の定数）が、このリポジトリのコードに実在するかを見る。

手順書・README は「正本は `QUESTION_KINDS`」の形で写しを持たない作りにしてあるが、名指した先が在るかを誰も見ていなかった
——改名すれば、文書だけが消えた名を指したまま残り、読む人はそこへ探しに行って何も見つけられない。

決まり（この検査と対にする。赤の出力にも同じ直し方を出す）: 文書が外の名（外の仕様・外のツールの環境変数・HTTP の値など。
このリポジトリのコードが定めない名）を `` ` `` で囲んで名指すときは、同じファイルのどこかで、名の直後の括弧の中に出典の URL を書く
（例: `AUTH_REQUIRED`（A2A の TaskState の値。https://a2a-protocol.org/latest/specification/ ））。印の付いた名は、そのファイルの中では
どこに書いても数えない。出典はこのリポジトリの外の URL に限る（このリポジトリの URL は、内部の名を外の名と言い張る形になるので印に数えない）。
印は書き手の申告で、機械が見るのは URL がこのリポジトリの物でないことだけ（名が本当に外の名かは見ない。除外の表と同じく、見直しで確かめる）。
下の除外の表 EXTERNAL_NAMES は、書き手が直せない文書（works の設計の記録など）と表に在る今の名のために残す。新しい外の名は文書に印を付ける
（2026-12-06、タスク 1a899f。表に 1 行足すだけの直しが同じ日に 3 回〔run 47620822955・run 47638430237・GET〕main の CI を赤にした後で、
赤は main に入った後に見つかり、表は点検の受け持ちで書き手の部署が直せなかった）。

回すのは 2 か所: 軽い検査（scripts/light-check.sh。--land のゲートと main への push の前のフック）と、main に入った後の CI（tests/run.sh の
DOC_SYMBOLS_OK）。走るのは 1 秒ほど（2026-12-06 の実測で 0.6 秒）。引数はリポジトリのルート（無ければこのファイルの 1 つ上）。終わりの値: 0 は緑、1 は赤。
"""
import pathlib, re, sys
# **Windows の既定の標準出力は cp1252**（日本語 Windows なら cp932）で、日本語を print すると
# UnicodeEncodeError で落ちる。このリポジトリの検証器は同じ 3 行を既に持っている——**読む側だけ直して
# 書く側を直していなかった**（実測 2026-09-13: 今日足したチェック 4 本が windows-latest だけで落ちた。
# しかも落ちたのは合格の行を print するところ）。
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")
root = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
# **除外は明示の表で持つ**——表に無い名前を名指しした瞬間に赤くなるので、足し忘れは
# fail-closed 側に倒れる。接頭辞はホストの環境変数、名前は git の用語。
# WORKS_FACTORY_ は外のリポジトリ raiki61/works-factory（2026-12-06 にアーカイブ）の殻が読んだ環境変数で、工場の版の見張りの設計の記録が名指す（定義はこのリポジトリに無い）
# TASK_STATE_ は A2A の仕様の TaskState の値（https://a2a-protocol.org/latest/specification/ 。works-dispatch の用語集が、タスクの状態を標準と照合するときに名指す）
EXTERNAL_PREFIX = ("CLAUDE_CODE_", "COLDREAD_", "WORKS_FACTORY_", "TASK_STATE_")
EXTERNAL_NAMES = {"PYTHONOPTIMIZE", "PYTHONPATH", "CLAUDE_KEYCHAIN_SERVICE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                  # A2A の仕様の TaskState の値の後ろ半分（https://a2a-protocol.org/latest/specification/ 。works-dispatch のタスク管理の芯の
                  # 設計が、芯に持たない状態として名指す。run 47620822955 で main の CI を赤にした）
                  "AUTH_REQUIRED",
                  # works-dispatch の電話への通知と MCP の設計が名指す、まだ作っていない設定の名（ntfy のサーバーの URL）と環境変数
                  # （stdio の MCP の範囲）。CLAUDE_KEYCHAIN_SERVICE と同じく os.environ や設定のファイルから読み、モジュールの定数ではない
                  "NTFY_BASE", "WORKS_DISPATCH_SCOPE",
                  # Claude Code のゲートウェイの環境変数（attention の文書が名指す）
                  "ANTHROPIC_BASE_URL",
                  # Claude Code の会話のキャッシュの寿命の環境変数（works-dispatch と attention の文書が名指す）
                  "FORCE_PROMPT_CACHING_5M",
                  # 同じ寿命と、キャッシュを切る環境変数（works-dispatch の keepalive が読み、受付の設計が名指す）
                  "ENABLE_PROMPT_CACHING_1H", "DISABLE_PROMPT_CACHING",
                  # Archon がノードと子に渡す環境変数・Archon の設定の環境変数
                  "ARTIFACTS_DIR", "TITLE_GENERATION_MODEL",
                  # 包みが Bash の役の子に向け直す・向け直さない外のツールの環境変数
                  "UV_CACHE_DIR", "TMPDIR",
                  # Python の tempfile が TMPDIR の次に一時フォルダの候補に見る環境変数（gates の coldread-gate.py が同じ順に読む）
                  "TEMP", "TMP",
                  # 外のツール（mise・gh・herdr のインストーラ）の設定の環境変数
                  "MISE_TRUSTED_CONFIG_PATHS", "GH_REPO", "GH_CONFIG_DIR", "GH_TOKEN", "HERDR_INSTALL_DIR",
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
                  # attention の /reflect が読む環境変数（読む設定のフォルダを足す・日記の置き場。同じく os.environ から読む）
                  "ATTENTION_REFLECT_CONFIG_DIRS", "ATTENTION_REFLECT_DIARY_DIR",
                  # 共通の認証の部品（libs/claude-auth/claude_auth.py）が読む、利用者の鍵の窓口の環境変数（CLAUDE_KEYCHAIN_SERVICE と同じく
                  # このリポジトリが定める名で、モジュールの定数は HELPER_ENV。os.environ の写しから読む）
                  "CLAUDE_TOKEN_HELPER",
                  # works のファイル名（写しの印・pack の版・盤面の止め札）
                  "COPIED_FROM", "VERSION", "STOP",
                  # A2A の TaskState の、受ける側が始める前に断った状態（works-dispatch のボードの説明が、中止の状態を標準と照合するときに名指す）
                  "REJECTED",
                  # HTTP のメソッド（https://www.rfc-editor.org/rfc/rfc9110#name-get 。works-dispatch のタスクの API の設計が名指す）。
                  # 印の決まりを入れる前に main に入り、CI を赤にした最後の名（9dc1aa16）。新しい外の名は表に足さず、文書に印を付ける
                  "GET"}
# 2026-12-06 に消した graphloops のプラグインが定めていた名（消す前の最後の形 https://github.com/raiki61/claude-plugins/tree/9c730dea/graphloops ）。
# docs/loop-contract.md などは graphloops の記述を記録として書き換えずに残し（その文書の頭書き）、works の設計の記録（works/docs/specs/）は
# どの部署も直さないので、定義の無くなった名を名指したまま残る。文書を外すと同じ文書の今の名の照合まで外れるので、名で外す。
# 下の未使用の検査で、どの文書も名指さなくなった名と、また定義された名は赤にする（run 47600938709 で main の CI を赤にした）
GONE_NAMES = {"HIST", "LOOKUP_HEADS", "REJUDGE_PASSES", "GRAPHLOOPS_AUTH_NOTE", "VOCAB_REACHED", "EXPECTED_SIM_REACHED"}
# 版の番号を消したとき（docs/adr/0078-plugin-version-is-commit-sha.md）に消した名。ADR は何を消したかの記録として名指し、
# works/CLAUDE.md（どの部署も直さない）と works-dispatch の受付の設計の記録も名指したまま残る（run 47609325835 で main の CI を赤にした）
GONE_NAMES |= {"VERSION_BUMP_OK", "BUMPS"}
# HEAD と CLAUDE_CONFIG_DIR は表から外した——works の python・shell が同じ名前を定数に持つので定義の在る
# 名前として通る（下の未使用の検査が表に残すことを拒む）。CLAUDE_KEYCHAIN_SERVICE は
# このリポジトリが定める環境変数で、モジュールの定数ではない（os.environ から読む）——COLDREAD_* が
# 接頭辞で外れているのと同じ理由で、接頭辞を持たないぶん名前で外す
# **名指しする側は文書だけではない。** 削除した定数を「正本」と呼ぶコメントが `tests/run.sh` に、
# 削除したチェックを「今も効いている」と述べたコメントが `scripts/*.py` に残ったことがある。
# **定義を持つ側も `scripts/*.py` だけではない**——検査スイートの定数も shell の定数も名指しされる。
# **定義の置き場を「どのプラグインか」で絞らない。** graphloops だけを足していたので、
# attention の `REPO_TAIL` を文書が名指しした周に「在るべき場所に無い」と出た（実測 2026-09-16）——
# 名指しは正しく、定義も在り、チェックの見る面だけが狭かった。プラグインの python は全部見る。
# **名前を並べない**（下の「手書きの列挙を持たない」と同じ理由）——プラグインの在り処は
# `*/.claude-plugin` が持っているので、そこから導く。1 つ足した周に黙って外れない。
# ルートの tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、部品も同じ 1 本の台本として読む
# ——tests/run.sh だけを読むと頭の部分しか見えず、部品の定数・コメント・合格の印が黙って外れる
RUN_SH = [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))]
CODE = sorted((root / "scripts").glob("*.py")) + sorted((root / "scripts").glob("*.sh")) + RUN_SH + [q for d in sorted(m.parent for m in root.glob("*/.claude-plugin"))
                              for q in sorted(d.rglob("*.py")) + sorted(d.rglob("*.sh"))]
# **手書きの列挙を持たない。** 以前ここに 6 ファイルを並べていたとき、名指しの置き場が
# 増えた周にチェックが黙って外れた（実測: 列挙の外の 2 ファイルに実在しない名前を書いても全件緑）。
# 対象は「文書とコメントが在る場所」全部から導く。除外は名前の表でなく**接頭辞**で持つので、
# 別プラグインの環境変数（`COLDREAD_*` 7 個）が 1 項で収まる。
NAMED_IN = tuple(
    p for p in sorted(root.rglob("*.md")) if ".git" not in p.parts
    # 写した第三者の文（superpowers の写し）は直さない写しなのでチェックの外。写しの一致は works/tests/test_sp_skills.py の VendoredCopyCase が縛る
    and ".shared/borrow/superpowers/" not in p.as_posix()
    # works の計画と変更の記録は書いた日の名指しを残す歴史の文書なのでチェックの外（後で名を替えても書き直さない。2026-10-09 の掃除:
    # この 2 つだけを直す commit が名を足すだけで、本物の食い違いを 1 件も捕まえなかった）
    and not p.relative_to(root).as_posix().startswith(("works/docs/plans/", "works-dispatch/docs/plans/"))
    # 試しの記録（docs/trials/ の日付で始まる物）も、試した日の環境と名指しを残す歴史の文書なのでチェックの外。2026-10-16 の 3 回目の記録が
    # Windows の VM の台本（docs/trials/windows-vm/vm.sh）の環境変数 CLAUDE_ACCOUNT を名指しして、main の CI を赤にした。
    # 今の手順を書く docs/trials/windows-vm.md はチェックの中に残す
    and not p.relative_to(root).as_posix().startswith("docs/trials/2")
    and p.relative_to(root).as_posix() != "works/CHANGELOG.md"
) + tuple(sorted((root / "scripts").glob("*.py"))) + tuple(RUN_SH)
# **アンダースコアを要求するな。** 要求していたとき、`MATERIALS` / `REVIEWS` / `LABELS` /
# `STATUS` を同じ体裁で名指ししている箇所が 1 つも検査されなかった。
TOKEN = r"`([A-Z][A-Z0-9_]{2,})`"
# 外の名の印（頭の docstring の決まり）: 名の直後の括弧（全角か半角）の中で、ほかの `` ` ``・閉じ括弧・改行を挟まずに 80 字以内に
# 出典の URL が始まる形。括弧の外の URL や、同じ行の別の名の後ろの URL は数えない（印の無い名まで黙らせないため）
MARK = r"`([A-Z][A-Z0-9_]{2,})`\s*[（(][^`）)\n]{0,80}?(https?://[^\s）)]+)"
HOME = "raiki61/claude-plugins"  # github.com・raw.githubusercontent.com・api.github.com/repos のどれの URL も含む

def marked(text):
    """文書が出典の URL で外の名と印を付けた名。このリポジトリの URL は印に数えない（内部の名を外の名と言い張れないように）"""
    return {n for n, url in re.findall(MARK, text) if HOME not in url.lower()}
# 自己検査の文は字で組む（`` ` `` で囲んだ名をこのファイルに書くと、このファイル自身が名指しとして数えられる）
_q = "`"
assert marked(f"{_q}AB_CD{_q}（外の仕様の値。https://example.com/spec ）と {_q}EF_GH{_q} (https://example.org)") == {"AB_CD", "EF_GH"}, \
    "自己検査: 外の名の印を拾えていない"
assert not marked(f"{_q}AB_CD{_q}（https://github.com/raiki61/claude-plugins/blob/main/a.py）"), "自己検査: このリポジトリの URL を印に数えている"
assert not marked(f"{_q}AB_CD{_q}（https://raw.githubusercontent.com/raiki61/claude-plugins/main/a.py）"), "自己検査: このリポジトリの raw の URL を印に数えている"
# 赤の出力が書き手に見せる例も、印として拾える形かを見る（例の文はソースに `` ` `` で囲んだ名を書かないよう字で組む。囲むと、このファイルが
# 例の名を名指したと数え、除外の表の行を使用済みに保つ）
EXAMPLE = f"{_q}GET{_q}（HTTP のメソッド。https://www.rfc-editor.org/rfc/rfc9110 ）"
assert marked(EXAMPLE) == {"GET"}, "自己検査: 赤の出力の例が印の形になっていない"
assert not marked(f"{_q}AB_CD{_q}（説明）の後の https://example.com"), "自己検査: 括弧の外の URL を印に数えている"
assert marked(f"{_q}AB_CD{_q} と {_q}EF_GH{_q}（https://example.com）") == {"EF_GH"}, "自己検査: 別の名の後ろの URL を印に数えている"
# **ファイル名つきの名指しは、そのファイルに在ることを要求する。** 定義を全ファイル横断の
# 平坦な集合で持っていたとき、`review-record.py` の `MATERIALS` を改名しても
# `firstread-record.py` の同名定数で満たされて全件緑だった（実測。同名の定義は 10 個ある）。
# `targets()` が今周採った「域を持ち回って組で照合する」と同じ形にする。
# **行単位でなく隣接で取る**——同じ行に別のファイル名が在るだけで組にすると誤検出になる
# （実測: `comment-ratio.sh` に触れた行の、別の台本の定数が「そのファイルに無い」と出た）。
PAIR = r"`([A-Za-z0-9_.-]+\.(?:py|sh))`\s*(?:の)?\s*`([A-Z][A-Z0-9_]{2,})`"

def defined(text):
    """行頭の代入が定める大文字の名。**組の代入（`A, B = 1, 2`）も定義に数える**——1 つずつの代入だけを見ていたとき、
    chain.py の `KIND_CLOSED, KIND_HALTED, … = …` を名指した concepts.md が「在るべき場所に無い」と出た（定義は在った）"""
    return {n.strip() for m in re.findall(r"^([A-Z][A-Z0-9_]*(?:\s*,\s*[A-Z][A-Z0-9_]*)*)\s*=(?!=)", text, re.M)
            for n in m.split(",")}
assert defined("A_B, C_D = 1, 2\nE_F = 3\nG_H == 4\n") == {"A_B", "C_D", "E_F"}, "自己検査: 定義の拾い方が組の代入を外す"

by_file = {}
for p in CODE:
    # 同じ名前のファイル（tests/run.sh と、ほかのプラグインの tests/run.sh など）は和で持つ——上書きすると先に読んだ方の定数が消える。
    # tests/run/ の部品は tests/run.sh の一部なので run.sh の名前で持つ（文書の「`run.sh` の `X`」が部品の定数を指せるように）
    by_file.setdefault("run.sh" if p in RUN_SH else p.name, set()).update(defined(p.read_text(encoding="utf-8")))
names = set().union(*by_file.values())
# この台本の検査の合格の印（`expect_output 0 "DOC_SYMBOLS_OK" …` の期待文字列）も、文書が検査を指す名として名指す。
# 代入の行は無いので、印として台本に在れば実在と見る（除外の表に足さない——印を改名すれば文書の側が赤くなる）。
# 拾うのは `_OK` で終わる印だけ——期待文字列には環境変数の名（`COLDREAD_MAX_LEN`）も並ぶので、全部を拾うと接頭辞の除外と重なる
markers = set().union(*(re.findall(r'^expect_output \d+ "([A-Z][A-Z0-9_]*_OK)"', q.read_text(encoding="utf-8"), re.M) for q in RUN_SH))
assert "DOC_SYMBOLS_OK" in markers, "自己検査: 台本の合格の印の拾い方が、この検査自身の印を外す"
# ルートの tests/ の python の台本が `print("PLUGIN_VALIDATE_OK", …)` の形で出す合格の印も同じ扱いにする。CI の validate の job が
# tests/plugin-validate.py を直に回し、tests/run.sh の expect_output を通らないので、上の拾い方では外れて main の CI が赤になった
# （run 46262828115。docs/standards/plugin-manifest.md が名指す）。拾うのは同じく `_OK` で終わる印だけ
printed = set().union(*(re.findall(r'^\s*print\(\s*"([A-Z][A-Z0-9_]*_OK)"', q.read_text(encoding="utf-8"), re.M)
                        for q in sorted((root / "tests").glob("*.py"))))
assert "PLUGIN_VALIDATE_OK" in printed, "自己検査: ルートの tests/ の台本が出す合格の印の拾い方が、plugin-validate.py の印を外す"
names |= markers | printed
# works の WORKS_ で始まる名は環境変数で、殻と python が `${WORKS_X:-}`・`os.environ.get("WORKS_X")` の形で読むので、代入の行が
# 無いことが多い。works のコード（.py・.sh・.yaml）のどこかに字で在れば実在と見る（除外の表に 1 つずつ足さない）
WORKS_CODE = [q for q in sorted((root / "works").rglob("*")) if q.suffix in (".py", ".sh", ".yaml") and q.is_file()]
works_env = set().union(*(re.findall(r"\bWORKS_[A-Z0-9_]+", q.read_text(encoding="utf-8", errors="replace")) for q in WORKS_CODE))
assert len(works_env) >= 20, f"works のコードから WORKS_ の名を {len(works_env)} 個しか拾えていない（走査が壊れている）"
# graphloops の engine の GL_・GRAPHLOOPS_ で始まる名も環境変数で、`os.environ.get("GRAPHLOOPS_ENGINE_CHILD")` の形で字として持ち、名の代入の行は
# 無い。2026-12-06 に graphloops のプラグインを消し、engine は works の写し（works/.shared/core/graphloops）にだけ在るので、WORKS_ と同じ
# works のコードのどこかに字で在れば実在と見る
works_env |= set().union(*(re.findall(r"\b(?:GL|GRAPHLOOPS)_[A-Z0-9_]+", q.read_text(encoding="utf-8", errors="replace")) for q in WORKS_CODE))
assert {"GRAPHLOOPS_ENGINE_CHILD", "GRAPHLOOPS_RERUN_CHECKS"} <= works_env, "works のコードから GRAPHLOOPS_ の名を拾えていない（走査が壊れている）"
# rent-or-buy の RENT_OR_BUY_ で始まる名も環境変数で、`env.get("RENT_OR_BUY_PRICES")` の形で読み、名の代入の行は無い。
# 同じく rent-or-buy のコード（.py と拡張子の無い bin/rent-or-buy）のどこかに字で在れば実在と見る
RB_CODE = [q for q in sorted((root / "rent-or-buy").rglob("*")) if q.is_file() and (q.suffix == ".py" or q.parent.name == "bin")]
works_env |= set().union(*(re.findall(r"\bRENT_OR_BUY_[A-Z0-9_]+", q.read_text(encoding="utf-8", errors="replace")) for q in RB_CODE))
assert {"RENT_OR_BUY_PRICES", "RENT_OR_BUY_RECORD"} <= works_env, "rent-or-buy のコードから環境変数の名を拾えていない（走査が壊れている）"
# multi-account（プラグインでない部品。上の CODE の */.claude-plugin から導く面に入らない）の MULTI_ACCOUNT_ で始まる名も環境変数で、
# 定数の値として字で持つ（SETTINGS_ENV = "MULTI_ACCOUNT_CONFIG"）。部品の .py のどこかに字で在れば実在と見る
MA_CODE = sorted((root / "libs" / "multi-account").glob("*.py"))
works_env |= set().union(*(re.findall(r"\bMULTI_ACCOUNT_[A-Z0-9_]+", q.read_text(encoding="utf-8")) for q in MA_CODE))
assert {"MULTI_ACCOUNT_CONFIG", "MULTI_ACCOUNT_GH_OWNERS"} <= works_env, "multi-account のコードから環境変数の名を拾えていない（走査が壊れている）"

def wrong_pairs(pairs, label):
    """名指しされたファイルにその定数が無い組を返す。**自己検査のために関数にしてある**
    ——リポジトリには現に 1 件も無いので、外からは論理が効いているか測れない。"""
    return [f"{label}: {tok}（{fn} に無い）" for fn, tok in pairs
            if fn in by_file and tok not in by_file[fn]]

# 自己検査: 実在する「他所にだけ在る」組（`REQUIRED` は doctor / research にだけ在る）を
# 同じ関数に通し、必ず 1 件返ることを見る。平坦な集合なら通ってしまう組である。
# **測れない残りを明記する**——上の呼び出しを消す退行は、リポジトリに実際に落ちる組が
# 無い限りどんな腕でも捕まらない。捕まえられるのは抽出（下の件数の下限）と論理（ここ）。
PROBE = ("review-record.py", "REQUIRED")
assert PROBE[1] in names, "自己検査の前提が崩れた（この名前がどこにも定義されていない）"
assert wrong_pairs([PROBE], "self"), "自己検査: 組の照合が効いていない"

missing, used, paired = [], set(), 0
for f in NAMED_IN:
    body = f.read_text(encoding="utf-8")
    pairs = re.findall(PAIR, body)
    paired += len(pairs)
    missing += wrong_pairs(pairs, f.name)
    external = marked(body)
    for tok in sorted(set(re.findall(TOKEN, body))):
        # 印で外した名は、下の除外の表の使われ方に数えない（表の名を文書の印に移せば、表の行が未使用で赤になり、表が縮む）
        if tok in external:
            continue
        used.add(tok)
        if tok.startswith(EXTERNAL_PREFIX) or tok in EXTERNAL_NAMES or tok in GONE_NAMES or tok in names or tok in works_env:
            continue
        missing.append(f"{f.relative_to(root).as_posix()}: {tok}")
if missing:
    print("doc-symbols: 文書かコメントが `` ` `` で囲んで名指した大文字の名が、このリポジトリのコードのどこにも定義されていない:", file=sys.stderr)
    for m in missing:
        print(f"  {m}", file=sys.stderr)
    print("直し方（scripts/doc-symbols.py の頭の決まり）: 内部の定数なら、改名・削除に合わせて名指しを直す。外の名（外の仕様・外のツールの"
          f"環境変数など）なら、同じファイルで名の直後に括弧を置き、その中に出典の URL を書く（例: {EXAMPLE}）。除外の表 EXTERNAL_NAMES には足さない", file=sys.stderr)
    sys.exit(1)
# 組の下限。正規表現が壊れて 0 件になると、上の組の検査が黙って空振りする。
assert paired >= 4, f"ファイル名つきの名指しを {paired} 件しか拾えていない（4 件以上を期待）"
# 走査対象の下限。rglob が 0 件を返しても missing は空で通る（自分の空振りで合格になる形）。
assert len(NAMED_IN) >= 29, f"走査対象が {len(NAMED_IN)} 件しかない（29 件以上を期待）"

# **除外表の未使用項目を赤にする。** これは未使用項の剪定であって、**誤った抑制は検知しない**
# ——表に「今も名指しされていて、かつ定義が無い名前」を 1 つ足せば、真の破れをそのまま
# 恒久的に隠せる（実測）。隠す使い方を止める仕掛けではない、と読める形で書いておく。
stale = sorted(n for n in EXTERNAL_NAMES if n not in used or n in names)
stale += sorted(f"{n}（消した名）" for n in GONE_NAMES if n not in used or n in names or n in works_env)
# 接頭辞は面で黙らせるので、**定義が在る名前を覆っていないか**も見る。`"MATERIAL"` を足せば
# `MATERIALS` の破れをそのまま隠せた（実測。名前の表と同じ穴が接頭辞側に残っていた）。
stale += [p for p in EXTERNAL_PREFIX if not any(t.startswith(p) for t in used)]
stale += [f"{p}（定義の在る名前を覆っている）" for p in EXTERNAL_PREFIX
          if any(t.startswith(p) and t in names for t in used)]
assert not stale, "除外表に使われていない項目が在る: " + ", ".join(stale)
print("DOC_SYMBOLS_OK")
