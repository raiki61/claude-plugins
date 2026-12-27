#!/usr/bin/env python3
"""role ノード: 役の名前と受け持ちの引き方（current・pick・duty_of など）、部署の席の見え方（seat）、部署の会話に足す文（context・env_line）。会社の形のファイルを読む所は roleload.py、部署を起動するときの設定を組み立てる所は rolelaunch.py に分けた（このファイルは何も書かない）。

役のフィールドの一覧は、読む roleload.py と、旗・設定にする rolelaunch.py の両方が使うので、ここに書く。

会社の形の設計（docs/specs/2026-10-16-company-shape-design.md）の 4.7（役ごとに起動時の文脈を絞る）と 4.8（役の渡し方）に当たる。
役は会社の形の [[roles]] に 1 つずつ書く。フィールドは次のとおり（一覧は known_keys.COMPANY）。知らないフィールドと外したフィールドは
読まず、役の項目の odd に名前を残す（注記は tree.read_info が出す）。odd の有る役へは、--deliver も --ask も送らない（その役の結果報告とタスクの
ゲート〔deliver_check・holders・ask_check・ask_holders〕の鍵を書き間違えたか、鍵が版で消えたかもしれず、黙って通すと検査を緩めるため。shaperole.gate_keys）。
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

入口の dispatch.py --task が起動するときに roleload.load・pick・rolelaunch.settings_for・rolelaunch.write_settings・gh_user・warnings を呼び、
プラグインのフック role_hook.py が context と env_line を呼ぶ。
"""

from __future__ import annotations

import dataclasses
import shlex
import typing

from kit.outcome import Refused
import deptattrs
import gitx

if typing.TYPE_CHECKING:
    from taskcore.ids import AskId
    from collections.abc import Iterable, Sequence
    from companytypes import Lifetime, Role, Shape, Skill

# 役の effort に書ける値（CLI の文書の --effort の Options）と、依頼元と同じ値で起動する印
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultracode")
INHERIT = "inherit"

# 部署の寿命（会社の形の lifetime の値）と、次のタスクのときの会話（context の値）。書かなければ per-ask と carry
PER_ASK: typing.Final = "per-ask"
UNTIL_IDLE: typing.Final = "until-idle"
ALWAYS: typing.Final = "always"
LIFETIMES: tuple[Lifetime, ...] = (PER_ASK, UNTIL_IDLE, ALWAYS)
# 外した寿命の値 → 今の値。読まずに注記を出すだけ（古い値を読む期間は置かない。外した鍵の known_keys.COMPANY_RETIRED と同じ扱い）。
# on-demand は「頼まれたら立てる」を言い、always との違い（手が空いたら畳むか）が名前に出なかったので until-idle に替えた（持ち主 2026-11-01。タスク 76a031）
LIFETIMES_RETIRED = {"on-demand": UNTIL_IDLE}
CONTEXTS = NEW, CARRY = ("new", "carry")
# タスクごとに空の会話で受ける部署の属性 company.fresh の値（役の context = "new" を写す。無ければ会話を引き継ぐ）
FRESH = "true"
# --role を渡さず、会社の形に default_role も無いときの役（一度きりの作業をする役。持ち主 2026-10-16 にサブエージェントから改名）
DEFAULT = "作業"
# 会社の形に desk_role も本社の役も無いときの、本社の会話の役（持ち主 2026-10-16）
DESK = "窓口"
# dispatch が開く PR・issue の部署の役（組み込み。会社の形に書かなくても在り、[[roles]] に同じ名前を書けばその項目が先に効く。
# 中身は roleload.BUILTIN。2026-12-10 に PR の会話を役の無い会話から部署にした。タスク 957fdb）。この名前の役の部署は、どれも PR の
# 部署として扱われる（is_pr）ので、会社の形でほかの用途の役にこの名前を付けない
PR = "PR"


def is_pr(attrs: deptattrs.Attrs) -> bool:
    """その場所の部署が PR・issue の部署（prdept.open_pr が立てた、役 PR の部署）か。部署の属性 company.role だけで決める。
    前の版が PR の場所に書いた開いた印（company.opened）は、後でその場所を使い直した作業の部署にも残るので見ない（2026-12-11 に
    example-app で、印の残る作業の部署を一覧の回が PR の部署として開き直した。タスク 18d4d2）。"""
    return attrs.role == PR

# 部署の席の見え方（herdr の作業場の印 kind と、--tree に役の後ろへ添える字）は「<lifetime> · <context>」の 2 語（per-ask は会話を
# 引き継ぐ次のタスクが無いので 1 語）で、rent-or-buy を切った部署だけ「rent-or-buy off」を足す。機械が比べ・並べるのは席のキー（seat。
# 語を「.」でつないだ ASCII の字）で、見せる語（seat_label）は表示にだけ使う（docs/standards/machine-readable-values.md の決まり 3）
ROB_OFF = "rent-or-buy-off"
SEAT_WORDS = {ROB_OFF: "rent-or-buy off"}


def seat(attrs: deptattrs.Attrs, skills: Iterable[Skill] = (), shape: Shape | None = None) -> str | None:
    """部署の席のキー（例 always.carry・until-idle.new・per-ask・per-ask.rent-or-buy-off）。役が無ければ None。寿命は属性
    company.lifecycle（部署を立てたときの寿命の印）が persistent なら always、ほかは部署の名前で引いた受け持ち（asked_of。
    skills は tree.read_info の受け持ちの並び）の until-idle か per-ask、無ければ per-ask。会話は属性 company.fresh（役の context を
    写した物）。rent-or-buy は会社の形（shape。roleload.load の結果）の役と受け持ちの rent_or_buy（rent_or_buy_of）。"""
    if not attrs.role:
        return None
    name = attrs.name
    duty = asked_of(skills, name)
    life = ALWAYS if attrs.lifecycle == gitx.PERSISTENT else duty["lifetime"] if duty else PER_ASK
    parts = [life] + ([] if life == PER_ASK else [NEW if attrs.fresh else CARRY])
    the_role = entry(shape, attrs.role) if shape else None
    if not rent_or_buy_of(the_role, duty_of(skills, name)):
        parts.append(ROB_OFF)
    return ".".join(parts)


def seat_label(key: str | None) -> str | None:
    """席のキー（seat）の見せる語（「always · carry」など）。"""
    return " · ".join(SEAT_WORDS.get(w, w) for w in key.split(".")) if key else None


# 部署を並べる仕事の流れの順（席のキーの頭 2 語 → 順。持ち主 2026-10-17 の案 A）。役の無い場所は最後
FLOW = ("always.carry", "always.new", "until-idle.carry", "until-idle.new", "per-ask")


def flow_rank(key: str | None, name: str | None, duties: Iterable[str]) -> tuple[int, int]:
    """部署の、仕事の流れの順の鍵（小さい方が先）。key は席のキー（seat）、name は部署の名前。always · carry（相談の社長室など）、
    always · new（担当）、until-idle（この中と always · new の中は duties の並び〔会社の形の [[skills]] の名前の書き順〕）、per-ask（作業）、
    役の無い場所。同じ鍵の物の順は呼ぶ側が決める（herdr の並びは今の順、--tree はブランチの名前）。herdr の作業場の並び
    （sync.flow_order）と --tree の部署の並び（tree.build）が同じ鍵を使う。"""
    head = ".".join(w for w in (key or "").split(".") if w != ROB_OFF)
    rank = FLOW.index(head) if head in FLOW else len(FLOW)
    names = list(duties)
    if name is None or name not in names or head == PER_ASK or rank == len(FLOW):
        return rank, len(names)
    return rank, names.index(name)


def lifetime_of(value: object, where: str, problems: list[str], allowed: Sequence[Lifetime] = LIFETIMES) -> Lifetime | None:
    """会社の形の lifetime の値を読む。書いていなければ None。形が違えば problems に書いて None（書いていないのと同じ）。外した値
    （LIFETIMES_RETIRED）は、今の値を添えて problems に書き、同じく None。"""
    known = next((x for x in allowed if x == value), None)
    if value is None or known:
        return known
    now = LIFETIMES_RETIRED.get(value) if isinstance(value, str) else None
    if now in allowed:
        problems.append(f"{where}: 外した値 lifetime = \"{value}\" は読まない（{now} に名前を替えた。lifetime = \"{now}\" と書く）")
        return None
    problems.append(f"{where}: lifetime は {'・'.join(allowed)} のどれか。外す")
    return None


def lifetime_at(role: Role | None, skills: Iterable[Skill], name: str | None) -> Lifetime:
    """役 role で名前 name の部署を立てるときの寿命。部署の名前で引いた受け持ち（duty_of）の寿命（受け持ちの lifetime、無ければ
    受け持ちの役の lifetime。tree.read_info が解いた物）が、名前が受け持ちと同じ部署か per-ask の受け持ちのタスクごとの部署なら先に効き、
    ほかは役の lifetime（書かなければ per-ask）。"""
    duty = duty_of(skills, name)
    if duty and duty.get("lifetime") and (duty["name"] == name or duty["lifetime"] == PER_ASK):
        return duty["lifetime"]
    return (role.get("lifetime") if role else None) or PER_ASK


def rent_or_buy_of(role: Role | None, duty: Skill | None = None) -> bool:
    """借りるか買うかの判断を効かせるか。受け持ちの rent_or_buy、役の rent_or_buy の順に書いた物、どちらも無ければ効かせる（True）。"""
    for told in (duty.get("rent_or_buy") if duty else None, role.get("rent_or_buy") if role else None):
        if told is not None:
            return told
    return True


def current(shape: Shape, name: str) -> str:
    """役の名前を今の名前に引き直す（前の名前 former_names なら今の役の名前。ほかはそのまま）。"""
    return name if not name or name in shape["roles"] else shape.get("former", {}).get(name, name)


def entry(shape: Shape, name: str | None) -> Role | None:
    """役の名前で引く役の項目か None。会社の形の [[roles]]（前の名前は今の役に引く）を先に、無ければ組み込みの役（shape の builtin。
    roleload.load が足す）。役の項目を名前で引く所は、ここを通す（組み込みの役の部署にも、起動の設定と役の本文が同じ道で効くように）。"""
    if not name:
        return None
    return shape["roles"].get(current(shape, name)) or shape.get("builtin", {}).get(name)


def default(shape: Shape, builtin: str) -> tuple[str, str | None]:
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


def pick(shape: Shape, name: str, explicit: bool) -> Role | Refused | None:
    """役の名前から役の項目（無ければ None）。会社の形に役が書かれていて、名前を明示したのに無ければ、止める訳を返す
    （書き損じで設定が黙って効かないのを防ぐ）。明示していない既定の役が無いのはここでは止めない（--role を省いた道は、先に default が止める）。"""
    got = entry(shape, name)
    if got is None and explicit and shape["roles"]:
        return Refused(f"役 {name} が会社の形に無い（在る役: {', '.join(shape['roles'])}）")
    return got


def seat_problem(shape: Shape, role_name: str, role: Role | None, duties: Iterable[Skill], name: str) -> str | None:
    """受け持ちの席の役（lifetime = "always" で、会社の形の受け持ち [[skills]] の role に名指される役。担当）の部署を、その役の
    受け持ちの名前でない名前で立てようとしたら、止める訳。ほかは None。席の役は、部署の名前が受け持ちの名前のときだけ席なので、
    「<受け持ち>：<主題>」のような一度きりの仕事の名前で立てると、always の部署が誰の席でもないまま残る（my_notes のタスク 90b7d8。
    「調べもの：指示の細かさと下位モデルの精度」が担当の always の部署で立ち、--clean で畳まれず、使用上限で移るフックが起動し直し続けた）。
    受け持ちに名指されない always の役（相談の社長室など）は、名前を問わない。"""
    if lifetime_at(role, duties, name) != ALWAYS:
        return None   # until-idle と per-ask の部署は、受け持ちの名前でなくても畳まれるので席を残さない
    held = [s["name"] for s in duties if (owner := s.get("role")) and current(shape, owner) == current(shape, role_name)]
    if not held or name in held:
        return None
    other = shape.get("default_role")
    to = (f"--role {other}（--ask なら <会社>/{other}）" if other and other != role_name and other in shape["roles"]
          and shape["roles"][other]["lifetime"] != ALWAYS else "lifetime が always でない役")
    return (f"役 {role_name} は受け持ちごとに 1 つの always の部署で、部署の名前は受け持ちの名前（{'・'.join(held)}）。"
            f"「{name}」はどれでもないので、この役で立てると誰の席でもない always の部署が残る。一度きりの仕事は {to}で頼む")


# 一度きりの部署の名前で、受け持ちの名前と何をするかを分ける字（「<受け持ち>：<何をするか>」。--init-company の下書きの役の本文の決まり）
DUTY_SEP = "："


def duty_of(skills: Iterable[Skill], name: str | None) -> Skill | None:
    """部署の名前（name）で引く受け持ち（[[skills]] の項目）。名前が受け持ちの name と同じ物（always・until-idle の部署）を先に、無ければ名前の
    DUTY_SEP より前（長い方から）が受け持ちの name と同じ物（「<受け持ち>：<何をするか>」の一度きりの部署）。どちらも無ければ None。
    起動の設定（model・effort・settings）を引くときに使う（launch_flags・launch_key・settings_for）。"""
    if not name:
        return None
    # 受け持ちの名前に DUTY_SEP が入っていても当たるよう、長い頭から順に試す
    heads = [name] + [name[:i] for i in range(len(name) - 1, 0, -1) if name[i] == DUTY_SEP]
    return next((x for h in heads for x in skills if x.get("name") == h), None)


def asked_of(skills: Iterable[Skill], name: str | None) -> Skill | None:
    """部署の名前（name）で引く、頼まれたときだけ立てる受け持ち（lifetime が until-idle か per-ask。tree.read_info が受け持ちの役の
    lifetime まで解いた物）。名前が until-idle の受け持ちの name と同じ物か、タスクごとの部署（per-ask の受け持ちの
    「<受け持ち>：<何をするか>」の部署。per_ask_name が名付ける）。どちらでもなければ None。"""
    duty = duty_of(skills, name)
    if duty is None:
        return None
    life = duty.get("lifetime")
    return duty if life == PER_ASK or life == UNTIL_IDLE and duty["name"] == name else None


def asked(duty: Skill | None) -> typing.TypeGuard[Skill]:
    """受け持ち（tree.read_info の 1 件）が、頼まれたときだけ立てる物（lifetime が until-idle か per-ask）か。宛て方 --ask <会社>/<受け持ち> で
    その受け持ちの部署を立てる（deliver_target.find_target）。"""
    return duty is not None and duty.get("lifetime") in (UNTIL_IDLE, PER_ASK)


def per_ask_name(duty_name: str, ask_id: AskId) -> str:
    """タスクごとの部署（lifetime = "per-ask" の受け持ち）の名前。「<受け持ち>：<タスク番号の終わり 6 字>」（ブランチ work/ask-<同じ 6 字> と揃える）。"""
    return f"{duty_name}{DUTY_SEP}{ask_id[-6:]}"


def gh_user(repo_user: str | None, shape: Shape) -> str | None:
    """部署の会話に渡す gh のアカウント。dispatch の設定の [[repos]] の gh_user を先に、無ければ会社の形の gh_user。
    利用者のローカルの設定を先にするのは、commit された会社の形に書かれたアカウントは、ほかの人のものでありうるため。"""
    return repo_user or shape.get("gh_user")


def gh_user_note(repo_user: str | None, shape: Shape) -> str | None:
    """dispatch の設定と会社の形の gh のアカウントが食い違い、設定の方を使う（gh_user）ときの注記。"""
    company = shape.get("gh_user")
    if repo_user and company and repo_user != company:
        return f"gh のアカウントは dispatch の設定の {repo_user} を使う（会社の形の gh_user {company} より先）"
    return None


@dataclasses.dataclass(frozen=True)
class Membership:
    """会話の所属: 会社の名前（company）・受け持ち（duty。部署の名前と同じ name の [[skills]] の項目。無ければ None）・本社の窓口か
    （head_office）・寿命（lifecycle。属性 company.lifecycle）。"""
    company: str
    duty: Skill | None = None
    head_office: bool = False
    lifecycle: str | None = None


def context(role_name: str, role: Role | None, member: Membership, shared: str | None = None) -> str:
    """フックが部署の会話の指示に足す文。member は会話の所属（Membership）。会社と役の 1 行に、受け持ち（duty。部署の名前と同じ name の受ける仕事 [[skills]] の項目が
    有れば）と、会社の共通の本文（shared。会社の形の shared_instructions。部署の会話だけ）と、役の本文（会社の形に役の項目と本文が
    有れば）を続ける。受け持ちを足すのは、役を 1 つ（担当）にして、受け持ちごとの
    中身を部署の名前で引くため。head_office は代表の clone（--desk で名付けた窓口）の会話で、部署ではないので部署と書かない。"""
    duty, head_office = member.duty, member.head_office
    head = f"この会話は会社「{member.company}」の{'本社の会話' if head_office else '部署'}で、役は「{role_name}」。"
    if duty and duty.get("description"):
        head += f"受け持ちは「{duty['name']}」（{duty['description']}）。"
    if asked(duty) and not head_office and member.lifecycle != gitx.PERSISTENT:
        head += LIFETIME_LINES[duty["lifetime"]]
    return (head + (f"\n{shared}" if shared and not head_office else "")
            + (f"\n{role['instructions']}" if role and role["instructions"] else ""))


# 頼まれたときだけ立てる受け持ちの部署の会話の始まりに足す文（役の本文がこの字で寿命を見分ける。claude-plugins の会社の形の担当）
LIFETIME_LINES = {UNTIL_IDLE: "この受け持ちの寿命は until-idle（頼まれたときに立て、手が空いたら畳む）。",
                  PER_ASK: "この受け持ちの寿命は per-ask（タスクごとに部署を立て、完了したら畳む）。"}


def warnings(role: Role | None, plugin: str = "works-dispatch") -> list[str]:
    """役の設定が、役を足すフックを持つこのプラグインを切っていれば、その注記。"""
    settings = role.get("settings") if role else None
    plugins = settings.get("enabledPlugins") if settings else None
    if role is None or not isinstance(plugins, dict):
        return []
    off = [k for k, v in plugins.items() if k.split("@")[0] == plugin and v is False]
    return [f"役 {role['name']} の設定が {', '.join(off)} を切っているので、部署の会話に役の本文が足されない"] if off else []


# 鍵を取り出せなかったときに GH_TOKEN に入れる字（gh が認証に失敗して止まり、ほかのアカウントに落ちない）
NO_TOKEN = "gh-user-not-logged-in"


def env_line(user: str) -> str:
    """SessionStart のフックが CLAUDE_ENV_FILE に足す 1 行。Claude Code は Bash のツールのコマンドごとに、このファイルをシェルのコードとして
    先に走らせる（hooks の文書 "Each Bash command runs the file's contents as shell code before the command itself"）ので、鍵の値は
    書かず、取り出すコマンドを書く。鍵はそのつど gh から取り出され、ファイルにも画面にも残らない。
    取り出せない（そのアカウントでログインしていない）ときは、空にせず使えない字を入れる。空の GH_TOKEN は無いのと同じに扱われ、gh が
    黙って有効なアカウントで動いてしまう（別の人として push やコメントをする）ため。
    起動するコマンドの前に環境変数として置く形は、裏の会話（--bg）に届かなかった（2026-10-16 に 2.1.301 で見た）。"""
    return f'export GH_TOKEN="$(gh auth token --user {shlex.quote(user)} || echo {NO_TOKEN})"'
