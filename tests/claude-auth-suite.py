"""共通の認証の部品 libs/claude-auth/claude_auth.py のうち、アカウントの OAuth トークンを探す口（account_token）の試験。
Keychain（security）と資格情報のファイルは偽物にする。

アカウントの持ち方は人で違う。次の 3 つを同じ口で扱う。
- `claude` をそのまま使う人: Claude Code 自身が Keychain の項目（値は JSON）か、設定のフォルダの .credentials.json に置く
- 設定のフォルダを分け、自分で Keychain に項目を作る人: 項目の値はトークンそのもの
- 項目の名前を自分で決めている人: 設定で名前を渡す
"""

import datetime
import json
import pathlib
import subprocess
import sys
import tempfile
import typing
import unittest
from collections.abc import Mapping

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "libs" / "claude-auth"))
import claude_auth  # noqa: E402

TOK = "sk-ant-oat01-" + "x" * 20


class Keychain:
    """security find-generic-password -s <名> -w の偽物。items: {サービス名: 値}。asked は問われたサービス名の並び"""

    def __init__(self, items: Mapping[str, str]) -> None:
        self.items = items
        self.asked: list[str] = []

    def __call__(self, args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        svc = args[args.index("-s") + 1]
        self.asked.append(svc)
        val = self.items.get(svc)
        return subprocess.CompletedProcess(args, 0 if val else 44, stdout=(val or ""), stderr="")


class ConfigDir(unittest.TestCase):
    def test_default_folder_is_under_the_given_home(self) -> None:
        # 渡した環境の HOME を使う（account_token と同じ）。呼ぶ側が別の利用者や試験の家を渡せる
        self.assertEqual(claude_auth.config_dir({"HOME": "/h"}), str(pathlib.Path("/h", ".claude")))
        self.assertEqual(claude_auth.config_dir({"HOME": "/h", "CLAUDE_CONFIG_DIR": "/x"}), "/x")


class AccountToken(unittest.TestCase):
    def test_named_item_comes_first(self) -> None:
        run = Keychain({"my-item": TOK})
        self.assertEqual(claude_auth.account_token("/h/.claude-a", {}, "my-item", "darwin", run), (TOK, "keychain(my-item)"))

    def test_item_named_from_the_folder(self) -> None:
        run = Keychain({"claude-code-oauth-p1": TOK})
        tok, note = claude_auth.account_token("/h/.claude-p1", {}, None, "darwin", run)
        self.assertEqual((tok, note), (TOK, "keychain(claude-code-oauth-p1)"))

    def test_claude_codes_own_item_holds_json(self) -> None:
        login = json.dumps({"claudeAiOauth": {"accessToken": TOK, "refreshToken": "r"}})
        # 名は Claude Code の決め方（CLAUDE_CONFIG_DIR の値の sha256 の頭 8 桁を足す）で外から書く。claude_code_items で
        # 求めると、名の決め方を誤っても試験が同じ誤りを写して緑になる（タスク 900eef の点検）
        own = "Claude Code-credentials-ba563974"   # sha256("/h/.claude-w") の頭 8 桁
        run = Keychain({own: login})
        tok, note = claude_auth.account_token("/h/.claude-w", {}, None, "darwin", run)
        self.assertEqual((tok, note), (TOK, f"keychain({own})"))

    def test_default_folder_uses_the_plain_item(self) -> None:
        # CLAUDE_CONFIG_DIR を入れずに起動する claude は、名前に足し書きの無い項目を使う
        self.assertEqual(claude_auth.claude_code_items(None), ["Claude Code-credentials"])
        # 既定のフォルダを名指したときだけ、足し書きの無い項目も試す
        self.assertEqual(claude_auth.claude_code_items("/h/.claude", home="/h")[1:], ["Claude Code-credentials"])

    def test_other_folder_never_falls_back_to_the_default_accounts_item(self) -> None:
        # 足し書きの無い項目は既定のアカウントの物。別のフォルダのアカウントがそれを読むと、別のアカウントの鍵で動く
        items = claude_auth.claude_code_items("/h/.claude-x", home="/h")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].startswith("Claude Code-credentials-"))
        login = json.dumps({"claudeAiOauth": {"accessToken": TOK}})
        tok, note = claude_auth.account_token("/h/.claude-x", {"HOME": "/h"}, None, "darwin",
                                              Keychain({"Claude Code-credentials": login}))
        self.assertIsNone(tok)

    def test_credentials_file_when_there_is_no_keychain(self) -> None:
        d = pathlib.Path(tempfile.mkdtemp())
        (d / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": TOK}}))
        tok, note = claude_auth.account_token(str(d), {}, None, "linux", Keychain({}))
        self.assertEqual((tok, note), (TOK, "file(.credentials.json)"))

    def test_malformed_credentials_file_is_named_not_dropped(self) -> None:
        # 形の違う値は渡さないが、捨てたことは探した所の並びに出す（無いのと同じに見せない）
        d = pathlib.Path(tempfile.mkdtemp())
        (d / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "sk-ant-other-x"}}))
        tok, note = claude_auth.account_token(str(d), {}, None, "linux", Keychain({}))
        self.assertIsNone(tok)
        self.assertIn(".credentials.json:file-malformed", note)
        (d / ".credentials.json").write_text("{}")   # 在るのにトークンが無い物も、無いのと同じに見せない
        self.assertIn(":file-malformed", claude_auth.account_token(str(d), {}, None, "linux", Keychain({}))[1])
        (d / ".credentials.json").write_text("not json")
        self.assertIn(":file-malformed", claude_auth.account_token(str(d), {}, None, "linux", Keychain({}))[1])
        e = pathlib.Path(tempfile.mkdtemp())
        self.assertIn(":file-miss", claude_auth.account_token(str(e), {}, None, "linux", Keychain({}))[1])

    def test_nothing_found_names_where_it_looked(self) -> None:
        tok, note = claude_auth.account_token("/nowhere/.claude-z", {}, None, "darwin", Keychain({}))
        self.assertIsNone(tok)
        self.assertIn("claude-code-oauth-z", note)
        self.assertIn("Claude Code-credentials", note)


class Helper:
    """利用者の窓口（CLAUDE_TOKEN_HELPER）の偽物。values: {設定のフォルダ: 出す値}。security の問いが来たら赤にする。asked は起動された引数の並び"""

    def __init__(self, values: Mapping[str, str], code: int = 0) -> None:
        self.values, self.code = values, code
        self.asked: list[list[str]] = []

    def __call__(self, args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        assert args[0] == "/bin/tok", "窓口でない物を起動した: %r" % (args,)
        self.asked.append(args)
        val = self.values.get(args[1], "")
        return subprocess.CompletedProcess(args, self.code if val else 1, stdout=val, stderr="")


HELPER = {"CLAUDE_TOKEN_HELPER": "/bin/tok"}


class TokenHelper(unittest.TestCase):
    """鍵の置き場を利用者の側の 1 か所（窓口）だけが知る人の口。窓口には設定のフォルダだけを渡し、トークンを受け取る"""

    def test_helper_gets_the_folder_and_its_token_is_used_on_any_os(self) -> None:
        for platform in ("linux", "darwin", "win32"):
            run = Helper({"/h/.claude-p2": TOK + "\n"})
            self.assertEqual(claude_auth.account_token("/h/.claude-p2", HELPER, None, platform, run), (TOK, "helper"))
            self.assertEqual(run.asked, [["/bin/tok", "/h/.claude-p2"]])

    def test_default_account_passes_the_default_folder(self) -> None:
        # 既定のフォルダは pathlib で組むので、Windows では区切りが \ になる。偽物の鍵も同じ組み方にする
        folder = str(pathlib.Path("/h", ".claude"))
        run = Helper({folder: TOK})
        self.assertEqual(claude_auth.account_token(None, dict(HELPER, HOME="/h"), None, "linux", run)[0], TOK)
        self.assertEqual(run.asked[0][1], folder)

    def test_empty_or_failing_helper_falls_back_and_says_so(self) -> None:
        d = pathlib.Path(tempfile.mkdtemp())
        (d / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": TOK}}))
        self.assertEqual(claude_auth.account_token(str(d), HELPER, None, "linux", Helper({})),
                         (TOK, "file(.credentials.json)"))
        tok, note = claude_auth.account_token("/nowhere/.claude-z", HELPER, None, "linux", Helper({}))
        self.assertIsNone(tok)
        self.assertIn("helper-miss", note)

    def test_malformed_value_is_not_passed_and_not_shown(self) -> None:
        tok, note = claude_auth.account_token("/h/.claude-p2", HELPER, None, "linux", Helper({"/h/.claude-p2": "oops-secret"}))
        self.assertIsNone(tok)
        self.assertIn("helper-malformed", note)
        self.assertNotIn("oops-secret", note)

    def test_helper_that_cannot_start_falls_back(self) -> None:
        def boom(args: list[str], **kw: object) -> typing.NoReturn:
            raise FileNotFoundError(args[0])
        tok, note = claude_auth.account_token("/h/.claude-p2", HELPER, None, "linux", boom)
        self.assertIsNone(tok)
        self.assertIn("helper-error(FileNotFoundError)", note)

    def test_named_keychain_item_wins_over_the_helper(self) -> None:
        # 呼ぶ側が項目を名指したら、その項目を読む（窓口には頼まない）
        run = Keychain({"my-item": TOK})
        self.assertEqual(claude_auth.account_token("/h/.claude-a", HELPER, "my-item", "darwin", run), (TOK, "keychain(my-item)"))

    def test_auth_env_adds_the_helpers_token(self) -> None:
        out, note = claude_auth.auth_env(dict(HELPER, CLAUDE_CONFIG_DIR="/h/.claude-p2"), "linux",
                                         Helper({"/h/.claude-p2": TOK}))
        self.assertEqual((out["CLAUDE_CODE_OAUTH_TOKEN"], note), (TOK, "helper"))
        self.assertTrue(claude_auth.added(note))

    def test_auth_env_keeps_the_inherited_route(self) -> None:
        env = dict(HELPER, CLAUDE_CONFIG_DIR="/h/.claude-p2", ANTHROPIC_API_KEY="k")
        out, note = claude_auth.auth_env(env, "linux", Helper({"/h/.claude-p2": TOK}))
        self.assertEqual(note, "inherited(ANTHROPIC_API_KEY)")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", out)

    def test_auth_env_keeps_the_foundry_route(self) -> None:
        # Microsoft Foundry の旗（https://code.claude.com/docs/en/microsoft-foundry）が立っていれば、窓口のトークンを足さない
        env = dict(HELPER, CLAUDE_CONFIG_DIR="/h/.claude-p2", CLAUDE_CODE_USE_FOUNDRY="1")
        out, note = claude_auth.auth_env(env, "linux", Helper({"/h/.claude-p2": TOK}))
        self.assertEqual(note, "inherited(CLAUDE_CODE_USE_FOUNDRY)")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", out)

    def test_auth_env_ignores_a_foundry_flag_that_is_off(self) -> None:
        # 旗が「使わない」の値なら、Bedrock・Vertex と同じく経路が無いとみなして窓口のトークンを足す。
        # 値の表は試験の側に持つ（被検査の OFF から回すと、OFF から値が落ちても残りだけを回して緑のまま）
        for off in ("", "0", "false", "False", "no"):
            env = dict(HELPER, CLAUDE_CONFIG_DIR="/h/.claude-p2", CLAUDE_CODE_USE_FOUNDRY=off)
            out, note = claude_auth.auth_env(env, "linux", Helper({"/h/.claude-p2": TOK}))
            self.assertEqual((out.get("CLAUDE_CODE_OAUTH_TOKEN"), note), (TOK, "helper"), off)

    def test_auth_env_without_helper_is_unchanged(self) -> None:
        self.assertEqual(claude_auth.auth_env({"CLAUDE_CONFIG_DIR": "/h/.claude-p2"}, "linux", Helper({}))[1], "none")


# security find-generic-password -s <名>（-w なし）の実物の出力の形（2026-10-19 に macOS 26 で採った。値は替えてある）
ATTRS = """keychain: "/h/Library/Keychains/login.keychain-db"
version: 512
class: "genp"
attributes:
    "acct"<blob>="x"
    "cdat"<timedate>=0x32303236303931373030353934345A00  "20260917005944Z\\000"
    "mdat"<timedate>=0x32303236303931373030353934345A00  "20260917005944Z\\000"
    "svce"<blob>="claude-code-oauth-p3"
"""


class Attributes:
    """security find-generic-password（-w 無し）の偽物。text: 出す属性。asked は起動された引数の並び"""

    def __init__(self, text: str, code: int = 0) -> None:
        self.text, self.code = text, code
        self.asked: list[list[str]] = []

    def __call__(self, args: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        self.asked.append(args)
        return subprocess.CompletedProcess(args, self.code, stdout=self.text, stderr="")


def expiry_note(asked: Attributes, now: datetime.datetime) -> str:
    """切れる見込みの知らせ。無ければ「」"""
    return claude_auth.expiry_note("s", asked, now) or ""


def day(y: int, m: int, d: int) -> datetime.datetime:
    """その日の UTC の 12 時（ATTRS の書き換えた時刻 00:59 から、日の数が日付の差と同じになる時刻）"""
    return datetime.datetime(y, m, d, 12, tzinfo=datetime.timezone.utc)


class Expiry(unittest.TestCase):
    def test_age_is_counted_from_the_last_write_without_reading_the_token(self) -> None:
        run = Attributes(ATTRS)
        self.assertEqual(claude_auth.keychain_age_days("claude-code-oauth-p3", run, day(2026, 10, 19)), 32)
        self.assertNotIn("-w", run.asked[0])   # 値（トークン）は読まない

    def test_missing_or_unreadable_item_has_no_age(self) -> None:
        self.assertIsNone(claude_auth.keychain_age_days("x", Attributes("", 44)))
        self.assertIsNone(claude_auth.keychain_age_days("x", Attributes("attributes:\n")))

        def boom(args: list[str], **kw: object) -> typing.NoReturn:
            raise FileNotFoundError("security")
        self.assertIsNone(claude_auth.keychain_age_days("x", boom))

    def test_note_starts_before_the_one_year_lifetime_ends(self) -> None:
        self.assertIsNone(claude_auth.expiry_note("s", Attributes(ATTRS), day(2027, 8, 17)))   # 334 日
        self.assertIn("30 日後に切れる見込み", expiry_note(Attributes(ATTRS), day(2027, 8, 18)))   # 335 日
        self.assertIn("今日切れる見込み", expiry_note(Attributes(ATTRS), day(2027, 9, 17)))   # 365 日
        near = expiry_note(Attributes(ATTRS), day(2027, 9, 1))
        self.assertIn("16 日後に切れる見込み", near)
        self.assertIn("claude setup-token", near)
        self.assertIn("切れた見込み", expiry_note(Attributes(ATTRS), day(2027, 10, 1)))
        self.assertIsNone(claude_auth.expiry_note("s", Attributes("", 44), day(2027, 10, 1)))


class AuthFailed(unittest.TestCase):
    def test_short_non_json_line_is_an_auth_failure(self) -> None:
        # 実測 2026-09-15: 認証切れの子は、この 1 行を標準出力に出して終了コード 0 で返った
        self.assertTrue(claude_auth.auth_failed("Failed to authenticate: OAuth session expired and could not be refreshed\n"))
        self.assertTrue(claude_auth.auth_failed(b"Invalid API key \xc2\xb7 Please run /login"))

    def test_json_error_result_naming_auth_is_an_auth_failure(self) -> None:
        self.assertTrue(claude_auth.auth_failed(json.dumps({"type": "result", "is_error": True,
                                                            "result": "Failed to authenticate. API Error: 401"})))
        self.assertTrue(claude_auth.auth_failed(json.dumps({"is_error": True, "result": "Login expired · Please run /login"})))
        self.assertFalse(claude_auth.auth_failed(json.dumps({"is_error": True, "result": "Prompt is too long"})))

    def test_json_empty_long_or_many_lines_are_not(self) -> None:
        self.assertFalse(claude_auth.auth_failed('{"type": "result", "is_error": false}'))
        self.assertFalse(claude_auth.auth_failed(""))
        self.assertFalse(claude_auth.auth_failed("x" * (claude_auth.AUTH_FAILURE_MAX_BYTES + 1)))
        self.assertFalse(claude_auth.auth_failed("一行目\n二行目"))


if __name__ == "__main__":
    unittest.main()
