"""1 つのアカウント（設定のフォルダ）の marketplace とプラグインを更新する、配るツール（scripts/spread-plugins.py のすること 1）の部品。

使う口は `Account(名前, marketplace の名前, 環境変数, runner).spread(空打ちか, 入れないプラグイン)`。入った版が main と同じかは見ない
（全アカウントに配った後に spread_versions.py が照合する）。
"""

import dataclasses
import json
import os
import pathlib
import typing
from collections.abc import Collection, Iterable, Mapping

import spread_steps
from spread_steps import Step

__all__ = ["Account", "Copy", "claude_env"]


def claude_env(config_dir: str | None, env: Mapping[str, str] = os.environ) -> dict[str, str]:
    """設定のフォルダ（None なら既定）で Claude Code を起動する環境変数。"""
    out = {k: v for k, v in env.items() if k != "CLAUDE_CONFIG_DIR"}
    if config_dir:
        out["CLAUDE_CONFIG_DIR"] = os.path.expanduser(config_dir)
    return out


Installed = dict[str, tuple[str | None, str | None]]   # 入っているプラグイン {id: (入った場所, 版)}
Fired = tuple[str, str]                                 # 0 で終わったコマンド (install か update, id)


class Copy(typing.NamedTuple):
    """入れたか更新して、写しが揃っていると確かめたプラグイン。"""
    account: str
    id: str
    version: str | None
    verb: str              # 打ったコマンド（install か update）


@dataclasses.dataclass(frozen=True)
class Account:
    name: str
    market: str            # このリポジトリの marketplace の名前
    env: Mapping[str, str] # Claude Code を起動する環境変数（claude_env）
    runner: spread_steps.Runner = spread_steps.run

    def claude(self, *argv: str) -> tuple[int, str]:
        """このアカウントで `claude plugin <argv>` を打つ。(終了の値, 出力)。"""
        return self.runner(["claude", "plugin", *argv], self.env)

    def step(self, kind: str, text: str, failed: bool) -> Step:
        """このアカウントの手の結果。text の頭にアカウントの名前を付ける。"""
        return spread_steps.step(self.name, kind, f"{self.name}: {text}", failed)

    def spread(self, dry: bool, keep_out: Collection[str] = ()) -> tuple[list[Step], list[Copy]]:
        """このアカウントの marketplace とプラグインを更新し、marketplace に載っているのに入っていない物（keep_out の名前を除く）を
        入れる。(step の並び, 写しの揃った Copy の並び)。版は spread_versions.check が照合する。"""
        steps = [self._update_marketplace(dry)] + self._mend_clone(dry)
        ids, err = self._installed_ids()
        if err:
            # 入っている物を読めないときに入れると、全部を入れ直してしまうので、読めたときだけ入れる
            steps.append(self.step("list", err, True))
            installs: list[str] = []
            gone: set[str] = set()
        else:
            got, installs, gone = self._plan_installs(ids, keep_out)
            steps += got
        done: list[Fired] = []
        for verb, targets in (("install", installs), ("update", sorted(set(ids) - gone))):
            got, ok = self._fire(verb, targets, dry)
            steps += got
            done += ok
        got, whole = self._check_copies(done)
        return steps + got, whole

    def _update_marketplace(self, dry: bool) -> Step:
        """`claude plugin marketplace update` を打つ（落ちたら 1 回だけ打ち直す）。step の 1 つ。"""
        argv = ("marketplace", "update", self.market)
        line = f"claude plugin {' '.join(argv)}"
        if dry:
            return self.step("marketplace-update", f"{line}（空打ち）", False)
        code, out = self.claude(*argv)
        if code != 0:
            # 同じ設定のフォルダの別の会話が同じ時に marketplace を取り直すと、clone の置き場（<名前>..clone）がぶつかって
            # 落ちる（shallow.lock が在る・index を書けない。2026-10-17 に main で実測し、打ち直すと通った）。1 回だけ打ち直す
            code, out = self.claude(*argv)
        return self.step("marketplace-update", f"{line} " + ("済" if code == 0 else f"失敗（{out.strip()[:200]}）"),
                         code != 0)

    def _clone_location(self) -> str | None:
        """その設定のフォルダの marketplace の clone の置き場（読めなければ None）。"""
        code, out = self.claude("marketplace", "list", "--json")
        try:
            loc = next((m.get("installLocation") for m in json.loads(out) if isinstance(m, dict) and m.get("name") == self.market),
                       None) if code == 0 else None
        except (ValueError, TypeError):
            return None
        return loc if isinstance(loc, str) and loc else None

    def _mend_clone(self, dry: bool) -> list[Step]:
        """その設定のフォルダの marketplace の clone で、作業ツリーから消えた tracked のファイルを index から戻す。step の並び。
        clone のやり直しが途中で切れると、作業ツリーが欠けたまま marketplace update は済になり、その後の plugin update は
        欠けた写しを入れるか（plugin.json の無い写しは版でなく commit の名前の版で入る）「destination is empty after copy」で
        失敗する（2026-10-17 に p2 で実測）。marketplace update は欠けを戻さないので、ここで戻す。clone の置き場そのものが
        無いときは戻さずに進む（plugin.json の無い写しと main より古い版は、入った写しの検査と版の照合が失敗に数える）。"""
        loc = self._clone_location()
        if not loc:
            return []   # 戻せないときも、入った写しの検査（_check_copies）が欠けを失敗に数える
        code, out = self.runner(["git", "-C", loc, "ls-files", "--deleted"])
        if code != 0 and not pathlib.Path(loc).is_dir():
            # 同じ設定のフォルダの別の会話が marketplace を取り直している間は、clone の置き場がいったん消える（2026-10-19 に p1 で実測。
            # 後で見ると取り直した clone が在った）。確かめる物が無いので失敗に数えず、入った写しの plugin.json と版の検査に任せる
            return [self.step("mend", "marketplace の clone が無いので欠けを確かめずに進む（別の会話が取り直している間か）", False)]
        if code != 0:
            return [self.step("mend", f"marketplace の clone の欠けを確かめられない 失敗（{out.strip()[:200]}）", True)]
        gone = out.splitlines()
        if not gone:
            return []
        what = f"marketplace の clone の作業ツリーに {len(gone)} 個のファイルが無いので戻す"
        if dry:
            return [self.step("mend", what + "（空打ち）", False)]
        code, out = self.runner(["git", "-C", loc, "checkout", "--", "."])
        return [self.step("mend", what + (" 済" if code == 0 else f" 失敗（{out.strip()[:200]}）"), code != 0)]

    def offered(self) -> tuple[list[str], Step | None]:
        """(marketplace の clone に載っているプラグインの名前の並び, step か None)。clone の置き場が無いとき
        （別の会話が取り直している間。_mend_clone と同じ）は失敗でない offered の step にし、配った後に main の一覧と照合する（spread_versions.reconcile）。
        載っている物の形が違えば失敗に数える（黙って入れずに「配った」と出さない）。"""
        loc = self._clone_location()
        if not loc:
            # 置き場を読めないのは marketplace list が落ちたか形が変わったときで、取り直しの間（置き場は返るが無い）と違う。
            # 失敗に数えないと、入れていない物を後で見る口が無く「配った」と出る（_mend_clone の側は入った写しの検査が拾う）
            return [], self.step("install", "marketplace の clone の置き場を読めない 失敗（claude plugin marketplace list --json）", True)
        code, out = self.runner(["git", "-C", loc, "show", "HEAD:.claude-plugin/marketplace.json"])
        if code != 0:
            if not pathlib.Path(loc).is_dir():
                return [], self.step("offered", "marketplace の clone が無いので、入っていないプラグインを確かめずに進む（別の会話が取り直している間か）", False)
            return [], self.step("install", f"marketplace の clone の一覧を読めない 失敗（{out.strip()[:200]}）", True)
        try:
            names = [p["name"] for p in json.loads(out).get("plugins")]
            if not all(isinstance(n, str) for n in names):
                raise TypeError("name が文字列でない")
            if not names:
                # 空の一覧で入っている物を全部「外れた」と見て、何も update せずに「配った」と出さない
                raise ValueError("plugins が空")
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            return [], self.step("install", f"marketplace の clone の一覧の形が違う 失敗（{type(e).__name__}: {e}）", True)
        return names, None

    def _installed_ids(self) -> tuple[Installed, str | None]:
        """(入っているこの marketplace のプラグインの {id: (入った場所, 版)}, 読めなかったときの訳か None)。user の scope の物だけ。"""
        code, out = self.claude("list", "--json")
        try:
            got = json.loads(out) if code == 0 else None
        except ValueError:
            got = None
        if not isinstance(got, list):
            return {}, f"入っているプラグインを読めない（{out.strip()[:200]}）"
        # 使うフィールドが消えた・名前が変わったときに、何も更新せず「配った」と出さない（Claude Code の版で形が変わりうる）
        # scope が消えたときに全部を user と見て、project の scope の物まで更新しない
        shapeless = [p for p in got if not (isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("scope"), str))]
        if shapeless:
            return {}, f"claude plugin list --json の {len(shapeless)} 件に id か scope が無い（形が変わったか: {json.dumps(shapeless[0], ensure_ascii=False)[:200]}）"
        ids = {p["id"]: (p.get("installPath"), p.get("version")) for p in got if p["id"].endswith("@" + self.market)
               and p["scope"] == "user"}
        if not ids:
            # 配る先のアカウントには、この marketplace のプラグインが入っているはず。0 件は形の変化か、入れ損ねたアカウント
            return {}, f"この marketplace（{self.market}）のプラグインが user の scope に 1 つも無い（claude plugin list --json の id・scope の形が変わったか、入っていない）"
        return ids, None

    def _plan_installs(self, ids: Installed, keep_out: Collection[str]) -> tuple[list[Step], list[str], set[str]]:
        """入っている物（ids）を読めた後に、入れる物と update しない物を決める。(step の並び, 入れる id の並び, 外れた id の集まり)。"""
        names, line = self.offered()
        if line:
            # 確かめずに進んだ（失敗でない）行は offered の種類にし、配った後に main の一覧で入っていない物を照合する
            return [line], [], set()
        # marketplace から外したプラグイン（一覧に無い物）は update すると「Plugin not found」で落ちる（2026-12-06 に
        # graphloops を外した後、全アカウントで実測）。外した物は marketplace.json の renames に null で載せ、Claude Code が
        # 次の会話の始まりに設定から外す（https://code.claude.com/docs/en/plugins/host-marketplace.md#migrate-users-with-a-renames-map ）。
        # ここでは update も uninstall もせず、外れたことを失敗でない行で出す。一覧を読めなかった回は全部を update する
        gone = {i for i in ids if i.rsplit("@", 1)[0] not in names}
        # 入っている物には違いないので、id を持たせて reconcile の照合で入った物に数える（数えないと、更新の落ちた clone に
        # 無いだけで main に在る物を「入っていない」と失敗に数える。CI の run 47600938709 で落ちた）
        steps: list[Step] = [{**self.step("left", f"{i} は marketplace の一覧から外れたので update しない", False), "id": i}
                             for i in sorted(gone)]
        return steps, sorted({f"{n}@{self.market}" for n in names if n not in keep_out and f"{n}@{self.market}" not in ids}), gone

    def _fire(self, verb: str, targets: Iterable[str], dry: bool) -> tuple[list[Step], list[Fired]]:
        """targets の id ごとに `claude plugin <verb>`（install か update）を打つ。(step の並び〔空打ちと失敗〕, 0 で終わった [(verb, id)])。"""
        steps: list[Step] = []
        done: list[Fired] = []
        for i in targets:
            line = f"claude plugin {verb} {i}"
            if dry:
                steps.append(self.step(verb, f"{line}（空打ち）", False))
                continue
            code, out = self.claude(verb, i)
            if code != 0:
                steps.append(self.step(verb, f"{line} 失敗（{out.strip()[:200]}）", True))
            else:
                done.append((verb, i))
        return steps, done

    def _check_copies(self, done: Collection[Fired]) -> tuple[list[Step], list[Copy]]:
        """0 で終わった install・update の入った写しを確かめる。(step の並び, 写しの揃った Copy の並び)。
        入った写しに .claude-plugin/plugin.json が無ければ失敗に数える（欠けた写しを済と数えない）。"""
        if not done:
            return [], []
        after, err = self._installed_ids()
        steps: list[Step] = []
        whole: list[Copy] = []
        for verb, i in done:
            head = f"claude plugin {verb} {i} "
            where, version = after.get(i, (None, None))
            if err:
                steps.append(self.step(verb, head + f"失敗（入った写しを確かめられない: {self.name}: {err}）", True))
            elif not where or not (pathlib.Path(where) / ".claude-plugin" / "plugin.json").is_file():
                steps.append(self.step(verb, head + f"失敗（入った写しに .claude-plugin/plugin.json が無い: {where}）", True))
            else:
                whole.append(Copy(self.name, i, version, verb))
        return steps, whole
