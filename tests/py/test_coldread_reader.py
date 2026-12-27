"""投稿の初見読みのゲートの、読み手（claude -p）の起動と、持ち主への知らせ。ゲートをモジュールとして読み、子の起動と認証の口を差し替えて見る。

- 起動の引数（遮断の旗・本文を引数に載せない）
- 認証のトークンの期限の知らせ
- 会話がモデルを読み替えているときに、読み替えの無いほかのアカウントで走らせる選び

入っている版と走っている版のずれの知らせは test_coldread_versions.py。
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import subprocess
import types
import typing
from collections.abc import Callable, Iterator, Mapping, Sequence
from unittest import mock

import pytest
from typed_fakes import swap

if typing.TYPE_CHECKING:
    from vendor.claude_auth import Runner

AuthEnv = Callable[..., tuple[dict[str, str], str]]
Child = Callable[..., list[str]]               # child(*答え, code=…) → 起動ごとの設定の置き場の名前
KeyAsked = tuple[str, str | None, str | None]  # アカウントの鍵を引いた呼び方: (設定の置き場の名前, Keychain の項目, 渡った会話の鍵)
EMPTY = {"type": "result", "is_error": False, "structured_output": {"findings": []}}
EXPIRED = "Failed to authenticate: OAuth session expired and could not be refreshed"


@pytest.fixture
def child(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> Child:
    """読み手の子の答えを決める口。決めた答えを順に返し（最後の答えは何度でも）、起動ごとの設定の置き場の名前を覚える"""
    def answers(*outs: str, code: int = 0) -> list[str]:
        left = list(outs)
        seen: list[str] = []

        def run(argv: list[str], **more: typing.Any) -> subprocess.CompletedProcess[bytes]:
            seen.append(pathlib.Path(more["env"].get("CLAUDE_CONFIG_DIR", "")).name)
            out = left.pop(0) if len(left) > 1 else left[0]
            return subprocess.CompletedProcess(argv, code, out.encode("utf-8"), b"")
        monkeypatch.setattr(gate.subprocess, "run", run)
        return seen
    return answers


def ran_on(*models: str) -> str:
    """models で走ったと言う、指摘ゼロの答え"""
    return json.dumps({**EMPTY, "modelUsage": {model: {} for model in models}})


# ---- 起動の引数 ----
def test_the_reader_is_cut_off_and_the_body_is_not_in_the_arguments(gate: types.ModuleType) -> None:
    """読み役の起動引数は遮断の旗を持ち、本文は argv に載らない"""
    import coldread_reader as reader   # ゲートが試験ごとに読み直す部品
    schema = gate.reader_schema(gate.COLD_KINDS)
    seen: list[tuple[Sequence[str], str]] = []

    def attempt(argv: Sequence[str], prompt: str, timeout: float, call: Mapping[str, typing.Any], env: Mapping[str, str] | None = None,
                note: str | None = None, must_run: str | None = None) -> dict[str, typing.Any]:
        seen.append((argv, prompt))
        return {}
    body = "BODY-MARK-" + "x" * 40000
    with swap(gate, reader.reader_envs)(lambda env: ([({}, "none")], False)), swap(gate, reader._reader_attempt)(attempt):
        gate.run_reader(body, schema, model="haiku", effort="high")
    [(argv, sent)] = seen
    after = dict(zip(argv, argv[1:]))
    assert (after["--setting-sources"], after["--tools"], after["--output-format"]) == ("", "", "json")
    assert json.loads(after["--json-schema"]) == schema
    assert sent == body and not any("BODY-MARK" in word for word in argv)
    assert "haiku" in argv and "high" in argv


# ---- 認証のトークンの期限 ----
@pytest.fixture
def asked() -> list[str]:
    """期限を引いた Keychain の項目の名前（引いた順）"""
    return []


@pytest.fixture
def expiring(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch, child: Child, asked: list[str]) -> Iterator[types.ModuleType]:
    """トークンの期限が近い会話のゲート"""
    from vendor import claude_auth   # ゲートが試験ごとに読み直す部品

    def expiry_note(service: str, runner: Runner = subprocess.run, now: datetime.datetime | None = None) -> str | None:
        asked.append(service)
        return "Keychain の項目 %s のトークンは 340 日前に書いた物" % service
    monkeypatch.setattr(gate, "VERSION_NOTE", "")
    child(json.dumps(EMPTY))
    with swap(claude_auth, claude_auth.expiry_note)(expiry_note), swap(claude_auth, claude_auth.auth_env)(own_login("keychain(item-a)")):
        yield gate


def own_login(note: str) -> AuthEnv:
    """会話の経路の認証の代役。環境は替えず、採った段の名前 note を返す"""
    def auth_env(env: Mapping[str, str], platform: str = "", runner: Runner = subprocess.run, service: str | None = None) -> tuple[dict[str, str], str]:
        return dict(env), note
    return auth_env


def next_hook(gate: types.ModuleType) -> None:
    """次のフックの起動（起動をまたぐ覚えは EXPIRY_TOLD のファイルにだけ残る）"""
    gate._EXPIRY.clear()
    gate._EXPIRY_SHOWN.clear()
    gate._expiry("item-a")


def test_reading_alone_does_not_count_as_told(expiring: types.ModuleType) -> None:
    """読み手を起動しただけで今日知らせた事にすると、出力の捨てられる口で注記が消える"""
    expiring.read_doc("本文")
    assert not pathlib.Path(expiring.EXPIRY_TOLD).exists()


def test_the_expiry_is_looked_up_once(expiring: types.ModuleType, asked: list[str]) -> None:
    """読み手を何回起動しても、その項目の期限は 1 度だけ引く"""
    expiring.read_doc("本文")
    expiring.read_doc("本文")
    assert asked == ["item-a"]


def test_an_expiring_token_is_told_once_a_day(expiring: types.ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    """読み手の認証のトークンの期限が近ければ 1 日に 1 度だけ持ち主の画面に出し、認証の失敗は読めなかった訳で名指す"""
    expiring.read_doc("本文")
    with pytest.raises(SystemExit):
        expiring.deny("x")
    shown = json.loads(capsys.readouterr().out)
    assert "item-a" in shown["systemMessage"] and "item-a" in shown["hookSpecificOutput"]["permissionDecisionReason"]
    today = json.loads(pathlib.Path(expiring.EXPIRY_TOLD).read_text(encoding="utf-8"))["item-a"]
    next_hook(expiring)
    assert expiring._expiry_lines(today) == [], "同じ日の次の起動でも出した"
    next_hook(expiring)
    assert any("item-a" in line for line in expiring._expiry_lines("2999-01-01")), "次の日に出さない"


def test_the_end_of_a_turn_tells_the_expiry_too(expiring: types.ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    expiring.read_doc("本文")
    expiring.docs_check(expiring.HookInput.of({"session_id": "s-exp", "hook_event_name": "Stop"}))
    shown = json.loads(capsys.readouterr().out)
    assert "item-a" in shown["hookSpecificOutput"]["additionalContext"] and "item-a" in shown["systemMessage"]


def test_a_token_far_from_its_end_is_not_told(expiring: types.ModuleType) -> None:
    with mock.patch.object(expiring.claude_auth, "expiry_note", return_value=None):
        next_hook(expiring)
        assert expiring.notices() == ""


def test_a_failed_login_is_named(expiring: types.ModuleType, child: Child) -> None:
    child(EXPIRED)
    with pytest.raises(expiring.ReaderAuth) as failed:
        expiring.read_doc("本文")
    assert not isinstance(failed.value, expiring.ReaderShape)
    assert "認証が切れたか使用枠が尽きた" in expiring._down_reason(failed.value)


def test_a_failed_start_is_not_a_failed_login(expiring: types.ModuleType, child: Child) -> None:
    child("error: unknown option '--json-schema'", code=2)
    with pytest.raises(RuntimeError) as failed:
        expiring.read_doc("本文")
    assert not isinstance(failed.value, expiring.ReaderAuth)


# ---- モデルを読み替えた会話 ----
SOL = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:4015", "ANTHROPIC_MODEL": "gpt-6.1-sol", "ANTHROPIC_DEFAULT_HAIKU_MODEL": "gpt-6.1-sol"}

# アカウントの (名前, settings.json の env, 使用率の (5 時間, 7 日), 設定の行に足す字)。使えるのは low・high・nolimits の 3 つ
ACCOUNTS: list[tuple[str, dict[str, str] | None, tuple[int, int] | None, str]] = [
    ("sol", SOL, None, ""), ("nim", {"ANTHROPIC_MODEL": "glm"}, None, ""), ("nolimits", None, None, ""),
    ("high", {"API_TIMEOUT_MS": "1"}, (60, 10), ""), ("low", None, (5, 20), ', keychain_service = "item-low"'),
    ("nokey", None, None, ""), ("full", None, (96, 1), ""), ("named", None, None, ", named_only = true"),
]


def account_folder(home: pathlib.Path, name: str, env: dict[str, str] | None) -> pathlib.Path:
    folder = home / (".claude-" + name)
    folder.mkdir()
    if env is not None:
        (folder / "settings.json").write_text(json.dumps({"env": env}), encoding="utf-8")
    return folder


def accounts_config(home: pathlib.Path) -> pathlib.Path:
    """ACCOUNTS の設定のフォルダと使用率の控えを作り、works-dispatch の設定のファイルを返す"""
    limits = home / "limits"
    limits.mkdir()
    rows = []
    for name, env, used, extra in ACCOUNTS:
        folder = account_folder(home, name, env)
        rows.append('  { name = "%s", command = "claude", config_dir = "%s"%s },\n' % (name, folder.as_posix(), extra))
        if used:
            limit = {key: {"used_percentage": value} for key, value in zip(("five_hour", "seven_day"), used)}
            (limits / (name + ".json")).write_text(json.dumps(limit), encoding="utf-8")
    config = home / "dispatch.toml"
    config.write_text('limits_dir = "%s"\naccounts = [\n%s]\n' % (limits.as_posix(), "".join(rows)), encoding="utf-8")
    return config


@pytest.fixture
def keys_asked(gate: types.ModuleType) -> Iterator[list[KeyAsked]]:
    """アカウントの鍵を引いた呼び方の並び"""
    from vendor import claude_auth   # ゲートが試験ごとに読み直す部品
    calls: list[KeyAsked] = []

    def account_token(user_config: str | None, env: Mapping[str, str], explicit: str | None = None, platform: str = "",
                      runner: Runner = subprocess.run) -> tuple[str, str] | tuple[None, str]:
        name = pathlib.Path(user_config or "").name
        calls.append((name, explicit, env.get("ANTHROPIC_API_KEY") or env.get("CLAUDE_KEYCHAIN_SERVICE")))
        return (None, "見つからない") if name.endswith("nokey") else ("tok-" + name, "keychain(item)")
    with swap(claude_auth, claude_auth.account_token)(account_token):
        yield calls


@pytest.fixture
def redirected(gate: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, keys_asked: list[KeyAsked]) -> Iterator[types.ModuleType]:
    """モデルを読み替えた会話（アカウント sol）のゲート"""
    config = accounts_config(tmp_path)
    for name, value in {**SOL, "WORKS_DISPATCH_CONFIG": str(config), "CLAUDE_CONFIG_DIR": str(tmp_path / ".claude-sol"),
                        "ANTHROPIC_API_KEY": "sk-litellm", "CLAUDE_KEYCHAIN_SERVICE": "claude-code-oauth-foundry-gpt"}.items():
        monkeypatch.setenv(name, value)

    from vendor import claude_auth   # ゲートが試験ごとに読み直す部品

    def auth_env(env: Mapping[str, str], platform: str = "", runner: Runner = subprocess.run, service: str | None = None) -> typing.NoReturn:
        raise AssertionError("読み替えた会話で会話の経路の認証を引いた")
    with swap(claude_auth, claude_auth.auth_env)(auth_env):
        yield gate


def test_only_a_model_that_is_not_claude_is_a_redirect(gate: types.ModuleType) -> None:
    # 窓口だけ・Claude のモデルの名前（Bedrock の ID）は読み替えでない
    assert gate.model_redirected({"ANTHROPIC_DEFAULT_SONNET_MODEL": "gpt-6.1-sol"})
    assert not gate.model_redirected({"ANTHROPIC_BASE_URL": "https://gw.example"})
    assert not gate.model_redirected({"ANTHROPIC_MODEL": "us.anthropic.claude-sonnet-4-5-20250929-v1:0"})


def test_a_redirected_talk_reads_with_other_accounts(redirected: types.ModuleType, keys_asked: list[KeyAsked], tmp_path: pathlib.Path) -> None:
    """モデルを読み替えた会話の読み手は、読み替えの無いほかのアカウントの Claude で走らせる"""
    envs, is_redirected = redirected.reader_envs(dict(os.environ))
    assert is_redirected
    assert [note for _, note in envs] == ["読み替えを外して %s の keychain(item)" % name for name in ("low", "high", "nolimits")]
    assert (".claude-low", "item-low", None) in keys_asked and all(own is None for _, _, own in keys_asked)
    first = envs[0][0]
    # 設定の config_dir は as_posix で書くので、Windows では区切りが / で返る。パスとして比べる
    assert pathlib.Path(first["CLAUDE_CONFIG_DIR"]) == tmp_path / ".claude-low"
    assert first["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-.claude-low"
    assert not {*SOL, "ANTHROPIC_API_KEY", "CLAUDE_KEYCHAIN_SERVICE"} & set(first)


def test_accounts_of_a_wrong_shape_leave_no_other_account(redirected: types.ModuleType, keys_asked: list[KeyAsked], tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    """works-dispatch の設定の accounts が並びでなければ、落ちずに訳を残し、ほかのアカウントは無い物として扱う"""
    (tmp_path / "dispatch.toml").write_text("accounts = 1\n", encoding="utf-8")
    assert redirected.direct_accounts(dict(os.environ)) == []
    assert "accounts" in capsys.readouterr().err


def test_a_failed_account_hands_over_to_the_next(redirected: types.ModuleType, child: Child) -> None:
    seen = child(EXPIRED, ran_on("claude-haiku-4-5-20251001"))
    assert redirected.read_doc("本文") == redirected.Findings()
    assert seen == [".claude-low", ".claude-high"]


@pytest.mark.parametrize("models", [("gpt-6.1-sol",), ("claude-sonnet-4-5",), ()], ids=["not-claude", "not-asked", "no-mark"])
def test_an_answer_without_the_asked_model_does_not_pass(redirected: types.ModuleType, child: Child, models: tuple[str, ...]) -> None:
    child(ran_on(*models))
    with pytest.raises(redirected.ReaderShape, match="読み替えを外して low"):
        redirected.read_doc("本文")


def test_every_account_failing_is_told_with_the_redirect(redirected: types.ModuleType, child: Child) -> None:
    child("Claude AI usage limit reached|1")
    with pytest.raises(redirected.ReaderAuth) as failed:
        redirected.read_doc("本文")
    assert str(failed.value).startswith(redirected.REDIRECT_NOTE) and "nolimits" in str(failed.value)


def test_no_account_is_a_failed_start(redirected: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.setenv("WORKS_DISPATCH_CONFIG", str(tmp_path / "none.toml"))
    with pytest.raises(RuntimeError) as failed:
        redirected.read_doc("本文")
    assert str(failed.value).startswith(redirected.REDIRECT_NOTE) and not isinstance(failed.value, redirected.ReaderAuth)


def test_a_redirect_only_in_the_settings_is_seen(redirected: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SOL:
        monkeypatch.delenv(name)
    assert redirected.reader_envs(dict(os.environ))[1]


def test_a_gateway_alone_keeps_the_talks_own_login(redirected: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, child: Child) -> None:
    for name in SOL:
        monkeypatch.delenv(name)
    gateway = {"ANTHROPIC_BASE_URL": "https://gw.example"}
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(account_folder(tmp_path, "plain", gateway)))
    with mock.patch.object(redirected.claude_auth, "auth_env", own_login("inherited(ANTHROPIC_API_KEY)")):
        [(env, note)], is_redirected = redirected.reader_envs({**os.environ, **gateway})
        assert (is_redirected, note, env["ANTHROPIC_API_KEY"]) == (False, "inherited(ANTHROPIC_API_KEY)", "sk-litellm")
        child(json.dumps(EMPTY))   # modelUsage の印は、読み替えた会話でだけ求める
        redirected.read_doc("本文")
