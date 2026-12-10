#!/usr/bin/env python3
"""小さな DW（依頼の行 attention/workflows/dig-lines.js・世界の解 attention/workflows/dig-world.js）のヘッドレスの形:
`claude -p` の別の会話に Workflow を 1 回回させる。

使い方（PR の作業場〔cwd〕で打つ）:
  steps-headless.py lines|world <PR 番号> [--budget-usd <額>] [--config-dir <設定のフォルダ>] [--dry-run]

steps-prep.py --next <DW の名> が書いた <PR>-steps/<DW の名>-args.json に、段ごとの役（roles）を足して
<PR>-steps/<DW の名>-args-headless.json に書き、裏の会話に Workflow を回させる。返りは steps-prep.py の --save と
同じ照合をしてから <PR>-steps/<DW の名>.json に書く。--budget-usd の既定は、world が 40、lines が 10。
裏の会話には設定・フック・CLAUDE.md・環境変数のうち CLAUDE/ANTHROPIC で始まるもの（設定のフォルダと認証の経路は除く）を
渡さない（child_env）。
--config-dir は走らせるアカウントの設定のフォルダ（なければ親の CLAUDE_CONFIG_DIR）。

設計の 4 はヘッドレスの形を最初は使わないとしたが、この会話には Workflow のツールがないので、測りの 1 回をこの形で回す
（裏のエージェントに CLAUDE.md が足されないので、探す役が対象の名前を知る道もなくなる）。
走らせる会話は Bash の run_in_background で打つ。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "lib"))
from vendor import claude_auth  # noqa: E402 — 子の claude に認証を足す（リポジトリの libs/claude-auth/ の写し）
import steps_io  # noqa: E402 — steps_dir・write_json・Stop（steps-prep.py と共用の下回り）
import steps_shape  # noqa: E402 — save_val・unwrap（返りの照合と保存。steps-prep.py の --save と同じ物）

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


# アカウントを決める設定のフォルダと、認証の経路（claude_auth が足したものか、親が持っていたもの）だけを残す
KEEP_ENV = {"CLAUDE_CONFIG_DIR", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS",
            # mTLS の代理を通る利用者のクライアント証明書（ないと子が接続で落ちる）
            "CLAUDE_CODE_CLIENT_CERT", "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",
            # Windows で Git Bash が既定の所にないときのあり処（ないと子が Bash のツールを持てない）
            "CLAUDE_CODE_GIT_BASH_PATH",
            *claude_auth.INHERITED}
# Bedrock・Vertex・Foundry の経路の付き物（地域・プロジェクト・認証を飛ばす旗）。モデルの読み替えの変数はここに入らない
KEEP_PREFIXES = ("ANTHROPIC_BEDROCK_", "ANTHROPIC_VERTEX_", "ANTHROPIC_FOUNDRY_", "CLAUDE_CODE_SKIP_")
# CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0: 子がターンを終えた後も、裏の Workflow が終わるまで待たせる（既定は 10 分で
# 止めて途中の結果を捨てる。2026-11-18 の PR #2574 で材料が返らなかった）。時間の歯止めはなく、額の歯止めは --max-budget-usd
ADD_ENV = {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
           "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"}
# 権限の規則の中で意味を持つ字（graphloops/engine/role_run.py の RULE_UNSAFE に、引用符の 2 つを足した）
RULE_UNSAFE = frozenset("*?[]{}(),\\ \t\n\r'\"")

# DW ごとの Workflow の script・段・既定の額・裏の会話が使ってよいツール
DWS = {
    "world": {"script": os.path.join(ROOT, "workflows", "dig-world.js"), "name": "world dig",
              "stages": ["Restate", "Leak", "Search", "Recheck", "General", "Compare"], "budget": "40",
              "tools": ["Read", "Bash", "Workflow", "WebFetch", "WebSearch"]},
    "lines": {"script": os.path.join(ROOT, "workflows", "dig-lines.js"), "name": "request lines",
              "stages": ["Purpose", "Lines"], "budget": "10",
              "tools": ["Read", "Grep", "Glob", "Workflow"]},
}
NO_TOOLS = ["Read", "Grep", "Glob", "Bash", "Write", "Edit", "NotebookEdit", "WebFetch", "WebSearch", "Workflow", "Agent"]

# terms: english-begin
SYSTEM = ("You run one task and nothing else. Read the JSON file at {args}. Call the Workflow tool exactly once "
          "with scriptPath = {script} and args = that JSON value unchanged. "
          "If the Workflow tool call returns an error, output only {{\"workflowError\": <the error text>}} in that "
          "same turn and stop. If the call succeeds, the run goes on in the background: do not try to wait for it "
          "or poll it, and end your turn with no output. When the run ends, its finish notice starts a new turn. "
          "In that turn, if the notice says the run failed, output only {{\"workflowError\": <the notice's error "
          "text>}}; else if the notice names an output file, output only "
          "{{\"outputFile\": <that path, exactly as given>}} as JSON; otherwise output the whole return value as "
          "JSON. Output nothing else. Never edit files.")
PROMPT = "Read {args}, run the {name} workflow once on it with the Workflow tool, and print the JSON the system prompt asks for."
STAGE_PROMPT = ("You are one stage of the world dig workflow. Follow the stage text you are given. You have no file "
                "access. Never write to GitHub.")
SEARCH_PROMPT = ("You are the search stage of the world dig workflow. Follow the stage text you are given. Your only "
                 "tools are web search and web fetch. Never write to GitHub.")
RECHECK_PROMPT = ("You are the excerpt re-fetch stage of the world dig workflow. Follow the stage text you are given: "
                  "run the one command it gives and report its output. Never modify files.")
READ_PROMPT = ("You are one stage of the request lines workflow. Follow the stage text you are given. You may only read "
               "files in the working directory and the files the stage text names. Never modify files. Never write to "
               "GitHub.")
BLIND_JUDGE_PROMPT = (
    "You derive independently from what you are given, or compare two things you are given. "
    "You have no tools: you cannot open code, documents, history or the web. What you are given is the whole world. "
    "Do not try to call tools. Do not reconstruct by guesswork what was not given; filling in \"it must be like this "
    "now\" turns independent derivation into confirmation. Before deriving, doubt whether the question itself "
    "exists; if it does not stand, say so instead of deriving. When comparing, compare structure; differences in "
    "wording are not differences. Leave no silent omissions in your reply: write verdicts only in the vocabulary "
    "you were told to use, and always give the reason.")
# terms: english-end
# BLIND_JUDGE_PROMPT の正本: convergence-loops/agents/blind-judge.md の本文（英訳した。1 本だけ Read してよい例外は除く）


def child_env(env):
    """裏の会話に渡す環境と、落とした変数の名前の一覧"""
    dropped = sorted(k for k in env if k.startswith(("CLAUDE", "ANTHROPIC")) and k not in KEEP_ENV
                     and not k.startswith(KEEP_PREFIXES))
    out = {k: v for k, v in env.items() if k not in dropped}
    out.update(ADD_ENV)
    return out, dropped


def parse_result(text):
    """出力の文の JSON（```json の囲みは外す）。読めなければ None。"""
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*\n(.*?)\n?```\s*$", t, re.S)
    try:
        return json.loads(m.group(1) if m else t)
    except ValueError:
        return None


def agents(dw="world"):
    defs = {}
    for k in DWS[dw]["stages"]:
        d = {"description": "Stage %s of the %s workflow." % (k, DWS[dw]["name"]), "prompt": STAGE_PROMPT,
             "tools": [], "disallowedTools": NO_TOOLS, "omitClaudeMd": True}
        if dw == "lines":
            read = ["Read", "Grep", "Glob"]
            d.update(prompt=READ_PROMPT, tools=read, disallowedTools=[t for t in NO_TOOLS if t not in read])
        elif k == "Search":
            d.update(prompt=SEARCH_PROMPT, tools=["WebSearch", "WebFetch"],
                     disallowedTools=[t for t in NO_TOOLS if t not in ("WebSearch", "WebFetch")])
        elif k == "Recheck":
            d.update(prompt=RECHECK_PROMPT, tools=["Bash"], disallowedTools=[t for t in NO_TOOLS if t != "Bash"])
        elif k == "General":
            d.update(description="Blind eye of the world dig workflow: thinks only from what is given.",
                     prompt=BLIND_JUDGE_PROMPT)
        defs["%s-%s" % (dw, k)] = d
    return defs


SHQ_PLAIN = re.compile(r"^[A-Za-z0-9_@%+=:,./-]+$")   # dig-world.js の shq が囲まずに残す字だけの path


def excerpt_check():
    """取り直しの台本は、Workflow（SCRIPT）と同じ checkout のものを渡す。world-args.json の excerptCheck は、書いた
    steps-prep.py の checkout の path を持ち、その作業場が消えると取り直しが全部「照合できなかった」になる
    （#2555 の 4 回目。excerptCheck は sum に入らない）"""
    xc = {"runPython": os.path.join(HERE, "run-python.sh"),
          "script": os.path.join(ROOT, "steps", "world", "world-excerpts.py")}
    missing = [v for v in xc.values() if not os.path.isfile(v)]
    return xc, missing


def recheck_rule(xc):
    """取り直しの段が打つコマンドの許し（dig-world.js の EXCERPT_COMMAND と同じ頭）。path に規則の中で意味を持つ字が
    あれば組めないので None（取り直しは拒まれ、DW は抜き書きを照合できなかったものとして数える）"""
    rp, sc = (xc or {}).get("runPython"), (xc or {}).get("script")
    if not (isinstance(rp, str) and isinstance(sc, str) and rp and sc) or RULE_UNSAFE & set(rp + sc):
        return None
    # dig-world.js の shq が引用符で囲む path（日本語の字・$ など）は、コマンドの字と規則の字が揃わず当たらない
    if not all(SHQ_PLAIN.match(x) for x in (rp, sc)):
        return None
    return "Bash(bash %s %s --b64 *)" % (rp, sc)


class _Done(Exception):
    """段の途中で、出力の JSON と終了の値を決めて終わる"""

    def __init__(self, out, rc):
        super().__init__(out.get("message", ""))
        self.out, self.rc = out, rc


def _fail(message, **extra):
    return _Done({"ok": False, **extra, "message": message}, 1)


def _load_args(dw, pr):
    """(<PR>-steps の置き場, steps-prep.py --next が書いた args)"""
    try:
        sdir = steps_io.steps_dir(pr)
    except steps_io.Stop as e:
        raise _fail(e.message)
    src = os.path.join(sdir, "%s-args.json" % dw)
    try:
        with open(src, encoding="utf-8") as f:
            return sdir, json.load(f)
    except (OSError, ValueError):
        raise _fail("%s を読めません。先に steps-prep.py --next %s を打ってください" % (src, dw))


def _headless_args(dw, args):
    """args に段ごとの役（roles）と、世界の解なら取り直しの台本を足す。取り直しのコマンドの許しの規則（無ければ None）を返す"""
    # roles は sum に入らない（dig-world.js・dig-lines.js の SUM_KEYS）
    args["roles"] = {k: "%s-%s" % (dw, k) for k in DWS[dw]["stages"]}
    if dw != "world":
        return None
    args["excerptCheck"], missing = excerpt_check()
    if missing:
        raise _fail("取り直しの台本がありません: %s" % ", ".join(missing))
    return recheck_rule(args.get("excerptCheck"))


def _claude_argv(dw, sdir, args_file, budget, rule):
    spec = DWS[dw]
    script = spec["script"]
    # 依頼の行の段は、<PR>-steps の 1 つ上（my-turn-prep.py が差分のファイルを書く置き場）にある差分のファイルを読む
    read_dir = os.path.dirname(sdir) if dw == "lines" else sdir
    allowed = ["Workflow", "Read", *(["Grep", "Glob"] if dw == "lines" else ["WebFetch", "WebSearch"])]
    return ["claude", "-p", PROMPT.format(args=args_file, name=spec["name"]), "--model", "sonnet", "--output-format", "json",
            "--max-budget-usd", str(budget),
            "--tools", ",".join(spec["tools"]), "--setting-sources", "",
            "--disable-slash-commands", "--strict-mcp-config",
            "--settings", '{"disableAllHooks":true}',
            "--system-prompt", SYSTEM.format(args=args_file, script=script),
            "--agents", json.dumps(agents(dw), ensure_ascii=False),
            "--add-dir", os.path.dirname(script), "--add-dir", read_dir,
            "--permission-mode", "dontAsk",
            "--allowedTools", *allowed, *([rule] if rule else [])]


def _launch(argv_c, env0, out_path):
    """裏の会話を走らせ、(終了の値, 出力の JSON, 生の出力, 認証の段, かかった秒)。読めない・認証で止まったら _Done"""
    env, auth = claude_auth.auth_env(env0)
    env, _ = child_env(env)
    sys.stderr.write("steps-headless: 認証の段 %s・設定のフォルダ %s\n" % (auth, env.get("CLAUDE_CONFIG_DIR")))
    t0 = time.time()
    try:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            rc = subprocess.run(argv_c, cwd=os.getcwd(), env=env, stdin=subprocess.DEVNULL, stdout=fh).returncode
    except OSError as e:
        raise _fail("claude を起動できません: %s" % e.strerror)
    wall = round(time.time() - t0)
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
        out = json.loads(raw)
    except (OSError, ValueError):
        out = None
    if not isinstance(out, dict) or claude_auth.auth_failed(raw):
        raise _fail("claude の出力が JSON でないか、認証で止まりました。%s を見てください" % out_path,
                    exit=rc, output=out_path, auth=auth)
    return rc, out, auth, wall


def _returned(out):
    """(裏の会話が返した Workflow の値, 読めなかった訳)。出力のファイルを名指したらそれを読み、呼び出しの誤りは訳にする"""
    note, val = None, parse_result(out.get("result") or "")
    if isinstance(val, dict) and isinstance(val.get("outputFile"), str) and len(val) == 1:
        try:
            with open(val["outputFile"], encoding="utf-8") as f:
                val = steps_shape.unwrap(json.load(f))
        except (OSError, ValueError):
            note, val = "Workflow の出力のファイル（%s）を読めません" % val["outputFile"], None
    if isinstance(val, dict) and isinstance(val.get("workflowError"), str):
        note, val = "Workflow の呼び出しが失敗しました: %s" % val["workflowError"], None
    return val, note


def _save(dw, pr, sdir, val):
    """(書いた path, 訳, 止めた訳の印, 書かなかった訳)。照合に外れたら <DW の名>-unsaved.json に書く"""
    try:
        got = steps_shape.save_val(dw, pr, val)
        return got["saved"], got.get("reason") or "", None, None
    except steps_io.Stop as e:
        steps_io.write_json(os.path.join(sdir, "%s-unsaved.json" % dw), val)
        return None, "", e.code, "%s.json に書きません: %s" % (dw, e.message)


def _summary(dw, pr, sdir, budget, launched):
    rc, out, auth, wall, out_path = launched
    saved, code, reason = None, None, ""
    val, note = _returned(out)
    if val is not None and not note:
        saved, reason, code, note = _save(dw, pr, sdir, val)
    if out.get("subtype") == "error_max_budget_usd":
        note = "上限の額（--max-budget-usd %s ドル）で止まり、Workflow も止められました%s" % (budget, "（%s）" % note if note else "")
    if saved is None and not note:
        note = "Workflow の返りを result から読めませんでした。%s の result を見てください" % out_path
    ok = rc == 0 and not out.get("is_error") and not note and saved is not None
    usage = out.get("modelUsage")
    summary = {"ok": ok, "exit": rc, "output": out_path, "saved": saved, "auth": auth,
               "costUsd": out.get("total_cost_usd"), "durationMs": out.get("duration_ms"), "wallSeconds": wall,
               "sessionId": out.get("session_id"), "models": sorted(usage) if isinstance(usage, dict) else [],
               "status": val.get("status") if isinstance(val, dict) else None}
    for k, v in (("reason", reason), ("code", code), ("message", note)):
        if v:
            summary[k] = v
    return summary


def _run(a):
    dw = a.dw
    budget = a.budget_usd or DWS[dw]["budget"]
    sdir, args = _load_args(dw, a.pr)
    rule = _headless_args(dw, args)
    args_file = os.path.join(sdir, "%s-args-headless.json" % dw)
    steps_io.write_json(args_file, args)
    argv_c = _claude_argv(dw, sdir, args_file, budget, rule)
    env0 = dict(os.environ)
    if a.config_dir:
        env0["CLAUDE_CONFIG_DIR"] = os.path.abspath(os.path.expanduser(a.config_dir))
    _, dropped = child_env(env0)
    if a.dry_run:
        raise _Done({"argv": argv_c, "envDropped": dropped, "argsFile": args_file, "recheckRule": rule}, 0)
    out_path = os.path.join(sdir, "%s-headless.json" % dw)
    summary = _summary(dw, a.pr, sdir, budget, (*_launch(argv_c, env0, out_path), out_path))
    return summary, (0 if summary["ok"] else 1)


def main(argv):
    ap = argparse.ArgumentParser(prog="steps-headless.py")
    ap.add_argument("dw", choices=sorted(DWS))
    ap.add_argument("pr")
    ap.add_argument("--budget-usd")
    ap.add_argument("--config-dir")
    ap.add_argument("--dry-run", action="store_true")
    try:
        out, rc = _run(ap.parse_args(argv))
    except _Done as d:
        out, rc = d.out, d.rc
    print(json.dumps(out, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
