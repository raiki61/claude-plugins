"""シェルの字を自前で読む所（searchgate・waitgate・投稿の初見読みの解析）が、どんな字でも守る決まりを、作った入力で確かめる性質の試験。

例の表（test_coldread_commands.py など）は決まった字の答えを見る。こちらは答えを書けない字でも成り立つはずの関係を見る:
- 読めない字は決めた形（Hit・ValueError・parsed=False）で返り、ほかの例外で落ちない
- 引用の外の空白の数で答えが変わらない
- 単一引用と、区切りを引用したヒアドキュメントの中の字は、コマンドとして読まれず、本文としては 1 字も変わらない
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
