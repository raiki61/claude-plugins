"""/my-turn の下ごしらえ（my-turn-prep.py）の、PR の範囲の始まり。

取り込み先のブランチが書き換わった（rebase の後に force push された）PR では、merge-base が取り込み先の今の先頭でなく、
もっと前（多くは main）に落ち、取り込み先の前の版の commit まで PR の差分に載る（guided-resolver の #2653。取り込み先
issue-1732 が書き換わり、merge でない 22 commit のうち 10 が #2531 の前の版だった）。own_base が、PR 自身の commit だけの
範囲に始まりを置き直す。
"""

import os

import my_turn_git


def own_base(base_ref, merge_base):
    """(範囲の始まり, 訳)。取り込み先に同じ変更（patch-id）のない commit（PR 自身の commit）が、先頭から first-parent で
    続く所（間の merge の commit は PR のブランチが取り込んだものとして通す）だけにあるなら、その下の commit（取り込み先の
    前の版の先頭）を始まりにする。間に merge の commit があれば、取り込んだ側をその前の版の先頭に同じ順で merge した commit を
    作り（ref は作らない）、それを始まりにする。そうでない（PR 自身の commit が混ざっている・作った merge がぶつかる）なら
    merge-base のままにし、訳に書く。訳は、範囲を変えたときと、変えられなかったときだけ。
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
    copied = "%s との merge-base の後の、merge でない %d commit のうち %d は同じ変更が %s にある（取り込み先が書き換わった）" % (
        base_ref, len(rest), len(rest) - len(own), base_ref)
    merged, old_tip = _own_run(merge_base, own)
    if old_tip is None:
        return merge_base, (copied + "が、PR 自身の commit と分けられないので、範囲は merge-base から取った。PR を %s に rebase すると分かれる"
                            % base_ref)
    if not merged:
        return old_tip, copied + "ので、範囲を %s から取った" % ("%s の前の版の先頭 %s" % (base_ref, old_tip[:7]))
    base = _merge_onto(old_tip, merged, base_ref)
    if base is None:
        return merge_base, (copied + "が、%s の前の版の先頭 %s に PR のブランチが取り込んだものを merge できなかった（ぶつかった・git が "
                            "2.38 より古い）ので、範囲は merge-base から取った" % (base_ref, old_tip[:7]))
    return base, copied + "ので、範囲を %s から取った" % (
        "%s の前の版の先頭 %s に、PR のブランチが merge で取り込んだ %d 件を merge した commit %s"
        % (base_ref, old_tip[:7], len(merged), base[:7]))


def _own_run(merge_base, own):
    """先頭から first-parent で、PR 自身の commit（own）と merge の commit だけが続く所をたどる。
    (merge で取り込んだ側の commit の並び, その下の commit〔取り込み先の前の版の先頭〕)。own の全部をたどる前に
    ほかの commit に当たった・下に commit が無いなら、2 つ目は None。"""
    merged, seen = [], 0
    for line in my_turn_git.must_git("rev-list", "--first-parent", "--parents", "%s..HEAD" % merge_base).splitlines():
        c, *parents = line.split()
        if len(parents) > 1:
            merged.extend(reversed(parents[1:]))  # 3 つ以上の親（octopus）も、取り込んだ側を全部足す
        elif c in own:
            seen += 1
        else:
            return merged, (c if seen == len(own) else None)
    return merged, None


def _merge_onto(base, merged, base_ref):
    """取り込み先の前の版の先頭（base）に、PR のブランチが取り込んだ側（merged）を古い merge から順に merge した commit。
    ref は作らない。ぶつかった・git が 2.38 より古いなら None。"""
    env = dict(os.environ, GIT_AUTHOR_NAME="attention", GIT_AUTHOR_EMAIL="attention@invalid",
               GIT_COMMITTER_NAME="attention", GIT_COMMITTER_EMAIL="attention@invalid")
    # 同じ PR の先頭からは同じ commit になるよう、日時は PR の先頭のものにする
    env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = my_turn_git.must_git("log", "-1", "--format=%cI", "HEAD").strip()
    for side in reversed(merged):  # 古い merge から
        rc, tree = my_turn_git.git("merge-tree", "--write-tree", base, side)  # --write-tree は git 2.38 から
        if rc != 0 or not tree.strip():
            return None
        # 利用者の commit.gpgsign で署名させない（pinentry で止まる・回ごとに commit が変わる）
        rc, made = my_turn_git.run(["git", "-c", "commit.gpgsign=false", "commit-tree", tree.split()[0], "-p", base, "-p", side,
                                    "-m", "attention: %s の前の版の先頭に、PR のブランチが取り込んだものを merge した始まり" % base_ref],
                                   env=env)
        if rc != 0 or not made.strip():
            return None
        base = made.strip()
    return base
