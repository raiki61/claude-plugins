"""要るツールの段ごとの点検。足りない物と入れ方を返し、何も入れない。

段は、プラグインが要る外のツールで分ける（設計: docs/specs/2026-10-16-company-shape-design.md の 4.11）。
上の段は下の段を含む（段 2 を点検すると、段 0 と段 1 も点検する）。

- 段 0: Claude Code だけ（claude が起動できるか、ログイン済みか）
- 段 1: gh（GitHub の CLI。入っているか、ログイン済みか）
- 段 2: herdr（入っているか、動いているか）と、アカウントの起動コマンド（--launcher で渡す。省けば claude。在るか、そのアカウントで
  ログイン済みか）と、起動コマンドごとの設定のフォルダ（auth status --json の configDirectory）の settings.json の feedbackDrafts が
  "off" か（Claude がフィードバックの下書きをためると、/exit が送るか捨てるかの確認で止まり、外から会話を閉じられない）と、
  permissions.deny に AskUserQuestion が在るか（Claude が選択肢の画面で問うと、窓でキーを押すまで会話が進まない）。書くのは
  tiers-settings setup（tiers_settings.py）
- 段 3: Archon（archon が在るか）

ここに書くツールは、どれも利用者が手で入れる物（OS のツール・ログイン・シェルの設定）なので、点検は入れ方を示して止まる。
入れ方のコマンドは、各ツールの公式の README の「install」のセクションから写した（2026-10-16 に読んだ）。
herdr の入れ方と連携の案内は、herdr の v0.9.5 の文書（Install Herdr・Windows support・Integrations）とソース
（src/integration/claude_settings.rs）に拠る（2026-10-16 に読んだ。URL は docs/design.md の「段 2 の案内」のセクション）。

--config-dir（アカウントの Claude Code の設定のフォルダ。繰り返して複数）を渡せば、フォルダごとに次も点検する。
- 段 0: 入れたプラグインの控え（plugins/installed_plugins.json）の installPath が在るか（消えた置き場を指す項目が残ると、どの項目が
  効くかが分からない）
- 段 2: herdr の Claude Code の連携（herdr integration status を、そのフォルダを CLAUDE_CONFIG_DIR にして打つ）と、statusLine が tiers の
  statusline を指すアカウントなら、その印を herdr が見分ける支度（リンクと herdr の判定ルールの上書き。tiers_statusline.py）と、
  feedbackDrafts と permissions.deny の AskUserQuestion（起動コマンドから引いたフォルダと同じなら 1 つにまとめる）

使い方:
    tiers [--tier N] [--launcher コマンド ...] [--config-dir フォルダ ...] [--json]

終了コード: 0 = そろっている / 1 = 足りない物がある / 2 = 使い方が違う

--json の形（schema 1）:
    {"schema": 1, "tier": N, "ok": bool, "missing": 足りない数,
     "checks": [{"tier": 段, "name": 名前, "ok": bool, "found": 見つけた物か null,
                 "problem": 足りない訳か null, "fix": [入れ方の行], "guide": [案内の行], "manual": true}]}
    guide は、初めての人が自分で準備するための説明（fix のコマンドの前後に要ること）。足りない項目だけが持ち、
    人の読む形にも同じ行を出す。0.1.x の後で足したフィールドで、無いフィールドを読まない呼び手はそのまま動くので schema は 1 のまま。
"""

import argparse
import json
import os
import re
import shlex
import sys

import tiers_guide
import tiers_probe
import tiers_settings as settings
import tiers_statusline as statusline

SCHEMA = 1
TOP = 3
TIERS = {0: "Claude Code だけ", 1: "gh（GitHub の CLI）", 2: "herdr と、アカウントの起動コマンド", 3: "Archon"}


def _item(tier, name, found=None, problem=None, fix=(), guide=()):
    return {"tier": tier, "name": name, "ok": problem is None, "found": found, "problem": problem,
            "fix": list(fix), "guide": list(guide), "manual": True}


def _first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _json(text):
    """外のコマンドが出した JSON の字を読んだ値。読めなければ None（呼ぶ側が、読めない訳を項目に書く）。"""
    try:
        return json.loads(text or "")
    except ValueError:
        return None


def _installed(probe, tier, cmd, label, version_args, guide=()):
    """コマンドが PATH に在り、版を出せるか。(点検の項目, コマンドのパスか None)"""
    path = probe.which(cmd)
    install = tiers_guide.INSTALL[cmd][tiers_probe.os_key(probe.platform)]
    if not path:
        return _item(tier, label, problem=f"{cmd} が PATH に無い", fix=install, guide=guide), None
    code, out = probe.run([path, *version_args])
    if code != 0:
        return _item(tier, label, found=path, problem=f"{cmd} {' '.join(version_args)} が通らない: {_first_line(out)[:200]}",
                     fix=install, guide=guide), None
    return _item(tier, label, found=_first_line(out) or path), path


def _login(probe, tier, cmd, label, dirs=None):
    """cmd（claude か起動コマンド）でログインしているか（claude auth status --json の loggedIn）の点検の項目。答えの JSON が読めない
    ときも通さない（前は claude --version しか見ず、ログインが切れていても段 0 を通した）。dirs を渡せば、ログイン済みのときに
    dirs[cmd] へ設定のフォルダ（答えの configDirectory。2.1.309 で在るのを見た。無ければ None）を控える（check_settings が読む）。"""
    code, text = probe.auth_status(cmd)
    fix = [f"{cmd} を起動して /login を打つ（か {cmd} auth login）"]
    got = _json(text)
    if not isinstance(got, dict) or not isinstance(got.get("loggedIn"), bool):
        return _item(tier, label, problem=f"{cmd} auth status --json の答えが読めない（終了コード {code}）: {_first_line(text)[:200]}",
                     fix=fix)
    if not got["loggedIn"]:
        return _item(tier, label, problem=f"{cmd} でログインしていない（{cmd} auth status --json の loggedIn が false）", fix=fix)
    if dirs is not None:
        dirs[cmd] = got.get("configDirectory") if isinstance(got.get("configDirectory"), str) and got["configDirectory"] else None
    return _item(tier, label, found=f"ログイン済み（{got.get('authMethod') or '方法は不明'}）")


def check_claude(probe, dirs=None):
    item, path = _installed(probe, 0, "claude", "Claude Code", ["--version"])
    return [item] + ([_login(probe, 0, "claude", "Claude Code のログイン", dirs)] if path else [])


def _gone_places(probe, plugins):
    """入れたプラグインの控えの表 plugins のうち、消えた（か消える）置き場を指す項目の (名前, 範囲, 書き添える projectPath, 置き場) の並び。"""
    gone = []
    for name, entries in plugins.items():
        for e in entries if isinstance(entries, list) else [entries]:
            e = e if isinstance(e, dict) else {}
            path = e.get("installPath")
            # 前の版の印（.orphaned_at）の付いた置き場は、Claude Code が 14 日で消すので、消えた物と同じに扱う
            if not isinstance(path, str) or not probe.isdir(path) or probe.read(os.path.join(path, ".orphaned_at")) is not None:
                where = f"、{e['projectPath']}" if e.get("projectPath") else ""
                gone.append((name, e.get("scope") or "?", where, path))
    return gone


def _plugins_item(probe, d):
    """アカウントの設定のフォルダ d の、プラグインの控えの点検の項目。"""
    record = os.path.join(os.path.expanduser(d), "plugins", "installed_plugins.json")
    label = f"プラグインの控え（{d}）"
    if not probe.isdir(os.path.expanduser(d)):   # 打ち間違いを「控えが無い」として通さない
        return _item(0, label, problem=f"{d} が無い", fix=["--config-dir にアカウントの設定のフォルダ（CLAUDE_CONFIG_DIR）を渡す"])
    try:
        text = probe.read(record)
        plugins = json.loads(text).get("plugins") if text is not None else {}
    except (OSError, ValueError, AttributeError) as e:
        return _item(0, label, problem=f"{record} が読めない（{e}）", fix=["Claude Code を起動して /plugin で入れた物を見る"])
    if not isinstance(plugins, dict):
        return _item(0, label, problem=f"{record} の plugins が表でない（控えの形が変わった）",
                     fix=["tiers の check_plugins を、今の控えの形に合わせて直す"])
    gone = _gone_places(probe, plugins)
    if not gone:
        return _item(0, label, found=f"{sum(len(v) if isinstance(v, list) else 1 for v in plugins.values())} 項目の置き場が在る")
    return _item(0, label, problem="消えた（か、前の版として消える）置き場を指す項目がある: "
                 + "、".join(f"{n}（{s}{w}）{p}" for n, s, w, p in gone),
                 fix=[f"CLAUDE_CONFIG_DIR={shlex.quote(d)} claude plugin uninstall {n} --scope {s}"
                      + ("（project・local の範囲は、その projectPath のフォルダで打つ。要るなら入れ直す）" if s != "user" else "（要るなら入れ直す）")
                      for n, s, _, _ in gone])


def check_plugins(probe, config_dirs):
    """フォルダごとの、入れたプラグインの控えが消えた置き場（と、前の版の印 .orphaned_at の付いた消える置き場）を指していないかの点検の項目（段 0）。Claude Code は前の版の置き場を
    14 日で消すが、project の範囲の項目はそのプロジェクトで開き直すまで控えに残る（2026-10-18、~/.claude-p2 に消えた gates 0.7.0・
    attention 0.10.1 を指す項目が残っていた）。"""
    return [_plugins_item(probe, d) for d in config_dirs]


# herdr integration status の claude の行（0.9.3 の形: "claude: current (v10) (<フックのパス>)"）。この版の herdr には JSON の出力が
# 無いので人向けの行を読む。読み方を知らない形・状態は、黙って通さずに「読めない」として出す
HERDR_LINK = re.compile(r"^claude:\s+(current|outdated|not installed|unknown)\b", re.M)


def check_herdr_links(probe, herdr, config_dirs):
    """フォルダごとの、herdr の Claude Code の連携の点検の項目（段 2）。連携はフォルダごとに入れる物で、入っていないアカウントの会話は
    herdr から会話の状態が見えない（待ち受けと部署の様子の元）。"""
    os_key = tiers_probe.os_key(probe.platform)
    out = []
    for d in config_dirs:
        label = f"herdr の連携（{d}）"
        if os_key == "win32":
            fix = [f'$env:CLAUDE_CONFIG_DIR = "{d}"; herdr integration install claude; Remove-Item Env:CLAUDE_CONFIG_DIR   （PowerShell）']
        else:
            fix = [f"CLAUDE_CONFIG_DIR={shlex.quote(d)} herdr integration install claude"]
        code, text, err = probe.run_in([herdr, "integration", "status"], os.path.expanduser(d))
        m = HERDR_LINK.search(text or "")
        if m and m.group(1) == "current":
            out.append(_item(2, label, found="入っている"))
        elif m and m.group(1) in ("outdated", "not installed"):
            out.append(_item(2, label, problem=f"herdr の Claude Code の連携が{'古い' if m.group(1) == 'outdated' else '入っていない'}",
                             fix=fix, guide=tiers_guide.herdr_link_guide(os_key)))
        else:
            seen = next((line.strip() for line in (text or "").splitlines() if line.startswith("claude")), "") or _first_line(text + err)
            out.append(_item(2, label, problem=f"herdr integration status の claude の行が読めない（終了コード {code}）: {seen[:200]}",
                             fix=["herdr integration status を手で打って見る。形が変わったなら tiers の HERDR_LINK を直す"]))
    return out


def _has_tomllib():
    """上書きの正しい中身を作る compose は tomllib（Python 3.11 から）で TOML を確かめる。無い Python（3.10 まで）では作れないだけで、
    上書きが誤りとは言えないので、期待する中身は分からない物（None）に倒す。"""
    try:
        import tomllib  # noqa: F401
    except ImportError:
        return False
    return True


def check_statusline(probe, config_dirs):
    """フォルダごとの、tiers の statusline（印「⧖ バックグラウンド作業中 N 本」を出す）の点検の項目（段 2）。statusLine が tiers の
    statusline を指すアカウントだけ、印を herdr が作業中と見分ける支度がそろっているかを見る（使うかは利用者が tiers-statusline setup で
    決める。statusLine はアカウントに 1 つなので、利用者の物を押しのけない）。"""
    out = []
    over, remote = statusline.herdr_paths(probe.env)
    for d in config_dirs:
        label = f"statusline（{d}）"
        if not statusline.uses_it(d, probe.read):
            out.append(_item(2, label, found=f"tiers の statusline は使っていない（使うなら tiers-statusline setup --config-dir {shlex.quote(d)}）"))
            continue
        setup = f"tiers-statusline setup --config-dir {shlex.quote(d)}"
        if not probe.isdir(str(statusline.data_link(d))):
            out.append(_item(2, label, problem=f"statusLine の指すリンク {statusline.data_link(d)} が無い（印もステータスラインも出ない）", fix=[setup]))
            continue
        try:
            cur, base = probe.read(str(over)), probe.read(str(remote))
            want = statusline.compose(base, statusline.RULE.read_text(encoding="utf-8")) if base is not None and _has_tomllib() else None
        except (OSError, ValueError) as e:
            out.append(_item(2, label, problem=f"herdr の判定ルールの上書きを作れない（{e}）", fix=["tiers-statusline refresh を打って訳を見る"]))
            continue
        if cur is None or not cur.startswith(statusline.MARK):
            out.append(_item(2, label, problem=f"herdr の判定ルールの上書き {over} が{'無い' if cur is None else 'tiers の作った物でない'}"
                             "（印を herdr が作業中と見分けない）", fix=[setup]))
        elif want is not None and cur != want:
            out.append(_item(2, label, problem=f"herdr の判定ルールの上書き {over} が、herdr の今の配られたルールから作った物でない"
                             "（上書きの間は herdr が配り直したルールが効かない）", fix=["tiers-statusline refresh"]))
        else:
            out.append(_item(2, label, found="tiers の statusline を使い、印を herdr が見分ける支度がそろっている"))
    return out


def check_settings(probe, launchers, dirs, config_dirs):
    """アカウントごとの settings.json に、tiers-settings setup が書く設定（tiers_settings.NEEDS: Claude がフィードバックの下書きを
    ためない feedbackDrafts = "off" と、選択肢の画面で問うツールを外す permissions.deny の AskUserQuestion）が在るかの点検の項目（段 2）。
    どちらも、無いと会話が画面の確認で止まり、外から閉じる・進めることができない（2026-10-23、works-dispatch が開いた会話で起きた）。
    フォルダは、起動コマンドごとの auth status --json の configDirectory（_login が dirs に控える）と --config-dir で、同じフォルダは
    1 つにまとめる。項目はフォルダごと・設定ごとに 1 つ。読むだけで書かない。管理者の managed settings（アカウントの値より先に効き、
    permissions の並びは合わさる）は読まない。"""
    # ログインしていない起動コマンド（dirs に無い）は、その項目が先に足りない物として出ている（見つからない物は呼び手が渡さない）
    logged_in = [cmd for cmd in launchers if cmd in dirs]
    out = [_unknown_folder(cmd, config_dirs) for cmd in logged_in if dirs[cmd] is None]
    for d, cmds in _settings_folders(probe, logged_in, dirs, config_dirs):
        out += _folder_items(probe, d, cmds)
    return out


def _unknown_folder(cmd, config_dirs):
    """auth status --json が設定のフォルダを答えない起動コマンド cmd の項目。どのフォルダの物かは引けないので、--config-dir で渡された
    フォルダ（config_dirs）が在れば、そちらを見たことで通す。"""
    label = f"アカウントの設定（{cmd}）"
    if config_dirs:
        return _item(2, label, found=f"{cmd} の設定のフォルダは auth status --json から分からない。--config-dir で渡したフォルダを見た")
    return _item(2, label, problem=f"{cmd} auth status --json に configDirectory が無く、{cmd} の設定のフォルダが分からない",
                 fix=["Claude Code を新しくする（claude update）",
                      f"新しくしても無ければ、tiers に --config-dir で {cmd} の設定のフォルダを渡す"])


def _settings_folders(probe, logged_in, dirs, config_dirs):
    """点検する設定のフォルダの並び [(見せるパス, そのフォルダで起動するコマンドの並び)]。同じフォルダは 1 つにまとめる。"""
    folders = {}   # 比べる形のパス → 上の組
    for cmd in logged_in:
        if dirs[cmd] is not None:
            folders.setdefault(_same_path(dirs[cmd]), (dirs[cmd], []))[1].append(cmd)
    for d in config_dirs:
        if probe.isdir(os.path.expanduser(d)):   # 無いフォルダは段 0 のプラグインの控えの点検が足りない物として出す
            folders.setdefault(_same_path(d), (d, []))
    return list(folders.values())


def _folder_items(probe, d, cmds):
    """設定のフォルダ d（cmds はそこで起動するコマンドの並び）の settings.json を、設定（settings.NEEDS）ごとに点検した項目の並び。"""
    out = []
    path = statusline.settings_path(d)
    who = f"。{'・'.join(cmds)} が起動するアカウント" if cmds else ""
    setup = f"tiers-settings setup --config-dir {shlex.quote(d)}"
    try:   # 無い・空は {} と同じ（tiers-settings setup と同じ読み）
        got, broken = statusline.read_settings(path, probe.read)[1], None
    except ValueError as e:
        got, broken = {}, str(e)
    for need in settings.NEEDS:
        label = f"{need.name}（{d}）"
        fix = [setup, f"か、{path} の{need.manual}"]
        if broken:
            out.append(_item(2, label, problem=broken, fix=[f"{path} を JSON の {{}} として読める形に直してから、下のどれか"] + fix))
            continue
        state, said = need.state(got)
        if state == settings.OK:
            out.append(_item(2, label, found=f"{said}（{path}{who}）"))
        else:   # 形が違うと setup は書かないので、先に手で直させる
            out.append(_item(2, label, problem=f"{path} の{said}（{need.why}{who}）",
                             fix=fix if state == settings.MISSING else [f"{path} の形を直してから、下のどれか"] + fix))
    return out


def _same_path(d):
    """フォルダを比べる形（~ とシンボリックリンクを開き、区切りと大文字小文字を OS の扱いにそろえる）。"""
    return os.path.normcase(os.path.realpath(os.path.expanduser(d)))


def check_gh(probe):
    item, path = _installed(probe, 1, "gh", "gh", ["--version"])
    if not path:
        return [item]
    code, text = probe.run([path, "auth", "status"])
    if code != 0:
        return [item, _item(1, "gh のログイン", problem=f"gh auth status が通らない（ログインしていない）: {_first_line(text)[:200]}",
                            fix=["gh auth login"])]
    return [item, _item(1, "gh のログイン", found="gh auth status が通る")]


def check_herdr(probe, launchers, config_dirs=(), dirs=None):
    """dirs は、起動コマンド → 設定のフォルダ（_login が控える。段 0 の claude の分も入る）。"""
    dirs = {} if dirs is None else dirs
    os_key = tiers_probe.os_key(probe.platform)
    item, path = _installed(probe, 2, "herdr", "herdr", ["--version"], guide=tiers_guide.herdr_install_guide(os_key))
    out = [item]
    if path:
        # herdr status server --json（0.9.3 で読んだ形: {"status": "running", "running": true, …, "socket": "<パス>"}。動いていなければ
        # status は not_running、running は false）。人向けの「status: running」の行を読まない
        # 止まっているときに 0 以外で終わっても、答えの JSON（running と socket）は読む
        code, text, err = probe.run_apart([path, "status", "server", "--json"])
        got = _json(text)
        if isinstance(got, dict) and got.get("running") is True:
            out.append(_item(2, "herdr の動き", found="herdr の server が動いている"))
        else:
            # どこの socket を見たか（答えの socket）を添える。HOME や XDG_CONFIG_HOME が違うと、別の置き場の server を見ていることが
            # ある（まっさらな環境での 1 回目の試しの 8）
            sock = got.get("socket") if isinstance(got, dict) else None
            where = f"（見た socket: {sock}）" if isinstance(sock, str) and sock else ""
            said = (f"herdr の server が動いていない{where}" if isinstance(got, dict)
                    else f"herdr status server --json の答えが読めない（終了コード {code}）: {_first_line(text + err)[:200]}")
            out.append(_item(2, "herdr の動き", problem=said,
                             fix=["作業するフォルダで herdr を起動する: herdr"], guide=tiers_guide.herdr_start_guide(os_key)))
        out += check_herdr_links(probe, path, config_dirs)
        out += check_statusline(probe, config_dirs)
    found = []
    for cmd in launchers:
        if probe.shell_has(cmd):
            found.append(cmd)
            out.append(_item(2, f"起動コマンド {cmd}", found=f"{cmd} がシェルで見つかる"))
            if cmd != "claude":   # claude のログインは段 0 で見た
                out.append(_login(probe, 2, cmd, f"起動コマンド {cmd} のログイン", dirs))
        else:
            out.append(_item(2, f"起動コマンド {cmd}", problem=f"アカウントの起動コマンド {cmd} がシェルで見つからない",
                             fix=[f"シェルの設定に {cmd} を足す（中身は、そのアカウントの CLAUDE_CONFIG_DIR を決めて claude を起動する関数か別名）。"
                                  "アカウントが 1 つなら claude のままでよい"],
                             guide=tiers_guide.LAUNCHER_GUIDE))
    return out + check_settings(probe, found, dirs, config_dirs)


def check_archon(probe):
    path = probe.which("archon")
    if not path:
        return [_item(3, "Archon", problem="archon が PATH に無い", fix=tiers_guide.INSTALL["archon"][tiers_probe.os_key(probe.platform)])]
    return [_item(3, "Archon", found=path)]


def check(tier, launchers=(), probe=None, config_dirs=()):
    """段 0〜tier を点検した結果（--json の形の dict）。config_dirs を渡せば、フォルダごとの点検も足す。"""
    probe = probe or tiers_probe.Probe()
    config_dirs = list(dict.fromkeys(config_dirs))
    dirs = {}   # 起動コマンド → 設定のフォルダ（ログインの点検が控える）
    items = check_claude(probe, dirs) + check_plugins(probe, config_dirs)
    if tier >= 1:
        items += check_gh(probe)
    if tier >= 2:
        items += check_herdr(probe, list(launchers) or ["claude"], config_dirs, dirs)
    if tier >= 3:
        items += check_archon(probe)
    missing = sum(1 for x in items if not x["ok"])
    return {"schema": SCHEMA, "tier": tier, "ok": missing == 0, "missing": missing, "checks": items}


def lines(result, again):
    """人の読む形。again は、済ませた後に打ち直すコマンド。"""
    out = [f"要るツールの点検（段 0〜{result['tier']}）"]
    for x in result["checks"]:
        mark = " ok " if x["ok"] else " NG "
        out.append(f"{mark} 段 {x['tier']} {x['name']}: {x['found'] if x['ok'] else x['problem']}")
        for f in x["fix"] if not x["ok"] else []:
            out.append(f"        入れ方（手で）: {f}")
        if not x["ok"] and x["guide"]:
            out.append("        案内:")
            out.extend(f"          - {g}" for g in x["guide"])
    if result["ok"]:
        out.append("結果: 足りない物は無い")
    else:
        out.append(f"結果: 足りない物が {result['missing']} つ。上の入れ方を手で済ませてから、もう一度走らせる: {again}")
    return out


def main(argv=None, probe=None, stdout=None):
    stdout = stdout or sys.stdout
    ap = argparse.ArgumentParser(prog="tiers", description="要るツールの段ごとの点検。足りない物と入れ方を返し、何も入れない。")
    ap.add_argument("--tier", type=int, default=0, help=f"点検する段（0〜{TOP}。下の段も含む）。" +
                    "、".join(f"{k}: {v}" for k, v in TIERS.items()))
    ap.add_argument("--launcher", action="append", default=[], metavar="コマンド",
                    help="段 2: アカウントの起動コマンド（繰り返して複数。省けば claude）")
    ap.add_argument("--config-dir", action="append", default=[], metavar="フォルダ",
                    help="アカウントの Claude Code の設定のフォルダ（繰り返して複数）。渡せば、プラグインの控え（段 0）と、herdr の連携・"
                         "statusline の支度・feedbackDrafts・permissions.deny の AskUserQuestion（段 2）をフォルダごとに点検する")
    ap.add_argument("--json", action="store_true", help="JSON で出す")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if not 0 <= a.tier <= TOP:
        print(f"止めた: --tier は 0〜{TOP}（渡されたのは {a.tier}）", file=stdout)
        return 2
    result = check(a.tier, a.launcher, probe, a.config_dir)
    if a.json:
        print(json.dumps(result, ensure_ascii=False), file=stdout)
    else:
        again = "tiers --tier " + str(a.tier) + "".join(f" --launcher {shlex.quote(c)}" for c in a.launcher) \
            + "".join(f" --config-dir {shlex.quote(d)}" for d in a.config_dir)
        print("\n".join(lines(result, again)), file=stdout)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main())
