"""coldread のローカルの文書の試験(coldread-docs-*-case.py・coldread-dispatch-send-case.py)が共有する作業の置き場。

置き場を 1 つ作り、その中だけを見る環境でゲートを子のプロセスとして起動する。会話の環境(COLDREAD_* など)を子に継がせないことと、
読み手を代役に差し替えることを、ここ 1 か所で決める。"""
import json
import os
import pathlib
import shlex
import subprocess
import sys
from collections.abc import Mapping

__all__ = ["Bench", "NO_READER", "Payload"]

NO_READER = "cat >/dev/null; exit 1"   # 読み手の代役。読み手を走らせない試験に渡し、走れば読めなかった回になる
Payload = Mapping[str, object]   # フックの入力（標準入力の JSON）
GIT_USER = (("user.email", "t@example.com"), ("user.name", "t"))


class Bench:
    """root のゲートを work の中で起動する置き場。drop は、COLDREAD_* に加えて子に継がせない環境変数の名前の頭。reader は、
    run などで読み手を渡さないときの代役(無ければ代役を渡さない)。outside_tmp なら、一時の置き場のルートを別の所に向ける
    (work は一時フォルダの下に在るので、向けないと git の外の文書が一時の物として読まれない)。"""

    def __init__(self, root: str | pathlib.Path, work: str | pathlib.Path, *, drop: tuple[str, ...] = (), reader: str | None = None, outside_tmp: bool = True) -> None:
        self.root, self.work = pathlib.Path(root), pathlib.Path(work)
        self.gate = self.root / "gates/hooks/coldread-gate.py"
        self.cfg, self.calls, self.repo = self.work / "cfg", self.work / "calls", self.work / "repo"
        self.state = self.cfg / "coldread-gate/docs"   # ゲートが文書の待ちの一覧と控えを置く所
        self._drop, self._reader, self._outside_tmp = ("COLDREAD_", *drop), reader, outside_tmp
        self.work.mkdir(parents=True)

    def env(self, reader: str | None = None, **more: str) -> dict[str, str]:
        """子に渡す環境。more は最後に足す。"""
        e = {k: v for k, v in os.environ.items() if not k.startswith(self._drop)}
        e["CLAUDE_CONFIG_DIR"] = str(self.cfg)
        if self._outside_tmp:
            e["COLDREAD_TMP_DIRS"] = str(self.work / "tmp-root")
        if reader := reader or self._reader:
            e["COLDREAD_READER_CMD"] = reader
        return dict(e, **more)

    def raw(self, mode: str, payload: Payload, reader: str | None = None, script: pathlib.Path | None = None, **more: str) -> subprocess.CompletedProcess[bytes]:
        """フックを 1 回起動し、終わったプロセス(CompletedProcess)を返す。mode が空なら引数なし(投稿のゲートの口)。"""
        return subprocess.run([sys.executable, str(script or self.gate), *([mode] if mode else [])],
                              input=json.dumps(payload).encode("utf-8"), capture_output=True, env=self.env(reader, **more), timeout=60)

    def run(self, mode: str, payload: Payload, reader: str | None = None, script: pathlib.Path | None = None, **more: str) -> str:
        """フックを 1 回起動し、標準出力を返す。終わりの値が 0 でなければ落とす。"""
        r = self.raw(mode, payload, reader, script, **more)
        assert r.returncode == 0, (mode, r.returncode, r.stderr.decode("utf-8", "replace"))
        return r.stdout.decode("utf-8")

    def command(self, *args: str, cwd: pathlib.Path, reader: str | None = None, **more: str) -> tuple[int, str]:
        """手で打つコマンド(branch-check・read)を cwd で起動し、(終わりの値, 標準出力)を返す。"""
        r = subprocess.run([sys.executable, str(self.gate), *args], cwd=str(cwd), capture_output=True, env=self.env(reader, **more), timeout=120)
        return r.returncode, r.stdout.decode("utf-8")

    def git(self, *args: str, cwd: pathlib.Path | None = None, check: bool = True) -> str:
        """cwd(無ければ repo)で git を打ち、標準出力を返す(前後の空白は外す)。"""
        r = subprocess.run(["git", "-C", str(cwd or self.repo), *args], check=check, capture_output=True)
        return r.stdout.decode("utf-8").strip()

    def git_init(self, *options: str, cwd: pathlib.Path | None = None) -> None:
        """cwd(無ければ repo)に git のリポジトリを作り、commit する人を決める。"""
        self.git("init", "-q", *options, cwd=cwd)
        for key, value in GIT_USER:
            self.git("config", key, value, cwd=cwd)

    def pending(self, role: str) -> list[str]:
        """役(<session> か <session>.<agent>)の待ちの一覧のパス。同じパスは 1 つにする。無ければ []。"""
        f = self.state / (role + ".pending")
        return sorted(set(f.read_text(encoding="utf-8").split())) if f.exists() else []

    def replying(self, *findings: str) -> str:
        """読み手の代役。受けた依頼文を calls/ に <回の番号>.txt で残し、決まった答え(coldread-reply.py の引数。無ければ指摘なし)を返す。
        番号は残した数で付けるので、読み手が並んで走る試験には keeping を使う。"""
        return ('n=$(ls "%s" | wc -l | tr -d " "); cat > "%s/$n.txt"; "$CR_PY" "$CR_REPLY_PY" %s'
                % (self.calls, self.calls, " ".join(shlex.quote(f) for f in findings)))

    def keeping(self) -> str:
        """読み手の代役。受けた依頼文を calls/ に 1 本ずつ残し、指摘なしを返す(並んで走っても、同じ名前に書かない)。"""
        return 'f=$(mktemp "%s/c.XXXXXX") && cat > "$f"; "$CR_PY" "$CR_REPLY_PY"' % self.calls.as_posix()
