#!/usr/bin/env python3
"""deliver ノード: 依頼と結果報告（会社の形の設計 4.5・4.10 の 3・9.2）の中身。宛先と依頼元の窓を決め、要約の項目を確かめ、受信箱に
記録を残し、会話に渡す 1 行を作る（窓には打たず、ログの知らせとして待ち受けが渡す）。流れ（どの順に呼ぶか）は orders.py が持つ。
宛先と依頼元の窓の決め方は deliver_target.py、頭書きの読み・書き方の文は deliver_front.py、頭書きの無い古い物の読みは deliver_legacy.py に分けた
（このファイルは要約の項目の検査・受信箱の記録・結果報告の検査・会話に渡す 1 行・Stop フックの判定を持つ）。

- 宛先: 「会社/役」か部署の名前か会社の名前。会社を省けば頼む側の会社。部署の名前（属性 company.name）が先に当たる。会社の名前
  だけなら、その会社の窓口（本社の、--desk で名付けた会話）に届ける。役で宛てたときは、その役の
  always の部署（company.lifecycle=persistent）に届け、無ければ新しく立てる（4.10 の 1・2。畳む部署はタスクごとに立てる）。
- 依頼元の窓: 部署の属性 company.boss-session（頼んだ会話の id）、無ければ company.boss と company.boss-account から会話の一覧で
  引いた会話を、herdr のペインと結ぶ。結び方は、その会話を持つ部署の窓、ペインの会話の印（agent_session）と場所が合うもの、
  頼んだときのペイン（company.boss-pane）の順。ペインの会話の印は裏の会話の attach の窓では別の会話の id を指すことがある
  （2026-10-16 に herdr 0.9.3 で見た）ので、場所が合わない物は使わない。
- 要約の項目: 既定は「結論」「決め手」「未解決の質問」「ブランチ」。会社の形（.claude/company.toml か設定の置き場の同じ書き方のファイル）の
  [[roles]] の deliver で役ごとに替えられる（読むのは role ノード）。項目は見出し（`## 結論`）か行の頭の札（`結論: …`）で書く。結論は 3 行以内、
  決め手は原典の URL を含むこと、ほかは空でないこと。ブランチは書かなければ部署のブランチを機械が足す。
- 結果報告の検査: 役の deliver_check（会社の形）のコマンドを、項目を確かめた後に部署の作業場のルートで走らせる（gate）。何を確かめるかは会社の
  側のスクリプトが持ち、ここは決め打ちしない。0 以外で終われば送らない。
- 受信箱: 依頼元の会社の共通の .git の中の company/inbox（INBOX）。commit されず、部署の worktree を消しても残り（4.10 の 1。
  部署ごとの .git/worktrees/<部署> は git worktree remove で一緒に消える）、勤め先のリポジトリの .gitignore も触らない。
  タスクと結果報告の本文を 1 件 1 ファイルで置き、log.jsonl に誰が誰に何を頼み何が返ったかを 1 行ずつ足す。
- Stop フック: 部署（company.role の在る場所）の会話で、受けたタスク（company.ask）の結果報告（company.delivered）が完了していなければ、
  止まる前に結果報告のコマンドで返すよう差し戻す（外の状態を待つ部署へは、待つ仕掛けの置き方 OUTSIDE_WAIT も足す）。同じ会話・同じタスクで差し戻すのは STOP_LIMIT 回まで（使い切って止まるときは、依頼元へ
  stall_line の知らせを 1 度置く。stops.stalled）。裏の処理（裏の Bash・サブエージェント）が
  動いている間と、その終わりの知らせが会話に渡る前は差し戻さない（どう見るかは claudex_talk.resumers。知らせで会話が再開しなければ、待ち受けが少し待って同じ差し戻しを送る。wake_warm.Late）。結果報告した後の差し戻し（メインブランチに入れていない・終わりの印が無い）は
  endings.stop_after が持つ。
"""

import hashlib
import json
import os
import re
import shlex
import time
import uuid

import deliver_front
import filex
import gitx
from taskcore.ledger import INBOX, LOG, closed_ids, common_of_inbox, inbox_of, open_asks  # noqa: F401  芯へ移した名前を、呼ぶ側のため読み直して出す
from taskcore.questions import OWNER_KEYS  # noqa: F401

DEFAULT_ITEMS = ("結論", "決め手", "未解決の質問", "ブランチ")
BRANCH_ITEM = "ブランチ"                 # 書かなければ部署のブランチを機械が足す項目
OPEN = "未解決の質問"                      # 頭書きの open から作る項目（本文に見出しで書かない）
# 頭書きの review から作る項目（本文に見出しで書かない）。既定の項目に入れず、会社の形の役の deliver に書いた役だけに求める（コードを
# 直さない調べものの役には要らない）。main に入れる前に、会話の文脈を持たない見直し役に変更を見せたかを、結果報告で機械が確かめる
# （Anthropic の evaluator の、作り手と別の見直し役が判定の語を 1 行目に返す形。https://github.com/anthropics/cwc-long-running-agents/blob/main/claude-code-config/.claude/agents/evaluator.md ）
REVIEW = "見直し"
# 項目の前の名前 → 今の名前（IT の定着語に替える前の名前。前の版の役の本文や会社の形の deliver に従って書いた要約も通す）
ITEM_ALIASES = {"枝": BRANCH_ITEM, "残った疑問": OPEN}
CONCLUSION_ITEM, CONCLUSION_LINES = "結論", 3
URL_ITEMS = ("決め手",)            # 原典の URL を含むこと
URL = re.compile(r"https?://\S+")
SHORT_TEXT = 400                  # これより長いか改行を含むタスクの文は、本文を窓に打たず受信箱のファイルを指す
STOP_LIMIT = 3                    # 同じ会話・同じタスクで Stop フックが差し戻す上限


# ---- 受信箱と記録 ----

def digest(text):
    """タスクの本文の指紋（前後の空白を除いた字の sha256）。同じ中身のタスクを 2 度積まない見分けに使う。"""
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def new_id(now, rand=None):
    """タスク番号。時刻（UTC）と短い乱数。"""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
    return f"{stamp}-{rand or uuid.uuid4().hex[:6]}"


def put(inbox, name, text):
    """受信箱に本文を 1 件置き、そのパスを返す。"""
    os.makedirs(inbox, exist_ok=True)
    path = os.path.join(inbox, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    return path


def log(inbox, record):
    """受信箱のログ（log.jsonl）に 1 行足す（ロックを持って足す。filex.append_line）。"""
    filex.append_line(os.path.join(inbox, LOG), json.dumps(record, ensure_ascii=False, sort_keys=True))


def records(inbox):
    """受信箱のログの行の並び。書きかけの最後の行（改行の前）は読まない（待ち受けが読む間に書かれることがある）。読めない行は飛ばし、
    標準エラーに知らせる（filex.read_jsonl。黙って飛ばすと、その行のタスクや結果報告が無かったのと同じに見える）。"""
    path = os.path.join(inbox, LOG)
    got = filex.read_jsonl(path)
    if got.bad:
        filex.warn("注記: " + filex.bad_text(path, got.bad) + "（その行を飛ばして読んだ）")
    return got.rows


# 保留にしたタスク（--wait <訳> --park）: JSON の並び。1 件は {id, why, at, boss, boss-session, boss-account, boss-pane, boss-inbox}
PARKED = "parked"


def parked_of(attrs, strict=False):
    """部署の属性 company.parked の並び（保留にしたタスク）。読めない（JSON でない・id の在る物の並びでない）とき、strict なら
    gitx.AttrError（書き足す道が、空として上書きして保留のタスクを消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.get(PARKED) or "[]"
    try:
        got = json.loads(raw)
        ok = isinstance(got, list) and all(isinstance(x, dict) and isinstance(x.get("id"), str) and x["id"] for x in got)
    except ValueError:
        ok = False
    if ok:
        return got
    why = f"部署 {attrs.get('name') or '?'} の属性 company.{PARKED} が保留のタスクの JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitx.AttrError(why + f"。git config --worktree company.{PARKED} で直してから打ち直す")
    filex.warn(f"注記: {why}。保留のタスクは無いものとして読んだ")
    return []


# 依頼元の属性（--ask が部署に書き、保留の件にも写す 5 つ）
BOSS_KEYS = ("boss", "boss-session", "boss-account", "boss-pane", "boss-inbox")

# その作業場が結果報告の行を書いた受信箱の並び（JSON）。結果報告の行は依頼元の受信箱にだけ在り、作業場の会社のログからは、ほかの行が
# その受信箱を指していないとたどれない。依頼の無い結果報告（ask が null）や、後で別の会社の依頼を受けて company.boss-inbox が
# 替わった後も、その作業場の結果報告を引けるよう、--deliver が書いた先を控える（2026-12-06、arsenal の部署が my_notes へ出した結果報告の
# 持ち主の問いが、その部署の会話に 1 度も添えられなかった。タスク 7e5ec5）
DELIVERED_TO = "delivered-to"


def delivered_to(attrs, strict=False):
    """部署の属性 company.delivered-to の受信箱の並び。読めない（JSON の字の並びでない）とき、strict なら gitx.AttrError（書き足す道が、
    空として上書きして前の控えを消さない）、ほかは標準エラーに知らせて空。"""
    raw = attrs.get(DELIVERED_TO) or "[]"
    try:
        got = json.loads(raw)
    except ValueError:
        got = None
    if isinstance(got, list) and all(isinstance(x, str) and x for x in got):
        return got
    why = f"部署 {attrs.get('name') or '?'} の属性 company.{DELIVERED_TO} が受信箱の JSON の並びでない（{raw[:120]}）"
    if strict:
        raise gitx.AttrError(why + f"。git config --worktree company.{DELIVERED_TO} で直してから打ち直す")
    filex.warn(f"注記: {why}。結果報告を書いた受信箱は無いものとして読んだ")
    return []


def place_inboxes(common, attrs):
    """その作業場の行（出した結果報告・頼んだタスク）を引く起点の受信箱の並び: 作業場の会社の受信箱、依頼元の受信箱（company.boss-inbox）、
    結果報告を書いた受信箱（company.delivered-to）。ここから todo.inboxes_from で行が指すほかの受信箱へたどる。common が無ければ作業場の会社の物は除く。"""
    got = ([inbox_of(common)] if common else []) + ([attrs["boss-inbox"]] if attrs.get("boss-inbox") else []) + delivered_to(attrs)
    return list(dict.fromkeys(got))


WAITING, WAITING_WHY = "waiting", "waiting-why"   # 人の回答待ちの印（--wait）。値はタスク番号と訳


def park_marks(attrs, why, at):
    """部署の今のタスク（属性 company.ask）を回答待ちのまま保留にする属性の書き換え（--wait <訳> --park と、回答待ちのタスクを持つ部署に
    順番待ちが来たときの待ち受け〔wake_hook〕が使う）。(書く属性, 保留の件)。受けたタスクと依頼元を company.parked に移し、今のタスクを空ける
    （次のタスクを受けられる）。結果報告済みの印は書かない（タスクはログで回答待ちのまま閉じない）。保留の並びを読めなければ gitx.AttrError。"""
    entry = {"id": attrs["ask"], "why": why, "at": at, **{k: attrs.get(k) for k in BOSS_KEYS}}
    kept = [p for p in parked_of(attrs, strict=True) if p["id"] != entry["id"]]
    return ({PARKED: json.dumps(kept + [entry], ensure_ascii=False), "ask": None, "ask-digest": None, WAITING: None,
             WAITING_WHY: None, **{k: None for k in BOSS_KEYS}}, entry)


def park_record(attrs, cwd, why, at, auto=None):
    """保留にしたことをログに残す kind waiting の行（parked が true）。auto は、待ち受けが自分で保留にしたときの訳。"""
    return {"id": attrs["ask"], "kind": "waiting", "at": at, "why": why, "parked": True,
            "from": {"name": attrs.get("name"), "session": attrs.get("session"), "place": cwd}, **({"auto": auto} if auto else {})}


def unsure_problems(items):
    """未解決の質問の外の項目に「要確認」が在れば、その違反の並び（頭書きの [[open]] に移して担当者を付ける。my_notes の決まりを移した）。"""
    return [f"「{name}」に「要確認」がある。頭書きの [[open]] に移して holder（担当者）を付ける" for name, body in items.items()
            if name != OPEN and "要確認" in (body or "")]


# ---- 要約の項目 ----

def required_items(role):
    """その役の必須の項目。role は会社の形の役の項目（role ノードが [[roles]] から読んだ物。無ければ None）で、deliver が有れば
    それを、無ければ既定の項目を使う。"""
    return [ITEM_ALIASES.get(x, x) for x in (role or {}).get("deliver") or DEFAULT_ITEMS]


# 既定の項目の英語の名前（見出しを英語で書いても同じ項目に当たる。大文字と小文字は見ない）
ENGLISH = {"conclusion": "結論", "evidence": "決め手", "open questions": OPEN, "branch": BRANCH_ITEM}
TIGHT = re.compile(r"^ {0,3}(#{1,6})(\S.*?)[ \t]*$")   # # の後ろに空白の無い行（CommonMark では見出しでない。決まった項目の名前のときだけ見出しに読む）
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
PREAMBLE = ""   # parse が返す、最初の見出しの前の字の鍵


def canon(name):
    """見出しの名前 → 項目の名前（飾りの ** と終わりの「:」を外し、前の名前・英語の名前を今の名前に替える）。"""
    name = name.strip().strip("*").strip().rstrip(":：").strip().strip("*").strip()
    return ITEM_ALIASES.get(name) or ENGLISH.get(name.casefold()) or name


def parse(text, names=()):
    """要約の本文（頭書きを除いた物）から {項目: 本文}。項目は見出し（`## 結論`）で始まり、次の同じか浅い見出しまで続く（深い見出しと
    コードブロックの中は本文）。見出しの名前は決まった項目でなくても落とさない（決まった項目の外の見出しのセクションを、知らせずに落として
    送っていた。タスク番号 6a65a9）。names（決まった項目）だけは行の頭の札（`結論: …`）でも始められる。前の名前・英語の名前で書いた物は今の
    名前で返す。最初の項目の前に字が在れば、それを PREAMBLE の鍵で返す（送る側が止める）。"""
    known = set(names) | {old for old, new in ITEM_ALIASES.items() if new in names}
    alt = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    # 行の頭の札は日本語の名前だけ（英語の名前を札に読むと、本文の「Branch: …」の行で項目が切り替わる）
    label = re.compile(rf"^\s*(?:[-*]\s+)?(?:\*\*)?({alt})(?:\*\*)?\s*[:：]\s*(.*)$") if known else None
    items = set(names) | {OPEN}   # 深さに依らず項目を始める見出し（「# 結果報告」の下の「## 結論」も、「### 未解決の質問」も項目にする）
    out, cur, level, fence = {PREAMBLE: []}, PREAMBLE, 0, None
    for line in text.splitlines():
        f = FENCE.match(line)
        if fence:
            fence = None if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) else fence
        elif f:
            fence = f.group(1)
        else:
            h = deliver_front.HEADING.match(line)
            h = h if h and h.group(2) else (t if (t := TIGHT.match(line)) and canon(t.group(2)) in items else None)
            if h and (cur == PREAMBLE or len(h.group(1)) <= level or canon(h.group(2)) in items):
                cur, level = canon(h.group(2)), len(h.group(1))
                out.setdefault(cur, [])
                continue
            m = label.match(line) if label else None
            if m:
                cur, level = canon(m.group(1)), 6
                out.setdefault(cur, []).append(m.group(2))
                continue
        out[cur].append(line)
    got = {k: "\n".join(v).strip() for k, v in out.items()}
    if not got[PREAMBLE]:
        del got[PREAMBLE]
    return got


def check(items, required):
    """欠けている項目の訳の並び（空ならそろっている）。"""
    out = []
    for name in required:
        body = items.get(name, "")
        if not body:
            out.append(f"{name}（頭書きの open が無い。疑問が無ければ open = []）" if name == OPEN else
                       f"{name}（頭書きの [review] が無い。まだなら、main に入れる前の見直しとして今ブランチの差分を見直し役に見せ、"
                       "直しを main に入れてから書く。見せないなら by = \"none\" と why に訳）" if name == REVIEW else f"{name}（無いか空）")
        elif name == CONCLUSION_ITEM and len([x for x in body.splitlines() if x.strip()]) > CONCLUSION_LINES:
            out.append(f"{name}（{CONCLUSION_LINES} 行を超える）")
        elif name in URL_ITEMS and not URL.search(body):
            out.append(f"{name}（原典の URL が無い）")
    return out


GATE_TAIL = 20   # 結果報告の検査が通らなかったとき、部署に返す検査の出力の終わりの行数


def child_env(env=None):
    """シェルの字で走らせる子に渡す環境。子の Python の標準入出力を UTF-8 にする（入力の JSON を UTF-8 で渡し、出力を UTF-8 で読むので、
    Windows の既定の符号〔cp1252・cp932〕のままだと日本語の入力を読み違え、日本語を print して UnicodeEncodeError で落ちる）。"""
    return {**(os.environ if env is None else env), "PYTHONIOENCODING": "utf-8"}


def gate(command, place, payload, runner):
    """結果報告の検査。command（シェルの字）を place（部署の作業場のルート）で走らせ、payload（role・ask・boss・branch・place・items・open・summary・
    version。boss は返し先の依頼元の名前で、--handover で移した依頼元は後継に読み替えた後の物）を JSON で標準入力に渡す。(終了の値, 標準出力と標準エラーの終わりの GATE_TAIL 行)。0 なら通った、0 以外なら送らない。
    runner は subprocess.run（このノードは subprocess を持たないので、流れの orders.py が渡す）。"""
    p = runner(command, shell=True, cwd=place, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
               text=True, encoding="utf-8", errors="replace", env=child_env())
    both = (p.stdout or "") + (p.stderr or "")
    return p.returncode, "\n".join(both.rstrip().splitlines()[-GATE_TAIL:])


def absent_files(command, place):
    """結果報告の検査のコマンドの字のうち、place からの相対のファイルの名に見えて（/ を含むか拡張子を持つ）place に無い物の並び。会社の形は
    origin のメインブランチから読むが、検査は部署の作業場で走るので、台本の入る前のメインブランチから切ったブランチでは台本が無い（2026-10-17 に my_notes の
    調べものの結果報告が tools/deliver_check.py が無くて止まった）。"""
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    return [w for w in words if not w.startswith("-") and not os.path.isabs(w) and ("/" in w or os.path.splitext(w)[1])
            and not os.path.exists(os.path.join(place, w))]


def summary_text(items, required):
    """受信箱に置く要約の本文（項目の順は必須の並び、その後に書かれた順）。"""
    order = list(required) + [k for k in items if k not in required]
    return "\n\n".join(f"## {k}" + (f"\n{items[k]}" if items[k] else "") for k in order if k in items)


def flat(text):
    return " / ".join(x.strip() for x in text.splitlines() if x.strip())


# ---- 会話に渡す 1 行（ログの知らせの文） ----

def deliver_command(run):
    """run は dispatch.py を起動する字（引用符付きの Python と dispatch.py のパス。roster.RUN）。"""
    return f"{run} --deliver <要約のファイル>"


def rules_of(required):
    """要る項目に付く決まりの短い文の並び（返し方の文に添えて、部署が送り返されてから知ることを減らす）。"""
    out = []
    if OPEN in required:
        out.append(f"{OPEN}は見出しでなく、頭書き（1 行目と閉じの行が +++ の TOML）の [[open]] に question と holder で 1 件ずつ書く"
                   "（無ければ open = []）")
    if REVIEW in required:
        out.append(f"{REVIEW}は見出しでなく、頭書きの [review] に by（{'・'.join(deliver_front.REVIEWERS)}）と verdict（{'・'.join(deliver_front.VERDICTS)}）で書く"
                   f"（{deliver_front.NO_REVIEW} と {deliver_front.PASS} でない判定には why に訳）")
    if CONCLUSION_ITEM in required:
        out.append(f"{CONCLUSION_ITEM}は {CONCLUSION_LINES} 行以内")
    out += [f"{name}には原典の http(s) の URL が要る（無い URL や、決め手でない URL を足さない）" for name in required if name in URL_ITEMS]
    if BRANCH_ITEM in required:
        out.append(f"{BRANCH_ITEM}は書かなければ機械が足す")
    return out


def tail(required, run):
    """タスクの後ろに付ける、返し方の 1 文。要る項目と、その項目に付く決まり（URL が要るか など）を書く。"""
    rules = rules_of(required)
    return (f" 終わったら、要約を {'・'.join(required)} の項目で書いたファイルにして、{deliver_command(run)} で"
            "依頼元へ返す（項目が足りなければ送られずに返ってくる" + (f"。{'・'.join(rules)}" if rules else "") + "）。")


def ask_line(ask_id, sender, text, file, required, run):
    """宛先の部署の会話に渡す 1 行。短い文は本文ごと、長い物は受信箱のファイルを指す。
    「その通りに」とは書かない（タスクに異論を返してよいかは会社の形の役の本文が決める。タスクの文がそれを打ち消さないように）。"""
    head = f"タスクです（タスク番号 {ask_id}、{sender} から）: "
    body = text if text and "\n" not in text and len(text) <= SHORT_TEXT else f"{file} を読んで進めてください。"
    return head + body + tail(required, run)


def deliver_line(ask_id, sender, branch, items, required, path):
    """依頼元の会話に渡す 1 行（要約を本文ごと。全文は受信箱）。"""
    order = list(required) + [k for k in items if k not in required]
    body = " ".join(f"【{k}】{flat(items[k])}" for k in order if items.get(k))
    return f"結果報告です（タスク番号 {ask_id or '-'}、{sender}・ブランチ {branch or '-'} から）: {body} （全文: {path}）"


# ---- Stop フック ----

# 外の状態（PR の検査・マージキュー・ほかの PR のマージ）を待つ部署への、待つ仕掛けの置き方。部署だけが読む文なので英語。
# 2026-11-28 に guided-resolver の部署が、gates の waitgate に until と sleep の待ちのループを止められて「待つ仕掛けが置けない」と読み、
# 待ちを依頼元へ渡す結果報告をして止まった（my_notes のタスク 7eb034）。waitgate が止めるのは sleep を回す while・until で、回数の決まった for は通す
# terms: english-begin
OUTSIDE_WAIT = (
    "If you are waiting for an outside state (a PR's checks, the merge queue, another PR's merge), nothing wakes you unless you "
    "place a waiter before you end the turn: run a command that ends when the state changes with run_in_background, e.g. "
    "`gh pr checks <N> --watch` for checks, or a bounded loop for a state with no waiting command, e.g. "
    "`for i in $(seq 1 120); do s=$(gh pr view <N> --json state -q .state); [ -n \"$s\" ] && [ \"$s\" != OPEN ] && break; sleep 60; done; echo $s` "
    "(the waitgate hook blocks while/until loops that sleep, not a for loop with a fixed count; if the loop runs out, check and "
    "place it again). Do not deliver only to hand the waiting over to the asker."
)
# terms: english-end


def stop_verdict(payload, attrs, count, run):
    """差し戻すなら、その訳の文。差し戻さないなら None。count はこの会話・このタスクで差し戻した回数。
    部署が --wait で人の回答待ちにしたタスク（company.waiting が今のタスク）は促さない（人がその会話に打つと印が外れ、また促す）。"""
    if not attrs.get("role"):
        return None
    ask = attrs.get("ask")
    if not ask or attrs.get("delivered") == ask or attrs.get("waiting") == ask:
        return None
    sid = payload.get("session_id")
    if attrs.get("session") and sid and attrs["session"] != sid:
        return None   # 同じ作業場の別の会話（部署の会話ではない）
    if count >= STOP_LIMIT:
        return None
    boss = attrs.get("boss") or "the asker"
    # 本文の場所も添える。タスクを渡した字が会話に届かなくても、この差し戻しで本文へたどれる（my_notes のタスク 4bae53 は、起動し直した
    # 会話がタスク番号だけを見て、本文を読まずに「受けているタスクは無い」と結果報告した）。部署だけが読む文なので英語で書く（ルートの CLAUDE.md の「会話」）
    file = os.path.join(attrs.get("boss-inbox") or "", f"{ask}-ask.md")
    # terms: english-begin
    body = f"The ask's text is at {file} (read it first if you have not). " if attrs.get("boss-inbox") and os.path.isfile(file) else ""
    return (f"You have not delivered ask {ask} yet. {body}Before you stop, write a summary to a file and send it to {boss} with "
            f"{run} --deliver <summary-file> (the command names any missing sections). If something keeps you from finishing, "
            "write it as an open question in the summary and deliver anyway "
            f"(this send-back fires up to {STOP_LIMIT} times; this is #{count + 1}). If you are only waiting for background work "
            "(run_in_background Bash or Agent) to finish, you may end the turn (this send-back does not fire while it runs, and its "
            "completion notification wakes the conversation). " + OUTSIDE_WAIT)
    # terms: english-end


def stall_line(attrs, run):
    """部署がタスクを結果報告しないまま Stop フックの差し戻しを使い切ってターンを終えたとき、依頼元へ渡す知らせの 1 行。差し戻しの後は
    会話を再開させる物が無く、部署は知られずに止まる（2026-10-26 の見渡し。順番待ちのタスクが 45 分渡らなかった。タスク番号 3ddd8e）。"""
    ask, name = attrs.get("ask"), attrs.get("name") or "部署"
    return (f"止まった知らせです: {name} はタスク番号 {ask} のタスクを結果報告しないまま、止まる前の差し戻し（{STOP_LIMIT} 回）を使い切って"
            f"ターンを終えた。部署の会話を再開させる物はもう無い。続けさせるなら {run} --note {ask} --text '<続けてほしいこと>' で足しを"
            "送ると、部署の会話が再開する。")


def stop_count_path(tmp_dir, session_id, ask):
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", f"{session_id}-{ask}")
    return os.path.join(tmp_dir, "works-dispatch-stop", safe)
