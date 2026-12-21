#!/usr/bin/env python3
"""ツールを使う前のフック（Bash。会社の形を持つ部署の会話だけ）: 部署が arsenal の deep-review か review-docs（1 回が重い、変更を丸ごと
見るワークフロー）を起動する前に、無駄になりやすい 3 つの形を見て、当たれば止めて訳と直し方を出す。

1. 持ち主への問いが閉じていない: その作業場から出した結果報告の、持ち主が担当者の未解決の質問のうち --settle されていない物が在る
   （roleopen.open_lines）。答えで直しが戻ることがある。2026-12-21、guided-resolver の PR #3333 で、持ち主に問いを返した後、答えを
   待たずに直してかけ直し、答えが出て直しの一部が戻った（commit 9df0194f6。タスク 121884 の足し）。
2. メインブランチを取り込んでいない: origin のメインブランチ（--input against=<ブランチ> なら、そのブランチ）の先端を origin に問い
   （git ls-remote。手元の ref は書かない）、それが部署の先頭の祖先でない。取り込む前の変更を見て、取り込めば消える指摘を出す（2026-12-21、PR #3338 の review-docs の 2 回目の 1 件）。
   GitHub のブランチの保護の "Require branches to be up to date before merging" と同じく、メインブランチの先端を含むことを求める。
3. 同じ変更に前の実行が在る: 先頭につながる同じワークフローの終わった実行（selfreview.find の形）が在る。2026-12-21 のかけ直し 7 回は
   どれも直すべき指摘を出した（前の指摘を直した変更に出た物が多い）ので止めきらず、何を直したかとかけ直す訳を 1 行書かせて記録にする。

通し方: 当たった形を承知で回す訳を 1 行、コマンドの頭の環境変数 REASON に書いて打ち直す（空の訳は通さない。黙って抜けられないように）。
見ない形: workflow run とワークフローの名前の間にオプションを置いた起動・役の無い場所（git の設定 company.role が無い場所。部署の作業場から切った一時の worktree は写った役で部署と見る）。2 と 3 は
ファイルを丸ごと見る起動（--input paths=…）では見ない。読めない物（arsenal・git・受信箱）は、その形を見ずに通す（確かめられないことで
レビューを減らさない）。origin に問えないときは手元の origin/<ブランチ> で見る。コマンドは打つ前の字で読み（shellread.py）、
起動の場所は会話の作業のフォルダか、同じ字の前の `cd <パス>`。見る commit は場所の HEAD で、作業ツリーを切る起動（--no-worktree の無い物）
だけ --from のブランチ（Archon が作業ツリーを切る起点。arsenal の docs/design.md の「起点は、指定が無ければベースブランチで、
`--from <ブランチ>` で替えられる」）。origin に問う git が認証を端末で問うて待ち続けないよう、git に端末で問わせない（GIT_TERMINAL_PROMPT=0。期限は足さない。
internals.md の決まり D5）。止める訳は、ほかのフック（selfreview_hook）と同じく、持ち主も画面で読むツールの出力として日本語で書く。フックの設定の if（Bash(* workflow run *)）で、ほかのコマンドでは
この台本を起動しない。フック自身の誤りは会話を止めずに stderr に 1 行出す。
"""

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gitx  # noqa: E402
import roleopen  # noqa: E402
import selfreview  # noqa: E402
import shellread  # noqa: E402
import wiring  # noqa: E402
from ports import chat  # noqa: E402

WORKFLOWS = ("deep-review", "review-docs")
REASON = "WORKS_DISPATCH_REVIEW_REASON"   # 止める形を承知で回す訳を書く環境変数


def launches(command, cwd):
    """コマンドの字のうち、WORKFLOWS を起動する arsenal のコマンドの並び。1 件は {"workflow", "place": 打つ場所,
    "from": 作業ツリーを切る起動の起点のブランチ（--from。--no-worktree なら None）, "against": --input against= の値, "paths": --input paths= を付けたか, "reason": REASON の値}。"""
    out, place = [], cwd
    for words in shellread.commands(command):
        at = shellread.command_at(words)
        if at is None:
            continue
        if shellread.name_of(words[at]) == "cd" and len(words) == at + 2 and "$" not in words[at + 1]:
            place = os.path.join(place, os.path.expanduser(words[at + 1]))
            continue
        run = next((i for i in range(at + 1, len(words) - 2) if words[i:i + 2] == ["workflow", "run"]
                    and words[i + 2] in WORKFLOWS and _launcher(words[i - 1])), None)
        if run is None:
            continue
        args = words[run + 3:]
        inputs = dict(v.split("=", 1) for v in _inputs(args) if "=" in v)
        reason = next((w.split("=", 1)[1] for w in words[:at] if w.startswith(REASON + "=")), None)
        start = None if "--no-worktree" in args else shellread.value(args, "--from")
        out.append({"workflow": words[run + 2], "place": place, "from": start,
                    "against": inputs.get("against", "").strip() or None, "paths": bool(inputs.get("paths", "").strip()),
                    "reason": (reason or "").strip() or None})
    return out


def _launcher(word):
    """workflow run の直前の語が、起動スクリプトか Archon そのものか（echo・grep などの引数に書いた字を起動と読まない）。"""
    return "/" in word or word.endswith((".ts", ".js", ".mjs")) or shellread.name_of(word) == "archon"


def _inputs(args):
    """起動の引数の --input の値（`--input k=v` と `--input=k=v`）の並び。"""
    return [args[i + 1] if w == "--input" else w[len("--input="):] for i, w in enumerate(args)
            if (w == "--input" and i + 1 < len(args)) or w.startswith("--input=")]


def _careful(what, read):
    """read() の値。arsenal・git・受信箱が読めない（どんな誤りでも）なら stderr に 1 行出して None（その形だけ見ずに、ほかの形は見る）。"""
    try:
        return read()
    except Exception as e:  # 1 つの形が読めないことで、ほかの形の確かめを落とさない
        print(f"works-dispatch: {what}を確かめられないので、その形では止めていない（{e}）", file=sys.stderr)
        return None


def _questions(place, attrs, questions):
    lines, more = _careful("持ち主への問い", lambda: questions(place, attrs)) or ([], 0)
    if not lines:
        return []
    return ["- 持ち主への問いがまだ閉じていない（答えで直しが戻ることがある）。問いの答えを待つ。問いに当たらない所だけで回すなら、"
            "その訳を書いて打ち直す:"] + [f"  {x}" for x in lines] + ([f"  - ほかに古い問いが {more} 件"] if more else [])


def _behind(launch, place, head, g):
    branch = launch["against"] or _careful("メインブランチの名前", lambda: g.default_branch(place))
    if not branch:
        return [], None
    base = f"origin/{branch}"
    tip = _careful(f"origin の {branch} の先端", lambda: g.remote_rev(place, branch)) or g.rev(place, base)
    if not tip or g.is_ancestor(place, tip, head):   # 手元に無い先端は、部署の先頭も含まない（祖先でないと読む）
        return [], base
    return [f"- {base} を取り込んでいない（origin の先端 {tip[:12]} が部署の先頭 {head[:12]} の祖先でない）。取り込む前の変更を見ると、"
            f"取り込めば消える指摘が出る。git fetch origin の後、git merge {base} か git rebase {base} で取り込んでから回す"], base


def _again(launch, place, base, head, ports, g):
    wf = launch["workflow"]
    found = _careful("前の実行", lambda: selfreview.find(place, base, head, ports.review_runs(place), g, workflow=wf))
    if not found:
        return []
    return [f"- 同じ変更に前の実行が在る: {selfreview.found_text(found, head, wf)}。前の指摘を直した変更に新しい穴が出ることがあるので"
            "丸ごとかけ直してよいが、何を直したかとかけ直す訳を書く。軽い確かめで足りるなら、組み込みの /code-review を前の実行が見た "
            f"commit からの差分（git diff {found['reviewed'][:12]}）にかけ、手元の試験と lint を回す"] + (
        [f"  費用の目安: {selfreview.COST}"] if wf == selfreview.WORKFLOW else [])


def _problems(launch, place, attrs, ports, g, questions):
    out = _questions(place, attrs, questions)
    if launch["paths"]:
        return out
    head = g.rev(place, launch["from"] or "HEAD")
    if not head:
        return out
    behind, base = _behind(launch, place, head, g)
    return out + behind + (_again(launch, place, base, head, ports, g) if base else [])


def verdict(payload, ports=None, g=gitx, questions=roleopen.open_lines):
    """止める訳（会話に見せる文）。止めなければ None。"""
    cwd = payload.get("cwd") or os.getcwd()
    for launch in launches(chat.tool_command(payload), cwd):
        place = g.toplevel(launch["place"])
        attrs = g.worktree_attrs(place, copies=True) if place else {}
        if not attrs.get("role") or launch["reason"]:
            continue
        found = _problems(launch, place, attrs, ports or wiring.Ports(), g, questions)
        if found:
            return "\n".join([f"works-dispatch: {launch['workflow']} の起動を止めた（無駄になりやすい形に当たった）"] + found + [
                f"- 承知で回すとき: workflow run を打つコマンド自身の頭（&& や ; で分けた後ろ側）に {REASON}='<訳を 1 行>' を付けて"
                "打ち直し、訳を結果報告にも書く"])
    return None


def main(stdin=sys.stdin):
    return chat.pre_tool_hook(verdict, "レビューの起動のフック", stdin)


if __name__ == "__main__":
    os.environ["GIT_TERMINAL_PROMPT"] = "0"   # origin に問う git（ls-remote）が認証を端末で問うて待たないように
    for _s in (sys.stdin, sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の入出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main())
