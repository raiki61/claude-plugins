"""配るツール（scripts/spread-plugins.py）の部品が分け合う形: 外のコマンドの起動と、1 つの手の結果の行。"""

import subprocess

__all__ = ["run", "step"]


def run(argv, env=None):
    """外のコマンドを起動して待つ。(終了の値, 標準出力と標準エラーを繋いだ字)。部品には runner として渡し、試験は偽物に替える。"""
    p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def step(account, kind, text, failed):
    """1 つの手の結果。成否と種類はフィールドで持ち、text は人に見せるだけ（後で text を読んで分岐しない）。
    kind は marketplace-update・mend・list・offered・left・install・update・version・main・talk・reload・prune のどれか。
    left（入っているが clone の一覧に無いので update しなかった物）だけは、その id を id のフィールドに持つ。"""
    return {"account": account, "kind": kind, "text": text, "failed": failed}
