"""設計書のセクション 4 の決まり D1〜D6・D8 と、外のツールの口の決まり D9 と、構成図の一覧の決まり D10 を照合するチェック。各関数は照合するルート（`works-dispatch/dispatch` か、試験の一時の木）を受け、誤りの文の一覧を返す。

`tests/` と `vendor/`（attention から写した whose-turn）は照合しない。試験は破った例を字で持ち、写しは正本の決まりに従うため。
字で探すのは D1・D2・D5・D6 だけで、構造の決まり（D3・D4・D9）は Python の構文木で見る。
書く関数は、口を引数で渡されて呼ぶ形（h.run(...)）も名前で数える。字の書き方を変えても逃げられないようにするため。
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
import typing
import warnings

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

SKIP = ("tests", "vendor")

# D1: 旧 works（darkfactory）の部品の置き場。darkfactory は新しい工場に置き換わったら外されるので、頼ると一緒に壊れる
OLD_WORKS = (".shared/", "works/dev", "darkfactory", "blk-")

# D4: subprocess を import してよい所（外への口・段の点検 tiers を呼ぶ tierx・始める前の確かめを持つ入口）
# kit/cmdrun.py は外への口と whose-turn を呼ぶ nodes/prs.py が使う、外のコマンドの既定の起動（出力を字で受ける 1 行）を 1 か所に寄せた下回り（タスク a1e13d）
# landgate.py は入口 dispatch.py の --land の流れ（landing.py）からゲートの段を分けた物で、ローカルの検証のコマンドを回す
# calls.py は入口 dispatch.py の --call と --land の合図の流れを分けた物で、会社の形に書かれたツールのコマンドを回す
# installed.py は入口 dispatch.py が前の版の置き場で打たれたとき、今入っている版の dispatch.py を起動する
# askflow.py は入口 dispatch.py の --ask の流れを分けた物で、会社の形に書かれたタスクの検査（ask_check）のコマンドを回す
# delivers.py は入口 dispatch.py の --deliver の流れを分けた物で、結果報告の検査（deliver_check）のコマンドを回す
# says.py は入口 dispatch.py の --say と --note の流れを分けた物で、足しの検査（note_check）のコマンドを回す
# limit_hook.py は上限で止まった会話から切り離して --move を起動する（会話の子として待たない）
# wake_check.py は待ち受けの入口 wake_hook.py から分けた、ターンの終わりの確かめ（checker）で、wake_spawn.py の回に渡す起動の口（subprocess.Popen）を既定の引数に持つ
# wake_spawn.py は wake_hook.py から分けた物で、終わりと印した（--done）部署の会話から切り離して --retire を起動する（同じく、会話を止めるので
# 子として待たない。--take・--move --if-changed も同じ形）
# limits_entry.py は herdr のタブバーが呼ぶ版に依らない入口で、今入っている版の limits.py を起動する（limits_dir に写して動くので、ほかを import しない）
# queuerun.py は入口 dispatch.py の --queue-run の流れを分けた物で、メインブランチへ入れる列の先頭を取ってから外のツールのコマンドを回す
# wiring.py は入口の口の束（Ports）を組み立てる所で、始める前の確かめが作業場のシェルを起動して読む
# board.py は入口 dispatch.py の --board の流れを分けた物で、裏で起動し（--detach）、止める前に ps で相手のコマンドを確かめる（--restart）
SUBPROCESS_OK = {"kit/cmdrun.py", "herdr.py", "herdr_argv.py", "gitx.py", "claudex.py", "ghx.py", "tierx.py", "dispatch.py", "landgate.py",
                 "calls.py", "installed.py", "askflow.py", "delivers.py", "says.py", "limit_hook.py", "wake_check.py", "limits_entry.py", "wiring.py",
                 "queuerun.py", "rentx.py", "board.py", "wake_spawn.py", "boardanswer.py"}
# boardanswer.py は --board の「答える」の受け口で、dispatch.py の --settle を別の処理として打つ（subprocess.run を既定の引数に持つ）
# D4: 外のコマンドの既定の起動 cmdrun を import してよい所。cmdrun は subprocess を包んだだけなので、ここを見ないと subprocess の一覧の外から
# cmdrun.run で外のコマンドを起動できる。外への口（PORTS）と、whose-turn を呼ぶ nodes/prs.py だけ（タスク a1e13d）
CMDRUN_OK = {"herdr.py", "herdr_call.py", "gitcore.py", "claudex.py", "claudex_proc.py", "ghx.py", "nodes/prs.py"}   # claudex_proc は ps を cmdrun.run で読む
# D4: 外に書く関数（herdr・git・gh の口が持つ）と、それを呼んでよいノード。口を引数で渡されて呼ぶ形（h.run(...)）も数える。
# 口そのもの（herdr.py・gitx.py・ghx.py）は定義する側なので照合しない。subprocess.run は herdr の run ではないので数えない
WRITES = {
    # herdr: 会話を起動する・送る
    "run": {"nodes/launch.py"},
    "rename_pane": {"nodes/launch.py", "nodes/sync.py"},
    "rename_workspace": {"nodes/sync.py"},
    "report_pane_metadata": {"nodes/sync.py"},
    "report_workspace_metadata": {"nodes/sync.py"},
    "move_workspace": {"nodes/sync.py"},   # 部署の作業場を仕事の流れの順に並べる
    # keys は部署と窓口の会話の窓にコマンド（/clear・/compact・/exit・/reload-plugins）を、打った字を控えてから打つ（type_command）。
    # turn は PR の会話に /catchup と --then のコマンドを、land はリベースと赤のタスクを窓に送る
    "prompt": {"nodes/turn.py", "nodes/keys.py", "nodes/land.py"},
    "send_keys": {"nodes/launch.py", "nodes/keys.py"},   # launch は起動の確認の画面を Esc で取り消し、keys は残った文に Enter と Ctrl+U を足す
    # herdr: ブランチの場所（元の clone の git worktree）を作る・開く・消す、作業場を畳む
    "create_worktree": {"nodes/provision.py"},
    "open_worktree": {"nodes/provision.py"},
    "remove_worktree": {"nodes/clean.py", "nodes/agentplaces.py"},
    "close_workspace": {"nodes/clean.py"},
    # git: origin のブランチを取る・fast-forward する・作者の force-push に揃える・ローカルのブランチを消す
    "fetch": {"nodes/provision.py", "nodes/land.py"},
    "fast_forward": {"nodes/provision.py"},
    "fast_forward_to": {"nodes/provision.py"},   # always の部署の作業場を、次のタスクを受ける前にメインブランチの先頭へ進める
    "reset_keep": {"nodes/provision.py"},
    "drop_stray_upstreams": {"nodes/provision.py"},   # 部署の作業場のブランチの upstream が origin/main などを指していれば外す（タスク 83ef4d）
    "delete_branch": {"nodes/clean.py", "nodes/agentplaces.py"},
    # git: 部署の成果をメインブランチに入れる（ゲートのブランチとメインブランチへ push・ゲートのブランチを消す・ローカルのメインブランチを fast-forward・束の一時の場所）
    # tools は機械窓口のツールを origin の既定のブランチの中身で走らせる一時の場所を作って消す
    "push": {"nodes/land.py"},
    # git: メインブランチが先に進んだ部署のブランチを、メインブランチに入れるコマンドがリベースして origin に出す
    "rebase": {"nodes/landrebase.py"},
    "rebase_onto": {"nodes/landrebase.py"},   # 束: 一時の場所へ部署のブランチを重ねる・受け取りで束の後の commit を写しの上へ移す
    "detach": {"nodes/landrebase.py"},   # 束: 重ねられなかった部署を外し、一時の場所を前の先頭へ戻す
    "reset_to": {"nodes/landrebase.py"},   # 束: 受け取りで部署のブランチを写しへ替える
    "rebase_continue": {"nodes/landrebase.py"},
    "rebase_abort": {"nodes/landrebase.py"},
    "revert_range": {"nodes/landrebase.py"},   # 入れた後の検証が落ちた commit を、部署のブランチで打ち消す
    "add_path": {"nodes/landrebase.py"},
    "push_rebased": {"nodes/landrebase.py"},
    "drop_remote": {"nodes/land.py"},
    "advance_branch": {"nodes/land.py"},
    "add_detached": {"nodes/land.py", "nodes/tools.py"},
    "remove_detached": {"nodes/land.py", "nodes/tools.py"},
    "keep_commit": {"nodes/tools.py"},   # 消すツールの場所の、どのブランチにも無い先頭の commit を ref に残す
    # git: 部署の属性（worktree ごとの設定）を書く
    "enable_worktree_config": {"nodes/provision.py"},
    "set_worktree_attr": {"nodes/provision.py"},
    "unset_worktree_attr": {"nodes/provision.py"},
    "drop_copied_attrs": {"nodes/provision.py"},
    "exclude": {"nodes/provision.py"},
    # claude: 裏の会話を消す（claude rm）
    "remove_session": {"nodes/clean.py"},
    # gh: メインブランチへの PR を出す
    "create_pr": {"nodes/land.py"},
    # herdr: サイドバーの印
    "report_activity": {"activity.py"},
}
# gitcore・gitattrs・gitland は gitx（モジュールそのものが git の口）を役目で分けた先で、gitx が名前を出し直す（呼ぶ側は gitx の名前で呼ぶ）
PORTS = {"herdr.py", "gitx.py", "gitcore.py", "gitattrs.py", "gitland.py", "ghx.py", "claudex.py"}

# D6: 持ち主の環境の字
OWNER_ENV = ("raiki61", "claude-code-oauth-", "/Users/")
# 持ち主のアカウントの起動のコマンド（claude-p1 など）。「claude-p」だけで探すと、Claude Code のプラグインの
# 決まったフォルダ名 .claude-plugin まで捕まえるので、後ろに数字が続くものだけを見る
OWNER_COMMAND = re.compile(r"claude-p\d")


Root = str | pathlib.Path   # 照合するフォルダ


def _files(root: Root, pattern: str) -> Iterator[tuple[str, pathlib.Path]]:
    root = pathlib.Path(root)
    for p in sorted(root.rglob(pattern)):
        rel = p.relative_to(root)
        if rel.parts and rel.parts[0] in SKIP or "__pycache__" in rel.parts:
            continue
        yield rel.as_posix(), p


def _text_hits(root: Root, words: Iterable[str], pattern: str = "*.py", fold: bool = False) -> list[str]:
    out = []
    for rel, p in _files(root, pattern):
        text = p.read_text(encoding="utf-8")
        hay = text.lower() if fold else text
        for w in words:
            if (w.lower() if fold else w) in hay:
                out.append(f"{rel}: 「{w}」がある")
    return out


def d1_old_works(root: Root) -> list[str]:
    return [f"D1 {e}" for e in _text_hits(root, OLD_WORKS)]


def d2_no_sh(root: Root) -> list[str]:
    return [f"D2 {rel}: シェルの台本を置かない" for rel, _ in _files(root, "*.sh")]


# D3: ノードが流れを知らないよう、ノードから読んではいけない物。ほかのノードと、流れを持つ側（入口・入口から分けた流れ・フック）
UPWARD = {"dispatch", "orders", "askflow", "delivers", "compacts", "roster", "landing", "landgate", "landplace", "landbatch",
          "landafter", "landverify", "landtidy", "calls", "aftercalls", "treeasks", "move", "movestop", "movelaunch", "handoversteps", "movehold", "moverestart", "reorg", "desks", "autodesk", "retire", "retiresafe", "starts", "installed",
          "queuerun", "convos", "queues", "endings", "askedwork", "leftovers", "shaperole", "says", "posts", "nudges", "catchups", "catchup_depts", "catchup_judge", "catchup_sent", "catchup_busy", "catchup_stepback", "catchup_ask", "catchup_fold", "catchup_open", "catchup_tidy", "rounds", "deptstart", "deptbrief", "deptorder", "shapes", "inits",
          "cleans", "deliver_find", "deliver_close", "deliver_reach", "wake_vacant", "wake_handoff", "wake_check", "wake_warm", "wake_wait", "talkpause", "askboss", "asknew", "askqueue", "queuecmds", "routing", "repocmds", "askcmds", "companycmds", "goalcmds", "movecmds", "placecmds", "startcmds", "viewcmds",
          "roleshape", "roleseat", "roleopen", "roleparked", "rolesize", "treelines"}
# D3 を破っていると分かっていて、まだ直していない読み（ノード, 読む物）。増やさない。直したら消す（消し忘れはチェックが誤りにする）
# - refresh・tree・sync が読むのは、役の名前と並べ方（role）・起動方法のフィールド（start.parse）で、どれも流れではなく
#   共有の読み取り。ノードの外の共有の置き場に出すまで外す（属性の名前は wakenames に出したので、wake の読みは無くなった）
D3_KNOWN = {("nodes/refresh.py", "role"),
            ("nodes/tree.py", "role"), ("nodes/tree.py", "start"), ("nodes/sync.py", "role")}


def _imported(node: ast.AST) -> list[str]:
    """import の 1 文が読むモジュールの名前（nodes の中の物は nodes を外した名前）。`from nodes import x`・`import nodes.x`・
    `from . import x` の形も、読む物の名前で返す。"""
    if isinstance(node, ast.Import):
        names = [a.name for a in node.names]
    elif isinstance(node, ast.ImportFrom):
        if node.module in (None, "nodes"):
            return [a.name for a in node.names]
        names = [node.module]
    else:
        return []
    return [n.split(".")[1] if n.startswith("nodes.") else n.split(".")[0] for n in names]


def d3_nodes_blind(root: Root, known: set[tuple[str, str]] = D3_KNOWN) -> list[str]:
    nodes = pathlib.Path(root) / "nodes"
    names = {p.stem for p in nodes.glob("*.py")} if nodes.is_dir() else set()
    out: list[str] = []
    seen: set[tuple[str, str]] = set()
    for rel, p in _files(root, "nodes/*.py"):
        me = p.stem
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            for m in _imported(node):
                what = "ほかのノード" if m in names and m != me else "流れを持つ側" if m in UPWARD or m.endswith("_hook") else None
                if what is None:
                    continue
                if (rel, m) in known:
                    seen.add((rel, m))
                    continue
                out.append(f"D3 {rel}: {what} {m} を import している（流れは入口と流れの側だけが持つ）")
    if pathlib.Path(root).joinpath("nodes").is_dir():
        out += [f"D3 {rel}: {m} はもう import していないので、チェックの外す一覧 D3_KNOWN から消す"
                for rel, m in sorted(known - seen) if pathlib.Path(root, rel).is_file()]
    return out


def _takes_cmdrun(node: ast.AST) -> bool:
    """import の 1 文が、外のコマンドの既定の起動（kit の cmdrun）を取り込むか。"""
    if isinstance(node, ast.Import):
        return any(a.name == "kit.cmdrun" for a in node.names)
    return isinstance(node, ast.ImportFrom) and (
        node.module == "kit.cmdrun" or node.module == "kit" and any(a.name == "cmdrun" for a in node.names))


def _may_write(name: str, rel: str) -> bool:
    """rel のファイルが name を使ってよいか（書く関数でないか、書いてよい所に在る）。"""
    return name not in WRITES or rel in WRITES[name]


def _takes_launchers(node: ast.AST, rel: str) -> list[str]:
    """D4: import の 1 文が、外のコマンドを起動する物（cmdrun・subprocess）を、外への口の外で取り込むか。"""
    out = []
    if _takes_cmdrun(node) and rel not in CMDRUN_OK:
        out.append(f"D4 {rel}: cmdrun を import している（外のコマンドの起動は外への口の中だけ。{sorted(CMDRUN_OK)}）")
    if rel in SUBPROCESS_OK:
        return out
    if isinstance(node, ast.Import) and any(a.name == "subprocess" for a in node.names):
        out.append(f"D4 {rel}: subprocess を import している（外への口の外）")
    if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
        out.append(f"D4 {rel}: subprocess から import している（外への口の外）")
    return out


def _takes_writes(node: ast.AST, rel: str) -> list[str]:
    """D4: import の 1 文が、口の書く関数を、書いてよい所の外で取り込むか。"""
    if not (isinstance(node, ast.ImportFrom) and f"{node.module}.py" in PORTS):
        return []
    return [f"D4 {rel}: 書く関数 {a.name} を取り込んでいる（{sorted(WRITES[a.name])} の外）"
            for a in node.names if not _may_write(a.name, rel)]


def _calls_writes(node: ast.AST, rel: str) -> list[str]:
    """D4: 1 つの呼びが、口の書く関数を、書いてよい所の外で呼ぶか。"""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return []
    f = node.func
    if _may_write(f.attr, rel) or isinstance(f.value, ast.Name) and f.value.id == "subprocess":
        return []
    return [f"D4 {rel}: 書く関数 {f.attr} を呼んでいる（{sorted(WRITES[f.attr])} の外）"]


def _type_only(tree: ast.Module) -> list[ast.AST]:
    """`if typing.TYPE_CHECKING:` の中の文の並び。型の検査だけが読み、実行時には取り込まれない（PEP 484）ので、取り込んでも起動はできない。"""
    return [x for n in ast.walk(tree) if isinstance(n, ast.If) and ast.unparse(n.test) in ("typing.TYPE_CHECKING", "TYPE_CHECKING")
            for stmt in n.body for x in ast.walk(stmt)]


def d4_outward(root: Root) -> list[str]:
    out: list[str] = []
    for rel, p in _files(root, "*.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        types = set(map(id, _type_only(tree)))
        for node in ast.walk(tree):
            out += _takes_launchers(node, rel) if id(node) not in types else []
            if rel not in PORTS:   # 口の中（gitx が分けた先から出し直す）は数えない
                out += _takes_writes(node, rel) + _calls_writes(node, rel)
    return out


def d5_no_timeout(root: Root) -> list[str]:
    return [f"D5 {e}（こちらから期限を足さない）" for e in _text_hits(root, ("timeout",), fold=True)]


def d6_no_owner_env(root: Root) -> list[str]:
    hits = [e for pattern in ("*.py", "*.json") for e in _text_hits(root, OWNER_ENV, pattern)]
    for pattern in ("*.py", "*.json"):
        for rel, p in _files(root, pattern):
            m = OWNER_COMMAND.search(p.read_text(encoding="utf-8"))
            if m:
                hits.append(f"{rel}: 「{m.group(0)}」がある")
    return [f"D6 {e}（持ち主の環境の値は設定で渡す）" for e in hits]


def d8_schemas(root: Root) -> list[str]:
    out = []
    for rel, p in _files(root, "schemas/*.json"):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            out.append(f"D8 {rel}: JSON として読めない（{e}）")
            continue
        if s.get("type") != "object" or "schema" not in s.get("required", []):
            out.append(f"D8 {rel}: type が object で、required に schema を持つこと")
    return out


# D9: 移り変わりの激しい外のツール（端末の herdr・会話の Claude Code）の名前は、口（ports.py が束ねるアダプタ）と口の束の組み立て
# （wiring.py）の中だけに書く。口の外（流れ・ノード・フック）は口の名前（ports.term・ports.chat）で呼び、使う人に見せる文はツールの
# 名前を口の NAME で差し込む。数えるのは、名前（変数・関数・属性・引数・import）と文字列（docstring は除く。説明は直さなくても
# 振る舞いが変わらない）のうち、ツールの名前・コマンド・環境変数・フックのフィールドの名前を含む物。設計は
# docs/specs/2026-10-19-ports-design.md
LOCKIN_NAME = re.compile(r"(?i)herdr|claude")
LOCKIN_TEXT = re.compile(
    r"(?i:herdr)|(?<![\w.~/-])claude(?![\w./-])|Claude Code|CLAUDE_[A-Z]|transcript_path|hook_event_name|hookSpecificOutput"
    r"|additionalContext|bgIsolation|installed_plugins|\b(?:SessionStart|UserPromptSubmit|PreToolUse|PostToolUse)\b"
    r"|^/(?:clear|exit|reload-plugins|catchup|compact)\b|❯"
    r"|(?<!\w)\.claude(?!/company|-plugin|\w)")   # 設定のフォルダ（~/.claude・.claude.json）。会社の形 .claude/company.toml と
#   プラグインの置き場 .claude-plugin は、このツールの外の決まりなので数えない
# 口のアダプタと、口の向こうのツールそのものに付ける部品（ツールの名前を知ってよい所）
# - limits.py・limits_probe.py・limits_store.py・limits_tabbar.py・limits_entry.py は herdr のタブバーに Claude Code の使用率を出す部品、activity.py は herdr のサイドバーに Claude Code の
#   作業内容を出すフックで、どちらも 2 つのツールをつなぐこと自体が仕事
LOCKIN_OK = {"herdr.py", "herdr_argv.py", "herdr_call.py", "claudex.py", "claudex_hook.py", "claudex_screen.py", "claudex_price.py", "claudex_proc.py", "claudex_talk.py", "claudex_trust.py", "gitx.py", "gitcore.py", "gitattrs.py", "gitland.py", "ghx.py", "tierx.py", "vscode.py", "ports.py", "wiring.py", "termsettings.py", "limits.py",
             "limits_probe.py", "limits_store.py", "limits_tabbar.py", "limits_entry.py", "activity.py"}
# D9 を破っていると分かっていて、まだ口へ移していない所の数（ファイル: 数）。増やさない。減らしたらここも減らす（減らし忘れも
# チェックが誤りにする。D3_KNOWN と同じ扱い）
D9_KNOWN = {
    "config.py": 2,           # 写しの vendor/claude_auth.py（正本はリポジトリの libs/claude-auth/claude_auth.py。名前は写しの見張りが決める）
    "deptstart.py": 1,        # 設定のフィールドの名前 hide_claude_dir（使う人の設定に書いてあるので名前を替えない）
    "landing.py": 1,          # 同じ
    "nodes/provision.py": 1,  # 同じ
    "nodes/tree.py": 1,       # 会社の形の置き場 .claude/company.toml（works-dispatch が決めた置き場で、使う人のリポジトリに在る）
    "installed.py": 2,        # 前の版の置き場で打たれても動くよう、標準ライブラリしか読まない（口を import できない）。控えの名前と、打った会話のアカウントの変数
    "shape_hook.py": 1,       # 口を import できなかったときに出す文（口の NAME を読めない）
}


def _docstrings(tree: ast.Module) -> set[int]:
    return {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}


# 名前を持つ構文木のノードと、その名前の引き方
NAMED: tuple[tuple[type[ast.AST] | tuple[type[ast.AST], ...], Callable[[typing.Any], list[str]]], ...] = (
    (ast.Name, lambda n: [n.id]),
    (ast.Attribute, lambda n: [n.attr]),
    ((ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef), lambda n: [n.name]),
    ((ast.arg, ast.keyword), lambda n: [n.arg or ""]),
    (ast.alias, lambda n: [n.name, n.asname or ""]),
    (ast.ImportFrom, lambda n: [n.module or ""]),
)


def _names_of(node: ast.AST) -> list[str]:
    """構文木のノード 1 つが書く名前（変数・関数・属性・引数・import）の並び。"""
    return next((names(node) for kind, names in NAMED if isinstance(node, kind)), [])


def _names_a_tool(node: ast.AST, docs: set[int]) -> list[str]:
    """構文木のノード 1 つが書く、外のツールの名前を含む字の並び（docs は、数えない docstring のノードの id の集合）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
        return [node.value[:60]] if LOCKIN_TEXT.search(node.value) else []
    return [x for x in _names_of(node) if LOCKIN_NAME.search(x)]


def lockin_sites(tree: ast.Module) -> list[tuple[int, str]]:
    """構文木の中の、外のツールの名前を書いた所の (行, 字) の並び。"""
    docs = _docstrings(tree)
    return [(getattr(n, "lineno", 0), x) for n in ast.walk(tree) for x in _names_a_tool(n, docs)]


def lockin_counts(root: Root) -> dict[str, int]:
    """口の外のファイルごとの、外のツールの名前を書いた所の数（0 の物は出さない）。"""
    got: dict[str, int] = {}
    for rel, p in _files(root, "*.py"):
        if rel in LOCKIN_OK:
            continue
        n = len(lockin_sites(ast.parse(p.read_text(encoding="utf-8"))))
        if n:
            got[rel] = n
    return got


def d9_tools_behind_ports(root: Root, known: dict[str, int] | None = None) -> list[str]:
    known = D9_KNOWN if known is None else known
    got = lockin_counts(root)
    out = []
    for rel in sorted(set(got) | set(known)):
        n, k = got.get(rel, 0), known.get(rel, 0)
        if n > k:
            out.append(f"D9 {rel}: 外のツール（端末・会話）の名前を口の外に {n} か所書いている（知っている数 {k}。"
                       "口の名前 ports.term・ports.chat と NAME で書く。どこかは python3 tests/fences.py --lockin <ファイル>）")
        elif n < k and pathlib.Path(root, rel).is_file():
            out.append(f"D9 {rel}: 外のツールの名前が {k} から {n} に減ったので、チェックの知っている数 D9_KNOWN を {n} に書き直す")
    return out


def compiles_clean(root: Root) -> list[str]:
    """Python が警告を出さずに読める（文字列の中の不正なエスケープなど。今は SyntaxWarning で、先の版で SyntaxError になる）。"""
    out = []
    for rel, p in _files(root, "*.py"):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            try:
                compile(p.read_text(encoding="utf-8"), rel, "exec")
            except (SyntaxError, SyntaxWarning) as e:
                out.append(f"{rel}: 警告なしに読めない（{e}）")
    return out


# D10: 構成図（プラグインの docs/structure.md）の一覧に、tach.toml の置き場（[[modules]] の path）が 1 行ずつ載り、一覧の行の
# ファイルが在る。モジュールを足す・分ける・消すときに一覧を直し忘れると赤にする（docs/structure.md の「この文書を新しく保つ」）。
# 構成図か tach.toml の無い木（試験の一時の木）では照合しない
def d10_structure_lists_modules(root: Root) -> list[str]:
    root = pathlib.Path(root)
    doc, tach = root.parent / "docs" / "structure.md", root.parent / "tach.toml"
    if not doc.is_file() or not tach.is_file():
        return []
    text = doc.read_text(encoding="utf-8")
    out = []
    # 型だけのファイル（*types.py）は多くが tach.toml に段を持たないので、ファイルからも数える（段を持つ物も 1 度だけ）
    placed = re.findall(r'^path = "([^"]+)"', tach.read_text(encoding="utf-8"), re.M)
    for name in dict.fromkeys(placed + sorted(p.stem for p in root.glob("*types.py"))):
        rel = name.replace(".", "/")
        tail = r"/?`" if (root / rel).is_dir() else r"\.py`"
        n = len(re.findall(r"^\s*- `(?:dispatch/)?" + re.escape(rel) + tail, text, re.M))
        if n != 1:
            out.append(f"D10 docs/structure.md: {rel} の行が {n} 本（一覧に 1 行ずつ載せる）")
    for rel in re.findall(r"^\s*- `(?:dispatch/)?([\w/]+\.py)`", text, re.M):
        if not (root / rel).is_file():
            out.append(f"D10 docs/structure.md: 一覧の {rel} が無い（消した・名前を替えたモジュールの行を直す）")
    return out


FENCES = (d1_old_works, d2_no_sh, d3_nodes_blind, d4_outward, d5_no_timeout, d6_no_owner_env, d8_schemas, d9_tools_behind_ports,
          compiles_clean, d10_structure_lists_modules)


def check_all(root: Root) -> list[str]:
    return [e for f in FENCES for e in f(root)]


if __name__ == "__main__":
    # python3 tests/fences.py --lockin [ファイル…]: D9 が数える所を行ごとに出す（ファイルを省けば、口の外の全部の数）
    # python3 tests/fences.py --check: 今の木で全部の決まりを照合し、誤りを 1 行ずつ出す。誤りが在れば終わりの値 1。リポジトリの
    # 軽い検査（scripts/light-check.sh）が main へ入れる前に回す（試験の RealTree と同じ照合。構文木を読むだけで約 1 秒）
    import sys
    # 出すパスと語に日本語が混ざりうるので、Windows の既定のコードページ（cp1252 など）に依らず UTF-8 で書く
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    here = pathlib.Path(__file__).resolve().parent.parent
    if sys.argv[1:] == ["--check"]:
        errors = check_all(here)
        for e in errors:
            print(f"fences: {e}")
        sys.exit(1 if errors else 0)
    args = [a for a in sys.argv[1:] if a != "--lockin"]
    if not args:
        for rel, n in sorted(lockin_counts(here).items()):
            print(f"{rel}: {n}")
    for a in args:
        for line, what in lockin_sites(ast.parse(pathlib.Path(a).read_text(encoding="utf-8"))):
            print(f"{a}:{line}: {what!r}")
