"""coldread-gate.py の部品: 投稿の判定の口。gh の引数列(classify)と works-dispatch の送るコマンド(classify_dispatch)から、本文候補と
検査できない本文の説明を返す(投稿の判定の正本)。コマンドの頭は coldread_heads、旗の値の読みは coldread_values、gh の引数列の表は coldread_ghargs。"""
from __future__ import annotations

import os
import re

from coldread_lex import BodyKind, LONG_TEXT_FLAGS
from coldread_heads import FED_MARK, FED_WORD
from coldread_values import BodyReader, BodySink, graphql_bodies, Judged, Live, own_heredocs, word_tail
from coldread_ghargs import (
    AGENT_TASK_CREATE, agent_task_parts, api_is_gist, api_is_graphql, FED_READ_SUBS, fed_word_risk, GIST_CONTENT_RE, gist_positionals, GIST_VALUE_FLAGS, help_requested, LONG_FLAG_NOT_BODY, NON_POSTING, SHORT_TEXT_FLAGS, subcommand,
)


# 短縮形(-b/-c/-n/-F)は入れない。git checkout -b 等と綴りが衝突して誤検知が増え、計器が濁るため。
# 当てるのはヒアドキュメントを印に置き換え、行継続を畳んだ後の語なので、本文の中の綴りは数えない。
# 短縮形を数えないことが、この計器が下限しか出さないことの内訳で、押し出しの量は「これ以上」としてしか読めない。


# works-dispatch(このリポジトリのプラグイン。部署にタスクを配り、部署が結果報告を返す)の送るコマンドのうち、--deliver(結果報告を
# 依頼元へ返す)だけを送る前に見る。読むのは要約のうち持ち主に向けた問いだけで(owner_view)、無ければ読まずに通す。--text・--brief
# (--ask・--note・--task のタスクの文)は AI の会話どうしの文なので見ない(タスク d8829b)。送った要約のファイルは覚え、ローカルの文書の
# 読み(docs-check)がターンの終わり、つまり送った後に読み直して直せない指摘を出さないようにする(2026-10-19、タスク 5bb988)。
# 旗の綴りは works-dispatch/dispatch/dispatch.py の argparse。argparse は長い旗の頭だけの綴り(--deli)も受けるので、
# ここに在る旗の頭もその旗と見る(ほかの旗にも合う頭は argparse が「あいまい」で止めるので、どちらに倒しても送られない)。
DISPATCH_BODY_FLAGS: dict[str, BodyKind] = {"--deliver": "file"}

DISPATCH_SUB = "works-dispatch"   # Analysis.calls のサブコマンドの頭(gh のサブコマンドと分ける。destgate は宛先を問わない)

DRY_RUN = "--dry-run"   # dispatch.py の送らない試し(頭だけの綴り --dr も argparse は受ける。--d・--du は別の旗と分けられない)


def dispatch_flag(tok: str) -> tuple[str, str | None] | None:
    """dispatch.py の引数の語 1 つ → (本文を運ぶ旗の正しい綴り, = の後の値か None)。本文の旗でなければ None。"""
    if not tok.startswith("--") or tok == "--":
        return None
    name, val = tok.split("=", 1) if "=" in tok else (tok, None)
    hits = [f for f in DISPATCH_BODY_FLAGS if f.startswith(name)]
    return (hits[0], val) if len(hits) == 1 else None


def dispatch_mode(args: list[str]) -> tuple[str, ...]:
    """dispatch.py の引数列から、何を送るか("deliver"・"ask"・"note"・"task" と宛先)。log と前の回の記録の鍵に使う。"""
    for i, tok in enumerate(args):
        name, val = tok.split("=", 1) if "=" in tok else (tok, None)
        for mode in ("--deliver", "--ask", "--note", "--task"):
            if len(name) > 3 and mode.startswith(name):
                where = val if val is not None else (args[i + 1] if i + 1 < len(args) else "")
                return (DISPATCH_SUB, mode[2:], os.path.basename(where) if mode == "--deliver" else where)
    return (DISPATCH_SUB,)


def classify_dispatch(args: list[str], heredoc_bodies: list[str], live_substitution: Live = False,
                      ctx: BodyReader | None = None, live_variable: bool = True) -> Judged:
    """works-dispatch の dispatch.py の引数列から (本文候補, 検査できない本文の説明) を返す。引数の意味は classify と同じ。"""
    sink = BodySink(own_heredocs(args, heredoc_bodies), live_substitution, ctx, live_variable)
    candidates, blocked, add = sink.candidates, sink.blocked, sink.add
    if "--" in args:
        args = args[:args.index("--")]   # argparse は -- より後を旗と読まない
    if any(t in ("--help", "-h") or (len(t) > 3 and DRY_RUN.startswith(t)) for t in args):
        return candidates, blocked   # argparse が案内を出して終わるか、送らずに並べるだけ
    i = 0
    while i < len(args):
        found = dispatch_flag(args[i])
        if found:
            flag, val = found
            if val is None and i + 1 < len(args):
                i += 1
                val = args[i]
            add(DISPATCH_BODY_FLAGS[flag], val or "")
        i += 1
    return candidates, blocked


def classify(args: list[str], heredoc_bodies: list[str], live_substitution: Live = False,
             ctx: BodyReader | None = None, live_variable: bool = True) -> Judged:
    """gh の引数列から (本文候補, 検査できない本文の説明) を返す。

    ctx(BodyFiles)が有れば、本文ファイル・変数で書いた値を同じコマンドの中で静的に解いて読む。無ければ
    (destgate のように投稿かどうかだけを見る呼び手)、ファイルと変数は今までどおり検査できない側に倒す。
    live_variable はコマンドの中に展開される $名前 が在るか(無ければ本文の中の $ は字のまま)。
    """
    heredoc_bodies = own_heredocs(args, heredoc_bodies)
    # 倒れ先はすべて blocked.append に集める。テスト側が理由の一覧を実装から機械で読み、
    # 一つずつ実際に発火させて突合するため、ここだけは別経路(return の直書き)を作らない。
    # 縛れるのは倒れ先だけで、候補(candidates)側の網羅は機械では言えない——抽出した文字列が
    # 本文かどうかは判定できないので、候補を足す経路は人が読んで守る。
    # 試験は `blocked.append("…")` の形の字と、本文ファイルを読まなかった理由の表(coldread_values の FILE_FAILED)の値を集めるので、
    # メソッドの中でも blocked の名前で積む(self.… で積まない)。
    sink = BodySink(heredoc_bodies, live_substitution, ctx, live_variable)
    _GhArgs(args, sink).read()
    return sink.candidates, sink.blocked


class _GhArgs:
    """classify の 1 回の読み。gh の引数列・サブコマンド・gh api の宛先の種類を持ち、本文の旗の値を sink(BodySink)に積む。
    段の順は、読みに進むかの判定(_posting)・旗(_flags)・位置引数が本文のサブコマンド(_positionals)・graphql(_graphql)。"""

    def __init__(self, args: list[str], sink: BodySink) -> None:
        self.args, self.sink = args, sink
        self.n = len(args)
        self.sub = subcommand(args)
        self.is_api = self.is_graphql = self.is_gist = self.fed_path = False   # _posting が決める
        self.gql_fields: dict[str, tuple[bool, str]] = {}   # graphql の -f/-F のフィールド(名前 → (型付きか, 値))。query と変数を後でまとめて見る

    def read(self) -> None:
        """段を順に読み、本文の旗の値を sink に積む。"""
        if not self._posting():
            return
        self._flags()
        self._positionals()
        if self.is_graphql:
            self._graphql()

    def _posting(self) -> bool:
        """本文を読みに進むか。進まないとき、検査できない物は blocked へ積む。gh api の宛先の種類もここで決める。"""
        args, sub, blocked = self.args, self.sub, self.sink.blocked
        if help_requested(args, sub):
            # --help・-h・--version は旗がどこに在っても gh が案内を出して終わる(投稿しない)。短いコマンドを解析の前に
            # 通していた頃は `gh --version` も通っていたので、ここで止めると逆戻りになる
            return False
        if sub is None:
            # サブコマンドが読めない以上、本文を運ぶ旗があるかも判らない。素通しにすると
            # 「読めなかった」が「投稿でない」に化けるので、検査できない側に倒す。
            blocked.append("サブコマンドを特定できない")
            return False
        if sub in NON_POSTING:
            return False  # 投稿でないので本文検出も検査もしない
        if sub not in FED_READ_SUBS and (any(FED_MARK in a for a in args) or fed_word_risk(args, sub)):
            # xargs・parallel・find -exec が足す語(gh_calls の FED_MARK・FED_WORD)は、本文の旗にも本文ファイルの名前にもなりうる
            blocked.append("xargs・find -exec などが足す引数")
            return False
        self.is_api = sub[:1] == ("api",)
        self.is_graphql = self.is_api and len(sub) > 1 and api_is_graphql(sub[1])
        # gist の作成・書き換え(POST gists・PATCH gists/<id>)は、ファイルの中身(files[<名前>][content])が本文。前は body の
        # フィールドだけを見て、`gh api gists -f 'files[notes.md][content]=…' -F public=true` を読まずに通していた(gh gist create の
        # ファイルは読んでいる)。GitHub Enterprise Server の REST の頭(https://<host>/api/v3/)は落として見る(api_is_graphql と同じ。
        # 前は `gh api https://ghe.example.com/api/v3/gists -f 'files[a.md][content]=…'` を gist と見ず、中身を読まずに通していた)
        self.is_gist = self.is_api and len(sub) > 1 and api_is_gist(sub[1])
        # xargs -I・find -exec の {} などが宛先のパス(? より前)に差し込む語(FED_WORD)は、`graphql`・`gists` にも `../../graphql` にも
        # なり、宛先の種類(REST・graphql・gist)を変えうる。種類は埋める前のパスで決めているので、埋めた後に種類を変えると本文になる
        # 物(graphql の query・gist のファイルの中身)を運ぶときと、埋める前のパスで graphql か gist と決めたときは止める。前は
        # `echo graphql | xargs -I{} gh api /{} -f query='mutation{…}'` を REST と見て、mutation の本文を読まずに通していた。
        # 語の途中の {} の読むだけの宛先(`repos/o/r/pulls/{}/comments`)と、REST の body のフィールドは今までどおり読む。
        # 埋める前のパスが gist のときは止めずに読む: ファイルの中身は下のフィールドの読みで止め、body のフィールドは gist でも読むので、
        # 埋めた後に REST の投稿になっても本文は読める。前はここで一律に止め、読むだけの `… | xargs -I{} gh api gists/{}` と、
        # 本文を読めていた `xargs -I{} gh api gists/{}/comments -f body=…` まで止めていた。graphql は変数のフィールドを本文と読まない
        # (`graphql/{}/.. -f body=…` は埋めた後に REST の投稿になりうる)ので、今までどおり止める
        self.fed_path = self.is_api and len(sub) > 1 and FED_WORD in re.split(r"[?#]", sub[1], maxsplit=1)[0]
        if self.fed_path and self.is_graphql:
            blocked.append("xargs・find -exec などが足す引数")
            return False
        return True

    def _flags(self) -> None:
        """旗を左から読み(-- より後ろは位置引数)、本文の旗の値を積む。gh api の旗は _api_flag、ほかは _gh_flag。"""
        args, n = self.args, self.n
        i, seen_ddash = 0, False
        while i < n:
            tok = args[i]
            if tok == "--":
                seen_ddash = True
            elif not seen_ddash and tok.startswith("-") and tok != "-":
                name: str = tok
                val: str | None = None
                if tok.startswith("--") and "=" in tok:
                    name = tok.split("=", 1)[0]
                    val = word_tail(tok, len(name) + 1)   # 値の側に語の印(mark_words)を残す
                elif not tok.startswith("--") and len(tok) > 2:
                    name, val = tok[:2], word_tail(tok, 2)  # -b本文 の密着形
                if self.is_api:
                    i = self._api_flag(i, name, val)
                else:
                    i = self._gh_flag(i, name, val)
            i += 1

    def _api_flag(self, i: int, name: str, val: str | None) -> int:
        """gh api の旗 1 つ。-f・-F のフィールドのうち本文の物と、--input の中身を積む。graphql のフィールドは積まずに gql_fields に
        溜める(_graphql が後でまとめて読む)。値に次の語を取ったら、その位置を返す。"""
        if name in ("-f", "-F", "--field", "--raw-field"):
            i, val = self._value(i, val)
            if val and "=" in val:
                self._api_field(val, typed=name in ("-F", "--field"))
        elif name == "--input":
            i, val = self._value(i, val)
            self.sink.add("json", val or "")
        return i

    def _value(self, i: int, val: str | None) -> tuple[int, str | None]:
        """旗の値。融合形の値 val が在ればそれ、無ければ次の語。(読み終えた語の位置, 値か None)。"""
        return (i + 1, self.args[i + 1]) if val is None and i + 1 < self.n else (i, val)

    def _api_field(self, field: str, typed: bool) -> None:
        """gh api のフィールド 1 つ(key=値)。typed は、値の @ をファイルと読む旗(-F・--field)か。"""
        blocked = self.sink.blocked
        key = field.split("=", 1)[0]
        fval = word_tail(field, len(key) + 1)
        if self.fed_path and (key == "query" or GIST_CONTENT_RE.fullmatch(key)):
            blocked.append("xargs・find -exec などが足す引数")
        elif self.is_graphql:
            self.gql_fields[key] = (typed, fval)
        elif key == "body" or key.endswith("[body]") or (self.is_gist and GIST_CONTENT_RE.fullmatch(key)):
            # comments[][body] は review の行コメント(gh api の配列のフィールドの書き方)
            if typed and fval.startswith("@"):
                self.sink.add("file", "@-" if fval == "@-" else fval[1:])
            else:
                self.sink.add("text", fval)

    def _gh_flag(self, i: int, name: str, val: str | None) -> int:
        """gh api でないサブコマンドの旗 1 つ。本文の旗(LONG_TEXT_FLAGS・SHORT_TEXT_FLAGS)なら値を積む。値に次の語を取ったら、
        その位置を返す。"""
        sub = self.sub
        kind = LONG_TEXT_FLAGS.get(name)
        if (name, sub) in LONG_FLAG_NOT_BODY:
            kind = None
        if kind is None and name in SHORT_TEXT_FLAGS:
            short_kind, posting = SHORT_TEXT_FLAGS[name]
            kind = short_kind if sub in posting else None
        if kind:
            i, val = self._value(i, val)
            self.sink.add(kind, val or "")
        return i

    def _positionals(self) -> None:
        """位置引数が本文かファイルの名前になるサブコマンド(gh gist create・edit と gh agent-task create)の本文を積む。"""
        args, sub, add = self.args, self.sub, self.sink.add
        # gist は本文旗を持たず、位置引数(- は stdin)が本文そのもの。
        # -d/--desc・-f/--filename は値を取るので、その値を位置引数と数えない。
        # ファイルの名前が 1 つも無ければ、gh は - と同じに標準入力を読む(`cat a.md | gh gist create`。cli/cli の
        # pkg/cmd/gist/create/create.go)。名前が在れば、- の無い限り標準入力を読まないので、ヒアドキュメントは名前の代わりに読まない。
        # 前は名前の無い形を本文と見ず、標準入力の中身を読まずに通し、`gh gist create a.md <<'E' 短い字 E` はヒアドキュメントだけを読んでいた。
        # 名前のファイルは、--body-file のファイルと同じ読み方(BodySink._read_file。読めない・glob のまま・同じコマンドの中で書き換えうるなら
        # 止める)で 1 つずつ読む。前はローカルのファイルを読まずに一律に止め、gh の help の例の `gh gist create hello.py -d …` まで止めていた
        if sub == ("gist", "create"):
            self._gist_create_files()
        # gh gist edit は、id の後ろの位置引数(- は stdin)の中身で -f のファイル(無ければ gist の唯一のファイル)を置き換え、-a は
        # そのファイルを足す(位置引数が無ければ -a の名前のローカルのファイルを読む。cli/cli の pkg/cmd/gist/edit/edit.go)。中身は
        # gist create の位置引数と同じに読む(- はヒアドキュメント、ローカルのファイルは --body-file と同じに読む)。前はどちらも読まず、
        # `gh gist edit <id> -f a.md x.md` で gist の中身を読まずに通していた。位置引数も -a も無い形(エディタで直す)と、
        # -d(説明)・-r(ファイルを消す)だけの形は、gist create の -d と同じく本文と見ない
        if sub == ("gist", "edit"):
            self._gist_edit_files()

        # gh agent-task create(GitHub Copilot のエージェントに仕事を渡す。本文は GitHub へ出る)は、位置引数の 1 つ目が仕事の説明の本文で、
        # -F・--from-file のファイル(- は標準入力)からも読む(gh 2.102.0 の `gh agent-task create --help`)。-b は --base(ブランチ)で
        # 本文でない。前はどちらも読まず、未検査の説明を外へ出していた(持ち主 2026-11-01、タスク 76475f)。説明もファイルも無い形は
        # エディタで書くので、gh pr create --fill と同じく本文と見ない
        if sub == AGENT_TASK_CREATE:
            pos, flags = agent_task_parts(args)
            for text in pos[:1]:
                add("text", text)
            if "-F" in flags:
                add("file", flags["-F"])

    def _gist_create_files(self) -> None:
        """gh gist create の位置引数のファイル(- とファイルの名前の無い形は標準入力)を積む。決まりは _positionals の注に在る。"""
        args, add = self.args, self.sink.add
        files = gist_positionals(args, GIST_VALUE_FLAGS["gist", "create"])[0]
        if not files or "-" in files:
            add("file", "-")
        for name in dict.fromkeys(t for t in files if t != "-"):
            add("file", name)

    def _gist_edit_files(self) -> None:
        """gh gist edit の、id の後ろの位置引数か -a のファイルを積む。決まりは _positionals の注に在る。"""
        args, add = self.args, self.sink.add
        pos, flags = gist_positionals(args, GIST_VALUE_FLAGS["gist", "edit"])
        # -a の値は、位置引数が無ければローカルのファイルの名前(- でも標準入力でなく、- という名前のファイル)。位置引数は 2 つまでで、
        # 3 つ目からは gh が止まるが、在れば読む(止める側に倒す)
        if len(pos) > 1:
            for name in dict.fromkeys(pos[1:]):
                add("file", name)
        elif "-a" in flags:
            add("file", "./-" if flags["-a"] == "-" else flags["-a"])

    def _graphql(self) -> None:
        """gh api graphql。query を読み、mutation なら本文のフィールドの値だけを候補に積む。"""
        candidates, blocked = self.sink.candidates, self.sink.blocked
        gql_fields, field = self.gql_fields, self.sink.field
        query: str | None = None
        if "query" in gql_fields:
            # query も本文の旗と同じ決まりで読む(変数・置換・ファイル・@-)。読めなければ mutation かも分からないので止める
            query = field(*gql_fields.pop("query"))
            if query is None:
                blocked.append("graphql の query を読めない")
        if query and re.search(r"\bmutation\b", query):
            # mutation が本文を運ぶのは body(と readme)のフィールドだけ。フィールドの値だけを抜き、ほかのフィールド(ID・トークン・
            # 設定値)は読み役へ送らない。フィールドを持たない mutation(resolveReviewThread など)は投稿でない——
            # 一律で止めていた頃は、これが往復の 57 件を生んでいた。
            texts = graphql_bodies(query, gql_fields, field)
            if texts is None:
                blocked.append("graphql mutation の本文を取り出せない")
            elif texts:
                candidates.append("\n\n".join(texts))
