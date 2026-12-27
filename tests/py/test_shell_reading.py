"""シェルの字を自前で読む所（searchgate・waitgate・投稿の初見読みの解析）が、どんな字でも守る決まりを、作った入力で確かめる性質の試験。

例の表（test_coldread_commands.py など）は決まった字の答えを見る。こちらは答えを書けない字でも成り立つはずの関係を見る:
- 読めない字は決めた形（Hit・ValueError・parsed=False）で返り、ほかの例外で落ちない
- 引用の外の空白の数で答えが変わらない
- 単一引用と、区切りを引用したヒアドキュメントの中の字は、コマンドとして読まれず、本文としては 1 字も変わらない
"""
import pytest
from gate_hook import HOOKS, load, load_gate
from hypothesis import assume, given
from hypothesis import strategies as st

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
def modules(tmp_path_factory):
    """(searchgate, waitgate, 投稿のゲート)。例ごとに読み直さない（どれも、読むだけの口しか使わない）"""
    with pytest.MonkeyPatch.context() as patch:
        cr = load_gate(patch, tmp_path_factory.mktemp("gate-config"))
        search = load(HOOKS / "search-gate.py")
        search.load_coldread()   # 変数と cd を追う Scope を作る
        yield search, load(HOOKS / "wait-gate.py"), cr


@pytest.fixture(scope="module")
def searched(modules):
    """コマンド → searchgate の答え（通すなら None、止めるなら (ツール, 起点) か読み切れない訳）"""
    search, _, cr = modules

    def answer(command):
        try:
            return search.check_command(cr, command, "/work/repo")
        except search.Hit as hit:
            return hit.args
        except ValueError as unreadable:
            return str(unreadable)
    return answer


@pytest.fixture(scope="module")
def waited(modules):
    """コマンド → waitgate の止める訳（通すなら None）"""
    return modules[1].reason_for


def spaced(words, blanks):
    """words を、空白 1 つで並べた字と、blanks の空白で並べた字"""
    return " ".join(words), "".join(word + blank for word, blank in zip(words, blanks))


def lines_of(*words):
    """words から選んだ語の並びと、語の後ろに置く空白"""
    return st.lists(st.tuples(st.sampled_from(words), BLANKS), min_size=1, max_size=12)


# ---- どんな字でも、決めた形で返る ----
@given(command=SHELL)
def test_searchgate_answers_any_text(searched, command):
    searched(command)


@given(command=SHELL)
def test_waitgate_answers_any_text(waited, command):
    assert waited(command) is None or waited(command).startswith("waitgate: ")


@given(command=SHELL)
def test_the_post_reader_answers_any_text(modules, command):
    assert modules[2].analyze(command).parsed in (True, False)


@given(text=SHELL, bare=st.booleans(), heredoc=st.booleans())
def test_a_substitution_is_a_part_of_the_text(modules, text, bare, heredoc):
    for inner in modules[0].substitutions(text, bare, heredoc):
        assert inner in text


# ---- 引用の外の空白 ----
@given(line=lines_of("find", "rg", "foo", "/", ".", "-name", "x", "cd", "/tmp", ";", "&&", "|", "D=/", "$D", "'a  b'", '"$(find / -name x)"', "$(rg foo /)"))
def test_searchgate_does_not_count_blanks(searched, line):
    one, many = spaced(*zip(*line))
    assert searched(many) == searched(one)


@given(line=lines_of("while", "until", "for", "i in 1 2", "read", "p", "IFS=", "true", ";", "do", "done", "sleep", "1", "ps", "|", "grep", "pgrep", "-f", "x"))
def test_waitgate_does_not_count_blanks(waited, line):
    one, many = spaced(*zip(*line))
    assert waited(many) == waited(one)


# ---- 引用の中の字 ----
@given(text=IN_QUOTES)
def test_searchgate_reads_no_command_in_single_quotes(searched, text):
    # 語に割ると引用符が落ち、searchgate は語の中の $( … ) と ` … ` を引用の中でも走ると見る（止める側に倒れる）ので、ここでは作らない
    assume("$(" not in text and "`" not in text)
    assert searched("echo '%s'" % text) is None
    assert searched("echo '%s'; find / -name x" % text) == ("find", "/")


@given(text=IN_QUOTES)
def test_waitgate_reads_no_loop_in_single_quotes(waited, text):
    assert waited("echo '%s'" % text) is None
    assert waited("echo '%s'; %s" % (text, SLEEPS)) == waited(SLEEPS)


@given(text=IN_QUOTES)
def test_a_quoted_body_reaches_the_reader_as_written(modules, text):
    # 演算子の字だけの語は、引用していても字句解析が区切りと同じ語にする（coldread_shell の Word.quoted_op の注）ので、ここでは作らない
    assume(not text or not set(text) <= modules[2].OP_CHARS)
    got = modules[2].analyze("gh issue comment 1 --body '%s'" % text)
    assert (got.parsed, got.candidates, got.blocked) == (True, [text], [])


@given(text=SHELL)
def test_a_quoted_heredoc_reaches_the_reader_as_written(modules, text):
    got = modules[2].analyze("gh issue comment 1 --body-file - <<'%s'\n%s\n%s" % (HERE_END, text, HERE_END))
    assert (got.parsed, got.blocked) == (True, [])
    assert [body.rstrip("\n") for body in got.candidates] == [text.rstrip("\n")]


@given(text=SHELL)
def test_a_quoted_heredoc_is_dropped_once(modules, text):
    """引用したヒアドキュメントの本文を除いた字には、除く本文がもう無い"""
    search, _, cr = modules
    rest = search.without_quoted_bodies(cr, "cat <<'%s'\n%s\n%s\n" % (HERE_END, text, HERE_END))
    assume(rest is not None)
    assert rest == "cat <<'%s'\n%s\n" % (HERE_END, HERE_END)
    assert search.without_quoted_bodies(cr, rest) is None
