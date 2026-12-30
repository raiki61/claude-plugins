"""待ち受け（wake_hook.py）が、dispatch.py のコマンドを会話から切り離して走らせる回: 畳む（--retire。retire_later）・回答待ちの輪を
ほどく（--take。untie）・起動し直す（--move --if-changed。restart_first）。出力は受信箱の下の置き場（RETIRES・TAKES・MOVES）に残す。

wake_hook.py から分けた（タスク 4f1797。分けた形は docs/internals.md の「待ち受けのモジュール」）。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import subprocess
import sys
import time
import typing

import installed
import config
import deptattrs
import gitx
import placeattrs
import roleload
import wakemark
import wakenames
from nodes import deliver, provision, role, tree, wake

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from waketypes import Ending, Restart, Spawn, WakeEdge, WakePlan


RETIRES = "retires"   # 受信箱の下の、--retire を走らせた出力の置き場
MOVES = "moves"   # 受信箱の下の、--move を走らせた出力の置き場（limit_hook.py と同じ）


@dataclasses.dataclass(frozen=True)
class Spawner:
    """コマンドを会話から切り離して走らせる口: 処理を起動する spawn・出力のファイルの名前に付ける時刻 now・detached の殻で走らせるか detach
    （None なら、POSIX で本物の Popen のとき）。"""

    spawn: Spawn = subprocess.Popen
    now: Callable[[], float] = time.time
    detach: bool | None = None

    def run_logged(self, argv: Sequence[str], folder: str, label: str, cwd: str) -> tuple[str, Ending]:
        """argv を会話から切り離して走らせ、出力を folder/<label の英数字>-<秒>.log に残す（殻で走らせるなら、終わりの値を .done に書く）。
        (出力のファイル, 終わりを見る口〔殻なら _DoneFile、そうでなければ spawn の返り値〕)。走らせられなければ OSError。"""
        out = os.path.join(folder, f"{''.join(c for c in label if c.isalnum())}-{int(self.now())}.log")
        detach = os.name != "nt" and self.spawn is subprocess.Popen if self.detach is None else self.detach
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if detach:
            done = out[:-len(".log")] + ".done"
            self.spawn(wake.detached(argv, out, done), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, start_new_session=True).wait()
            return out, _DoneFile(done)
        with open(out, "w", encoding="utf-8") as f:
            return out, self.spawn(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)


def retire_later(got: WakePlan, attrs: deptattrs.Attrs, spawner: Spawner = Spawner()) -> bool:
    """終わりと印した畳む部署（--done）の印を外し、dispatch.py --retire <会社/部署> を会話から切り離して裏で走らせる（spawner）。走らせたら True。
    走らせられなければ、残った訳を属性に書いて False（印は外したまま。打ち直しはしない）。detached の殻で走らせたときは、
    終わりの値を .done に書く（0 でなければ --tree と --todo が出す。health.py）。"""
    name = attrs.name
    assert name is not None   # 名前の無い場所には待ち受けを張らない（wake_hook.plan）
    argv = ([sys.executable, "-u", installed.DISPATCH_PY, "--retire", f"{got['company']}/{name}"]
            + (["--config", attrs.config] if attrs.config else []))
    provision.mark(got["cwd"], got["root"], {wakenames.FINISHED: None}, gitx)
    try:
        spawner.run_logged(argv, os.path.join(got["inbox"], RETIRES), name, got["root"])
    except OSError as e:
        provision.mark(got["cwd"], got["root"], {wakenames.RETIRE_KEPT: f"--retire を走らせられなかった（{e}）"}, gitx)
        return False
    return True


TAKES = "takes"   # 受信箱の下の、輪をほどく --take を走らせた出力の置き場
KNOT: typing.Final = "knot"     # ログの種類: 回答待ちの輪を見つけ、輪のタスクを --take で回した（chain に輪の部署の名前、edges に輪のタスク）


class UntieError(Exception):
    """untie が回す先（会社と既定の役）を決められない。訳は待ち受けがログに残す（loose）。"""


def untie(got: WakePlan, edges: Sequence[WakeEdge], spawner: Spawner = Spawner(), env: Mapping[str, str] = os.environ) -> tuple[str, Ending] | None:
    """回答待ちの輪（knot の返り）をほどく: 先頭のタスクを、積まれた部署の会社に、積まれた部署の受け持ちの名前を付けた作業の部署を
    立てて、dispatch.py --take <タスク番号> --ask <会社>/<既定の役> --task <受け持ち>：<タスク番号の末尾> --branch work/ask-<タスク番号の末尾> で回す
    （ブランチ名は、在るブランチとぶつかれば gitx.ask_branch の次の候補）
    （段取りが手で打っていた物。タスク番号と依頼元はそのまま）。会社と既定の役は、積まれた部署の会社の会社の形から読み、--take は
    その会社の代表の clone で打つ（回すタスクの本文の写しをその会社の受信箱に置く）。会話から切り離して走らせ、終わりを待たない
    （--take は herdr を読んで部署を立てる。取り合いは --take が順番待ちのファイルを消す所で 1 つに決まる）。出力は輪を見つけた部署の
    受信箱の takes/ に残し、ログに kind knot の行を足す。走らせたら (回したタスク番号, 終わりを見る口〔poll で終わりの値。まだなら None〕)、
    走らせられなければ None。
    会社の形を読めない・既定の役が会社の形に無いときは、回さずに UntieError を投げる。"""
    ask_id, _, owner, where = edges[0]
    attrs = placeattrs.read(got["cwd"])
    common = gitx.common_dir(where)
    root = gitx.root_of(common) if common else got["root"]
    try:
        info = tree.read_info(root, config.folder_of(attrs.config, env), gitx)
        if info.get("problems"):
            raise ValueError("; ".join(info["problems"]))
        company = tree.company_name(root, info)
        crew, why = role.default(roleload.load(info["path"], info["text"]), role.DEFAULT)
    except Exception as e:
        # 前は場所の名前の会社と既定の役（作業）に倒して回し、役の名前を英語で書いた会社では役の無い部署を立てえた
        raise UntieError(f"{root} の会社の形を読めない（{type(e).__name__}: {e}）") from e
    if why:
        raise UntieError(why)
    chain = [edges[0][1]] + [e[2] for e in edges]
    note = (f"（待ち受けが回したタスク: 部署どうしが互いに出したタスクの返事を待ち、順番待ちが渡らない輪になっていた（{' → '.join(chain)}。"
            f"矢印は、左の部署が出したタスクが右の部署の順番待ちに積まれたまま）。止まらないよう、このタスクを {owner} の順番待ちから"
            f"取り出し、タスク番号と依頼元はそのままに{crew}の部署で受ける。受け持ちは {owner}。）")
    tail = ask_id[-6:]
    # ブランチ名はタスクの部署の既定と同じ選び方（在るブランチとぶつかれば次の候補。my_notes のタスク e77306）
    argv = ([sys.executable, "-u", installed.DISPATCH_PY, "--take", ask_id, "--ask", f"{company}/{crew}", "--task", f"{owner}：{tail}",
             "--branch", gitx.ask_branch(tail, gitx.branch_names(root)), "--text", note] + (["--config", attrs.config] if attrs.config else []))
    try:   # 会話の処理が止まっても --take を止めない（restart_first と同じ殻）
        out, waiter = spawner.run_logged(argv, os.path.join(got["inbox"], TAKES), ask_id, root)
    except OSError:
        return None
    deliver.log(got["inbox"], {"id": ask_id, "kind": KNOT, "at": spawner.now(), "place": got["cwd"], "session": got["session"],
                               "chain": chain, "edges": [e[0] for e in edges], "out": out,
                               "detail": f"回答待ちの輪（{' → '.join(chain)}）をほどくため、タスク番号 {ask_id} を {owner} の順番待ちから"
                                         f"{company} の{crew}の部署へ回す"})
    return ask_id, waiter


def restart_first(got: WakePlan, key: str, light: bool = True, spawner: Spawner = Spawner(), clock: wake.Clock = wake.Clock()) -> bool:
    """dispatch.py --move <会社/部署> --if-changed を会話から切り離して走らせ、終わるまで待つ。--move がこの会話を止めて起動し直したら
    True（新しい会話の待ち受けがタスクを渡す）。止めずに終わったら（起動し直さない・起動できない）、印を外して今の値を
    company.restart-kept に残し、False（この会話にタスクを渡す。前の model・effort のまま受ける）。--move が今は起動し直さない
    （wakenames.NOT_NOW。ターンの途中・打ちかけの字）で終わったときは今の値を残さない（次の区切りでまた試す）。待つ間も印の更新の時刻を進め、
    会話の処理が替わったら（止められた。clock の親の処理で見る）True。人が打って待ち受けが替わっても、--move が終わるまで残り、止めずに終わったなら
    company.restarting を外してから True（この待ち受けは終わる。外す者が居ないと、この会話は二度と起動し直されない）。detached の殻で走らせた（spawner）ときは、
    殻の書く終わりの値のファイルで終わりを見る（--move は前の会話を止めても走り続け、起動し直すか、起動できなければ訳をログに書く）。
    light が偽（区切りでなく文脈も長い、ターンの終わりの移す段）なら --mid-task を付ける。"""
    attrs = placeattrs.read(got["cwd"])
    name = attrs.name
    assert name is not None   # 名前の無い場所には待ち受けを張らない（wake_hook.plan）
    argv = ([sys.executable, "-u", installed.DISPATCH_PY, "--move", f"{got['company']}/{name}", "--if-changed"]
            + ([] if light else ["--mid-task"])   # 移す費用の安い時でなければ、--if-changed は使用率の目安の腕で移さない（wake_move.light）
            + (["--config", attrs.config] if attrs.config else []))   # -u: 途中で止まっても、そこまでの出力を残す
    provision.mark(got["cwd"], got["root"], {wakenames.RESTARTING: got["session"]}, gitx)
    token = (wakemark.read_mark(got["inbox"], got["place"]) or {}).get("token")
    try:
        _, proc = spawner.run_logged(argv, os.path.join(got["inbox"], MOVES), name, got["cwd"])
    except OSError:
        proc = None
    replaced = False
    while proc is not None and proc.poll() is None:
        if clock.parent() != got["owner"]:
            return True
        replaced = replaced or (wakemark.read_mark(got["inbox"], got["place"]) or {}).get("token") != token
        if not replaced:
            wakemark.touch_mark(got["inbox"], got["place"])
        clock.pause(wake.POLL)
    mark = placeattrs.read(got["cwd"]).restarting
    if not mark or mark != got["session"]:
        return True   # --move が前の会話を止めた（別の会話の id なら、起動し直した会話の回の印なので触らない）
    # 今は起動し直さない（ターンの途中・打ちかけの字）で終わったなら、今の値を残さない（次の区切りで試し直す）
    later = proc is not None and proc.poll() == wakenames.NOT_NOW
    provision.mark(got["cwd"], got["root"], {wakenames.RESTARTING: None, **({} if later else {wakenames.RESTART_KEPT: key})}, gitx)
    return replaced


@dataclasses.dataclass(frozen=True)
class Runs:
    """ターンの終わりの確かめの段が、dispatch.py を走らせる口。spawn は --retire を起動する口（retire_later に渡す）、restart は起動し直す口
    （restart_first）、unknot は回答待ちの輪をほどく口（untie。(席, 輪のタスクの並び) を受ける）。"""

    spawn: Spawn = subprocess.Popen
    restart: Restart = restart_first
    unknot: Callable[[WakePlan, Sequence[WakeEdge]], tuple[str, Ending] | None] = untie


class _DoneFile:
    """切り離して走らせたコマンドの終わりを、殻が書く終わりの値のファイルで見る（Popen の poll と同じ形。数でない値は 1）。"""

    def __init__(self, path: str) -> None:
        self.path = path

    def poll(self) -> int | None:
        try:
            text = pathlib.Path(self.path).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not text:
            return None   # 殻が書いている途中
        return int(text) if text.isdigit() else 1
