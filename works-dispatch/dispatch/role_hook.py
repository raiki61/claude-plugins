#!/usr/bin/env python3
"""SessionStart のフック: 会話を起動した場所が部署か本社の窓口（--desk）なら、その役の本文を会話の指示に足す（会社の形の設計 4.8）。
このファイルは入口（main・prompt）と、足す文を組む処理（text_for・hint_for・changed など）を持つ。会社の形からその場所の役の値を読む部品は
roleshape.py、会話の席の取り合い（refresh_session・take_seat・stand_down・seated）は roleseat.py、開いた持ち主の問いの文（owner_open）は
roleopen.py に在る。

起動した場所（フックの入力の cwd）の部署の属性 company.role（git config --worktree）を読み、会社の形（tree.read_info の読み方。
origin の既定のブランチに commit された .claude/company.toml、無ければ元の clone の作業ツリーの物、無ければ設定の置き場の companies/ の
中の、そのリポジトリの分）から役の項目を引いて、additionalContext として返す。役の属性の無い場所（--desk を打っていない本社や普通の
clone、git でない場所）では何も出さない。本社（代表の clone）の窓口には、部署ではなく本社の会話と書く。部署のブランチが書き換えた物も、
元の clone がたまたま開いているブランチの物も読まない（--task が起動の設定を決めたときと同じ物を読む）。
足す文は毎回の起動時の量に入るので、役の本文（instructions）と、会社の共通の本文（会社の形の頭の shared_instructions。部署だけ）と、
部署の名前と同じ name の受ける仕事（[[skills]]。受け持ち）の説明と、部署の会話がよく打つコマンドの全文（commands_text）だけを足す。読めない・形が違うときも会話は止めない（何も足さないか、
訳を 1 行足す）。会話をやり直した（resume・clear・compact）ときにも走り、役が付き直す。

部署の属性 company.gh-user（--task・PR を開く回・--desk が書き、--sync が書き直す gh のアカウントの名前）があれば、Claude Code がフックに渡す CLAUDE_ENV_FILE に、その鍵を
GH_TOKEN に入れる 1 行（role.env_line）を足す。会話の Bash がコマンドごとに鍵を取り出す（鍵の値はどこにも書かない）。
設定の置き場は、部署の属性 company.config（--task が既定でない dispatch の設定を使ったときに書く）、無ければ既定の決まり。

部署の会話で /clear・compact・resume をすると会話の id が変わる（source が clear・compact・resume のときのフックの入力の
session_id）。そのとき部署の属性 company.session を新しい id に書き直す（refresh_session）。古い id のままだと、--ask が会話の
動き出しを見られず、Stop フックが部署の会話を別の会話と見て結果報告を促さず、落ちた部署を戻す attach が前の会話を戻した。
新しく起動した会話（startup）では、属性の会話がもう動いていないと会話の一覧で分かったときだけ書く（部署の場所で人が別の会話を開いても、
動いている部署の会話を取り違えない。止まった部署の会話の後に窓で起動し直した会話は、役の本文を受けて部署として動くので、席も渡す。roleseat.renews）。本社（代表の clone）では、
--desk が書いた会話の処理の番号（company.pid）がこのフックの親の処理に在るときだけ書く（持ち主の会話がほかにも居るので、窓口の
会話と同じ処理の /clear だけを窓口の続きと見る）。
新しく起動した裏の会話（startup）は、部署の会話の席を取り合う（take_seat）。--task の起動が確認の画面（フォルダの信頼など）で
止まった印（provision.BLOCKED_START）が在れば、人が確認に答えて始まった会話が自分を部署の会話として属性に書き、窓に attach を打つ。
属性の会話がほかに動いている作業場で始まった会話（窓への貼り付けで起動のコマンドがもう一度打たれた物など）は 2 本目と見て、役の本文の
代わりに引く文を足し、以後の発言を UserPromptSubmit で止める（2026-12-06、my_notes のタスク 265241）。

会社の形で役の名前を替え、前の名前を former_names に書いたら、属性 company.role に前の名前を持つ場所は、会話の始まりに今の名前に
書き直す（rename_role）。

UserPromptSubmit（`--prompt`）: ターンが始まるたび、その場所の役に今足す文を作り、この会話に前に足した文（会話ごとの控え。TMPDIR の
works-dispatch-role-<会話の id>）と違えば、今の文を足す（会社の形の名前・役・本文を替えたことを、会話を引き継いでいる部署と本社に
届ける。会話を空にしないので、持ち主との話は消えない）。同じなら何も出さない。控えが無い（この版より前に始まった会話）ときも足す。
同じかは、コマンドのパス（プラグインの版の置き場が入る）を除いた字で比べる（_digest）。main に commit が入るたびに版が上がり、そのたびに
役の本文 約 1 万字が足し直されていた（2026-12-22、タスク 031a42）。前の版のパスは、置き場が在る間は今の版に乗り換えて動く（installed.hop）
ので、足し直さなくてよい。Claude Code が前の版の置き場を消した後は動かないので、そのときだけ今のパスの文を足す（_given）。
待ち受けが会話を再開させるとき（wake_hook.py）も、同じ物を再開させる字の頭に足す（changed）。

同じ UserPromptSubmit で、結果報告したことのある部署（属性 company.delivered の在る場所）の会話には、その部署が出した結果報告の、
持ち主が担当者（owner:choose・owner:confirm）の開いた問いを新しい順に最大 OPEN_MAX 件並べ、持ち主の発言がそれに答えたら答えに沿って
動き、--settle で閉じよと足す（owner_open）。持ち主が部署の会話で直に答えても閉じる印を誰も書かず、ダッシュボードの回答待ちに残った
（2026-12-06、タスク ff033d。開いた 53 件のうち 9 件で、出した部署の会話に結果報告の後の人の発言が在った）。どの結果報告がこの部署の
物かは、結果報告の行の from.place（--deliver を打った場所）がこの作業場の下かで見る。開いた問いが無ければ何も足さない。毎ターン走るので、
読むのは、この作業場が結果報告を書いた受信箱の、結果報告と閉じた印の行だけにする（roleopen.open_lines）。読めないときは訳を stderr に出して、持ち主の発言は止めない。

足す文がフックの上限（chat.CONTEXT_LIMIT 字）を超えると、Claude Code は文を会話の場所のファイルに置き、会話には頭の
chat.CONTEXT_PREVIEW 字と置き場のパスだけを入れ、そのファイルを読めとは言わない（https://code.claude.com/docs/en/hooks ）。役の
本文の後ろの手順（--land・--done・担当者の決まり）が黙って落ちる（2026-10-29、タスク 79eacf で役の本文を英語にして、業務改革の部署で
10,185 字になった。タスク 9f790e）ので、役の文を作り直すたび（SessionStart と、changed が今の文を足すとき）に字数を受信箱に控え
（note_size → health.note_size）、--tree と --todo の注記に出す。会社の形を main へ入れる前には rolesize.py が同じ文（compose）を測る。additionalContext に出す文が超えていれば、頭に置き場のファイルを
読めという 1 行を足す（fit。頭の字は会話に入る。待ち受けが再開させる字〔Stop のフックの差し戻し〕には上限の記述が無いので足さない）。

窓口・部署・部署でない会話のどれにも、ほかの会社のリポジトリのファイルを直に書き換えず --ask でその会社に頼む 1 文（OTHER_REPO）を
足す（窓口と部署は役の文〔text_for〕の末尾、部署でない会話は HINT の後ろ）。持ち主に頼まれて他社の本社の作業場に直に書くと、その会社に
commit していない変更が残り、その会社の会話の結果報告や main に入れるのが止まった（2026-11-16 の my_notes。タスク 9ba857）。

会社（会社の形の在るリポジトリ。読み方は上と同じ tree.read_info）の場所で、役の本文を足さない会話（部署の属性の無い作業場の会話、
本社の窓口でない会話）には、ほかの会社への頼み方の 1 行（HINT。--ask <会社の名前> でその会社の窓口に届く）を足す。本社で窓口の名前を
名乗った（claude --name）窓口でない会話には、前の窓口の会話を継ぐなら --desk で席を取り直す 1 行（DESK_HINT）も足す。SendMessage で
頼むとタスク番号のログに依頼元が残らず、受けた側が返し先を覚えておくしかなかった（2026-10-17 に example-app のブランチの会話が my_notes の
段取りに頼んだ）。会社になる前から動いている会話にも届くよう、UserPromptSubmit でも、この会話にまだ何も足していなければ足す
（会社でない場所では何も書かないので、会社になった後のターンで届く。その代わり、会社でない git の場所の会話ではターンごとに会社の形を
読み直す git が 2〜3 回走る）。会社でないリポジトリの会話には何も足さない。
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shlex
import sys
import tempfile
import typing
import deptattrs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    # 持ち主の発言のたびに待たせて走るので、頭で読むのは部署か会社の場所かを見分ける部品だけ。ほかは、要ると分かった後に使う関数の中で読む
    # （docs/internals.md の「起動で読む物」）
    from kit import filex  # noqa: E402
    from ports import chat  # noqa: E402
    import gitx  # noqa: E402
    import installed  # noqa: E402
    import placeattrs  # noqa: E402
    import roleseat  # noqa: E402
except (ImportError, SyntaxError) as _e:
    if __name__ != "__main__":
        raise   # フックとして走っていない（待ち受けと、字数の検査 rolesize.py が読む）。黙って終わらず、読んだ側に決めさせる
    # どの会話の始まりにも走るので、PATH の python3 が古い（tomllib の無い 3.10 以前）ときも会話を邪魔しない
    print(f"works-dispatch: 役を足すフックを動かせない（Python 3.11 以上が要る: {_e}）", file=sys.stderr)
    sys.exit(0)

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from companytypes import Info, Shape
    from porttypes import Payload, Session

    _Flags = tuple[bool, str | None, str | None, list[str]]   # _append_notes の flags

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

# 部署でない会話に足す、ほかの会社への頼み方（毎回の起動の量に入るので 1 行に保つ）
HINT = ("works-dispatch: ここは会社「{company}」のリポジトリだが、この会話は部署ではない。ほかの会社に頼むときは SendMessage でなく "
        "`{run} --ask <会社の名前> --text <タスク>` を打つ（その会社の窓口に届き、タスク番号のログに依頼元が残って、結果報告はこの会話の "
        "{term} の窓に返る。会社と仕事ごとの宛て方は同じコマンドの `--tree`）。部署や PR の会話への返事の要らない一言も、"
        "{term} のペインに直に打たず `{run} --say <宛先> --text <知らせ>` で送る。{other}")
# ほかの会社のリポジトリに直に書かせない 1 文（窓口・部署・部署でない会話のどれにも足す）。2026-11-16 に works-factory の窓口が、持ち主に
# 「日記か my_notes に書いておいて」と頼まれ、my_notes の本社の作業場の日記に直に書いて commit せずに残し、my_notes の司令塔の結果報告の
# 検査（本社の作業場に commit していない変更が有ると止める）が約 2 時間止まった（タスク 9ba857）。同じ日の朝の日記は --ask で my_notes に
# タスク、my_notes の部署がブランチで書いて main に入れていた（my_notes の 12f33fcd2）
OTHER_REPO = ("ほかの会社のリポジトリ（会社の形を持つ別のリポジトリの clone とその worktree。この会話の会社の本社と部署の作業場は入らない）のファイルは、"
              "持ち主に書いてと頼まれたときも直に書き換えず、`{run} --ask <会社の名前> --text <タスク>` でその会社に頼む"
              "（その会社の部署がブランチで書いて main に入れる。直に書くと、その会社の本社の作業場に commit していない変更が残り、"
              "その会社の会話の結果報告や main に入れるのが止まる）。")
# 部署の会話に、Bash の TMPDIR を会話の置き場に向けた（put_tmpdir）ときに足す 1 文。TMPDIR を読まずに /tmp を直に書く手と、古い版を丸ごと取り出す手（タスク 917e0a）を減らす（タスク 96620c。
# 2026-11-28 に / を埋めた /tmp の大きな物〔review-venv・sweepvenv-・takt- など〕は、ツールでなく会話が /tmp を直に書いて作った物だった）
# terms: english-begin
TMPDIR_NOTE = ("This conversation's Bash has TMPDIR set to {where}. It is removed with the conversation, and folding the department "
               "does not copy it. Put scratch files, virtualenvs and build output under `$TMPDIR`. Do not write literal /tmp paths: "
               "they outlive the conversation, and on 2026-11-28 they filled the disk. {read_old}")
# terms: english-end
# 本社（代表の clone）の、窓口の席を持たない会話に HINT の後ろに足す 1 行。窓口の会話を開き直した会話が席を取り直さないと、待ち受けが
# 張られず、結果報告が渡らない（前の版では予備の道の打ち込みで人の入力フィールドに入った。2026-10-30 の my_notes の司令塔。タスク番号 d46e09、タスク 2827a8）
DESK_HINT = ("works-dispatch: この本社の窓口の席は窓口「{name}」の会話（会話 {session}）が持つ。前の窓口の会話を継ぐなら "
             "`{run} --desk` で席を取り直す（席の無い会話には待ち受けが張られず、結果報告はログに置かれるだけでこの会話には渡らない。"
             "前の会話がまだ動いていると断られたら、出力のとおりにその会話を終えてから打ち直す）。")


def tmpdir_note(where: str) -> str:
    """部署の会話に、Bash の TMPDIR を where に向けたと知らせる 1 文（TMPDIR_NOTE）。"""
    import tmproom
    return TMPDIR_NOTE.format(where=where, read_old=tmproom.READ_OLD)


def _append_line(path: str, line: str) -> None:
    """CLAUDE_ENV_FILE（path）に 1 行を足す（同じ行がもう在れば足さない）。"""
    try:
        with open(path, encoding="utf-8") as f:
            if line in f.read().splitlines():
                return
    except OSError:  # noqa: S110 読めなければ、まだ書いていないとみて下で書く
        pass
    with open(path, "a", encoding="utf-8", newline="\n") as f:   # bash が走らせるので、Windows でも行末に \r を付けない
        f.write(line + "\n")


def put_env(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> None:
    """部署の gh のアカウントの鍵を、会話の Bash の GH_TOKEN に入れる 1 行を CLAUDE_ENV_FILE に足す（もう在れば足さない）。"""
    path = env.get(chat.ENV_FILE)
    if not attrs.gh_user or not path:
        return
    from nodes import role
    _append_line(path, role.env_line(attrs.gh_user))


def put_tmpdir(attrs: deptattrs.Attrs, env: Mapping[str, str], posix: bool = os.name != "nt") -> str | None:
    """部署の会話の Bash の一時の置き場（TMPDIR）を、その会話の裏の処理の置き場の中（$CLAUDE_JOB_DIR/tmp/tmpdir）に向ける 1 行を
    CLAUDE_ENV_FILE に足す（タスク 96620c。部署が /tmp に置いた venv や build の物が会話の後も残り、/ を埋めた）。その場所は会話を消すと
    一緒に消え、部署を畳むときの一時の置き場の写し（cleankeep.keep_tmp）も写さない。足した場所を返す。部署でない・裏の会話でない
    （CLAUDE_JOB_DIR が無い）・Windows（Git Bash に Windows の形のパスを渡さない）ときは足さずに None。"""
    path, job = env.get(chat.ENV_FILE), env.get(chat.JOB_ENV)
    if not attrs.role or not path or not job or not posix:
        return None
    import cleankeep
    where = os.path.join(job, "tmp", cleankeep.TMPDIR_NAME)
    os.makedirs(where, exist_ok=True)
    _append_line(path, f"export TMPDIR={shlex.quote(where)}")
    return where


def text_for(cwd: str, env: Mapping[str, str] = os.environ, attrs: deptattrs.Attrs | None = None) -> str | None:
    """その場所で足す文。部署でなければ None。"""
    attrs = placeattrs.read(cwd) if attrs is None else attrs
    if not attrs.role:
        return None
    import roleshape
    got = roleshape.shape_at(cwd, attrs, env)
    return compose(*got, attrs, head_office=gitx.is_main_worktree(cwd) is True) if got else None


def compose(root: str, info: Info, shape: Shape, attrs: deptattrs.Attrs, head_office: bool) -> str:
    """会社の形（root・info・shape。roleshape.shape_at の答え）から組む、属性 attrs の部署か窓口（head_office）に足す文。場所は読まない
    （main へ入れる前に字数を測る rolesize.py が、まだ立てていない部署の文を同じ道で組む）。"""
    from nodes import role
    assert attrs.role is not None   # 役の無い場所では呼ばない（text_for・rolesize）
    name = role.current(shape, attrs.role)
    company = info.get("name") or os.path.basename(os.path.normpath(root))
    duty = next((x for x in info.get("skills", []) if attrs.name and x.get("name") == attrs.name), None) \
        or role.asked_of(info.get("skills", []), attrs.name)   # タスクごとの部署（per-ask）は受け持ちの名前で始まる
    text = role.context(name, role.entry(shape, name), role.Membership(company, duty, head_office, attrs.lifecycle), shape["shared"])
    if attrs.name:
        text += commands_text(attrs.name, attrs.lifecycle != gitx.PERSISTENT, desk=head_office)
    text += "\n\n" + OTHER_REPO.format(run=installed.RUN)   # 名前の無い部署・窓口にも足す
    problems = info.get("problems", []) + shape["problems"]
    if problems:
        text += f"\n（会社の形を読めない所がある: {problems[0]}）"
    return text + parked_text(attrs)


def commands_text(dept: str, ephemeral: bool, desk: bool = False) -> str:
    """部署の会話に足す、よく打つコマンドの全文。部署の会話はこれらを打つたびにスキルの別ファイル（deliver.md・land.md・clean.md）を
    読んでいた（2026-10-22〜29 の会話の記録で、スキルとして読んだ別ファイルの字数の 7 割がこの 3 本。タスク af40f6）ので、字を渡して読まずに済ませる。
    本社の窓口（desk）には、結果報告・main に入れる・終わりの印を足さず、頼む・足す・知らせるだけを足す。足す・知らせるは、ほかの会話の
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（2026-10-23〜29 に example-app の窓口が、PR の会話へのタスク・
    再開の合図・返しを 52 回直に打っていた。タスク番号 23101c）。"""
    from ports import term
    talk = [f"- 頼む: {installed.RUN} --ask <宛先> --text <タスク>（長いタスクは --text の代わりに --brief <ファイル>）",
            f"- 頼んだ後の変更・足し・中止: {installed.RUN} --note <タスク番号> --text <足し>",
            f"- 返事の要らない知らせ（一言・再開の合図・PR の会話への連絡）: {installed.RUN} --say <部署の名前かブランチか #PR の番号> --text <知らせ>"
            f"（ほかの会話の {term.NAME} のペインに直に打たない。--say も窓には打たず、ログから待ち受けが裏で渡す。/model・/exit など / で始まる字は送らず、"
            "会社の形と --move・--retire で替える）"]
    if desk:
        lines = talk
    else:
        lines = [f"- 結果報告: {installed.RUN} --deliver <要約のファイル>（結果報告したタスクの続きを返し直すときは --again を足す）",
                 f"- main に入れる: {installed.RUN} --land {shlex.quote(dept)}（Bash の run_in_background で打ち、終わりの知らせで結果を見る。自動の権限の判定〔auto mode〕に止められたら打ち直さず、結果報告で窓口に知らせる）",
                 *talk]
        if ephemeral:
            lines.append(f"- 終わりの印（結果報告して main に入れ終えたら）: {installed.RUN} --done")
    return ("\n\nworks-dispatch のコマンド（この字のまま打つ。打つ前にスキル /works-dispatch:dispatch や別ファイルを読まない。"
            "断られたら出力の訳どおりに直して打ち直し、それで直せないときと、ほかのコマンドを打つときだけスキルを読む）:\n" + "\n".join(lines))


# 保留にしたタスクの行の頭（役の本文の控え〔_digest〕は、ここから後ろを見ない）
PARKED_HEAD = "\n\nこの部署が回答待ちのまま保留にしたタスク（今のタスクとは別。ログでは回答待ちのまま閉じていない）:\n"


def parked_text(attrs: deptattrs.Attrs) -> str:
    """保留にしたタスク（--wait --park）が在れば、会話の始まりに足す行。/clear の後の会話も、回答待ちのタスクと返し方を知る。"""
    if not attrs.parked:
        return ""
    from nodes import deliver
    parked = deliver.parked_of(attrs)
    if not parked:
        return ""
    lines = [f"- タスク番号 {p['id']}（依頼元 {p.get('boss') or '-'}。{p.get('why') or '-'}）" for p in parked]
    return (PARKED_HEAD + "\n".join(lines)
            + f"\n答えが出たら、要約を書いて {installed.RUN} --deliver <要約のファイル> --for <タスク番号> でその依頼元へ返す"
            + "（本文は依頼元の受信箱の <タスク番号>-ask.md）")


# 上限を超えた文の頭に足す 1 行（会話には頭の chat.CONTEXT_PREVIEW 字しか入らないので、ここで置き場のファイルを読ませる）
OVER_HEAD = ("（works-dispatch: この文は {chars:,} 字で、フックの上限 {limit:,} 字を超えたので、会話には頭の {preview:,} 字しか入っていない。"
             "続きの手順が落ちているので、下に示された置き場のファイルを Read で全部読んでから進める）")


def note_size(text: str, cwd: str, attrs: deptattrs.Attrs) -> None:
    """部署か窓口に足す役の文 text の字数を受信箱に控える（health.note_size。上限を超えていれば書き、収まれば消す）。書けなくても止めない。
    役の文を作り直したとき（SessionStart と、changed が今の文を足すとき）に呼ぶ。"""
    import health
    from taskcore import logs
    try:
        here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
        if here and common:
            health.note_size(logs.inbox_of(common), here, attrs.name or attrs.role, len(text))
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 役の本文の字数を控えられなかった（{e}）", file=sys.stderr)


def fit(text: str) -> str:
    """additionalContext に出す文 text が上限を超えていれば、頭に OVER_HEAD を足した文。収まっていればそのまま。"""
    if len(text) <= chat.CONTEXT_LIMIT:
        return text
    return OVER_HEAD.format(chars=len(text), limit=chat.CONTEXT_LIMIT, preview=chat.CONTEXT_PREVIEW) + "\n" + text


def hint_for(cwd: str, env: Mapping[str, str] = os.environ, attrs: deptattrs.Attrs | None = None, title: str | None = None) -> str | None:
    """部署でない会話に足す頼み方の 1 行（HINT）。本社の、窓口の名前（company.name か前の名前）を付けて起動した窓口でない会話
    （title は claude --name の名前）には、窓口の席を取り直す 1 行（DESK_HINT）を足す。名前の無い試し（claude -p）やほかの会話には
    足さない（読んだ試しが --desk で席を取りうる。53d5d1・6be241）。会社の場所でなければ None。"""
    common = gitx.common_dir(cwd)
    if not common:
        return None
    import config
    from nodes import tree
    from ports import term
    attrs = placeattrs.read(cwd) if attrs is None else attrs
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(attrs.config, env), gitx)
    if not info.get("source"):
        return None
    text = HINT.format(company=tree.company_name(root, info), run=installed.RUN, term=term.NAME, other=OTHER_REPO.format(run=installed.RUN))
    here = gitx.git_dir(cwd)
    named = bool(title) and title in [attrs.name, *gitx.former_names(attrs)]
    if attrs.role and named and here and filex.same(here, common):   # 本社で、席は別の会話が持つ
        text += "\n" + DESK_HINT.format(name=attrs.name or attrs.role, session=attrs.session or "-", run=installed.RUN)
    return text


def seen_path(sid: str, env: Mapping[str, str] = os.environ) -> str:
    """この会話に前に足した文の控え（1 行目が中身の digest、2 行目が文に書いた dispatch.py のパス）の置き場。"""
    folder = env.get("TMPDIR") or tempfile.gettempdir()
    return os.path.join(folder, f"works-dispatch-role-{''.join(c for c in sid if c.isalnum() or c == '-')}")


def _digest(text: str) -> str:
    # 保留のタスクの行（parked_text）は除く。保留はこの会話が --wait --park と --deliver --for で増やし減らすので、変わっても役の本文を
    # 足し直さない（足し直すと、替わっていない役の本文が CHANGED_HEAD の下にもう一度全部入る）。コマンドの頭（RUN）も、版とアカウントの
    # 置き場が入るだけで中身は同じなので除く
    return hashlib.sha256(text.split(PARKED_HEAD, 1)[0].replace(installed.RUN, "<RUN>").encode("utf-8")).hexdigest()


def _given(sid: str, text: str, env: Mapping[str, str]) -> bool:
    """この会話に text と同じ中身の文を前に足していて、その文に書いた dispatch.py がまだ在るか。控えが無い・読めないなら偽。"""
    try:
        with open(seen_path(sid, env), encoding="utf-8") as f:
            was, _, script = f.read().strip().partition("\n")
    except OSError:   # 控えが読めなければ、まだ渡していないとみる
        return False
    return was == _digest(text) and os.path.isfile(script)


def remember(sid: str | None, text: str, env: Mapping[str, str] = os.environ) -> None:
    """この会話に足した文の控えを書く。書けなくても会話は止めない。"""
    if not sid:
        return
    try:
        with open(seen_path(sid, env), "w", encoding="utf-8") as f:
            f.write(f"{_digest(text)}\n{installed.DISPATCH_PY}")
    except OSError:  # noqa: S110 控えを書けなくても続ける（次の回にもう一度足すだけ）
        pass


# ターンの途中で足す文の頭（会話の始まりに足した文を、今の物で読み替えさせる）
CHANGED_MARK = "works-dispatch:role-changed"   # 会話の記録から足し直しを見分ける印（docs/reform/dispatch-overhead.py が読む）
CHANGED_HEAD = f"（{CHANGED_MARK}）この会話の役の本文が替わったので、今の物に読み替える（前に足された役の本文より、こちらが先）:"


def changed(payload: Payload, env: Mapping[str, str] = os.environ, attrs: deptattrs.Attrs | None = None) -> str | None:
    """この会話に前に足した文と、その場所の役に今足す文が違えば、足す字（CHANGED_HEAD と今の文）。同じか役の無い場所なら None。"""
    sid, cwd = payload.get("session_id"), payload.get("cwd") or os.getcwd()
    if not sid:
        return None
    attrs = placeattrs.read(cwd) if attrs is None else attrs
    if not attrs.role or not placeattrs.own_talk(attrs, payload):
        return None   # 部署でない場所か、場所の属性の会話でない会話（本社の持ち主のほかの会話など）
    text = text_for(cwd, env, attrs)
    if not text:
        return None
    if _given(sid, text, env):
        return None
    remember(sid, text, env)
    note_size(text, cwd, attrs)   # 待ち受けが再開させる字（wake_hook）に足す道でも、控えを今の文にそろえる
    return f"{CHANGED_HEAD}\n{text}"


def late_hint(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ, seated_: Callable[[Payload, str, deptattrs.Attrs], bool] | None = None) -> str | None:
    """この会話にまだ何も足していない（控えが無い）、役の本文を受けない会話で、場所が会社なら HINT。足したら控えを書く。
    会社になる前から動いている会話に、会社になった後のターンで届ける。"""
    sid = payload.get("session_id")
    if not sid or os.path.exists(seen_path(sid, env)):
        return None
    if attrs.role and (seated_ or (lambda p, c, a: roleseat.seated(p, c, a, env=env)))(payload, cwd, attrs):
        return None   # 部署か窓口の会話（役の本文は changed が足す）
    text = hint_for(cwd, env, attrs, payload.get("session_title"))
    if text:
        remember(sid, text, env)
    return text


def _renamed(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> str | None:
    """属性の役の名前が前の名前なら書き直し、書いた今の名前を返す（roleshape.rename_role）。役の無い場所か、書かなければ None。"""
    if not attrs.role:
        return None
    import roleshape
    return roleshape.rename_role(cwd, attrs, env)


def _owner_open(payload: Payload, cwd: str, attrs: deptattrs.Attrs) -> str | None:
    """この部署の結果報告の、開いた持ち主の問いを並べる文（roleopen.owner_open）。結果報告したことの無い場所では部品も読まない。"""
    if not (attrs.delivered_to or attrs.delivered):
        return None
    import roleopen
    return roleopen.owner_open(payload, cwd, attrs, installed.RUN)


def prompt(stdin: typing.IO[str] = sys.stdin, env: Mapping[str, str] = os.environ) -> int:
    """UserPromptSubmit（--prompt）。2 本目の会話（stood_down）なら発言を止める。ほかは、役の文が替わっていれば、今の文を足す。"""
    payload = typing.cast("Payload", filex.stream_dict(stdin) or {})   # フックの入力の表
    reason = roleseat.stood_down(env)
    if reason:
        # 発言を止める答え（https://code.claude.com/docs/en/hooks の UserPromptSubmit の decision: "block"。発言は会話に入らない）
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    attrs = placeattrs.read(cwd)
    try:
        if _renamed(cwd, attrs, env):
            attrs = placeattrs.read(cwd)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 役の名前を書き直せなかった（{e}）", file=sys.stderr)
    text = changed(payload, env, attrs) or late_hint(payload, cwd, attrs, env)
    try:
        asked = _owner_open(payload, cwd, attrs)
    except Exception as e:   # noqa: BLE001（ログが読めない・形が違っても、持ち主の発言を止めない）
        print(f"works-dispatch: 開いた持ち主の問いを読めなかった（{type(e).__name__}: {e}）", file=sys.stderr)
        asked = None
    text = fit("\n\n".join(x for x in (text, asked) if x))   # 上限を超えたら、開いた問いも置き場のファイルの側に入るので、頭で読めと言う
    if text:
        print(chat.added_context(chat.PROMPT, text))
    return 0


def _take_seat_safely(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[deptattrs.Attrs, Session | None, list[str]]:
    """席の取り合い（take_seat）を、書けなくても会話を止めずに回す。返しは (属性, 先に居る会話, 足す訳の行)。"""
    held: Session | None = None
    seat_notes: list[str] = []
    try:
        attrs, held, seat_notes = roleseat.take_seat(payload, cwd, attrs, env)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 確認で止まった起動の後に始まった会話を、部署の会話として書けなかった（{e}）", file=sys.stderr)
    return attrs, held, seat_notes


def _rewrite_attrs(payload: Payload, cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[deptattrs.Attrs, list[str | None]]:
    """会話の id と役の名前を書き直す。返しは (属性, 書いた物の 2 項 [会話の id, 役の名前])。"""
    wrote: list[str | None] = [None, None]
    try:
        wrote = [roleseat.refresh_session(payload, cwd, attrs, env=env), _renamed(cwd, attrs, env)]
        if any(wrote):
            attrs = placeattrs.read(cwd)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 部署の会話の id か役の名前を書き直せなかった（{e}）", file=sys.stderr)
    return attrs, wrote


def _put_env_files(attrs: deptattrs.Attrs, env: Mapping[str, str]) -> str | None:
    """会話の Bash の環境（GH_TOKEN と TMPDIR）を整える。返しは TMPDIR を向けた置き場（向けなければ None）。"""
    try:
        put_env(attrs, env)
    except OSError as e:
        print(f"works-dispatch: GH_TOKEN を入れる行を書けなかった（{e}）", file=sys.stderr)
    tmp = None
    try:
        tmp = put_tmpdir(attrs, env)
    except OSError as e:
        print(f"works-dispatch: TMPDIR を会話の置き場に向ける行を書けなかった（{e}）", file=sys.stderr)
    return tmp


def _base_text(payload: Payload, cwd: str, env: Mapping[str, str], attrs: deptattrs.Attrs) -> tuple[str | None, bool]:
    """足す本文を作り、控える。返しは (本文, 部署の会話か)。"""
    dept = bool(attrs.role) and roleseat.seated(payload, cwd, attrs, env=env)
    text = text_for(cwd, env, attrs) if dept else hint_for(cwd, env, attrs, payload.get("session_title"))
    if text:
        # 控えるのは引き継ぎの一行を付ける前の本文（次の発言の changed は text_for と比べるので、一行込みで控えると
        # 替わっていない役の本文を足し直す）
        remember(payload.get("session_id"), text, env)
    return text, dept


def _append_notes(text: str | None, cwd: str, attrs: deptattrs.Attrs, flags: _Flags) -> str | None:
    """本文の後ろに、席の引き継ぎ・TMPDIR・席の訳の行を足す。flags は (部署の会話か, 会話の id を書いたか, TMPDIR の置き場, 席の訳の行)。"""
    dept, wrote_session, tmp, seat_notes = flags
    if text and wrote_session and gitx.is_main_worktree(cwd) is True:
        # 本社の窓口の会話が /clear などで会話の id を替えた: 席はこのフックが引き継いだと会話に知らせる（窓口が空にした後に毎回
        # --desk --dry-run を打って確かめなくてよい。c52730 の 6）
        text += (f"\n（窓口 {attrs.name or '-'} の席はこの会話に引き継いだ: 属性の会話の id（company.session）をこの会話の id に"
                 "書き直した。--desk を打ち直さなくてよい）")
    if text and dept and tmp:
        text += "\n\n" + tmpdir_note(tmp)
    if text and seat_notes:
        text += "\n\n" + "\n".join(seat_notes)
    return text


def main(stdin: typing.IO[str] = sys.stdin, env: Mapping[str, str] = os.environ) -> int:
    payload = typing.cast("Payload", filex.stream_dict(stdin) or {})   # フックの入力の表
    if chat.in_subagent(payload):
        return 0   # サブエージェントの compact の SessionStart。役の本文は本体の会話の物で、サブエージェントに部署を名乗らせない
    if roleseat.stood_down(env):
        # 2 本目と見て止めた会話の /clear・compact・resume: 属性の会話の id を書き直さず（部署の会話の席を奪わない）、役の本文も足さない
        print(chat.added_context(chat.START, roleseat.STANDDOWN_AGAIN))
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    attrs, held, seat_notes = _take_seat_safely(payload, cwd, placeattrs.read(cwd), env)
    if held:
        return roleseat.stand_down(held, attrs, env)
    attrs, wrote = _rewrite_attrs(payload, cwd, attrs, env)
    tmp = _put_env_files(attrs, env)
    text, dept = _base_text(payload, cwd, env, attrs)
    text = _append_notes(text, cwd, attrs, (dept, wrote[0], tmp, seat_notes))
    if text and dept:
        note_size(text, cwd, attrs)   # 上限と比べるのは、後ろに足した行（_append_notes）も入れた、実際に出す文
        text = fit(text)
    if text:
        print(chat.added_context(chat.START, text))
    return 0


if __name__ == "__main__":
    sys.exit(prompt() if sys.argv[1:2] == ["--prompt"] else main())
