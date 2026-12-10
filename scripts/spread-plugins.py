#!/usr/bin/env python3
"""このリポジトリの marketplace のプラグインを、ローカルの全アカウントに配る（会社の形 .claude/company.toml の役「配布」のツール）。

works-dispatch の機械窓口のツールとして、`dispatch.py --call 配布 spread-plugins` か、main に入れた後の合図（[[land.after]]）で
呼ばれる。入力の JSON（`{"dry_run": true}` で、することだけを出す）を標準入力で受ける。片づいたら 0、1 つでも失敗したら 1 で
終わり、works-dispatch がその仕事を AI の部署（役「作業」）に回す。

すること:
1. アカウントごとに（works-dispatch の設定の accounts と、ローカルの設定 `~/.config/claude-plugins/spread.toml` の accounts。
   設定のフォルダ config_dir ごとに Claude Code を起動する）、`claude plugin marketplace update <このリポジトリの marketplace>`
   を打ち（落ちたら 1 回だけ打ち直す。それでも落ちても、入った版が全部 main とそろえば失敗に数えない）、入っているこの marketplace のプラグインだけ `claude plugin update <id>` を打つ。
   marketplace の clone（HEAD の .claude-plugin/marketplace.json）に載っているのに入っていないプラグインは `claude plugin install <id>` で
   入れる（marketplace に足した新しいプラグインは update では入らない。2026-10-24 に rent-or-buy がどのアカウントにも入っていなかった）。
   入れたくないプラグインはローカルの設定の `no_install`（プラグインの名前の並び）に書く。入っているのに clone の一覧に無いプラグイン
   （marketplace から外した物）は update せず（打つと「Plugin not found」で落ちる）、失敗でない行で出す。外した物は marketplace.json の
   renames に null で載せておく（Claude Code がそれを読んで設定から外す）。marketplace の clone の作業ツリーから
   消えたファイルは戻し、入った写しに .claude-plugin/plugin.json が無ければ失敗に数える。works-dispatch の設定に載るのは
   部署を起動する先のアカウントだけなので、Claude Code を使うが部署は起動しないアカウントはローカルの設定の accounts に書く
   （書き方は works-dispatch の設定と同じ `{ name = "…", config_dir = "…" }`。同じ設定のフォルダは 1 回だけ配る）。
   全アカウントに配った後に、入ったプラグインの版が main（origin/main。先に git fetch する）の版と同じかを照合する。main の版は、
   plugin.json に version が在ればその値、無ければ commit の SHA の頭 12 字（Claude Code の決まり。
   https://code.claude.com/docs/en/plugins/loading#how-claude-code-computes-the-version 。この marketplace のプラグインは version を
   書かない。docs/adr/0078-plugin-version-is-commit-sha.md）。SHA は origin/main の commit と、そのプラグインのフォルダを最後に触った
   commit のどちらでも合えば同じと見る（決まりの「installed directory の commit SHA」がどちらを指すかを文書が書いておらず、
   ローカルで見た入った物〔source が "./" の物〕では clone の HEAD と一致した）。ほかのリポジトリを指す項目（source が github の object。arsenal）は、
   入れる・update するのは同じだが、版は照合しない（版はそのリポジトリの main の SHA で、このリポジトリの origin/main からは読めない）。このリポジトリの物の版が違えば、版のずれたアカウントだけ 1 回配り直して照合し直し、まだ違えば失敗に数える。plugin update か install が落ちたアカウントも
   1 回だけ配り直す（別の会話が marketplace の clone を取り直している間は「Plugin source not found」で落ちる）。main は配った後に読む。配る前に
   読むと、配る間に別の部署が main へ入れた版を marketplace が先に拾い、入った版が main より新しいのに「そろわない」と数える
   （2026-10-17 に works-dispatch 0.36.0 で実測）。配り直すのは、配る間に main が進むと先に配ったアカウントが前の版のまま
   残るため（2026-10-17 に works-dispatch 0.37.0 で実測）。全アカウントが main の版に合えば、版はそろっている（会話が installed_plugins.json を手で見なくて済む）。
2. herdr に開いている Claude Code の会話のうち、部署と窓口の会話（場所の git の設定に company.role が在る物）にだけ
   `/reload-plugins` を打つ（ターンの途中の会話と、入力フィールドに字が入っている会話は飛ばす）。打つ所と決まりの訳は隣の spread_talks.py。
   その後に、配る先の全アカウントのプラグインの置き場から、どの会話も使っていない古い版を消す（前の版の印から 1 時間を超え、
   いま読んでいる会話もプロセスも無い版だけ。Linux だけ）。消す決まりと訳は隣の spread_prune.py。消せなかった版は失敗に数える。
3. その人だけの除外はローカルの設定の `skip`（herdr の作業場の名前の並び）と `no_install`（入れないプラグインの名前の並び）に置く。持ち主の値を配布物に書かない。
4. 外のツールの形が変わったら、何も更新せずに「配った」と出さず、失敗に数える: `claude plugin list --json` の物に id か scope が無い・
   この marketplace のプラグインが user の scope に 0 件・herdr のペインに claude の会話が 0 個・herdr の知らない状態（spread_talks.KNOWN_STATUS の外）。
   そのため、配る先のアカウントには、この marketplace のプラグインを 1 つ以上入れておく（0 件のアカウントは毎回失敗に数える。
   形が変わって id が読めないときと見分けが付かないため）。試験は実物から採った見本（tests/fixtures/spread-plugins/）で回す。

使い方: python3 scripts/spread-plugins.py < 入力の JSON（省けば {}）
終了の値: 0 = 配った（飛ばした会話は数えない）/ 1 = 失敗が在る（失敗の行を出力の終わりに並べ直す）/ 2 = 入力か設定が読めない
"""

import json
import os
import pathlib
import subprocess
import sys
import tomllib

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
# 会話に /reload-plugins を打つ所（すること 2）は隣の spread_talks.py。試験は importlib でこのファイルを読むので、隣を探せるようにする
sys.path.insert(0, str(ROOT / "scripts"))
import spread_prune  # noqa: E402
import spread_talks  # noqa: E402

DISPATCH_CONFIG = "~/.config/works-dispatch/dispatch.toml"   # works-dispatch の設定の既定の場所（WORKS_DISPATCH_CONFIG で替わる）
LOCAL = "~/.config/claude-plugins/spread.toml"             # その人だけの配る先の足しと除外


def run(argv, env=None):
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def marketplace_name(root=ROOT):
    return json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["name"]


def read_toml(path):
    p = pathlib.Path(os.path.expanduser(path))
    return tomllib.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def listed(table, key, kind, where):
    """設定の表の key の並び。並びでないか、kind でない物が混ざれば ValueError（黙って飛ばすと、配る先や除外が知らずに減る）。"""
    got = table.get(key, [])
    if not isinstance(got, list) or not all(isinstance(x, kind) for x in got):
        raise ValueError(f"{where} の {key} が {kind.__name__} の並びでない")
    return got


def accounts(env=os.environ, local=LOCAL):
    """配る先のアカウントの並び [(名前, 設定のフォルダか None)]。works-dispatch の設定の物にローカルの設定の物を足し、
    同じ設定のフォルダは先の 1 つだけ残す。works-dispatch の設定が無いか accounts が空なら、既定の 1 つから始める。"""
    path = env.get("WORKS_DISPATCH_CONFIG") or DISPATCH_CONFIG
    raw = listed(read_toml(path), "accounts", dict, path) or [{"name": "default"}]
    out, seen = [], set()
    for a in raw + listed(read_toml(local), "accounts", dict, local):
        if not all(isinstance(a.get(k, ""), str) for k in ("name", "config_dir")):
            raise ValueError(f"accounts の name・config_dir が文字列でない: {a}")
        d = a.get("config_dir")
        key = os.path.realpath(os.path.expanduser(d)) if d else None
        if key not in seen:
            seen.add(key)
            name = a.get("name") or "?"
            # 名前は結果を数える鍵（配り直す先・入った物の照合）。設定のフォルダの違う同じ名前を 1 つに数えると、片方の入った物で
            # もう片方の入っていない物が隠れるので、設定のフォルダを添えて分ける
            if name in {n for n, _ in out}:
                name = f"{name}（{d}）"
            out.append((name, d))
    return out


def step(account, kind, text, failed):
    """1 つの手の結果。成否と種類はフィールドで持ち、text は人に見せるだけ（後で text を読んで分岐しない）。
    kind は marketplace-update・mend・list・offered・left・install・update・version・main・talk・reload・prune のどれか。
    left（入っているが clone の一覧に無いので update しなかった物）だけは、その id を id のフィールドに持つ。"""
    return {"account": account, "kind": kind, "text": text, "failed": failed}


def claude_env(config_dir, env=os.environ):
    out = {k: v for k, v in env.items() if k != "CLAUDE_CONFIG_DIR"}
    if config_dir:
        out["CLAUDE_CONFIG_DIR"] = os.path.expanduser(config_dir)
    return out


def clone_location(market, env, runner=run):
    """その設定のフォルダの marketplace の clone の置き場（読めなければ None）。"""
    code, out = runner(["claude", "plugin", "marketplace", "list", "--json"], env)
    try:
        loc = next((m.get("installLocation") for m in json.loads(out) if isinstance(m, dict) and m.get("name") == market),
                   None) if code == 0 else None
    except (ValueError, TypeError):
        return None
    return loc if isinstance(loc, str) and loc else None


def mend_clone(name, market, env, dry, runner=run):
    """その設定のフォルダの marketplace の clone で、作業ツリーから消えた tracked のファイルを index から戻す。step の並び。
    clone のやり直しが途中で切れると、作業ツリーが欠けたまま marketplace update は済になり、その後の plugin update は
    欠けた写しを入れるか（plugin.json の無い写しは版でなく commit の名前の版で入る）「destination is empty after copy」で
    失敗する（2026-10-17 に p2 で実測）。marketplace update は欠けを戻さないので、ここで戻す。clone の置き場そのものが
    無いときは戻さずに進む（plugin.json の無い写しと main より古い版は、入った写しの検査と版の照合が失敗に数える）。"""
    loc = clone_location(market, env, runner)
    if not loc:
        return []   # 戻せないときも、入った写しの検査（update_account）が欠けを失敗に数える
    code, out = runner(["git", "-C", loc, "ls-files", "--deleted"])
    if code != 0 and not pathlib.Path(loc).is_dir():
        # 同じ設定のフォルダの別の会話が marketplace を取り直している間は、clone の置き場がいったん消える（2026-10-19 に p1 で実測。
        # 後で見ると取り直した clone が在った）。確かめる物が無いので失敗に数えず、入った写しの plugin.json と版の検査に任せる
        return [step(name, "mend", f"{name}: marketplace の clone が無いので欠けを確かめずに進む（別の会話が取り直している間か）", False)]
    if code != 0:
        return [step(name, "mend", f"{name}: marketplace の clone の欠けを確かめられない 失敗（{out.strip()[:200]}）", True)]
    gone = out.splitlines()
    if not gone:
        return []
    what = f"{name}: marketplace の clone の作業ツリーに {len(gone)} 個のファイルが無いので戻す"
    if dry:
        return [step(name, "mend", what + "（空打ち）", False)]
    code, out = runner(["git", "-C", loc, "checkout", "--", "."])
    return [step(name, "mend", what + (" 済" if code == 0 else f" 失敗（{out.strip()[:200]}）"), code != 0)]


SHA_LEN = 12   # version の無いプラグインの版にする commit の SHA の長さ（Claude Code の決まり。docstring の 1）


def expected_versions(market, root=ROOT, runner=run):
    """(main の {id: 版の集まり}, 読めなかったときの行か None, fetch が済んだか)。main は origin/main で、先に fetch する（fetch が切れても
    ローカルの origin/main で照合する。--land の push の後ならローカルの origin/main も入れた commit を指す）。全アカウントに配った後に呼ぶ。
    版の集まりは、plugin.json に version が在ればその 1 つ、無ければ origin/main の SHA とフォルダを最後に触った commit の SHA の頭 12 字。"""
    fetched = runner(["git", "-C", str(root), "fetch", "--quiet", "origin", "main"])[0] == 0
    def git(*argv):
        code, out = runner(["git", "-C", str(root), *argv])
        if code != 0:
            raise ValueError(out.strip()[:200])
        return out
    def sha(*argv):
        got = git(*argv).strip()
        if len(got) < SHA_LEN:
            raise ValueError(f"commit の SHA を読めない（git {' '.join(argv)}）")
        return got[:SHA_LEN]
    try:
        out = {}
        head = None
        for p in json.loads(git("show", "origin/main:.claude-plugin/marketplace.json")).get("plugins", []):
            src = p.get("source")
            # ほかのリポジトリを指す項目（source が object）は版を照合しない（docstring の 1）
            if isinstance(src, str) and src.startswith("./"):
                version = json.loads(git("show", f"origin/main:{src[2:]}/.claude-plugin/plugin.json")).get("version")
                if version is None:
                    head = head or sha("rev-parse", "origin/main")
                    out[f"{p['name']}@{market}"] = {head, sha("log", "-1", "--format=%H", "origin/main", "--", src[2:])}
                else:
                    out[f"{p['name']}@{market}"] = {version}
        return out, None, fetched
    except (ValueError, TypeError, KeyError, AttributeError) as e:   # 受ける形は offered と同じ（plugins が null・項目が文字列などの TypeError も読めないに数える）
        return {}, f"main の版を読めない（{e}）", fetched


def offered(name, market, env, runner=run):
    """(marketplace の clone に載っているプラグインの名前の並び, 行か None)。行は (失敗か, 文)。clone の置き場が無いとき
    （別の会話が取り直している間。mend_clone と同じ）は失敗に数えず、配った後に main の一覧と照合する（main の照合の側）。載っている物の形が違えば失敗に数える
    （黙って入れずに「配った」と出さない）。"""
    loc = clone_location(market, env, runner)
    if not loc:
        # 置き場を読めないのは marketplace list が落ちたか形が変わったときで、取り直しの間（置き場は返るが無い）と違う。
        # 失敗に数えないと、入れていない物を後で見る口が無く「配った」と出る（mend_clone の側は入った写しの検査が拾う）
        return [], (True, f"{name}: marketplace の clone の置き場を読めない 失敗（claude plugin marketplace list --json）")
    code, out = runner(["git", "-C", loc, "show", "HEAD:.claude-plugin/marketplace.json"])
    if code != 0:
        if not pathlib.Path(loc).is_dir():
            return [], (False, f"{name}: marketplace の clone が無いので、入っていないプラグインを確かめずに進む（別の会話が取り直している間か）")
        return [], (True, f"{name}: marketplace の clone の一覧を読めない 失敗（{out.strip()[:200]}）")
    try:
        names = [p["name"] for p in json.loads(out).get("plugins")]
        if not all(isinstance(n, str) for n in names):
            raise TypeError("name が文字列でない")
        if not names:
            # 空の一覧で入っている物を全部「外れた」と見て、何も update せずに「配った」と出さない
            raise ValueError("plugins が空")
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        return [], (True, f"{name}: marketplace の clone の一覧の形が違う 失敗（{type(e).__name__}: {e}）")
    return names, None


def installed_ids(name, market, env, runner=run):
    """(入っているこの marketplace のプラグインの {id: (入った場所, 版)}, 読めなかったときの行か None)。user の scope の物だけ。"""
    code, out = runner(["claude", "plugin", "list", "--json"], env)
    try:
        got = json.loads(out) if code == 0 else None
    except ValueError:
        got = None
    if not isinstance(got, list):
        return {}, f"{name}: 入っているプラグインを読めない（{out.strip()[:200]}）"
    # 使うフィールドが消えた・名前が変わったときに、何も更新せず「配った」と出さない（Claude Code の版で形が変わりうる）
    # scope が消えたときに全部を user と見て、project の scope の物まで更新しない
    shapeless = [p for p in got if not (isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("scope"), str))]
    if shapeless:
        return {}, f"{name}: claude plugin list --json の {len(shapeless)} 件に id か scope が無い（形が変わったか: {json.dumps(shapeless[0], ensure_ascii=False)[:200]}）"
    ids = {p["id"]: (p.get("installPath"), p.get("version")) for p in got if p["id"].endswith("@" + market)
           and p["scope"] == "user"}
    if not ids:
        # 配る先のアカウントには、この marketplace のプラグインが入っているはず。0 件は形の変化か、入れ損ねたアカウント
        return {}, f"{name}: この marketplace（{market}）のプラグインが user の scope に 1 つも無い（claude plugin list --json の id・scope の形が変わったか、入っていない）"
    return ids, None


def update_marketplace(name, market, env, dry, runner=run):
    """`claude plugin marketplace update` を打つ（落ちたら 1 回だけ打ち直す）。step の 1 つ。"""
    argv = ["claude", "plugin", "marketplace", "update", market]
    if dry:
        return step(name, "marketplace-update", f"{name}: {' '.join(argv)}（空打ち）", False)
    code, out = runner(argv, env)
    if code != 0:
        # 同じ設定のフォルダの別の会話が同じ時に marketplace を取り直すと、clone の置き場（<名前>..clone）がぶつかって
        # 落ちる（shallow.lock が在る・index を書けない。2026-10-17 に main で実測し、打ち直すと通った）。1 回だけ打ち直す
        code, out = runner(argv, env)
    return step(name, "marketplace-update", f"{name}: {' '.join(argv)} " + ("済" if code == 0 else f"失敗（{out.strip()[:200]}）"),
                code != 0)


def plan_installs(name, market, env, ids, keep_out, runner=run):
    """入っている物（ids）を読めた後に、入れる物と update しない物を決める。(step の並び, 入れる id の並び, 外れた id の集まり)。"""
    names, line = offered(name, market, env, runner)
    if line:
        # 確かめずに進んだ（失敗でない）行は offered の種類にし、配った後に main の一覧で入っていない物を照合する
        return [step(name, "install" if line[0] else "offered", line[1], line[0])], [], set()
    # marketplace から外したプラグイン（一覧に無い物）は update すると「Plugin not found」で落ちる（2026-12-06 に
    # graphloops を外した後、全アカウントで実測）。外した物は marketplace.json の renames に null で載せ、Claude Code が
    # 次の会話の始まりに設定から外す（https://code.claude.com/docs/en/plugins/host-marketplace.md#migrate-users-with-a-renames-map ）。
    # ここでは update も uninstall もせず、外れたことを失敗でない行で出す。一覧を読めなかった回は全部を update する
    gone = {i for i in ids if i.rsplit("@", 1)[0] not in names}
    # 入っている物には違いないので、id を持たせて reconcile の照合で入った物に数える（数えないと、更新の落ちた clone に
    # 無いだけで main に在る物を「入っていない」と失敗に数える。CI の run 47600938709 で落ちた）
    steps = [dict(step(name, "left", f"{name}: {i} は marketplace の一覧から外れたので update しない", False), id=i)
             for i in sorted(gone)]
    return steps, sorted({f"{n}@{market}" for n in names if n not in keep_out and f"{n}@{market}" not in ids}), gone


def fire(name, verb, targets, env, dry, runner=run):
    """targets の id ごとに `claude plugin <verb>`（install か update）を打つ。(step の並び〔空打ちと失敗〕, 0 で終わった [(verb, id)])。"""
    steps, done = [], []
    for i in targets:
        argv = ["claude", "plugin", verb, i]
        if dry:
            steps.append(step(name, verb, f"{name}: {' '.join(argv)}（空打ち）", False))
            continue
        code, out = runner(argv, env)
        if code != 0:
            steps.append(step(name, verb, f"{name}: {' '.join(argv)} 失敗（{out.strip()[:200]}）", True))
        else:
            done.append((verb, i))
    return steps, done


def check_copies(name, market, env, done, runner=run):
    """0 で終わった install・update の入った写しを確かめる。(step の並び, 写しの揃った [(名前, id, 版, 打ったコマンド)])。
    入った写しに .claude-plugin/plugin.json が無ければ失敗に数える（欠けた写しを済と数えない）。"""
    if not done:
        return [], []
    after, err = installed_ids(name, market, env, runner)
    steps, whole = [], []
    for verb, i in done:
        head = f"{name}: claude plugin {verb} {i} "
        where, version = after.get(i, (None, None))
        if err:
            steps.append(step(name, verb, head + f"失敗（入った写しを確かめられない: {err}）", True))
        elif not where or not (pathlib.Path(where) / ".claude-plugin" / "plugin.json").is_file():
            steps.append(step(name, verb, head + f"失敗（入った写しに .claude-plugin/plugin.json が無い: {where}）", True))
        else:
            whole.append((name, i, version, verb))
    return steps, whole


def update_account(name, config_dir, market, dry, runner=run, keep_out=()):
    """1 つのアカウントの marketplace とプラグインを更新し、marketplace に載っているのに入っていない物（keep_out の名前を除く）を
    入れる。(step の並び, 写しの揃った [(名前, id, 版, 打ったコマンド〔update か install〕)])。版は check_versions が照合する。"""
    env = claude_env(config_dir)
    steps = [update_marketplace(name, market, env, dry, runner)] + mend_clone(name, market, env, dry, runner)
    ids, err = installed_ids(name, market, env, runner)
    if err:
        # 入っている物を読めないときに入れると、全部を入れ直してしまうので、読めたときだけ入れる
        steps.append(step(name, "list", err, True))
        installs, gone = [], set()
    else:
        got, installs, gone = plan_installs(name, market, env, ids, keep_out, runner)
        steps += got
    done = []
    for verb, targets in (("install", installs), ("update", sorted(set(ids) - gone))):
        got, ok = fire(name, verb, targets, env, dry, runner)
        steps += got
        done += ok
    got, whole = check_copies(name, market, env, done, runner)
    return steps + got, whole


def drifted(whole, want):
    """写しの揃ったプラグインのうち、版が main の {id: 版の集まり} とそろわない物の在るアカウントの名前の集まり（main に無いプラグインは見ない）。"""
    return {n for n, i, v, _ in whole if i in want and v not in want[i]}


def check_versions(whole, want):
    """写しの揃ったプラグインの版を main の {id: 版の集まり} と照合する。step の並び。「済」と出すのは版が main と同じときだけ
    （古い版を済と数えない）。main に無いプラグイン（marketplace から外した物）は版を照合しない。"""
    steps = []
    for name, i, version, verb in whole:
        head = f"{name}: claude plugin {verb} {i} "
        if i in want and version not in want[i]:
            main = " か ".join(sorted(map(str, want[i])))
            steps.append(step(name, "version", head + f"失敗（版が main とそろわない: 入った版 {version}・main {main}）", True))
        else:
            steps.append(step(name, "version", head + f"済（{version}）", False))
    return steps


def reconcile(steps, whole, want, fetched, keep_out):
    """版を main（want）と照合できた後に、アカウントごとに main の全部が入ったかを見る（steps を書き換え、行を足す）。
    marketplace の更新か clone の確かめが抜けたアカウントで main に在る物が入っていなければ失敗の行を足し、入った版が main と
    そろったアカウント（fetch が済んだ回だけ）は marketplace の更新の失敗を数えない。"""
    # 打ち直しても marketplace の更新が落ちたアカウントでも、入った版が全部 main と同じなら目的は果たしている。同じ設定のフォルダの
    # 別の会話が clone を取り直している間は打ち直しもぶつかって落ち、その会話の取り直しで版はそろう（2026-10-17 に main で実測）
    # main に在って入れない物（no_install）を除き、main の全部が入ったアカウントだけを数える。更新の落ちた clone は main で
    # 足したプラグインを載せないので、入れる手も失敗も出ず、入った物だけを見ると「配った」と出ていた
    # clone が無くて入っていない物を確かめずに進んだアカウント（offered）も、main の一覧で照合する（照合しないと、main で
    # 足したプラグインを入れないまま「配った」と出て、次に main へ入れるまで入らない）
    even = {n for n, i, *_ in whole if i in want} - drifted(whole, want)
    blind = {s["account"] for s in steps if s["kind"] == "offered"}
    for n in sorted(even | blind):
        fell = [s for s in steps if s["account"] == n and s["kind"] == "marketplace-update" and s["failed"]]
        have = {i for m, i, *_ in whole if m == n} | {s["id"] for s in steps if s["account"] == n and s["kind"] == "left"}
        miss = sorted(i for i in want if i not in have and i.rsplit("@", 1)[0] not in keep_out)
        if miss and (fell or n in blind):
            why = "marketplace の更新が落ち" if fell else "marketplace の clone が無く"
            steps.append(step(n, "install", f"{n}: {why}、main に在る {'・'.join(miss)} が入っていない", not fell))
            continue
        # fetch が落ちたならローカルの origin/main は古いかもしれず、そろったとは言えないので許さない
        if n not in even or not fetched:
            continue
        for s in fell:
            s["failed"] = False
        if fell:
            steps.append(step(n, "marketplace-update",
                              f"{n}: marketplace の更新は落ちたが、入った版は main とそろったので失敗に数えない", False))


def read_settings(stdin, env, local):
    """(空打ちか, marketplace の名前, 配る先のアカウント, 除く作業場, 入れないプラグイン)。読めなければ例外。"""
    value = json.loads(stdin.read() or "{}")
    if not isinstance(value, dict):
        raise ValueError("JSON の物で無い")
    dry = bool(value.get("dry_run"))
    market = marketplace_name()
    accs, mine = accounts(env, local), read_toml(local)
    return dry, market, accs, listed(mine, "skip", str, local), listed(mine, "no_install", str, local)


def spread(accs, market, dry, runner, keep_out, only=None):
    """accs のうち only（None なら全部）のアカウントに配る。(step の並び, 写しの揃った物の並び)。"""
    steps, whole = [], []
    for name, config_dir in accs:
        if only is None or name in only:
            got, ok = update_account(name, config_dir, market, dry, runner, keep_out)
            steps.extend(got)
            whole.extend(ok)
    return steps, whole


def to_respread(steps, whole, want, err):
    """配り直すアカウントの名前の集まり: 版のずれたアカウントと plugin update か install の落ちたアカウント。"""
    stale = drifted(whole, want) if not err else set()
    return stale | {s["account"] for s in steps if s["kind"] in ("update", "install") and s["failed"]}


def spread_and_check(accs, market, dry, runner, keep_out):
    """全アカウントに配り、要るアカウントだけ 1 回配り直し、版を main と照合する。step の並び。"""
    steps, whole = spread(accs, market, dry, runner, keep_out)
    # main は配った後に読む（配る間に main へ入った版を、入った版が新しいのにそろわないと数えないため）
    want, err, fetched = expected_versions(market, runner=runner) if whole else ({}, None, True)
    # 配る間に main が進むと、先に配ったアカウントは前の版のまま残る（2026-10-17 に works-dispatch 0.37.0 で実測）。同じ設定の
    # フォルダの別の会話が marketplace の clone を取り直している間は、plugin update が「Plugin source not found」で落ちる
    # （2026-10-20 に p3 で実測。後で見ると取り直した clone が在った）。版のずれたアカウントと plugin update か install の落ちたアカウント
    # だけ 1 回配り直し、main を読み直して照合する（配り直すアカウントは、1 回目の失敗を数えず配り直しの結果で数える）
    again = to_respread(steps, whole, want, err)
    if again:
        for s in steps:
            if s["account"] in again and s["failed"]:
                s["failed"] = False
                s["text"] += "（配り直す）"
        got, ok = spread(accs, market, dry, runner, keep_out, again)
        steps += got
        whole = [w for w in whole if w[0] not in again] + ok
        if whole:
            want, err, fetched = expected_versions(market, runner=runner)
    if not whole:
        return steps
    if err:
        steps.append(step(None, "main", err, True))
    steps += check_versions(whole, want)
    if not err:
        reconcile(steps, whole, want, fetched, keep_out)
    return steps


def main(stdin=sys.stdin, runner=run, env=os.environ, local=LOCAL, herdr_run=None, prune=spread_prune.prune):
    try:
        dry, market, accs, skip, keep_out = read_settings(stdin, env, local)
    except (OSError, ValueError, KeyError, tomllib.TOMLDecodeError) as e:
        print(f"止めた: 入力か設定を読めない（{e}）")
        return 2
    steps = spread_and_check(accs, market, dry, runner, keep_out)
    steps += [dict(t, account=None) for t in spread_talks.reload_talks(skip, dry, runner, herdr_run)]
    # 読み直しを打った後に片付ける（読み直した会話の前の版は、この回か次の回に消える）
    steps += prune(accs, dry)
    bad = [s["text"] for s in steps if s["failed"]]
    # 失敗の行は終わりに並べ直す（works-dispatch が作業に回すタスクには出力の終わりしか載らない）
    print("\n".join([s["text"] for s in steps] + ([f"失敗 {len(bad)} 件:"] + [f"- {x}" for x in bad] if bad else ["配った"])))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
