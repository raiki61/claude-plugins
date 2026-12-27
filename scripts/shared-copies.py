#!/usr/bin/env python3
"""プラグインへ写した共有の本文を、確かめる・配る。

**なぜ写しなのか。** プラグインは 1 つずつ配られ、インストール後の実体は自分のサブディレクトリだけになる
(実測 2026-09-15: `~/.claude/plugins/cache/raiki61/gates/<版>/` に在るのは `hooks/ README.md skills/` だけで、
リポジトリの他の場所は無い)。だから実行時に 1 か所を共有する道が無く、**写して配るしかない**。
代わりに、写しが割れたら赤くなるチェックをここに置く。

**走査対象は印から導く**(名前を手で並べない)。印は `shared-copy: <正本のリポジトリの中の path>` だけの 1 行(頭に `# ` を付けて
よい)。`.py`・`.sh`・`.js`・`.mjs` は本文のどこか（ふつうは docstring か頭のコメント）、`.md` は frontmatter(先頭の `---` の間)の
YAML の注記の行に書く。見る拡張子は、汚れの照合（scripts/code-dirt.sh）が見るコードの拡張子と `.md` で、照合が写しとして重なりから
外すファイルは、どれもここで同じことを確かめる（前は `.py` と `.md` だけを見ていたので、`.sh` に印を書くと、同じかを誰も確かめないまま
照合の重なりから外れた。タスク bf4423）。同じ正本を名指す本文を 1 組として見る。3 つ目の写しを作った周に、誰も見ない写しが増える形にしない。`.md` は frontmatter
の中だけを見る——役の定義(agents/*.md)は本文がそのまま役への指示になるので、印を本文に置かない。行の全体が印の形の行だけを
印に数えるので、本文で印に触れる文書(このツールの説明など。`` ` `` で囲む)を写しに数えない。

**印を ASCII の 1 行にした訳。** 前の印は日本語の 1 文「この本文は複数のプラグインに写しで在る」だった。2026-12-06 の 7064baa8
(attention の画面の語の直し)で、語の直し(works-dispatch/dispatch/terms.py の --fix)が「写しで在る」を「写しである」に書き換え、
attention と works-dispatch/dispatch/vendor の写し 7 組が組ごと印を失い、照合から黙って外れた(組ごと消えると、割れも写し先の
無さも出ない)。語の直しの辞書は日本語の言い方を当てるので、ASCII の印と path は書き換わらない。正本の path を印に持たせ、
正本が在り自分を名指す印を持つことも見るので、正本の名前を替えた・正本の印が崩れた・名前の同じ別の物が混ざった、も赤になる。

**置き場とパッケージの欠けは、ここで見ない**（タスク f93062。持ち主「消せる余地ってないんだっけ」2026-12-08）。
- 写しが `vendor/` の下に在ること（docs/standards/shared-libraries.md の決まり 5）は、汚れの照合の jscpd（scripts/code-dirt.sh と
  .jscpd.json）が守る。jscpd は `vendor/` の下だけを見ないので、外に置いた写しは正本との重なりとして赤になる。
- パッケージの写しに欠けが無いこと: 使う側が 1 つのパッケージなら、欠けた写しの正本は写し先の無い組として下の検査で赤になる。
  使う側が 2 つ以上のパッケージ（今は multi_account_lib を works-dispatch と gates が写す）の欠けは、欠けたモジュールを読む import が
  CI の試験で落ちる。どこからも読まれないモジュールの欠けは動きを壊さないので、機械では見ない（見直しの役が見る）。

使い方:
    python3 scripts/shared-copies.py                     # 確かめる(tests/run.sh がこれを呼ぶ)
    python3 scripts/shared-copies.py --sync <直した写し>  # その 1 本を組の全員へ配る

終了コード: 0 = 揃っている / 1 = 割れている・写し先が無い・正本が無いか印が無い・走査が空回り・読めない本文が在る / 2 = 使い方が違う
"""
import pathlib
import re
import shutil
import sys
from collections.abc import Mapping, Sequence

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))   # 試験は importlib でこのファイルを読むので、隣を探せるようにする
import repofiles  # noqa: E402

SELF = pathlib.Path(__file__).resolve()  # 印を**データとして**持つのはこのツールだけ——走査からは外す
# 印の行: 行の全体が `shared-copy: <path>`（頭に `# ` を付けてよい）。path はリポジトリの直下からの相対で、空白を含まない
MARK = re.compile(r"^(?:#[ \t]*)?shared-copy:[ \t]*(\S+)[ \t]*$", re.M)
Groups = Mapping[str, list[pathlib.Path]]   # 名指す正本の path ごとの、写しの組
SUFFIXES = (".py", ".sh", ".js", ".mjs", ".md")  # 印を見るファイル（code-dirt.sh が見る拡張子と .md）


def marked(p: pathlib.Path) -> list[str]:
    """p が写しだと名乗っていれば、名指す正本の path の一覧（.py は本文のどこか、.md は frontmatter の中）。名乗らなければ空。"""
    # CRLF で checkout したローカルの clone（Windows の core.autocrlf）でも、同じ行を印と読む
    text = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    if p.suffix == ".md":
        if not text.startswith("---\n"):
            return []
        end = text.find("\n---", 4)
        text = text[4:end] if end != -1 else ""
    return sorted(set(MARK.findall(text)))


def groups() -> tuple[Groups, list[tuple[pathlib.Path, str]]]:
    """(名指す正本の path ごとの組, 読めなかった・印の形が違う [(パス, 訳)])。読めない物は写しかどうか決まらないので、組から黙って
    外さずに呼ぶ側へ返す（3 つの組の 1 つが読めずに 2 つに減っても、残りが揃えば通ってしまう）。"""
    # 見るのは git の載る物（載った物と、まだ add していない無視されない物）。ローカルに置いただけの無視されるファイルで止めない
    out: dict[str, list[pathlib.Path]] = {}
    bad: list[tuple[pathlib.Path, str]] = []
    for p in sorted(ROOT / x for x in repofiles.listed(ROOT, SUFFIXES, untracked=True)):
        if p.resolve() == SELF:
            continue
        try:
            canon = marked(p)
        except (OSError, UnicodeDecodeError) as e:
            bad.append((p, f"読めないので写しかどうかを確かめられない({type(e).__name__}: {e})"))
            continue
        if len(canon) > 1:
            bad.append((p, f"印が違う正本を {len(canon)} つ名指している({'・'.join(canon)})。1 つにせよ"))
        elif canon:
            out.setdefault(canon[0], []).append(p)
    return out, bad


def canon_problems(gs: Groups) -> list[str]:
    """正本の path ごとに、正本が在って組に入っているか（自分を名指す印を持つか）。名前を替えた・正本の印が崩れたを赤にする。"""
    out = []
    for canon, ps in sorted(gs.items()):
        c = ROOT / canon
        if c not in ps:
            why = "正本に自分を名指す印が無い" if c.is_file() else "正本のファイルが無い"
            out.append(f"NG shared-copy: {canon}: {why}(名指す写し: {'・'.join(rel(p) for p in ps)})")
    return out


def rel(p: pathlib.Path) -> str:
    return str(p.relative_to(ROOT)).replace("\\", "/")  # 一覧と比べるので、Windows でも / で区切る


def group_problem(canon: str, ps: Sequence[pathlib.Path]) -> str | None:
    """1 組の写しの、赤にする訳の行（写し先が在って中身がバイトで同じなら None）。canon は名指す正本の path。"""
    if len(ps) < 2:
        return f"NG {rel(ps[0])}: 写しだと名乗っているのに写し先が無い(配られていない。印を外すか、配れ)"
    kinds: dict[bytes, list[str]] = {}
    for p in ps:
        kinds.setdefault(p.read_bytes(), []).append(rel(p))
    if len(kinds) == 1:
        return None
    # 配る元は直した 1 本で、どれかは機械に決められない。並びの頭の 1 本を案内していたとき、古い写しで
    # 直した 1 本を上書きさせた。中身ごとの組を出し、指すのは直した 1 本と書く
    split = " / ".join("・".join(fs) for fs in sorted(kinds.values(), key=len))
    return (f"NG {canon}: 写しが割れている(中身の同じ組: {split})——直した 1 本を指して配れ: "
            f"python3 scripts/shared-copies.py --sync <直した 1 本>")


def check(gs: Groups) -> int:
    """組ごとに、写し先が在って中身がバイトで同じかを見て、どの組も揃うときだけ OK を出す。"""
    if not gs:
        print("NG 写しだと名乗る本文が 1 つも無い(走査が空回り——このチェックは何も測っていない)")
        return 1
    bad = [line for canon, ps in sorted(gs.items()) if (line := group_problem(canon, ps))]
    if bad:
        print("\n".join(bad))
        return 1
    print("SHARED_COPIES_OK(" + "・".join(f"{n}×{len(ps)}" for n, ps in sorted(gs.items())) + ")")
    return 0


def sync(fixed: str, gs: Groups) -> int:
    src = pathlib.Path(fixed).resolve()
    ps = next((ps for ps in gs.values() if src in ps), None)
    if not ps:
        print(f"NG {src} は写しの組に無い(印の行 `shared-copy: <正本の path>` を持つ .py か、frontmatter に持つ .md を指せ)")
        return 2
    data = src.read_bytes()
    wrote = [p for p in ps if p != src and p.read_bytes() != data]
    for p in wrote:
        shutil.copyfile(src, p)
    print("SHARED_COPIES_SYNCED(%s → %s)" % (rel(src), "・".join(rel(p) for p in wrote) or "差分なし"))
    return 0


def main(argv: list[str]) -> int:
    gs, bad = groups()
    for p, why in bad:
        print(f"NG {rel(p)}: {why}")
    lost = canon_problems(gs)
    for line in lost:
        print(line)
    if bad or lost:
        return 1
    if not argv:
        return check(gs)
    if argv[0] == "--sync" and len(argv) == 2:
        return sync(argv[1], gs)
    print((__doc__ or "").split("使い方:")[1].strip())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
