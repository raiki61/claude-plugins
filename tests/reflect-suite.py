#!/usr/bin/env python3
"""attention/scripts/reflect.py（/reflect の機械の側）を固定する。本物の会話の記録・GitHub・VS Code には触らない。

固定するのは: 期間の読み方、人の会話と裏の会話の見分け（コマンドの行・貼り付けの囲み）、トークンを返答ごとに
1 回だけ数えること、裏の会話を起動した元ごとにまとめること、繰り返しの数え方、読む設定のフォルダの決め方、
commit を会話の作業フォルダから引くこと（git subrepo の ref を数えない）、GitHub の動きの絞り方、/insights の
控えと持ち物の拾い方、フィールドの検査、提案の並べ方と台帳（却下は落とす・状態は --decide だけが変える）、日記のセクションの
置き換え（手で書いた行に触らない）、配布物に持ち主の環境の値を書かないこと。
"""

import datetime as dt
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "attention" / "scripts"
sys.path.insert(0, str(SCRIPTS / "lib"))
sys.path.append(str(ROOT / "tests"))
import page_js  # noqa: E402  雛形のスクリプトを node の偽の DOM で走らせる


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rf = load("reflect", SCRIPTS / "reflect.py")
# 材料を読む所とフィールドの検査は reflect.py から scripts/lib/reflect_*.py に分けた（attention/docs/code-layout.md）
import reflect_assets  # noqa: E402
import reflect_fields  # noqa: E402
import reflect_github  # noqa: E402
import reflect_ledger  # noqa: E402
import reflect_privacy  # noqa: E402
import reflect_sessions  # noqa: E402

DAY = dt.date(2026, 10, 15)


def at(hour, minute=0, day=DAY):
    """ローカルの時刻帯のその時刻を、記録と同じ UTC の Z 形式で。"""
    t = dt.datetime.combine(day, dt.time(hour, minute)).astimezone()
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(text, when, source="typed", **kw):
    return {"type": "user", "timestamp": when, "promptSource": source, "cwd": kw.pop("cwd", "/w"),
            "message": {"role": "user", "content": text}, **kw}


def reply(mid, out, when, model="m-big", tools=()):
    content = [{"type": "tool_use", "name": n, "input": i} for n, i in tools] or [{"type": "text", "text": "ok"}]
    return {"type": "assistant", "timestamp": when, "cwd": "/w",
            "message": {"id": mid, "model": model, "usage": {"output_tokens": out}, "content": content}}


def write_jsonl(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n", encoding="utf-8")


def fields(**kw):
    base = {
        "headline": "レビューの日",
        "proposals": [
            {"id": "small-one", "kind": "automate", "title": "小", "evidence": "2 回", "count": 2, "minutes": 1,
             "where": "x", "existing": "", "action": "y"},
            {"id": "big-one", "kind": "stop", "title": "大", "evidence": "10 回", "count": 10, "minutes": 5,
             "where": "x", "action": "y"},
            {"id": "unknown-one", "kind": "fix", "title": "不明", "evidence": "?", "count": None, "minutes": None,
             "where": "x", "action": "y"},
        ],
        "insights": [{"title": "t", "body": "b", "evidence": "e"}],
        "unseen": [],
    }
    base.update(kw)
    return base


class Period(unittest.TestCase):
    def test_words_and_dates(self):
        self.assertEqual(reflect_sessions.period("today", DAY), (DAY, DAY))
        self.assertEqual(reflect_sessions.period("yesterday", DAY), (DAY - dt.timedelta(1), DAY - dt.timedelta(1)))
        self.assertEqual(reflect_sessions.period("week", DAY), (DAY - dt.timedelta(6), DAY))
        self.assertEqual(reflect_sessions.period(None, DAY), (DAY - dt.timedelta(6), DAY))
        self.assertEqual(reflect_sessions.period("month", DAY), (DAY - dt.timedelta(29), DAY))
        self.assertEqual(reflect_sessions.period("2026-10-01", DAY), (dt.date(2026, 10, 1),) * 2)
        self.assertEqual(reflect_sessions.period("2026-10-01..2026-10-03", DAY), (dt.date(2026, 10, 1), dt.date(2026, 10, 3)))

    def test_bad_words_stop(self):
        for bad in ("lastweek", "2026-10-03..2026-10-01", "10/15"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                reflect_sessions.period(bad, DAY)

    def test_bounds_are_local_midnights(self):
        start, end = reflect_sessions.bounds(DAY, DAY)
        self.assertEqual((start.hour, end - start), (0, dt.timedelta(days=1)))


class Sessions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = pathlib.Path(self.tmp.name) / "cfg"
        proj = self.cfg / "projects" / "p"
        write_jsonl(proj / "human.jsonl", [
            user("前の日の話", at(10, day=DAY - dt.timedelta(1))),
            user("どうぞ", at(9)),
            # コマンドの行には promptSource が付かない（実測）。コマンドの形で人の発言として拾う
            user("<command-message>attention:catchup</command-message>\n<command-name>/attention:catchup</command-name>\n"
                 "<command-args>1933</command-args>", at(9, 5), source=None),
            user('<pasted_content id="a">貼った本文</pasted_content> を見て', at(9, 10)),
            {"type": "user", "timestamp": at(9, 11), "isMeta": True, "message": {"content": "仕組みの差し込み"}},
            {"type": "user", "timestamp": at(9, 12), "message": {"content": [{"type": "tool_result", "content": "x"}]}},
            # 1 つの返答（同じ id）が 2 行に分かれ、行ごとに同じ使用量を持つ
            reply("r1", 100, at(9, 13), tools=[("Bash", {"command": "git commit -m x && git push"})]),
            reply("r1", 100, at(9, 13), tools=[("Read", {"file_path": "a"})]),
            reply("r2", 50, at(9, 14)),
            user("どうぞ", at(10)),
        ])
        for name, out in (("bg1", 10), ("bg2", 30), ("bg3", 20)):
            write_jsonl(proj / f"{name}.jsonl", [
                user("あなたはこの文章について何も知らない初見の読者です。会話の経緯もリポジトリも見ていません。本文: " + name, at(11), source="sdk", cwd="/gate"),
                reply(f"{name}-r", out, at(11, 1), model="m-small"),
            ])
        write_jsonl(proj / "old.jsonl", [user("昔の話", at(9, day=DAY - dt.timedelta(3)))])
        start, end = reflect_sessions.bounds(DAY, DAY)
        self.human, self.background = reflect_sessions.sessions([self.cfg], start, end)

    def tearDown(self):
        self.tmp.cleanup()

    def test_human_and_background_are_split(self):
        self.assertEqual([s["id"] for s in self.human], ["human"])
        self.assertEqual(sorted(s["id"] for s in self.background), ["bg1", "bg2", "bg3"])

    def test_asks_keep_commands_and_drop_paste_marks_and_meta(self):
        asks = self.human[0]["asks"]
        self.assertEqual(asks, ["どうぞ", "/attention:catchup 1933", "貼った本文 を見て", "どうぞ"])

    def test_tokens_count_each_reply_once(self):
        row = reflect_sessions.human_rows(self.human)[0]
        self.assertEqual(row["output_tokens"], 150)
        self.assertEqual(sum(row["output_by_model"].values()), 150)
        self.assertEqual(row["marks"], {"commit": 1, "push": 1})
        self.assertEqual(row["tools"], {"Bash": 1, "Read": 1})

    def test_tokens_are_kept_apart_by_model(self):
        s = {"out": {"a": 10, "b": 20, "c": 5}, "models": {"a": "m-big", "b": "m-small"}}
        self.assertEqual(reflect_sessions.tokens_by_model([s, s]), {"m-small": 40, "m-big": 20, "?": 10})

    def test_background_is_grouped_by_origin(self):
        rows = reflect_sessions.background_rows(self.background)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["runs"], r["output_tokens"], r["median_output_tokens"], r["max_output_tokens"]), (3, 60, 20, 30))
        self.assertEqual(r["models"], {"m-small": 60})
        self.assertEqual(r["cwd"], "/gate")

    def test_repeats_count_asks_and_commands_apart(self):
        asks, cmds = reflect_sessions.repeats(self.human)
        self.assertEqual(cmds, {"/attention:catchup": 1})
        self.assertEqual([(a["text"], a["count"]) for a in asks], [("どうぞ", 2)])

    def test_long_periods_keep_fewer_asks(self):
        s = {**self.human[0], "asks": [f"発言 {i}" for i in range(30)]}
        self.assertEqual(len(reflect_sessions.human_rows([s], days=1)[0]["asks"]), 2 * reflect_sessions.ASKS_KEEP)
        self.assertLess(len(reflect_sessions.human_rows([s], days=7)[0]["asks"]), 2 * reflect_sessions.ASKS_KEEP)
        self.assertEqual(reflect_sessions.human_rows([s], days=7)[0]["asks_total"], 30)


class ConfigDirs(unittest.TestCase):
    def test_current_then_added_without_duplicates_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = pathlib.Path(tmp) / "a", pathlib.Path(tmp) / "b"
            a.mkdir(), b.mkdir()
            env = {"CLAUDE_CONFIG_DIR": str(a), reflect_sessions.DIRS_ENV: os.pathsep.join([str(b), str(a), str(pathlib.Path(tmp) / "none")])}
            self.assertEqual(reflect_sessions.config_dirs(env), [a, b])

    def test_default_is_home_dot_claude(self):
        with tempfile.TemporaryDirectory() as tmp:
            (pathlib.Path(tmp) / ".claude").mkdir()
            self.assertEqual(reflect_sessions.config_dirs({"HOME": tmp}), [pathlib.Path(tmp) / ".claude"])


def git(cwd, *args, env=None):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", **(env or {})})


class Commits(unittest.TestCase):
    def test_commits_come_from_session_folders_and_skip_other_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp) / "repo"
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "config", "user.email", "me@example.com")
            git(repo, "config", "user.name", "me")
            when = dt.datetime.combine(DAY, dt.time(12)).astimezone().isoformat()
            stamp = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
            git(repo, "commit", "-q", "--allow-empty", "-m", "mine", env=stamp)
            git(repo, "commit", "-q", "--allow-empty", "-m", "theirs", "--author", "x <x@example.com>", env=stamp)
            # 取り込んだ先の履歴を抱える別の ref（git subrepo の形）。同じ author でも数えない
            git(repo, "checkout", "-q", "--orphan", "other")
            git(repo, "commit", "-q", "--allow-empty", "-m", "subrepo side", env=stamp)
            git(repo, "update-ref", "refs/subrepo/x/fetch", "HEAD")
            git(repo, "checkout", "-q", "main")
            git(repo, "branch", "-q", "-D", "other")
            start, end = reflect_sessions.bounds(DAY, DAY)
            out = reflect_github.commits([str(repo), str(repo / "missing")], start, end)
            self.assertEqual(len(out), 1)
            self.assertEqual([c["subject"] for c in out[0]["commits"]], ["mine"])

    def test_author_is_matched_as_the_exact_email(self):
        # email は正規表現でなく <email> の固定の文字で当てる。grep.patternType が perl だと + が繰り返しになり
        # noreply の email の commit が 0 件になった。囲みが無いと me+x@ が jimme+x@ の commit にも当たった
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp) / "repo"
            repo.mkdir()
            git(repo, "init", "-q", "-b", "main")
            git(repo, "config", "user.email", "1+me@users.noreply.github.com")
            git(repo, "config", "user.name", "me")
            git(repo, "config", "grep.patternType", "perl")
            when = dt.datetime.combine(DAY, dt.time(12)).astimezone().isoformat()
            stamp = {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
            git(repo, "commit", "-q", "--allow-empty", "-m", "mine", env=stamp)
            git(repo, "commit", "-q", "--allow-empty", "-m", "theirs",
                "--author", "j <j1+me@users.noreply.github.com>", env=stamp)
            start, end = reflect_sessions.bounds(DAY, DAY)
            out = reflect_github.commits([str(repo)], start, end)
            self.assertEqual([c["subject"] for row in out for c in row["commits"]], ["mine"])


class GitHub(unittest.TestCase):
    def test_events_are_filtered_to_the_period_per_login(self):
        status = json.dumps({"hosts": {"github.com": [
            {"login": "a", "state": "success"}, {"login": "b", "state": "failure"}, {"login": "a", "state": "success"}]}})
        inside, before = at(12), at(12, day=DAY - dt.timedelta(1))
        events = [
            {"type": "PullRequestEvent", "created_at": inside, "repo": {"name": "o/r"},
             "payload": {"action": "opened", "pull_request": {"number": 7, "title": "t"}}},
            {"type": "PushEvent", "created_at": before, "repo": {"name": "o/r"}, "payload": {}},
        ]
        calls = []

        def fake(args, cwd=None, env=None):
            calls.append(args)
            if args[:3] == ["gh", "auth", "status"]:
                return status
            if args[:3] == ["gh", "auth", "token"]:
                return "tok"
            return json.dumps(events)

        with mock.patch.object(reflect_github, "run", fake):
            start, end = reflect_sessions.bounds(DAY, DAY)
            out = reflect_github.github(start, end)
        self.assertEqual([g["login"] for g in out], ["a"])
        self.assertEqual(out[0]["count"], 1)
        self.assertEqual(out[0]["events"][0]["number"], 7)
        self.assertEqual(out[0]["kinds"], {"PullRequest": 1})
        self.assertFalse(out[0]["truncated"])

    def test_unreadable_gh_is_said_not_shown_as_empty(self):
        """gh が失敗したら、空の結果に見せずに unseen へ訳を書く（「読めなかった」と「何も無かった」を分ける）。"""
        status = json.dumps({"hosts": {"github.com": [{"login": "a", "state": "success"}]}})

        def fake(args, cwd=None, env=None):
            if args[:3] == ["gh", "auth", "status"]:
                return fake.status
            if args[:3] == ["gh", "auth", "token"]:
                return "tok"
            return None  # gh api が失敗

        with mock.patch.object(reflect_github, "run", fake):
            start, end = reflect_sessions.bounds(DAY, DAY)
            fake.status = status
            page_unseen = []
            out = reflect_github.github(start, end, page_unseen)
            fake.status = None
            auth_unseen = []
            none = reflect_github.github(start, end, auth_unseen)
        self.assertEqual(out[0]["count"], 0)
        self.assertTrue(any("a の 1 ページ目を読めなかった" in u for u in page_unseen), page_unseen)
        self.assertEqual(none, [])
        self.assertTrue(any("gh auth status が失敗した" in u for u in auth_unseen), auth_unseen)


class Privacy(unittest.TestCase):
    """非公開のリポジトリの名前・番号は、AI の文に書かせない。公開のリポジトリは書いてよい。"""

    def material(self):
        gh = [{"events": [
            {"repo": "corp/secret-app", "number": 1971, "private": True},
            {"repo": "me/open-tool", "number": 42, "private": False},
        ]}]
        rows = [{"repo": "corp/secret-app", "commits": [{"subject": "fix: x (#1665)"}]},
                {"repo": "corp/unknown", "commits": [{"subject": "feat: y (#7)"}]},
                {"repo": "me/open-tool", "commits": [{"subject": "z (#43)"}]}]
        asked = []
        priv = reflect_privacy.privacy(rows, gh, ask=lambda label: asked.append(label) or True)
        return rows, priv, asked

    def test_flags_from_events_first_and_unknown_is_private(self):
        rows, priv, asked = self.material()
        self.assertEqual(asked, ["corp/unknown"])  # 動きの記録に印の無いものだけ問い合わせる
        self.assertEqual(priv["repos"], ["corp/secret-app", "corp/unknown"])
        self.assertEqual(priv["numbers"], [7, 1665, 1971])
        self.assertEqual([r["private"] for r in rows], [True, True, False])

    def test_leaks_are_caught_and_public_refs_pass(self):
        _, priv, _ = self.material()
        data = {"private": priv}
        ok = fields(headline="me/open-tool の #42 と PR 43 を直した。レビュー 14 件")
        self.assertEqual(reflect_privacy.leaks(ok, data), [])
        # - を含まない一般の語の名前（corp/unknown）は、id の語の一部に当てない
        self.assertEqual(reflect_privacy.leaks(fields(headline="unknown-one を足した"), data), [])
        # 日本語の字に直に続く名前と、大小の違う綴りも当てる（前は \w の切れ目で日本語に続く名前を見逃した）
        for bad in ("#1971 をレビュー", "PR 1665 を直した", "secret-app の検索を直した", "corp/secret-app で",
                    "secret-appで直した", "でsecret-app", "Secret-App を直した",
                    # 日本語に続く PR・issue と全角の ＃、- を含む名前が id の語の一部になった物も当てる
                    "このPR 1665で直した", "非公開のissue 1971", "＃1971", "fix-secret-app", "secret-app-v2",
                    # 並べた番号の 2 つ目と、PRs・issues・PR-・pull request・pull/ の書き方も当てる
                    "PR 42・1665 を直した", "PR 42 と 1971", "#42, 7", "issues 1971", "PR-1665", "PR # 1665",
                    "pull request 1665", "pull/1971",
                    # 区切りに : と括弧と番号・no. を挟む書き方、プルリク・イシュー、範囲の後ろの番号も当てる
                    "PR: 1665", "PR（1665）", "PR番号 1665", "プルリク 1665", "イシュー 1971", "issue no. 1971",
                    "PR 42〜1665", "#42-1971"):
            with self.subTest(bad=bad):
                self.assertTrue(reflect_privacy.leaks(fields(diary=bad), data))

    def test_repos_seen_only_in_conversations_and_on_other_hosts_are_checked(self):
        # commit の無い作業フォルダのリポジトリも問い合わせる。github.com でない host の物は問い合わせずに非公開
        # （同じ名前の公開リポジトリが github.com に在ると公開と答える）
        asked = []
        priv = reflect_privacy.privacy([], [], ask=lambda label: asked.append(label) or label == "me/talked",
                          local=[("me/talked", True, []), ("me/notes", False, [])])
        self.assertEqual(asked, ["me/talked"])
        self.assertEqual(priv["repos"], ["me/notes", "me/talked"])
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            # ssh の複数アカウントの別名（github.com-me）は github.com。path の中の github.com（Go の写しの置き場）は違う
            for url, hub in (("git@gitlab.corp:me/notes.git", False), ("https://github.com/me/notes.git", True),
                             ("git@github.com:me/notes.git", True), ("git@github.com-me:me/notes.git", True),
                             ("ssh://git@github.com-me/me/notes.git", True),
                             ("https://gitea.corp/mirrors/github.com/me/notes.git", False)):
                subprocess.run(["git", "-C", tmp, "remote", "remove", "origin"], capture_output=True)
                subprocess.run(["git", "-C", tmp, "remote", "add", "origin", url], check=True)
                with self.subTest(url=url):
                    self.assertEqual(reflect_github.on_github(tmp), hub)

    def test_background_only_repos_are_checked_and_folder_names_are_not(self):
        # 裏の claude -p だけが動いたリポジトリも作業フォルダが AI に渡るので見る。origin の無いリポジトリは、フォルダの
        # 名前（docs など一般の語）を非公開の名前にしないが、会話に出た番号は集める（ローカルから clone した非公開の
        # リポジトリも origin がローカルの path で、呼び名はフォルダの名前になる）
        with tempfile.TemporaryDirectory() as tmp:
            bg, docs = os.path.join(tmp, "bg"), os.path.join(tmp, "docs")
            for top in (bg, docs):
                subprocess.run(["git", "init", "-q", top], check=True)
            subprocess.run(["git", "-C", bg, "remote", "add", "origin", "git@gitlab.corp:corp/oms.git"], check=True)
            human = [{"cwd": docs, "asks": ["PR 3 を見て"], "first_prompt": "PR 3 を見て"}]
            background = [{"cwd": bg, "asks": [], "first_prompt": "issue 812 を直して"}, {"cwd": None}]
            local = reflect_github.local_repos(human, background)
            self.assertEqual(local[0], ("corp/oms", False, ["issue 812 を直して"]))
            priv = reflect_privacy.privacy([], [], ask=lambda label: True, local=local)
            self.assertEqual((priv["repos"], priv["numbers"]), (["corp/oms"], [3, 812]))

    def test_numbers_said_in_private_repo_conversations_are_counted(self):
        # 非公開のリポジトリの会話（人の頼み・裏の claude -p の頼みの頭）は AI に渡るので、中の番号も書かせない。
        # 公開のリポジトリの会話の番号は書いてよい（前は commit と動きの記録の番号だけを集め、会話の番号が漏れた）
        priv = reflect_privacy.privacy([], [], ask=lambda label: label != "me/open",
                          local=[("corp/oms", True, ["PR 812 を直して", "#813"]), ("me/open", True, ["#5"])])
        self.assertEqual((priv["repos"], priv["numbers"]), (["corp/oms"], [812, 813]))
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            human = [{"cwd": tmp, "asks": ["PR 7 と 8"], "first_prompt": "PR 7 と 8"}]
            with mock.patch.object(reflect_github, "repo_label", return_value="corp/oms"), \
                    mock.patch.object(reflect_github, "on_github", return_value=False):
                local = reflect_github.local_repos(human, [{"cwd": tmp, "asks": [], "first_prompt": "#9"}])
            self.assertEqual(reflect_privacy.privacy([], [], ask=lambda label: True, local=local)["numbers"], [7, 8, 9])

    def test_numbers_in_titles_summaries_and_removed_folders_are_counted(self):
        # 非公開の PR の題の中の番号（revert の題）、/insights の会話の要約、作業フォルダが消えた会話（畳んだ worktree）の
        # 番号も AI に渡るので集める。消えたフォルダはどのリポジトリか分からないので、名前は並べずに番号だけ当て過ぎに倒す
        gh = [{"events": [{"repo": "corp/oms", "number": 900, "private": True, "title": 'Revert "fix: x (#811)"'},
                          {"repo": "me/open", "number": 5, "private": False, "title": "fix (#6)"}]}]
        self.assertEqual(reflect_privacy.privacy([], gh, ask=lambda label: True)["numbers"], [811, 900])
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            gone = os.path.join(tmp, "removed-worktree")
            human = [{"id": "s1", "cwd": tmp, "asks": ["見て"], "first_prompt": "見て"},
                     {"id": "s2", "cwd": gone, "asks": ["issue 812 を直して"], "first_prompt": "issue 812 を直して"}]
            facets = [{"session_id": "s1", "brief_summary": "Fixed PR #813", "friction_detail": None}]
            with mock.patch.object(reflect_github, "repo_label", return_value="corp/oms"), \
                    mock.patch.object(reflect_github, "on_github", return_value=False):
                local = reflect_github.local_repos(human, [], facets)
            priv = reflect_privacy.privacy([], [], ask=lambda label: True, local=local)
            self.assertEqual((priv["repos"], priv["numbers"]), (["corp/oms"], [812, 813]))

    def test_folder_names_and_local_path_origins_are_not_private_names(self):
        # origin の無いリポジトリの commit は呼び名がフォルダの名前（docs）。名前は並べず、番号は集める。origin がローカルの
        # path のリポジトリも、path の末尾 2 つを owner/name と読まない
        rows = [{"repo": "docs", "commits": [{"subject": "memo (#31)"}]}]
        asked = []
        priv = reflect_privacy.privacy(rows, [], ask=lambda label: asked.append(label) or True)
        self.assertEqual((asked, priv["repos"], priv["numbers"], rows[0]["private"]), ([], [], [31], True))
        with tempfile.TemporaryDirectory() as tmp:
            top = os.path.join(tmp, "work")
            subprocess.run(["git", "init", "-q", top], check=True)
            for url in ("/srv/git/corp/oms.git", "file:///srv/git/corp/oms.git", "../corp/oms.git"):
                subprocess.run(["git", "-C", top, "remote", "remove", "origin"], capture_output=True)
                subprocess.run(["git", "-C", top, "remote", "add", "origin", url], check=True)
                with self.subTest(url=url):
                    self.assertEqual((reflect_github.repo_label(top), reflect_github.on_github(top)), ("work", False))

    def test_private_events_past_the_page_cut_are_counted(self):
        # ページに出す動きは先頭の 200 件だが、非公開の名前と番号は全件から集める
        rows = [{"repo": "me/open", "number": i, "private": False} for i in range(200)]
        rows.append({"repo": "corp/late", "number": 9001, "private": True})
        priv = reflect_privacy.privacy([], [{"events": rows[:200], "all_events": rows}], ask=lambda label: True)
        self.assertEqual((priv["repos"], priv["numbers"]), (["corp/late"], [9001]))

    def test_render_stops_on_a_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            d, f = pathlib.Path(tmp) / "d.json", pathlib.Path(tmp) / "f.json"
            d.write_text(json.dumps({"schema": rf.SCHEMA, "period": {"start": "2026-10-15", "end": "2026-10-15"},
                                     "private": {"repos": ["corp/secret-app"], "numbers": [1971]}}), encoding="utf-8")
            f.write_text(json.dumps(fields(headline="#1971 のレビュー")), encoding="utf-8")
            code, lines = rf.render(d, f, env={"XDG_STATE_HOME": tmp, "ATTENTION_CATCHUP_OPEN": "0"}, root=pathlib.Path(tmp) / "out")
            self.assertEqual(code, 2)
            self.assertTrue(any("#1971" in line for line in lines))
            self.assertFalse((pathlib.Path(tmp) / "out").exists())


class InsightsAndAssets(unittest.TestCase):
    def test_facets_of_the_period_and_plugin_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp) / "cfg"
            (cfg / "usage-data" / "facets").mkdir(parents=True)
            (cfg / "usage-data" / "facets" / "s1.json").write_text(json.dumps({"session_id": "s1", "brief_summary": "要約", "outcome": "ok"}), encoding="utf-8")
            (cfg / "usage-data" / "facets" / "s2.json").write_text("{壊れた", encoding="utf-8")
            (cfg / "usage-data" / "report.html").write_text("<html>", encoding="utf-8")
            plug = pathlib.Path(tmp) / "plug"
            (plug / "commands").mkdir(parents=True)
            (plug / "commands" / "go.md").write_text("---\ndescription: 行くコマンド\n---\n本文", encoding="utf-8")
            (plug / "skills" / "s").mkdir(parents=True)
            (plug / "skills" / "s" / "SKILL.md").write_text("---\nname: s\ndescription: 技\n---\n", encoding="utf-8")
            (cfg / "plugins").mkdir()
            (cfg / "plugins" / "installed_plugins.json").write_text(json.dumps(
                {"plugins": {"p@m": [{"version": "1.0.0", "installPath": str(plug)}]}}), encoding="utf-8")
            (cfg / "CLAUDE.md").write_text("x", encoding="utf-8")
            ins = reflect_assets.insights([cfg], {"s1", "s2", "s3"})
            self.assertEqual([f["brief_summary"] for f in ins["facets"]], ["要約"])
            self.assertEqual(len(ins["reports"]), 1)
            a = reflect_assets.assets([cfg], [])
            self.assertEqual(a["plugins"][0]["commands"], [{"name": "go", "about": "行くコマンド"}])
            self.assertEqual(a["plugins"][0]["skills"], [{"name": "s", "about": "技"}])
            self.assertEqual(len(a["instructions"]), 1)


class Fields(unittest.TestCase):
    def test_good_fields_pass(self):
        self.assertEqual(reflect_fields.validate_fields(fields()), [])

    def test_bad_fields_are_listed(self):
        bad = fields(proposals=[{"id": "X", "kind": "maybe", "title": "", "evidence": "e", "where": "w",
                                 "action": "a", "count": -1, "extra": 1}], insights="x", surprise=1)
        errs = reflect_fields.validate_fields(bad)
        for want in ("知らない key: surprise", "proposals[0].id", "proposals[0].kind", "proposals[0].title",
                     "proposals[0].count", "proposals[0] の知らない key", "insights は"):
            with self.subTest(want=want):
                self.assertTrue(any(want in e for e in errs), errs)

    def test_rank_puts_bigger_cost_first_and_unknown_last(self):
        self.assertEqual([p["id"] for p in reflect_ledger.rank(fields()["proposals"])], ["big-one", "small-one", "unknown-one"])


class LedgerAndRender(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.env = {"XDG_STATE_HOME": str(self.dir / "state"), "ATTENTION_CATCHUP_OPEN": "0"}
        self.data = {"schema": rf.SCHEMA, "period": {"spec": "today", "start": "2026-10-15", "end": "2026-10-15", "days": 1},
                     "counts": {}, "unseen": []}

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, flds, data=None, env=None):
        d, f = self.dir / "d.json", self.dir / "f.json"
        d.write_text(json.dumps(data or self.data, ensure_ascii=False), encoding="utf-8")
        f.write_text(json.dumps(flds, ensure_ascii=False), encoding="utf-8")
        return rf.render(d, f, env={**self.env, **(env or {})}, root=self.dir / "out", today=DAY)

    def test_page_ledger_and_dismissed_proposals(self):
        code, lines = self.render(fields(headline="</script><b>"))
        self.assertEqual(code, 0)
        page = (self.dir / "out" / "2026-10-15_2026-10-15.html").read_text(encoding="utf-8")
        self.assertNotIn(rf.DATA_SLOT, page)
        self.assertNotIn("</script><b>", page)  # フィールドの文字で script を閉じない
        led = reflect_ledger.ledger_path(self.env)
        self.assertEqual({p["id"]: p["status"] for p in reflect_ledger.read_ledger(led)["proposals"]},
                         {"small-one": "open", "big-one": "open", "unknown-one": "open"})
        reflect_ledger.decide(led, "big-one", "dismissed", "要らない", today=DAY)
        with self.assertRaises(ValueError):
            reflect_ledger.decide(led, "nothing", "dismissed")
        with self.assertRaises(ValueError):
            reflect_ledger.decide(led, "big-one", "maybe")
        code, lines = self.render(fields())
        self.assertIn("却下済みなので落とした提案: big-one", lines)
        payload = json.loads(re.search(r'id="data">(.*?)</script>', (self.dir / "out" / "2026-10-15_2026-10-15.html").read_text(encoding="utf-8"), re.S).group(1))
        self.assertEqual([p["id"] for p in payload["fields"]["proposals"]], ["small-one", "unknown-one"])
        self.assertEqual(reflect_ledger.read_ledger(led)["proposals"][1]["status"], "dismissed")  # render は状態を変えない

    def test_bad_fields_and_old_materials_stop_before_writing(self):
        code, lines = self.render({"headline": ""})
        self.assertEqual(code, 2)
        code, lines = self.render(fields(), data={"schema": 0})
        self.assertEqual(code, 2)
        self.assertFalse((self.dir / "out").exists())
        self.assertFalse(reflect_ledger.ledger_path(self.env).exists())

    def test_a_broken_ledger_stops_instead_of_being_overwritten(self):
        led = reflect_ledger.ledger_path(self.env)
        led.parent.mkdir(parents=True)
        led.write_text("{壊れた", encoding="utf-8")
        code, lines = self.render(fields())
        self.assertEqual(code, 2)
        self.assertIn("台帳", lines[0])
        self.assertEqual(led.read_text(encoding="utf-8"), "{壊れた")  # 却下の記録を空で上書きしない
        self.assertFalse((self.dir / "out").exists())
        with self.assertRaises(ValueError):
            reflect_ledger.decide(led, "big-one", "dismissed")

    def test_diary_section_is_replaced_and_hand_lines_kept(self):
        diary = self.dir / "diary"
        diary.mkdir()
        (diary / "2026-10-15.md").write_text("# 2026-10-15\n\n手で書いた行\n", encoding="utf-8")
        env = {rf.DIARY_ENV: str(diary)}
        self.render(fields(diary="一回目"), env=env)
        self.render(fields(diary="二回目"), env=env)
        text = (diary / "2026-10-15.md").read_text(encoding="utf-8")
        self.assertIn("手で書いた行", text)
        self.assertEqual(text.count(rf.DIARY_START), 1)
        self.assertIn("二回目", text)
        self.assertNotIn("一回目", text)

    def test_diary_is_written_only_for_one_day(self):
        diary = self.dir / "diary"
        diary.mkdir()
        week = {**self.data, "period": {"spec": "week", "start": "2026-10-09", "end": "2026-10-15", "days": 7}}
        code, lines = self.render(fields(diary="週"), data=week, env={rf.DIARY_ENV: str(diary)})
        self.assertEqual(list(diary.iterdir()), [])
        self.assertTrue(any("1 日の期間のときだけ" in line for line in lines))


class NoOwnerValues(unittest.TestCase):
    """配布物に持ち主の環境の値（置き場・アカウント・鍵の名前）を書かない。"""
    BANNED = re.compile(r"/Users/|\.claude-p\d|claude-code-oauth-|my_notes|raiki61|190578_")

    def test_reflect_files_have_no_owner_values(self):
        for p in (SCRIPTS / "reflect.py", *sorted((SCRIPTS / "lib").glob("reflect_*.py")),
                  ROOT / "attention" / "templates" / "reflect.html",
                  ROOT / "attention" / "commands" / "reflect.md", ROOT / "attention" / "docs" / "reflect-spec.md"):
            with self.subTest(file=p.name):
                hits = [i for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if self.BANNED.search(line)]
                self.assertEqual(hits, [], f"{p.name} の {hits} 行目")



class Description(unittest.TestCase):
    """スキル・コマンドの説明を frontmatter から読む。無いときと読めないときを分けて出す"""

    def test_folded_value_is_joined(self):
        text = "---\nname: x\ndescription: >\n  一行目\n  二行目\n---\n本文\n"
        self.assertEqual(reflect_assets.frontmatter_description(text), "一行目 二行目")

    def test_bom_before_the_frontmatter_is_skipped(self):
        self.assertEqual(reflect_assets.frontmatter_description("\ufeff---\ndescription: 説明\n---\n"), "説明")

    def test_description_in_the_body_is_not_read(self):
        self.assertIsNone(reflect_assets.frontmatter_description("---\nname: x\n---\ndescription: 本文\n"))

    def test_missing_and_unreadable_are_told_apart(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "SKILL.md"
            p.write_text("---\nname: x\n---\n", encoding="utf-8")
            self.assertIn("説明がない", reflect_assets.first_line(p))
            self.assertIn("読めなかった", reflect_assets.first_line(pathlib.Path(d) / "none.md"))


FIXTURE = ROOT / "tests" / "fixtures" / "reflect-prompt-sources.jsonl"


def real_lines(**change):
    """実物の会話の記録から採った行（2026-10-19。id・文・作業フォルダだけ差し替えた）を、DAY の時刻にして返す。
    promptSource は typed・queued・suggestion_accepted（人）と sdk・system（人でない）の 5 つ、最後の行は返答"""
    rows = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
    for i, r in enumerate(rows):
        r["timestamp"] = at(9, i)
        for key, value in change.items():
            if key in r:
                if value is None:
                    del r[key]
                elif r["type"] == "user":
                    r[key] = value
    return rows


class PromptSources(unittest.TestCase):
    """人の発言の見分けは promptSource の値で決める。外の形（Claude Code が足した値・消した印）が変わったら知らせる"""

    def run_on(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp) / "cfg"
            write_jsonl(cfg / "projects" / "p" / "s.jsonl", rows)
            start, end = reflect_sessions.bounds(DAY, DAY)
            human, background = reflect_sessions.sessions([cfg], start, end)
            return human, background, reflect_sessions.source_notes(human, background)

    def test_the_real_record_counts_three_human_asks_and_says_nothing(self):
        human, _, notes = self.run_on(real_lines())
        self.assertEqual(human[0]["asks"], ["typed の発言", "queued の発言", "suggestion_accepted の発言"])
        self.assertEqual(notes, [])

    def test_an_unknown_value_is_counted_apart_and_told(self):
        rows = real_lines()
        rows[2]["promptSource"] = "voice_input"
        human, _, notes = self.run_on(rows)
        self.assertEqual(human[0]["asks"], ["typed の発言", "queued の発言"])
        self.assertTrue(any("voice_input 1 件" in n for n in notes), notes)

    def test_a_record_without_any_prompt_source_is_told(self):
        _, background, notes = self.run_on(real_lines(promptSource=None))
        self.assertEqual(len(background), 1)
        self.assertTrue(any("1 つもない" in n for n in notes), notes)

    def test_renamed_human_values_are_told_even_as_unknown(self):
        rows = real_lines()
        for r in rows[:3]:
            r["promptSource"] = "keyboard"
        _, _, notes = self.run_on(rows)
        self.assertTrue(any("keyboard 3 件" in n for n in notes), notes)
        self.assertTrue(any("人の発言が 0 件" in n for n in notes), notes)


class Coverage(unittest.TestCase):
    """見た範囲の欠け（消えた会話の記録・読んでいない設定のフォルダ）を、黙って飛ばさずに出す"""

    def test_records_newer_than_the_period_start_are_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp) / "cfg"
            write_jsonl(cfg / "projects" / "p" / "s.jsonl", [user("x", at(9))])
            newest = dt.datetime.combine(DAY, dt.time(9)).astimezone().timestamp()
            os.utime(cfg / "projects" / "p" / "s.jsonl", (newest, newest))
            rows, notes = reflect_sessions.records_from([cfg], reflect_sessions.bounds(DAY - dt.timedelta(29), DAY)[0])
            self.assertEqual(rows[0]["from"][:10], DAY.isoformat())
            self.assertTrue(any(f"{DAY.isoformat()} 09:00 から" in n for n in notes), notes)
            _, none = reflect_sessions.records_from([cfg], reflect_sessions.bounds(DAY, DAY)[1])
            self.assertEqual(none, [])

    def test_unreadable_records_are_counted_not_dropped_silently(self):
        """開けない会話の記録は、黙ってふり返りから外さずに、フォルダごとの件数を 1 行出す。0 件なら出さない"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp) / ".claude"
            write_jsonl(cfg / "projects" / "p" / "ok.jsonl", [user("どうぞ", at(9))])
            start, end = reflect_sessions.bounds(DAY, DAY)
            notes = []
            reflect_sessions.sessions([cfg], start, end, notes)
            self.assertEqual(notes, [])
            (cfg / "projects" / "p" / "broken.jsonl").mkdir()  # 開くと IsADirectoryError（OSError）
            human, _ = reflect_sessions.sessions([cfg], start, end, notes)
            self.assertEqual(len(human), 1)
            self.assertEqual(len(notes), 1, notes)
            self.assertIn(cfg.name, notes[0])  # 一時の場所がホームの下なら ~ に縮むので、フォルダの名前だけを見る
            self.assertRegex(notes[0], r" 1 ")
            env = {"HOME": tmp, reflect_sessions.DIRS_ENV: str(cfg)}
            data = rf.collect(DAY.isoformat(), env, with_github=False, today=DAY)
            self.assertIn(notes[0], data["coverage"]["notes"])  # ページの頭（見た範囲の欠け）に届く

    def test_missing_and_unread_config_dirs_are_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            for name in (".claude", ".claude-a", ".claude-b"):
                (home / name / "projects").mkdir(parents=True)
            (home / ".claude-empty").mkdir()  # 会話の記録を持たないフォルダは数えない
            env = {"HOME": tmp, reflect_sessions.DIRS_ENV: os.pathsep.join([str(home / ".claude-a"), str(home / ".claude-gone")])}
            dirs = reflect_sessions.config_dirs(env)
            notes = reflect_sessions.dir_notes(env, dirs)
            self.assertEqual(dirs, [home / ".claude", home / ".claude-a"])
            self.assertTrue(any(".claude-gone" in n and "ない" in n for n in notes), notes)
            unread = [n for n in notes if "読んでいない" in n]
            self.assertEqual(len(unread), 1)
            self.assertIn(".claude-b", unread[0])
            self.assertNotIn(".claude-empty", unread[0])

    def test_config_dir_that_cannot_be_checked_is_told(self):
        """読んでいるかを確かめる途中で OSError になったフォルダは、黙って落とさずに注記に出す"""
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            for name in (".claude", ".claude-b"):
                (home / name / "projects").mkdir(parents=True)
            env = {"HOME": tmp}
            dirs = reflect_sessions.config_dirs(env)
            real = pathlib.Path.resolve

            def resolve(self, *a, **k):
                if self.name == ".claude-b":
                    raise PermissionError(self)
                return real(self, *a, **k)

            with mock.patch.object(pathlib.Path, "resolve", resolve):
                notes = reflect_sessions.dir_notes(env, dirs)
            self.assertEqual(len(notes), 1, notes)
            self.assertIn(".claude-b", notes[0])
            self.assertNotIn(reflect_sessions.DIRS_ENV, notes[0])  # 「読んでいない」の注記（足し方の案内付き）でない


class GitHubSearch(unittest.TestCase):
    """events が期間の頭まで届かなければ、取れた時刻を出し、検索の API で期間の PR・issue を補う"""

    def fake(self, search_raw):
        status = json.dumps({"hosts": {"github.com": [{"login": "a", "state": "success"}]}})
        late = at(20)
        page = [{"type": "PushEvent", "created_at": late, "repo": {"name": "o/r"}, "payload": {}, "public": True}] * 100
        calls = []

        def fake(args, cwd=None, env=None):
            calls.append(args)
            if args[:3] == ["gh", "auth", "status"]:
                return status
            if args[:3] == ["gh", "auth", "token"]:
                return "tok"
            if "search/issues" in args:
                return search_raw
            return json.dumps(page)
        return fake, calls

    def collect(self, search_raw):
        fake, calls = self.fake(search_raw)
        with mock.patch.object(reflect_github, "run", fake):
            start, end = reflect_sessions.bounds(DAY, DAY)
            unseen = []
            out = reflect_github.github(start, end, unseen)
        return out, unseen, calls

    def test_cut_events_are_told_and_searched(self):
        found = {"total_count": 2, "incomplete_results": False, "items": [
            {"number": 5, "title": "t", "state": "open", "updated_at": at(8), "pull_request": {},
             "repository_url": "https://api.github.com/repos/o/r"},
            {"number": 6, "title": "u", "state": "closed", "updated_at": at(7),
             "repository_url": "https://api.github.com/repos/o/s"}]}
        out, unseen, calls = self.collect(json.dumps(found))
        g = out[0]
        self.assertTrue(g["truncated"])
        self.assertEqual(g["from"][:16], dt.datetime.combine(DAY, dt.time(20)).astimezone().isoformat()[:16])
        self.assertEqual([(i["kind"], i["repo"], i["number"]) for i in g["search"]["items"]],
                         [("pr", "o/r", 5), ("issue", "o/s", 6)])
        q = next(a for a in calls if "search/issues" in a)
        self.assertTrue(any(x.startswith("q=involves:a updated:") for x in q), q)
        notes = reflect_github.github_notes(out)
        self.assertEqual(len(notes), 1)
        self.assertIn("検索で 2 件補った", notes[0])
        self.assertEqual(unseen, [])
        priv = reflect_privacy.privacy([], out, ask=lambda label: label == "o/s")
        self.assertEqual((priv["repos"], priv["numbers"]), (["o/s"], [6]))

    def test_an_unreadable_search_is_said(self):
        out, unseen, _ = self.collect(None)
        self.assertIsNone(out[0]["search"])
        self.assertTrue(any("検索" in u and "読めなかった" in u for u in unseen), unseen)
        self.assertEqual(len(reflect_github.github_notes(out)), 1)


class CoverageOnThePage(unittest.TestCase):
    @unittest.skipUnless(page_js.NODE, "node が無い")
    def test_the_template_shows_the_gaps_at_the_top(self):
        # 材料の見た範囲が欠けていれば、改善の提案より前に出す（欠けたまま提案を読ませない）。欠けが無ければ出さない
        tpl = ROOT / "attention" / "templates" / "reflect.html"
        fields = {"proposals": [{"title": "提案の題"}]}
        runs = page_js.render(tpl, "data", {"data": {"coverage": {"notes": ["ログが 3 日分欠けている"]}}, "fields": fields})
        self.assertLess(runs.index("見た範囲が欠けている"), runs.index("ログが 3 日分欠けている"))
        self.assertLess(runs.index("ログが 3 日分欠けている"), runs.index("改善の提案"))
        self.assertNotIn("見た範囲が欠けている", page_js.render(tpl, "data", {"data": {}, "fields": fields}))


if __name__ == "__main__":
    unittest.main(verbosity=1)
