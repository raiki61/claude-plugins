"""arsenal（Archon の上で AI のワークフローを動かすリポジトリ。URL はスキル skills/arsenal/SKILL.md）の起動スクリプトを、
認証を足した子として呼ぶ入口。スキル skills/arsenal/SKILL.md が打つ。

  run-python.sh arsenal.py where        arsenal の置き場を 1 行で出す（見つからなければ探した所を標準エラーに出して 1）
  run-python.sh arsenal.py <引数…>      bun <置き場>/engine/launch/arsenal.ts <引数…> を、認証を足した環境で起動し、終わりの値を返す

なぜ要るか: Claude Code は会話の Bash の子に CLAUDE_CODE_OAUTH_TOKEN を渡さず、arsenal は認証を決めない（呼んだ側の環境を
そのまま Archon に渡す）。会話から直に打つと「Credential preflight failed」で止まる（arsenal の skills/run-workflow/SKILL.md の 2）。
認証は会話の口（ports.chat の auth_env。中身はリポジトリの libs/claude-auth の写し）で足す。足した段の名前は標準エラーに出し、
トークンの値はどこにも出さない。

置き場は環境変数 ARSENAL_ROOT（arsenal の clone。Claude Code の settings.json の env に書けば会話の Bash に届く）だけで決める。
arsenal のプラグインの置き場は読まない: プラグインを有効にすると、そのスキル run-workflow が同じ頼み（「arsenal で、この変更をレビューして」）で
起動し、認証を足さない道が残る。会話から arsenal を呼ぶ入口は、スキル skills/arsenal の 1 つにする。
手順（ワークフローの選び方・待ち方・結果の読み方）はここに持たない。正本は arsenal の skills/run-workflow/SKILL.md。
"""

import os
import pathlib
import shutil
import subprocess
import sys

from ports import chat

ROOT_ENV = "ARSENAL_ROOT"
LAUNCH = pathlib.Path("engine", "launch", "arsenal.ts")


def _launchable(root):
    return (pathlib.Path(root) / LAUNCH).is_file()


def find_root(env):
    """(置き場, 見つからない訳)。見つからなければ置き場は None。"""
    named = os.path.expanduser(env.get(ROOT_ENV) or "")   # settings.json の env は ~ を展開しない
    if not named:
        return None, "環境変数 %s が無い（arsenal の clone の置き場を書く）" % ROOT_ENV
    if not _launchable(named):
        return None, "%s=%s に %s が無い" % (ROOT_ENV, named, LAUNCH.as_posix())
    return named, ""


def main(argv):
    root, why = find_root(os.environ)
    if root is None:
        sys.stderr.write("arsenal: 置き場が見つからない: %s。入れ方はスキル arsenal の手順 1\n" % why)
        return 1
    if argv == ["where"]:
        print(root)
        return 0
    bun = shutil.which("bun")
    if not bun:
        sys.stderr.write("arsenal: bun が PATH に無い。arsenal の README の入れ方を見て入れる\n")
        return 1
    env, note, added = chat.auth_env(os.environ)
    sys.stderr.write("arsenal: 認証の段 %s\n" % note)
    if not added:
        sys.stderr.write("arsenal: %s の認証を足せなかった。足し方はスキル arsenal の落とし穴\n" % chat.NAME)
    return subprocess.run([bun, str(pathlib.Path(root) / LAUNCH)] + argv, env=env).returncode


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):   # Windows の既定 cp1252 で日本語の出力が落ちないように
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
