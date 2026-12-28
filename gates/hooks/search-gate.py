#!/usr/bin/env python3
"""searchgate — / やホームの全体から探すのを、走る前に止めるゲート(PreToolUse: Bash・Glob・Grep)。

coldread・destgate が外に出る物を守るのに対し、これはローカルのマシンの資源を守る。2026-10-24 に、部署の会話が打った
`find / -name …` 2 本(Claude Code は find を bfs に置き換えて走らせる)が 1 時間で計 860% の CPU を使い、負荷が
24 コアで 55〜70 になった。Bash の時間切れの後も親を失って残り、`pkill -f "find / …"` では名が合わず消えなかった。
会社ごとの文書に「探すな」と書いても、ほかの会社・ほかの探し物で同じことが起きるので、全部の会話に 1 つの決まりを当てる。

決まりは 1 つ: 探す起点が WIDE のどれか(/ と、その直下の大きいフォルダ〔macOS の /Users・/System・/Volumes・/private・/opt、
Linux の /home・/usr・/var・/mnt・/media・/root・/srv〕・Windows のドライブのルートとその直下の大きいフォルダ・ホームそのもの)なら止める。
それより下(~/.cache/works-factory など)と作業場の中は通す。深さや時間の上限では縛らない。Windows のドライブは C:/…・C:\…・
Git Bash の /c/…・Cygwin の /cygdrive/c/…・WSL の /mnt/c/… のどれで書いても同じ所と読み、大文字と小文字は区別しない
(macOS と Windows の既定のファイルシステムは区別しないので、/users も /Users と同じ所を探す)。

見るツール: Bash の find・bfs・gfind・fd・rg・grep -r・rgrep(前置の nice・sudo・xargs・timeout なども越えて読む)と、
Claude Code の Glob・Grep のツール。`bash -c "…"`・`eval`・`$( … )`・`` ` … ` `` の中も読む。起点の変数は、同じコマンドの中の
代入(`D=/; find $D`)と $HOME・~ まで解き、相対の起点は前の `cd <絶対パス> &&` かフックの cwd で解く。
if・繰り返しの中の代入も、走ったときの値として解く。解けない起点(読めない変数)は止めない——止める理由が字面に無いので。

止めるのは決定的(LLM なし)で、逃げ道は無い。検査そのものが落ちたら止める(coldread・destgate と同じ倒し方)。
解析部(トークン化・単純コマンド分割・変数と cd の追い方)は coldread の部品(coldread_syntax が名前を集める)を共有する。

中身は役目ごとに隣の searchgate_*.py に分けてある(このファイルは入口で、フックが起動する)。並びは読む向きの順で、後ろの物は前の物だけを
読む(向きは gates/tach.toml に書き、CI の Tach が見る):
  searchgate_limits  1 つのコマンドの検査で読む量の上限と、読んだ量(SPENT)
  searchgate_paths   起点の場所の決まり(広い場所 WIDE・パスを比べる形・起点の解き方・Hit)
  searchgate_text    コマンドの字の読み(置換の中身・引用したヒアドキュメントの本文を除く)
  searchgate_words   語の読み(置換の中身を隠して語に割る・語の中の置換の中身を取り出す)。探す語が在るときだけ読む
  searchgate_tools   探すツールごとの引数の読み(起点・前置を越えた走るコマンド・殻に渡す中身。粗選別の has_search_word)
  searchgate_layout  単純コマンドごとの囲むブロックと区切り(layout)
  searchgate_reach   cd の効果が後ろのコマンドに届くか・必ず走ったか(ScopeFlow の基底 CdReach)
  searchgate_scope   cd と変数の追い(coldread の BodyFiles に足す ScopeFlow)
このファイルに残すのは、入力の読み(main)・コマンドを単純コマンドに割って見る流れ(check_command・check_simple)・止め方(deny)。
"""
from __future__ import annotations

import copy
import os
import posixpath
import re
import shlex
import sys
import types
from collections.abc import Sequence
from typing import TYPE_CHECKING

# `sys.path[0]` に頼らない(coldread-gate.py が claude_auth を読むのと同じ)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate_shell  # noqa: E402
from hook_input import HookInput, read_hook_input  # noqa: E402
from searchgate_limits import READ_COST, READS_MAX, SPENT  # noqa: E402
from searchgate_paths import WIDE_TEXT, Hit, check_path, glob_root, is_abs, resolve  # noqa: E402
from searchgate_text import substitutions, without_quoted_bodies  # noqa: E402
from searchgate_tools import (  # noqa: E402
    FD, FD_PLACEHOLDER_RE, FIND, GREP, RG, SHELLS, Hop, command_words, fd_split, find_execs, has_search_word, parallel_lines,
    parallel_words, shell_script, shell_stdin, starts_of, stdin_scripts)
from searchgate_scope import ScopeFlow, scope_class  # noqa: E402

if TYPE_CHECKING:   # 型だけに使う(実行のときの依存は増やさない。向きは gates/tach.toml)
    from searchgate_layout import Command

# 入れ子は 8 段まで読む(`bash -c "bash -c '…'"` の深さ。それより深い中身は、探すツールの語が在れば読み切れないとして止める)
MAX_DEPTH = 8


def check_command(cr: types.ModuleType, command: str, cwd: str | None, depth: int = 0, outer: ScopeFlow | None = None,
                  held: list[str] | None = None) -> None:
    """Bash のコマンド 1 本を見る。止める起点が在れば Hit を投げる。outer は、このコマンドが外のコマンドの $( … )・bash -c・eval・
    ヒアドキュメントの中身のとき、外の Scope(その単純コマンドの位置に合わせた物)。中で解けない変数を外の代入で解く。held は、
    command が外のコマンドの $( … )・<( … )・` … ` の中身のとき、外の prepare が抜いたヒアドキュメントの本文の並び。"""
    if not _worth_reading(command, depth):
        return
    text: str | None
    bodies: list[str]
    text, bodies = cr.prepare(command)
    if held and not bodies:
        # 外の prepare が本文を印(__HEREDOC0__)に替えた後の中身なので、中の印は外の本文を指す(前は本文を持たずに読み直し、
        # `x=$(bash <<'EOF'` の本文の rg foo /・`$(cat <<EOF` の本文の `$(find / …)` を通していた)
        bodies = held
    if text is None:
        _unparsed(cr, command)
        return
    _check_text(cr, text, cwd, depth, outer, bodies)


def _worth_reading(command: str, depth: int) -> bool:
    """command を読みに進むか。入れ子が深すぎる中身に探すツールの語が在るときと、読む字が上限を超えたときは ValueError を投げる。
    depth が 0 なら、1 つのコマンドの検査で読んだ量(SPENT)を 0 に戻し、中身(depth が 1 以上)なら読む字を SPENT に足す。"""
    if depth > MAX_DEPTH:
        # 読む段の終わりより深い中身(二重引用の中の $( )・bash -c・eval など)に探すツールの語が在れば、読み切れないとして止める
        # (前は黙って通し、9 段より深い `$(echo …"$(rg foo /)"…)`・`$(… bash -c 'rg foo /' …)` を通していた)
        if has_search_word(command):
            raise ValueError("$( )・bash -c などの入れ子が深く、探す場所を読み切れない")
        return False
    if not command.strip():
        return False
    if depth == 0:
        SPENT.reset()
    else:
        SPENT.reads += len(command) + READ_COST   # 中身の読み直しは掛け算で増えうる(READS_MAX)
        if SPENT.reads > READS_MAX:
            raise ValueError("入れ子の $( ) と cd が多く、探す場所を読み切れない")
    return True


def _unparsed(cr: types.ModuleType, command: str) -> None:
    """prepare が読めなかったコマンド。探すツールの語が、区切りを引用したヒアドキュメントの本文の中にしか無ければ通し、ほかは
    ValueError を投げる。"""
    # 正規化で読めない形(`$[`・`$$(`・`<<\EOF` など。prepare が None を返す)は、どのコマンドがどこで走るかを決められない
    # ので止める(検査自体の失敗として)。字面の find だけを拾うと、`: $[0]; rg foo /`・`: $[0]; cd / && find .` を通す。
    # ただし、探すツールの語が、区切りを引用したヒアドキュメントの本文(シェルが展開も実行もしない字)の中にしか無ければ
    # 通す(前は `git commit -m "$(cat <<'EOF'` の本文の「grep -r」「find (x)」の字で止めていた)
    rest = without_quoted_bodies(cr, command)
    if rest is not None and not has_search_word(rest):
        return
    raise ValueError("コマンドを読めない形(`$[ ]`・`<<\\EOF` など)なので、探す起点を決められない")


def _check_text(cr: types.ModuleType, text: str, cwd: str | None, depth: int, outer: ScopeFlow | None, bodies: list[str]) -> None:
    """check_command の、prepare した字を、単純コマンドに割って見る。"""
    from searchgate_words import read_words, SHOW   # 探す語が在るときだけ読む
    # 引用の外の $( … ) は 1 段ごとに中を読み直すので、読む段の終わり(MAX_DEPTH)では、前の割り方(中も単純コマンドに割る)で
    # 読む。語に留めたままだと、9 段より深い `$(echo $(…$(rg foo /)…))` の中を読まずに通す
    held, tokens = read_words(cr, text, whole=depth < MAX_DEPTH)
    if tokens is None:
        _check_unsplit(cr, text, cwd, depth, outer, bodies)
        return
    cmds: list[Command] = cr.split_commands(tokens)
    files = Scope(cmds, cwd, bodies, held, tokens)
    files.outer = outer
    seen: set[str] = set()
    places: dict[str | None, None] = {cwd: None}
    ticks: dict[str | None, None] = {}   # places と ticks は、書いた順に見るので dict(集合の代わり)
    for k in range(len(cmds)):
        _check_one(cr, cmds, k, files, bodies, depth, seen, places, ticks)
    # 語に割れなかった中身(` … ` など)は、どのコマンドの中かを語の列から決められないので、` を語に持つコマンドの走りうる
    # 場所のどれでも見る(` の語が無ければ、フックの cwd と各コマンドの cwd)。前はフックの cwd だけで見て、
    # `cd / && a=`find . …`` を通していた。後ろの cd の行き先では見ない(`cd ~/p && n=`find .` && cd ~` を止めない)。
    # 引用の外の $( … ) は、トークン化が語の subs に残したか単純コマンドに割ったかで、上で見た
    if cmds:
        files.at(len(cmds) - 1, ())   # 変数は、このコマンドの中のどの代入からでも解く
    for inner in (found.translate(SHOW) for found in substitutions(held, bare=False)):
        if inner not in seen:
            for place in ticks or places:
                check_command(cr, inner, place, depth + 1, files if cmds else outer, bodies)


def _check_unsplit(cr: types.ModuleType, text: str, cwd: str | None, depth: int, outer: ScopeFlow | None, bodies: list[str]) -> None:
    """引用が閉じないなどで語に割れない字: 素の find / だけは字面で拾い(シェルもたいてい走らせないが、落とすと黙って通る)、置換の中身は読む。"""
    m = re.search(r"(?:^|[\s;&|(`])(?:find|bfs|gfind)\s+(?:-[HLP]\s+)*(\S+)", text)
    if m:
        check_path(m.group(0).split()[0].lstrip(";&|(`"), m.group(1).strip("'\""), cwd)
    # 置換の範囲は、語に割れなくても引用を数え直して読める(前は読まず、`echo "$(grep 'a"b' f; case $(rg foo /) in a) ;; esac)"` のように、
    # 隠せない置換〔case〕の中の " で引用が割れるコマンドの rg を通していた)
    for inner in substitutions(text):
        check_command(cr, inner, cwd, depth + 1, outer, bodies)


def _check_one(cr: types.ModuleType, cmds: list[Command], k: int, files: ScopeFlow, bodies: list[str], depth: int, seen: set[str],
               places: dict[str | None, None], ticks: dict[str | None, None]) -> None:
    """k 番目の単純コマンドを、走りうる場所ごとに見る(語の中の置換・代入の語の置換・ヒアドキュメントの本文の置換は check_command で
    読み直す)。見た置換を seen に、走りうる場所を places に、` を語に持つコマンドの場所を ticks に足す。"""
    c = cmds[k]
    at: int = cr.command_start(c.args)
    heres = files.at(k, c.args[:at]).cwds_here()
    places.update(dict.fromkeys(heres))
    if any("`" in cr.expanded_text(a)[1] for a in c.args):
        ticks.update(dict.fromkeys(heres))
    written = _written_substitutions(cr, c, bodies)
    seen.update(inner for inner, _ in written)
    for inner, upto in written:
        # 代入の語の中の置換は、その語(upto 番目)の前までの代入を足した Scope で見る。files.at の解く変数も解くので、files では読み直さない
        # (前は両方で読み、置換ごとに読む数が 2 倍になって、長いスクリプトで読む字の上限に当たっていた)
        before = None if upto is None else before_scope(cr, cmds, k, files, bodies, inner, upto=upto)
        for here in heres:
            # 1 語に残った $( … )(二重引用の中)は、その語を持つコマンドの cwd と、外の代入で見る(前はフックの cwd だけで見て、
            # `cd / && echo "$(find . …)"` を通し、`cd /tmp && echo "$(find . …)"` をホームの cwd で止めていた)
            check_command(cr, inner, here, depth + 1, before or files.at(k, c.args[:at]), bodies)
    for here in heres:
        check_simple(cr, files.at(k, c.args[:at]), cmds, k, c.args[at:], bodies, here, depth)


def _written_substitutions(cr: types.ModuleType, c: Command, bodies: list[str]) -> list[tuple[str, int | None]]:
    """単純コマンド c が走らせる置換の (中身, 代入の語の番号か None) の並び。引数の語・リダイレクトの行き先(引用の外の置換だけ。
    引用の中の物は _check_text が全部のコマンドの後に見る)・ヒアドキュメントの本文の順で、それぞれの中は書いた順。止める理由には最初に当たった 1 つを返すので、集合に入れて順を失わない(前は集合の順で見て、
    同じコマンドでも理由が起動ごとに替わった)。"""
    from searchgate_words import word_substitutions   # 探す語が在るときだけ読む
    # 引用の外の $( … )・<( … ) などは、tokenize が 1 語に留めて中身を語の subs に残す(リダイレクトの行き先の `< <(…)` も)
    # 代入だけのコマンド(`D=/ x=$(rg foo $D)`)は、bash が左から順に代入するので、語の中の置換は前の語の代入を見る
    # (前は同じコマンドの代入を見ず、起点の $D を解けずに通していた)。そこで、2 つ目からの代入の語には、語の番号を添える。
    # 頭に並んだ代入の語(`D=/ x=$(rg foo $D) true` の x=…)も同じ(前は代入だけのコマンドでしか前の語を見ず、通していた)
    lead = next((i for i, a in enumerate(c.args) if not cr.ENV_PREFIX_RE.match(a)), len(c.args))
    out: list[tuple[str, int | None]] = [(x, i if 0 < i < lead else None) for i, a in enumerate(c.args) for x in word_substitutions(cr, a)]
    out += [(x, None) for _, d in c.redirects for x in getattr(d, "subs", ())]
    # 区切りを引用しないヒアドキュメントの本文の $( … ) と ` … ` は、どのコマンドの本文でも、そのコマンドの場所で走る
    # (前は本文をシェルに渡すときだけ読み、`cat <<EOF > out.txt` の次の行の `$(find / …)` を通していた)。
    # 区切りを引用した本文(Expands でない)は展開しないので読まない
    out += [(x, None) for b in cr.own_heredocs(c.args, bodies) if isinstance(b, cr.Expands)
            for x in substitutions(b, heredoc=True)]
    return list(dict.fromkeys(out))


def check_simple(cr: types.ModuleType, files: ScopeFlow, cmds: list[Command], k: int, words: list[str], bodies: list[str], here: str | None,
                 depth: int) -> None:
    """k 番目の単純コマンド(前置の環境変数と env などを除いた語 words)を、cwd が here のときとして見る。"""
    words, hop = command_words(cr, words)
    c = cmds[k]
    at = cr.command_start(c.args)
    if not words or ("command" in c.args[:at] and {"-v", "-V"} & set(c.args[:at])):
        return   # command -v rg は在るかを引くだけ
    if hop == "parallel" and _check_parallel_lines(cr, files, words, here, depth):
        return
    name = os.path.basename(words[0])
    if name in SHELLS or name == "eval":
        for script in _scripts(cr, cmds, k, name, words, bodies):
            check_command(cr, script, here, depth + 1, before_scope(cr, cmds, k, files, bodies, script))
        return
    if name not in FIND | FD | RG | GREP and any(map(cr.shell_separator, words)):
        # 引用した区切りは字のままの引数だが、受け取ったコマンドが引数をつないでシェルに渡せば(`watch true ';' find /`)区切りになる。
        # 渡すコマンドは数え切れないので、つないだ字も読む(投稿の前のゲートの rejoined と同じ考え方)。探すツールは引数を渡さない
        line = " ".join(w if cr.shell_separator(w) else _live_quoted(w) for w in words)
        check_command(cr, line, here, depth + 1, files)
        return
    args = _tool_args(cr, cmds, k, name, words, hop)
    _check_runs(cr, files, name, args, here, depth)
    piped = any(op == "|" for op, _ in c.ops)
    for start in starts_of(name, args, piped, hop):
        check_path(name, files.var(start) if "$" in start else start, here)


def _tool_args(cr: types.ModuleType, cmds: Sequence[Command], k: int, name: str, words: list[str], hop: Hop | None) -> list[str]:
    """k 番目のコマンドが走らせるツール name(words[0])の引数。parallel は ::: の後ろの値を足す。find の式の括弧か -exec が開いたまま
    区切りが来て、後ろに探すツールの語が在れば ValueError を投げる(投稿の前のゲートと同じく、後ろまで find の引数のつもりと見る)。"""
    if name in FIND and cr.find_left_open(cmds, k) and any(has_search_word(" ".join(c.args)) for c in cmds[k + 1:]):
        raise ValueError("find の式の括弧か -exec が開いたまま区切りが来て、find の引数を読み切れない")
    return parallel_words(words[1:]) if hop == "parallel" else words[1:]


def _check_parallel_lines(cr: types.ModuleType, files: ScopeFlow, words: list[str], here: str | None, depth: int) -> bool:
    """parallel の後ろのコマンド words を、::: の値を足した行ごとに見る。行に読めたら真(check_simple はそこで終わる)。"""
    lines = parallel_lines(cr, words)
    if lines is not None:
        for line in lines:
            check_command(cr, line, here, depth + 1, files)
        return True
    return False


def _scripts(cr: types.ModuleType, cmds: Sequence[Command], k: int, name: str, words: list[str], bodies: list[str]) -> list[str]:
    """eval と殻(bash・sh など)の name が走らせる中身の字の並び: eval の引数か、殻の -c の字か、標準入力のスクリプト。"""
    if name == "eval":
        return [" ".join(words[1:])]
    script = shell_script(words[1:])
    if script is not None:
        return [script]
    return stdin_scripts(cr, cmds, k, cmds[k], bodies) if shell_stdin(words[1:]) else []


def _check_runs(cr: types.ModuleType, files: ScopeFlow, name: str, args: list[str], here: str | None, depth: int) -> None:
    """find の -exec・-ok などと、fd の -x・-X の後ろの、ツール name が走らせるコマンドを見る。"""
    if name in FIND:
        for run, in_place in find_execs(args):
            check_command(cr, shlex.join(run), None if in_place else here, depth + 1, files)
    if name in FD:
        # fd の -x・-X の後ろのコマンドは fd の cwd で走る(前は読まず、`fd foo -x rg y / {}` を通していた)
        for run in fd_split(args)[1]:
            if run:
                # 置き換えの印({}・{/}・{//}・{.}・{/.})の無いコマンドには、fd が終わりに {} を足す(見つけた物だけを渡す。前は
                # 足さずに読み、`fd . src -X rg TODO` をホームで打つと rg がホーム全体を探すと読んで止めていた)
                if not any(FD_PLACEHOLDER_RE.search(w) for w in run[1:]):
                    run = run + ["{}"]
                check_command(cr, shlex.join(run), here, depth + 1, files)


def _live_quoted(word: str) -> str:
    """語 word を、$ を展開される物に残したまま、二重引用で 1 語に包んだ字。"""
    return '"%s"' % re.sub(r'(["\\`])', r"\\\1", word)


def before_scope(cr: types.ModuleType, cmds: list[Command], k: int, files: ScopeFlow, bodies: list[str], inner: str,
                 upto: int | None = None) -> ScopeFlow:
    """k 番目の eval・bash -c・殻の標準入力の中身 inner の変数を解く Scope。coldread の Scope は eval が在ると全部の変数を
    解かず、inner の中の引用(`bash -c 'find $D'`)や `\\$` の後の $ を字のままと見るが、eval と中の殻はそれも展開する。
    そこで k 番目をただの代入(前置の代入 `D=/ bash -c …` は中の殻の環境に入る)か : に替えた列で、inner の $ を生きた物として
    解く(前は `D=/; eval 'find $D'`・`export D=/; bash -c 'find $D'`・`D=/ bash -c 'find $D'` を通していた)。
    export しない代入も中の殻に渡ると見る(止める側に倒す)。upto が在れば、k 番目は代入だけのコマンドで、inner はその upto 番目の
    語の中の置換: 前の語(c.args[:upto])の代入だけを足す。"""
    c = cmds[k]
    stubs: list[Command] = []
    # 前置の語のうち代入だけ(`D=/ timeout 60 bash -c …`・`env D=/ sh -c …` の timeout・env は除く)
    prefix = c.args[:cr.command_start(c.args)] if upto is None else c.args[:upto]
    for args in ([a for a in prefix if cr.ENV_PREFIX_RE.match(a)], [":"]):
        if args:
            stubs.append(copy.copy(c))
            stubs[-1].args = args
            stubs[-1].redirects = []   # リダイレクト(`D=/ bash -c 'find $D' > log`)は代入の届き方を変えない
    line = cmds[:k] + stubs
    # 語は二重引用で包んで並べる(`echo "it's"` の ' で引用が割れ、どの変数も解けなくなるのを防ぐ。$ は生きたまま)
    live = "; ".join(" ".join(map(_live_quoted, cc.args)) for cc in line) + "; " + inner
    before = Scope(line, files.cwd, bodies, live).at(len(line) - 1, [])
    before.outer = files.outer
    return before


def check_tool(hook: HookInput, cwd: str | None) -> None:
    """Glob・Grep のツールを見る。path が無ければ会話の cwd から探す。"""
    tool = hook.tool_name
    path = hook.text("path") or "."
    if tool == "Glob":
        pattern = hook.text("pattern")
        if not any(ch in pattern for ch in "*?[{"):
            return   # 字だけの型は 1 つのパスを見るだけで、下をたどらない
        root = glob_root(pattern)
        if not (is_abs(root) or root.startswith(("~", "$"))):
            base = resolve(path, cwd)
            if base is None:
                return   # 起点の path が決まらない
            root = posixpath.join(base, root)
        path = root
    check_path(tool, path, cwd)


def deny(tool: str, start: str) -> None:
    gate_shell.refuse(
        "searchgate", "deny %s %s" % (tool, start),
        "searchgate: %s の起点 %s は / やホームの全体なので止めた。全体を探すとマシン全体が重くなり"
        "（2026-10-24 に / からの find 2 本で 1 時間に CPU 860%%）、時間切れの後も残る。"
        "作業場の中か、探す物の置き場（例: ~/.cache/<ツール>/・~/src/<リポジトリ>）を起点にして打ち直すこと。"
        "置き場が分からなければ、先にそのツールの文書か設定を読む。止める起点は %s で、それより下は通る。"
        "このゲートに逃げ道は無い。" % (tool, start, WIDE_TEXT)
    )


def main() -> None:
    hook = read_hook_input()
    tool = hook.tool_name
    command = hook.command() if tool == "Bash" else ""
    cwd = hook.cwd or None
    if tool not in ("Glob", "Grep") and not (tool == "Bash" and has_search_word(command)):
        return
    cr = load_syntax()
    try:
        if tool == "Bash":
            check_command(cr, command, cwd)
        else:
            check_tool(hook, cwd)
    except Hit as hit:
        deny(hit.tool, hit.start)


def load_syntax() -> types.ModuleType:
    import coldread_syntax as cr   # 探す語が在るときだけ読む
    global Scope
    Scope = scope_class(cr)
    return cr


Scope: type[ScopeFlow] = None  # type: ignore[assignment]  # 解析部を読む load_syntax が入れる(読むのはその後だけ)


if __name__ == "__main__":
    gate_shell.run(main, lambda why: "searchgate: 探す起点の検査自体に失敗した(%s)。" % why)
