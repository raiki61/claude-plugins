"""my-turn-prep の試験の部品: 引用の照合（--quotes）と、my-turn-headless.py の起動と答えの読み。段ごとの関数（_quotes_*・_headless_*）を各ケースが順に回す。"""
import base64
import json
import os
import re
import subprocess
import sys
import types

from my_turn_prep_fixtures import check, fake, FAKE_CLAUDE, feature, HEADLESS, POSIX, PREP, skip, with_env, write


def ev(path, line, quote):
    return {"path": path, "line": line, "quote": quote}


# my-turn-dig.js の fnv（UTF-16 の単位の FNV-1a）を node で出した値。Python の側（fnv32）が同じ値を出すかを見る
JS_FNV = {"a.py\n1\nx": "4964b612", "docs/読む.md\n12\n「引用」の行 😀": "98bd3c2f", "": "811c9dc5"}


def ascii_json(v):
    """my-turn-dig.js の asciiJson と同じ形（ASCII の外の字を UTF-16 の \\uXXXX で書く）。"""
    return json.dumps(v, ensure_ascii=True, separators=(",", ":"))


def _quotes_paths(e, st):
    """引用の照合: path と印の読み分け・行の範囲・字の照合。"""
    base = e.base_commit(f_DOT_txt="one\ntwo\nthree\n")
    # base の印の頭 8 字の名前のファイル（印としても読めるが、後に : が無いので path）
    head = feature(e, f_DOT_txt="one\nTWO changed\nthree\nfour\n", g_DOT_txt="page\fbreak\nafter\n", cafebabe="hex name\n",
                   **{base[:8]: "hex base\n", "読む_DOT_md": "「引用」の行 😀\n"})
    rec = os.path.join(e.tmp, "rec.json")
    write(e.tmp, "7-thread.md", "body\nthe author said so\n")  # 記録のフォルダ（rec の在るフォルダ）のファイル
    with open(rec, "w", encoding="utf-8") as f:
        json.dump({"base": base, "head": head, "nodes": [
            ev(os.path.join(e.tmp, "7-thread.md"), 2, "the author said so"),
            ev("g.txt", 2, "after"),  # \f で行を切らない
            ev("g.txt", 1, "pagebreak"),  # Workflow は引用から \f を外して記録に書く
            ev("%s:f.txt" % head[:7], 2, "TWO changed"),  # base でない commit の印
            ev("f.txt", 2, "TWO changed"),
            ev(os.path.join(e.repo, "f.txt"), 2, "TWO changed"),
            ev("/elsewhere/f.txt", 2, "TWO changed"),
            ev("f.txt", 3, " three "),
            ev("f.txt", 2, "TWO chenged"),
            ev("f.txt", 9, "four"),
            ev("%s:f.txt" % base[:7], 2, "two"),
            ev("%s:f.txt" % base[:7], 2, "TWO changed"),
            ev("https://example.com/x", 0, "anything"),
            ev("nofile.txt", 1, "x"),
            ev("f.txt", "2", "x"),  # 行が整数でない
            ev("1234567:f.txt", 2, "TWO changed"),  # 解けない commit の印
            ev("cafebabe", 1, "hex name"),  # 名前が 16 進の字だけのファイル
            ev(base[:8], 1, "hex base"),
            ev("f.txt", 1, "   "),
            ev("f.txt", 0, "one"),  # 行の無い在り処は照合の外
            {"deep": [ev("f.txt", 4, "four")]},
            {"deep": [ev("f.txt", 4, "four")]},
        ]}, f)
    rc, o = e.prep("--quotes", rec, script=PREP)
    check(rc == 0 and o["ok"], "quotes ok %r" % o)
    got = sorted((m["path"], str(m["line"]), m["quote"]) for m in o["missing"])
    want = sorted([("f.txt", "2", "TWO chenged"), ("f.txt", "9", "four"), ("%s:f.txt" % base[:7], "2", "TWO changed"),
                   ("nofile.txt", "1", "x"), ("f.txt", "2", "x"), ("/elsewhere/f.txt", "2", "TWO changed"),
                   ("1234567:f.txt", "2", "TWO changed")])
    check(got == want, "missing %r" % got)
    check(all(m["why"] for m in o["missing"]), "why が空")
    check(any("1234567" in m["why"] and m["path"].startswith("1234567") for m in o["missing"]), "解けない印の訳 %r" % o["missing"])
    check(o["checked"] == 19, "checked %r" % o["checked"])  # URL・行 0・空の quote は数えない
    with open(rec, "w") as f:
        f.write("nope")
    rc, o = e.prep("--quotes", rec)
    check(rc == 1 and o["stop"] == "prior-unreadable", "unreadable")
    st.base, st.head = base, head


def _quotes_b64(e, st):
    """--b64 の形（Workflow の写しの照合の段が打つ物）。"""
    base, head = st.base, st.head
    # --b64 の形（Workflow の写しの照合の段が打つ物）: 1 語目が頭、続く語が <id>:<[id, path, 行, 写し, 印] の base64>
    sys.path.insert(0, os.path.dirname(PREP))
    import importlib.util
    spec = importlib.util.spec_from_file_location("my_turn_prep", PREP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for k, v in JS_FNV.items():
        check(mod.my_turn_quotes.fnv.fnv32(k) == v, "fnv32 が my-turn-dig.js の fnv と違う %r" % k)

    def item(i, path, line, quote, bad=False):
        return ascii_json([i, path, line, quote, "0" * 8 if bad else mod.my_turn_quotes.fnv.fnv32("%s\n%s\n%s\n%s" % (i, path, line, quote))])

    lines = [ascii_json({"workdir": e.repo, "base": base, "head": head, "recordDir": e.tmp}),
             item("Q1", "f.txt", 2, "TWO changed"),
             item("Q2", "読む.md", 1, "「引用」の行 😀"),  # ASCII の外と UTF-16 の対の字
             item("Q3", "f.txt", 2, "TWO chenged"),
             item("Q4", "%s:f.txt" % base[:7], 2, "two"),
             item("Q5", os.path.join(e.tmp, "7-thread.md"), 2, "the author said so"),
             item("Q6", "f.txt", 2, "TWO changed", bad=True),  # 印が合わない（写し違い）
             '["Q7", "f.txt", 2',  # 途中で切れた行
             item("Q8", "f.txt", 0, "one"),  # 形が違う（行が 1 より小さい）
             "", "junk"]
    def word(row):
        # my-turn-dig.js の quoteCommand と同じ形: 頭は base64 だけ、件は <id>:<base64>
        m = re.match(r'^\["(Q\d+)"', row)
        b = base64.b64encode(row.encode("utf-8")).decode("ascii")
        return "%s:%s" % (m.group(1), b) if m else b

    words = [word(lines[0])] + [word(l) for l in lines[1:] if l.startswith('["Q')]
    words += ["Q9:@@not-base64@@",  # 戻せない語（写し違い）は、その id で garbled
              "Q10:" + base64.b64encode(item("Q11", "f.txt", 2, "TWO changed").encode()).decode(),  # 前の id と中の id が違う
              word(item("Q1", "f.txt", 2, "TWO changed")),  # 同じ id の 2 度目は数えない（重ねて別の件を落とした写しの数を合わせない）
              "junk"]  # id も読めない語は数えない
    st.words = words


def _quotes_record(e, st):
    """作業場の外から打つ形・頭が読めない形と、--save-record。"""
    words, head = st.words, st.head
    # 作業場の外から打っても、頭の workdir で読む
    rc, o = e.prep("--quotes", "--b64", *words, cwd=e.tmp)
    check(rc == 0 and o["ok"] and o["checked"] == 10, "引数の照合 %r" % o)
    check(sorted(m["id"] for m in o["missing"]) == ["Q3", "Q8"] and o["garbled"] == ["Q6", "Q7", "Q9", "Q10"], "合わない物 %r" % o)
    # 頭が読めない
    for head_word in ("nope", base64.b64encode(b"nope").decode()):
        rc, o = e.prep("--quotes", "--b64", head_word)
        check(rc == 1 and o["ok"] is False and o["stop"] == "quotes-input", "頭の無い入力 %r" % o)

    # --save-record: Workflow の出力のファイル（result が戻り値の JSON の文字列）から記録を書く（既定の形の手順 9）
    out = os.path.join(e.tmp, "wf.output")
    recd = os.path.join(e.tmp, "rd", "7.json")
    val = {"version": 3, "pr": 7, "head": head, "nodes": [{"id": "n1"}], "recordWritten": False}
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"summary": "s", "result": json.dumps(val)}, f)
    rc, o = e.prep("--save-record", recd, out)
    saved = json.load(open(recd, encoding="utf-8"))
    check(rc == 0 and o["ok"] and o["nodes"] == 1 and o["head"] == head
          and saved == {k: v for k, v in val.items() if k != "recordWritten"}, "記録の書き込み %r %r" % (o, saved))
    # 止まった回・版の違う戻り値は書かず、前の記録を残す
    for bad in ({"stopped": "W1", "version": 3}, {**val, "version": 1}, {**val, "version": 2}, ["x"]):
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"result": bad}, f)
        rc, o = e.prep("--save-record", recd, out)
        check(rc == 1 and o["stop"] == "record" and json.load(open(recd, encoding="utf-8")) == saved, "書かない戻り値 %r %r" % (bad, o))
    rc, o = e.prep("--save-record", recd, os.path.join(e.tmp, "none"))
    check(rc == 1 and o["stop"] == "record", "無い出力のファイル %r" % o)


def case_quotes():
    def body(e):
        st = types.SimpleNamespace()   # 段から後ろの段へ渡す値
        for step in (_quotes_paths, _quotes_b64, _quotes_record):
            step(e, st)
    if not POSIX:
        return skip("quotes")
    with_env(body)


def _headless_dry_run(e, st):
    """記録のフォルダと認証を置き、--dry-run で外した環境と足した環境を見る。起動の手 launch を作る。"""
    QC = st.QC
    # 記録のフォルダはリンクの先（macOS の /tmp → /private/tmp の形）。記録は台本がリンクの綴りのまま書く
    os.makedirs(os.path.join(e.tmp, "rd-real"))
    rd = os.path.join(e.tmp, "rd")
    os.symlink(os.path.join(e.tmp, "rd-real"), rd)
    fake(os.path.join(e.bin, "claude"), FAKE_CLAUDE)
    fdir = os.path.join(e.tmp, "fc")
    os.makedirs(fdir)
    args_json = os.path.join(e.tmp, "args.json")
    with open(args_json, "w", encoding="utf-8") as f:
        json.dump({"pr": 7, "workdir": e.work, "prep": {"recordDir": rd, "scriptPath": "/x/workflows/my-turn-dig.js",
                                                         "quoteCheck": QC},
                   "files": {"record": os.path.join(rd, "7.json")}, "models": {"W3": {"model": "fable"}}}, f)
    # 認証は親が持っている形にして、窓口のコマンドや Keychain を読ませない
    env = e.env(CLAUDE_FOO="1", ANTHROPIC_BAR="2", CLAUDE_CONFIG_DIR="/cfg", CLAUDE_CODE_DISABLE_CLAUDE_MDS="0",
                ANTHROPIC_VERTEX_PROJECT_ID="p", ANTHROPIC_DEFAULT_OPUS_MODEL="x",
                CLAUDE_CODE_OAUTH_TOKEN="dummy", CLAUDE_TOKEN_HELPER="", CLAUDE_CODE_CLIENT_CERT="/c.pem",
                CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS="600000", FAKE_CLAUDE_DIR=fdir)

    def launch(*extra):
        r = subprocess.run([sys.executable, HEADLESS, args_json, *extra], env=env, capture_output=True,
                           encoding="utf-8", errors="replace")
        try:
            return r.returncode, json.loads(r.stdout)
        except ValueError:
            print("FAIL: 出力が JSON でない rc=%s %r %r" % (r.returncode, r.stdout, r.stderr))
            sys.exit(1)

    rc, d = launch("--dry-run")
    check(rc == 0, "dry-run rc")
    check("CLAUDE_FOO" in d["envDropped"] and "ANTHROPIC_BAR" in d["envDropped"]
          and "CLAUDE_CONFIG_DIR" not in d["envDropped"], "envDropped %r" % d["envDropped"])
    check(d["envDropped"] == sorted(d["envDropped"]), "envDropped が整列していない")
    check(d["envAdded"] == {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
                            "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0"}, "envAdded")
    argv = d["argv"]
    check(argv[:2] == ["claude", "-p"], "argv 先頭")
    st.args_json, st.argv, st.d, st.env, st.fdir, st.launch, st.rd = args_json, argv, d, env, fdir, launch, rd


def _headless_argv(e, st):
    """子の起動の引数: 旗・許可と禁止のルール・役の定義・待たずにターンを終えさせる文。"""
    argv, rd, d, fdir = st.argv, st.rd, st.d, st.fdir
    def after(flag):
        return argv[argv.index(flag) + 1]
    check(after("--model") == "sonnet" and after("--output-format") == "json", "model/format")
    check(after("--max-budget-usd") == "100", "budget の既定")
    check(after("--tools") == "Read,Grep,Glob,Bash,Workflow,WebFetch,WebSearch", "tools")
    check(after("--setting-sources") == "", "setting-sources")
    check("--disable-slash-commands" in argv and "--strict-mcp-config" in argv, "フラグ")
    check(json.loads(after("--settings")) == {"disableAllHooks": True}, "settings")
    check(after("--permission-mode") == "dontAsk", "permission-mode")
    dirs = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]
    check(dirs == ["/x/workflows", rd], "add-dir が script のフォルダと記録のフォルダでない %r" % dirs)
    sysprompt = after("--system-prompt")
    check("/x/workflows/my-turn-dig.js" in sysprompt and "Workflow" in sysprompt, "system prompt")
    argsf = d["argsFile"]
    check(argsf == os.path.join(rd, "7-args-headless.json") and argsf in argv[2], "argsFile / prompt")
    rules = argv[argv.index("--allowedTools") + 1:]
    for want in ["Workflow", "Read", "Grep", "Glob", "WebFetch", "WebSearch",
                 "Bash(bash /p/scripts/run-python.sh /p/scripts/my-turn-prep.py --quotes --b64 *)",
                 "Bash(git show *)", "Bash(git blame *)", "Bash(git log *)", "Bash(git diff *)",
                 "Bash(git cat-file *)", "Bash(git ls-files *)", "Bash(git rev-parse *)",
                 "Bash(gh pr view *)", "Bash(gh pr diff *)", "Bash(gh pr list *)", "Bash(gh issue view *)",
                 "Bash(gh issue list *)", "Bash(gh search *)"]:
        check(want in rules, "許可ルールに無い: " + want)
    check(not any("gh api" in r or "git grep" in r for r in rules), "gh api か git grep が許可に入った")
    check(not any(r.startswith(("Edit", "Write")) for r in rules), "書き込みの許可が残った %r" % rules)
    check("never edit files" in after("--system-prompt").lower() and "outputFile" in after("--system-prompt"),
          "system prompt が出力のファイルの path を返させない")
    # 子は待つ手を持たないので、待たずにターンを終えさせる（前の「終わるまでターンを終えるな」は守れなかった）
    check("end your turn with no output" in sysprompt and "end your turn while" not in sysprompt,
          "system prompt が待たずにターンを終えさせない")
    deny = argv[argv.index("--disallowedTools") + 1:argv.index("--permission-mode")]
    check(deny == ["Bash(git *--output*)", "Bash(git grep *)"], "禁止のルール %r" % deny)
    ag = json.loads(after("--agents"))
    keys = "Purpose W1 W2 W3 W4 W6 Redig W7 W8 Lines W9 W10answers W10fixes Remove Quotes".split()
    check(sorted(ag) == sorted("my-turn-" + k for k in keys), "役の一覧 %r" % sorted(ag))
    for name, a in ag.items():
        check("model" not in a and "effort" not in a, name + " に model/effort")
        check(a["omitClaudeMd"] is True and a["description"] and a["prompt"], name + " の定義")
        check("Write" not in a["tools"] and "Edit" not in a["tools"], name + " の Write")
        check((a["tools"] == []) == (name == "my-turn-W2"), name + " の tools の空")
        web = "WebFetch" in a["tools"] and "WebSearch" in a["tools"]
        check(web == (name not in ("my-turn-W2", "my-turn-Quotes")), name + " の web のツール")
    check(ag["my-turn-Quotes"]["tools"] == ["Bash"] and "Read" in ag["my-turn-Quotes"]["disallowedTools"], "Quotes のツール")
    saved = json.load(open(argsf, encoding="utf-8"))
    check(saved["roles"] == {k: "my-turn-" + k for k in keys} and saved["pr"] == 7, "args-headless の roles")
    check(saved.get("caller") == "attention:my-turn-deep", "args-headless に起動の合図（caller）が無い")
    check(not os.path.exists(os.path.join(fdir, "seen.json")), "dry-run が起動した")


def _headless_models(e, st):
    """偽の claude で本番を回す run_raw・run_with を作り、費用・認証の段・来たモデルを見る。"""
    fdir, launch, rd = st.fdir, st.launch, st.rd
    # 本番: 偽の claude
    canned = {"is_error": False, "result": "```json\n{\"stopped\": \"W1\"}\n```", "total_cost_usd": 1.25, "duration_ms": 4321,
              "modelUsage": {"claude-sonnet-4-6": {}, "us.anthropic.claude-opus-4-7-v1:0": {}, "claude-weird-1": {}}}

    def run_raw(text, *extra):
        """偽の claude の標準出力を text にして、1 回起動する。"""
        with open(os.path.join(fdir, "canned.json"), "w") as f:
            f.write(text)
        return launch(*extra)

    def run_with(result, *extra):
        """偽の claude の答えの result を替えて、1 回起動する。"""
        canned["result"] = result
        return run_raw(json.dumps(canned), *extra)

    rc, s = run_with(canned["result"], "--budget-usd", "5")
    check(rc == 0 and s["ok"] is True and s["exit"] == 0, "real run %r" % s)
    check(s["costUsd"] == 1.25 and s["durationMs"] == 4321, "cost/duration")
    check(s["auth"] == "inherited(CLAUDE_CODE_OAUTH_TOKEN)", "認証の段 %r" % s.get("auth"))
    check(s["output"] == os.path.join(rd, "7-headless.json"), "output 名")
    check(s["materials"] == os.path.join(rd, "7-materials.json")
          and json.load(open(s["materials"])) == {"stopped": "W1"}, "materials")
    # Bedrock の形の名（us.anthropic.claude-opus-…）も opus に数える
    check(s["models"]["used"] == ["claude-sonnet-4-6", "us.anthropic.claude-opus-4-7-v1:0", "claude-weird-1"], "used")
    check(s["models"]["unexpected"] == ["claude-weird-1"], "unexpected %r" % s["models"])
    # 数え（counts）の無い答え（W1 で止まった形）は、来なかったモデルを数えない
    check(s["models"]["expectedMissing"] is None, "expectedMissing %r" % s["models"])
    seen = json.load(open(os.path.join(fdir, "seen.json")))
    check(os.path.realpath(seen["cwd"]) == os.path.realpath(e.work), "cwd が workdir でない")
    check("CLAUDE_FOO" not in seen["env"] and "ANTHROPIC_BAR" not in seen["env"]
          and "CLAUDE_CONFIG_DIR" in seen["env"] and "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK" in seen["env"]
          and "CLAUDE_CODE_OAUTH_TOKEN" in seen["env"] and "CLAUDE_TOKEN_HELPER" not in seen["env"]
          and "ANTHROPIC_VERTEX_PROJECT_ID" in seen["env"] and "ANTHROPIC_DEFAULT_OPUS_MODEL" not in seen["env"]
          and "CLAUDE_CODE_CLIENT_CERT" in seen["env"], "子の環境")
    st.canned, st.run_raw, st.run_with, st.seen = canned, run_raw, run_with, seen


def _headless_records(e, st):
    """止まらずに終わった回の記録と、書けない回・版の違う戻り値。"""
    seen, rd, run_with, args_json = st.seen, st.rd, st.run_with, st.args_json
    # 親が 10 分の既定を持っていても、子は Workflow の終わりまで待つ（PR #2574 の打ち切り）
    check(seen["bgWait"] == "0", "子の待つ上限 %r" % seen["bgWait"])
    check(seen["argv"][seen["argv"].index("--max-budget-usd") + 1] == "5", "budget の指定")
    # 止まらずに終わった回: 子は Workflow の出力のファイルの path だけを返し、台本がそこから記録を書く
    rec = os.path.join(rd, "7.json")
    wf_out = os.path.join(e.tmp, "wf.output")
    body_rec = {"version": 3, "pr": 7, "nodes": [{"id": "n1"}], "recordPath": "stale",
                "counts": {"stages": {"W6": {"started": 1, "returned": 1, "null": [], "models": ["sonnet"]},
                                      "W3": {"started": 0, "returned": 0, "null": [], "models": ["fable"]},
                                      "Quotes": {"started": 1, "returned": 1, "null": [], "models": ["haiku"]}},
                           "allNull": []}}
    with open(wf_out, "w", encoding="utf-8") as f:
        json.dump({"summary": "done", "agentCount": 3, "result": json.dumps(body_rec)}, f)
    rc, s = run_with(json.dumps({"outputFile": wf_out}))
    want = {k: v for k, v in body_rec.items() if k != "recordPath"}
    check(rc == 0 and s["ok"] is True and s["record"] == rec and json.load(open(rec)) == want
          and json.load(open(s["materials"])) == want, "出力のファイルから書いた記録 %r" % s)
    # 来なかったモデルは、回った段（W6 の sonnet と Quotes の haiku）の物だけ。回らなかった W3 の fable は数えない
    check(s["models"]["expectedMissing"] == ["haiku"], "回った段のモデル %r" % s["models"])
    # 子が戻り値の全体を返した回も、同じく記録を書く
    os.unlink(rec)
    rc, s = run_with(json.dumps(want))
    check(rc == 0 and s["ok"] is True and json.load(open(rec)) == want, "戻り値の全体から書いた記録 %r" % s)
    # 版の違う戻り値は記録にしないが、材料は捨てない
    os.unlink(rec)
    rc, s = run_with(json.dumps({**want, "version": 1}))
    check(rc == 1 and s["ok"] is False and s["record"] is None and not os.path.exists(rec) and isinstance(s["message"], str)
          and json.load(open(s["materials"]))["version"] == 1, "版の違う戻り値 %r" % s)
    # 記録を書けない（files.record の親がファイル）: 材料は書き、record は返さない
    blocker = os.path.join(e.tmp, "blocker")
    open(blocker, "w").close()
    orig_args = open(args_json, encoding="utf-8").read()
    bad = json.loads(orig_args)
    bad["files"]["record"] = os.path.join(blocker, "7.json")
    with open(args_json, "w", encoding="utf-8") as f:
        json.dump(bad, f)
    rc, s = run_with(json.dumps(want))
    with open(args_json, "w", encoding="utf-8") as f:
        f.write(orig_args)
    check(rc == 1 and s["ok"] is False and s["record"] is None and isinstance(s["message"], str)
          and json.load(open(s["materials"])) == want, "書けない記録 %r" % s)


def _headless_failures(e, st):
    """出力が読めない・Workflow の失敗・JSON でない・上限の額・認証の失敗。"""
    run_with, run_raw = st.run_with, st.run_raw
    # 出力のファイルが読めない
    rc, s = run_with(json.dumps({"outputFile": os.path.join(e.tmp, "none.output")}))
    check(rc == 1 and s["ok"] is False and s["materials"] is None and "none.output" in s["message"], "読めない出力のファイル %r" % s)
    # Workflow の呼び出しが失敗した回: 子の答えの訳が message に出る
    rc, s = run_with(json.dumps({"workflowError": "scriptPath rejected"}))
    check(rc == 1 and s["ok"] is False and "scriptPath rejected" in s["message"], "workflowError %r" % s)
    # result が JSON でない
    rc, s = run_with("just text")
    check(rc == 1 and s["materials"] is None and s["ok"] is False and s["message"], "materials なし %r" % s)
    # JSON だが Workflow の返り値でない（Workflow が断られた回の子の答えの形）
    rc, s = run_with(json.dumps({"recordWritten": False, "error": "rejected"}))
    check(rc == 1 and s["materials"] is None and s["ok"] is False, "返り値でない JSON %r" % s)
    # 上限の額で止まった回: Workflow も止められたと言い、「動かなかった」と取り違えさせない
    rc, s = run_raw(json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
                                "errors": [], "total_cost_usd": 100.2, "modelUsage": {}}))
    check(rc == 1 and s["ok"] is False and s["materials"] is None and "--budget-usd" in s["message"]
          and "100" in s["message"], "上限の額で止まった回 %r" % s)
    # 出力が JSON でない（途中で切れた形。1 行の短い答えは認証の失敗の形なので、複数の行にする）
    rc, s = run_raw('{"type": "result",\n "result": "cut')
    check(rc == 1 and s["ok"] is False and s["message"] and s["authFailed"] is False, "壊れた出力 %r" % s)
    # 認証の失敗（終了の値 0 の 1 行）は上限の額のせいにしない
    rc, s = run_raw("Failed to authenticate: OAuth session expired")
    check(rc == 1 and s["ok"] is False and s["authFailed"] is True
          and "OAuth session expired" in s["message"], "認証の失敗 %r" % s)


def _headless_routes(e, st):
    """Foundry の経路と、照合の台本の path に規則の字が在る形。"""
    canned, env, run_raw, args_json, rd, QC, launch = st.canned, st.env, st.run_raw, st.args_json, st.rd, st.QC, st.launch
    # Foundry の経路: 親の環境をそのまま継ぎ、Keychain や OAuth の鍵の段を選ばない（claude_auth が継ぐ経路に数える）
    canned["result"] = "```json\n{\"stopped\": \"W1\"}\n```"
    saved = {k: env.pop(k) for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") if k in env}
    env["CLAUDE_CODE_USE_FOUNDRY"] = "1"
    rc, s = run_raw(json.dumps(canned))
    del env["CLAUDE_CODE_USE_FOUNDRY"]
    env.update(saved)
    check(rc == 0 and s["auth"] == "inherited(CLAUDE_CODE_USE_FOUNDRY)", "Foundry の認証の段 %r" % s)
    # 照合の台本の path に規則の字（空白・かっこ）が在る: 照合の許可を組まずに起動する（照合の段は断られ、
    # Workflow が確かめていない根拠として数えて残す）
    for bad in ("/p q/run-python.sh", "/p(1)/run-python.sh"):
        with open(args_json, "w", encoding="utf-8") as f:
            json.dump({"pr": 7, "workdir": e.work, "prep": {"recordDir": rd, "scriptPath": "/x/workflows/my-turn-dig.js",
                                                             "quoteCheck": {**QC, "runPython": bad}}}, f)
        rc, d = launch("--dry-run")
        rules = d["argv"][d["argv"].index("--allowedTools") + 1:]
        check(rc == 0 and not any("--quotes" in r for r in rules), "規則の字の path %r %r" % (bad, rules))


def case_headless():
    QC = {"runPython": "/p/scripts/run-python.sh", "prep": "/p/scripts/my-turn-prep.py"}

    def body(e):
        st = types.SimpleNamespace(QC=QC)   # 段から後ろの段へ渡す値
        for step in (_headless_dry_run, _headless_argv, _headless_models, _headless_records, _headless_failures,
                     _headless_routes):
            step(e, st)
    if not POSIX:
        return skip("headless")
    with_env(body)
