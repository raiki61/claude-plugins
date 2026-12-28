"""シェルの字を自前で読む所（searchgate・waitgate・投稿の初見読みの解析）が、どんな字でも守る決まりを、作った入力で確かめる性質の試験。

例の表（test_coldread_commands.py など）は決まった字の答えを見る。こちらは答えを書けない字でも成り立つはずの関係を見る:
- 読めない字は決めた形（Hit・ValueError・parsed=False）で返り、ほかの例外で落ちない
- 引用の外の空白の数で答えが変わらない
- 単一引用と、区切りを引用したヒアドキュメントの中の字は、コマンドとして読まれず、本文としては 1 字も変わらない
- シェルが走らせる所に書いたコマンドは、置換の中でも読まれ、走らせない所に書いた同じ字は読まれない（どの所が走るかは、シェルの構文解析器
  mvdan/sh https://github.com/mvdan/sh の答えと合わせた）
"""
import types
from collections.abc import Callable, Iterator, Sequence

import pytest
from gate_hook import HOOKS, load, load_gate
from hypothesis import assume, given
from hypothesis import strategies as st

Modules = tuple[types.ModuleType, types.ModuleType, types.ModuleType, types.ModuleType]
Searched = Callable[[str], object]       # コマンド → searchgate の答え（fixture の searched）
Waited = Callable[[str], str | None]     # コマンド → waitgate の止める訳（fixture の waited）

HERE_END = "END_OF_BODY"
SLEEPS = "while true; do sleep 1; done"

# 読みの分かれる字。任意の字だけを並べると、引用や置換の組はまず出ない
PIECES = [
    "$(", "$((", ")", "(", "`", "'", '"', "\\", "${x}", "${x:-", "}", "$x", "$'", "$[", "<(", "<<'E'", "<<E", "<<-E", "<<<", "\nE\n", "#",
    "case a in a) ", ";; esac", "\n", ";", "&&", "||", "|", "&", ">", "2>&1", " ", "\t", "D=/", "cd / ", "cd d", "find ", "rg foo ", "grep -r x ",
    "/", ".", " -name x", " -exec ", "{} \\;", "bash -c ", "eval ", "parallel ", ":::", "for i in 1 2; do ", "while true; do ", "sleep 1", "done",
    "if true; then ", "fi", "pgrep -f x", "gh issue comment 1 --body ",
]
# シェルのコマンドの字に入りうる字（NUL は argv に、対の無いサロゲートは UTF-8 の JSON に載らない）
ANY = st.text(st.characters(exclude_characters="\0", exclude_categories=["Cs"]), max_size=6)
SHELL = st.lists(st.sampled_from(PIECES) | ANY, max_size=14).map("".join)
IN_QUOTES = SHELL.map(lambda text: text.replace("'", ""))
BLANKS = st.text(" \t", min_size=1, max_size=4)

SEARCH = "rg foo /"
SAY = "gh issue comment 1 --body hello"
# シェルが @ のコマンドを走らせる所。どれを別の所の @ に入れても走る
RUNS = [
    "x=$(@)", 'echo "$(@)"', "echo `@`", '[ "$(@)" ]', "{ @; }", "if @; then :; fi", "true | @", 'for i in "$(@)"; do :; done', 'A=("$(@)")',
    'x=$(basename "$(@)")', 'diff <(echo "$(@)") y', 'x="$(cat <<<"$(@)")"', '[ "$(jq . <<<"$s")" = 0 ] && @', 'cat < "$(@)"',
    'echo "${x:-$(@)}"', 'echo "${x:-"$(@)"}"', "f=${f//\\//-}; @", "echo $(( $(@) + 1 ))",
    # 中に " を持つ単一引用の在る置換
    """echo "$(grep 'a"b' f; @)\"""", """x="$(@ | grep 'a"b')" y=1""", """echo "$(grep 'a"b' f)"; @""",
]
# 走るが、別の所の @ には入れない所。入れると文法が変わる（終わりの行に字が続くヒアドキュメント・算術の式になる `$((`）か、読み切れないとして
# 止める（二重引用の中の置換の中の case）
RUNS_ALONE = ["( @ )", "cat <<E\n$(@)\nE", "cat > n.md <<E\na \"b `@`\nE", "x=$(cat <<E\n$(@)\nE\n)", "case $(@) in a) ;; esac", "case a in a) @;; esac"]
# 走るが、読み切れないとして止めてもよい所。読めたことにして見落とすのだけは許さない
RUNS_HARD = [
    """cat <<E\n${x:-'$(@)'}\nE""", """echo "${x:-'$(@)'}\"""", 'echo "$(case $(@) in a) ;; esac)"', 'echo $(a $(b $(c $(d $(e "$(@)")))))',
]
# シェルが @ の字を走らせない所
QUOTES = [
    "echo '@'", 'echo "@"', "echo '$(@)'", 'echo "\\$(@)"', "true # @", "cat <<'E'\n$(@)\nE", "cat <<E\n@\nE", "cat <<E\n\\$(@)\nE",
    """echo "$(grep 'a"b' f)" "; @\"""", """echo "$(printf %s "'")" "; @\"""",
]


@pytest.fixture(scope="module")
def modules(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Modules]:
    """(searchgate, waitgate, searchgate が引く解析部, 投稿のゲート)。例ごとに読み直さない（どれも、読むだけの口しか使わない）"""
    with pytest.MonkeyPatch.context() as patch:
        gate = load_gate(patch, tmp_path_factory.mktemp("gate-config"))   # 設定の置き場と sys.path を試験の物にする
        search = load(HOOKS / "search-gate.py")
        # フックと同じく、searchgate が読み込んだ解析部を使う（変数と cd を追う Scope もここで作る）。別に読んだ写しを渡すと、
        # 区切りの型（coldread_shell の Operator）が写しごとに別の物になり、searchgate が区切りを語と読む
        cr = search.load_syntax()
        yield search, load(HOOKS / "wait-gate.py"), cr, gate


@pytest.fixture(scope="module")
def searched(modules: Modules) -> Searched:
    """コマンド → searchgate の答え（通すなら None、止めるなら (ツール, 起点) か読み切れない訳）"""
    search, _, cr, _ = modules

    def answer(command: str) -> object:
        try:
            return search.check_command(cr, command, "/work/repo")
        except search.Hit as hit:
            return hit.args
        except ValueError as unreadable:
            return str(unreadable)
    return answer


@pytest.fixture(scope="module")
def waited(modules: Modules) -> Waited:
    """コマンド → waitgate の止める訳（通すなら None）"""
    reason_for: Waited = modules[1].reason_for
    return reason_for


def spaced(words: Sequence[str], blanks: Sequence[str]) -> tuple[str, str]:
    """words を、空白 1 つで並べた字と、blanks の空白で並べた字"""
    return " ".join(words), "".join(word + blank for word, blank in zip(words, blanks))


def lines_of(*words: str) -> st.SearchStrategy[list[tuple[str, str]]]:
    """words から選んだ語の並びと、語の後ろに置く空白"""
    return st.lists(st.tuples(st.sampled_from(words), BLANKS), min_size=1, max_size=12)


def placed(command: str, places: Sequence[str]) -> str:
    """command を places の所に順に入れた字（後の所ほど外）"""
    for place in places:
        command = place.replace("@", command)
    return command


def assert_not_let_through(modules: Modules, searched: Searched, places: Sequence[str]) -> None:
    """places の所に入れたコマンドを、どちらのゲートも、読むか、読み切れないとして止める"""
    assert searched(placed(SEARCH, places)) is not None
    got = modules[3].analyze(placed(SAY, places))
    assert not got.parsed or "hello" in got.candidates


# ---- 走る所と走らない所 ----
@pytest.mark.parametrize("place", ["@", *RUNS, *RUNS_ALONE])
def test_a_command_that_runs_is_read(modules: Modules, searched: Searched, waited: Waited, place: str) -> None:
    assert waited(placed(SLEEPS, [place])) == waited(SLEEPS)
    assert searched(placed(SEARCH, [place])) == ("rg", "/")
    got = modules[3].analyze(placed(SAY, [place]))
    assert (got.parsed, got.candidates) == (True, ["hello"])


@pytest.mark.parametrize("place", QUOTES)
def test_a_command_that_does_not_run_is_not_read(modules: Modules, searched: Searched, waited: Waited, place: str) -> None:
    assert waited(placed(SLEEPS, [place])) is None
    assert searched(placed(SEARCH, [place])) is None
    got = modules[3].analyze(placed(SAY, [place]))
    assert (got.parsed, got.candidates, got.blocked) == (True, [], [])


@given(places=st.lists(st.sampled_from([place for place in RUNS if "`" not in place]), min_size=2, max_size=3))
def test_a_command_in_nested_places_is_not_let_through(modules: Modules, searched: Searched, waited: Waited, places: list[str]) -> None:
    """入れ子の深い所は読み切れないとして止めてもよいが、読めたことにして見落とさない"""
    assert_not_let_through(modules, searched, places)
    assert waited(placed(SLEEPS, places)) is not None


@pytest.mark.parametrize("place", RUNS_HARD)
def test_a_command_in_a_hard_place_is_not_let_through(modules: Modules, searched: Searched, waited: Waited, place: str) -> None:
    assert_not_let_through(modules, searched, [place])
    assert waited(placed(SLEEPS, [place])) is not None


@given(icon=st.characters(categories=["Co"]))
def test_private_use_characters_are_plain_text(searched: Searched, icon: str) -> None:
    """字を隠すのに使う私用の領域の字を、元のコマンドが持っていても（アイコンのフォントの字など）、読みは変わらない"""
    assert searched("grep -n '%s' notes.md" % icon) is None
    assert searched("""echo "$(grep '%s"' f; rg foo /)\"""" % icon) == ("rg", "/")


# ---- どんな字でも、決めた形で返る ----
@given(command=SHELL)
def test_searchgate_answers_any_text(searched: Searched, command: str) -> None:
    searched(command)


@given(command=SHELL)
def test_waitgate_answers_any_text(waited: Waited, command: str) -> None:
    why = waited(command)
    assert why is None or why.startswith("waitgate: ")


@given(command=SHELL)
def test_the_post_reader_answers_any_text(modules: Modules, command: str) -> None:
    assert modules[3].analyze(command).parsed in (True, False)


@given(text=SHELL, bare=st.booleans(), heredoc=st.booleans())
def test_a_substitution_is_a_part_of_the_text(modules: Modules, text: str, bare: bool, heredoc: bool) -> None:
    for inner in modules[0].substitutions(text, bare, heredoc):
        assert inner in text


# ---- 引用の外の空白 ----
@given(line=lines_of("find", "rg", "foo", "/", ".", "-name", "x", "cd", "/tmp", ";", "&&", "|", "D=/", "$D", "'a  b'", '"$(find / -name x)"', "$(rg foo /)"))
def test_searchgate_does_not_count_blanks(searched: Searched, line: list[tuple[str, str]]) -> None:
    one, many = spaced(*zip(*line))
    assert searched(many) == searched(one)


@given(line=lines_of("while", "until", "for", "i in 1 2", "read", "p", "IFS=", "true", ";", "do", "done", "sleep", "1", "ps", "|", "grep", "pgrep", "-f", "x"))
def test_waitgate_does_not_count_blanks(waited: Waited, line: list[tuple[str, str]]) -> None:
    one, many = spaced(*zip(*line))
    assert waited(many) == waited(one)


# ---- 引用の中の字 ----
@given(text=IN_QUOTES)
def test_searchgate_reads_no_command_in_single_quotes(searched: Searched, text: str) -> None:
    assert searched("echo '%s'" % text) is None
    assert searched("echo '%s'; find / -name x" % text) == ("find", "/")


@given(text=IN_QUOTES)
def test_waitgate_reads_no_loop_in_single_quotes(waited: Waited, text: str) -> None:
    assert waited("echo '%s'" % text) is None
    assert waited("echo '%s'; %s" % (text, SLEEPS)) == waited(SLEEPS)


@given(text=IN_QUOTES)
def test_a_quoted_body_reaches_the_reader_as_written(modules: Modules, text: str) -> None:
    got = modules[3].analyze("gh issue comment 1 --body '%s'" % text)
    assert (got.parsed, got.candidates, got.blocked) == (True, [text], [])


@given(text=SHELL)
def test_a_quoted_heredoc_reaches_the_reader_as_written(modules: Modules, text: str) -> None:
    got = modules[3].analyze("gh issue comment 1 --body-file - <<'%s'\n%s\n%s" % (HERE_END, text, HERE_END))
    assert (got.parsed, got.blocked) == (True, [])
    assert [body.rstrip("\n") for body in got.candidates] == [text.rstrip("\n")]


@given(text=SHELL)
def test_a_quoted_heredoc_is_dropped_once(modules: Modules, text: str) -> None:
    """引用したヒアドキュメントの本文を除いた字には、除く本文がもう無い"""
    search, _, cr, _ = modules
    rest = search.without_quoted_bodies(cr, "cat <<'%s'\n%s\n%s\n" % (HERE_END, text, HERE_END))
    assume(rest is not None)
    assert rest == "cat <<'%s'\n%s\n" % (HERE_END, HERE_END)
    assert search.without_quoted_bodies(cr, rest) is None
