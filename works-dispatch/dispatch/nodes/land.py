#!/usr/bin/env python3
"""land ノード: 部署の成果をメインブランチ（本社の主のブランチ。main など）に入れる決まりを読み、ゲートに出し、通ればメインブランチを fast-forward する。外に書く。

会社の形の設計の 8 章（検証をどこで回すかも会社の形に書く）と 4.10 の 1（部署の畳み方と成果の取り込み）に当たる。
入口の --land（landing.py）が、この順で呼ぶ。
1. 決まりを読む（read_rules）。会社の形のファイル（`.claude/company.toml`、無ければ設定の置き場の companies/）の [land] の表。
   無ければ取り込み方は none（何もしない。前の版と同じ動き）。役ごとに [land.roles.<役>] でフィールドを替えられる。知らない鍵と外した鍵
   （一覧は known_keys）は problems に書き、取り込みを止める（ゲートの鍵を書き間違えて、黙って緩いゲートで入れないため）。
2. メインブランチが部署のブランチの祖先でなければ（ほかの部署が先に入れた）、部署の場所で git でリベースする（auto_rebase）。機械で解けないぶつかりが
   残れば、リベースを元に戻して、部署にリベースを頼む（rebase_text。渡すのは入口）。
3. ゲートに出す。ゲートが CI のブランチの形（例 release/*。* に部署の名前）なら、そのブランチへ候補の commit を push し（publish）、その commit の
   run を待つ（wait_gate）。ゲートが check なら、入口が手元の検証のコマンドを回す。
4. 赤なら、部署に失敗の要点を渡す（red_text。エラーの行を先に、警告は数だけにする）。緑で、メインブランチがまだ候補の祖先なら、メインブランチを候補へ fast-forward して push する（advance）。
   その間にメインブランチが進んでいれば、2 と同じにリベースしてゲートから回し直す（リベースできなければ部署に頼む）。2 つの部署が同時に入れようとしても、メインブランチに入る順は
   fast-forward で 1 本ずつに決まる。
部署に頼む文（rebase_text・red_text・taken_text）はここで作り、渡すのは入口（landplace.ask。--say と同じログの知らせで、窓には打たない）。
"""

import fnmatch
import json
import os
import pathlib
import re
import tomllib

import known_keys

MODES = ("ff-after-ci", "pr", "none")
GATE_CHECK = "check"   # ゲートを CI でなく手元の検証にする印
FIELDS = ("mode", "gate", "check", "main")
FAIL_LINES = 20  # 赤の要点に載せる記録の行数
ASK_CHARS = 2000  # 部署に渡す文の上限の字数
SHOWN = 5  # 知らせ（受け持ちの外・基準の緩み）に名前を並べる上限の件数


def _queue(raw, path, problems):
    """[land] の queue を読む。共通の .git の下に収まる相対のフォルダ（例 land-queue）だけを通し、ほかは problems に書く。"""
    if raw is None:
        return None
    parts = pathlib.PurePosixPath(raw.strip()).parts if isinstance(raw, str) and "\\" not in raw else ()
    if not parts or parts[0] == "/" or ".." in parts:
        problems.append(f"{path}: land.queue は共通の .git の下のフォルダの相対の名前（例 land-queue）")
        return None
    return raw.strip()


def _after(raw, path, problems, name="land.after"):
    """[[land.after]]（メインブランチに入れた後に呼ぶツールの並び。タスク番号の設計 5.5）を読む。形の違う項目は problems に書いて外す。
    name は注記に出す表の名前（[[task.after]] も同じ形で読む。calls.task_rules）。"""
    if not isinstance(raw, list):
        problems.append(f"{path}: {name} が表の並び（[[{name}]]）で無い")
        return []
    out = []
    for i, x in enumerate(raw):
        if not (isinstance(x, dict) and all(isinstance(x.get(k), str) and x[k].strip() for k in ("role", "tool"))
                and isinstance(x.get("input", {}), dict)):
            problems.append(f"{path}: {name}[{i}] は role・tool（空でない文字列）と input（表。省けば空）で書く")
            continue
        out.append({"role": x["role"].strip(), "tool": x["tool"].strip(), "input": x.get("input") or {}})
    return out


def _batch(raw, path, problems):
    """[land] の batch（1 回のゲートでまとめて入れるブランチの本数の上限。束の設計 4.4）を読む。省けば 1（束にしない）。
    1 以上の整数だけを通し、ほかは problems に書く。"""
    if raw is None:
        return 1
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        problems.append(f"{path}: land.batch は 1 以上の整数（{raw!r} は読めない）")
        return 1
    return raw


def _baselines(raw, path, problems):
    """[land] の baselines（検査の基準のファイルの並び。リポジトリのルートからの相対）を読む。省けば空。空でない文字列の並びだけを通す。"""
    if raw is None:
        return []
    if not (isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw)):
        problems.append(f"{path}: land.baselines は、検査の基準のファイルのパス（リポジトリのルートからの相対）の並び")
        return []
    return [x.strip() for x in raw]


def read_rules(path, role=None, text=None):
    """会社の形のファイルの [land] の表を読み、役 role の [land.roles.<役>] を上に重ねる。text を渡せば、それを中身として読む
    （tree.read_info が読んだ物。path は注記に出す場所の札）。{mode, gate, check, main, problems}。ファイルが無い・表が
    無ければ mode は none。queue（メインブランチへ入れる列の置き場。共通の .git の下のフォルダの名前。nodes/landqueue.py）は頂きの [land] にだけ書ける
    （列は clone ごとに 1 つなので、役で替えない）。batch（束の上限。_batch）と baselines（検査の基準のファイル。loosened）も同じく頂きの
    [land] にだけ書ける。"""
    out = {"mode": "none", "gate": None, "check": None, "main": None, "queue": None, "batch": 1, "after": [],
           "baselines": [], "problems": []}
    raw = _land_table(path, text, out)
    if raw is None:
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
    if role and isinstance(roles, dict) and isinstance(roles.get(role), dict):
        layers.append(roles[role])
    _layer_fields(layers, path, out)
    _check_mode(path, out)
    return out


def _land_table(path, text, out):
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
    except (OSError, tomllib.TOMLDecodeError) as e:
        out["problems"].append(f"{path}: TOML として読めない（{e}）")
        return None
    if raw is None:
        return None
    if not isinstance(raw, dict):
        out["problems"].append(f"{path}: land が表で無い")
        return None
    return raw


def _layer_fields(layers, path, out):
    """頂きの [land]、続けて役の [land.roles.<役>] の順に、文字列の項目（FIELDS）を out に重ねる。空・文字列でなければ problems に書く。"""
    for layer in layers:
        for k in FIELDS:
            if k in layer:
                if isinstance(layer[k], str) and layer[k].strip():
                    out[k] = layer[k].strip()
                else:
                    out["problems"].append(f"{path}: land の {k} が空でない文字列で無い")


def _check_mode(path, out):
    """land.mode と、ff-after-ci のときの land.gate・land.check の整合を確かめ、違えば out の problems に書く。"""
    if out["mode"] not in MODES:
        out["problems"].append(f"{path}: land.mode は {'・'.join(MODES)} のどれか（{out['mode']} は知らない）")
    if out["mode"] == "ff-after-ci":
        if not out["gate"]:
            out["problems"].append(f"{path}: land.mode が ff-after-ci なのに land.gate（CI のブランチの形か check）が無い")
        elif out["gate"] == GATE_CHECK and not out["check"]:
            out["problems"].append(f"{path}: land.gate が check なのに land.check（手元の検証のコマンド）が無い")
        elif out["gate"] != GATE_CHECK and not re.fullmatch(r"[^*]+/\*", out["gate"]):
            out["problems"].append(f"{path}: land.gate は check か、固定の頭の後ろに /* を付けたブランチの形（例 release/*）")


def gate_branch(gate, name, branch):
    """ゲートのブランチの名前。* に部署の名前を入れる。名前がブランチの名前に使えない字を含めば、部署のブランチの / を - にした物を入れる。"""
    part = name if name and re.fullmatch(r"[A-Za-z0-9._-]+", name) else branch.replace("/", "-")
    return gate.replace("*", part)


def rebase_text(branch, main):
    return (f"メインブランチ {main} が先に進んだので、ブランチ {branch} を入れられなかった。{branch} を origin/{main} の上にリベースし（rebase）、"
            "push し直して、--land を打ち直す。")


UNRELEASED = "## [Unreleased]"   # 変更の記録（Keep a Changelog の形）の、まだ版に入れていないセクションの見出し


def resolve_changelog(path):
    """変更の記録（名前が CHANGELOG.md）のぶつかりを、どれも Unreleased のセクションの頭で起きた物なら解いて書き直し、True。
    リベースの途中のぶつかりの印は、<<<<<<< の側がリベースする先（メインブランチと、もうリベースした commit）、>>>>>>> の側が今リベースする commit。
    部署が版の見出しを作らない会社（部署は Unreleased の下に書き足すだけの会社）では、
    部署の側の書き足しはいつも Unreleased の頭に在り、メインブランチの側はそこへほかの部署の書き足しを入れた。解き方は、部署の側の書き足しを Unreleased のすぐ下に、メインブランチの側を
    その後に置く（2026-10-17 に手で 3 度解いた形）。ほかの所のぶつかり・ほかのファイルは解かない（False。部署の会話に頼む）。"""
    if os.path.basename(path) != "CHANGELOG.md":
        return False
    try:
        lines = pathlib.Path(path).read_text(encoding="utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        return False
    out, i, solved = [], 0, False
    while i < len(lines):
        if not lines[i].startswith("<<<<<<< "):
            out.append(lines[i])
            i += 1
            continue
        before = [x for x in out if x.strip()]
        if not before or before[-1].strip() != UNRELEASED:
            return False
        try:
            mid = next(j for j in range(i + 1, len(lines)) if lines[j] == "=======")
            end = next(j for j in range(mid + 1, len(lines)) if lines[j].startswith(">>>>>>> "))
        except StopIteration:
            return False
        ours = lines[i + 1:mid]
        if any(x.startswith("## [") for x in lines[mid + 1:end]):
            return False   # 部署の側に版の見出しが在る（版の見出しを書く会社）。ほかの部署の書き足しを部署の版に入れない
        base = next((j for j in range(i + 1, mid) if lines[j].startswith("||||||| ")), None)   # diff3 の形なら共通の祖先を外す
        if base is not None:
            ours = lines[i + 1:base]
        theirs = lines[mid + 1:end]
        while theirs and not theirs[-1].strip():
            theirs.pop()
        out += theirs + [""] + ours
        i, solved = end + 1, True
    if not solved:
        return False
    pathlib.Path(path).write_text("\n".join(out), encoding="utf-8")
    return True


def replay(place, start, g):
    """place で start（rebase を始める関数。(進んだか, 解けていないファイル)）を呼び、ぶつかりを機械で解いて最後まで続ける。(写した後の HEAD か
    None, 解けなかったファイルの並び)。ぶつかりは、git rerere が前の解き方で解いた物と、変更の記録の Unreleased の頭の物（resolve_changelog）
    だけを解く。ほかが残れば rebase をやめて始める前の HEAD に戻す。部署の場所のリベース（auto_rebase）・束の重ねる段（stack_one）・
    受け取り（adopt）が使う（束の設計 12.4）。写す物が無くて HEAD が動かなくても誤りにしない（呼ぶ側が見る）。"""
    try:
        ok, files = start()
        while not ok:
            left = [f for f in files if not resolve_changelog(os.path.join(place, f))]
            if left:
                g.rebase_abort(place)
                return None, left
            for f in files:
                g.add_path(place, f)
            before = g.rev(place, "HEAD")
            ok, files = g.rebase_continue(place)
            if not ok and not files and g.rev(place, "HEAD") == before:
                g.rebase_abort(place)   # 解けていないファイルが無いのに進まない（空になった commit など）。人に任せる
                return None, ["（git rebase --continue が進まない）"]
    except (g.GitError, OSError) as e:
        if g.rebasing(place):
            g.rebase_abort(place)   # 途中のまま残さない
        return None, [f"（{e}）"]
    return g.rev(place, "HEAD"), []


def _push_branch(place, branch, new, g):
    """origin の部署のブランチを new にする（無ければ作る）。期待値は今の origin の値。出せなければ注記の並び。"""
    try:
        g.push_rebased(place, branch, g.remote_rev(place, branch) or "", new)
    except g.GitError as e:
        return [f"origin の {branch} は出せなかった（{e}）"]
    return []


def auto_rebase(place, branch, base, g):
    """部署の場所で、ブランチをメインブランチ base の上に git でリベースし（replay）、origin の部署のブランチもリベースした物にする。(リベースした頭の commit か None,
    並び)。並びは、リベースできなければ解けなかったファイル、リベースできたら注記（origin に出せなかったなど）。ほかが残ればリベースをやめて
    元のブランチに戻す（部署の会話に頼む）。"""
    old = g.rev(place, "HEAD")
    new, left = replay(place, lambda: g.rebase(place, base), g)
    if new is None:
        return None, left
    if new == old:
        return None, ["（リベースしてもブランチが動かない）"]
    # origin の部署のブランチもリベースした物にする。メインブランチへ入れるのには要らないので、出せなくてもリベースは使う
    return new, _push_branch(place, branch, new, g)


def stack_one(stage, top, fork, tip, g):
    """束の重ねる段（束の設計 4.3）: 一時の場所 stage（ブランチに乗らない HEAD が top に居る）で、分かれ目 fork から部署のブランチの先頭 tip
    までの commit を top の上へ写す。(写した後の先頭か None, 解けなかったファイル)。写せなければ stage は top に戻っている。"""
    return replay(stage, lambda: g.rebase_onto(stage, top, fork, tip), g)


def drop_to(stage, sha, g):
    """一時の場所を前の先頭 sha へ戻す（重ねた部署を束から外す）。"""
    g.detach(stage, sha)


def adopt(place, branch, row, step, g):
    """受け取りの git の手（束の設計 8.2）。部署の場所 place でだけ打つ。step が reset なら部署のブランチを写しへ替え（git reset --keep。重なる
    書きかけが有れば GitError）、onto なら束の後に足した commit を写しの上へ移す。どちらも origin の部署のブランチも替える（断られれば注記）。
    (受け取った後の HEAD か None, 並び)。並びは、移せなければ解けなかったファイル、移せたら注記。"""
    if step == "reset":
        g.reset_to(place, row["stacked"])
        new = row["stacked"]
    else:
        new, left = replay(place, lambda: g.rebase_onto(place, row["stacked"], row["original"]), g)
        if new is None:
            return None, left
    return new, _push_branch(place, branch, new, g)


# エラーと警告の行の見分け方。警告を先に見る（「WARN ... error」は警告）。CI の「落ちた job」の行（ghx.run_failure）はどちらでもない行として、エラーの行の後ろに残す
WARN_LINE = re.compile(r"\s*(::)?warn(ing)?\b", re.I)
# 例外の名前（AssertionError・ValueError など）は大小の字を見て拾う
ERROR_LINE = re.compile(r"(?i:\b(errors?|fail(s|ed|ure)?|fatal|traceback)\b)|\w(Error|Exception)\b")


def _kind(line):
    return "warn" if WARN_LINE.match(line) else "error" if ERROR_LINE.search(line) else None


def fail_points(lines, tail=FAIL_LINES):
    """手元の検証の出力から要点の行を選ぶ: 終わりの tail 行と、それより前のエラーと警告の行（警告は red_text が数だけにする）。
    出力の終わりが警告の山でも、前に出たエラーの行を落とさないため（タスク e7c495）。"""
    lines = [x for x in lines if x.strip()]
    early = lines[:-tail] if len(lines) > tail else []
    return [x for x in early if _kind(x)] + lines[-tail:]


def red_text(branch, where, points):
    """赤のときに部署に渡す文。エラーの行を先に置き、エラーが在れば警告の行は数だけにし、残りの行はその後ろに元の順で置く。
    ASK_CHARS で切るのは後ろからなので、警告の山がエラーを押し出さない（Google の SRE 本の見張りの章。読まれない知らせは邪魔になる。タスク e7c495）。
    エラーの行が無いとき（警告を誤りとして止めるゲートなど）は、警告の行も元の順のまま残す。"""
    lines = [x.strip() for x in points if x.strip()]
    errors = [x for x in lines if _kind(x) == "error"]
    if errors:
        warned = sum(1 for x in lines if _kind(x) == "warn")
        rest = [x for x in lines if _kind(x) is None]
        lines = errors + ([f"警告の行 {warned} 本は省いた"] if warned else []) + rest
    body = " / ".join(lines)
    text = f"ゲート（{where}）が赤だったので、ブランチ {branch} をメインブランチに入れなかった。直して push し直し、--land を打ち直す。失敗の要点: {body}"
    return text[:ASK_CHARS]


TAKEN_SHOWN = 12   # 部署への知らせに並べる「消す行」の上限の数


def _hunks(text, side="new"):
    """git diff -U0 の字を読み、{ファイルの名前: [(古い側の始まり, 数, 新しい側の始まり, 数, その hunk の行の並び)]} を返す。
    ファイルの名前は side が "new" なら新しい側の名前、"old" なら古い側の名前（名前を付け替えたファイルでは付け替える前の名前）。
    名前は hunk より前のヘッダーの行からだけ読む（hunk の中の「--- a/」「+++ b/」で始まる行は、消した行・足した行の中身）。
    「"」・「\\」・タブ・改行を含む名前は git が引用符で囲むので読めず、そのファイルは数えない。"""
    out, names, cur, body = {}, {"old": None, "new": None}, None, False
    for line in (text or "").splitlines():
        if line.startswith("diff --git "):
            a, sep, b = line[len("diff --git "):].partition(" b/")
            names, cur, body = {"old": a[2:] if sep and a.startswith("a/") else None, "new": b if sep else None}, None, False
        elif line.startswith("@@"):
            body, cur = True, None
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            if m and names[side] is not None:
                cur = (int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1), [])
                out.setdefault(names[side], []).append(cur)
        elif body:
            if cur is not None and line[:1] in "+-":
                cur[4].append(line)
        elif line.startswith("--- a/"):   # 新しいファイル（--- /dev/null）は diff --git の行の名前のまま
            names["old"] = line[6:].rstrip("\t")   # 空白を含む名前の後には、git がタブを付ける
        elif line.startswith("+++ b/"):   # 消したファイル（+++ /dev/null）は diff --git の行の名前のまま
            names["new"] = line[6:].rstrip("\t")
        elif line.startswith("rename from "):
            names["old"] = line[len("rename from "):]
        elif line.startswith("rename to "):
            names["new"] = line[len("rename to "):]
    return out


def taken(source, since, main, head, g):
    """since（部署がメインブランチを最後に知った位置）より後にメインブランチへ入った行のうち、部署のブランチ（main から head への差分）が消す行。
    [{path, line（main での行番号）, text, commit, subject}]。部署が前に読んだ中身を覚えたまま書き直すと、ほかの部署がその間に
    入れた行を消しても git の衝突にならず、ゲートの試験も通る（まっさらな環境での 2 回目の試しの 5）ので、行の出どころで見る。
    名前の付け替えは追う。部署のブランチがファイルの名前を替えたときは、main での古い名前と行番号で突き合わせるので、
    新しい名前へ運んだ行は消したと数えず、名前を替えたうえで本当に消した行だけが残る。"""
    added = {}
    for path, hunks in _hunks(g.diff_zero(source, since, main)).items():
        nums = added.setdefault(path, {})
        for _, _, new_start, new_count, lines in hunks:
            texts = [x[1:] for x in lines if x.startswith("+")]
            for i in range(new_count):
                nums[new_start + i] = texts[i] if i < len(texts) else ""
    out = []
    for path, hunks in _hunks(g.diff_zero(source, main, head), side="old").items():
        if path not in added:
            continue
        for old_start, old_count, _, _, _ in hunks:
            for n in range(old_start, old_start + old_count):
                if n in added[path]:
                    sha, subject = g.blame_line(source, main, path, n)
                    out.append({"path": path, "line": n, "text": added[path][n], "commit": sha, "subject": subject})
    return out


def taken_text(branch, since, hits):
    """部署に置く（ログの知らせ）、消す行の知らせ。"""
    shown = " / ".join(f"{h['path']}:{h['line']}「{' '.join(h['text'].split())[:60]}」（{(h['commit'] or '-')[:7]} "
                       f"{(h['subject'] or '')[:40]}）" for h in hits[:TAKEN_SHOWN])
    more = f" ほか {len(hits) - TAKEN_SHOWN} 行" if len(hits) > TAKEN_SHOWN else ""
    text = (f"ブランチ {branch} をメインブランチに入れる前に止めた。この部署がメインブランチを最後に知った後（{since[:7]}）にほかの部署がメインブランチへ入れた行を、"
            f"このブランチが消している: {shown}{more}。前に読んだ中身で書き直していないかを確かめ、その行を残す形に取り込み直して push し、"
            "--land を打ち直す。わざと消すなら --land <部署の名前> --keep-removal で入れる。")
    return text[:ASK_CHARS]


def publish(source, sha, ref, g):
    """候補の commit を origin のゲートのブランチへ出す（前に出した物は上書きする。ゲートのブランチは取り込みのコマンドの持ち物）。"""
    g.push(source, sha, ref, force=True)


def ci_on(root, gate):
    """ゲートのブランチの頭（release/* なら release/）を、root の GitHub Actions の設定（.github/workflows）のどれかが書いているか。
    書いていなければ、ゲートのブランチに push しても run が起きないので待たない（待つ回数に上限を置かないため、先に確かめる）。
    YAML を読まずに字の一致で見る。標準ライブラリに YAML を読む物が無く、どのワークフローが起きるかを答える GitHub の API も無い
    （on: の解釈は GitHub の側にしか無い）ため。外れ方は 2 つで、書いていないと読み違えれば止める側（--land が止まり訳を出す）、
    書いていると読み違えれば run を待ち続ける側（待つ間は「ゲートに出した」と出ている）。"""
    head = gate.split("*", 1)[0]
    flows = pathlib.Path(root, ".github", "workflows")
    files = sorted(flows.glob("*.yml")) + sorted(flows.glob("*.yaml")) if flows.is_dir() else []
    return any(head in f.read_text(encoding="utf-8", errors="replace") for f in files)


def wait_gate(repo, ref, sha, gh, env=None, pause=lambda: None):
    """そのブランチのその commit の run が現れるまで見に行き（回数に上限を置かない。CI が起きる設定は ci_on で先に確かめる）、
    現れた run を全部（ゲートのブランチを書いたワークフローが複数在れば、1 つの push で run も複数起きる）終わりまで待つ。
    ワークフローごとの run は並びに載るのが数秒ずれることがあるので、待ち終えたら一息おいて並びを読み直し、新しい run が出ていればそれも待つ（その読み直しより遅れて出た run は見ない）。
    {result: green・red, run}。run は赤ければ最初の赤の run、緑なら一番新しい run。job が全部飛んだ run（skipped）と neutral は
    赤と数えない（GitHub は飛んだ job を成功と数える）が、success の run が 1 つも無ければ赤。"""
    done = {}
    while True:
        got = gh.runs_for(repo, ref, sha, env=env)
        new = [r for r in got if r.get("id") not in done]
        if not new and done:
            break
        for r in new:
            done[r.get("id")] = r if r.get("status") == "completed" else gh.watch_run(repo, r["id"], env=env)
        pause()
    order = [r.get("id") for r in got]
    runs = [done[i] for i in order if i in done] + [r for i, r in done.items() if i not in order]
    red = [r for r in runs if r.get("conclusion") not in ("success", "skipped", "neutral")]
    green = [r for r in runs if r.get("conclusion") == "success"]
    if not red and not green:
        red = runs
    return {"result": "red" if red else "green", "run": (red or green)[0]}


def advance(source, main, sha, g):
    """origin のメインブランチを sha へ fast-forward して push する（origin が先に進んでいれば git が断る。GitError）。"""
    g.push(source, sha, main)


def advance_local(source, main, sha, g):
    """手元のメインブランチを sha へ fast-forward だけする（取り直さない）。gitx.advance_branch の値を返す。"""
    return g.advance_branch(source, main, sha)


def drop_gate(source, ref, g):
    """入れた後のゲートのブランチを origin から消す。"""
    return g.drop_remote(source, ref)


def offer_pr(source, repo, branch, main, g, gh, env=None):
    """部署のブランチを origin に出し、メインブランチへの PR を出す。(PR の URL, どうしたか, その PR のマージ先) を返す。
    どうしたかは made（新しく出した）・reused（そのブランチからメインブランチへの開いた PR が既に在り、push だけした。2 回目の --land。
    GitHub は同じ head と base の開いた PR を 2 つ作らせず、gh pr create が already exists で断るため）・stacked（メインブランチへの開いた PR は
    無く、ほかのブランチへの開いた PR〔積み重ねた PR〕が在るので、push だけして PR は出さない）。
    stacked で新しく出さないのは、gh pr create が同じ head でもマージ先が違えば 2 つ目の PR を作り、部署が積み重ねた PR とは別に、
    持ち主が見ていないメインブランチへの PR が立つため（2026-11-28、guided-resolver の #3098〔マージ先は #3096 のブランチ〕と同じブランチから
    main への #3112 が立った。タスク a82db6）。push はする（その PR に今の commit が載る。2 回目の --land と同じ）。"""
    g.push(source, g.rev(source, f"refs/heads/{branch}"), branch)
    had = gh.pr_for_branch(repo, branch, env=env, base=main)   # マージ先で絞る（ほかのマージ先の開いた PR が先に選ばれないように）
    if had and had.get("state") == "OPEN" and had.get("base") == main and had.get("url"):
        return had["url"], "reused", main
    other = gh.pr_for_branch(repo, branch, env=env)   # マージ先で絞らない（開いた PR が有れば、それを先に返す）
    if other and other.get("state") == "OPEN" and other.get("url"):
        return other["url"], "stacked", other.get("base")
    return gh.create_pr(repo, branch, main, env=env), "made", main


def stacked_text(branch, url, base, main):
    """offer_pr が stacked を返したときに --land が出す、止めた訳と次の手。"""
    return (f"止めた: ブランチ {branch} には、マージ先が {base or '-'}（メインブランチ {main} でない）の開いた PR {url} が既に在るので、"
            f"{main} への PR は出していない（ブランチの push だけした。その PR に今の commit が載る）。次のどちらかを選ぶ:\n"
            f"- {base or 'マージ先'} の PR が先に {main} へ入るのを待つ。GitHub は、マージした PR のブランチを消すと、そこをマージ先にした"
            f"開いた PR のマージ先を、マージした PR のマージ先へ自動で替える。替わった後に --land を打ち直せば、push だけしてその PR の URL を出す\n"
            f"- マージ先を今 {main} に替える: gh pr edit {url} --base {main}（{base or 'マージ先'} の commit もこの PR に載る。"
            f"レビューのコメントが古くなることがある）。替えた後に --land を打ち直す")


def stage(source, path, sha, g):
    """束で部署のブランチを重ねる一時の場所を sha で作る。"""
    g.add_detached(source, path, sha)


def unstage(source, path, g):
    g.remove_detached(source, path)


def refresh(source, main, g):
    """origin のメインブランチを取り直し、その commit を返す。"""
    g.fetch(source, main)
    return g.rev(source, f"refs/remotes/origin/{main}")


def _match(pattern, path):
    """受け持ちの paths の 1 件 pattern が path に当たれば、当たりの強さ（pattern の字数。長いほど細かい）。当たらなければ None。
    / で終わる pattern はフォルダ（その下の全部）、ほかは fnmatch の形（* は / もまたぐ）。"""
    if pattern.endswith("/"):
        return len(pattern) if path.startswith(pattern) else None
    return len(pattern) if fnmatch.fnmatchcase(path, pattern) else None


def owners(skills, path):
    """path を受け持つ受け持ちの名前の並び。paths が当たる受け持ちのうち、一番長い pattern で当たった物（CODEOWNERS と同じく、
    細かい決まりが勝つ）。同じ長さで当たった物は全部。どれにも当たらなければ空。"""
    best, out = -1, []
    for s in skills:
        for p in s.get("paths") or ():
            n = _match(p, path)
            if n is None or n < best:
                continue
            if n > best:
                best, out = n, []
            if s["name"] not in out:
                out.append(s["name"])
    return out


def outside(skills, duty, changed):
    """部署の受け持ち duty（[[skills]] の 1 件）の paths の外の、変えたファイル。{受け持ちの名前（複数なら・で結ぶ。どれにも当たらなければ ""）: [パス]}。
    duty に paths が無ければ None（照合しない。一度きりの直しや作業など、どこでも直す受け持ち）。"""
    if not duty or not duty.get("paths"):
        return None
    out = {}
    for path in changed:
        who = owners(skills, path)
        if duty["name"] not in who:
            out.setdefault("・".join(who), []).append(path)
    return out


def outside_text(name, groups):
    """受け持ちの外のファイルの知らせ（止めない）。groups は outside の返す物。"""
    def files(xs):
        more = f" ほか {len(xs) - SHOWN} 件" if len(xs) > SHOWN else ""
        return "、".join(xs[:SHOWN]) + more
    lines = [f"- {who or '受け持ちの無いファイル（作業）'}: {files(xs)}" for who, xs in sorted(groups.items())]
    return (f"注記: 受け持ち「{name}」の paths の外のファイルを変えている（止めない。頼みで受け持ちの外を直したなら、結果報告に触った受け持ちの"
            f"名前を書く。頼んでいないなら、その受け持ちに --ask で頼む）:\n" + "\n".join(lines))


def _leaves(raw, head=()):
    """基準の JSON の数の葉を {キーの並び: 数}。表は下へたどり、数でない葉は外す。"""
    if isinstance(raw, dict):
        out = {}
        for k, v in raw.items():
            out.update(_leaves(v, head + (str(k),)))
        return out
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return {head: raw}
    return {}


def loosened(path, old, new):
    """検査の基準のファイル path の、base の中身 old から head の中身 new への書き換えのうち、基準を緩める物（数が増えた・新しい項目）の知らせ。
    緩めていなければ None。どちらかが読めない JSON なら、読めないと言う知らせ（基準の書き換えを黙って通さない）。ファイルを消したときも知らせる。"""
    if old == new:
        return None
    if new is None:
        return f"{path} を消した"
    try:
        before = _leaves(json.loads(old)) if old is not None else {}
        after = _leaves(json.loads(new))
    except ValueError:
        return f"{path} を書き換えた（JSON として読めないので、緩めたかを照合していない）"
    rose = [(k, before.get(k), v) for k, v in after.items() if v > before.get(k, 0) or k not in before]
    if not rose:
        return None
    shown = "、".join(f"{' の '.join(k)} {'新規' if a is None else a}→{v}" for k, a, v in rose[:SHOWN])
    more = f" ほか {len(rose) - SHOWN} 件" if len(rose) > SHOWN else ""
    return f"{path} で {len(rose)} 件緩めた（{shown}{more}）"


def loosened_text(hits):
    """基準を緩める書き換えの知らせ（止めない。--land の出力に必ず出す）。hits は loosened の返した文の並び。"""
    return ("注記: 検査の基準を緩める書き換え（--update など）が入っている。結果報告の決め手に、何を緩めたかと理由を書く:\n"
            + "\n".join(f"- {h}" for h in hits))
