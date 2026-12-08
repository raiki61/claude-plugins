"""my-turn-prep の試験の部品: 前の回の記録（--prior）から、2 つ目の差分・指紋・使い回すノードを決める。段ごとの関数（_prior_*）を case_prior が順に回す。"""
import json
import os
import types

from my_turn_prep_fixtures import check, commit, git, POSIX, skip, with_env, write


def _prior_first_run(e, st):
    """1 回目を回し、前の回の記録を書く write_rec を作る。"""
    e.base_commit(a_DOT_txt="a\n", b_DOT_txt="b\n", sub__r_DOT_txt="r\n")
    git(e.repo, "switch", "-q", "-c", "feat")
    c1 = commit(e.repo, "one", a_DOT_txt="a\nA\n")
    e.set_gh(c1)
    rc, o1 = e.prep("7")
    check(rc == 0, "1 回目 %r" % o1)
    rec = os.path.join(e.tmp, "rec.json")

    def write_rec(**kw):
        # 前の回の 1 本目の差分のファイル（<前の base>..<前の head>.diff）と、2 本目の差分のファイル
        dn = "%s..%s.diff" % (o1["base"][:7], kw.get("head", c1)[:7])
        # odd: repo の外・改行を含む path を読んだノード（指紋を取れないので、近道を取らない）
        odd = [{"files": [os.path.join(e.repo, "sub", "r.txt"), "./b.txt", "/outside/zzz", "../outside.py", "a.txt\nb.txt"],
                "parts": ["a.txt"]}] if kw.pop("odd", False) else [{"parts": ["a.txt"]}]
        d = {"version": 3, "head": c1, "base": o1["base"], "patchId": o1["patchId"],
             "nodes": odd + [
                       {"key": "same file", "resultStatus": "leaf", "answer": "A", "files": ["sub/r.txt"], "urls": []},
                       {"key": "url moved", "resultStatus": "leaf", "files": ["sub/r.txt"], "urls": ["https://x"], "parts": ["b.txt"]},
                       # GitHub の issue・PR・検索に頼った答えは、ファイルが同じでも使い回さない（gh で読んだ今の状態）
                       {"key": "gh issue", "resultStatus": "leaf", "files": ["sub/r.txt"], "urls": ["https://github.com/o/r/issues/3"]},
                       {"key": "gh search", "resultStatus": "leaf", "files": ["sub/r.txt"], "urls": [],
                        "evidence": [{"path": "https://api.github.com/search/issues?q=x", "line": 0, "quote": "q"}]},
                       # 記録のフォルダの差分は数えず、thread は毎回書き直すので同じとみなさない
                       {"key": "diff and same", "resultStatus": "leaf", "files": [os.path.join(o1["recordDir"], dn), "sub/r.txt"], "urls": []},
                       {"key": "second diff", "resultStatus": "leaf", "files": [os.path.join(o1["recordDir"], "zzzzzzz.." + dn.split("..")[1]), "sub/r.txt"], "urls": []},
                       {"key": "thread", "resultStatus": "leaf", "files": [os.path.join(o1["recordDir"], "7-thread.md"), "sub/r.txt"], "urls": []},
                       {"key": "rel diff", "resultStatus": "leaf", "files": [".git/attention/my-turn/" + dn, "sub/r.txt"], "urls": []},
                       {"key": "diff only", "resultStatus": "leaf", "files": [os.path.join(o1["recordDir"], dn)], "urls": []},
                       # parts に差分のファイルを挙げた URL のノードも、差分が同じときだけ
                       {"key": "url diff part", "resultStatus": "leaf", "files": [" sub/r.txt"], "urls": ["https://x"],
                        "parts": [" " + os.path.join(o1["recordDir"], dn)]}],
             "kind": "K", "general": {"text": "G"},
             "counts": {"stages": {"W6": {"started": 2, "returned": 2, "null": []}}, "allNull": []}}
        d.update(kw)
        with open(rec, "w", encoding="utf-8") as f:
            json.dump(d, f)
    st.c1, st.rec, st.write_rec = c1, rec, write_rec


def _prior_changed_diff(e, st):
    """差分が変わった: 2 つ目の差分・指紋・使い回すノード・根拠の path と反証の根拠。"""
    write_rec, rec, c1 = st.write_rec, st.rec, st.c1
    # 差分が変わった: 2 つ目の差分が出る
    c2 = commit(e.repo, "two", a_DOT_txt="a\nA\nB\n", b_DOT_txt="b2\n")
    e.set_gh(c2)
    write_rec(odd=True)
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and not o["unchanged"] and not o["priorHeadMissing"], "prior 通常 %r" % o)
    check(o["priorHead"] == c1, "priorHead")
    check(o["priorDiff"] == os.path.join(o["recordDir"], "%s..%s.diff" % (c1[:7], c2[:7])), "priorDiff 名")
    t = open(o["priorDiff"], encoding="utf-8").read()
    check(t.startswith("# commits %s..%s\n" % (c1[:7], c2[:7])) and "+B" in t and "+A\n" not in t.split("# diff")[1],
          "2 つ目の差分の中身")
    fps = o["fingerprints"]
    check(set(fps) == {"a.txt", "b.txt", "sub/r.txt"}, "指紋の鍵 %r" % sorted(fps))
    check(fps["a.txt"] == "moved", "a.txt の指紋 %r" % fps)
    check(fps["sub/r.txt"] == "same", "絶対パスの正規化")
    check(fps["b.txt"] == "moved", "b.txt の指紋")
    ru = o["priorReuse"]
    # 差分を読んだノードは、差分の本文が変わったので使い回さない
    check(o["diffSame"] is False, "diffSame %r" % o["diffSame"])
    check(ru and ru["kind"] == "K" and [n["key"] for n in ru["nodes"]] == ["same file"], "使い回せるノードだけを抜く %r" % ru)
    # 根拠（evidence の path）に挙げただけのファイルも読んだ物に数える（<commit>: の頭は外す）
    # （sub/r.txt は PR の外で、根拠にしか挙げていないので、指紋に在るのは根拠を数えた印）
    write_rec(nodes=[{"key": "ev", "resultStatus": "leaf", "files": [], "evidence": [{"path": "b.txt", "line": 1, "quote": "b"}]},
                     {"key": "ev hex", "resultStatus": "leaf", "files": [],
                      "evidence": [{"path": c1[:7] + ":b.txt", "line": 1, "quote": "b"}]},
                     {"key": "ev same", "resultStatus": "leaf", "files": [], "evidence": [{"path": "sub/r.txt", "line": 1, "quote": "r"}]},
                     {"key": "ev same hex", "resultStatus": "leaf", "files": [],
                      "evidence": [{"path": c1[:7] + ":sub/r.txt", "line": 1, "quote": "r"}]}])
    rc, o = e.prep("7", "--prior", rec)
    check("sub/r.txt" in o["fingerprints"] and [n["key"] for n in o["priorReuse"]["nodes"]] == ["ev same", "ev same hex"],
          "根拠の path の指紋と使い回し %r %r" % (sorted(o["fingerprints"]), o["priorReuse"]))
    # 反証（verdict）の根拠のファイルが変わった末端は、使い回すが判定は持ち越さない
    v = {"verdict": "stands", "reason": "r"}
    write_rec(nodes=[{"key": "v moved", "resultStatus": "leaf", "files": ["sub/r.txt"],
                      "verdict": {**v, "evidence": [{"path": "b.txt", "line": 1, "quote": "b"}]}},
                     {"key": "v same", "resultStatus": "leaf", "files": ["sub/r.txt"],
                      "verdict": {**v, "evidence": [{"path": "sub/r.txt", "line": 1, "quote": "r"}]}}])
    rc, o = e.prep("7", "--prior", rec)
    got = {n["key"]: n["verdict"] for n in o["priorReuse"]["nodes"]}
    check(got.get("v moved", 0) is None and (got.get("v same") or {}).get("verdict") == "stands", "反証の根拠と判定 %r" % got)
    st.c2, st.o = c2, o


def _prior_same_patch(e, st):
    """patch-id が同じ・同じ head で記録が欠けた・PR から戻したファイル・消したファイル。"""
    write_rec, c2, o, rec = st.write_rec, st.c2, st.o, st.rec
    # 同じ patch-id: 空 commit を足す → unchanged、2 つ目の差分なし
    c3 = commit(e.repo, "empty")
    e.set_gh(c3)
    write_rec(head=c2, patchId=o["patchId"])
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is True and o["priorDiff"] is None and o["priorHead"] == c2, "unchanged %r" % o)
    # 本文が同じでも、差分のファイルの commit の一覧が育ったので、差分を読んだノードは使い回さない
    check(o["diffSame"] is False and [n["key"] for n in o["priorReuse"]["nodes"]] == ["same file", "url moved"],
          "commit の一覧が育ったときの使い回し %r" % o["priorReuse"])
    # 同じ head で記録が欠けていた: 差分のファイルが同じなので、差分を読んだノードも使い回す
    # （main の clone の相対の path も差分のファイル。差分だけを読んだノードも）
    write_rec(head=c3, patchId=o["patchId"], counts={"stages": {"W6": {"null": ["W6 a"]}}, "allNull": []})
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False and o["diffSame"] is True and [n["key"] for n in o["priorReuse"]["nodes"]]
          == ["same file", "url moved", "diff and same", "rel diff", "diff only", "url diff part"],
          "差分が同じときの使い回し %r" % o["priorReuse"])
    # PR から外した（base に戻した）ファイルの差分も、差分を読んだノードの使い回しを止める
    git(e.repo, "switch", "-q", "-c", "rv")
    git(e.repo, "checkout", o["base"], "--", "b.txt")
    crv = commit(e.repo, "revert b")
    e.set_gh(crv)
    write_rec(head=c3, patchId=o["patchId"])
    rc, o_rv = e.prep("7", "--prior", rec)
    check("b.txt" not in o_rv["changed"] and o_rv["diffSame"] is False
          and [n["key"] for n in o_rv["priorReuse"]["nodes"]] == ["same file"],  # url moved は部品の b.txt が動いた
          "戻したファイルで差分のノードを使い回す %r" % o_rv)
    # 消したファイル（指紋が無い）が在っても、差分のファイルが同じなら差分のノードを使い回す
    os.remove(os.path.join(e.repo, "b.txt"))
    cdel = commit(e.repo, "drop b")
    e.set_gh(cdel)
    rc, o_d = e.prep("7")
    write_rec(head=cdel, patchId=o_d["patchId"], counts={"stages": {"W6": {"null": ["W6 a"]}}, "allNull": []})
    rc, o_d = e.prep("7", "--prior", rec)
    check(o_d["unchanged"] is False and o_d["diffSame"] is True and "b.txt" in o_d["changed"]
          and "diff only" in [n["key"] for n in o_d["priorReuse"]["nodes"]],
          "消したファイルで差分のノード %r" % o_d)
    st.c3, st.cdel, st.o, st.o_d = c3, cdel, o, o_d


def _prior_lock_and_merge(e, st):
    """lock file だけの直しと、base の merge。"""
    write_rec, cdel, o_d, rec, c3 = st.write_rec, st.cdel, st.o_d, st.rec, st.c3
    # lock file だけの直しは本文に載らないが、差分のファイルの stat に載るので使い回さない
    write_rec(head=cdel, patchId=o_d["patchId"])
    write(e.repo, "yarn.lock", "lock\n")  # 件名は同じまま、lock file を足す
    git(e.repo, "add", "-A")
    git(e.repo, "commit", "-q", "--amend", "-m", "drop b")
    clk = git(e.repo, "rev-parse", "HEAD")
    e.set_gh(clk)
    write_rec(head=cdel, patchId=o_d["patchId"], counts={"stages": {"W6": {"null": ["W6 a"]}}, "allNull": []})
    rc, o_d = e.prep("7", "--prior", rec)
    check(o_d["diffSame"] is False, "lock file だけの直しで diffSame %r" % o_d["diffSame"])
    git(e.repo, "switch", "-q", "feat")
    e.set_gh(c3)
    # base を merge しても patch-id が同じ
    git(e.repo, "switch", "-q", "main")
    commit(e.repo, "main moves", m_DOT_txt="m\n")
    git(e.repo, "push", "-q", "origin", "main")
    git(e.repo, "switch", "-q", "feat")
    c4 = commit(e.repo, "x")  # 本物の merge は下
    git(e.repo, "merge", "-q", "--no-edit", "main")
    c5 = git(e.repo, "rev-parse", "HEAD")
    e.set_gh(c5)
    # 前の回の後に base を merge した: 前の head は祖先だが、base の側の動きを 2 本目の差分に載せない
    write_rec(head=c4, patchId="different")
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is False and o["priorDiff"] is None, "merge の後の 2 本目 %r" % o)
    write_rec(head=c3, patchId=None)
    rc, o = e.prep("7")
    write_rec(head=c3, patchId=o["patchId"])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is True and o["priorDiff"] is None, "merge 後の unchanged %r" % o)
    st.c5, st.o = c5, o


def _prior_unreadable_and_versions(e, st):
    """指紋を取れないファイル・臭いの問いの根拠・PR の外のファイル・返らなかった段・記録の版。"""
    write_rec, c3, o, rec = st.write_rec, st.c3, st.o, st.rec
    # 指紋を取れないファイル（repo の外・改行を含む path）か、前の回も今も無いファイル（untracked）を読んだ記録は近道を取らない
    write_rec(head=c3, patchId=o["patchId"], odd=True)
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False, "repo の外を読んだ記録で unchanged %r" % o["unchanged"])
    write(e.repo, "untracked.txt", "u\n")
    write_rec(head=c3, patchId=o["patchId"], nodes=[{"key": "u", "resultStatus": "leaf", "files": ["untracked.txt"]}])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False and o["fingerprints"]["untracked.txt"] == "absent", "untracked を読んだ記録で unchanged %r" % o)
    os.remove(os.path.join(e.repo, "untracked.txt"))
    # 臭いの問いの根拠（ノードでない所の evidence）に挙げたファイルも指紋に入れる（m.txt は main から来た）
    write_rec(head=c3, patchId=o["patchId"], smells=[{"id": "S1", "answer": {"evidence": [{"path": "m.txt", "line": 1, "quote": "m"}]}}])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False and o["fingerprints"].get("m.txt") == "moved", "臭いの根拠のファイルが動いても unchanged %r" % o)
    # patch-id が同じでも、ノードが読んだ PR の外のファイルが前の回の head と違えば近道を取らない（m.txt は main から来た）
    write_rec(head=c3, patchId=o["patchId"], nodes=[{"key": "k", "resultStatus": "leaf", "files": ["m.txt"]}])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False and o["fingerprints"]["m.txt"] == "moved", "外のファイルが動いても unchanged %r" % o)
    # 前の回に結果を返さなかった段が在る記録は、patch-id が同じでも使い回さない
    write_rec(head=c3, patchId=o["patchId"], counts={"stages": {"W6": {"null": ["W6 a"]}}, "allNull": ["W6"]})
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False, "欠けた記録で unchanged %r" % o)
    # 欠けの無い記録は unchanged（下の版の違う記録と比べる）
    write_rec(head=c3, patchId=o["patchId"])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is True and o["priorReuse"] is not None, "欠けの無い記録で unchanged でない %r" % o)
    # 版の違う記録（版 1: checked の中の files・evidence の at）は使い回さず、近道も取らない
    write_rec(head=c3, patchId=o["patchId"], version=1)
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is False and o["priorReuse"] is None and o["priorHead"] == c3,
          "版 1 の記録を使い回した %r" % o)
    # 1 つ前の版 2 の記録も使い回さない
    write_rec(head=c3, patchId=o["patchId"], version=2)
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is False and o["priorReuse"] is None, "版 2 の記録を使い回した %r" % o)
    st.o = o


def _prior_missing_and_whitespace(e, st):
    """記録の欠け・壊れた counts・字下げと改行の字だけの直し。"""
    write_rec, c5, o, rec, c3 = st.write_rec, st.c5, st.o, st.rec, st.c3
    # 同じ head で記録が欠けていた: 掘り直すが、空の 2 本目の差分は作らない
    write_rec(head=c5, patchId=o["patchId"], counts={"stages": {"W6": {"null": ["W6 a"]}}, "allNull": []})
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False and o["priorDiff"] is None, "同じ head の 2 本目 %r" % o)
    # 段の一部のノードだけが返らなかった記録も欠けている
    write_rec(head=c3, patchId=o["patchId"], counts={"stages": {"W6": {"started": 3, "returned": 2, "null": ["W6 b"]}}, "allNull": []})
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False, "一部が落ちた記録で unchanged %r" % o)
    # counts の形が壊れた記録でも止まらず、使い回さない
    write_rec(head=c3, patchId=o["patchId"], counts=["W6"])
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is False, "壊れた counts %r" % o)
    # 字下げだけの直しは「変わっていない」にしない
    write_rec(head=c5, patchId=o["patchId"])
    c6 = commit(e.repo, "indent", a_DOT_txt="a\n  A\nB\n")
    e.set_gh(c6)
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False, "字下げだけで unchanged %r" % o)
    # 改行の字（LF→CRLF）だけの直しも「変わっていない」にしない（PR が足したファイルだけを CRLF にする）
    cn = commit(e.repo, "new file", n_DOT_txt="x\ny\n")
    e.set_gh(cn)
    rc, o = e.prep("7")
    write_rec(head=cn, patchId=o["patchId"])
    c7 = commit(e.repo, "crlf", n_DOT_txt="x\r\ny\r\n")
    e.set_gh(c7)
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is False, "CRLF だけで unchanged %r" % o)


def _prior_rebase_and_rules(e, st):
    """rebase の後・前の head が無い・読めない記録・決まりの文書が変わった。"""
    write_rec, rec = st.write_rec, st.rec
    # rebase の後（前の head が今の head の祖先でない）: base の側の動きを載せた 2 本目の差分を作らない
    git(e.repo, "switch", "-q", "-c", "other", "main")
    cx = commit(e.repo, "elsewhere", z_DOT_txt="z\n")
    git(e.repo, "switch", "-q", "feat")
    write_rec(head=cx, patchId="different")
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["priorHeadMissing"] is False and o["priorHead"] == cx and o["priorDiff"] is None,
          "rebase の後の 2 本目 %r" % o)
    # 前回の head がこの repo に無い
    write_rec(head="1" * 40, patchId="different")
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["priorHeadMissing"] is True and o["priorDiff"] is None and o["priorHead"] == "1" * 40,
          "priorHeadMissing %r" % o)
    check(o["priorReuse"] is None, "前回の head が無いときは使い回さない")
    check(all(v != "same" for v in o["fingerprints"].values()), "missing 時の指紋")
    # 読めない記録
    with open(rec, "w") as f:
        f.write("{nope")
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["priorUnreadable"] and o["priorHead"] is None and o["priorReuse"] is None
          and o["priorDiff"] is None, "読めない記録で前の回が無い扱いにならない %r" % o)
    # base の側で決まりの文書（段が従う REVIEW.md）が変わった: PR の patch-id が同じでも近道を取らない
    rc, o = e.prep("7")
    write_rec(head=git(e.repo, "rev-parse", "HEAD"), patchId=o["patchId"], nodes=[])
    rc, o = e.prep("7", "--prior", rec)
    check(o["unchanged"] is True, "決まりの文書の前に unchanged でない %r" % o)
    git(e.repo, "switch", "-q", "main")
    commit(e.repo, "rules", REVIEW_DOT_md="review\n")
    git(e.repo, "push", "-q", "origin", "main")
    git(e.repo, "switch", "-q", "feat")
    git(e.repo, "merge", "-q", "--no-edit", "main")
    e.set_gh(git(e.repo, "rev-parse", "HEAD"))
    rc, o = e.prep("7", "--prior", rec)
    check(rc == 0 and o["unchanged"] is False and o["fingerprints"].get("REVIEW.md") == "moved"
          and "REVIEW.md" in [r["path"] for r in o["rules"]], "決まりの文書が変わっても unchanged %r" % o)


def case_prior():
    def body(e):
        st = types.SimpleNamespace()   # 段から後ろの段へ渡す値
        for step in (_prior_first_run, _prior_changed_diff, _prior_same_patch, _prior_lock_and_merge,
                     _prior_unreadable_and_versions, _prior_missing_and_whitespace, _prior_rebase_and_rules):
            step(e, st)
    if not POSIX:
        return skip("prior")
    with_env(body)
