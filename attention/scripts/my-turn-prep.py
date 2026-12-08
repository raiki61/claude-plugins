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
import base64
import binascii
import json
import os
import posixpath
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import localgit  # noqa: E402 — 手元の git の部品（has_commit）を /what-am-i-doing と共用
import my_turn_git  # noqa: E402 — git の呼び口・差分のファイル・規約の文書（steps-prep.py もこれを通して使う）
import my_turn_record  # noqa: E402 — 記録の版と書き方（my-turn-headless.py と共用）
import my_turn_stage0  # noqa: E402 — 段 0 の足し（lines・deletedTests・決まりの文書の広げ・identitySignals）
from fnv import fnv32  # noqa: E402 — my-turn-dig.js の fnv と同じ値（steps-prep.py・world-excerpts.py と共用）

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


def record_complete(rec):
    """前の回の記録に、何も返さなかったエージェントが 1 体もないか（段の一部だけ落ちた回も欠けに数える）。"""
    counts = rec.get("counts")
    stages = counts.get("stages") if isinstance(counts, dict) else None
    if not isinstance(stages, dict):
        return False
    return all(isinstance(e, dict) and not e.get("null") for e in stages.values())


def load_record(path):
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        raise my_turn_git.Stop("prior-unreadable", "記録 %s を読めません（ないか、JSON でない）。パスを確かめてください" % path)
    if not isinstance(rec, dict):
        raise my_turn_git.Stop("prior-unreadable", "記録 %s の形が違います（JSON のオブジェクトでない）" % path)
    return rec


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
    base 側の手元の main を PR の先頭へ進めてしまう）。"""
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
    """PR のブランチに居て手元が遅れているだけなら、PR の先頭まで fast-forward する（/my-turn・/my-turn-deep の手順 2）。
    進めるのは、PR のブランチに居て・追跡ファイルに未コミットの変更がなく・手元の先頭が PR の先頭の祖先のときだけ。
    それ以外は動かさずに止まる（別のブランチ・detached は /catchup で移る。手元が先に進んでいる・分かれているときは、
    どちらを残すかを人が決める）。git pull --ff-only でなく PR の先頭の commit へ merge --ff-only するのは、追跡先の
    設定のないブランチでも、追跡先が PR の head と別の所を指していても、行き先を PR の先頭に決めるため。"""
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
    old = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if old == head_oid:
        return {"ok": True, "synced": False, "head": old}
    rc, cur = my_turn_git.git("symbolic-ref", "--short", "-q", "HEAD")
    cur = cur.strip() if rc == 0 else ""
    if not cur or not is_pr_branch(cur, pr, info, repo_name):
        where = "ブランチ %s" % cur if cur else "detached HEAD"
        raise my_turn_git.Stop("not-pr-branch", "ローカルは %s で、PR #%s のブランチ（%s）ではありません。/catchup %s で PR のブランチへ移ってから呼び直してください"
                   % (where, pr, info.get("headRefName") or "?", pr))
    dirty = [ln for ln in my_turn_git.must_git("status", "--porcelain", "--untracked-files=no").splitlines() if ln.strip()]
    if dirty:
        raise my_turn_git.Stop("dirty", "追跡ファイルに未コミットの変更が %d 件あるので、PR の先頭へ更新しません。自分の編集か確かめ、"
                   "commit か stash してから呼び直してください" % len(dirty))
    if not localgit.has_commit(head_oid):
        remote, _ = pr_remote(repo_name)
        my_turn_git.git("fetch", "--no-tags", remote, "refs/pull/%s/head" % pr)
        if not localgit.has_commit(head_oid):
            raise my_turn_git.Stop("fetch-failed", "PR の先頭の commit %s を %s から取れませんでした。ネットワークと %s の設定を確かめてください"
                       % (head_oid[:7], remote, remote))
    if my_turn_git.git("merge-base", "--is-ancestor", old, head_oid)[0] != 0:
        if my_turn_git.git("merge-base", "--is-ancestor", head_oid, old)[0] == 0:
            raise my_turn_git.Stop("ahead", "ローカルの %s は PR の先頭より先に進んでいます（push していない commit がある）。push してから呼び直してください" % cur)
        raise my_turn_git.Stop("diverged", "ローカルの %s と PR の先頭が分かれています（ローカルにだけある commit と、PR にだけある commit が両方ある。"
                   "force push の後など）。どちらを残すかを決めて揃えてから呼び直してください" % cur)
    # 書く操作は timeout で殺さない（途中で殺すと書きかけの木と index.lock が残る）
    git_rc = my_turn_git.run(["git", "merge", "--ff-only", "-q", head_oid], timeout=None)[0]
    new = my_turn_git.must_git("rev-parse", "HEAD").strip()
    if new != head_oid:
        raise my_turn_git.Stop("ff-failed", "git merge --ff-only %s が通りませんでした（終了の値 %s。未追跡のファイルが上書きされる、など）。"
                   "手で打って訳を見てください" % (head_oid[:7], git_rc))
    count = my_turn_git.must_git("rev-list", "--count", "%s..%s" % (old, new)).strip()
    return {"ok": True, "synced": True, "branch": cur, "from": old, "head": new, "commits": int(count)}


def own_base(base_ref, merge_base):
    """(範囲の始まり, 訳)。取り込み先のブランチが書き換わった（rebase の後に force push された）PR では、merge-base が
    取り込み先の今の先頭でなく、もっと前（多くは main）に落ち、取り込み先の前の版の commit まで PR の差分に載る
    （guided-resolver の #2653。取り込み先 issue-1732 が書き換わり、merge でない 22 commit のうち 10 が #2531 の前の版だった）。
    取り込み先に同じ変更（patch-id）のない commit（PR 自身の commit）が、先頭から first-parent で続く所（間の merge の
    commit は PR のブランチが取り込んだものとして通す）だけにあるなら、その下の commit（取り込み先の前の版の先頭）を始まりに
    する。間に merge の commit があれば、取り込んだ側をその前の版の先頭に同じ順で merge した commit を作り（ref は作らない）、
    それを始まりにする。そうでない（PR 自身の commit が混ざっている・作った merge がぶつかる）なら merge-base のままにし、
    訳に書く。訳は、範囲を変えたときと、変えられなかったときだけ。
    取り込み先が remote の既定のブランチ（`<remote>/HEAD` の指す先。ふつうは main）なら照合しない。既定のブランチは
    ふつう書き換えないうえ、--cherry-pick は merge-base の後に取り込み先に入った commit の全部の patch-id を数えるので、
    main が大きく進んだ PR で毎回遅くなる。"""
    rc, head_ref = my_turn_git.git("symbolic-ref", "-q", "refs/remotes/%s/HEAD" % base_ref.split("/", 1)[0])
    if rc == 0 and head_ref.strip() == "refs/remotes/" + base_ref:
        return merge_base, ""
    rc, out = my_turn_git.git("rev-list", "--right-only", "--cherry-pick", "--no-merges", "%s...HEAD" % base_ref)
    if rc != 0:
        return merge_base, ""
    own = set(out.split())
    rest = [c for c in my_turn_git.must_git("rev-list", "--no-merges", "%s..HEAD" % merge_base).split() if c]
    if not own or len(own) == len(rest):
        return merge_base, ""
    keep = ("%s との merge-base の後の、merge でない %d commit のうち %d は同じ変更が %s にある（取り込み先が書き換わった）が、"
            "PR 自身の commit と分けられないので、範囲は merge-base から取った。PR を %s に rebase すると分かれる"
            % (base_ref, len(rest), len(rest) - len(own), base_ref, base_ref))
    merged, seen, old_tip = [], 0, None
    for line in my_turn_git.must_git("rev-list", "--first-parent", "--parents", "%s..HEAD" % merge_base).splitlines():
        c, *parents = line.split()
        if len(parents) > 1:
            merged.extend(reversed(parents[1:]))  # 3 つ以上の親（octopus）も、取り込んだ側を全部足す
        elif c in own:
            seen += 1
        else:
            old_tip = c
            break
    if old_tip is None or seen != len(own):
        return merge_base, keep
    base = old_tip
    if merged:
        env = dict(os.environ, GIT_AUTHOR_NAME="attention", GIT_AUTHOR_EMAIL="attention@invalid",
                   GIT_COMMITTER_NAME="attention", GIT_COMMITTER_EMAIL="attention@invalid")
        # 同じ PR の先頭からは同じ commit になるよう、日時は PR の先頭のものにする
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = my_turn_git.must_git("log", "-1", "--format=%cI", "HEAD").strip()
        unmerged = ("%s との merge-base の後の、merge でない %d commit のうち %d は同じ変更が %s にある（取り込み先が書き換わった）が、"
                    "%s の前の版の先頭 %s に PR のブランチが取り込んだものを merge できなかった（ぶつかった・git が 2.38 より古い）"
                    "ので、範囲は merge-base から取った" % (base_ref, len(rest), len(rest) - len(own), base_ref, base_ref, old_tip[:7]))
        for side in reversed(merged):  # 古い merge から
            rc, tree = my_turn_git.git("merge-tree", "--write-tree", base, side)  # --write-tree は git 2.38 から
            if rc != 0 or not tree.strip():
                return merge_base, unmerged
            # 利用者の commit.gpgsign で署名させない（pinentry で止まる・回ごとに commit が変わる）
            rc, made = my_turn_git.run(["git", "-c", "commit.gpgsign=false", "commit-tree", tree.split()[0], "-p", base, "-p", side,
                            "-m", "attention: %s の前の版の先頭に、PR のブランチが取り込んだものを merge した始まり" % base_ref],
                           env=env)
            if rc != 0 or not made.strip():
                return merge_base, unmerged
            base = made.strip()
    return base, ("%s との merge-base の後の、merge でない %d commit のうち %d は同じ変更が %s にある（取り込み先が書き換わった）"
                  "ので、範囲を %s から取った"
                  % (base_ref, len(rest), len(rest) - len(own), base_ref,
                     ("%s の前の版の先頭 %s に、PR のブランチが merge で取り込んだ %d 件を merge した commit %s"
                      % (base_ref, old_tip[:7], len(merged), base[:7])) if merged
                     else "%s の前の版の先頭 %s" % (base_ref, old_tip[:7])))


def prep(pr, prior, headless):
    if os.environ.get(ENV_SUBAGENT_MODEL) and not headless:
        raise my_turn_git.Stop("subagent-model-env",
                   "環境変数 %s が設定されています。Workflow の段のモデル指定が効かなくなるので、"
                   "unset してから /my-turn-deep を呼び直してください（ヘッドレスの形なら --headless）" % ENV_SUBAGENT_MODEL)
    head_oid, base_ref, repo_name = _pr_view(pr)
    remote, remote_matched = pr_remote(repo_name)
    head, base, base_note, commits = _pr_range(pr, remote, base_ref, head_oid)

    # 読めない記録（書きかけで切れたなど）で毎回止まらないよう、前の回がないものとして全部を掘る
    rec, prior_unreadable = None, None
    if prior:
        try:
            rec = load_record(prior)
        except my_turn_git.Stop as e:
            prior_unreadable = e.message
    common = my_turn_git.must_git("rev-parse", "--git-common-dir").strip()
    # リンクを解いた実パス（top〔--show-toplevel〕と、--quotes が比べる realpath と同じ綴り）
    record_dir = os.path.join(os.path.realpath(common), "attention", "my-turn")
    os.makedirs(record_dir, exist_ok=True)
    top = my_turn_git.must_git("rev-parse", "--show-toplevel").strip()
    # 差分のファイルの名前の印は 7 字（前の回の名前 priorRunDiff と合わせる）。段が打つ git show の印（base7）は、
    # 大きいリポジトリでも曖昧にならない長さにする
    head7 = head[:7]
    base7 = my_turn_git.must_git("rev-parse", "--short=7", base).strip()

    diff_path = os.path.join(record_dir, "%s..%s.diff" % (base[:7], head7))
    changed, excluded, stat = my_turn_git.write_diff(diff_path, base, head, base[:7], head7)
    rc_p, patch = my_turn_git.git_bytes("diff", *my_turn_git.DIFF_PLAIN, base, head)
    if rc_p != 0:
        raise my_turn_git.Stop("git-failed", "git diff %s %s が失敗しました" % (base7, head7))
    patch_id = my_turn_git.patch_id_of(patch)
    stat_lines = stat.strip().splitlines()

    prior_head, prior_missing, pb = None, False, None
    if rec is not None:
        ph, pb = rec.get("head"), rec.get("base")
        prior_head = ph if isinstance(ph, str) and ph else None
        prior_missing = bool(prior_head) and not localgit.has_commit(prior_head)
    then_ok = bool(prior_head) and not prior_missing

    rule_list = my_turn_git.rule_paths(changed, base)
    # 形の違う記録（版 1: checked の中の files・evidence の at）は使い回さず、近道も取らない（その PR は 1 回掘り直す）
    old_shape = rec is not None and rec.get("version") != my_turn_record.RECORD_VERSION
    fingerprints, unknown = _fingerprints(rec, old_shape, changed, rule_list, top, record_dir, prior_head, then_ok)

    unchanged = False
    prior_diff = None
    diff_same = False
    if rec is not None:
        unchanged, prior_diff, diff_same = _compare_prior(rec, patch_id, then_ok, unknown, fingerprints, set(changed),
                                                          prior_head, pb, base, head, head7, top, record_dir)

    # 前の回の 1 本目の差分のファイルの名前。差分を読んだノードは、これだけを読んだときに使い回す（前の回の 2 本目の
    # 差分は「その前の回の後に足されたもの」で、今の回には当てはまらない）
    prior_run_diff = "%s..%s.diff" % (pb[:7], prior_head[:7]) if (then_ok and isinstance(pb, str) and pb) else None
    reuse = (prior_reuse(rec, fingerprints, top, record_dir, diff_same and prior_run_diff)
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
        "fingerprints": {p: file_state(f) for p, f in fingerprints.items()}, "priorReuse": reuse, "scriptPath": script_path,
        # Workflow の写しの照合の段が打つもの（my-turn-dig.js の Quotes。run-python.sh で打つ --quotes --b64）
        "quoteCheck": {"runPython": os.path.join(here, "run-python.sh"), "prep": os.path.abspath(__file__)},
    }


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
    base, base_note = own_base(remote + "/" + base_ref, out.strip())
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
        for p in record_paths(rec):
            if in_record_dir(p, top, record_dir):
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
    if (rec.get("patchId") is not None and rec.get("patchId") == patch_id and record_complete(rec)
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
            and reads_diff(rec, top, record_dir)):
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


def file_state(f):
    """指紋の組を、Workflow に渡す短い印にする（会話が args に写すので、sha の組を写させない）。
    same: 前の回の head と今の head で同じ中身。moved: 違う（前の回になく今あるも）。gone: 今の head にない（前の回はあった）。
    absent: どちらにもない。前の回の head がないときは、あるファイルは全部 moved。"""
    if f["then"] is not None and f["then"] == f["now"]:
        return "same"
    if f["now"] is None:
        return "gone" if f["then"] is not None else "absent"
    return "moved"


def record_paths(rec):
    """前の回の記録が読んだ・分けた・根拠にした path の全部: ノードの files と parts と、記録のどこかの根拠
    （ノード・反証・臭いの問いの evidence の path）と、指摘のあり処（priorFindings の at）。"""
    out = []

    def walk(v):
        if isinstance(v, dict):
            p = ev_path(v) if is_evidence(v) else loc_path(v.get("at"))
            if p:
                out.append(p)
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(rec)
    for node in rec.get("nodes") or []:
        if isinstance(node, dict):
            _, read, parts = node_paths(node)
            out += [p for p in read + parts if isinstance(p, str)]
    return out


def in_record_dir(p, top, record_dir):
    # リポジトリの相対の path（main の clone では .git/attention/my-turn/…）も記録のフォルダに数える
    return isinstance(p, str) and my_turn_git.abs_path(p, top).startswith(record_dir.replace("\\", "/").rstrip("/") + "/")


def is_record_diff(p, top, record_dir):
    return in_record_dir(p, top, record_dir) and p.strip().endswith(".diff")


def is_url(s):
    return isinstance(s, str) and s.strip().startswith(("http://", "https://"))


def is_evidence(v):
    """根拠の 1 件（{path, line, quote}。my-turn-dig.js の EVIDENCE）か。"""
    return isinstance(v, dict) and isinstance(v.get("path"), str) and "line" in v and "quote" in v


def ev_path(e):
    """根拠の 1 件が指すファイル。頭の commit の印（<base7>: や、使い回したノードの <前の base7>:）は版の印で
    path ではないので外す。URL は None（my-turn-dig.js の pathOf と同じ）。"""
    s = e.get("path").strip() if isinstance(e, dict) and isinstance(e.get("path"), str) else ""
    if not s or is_url(s):
        return None
    return re.sub(r"^[0-9a-f]{7,64}:(?=.)", "", s)


def loc_path(at):
    """文の中のあり処（[<commit の印>:]path:行）の path。前の指摘（priorFindings）の at に使う。URL は None。"""
    s = at.strip() if isinstance(at, str) else ""
    if not s or is_url(s):
        return None
    s = re.sub(r"^[0-9a-f]{7,64}:(?=.*:\d+(-\d+)?$)", "", s)
    return re.sub(r":\d+(-\d+)?$", "", s)


def node_paths(node):
    """ノードの urls と、読んだファイル（files と、根拠〔evidence〕の path）と部品（parts）。

    根拠の行が載るファイルを files に挙げていないノードもあるので、根拠の path も読んだに数える。"""
    ev = [ev_path(e) for e in node.get("evidence") or [] if isinstance(e, dict)]
    return (list(node.get("urls") or []), list(node.get("files") or []) + [p for p in ev if p],
            list(node.get("parts") or []))


def verdict_paths(node):
    """前の回の反証（verdict）の根拠の path。使い回す末端の判定を持ち越すかは、これらのファイルが同じかで決める。"""
    v = node.get("verdict")
    ev = v.get("evidence") if isinstance(v, dict) else None
    return [p for p in (ev_path(e) for e in ev or [] if isinstance(e, dict)) if p]


def reads_diff(rec, top, record_dir):
    """前の回の記録に、記録のフォルダの差分のファイル（*.diff）を読んだ・部品に挙げたノードがあるか。"""
    for node in rec.get("nodes") or []:
        if isinstance(node, dict):
            _, read, parts = node_paths(node)
            if any(is_record_diff(p, top, record_dir) for p in read + parts + verdict_paths(node)):
                return True
    return False


# GitHub の issue・PR・検索の URL。答えが gh で読んだ今の状態に頼っている印（ノードは gh で読んだものの URL を urls に書く）
LIVE_GITHUB_RE = re.compile(r"^https?://(api\.)?github\.com/(search|repos/[^/]+/[^/]+/(issues|pulls)|[^/]+/[^/]+/(issues|pulls?))([/?#]|$)", re.I)


def is_live_github(u):
    return isinstance(u, str) and bool(LIVE_GITHUB_RE.match(u.strip()))


REUSE_FIELDS = ("key", "question", "resultStatus", "answer", "files", "urls", "evidence", "parts", "premises",
                "children", "verdict", "worth", "findingKind", "locations", "cost", "finePremise")


def prior_reuse(rec, fingerprints, top, record_dir, same_diff):
    """前の回の記録から、使い回せるノードだけを抜いた小さい形（Workflow の args の priorRecord に渡す）。

    記録を丸ごと args に載せると、会話がその全部を Workflow の呼び出しに書き写すことになる。使い回せるかの
    判定は Workflow（my-turn-dig.js の reuse）も同じ条件でもう一度するので、ここは絞るだけ（設計の 7）。
    """
    def is_diff(p):
        return is_record_diff(p, top, record_dir)

    def considered(paths):
        # 記録のフォルダの差分のファイルは、ファイルごとには数えない（same_diff〔本文が今と同じ、前の回の 1 本目の
        # 差分のファイルの名前。なければ None〕で見る）
        return [p for p in paths if not is_diff(p)]

    def same(p):
        # 記録のフォルダのほかのファイル（thread・justifications）は毎回書き直すので、同じとみなさない
        if not isinstance(p, str) or in_record_dir(p, top, record_dir):
            return False
        n = my_turn_git.norm_path(p, top)
        fp = fingerprints.get(n) if n else None
        return bool(fp) and fp["then"] is not None and fp["then"] == fp["now"]

    def same_d(p):
        return bool(same_diff) and posixpath.basename(p.strip().replace("\\", "/")) == same_diff

    nodes = []
    for node in rec.get("nodes") or []:
        if not isinstance(node, dict) or node.get("resultStatus") not in ("leaf", "split", "unverified", "undecided"):
            continue
        urls, read, parts = node_paths(node)
        files = considered(read)
        # 差分のファイルを読んだノードは、files に挙げていないファイルの差分も読んでいる。
        # 差分の本文が前の回と同じときだけ使い回す
        diffs = [f for f in read + parts if is_diff(f)]
        if not (files or diffs) or not all(same(f) for f in files) or not all(same_d(f) for f in diffs):
            continue
        # GitHub の今の状態（open な issue・PR・検索の結果）に頼った答えは使い回さない（my-turn-dig.js の liveGitHub）
        if any(is_live_github(u) for u in urls + [e.get("path") for e in node.get("evidence") or [] if isinstance(e, dict)]):
            continue
        # web のページに頼った答えは、比べた PR の部品のファイルも同じときだけ
        if urls and not all(same(f) for f in considered(parts)):
            continue
        item = {k: node.get(k) for k in REUSE_FIELDS}
        # 反証が根拠にしたファイルが変わったら、判定は持ち越さない（もう一度反証する）
        vread = verdict_paths(node)
        if not all(same(f) for f in considered(vread)) or not all(same_d(f) for f in vread if is_diff(f)):
            item["verdict"] = None
        nodes.append(item)
    return {"version": my_turn_record.RECORD_VERSION, "kind": rec.get("kind"), "purpose": rec.get("purpose"),
            "general": rec.get("general"), "nodes": nodes}


def walk_quotes(node, found):
    """記録の中の根拠（{path, line, quote}）の全部。照合できるのは、行の番号があり写しが空でないものだけ。"""
    if isinstance(node, dict):
        if is_evidence(node) and isinstance(node.get("quote"), str) and node["quote"].strip():
            found.append(node)
        for v in node.values():
            walk_quotes(v, found)
    elif isinstance(node, list):
        for v in node:
            walk_quotes(v, found)


# Workflow（my-turn-dig.js の CTRL）が段の返した字から外す字。引用も外されて記録に載るので、ファイルの行からも外して比べる
CTRL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def lines_of(text):
    """行に分ける。区切りは \n だけ（splitlines は \f や U+2028 でも切り、エージェントの数える行とずれる）。"""
    text = text.replace("\r\n", "\n")
    return (text[:-1] if text.endswith("\n") else text).split("\n")


class QuoteReader:
    """根拠の 1 件（path・行・写し）を、その版のファイルのその 1 行と比べる。

    path の頭の commit の印は版を選ぶ: base の印なら base、ほかの印は解いた commit（使い回したノードの前の回の
    base）。解けなければ、名前が 16 進の字だけのファイルかもしれないので head の path として読む。記録のフォルダ
    （差分・会話・正当化のファイル）は commit にないので、ディスクのファイルを読む。"""

    def __init__(self, base, head, top, record_dir):
        self.base, self.head, self.top, self.record_dir = base, head, top, record_dir
        self.cache, self.revs = {}, {}

    def lines(self, rev, path):
        key = (rev, path)
        if key not in self.cache:
            if rev == "disk":
                try:
                    with open(path, encoding="utf-8", errors="replace", newline="") as f:
                        self.cache[key] = lines_of(f.read())
                except OSError:
                    self.cache[key] = None
            else:
                rc, out = my_turn_git.git_bytes("show", "%s:%s" % (rev, path))  # テキストの読みは単独の \r も行の区切りに変える
                self.cache[key] = lines_of(out.decode("utf-8", "replace")) if rc == 0 else None
        return self.cache[key]

    def why_missing(self, path, line, quote):
        """合えば None、合わなければ訳。"""
        rev, spec, unresolved = self.head, path.strip(), None
        m = re.match(r"^([0-9a-f]{7,64}):(.+)$", spec)
        if m:
            sha, rest = m.groups()
            if self.base and self.base.startswith(sha):
                rev, spec = self.base, rest
            else:
                if sha not in self.revs:
                    rc_r, out_r = my_turn_git.git("rev-parse", "--verify", "--quiet", sha + "^{commit}")
                    self.revs[sha] = out_r.strip() if rc_r == 0 and out_r.strip() else None
                if self.revs[sha]:
                    rev, spec = self.revs[sha], rest
                else:
                    unresolved = sha
        disk = os.path.realpath(my_turn_git.abs_path(spec, self.top))
        if rev == self.head and disk.startswith(self.record_dir + os.sep):
            where, lines = "記録のフォルダ", self.lines("disk", disk)
            shown = disk
        else:
            shown = my_turn_git.norm_path(spec, self.top)
            if not shown:
                return "場所がリポジトリの外です"
            if rev is None:
                return "base か head がなく、どの版を読むか決まりません"
            where, lines = rev[:7], self.lines(rev, shown)
        if lines is None:
            return ("%s に %s がない" % (where, shown)
                    + ("（%s は commit の印としても解けない。短い印が曖昧か、force-push の後に消えた）" % unresolved
                       if unresolved else ""))
        if line > len(lines):
            return "行 %d が範囲外（%s は %d 行）" % (line, shown, len(lines))
        if CTRL_RE.sub("", quote.strip()) not in CTRL_RE.sub("", lines[line - 1]):
            return "その行に引用が見つからない（文字が違う）"
        return None


def bad_shape(path, line, quote):
    if not isinstance(path, str) or not path.strip():
        return "path が空です"
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        return "line が 1 以上の整数でない"
    if not isinstance(quote, str) or not quote.strip():
        return "quote が空です"
    return None


def check_quotes(record_path):
    """記録の中の根拠の写しの全部を照合する（報告の後に、反証〔W10〕の根拠も含めて確かめる形）。"""
    rec = load_record(record_path)
    base, head = rec.get("base"), rec.get("head")
    found = []
    walk_quotes(rec, found)
    top = my_turn_git.must_git("rev-parse", "--show-toplevel").strip()  # あり処が作業場の絶対の path でも読む（Workflow の norm と同じ）
    record_dir = os.path.dirname(os.path.realpath(record_path))  # 記録は <記録のフォルダ>/<番号>.json にある
    reader = QuoteReader(base if isinstance(base, str) and base else None,
                         head if isinstance(head, str) and head else None, top, record_dir)
    checked, missing = 0, []
    for q in found:
        path, line, quote = q["path"], q.get("line"), q["quote"]
        if is_url(path) or line == 0:
            continue  # web のページと行のないあり処は、照合の外
        checked += 1
        why = bad_shape(path, line, quote) or reader.why_missing(path, line, quote)
        if why:
            missing.append({"path": path, "line": line, "quote": quote, "why": why})
    return {"ok": True, "checked": checked, "missing": missing}


def b64_rows(words):
    """--b64 の引数を行に戻す。1 語目は頭の行の base64、続く語は <id>:<1 件の行の base64>。
    1 行のコマンドにするのは、ヘッドレスの許しの規則 Bash(bash <run-python.sh> <この台本> --quotes --b64 *) に
    当てるため（here-document の複数行は規則に当たらず、dontAsk で拒まれた。PR 2574・2594 のヘッドレスの回）。
    戻せない語と、id が中の行と違う語は、id だけの切れた行にして garbled に数えさせる。id も読めない語は捨てる
    （checked に数えないので、Workflow は数の違う束を丸ごと確かめていないものにする）。"""
    def unb64(word):
        try:
            return base64.b64decode(word, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            return None
    rows = [(unb64(words[0]) or "") if words else ""]
    for w in words[1:]:
        m = re.match(r"^(Q\d+):(.*)$", w)
        if not m:
            continue
        row = unb64(m.group(2))
        if row is None or not re.match(r'^\s*\["%s"' % m.group(1), row):
            row = '["%s"' % m.group(1)
        rows.append(row)
    return rows


def check_rows(rows):
    """根拠の行を照合する（Workflow の写しの照合の段が打つ形）。

    1 行目は {workdir, base, head, recordDir}、続く行は 1 件ずつ [id, path, line, quote, sum]。sum が合わない行と
    読めない行は照合せず garbled に数える。id も読めない行と、前の行と同じ id の行は checked に数えない（Workflow は
    数の違う束を丸ごと確かめていないものにする。同じ id を数えると、1 件を重ねて別の 1 件を落とした写しの数が合い、
    落ちた件が照合済みに数わる）。"""
    rows = [l for l in (x.rstrip("\r\n") for x in rows) if l.strip()]
    try:
        head_row = json.loads(rows[0]) if rows else None
    except ValueError:
        head_row = None
    if not isinstance(head_row, dict) or not isinstance(head_row.get("workdir"), str):
        raise my_turn_git.Stop("quotes-input", "1 行目が {workdir, base, head, recordDir} の JSON でありません")
    try:
        os.chdir(head_row["workdir"])
    except OSError:
        raise my_turn_git.Stop("quotes-input", "作業場 %s に移れません" % head_row["workdir"])
    rc, top = my_turn_git.git("rev-parse", "--show-toplevel")
    if rc != 0 or not top.strip():
        raise my_turn_git.Stop("quotes-input", "%s は git の作業場でありません" % head_row["workdir"])
    rd = head_row.get("recordDir")
    reader = QuoteReader(head_row.get("base") or None, head_row.get("head") or None, top.strip(),
                         os.path.realpath(rd) if isinstance(rd, str) and rd else os.path.join(top.strip(), ".no-record-dir"))
    checked, missing, garbled, seen = 0, [], [], set()
    for row in rows[1:]:
        try:
            item = json.loads(row)
        except ValueError:
            item = None
        if not (isinstance(item, list) and item and isinstance(item[0], str)):
            m = re.match(r'^\s*\["(Q\d+)"', row)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                checked += 1
                garbled.append(m.group(1))
            continue
        if item[0] in seen:
            continue
        seen.add(item[0])
        checked += 1
        if len(item) != 5 or not isinstance(item[1], str) or not isinstance(item[3], str) or not isinstance(item[4], str) \
                or not isinstance(item[2], int) or fnv32("%s\n%s\n%s\n%s" % (item[0], item[1], item[2], item[3])) != item[4]:
            garbled.append(item[0])
            continue
        why = bad_shape(item[1], item[2], item[3]) or reader.why_missing(item[1], item[2], item[3])
        if why:
            missing.append({"id": item[0], "why": why})
    return {"ok": True, "checked": checked, "missing": missing, "garbled": garbled}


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
        if item.get("route") != "draft":
            continue
        for loc in item.get("locations") or []:
            if not isinstance(loc, dict):
                continue
            path, line = loc.get("path"), loc.get("line")
            if not isinstance(path, str) or not path or not isinstance(line, int) or isinstance(line, bool) or line <= 0:
                continue
            if not re.search(r"%s:%d(?!\d)" % (re.escape(path), line), report):
                missing_locs.append({"id": item["id"], "at": "%s:%d" % (path, line)})
    return {"ok": not missing_ids and not missing_locs, "items": len(ledger),
            "missingIds": missing_ids, "missingLocations": missing_locs}, None


def emit_run(fn):
    """fn の答えを終了の値 0 で出す。Stop で止まったら止まりの形を 1 で出す"""
    try:
        return emit(fn(), 0)
    except my_turn_git.Stop as e:
        return emit(stop_obj(e.code, e.message), 1)


def main(argv):
    if argv[:2] == ["--quotes", "--b64"]:
        # 写しの照合の形（--quotes --b64 <頭> <id>:<行> ...）。argparse は --quotes の値に --b64 を取れないので、先に受ける
        return emit_run(lambda: check_rows(b64_rows(argv[2:])))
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
    return emit_run(lambda: check_quotes(quotes) if quotes else prep(a.pr, prior, a.headless))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
