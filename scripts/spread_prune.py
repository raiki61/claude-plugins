"""配った後に、各アカウントのプラグインの置き場から、どの会話も使っていない古い版を消す（scripts/spread-plugins.py のすること 3）。

なぜ要るか: このリポジトリのプラグインは版の番号を持たず、版は commit の SHA（docs/adr/0078-plugin-version-is-commit-sha.md）なので、
main に入れるたびに全部のプラグインの新しい版の置き場（`<設定のフォルダ>/plugins/cache/<marketplace>/<プラグイン>/<版>/`）が
アカウントの数だけできる。Claude Code は前の版に印 `.orphaned_at` を書き、14 日後に消す（公式の文書 plugins/loading の
「Cleanup of previous versions」）。さらに、会話が読んだ版ごとに使用中の印 `.in_use/<pid>`（`{"pid", "procStart"}`）を書き、
生きている会話の印の在る版は消さない。この印は /reload-plugins で新しい版へ移った後も前の版から外れない
（https://github.com/anthropics/claude-code/issues/95420 。2026-12-08 にローカルでも、1 つの会話の印が 22 の版に残っていた）。
そのため、長く動く会話が読み直した版が全部残り、2026-12-08 にディスクの空きが 2 度尽きた（my_notes の相談のタスク 14710f）。

消す版（全部を満たす物だけ。1 つでも確かめられなければ残す）:
1. 前の版の印 `.orphaned_at`（Claude Code が書いた時刻のミリ秒）が在り、書かれてから GRACE（1 時間）を超えた。
2. 使用中の印の会話（pid が生きていて、印の procStart が今のプロセスの起動の時刻と合う物）の、いま読んでいる版でない。いま読んでいる版は、
   その会話の印が在る版のうち一番新しく入った版（入っている版 > 印の時刻の新しい前の版）。会話は起動と /reload-plugins の時に
   入っている版を読み、hook と MCP の server は /reload-plugins で新しい版の場所へ移る（公式の文書 plugins/loading の「When auto-update runs」）ので、
   前に読んだ版はその会話のフックからはもう使われない。
3. どのプロセスも、版の場所を起動の引数・作業のフォルダ・実行ファイル・開いたファイルに持っていない（/reload-plugins で止まらない
   裏の待ち受け・monitor、`--settings` に版の中のファイルを渡して起動した会話など）。
同じプラグインの版のどれかが印を読めないときは、そのプラグインの版を 1 つも消さない（いま読んでいる版を決められないため）。

プロセスは /proc で見るので、消すのは Linux だけ。/proc の無い OS と、pid 1 か自分の親が見えない /proc（hidepid・別の pid の名前空間）では、
消さずに 1 行出す（docs/standards/cross-os.md の決まり 5）。見るのは、このツールと同じ pid の名前空間で動く会話だけ。設定のフォルダを
分け合ったコンテナの中の会話は見えないので、その形では使わない。
前提: 会話は起動と /reload-plugins の時に、その時に入っている版を読んで印を付け、読み直していない会話の印が新しい版に付くことは無い
（2026-12-08 にローカルの印の時刻と版の順で確かめた。文書には無い）。Claude Code のこの振る舞いが替わったら、2 の決め方を直す。
消すときは、先に同じフォルダの中で名前を `.pruning-<版>-<pid>` に替えてから中身を消す（途中で落ちても、半分消えた版が版の名前で残らない）。
前の回の残りの `.pruning-*` は、名前の pid が生きていなければ消す。

返す行は {"kind": "prune", "account": アカウントの名前, "text": 人に見せる文, "failed": 失敗か}（spread-plugins.py の step と同じ形）。
アカウントごとのまとめの行は、消した数 removed・消した大きさ freed（バイト）・残した古い版の訳ごとの数 kept（KEEP_REASONS の鍵）も持ち、
/proc の無い OS で飛ばした行は skipped = True を持つ（試験と後の処理は text を読まずにこれらを見る）。
"""

import json
import os
import pathlib
import re
import shutil
import time

GRACE_MS = 60 * 60 * 1000          # 前の版の印から消すまで待つ間（ミリ秒）。読み直しと印の書き込みの間の行き違いをよける
ORPHANED = ".orphaned_at"          # Claude Code が前の版に書く印（中身は書いた時刻のミリ秒）
IN_USE = ".in_use"                 # Claude Code が会話ごとに書く使用中の印のフォルダ（中に <pid> か <pid>.tmp.<字> のファイル）
PRUNING = ".pruning-"              # 消している途中の版の名前の頭
MARKER = re.compile(r"^(\d+)(?:\.tmp\..*)?$")
UNREADABLE = object()              # 印を読めなかった版の印


def line(account, text, failed=False):
    return {"kind": "prune", "account": account, "text": text, "failed": failed}


def cache_root(config_dir, home=None):
    """アカウントのプラグインの置き場。設定のフォルダが無い（既定の）アカウントは ~/.claude。"""
    base = pathlib.Path(os.path.expanduser(config_dir)) if config_dir else pathlib.Path(home or pathlib.Path.home()) / ".claude"
    return base / "plugins" / "cache"


class Procs:
    """/proc から読んだ、生きているプロセスの起動の時刻（/proc/<pid>/stat の 22 番目のフィールド）と、プロセスが持つ場所の字の並び。"""

    def __init__(self, starts, refs):
        self.starts = starts
        # 版ごとに全部の字を回すと版の数 × 字の数になるので、NUL で繋いだ 1 本の字の中を探す（場所の字は NUL を含まない）
        self.blob = "\0".join(refs)

    def alive(self, pid, start):
        """印の会話が生きているか。pid が在り、印の procStart が数字なら起動の時刻も合う（pid の使い回しを見分ける）。"""
        now = self.starts.get(pid)
        if now is None:
            return False
        return not (isinstance(start, str) and start.isdigit()) or start == now

    def uses(self, path):
        """どれかのプロセスが、その場所を字の一部に持つか。後ろの字は見ない（フックの起動の行は `"<場所>"/hooks/…` のように
        引用符で切れる）。名前の頭が同じ別の版（1.0.1 と 1.0.10）も使うと見て残るが、残す向きなので壊れない。"""
        # 設定のフォルダより上が symlink を通った字でも見つかるよう、設定のフォルダの名前から下（<設定のフォルダ>/plugins/cache/…/<版>）も探す
        tail = os.path.join(*pathlib.Path(path).parts[-6:])
        return any(r in self.blob for r in {str(path), os.path.abspath(path), os.path.realpath(path), tail})


def links(base, names):
    """/proc/<pid> の下の名前ごとの指す先（読めない物は飛ばす。ほかの人のプロセスの fd などは読めない）。"""
    out = []
    for n in names:
        try:
            out.append(os.readlink(os.path.join(base, n)))
        except OSError:  # noqa: S110 ほかの人のプロセスや終わったプロセスの指す先は読めない。読めない物は使う場所に数えない（印と起動の引数で見る）
            pass
    return out


def one_proc(base):
    """1 つのプロセスの (起動の時刻, 場所の字の並び)。stat を読めなければ None（もう終わった）。"""
    try:
        with open(os.path.join(base, "stat"), encoding="utf-8", errors="replace") as f:
            # 2 番目のフィールド（コマンドの名前）は空白や ) を含みうるので、最後の ) の後ろから数える（3 番目のフィールドが頭）
            start = f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None
    refs = []
    try:
        with open(os.path.join(base, "cmdline"), "rb") as f:
            refs += f.read().decode("utf-8", "replace").split("\0")
    except OSError:
        refs = []   # 起動の引数を読めないプロセスは、ほかのフィールドだけで見る
    try:
        fds = [os.path.join("fd", fd) for fd in os.listdir(os.path.join(base, "fd"))]
    except OSError:
        fds = []
    return start, refs + links(base, ["cwd", "exe", *fds])


def read_procs(proc="/proc"):
    """/proc を読んで Procs を作る。/proc が無ければ None（この OS では使っている版を確かめられない）。"""
    if not os.path.isdir(os.path.join(proc, "self")):
        return None
    starts, refs = {}, []
    for name in os.listdir(proc):
        got = one_proc(os.path.join(proc, name)) if name.isdigit() else None
        if got:
            starts[int(name)] = got[0]
            refs += got[1]
    # ほかの人のプロセスを隠す /proc（hidepid）や別の pid の名前空間の中では、生きている会話が居ないように見え、使用中の版を消してしまう。
    # pid 1 と自分の親が見えなければ、プロセスの一覧を信じずに飛ばす
    if not {1, os.getppid()} <= starts.keys():
        return None
    return Procs(starts, [r for r in refs if r])


def orphaned_at(version):
    """前の版の印の時刻（ミリ秒）。印が無い（入っている版）なら None、読めないか数でなければ UNREADABLE。"""
    try:
        text = (version / ORPHANED).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError:
        return UNREADABLE
    return int(text) if text.isdigit() else UNREADABLE


def markers(version):
    """版の使用中の印 [(pid, procStart)]。印のフォルダが無ければ空、読めなければ UNREADABLE。"""
    folder = version / IN_USE
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    except OSError:
        return UNREADABLE
    out = []
    for name in names:
        m = MARKER.match(name)
        if not m:
            continue
        try:
            start = json.loads((folder / name).read_text(encoding="utf-8")).get("procStart")
        except (OSError, ValueError, AttributeError):
            start = None   # 書きかけの印も、pid が生きていれば使用中と見る
        out.append((int(m.group(1)), None if start is None else str(start)))
    return out


def plan(plugin, procs, now_ms):
    """1 つのプラグインのフォルダの版を、消す物と残した訳に分ける。({版: 訳}, [消す版])。訳は KEEP_REASONS の鍵。"""
    versions = sorted(d for d in plugin.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith("."))
    marks = {v: orphaned_at(v) for v in versions}
    users = {v: markers(v) for v in versions}
    if any(x is UNREADABLE for x in [*marks.values(), *users.values()]):
        return {v: "unreadable" for v in versions if marks[v] is not None}, []
    newest = float("inf")
    rank = {v: newest if marks[v] is None else marks[v] for v in versions}
    current = {}
    for v in versions:
        for pid, start in users[v]:
            if procs.alive(pid, start) and (pid not in current or rank[v] > rank[current[pid]]):
                current[pid] = v
    in_use = set(current.values())
    kept, doomed = {}, []
    for v in versions:
        if marks[v] is None:
            continue
        if now_ms - marks[v] < GRACE_MS:
            kept[v] = "young"
        elif v in in_use:
            kept[v] = "session"
        elif procs.uses(v):
            kept[v] = "process"
        else:
            doomed.append(v)
    return kept, doomed


KEEP_REASONS = {"session": "いま読んでいる会話が在る", "young": "印から 1 時間に満たない",
                "process": "プロセスが中のファイルを使う", "unreadable": "同じプラグインの印を読めない"}


def size_of(path):
    total = 0
    for top, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(top, f)).st_size
            except OSError:  # noqa: S110 大きさは人に見せる数だけに使う。消える途中のファイルは数えない
                pass
    return total


def remove(version):
    """版を消す。消したら大きさ（バイト）、消す前に印が消えた（Claude Code が入れ直した）か先に消えていたら None。"""
    if not (version / ORPHANED).exists():
        return None
    size = size_of(version)
    moved = version.with_name(f"{PRUNING}{version.name}-{os.getpid()}")
    try:
        os.rename(version, moved)
    except FileNotFoundError:
        return None   # 同じ時に回ったほかの片付けが先に消した
    shutil.rmtree(moved)
    return size


def leftovers(plugin, procs):
    """前の回に名前を替えたまま消し切れなかった版（名前の pid が生きていない物）。"""
    out = []
    for d in plugin.iterdir():
        m = re.match(rf"^{re.escape(PRUNING)}.*-(\d+)$", d.name)
        if m and d.is_dir() and not d.is_symlink() and int(m.group(1)) not in procs.starts:
            out.append(d)
    return out


def drop(version, leftover):
    """1 つの版を消し、消した大きさ（バイト）を返す。消す前に印が消えた・先に消えていたら None。"""
    if not leftover:
        return remove(version)
    size = size_of(version)
    shutil.rmtree(version)
    return size


def prune_plugin(name, plugin, procs, dry, now_ms):
    """1 つのプラグインのフォルダを片付ける。(消した数, 消した大きさ, 残した訳の並び, 失敗の行)。"""
    try:
        why, doomed = plan(plugin, procs, now_ms)
        rest = leftovers(plugin, procs)
    except OSError as e:
        return 0, 0, [], [line(name, f"{name}: {plugin} を読めなかった（{e}）", True)]
    gone, freed, bad = 0, 0, []
    for v in doomed + rest:
        try:
            size = size_of(v) if dry else drop(v, v in rest)
        except FileNotFoundError:  # noqa: S112 同じ時に回ったほかの片付けが先に消した（消したい結果と同じなので失敗に数えない）
            continue
        except OSError as e:
            bad.append(line(name, f"{name}: {v} を消せなかった（{e}）", True))
            continue
        if size is not None:
            gone, freed = gone + 1, freed + size
    return gone, freed, list(why.values()), bad


def prune_account(name, root, procs, dry, now_ms):
    if not root.is_dir():
        return []
    freed, gone, kept, out = 0, 0, {}, []
    try:
        plugins = [q for m in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
                   for q in sorted(p for p in m.iterdir() if p.is_dir() and not p.is_symlink())]
    except OSError as e:
        return [line(name, f"{name}: プラグインの置き場 {root} を読めなかった（{e}）", True)]
    for plugin in plugins:
        n, size, why, bad = prune_plugin(name, plugin, procs, dry, now_ms)
        gone, freed, out = gone + n, freed + size, out + bad
        for r in why:
            kept[r] = kept.get(r, 0) + 1
    detail = "・".join(f"{KEEP_REASONS[k]} {n}" for k, n in kept.items())
    verb = "消す（空打ちなので消していない）" if dry else "消した"
    text = (f"{name}: 使われていない古い版を {gone} 個{verb}（{freed / 1e6:.0f} MB）。"
            + (f"残した古い版 {sum(kept.values())} 個（{detail}）" if kept else "残した古い版は無い"))
    return [dict(line(name, text), removed=gone, freed=freed, kept=kept)] + out


def prune(accounts, dry, procs=None, now_ms=None, home=None):
    """配る先のアカウント [(名前, 設定のフォルダか None)] ごとに、使われていない古い版を消し、行の並びを返す。
    procs を渡さなければ /proc を読む（試験は偽物を渡す）。"""
    try:
        procs = procs or read_procs()
    except OSError as e:
        return [line(None, f"古い版の片付け: プロセスの一覧 /proc を読めなかった（{e}）", True)]
    if procs is None:
        return [dict(line(None, "古い版の片付け: 飛ばした（会話が使っている版をプロセスの一覧 /proc で確かめるので Linux だけで、"
                           "ほかの人のプロセスを隠す /proc でも確かめられない。"
                           "ここでは Claude Code が印から 14 日で消す）"), skipped=True)]
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    out = []
    for name, config_dir in accounts:
        out += prune_account(name, cache_root(config_dir, home), procs, dry, now_ms)
    return out
