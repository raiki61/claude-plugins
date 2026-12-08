"""/reflect の材料のうち、会話の作業フォルダのリポジトリの commit と、GitHub の動きを読む所（reflect.py から分けた。
分け方は attention/docs/code-layout.md）。git と gh は run を通して呼ぶ（試験はここの run を差し替える）。
"""

import collections
import json
import os
import re

import extcmd  # 外のコマンドを上限の秒つきで走らせる下回り（attention で共用）
import gitremote  # remote URL の読み方。/catchup と共用
import reflect_sessions  # 文の切り詰め（clip）
import transcript  # 記録の時刻の読み方。/what-am-i-doing と共用

COMMITS_PER_REPO = 60
EVENT_PAGES = 3          # GitHub の events は 1 ページ 100 件・300 件まで（4 ページ目は 422。2026-10-19 実測）
SEARCH_PAGES = 3         # events で期間の頭が切れたときに補う検索の API のページ数（1 ページ 100 件）
GIT_TIMEOUT_SEC = 20     # 外部コマンドを無制限に待たない（lib/vscode_view.py の CODE_TIMEOUT_SEC と同じ秒）


# ---- git と GitHub ----------------------------------------------------------------


def run(args, cwd=None, env=None):
    """外部コマンドの標準出力。失敗・時間切れ・ないコマンドは None（材料が減るだけで止まらない）。"""
    done = extcmd.run(args, cwd=cwd, env=env, timeout=GIT_TIMEOUT_SEC)
    return done.out if done.code == 0 else None


def run_json(args, env=None):
    """外部コマンドの標準出力を JSON として。失敗・JSON でないなら None。"""
    raw = run(args, env=env)
    try:
        return json.loads(raw) if raw is not None else None
    except ValueError:
        return None


def gh_env(login):
    """login のトークンを GH_TOKEN に入れた環境。トークンが取れなければ None（gh の今のアカウントのまま）。"""
    token = (run(["gh", "auth", "token", "--hostname", "github.com", "--user", login]) or "").strip()
    return {**os.environ, "GH_TOKEN": token} if token else None


def url_host(url):
    """remote URL の host（小文字）。host のない URL（ローカルの path・file://）は空。"""
    m = (re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)", url)
         or re.match(r"^(?:[^@/:]*@)?([^/:]+):(?!//)", url))
    return m.group(1).lower() if m else ""


def repo_label(top):
    """リポジトリの呼び名。origin の "owner/name"（読み方は lib/gitremote.py の repo_of）か、なければフォルダの名前。
    origin がローカルの path（host のない URL）なら origin のないものと同じに扱う——path の末尾 2 つは owner/name でない"""
    url = gitremote.origin_url(top)
    return (gitremote.repo_of(url) if url_host(url) else None) or os.path.basename(top)


GITHUB_HOSTS = ("github.com", "ssh.github.com", "www.github.com")


def on_github(top):
    """origin が github.com か。ほかの host（GitLab・GHE）の "owner/name" を github.com に問い合わせると、同じ名前の
    別の公開リポジトリを見て公開と答えてしまう。host は URL の host の部分で見る（path の中の github.com で当てない）。
    ssh の別名（github.com-仕事用 などの複数アカウントの書き方）は、名前の形と ssh -G の hostname で github.com に
    戻す——別名を github.com でないと読むと、自分の公開リポジトリの名前と番号を非公開として書かせない（実測）"""
    url = gitremote.origin_url(top)
    host = url_host(url)
    if not host or host in GITHUB_HOSTS or host.startswith("github.com-"):
        return bool(host)
    if url.lower().startswith(("http://", "https://", "git://")) or host.startswith("-"):
        return False
    conf = run(["ssh", "-G", host]) or ""
    real = next((ln.split(None, 1)[1].strip().lower() for ln in conf.splitlines()
                 if ln.lower().startswith("hostname ") and len(ln.split(None, 1)) == 2), "")
    return real in GITHUB_HOSTS


def local_repos(human, background=(), facets=()):
    """privacy の local: 会話の作業フォルダのリポジトリ [(呼び名, origin が github.com か, そこでの会話の文)]。会話の文は
    人の頼み・裏の claude -p の最初の頼み・/insights の会話の要約（facets）——どれも AI に渡るので、非公開のリポジトリ
    なら中の番号も書かせない。裏の claude -p だけが動いたリポジトリも入れる。origin のないリポジトリ（呼び名がフォルダの
    名前。ローカルの path の origin も）も入れる——privacy は名前を並べず（docs・notes などの一般の語を書けなくなる）、
    非公開として番号だけ集める。
    作業フォルダが消えた会話（main に入れた後に畳んだ worktree など）は、どのリポジトリか分からないので呼び名 "" に
    まとめ、非公開として番号を集める（外すより当て過ぎに倒す）"""
    summary = {f.get("session_id"): [v for k in ("brief_summary", "friction_detail", "underlying_goal")
                                     for v in [f.get(k)] if isinstance(v, str)] for f in facets}
    sessions = sorted((s for s in [*human, *background] if s.get("cwd")), key=lambda s: s["cwd"])
    tops, texts, seen, gone = {}, {}, {}, []
    for s in sessions:
        said = [*s.get("asks", []), s.get("first_prompt") or "", *summary.get(s.get("id"), [])]
        if s["cwd"] not in seen:
            seen[s["cwd"]] = git_root(s["cwd"])
        if seen[s["cwd"]]:
            common, top = seen[s["cwd"]]
            tops.setdefault(common, top)
            texts.setdefault(common, []).extend(said)
        elif not os.path.isdir(s["cwd"]):
            gone.extend(said)
    return [(repo_label(top), on_github(top), texts[common]) for common, top in tops.items()] + (
        [("", False, gone)] if gone else [])


def git_root(cwd):
    """作業フォルダのリポジトリの (共通の .git, ルート)。リポジトリでなければ None。"""
    if not cwd or not os.path.isdir(cwd):
        return None
    common = (run(["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"]) or "").strip()
    top = (run(["git", "-C", cwd, "rev-parse", "--show-toplevel"]) or "").strip()
    return (common, top) if common and top else None


def repo_tops(cwds):
    """作業フォルダから引いたリポジトリ（worktree は同じリポジトリにまとめる）。{共通の .git: 最初に見たルート}。"""
    repos = {}
    for root in map(git_root, cwds):
        if root:
            repos.setdefault(*root)
    return repos


def commits(cwds, start, end):
    """会話の作業フォルダから引いたリポジトリごとに、その user.email の期間の commit。

    二重に数えないための 3 つ（どれも 2026-10-16 の実測で数が膨らんだ）:
    - --all でなくローカルブランチとリモート追跡ブランチだけ。git subrepo などが持つ別の ref（refs/subrepo/…）は、取り込んだ先の
      他のリポジトリの commit を同じ author で抱えている
    - --first-parent。取り込み（subrepo pull・main の取り込み）で第 2 親から入った他所の commit を外す
    - 同じ origin の別の clone は 1 つのリポジトリにまとめ、同じ commit は 1 回だけ数える
    author は <email> の固定の文字で当てる——正規表現で読むと、grep.patternType の設定で + を含む noreply の email が
    何にも当たらず、囲みがないと bob@x が jimbob@x にも当たる"""
    by_label, seen = {}, set()
    for top in repo_tops(cwds).values():
        email = (run(["git", "-C", top, "config", "user.email"]) or "").strip()
        if not email:
            continue
        log = run(["git", "-C", top, "log", "--branches", "--remotes", "--first-parent", "--no-merges",
                   "-F", f"--author=<{email}>", f"--since={start.isoformat()}", f"--until={end.isoformat()}",
                   "--format=%H%x1f%aI%x1f%s", f"-n{COMMITS_PER_REPO}"]) or ""
        label = repo_label(top)
        for line in log.splitlines():
            if line.count("\x1f") != 2:
                continue
            sha, at, subject = line.split("\x1f")
            if sha in seen:
                continue
            seen.add(sha)
            by_label.setdefault(label, []).append({"sha": sha[:9], "at": at, "subject": subject})
    return [{"repo": k, "count": len(v), "commits": v[:COMMITS_PER_REPO]} for k, v in by_label.items()]


def gh_logins(unseen=None):
    """gh で使えるアカウントの login。読めなければ空で、unseen に訳を足す（渡されたときだけ）。"""
    unseen = [] if unseen is None else unseen
    raw = run(["gh", "auth", "status", "--json", "hosts"])
    logins = []
    if raw is None:
        unseen.append("GitHub の動き: gh auth status が失敗した（gh がないか、ログインしていない）。どのアカウントも読んでいない")
        return logins
    try:
        hosts = json.loads(raw).get("hosts") or {}
    except (ValueError, AttributeError) as e:
        unseen.append(f"GitHub の動き: gh auth status の出力を読めなかった（{type(e).__name__}）。どのアカウントも読んでいない")
        return logins
    for entry in hosts.get("github.com") or []:
        if entry.get("state") == "success" and entry.get("login") and entry["login"] not in logins:
            logins.append(entry["login"])
    return logins


def event_row(e):
    p = e.get("payload") or {}
    item = p.get("pull_request") or p.get("issue") or {}
    review = p.get("review") or {}
    return {"type": (e.get("type") or "").replace("Event", ""), "repo": (e.get("repo") or {}).get("name"),
            "action": p.get("action") or review.get("state"), "number": item.get("number"),
            "title": reflect_sessions.clip(item.get("title") or "", 120), "at": local(e.get("created_at")),
            "private": not e.get("public", False)}


def local(ts):
    t = transcript.timestamp(ts)
    return t.astimezone().isoformat(timespec="minutes") if t else ts


def github(start, end, unseen=None):
    """gh で使えるアカウントごとの、期間の動き。ページが読めなかったら、そのアカウントの残りのページは
    読まずに次のアカウントへ進み、unseen に訳を足す（空の結果と見分けが付くように）。"""
    unseen = [] if unseen is None else unseen
    out = []
    for login in gh_logins(unseen):
        env = gh_env(login)
        rows, oldest, full = [], None, True
        for page in range(1, EVENT_PAGES + 1):
            events = run_json(["gh", "api", f"/users/{login}/events?per_page=100&page={page}"], env=env)
            if not isinstance(events, list):
                unseen.append(f"GitHub の動き: {login} の {page} ページ目を読めなかった（gh api が失敗したか、形が違う）。"
                              "そこから先の動きは数えていない")
                full = False
                break
            for e in events:
                t = transcript.timestamp(e.get("created_at"))
                if t is None:
                    continue
                oldest = t if oldest is None or t < oldest else oldest
                if start <= t < end:
                    rows.append(event_row(e))
            if len(events) < 100 or (oldest and oldest < start):
                full = False
                break
        kinds = collections.Counter(r["type"] for r in rows)
        truncated = full and bool(oldest) and oldest >= start
        # all_events は非公開の名前・番号を集める privacy だけが読む（ページに出すのは先頭の 200 件。collect が消す）
        out.append({"login": login, "count": len(rows), "kinds": dict(kinds), "events": rows[:200], "all_events": rows,
                    "truncated": truncated, "from": local(oldest.isoformat()) if oldest else None,
                    "search": search(login, start, end, env, unseen) if truncated else None})
    return out


def search(login, start, end, env, unseen):
    """events が期間の頭まで届かなかったときの補い。期間に更新のあった、login が関わる PR・issue を検索の API で
    引く（events の 300 件は部署の push で 1 日ほどで埋まる。2026-10-19 実測）。更新の時刻は最後の 1 回だけなので、
    何をしたかまでは分からない。読めなかったら unseen に訳を足して None"""
    q = f"involves:{login} updated:{start.isoformat(timespec='seconds')}..{end.isoformat(timespec='seconds')}"
    items, total, incomplete = [], 0, False
    for page in range(1, SEARCH_PAGES + 1):
        got = run_json(["gh", "api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "sort=updated",
                        "-f", "per_page=100", "-f", f"page={page}"], env=env)
        if not isinstance(got, dict) or not isinstance(got.get("items"), list):
            unseen.append(f"GitHub の動き: {login} の検索（期間の頭の補い）の {page} ページ目を読めなかった"
                          "（gh api が失敗したか、形が違う）。そこから先は補っていない")
            if page == 1:
                return None
            break
        total, incomplete = int(got.get("total_count") or 0), incomplete or bool(got.get("incomplete_results"))
        for it in got["items"]:
            repo = (it.get("repository_url") or "").split("/repos/", 1)[-1] or None
            items.append({"kind": "pr" if it.get("pull_request") is not None else "issue", "repo": repo,
                          "number": it.get("number"), "title": reflect_sessions.clip(it.get("title") or "", 120),
                          "state": it.get("state"), "at": local(it.get("updated_at"))})
        if len(got["items"]) < 100:
            break
    return {"total": total, "items": items, "incomplete": incomplete}


def github_notes(rows):
    """GitHub の動きの見た範囲の注記。events が期間の頭まで届かなかったアカウントごとに 1 行"""
    notes = []
    for g in rows:
        if not g.get("truncated"):
            continue
        line = (f"GitHub の動き: {g['login']} の出来事は {(g.get('from') or '?').replace('T', ' ')[:16]} からしかない"
                f"（GitHub が返すのは新しい {EVENT_PAGES * 100} 件まで）")
        found = g.get("search")
        if found:
            line += (f"。期間に更新のあった、{g['login']} が関わる PR・issue を検索で {len(found['items'])} 件補った"
                     f"（全 {found['total']} 件{'・検索が途中で切れた' if found['incomplete'] else ''}）")
        notes.append(line)
    return notes
