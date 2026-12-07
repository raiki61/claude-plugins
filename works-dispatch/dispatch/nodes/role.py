#!/usr/bin/env python3
"""role ノード: 会社の形のファイル（tree.read_info が見つけた物）から、役の項目と gh のアカウントを読み、部署に渡す物を組み立てる。書くのは、部署を起動するときの設定のファイル 1 つ（write_settings）だけ。

会社の形の設計（docs/specs/2026-10-16-company-shape-design.md）の 4.7（役ごとに起動時の文脈を絞る）と 4.8（役の渡し方）に当たる。
役は会社の形の [[roles]] に 1 つずつ書く。フィールドは次のとおり（一覧は known_keys.COMPANY）。知らないフィールドと外したフィールドは
読まず、役の項目の odd に名前を残す（注記は tree.read_info が出す）。odd の有る役へは、--deliver も --ask も送らない（その役の結果報告とタスクの
ゲート〔deliver_check・holders・ask_check・ask_holders〕の鍵を書き間違えたか、鍵が版で消えたかもしれず、黙って通すと検査を緩めるため。orders.gate_keys）。
- name: 役の名前（部署の属性 company.role と同じ字）
- instructions: 部署の会話の指示に足す役の本文。SessionStart のフックが毎回の起動で足すので短くし、AGENTS.md と同じことは書かない
- model: 部署を起動するときの --model。省けばそのアカウントの既定のまま起動する。受け持ち（[[skills]]）に model が有れば、
  その部署ではそちらが先に効き、立てるときに部署だけの値（--ask・--task・--move の --model。属性 company.model。own_of）を渡せば、
  それがさらに先に効く（launch_flags）。effort も同じ。inherit（依頼元と同じ）は作らない（依頼元の会話の
  今のモデルを外から読む口が無い。Bash のツールの環境変数に無く〔hooks の文書 "There is no $CLAUDE_MODEL environment variable"〕、
  claude agents --json の 1 件にも無い）ので、書けば problems に書いて役を外す
- account: 部署を新しく立てるときに先に使うアカウントの名前（dispatch の設定の accounts の name。例 "cheapest"）。省けば使用率の順
  （accounts.rank）で選ぶ。受け持ち（[[skills]]）に account が有れば、その部署ではそちらが先に効く（launch_account）。名指したアカウントが
  使えないとき（使用率の上限・使える時間帯の外か終わる手前・終わっていない会話が在る・設定に無い）は止めずに使用率の順で選び、訳を
  注記に出す（accounts.prefer）。立っている部署を起動し直すとき（--move）は効かない（--move は今のアカウントか名指したアカウントで
  起動し直す）。起動したときの値（属性 company.launched。launch_key）には入れない（使えるかで起動する先が替わるので、入れると名指しと
  違うアカウントで立った部署を、毎回のタスクの前に起動し直すことになる）
- effort: 部署を起動するときの --effort（low・medium・high・xhigh・max・ultracode）。省けばそのアカウントの既定のまま起動する。
  inherit なら、呼んだ会話（依頼元）の今の effort で起動する。Claude Code は Bash のツールに今の effort を CLAUDE_EFFORT として渡す
  （hooks の文書）ので、入口がそれを読む。--effort はその会話にだけ効き、設定の effortLevel・modelSettings より強く、保存されない
  （CLI の文書）。知らない値は claude が注意を 1 行出すだけで既定に戻す（2.1.302 の -p で見た。裏の会話の注意は誰も読まない）ので、読むときに弾く
- settings: 部署を起動するときの --settings に渡す Claude Code の設定（表）。enabledPlugins・permissions.deny・skillOverrides など。
  その会話にだけ効き、利用者の全体の設定とリポジトリの設定は触らない。受け持ち（[[skills]]）の settings が有れば、その部署では
  上から重ねる（settings_for。受け持ちは部署の名前で duty_of が引く）
- deliver: その役が結果報告する要約の必須の項目（空でない文字列の並び）。省けば既定の項目（deliver ノードが持つ）
- deliver_check: その役の結果報告の検査のコマンド（シェルの字）。--deliver が項目を確かめた後に部署の作業場のルートで走らせ、0 以外で終われば
  送らない（何を確かめるかは会社の側のスクリプトが持つ。渡す物と終わりの値は deliver ノードの gate）。省けば検査しない
- holders: 結果報告の頭書きの [[open]]（未解決の質問）の 1 件ごとの holder（担当者）を --deliver が確かめる（true か、持ち主の側と
  みなす名前の並び〔例 ["社長室"]。持ち主への中継の会話。空の並びは true と同じ〕）。holder に書けるのは、タスク番号（タスクか、閉じていないリマインダー）・
  owner:choose・owner:confirm・依頼元の名前（並びの名前を除く）だけ（部署の名前は --todo が追えない）。未解決の質問の外の項目の「要確認」も止める。
  欠けていれば送らない（deliver ノードの holder_problems。my_notes の tools/deliver_check.py から移した）。
- ask_check: この役へ宛てた --ask のゲートのコマンド（シェルの字）。頼む会話がどの会社に居ても、--ask が受ける会社の origin の既定のブランチの
  中身（一時の worktree）で走らせ、JSON（to・role・body・ask・type〔タスクの頭書きの type。省けば task〕・from・version〔works-dispatch の版〕）を標準入力に渡す。0 以外で終われば頼まない。止める中身は受ける会社の側のスクリプトが持つ。
  --dry-run（試し打ち）でも走る（通るかを試しで見られるように）（deliver_check のタスクの側。例 my_notes の社長室あての返事の要らない知らせを止める tools/no_notice.py --ask-check）
- ask_holders: holders と同じ形で、この役へ宛てた --ask の本文の頭書きに [[open]] が在れば、同じ検査を掛ける（依頼元の名前は頼む側の
  名前に読み替える。問いを受ける相談の役に書く）
- lifetime: その役の部署の寿命。per-ask（タスクごとに部署を立て、完了したら畳む。既定）か always（いつも立てておく。担当のように受け持ちごとに
  置く役や、相談の役に書く）。until-idle は受け持ち（[[skills]]）にだけ書く（受け持ちごとに 1 つ立てる寿命で、役には受け持ちの単位が無い）。
  受け持ちの lifetime が役の物より先に効く（lifetime_at）。--persistent を付けたのは always と同じ
- context: その役の部署が次のタスクを受けるときの会話。new（タスクごとに空の会話で受ける。前のタスクを結果報告し終えていれば、--ask が新しいタスクを
  打つ前に /clear を打つ）か carry（前の会話で続ける。既定）。lifetime とは別の軸で、always の席（順番を 1 本にする・宛先の名前・決まった窓）は
  残したまま、前のタスクの記憶を引き継がない（記憶は太るうえ、覚えた中身で書き直すと、ほかの部署が入れた行を消す。まっさらな環境での
  2 回目の試し）。役にだけ書く（会話の扱いは役の働き方で決まり、受け持ちごとに替える例が無い）
- rent_or_buy: false なら、その役の部署と窓口に、借りるか買うかの判断（キャッシュを温める keepalive と、会話を要約する compact。
  keepalive_for）を効かせない。書かなければ効かせる。受け持ちの rent_or_buy が役の物より先に効く
- machine: true なら、AI の部署を持たない役（ツールだけを持つ。--ask で宛てられない。部署を立てない）
- tools: 機械窓口のツールの並び（[[roles.tools]]。タスク番号の設計 5.2）。フィールドは MCP の Tool に合わせた name・title・description・inputSchema と、
  ここだけの command（走らせるコマンド）・fallback_role（片づかなかったときに回す役か受け持ちの名前。省けばその役。machine の役では要る）
- former_names: その役の前の名前の並び。役の名前を替えたときに書くと、前の名前で宛てたタスク（--ask 会社/前の名前）と、前の名前を
  属性 company.role に持つ部署・本社が、今の役に当たる（Terraform の moved のように、名前の替え方を会社の形に書いて、属性の側を
  手で直させない）。ほかの役の名前・前の名前と重なる物は problems に書いて外す
役ごとの項目を名前で引く表（[roles."役"]）の形は読まず、[[roles]] に移すよう problems に書く（TOML では同じ鍵 roles を
表の並びと表の両方で書けず、二つの形を混ぜると片方が黙って効かないため）。
会社の形の頭の gh_user は、その会社の gh のアカウント（部署の会話の Bash に GH_TOKEN として入れる。env_line）。
会社の形の頭の shared_instructions は、どの役の部署の会話にも、役の本文の前に足す会社の共通の本文（試験の回し方など、役をまたいで
同じ決まり。役ごとに同じ文を写すと、直すときに全部の役を同時に直す要が出る。works-factory の会社で 6 つの役に写した。タスク番号 6ea42d）。
本社（--desk で名付けた窓口）の会話には足さない（窓口は部署の決まりで動かない）。
会社の形の頭の default_role は、--task で --role を省いたときの役（[[roles]] のどれかの name）。省けば入口の既定（作業）。
会社の形の頭の desk_role は、本社（代表の clone）で持ち主と話す会話の役（--desk で --role を省いたときの役。[[roles]] のどれかの name）。
会社の形の頭の note_check は、足し（--note）のゲートのコマンド（シェルの字）。この会社の部署が受けている（か順番待ちに積まれた）タスクへの
足しと、この会社の場所から打った足しに、その会社の origin の既定のブランチの中身（一時の worktree）で走らせ、JSON（note・ask・body・from・
from_session・from_company・to_company・to・role・side〔from か to。どちらの会社として走らせたか〕・version）を標準入力に渡す。0 以外で
終われば足さない。止める中身は会社の側のスクリプトが持つ（例 my_notes の足しの見出しの印。says.note_gates）。形が違えば
（空でない文字列でなければ）、検査を緩めないように、その会社に触れる足しを止める（note_check_bad）。

入口の dispatch.py --task が起動するときに load・pick・settings_for・write_settings・gh_user・warnings を呼び、プラグインのフック
role_hook.py が context と env_line を呼ぶ。
"""

import json
import math
import os
import re
import shlex
import tomllib

import gitx
import known_keys
from ports import chat

# 役の effort に書ける値（CLI の文書の --effort の Options）と、依頼元と同じ値で起動する印
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultracode")
INHERIT = "inherit"

# 部署の寿命（会社の形の lifetime の値）と、次のタスクのときの会話（context の値）。書かなければ per-ask と carry
LIFETIMES = PER_ASK, UNTIL_IDLE, ALWAYS = ("per-ask", "until-idle", "always")
# 外した寿命の値 → 今の値。読まずに注記を出すだけ（古い値を読む期間は置かない。外した鍵の known_keys.COMPANY_RETIRED と同じ扱い）。
# on-demand は「頼まれたら立てる」を言い、always との違い（手が空いたら畳むか）が名前に出なかったので until-idle に替えた（持ち主 2026-11-01。タスク 76a031）
LIFETIMES_RETIRED = {"on-demand": UNTIL_IDLE}
CONTEXTS = NEW, CARRY = ("new", "carry")
# タスクごとに空の会話で受ける部署の属性 company.fresh の値（役の context = "new" を写す。無ければ会話を引き継ぐ）
FRESH = "true"
# --role を渡さず、会社の形に default_role も無いときの役（一度きりの作業をする役。持ち主 2026-10-16 にサブエージェントから改名）
DEFAULT = "作業"

# 部署を起動するときに必ず効かせる設定の鍵。役の設定より強い（裏の会話が自分で worktree を作らず、先に作った作業場で働くため）
FIXED = chat.FIXED_SETTINGS


# 部署の席の見え方（herdr の作業場の印 kind と、--tree に役の後ろへ添える字）は「<lifetime> · <context>」の 2 語（per-ask は会話を
# 引き継ぐ次のタスクが無いので 1 語）で、rent-or-buy を切った部署だけ「rent-or-buy off」を足す。機械が比べ・並べるのは席のキー（seat。
# 語を「.」でつないだ ASCII の字）で、見せる語（seat_label）は表示にだけ使う（docs/standards/machine-readable-values.md の決まり 3）
ROB_OFF = "rent-or-buy-off"
SEAT_WORDS = {ROB_OFF: "rent-or-buy off"}


def seat(attrs, skills=(), shape=None):
    """部署の席のキー（例 always.carry・until-idle.new・per-ask・per-ask.rent-or-buy-off）。役が無ければ None。寿命は属性
    company.lifecycle（部署を立てたときの寿命の印）が persistent なら always、ほかは部署の名前で引いた受け持ち（asked_of。
    skills は tree.read_info の受け持ちの並び）の until-idle か per-ask、無ければ per-ask。会話は属性 company.fresh（役の context を
    写した物）。rent-or-buy は会社の形（shape。role.load の結果）の役と受け持ちの rent_or_buy（rent_or_buy_of）。"""
    attrs = attrs or {}
    if not attrs.get("role"):
        return None
    name = attrs.get("name")
    duty = asked_of(skills, name)
    life = ALWAYS if attrs.get("lifecycle") == gitx.PERSISTENT else duty["lifetime"] if duty else PER_ASK
    parts = [life] + ([] if life == PER_ASK else [NEW if attrs.get("fresh") else CARRY])
    the_role = (shape or {}).get("roles", {}).get(current(shape, attrs["role"])) if shape else None
    if not rent_or_buy_of(the_role, duty_of(skills, name)):
        parts.append(ROB_OFF)
    return ".".join(parts)


def seat_label(key):
    """席のキー（seat）の見せる語（「always · carry」など）。"""
    return " · ".join(SEAT_WORDS.get(w, w) for w in key.split(".")) if key else None


# 部署を並べる仕事の流れの順（席のキーの頭 2 語 → 順。持ち主 2026-10-17 の案 A）。役の無い場所は最後
FLOW = ("always.carry", "always.new", "until-idle.carry", "until-idle.new", "per-ask")


def flow_rank(key, name, duties):
    """部署の、仕事の流れの順の鍵（小さい方が先）。key は席のキー（seat）、name は部署の名前。always · carry（相談の社長室など）、
    always · new（担当）、until-idle（この中と always · new の中は duties の並び〔会社の形の [[skills]] の名前の書き順〕）、per-ask（作業）、
    役の無い場所。同じ鍵の物の順は呼ぶ側が決める（herdr の並びは今の順、--tree はブランチの名前）。herdr の作業場の並び
    （sync.flow_order）と --tree の部署の並び（tree.build）が同じ鍵を使う。"""
    head = ".".join(w for w in (key or "").split(".") if w != ROB_OFF)
    rank = FLOW.index(head) if head in FLOW else len(FLOW)
    names = list(duties)
    by_duty = head != PER_ASK and rank < len(FLOW) and name in names
    return rank, names.index(name) if by_duty else len(names)


def lifetime_of(value, where, problems, allowed=LIFETIMES):
    """会社の形の lifetime の値を読む。書いていなければ None。形が違えば problems に書いて None（書いていないのと同じ）。外した値
    （LIFETIMES_RETIRED）は、今の値を添えて problems に書き、同じく None。"""
    if value is None or value in allowed:
        return value
    now = LIFETIMES_RETIRED.get(value) if isinstance(value, str) else None
    if now in allowed:
        problems.append(f"{where}: 外した値 lifetime = \"{value}\" は読まない（{now} に名前を替えた。lifetime = \"{now}\" と書く）")
        return None
    problems.append(f"{where}: lifetime は {'・'.join(allowed)} のどれか。外す")
    return None


def lifetime_at(role, skills, name):
    """役 role で名前 name の部署を立てるときの寿命。部署の名前で引いた受け持ち（duty_of）の寿命（受け持ちの lifetime、無ければ
    受け持ちの役の lifetime。tree.read_info が解いた物）が、名前が受け持ちと同じ部署か per-ask の受け持ちのタスクごとの部署なら先に効き、
    ほかは役の lifetime（書かなければ per-ask）。"""
    duty = duty_of(skills, name)
    if duty and duty.get("lifetime") and (duty["name"] == name or duty["lifetime"] == PER_ASK):
        return duty["lifetime"]
    return (role or {}).get("lifetime") or PER_ASK


def rent_or_buy_of(role, duty=None):
    """借りるか買うかの判断を効かせるか。受け持ちの rent_or_buy、役の rent_or_buy の順に書いた物、どちらも無ければ効かせる（True）。"""
    for x in (duty, role):
        if x and x.get("rent_or_buy") is not None:
            return x["rent_or_buy"]
    return True


# ツールの名前（MCP の Tool.name の決まり: 英数字・_・-・. の 1〜128 字）
TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def _tools(r, where, problems):
    """役の [[roles.tools]] を読む。形の違うツールは problems に書いて外す。"""
    raw = r.get("tools", [])
    if not isinstance(raw, list):
        problems.append(f"{where}（{r['name']}）: tools が表の並び（[[roles.tools]]）で無い")
        return []
    out = []
    for j, t in enumerate(raw):
        at = f"{where}（{r['name']}）の tools[{j}]"
        if not isinstance(t, dict):
            problems.append(f"{at} が表で無い")
            continue
        bad = []
        if not (isinstance(t.get("name"), str) and TOOL_NAME.fullmatch(t["name"])):
            bad.append("name（英数字・_・-・. の 1〜128 字）")
        schema = t.get("inputSchema")
        if not (isinstance(schema, dict) and schema.get("type") == "object"):
            bad.append("inputSchema（ルートに type = \"object\" の表）")
        if not (isinstance(t.get("command"), str) and t["command"].strip()):
            bad.append("command（空でない文字列）")
        bad += [k for k in ("title", "description", "fallback_role") if k in t and not (isinstance(t[k], str) and t[k].strip())]
        if bad:
            problems.append(f"{at}: {', '.join(bad)} の形が違うので外す")
            continue
        if r.get("machine") is True and not t.get("fallback_role"):
            problems.append(f"{at}（{t['name']}）: 機械だけの役（machine = true）のツールなのに、片づかなかったときに回す役（fallback_role）が"
                            "無いので外す")
            continue
        if any(x["name"] == t["name"] for x in out):
            problems.append(f"{at}: ツール {t['name']} が 2 度書かれている（先の物を使う）")
            continue
        out.append({"name": t["name"], "title": (t.get("title") or "").strip() or None,
                    "description": (t.get("description") or "").strip() or None, "inputSchema": schema,
                    "command": t["command"].strip(), "fallback_role": (t.get("fallback_role") or "").strip() or r["name"]})
    return out


def _empty():
    return {"roles": {}, "gh_user": None, "shared": None, "default_role": None, "desk_role": None, "note_check": None,
            "note_check_bad": None, "former": {}, "problems": []}


def load(path, text=None):
    """会社の形のファイルから {roles: 名前 → {name, instructions, model, effort, account, settings, deliver, deliver_check, lifetime, context, rent_or_buy, odd}, gh_user, shared, default_role, desk_role, note_check, note_check_bad, former, problems}。
    path が None なら空。
    text を渡せば、それを中身として読む（tree.read_info が読んだ物。path は注記に出す場所の札）。
    形の違う役は problems に書いて外し、ほかの役は読む。"""
    out = _empty()
    if not path:
        return out
    raw = _read_toml(path, text, out)
    if raw is None:
        return out
    _read_head(raw, path, out)
    roles = _role_list(raw, path, out)
    if roles is None:
        return out
    for i, r in enumerate(roles):
        _read_role(r, f"{path}: roles[{i}]", out)
    _settle_former(path, out)
    _drop_bad_tool_targets(raw, path, out)
    _read_head_role(raw, "default_role", path, out)
    _read_head_role(raw, "desk_role", path, out)
    return out


def _read_toml(path, text, out):
    """会社の形の TOML を読んだ表。読めなければ problems に書いて None。"""
    try:
        if text is None:
            with open(path, "rb") as f:
                return tomllib.load(f)
        return tomllib.loads(text)
    except (OSError, tomllib.TOMLDecodeError) as e:
        out["problems"].append(f"{path}: TOML として読めない（{e}）")
        return None


def _read_head(raw, path, out):
    """会社の形の頭の gh_user・shared_instructions・note_check を読む。形が違えば problems に書く。"""
    gh_user = raw.get("gh_user")
    if gh_user is not None and not (isinstance(gh_user, str) and gh_user):
        out["problems"].append(f"{path}: gh_user が文字列で無い")
    elif gh_user:
        out["gh_user"] = gh_user
    shared = raw.get("shared_instructions")
    if shared is not None and not isinstance(shared, str):
        out["problems"].append(f"{path}: shared_instructions が文字列で無い")
    elif shared and shared.strip():
        out["shared"] = shared.strip()
    check = raw.get("note_check")
    if check is not None and not (isinstance(check, str) and check.strip()):
        out["note_check_bad"] = f"{path}: note_check が空でない文字列で無い"
        out["problems"].append(out["note_check_bad"])
    elif check:
        out["note_check"] = check.strip()


def _role_list(raw, path, out):
    """[[roles]] の並び。[roles."役"] の形か、並びでなければ problems に書いて None（役を 1 つも読まない）。"""
    roles = raw.get("roles", [])
    if isinstance(roles, dict):
        out["problems"].append(f"{path}: 役を [roles.\"役\"] の形で書いている（{', '.join(roles)}）。この形は読まないので、"
                               f"[[roles]] の項目（name = \"役\"）に移す")
        return None
    if not isinstance(roles, list):
        out["problems"].append(f"{path}: roles が表の並び（[[roles]]）で無い")
        return None
    return roles


def _read_role(r, where, out):
    """[[roles]] の 1 件を読み、out の roles と former に足す。形が違えば problems に書いて外す。"""
    if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not r["name"]:
        out["problems"].append(f"{where} に name が無い")
        return
    bad = _bad_role_keys(r)
    if bad:
        out["problems"].append(f"{where}（{r['name']}）: {', '.join(bad)} の形が違う（instructions・model は文字列、account は空でない文字列、settings は表、"
                               f"deliver は空でない文字列の並び、deliver_check・ask_check は空でない文字列、machine・rent_or_buy は true か false、"
                               f"lifetime は {PER_ASK}・{ALWAYS}（{UNTIL_IDLE} は受け持ちに書く）、context は {'・'.join(CONTEXTS)}、"
                               f"holders・ask_holders は true・false か名前の並び、"
                               f"effort は {'・'.join(EFFORTS + (INHERIT,))} のどれか）")
        return
    if r.get("model") == INHERIT:
        out["problems"].append(f"{where}（{r['name']}）: model の inherit は作っていない（依頼元の会話の今のモデルを外から読む口が"
                               f"無い）。モデルの名前を書くか、省いてアカウントの既定で起動する")
        return
    for k in ("deliver", "deliver_check"):
        if isinstance(r.get("settings"), dict) and k in r["settings"]:
            out["problems"].append(f"{where}（{r['name']}）: {k} が [roles.settings] の中に入っている（{k} は [roles.settings] "
                                   f"より前に書く）")
    odd_pct = compact_problem(r.get("settings"), f"{where}（{r['name']}）の [roles.settings]")
    if odd_pct:
        out["problems"].append(odd_pct)
    if r["name"] in out["roles"]:
        out["problems"].append(f"{where}: 役 {r['name']} が 2 度書かれている（先の物を使う）")
        return
    out["roles"][r["name"]] = _role_entry(r, where, out["problems"])
    _read_former_names(r, where, out)


def _bad_role_keys(r):
    """役の 1 件のうち、形の違うフィールドの名前の並び。"""
    bad = [k for k in ("instructions", "model") if k in r and not isinstance(r[k], str)]
    if "account" in r and not (isinstance(r["account"], str) and r["account"].strip()):
        bad.append("account")
    for k in ("deliver_check", "ask_check"):
        if k in r and not (isinstance(r[k], str) and r[k].strip()):
            bad.append(k)
    if "settings" in r and not isinstance(r["settings"], dict):
        bad.append("settings")
    bad += [k for k in ("machine", "rent_or_buy") if k in r and not isinstance(r[k], bool)]
    if "lifetime" in r and r["lifetime"] not in (PER_ASK, ALWAYS):
        bad.append("lifetime")
    if "context" in r and r["context"] not in CONTEXTS:
        bad.append("context")
    bad += [k for k in ("holders", "ask_holders") if k in r and not (isinstance(r[k], bool) or isinstance(r[k], list)
                                                                    and all(isinstance(x, str) and x for x in r[k]))]
    if "effort" in r and r["effort"] not in EFFORTS + (INHERIT,):
        bad.append("effort")
    if "deliver" in r and not (isinstance(r["deliver"], list) and r["deliver"]
                               and all(isinstance(x, str) and x.strip() for x in r["deliver"])):
        bad.append("deliver")
    return bad


def _role_entry(r, where, problems):
    """形を確かめた役の 1 件から、load の roles の項目を作る（ツールの形の違いは problems に書く）。"""
    return {"name": r["name"], "instructions": (r.get("instructions") or "").strip() or None,
            "model": r.get("model") or None, "effort": r.get("effort"),
            "account": r["account"].strip() if "account" in r else None, "settings": r.get("settings") or None,
            "deliver": [x.strip() for x in r["deliver"]] if "deliver" in r else None,
            "deliver_check": (r.get("deliver_check") or "").strip() or None,
            "ask_check": (r.get("ask_check") or "").strip() or None,
            "lifetime": r.get("lifetime"), "context": r.get("context"), "rent_or_buy": r.get("rent_or_buy"),
            "machine": r.get("machine") is True, "tools": _tools(r, where, problems),
            "holders": _holders(r.get("holders")), "ask_holders": _holders(r.get("ask_holders")),
            # 外した寿命・会話・keepalive の鍵（known_keys.RETIRED_UNGATED）は、--deliver・--ask を止めない
            "odd": [k for k, gone in known_keys.odd("roles", r) if not (gone and k in known_keys.RETIRED_UNGATED)]}


def _read_former_names(r, where, out):
    """役の former_names を、前の名前 → 今の役の名前の並びとして out の former に足す（重なりは _settle_former が見る）。"""
    olds = r.get("former_names", [])
    if not (isinstance(olds, list) and all(isinstance(x, str) and x.strip() for x in olds)):
        out["problems"].append(f"{where}（{r['name']}）: former_names が空でない文字列の並びで無いので外す")
        olds = []
    for old in (x.strip() for x in olds):
        if old != r["name"]:
            out["former"].setdefault(old, []).append(r["name"])


def _settle_former(path, out):
    """前の名前を 1 つの今の役に決める。今の役の名前か、2 つ以上の役の前の名前なら problems に書いて外す。"""
    for old, now in list(out["former"].items()):
        if old in out["roles"] or len(now) > 1:
            why = "今の役の名前" if old in out["roles"] else f"2 つ以上の役（{', '.join(now)}）の前の名前"
            out["problems"].append(f"{path}: 前の名前 {old} が{why}なので、前の名前としては引かない")
            del out["former"][old]
        else:
            out["former"][old] = now[0]


def _drop_bad_tool_targets(raw, path, out):
    """役のツールのうち、回す先（fallback_role）が AI の部署を持つ役に当たらない物を problems に書いて外す。"""
    # 回す先は --ask 会社/<名前> と同じ宛て方なので、受け持ちの名前（[[skills]] の name）でも書ける。その受け持ちの役で確かめる。
    # 引く順は deliver.find_target と同じ（until-idle の受け持ちが役より先、同じ名前の受け持ちは先の物）
    duties = {}
    for s in raw.get("skills", []) if isinstance(raw.get("skills", []), list) else []:
        if isinstance(s, dict) and isinstance(s.get("name"), str):
            duties.setdefault(s["name"], s)
    for r in out["roles"].values():
        keep = []
        for t in r["tools"]:
            name, duty = t["fallback_role"], duties.get(t["fallback_role"])
            owner = out["roles"].get(current(out, duty["role"])) if duty is not None and isinstance(duty.get("role"), str) else None
            life = (duty.get("lifetime") if duty is not None and duty.get("lifetime") in LIFETIMES else None) or (owner or {}).get("lifetime")
            if duty is not None and (life in (UNTIL_IDLE, PER_ASK) or name not in out["roles"]):
                to = out["roles"].get(current(out, duty["role"])) if isinstance(duty.get("role"), str) else None
                why = f"受け持ち {name} の役" + ("が無い" if to is None else "が機械だけの役（AI の部署を持たない）")
            else:
                to = out["roles"].get(current(out, name))   # 前の名前でも、--ask 会社/<前の名前> と同じく今の役に引く
                why = "会社の形の役にも受け持ちにも無い" if to is None else "機械だけの役（AI の部署を持たない）"
            if to is None or to["machine"]:
                out["problems"].append(f"{path}: 役 {r['name']} のツール {t['name']} の回す先 {name} が{why}ので外す")
                continue
            keep.append(t)
        r["tools"] = keep


def _read_head_role(raw, key, path, out):
    """会社の形の頭の default_role か desk_role（key）を読み、今の役の名前で out[key] に入れる。形が違うか役が無ければ problems に書く。"""
    name = raw.get(key)
    if name is not None and not (isinstance(name, str) and name):
        out["problems"].append(f"{path}: {key} が文字列で無い")
    elif name and current(out, name) not in out["roles"]:
        out["problems"].append(f"{path}: {key} の役 {name} が [[roles]] に無い（在る役: {', '.join(out['roles']) or 'なし'}）")
    elif name:
        out[key] = current(out, name)


def current(shape, name):
    """役の名前を今の名前に引き直す（前の名前 former_names なら今の役の名前。ほかはそのまま）。"""
    return name if not name or name in shape["roles"] else shape.get("former", {}).get(name, name)


def default(shape, builtin):
    """--role を省いたときの役の名前と、止める訳。会社の形の default_role を先に、無ければ builtin。会社の形に役が書かれていて、
    その役が無ければ止める訳を返す（前は注記だけで、役の名前を英語で書いた会社では、どの役でもない「作業」の部署が役の本文も
    起動の設定も無いまま立った）。役を書いていない会社は builtin のまま止めない。ただし役が 1 つも読めず problems が有る（TOML が
    壊れているなど）ときは、書いた役を読めていないので止める。"""
    name = current(shape, shape.get("default_role") or builtin)   # 役の名前を替えても、前の名前の既定の役は今の役に引く
    if not shape["roles"] and shape.get("problems"):
        return name, f"--role を省いたが、会社の形を読めず既定の役を確かめられない（{shape['problems'][0]}）"
    if shape["roles"] and name not in shape["roles"]:
        return name, (f"--role を省いたので役は既定の {name} だが、会社の形に無い（--role で名指すか、会社の形の頭に "
                      f"default_role = \"<役>\" を書く。在る役: {', '.join(shape['roles'])}）")
    return name, None


def pick(shape, name, explicit):
    """役の名前から役の項目。(項目か None, 止める訳か None)。会社の形に役が書かれていて、名前を明示したのに無ければ止める
    （書き損じで設定が黙って効かないのを防ぐ）。明示していない既定の役が無いのはここでは止めない（--role を省いた道は、先に default が止める）。"""
    got = shape["roles"].get(current(shape, name))
    if got is None and explicit and shape["roles"]:
        return None, f"役 {name} が会社の形に無い（在る役: {', '.join(shape['roles'])}）"
    return got, None


def seat_problem(shape, role_name, role, duties, name):
    """受け持ちの席の役（lifetime = "always" で、会社の形の受け持ち [[skills]] の role に名指される役。担当）の部署を、その役の
    受け持ちの名前でない名前で立てようとしたら、止める訳。ほかは None。席の役は、部署の名前が受け持ちの名前のときだけ席なので、
    「<受け持ち>：<主題>」のような一度きりの仕事の名前で立てると、always の部署が誰の席でもないまま残る（my_notes のタスク 90b7d8。
    「調べもの：指示の細かさと下位モデルの精度」が担当の always の部署で立ち、--clean で畳まれず、使用上限で移るフックが起動し直し続けた）。
    受け持ちに名指されない always の役（相談の社長室など）は、名前を問わない。"""
    if lifetime_at(role, duties, name) != ALWAYS:
        return None   # until-idle と per-ask の部署は、受け持ちの名前でなくても畳まれるので席を残さない
    held = [s["name"] for s in duties if s.get("role") and current(shape, s["role"]) == current(shape, role_name)]
    if not held or name in held:
        return None
    other = shape.get("default_role")
    to = (f"--role {other}（--ask なら <会社>/{other}）" if other and other != role_name and other in shape["roles"]
          and shape["roles"][other]["lifetime"] != ALWAYS else "lifetime が always でない役")
    return (f"役 {role_name} は受け持ちごとに 1 つの always の部署で、部署の名前は受け持ちの名前（{'・'.join(held)}）。"
            f"「{name}」はどれでもないので、この役で立てると誰の席でもない always の部署が残る。一度きりの仕事は {to}で頼む")


# 一度きりの部署の名前で、受け持ちの名前と何をするかを分ける字（「<受け持ち>：<何をするか>」。--init-company の下書きの役の本文の決まり）
DUTY_SEP = "："


def duty_of(skills, name):
    """部署の名前（name）で引く受け持ち（[[skills]] の項目）。名前が受け持ちの name と同じ物（always・until-idle の部署）を先に、無ければ名前の
    DUTY_SEP より前（長い方から）が受け持ちの name と同じ物（「<受け持ち>：<何をするか>」の一度きりの部署）。どちらも無ければ None。
    起動の設定（model・effort・settings）を引くときに使う（launch_flags・launch_key・settings_for）。"""
    if not name:
        return None
    # 受け持ちの名前に DUTY_SEP が入っていても当たるよう、長い頭から順に試す
    heads = [name] + [name[:i] for i in range(len(name) - 1, 0, -1) if name[i] == DUTY_SEP]
    return next((x for h in heads for x in skills if x.get("name") == h), None)


def asked_of(skills, name):
    """部署の名前（name）で引く、頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask。tree.read_info が受け持ちの役の
    lifetime まで解いた物）。名前が until-idle の受け持ちの name と同じ物か、タスクごとの部署（per-ask の受け持ちの
    「<受け持ち>：<何をするか>」の部署。per_ask_name が名付ける）。どちらでもなければ None。"""
    duty = duty_of(skills, name)
    life = duty.get("lifetime") if duty else None
    return duty if life == PER_ASK or life == UNTIL_IDLE and duty["name"] == name else None


def asked(duty):
    """受け持ち（tree.read_info の 1 件）が、頼まれたときだけ立てる物（lifetime が until-idle か per-ask）か。宛て方 --ask <会社>/<受け持ち> で
    その受け持ちの部署を立てる（deliver.find_target）。"""
    return bool(duty) and duty.get("lifetime") in (UNTIL_IDLE, PER_ASK)


def per_ask_name(duty_name, ask_id):
    """タスクごとの部署（lifetime = "per-ask" の受け持ち）の名前。「<受け持ち>：<タスク番号の終わり 6 字>」（ブランチ work/ask-<同じ 6 字> と揃える）。"""
    return f"{duty_name}{DUTY_SEP}{ask_id[-6:]}"


# 部署だけのモデルと effort（立てるときの --ask・--task と、--move の --model・--effort が渡す）を残す部署の属性 company.<名前>。
# 会社の形の受け持ち・役の値より先に効く（launch_spec）。立っている間は属性に残り、待ち受けが起動し直すとき（--move --if-changed）も、
# --move が起動し直すときも、この値で起動する（会社の形の値へ戻さない）。会社の形に題目の受け持ちを書かずに、汎用の役（作業）の部署を
# 題目ごとに能力の高いモデルで動かすため（my_notes のタスク bd043e。持ち主「それはopus mediumでいこうか。」「部署の設定に題目の名前って書かないでね。」）
OWN_MODEL, OWN_EFFORT = "model", "effort"
# --move の --model・--effort に渡すと、部署だけの値を外して会社の形の値に戻す字
OWN_CLEAR = "-"


def own_of(attrs):
    """部署の属性（attrs）から、部署だけの {model, effort}（無い物は None）。"""
    attrs = attrs or {}
    return {"model": attrs.get(OWN_MODEL) or None, "effort": attrs.get(OWN_EFFORT) or None}


def own_problem(model, effort, clear=False):
    """--model・--effort に渡した値の形が違えば、止める訳。ほかは None。clear なら OWN_CLEAR（外す字）も受ける（--move）。
    model の inherit は役の model と同じく作らない（依頼元の会話の今のモデルを外から読む口が無い）。effort の inherit も受けない
    （部署だけの値は起動し直すたびに使うが、起動し直す待ち受けには依頼元の会話の effort が無い）。"""
    if model is not None and not (clear and model == OWN_CLEAR or model.strip() and model not in (INHERIT, OWN_CLEAR)):
        return ("--model は空でないモデルの名前（opus・sonnet・claude-opus-5-5 など。inherit は作っていない）"
                + (f"か、部署だけの値を外す {OWN_CLEAR}" if clear else ""))
    if effort is not None and not (effort == OWN_CLEAR and clear or effort in EFFORTS):
        return f"--effort は {'・'.join(EFFORTS)} のどれか" + (f"か、部署だけの値を外す {OWN_CLEAR}" if clear else "")
    return None


def launch_spec(role, duty=None, own=None):
    """部署を起動する (model, effort)。フィールドごとに、部署だけの値（own。own_of が属性から読む）、受け持ち（duty）の値、役の値の順。
    effort の inherit は解かずにそのまま（launch_flags が呼んだ会話の値に解く）。"""
    duty, own = duty or {}, own or {}
    return (own.get("model") or duty.get("model") or (role or {}).get("model"),
            own.get("effort") or duty.get("effort") or (role or {}).get("effort"))


def launch_account(role, duty=None):
    """部署を新しく立てるときに先に使うアカウントの名前と、名指した所（注記に出す字）。(名前, 所) か (None, None)。
    決める順は launch_spec と同じく、部署の受け持ち（duty。duty_of が部署の名前で引く）の値、役の値。"""
    duty, role = duty or {}, role or {}
    if duty.get("account"):
        return duty["account"], f"受け持ち {duty['name']}"
    if role.get("account"):
        return role["account"], f"役 {role['name']}"
    return None, None


def desk_flags(role):
    """本社の窓口の会話を起動するときの (--model の値, --effort の値)。役のフィールドの値で、effort の inherit は旗を付けない（窓口には
    引き継ぐ呼んだ会話が無い）。None なら旗を付けない。"""
    model, effort = launch_spec(role)
    return model, None if effort == INHERIT else effort


def desk_spec(role):
    """窓口の会話が起きるときに効く (model, effort)。--tree の窓口の行に出す。フィールドごとに、旗（desk_flags）が --settings に渡す
    役の設定（[roles.settings]）の model・effortLevel より先に効き（CLI の文書）、どちらも無ければ None（アカウントの既定）。"""
    model, effort = desk_flags(role)
    conf = (role or {}).get("settings") or {}
    pick = lambda v: v if isinstance(v, str) and v else None
    return model or pick(conf.get("model")), effort or pick(conf.get("effortLevel"))


def launch_key(role, duty=None, own=None):
    """部署と窓口の属性 company.launched に書く字（起動したときの launch_spec と、役の起動の設定 [roles.settings]）。待ち受けが
    会社の形の今の値と比べ、違えば起動し直す（--move --if-changed。new の部署は次のタスクを渡す前、ほかは区切り〔--rest〕の
    ターンの終わり）。settings は役の設定に受け持ちの設定を重ねた物（_layered）。どちらにも設定が無ければ settings のフィールドを書かない
    （設定のフィールドの無かった版で起動した部署を、違うと見て起動し直さない）。
    先に使うアカウント（account。launch_account）は入れない（使えるかで起動する先が替わる。アカウントを替えるのは --move の受け持ち）。
    own は部署だけの値（own_of）。待ち受けが比べる今の値にも入れるので、会社の形の値へ戻して起動し直さない。"""
    model, effort = launch_spec(role, duty, own)
    settings = _layered(role, duty)
    return json.dumps({"model": model, "effort": effort, **({"settings": settings} if settings else {})}, ensure_ascii=False,
                      sort_keys=True)


def launch_flags(role, env, duty=None, own=None):
    """部署を起動するときの (--model の値, --effort の値, 注記)。値が None なら旗を付けない（アカウントの既定のまま）。
    決める順はフィールドごとに、部署だけの値（own。立てるときの --model・--effort）、部署（duty。部署の名前で duty_of が引いた受け持ち
    [[skills]] の項目）の値、役の値、アカウントの既定。
    effort が inherit なら、呼んだ会話の今の effort（env の CLAUDE_EFFORT）。読めなければ旗を付けず、注記にする（止めない）。"""
    duty = duty or {}
    model, effort = launch_spec(role, duty, own)
    if effort != INHERIT:
        return model, effort, None
    if chat.effort_of(env):
        return model, chat.effort_of(env), None
    who = f"部署 {duty['name']}" if duty.get("effort") else f"役 {role['name']}"
    return model, None, (f"{who} の effort は inherit だが、呼んだ会話の effort が分からない（{chat.EFFORT_ENV} が無い。"
                         f"{chat.NAME} の外から打ったか、依頼元のモデルが effort を持たない）ので、アカウントの既定の effort で起動する")


def _merge(base, top):
    out = dict(base)
    for k, v in top.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _layered(role, duty=None):
    """役の設定（[roles.settings]）に、受け持ちの設定（[[skills]] の settings）を上から重ねた物（dict）。どちらも無ければ None。"""
    got = _merge((role or {}).get("settings") or {}, (duty or {}).get("settings") or {})
    return got or None


def settings_for(role, duty=None):
    """部署を起動するときに --settings に渡す設定（dict）。役の設定に受け持ち（duty。duty_of で引いた項目）の設定を重ね、
    必ず効かせる鍵（FIXED）を上から重ねる。表は鍵ごとに深く重ね、表でない値（並びを含む）は上の物で置き換える。
    works-dispatch の鍵 autoCompactPercent は、その会話だけの環境変数に替える（chat_settings）。"""
    return chat_settings(_merge(_layered(role, duty) or {}, FIXED))


# keepalive（仕事が終わらないままターンを終えた間、会話のプロンプトキャッシュを切らさないために待ち受けが送る文）。寿命は役と受け持ちの設定を重ねた物の
# chat.CACHE_TTL_SETTING から読む
# 間隔の既定は寿命からこの秒を引く（ターンの終わりの応答を作る時間と、待ち受けが送ってから要求が出るまでの遅れの余裕）。5 分なら 240 秒。
# 借りるか買うかの部品（rent-or-buy。rentx）が在れば、送る時刻はその部品の next_at（最後の要求の時刻 + 寿命 − 部品の余裕）で決まり、
# この値は部品が無い・答えられないときの控え。部品の余裕（rent-or-buy/prompt_cache/prices.toml の margin_s）と同じ値にしておく
# （持ち主 2026-10-24「90だと3分半で送るのでさすがにはやいのでは」。docs/specs/2026-10-24-rent-or-buy-design.md の 3.2）
KEEPALIVE_MARGIN = 60
# 既定の文。返事を空にすると Claude Code が見える返事を促す文を足して要求が 1 回増え、「ツールを使わず」だけではフックの止めの字と
# 読んで何かを打つことがある（2026-10-23 の試し。タスク番号の設計の 7 章）ので、タスクでないことと、書く一語を決めて渡す。
# 英語の短い文にして、keepalive の要求ごとに書く分を減らす（2026-10-24、my_notes のタスク be3161。持ち主「あとは日本語じゃない方がいい。
# waitingとかのほうがいいのでは」）。約 15 トークン（前の約 45 トークンの文から、ツールを使わないことと返す一語だけを残した。
# 割り振りのタスク 20261024-091547-143751）
KEEPALIVE_TEXT = "keepalive ping, no action needed. Use no tools. Reply with exactly: waiting"


def keepalive_for(role, duty=None, notes=None, read=chat.CACHE_READ_RATE, env=None):
    """部署か窓口の keepalive の {every: 秒, text: 字, ttl: 秒, limit: 続けて送る本数の上限}。送らないなら None。会社の形に何も
    書かなくても送り、役か受け持ちの rent_or_buy = false（rent_or_buy_of）だけが止める。every はキャッシュの寿命（cache_ttl。会話の
    環境変数 env と、役と受け持ちの設定を重ねた promptCacheTtl〔_layered〕から読む）から KEEPALIVE_MARGIN を引いた秒で、借りるか買うかの
    部品が答えないときの控え。寿命が無い・分からないなら、送っても寿命の切れた後に届くので送らず、訳を notes（並び）に足す。read は
    会話のモデルのキャッシュの読みの倍率（chat.read_rate）。"""
    if not rent_or_buy_of(role, duty):
        return None
    ttl, why = cache_ttl_for(role, duty, env)
    if why:
        if notes is not None:
            notes.append(f"{why}ので、keepalive を送らない")
        return None
    # 続けて送るのは、送った分の読みの値段が、切れたときの書き直し 1 回の値段に届くまで（スキーのレンタルと購入の問題の、借り続けて
    # 買値に届いたら買う手。待ちの長さを知らなくても、最善の手の 2 倍の費用で収まる）。読みが 0.1 倍のモデルで 5 分なら 13 本、1 時間なら
    # 20 本。0.05 倍（Opus 5.5・Sonnet 5.5）なら 25 本と 40 本
    limit = math.ceil(chat.CACHE_WRITE_RATE[ttl] / read)
    return {"every": ttl - KEEPALIVE_MARGIN, "text": KEEPALIVE_TEXT, "ttl": ttl, "limit": limit}


def cache_ttl_for(role, duty=None, env=None):
    """部署か窓口の会話のキャッシュの寿命（cache_ttl。起動の設定は役と受け持ちの設定を重ねた promptCacheTtl〔_layered〕）。"""
    return cache_ttl((_layered(role, duty) or {}).get(chat.CACHE_TTL_SETTING), env or {})


def cache_ttl(written, env):
    """会話の本体のキャッシュの寿命の秒と、決められないときの訳（(秒, None) か (None, 訳)）。Claude Code が先に効かせる順
    （https://code.claude.com/docs/en/prompt-caching の「Choose the TTL yourself」）に、5 分に決める環境変数・寿命の環境変数・
    起動の設定の promptCacheTtl（written）・1 時間を頼む環境変数を見て、どれも無ければ chat.CACHE_TTL_UNSET。env は会話の環境変数
    （フックは会話の環境を継ぐ）。キャッシュを切っている会話と、受けない値（Claude Code は無視する）は、寿命が無い・分からないので訳を返す。"""
    if env.get(chat.CACHE_OFF_ENV) == "1":
        return None, f"環境変数 {chat.CACHE_OFF_ENV} でキャッシュを切っている"
    if env.get(chat.CACHE_TTL_FORCE_5M) == "1":
        return chat.CACHE_TTLS["5m"], None
    for name, value in ((f"環境変数 {chat.CACHE_TTL_ENV}", env.get(chat.CACHE_TTL_ENV) or None), (chat.CACHE_TTL_SETTING, written)):
        if value is not None:
            if value in chat.CACHE_TTLS:
                return chat.CACHE_TTLS[value], None
            return None, f"{name} の {value!r} は {'・'.join(chat.CACHE_TTLS)} のどれでもない"
    if env.get(chat.CACHE_TTL_ASK_1H) == "1":
        return chat.CACHE_TTLS["1h"], None
    return chat.CACHE_TTL_UNSET, None


# 強制の線（借りるか買うかの部品の compact の入力 forced。docs/specs/2026-10-24-rent-or-buy-design.md の 2.3）を、Claude Code の自動の
# compact の線（auto_compact）のこの割合に置く。待ち受けが compact を判断するのは keepalive の時刻（待ちの間）だけで、自動の compact は
# ターンの途中でも打つので、線の手前に、待ちが 1 回は入る幅を残す。自動の compact は線より少し手前で打つ（1M の窓のモデルの既定は
# 1M の約 96.7% の約 967K。chat.AUTO_COMPACT_SETTING の注の文書）ので、それより十分下に置く。8 割は実測の前の仮の値で、
# keepalive の部署の会話の記録に、待ちの間の自動の compact（compact の境目の trigger が auto）が出ていれば、人がこの割合を下げる
FORCED_SHARE = 0.8
_TOKENS = re.compile(r"(\d+)([kKmM]?)")


def auto_compact_for(role, duty=None, env=None):
    """部署か窓口の会話の、Claude Code の自動の compact の線（auto_compact。起動の設定は役と受け持ちの設定を重ねた物〔_layered〕の
    autoCompactPercent〔chat.AUTO_COMPACT_PCT_SETTING〕と autoCompactWindow〔chat.AUTO_COMPACT_SETTING〕）。"""
    got = _layered(role, duty) or {}
    return auto_compact(got.get(chat.AUTO_COMPACT_SETTING), env or {}, got.get(chat.AUTO_COMPACT_PCT_SETTING))


def compact_percent(value):
    """自動の compact の割合の値（会社の形の autoCompactPercent か、環境変数の字）を読む。(1〜100 の整数, None) か、無ければ
    (None, None)、形が違えば (None, 訳)。"""
    if value is None or value == "":
        return None, None
    low, high = chat.AUTO_COMPACT_PCT_RANGE
    text = value.strip() if isinstance(value, str) else ""
    got = None if isinstance(value, bool) else value if isinstance(value, int) else (
        int(text) if text.isascii() and text.isdecimal() else None)   # 外から来る環境変数の「²」などで int が落ちない
    if got is None or not low <= got <= high:
        return None, f"{value!r} は {low} から {high} までの整数でない"
    return got, None


def model_window(env):
    """会話のモデルの文脈の上限（トークン）。今のモデルは chat.MODEL_WINDOW で、1M を切る環境変数が 1 なら chat.NO_1M_WINDOW。"""
    return chat.NO_1M_WINDOW if env.get(chat.NO_1M_ENV) == "1" else chat.MODEL_WINDOW


def auto_compact(written, env, percent=None):
    """Claude Code の自動の compact が打つ文脈の量（トークン）と、決められないときの訳（(トークン, None) か (None, 訳)）。
    窓は、環境変数 chat.AUTO_COMPACT_ENV が起動の設定の値（written）より先に効き、どちらも無ければモデルの窓（model_window）。
    割合は、環境変数 chat.AUTO_COMPACT_PCT_ENV が会社の形の値（percent）より先に効く。割合が在れば、線は窓 × 割合（窓が頭）で、
    モデルの窓が広がれば線も一緒に上がる。窓 × 割合が窓の chat.AUTO_COMPACT_BUFFER 手前より上なら、そこで頭を打つ（文書
    「higher ones stop at its default threshold」）。割合が無ければ線は窓（前の版と同じ。Claude Code は窓の chat.AUTO_COMPACT_BUFFER 手前で
    打つ。窓だけのときはモデルの窓で頭を打たない。前の版と同じで、references/roles.md の autoCompactWindow の項 2 に書いた）。
    会話の環境変数の割合の形が違えば、使わずに会社の形の割合を読む。どれも書いていない（Claude Code がモデルに合わせて選ぶ）とき・幅の外か数でない値（Claude Code は 10 万に直すか無視する）は、
    線が分からないので訳を返す。env は会話の環境変数（フックは会話の環境を継ぐ）。"""
    low, high = chat.AUTO_COMPACT_RANGE
    window = None
    for name, value in ((f"環境変数 {chat.AUTO_COMPACT_ENV}", env.get(chat.AUTO_COMPACT_ENV) or None), (chat.AUTO_COMPACT_SETTING, written)):
        if value is None:
            continue
        got = None if isinstance(value, bool) else value if isinstance(value, int) else _TOKENS.fullmatch(str(value).strip())
        if got is not None and not isinstance(got, int):
            got = int(got[1]) * {"": 1, "k": 1000, "m": 1000000}[got[2].lower()]
        if got is None or not low <= got <= high:
            return None, f"{name} の {value!r} は {low} から {high} までのトークンの数でない"
        window = got
        break
    pct = None
    for name, value in ((f"環境変数 {chat.AUTO_COMPACT_PCT_ENV}", env.get(chat.AUTO_COMPACT_PCT_ENV)), (chat.AUTO_COMPACT_PCT_SETTING, percent)):
        pct, why = compact_percent(value)
        if why and name != chat.AUTO_COMPACT_PCT_SETTING:
            continue   # 会話の環境変数の形が違えば、Claude Code と同じく使わず、会社の形の割合を読む
        if why:
            return None, f"{name} の {why}"
        if pct is not None:
            break
    if pct is None:
        if window is None:
            return None, (f"{chat.AUTO_COMPACT_PCT_SETTING} も {chat.AUTO_COMPACT_SETTING} も書いていない（{chat.NAME} がモデルに"
                          f"合わせて選ぶ線は分からない）")
        return window, None
    cap = min(window or model_window(env), model_window(env))
    return min(cap * pct // 100, cap - chat.AUTO_COMPACT_BUFFER), None


def chat_settings(data):
    """--settings に書く物（dict）。works-dispatch の鍵 autoCompactPercent（chat.AUTO_COMPACT_PCT_SETTING。Claude Code の設定に無い）を
    外し、形が正しければ、その会話だけの環境変数 chat.AUTO_COMPACT_PCT_ENV に替えて env に足す（マシン全体の環境は替えない）。
    形が違えば足さない（会社の形を読むときに注記が出る。compact_problem）。設定の env にその環境変数を直に書いていれば、そちらを残す
    （auto_compact も環境変数を鍵より先に読むので、works-dispatch の線と Claude Code の線が揃う）。外す鍵は known_keys.SETTINGS_OWN。"""
    if not isinstance(data, dict) or not any(k in data for k in known_keys.SETTINGS_OWN):
        return data
    out = {k: v for k, v in data.items() if k not in known_keys.SETTINGS_OWN}
    pct, _ = compact_percent(data.get(chat.AUTO_COMPACT_PCT_SETTING))
    env = out["env"] if isinstance(out.get("env"), dict) else {}
    if pct is not None and chat.AUTO_COMPACT_PCT_ENV not in env:
        out["env"] = {**env, chat.AUTO_COMPACT_PCT_ENV: str(pct)}
    return out


def compact_problem(settings, where):
    """会社の形の設定の表（[roles.settings] か受け持ちの settings）の autoCompactPercent の形が違えば、注記の文。正しいか無ければ None。"""
    if not isinstance(settings, dict):
        return None
    _, why = compact_percent(settings.get(chat.AUTO_COMPACT_PCT_SETTING))
    return (f"{where}: {chat.AUTO_COMPACT_PCT_SETTING} の {why}（外して、{chat.NAME} の既定の線で起動する。受け持ちに書いたなら、役の"
            f"割合も効かない）") if why else None


def forced_line(window):
    """自動の compact の線 window（トークン）から、強制の線（トークン）。"""
    return int(window * FORCED_SHARE)


def _holders(value):
    """役の holders・ask_holders の値を、検査しないなら None、するなら持ち主の側とみなす名前の並び（空でもよい）にする。"""
    if value is True:
        return []
    return list(value) if isinstance(value, list) else None


def gh_user(repo_user, shape):
    """部署の会話に渡す gh のアカウントと、注記。dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user。
    利用者の手元の設定を先にするのは、commit された会社の形に書かれたアカウントは、ほかの人のものでありうるため。"""
    company = shape.get("gh_user")
    if repo_user and company and repo_user != company:
        return repo_user, f"gh のアカウントは dispatch の設定の {repo_user} を使う（会社の形の gh_user {company} より先）"
    return repo_user or company, None


def context(role_name, role, company, duty=None, head_office=False, lifecycle=None, shared=None):
    """フックが部署の会話の指示に足す文。会社と役の 1 行に、受け持ち（duty。部署の名前と同じ name の受ける仕事 [[skills]] の項目が
    有れば）と、会社の共通の本文（shared。会社の形の shared_instructions。部署の会話だけ）と、役の本文（会社の形に役の項目と本文が
    有れば）を続ける。受け持ちを足すのは、役を 1 つ（担当）にして、受け持ちごとの
    中身を部署の名前で引くため。head_office は代表の clone（--desk で名付けた窓口）の会話で、部署ではないので部署と書かない。"""
    head = f"この会話は会社「{company}」の{'本社の会話' if head_office else '部署'}で、役は「{role_name}」。"
    if duty and duty.get("description"):
        head += f"受け持ちは「{duty['name']}」（{duty['description']}）。"
    if asked(duty) and not head_office and lifecycle != gitx.PERSISTENT:
        head += LIFETIME_LINES[duty["lifetime"]]
    return (head + (f"\n{shared}" if shared and not head_office else "")
            + (f"\n{role['instructions']}" if role and role["instructions"] else ""))


# 頼まれたときだけ立てる受け持ちの部署の会話の始まりに足す文（役の本文がこの字で寿命を見分ける。claude-plugins の会社の形の担当）
LIFETIME_LINES = {UNTIL_IDLE: "この受け持ちの寿命は until-idle（頼まれたときに立て、手が空いたら畳む）。",
                  PER_ASK: "この受け持ちの寿命は per-ask（タスクごとに部署を立て、完了したら畳む）。"}

SETTINGS_FILE = "company-settings.json"


def write_settings(folder, data):
    """部署を起動するときの設定を、部署の worktree の .git の場所（folder。commit されず、部署と一緒に消える）に書いてパスを返す。
    シェルに JSON を直に打ち込まない（Windows のシェルでは二重引用符を渡せない）。"""
    path = os.path.join(folder, SETTINGS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def write_desk_settings(folder, role):
    """本社の窓口の会話を起動するときの設定を、代表の clone の .git の場所（folder）に書いてパスを返す。役に設定が無ければ None。
    役の設定だけを書き、部署の FIXED は重ねない（裏の会話が自分で worktree を作らないための鍵で、前で動く窓口には要らない）。"""
    data = chat_settings((role or {}).get("settings"))
    return write_settings(folder, data) if data else None


def warnings(role, plugin="works-dispatch"):
    """役の設定が、役を足すフックを持つこのプラグインを切っていれば、その注記。"""
    plugins = ((role or {}).get("settings") or {}).get("enabledPlugins")
    off = [k for k, v in (plugins.items() if isinstance(plugins, dict) else ()) if k.split("@")[0] == plugin and v is False]
    return [f"役 {role['name']} の設定が {', '.join(off)} を切っているので、部署の会話に役の本文が足されない"] if off else []


# 鍵を取り出せなかったときに GH_TOKEN に入れる字（gh が認証に失敗して止まり、ほかのアカウントに落ちない）
NO_TOKEN = "gh-user-not-logged-in"


def env_line(user):
    """SessionStart のフックが CLAUDE_ENV_FILE に足す 1 行。Claude Code は Bash のツールのコマンドごとに、このファイルをシェルのコードとして
    先に走らせる（hooks の文書 "Each Bash command runs the file's contents as shell code before the command itself"）ので、鍵の値は
    書かず、取り出すコマンドを書く。鍵はそのつど gh から取り出され、ファイルにも画面にも残らない。
    取り出せない（そのアカウントでログインしていない）ときは、空にせず使えない字を入れる。空の GH_TOKEN は無いのと同じに扱われ、gh が
    黙って有効なアカウントで動いてしまう（別の人として push やコメントをする）ため。
    起動するコマンドの前に環境変数として置く形は、裏の会話（--bg）に届かなかった（2026-10-16 に 2.1.301 で見た）。"""
    return f'export GH_TOKEN="$(gh auth token --user {shlex.quote(user)} || echo {NO_TOKEN})"'


NO_FLAGS = launch_key(None)   # company.launched の無い部署（この版より前に起動した）は、旗なしで起動したと見る
