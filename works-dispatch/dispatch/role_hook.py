#!/usr/bin/env python3
"""SessionStart のフック: 会話を起動した場所が部署か本社の窓口（--desk）なら、その役の本文を会話の指示に足す（会社の形の設計 4.8）。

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
新しく起動した会話（startup）では書かない（部署の場所で人が別の会話を開いても、部署の会話を取り違えない）。本社（代表の clone）では、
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
待ち受けが会話を再開させるとき（wake_hook.py）も、同じ物を再開させる字の頭に足す（changed）。

同じ UserPromptSubmit で、結果報告したことのある部署（属性 company.delivered の在る場所）の会話には、その部署が出した結果報告の、
持ち主が担当者（owner:choose・owner:confirm）の開いた問いを新しい順に最大 OPEN_MAX 件並べ、持ち主の発言がそれに答えたら答えに沿って
動き、--settle で閉じよと足す（owner_open）。持ち主が部署の会話で直に答えても閉じる印を誰も書かず、ダッシュボードの回答待ちに残った
（2026-12-06、タスク ff033d。開いた 53 件のうち 9 件で、出した部署の会話に結果報告の後の人の発言が在った）。どの結果報告がこの部署の
物かは、結果報告の行の from.place（--deliver を打った場所）がこの作業場の下かで見る。開いた問いが無ければ何も足さない。受信箱をたどって
読むので、毎ターン約 0.6 秒かかる（2026-12-06 の my_notes の実データ）。読めないときは訳を stderr に出して、持ち主の発言は止めない。

足す文がフックの上限（chat.CONTEXT_LIMIT 字）を超えると、Claude Code は文を会話の場所のファイルに置き、会話には頭の
chat.CONTEXT_PREVIEW 字と置き場のパスだけを入れ、そのファイルを読めとは言わない（https://code.claude.com/docs/en/hooks ）。役の
本文の後ろの手順（--land・--done・担当者の決まり）が黙って落ちる（2026-10-29、タスク 79eacf で役の本文を英語にして、業務改革の部署で
10,185 字になった。タスク 9f790e）ので、役の文を作り直すたび（SessionStart と、changed が今の文を足すとき）に字数を受信箱に控え
（note_size → health.note_size）、--tree と --todo の注記に出す。additionalContext に出す文が超えていれば、頭に置き場のファイルを
読めという 1 行を足す（fit。頭の字は会話に入る。待ち受けが再開させる字〔Stop のフックの差し戻し〕には上限の記述が無いので足さない）。

窓口・部署・部署でない会話のどれにも、ほかの会社のリポジトリのファイルを直に書き換えず --ask でその会社に頼む 1 文（OTHER_REPO）を
足す（窓口と部署は役の文〔text_for〕の末尾、部署でない会話は HINT の後ろ）。持ち主に頼まれて他社の本社の作業場に直に書くと、その会社に
commit していない変更が残り、その会社の会話の結果報告や main に入れるのが止まった（2026-11-16 の my_notes。タスク 9ba857）。

会社（会社の形の在るリポジトリ。読み方は上と同じ tree.read_info）の場所で、役の本文を足さない会話（部署の属性の無い作業場の会話、
本社の窓口でない会話）には、ほかの会社への頼み方の 1 行（HINT。--ask <会社の名前> でその会社の窓口に届く）を足す。本社で窓口の名前を
名乗った（claude --name）窓口でない会話には、前の窓口の会話を継ぐなら --desk で席を取り直す 1 行（DESK_HINT）も足す。SendMessage で
頼むとタスク番号のログに依頼元が残らず、受けた側が返し先を覚えておくしかなかった（2026-10-17 に guided-resolver のブランチの会話が my_notes の
段取りに頼んだ）。会社になる前から動いている会話にも届くよう、UserPromptSubmit でも、この会話にまだ何も足していなければ足す
（会社でない場所では何も書かないので、会社になった後のターンで届く。その代わり、会社でない git の場所の会話ではターンごとに会社の形を
読み直す git が 2〜3 回走る）。会社でないリポジトリの会話には何も足さない。
"""

import hashlib
import json
import os
import pathlib
import shlex
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
try:
    from ports import chat, chat_proc, term  # noqa: E402
    import config  # noqa: E402
    import filex  # noqa: E402
    import gitx  # noqa: E402
    import health  # noqa: E402
    import rolelaunch  # noqa: E402
    import roleload  # noqa: E402
    from nodes import clean, deliver, launch, provision, role, tree  # noqa: E402
except (ImportError, SyntaxError) as _e:
    # どの会話の始まりにも走るので、PATH の python3 が古い（tomllib の無い 3.10 以前）ときも会話を邪魔しない
    print(f"works-dispatch: 役を足すフックを動かせない（Python 3.11 以上が要る: {_e}）", file=sys.stderr)
    sys.exit(0)

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")
# 会話に「この字で頼め」と渡す dispatch.py の起動コマンド（roster.RUN と同じ作り。この会話のフックは orders を読み込まずに済ませる）
RUN = " ".join(shlex.quote(pathlib.Path(x).as_posix()) for x in (sys.executable, DISPATCH_PY))

# 部署でない会話に足す、ほかの会社への頼み方（毎回の起動の量に入るので 1 行に保つ）
HINT = ("works-dispatch: ここは会社「{company}」のリポジトリだが、この会話は部署ではない。ほかの会社に頼むときは SendMessage でなく "
        "`{run} --ask <会社の名前> --text <タスク>` を打つ（その会社の窓口に届き、タスク番号のログに依頼元が残って、結果報告はこの会話の "
        f"{term.NAME} の窓に返る。会社と仕事ごとの宛て方は同じコマンドの `--tree`）。部署や PR の会話への返事の要らない一言も、"
        f"{term.NAME} のペインに直に打たず `{{run}} --say <宛先> --text <知らせ>` で送る。{{other}}")
# ほかの会社のリポジトリに直に書かせない 1 文（窓口・部署・部署でない会話のどれにも足す）。2026-11-16 に works-factory の窓口が、持ち主に
# 「日記か my_notes に書いておいて」と頼まれ、my_notes の本社の作業場の日記に直に書いて commit せずに残し、my_notes の司令塔の結果報告の
# 検査（本社の作業場に commit していない変更が有ると止める）が約 2 時間止まった（タスク 9ba857）。同じ日の朝の日記は --ask で my_notes に
# タスク、my_notes の部署がブランチで書いて main に入れていた（my_notes の 12f33fcd2）
OTHER_REPO = ("ほかの会社のリポジトリ（会社の形を持つ別のリポジトリの clone とその worktree。この会話の会社の本社と部署の作業場は入らない）のファイルは、"
              "持ち主に書いてと頼まれたときも直に書き換えず、`{run} --ask <会社の名前> --text <タスク>` でその会社に頼む"
              "（その会社の部署がブランチで書いて main に入れる。直に書くと、その会社の本社の作業場に commit していない変更が残り、"
              "その会社の会話の結果報告や main に入れるのが止まる）。")
# 部署の会話に、Bash の TMPDIR を会話の置き場に向けた（put_tmpdir）ときに足す 1 文。TMPDIR を読まずに /tmp を直に書く手を減らす（タスク 96620c。
# 2026-11-28 に / を埋めた /tmp の大きな物〔review-venv・sweepvenv-・takt- など〕は、ツールでなく会話が /tmp を直に書いて作った物だった）
# terms: english-begin
TMPDIR_NOTE = ("This conversation's Bash has TMPDIR set to {where}. It is removed with the conversation, and folding the department "
               "does not copy it. Put scratch files, virtualenvs and build output under `$TMPDIR`. Do not write literal /tmp paths: "
               "they outlive the conversation, and on 2026-11-28 they filled the disk.")
# terms: english-end
# 部署の会話に、その部署が出した結果報告の、持ち主が担当者の開いた問いを並べて足す文（owner_open）。持ち主が部署の会話で直に答えても
# 閉じる印（--settle の settled の行）を誰も書かず、ダッシュボードの回答待ちに残った（2026-12-06、タスク ff033d。開いた 53 件のうち 9 件で、
# 出した部署の会話に結果報告の後の人の発言が在った）
OPEN_MAX = 8      # 並べる問いの数（毎ターンの量に入るので絞る。古い残りは数だけ）
OPEN_CHARS = 120  # 問いの字の頭から出す字数
# terms: english-begin
OPEN_NOTE = ("works-dispatch: owner questions from this department's deliveries are still open on the board:\n{items}\n"
             "If the owner's message (typed here, or relayed in an ask or note) answers one of them or makes it moot, act on the "
             "answer, then close it with `{run} --settle <id> --text <why, quoting the owner's words>` (run it from this workspace). "
             "Do not close a question the owner has not answered. If the message does not touch them, ignore this note.")
OPEN_MORE = "- and {n} older ones (listed on the board)"
# terms: english-end
# 本社（代表の clone）の、窓口の席を持たない会話に HINT の後ろに足す 1 行。窓口の会話を開き直した会話が席を取り直さないと、待ち受けが
# 張られず、結果報告が渡らない（前の版では予備の道の打ち込みで人の入力フィールドに入った。2026-10-30 の my_notes の司令塔。タスク番号 d46e09、タスク 2827a8）
DESK_HINT = ("works-dispatch: この本社の窓口の席は窓口「{name}」の会話（会話 {session}）が持つ。前の窓口の会話を継ぐなら "
             "`{run} --desk` で席を取り直す（席の無い会話には待ち受けが張られず、結果報告はログに置かれるだけでこの会話には渡らない。"
             "前の会話がまだ動いていると断られたら、出力のとおりにその会話を終えてから打ち直す）。")


def _append_line(path, line):
    """CLAUDE_ENV_FILE（path）に 1 行を足す（同じ行がもう在れば足さない）。"""
    try:
        with open(path, encoding="utf-8") as f:
            if line in f.read().splitlines():
                return
    except OSError:
        pass
    with open(path, "a", encoding="utf-8", newline="\n") as f:   # bash が走らせるので、Windows でも行末に \r を付けない
        f.write(line + "\n")


def put_env(attrs, env):
    """部署の gh のアカウントの鍵を、会話の Bash の GH_TOKEN に入れる 1 行を CLAUDE_ENV_FILE に足す（もう在れば足さない）。"""
    path = env.get(chat.ENV_FILE)
    if not attrs.get("gh-user") or not path:
        return
    _append_line(path, role.env_line(attrs["gh-user"]))


def put_tmpdir(attrs, env, posix=os.name != "nt"):
    """部署の会話の Bash の一時の置き場（TMPDIR）を、その会話の裏の処理の置き場の中（$CLAUDE_JOB_DIR/tmp/tmpdir）に向ける 1 行を
    CLAUDE_ENV_FILE に足す（タスク 96620c。部署が /tmp に置いた venv や build の物が会話の後も残り、/ を埋めた）。その場所は会話を消すと
    一緒に消え、部署を畳むときの一時の置き場の写し（clean.keep_tmp）も写さない。足した場所を返す。部署でない・裏の会話でない
    （CLAUDE_JOB_DIR が無い）・Windows（Git Bash に Windows の形のパスを渡さない）ときは足さずに None。"""
    path, job = env.get(chat.ENV_FILE), env.get(chat.JOB_ENV)
    if not attrs.get("role") or not path or not job or not posix:
        return None
    where = os.path.join(job, "tmp", clean.TMPDIR_NAME)
    os.makedirs(where, exist_ok=True)
    _append_line(path, f"export TMPDIR={shlex.quote(where)}")
    return where


# 会話の id が変わるやり直し（SessionStart の source）
RENEWED = ("clear", "compact", "resume")


def refresh_session(payload, cwd, attrs, same=lambda attrs: chat_proc.in_process(attrs.get("pid"))):
    """部署か本社の窓口の会話をやり直して会話の id が変わったら、属性 company.session を書き直す。書いたら新しい id、書かなければ None。"""
    sid = payload.get("session_id")
    if not (attrs.get("role") and sid and payload.get("source") in RENEWED and attrs.get("session") != sid):
        return None
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if not here or not common:
        return None
    if provision.desk_seat(here, common, attrs) and not same(attrs):
        return None   # 窓口の席（本社か、本社の属性が写った作業場）の、窓口でない会話
    provision.mark(cwd, gitx.root_of(common), provision.renew_session(attrs, sid), gitx)
    return sid


# 2 本目の会話の印（裏の会話の置き場 CLAUDE_JOB_DIR の下のファイル）。会話の始まり（take_seat）が書き、UserPromptSubmit（prompt）が
# 見て、この会話への発言を止める。置き場は会話を消すと一緒に消える
STANDDOWN = "works-dispatch-standdown"
ENDED = ("done", "failed", "stopped")


def _held_alive(attrs, env, listed=None):
    """属性の会話（company.session）が会話の一覧で動いているなら、その 1 件。一覧は属性のアカウント（company.account）の設定のフォルダで
    読む（dispatch の設定に無ければ、この会話のフォルダ）。読めなければ None（止めない側に倒す）。"""
    if listed is None:
        folder = next((x.config_dir for x in _accounts(attrs, env) if x.name == attrs.get("account")), None)
        try:
            listed = chat.sessions(folder)
        except chat.Error:
            return None
    return next((x for x in listed if x.get("sessionId") == attrs.get("session") and x.get("state") not in ENDED), None)


def _attach_later(blocked, job, cwd, h=term, pause=None, looks=launch.ATTACH_LOOKS):
    """確認の画面で止まった起動の印（provision.BLOCKED_START の JSON）のペインに、シェルが前に戻るのを待って attach を打つ
    （打つのは launch ノード。D4）。打てなければ訳。"""
    try:
        mark = json.loads(blocked)
        pane, command = mark["pane"], mark.get("command")
    except (ValueError, TypeError, KeyError) as e:
        return f"確認で止まった起動の印を読めない（{e}）"
    try:
        # 印のペインがほかの場所に使い直されていたら打たない（印は確認に答えずに置かれた間だけ残る。残っている間に、ペインが
        # 別の作業場に移っていることがある）
        info = next((p for p in h.panes() if p.get("pane_id") == pane), None)
        top = gitx.toplevel(cwd) or cwd
        if not info or not info.get("cwd") or not filex.inside(info["cwd"], top):
            return f"ペイン {pane} がこの作業場に無いので attach を打たなかった（窓で {chat.attach_command(command, job)} を打つ）"
        if launch.run_when_shell(pane, chat.attach_command(command, job), h, pause, looks):
            return None
    except h.Error as e:
        return f"ペイン {pane} に attach を打てなかった（{e}）"
    return f"ペイン {pane} の前にシェルが戻らないので attach を打たなかった（窓で {chat.attach_command(command, job)} を打つ）"


def take_seat(payload, cwd, attrs, env=os.environ, listed=None, h=term, pause=None):
    """新しく起動した裏の会話（SessionStart の source が startup で、CLAUDE_JOB_DIR の在る会話）が、部署の会話の席を取る。
    返すのは (今の属性, 2 本目の会話なら席に座る会話の 1 件、ほかは None, 注記の並び)。
    - 確認の画面で止まった起動の印（provision.BLOCKED_START）が在り、属性の会話が動いていなければ、この会話を部署の会話として属性に書き、
      印を消し、印のペインに attach を打つ（確認に答えた後に始まった会話を、誰も属性に書かず窓にもつながなかった）。
    - 属性の会話が別に動いていれば、この会話は同じ作業場の 2 本目。属性は書き換えず、座る会話を返す（呼ぶ側が役の本文の代わりに
      引く文を足し、発言を止める）。2 本目は、ペインへの貼り付けで起動のコマンドがもう一度打たれて起きた（2026-12-06、my_notes の
      タスク 265241。窓口の作業場の会話 b1504c13 の 10 秒後に cd5e5154 が同じ作業場で始まった）。
    取り合いは作業場の git の場所のロック（provision.START_LOCK）の中で属性を読み直して決める（先に書いた会話が席を取る。
    https://en.wikipedia.org/wiki/Compare-and-swap と同じ形）。窓口の席・部署でない場所・裏でない会話には何もしない。"""
    sid, job = payload.get("session_id"), chat.job_of(env)
    if payload.get("source") != "startup" or not (sid and job and attrs.get("role")):
        return attrs, None, []
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if not here or not common or provision.desk_seat(here, common, attrs):
        return attrs, None, []
    if not attrs.get(provision.BLOCKED_START) and not (attrs.get("session") and attrs["session"] != sid and attrs.get("job") != job):
        return attrs, None, []   # ふつうの起動（--task がこの後に会話の id を書く）か、属性の会話そのもの
    notes = []
    with filex.lock(os.path.join(here, provision.START_LOCK)):
        attrs = gitx.worktree_attrs(cwd)   # 同じ時に始まった会話が先に書いたかを、ロックの中で読み直す
        held = _held_alive(attrs, env, listed) if attrs.get("session") and attrs["session"] != sid else None
        if held and held.get("id") != job:
            return attrs, held, notes
        blocked = attrs.get(provision.BLOCKED_START)
        if not blocked:
            return attrs, None, notes
        provision.mark(cwd, gitx.root_of(common), {"session": sid, "job": job, provision.BLOCKED_START: None}, gitx)
        attrs = gitx.worktree_attrs(cwd)
    why = _attach_later(blocked, job, cwd, h, pause)
    notes.append(f"確認の画面で止まっていた起動の後に始まったこの会話を、部署の会話として属性に書いた（会話 {job}）"
                 + (f"。{why}" if why else "。窓に attach を打った"))
    return attrs, None, notes


# terms: english-begin
STANDDOWN_TEXT = ("This conversation is a second background conversation in a department workspace that already has a live one "
                  "(the department conversation is job {held}). It most likely started from a launch command pasted into the window. "
                  "Do not work in this workspace and do not run any works-dispatch command. End the turn now. "
                  "The machine blocks every prompt to this conversation; remove it with `{remove}`.")
STANDDOWN_AGAIN = ("This conversation was stopped as a second background conversation in a department workspace. "
                   "Do not work here and do not run any works-dispatch command. End the turn now.")
# terms: english-end
STANDDOWN_REASON = ("works-dispatch: この会話は、部署の会話（{held}）が動いている作業場で始まった 2 本目の裏の会話なので、発言を止めた。"
                    "要らないので `{remove}` で消す（部署の会話は `{attach}` で窓に開く）")


def _accounts(attrs, env):
    """dispatch の設定のアカウントの並び。読めなければ空（会話の始まりを止めない）。"""
    try:
        return config.load(attrs.get("config"), env, missing_ok=True).accounts
    except Exception:   # noqa: BLE001（設定が読めなくても会話の始まりを止めない）
        return ()


def standdown_words(held, job, attrs, env):
    """2 本目の会話に出す (会話に足す英語の文, 持ち主に見せる止めの訳)。消すコマンドはこの会話のアカウント（CLAUDE_CONFIG_DIR）の物、
    開くコマンドは部署の会話のアカウント（company.account）の物。"""
    accounts_ = _accounts(attrs, env)
    mine = chat.config_folder(None, env)
    own = next((x.command for x in accounts_ if chat.config_folder(x.config_dir, {}) == mine), None)
    theirs = next((x.command for x in accounts_ if x.name == attrs.get("account")), None)
    remove = f"{own or chat.COMMAND} rm {job}"
    shown = held.get("id") or attrs.get("job") or held.get("sessionId")
    return (STANDDOWN_TEXT.format(held=shown, remove=remove),
            STANDDOWN_REASON.format(held=shown, remove=remove, attach=chat.attach_command(theirs, shown)))


def seated(payload, cwd, attrs, running=None, same=None):
    """この会話に、その場所の役の本文を足してよいか。部署の worktree なら足す。窓口の席（本社〔代表の clone〕か、本社の属性が写って
    残った作業場。provision.desk_seat）では、窓口の席に座る会話だけ:
    属性の会話（company.session）か、--desk を打った会話と同じ処理（company.pid。/clear の後）か、窓口の会話が動いていない
    ときに窓口の名前（company.name か前の名前）を付けて起動した会話（claude --name）。代表の clone で起きた試しや裏の 1 回きりの処理
    （claude -p。名前が無い）と、窓口が動いている間に起きたほかの会話には足さない（それらが窓口として振る舞い、--desk で席を
    取った。53d5d1・6be241）。"""
    if not provision.desk_seat(gitx.git_dir(cwd), gitx.common_dir(cwd), attrs):
        return True
    running = running or chat_proc.running
    same = same or (lambda attrs: chat_proc.in_process(attrs.get("pid")))
    sid = payload.get("session_id")
    if sid and sid == attrs.get("session") or same(attrs):
        return True
    if running(attrs.get("pid")):
        return False
    title = payload.get("session_title")
    return bool(title) and title in [attrs.get("name"), *gitx.former_names(attrs)]


def _shape_at(cwd, attrs, env):
    """(会社のルート, 会社の情報, 会社の形)。git でなければ None。"""
    common = gitx.common_dir(cwd)
    if not common:
        return None
    root = gitx.root_of(common)
    info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), env)), gitx)
    return root, info, roleload.load(info["path"], info["text"])


def launch_key(cwd, attrs, env=os.environ):
    """その場所の部署を今起動するなら属性 company.launched に書く字（rolelaunch.launch_key）。会社の形を読めない・役が無いときは None
    （読めないのを「model・effort を外した」と取り違えて起動し直さない）。"""
    got = attrs.get("role") and _shape_at(cwd, attrs, env)
    if not got:
        return None
    _, info, shape = got
    the_role = shape["roles"].get(role.current(shape, attrs["role"]))
    if the_role is None or shape["problems"] or info.get("problems"):
        return None
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if here and common and os.path.realpath(here) == os.path.realpath(common):
        return rolelaunch.launch_key(the_role)   # 窓口は部署でないので受け持ちを引かない（--move の _move_desk が起動する値と揃える）
    # 部署だけの値（立てるときの --model・--effort。属性 company.model・company.effort）も入れる（会社の形の値へ戻して起動し直さない）
    return rolelaunch.launch_key(the_role, role.duty_of(info.get("skills", []), attrs.get("name")), rolelaunch.own_of(attrs))


def keepalive_of(cwd, attrs, env=os.environ, read=chat.CACHE_READ_RATE):
    """その場所の部署か窓口の keepalive（rolelaunch.keepalive_for の {every, text, ttl, limit}）。送らない・会社の形を読めない・属性に役が無いときは
    None。寿命の値が読めずに送らないときは、その訳を注記に出す。read は会話のモデルのキャッシュの読みの倍率。窓口も読む（タスクは
    受けないが、出したタスクの返事を待つ間に送る。wake_warm.warm_for）。窓口は部署でないので受け持ちを引かず、役の値だけで決める
    （--move・--desk が窓口を起動する設定〔rolelaunch.write_desk_settings〕と寿命を揃える。launch_key と同じ）。"""
    found = _role_duty(cwd, attrs, env)
    if not found:
        return None
    notes = []
    conf = rolelaunch.keepalive_for(*found, notes, read, env)
    for n in notes:
        filex.warn(f"注記: {n}")
    return conf


def _role_duty(cwd, attrs, env):
    """その場所の (役, 受け持ち)。属性に役が無い（部署でも窓口でもない）・git でないときは None。会社の形に無い役（会社の形の無い
    リポジトリの既定の役「作業」など）は役を None にする（rent-or-buy は鍵を書かなくても全部の部署で効くので、役の項目が無くても既定で
    効かせる）。ただし会社の形を読めず（problems）役も引けないときは、rent_or_buy = false を書いたかを確かめられないので None。窓口は
    部署でないので受け持ちを None にする。"""
    got = attrs.get("role") and _shape_at(cwd, attrs, env)
    if not got:
        return None
    _, info, shape = got
    the_role = shape["roles"].get(role.current(shape, attrs["role"]))
    if the_role is None and (shape["problems"] or info.get("problems")):
        return None
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    desk = here and common and os.path.realpath(here) == os.path.realpath(common)
    return the_role, None if desk else role.duty_of(info.get("skills", []), attrs.get("name"))


def cache_ttl_of(cwd, attrs, env=os.environ):
    """その場所の会話のプロンプトキャッシュの寿命の秒（rolelaunch.cache_ttl。会社の形の役と受け持ちの promptCacheTtl と会話の環境変数から読む）。
    役が無ければ環境変数だけで決める。決められなければ None。rent-or-buy を切った場所でも読む（wake_compact.compact_turn）。"""
    found = _role_duty(cwd, attrs, env)
    return (rolelaunch.cache_ttl_for(*found, env) if found else rolelaunch.cache_ttl(None, env))[0]


def auto_compact_of(cwd, attrs, env=os.environ):
    """その場所の会話の、Claude Code の自動の compact の線（rolelaunch.auto_compact。会社の形の役と受け持ちの autoCompactPercent・
    autoCompactWindow と会話の環境変数から読む）。(トークン, None) か、決められなければ (None, 訳)。役が無ければ環境変数だけで決める。"""
    found = _role_duty(cwd, attrs, env)
    return rolelaunch.auto_compact_for(*found, env) if found else rolelaunch.auto_compact(None, env)


def rename_role(cwd, attrs, env=os.environ):
    """属性 company.role が役の前の名前（former_names）なら、今の名前に書き直す。書いたら今の名前、書かなければ None。"""
    if not attrs.get("role"):
        return None
    got = _shape_at(cwd, attrs, env)
    now = got and role.current(got[2], attrs["role"])
    if not now or now == attrs["role"]:
        return None
    provision.mark(cwd, got[0], {"role": now}, gitx)
    return now


def text_for(cwd, env=os.environ, attrs=None):
    """その場所で足す文。部署でなければ None。"""
    attrs = gitx.worktree_attrs(cwd) if attrs is None else attrs
    if not attrs.get("role"):
        return None
    got = _shape_at(cwd, attrs, env)
    if not got:
        return None
    root, info, shape = got
    name = role.current(shape, attrs["role"])
    company = info.get("name") or os.path.basename(os.path.normpath(root))
    duty = next((x for x in info.get("skills", []) if attrs.get("name") and x.get("name") == attrs["name"]), None) \
        or role.asked_of(info.get("skills", []), attrs.get("name"))   # タスクごとの部署（per-ask）は受け持ちの名前で始まる
    head_office = gitx.is_main_worktree(cwd) is True
    text = role.context(name, shape["roles"].get(name), company, duty, head_office, attrs.get("lifecycle"), shape["shared"])
    if attrs.get("name"):
        text += commands_text(attrs["name"], attrs.get("lifecycle") != gitx.PERSISTENT, desk=head_office)
    text += "\n\n" + OTHER_REPO.format(run=RUN)   # 名前の無い部署・窓口にも足す
    problems = info.get("problems", []) + shape["problems"]
    if problems:
        text += f"\n（会社の形を読めない所がある: {problems[0]}）"
    return text + parked_text(attrs)


def commands_text(dept, ephemeral, desk=False):
    """部署の会話に足す、よく打つコマンドの全文。部署の会話はこれらを打つたびにスキルの別ファイル（deliver.md・land.md・clean.md）を
    読んでいた（2026-10-22〜29 の会話の記録で、スキルとして読んだ別ファイルの字数の 7 割がこの 3 本。タスク af40f6）ので、字を渡して読まずに済ませる。
    本社の窓口（desk）には、結果報告・main に入れる・終わりの印を足さず、頼む・足す・知らせるだけを足す。足す・知らせるは、ほかの会話の
    herdr のペインに直に打つ（pane send-text・pane run）代わりの口（2026-10-23〜29 に guided-resolver の窓口が、PR の会話へのタスク・
    再開の合図・返しを 52 回直に打っていた。タスク番号 23101c）。"""
    talk = [f"- 頼む: {RUN} --ask <宛先> --text <タスク>（長いタスクは --text の代わりに --brief <ファイル>）",
            f"- 頼んだ後の変更・足し・中止: {RUN} --note <タスク番号> --text <足し>",
            f"- 返事の要らない知らせ（一言・再開の合図・PR の会話への連絡）: {RUN} --say <部署の名前かブランチか #PR の番号> --text <知らせ>"
            f"（ほかの会話の {term.NAME} のペインに直に打たない。--say も窓には打たず、ログから待ち受けが裏で渡す。/model・/exit など / で始まる字は送らず、"
            "会社の形と --move・--retire で替える）"]
    if desk:
        lines = talk
    else:
        lines = [f"- 結果報告: {RUN} --deliver <要約のファイル>（結果報告したタスクの続きを返し直すときは --again を足す）",
                 f"- main に入れる: {RUN} --land {shlex.quote(dept)}（Bash の run_in_background で打ち、終わりの知らせで結果を見る。自動の権限の判定〔auto mode〕に止められたら打ち直さず、結果報告で窓口に知らせる）",
                 *talk]
        if ephemeral:
            lines.append(f"- 終わりの印（結果報告して main に入れ終えたら）: {RUN} --done")
    return ("\n\nworks-dispatch のコマンド（この字のまま打つ。打つ前にスキル /works-dispatch:dispatch や別ファイルを読まない。"
            "断られたら出力の訳どおりに直して打ち直し、それで直せないときと、ほかのコマンドを打つときだけスキルを読む）:\n" + "\n".join(lines))


# 保留にしたタスクの行の頭（役の本文の控え〔_digest〕は、ここから後ろを見ない）
PARKED_HEAD = "\n\nこの部署が回答待ちのまま保留にしたタスク（今のタスクとは別。ログでは回答待ちのまま閉じていない）:\n"


def parked_text(attrs):
    """保留にしたタスク（--wait --park）が在れば、会話の始まりに足す行。/clear の後の会話も、回答待ちのタスクと返し方を知る。"""
    parked = deliver.parked_of(attrs)
    if not parked:
        return ""
    lines = [f"- タスク番号 {p['id']}（依頼元 {p.get('boss') or '-'}。{p.get('why') or '-'}）" for p in parked]
    return (PARKED_HEAD + "\n".join(lines)
            + f"\n答えが出たら、要約を書いて {RUN} --deliver <要約のファイル> --for <タスク番号> でその依頼元へ返す"
            + "（本文は依頼元の受信箱の <タスク番号>-ask.md）")


# 上限を超えた文の頭に足す 1 行（会話には頭の chat.CONTEXT_PREVIEW 字しか入らないので、ここで置き場のファイルを読ませる）
OVER_HEAD = ("（works-dispatch: この文は {chars:,} 字で、フックの上限 {limit:,} 字を超えたので、会話には頭の {preview:,} 字しか入っていない。"
             "続きの手順が落ちているので、下に示された置き場のファイルを Read で全部読んでから進める）")


def note_size(text, cwd, attrs):
    """部署か窓口に足す役の文 text の字数を受信箱に控える（health.note_size。上限を超えていれば書き、収まれば消す）。書けなくても止めない。
    役の文を作り直したとき（SessionStart と、changed が今の文を足すとき）に呼ぶ。"""
    try:
        here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
        if here and common:
            health.note_size(deliver.inbox_of(common), here, attrs.get("name") or attrs.get("role"), len(text))
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 役の本文の字数を控えられなかった（{e}）", file=sys.stderr)


def fit(text):
    """additionalContext に出す文 text が上限を超えていれば、頭に OVER_HEAD を足した文。収まっていればそのまま。"""
    if len(text) <= chat.CONTEXT_LIMIT:
        return text
    return OVER_HEAD.format(chars=len(text), limit=chat.CONTEXT_LIMIT, preview=chat.CONTEXT_PREVIEW) + "\n" + text


def hint_for(cwd, env=os.environ, attrs=None, title=None):
    """部署でない会話に足す頼み方の 1 行（HINT）。本社の、窓口の名前（company.name か前の名前）を付けて起動した窓口でない会話
    （title は claude --name の名前）には、窓口の席を取り直す 1 行（DESK_HINT）を足す。名前の無い試し（claude -p）やほかの会話には
    足さない（読んだ試しが --desk で席を取りうる。53d5d1・6be241）。会社の場所でなければ None。"""
    common = gitx.common_dir(cwd)
    if not common:
        return None
    attrs = gitx.worktree_attrs(cwd) if attrs is None else attrs
    root = gitx.root_of(common)
    info = tree.read_info(root, os.path.dirname(config.path_of(attrs.get("config"), env)), gitx)
    if not info.get("source"):
        return None
    text = HINT.format(company=tree.company_name(root, info), run=RUN, other=OTHER_REPO.format(run=RUN))
    here = gitx.git_dir(cwd)
    named = bool(title) and title in [attrs.get("name"), *gitx.former_names(attrs)]
    if attrs.get("role") and named and here and os.path.realpath(here) == os.path.realpath(common):   # 本社で、席は別の会話が持つ
        text += "\n" + DESK_HINT.format(name=attrs.get("name") or attrs["role"], session=attrs.get("session") or "-", run=RUN)
    return text


def seen_path(sid, env=os.environ):
    """この会話に前に足した文の控え（中身の digest）の置き場。"""
    folder = env.get("TMPDIR") or tempfile.gettempdir()
    return os.path.join(folder, f"works-dispatch-role-{''.join(c for c in sid if c.isalnum() or c == '-')}")


def _digest(text):
    # 保留のタスクの行（parked_text）は除く。保留はこの会話が --wait --park と --deliver --for で増やし減らすので、変わっても役の本文を
    # 足し直さない（足し直すと、替わっていない役の本文が CHANGED_HEAD の下にもう一度全部入る）
    return hashlib.sha256(text.split(PARKED_HEAD, 1)[0].encode("utf-8")).hexdigest()


def remember(sid, text, env=os.environ):
    """この会話に足した文の控えを書く。書けなくても会話は止めない。"""
    if not sid:
        return
    try:
        with open(seen_path(sid, env), "w", encoding="utf-8") as f:
            f.write(_digest(text))
    except OSError:
        pass


# ターンの途中で足す文の頭（会話の始まりに足した文を、今の物で読み替えさせる）
CHANGED_HEAD = "会社の形が替わったので、この会話の役を今の物に読み替える（前に足された役の本文より、こちらが先）:"


def changed(payload, env=os.environ, attrs=None):
    """この会話に前に足した文と、その場所の役に今足す文が違えば、足す字（CHANGED_HEAD と今の文）。同じか役の無い場所なら None。"""
    sid, cwd = payload.get("session_id"), payload.get("cwd") or os.getcwd()
    if not sid:
        return None
    attrs = gitx.worktree_attrs(cwd) if attrs is None else attrs
    if not attrs.get("role") or attrs.get("session") and attrs["session"] != sid:
        return None   # 部署でない場所か、場所の属性の会話でない会話（本社の持ち主のほかの会話など）
    text = text_for(cwd, env, attrs)
    if not text:
        return None
    try:
        with open(seen_path(sid, env), encoding="utf-8") as f:
            if f.read().strip() == _digest(text):
                return None
    except OSError:
        pass
    remember(sid, text, env)
    note_size(text, cwd, attrs)   # 待ち受けが再開させる字（wake_hook）に足す道でも、控えを今の文にそろえる
    return f"{CHANGED_HEAD}\n{text}"


def late_hint(payload, cwd, attrs, env=os.environ, seated_=None):
    """この会話にまだ何も足していない（控えが無い）、役の本文を受けない会話で、場所が会社なら HINT。足したら控えを書く。
    会社になる前から動いている会話に、会社になった後のターンで届ける。"""
    sid = payload.get("session_id")
    if not sid or os.path.exists(seen_path(sid, env)):
        return None
    if attrs.get("role") and (seated_ or seated)(payload, cwd, attrs):
        return None   # 部署か窓口の会話（役の本文は changed が足す）
    text = hint_for(cwd, env, attrs, payload.get("session_title"))
    if text:
        remember(sid, text, env)
    return text


def _under(place, top):
    """結果報告の行の from.place（打った会話の cwd。worktree の下の場所のこともある）が、worktree のルート top の中か。"""
    if not place or not top:
        return False
    place = os.path.normpath(place)
    return place == top or place.startswith(top.rstrip(os.sep) + os.sep)


def owner_open(payload, cwd, attrs, git=None):
    """部署の会話で、この作業場から出した結果報告の、持ち主が担当者の未解決の質問のうちまだ閉じていない物があれば、それを並べて、
    持ち主の発言が答えていたら --settle で閉じよと書く字（OPEN_NOTE）。無い・部署の会話でない・まだ結果報告していないなら None。
    持ち主が部署の会話で直に答えても、閉じる印（settled の行）を誰も書かず、ダッシュボードで回答待ちのまま残った（タスク ff033d）。"""
    sid = payload.get("session_id")
    if not sid or not attrs.get("role") or not attrs.get("delivered") or attrs.get("session") and attrs["session"] != sid:
        return None   # 部署でない場所・場所の属性の会話でない会話・まだ結果報告していない部署（ログを読まずに抜ける）
    git = git or gitx
    common, top = git.common_dir(cwd), git.toplevel(cwd)
    if not common or not top:
        return None
    import board, todo   # noqa: E401（ここでだけ使う。ログを読まない会話の起動を重くしない）
    from taskcore import goal as G, ledger
    _, rows = todo.inboxes_from([deliver.inbox_of(common)], git.common_dir)   # --settle と同じたどり方（ここに出す番号を --settle が引ける）
    mine = {r["id"] for r in rows if r.get("kind") == "deliver" and r.get("id") and isinstance(r.get("from"), dict)
            and _under(r["from"].get("place"), top)}
    if not mine:
        return None
    items = []
    for q in board.questions(rows, ledger.build(rows), read=lambda _: None):
        m = next((m for m in q["members"] if m["deliver"] in mine), None) if not q["settled"] else None
        if m:   # 写しで束ねた問いは 1 件に数える（--settle はどの番号でも束の全部を閉じる）
            items.append((G.stamp(q.get("since")), f"{m['deliver']}#{m['n']}", m["file"], m["n"]))
    if not items:
        return None
    items.sort(key=lambda x: x[0], reverse=True)   # 新しい問いから（持ち主がこの会話で答えるのは、多くは直前の結果報告の問い）
    lines = []
    for _, key, path, n in items[:OPEN_MAX]:
        text = board._read(path)
        got = board.owner_questions_of(text) if text is not None else None
        said = got[n - 1][1] if got and 0 < n <= len(got) and got[n - 1][1] else "?"
        lines.append(f"- `{key}`: {said[:OPEN_CHARS]}" + ("…" if len(said) > OPEN_CHARS else ""))
    if len(items) > OPEN_MAX:
        lines.append(OPEN_MORE.format(n=len(items) - OPEN_MAX))
    return OPEN_NOTE.format(run=RUN, items="\n".join(lines))


def _payload(stdin):
    try:
        payload = json.loads(stdin.read() or "{}") or {}
    except ValueError:
        payload = {}
    return payload if isinstance(payload, dict) else {}


def stand_down(held, attrs, env):
    """2 本目の会話の始まり: 役の本文の代わりに引く文を足し、裏の会話の置き場に印（STANDDOWN）を書く（以後の発言は prompt が止める）。"""
    job = chat.job_of(env)
    text, reason = standdown_words(held, job, attrs, env)
    try:
        with open(os.path.join(env[chat.JOB_ENV], STANDDOWN), "w", encoding="utf-8") as f:
            f.write(reason)
    except OSError as e:
        print(f"works-dispatch: 2 本目の会話の印を書けなかった（{e}）。発言は止まらない", file=sys.stderr)
    print(reason, file=sys.stderr)
    print(chat.added_context(chat.START, text))
    return 0


def stood_down(env):
    """この会話が 2 本目の会話の印（STANDDOWN）を持てば、止めの訳。無ければ None。"""
    folder = env.get(chat.JOB_ENV)
    if not folder:
        return None
    try:
        with open(os.path.join(folder, STANDDOWN), encoding="utf-8") as f:
            return f.read().strip() or "works-dispatch: 同じ作業場の 2 本目の会話なので、発言を止めた"
    except OSError:
        return None


def prompt(stdin=sys.stdin, env=os.environ):
    """UserPromptSubmit（--prompt）。2 本目の会話（stood_down）なら発言を止める。ほかは、役の文が替わっていれば、今の文を足す。"""
    payload = _payload(stdin)
    reason = stood_down(env)
    if reason:
        # 発言を止める答え（https://code.claude.com/docs/en/hooks の UserPromptSubmit の decision: "block"。発言は会話に入らない）
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    attrs = gitx.worktree_attrs(cwd)
    try:
        if rename_role(cwd, attrs, env):
            attrs = gitx.worktree_attrs(cwd)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 役の名前を書き直せなかった（{e}）", file=sys.stderr)
    text = changed(payload, env, attrs) or late_hint(payload, cwd, attrs, env)
    try:
        asked = owner_open(payload, cwd, attrs)
    except Exception as e:   # noqa: BLE001（ログが読めない・形が違っても、持ち主の発言を止めない）
        print(f"works-dispatch: 開いた持ち主の問いを読めなかった（{type(e).__name__}: {e}）", file=sys.stderr)
        asked = None
    text = fit("\n\n".join(x for x in (text, asked) if x))   # 上限を超えたら、開いた問いも置き場のファイルの側に入るので、頭で読めと言う
    if text:
        print(chat.added_context(chat.PROMPT, text))
    return 0


def _take_seat_safely(payload, cwd, attrs, env):
    """席の取り合い（take_seat）を、書けなくても会話を止めずに回す。返しは (属性, 先に居る会話, 足す訳の行)。"""
    held, seat_notes = None, []
    try:
        attrs, held, seat_notes = take_seat(payload, cwd, attrs, env)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 確認で止まった起動の後に始まった会話を、部署の会話として書けなかった（{e}）", file=sys.stderr)
    return attrs, held, seat_notes


def _rewrite_attrs(payload, cwd, attrs, env):
    """会話の id と役の名前を書き直す。返しは (属性, 書いた物の 2 項 [会話の id, 役の名前])。"""
    wrote = [None, None]
    try:
        wrote = [refresh_session(payload, cwd, attrs), rename_role(cwd, attrs, env)]
        if any(wrote):
            attrs = gitx.worktree_attrs(cwd)
    except (gitx.GitError, OSError) as e:
        print(f"works-dispatch: 部署の会話の id か役の名前を書き直せなかった（{e}）", file=sys.stderr)
    return attrs, wrote


def _put_env_files(attrs, env):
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


def _base_text(payload, cwd, env, attrs):
    """足す本文を作り、控える。返しは (本文, 部署の会話か)。"""
    dept = bool(attrs.get("role")) and seated(payload, cwd, attrs)
    text = text_for(cwd, env, attrs) if dept else hint_for(cwd, env, attrs, payload.get("session_title"))
    if text:
        # 控えるのは引き継ぎの一行を付ける前の本文（次の発言の changed は text_for と比べるので、一行込みで控えると「会社の形が
        # 替わった」と役の本文を足し直す）
        remember(payload.get("session_id"), text, env)
        if dept:
            note_size(text, cwd, attrs)
    return text, dept


def _append_notes(text, cwd, attrs, flags):
    """本文の後ろに、席の引き継ぎ・TMPDIR・席の訳の行を足す。flags は (部署の会話か, 会話の id を書いたか, TMPDIR の置き場, 席の訳の行)。"""
    dept, wrote_session, tmp, seat_notes = flags
    if text and wrote_session and gitx.is_main_worktree(cwd) is True:
        # 本社の窓口の会話が /clear などで会話の id を替えた: 席はこのフックが引き継いだと会話に知らせる（窓口が空にした後に毎回
        # --desk --dry-run を打って確かめなくてよい。c52730 の 6）
        text += (f"\n（窓口 {attrs.get('name') or '-'} の席はこの会話に引き継いだ: 属性の会話の id（company.session）をこの会話の id に"
                 "書き直した。--desk を打ち直さなくてよい）")
    if text and dept and tmp:
        text += "\n\n" + TMPDIR_NOTE.format(where=tmp)
    if text and seat_notes:
        text += "\n\n" + "\n".join(seat_notes)
    return text


def main(stdin=sys.stdin, env=os.environ):
    payload = _payload(stdin)
    if chat.in_subagent(payload):
        return 0   # サブエージェントの compact の SessionStart。役の本文は本体の会話の物で、サブエージェントに部署を名乗らせない
    if stood_down(env):
        # 2 本目と見て止めた会話の /clear・compact・resume: 属性の会話の id を書き直さず（部署の会話の席を奪わない）、役の本文も足さない
        print(chat.added_context(chat.START, STANDDOWN_AGAIN))
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    attrs, held, seat_notes = _take_seat_safely(payload, cwd, gitx.worktree_attrs(cwd), env)
    if held:
        return stand_down(held, attrs, env)
    attrs, wrote = _rewrite_attrs(payload, cwd, attrs, env)
    tmp = _put_env_files(attrs, env)
    text, dept = _base_text(payload, cwd, env, attrs)
    text = _append_notes(text, cwd, attrs, (dept, wrote[0], tmp, seat_notes))
    if text and dept:
        text = fit(text)
    if text:
        print(chat.added_context(chat.START, text))
    return 0


if __name__ == "__main__":
    sys.exit(prompt() if sys.argv[1:2] == ["--prompt"] else main())
