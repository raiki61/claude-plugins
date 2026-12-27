#!/usr/bin/env python3
"""文書とコメントが `` ` `` で囲んで名指す大文字の名（機械の定数）が、このリポジトリのコードに実在するかを見る。

手順書・README は「正本は `QUESTION_KINDS`」の形で写しを持たない作りにしてあるが、名指した先が在るかを誰も見ていなかった
——改名すれば、文書だけが消えた名を指したまま残り、読む人はそこへ探しに行って何も見つけられない。

決まり（この検査と対にする。赤の出力にも同じ直し方を出す）: 文書が外の名（外の仕様・外のツールの環境変数・HTTP の値など。
このリポジトリのコードが定めない名）を `` ` `` で囲んで名指すときは、同じファイルのどこかで、名の直後の括弧の中に出典の URL を書く
（例: `AUTH_REQUIRED`（A2A の TaskState の値。https://a2a-protocol.org/latest/specification/ ））。印の付いた名は、そのファイルの中では
どこに書いても数えない。出典はこのリポジトリの外の URL に限る（このリポジトリの URL は、内部の名を外の名と言い張る形になるので印に数えない）。
印は書き手の申告で、機械が見るのは URL がこのリポジトリの物でないことだけ（名が本当に外の名かは見ない。除外の表と同じく、見直しで確かめる）。
除外の表 EXTERNAL_NAMES（隣の doc_symbols_names.py）は、書き手が直せない文書（ADR などの記録）と表に在る今の名のために残す。新しい外の名は文書に印を付ける
（2026-12-06、タスク 1a899f。表に 1 行足すだけの直しが同じ日に 3 回〔run 47620822955・run 47638430237・GET〕main の CI を赤にした後で、
赤は main に入った後に見つかり、表は点検の受け持ちで書き手の部署が直せなかった）。

回すのは 2 か所: 軽い検査（scripts/light-check.sh。--land のゲートと main への push の前のフック）と、main に入った後の CI（tests/py/test_repo_docs.py）。走るのは 1 秒ほど（2026-12-06 の実測で 0.6 秒）。引数はリポジトリのルート（無ければこのファイルの 1 つ上）。終わりの値: 0 は緑、1 は赤。
"""
import dataclasses
import pathlib
import re
import sys
from collections.abc import Collection, Iterable, Sequence

from doc_symbols_names import EXTERNAL_NAMES, EXTERNAL_PREFIX, GONE_NAMES

# **Windows の既定の標準出力は cp1252**（日本語 Windows なら cp932）で、日本語を print すると
# UnicodeEncodeError で落ちる。このリポジトリの検証器は同じ 3 行を既に持っている——**読む側だけ直して
# 書く側を直していなかった**（実測 2026-09-13: 今日足したチェック 4 本が windows-latest だけで落ちた。
# しかも落ちたのは合格の行を print するところ）。
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# **アンダースコアを要求するな。** 要求していたとき、`MATERIALS` / `REVIEWS` / `LABELS` /
# `STATUS` を同じ体裁で名指ししている箇所が 1 つも検査されなかった。
TOKEN = r"`([A-Z][A-Z0-9_]{2,})`"
# 外の名の印（頭の docstring の決まり）: 名の直後の括弧（全角か半角）の中で、ほかの `` ` ``・閉じ括弧・改行を挟まずに 80 字以内に
# 出典の URL が始まる形。括弧の外の URL や、同じ行の別の名の後ろの URL は数えない（印の無い名まで黙らせないため）
MARK = r"`([A-Z][A-Z0-9_]{2,})`\s*[（(][^`）)\n]{0,80}?(https?://[^\s）)]+)"
HOME = "raiki61/claude-plugins"  # github.com・raw.githubusercontent.com・api.github.com/repos のどれの URL も含む
# **ファイル名つきの名指しは、そのファイルに在ることを要求する。** 定義を全ファイル横断の
# 平坦な集合で持っていたとき、review-record.py の MATERIALS を改名しても
# `firstread-record.py`（2026-12-16 に外した）の同名定数で満たされて全件緑だった（実測。同名の定義は 10 個ある）。
# `targets()` が今周採った「域を持ち回って組で照合する」と同じ形にする。
# **行単位でなく隣接で取る**——同じ行に別のファイル名が在るだけで組にすると誤検出になる
# （実測: `comment-ratio.sh` に触れた行の、別の台本の定数が「そのファイルに無い」と出た）。
PAIR = r"`([A-Za-z0-9_.-]+\.(?:py|sh))`\s*(?:の)?\s*`([A-Z][A-Z0-9_]{2,})`"
_q = "`"   # 自己検査と例の文は字で組む（`` ` `` で囲んだ名をこのファイルに書くと、このファイル自身が名指しとして数えられる）
# 赤の出力が書き手に見せる例（ソースに囲んだ名を書くと、このファイルが例の名を名指したと数え、除外の表の行を使用済みに保つ）
EXAMPLE = f"{_q}GET{_q}（HTTP のメソッド。https://www.rfc-editor.org/rfc/rfc9110 ）"


# ---- 読むファイル ----

# ルートの tests/run.sh は検査の本体を tests/run/ の部品に分けて source する（tests/layout.md）ので、部品も同じ 1 本の台本として読む
# ——tests/run.sh だけを読むと頭の部分しか見えず、部品の定数・コメント・合格の印が黙って外れる
def run_parts(root: pathlib.Path) -> list[pathlib.Path]:
    return [root / "tests/run.sh", *sorted((root / "tests/run").glob("*.sh"))]


# **名指しする側は文書だけではない。** 削除した定数を「正本」と呼ぶコメントが `tests/run.sh` に、
# 削除したチェックを「今も効いている」と述べたコメントが `scripts/*.py` に残ったことがある。
# **定義を持つ側も `scripts/*.py` だけではない**——検査スイートの定数も shell の定数も名指しされる。
# **定義の置き場を「どのプラグインか」で絞らない。** graphloops だけを足していたので、
# attention の `REPO_TAIL` を文書が名指しした周に「在るべき場所に無い」と出た（実測 2026-09-16）——
# 名指しは正しく、定義も在り、チェックの見る面だけが狭かった。プラグインの python は全部見る。
# **名前を並べない**（下の「手書きの列挙を持たない」と同じ理由）——プラグインの在り処は
# `*/.claude-plugin` が持っているので、そこから導く。1 つ足した周に黙って外れない。
# ルートの tests/ の .py（試験の部品の `CASES` などを tests/layout.md が名指す）と、プラグインの .js・.mjs（2026-12-14 に消した attention の
# workflows/ の台本の定数を文書が名指していた）も定義の置き場に数える。前は works のコードの同じ名の定数で偶然に満たされていて、2026-12-09 に works を消して見えた
def code_files(root: pathlib.Path) -> list[pathlib.Path]:
    """定義を探すファイル。"""
    plugins = sorted(m.parent for m in root.glob("*/.claude-plugin"))
    return [*sorted((root / "scripts").glob("*.py")), *sorted((root / "scripts").glob("*.sh")), *run_parts(root),
            *sorted((root / "tests").glob("*.py")),
            *(q for d in plugins for suffix in ("py", "sh", "js", "mjs") for q in sorted(d.rglob(f"*.{suffix}"))
              if "node_modules" not in q.parts)]


# 書いた日の名指しを残す歴史の文書の置き場（チェックの外）
HISTORY = (
    # works-dispatch の計画の記録は、後で名を替えても書き直さない（2026-10-09 の掃除: 計画の記録だけを直す commit が名を足すだけで、
    # 本物の食い違いを 1 件も捕まえなかった）
    "works-dispatch/docs/plans/",
    # 試しの記録（docs/trials/ の日付で始まる物）は、試した日の環境と名指しを残す。2026-10-16 の 3 回目の記録が Windows の VM の台本
    # （docs/trials/windows-vm/vm.sh）の環境変数 CLAUDE_ACCOUNT を名指しして、main の CI を赤にした。
    # 今の手順を書く docs/trials/windows-vm.md はチェックの中に残す
    "docs/trials/2",
)


# **手書きの列挙を持たない。** 以前ここに 6 ファイルを並べていたとき、名指しの置き場が
# 増えた周にチェックが黙って外れた（実測: 列挙の外の 2 ファイルに実在しない名前を書いても全件緑）。
# 対象は「文書とコメントが在る場所」全部から導く。除外は名前の表でなく**接頭辞**で持つので、
# 別プラグインの環境変数（`COLDREAD_*` 7 個）が 1 項で収まる。
def naming_files(root: pathlib.Path) -> list[pathlib.Path]:
    """名指しを探すファイル（文書とコメントの在る場所）。"""
    docs = [p for p in sorted(root.rglob("*.md"))
            if ".git" not in p.parts and not p.relative_to(root).as_posix().startswith(HISTORY)]
    return [*docs, *sorted((root / "scripts").glob("*.py")), *run_parts(root)]


# ---- 字から名を拾う ----

def marked(text: str) -> set[str]:
    """文書が出典の URL で外の名と印を付けた名。このリポジトリの URL は印に数えない（内部の名を外の名と言い張れないように）"""
    return {n for n, url in re.findall(MARK, text) if HOME not in url.lower()}


def defined(text: str) -> set[str]:
    """行頭の代入が定める大文字の名。**組の代入（`A, B = 1, 2`）も定義に数える**——1 つずつの代入だけを見ていたとき、
    chain.py の `KIND_CLOSED, KIND_HALTED, … = …` を名指した concepts.md が「在るべき場所に無い」と出た（定義は在った）。
    JavaScript の `const X =`・`let X =`・`var X =` も数える（attention の workflows/ の台本の定数を文書が名指す）。
    型の注記の付いた代入（`X: 型 = …`）も数える（型の検査 mypy の strict に入れたファイルは、値から型の決まらない定数に注記を書く）"""
    return {n.strip() for m in re.findall(r"^(?:(?:const|let|var)\s+)?([A-Z][A-Z0-9_]*(?:\s*,\s*[A-Z][A-Z0-9_]*)*)\s*(?::[^=\n]+)?=(?!=)", text, re.M)
            for n in m.split(",")}


def found_in(files: Iterable[pathlib.Path], pattern: str, flags: int = 0) -> set[str]:
    """ファイルの並びの本文から、pattern に当たる字の集まり。"""
    return {hit for p in files for hit in re.findall(pattern, p.read_text(encoding="utf-8", errors="replace"), flags)}


# ---- コードに在る名 ----

# 台本の検査の合格の印（`expect_output 0 "LAND_CHECK_OK" …` の期待文字列）も、文書が検査を指す名として名指す。
# 代入の行は無いので、印として台本に在れば実在と見る（除外の表に足さない——印を改名すれば文書の側が赤くなる）。
# 拾うのは `_OK` で終わる印だけ——期待文字列には環境変数の名（`COLDREAD_MAX_LEN`）も並ぶので、全部を拾うと接頭辞の除外と重なる
# ルートの tests/ と scripts/ の python の台本が `print("PLUGIN_VALIDATE_OK", …)` の形で出す合格の印も同じ扱いにする。CI の validate の job が
# tests/plugin-validate.py を直に回し、tests/run.sh の expect_output を通らないので、上の拾い方では外れて main の CI が赤になった
# （run 46262828115。docs/standards/plugin-manifest.md が名指す）。拾うのは同じく `_OK` で終わる印だけ
def success_marks(root: pathlib.Path) -> set[str]:
    """検査の台本が出す合格の印。"""
    expected = found_in(run_parts(root), r'^expect_output \d+ "([A-Z][A-Z0-9_]*_OK)"', re.M)
    assert "LAND_CHECK_OK" in expected, "自己検査: 台本の合格の印の拾い方が、メインブランチに入れるゲートの検査の印を外す"
    scripts = [p for folder in ("tests", "scripts") for p in sorted((root / folder).glob("*.py"))]
    printed = found_in(scripts, r'^\s*print\(\s*"([A-Z][A-Z0-9_]*_OK)"', re.M)
    assert {"PLUGIN_VALIDATE_OK", "DOC_SYMBOLS_OK"} <= printed, "自己検査: tests/ と scripts/ の台本が出す合格の印の拾い方が、plugin-validate.py かこの検査の印を外す"
    return expected | printed


# rent-or-buy の RENT_OR_BUY_ で始まる名も環境変数で、`env.get("RENT_OR_BUY_PRICES")` の形で読み、名の代入の行は無い。
# 同じく rent-or-buy のコード（.py と拡張子の無い bin/rent-or-buy）のどこかに字で在れば実在と見る
# multi-account（プラグインでない部品。上の code_files の */.claude-plugin から導く面に入らない）の MULTI_ACCOUNT_ で始まる名も環境変数で、
# 定数の値として字で持つ（SETTINGS_ENV = "MULTI_ACCOUNT_CONFIG"）。部品の .py のどこかに字で在れば実在と見る
def environment_names(root: pathlib.Path) -> set[str]:
    """rent-or-buy と multi-account のコードが字で持つ、環境変数の名。"""
    rent = found_in([q for q in sorted((root / "rent-or-buy").rglob("*")) if q.is_file() and (q.suffix == ".py" or q.parent.name == "bin")],
                    r"\bRENT_OR_BUY_[A-Z0-9_]+")
    assert {"RENT_OR_BUY_PRICES", "RENT_OR_BUY_RECORD"} <= rent, "rent-or-buy のコードから環境変数の名を拾えていない（走査が壊れている）"
    accounts = found_in(sorted((root / "libs" / "multi-account").glob("*.py")), r"\bMULTI_ACCOUNT_[A-Z0-9_]+")
    assert {"MULTI_ACCOUNT_CONFIG", "MULTI_ACCOUNT_GH_OWNERS"} <= accounts, "multi-account のコードから環境変数の名を拾えていない（走査が壊れている）"
    return rent | accounts


@dataclasses.dataclass(frozen=True)
class Known:
    """コードに在る名。by_file はファイルの名前ごとの定義、names は全部の定義と合格の印、env_names は環境変数の名。"""
    by_file: dict[str, set[str]]
    names: set[str]
    env_names: set[str]

    def covers(self, token: str) -> bool:
        """名指した名が、コードに在るか、除外の表に在るか。"""
        return (token.startswith(EXTERNAL_PREFIX) or token in EXTERNAL_NAMES or token in GONE_NAMES
                or token in self.names or token in self.env_names)

    def wrong_pairs(self, pairs: Iterable[tuple[str, str]], label: str) -> list[str]:
        """名指しされたファイルにその定数が無い組と、名指しされたファイルがこの検査の読むコード（code_files）に無い組を返す。
        **ファイルが無い組も黙って外さない**——前は by_file に在る組だけを見ていたので、ファイルを消すか改名すると、そのファイルを
        名指す組は全部検査の外に落ちて緑のままだった（2026-12-16、タスク b77413。タスク 875bc0 の deep-review の指摘）。
        **自己検査のために関数にしてある**——実在の組が当たらない限り、外からは論理が効いているか測れない。"""
        return [f"{label}: {tok}（{fn} に無い）" if fn in self.by_file
                else f"{label}: {tok}（名指した {fn} が、この検査の読むコードに無い。消したか改名したなら名指しを直し、"
                     "在るのに読まれていないなら scripts/doc-symbols.py の code_files に置き場を足す）"
                for fn, tok in pairs if tok not in self.by_file.get(fn, ())]


def read_known(root: pathlib.Path) -> Known:
    by_file: dict[str, set[str]] = {}
    parts = run_parts(root)
    for p in code_files(root):
        # 同じ名前のファイル（tests/run.sh と、ほかのプラグインの tests/run.sh など）は和で持つ——上書きすると先に読んだ方の定数が消える。
        # tests/run/ の部品は tests/run.sh の一部なので run.sh の名前で持つ（文書の「`run.sh` の `X`」が部品の定数を指せるように）
        by_file.setdefault("run.sh" if p in parts else p.name, set()).update(defined(p.read_text(encoding="utf-8")))
    return Known(by_file, set().union(*by_file.values()) | success_marks(root), environment_names(root))


# ---- 名指しの突き合わせ ----

@dataclasses.dataclass
class Namings:
    """名指しを読んだ結果。missing は実在しない名指しの行、used は名指された名（印の付いた外の名を除く）、paired はファイル名つきの名指しの数。"""
    missing: list[str]
    used: set[str]
    paired: int


def read_namings(root: pathlib.Path, files: Iterable[pathlib.Path], known: Known) -> Namings:
    got = Namings([], set(), 0)
    for f in files:
        body = f.read_text(encoding="utf-8")
        pairs = re.findall(PAIR, body)
        got.paired += len(pairs)
        got.missing += known.wrong_pairs(pairs, f.name)
        # 印で外した名は、除外の表の使われ方に数えない（表の名を文書の印に移せば、表の行が未使用で赤になり、表が縮む）
        tokens = set(re.findall(TOKEN, body)) - marked(body)
        got.used |= tokens
        got.missing += [f"{f.relative_to(root).as_posix()}: {tok}" for tok in sorted(tokens) if not known.covers(tok)]
    return got


# **除外表の未使用項目を赤にする。** これは未使用項の剪定であって、**誤った抑制は検知しない**
# ——表に「今も名指しされていて、かつ定義が無い名前」を 1 つ足せば、真の破れをそのまま
# 恒久的に隠せる（実測）。隠す使い方を止める仕掛けではない、と読める形で書いておく。
def stale_exceptions(used: Collection[str], known: Known) -> list[str]:
    stale = sorted(n for n in EXTERNAL_NAMES if n not in used or n in known.names)
    stale += sorted(f"{n}（消した名）" for n in GONE_NAMES if n not in used or n in known.names or n in known.env_names)
    # 接頭辞は面で黙らせるので、**定義が在る名前を覆っていないか**も見る。`"MATERIAL"` を足せば
    # `MATERIALS` の破れをそのまま隠せた（実測。名前の表と同じ穴が接頭辞側に残っていた）。
    stale += [p for p in EXTERNAL_PREFIX if not any(t.startswith(p) for t in used)]
    stale += [f"{p}（定義の在る名前を覆っている）" for p in EXTERNAL_PREFIX
              if any(t.startswith(p) and t in known.names for t in used)]
    return stale


# ---- 自己検査 ----

def check_patterns() -> None:
    """印と定義の拾い方が、見本の字で効いていること。"""
    assert marked(f"{_q}AB_CD{_q}（外の仕様の値。https://example.com/spec ）と {_q}EF_GH{_q} (https://example.org)") == {"AB_CD", "EF_GH"}, \
        "自己検査: 外の名の印を拾えていない"
    assert not marked(f"{_q}AB_CD{_q}（https://github.com/raiki61/claude-plugins/blob/main/a.py）"), "自己検査: このリポジトリの URL を印に数えている"
    assert not marked(f"{_q}AB_CD{_q}（https://raw.githubusercontent.com/raiki61/claude-plugins/main/a.py）"), "自己検査: このリポジトリの raw の URL を印に数えている"
    assert marked(EXAMPLE) == {"GET"}, "自己検査: 赤の出力の例が印の形になっていない"
    assert not marked(f"{_q}AB_CD{_q}（説明）の後の https://example.com"), "自己検査: 括弧の外の URL を印に数えている"
    assert marked(f"{_q}AB_CD{_q} と {_q}EF_GH{_q}（https://example.com）") == {"EF_GH"}, "自己検査: 別の名の後ろの URL を印に数えている"
    assert defined("A_B, C_D = 1, 2\nE_F = 3\nG_H == 4\nconst I_J = 5\nK_L: Optional[int] = None\nM_N: int\n") == {"A_B", "C_D", "E_F", "I_J", "K_L"}, \
        "自己検査: 定義の拾い方が、組の代入か JS の定数か型の注記の付いた代入を外す"


# 自己検査: 実在する「他所にだけ在る」組（`REQUIRED` は doctor / research にだけ在る）を
# 同じ関数に通し、必ず 1 件返ることを見る。平坦な集合なら通ってしまう組である。
# **測れない残りを明記する**——上の呼び出しを消す退行は、リポジトリに実際に落ちる組が
# 無い限りどんな腕でも捕まらない。捕まえられるのは抽出（下の件数の下限）と論理（ここ）。
def check_pairs(known: Known) -> None:
    file, name = "review-record.py", "REQUIRED"
    assert name in known.names, "自己検査の前提が崩れた（この名前がどこにも定義されていない）"
    assert known.wrong_pairs([(file, name)], "self"), "自己検査: 組の照合が効いていない"
    # 名指したファイルが無い組も 1 件返ることを見る（ファイルが無い組を黙って外す形に戻ると、ここで赤になる）
    assert known.wrong_pairs([("no-such-file.py", name)], "self"), "自己検査: 無いファイルを名指す組を外している"
    assert not known.wrong_pairs([("doc-symbols.py", "PAIR")], "self"), "自己検査: 在るファイルに在る定数の組を赤にしている"


def report(missing: Iterable[str]) -> None:
    print("doc-symbols: 文書かコメントが `` ` `` で囲んで名指した大文字の名が、このリポジトリのコードのどこにも定義されていない:", file=sys.stderr)
    for m in missing:
        print(f"  {m}", file=sys.stderr)
    print("直し方（scripts/doc-symbols.py の頭の決まり）: 内部の定数なら、改名・削除に合わせて名指しを直す。外の名（外の仕様・外のツールの"
          f"環境変数など）なら、同じファイルで名の直後に括弧を置き、その中に出典の URL を書く（例: {EXAMPLE}）。除外の表 EXTERNAL_NAMES には足さない", file=sys.stderr)


def main(argv: Sequence[str]) -> int:
    root = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parent.parent
    check_patterns()
    known = read_known(root)
    check_pairs(known)
    files = naming_files(root)
    got = read_namings(root, files, known)
    if got.missing:
        report(got.missing)
        return 1
    # 組の下限。正規表現が壊れて 0 件になると、上の組の検査が黙って空振りする。
    assert got.paired >= 4, f"ファイル名つきの名指しを {got.paired} 件しか拾えていない（4 件以上を期待）"
    # 走査対象の下限。rglob が 0 件を返しても missing は空で通る（自分の空振りで合格になる形）。
    assert len(files) >= 29, f"走査対象が {len(files)} 件しかない（29 件以上を期待）"
    stale = stale_exceptions(got.used, known)
    assert not stale, "除外表に使われていない項目が在る: " + ", ".join(stale)
    print("DOC_SYMBOLS_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
