"""/my-turn の下ごしらえ（my-turn-prep.py）の段 0 の足し。掘る段の目が読む値を、差分から機械で数える。

- lines: ファイルの区分（impl・test・check・ci・docs・config・generated）ごとの足した行と消した行。
- deletedTests: base にあって head にない試験の関数・ケースと、名前を取れない試験のファイル。
- 決まりの文書の広げ: architecture.md・CONTRIBUTING.md・ADR・台帳のような、規約の文書の外の決まり。
- identitySignals: 権限・秘密の値・IAM に触る足した行。
"""

import re

import my_turn_git


# ---- 段 0 の足し（lines・deletedTests・決まりの文書の広げ・identitySignals）----
# git が失敗するとどれも my_turn_git.Stop を出す。呼び手（my-turn-prep.py の _stage0）が拾い、下ごしらえを止めずに空の値と stage0Errors に訳を足す


CLASSES = ("impl", "test", "check", "ci", "docs", "config", "generated")
# ファイルの区分の表。上から順に当てる（最初に当たったもの）。残りは impl
TEST_DIRS = ("tests", "test", "__tests__")
TEST_NAME_RE = re.compile(r"(^test_.*\.py$|_test\.[^/]+$|\.test\.[^/]+$|\.spec\.[^/]+$)")
CHECK_RE = re.compile(r"(^|/)scripts/check[^/]*$|(^|/)[^/]*lint[^/]*$|(^|/)\.pre-commit-config\.yaml$|(^|/)[^/]*check[^/]*\.(py|sh|mjs)$")
DOC_EXTS = (".md", ".rst", ".txt")
CONFIG_EXTS = (".json", ".toml", ".yaml", ".yml", ".ini", ".cfg")


def classify(path, binary=False):
    """ファイルの path から区分（CLASSES のどれか）を返す。lock file と数えられない（バイナリ）ものは generated。"""
    base = path.rsplit("/", 1)[-1]
    parts = path.split("/")
    if my_turn_git.is_lock(path) or binary:
        return "generated"
    if path.startswith(".github/"):
        return "ci"
    if any(d in TEST_DIRS for d in parts[:-1]) or TEST_NAME_RE.search(base):
        return "test"
    if CHECK_RE.search(path):
        return "check"
    if base.endswith(DOC_EXTS) or "docs" in parts[:-1]:
        return "docs"
    if base.endswith(CONFIG_EXTS):
        return "config"
    return "impl"


def numstat_rows(a, b):
    """git diff --numstat（差分の本文と同じ範囲）の行: [(足した行, 消した行, path, バイナリか)]。"""
    out = my_turn_git.must_git(*my_turn_git.QUOTE_OFF, "diff", *my_turn_git.DIFF_PLAIN, "--no-renames", "--numstat", "-z", a, b)
    rows = []
    for rec in out.split("\0"):
        m = re.match(r"^(\d+|-)\t(\d+|-)\t(.+)$", rec, re.S)
        if m:
            binary = m.group(1) == "-"
            rows.append((0 if binary else int(m.group(1)), 0 if binary else int(m.group(2)), m.group(3), binary))
    return rows


def count_lines(a, b):
    by = {c: {"added": 0, "deleted": 0, "files": 0} for c in CLASSES}
    for add, dele, path, binary in numstat_rows(a, b):
        e = by[classify(path, binary)]
        e["added"] += add
        e["deleted"] += dele
        e["files"] += 1
    impl_added = by["impl"]["added"]
    ratio = round((by["test"]["added"] + by["check"]["added"]) / impl_added, 2) if impl_added else None
    return {"byClass": by, "testToImpl": ratio}


# 言語ごとの、試験の名前の取り出し
def _names_py(text):
    return re.findall(r"def\s+(test_\w+)", text)


def _names_js(text):
    return [m.group(2) for m in re.finditer(r"\b(?:it|test|describe)\(\s*(['\"`])(.+?)\1", text)]


def _names_go(text):
    return re.findall(r"func\s+(Test\w+)", text)


def _names_rust(text):
    lines, out = text.split("\n"), []
    for i, ln in enumerate(lines[:-1]):
        if ln.strip().startswith("#[test]"):
            m = re.search(r"\bfn\s+(\w+)", lines[i + 1])
            if m:
                out.append(m.group(1))
    return out


def _names_sh(text):
    return re.findall(r"^(\w+)\s*\(\)", text, re.M)


TEST_NAME_PATTERNS = (
    ((".py",), _names_py),
    ((".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"), _names_js),
    ((".go",), _names_go),
    ((".rs",), _names_rust),
    ((".sh",), _names_sh),
)


def test_name_finder(path):
    for exts, fn in TEST_NAME_PATTERNS:
        if path.endswith(exts):
            return fn
    return None


def deleted_tests(changed, base, head):
    """base にあって head にない試験の関数・ケース。ファイルごと消えたものは files にも、中の名前は names にも載せる。
    名前を取れない言語の試験のファイル（base にあるもの）は uncounted。"""
    from collections import Counter
    files, names, uncounted = [], [], []
    for path in changed:
        if classify(path) != "test":
            continue
        old, new = my_turn_git.show_text(base, path), my_turn_git.show_text(head, path)
        if old is None:
            continue  # base にない（足した）試験は、消えようがない
        if new is None:
            files.append(path)
        find = test_name_finder(path)
        if find is None:
            uncounted.append(path)
            continue
        gone = Counter(find(old)) - Counter(find(new or ""))
        for name in find(old):  # base に出る順で、足りない数だけ数える
            if gone[name] > 0:
                gone[name] -= 1
                names.append({"path": path, "name": name})
    return {"files": files, "names": names, "uncounted": uncounted}


RULE_EXTRA_NAMES = ("architecture.md", "ARCHITECTURE.md", "CONTRIBUTING.md")
ADR_DIRS = ("docs/adr/", "adr/", "doc/adr/", "docs/decisions/", "decisions/")
LEDGER_WORDS = ("ledger", "台帳", "decisions")
RULES_EXTRA_CAP = 40


def extra_rule_paths(changed, base, old):
    """決まりの文書に足すもの（base の版）: 構成・貢献の文書、ADR のフォルダの下、名前に ledger・台帳・decisions を含むもの。
    (足す path の一覧〔上限で切った後〕, 上限で外した数)。old は今までの決まりの path（重ねて足さない）。"""
    dirs = {""} | my_turn_git.ancestor_dirs(changed)
    tree = my_turn_git.must_git(*my_turn_git.QUOTE_OFF, "ls-tree", "-r", "--name-only", "-z", base)
    found = set()
    for p in tree.split("\0"):
        if not p:
            continue
        d, _, name = p.rpartition("/")
        if (d in dirs and (name in RULE_EXTRA_NAMES or any(w in name.lower() for w in LEDGER_WORDS))
                or p.startswith(ADR_DIRS)):
            found.add(p)
    keep = sorted(found - set(old), key=lambda p: (p.split("/")[:-1], p.rsplit("/", 1)[-1]))
    return keep[:RULES_EXTRA_CAP], max(0, len(keep) - RULES_EXTRA_CAP)


SIGNAL_CAP = 50
SIGNAL_TEXT_MAX = 200
WORKFLOW_RE = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
PERM_KEY_RE = re.compile(r"^\s*(permissions\s*:|id-token\s*:|[\w-]+\s*:\s*write\b)")
SECRETS_RE = re.compile(r"secrets\.")
SETTING_NAME_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Z0-9_]*(?:TOKEN|API_KEY|SECRET|PRIVATE_KEY|CREDENTIALS?)[A-Z0-9_]*(?![A-Za-z0-9_])")
IAM_PATH_RE = re.compile(r"(^|[/_.-])iam([/_.-]|$)", re.I)
TF_IAM_RE = re.compile(r"aws_iam_|google_.*_iam|azurerm_role")
K8S_ROLE_RE = re.compile(r"^\s*kind\s*:\s*(Cluster)?Role(Binding)?\b")


def signal_of(path, text):
    if WORKFLOW_RE.match(path) and PERM_KEY_RE.search(text):
        return True
    if SECRETS_RE.search(text) or SETTING_NAME_RE.search(text) or K8S_ROLE_RE.search(text):
        return True
    if path.endswith(".tf") and TF_IAM_RE.search(text):
        return True
    return bool(IAM_PATH_RE.search(path)) and bool(text.strip())


def identity_signals(base, head):
    """差分（-U0）が足した行のうち、新しい身元・権限の印に見えるもの。(一覧〔上限で切った後〕, 上限で外した数)。"""
    rc, raw = my_turn_git.git_bytes(*my_turn_git.QUOTE_OFF, "diff", *my_turn_git.DIFF_PLAIN, "--no-renames", "-U0", base, head)
    if rc != 0:
        raise my_turn_git.Stop("git-failed", "git diff -U0 が失敗しました")
    found, path, ln, skip = [], None, 0, False
    for row in raw.decode("utf-8", "replace").split("\n"):
        if row.startswith("diff --git "):
            path, skip = None, False
        elif row.startswith("+++ "):
            path = row[4:].rstrip("\r")
            path = path[2:] if path.startswith("b/") else None  # /dev/null（消したファイル）は足した行がない
            skip = bool(path) and my_turn_git.is_lock(path)
        elif row.startswith("@@"):
            m = re.match(r"^@@ -\S+ \+(\d+)", row)
            ln = int(m.group(1)) if m else 0
        elif row.startswith("+") and path and not skip:
            text = row[1:].strip()
            if signal_of(path, text):
                found.append({"path": path, "line": ln, "text": text[:SIGNAL_TEXT_MAX]})
            ln += 1
    return found[:SIGNAL_CAP], max(0, len(found) - SIGNAL_CAP)
