"""一覧の回（引数なしの dispatch と --due）で、終わった部署を畳む。受け持つのは、人に聞かずに畳んでよい時の決まり:
- 作業の部署（fold_departments・fold_company）: 結果報告して main に入ったのに、終わりの印（--done）が無い。
- PR の部署（fold_pr_departments）: PR が閉じた・マージされた。
どちらも、手を出さない訳（catchup_busy.py）が無いときだけ、--retire と同じ手で畳む。catchup_depts.py と catchup_tidy.py から分けた（タスク 2a3479）。
"""

from __future__ import annotations

import contextlib
import io
import os
import typing

from kit.outcome import Refused
import catchup_busy
import catchup_depts
import config
import deliver_target
import deptattrs
import ghx
import gitx
import leftovers
import retire
import rounds
import says
import shapes
from nodes import clean, deliver, tree
from ports import chat, chat_talk, term

if typing.TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from porttypes import Place, Session
    from rounds import Round
    from wiring import Ports


def _quiet(run: Callable[..., int], *args: object) -> tuple[int, str]:
    """出力を画面に出さずに run(*args) を呼ぶ。(終了の値, 出力の最後の行)。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = run(*args)
    lines = [x for x in buf.getvalue().splitlines() if x.strip()]
    return rc, (lines[-1] if lines else "出力なし")


def _retire(rnd: Round, name: str) -> tuple[int, str]:
    """部署 name（「会社/名前」でもよい）を --retire と同じ手で、出力を画面に出さずに畳む。(終了の値, 出力の最後の行)。"""
    return _quiet(retire.retire, rnd.typed(retire=name).a, rnd.ports, rnd.repo.source)


def _held(ports: Ports, p: Place, attrs: deptattrs.Attrs, listed: Iterable[Session]) -> str | None:
    """部署の場所 p を畳まない訳（ローカルの作業・入力中・ほかの会話。無ければ偽）。attrs はその場所の属性、listed は開いている会話の並び。
    成果は main か、マージ済みの PR のマージ先に入っている。マージの後に head のブランチが消えた PR の commit をローカルの作業と数えない（landed）。"""
    mine = catchup_depts.sessions_at(listed, p["path"])
    other = catchup_depts.not_own([s.get("sessionId") for s in mine], attrs)
    return (catchup_busy.busy(ports, p["path"], mine, landed=lambda: True) or catchup_busy.typing(ports, p.get("workspace"))
            or (f"同じ場所に部署の会話のほかの会話（{', '.join(other)}）が開いている" if other else None))


def fold_departments(rnd: Round, places: Sequence[Place], names: Mapping[str, str]) -> list[str]:
    """結果報告し終えてブランチが main に入ったのに、終わりの印（--done）の無い畳む部署（leftovers.leftover が finish）を片付ける（一覧の回だけ）。
    PR で入れる会社では、部署は結果報告して PR のマージを待ちながらターンを終えるので、持ち主がマージしても部署にターンが来ず、--done を
    打つきっかけが無い（2026-11-01 に example-app で残った。持ち主の決め: タスク番号 0d6927）。会話を再開させると、手が空いて時間が経った会話は
    キャッシュが切れていて文脈を全部読み直すので、機械で決められる部署は会話を再開させずに畳む:
    - 会話が手すきか止まっていて、--done の断る条件（leftovers.leftover と catchup_busy.busy: 結果報告していないタスク・回答待ち・順番待ち・
      未コミットの変更・ローカルにしか無い commit か stash・main に入っていない）に当たらず、窓の入力フィールドが見えて打ちかけの字が無く、
      同じ場所にほかの会話が無く、最初の結果報告より後に人がその会話へ文を打っていない（leftovers.talked_since。--done の印が人の文で外れるのと同じ守り）なら、
      --retire と同じ手で畳む。
    - 結果報告の後に人が打った・会話の記録で見分けられないときだけ、--say と同じ道で短い合図（leftovers.fold_line）を 1 本送り、印を打つかは
      部署が決める。同じタスクには 2 度送らない（属性 company.fold-told）。
    --retire の手が断った部署は、同じタスクでは試し直さない（属性 company.fold-tried）。leftover が finish でない部署は何も出さない。
    返すのは報告の行。"""
    places = [p for p in places if p.get("path")]
    if not places:
        return []
    try:
        listed = rnd.talks()
    except chat.Error as e:
        return [f"main に入った部署を畳むのを飛ばした（開いている会話を読めない: {e}）"]
    out = []
    for p in sorted(places, key=lambda p: p["path"]):
        name = names.get(p.get("branch") or "", p["path"])
        try:
            line = _fold_one(rnd, p, name, listed)
        except (OSError, gitx.GitError, ghx.GhError, chat.Error, term.Error, deliver_target.DeliverError) as e:
            # 1 つの部署で読めない・書けない物が在っても、一覧の回のほかの報告と、ほかの部署の片付けは止めない
            line = f"部署「{name}」: 畳むかを決める途中で止めた。触っていない所は残した（{e}）"
        if line:
            out.append(line)
    return out


def fold_company(a: argparse.Namespace, ports: Ports, root: str) -> list[str]:
    """--due の回の、会社（代表の clone root）の部署の片付け（fold_departments。一覧の回と同じ決まり）。報告の行。引数なしの dispatch は
    人が打つときにしか走らないので、終わりの印を打てずに止まった部署（2026-11-28 に my_notes の部署がディスクの満杯で --done に失敗した）を、
    タスクと結果報告のたびに裏で走る --due でも拾う。"""
    cfg = config.load(a.config, os.environ, missing_ok=True)
    repo = shapes._department_repo(cfg, root, ports, root)
    rnd, found = rounds.Round(a, cfg, repo, ports), ports.places(repo)
    depts = {branch: name for x, name in catchup_depts.department_worktrees(found, ports, repo.source) if (branch := x.get("branch"))}
    return fold_departments(rnd, [p for p in found if p.get("branch") in depts], depts)


def _fold_one(rnd: Round, p: Place, name: str, listed: Iterable[Session]) -> str | None:
    """fold_departments の部署 1 つ分。報告の 1 行（触らない部署は None）。"""
    path, ports = p["path"], rnd.ports
    try:
        attrs = ports.attrs(path)
        got = leftovers.leftover(path, attrs, ports.git, ports.gh)
    except (gitx.GitError, ghx.GhError, OSError) as e:
        return f"部署「{name}」: 終わりの印が要るかを読めないので触らない（{e}）"
    if got is None or got[0] not in ("finish", "unlanded"):
        return None
    into = None
    if got[0] == "unlanded":
        merged = _merged_into(path, attrs, ports)
        if merged is None:
            return None
        if isinstance(merged, Refused):
            return f"部署「{name}」: {merged.why}"
        into = merged
    fold = _Fold(rnd, p, attrs, into)
    why = _held(ports, p, attrs, listed)
    if why:
        return f"{fold.where}: 結果報告済みで {fold.landed_at}が、{why}ので今回は畳まない"
    talked = fold.talked()
    return fold.retire() if talked is False else fold.signal(talked)


def _merged_into(path: str, attrs: deptattrs.Attrs, ports: Ports) -> tuple[int, str] | Refused | None:
    """メインブランチに入っていない部署の成果が、マージ済みの PR のマージ先に残っているか。(PR の番号, マージ先)。残っていなければ None、
    確かめられなければ触らない訳。
    ほかの部署のブランチへ積み重ねた PR が squash で入った部署は、先頭がどのブランチの祖先にもならず、メインブランチにも入らない
    （2026-11-01、example-app の #2280。タスク番号 bc8c0b）。PR のマージ先が origin に在れば成果はそこに残るので、main に入った
    部署と同じに扱う。マージ済みの PR の無い部署は、PR のレビューか --land を待つので何も出さない。"""
    merged = leftovers.merged_into(path, attrs, ports.git, ports.gh)
    if not merged:
        return None
    try:
        heads = ports.git.remote_heads(path)
    except gitx.GitError as e:
        return Refused(f"origin のブランチを読めないので触らない（{e}）")
    return next(((n, b) for n, b in merged if b in heads), None)


class _Fold:
    """畳む部署 1 つ分の値（作業場・属性・main に入った訳）と、畳む手の段。into は、main でなくほかのブランチに入った PR の (番号, マージ先)。
    main に入った部署は None。"""

    def __init__(self, rnd: Round, p: Place, attrs: deptattrs.Attrs, into: tuple[int, str] | None) -> None:
        self.rnd, self.attrs, self.into = rnd, attrs, into
        self.landed_at = f"PR #{into[0]} が {into[1]} にマージされた" if into else "main に入った"
        self.landed_and = f"PR #{into[0]} が {into[1]} にマージされ" if into else "main に入り"
        self.path = p["path"]
        name, ask = attrs.name or p["branch"], attrs.ask
        assert name is not None and ask is not None   # ブランチを開いていて、受けたタスクを結果報告し終えた部署だけを渡す（leftovers.leftover）
        self.name, self.ask = name, ask
        self.where = f"部署「{self.name}」（タスク番号 {self.ask}）"

    def talked(self) -> bool | None:
        """結果報告の後に人が会話に打ったか（None は見分けられない）。"""
        attrs, ports, path = self.attrs, self.rnd.ports, self.path
        dirs = {acc.name: acc.config_dir for acc in self.rnd.cfg.accounts}
        talked = None
        config_dir = dirs.get(attrs.account or "")
        if attrs.session and config_dir:
            since = leftovers.delivered_at(deliver.place_inboxes(ports.git.common_dir(path), attrs), self.ask, path)
            if since is not None:
                talked = leftovers.talked_since(os.path.join(chat_talk.talk_dir(config_dir, path, ports.account_env),
                                                          f"{attrs.session}.jsonl"), since)
        return talked

    def retire(self) -> str:
        """人が打っていない部署を、会話を再開させずに畳む（--retire と同じ手）。報告の 1 行。"""
        rnd, path, where, name, ask = self.rnd, self.path, self.where, self.name, self.ask
        if self.attrs.fold_tried == ask:
            # 前の回に --retire の手が断った（訳は --clean の一覧とログの retired の行）。回ごとにログへ同じ行を足さない
            return f"{where}: 結果報告済みで {self.landed_at}が、前の回に畳もうとして残した（訳は --clean の一覧）。畳むなら --retire '{name}'"
        if rnd.a.dry_run:
            return f"{where}: 結果報告済みで {self.landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳む（--retire と同じ手）"
        rc, said = _retire(rnd, name)
        if rc == 0:
            return f"{where}: 結果報告済みで {self.landed_and}、結果報告の後に人の文が無いので、会話を再開させずに畳んだ"
        try:
            if os.path.isdir(path):
                rnd.mark(path, {leftovers.FOLD_TRIED: ask})
        except (gitx.GitError, OSError) as e:
            said += f"。試した印を書けなかったので、次の回にまた試す（{e}）"
        return f"{where}: 会話を再開させずに畳もうとしたが残した（{said}）"

    def signal(self, talked: bool | None) -> str:
        """人が打った・見分けられない部署へ、畳んでよいかの合図を送る。報告の 1 行。"""
        rnd, path, where, name, ask = self.rnd, self.path, self.where, self.name, self.ask
        landed_at = self.landed_at
        reason = "結果報告の後に人がこの会話に打った" if talked else "結果報告の後に人が打ったかを会話の記録から見分けられない"
        if self.into:
            # 部署の --done はメインブランチに入っていないブランチを断るので、合図を送っても部署は印を打てない
            return f"{where}: 結果報告済みで {landed_at}が、{reason}ので畳まない（畳むなら --retire '{name}'）"
        if self.attrs.fold_told == ask:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図は送り済みで、部署の --done を待つ（畳むなら --retire '{name}'）"
        if rnd.a.dry_run:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}ので、畳んでよいかの合図を 1 行送る（印を打つかは部署が決める）"
        rc, said = _quiet(says.say, rnd.typed(say=name, text=leftovers.fold_line(ask), brief=None, from_name="dispatch").a, rnd.ports,
                          rnd.repo.source)
        if rc != 0:
            return f"{where}: 結果報告済みで {landed_at}が、{reason}。畳んでよいかの合図を送れなかった（{said}）"
        try:
            rnd.mark(path, {leftovers.FOLD_TOLD: ask})
        except (gitx.GitError, OSError) as e:
            said += f"。送った印を書けなかったので、次の回にまた送る（{e}）"
        return f"{where}: 結果報告済みで {landed_at}が、{reason}ので、畳んでよいかの合図を送った（{said}）"


def fold_pr_departments(rnd: Round, places: Iterable[Place], names: Mapping[str, str], listed: Iterable[Session]) -> list[str]:
    """PR が閉じた・マージされた PR の部署（places。PR の部署の場所のうちブランチを開いている物、names は {ブランチ: 部署の名前}）を、
    --retire と同じ手（retire.retire）で畳む。会話が作業中か回答待ち・順番待ち・未コミットの変更・ローカルにしか無い commit
    （catchup_busy.busy）・窓の入力フィールドの打ちかけの字・同じ場所の部署のほかの会話の在る部署は残して名指す。
    PR の無いブランチ（PR を出す前の issue の部署）と開いている PR の部署は触らない。返すのは報告の行。"""
    out, repo, ports = [], rnd.repo, rnd.ports
    # 宛先の会社は --ask と待ち受けと同じ名前（会社の形の name、無ければフォルダの名前。tree.company_name）
    company = tree.company_name(repo.source, tree.read_info(repo.source, config.folder_of(rnd.a.config, os.environ), ports.git))
    for p in sorted(places, key=lambda p: p["path"]):
        branch = p["branch"]
        assert branch is not None   # ブランチを開いている場所だけを渡す
        line = _fold_pr_one(rnd, p, branch, names[branch], company, listed)
        if line:
            out.append(line)
    return out


def _fold_pr_one(rnd: Round, p: Place, branch: str, name: str, company: str, listed: Iterable[Session]) -> str | None:
    """fold_pr_departments の部署 1 つ分（branch は場所のブランチ）。報告の 1 行（PR の無いブランチと開いている PR の部署は None）。"""
    ports = rnd.ports
    try:
        got = ports.pr_for_branch(rnd.repo, branch)
    except clean.Unknown as e:
        return f"部署「{name}」: ブランチの PR を読めないので畳まない（{e}）"
    if not got or got.get("state") not in clean.FINISHED:
        return None
    where = f"#{got['number']} 部署「{name}」"
    try:
        why = _held(ports, p, ports.attrs(p["path"]), listed)
    except (OSError, term.Error) as e:
        why = f"畳んでよいかを読めない（{e}）"
    if why:
        return f"{where}: 閉じた PR だが、{why}ので畳まない（畳むなら --retire '{company}/{name}'）"
    if rnd.a.dry_run:
        return f"{where}: 閉じた PR なので、部署を畳む（--retire と同じ手）"
    rc, said = _retire(rnd, f"{company}/{name}")
    return f"{where}: " + ("閉じた PR なので、部署を畳んだ" if rc == 0 else f"閉じた PR だが、部署を畳めなかった（{said}）")
