"""herdr に開いている会社と部署を読み、頼んだ場所の名前を引く部品。--ask・--deliver の流れ（orders.py）と、組み直し（reorg.py）・
引き継ぎ（handover.py）など入口の層のほかの流れが共に読む。

orders.py から下ろした（orders.py と reorg.py が互いを import する循環を解くため。タスク 431aaa）。
"""

import os
import pathlib
import shlex
import sys

import config
from nodes import provision, tree
from ports import chat, term


def load_accounts(config_path, notes):
    """dispatch の設定を読む。(設定か None, アカウントの並び, 設定のパス)。読めなければ既定のアカウント 1 つとして見て、設定のファイルが
    在れば読めない訳を notes に足す（survey と shapes.survey_companies の読み方）。"""
    path = config.path_of(config_path, os.environ)
    try:
        cfg = config.load(config_path, os.environ, missing_ok=True)
    except config.ConfigError as e:
        if os.path.exists(path):
            notes.append(f"dispatch の設定を読めないので、既定のアカウント 1 つとして見る（{e}）")
        return None, (config.Account("default", chat.COMMAND),), path
    return cfg, cfg.accounts, path


def survey(config_path, ports):
    """herdr に開いている会社と部署を読む（shapes.survey_companies と同じ読み方）。(設定か None, アカウントの並び, 会話の一覧, ペイン,
    会社の並び, 設定の置き場, 注記)。herdr を読めなければ term.Error。"""
    notes = []
    cfg, accounts_, path = load_accounts(config_path, notes)
    sessions_ = {}
    for acc in accounts_:
        try:
            sessions_[acc.name] = ports.list_sessions(acc.config_dir, include_done=True)
        except chat.Error as e:
            notes.append(f"アカウント {acc.name} の会話の一覧を読めないので、そのアカウントの会話を見ない（{e}）")
            continue
        odd = chat.unknown_values(sessions_[acc.name])
        if odd:
            notes.append(f"アカウント {acc.name} の会話の一覧（{chat.LIST_COMMAND}）に、読み方を知らない値がある: "
                         f"{', '.join(f'{k} が {n} 件' for k, n in sorted(odd.items()))}（claudex.py の KNOWN_STATUS・KNOWN_STATE と読む所を見直す）")
    panes = ports.term.panes()
    roots = tree.roots(ports.term.workspaces(), panes, ports.common_of,
                       list(dict.fromkeys(s["cwd"] for items in sessions_.values() for s in items if s.get("cwd"))))
    settings = os.path.dirname(path)
    companies = companies_of(roots, panes, sessions_, settings, ports, notes)
    return cfg, accounts_, sessions_, panes, companies, settings, notes


def companies_of(roots, panes, sessions_, settings, ports, notes):
    """会社のルートの並び（tree.roots）から、会社ごとの部署を組み立てる（tree.build）。worktree を並べられない会社は部署を空にし、
    訳を notes に足す（survey と shapes.survey_companies が同じ読み方をする）。"""
    places_of = {}
    for root in roots:
        try:
            places_of[root] = ports.term.worktrees(root)
        except term.Error as e:
            places_of[root] = []
            notes.append(f"{root}: worktree を並べられない（{e}）")
    return tree.build(roots, places_of, panes, ports.attrs, lambda root: tree.read_info(root, settings, ports.git), sessions_)


FALLEN = tree.FALLEN   # 会話の一覧の状態のうち、会話が落ちている物


def place_name(here, sid, ports):
    """頼んだ場所の名前（属性 company.name）か None。窓口と部署の待ち受けはこの名前で宛先を受ける（wake_hook.plan）ので、依頼元の
    名前に会話の一覧の名前より先に使う（一覧の名前は替わりうる。段取りが会話の名前 my-notes-d7 で依頼し、結果報告が待ち受けに届かず
    窓に打ち込まれた。my_notes のタスク 20261017-032608-18b5f5）。本社（代表の clone）は持ち主のほかの会話も居るので、--desk が書いた
    会話（company.session）か、その会話の処理（company.pid）の中から頼んだときだけ。窓口が /clear で会話を空にすると会話の id が
    替わり、待ち受けが company.session を書き直すまでの間は id が合わない（その間のタスクが会話の一覧の名前 my-notes-d7 で依頼元を
    書き、結果報告が窓に直に打ち込まれ続けた。my_notes のタスク 20261017-054115-5bc0b0）ので、処理でも見る（wake_hook.plan と同じ見分け方）。"""
    attrs = ports.attrs(here)
    if not attrs.get("role") or not attrs.get("name"):
        return None
    place, common = ports.git.git_dir(here), ports.git.common_dir(here)
    desk = provision.desk_seat(place, common, attrs)
    return attrs["name"] if not desk or (sid and attrs.get("session") == sid) or ports.same_process(attrs.get("pid")) else None


def talk_id(dept, env=None, sessions=None, short=False):
    """部署の会話の id を決める唯一の決まり。(id か None, 部署の属性へ書き戻せる物の dict)。見る順は決まっていて、渡された材料だけを見る:
    1. 属性の会話の id（company.session）。書き戻す物は無い。
    2. env（打った会話の環境変数）が有り、打った会話の裏の処理の短い id（chat.job_of）が属性の短い id（company.job）と同じなら、打った
       会話の id（chat.session_of）。書き戻す物は {"session": id}。ほかの会話が部署の場所で打った id は使わない（部署の会話を見失う）。
    3. short が真なら、属性の短い id（company.job）。書き戻す物は無い。
    4. sessions（会話の一覧。アカウントの名 → 並び）が有れば、部署の場所の裏の会話（place_talk）。書き戻す物は会話の id・短い id・
       アカウント。
    どれでも決まらなければ (None, {})。書き戻すかは呼ぶ側が決める。ファイルも外のコマンドも読まない。"""
    attrs = dept["attrs"]
    if attrs.get("session"):
        return attrs["session"], {}
    if env is not None and attrs.get("job") and chat.job_of(env) == attrs["job"]:
        own = chat.session_of(env)
        if own:
            return own, {"session": own}
    if short and attrs.get("job"):
        return attrs["job"], {}
    found = place_talk(dept, sessions) if sessions is not None else None
    if found:
        account, entry = found
        return entry["sessionId"], {"session": entry["sessionId"], "job": chat.attach_id(entry), "account": account}
    return None, {}


def place_talk(dept, sessions_):
    """会話の一覧（アカウントの名 → 並び。終わった物も含む）のうち、作業フォルダが部署の場所の裏の会話の (アカウントの名, 1 件)。
    属性にアカウントが残っていれば、そのアカウントの一覧だけを見る。動いている（作業中か回答待ち）物を先に、次に名前が部署の名前の
    物を先に、その中で起きた時刻の新しい物。本社（窓口）は選ばない（代表の clone には持ち主のほかの会話も居る）。無ければ None。"""
    if dept.get("head_office"):
        return None
    here = os.path.realpath(dept["path"])
    mine = dept["attrs"].get("account")
    hits = [(name, x) for name, items in (sessions_ or {}).items() if not mine or name == mine for x in items
            if x.get("kind") == "background" and x.get("sessionId") and x.get("cwd") and os.path.realpath(x["cwd"]) == here]
    live = [h for h in hits if h[1].get("state") in ("working", "blocked")]
    named = [h for h in (live or hits) if h[1].get("name") == dept["attrs"].get("name")]
    return max(named or live or hits, key=lambda h: h[1].get("startedAt") or 0, default=None)


DISPATCH_PY = str(pathlib.Path(__file__).resolve().parent / "dispatch.py")


# 部署に「この字で返せ」と渡す dispatch.py の起動コマンド。今動いている Python で、パスは / 区切りで引用符を付ける
# （Windows の Claude Code の Bash のツールは Git Bash で、\ と空白のパスがそのままでは崩れ、python3 が無いこともある）
RUN = " ".join(shlex.quote(pathlib.Path(x).as_posix()) for x in (sys.executable, DISPATCH_PY))
