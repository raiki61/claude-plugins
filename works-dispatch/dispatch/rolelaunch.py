"""部署と窓口を起動するときの設定を組み立てる。起動の旗（model・effort・account）・起動したときの字（launch_key）・--settings に渡す設定・
keepalive と自動の compact の線・設定のファイルの書き込み・フォルダの信頼の印の写し（distrust）。役の項目を読む所は roleload.py、役の名前や受け持ちの引き方は nodes/role.py。
role ノードから分けた（フィールドの一覧は nodes/role.py の説明）。
"""

from __future__ import annotations

import json
import math
import os
import re
import typing

import deptattrs
import known_keys
from nodes.role import EFFORTS, INHERIT as INHERIT, rent_or_buy_of
from ports import chat, chat_price

if typing.TYPE_CHECKING:
    from accounttypes import AccountPlace, NamedPlace
    from collections.abc import Iterable, Mapping
    import config
    from companytypes import Keepalive, Own, Role, Settings, Skill
    from wiring import Ports

# 部署を起動するときに必ず効かせる設定の鍵。役の設定より強い（裏の会話が自分で worktree を作らず、先に作った作業場で働くため）
FIXED = chat.FIXED_SETTINGS


# 部署だけのモデルと effort（立てるときの --ask・--task と、--move の --model・--effort が渡す）を残す部署の属性 company.<名前>。
# 会社の形の受け持ち・役の値より先に効く（launch_spec）。立っている間は属性に残り、待ち受けが起動し直すとき（--move --if-changed）も、
# --move が起動し直すときも、この値で起動する（会社の形の値へ戻さない）。会社の形に題目の受け持ちを書かずに、汎用の役（作業）の部署を
# 題目ごとに能力の高いモデルで動かすため（my_notes のタスク bd043e。持ち主「それはopus mediumでいこうか。」「部署の設定に題目の名前って書かないでね。」）
OWN_MODEL, OWN_EFFORT = "model", "effort"
# --move の --model・--effort に渡すと、部署だけの値を外して会社の形の値に戻す字
OWN_CLEAR = "-"


def own_of(attrs: deptattrs.Attrs) -> Own:
    """部署の属性（attrs）から、部署だけの {model, effort}（無い物は None）。"""
    return {"model": attrs.model, "effort": attrs.effort}


def own_problem(model: str | None, effort: str | None, clear: bool = False) -> str | None:
    """--model・--effort に渡した値の形が違えば、止める訳。ほかは None。clear なら OWN_CLEAR（外す字）も受ける（--move）。
    model の inherit は役の model と同じく作らない（依頼元の会話の今のモデルを外から読む口が無い）。effort の inherit も受けない
    （部署だけの値は起動し直すたびに使うが、起動し直す待ち受けには依頼元の会話の effort が無い）。"""
    if model is not None and not (clear and model == OWN_CLEAR or model.strip() and model not in (INHERIT, OWN_CLEAR)):
        return ("--model は空でないモデルの名前（opus・sonnet・claude-opus-5-5 など。inherit は作っていない）"
                + (f"か、部署だけの値を外す {OWN_CLEAR}" if clear else ""))
    if effort is not None and not (effort == OWN_CLEAR and clear or effort in EFFORTS):
        return f"--effort は {'・'.join(EFFORTS)} のどれか" + (f"か、部署だけの値を外す {OWN_CLEAR}" if clear else "")
    return None


def launch_spec(role: Role | None, duty: Skill | None = None, own: Own | None = None) -> tuple[str | None, str | None]:
    """部署を起動する (model, effort)。フィールドごとに、部署だけの値（own。own_of が属性から読む）、受け持ち（duty）の値、役の値の順。
    effort の inherit は解かずにそのまま（launch_flags が呼んだ会話の値に解く）。"""
    layers = [x for x in (own, duty, role) if x]
    return (next((x["model"] for x in layers if x.get("model")), None), next((x["effort"] for x in layers if x.get("effort")), None))


def launch_account(role: Role | None, duty: Skill | None = None) -> tuple[str, str] | tuple[None, None]:
    """部署を新しく立てるときに先に使うアカウントの名前と、名指した所（注記に出す字）。(名前, 所) か (None, None)。
    決める順は launch_spec と同じく、部署の受け持ち（duty。duty_of が部署の名前で引く）の値、役の値。"""
    if duty and (account := duty.get("account")):
        return account, f"受け持ち {duty['name']}"
    if role and (account := role.get("account")):
        return account, f"役 {role['name']}"
    return None, None


def desk_flags(role: Role | None) -> tuple[str | None, str | None]:
    """本社の窓口の会話を起動するときの (--model の値, --effort の値)。役のフィールドの値で、effort の inherit は旗を付けない（窓口には
    引き継ぐ呼んだ会話が無い）。None なら旗を付けない。"""
    model, effort = launch_spec(role)
    return model, None if effort == INHERIT else effort


def desk_spec(role: Role | None) -> tuple[str | None, str | None]:
    """窓口の会話が起きるときに効く (model, effort)。--tree の窓口の行に出す。フィールドごとに、旗（desk_flags）が --settings に渡す
    役の設定（[roles.settings]）の model・effortLevel より先に効き（CLI の文書）、どちらも無ければ None（アカウントの既定）。"""
    model, effort = desk_flags(role)
    conf = (role.get("settings") if role else None) or {}

    def pick(v: object) -> str | None:
        return v if isinstance(v, str) and v else None
    return model or pick(conf.get("model")), effort or pick(conf.get("effortLevel"))


def launch_key(role: Role | None, duty: Skill | None = None, own: Own | None = None) -> str:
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


def launch_flags(role: Role | None, env: Mapping[str, str], duty: Skill | None = None, own: Own | None = None) -> tuple[str | None, str | None, str | None]:
    """部署を起動するときの (--model の値, --effort の値, 注記)。値が None なら旗を付けない（アカウントの既定のまま）。
    決める順はフィールドごとに、部署だけの値（own。立てるときの --model・--effort）、部署（duty。部署の名前で duty_of が引いた受け持ち
    [[skills]] の項目）の値、役の値、アカウントの既定。
    effort が inherit なら、呼んだ会話の今の effort（env の CLAUDE_EFFORT）。読めなければ旗を付けず、注記にする（止めない）。"""
    model, effort = launch_spec(role, duty, own)
    if effort != INHERIT:
        return model, effort, None
    if chat.effort_of(env):
        return model, chat.effort_of(env), None
    who = f"部署 {duty['name']}" if duty and duty.get("effort") else f"役 {role['name']}" if role else "この部署"
    return model, None, (f"{who} の effort は inherit だが、呼んだ会話の effort が分からない（{chat.EFFORT_ENV} が無い。"
                         f"{chat.NAME} の外から打ったか、依頼元のモデルが effort を持たない）ので、アカウントの既定の effort で起動する")


def _merge(base: Settings, top: Settings) -> Settings:
    out = dict(base)
    for k, v in top.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def _layered(role: Role | None, duty: Skill | None = None) -> Settings | None:
    """役の設定（[roles.settings]）に、受け持ちの設定（[[skills]] の settings）を上から重ねた物（dict）。どちらも無ければ None。"""
    got = _merge((role.get("settings") if role else None) or {}, (duty.get("settings") if duty else None) or {})
    return got or None


def settings_for(role: Role | None, duty: Skill | None = None) -> Settings:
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


def keepalive_for(role: Role | None, duty: Skill | None = None, notes: list[str] | None = None, read: float = chat_price.CACHE_READ_RATE, env: Mapping[str, str] | None = None) -> Keepalive | None:
    """部署か窓口の keepalive の {every: 秒, text: 字, ttl: 秒, limit: 続けて送る本数の上限}。送らないなら None。会社の形に何も
    書かなくても送り、役か受け持ちの rent_or_buy = false（rent_or_buy_of）だけが止める。every はキャッシュの寿命（cache_ttl。会話の
    環境変数 env と、役と受け持ちの設定を重ねた promptCacheTtl〔_layered〕から読む）から KEEPALIVE_MARGIN を引いた秒で、借りるか買うかの
    部品が答えないときの控え。寿命が無い・分からないなら、送っても寿命の切れた後に届くので送らず、訳を notes（並び）に足す。read は
    会話のモデルのキャッシュの読みの倍率（chat_price.read_rate）。"""
    if not rent_or_buy_of(role, duty):
        return None
    ttl, why = cache_ttl_for(role, duty, env)
    if ttl is None:
        if notes is not None:
            notes.append(f"{why}ので、keepalive を送らない")
        return None
    # 続けて送るのは、送った分の読みの値段が、切れたときの書き直し 1 回の値段に届くまで（スキーのレンタルと購入の問題の、借り続けて
    # 買値に届いたら買う手。待ちの長さを知らなくても、最善の手の 2 倍の費用で収まる）。読みが 0.1 倍のモデルで 5 分なら 13 本、1 時間なら
    # 20 本。0.05 倍なら 25 本と 40 本、0.025 倍なら 50 本と 80 本（どのモデルが何倍かは chat_price）
    limit = math.ceil(chat_price.CACHE_WRITE_RATE[ttl] / read)
    return {"every": ttl - KEEPALIVE_MARGIN, "text": KEEPALIVE_TEXT, "ttl": ttl, "limit": limit}


def cache_ttl_for(role: Role | None, duty: Skill | None = None, env: Mapping[str, str] | None = None) -> tuple[int, None] | tuple[None, str]:
    """部署か窓口の会話のキャッシュの寿命（cache_ttl。起動の設定は役と受け持ちの設定を重ねた promptCacheTtl〔_layered〕）。"""
    return cache_ttl((_layered(role, duty) or {}).get(chat.CACHE_TTL_SETTING), env or {})


def cache_ttl(written: object, env: Mapping[str, str]) -> tuple[int, None] | tuple[None, str]:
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


def auto_compact_for(role: Role | None, duty: Skill | None = None, env: Mapping[str, str] | None = None) -> tuple[int, None] | tuple[None, str]:
    """部署か窓口の会話の、Claude Code の自動の compact の線（auto_compact。起動の設定は役と受け持ちの設定を重ねた物〔_layered〕の
    autoCompactPercent〔chat.AUTO_COMPACT_PCT_SETTING〕と autoCompactWindow〔chat.AUTO_COMPACT_SETTING〕）。"""
    got = _layered(role, duty) or {}
    return auto_compact(got.get(chat.AUTO_COMPACT_SETTING), env or {}, got.get(chat.AUTO_COMPACT_PCT_SETTING))


def compact_percent(value: object) -> tuple[int | None, str | None]:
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


def model_window(env: Mapping[str, str]) -> int:
    """会話のモデルの文脈の上限（トークン）。今のモデルは chat.MODEL_WINDOW で、1M を切る環境変数が 1 なら chat.NO_1M_WINDOW。"""
    return chat.NO_1M_WINDOW if env.get(chat.NO_1M_ENV) == "1" else chat.MODEL_WINDOW


def _window_setting(written: object, env: Mapping[str, str]) -> tuple[int | None, str | None]:
    """自動の compact の窓の指定（環境変数が起動の設定 written より先）。(トークン か None, 訳 か None)。どちらも無ければ (None, None)。"""
    low, high = chat.AUTO_COMPACT_RANGE
    for name, value in ((f"環境変数 {chat.AUTO_COMPACT_ENV}", env.get(chat.AUTO_COMPACT_ENV) or None), (chat.AUTO_COMPACT_SETTING, written)):
        if value is None:
            continue
        got = None if isinstance(value, bool) else value if isinstance(value, int) else _TOKENS.fullmatch(str(value).strip())
        if got is not None and not isinstance(got, int):
            got = int(got[1]) * {"": 1, "k": 1000, "m": 1000000}[got[2].lower()]
        if got is None or not low <= got <= high:
            return None, f"{name} の {value!r} は {low} から {high} までのトークンの数でない"
        return got, None
    return None, None


def _percent_setting(env: Mapping[str, str], percent: object) -> tuple[int | None, str | None]:
    """自動の compact の割合の指定（環境変数が会社の形の値 percent より先）。(割合 か None, 訳 か None)。"""
    pct = None
    for name, value in ((f"環境変数 {chat.AUTO_COMPACT_PCT_ENV}", env.get(chat.AUTO_COMPACT_PCT_ENV)), (chat.AUTO_COMPACT_PCT_SETTING, percent)):
        pct, why = compact_percent(value)
        if why and name != chat.AUTO_COMPACT_PCT_SETTING:
            continue   # 会話の環境変数の形が違えば、Claude Code と同じく使わず、会社の形の割合を読む
        if why:
            return None, f"{name} の {why}"
        if pct is not None:
            break
    return pct, None


def auto_compact(written: object, env: Mapping[str, str], percent: object = None) -> tuple[int, None] | tuple[None, str]:
    """Claude Code の自動の compact が打つ文脈の量（トークン）と、決められないときの訳（(トークン, None) か (None, 訳)）。
    窓は、環境変数 chat.AUTO_COMPACT_ENV が起動の設定の値（written）より先に効き、どちらも無ければモデルの窓（model_window）。
    割合は、環境変数 chat.AUTO_COMPACT_PCT_ENV が会社の形の値（percent）より先に効く。割合が在れば、線は窓 × 割合（窓が頭）で、
    モデルの窓が広がれば線も一緒に上がる。窓 × 割合が窓の chat.AUTO_COMPACT_BUFFER 手前より上なら、そこで頭を打つ（文書
    「higher ones stop at its default threshold」）。割合が無ければ線は窓（前の版と同じ。Claude Code は窓の chat.AUTO_COMPACT_BUFFER 手前で
    打つ。窓だけのときはモデルの窓で頭を打たない。前の版と同じで、references/roles.md の autoCompactWindow の項 2 に書いた）。
    会話の環境変数の割合の形が違えば、使わずに会社の形の割合を読む。どれも書いていない（Claude Code がモデルに合わせて選ぶ）とき・幅の外か数でない値（Claude Code は 10 万に直すか無視する）は、
    線が分からないので訳を返す。env は会話の環境変数（フックは会話の環境を継ぐ）。"""
    window, why = _window_setting(written, env)
    if why:
        return None, why
    pct, why = _percent_setting(env, percent)
    if why:
        return None, why
    if pct is None:
        if window is None:
            return None, (f"{chat.AUTO_COMPACT_PCT_SETTING} も {chat.AUTO_COMPACT_SETTING} も書いていない（{chat.NAME} がモデルに"
                          f"合わせて選ぶ線は分からない）")
        return window, None
    cap = min(window or model_window(env), model_window(env))
    return min(cap * pct // 100, cap - chat.AUTO_COMPACT_BUFFER), None


def chat_settings(data: Settings) -> Settings:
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


def compact_problem(settings: object, where: str) -> str | None:
    """会社の形の設定の表（[roles.settings] か受け持ちの settings）の autoCompactPercent の形が違えば、注記の文。正しいか無ければ None。"""
    if not isinstance(settings, dict):
        return None
    _, why = compact_percent(settings.get(chat.AUTO_COMPACT_PCT_SETTING))
    return (f"{where}: {chat.AUTO_COMPACT_PCT_SETTING} の {why}（外して、{chat.NAME} の既定の線で起動する。受け持ちに書いたなら、役の"
            f"割合も効かない）") if why else None


def forced_line(window: int) -> int:
    """自動の compact の線 window（トークン）から、強制の線（トークン）。"""
    return int(window * FORCED_SHARE)


SETTINGS_FILE = "company-settings.json"


def distrust(ports: Ports, account: AccountPlace | NamedPlace, source: str, path: str, others: Iterable[config.Account]) -> str | None:
    """アカウント account に、場所 path の信頼の印を元の clone source の印から写す（会話がフォルダの信頼の確認の画面で止まらない）。
    信頼できていれば None、できなければ訳の語（"source_untrusted" は、どのアカウントも元の clone を信頼していない）。"""
    try:
        got = ports.trust(account, source, path, others)
    except OSError as e:
        return f"書けない（{e}）"
    return None if got in ("inherited", "already") else got


def write_settings(folder: str, data: Settings) -> str:
    """部署を起動するときの設定を、部署の worktree の .git の場所（folder。commit されず、部署と一緒に消える）に書いてパスを返す。
    シェルに JSON を直に打ち込まない（Windows のシェルでは二重引用符を渡せない）。"""
    path = os.path.join(folder, SETTINGS_FILE)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def write_desk_settings(folder: str, role: Role | None) -> str | None:
    """本社の窓口の会話を起動するときの設定を、代表の clone の .git の場所（folder）に書いてパスを返す。役に設定が無ければ None。
    役の設定だけを書き、部署の FIXED は重ねない（裏の会話が自分で worktree を作らないための鍵で、前で動く窓口には要らない）。"""
    settings = role.get("settings") if role else None
    data = chat_settings(settings) if settings else None
    return write_settings(folder, data) if data else None


NO_FLAGS = launch_key(None)   # company.launched の無い部署（この版より前に起動した）は、旗なしで起動したと見る
