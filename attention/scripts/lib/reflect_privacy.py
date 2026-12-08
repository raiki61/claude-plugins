"""/reflect の材料のうち、非公開のリポジトリの名前と番号を集め、AI の書いたフィールドに漏れていないかを見る所
（reflect.py から分けた。分け方は attention/docs/code-layout.md）。
"""

import re

import reflect_github  # gh で使えるアカウントと gh の呼び口（gh_logins・gh_env・run）


# ---- 材料 ------------------------------------------------------------------------


def repo_private(label):
    """そのリポジトリが非公開か。gh で使えるどのアカウントでも決められなければ、非公開として扱う（書かない側に倒す）。"""
    if "/" not in label:
        return True
    for login in reflect_github.gh_logins():
        raw = (reflect_github.run(["gh", "api", f"repos/{label}", "--jq", ".private"], env=reflect_github.gh_env(login)) or "").strip()
        if raw in ("true", "false"):
            return raw == "true"
    return True


def privacy(commit_rows, gh_rows, ask=repo_private, local=()):
    """非公開のリポジトリの名前と、そこで出てきた PR・issue の番号。AI の文に書かせない（render が見る）。

    公開・非公開は、GitHub の動きの記録の public の印を先に使い、ないリポジトリだけ問い合わせる。local は会話の
    作業フォルダのリポジトリ [(呼び名, origin が github.com か, そこでの会話の文)]——commit のないリポジトリも、フォルダの
    名前と会話が AI に渡る。github.com でないものは問い合わせずに非公開で、非公開のリポジトリの会話の文に出た番号も集める。
    動きの記録は、ページで切った後の 200 件でなく全件を見る。origin のないリポジトリ（呼び名に / がない。commit の側から
    来る。作業フォルダが消えた会話の呼び名 "" も）は名前を並べない——フォルダの名前は docs・notes などの一般の語で、書けなく
    なる。番号は集める。"""
    known = {}
    for g in gh_rows:
        for r in g.get("all_events") or g["events"]:
            if r.get("repo"):
                known.setdefault(r["repo"], bool(r.get("private")))
    for label, hub, _texts in local:
        if label not in known:
            known[label] = ask(label) if hub else True
    for c in commit_rows:
        if c["repo"] not in known:
            known[c["repo"]] = ask(c["repo"]) if "/" in c["repo"] else True
        c["private"] = known[c["repo"]]
    # 検索の API の項目は公開・非公開の印を持たないので、リポジトリごとに問い合わせる
    found = [it for g in gh_rows for it in ((g.get("search") or {}).get("items") or [])]
    for it in found:
        if it.get("repo") and it["repo"] not in known:
            known[it["repo"]] = ask(it["repo"])
        it["private"] = known.get(it.get("repo"), True)
    repos = sorted(k for k, v in known.items() if v and "/" in k)
    private_rows = [r for g in gh_rows for r in g.get("all_events") or g["events"] if r.get("private")]
    private_rows += [it for it in found if it["private"]]
    # 題の中の番号も AI に渡る（revert の PR の題「Revert "fix: x (#811)"」など）
    numbers = {r["number"] for r in private_rows if r.get("number")}
    numbers |= {n for r in private_rows for n in ref_numbers(r.get("title"))}
    numbers |= {int(n) for c in commit_rows if c["private"] for x in c["commits"] for n in ref_numbers(x["subject"])}
    numbers |= {n for label, _hub, texts in local if known[label] for t in texts for n in ref_numbers(t)}
    return {"repos": repos, "numbers": sorted(numbers)}


# 非公開の番号を集める・フィールドの文から探す用。lib/ghtext.py の refs（コードと引用の中を数えない）より広く、
# 「PR 12」の形も、コードの中の #12 も当てる——ここは漏れを防ぐ側なので、外すより当て過ぎに倒す。PR・issue の前の
# 切れ目は ASCII の英数字で見る（\b は日本語の字も語に数え、「このPR 12」を見逃す）。全角の ＃ も当てる。
# 呼び方は PR・PRs・issue・issues・pull request・pull/12・プルリク・イシューで、間に空白・#・-・/・:・括弧・no.・
# 番号を挟んでよい（PR: 12、PR（12）、PR番号 12、issue no. 12）。続けて並べた番号（PR 12・13、#5 と #6、issues 3, 4）と
# 範囲（PR 12〜14、#12-14）も当てる——最初の 1 つだけだと後ろの番号が漏れる
REF = re.compile(r"(?:[#＃]|(?<![A-Za-z0-9_])(?:pull[\s-]*requests?|prs?|issues?|pull|プルリク(?:エスト)?|イシュー)"
                 r"(?![A-Za-z])[\s#＃/:：(（-]*(?:(?:no\.?|番号)[\s#＃:：]*)?)"
                 r"(\d+(?:\s*(?:[・、,/〜～~–-]|and|と)\s*[#＃]?\d+)*)", re.I)


def ref_numbers(text):
    """文に出てくる PR・issue の番号（REF の当て方）"""
    return {int(n) for m in REF.findall(text or "") for n in re.findall(r"\d+", m)}


def _field_texts(v):
    """フィールド（文字列・並び・辞書の入れ子）の中の文字列を、出てくる順に並べる。"""
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [t for x in v for t in _field_texts(x)]
    if isinstance(v, dict):
        return [t for x in v.values() for t in _field_texts(x)]
    return []


def _word_pattern(n):
    """名前 n を語の切れ目で当てる正規表現。名前が一般の語のとき、id の「unknown-one」のような語の一部に当てない。
    切れ目は ASCII の英数字で見る——\\w は日本語の字も語に数え、「secret-appで直した」の名前を見逃す。
    名前そのものに - を含むもの（secret-app）は一般の語でないので、- も切れ目に数える（id の「fix-secret-app」に当てる）"""
    edge = "A-Za-z0-9_" if "-" in n else "A-Za-z0-9_-"
    return rf"(?<![{edge}])" + re.escape(n) + rf"(?![{edge}])"


def _name_leaks(repos, text):
    """text に書かれている非公開のリポジトリの名前（owner/名前 と、4 字以上の名前だけ）の誤り。GitHub の名前は大小を区別しない。"""
    errs = []
    for repo in repos:
        names = {repo} | ({repo.split("/", 1)[1]} if "/" in repo and len(repo.split("/", 1)[1]) >= 4 else set())
        hit = sorted(n for n in names if re.search(_word_pattern(n), text, re.I))
        if hit:
            errs.append(f"非公開のリポジトリの名前を書いている: {'、'.join(hit)}")
    return errs


def leaks(fields, data):
    """フィールドの文に、非公開のリポジトリの名前・番号が入っていれば、その誤りを並べる。"""
    priv = data.get("private") or {}
    text = "\n".join(_field_texts(fields))
    errs = _name_leaks(priv.get("repos") or [], text)
    nums = set(priv.get("numbers") or [])
    hit = sorted(ref_numbers(text) & nums)
    if hit:
        errs.append("非公開のリポジトリの PR・issue の番号を書いている: " + "、".join(f"#{n}" for n in hit))
    if errs:
        errs.append("非公開のリポジトリの件は、番号・名前・件名でなく、何の作業か・どのくらいの量か・言いたいことで書く")
    return errs
