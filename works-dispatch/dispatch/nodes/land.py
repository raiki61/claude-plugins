#!/usr/bin/env python3
"""land ノード: 部署の成果をメインブランチ（本社の主のブランチ。main など）に入れる決まりを読み、ゲートに出し、通ればメインブランチを fast-forward する。外に書く。

会社の形の設計の 8 章（検証をどこで回すかも会社の形に書く）と 4.10 の 1（部署の畳み方と成果の取り込み）に当たる。
入口の --land（landing.py）が、この順で呼ぶ。
1. 決まりを読む（read_rules）。会社の形のファイル（`.claude/company.toml`、無ければ設定の置き場の companies/）の [land] の表。
   無ければ取り込み方は none（何もしない。前の版と同じ動き）。役ごとに [land.roles.<役>] でフィールドを替えられる。知らない鍵と外した鍵
   （一覧は known_keys）は problems に書き、取り込みを止める（ゲートの鍵を書き間違えて、黙って緩いゲートで入れないため）。
2. メインブランチが部署のブランチの祖先でなければ（ほかの部署が先に入れた）、部署の場所で git でリベースする（landrebase.auto_rebase）。機械で解けないぶつかりが
   残れば、リベースを元に戻して、部署にリベースを頼む（landrebase.rebase_text。渡すのは入口）。
3. ゲートに出す。ゲートが CI のブランチの形（例 release/*。* に部署の名前）なら、そのブランチへ候補の commit を push し（publish）、その commit の
   run を待つ（wait_gate）。ゲートが check なら、入口がローカルの検証のコマンドを回す。
4. 赤なら、部署に失敗の要点を渡す（landcheck.red_text。エラーの行を先に、警告は数だけにする）。緑で、メインブランチがまだ候補の祖先なら、メインブランチを候補へ fast-forward して push する（advance）。
   その間にメインブランチが進んでいれば、2 と同じにリベースしてゲートから回し直す（リベースできなければ部署に頼む）。2 つの部署が同時に入れようとしても、メインブランチに入る順は
   fast-forward で 1 本ずつに決まる。
部署に頼む文（landrebase.rebase_text・landcheck.red_text・landcheck.taken_text）は兄弟のノードで作り、渡すのは入口（landplace.ask。--say と同じログの知らせで、窓には打たない）。
ここに在るのは、決まりを読む・ゲートに出す・PR を出す・メインブランチへ入れる手。リベースは landrebase.py、点検の文は landcheck.py。
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import typing
import re
import tomllib

import known_keys

if typing.TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from companytypes import AfterCall, LandField, LandMode, LandRules
    from gittypes import Git
    from landtypes import GateVerdict, OfferEnd
    from porttypes import Gh, Run

MODES: tuple[LandMode, ...] = ("ff-after-ci", "pr", "none")
GATE_CHECK = "check"   # ゲートを CI でなくローカルの検証にする印
FIELDS: tuple[LandField, ...] = ("mode", "gate", "check", "main", "pr_check", "verify")


@dataclasses.dataclass(frozen=True)
class Hub:
    """GitHub の 1 つのリポジトリに問う口。repo は OWNER/NAME、gh は gh を打つ口（ghx）、env はそのリポジトリを読むアカウントの鍵（要らなければ
    None）。gh のどの操作にも 3 つ揃えて渡す。"""

    repo: str
    gh: Gh
    env: Mapping[str, str] | None = None


def _queue(raw: object, path: str, problems: list[str]) -> str | None:
    """[land] の queue を読む。共通の .git の下に収まる相対のフォルダ（例 land-queue）だけを通し、ほかは problems に書く。"""
    if raw is None:
        return None
    parts = pathlib.PurePosixPath(raw.strip()).parts if isinstance(raw, str) and "\\" not in raw else ()
    if not isinstance(raw, str) or not parts or parts[0] == "/" or ".." in parts:
        problems.append(f"{path}: land.queue は共通の .git の下のフォルダの相対の名前（例 land-queue）")
        return None
    return raw.strip()


def _after(raw: object, path: str | None, problems: list[str]) -> list[AfterCall]:
    """[[land.after]]（メインブランチに入れた後に呼ぶツールの並び。タスク番号の設計 5.5）を読む。形の違う項目は problems に書いて外す。"""
    if not isinstance(raw, list):
        problems.append(f"{path}: land.after が表の並び（[[land.after]]）で無い")
        return []
    out: list[AfterCall] = []
    for i, x in enumerate(raw):
        if not (isinstance(x, dict) and all(isinstance(x.get(k), str) and x[k].strip() for k in ("role", "tool"))
                and isinstance(x.get("input", {}), dict)):
            problems.append(f"{path}: land.after[{i}] は role・tool（空でない文字列）と input（表。省けば空）で書く")
            continue
        out.append({"role": x["role"].strip(), "tool": x["tool"].strip(), "input": x.get("input") or {}})
    return out


def _batch(raw: object, path: str, problems: list[str]) -> int:
    """[land] の batch（1 回のゲートでまとめて入れるブランチの本数の上限。束の設計 4.4）を読む。省けば 1（束にしない）。
    1 以上の整数だけを通し、ほかは problems に書く。"""
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        problems.append(f"{path}: land.batch は 1 以上の整数（{raw!r} は読めない）")
        return 1
    return raw


def _baselines(raw: object, path: str, problems: list[str]) -> list[str]:
    """[land] の baselines（検査の基準のファイルの並び。リポジトリのルートからの相対）を読む。省けば空。空でない文字列の並びだけを通す。"""
    if raw is None:
        return []
    if not (isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw)):
        problems.append(f"{path}: land.baselines は、検査の基準のファイルのパス（リポジトリのルートからの相対）の並び")
        return []
    return [x.strip() for x in raw]


def read_rules(path: str | None, role: str | None = None, text: str | None = None) -> LandRules:
    """会社の形のファイルの [land] の表を読み、役 role の [land.roles.<役>] を上に重ねる。text を渡せば、それを中身として読む
    （tree.read_info が読んだ物。path は注記に出す場所の札）。{mode, gate, check, main, pr_check, problems}。ファイルが無い・表が
    無ければ mode は none。pr_check は PR を人に渡す前に走らせるコマンド（prcheck.py。書かなければ None で、何も求めない）。
    verify はメインブランチへ入れた後に回す検証のコマンド（landverify.py。書かなければ None で、入れて終わる）。
    queue（メインブランチへ入れる列の置き場。共通の .git の下のフォルダの名前。nodes/landqueue.py）は頂きの [land] にだけ書ける
    （列は clone ごとに 1 つなので、役で替えない）。batch（束の上限。_batch）と baselines（検査の基準のファイル。loosened）も同じく頂きの
    [land] にだけ書ける。"""
    out: LandRules = {"mode": "none", "gate": None, "check": None, "main": None, "pr_check": None, "verify": None, "queue": None, "batch": 1, "after": [],
           "baselines": [], "problems": []}
    raw = _land_table(path, text, out)
    if raw is None or not path:
        return out
    out["problems"] += known_keys.land(raw, path, role)
    out["after"] = _after(raw.get("after", []), path, out["problems"])
    out["queue"] = _queue(raw.get("queue"), path, out["problems"])
    out["batch"] = _batch(raw.get("batch"), path, out["problems"])
    out["baselines"] = _baselines(raw.get("baselines"), path, out["problems"])
    if out["batch"] > 1 and not out["queue"]:
        out["problems"].append(f"{path}: land.batch を 2 以上にするなら land.queue（列の置き場）が要る（束は列で待つ札から作る）")
    layers = [raw]
    roles = raw.get("roles", {})
    if role and isinstance(roles, dict) and isinstance(layer := roles.get(role), dict):
        layers.append(layer)
    words = _layer_fields(layers, path, out["problems"])
    out["gate"], out["check"], out["main"], out["pr_check"] = words.get("gate"), words.get("check"), words.get("main"), words.get("pr_check")
    out["verify"] = words.get("verify")
    _check_mode(path, out, words.get("mode", "none"))
    return out


def _land_table(path: str | None, text: str | None, out: LandRules) -> dict[str, object] | None:
    """会社の形のファイルの [land] の表。読まずに止める（ファイルが無い・表が無い・読めない・表で無い）ときは None で、読めない・表で無いは
    out の problems に書く。"""
    if not path or text is None and not os.path.isfile(path):
        return None
    try:
        if text is None:
            with open(path, "rb") as f:
                raw = tomllib.load(f).get("land")
        else:
            raw = tomllib.loads(text).get("land")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        out["problems"].append(f"{path}: TOML として読めない（{e}）")
        return None
    if raw is None:
        return None
    if not isinstance(raw, dict):
        out["problems"].append(f"{path}: land が表で無い")
        return None
    return raw


def _layer_fields(layers: Iterable[Mapping[str, object]], path: str, problems: list[str]) -> dict[LandField, str]:
    """頂きの [land]、続けて役の [land.roles.<役>] の順に、文字列の項目（FIELDS）を重ねた表。空・文字列でない値は problems に書いて外す。"""
    words: dict[LandField, str] = {}
    for layer in layers:
        for k in FIELDS:
            if k in layer:
                value = layer[k]
                if isinstance(value, str) and value.strip():
                    words[k] = value.strip()
                else:
                    problems.append(f"{path}: land の {k} が空でない文字列で無い")
    return words


def _check_mode(path: str, out: LandRules, mode: str) -> None:
    """重ねた land.mode の字 mode を out に入れ、知らない字と、ff-after-ci のときの land.gate・land.check の整合を確かめ、違えば out の problems に書く。"""
    known = next((m for m in MODES if m == mode), None)
    if known is None:
        out["problems"].append(f"{path}: land.mode は {'・'.join(MODES)} のどれか（{mode} は知らない）")
        return
    out["mode"] = known
    if known == "ff-after-ci":
        if not out["gate"]:
            out["problems"].append(f"{path}: land.mode が ff-after-ci なのに land.gate（CI のブランチの形か check）が無い")
        elif out["gate"] == GATE_CHECK and not out["check"]:
            out["problems"].append(f"{path}: land.gate が check なのに land.check（ローカルの検証のコマンド）が無い")
        elif out["gate"] != GATE_CHECK and not re.fullmatch(r"[^*]+/\*", out["gate"]):
            out["problems"].append(f"{path}: land.gate は check か、固定の頭の後ろに /* を付けたブランチの形（例 release/*）")


def gate_branch(gate: str, name: str | None, branch: str) -> str:
    """ゲートのブランチの名前。* に部署の名前を入れる。名前がブランチの名前に使えない字を含めば、部署のブランチの / を - にした物を入れる。"""
    part = name if name and re.fullmatch(r"[A-Za-z0-9._-]+", name) else branch.replace("/", "-")
    return gate.replace("*", part)


def publish(source: str, sha: str, ref: str, g: Git) -> None:
    """候補の commit を origin のゲートのブランチへ出す（前に出した物は上書きする。ゲートのブランチは取り込みのコマンドの持ち物）。"""
    g.push(source, sha, ref, force=True)


def ci_on(root: str, gate: str) -> bool:
    """ゲートのブランチの頭（release/* なら release/）を、root の GitHub Actions の設定（.github/workflows）のどれかが書いているか。
    書いていなければ、ゲートのブランチに push しても run が起きないので待たない（待つ回数に上限を置かないため、先に確かめる）。
    YAML を読まずに字の一致で見る。標準ライブラリに YAML を読む物が無く、どのワークフローが起きるかを答える GitHub の API も無い
    （on: の解釈は GitHub の側にしか無い）ため。外れ方は 2 つで、書いていないと読み違えれば止める側（--land が止まり訳を出す）、
    書いていると読み違えれば run を待ち続ける側（待つ間は「ゲートに出した」と出ている）。"""
    head = gate.split("*", 1)[0]
    flows = pathlib.Path(root, ".github", "workflows")
    files = sorted(flows.glob("*.yml")) + sorted(flows.glob("*.yaml")) if flows.is_dir() else []
    return any(head in f.read_text(encoding="utf-8", errors="replace") for f in files)


def wait_gate(hub: Hub, ref: str, sha: str, pause: Callable[[], object] = lambda: None) -> GateVerdict:
    """そのブランチのその commit の run が現れるまで見に行き（回数に上限を置かない。CI が起きる設定は ci_on で先に確かめる）、
    現れた run を全部（ゲートのブランチを書いたワークフローが複数在れば、1 つの push で run も複数起きる）終わりまで待つ。
    ワークフローごとの run は並びに載るのが数秒ずれることがあるので、待ち終えたら一息おいて並びを読み直し、新しい run が出ていればそれも待つ（その読み直しより遅れて出た run は見ない）。
    {result: green・red, run}。run は赤ければ最初の赤の run、緑なら一番新しい run。job が全部飛んだ run（skipped）と neutral は
    赤と数えない（GitHub は飛んだ job を成功と数える）が、success の run が 1 つも無ければ赤。"""
    done: dict[int, Run] = {}
    while True:
        got = hub.gh.runs_for(hub.repo, ref, sha, env=hub.env)
        new = [r for r in got if r.get("id") not in done]
        if not new and done:
            break
        for r in new:
            done[r.get("id")] = r if r.get("status") == "completed" else hub.gh.watch_run(hub.repo, r["id"], env=hub.env)
        pause()
    order = [r.get("id") for r in got]
    runs = [done[i] for i in order if i in done] + [r for i, r in done.items() if i not in order]
    red = [r for r in runs if r.get("conclusion") not in ("success", "skipped", "neutral")]
    green = [r for r in runs if r.get("conclusion") == "success"]
    if not red and not green:
        red = runs
    return {"result": "red" if red else "green", "run": (red or green)[0]}


def advance(source: str, main: str, sha: str, g: Git) -> None:
    """origin のメインブランチを sha へ fast-forward して push する（origin が先に進んでいれば git が断る。GitError）。"""
    g.push(source, sha, main)


def advance_local(source: str, main: str, sha: str, g: Git) -> str:
    """ローカルのメインブランチを sha へ fast-forward だけする（取り直さない）。gitx.advance_branch の値を返す。"""
    return g.advance_branch(source, main, sha)


def drop_gate(source: str, ref: str, g: Git) -> str:
    """入れた後のゲートのブランチを origin から消す。"""
    return g.drop_remote(source, ref)


def _drop_one(source: str, b: str, landed: str, g: Git, open_pr: Callable[[str], str | None]) -> str | None:
    """入れたブランチ b を origin から消し、出す行を返す。origin に無ければ None。"""
    try:
        tip = g.remote_rev(source, b)
    except g.GitError as e:
        return f"注記: origin の {b} を読めないので消さない（{e}）"
    if tip is None:
        return None
    if not (g.rev(source, tip) and g.is_ancestor(source, tip, landed)):
        return f"origin の {b} は、先頭 {tip[:9]} がメインブランチに入っていないので残した"
    try:
        why = open_pr(b)
    except LookupError as e:
        return f"origin の {b} は、開いた PR が無いかを読めないので残した（{e}）"
    if why:
        return f"origin の {b} は、{why}ので残した"
    try:
        g.drop_remote(source, b, tip)
    except g.GitError as e:
        return f"注記: origin の {b} を消せなかった（{e}）"
    return f"origin の {b} を消した（中身はメインブランチに入った）"


def drop_landed(source: str, branches: Iterable[str | None], landed: str, g: Git, open_pr: Callable[[str], str | None]) -> list[str]:
    """入れたブランチ branches を origin から消す（GitHub がマージした PR の head のブランチを消すのと同じ片付け。--land は PR をマージせずに
    メインブランチを進めるので、GitHub は消さない。2026-12-12 に claude-plugins の origin に、メインブランチの祖先の work/* が 93 本残っていた。
    タスク番号 9536d9）。消すのは、origin の先頭が入れた commit landed の祖先で（origin のブランチの commit が全部メインブランチに在る）、
    開いた PR に関わらない物だけ。open_pr(ブランチ) は、消さない訳（そのブランチから開いた PR・そのブランチをマージ先にした開いた PR が在る）
    か None で、読めなければ LookupError。読んだ後に push されたら消さない（gitx.drop_remote の expect）。出す行の並び。書く口。"""
    lines = (_drop_one(source, b, landed, g, open_pr) for b in dict.fromkeys(b for b in branches if b))
    return [line for line in lines if line is not None]


def offer_pr(source: str, branch: str, main: str, g: Git, hub: Hub) -> tuple[str, OfferEnd, str | None]:
    """部署のブランチを origin に出し、メインブランチへの PR を出す。(PR の URL, どうしたか, その PR のマージ先) を返す。
    どうしたかは made（新しく出した）・reused（そのブランチからメインブランチへの開いた PR が既に在り、push だけした。2 回目の --land。
    GitHub は同じ head と base の開いた PR を 2 つ作らせず、gh pr create が already exists で断るため）・stacked（メインブランチへの開いた PR は
    無く、ほかのブランチへの開いた PR〔積み重ねた PR〕が在るので、push だけして PR は出さない）。
    stacked で新しく出さないのは、gh pr create が同じ head でもマージ先が違えば 2 つ目の PR を作り、部署が積み重ねた PR とは別に、
    持ち主が見ていないメインブランチへの PR が立つため（2026-11-28、example-app の #3098〔マージ先は #3096 のブランチ〕と同じブランチから
    main への #3112 が立った。タスク a82db6）。push はする（その PR に今の commit が載る。2 回目の --land と同じ）。"""
    tip = g.rev(source, f"refs/heads/{branch}")
    if tip is None:
        raise g.GitError(f"{source} にブランチ {branch} が無いので push できない")
    g.push(source, tip, branch)
    had = hub.gh.pr_for_branch(hub.repo, branch, env=hub.env, base=main)   # マージ先で絞る（ほかのマージ先の開いた PR が先に選ばれないように）
    if had and had.get("state") == "OPEN" and had.get("base") == main and (url := had.get("url")):
        return url, "reused", main
    other = hub.gh.pr_for_branch(hub.repo, branch, env=hub.env)   # マージ先で絞らない（開いた PR が有れば、それを先に返す）
    if other and other.get("state") == "OPEN" and (url := other.get("url")):
        return url, "stacked", other.get("base")
    return hub.gh.create_pr(hub.repo, branch, main, env=hub.env), "made", main


def stacked_text(branch: str, url: str, base: str | None, main: str) -> str:
    """offer_pr が stacked を返したときに --land が出す、止めた訳と次の手。"""
    return (f"止めた: ブランチ {branch} には、マージ先が {base or '-'}（メインブランチ {main} でない）の開いた PR {url} が既に在るので、"
            f"{main} への PR は出していない（ブランチの push だけした。その PR に今の commit が載る）。次のどちらかを選ぶ:\n"
            f"- {base or 'マージ先'} の PR が先に {main} へ入るのを待つ。GitHub は、マージした PR のブランチを消すと、そこをマージ先にした"
            f"開いた PR のマージ先を、マージした PR のマージ先へ自動で替える。替わった後に --land を打ち直せば、push だけしてその PR の URL を出す\n"
            f"- マージ先を今 {main} に替える: gh pr edit {url} --base {main}（{base or 'マージ先'} の commit もこの PR に載る。"
            f"レビューのコメントが古くなることがある）。替えた後に --land を打ち直す")


def stage(source: str, path: str, sha: str, g: Git) -> None:
    """束で部署のブランチを重ねる一時の場所を sha で作る。"""
    g.add_detached(source, path, sha)


def unstage(source: str, path: str, g: Git) -> None:
    g.remove_detached(source, path)


def refresh(source: str, main: str, g: Git) -> str | None:
    """origin のメインブランチを取り直し、その commit を返す。"""
    g.fetch(source, main)
    return g.rev(source, f"refs/remotes/origin/{main}")


def main_tip(source: str, main: str, g: Git) -> str:
    """refresh の、commit が要る段の口。取り直しが通っても origin/<メインブランチ> の控えが無い clone（控えを作らない fetch の設定）では、git の誤りで止める。"""
    tip = refresh(source, main, g)
    if tip is None:
        raise g.GitError(f"{source} に origin/{main} の控えが無い（remote.origin.fetch の設定が {main} を取らない）")
    return tip
