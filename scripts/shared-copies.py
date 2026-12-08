#!/usr/bin/env python3
"""プラグインへ写した共有の本文を、確かめる・配る。

**なぜ写しなのか。** プラグインは 1 つずつ配られ、インストール後の実体は自分のサブディレクトリだけになる
(実測 2026-09-15: `~/.claude/plugins/cache/raiki61/gates/<版>/` に在るのは `hooks/ README.md skills/` だけで、
リポジトリの他の場所は無い)。だから実行時に 1 か所を共有する道が無く、**写して配るしかない**。
代わりに、写しが割れたら赤くなるチェックをここに置く。

**走査対象は印から導く**(名前を手で並べない)。印は `shared-copy: <正本のリポジトリの中の path>` だけの 1 行(頭に `# ` を付けて
よい)。`.py`・`.sh`・`.js`・`.mjs` は本文のどこか（ふつうは docstring か頭のコメント）、`.md` は frontmatter(先頭の `---` の間)の
YAML の注記の行に書く。見る拡張子は、汚れの照合（scripts/code-dirt.py）が見るコードの拡張子と `.md` で、照合が印を見て重なりから
外す組は、どれもここで同じことを確かめる（前は `.py` と `.md` だけを見ていたので、`.sh` に印を書くと、同じかを誰も確かめないまま
照合の重なりから外れた。タスク bf4423）。同じ正本を名指す本文を 1 組として見る。3 つ目の写しを作った周に、誰も見ない写しが増える形にしない。`.md` は frontmatter
の中だけを見る——役の定義(agents/*.md)は本文がそのまま役への指示になるので、印を本文に置かない。行の全体が印の形の行だけを
印に数えるので、本文で印に触れる文書(このツールの説明など。`` ` `` で囲む)を写しに数えない。

**印を ASCII の 1 行にした訳。** 前の印は日本語の 1 文「この本文は複数のプラグインに写しで在る」だった。2026-12-06 の 7064baa8
(attention の画面の語の直し)で、語の直し(works-dispatch/dispatch/terms.py の --fix)が「写しで在る」を「写しである」に書き換え、
attention と works-dispatch/dispatch/vendor の写し 7 組が組ごと印を失い、照合から黙って外れた(組ごと消えると、割れも写し先の
無さも出ない)。語の直しの辞書は日本語の言い方を当てるので、ASCII の印と path は書き換わらない。正本の path を印に持たせ、
正本が在り自分を名指す印を持つことも見るので、正本の名前を替えた・正本の印が崩れた・名前の同じ別の物が混ざった、も赤になる。

**works の台帳の写しには印を付けない。** works/.shared/core の台帳（COPIED_FROM・COPIED_FROM.<名>）に載る写しは、1 行目の commit の
版に固めて写し、works の試験が「その commit の元と同じか」を見る。印を付けると、こちらは正本の今と同じかを見るので、正本を直すたびに
どちらかが赤になる（2026-12-08、05f91b14 が役の定義 5 本と works の写しに印を足し、works の試験が赤になった。CI の run 47962956624）。
台帳に載る写しが印を持てば赤にする。

**写しの置き場とパッケージの欠けも見る**（プラグインをまたぐライブラリの標準 docs/standards/shared-libraries.md の決まり 5）。
- 写し（正本でない、印を持つファイル）は、path のどこかに `vendor/` のフォルダを持つ。置き場を 1 つの名前に揃え、どれが写しで
  直してはいけない物かを path で分かるようにする。今そうでない写しは下の OUTSIDE_VENDOR に載せて通し、載っているのに vendor/ へ
  移った・消えた物も赤にする（一覧は縮むだけにする。scripts/terms-baseline.json と同じ考え）。works/ の下の写しは見ない
  （標準の対象から works を外し、どの部署も触らないので、移せない物を一覧に残し続けない）。
- 正本がパッケージのフォルダ（`__init__.py` の在るフォルダ）の中に在るとき、そのフォルダの印を持つ正本の全部について、写しを
  1 つでも持つ写しのフォルダには、全部の写しが在る。組ごとに見るだけだと、ある使う側に一部だけが写っていても、ほかの使う側に
  写しが在れば組が 2 つ以上になって通ってしまう。

使い方:
    python3 scripts/shared-copies.py                     # 確かめる(tests/run.sh がこれを呼ぶ)
    python3 scripts/shared-copies.py --sync <直した写し>  # その 1 本を組の全員へ配る

終了コード: 0 = 揃っている / 1 = 割れている・写し先が無い・正本が無いか印が無い・走査が空回り・読めない本文が在る・
写しが vendor/ の外に在る（一覧に無い）か一覧が古い・パッケージの写しのフォルダに欠けが在る / 2 = 使い方が違う
"""
import pathlib
import re
import shutil
import subprocess
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
SELF = pathlib.Path(__file__).resolve()  # 印を**データとして**持つのはこのツールだけ——走査からは外す
# 印の行: 行の全体が `shared-copy: <path>`（頭に `# ` を付けてよい）。path はリポジトリの直下からの相対で、空白を含まない
MARK = re.compile(r"^(?:#[ \t]*)?shared-copy:[ \t]*(\S+)[ \t]*$", re.M)
SUFFIXES = (".py", ".sh", ".js", ".mjs", ".md")  # 印を見るファイル（code-dirt.py の EXTS と .md）
VENDOR = "vendor"  # 写しの置き場のフォルダの名前（標準の決まり 5）
# vendor/ の外に在ることを今だけ許す写し（2026-12-08 の main から作った。各担当が vendor/ へ移したら消す。消し忘れも赤）
OUTSIDE_VENDOR = (
    "attention/scripts/lib/claude_auth.py",
    "gates/hooks/claude_auth.py",
    "gates/hooks/pick-python.sh",
)
UNWATCHED = "works/"  # 置き場を見ない写しの頭（標準の対象の外）
PINNED = "works/.shared/core"  # works の写しの置き場。下の台帳 COPIED_FROM* の 1 行目が写した commit、2 行目からが台帳の置き場からの写しの path


def marked(p):
    """p が写しだと名乗っていれば、名指す正本の path の一覧（.py は本文のどこか、.md は frontmatter の中）。名乗らなければ空。"""
    # CRLF で checkout したローカルの clone（Windows の core.autocrlf）でも、同じ行を印と読む
    text = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    if p.suffix == ".md":
        if not text.startswith("---\n"):
            return []
        end = text.find("\n---", 4)
        text = text[4:end] if end != -1 else ""
    return sorted(set(MARK.findall(text)))


def pinned():
    """works の台帳（置き場の下のどの深さの COPIED_FROM* も。gl-prompts/ のように下の置き場が自分の台帳を持つ）が commit を固めて
    見る写しのパスの集合。行の頭の語が台帳の置き場からの写しの path で、`#` の行（説明）と `!` の行（手直しの JSON）は写しの行でない。"""
    out = set()
    for ledger in sorted((ROOT / PINNED).rglob("COPIED_FROM*")):
        rows = ledger.read_text(encoding="utf-8").splitlines()[1:]
        out |= {ledger.parent / r.split()[0] for r in rows if r.strip() and not r.startswith(("#", "!"))}
    return out


def groups():
    """(名指す正本の path ごとの組, 読めなかった・印の形が違う [(パス, 訳)])。読めない物は写しかどうか決まらないので、組から黙って
    外さずに呼ぶ側へ返す（3 つの組の 1 つが読めずに 2 つに減っても、残りが揃えば通ってしまう）。"""
    # 見るのは git の載る物（載った物と、まだ add していない無視されない物）。ローカルに置いただけの無視されるファイルで止めない
    names = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           capture_output=True, text=True, encoding="utf-8", check=True).stdout.split("\0")
    out, bad, fixed = {}, [], pinned()
    for p in sorted({ROOT / x for x in names if x.endswith(SUFFIXES)}):
        if p.resolve() == SELF:
            continue
        try:
            canon = marked(p)
        except (OSError, UnicodeDecodeError) as e:
            bad.append((p, f"読めないので写しかどうかを確かめられない({type(e).__name__}: {e})"))
            continue
        if len(canon) > 1:
            bad.append((p, f"印が違う正本を {len(canon)} つ名指している({'・'.join(canon)})。1 つにせよ"))
        elif canon and p in fixed:
            bad.append((p, "works の台帳（COPIED_FROM*）が commit を固めて見る写しなので、印を外せ（正本の今と揃えると works の試験が赤になる）"))
        elif canon:
            out.setdefault(canon[0], []).append(p)
    return out, bad


def canon_problems(gs):
    """正本の path ごとに、正本が在って組に入っているか（自分を名指す印を持つか）。名前を替えた・正本の印が崩れたを赤にする。"""
    out = []
    for canon, ps in sorted(gs.items()):
        c = ROOT / canon
        if c not in ps:
            why = "正本に自分を名指す印が無い" if c.is_file() else "正本のファイルが無い"
            out.append(f"NG shared-copy: {canon}: {why}(名指す写し: {'・'.join(rel(p) for p in ps)})")
    return out


def rel(p):
    return str(p.relative_to(ROOT)).replace("\\", "/")  # 一覧と比べるので、Windows でも / で区切る


def copies(gs):
    """正本でない写しの path（リポジトリ直下からの / 区切り）の集合。"""
    return {rel(p) for canon, ps in gs.items() for p in ps if p != ROOT / canon}


def place_problems(gs):
    """写しが vendor/ の下に在るか。外に在って一覧に無い物と、一覧に在るのに外の写しでなくなった物を NG の行で返す。"""
    outside = {c for c in copies(gs) if VENDOR not in c.split("/")[:-1] and not c.startswith(UNWATCHED)}
    out = [f"NG {c}: 写しが vendor/ の下に無い。ソースのルートの下の vendor/ へ移せ（docs/standards/shared-libraries.md の決まり 5）"
           for c in sorted(outside - set(OUTSIDE_VENDOR))]
    out += [f"NG {c}: vendor/ の外の写しの一覧（scripts/shared-copies.py の OUTSIDE_VENDOR）に在るが、もう vendor/ の外の写しでない"
            "（移したか消した）。一覧から消せ" for c in sorted(set(OUTSIDE_VENDOR) - outside)]
    return out


def package_problems(gs):
    """パッケージの正本のフォルダごとに、写しを 1 つでも持つ写しのフォルダが、そのフォルダの印を持つ正本の全部を写しているか。"""
    pkgs = {}  # 正本のパッケージのフォルダ → そこに在る印を持つ正本
    for canon in gs:
        c = ROOT / canon
        if c in gs[canon] and (c.parent / "__init__.py").is_file():
            pkgs.setdefault(c.parent, []).append(c)
    out = []
    for pkg, members in sorted(pkgs.items()):
        have = {}  # 写しのフォルダ → 写しの在る正本の名前
        for c in members:
            for p in gs[rel(c)]:
                if p != c:
                    have.setdefault(p.parent, set()).add(c.name)
        names = {c.name for c in members}
        for d, got in sorted(have.items()):
            if got != names:
                out.append(f"NG {rel(d)}: パッケージ {rel(pkg)} の一部だけを写している（無い写し: {'・'.join(sorted(names - got))}）。"
                           "正本のフォルダの全部を写せ（docs/standards/shared-libraries.md の決まり 5）")
    return out


def check(gs, problems=()):
    """組ごとの揃いを見て、置き場とパッケージの欠けの NG の行（problems）と合わせて、どれも無いときだけ OK を出す。"""
    if not gs:
        print("NG 写しだと名乗る本文が 1 つも無い(走査が空回り——このチェックは何も測っていない)")
        return 1
    for line in problems:
        print(line)
    bad = 1 if problems else 0
    for name, ps in sorted(gs.items()):  # name は名指す正本の path
        where = [rel(p) for p in ps]
        if len(ps) < 2:
            print(f"NG {where[0]}: 写しだと名乗っているのに写し先が無い(配られていない。印を外すか、配れ)")
            bad = 1
            continue
        kinds = {}
        for p in ps:
            kinds.setdefault(p.read_bytes(), []).append(rel(p))
        if len(kinds) > 1:
            # 配る元は直した 1 本で、どれかは機械に決められない。並びの頭の 1 本を案内していたとき、古い写しで
            # 直した 1 本を上書きさせた。中身ごとの組を出し、指すのは直した 1 本と書く
            split = " / ".join("・".join(fs) for fs in sorted(kinds.values(), key=len))
            print(f"NG {name}: 写しが割れている(中身の同じ組: {split})——直した 1 本を指して配れ: "
                  f"python3 scripts/shared-copies.py --sync <直した 1 本>")
            bad = 1
    if bad:
        return 1
    print("SHARED_COPIES_OK(" + "・".join(f"{n}×{len(ps)}" for n, ps in sorted(gs.items())) + ")")
    return 0


def sync(src, gs):
    src = pathlib.Path(src).resolve()
    ps = next((ps for ps in gs.values() if src in ps), [])
    if not ps:
        print(f"NG {src} は写しの組に無い(印の行 `shared-copy: <正本の path>` を持つ .py か、frontmatter に持つ .md を指せ)")
        return 2
    data = src.read_bytes()
    wrote = [p for p in ps if p != src and p.read_bytes() != data]
    for p in wrote:
        shutil.copyfile(src, p)
    print("SHARED_COPIES_SYNCED(%s → %s)" % (rel(src), "・".join(rel(p) for p in wrote) or "差分なし"))
    return 0


def main(argv):
    gs, bad = groups()
    for p, why in bad:
        print(f"NG {rel(p)}: {why}")
    lost = canon_problems(gs)
    for line in lost:
        print(line)
    if bad or lost:
        return 1
    if not argv:
        return check(gs, place_problems(gs) + package_problems(gs))
    if argv[0] == "--sync" and len(argv) == 2:
        return sync(argv[1], gs)
    print(__doc__.split("使い方:")[1].strip())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
