#!/usr/bin/env python3
"""/my-turn の PR の先頭への追いつき（--sync）と、/check-world の依頼の行が読む PR の差分の下ごしらえ。

使い方:
  my-turn-prep.py --sync <PR 番号>          PR のブランチに居て遅れているだけなら、PR の先頭へ fast-forward する
  my-turn-prep.py <PR 番号>                 PR の範囲（base..HEAD）を決め、差分のファイルを書いて JSON 1 つで返す

PR の作業場（cwd）で打つ。判定はしない。差分の下ごしらえ（prep）は steps-prep.py がファイルのパスで読み込んで使う
（attention/docs/code-layout.md の「今ある例外」）。終了の値は、続けてよいとき 0、止めるとき 1（`ok: false`）、使い方の誤りは 2。
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import localgit  # noqa: E402 — ローカルの git の部品（has_commit）を /what-am-i-doing と共用
import my_turn_base  # noqa: E402 — 取り込み先が書き換わった PR の範囲の始まり
import my_turn_git  # noqa: E402 — git の呼び口と差分のファイル（steps-prep.py もこれを通して使う）

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def emit(obj, code):
    print(json.dumps(obj, ensure_ascii=False))
    return code


def stop_obj(code, message):
    return {"ok": False, "stop": code, "message": message}


def pr_remote(repo_name):
    """(PR のリポジトリを指す remote の名, 見つかったか)。fork の作業場では origin が自分の fork を指すので、
    URL で探す。見つからなければ origin（見つからなかったことは prep の remoteMatched で報告に出る）。"""
    rc, out = my_turn_git.git("remote", "-v")
    pat = re.compile(r"[/:]%s(?:\.git)?/?$" % re.escape(repo_name), re.I)
    names = []
    for line in out.splitlines() if rc == 0 else []:
        f = line.split()
        if len(f) >= 3 and f[2] == "(fetch)" and pat.search(f[1]) and f[0] not in names:
            names.append(f[0])
    if not names:
        return "origin", False
    return ("origin" if "origin" in names else names[0]), True


def repo_of_remote(remote):
    """branch.<名>.remote の値（remote の名か URL）が指すリポジトリの "owner/name"（小文字）。読めなければ None。"""
    url = remote
    if not re.search(r"[/:\\]", remote):
        rc, out = my_turn_git.git("remote", "get-url", remote)
        url = out.strip() if rc == 0 else ""
    m = re.search(r"[/:\\]([^/:\\]+)[/\\]([^/\\]+?)(?:\.git)?[/\\]?$", url)
    return ("%s/%s" % (m.group(1), m.group(2))).lower() if m else None


def is_pr_branch(cur, pr, info, repo_name):
    """今のブランチ cur が PR の head のブランチか。追跡先が PR の head を指すか（gh pr checkout・/catchup が作る形:
    同じリポジトリの refs/heads/<head>、fork の URL の refs/heads/<head>、base の refs/pull/N/head）、同じリポジトリの
    PR で名前が head と同じなら、そう見る。fork の PR は名前だけでは見ない（fork の head が main のような名前で来ると、
    base 側のローカルの main を PR の先頭へ進めてしまう）。"""
    head_ref = info.get("headRefName") or ""
    owner = (info.get("headRepositoryOwner") or {}).get("login") or ""
    name = (info.get("headRepository") or {}).get("name") or ""
    rc, merge = my_turn_git.git("config", "--get", "branch.%s.merge" % cur)
    rc2, remote = my_turn_git.git("config", "--get", "branch.%s.remote" % cur)
    merge, remote = (merge.strip() if rc == 0 else ""), (remote.strip() if rc2 == 0 else "")
    if remote:
        at = repo_of_remote(remote)
        if merge == "refs/pull/%d/head" % pr and at == repo_name.lower():
            return True
        if head_ref and merge == "refs/heads/" + head_ref and owner and name and at == ("%s/%s" % (owner, name)).lower():
            return True
    return not info.get("isCrossRepository") and bool(head_ref) and cur == head_ref


def sync(pr):
    """PR のブランチに居てローカルが遅れているだけなら、PR の先頭まで fast-forward する（/my-turn の手順 2）。
    進めるのは、PR のブランチに居て・追跡ファイルに未コミットの変更がなく・ローカルの先頭が PR の先頭の祖先のときだけ。
    それ以外は動かさずに止まる（別のブランチ・detached は /catchup で移る。ローカルのブランチが先に進んでいる・分かれているときは、
    どちらを残すかを人が決める）。git pull --ff-only でなく PR の先頭の commit へ merge --ff-only するのは、追跡先の
    設定のないブランチでも、追跡先が PR の head と別の所を指していても、行き先を PR の先頭に決めるため。"""
    info, head_oid, repo_name = _sync_pr_view(pr)
    old = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if old == head_oid:
        return {"ok": True, "synced": False, "head": old}
    cur = _sync_require_pr_branch(pr, info, repo_name)
    dirty = [ln for ln in my_turn_git.must_git("status", "--porcelain", "--untracked-files=no").splitlines() if ln.strip()]
    if dirty:
        raise my_turn_git.Stop("dirty", "追跡ファイルに未コミットの変更が %d 件あるので、PR の先頭へ更新しません。自分の編集か確かめ、"
                   "commit か stash してから呼び直してください" % len(dirty))
    _sync_fetch_head(pr, head_oid, repo_name)
    _sync_require_fast_forward(old, head_oid, cur)
    # 書く操作は timeout で殺さない（途中で殺すと書きかけの木と index.lock が残る）
    git_rc = my_turn_git.run(["git", "merge", "--ff-only", "-q", head_oid], timeout=None)[0]
    new = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if new != head_oid:
        raise my_turn_git.Stop("ff-failed", "git merge --ff-only %s が通りませんでした（終了の値 %s。未追跡のファイルが上書きされる、など）。"
                   "手で打って訳を見てください" % (head_oid[:7], git_rc))
    count = my_turn_git.must_git("rev-list", "--count", "%s..%s" % (old, new)).strip()
    return {"ok": True, "synced": True, "branch": cur, "from": old, "head": new, "commits": int(count)}


def _sync_pr_view(pr):
    """gh pr view で PR の先頭の commit とリポジトリ名を読む。読めなければ Stop。(info, head_oid, repo_name)。"""
    rc, out = my_turn_git.run(["gh", "pr", "view", str(pr), "--json",
                   "headRefOid,headRefName,isCrossRepository,headRepository,headRepositoryOwner,url"], timeout=60)
    try:
        info = json.loads(out)
        head_oid, url = info["headRefOid"], info["url"]
        m = re.match(r"https?://[^/]+/([^/]+/[^/]+)/pull/\d+", url)
        if rc != 0 or not (head_oid and m):
            raise ValueError
        repo_name = m.group(1)
    except (ValueError, KeyError, TypeError):
        raise my_turn_git.Stop("gh-failed", "gh pr view %s が失敗したか、読めない答えでした。gh auth status と PR の番号を確かめてください" % pr)
    return info, head_oid, repo_name


def _sync_require_pr_branch(pr, info, repo_name):
    """今のブランチが PR のブランチでなければ Stop。PR のブランチなら、その名前を返す。"""
    rc, cur = my_turn_git.git("symbolic-ref", "--short", "-q", "HEAD")
    cur = cur.strip() if rc == 0 else ""
    if not cur or not is_pr_branch(cur, pr, info, repo_name):
        where = "ブランチ %s" % cur if cur else "detached HEAD"
        raise my_turn_git.Stop("not-pr-branch", "ローカルは %s で、PR #%s のブランチ（%s）ではありません。/catchup %s で PR のブランチへ切り替えてから呼び直してください"
                   % (where, pr, info.get("headRefName") or "?", pr))
    return cur


def _sync_fetch_head(pr, head_oid, repo_name):
    """PR の先頭の commit がローカルになければ fetch する。それでもなければ Stop。"""
    if localgit.has_commit(head_oid):
        return
    remote, _ = pr_remote(repo_name)
    my_turn_git.git("fetch", "--no-tags", remote, "refs/pull/%s/head" % pr)
    if not localgit.has_commit(head_oid):
        raise my_turn_git.Stop("fetch-failed", "PR の先頭の commit %s を %s から取れませんでした。ネットワークと %s の設定を確かめてください"
                   % (head_oid[:7], remote, remote))


def _sync_require_fast_forward(old, head_oid, cur):
    """ローカルの先頭が PR の先頭の祖先でなければ Stop（先に進んでいる・分かれている）。"""
    if my_turn_git.git("merge-base", "--is-ancestor", old, head_oid)[0] == 0:
        return
    if my_turn_git.git("merge-base", "--is-ancestor", head_oid, old)[0] == 0:
        raise my_turn_git.Stop("ahead", "ローカルの %s は PR の先頭より先に進んでいます（push していない commit がある）。push してから呼び直してください" % cur)
    raise my_turn_git.Stop("diverged", "ローカルの %s と PR の先頭が分かれています（ローカルにだけある commit と、PR にだけある commit が両方ある。"
               "force push の後など）。どちらを残すかを決めて揃えてから呼び直してください" % cur)


def prep(pr):
    """PR の範囲（base..HEAD）を決め、段が読む差分のファイルを書く（/check-world の依頼の行の下ごしらえ）。"""
    head_oid, base_ref, repo_name = _pr_view(pr)
    remote, remote_matched = pr_remote(repo_name)
    head, base, base_note, commits = _pr_range(pr, remote, base_ref, head_oid)
    record_dir = _record_dir()
    # 差分のファイルの名前の印は 7 字。段が打つ git show の印（base7）は、大きいリポジトリでも曖昧にならない長さにする
    head7 = head[:7]
    base7 = my_turn_git.must_git("rev-parse", "--short=7", base).strip()
    diff_path = os.path.join(record_dir, "%s..%s.diff" % (base[:7], head7))
    changed, excluded, stat = my_turn_git.write_diff(diff_path, base, head, base[:7], head7)
    stat_lines = stat.strip().splitlines()
    return {
        "ok": True, "pr": pr, "repo": repo_name, "baseRef": base_ref, "remote": remote, "remoteMatched": remote_matched,
        "base": base, "baseNote": base_note, "head": head, "base7": base7, "head7": head7,
        "recordDir": record_dir, "diff": diff_path, "stat": stat_lines[-1] if stat_lines else "",
        "commits": commits, "changed": changed, "excluded": excluded,
    }


def _record_dir():
    """差分のファイルの置き場（git の共通のフォルダの下。commit されない）。"""
    common = my_turn_git.must_git("rev-parse", "--git-common-dir").strip()
    record_dir = os.path.join(os.path.realpath(common), "attention", "my-turn")
    os.makedirs(record_dir, exist_ok=True)
    return record_dir


def _pr_view(pr):
    """gh pr view で PR の先頭・base のブランチ・owner/name を引く。"""
    rc, out = my_turn_git.run(["gh", "pr", "view", str(pr), "--json", "headRefOid,baseRefName,url"], timeout=60)
    try:
        info = json.loads(out)
        head_oid, base_ref, url = info["headRefOid"], info["baseRefName"], info["url"]
        m = re.match(r"https?://[^/]+/([^/]+/[^/]+)/pull/\d+", url)
        if rc != 0 or not (head_oid and base_ref and m):
            raise ValueError
        return head_oid, base_ref, m.group(1)
    except (ValueError, KeyError, TypeError):
        raise my_turn_git.Stop("gh-failed", "gh pr view %s が失敗したか、読めない答えでした。gh auth status と PR の番号を確かめてください" % pr)


def _pr_range(pr, remote, base_ref, head_oid):
    """base を今にし、HEAD が PR の先頭かを確かめ、見る範囲（base..HEAD）を決める。戻り値は (HEAD, base, base の注記, commit の並び)。"""
    # refspec を明示する（single-branch の clone や狭い remote.<名>.fetch でも <remote>/<base> を今にする）
    if my_turn_git.git("fetch", remote, "+refs/heads/%s:refs/remotes/%s/%s" % (base_ref, remote, base_ref))[0] != 0:
        raise my_turn_git.Stop("fetch-failed", "git fetch %s %s が失敗しました。ネットワークと %s の設定を確かめてください" % (remote, base_ref, remote))
    head = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if head != head_oid:
        raise my_turn_git.Stop("head-mismatch", "ローカルの HEAD が PR の先頭と違います。my-turn-prep.py --sync %s で PR の先頭に追いついてから（止まったら、その訳に従ってから）/attention:check-world を打ち直してください" % pr)
    rc, out = my_turn_git.git("merge-base", remote + "/" + base_ref, "HEAD")
    if rc != 0 or not out.strip():
        raise my_turn_git.Stop("no-merge-base", "%s/%s と HEAD の共通の祖先が見つかりません（履歴が別、または浅い clone）。git fetch --unshallow などで履歴を取ってください" % (remote, base_ref))
    base, base_note = my_turn_base.own_base(remote + "/" + base_ref, out.strip())
    commits = [c for c in my_turn_git.must_git("rev-list", "--reverse", "%s..HEAD" % base).split() if c]
    if not commits:
        raise my_turn_git.Stop("empty-range", "base..HEAD に commit がありません。見る差分がないので止めます")
    return head, base, base_note, commits


def emit_run(fn):
    """fn の答えを終了の値 0 で出す。Stop で止まったら止まりの形を 1 で出す"""
    try:
        return emit(fn(), 0)
    except my_turn_git.Stop as e:
        return emit(stop_obj(e.code, e.message), 1)


def main(argv):
    ap = argparse.ArgumentParser(prog="my-turn-prep.py", add_help=True)
    ap.add_argument("pr", nargs="?", type=int)
    ap.add_argument("--sync", type=int, metavar="PR")
    a = ap.parse_args(argv)
    if (a.pr is None) == (a.sync is None):
        ap.error("PR の番号か --sync のどちらか 1 つを渡してください")
    rc, top = my_turn_git.git("rev-parse", "--show-toplevel")
    if rc == 0 and top.strip():
        # 作業場の下位のディレクトリで打っても、差分の本文の pathspec（. と除外）をルートで解く
        os.chdir(top.strip())
    if a.sync is not None:
        return emit_run(lambda: sync(a.sync))
    return emit_run(lambda: prep(a.pr))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
