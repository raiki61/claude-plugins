#!/usr/bin/env python3
"""/my-turn の「掘る段」の下ごしらえ。PR の差分・規約・指紋を機械で用意し、JSON 1 つで返す。

使い方:
  my-turn-prep.py <PR 番号> [--prior <記録.json>] [--headless]
  my-turn-prep.py --sync <PR 番号>          PR のブランチに居て遅れているだけなら、PR の先頭へ fast-forward する
  my-turn-prep.py --quotes <記録.json>     記録の中の根拠の写しを照合する
  my-turn-prep.py --quotes --b64 <頭> <id>:<行> ...
                                          引数の根拠を照合する（Workflow の写しの照合の段が打つ。1 行ずつ base64）
  my-turn-prep.py --save-record <記録.json> <Workflow の出力のファイル>
                                          Workflow が返した記録を、記録のファイルに書く
  my-turn-prep.py --check-report <記録.json> <報告.md>
                                          記録の台帳の id と下書きの場所が、会話の報告に全部あるかを照合する

PR の作業場（cwd）で打つ。判定はしない——材料を集めて Workflow（my-turn-dig.js）へ渡す形に
するだけ。終了の値は、続けてよいとき 0、止めるとき 1（`ok: false`）、使い方の誤りは 2。
設計は attention/docs/my-turn-workflow-design.md の 2・5・7・11。
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import localgit  # noqa: E402 — ローカルの git の部品（has_commit）を /what-am-i-doing と共用
import my_turn_base  # noqa: E402 — 取り込み先が書き換わった PR の範囲の始まり
import my_turn_git  # noqa: E402 — git の呼び口・差分のファイル・規約の文書（steps-prep.py もこれを通して使う）
import my_turn_prior  # noqa: E402 — 前の回の記録の読みと使い回せる答え
import my_turn_quotes  # noqa: E402 — 根拠の写しの照合（--quotes）
import my_turn_record  # noqa: E402 — 記録の版と書き方（my-turn-headless.py と共用）
import my_turn_stage0  # noqa: E402 — 段 0 の足し（lines・deletedTests・決まりの文書の広げ・identitySignals）

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


ENV_SUBAGENT_MODEL = "CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL"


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
    """PR のブランチに居てローカルが遅れているだけなら、PR の先頭まで fast-forward する（/my-turn・/my-turn-deep の手順 2）。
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


def prep(pr, prior, headless):
    _check_env(headless)
    head_oid, base_ref, repo_name = _pr_view(pr)
    remote, remote_matched = pr_remote(repo_name)
    head, base, base_note, commits = _pr_range(pr, remote, base_ref, head_oid)
    rec, prior_unreadable = _load_prior(prior)
    record_dir, top = _record_dir()
    # 差分のファイルの名前の印は 7 字（前の回の名前 priorRunDiff と合わせる）。段が打つ git show の印（base7）は、
    # 大きいリポジトリでも曖昧にならない長さにする
    head7 = head[:7]
    base7 = my_turn_git.must_git("rev-parse", "--short=7", base).strip()
    diff_path, changed, excluded, patch_id, stat_lines = _diff_files(record_dir, base, head, base7, head7)
    prior_head, prior_missing, pb = _prior_head(rec)
    then_ok = bool(prior_head) and not prior_missing

    rule_list = my_turn_git.rule_paths(changed, base)
    # 形の違う記録（版 1: checked の中の files・evidence の at）は使い回さず、近道も取らない（その PR は 1 回掘り直す）
    old_shape = rec is not None and rec.get("version") != my_turn_record.RECORD_VERSION
    fingerprints, unknown = _fingerprints(rec, old_shape, changed, rule_list, top, record_dir, prior_head, then_ok)

    unchanged, prior_diff, diff_same = False, None, False
    if rec is not None:
        unchanged, prior_diff, diff_same = _compare_prior(rec, patch_id, then_ok, unknown, fingerprints, set(changed),
                                                          prior_head, pb, base, head, head7, top, record_dir)

    # 前の回の 1 本目の差分のファイルの名前。差分を読んだノードは、これだけを読んだときに使い回す（前の回の 2 本目の
    # 差分は「その前の回の後に足されたもの」で、今の回には当てはまらない）
    prior_run_diff = "%s..%s.diff" % (pb[:7], prior_head[:7]) if (then_ok and isinstance(pb, str) and pb) else None
    reuse = (my_turn_prior.prior_reuse(rec, fingerprints, top, record_dir, diff_same and prior_run_diff)
             if (rec is not None and then_ok and not old_shape) else None)
    stage0 = _stage0(changed, base, head, base7, rule_list)
    here = os.path.dirname(os.path.abspath(__file__))
    script_path = os.path.abspath(os.path.join(here, "..", "workflows", "my-turn-dig.js"))
    return {
        "ok": True, "pr": pr, "repo": repo_name, "baseRef": base_ref, "remote": remote, "remoteMatched": remote_matched,
        "base": base, "baseNote": base_note, "head": head, "base7": base7, "head7": head7,
        "recordDir": record_dir, "record": os.path.join(record_dir, "%d.json" % pr),
        "diff": diff_path, "priorDiff": prior_diff, "priorHead": prior_head,
        "priorHeadMissing": prior_missing, "priorUnreadable": prior_unreadable, "unchanged": unchanged,
        "diffSame": diff_same, "priorRunDiff": prior_run_diff,
        "patchId": patch_id, "stat": stat_lines[-1] if stat_lines else "",
        "commits": commits, "changed": changed, "excluded": excluded, "rules": stage0["rules"], "rulesCut": stage0["rulesCut"],
        "lines": stage0["lines"], "deletedTests": stage0["deletedTests"], "identitySignals": stage0["identitySignals"],
        "identitySignalsCut": stage0["identitySignalsCut"],
        "stage0Errors": stage0["stage0Errors"],
        "claudeMdChanged": any(p.rsplit("/", 1)[-1] == "CLAUDE.md" for p in changed),
        "fingerprints": {p: my_turn_prior.file_state(f) for p, f in fingerprints.items()}, "priorReuse": reuse, "scriptPath": script_path,
        # Workflow の写しの照合の段が打つもの（my-turn-dig.js の Quotes。run-python.sh で打つ --quotes --b64）
        "quoteCheck": {"runPython": os.path.join(here, "run-python.sh"), "prep": os.path.abspath(__file__)},
    }


def _check_env(headless):
    """Workflow の段のモデル指定を潰す環境変数が在れば止める（ヘッドレスの形では子の claude に渡さないので通す）。"""
    if os.environ.get(ENV_SUBAGENT_MODEL) and not headless:
        raise my_turn_git.Stop("subagent-model-env",
                   "環境変数 %s が設定されています。Workflow の段のモデル指定が効かなくなるので、"
                   "unset してから /my-turn-deep を呼び直してください（ヘッドレスの形なら --headless）" % ENV_SUBAGENT_MODEL)


def _load_prior(prior):
    """前の回の記録と、読めなかった訳。(記録か None, 訳か None)。"""
    # 読めない記録（書きかけで切れたなど）で毎回止まらないよう、前の回がないものとして全部を掘る
    if not prior:
        return None, None
    try:
        return my_turn_prior.load_record(prior), None
    except my_turn_git.Stop as e:
        return None, e.message


def _record_dir():
    """記録と差分のファイルの置き場（git の共通のフォルダの下）と、作業場のルート。"""
    common = my_turn_git.must_git("rev-parse", "--git-common-dir").strip()
    # リンクを解いた実パス（top〔--show-toplevel〕と、--quotes が比べる realpath と同じ綴り）
    record_dir = os.path.join(os.path.realpath(common), "attention", "my-turn")
    os.makedirs(record_dir, exist_ok=True)
    return record_dir, my_turn_git.must_git("rev-parse", "--show-toplevel").strip()


def _diff_files(record_dir, base, head, base7, head7):
    """段が読む差分のファイルを書き、変えたファイル・外したファイル・patch-id・--stat の行を返す。"""
    diff_path = os.path.join(record_dir, "%s..%s.diff" % (base[:7], head7))
    changed, excluded, stat = my_turn_git.write_diff(diff_path, base, head, base[:7], head7)
    rc_p, patch = my_turn_git.git_bytes("diff", *my_turn_git.DIFF_PLAIN, base, head)
    if rc_p != 0:
        raise my_turn_git.Stop("git-failed", "git diff %s %s が失敗しました" % (base7, head7))
    return diff_path, changed, excluded, my_turn_git.patch_id_of(patch), stat.strip().splitlines()


def _prior_head(rec):
    """前の回の先頭の commit・それがローカルに無いか・前の回の base。(head か None, 無いか, base か None)。"""
    if rec is None:
        return None, False, None
    ph, pb = rec.get("head"), rec.get("base")
    prior_head = ph if isinstance(ph, str) and ph else None
    return prior_head, bool(prior_head) and not localgit.has_commit(prior_head), pb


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
        raise my_turn_git.Stop("head-mismatch", "ローカルの HEAD が PR の先頭と違います。my-turn-prep.py --sync %s で PR の先頭に追いついてから（止まったら、その訳に従ってから）/my-turn-deep を呼び直してください" % pr)
    rc, out = my_turn_git.git("merge-base", remote + "/" + base_ref, "HEAD")
    if rc != 0 or not out.strip():
        raise my_turn_git.Stop("no-merge-base", "%s/%s と HEAD の共通の祖先が見つかりません（履歴が別、または浅い clone）。git fetch --unshallow などで履歴を取ってください" % (remote, base_ref))
    base, base_note = my_turn_base.own_base(remote + "/" + base_ref, out.strip())
    commits = [c for c in my_turn_git.must_git("rev-list", "--reverse", "%s..HEAD" % base).split() if c]
    if not commits:
        raise my_turn_git.Stop("empty-range", "base..HEAD に commit がありません。見る差分がないので止めます")
    return head, base, base_note, commits


def _fingerprints(rec, old_shape, changed, rule_list, top, record_dir, prior_head, then_ok):
    """指紋: 変えたファイルと、段が従う決まりの文書と、前回の記録が読んだ・分けた・根拠にしたファイルの、前の回と今の blob。
    戻り値は ({path: {"then", "now"}}, 指紋を取れないファイルが在るか)。"""
    paths = set(changed) | set(rule_list)
    unknown = old_shape  # 前の回が読んだのに指紋を取れないファイル（repo の外・git dir の中・改行を含む path）があるか
    if rec is not None and not old_shape:
        for p in my_turn_prior.record_paths(rec):
            if my_turn_prior.in_record_dir(p, top, record_dir):
                continue  # 記録のフォルダは commit にない（差分は patch-id で、thread などは手順 6 で見る）
            n = my_turn_git.norm_path(p, top)
            # git dir の中は commit にない。改行を含む path（名前を 2 つ繋いだ写し違い）も問えない
            if n and not n.startswith(".git/") and "\n" not in n and "\r" not in n:
                paths.add(n)
            else:
                unknown = True
    paths = sorted(paths)
    then = my_turn_git.blobs(prior_head, paths) if then_ok else {}
    now = my_turn_git.blobs("HEAD", paths)
    return {p: {"then": then.get(p), "now": now[p]} for p in paths}, unknown


def _compare_prior(rec, patch_id, then_ok, unknown, fingerprints, changed_set, prior_head, pb, base, head, head7, top,
                   record_dir):
    """前の回の記録と今を比べる。戻り値は (掘り直さずに済むか unchanged, 2 本目の差分のパス, 差分のファイルが同じか diffSame)。"""
    unchanged = False
    prior_diff = None
    diff_same = False
    # 前の回に結果を返さなかった段があれば、記録は欠けているので使い回さずに掘り直す。
    # patch-id が同じでも、ノードが読んだ PR の外のファイル（呼ぶ先・決まりの文書）が rebase で変わりうるので、指紋も全部同じときだけ
    if (rec.get("patchId") is not None and rec.get("patchId") == patch_id and my_turn_prior.record_complete(rec)
            and then_ok and not unknown
            # 変えていないファイルが前の回も今もない（untracked・ignored）なら、中身を比べられないので同じとみなさない
            and all(f["then"] == f["now"] and (f["then"] is not None or p in changed_set)
                    for p, f in fingerprints.items())):
        unchanged = True
    # 2 本目の差分は、前の head が今の head の祖先で、その間に merge の commit がないときだけ作る。rebase の後や
    # base を merge した後に作ると、base の側の動きが全部「前の回の後に足されたもの」に載る（そのときは 1 本目だけで
    # 掘り、使い回しは指紋で決める）
    if (then_ok and not unchanged and prior_head != head
            and my_turn_git.git("merge-base", "--is-ancestor", prior_head, head)[0] == 0
            and my_turn_git.git("rev-list", "--merges", "-n", "1", "%s..%s" % (prior_head, head)) == (0, "")):
        p7 = prior_head[:7]
        prior_diff = os.path.join(record_dir, "%s..%s.diff" % (p7, head7))
        my_turn_git.write_diff(prior_diff, prior_head, head, p7, head7)
    # 差分のファイルを読んだノードは、前の回の差分のファイルと今のものの中身が同じときだけ使い回す
    # （変えたファイルの指紋で比べると、消したファイルで毎回掘り直し、PR から外したファイルを見落とす）
    # 比べは git を 10 回ほど呼ぶので、差分のファイルを読んだノードがあるときだけ（unchanged でも、前の回の後に
    # 来た指摘で近道を取らない回は使い回すので比べる）
    if (then_ok and isinstance(pb, str) and pb and localgit.has_commit(pb)
            and my_turn_prior.reads_diff(rec, top, record_dir)):
        diff_same = my_turn_git.diff_key(pb, prior_head) == my_turn_git.diff_key(base, head)
    return unchanged, prior_diff, diff_same


def _stage0(changed, base, head, base7, rule_list):
    """段 0 の足し（決まりの文書の広げ・lines・deletedTests・identitySignals）。1 つが止まっても残りは出し、止まった訳は
    stage0Errors に並べる。戻り値は prep の答えの同じ名前のキーの値。"""
    errors = []

    def stage0(name, fn, empty):
        try:
            return fn()
        except my_turn_git.Stop as e:
            errors.append("%s: %s" % (name, e.message))
            return empty

    extra, rules_cut = stage0("rules", lambda: my_turn_stage0.extra_rule_paths(changed, base, rule_list), ([], 0))
    rules = [{"path": p, "show": "git show %s:%s" % (base7, p)} for p in rule_list + extra]
    lines = stage0("lines", lambda: my_turn_stage0.count_lines(base, head),
                   {"byClass": {c: {"added": 0, "deleted": 0, "files": 0} for c in my_turn_stage0.CLASSES}, "testToImpl": None})
    deleted = stage0("deletedTests", lambda: my_turn_stage0.deleted_tests(changed, base, head), {"files": [], "names": [], "uncounted": []})
    signals, signals_cut = stage0("identitySignals", lambda: my_turn_stage0.identity_signals(base, head), ([], 0))
    return {"rules": rules, "rulesCut": rules_cut, "lines": lines, "deletedTests": deleted,
            "identitySignals": signals, "identitySignalsCut": signals_cut, "stage0Errors": errors}


def save_record(out_path, src_path):
    """Workflow の出力のファイル（か記録そのものの JSON）から記録を取り出して、記録のファイルに書く。"""
    try:
        rec = my_turn_record.load_result(src_path)
        my_turn_record.write(out_path, rec)
    except my_turn_record.RecordError as e:
        raise my_turn_git.Stop("record", str(e))
    return {"ok": True, "record": out_path, "nodes": len(rec.get("nodes") or []), "head": rec.get("head")}


def check_report(record_path, report_path):
    """記録の台帳の全部の id が報告にあるか、行き先が下書きの件の「path:行」が報告にあるかを照合する。
    読めない・版や形が違うときは (None, 訳)。"""
    try:
        rec = my_turn_record.load_result(record_path)
    except my_turn_record.RecordError as e:
        return None, str(e)
    ledger = rec.get("ledger")
    if not isinstance(ledger, list):
        return None, "記録に台帳（ledger の一覧）がありません"
    try:
        with open(report_path, encoding="utf-8") as f:
            report = f.read()
    except OSError:
        return None, "報告 %s を読めません" % report_path
    missing_ids, missing_locs = [], []
    for item in ledger:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            return None, "台帳に id のない件があります"
        if not re.search(r"(?<![A-Za-z0-9/._-])%s(?!\d)" % re.escape(item["id"]), report):
            missing_ids.append(item["id"])
        missing_locs.extend(_missing_draft_locations(item, report))
    return {"ok": not missing_ids and not missing_locs, "items": len(ledger),
            "missingIds": missing_ids, "missingLocations": missing_locs}, None


def _missing_draft_locations(item, report):
    """行き先が下書きの件の「path:行」のうち、報告にないものの一覧。"""
    if item.get("route") != "draft":
        return []
    out = []
    for loc in item.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        path, line = loc.get("path"), loc.get("line")
        if not isinstance(path, str) or not path or not isinstance(line, int) or isinstance(line, bool) or line <= 0:
            continue
        if not re.search(r"%s:%d(?!\d)" % (re.escape(path), line), report):
            out.append({"id": item["id"], "at": "%s:%d" % (path, line)})
    return out


def emit_run(fn):
    """fn の答えを終了の値 0 で出す。Stop で止まったら止まりの形を 1 で出す"""
    try:
        return emit(fn(), 0)
    except my_turn_git.Stop as e:
        return emit(stop_obj(e.code, e.message), 1)


def main(argv):
    if argv[:2] == ["--quotes", "--b64"]:
        # 写しの照合の形（--quotes --b64 <頭> <id>:<行> ...）。argparse は --quotes の値に --b64 を取れないので、先に受ける
        return emit_run(lambda: my_turn_quotes.check_rows(my_turn_quotes.b64_rows(argv[2:])))
    ap = argparse.ArgumentParser(prog="my-turn-prep.py", add_help=True)
    ap.add_argument("pr", nargs="?", type=int)
    ap.add_argument("--prior")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--sync", type=int, metavar="PR")
    ap.add_argument("--quotes")
    ap.add_argument("--save-record", nargs=2, metavar=("RECORD", "OUTPUT"))
    ap.add_argument("--check-report", nargs=2, metavar=("RECORD", "REPORT"))
    a = ap.parse_args(argv)
    if sum(x is not None for x in (a.pr, a.sync, a.quotes, a.save_record, a.check_report)) != 1:
        ap.error("PR の番号か --sync か --quotes か --save-record か --check-report のどれか 1 つを渡してください")
    if a.check_report:
        res, why = check_report(os.path.abspath(a.check_report[0]), os.path.abspath(a.check_report[1]))
        if res is None:
            print(why, file=sys.stderr)
            return 2
        return emit(res, 0 if res["ok"] else 1)
    if a.save_record:
        return emit_run(lambda: save_record(os.path.abspath(a.save_record[0]), os.path.abspath(a.save_record[1])))
    prior = os.path.abspath(a.prior) if a.prior else None
    quotes = os.path.abspath(a.quotes) if a.quotes else None
    rc, top = my_turn_git.git("rev-parse", "--show-toplevel")
    if rc == 0 and top.strip():
        # 作業場の下位のディレクトリで打っても、差分の本文の pathspec（. と除外）をルートで解く
        os.chdir(top.strip())
    if a.sync is not None:
        return emit_run(lambda: sync(a.sync))
    return emit_run(lambda: my_turn_quotes.check_quotes(quotes) if quotes else prep(a.pr, prior, a.headless))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
