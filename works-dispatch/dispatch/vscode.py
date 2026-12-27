"""VS Code への口。dispatch が送り終えた PR の /catchup のページを、attention の拡張に頼んで、フォーカスを取らずに VS Code の窓に開く。

dispatch は会話を何件も一度に起動するので、起動した会話には /catchup のページを開かせない（launch の
ATTENTION_CATCHUP_OPEN=0）。その代わり、全件を送り終えた後にここで 1 回だけ、送った件のページを開く。
旗は attention の /catchup と同じ意味で読む: ATTENTION_CATCHUP_OPEN=0 なら開かず、未設定とほかの値なら開く。

開くのは attention の拡張（フォーカスを取らずに開く拡張。attention の /catchup setup が入れる）
で、code の CLI は使わない。CLI にはフォーカスを取らずに開く選択肢が無く、開くと持ち主が打っていた端末から入力が奪われる
（持ち主 2026-12-01「vscodeのフォーカス取らないようにできますか」、2026-12-08「フォーカスが持っていかれないようにだけしてほしい」。
タスク 10caa7・e126e7・5e5a1f）。拡張とは ~/.cache/attention/opener/ の下のファイルで話す。受け渡しの形は attention の文書
（attention/docs/catchup-spec.md の 5.10）から引き、attention の中は読まない（vendor の決まり。プラグインは 1 つずつ配られる）:
- alive/<pid>.json: 拡張の窓ごとの動いている印。拡張が 10 秒ごとに書き直すので、BEAT_STALE_SEC より古い印は死んだ窓。
  中の proto は拡張が受けられる頼みの版（無ければ 1）
- requests/<id>.json: 開いてほしいページ（{id, path, view_type, at} と、版 2 の任意の項目 preview・line）。拡張は 0.5 秒ごとに
  見て、10 秒より古い頼みは開かない
- acks/<id>.<pid>.json: 窓ごとの返事（{ok, error, window}）
attention の描く側は 1 回に 1 件を頼むが、ここは全件の頼みを先に書いてから返事をまとめて待つ（件数ぶん待ちを重ねない）。
頼みには "preview": false を書く。拡張は新しいタブを、ふつうはプレビュー（次に開く物に置き換わるタブ）で開くので、何件も続けて
開くと最後の 1 件しか残らない。preview を読むのは版 2 の拡張だけなので、印の proto が PROTO 以上の窓にだけ頼み、その窓の返事
だけを待つ（版 1 の窓も同じ頼みを読んで開き返事を書くが、数えない。attention の request_open と同じ。タスク 27f20b）。

ページの置き場は attention の /catchup の決まり（~/.cache/attention/catchup/<owner>-<name>/<番号>.html）。書かれていない
ページは開かない。開けなくても dispatch は失敗にしない（path を添えた、人に見せる 1 行を返すだけ）。
"""

from __future__ import annotations

import os
import pathlib
import secrets
import time
import typing

from kit import filex

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from smalltypes import OpenerAck
    from _typeshed import StrPath
    Request = Callable[[list[str], StrPath | None], tuple[int, dict[str, list[OpenerAck]]] | None]

OPEN_ENV = "ATTENTION_CATCHUP_OPEN"  # 0 なら開かない。未設定とほかの値は開く（attention の /catchup と同じ旗・同じ意味）
VIEW_TYPE = "simpleHtmlViewer.preview"  # 拡張 Simple HTML Viewer の view type（attention の /catchup setup が紐付ける）
BEAT_STALE_SEC = 30  # 拡張は 10 秒ごとに印を書き直す。3 回ぶん書かれなければ死んだ窓
ACK_WAIT_SEC = 5  # 新しい返事が来なくなってから待つ秒。拡張は 0.5 秒ごとに頼みを見て、1 件ずつ開く
POLL_SEC = 0.1
PROTO = 2  # preview を読む拡張の頼みの版


def page_path(repo: str, number: int, home: StrPath | None = None) -> pathlib.Path:
    """/catchup が PR #number について書くページ。repo は OWNER/NAME。"""
    owner, name = repo.split("/", 1)
    return pathlib.Path(home or pathlib.Path.home()) / ".cache" / "attention" / "catchup" / f"{owner}-{name}" / f"{number}.html"


def opener_dir(home: StrPath | None = None) -> pathlib.Path:
    """attention の拡張と話す置き場。"""
    return pathlib.Path(home or pathlib.Path.home()) / ".cache" / "attention" / "opener"


def windows(base: pathlib.Path, now: float) -> list[str]:
    """動いている印の新しい窓（拡張のプロセス）のうち、版 PROTO の頼みを受けられる物の pid の並び。置き場が無ければ空。"""
    alive = []
    for beat in (base / "alive").glob("*.json"):
        try:
            fresh = now - os.path.getmtime(beat) <= BEAT_STALE_SEC
        except OSError:  # noqa: S112
            continue  # 拡張が閉じるときに消した
        if fresh and _proto(beat) >= PROTO:
            alive.append(beat.stem)
    return sorted(alive)


def _proto(beat: pathlib.Path) -> int:
    """印に書かれた頼みの版。版を書かない前の拡張と、書きかけ・消えかけで読めない印は 1。"""
    got = (filex.read_dict(beat) or {}).get("proto", 1)
    return got if isinstance(got, int) else 1


def _acks(base: pathlib.Path, rid: str, alive: Sequence[str]) -> list[pathlib.Path]:
    """頼み rid への、頼んだ窓（alive）の返事のファイルのうち在る物。"""
    return [a for a in (base / "acks" / f"{rid}.{pid}.json" for pid in alive) if a.exists()]


def _answers(base: pathlib.Path, rid: str, alive: Sequence[str]) -> list[OpenerAck]:
    """頼み rid への、頼んだ窓の返事の dict の並び。読めない返事は失敗の返事として数える。"""
    seen = (filex.read_dict(p) for p in _acks(base, rid, alive))
    failed: OpenerAck = {"ok": False, "error": "返事を読めない"}
    return [failed if got is None else typing.cast("OpenerAck", got) for got in seen]   # 拡張の返事。読む側は .get だけで読む


def _send_requests(base: pathlib.Path, paths: Sequence[str], clock: Callable[[], float]) -> dict[str, str]:
    """paths の 1 つずつに開く頼みを書き、{path: 頼みの id} を返す。"""
    rids = {}
    for i, p in enumerate(paths):
        rid = f"{int(clock() * 1000)}-{os.getpid()}-{i}-{secrets.token_hex(3)}"
        filex.write_json(base / "requests" / f"{rid}.json",
                         {"id": rid, "path": p, "view_type": VIEW_TYPE, "preview": False, "at": clock()})
        rids[p] = rid
    return rids


def _await_acks(base: pathlib.Path, rids: Mapping[str, str], alive: Sequence[str], clock: Callable[[], float], sleep: Callable[[float], object]) -> None:
    """全部の返事が揃うか、新しい返事が ACK_WAIT_SEC 来なくなるまで待つ。"""
    want, seen, last = len(alive) * len(rids), 0, clock()
    while True:
        got = sum(len(_acks(base, rid, alive)) for rid in rids.values())
        if got != seen:
            seen, last = got, clock()
        if got >= want or clock() - last >= ACK_WAIT_SEC:
            break
        sleep(POLL_SEC)


def _drop_requests(base: pathlib.Path, rids: Mapping[str, str]) -> None:
    """書いた頼みと返事のファイルを消す。"""
    for rid in rids.values():
        for f in [base / "requests" / f"{rid}.json", *(base / "acks").glob(f"{rid}.*.json")]:
            try:
                os.unlink(f)
            except OSError:  # noqa: S110
                pass  # 消せなくても開いたことは変わらない（attention の描く側が 5 分より古い物を消す）


def request_all(paths: Sequence[str], home: StrPath | None = None, clock: Callable[[], float] = time.time, sleep: Callable[[float], object] = time.sleep) -> tuple[int, dict[str, list[OpenerAck]]] | None:
    """版 PROTO の拡張が動いている窓のすべてに paths を開かせる。そういう窓が無ければ None（何も書かない）。
    戻り値は (窓の数, {path: 返事の dict の並び})。全部の返事が揃うか、新しい返事が ACK_WAIT_SEC 来なければ返す。
    書いた頼みと返事は返す前に消す（拡張はもう読んだか、もう開かない）。"""
    base = opener_dir(home)
    alive = windows(base, clock())
    if not alive:
        return None
    rids = _send_requests(base, paths, clock)
    _await_acks(base, rids, alive, clock, sleep)
    answers = {p: _answers(base, rid, alive) for p, rid in rids.items()}
    _drop_requests(base, rids)
    return len(alive), answers


def open_pages(paths: Iterable[object], env: Mapping[str, str] | None = None, home: StrPath | None = None, request: Request = request_all) -> str | None:
    """paths（書かれているページ）を、OPEN_ENV=0 でなければ、フォーカスを取らずに VS Code の窓に開かせる。戻り値は人に見せる 1 行。"""
    env = dict(os.environ if env is None else env)
    paths = [str(p) for p in paths]
    if not paths:
        return None
    where = "、".join(paths)
    if env.get(OPEN_ENV) == "0":
        return f"/catchup のページは開いていない（{OPEN_ENV}=0）: {where}"
    try:
        got = request(paths, home)
    except Exception as e:  # noqa: BLE001 — 開けないことで dispatch を落とさない
        return f"/catchup のページは開いていない（{type(e).__name__}: {e}。path をクリックして開く）: {where}"
    if got is None:
        return ("/catchup のページは開いていない（フォーカスを取らずに開く attention の拡張が、今の版で動いている VS Code の窓が無い。"
                f"拡張は /catchup setup で入れるか入れ直し、入れた後なら窓を読み直す。path をクリックして開く）: {where}")
    waited, answers = got
    opened = [p for p in paths if any(a.get("ok") for a in answers[p])]
    left = [p for p in paths if p not in opened]
    if not left:
        shown = max(sum(1 for a in answers[p] if a.get("ok")) for p in paths)  # 開けたと返した窓の数
        return f"/catchup のページ {len(paths)} 件を、VS Code の窓 {shown} 個でフォーカスを取らずに開いた"
    errors = [a.get("error") for p in left for a in answers[p] if a.get("error")]
    why = f"拡張の答え: {errors[0]}" if errors else f"拡張が {waited} 個の窓で動いているはずが、応えなかった"
    head = f"/catchup のページ {len(opened)} 件を開き、{len(left)} 件は" if opened else "/catchup のページは"
    return f"{head}開いていない（{why}。path をクリックして開く）: {'、'.join(left)}"
