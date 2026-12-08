"""waitgate の字の読みの部品: ヒアドキュメントの中身を外す(drop_heredoc_bodies)。中身をシェルが読む形(`bash <<EOF`)は残す。"""
from waitgate_ends import end_mark, HEREDOC, heredoc_end, logical_line_start, next_backtick, shell_read_body
from waitgate_hash import comment_at
from waitgate_shells import SHELL_STDIN


def drop_heredoc_bodies(command):
    """シェルでないコマンドに渡すヒアドキュメントの中身を除く。終わりの語の行は印の行(end_mark)に替える。

    置換や `bash -c "…"` の中は executed_text が読み直すときにもう一度除く。終わりの語の行まで除いていると、2 度目は
    `<<EOF` の後のコードを中身と見て落とし、後の行のループを見落とす(何度除いても同じ結果になるようにする)。
    終わりの語の行をそのまま残すと、語が `while`・`until` ならループの語に、`it's` なら引用符の始まりに見えるので、
    どの語のヒアドキュメントも閉じる印の行に替える。"""
    if "<<" not in command:
        return command   # ヒアドキュメントが無い(置換の入れ子ごとに読み直すと、深さ × 長さの手間になる)
    found = []
    scan_code(command, 0, None, found)
    out = []
    copied = 0
    starts = {}
    for start, body_start, keep, word in sorted(found, key=lambda item: item[1]):
        if body_start < copied:
            continue
        line_start = logical_line_start(command, start, starts)
        # 見るのは演算子の前の 1000 字まで(続く行の多い 1 行に演算子が何千も在っても、前を毎回全部は読まない)
        if SHELL_STDIN.search(command[max(line_start, start - 1000):start].replace("\\\n", " ")):
            # シェルが読む中身はコードなので残す。中身の中のヒアドキュメントは外の読みが飛ばしたので、ここで除く
            # (`bash <<'X'` の中の `cat <<'E'` の中身の `'` で、後の行のループを引用符の中と取り違えない)
            out.append(command[copied:body_start])
            body = shell_read_body(command[body_start:abs(keep)], command.startswith("<<-", start), keep < 0,
                                   any(quote in HEREDOC.match(command, start).group("raw") for quote in "'\"\\"))
            out.append(drop_heredoc_bodies(body))
            copied = abs(keep)
            continue
        out.append(command[copied:body_start])
        if keep < 0:
            out.append(end_mark(word) + "\n")
        copied = abs(keep)
    out.append(command[copied:])
    return "".join(out)


def _read_bodies(text, index, pending, found, stop):
    """行の終わりの次の index から、その行で始まったヒアドキュメント(pending の順)の中身を読み、読み終えた位置を返す。"""
    for match in pending:
        index, closed = heredoc_end(text, index, match, found, stop)
        if closed:
            break   # 置き換えが閉じた。残りのヒアドキュメントの中身は落とさない(見える側に倒す)
    return index


def scan_code(text, index, stop, found):
    """text の index から、シェルが語として読む所を読み、閉じる位置(stop の `)` か `` ` ``。無ければ末尾)を返す。

    ヒアドキュメントの演算子を見つけたら、(演算子の位置, 中身の頭, 写し直す位置, 終わりの語)を found に積む(heredoc_end)。引用符とコメントの
    中の `<<WORD` はヒアドキュメントを始めない(後の行を中身と見て落とすとループが見えない)。ダブルクォートの中の `$(…)` と
    `` `…` `` はシェルが走らせるので、中のヒアドキュメントも読む(`git commit -m "$(cat <<'EOF'` の中身の `'` で、後の行の
    ループを引用符の中と取り違えない)。行ごとでなくコマンドの全体で読むので、複数の行にまたがる引用符も閉じる所まで読む。"""
    pending = []
    depth = 0
    # `` ` `` の中は、シェルが先に閉じる `` ` ``(`\` で引用していない物)で閉じる。中の引用符はそこを越えない
    close = next_backtick(text, index) if stop == "`" else len(text)
    while index < len(text):
        index = min(index, close)
        char = text[index]
        if char == "\\":
            index += 2
        elif char == "\n":
            index = _read_bodies(text, index + 1, pending, found, stop)
            pending = []
        elif (skipped := _skip_span(text, index, char, found)) is not None:
            index = skipped
        elif char == "`":
            if stop == "`":
                return index
            index = scan_code(text, index + 1, "`", found) + 1
        elif char == "(":
            depth += 1
            index += 1
        elif char == ")":
            if stop == ")" and depth == 0:
                return index
            depth = max(depth - 1, 0)
            index += 1
        else:
            index = _heredoc_head(text, index, char, pending)
    return len(text)


def _skip_span(text, index, char, found):
    """scan_code の、index から読み飛ばす所(コメント・単一引用・二重引用・$( ))の次の位置。二重引用と $( ) の中は scan_code で
    読む。どれでもなければ None。"""
    if char == "#" and comment_at(text, index):
        end = text.find("\n", index)
        index = len(text) if end < 0 else end
    elif char == "'":
        end = text.find("'", index + 1)
        index = len(text) if end < 0 else end + 1
    elif char == '"':
        index = scan_double_quote(text, index, found) + 1
    elif text.startswith("$(", index):
        index = scan_code(text, index + 2, ")", found) + 1
    else:
        return None
    return index


def _heredoc_head(text, index, char, pending):
    """scan_code の、ほかの段に当たらない字。`<<WORD` なら pending に積んで演算子の後ろへ、ほかは 1 字進む。→ 次に読む位置。"""
    match = HEREDOC.match(text, index) if char == "<" else None
    if match:
        pending.append(match)
        index = match.end()
    else:
        index += 1
    return index


def scan_double_quote(text, start, found):
    """start のダブルクォートを閉じる位置(閉じていなければ末尾)。中の `$(…)` と `` `…` `` は scan_code で読む。"""
    index = start + 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == '"':
            return index
        elif text.startswith("$(", index):
            index = scan_code(text, index + 2, ")", found) + 1
        elif text[index] == "`":
            index = scan_code(text, index + 1, "`", found) + 1
        else:
            index += 1
    return len(text)
