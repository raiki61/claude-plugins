"""会社の形と部署の属性から、その場所の役の値を読む部品（役の名前の書き直し rename_role・起動の値 launch_key・keepalive の設定・
プロンプトキャッシュの寿命と自動の compact の線）。役の本文を組む text_for・席の取り合い・開いた問いの文は持たない。
role_hook.py から分けた（役の本文を足すフックと、待ち受けの部品〔wake_*・moverestart〕が読む）。
"""

from __future__ import annotations

import os
import typing

import config
from kit import filex
from kit.outcome import Refused
import deptattrs
import gitx
import rolelaunch
import roleload
from nodes import provision, role, tree
from ports import chat_price

if typing.TYPE_CHECKING:
    from collections.abc import Mapping
    from companytypes import Info, Keepalive, Role, Shape, Skill


def shape_at(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[str, Info, Shape] | None:
    """(会社のルート, 会社の情報, 会社の形)。git でなければ None。"""
    common = gitx.common_dir(cwd)
    if not common:
        return None
    root = gitx.root_of(common)
    info = tree.read_info(root, config.folder_of(attrs.config, env), gitx)
    return root, info, roleload.load(info["path"], info["text"])


def role_in_shape(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[Info, Shape, Role | None] | None:
    """属性に役が在る場所の (会社の形の読み込み情報, 会社の形, 役)。役が無い・会社の形を読めないときは None。役は会社の形に無ければ None。"""
    got = attrs.role and shape_at(cwd, attrs, env)
    if not got:
        return None
    _, info, shape = got
    return info, shape, role.entry(shape, attrs.role)


def launch_key(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> str | None:
    """その場所の部署を今起動するなら属性 company.launched に書く字（rolelaunch.launch_key）。会社の形を読めない・役が無いときは None
    （読めないのを「model・effort を外した」と取り違えて起動し直さない）。"""
    got = role_in_shape(cwd, attrs, env)
    if not got:
        return None
    info, shape, the_role = got
    if the_role is None or shape["problems"] or info.get("problems"):
        return None
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    if here and common and filex.same(here, common):
        return rolelaunch.launch_key(the_role)   # 窓口は部署でないので受け持ちを引かない（--move の _move_desk が起動する値と揃える）
    # 部署だけの値（立てるときの --model・--effort。属性 company.model・company.effort）も入れる（会社の形の値へ戻して起動し直さない）
    return rolelaunch.launch_key(the_role, role.duty_of(info.get("skills", []), attrs.name), rolelaunch.own_of(attrs))


def keepalive_of(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ, read: float = chat_price.CACHE_READ_RATE) -> Keepalive | None:
    """その場所の部署か窓口の keepalive（rolelaunch.keepalive_for の {every, text, ttl, limit}）。送らない・会社の形を読めない・属性に役が無いときは
    None。寿命の値が読めずに送らないときは、その訳を注記に出す。read は会話のモデルのキャッシュの読みの倍率。窓口も読む（タスクは
    受けないが、出したタスクの返事を待つ間に送る。wake_warm.warm_for）。窓口は部署でないので受け持ちを引かず、役の値だけで決める
    （--move・--desk が窓口を起動する設定〔rolelaunch.write_desk_settings〕と寿命を揃える。launch_key と同じ）。"""
    found = role_duty(cwd, attrs, env)
    if not found:
        return None
    notes: list[str] = []
    conf = rolelaunch.keepalive_for(*found, notes, read, env)
    for n in notes:
        filex.warn(f"注記: {n}")
    return conf


def role_duty(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str]) -> tuple[Role | None, Skill | None] | None:
    """その場所の (役, 受け持ち)。属性に役が無い（部署でも窓口でもない）・git でないときは None。会社の形に無い役（会社の形の無い
    リポジトリの既定の役「作業」など）は役を None にする（rent-or-buy は鍵を書かなくても全部の部署で効くので、役の項目が無くても既定で
    効かせる）。ただし会社の形を読めず（problems）役も引けないときは、rent_or_buy = false を書いたかを確かめられないので None。窓口は
    部署でないので受け持ちを None にする。"""
    got = role_in_shape(cwd, attrs, env)
    if not got:
        return None
    info, shape, the_role = got
    if the_role is None and (shape["problems"] or info.get("problems")):
        return None
    here, common = gitx.git_dir(cwd), gitx.common_dir(cwd)
    desk = here and common and filex.same(here, common)
    return the_role, None if desk else role.duty_of(info.get("skills", []), attrs.name)


def cache_ttl_of(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> int | None:
    """その場所の会話のプロンプトキャッシュの寿命の秒（rolelaunch.cache_ttl。会社の形の役と受け持ちの promptCacheTtl と会話の環境変数から読む）。
    役が無ければ環境変数だけで決める。決められなければ None。rent-or-buy を切った場所でも読む（wake_compact.compact_turn）。"""
    found = role_duty(cwd, attrs, env)
    ttl = rolelaunch.cache_ttl_for(*found, env) if found else rolelaunch.cache_ttl(None, env)
    return None if isinstance(ttl, Refused) else ttl


def auto_compact_of(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> int | Refused:
    """その場所の会話の、Claude Code の自動の compact の線（rolelaunch.auto_compact。会社の形の役と受け持ちの autoCompactPercent・
    autoCompactWindow と会話の環境変数から読む）。決められなければ訳。役が無ければ環境変数だけで決める。"""
    found = role_duty(cwd, attrs, env)
    return rolelaunch.auto_compact_for(*found, env) if found else rolelaunch.auto_compact(None, env)


def rename_role(cwd: str, attrs: deptattrs.Attrs, env: Mapping[str, str] = os.environ) -> str | None:
    """属性 company.role が役の前の名前（former_names）なら、今の名前に書き直す。書いたら今の名前、書かなければ None。"""
    if not attrs.role:
        return None
    got = shape_at(cwd, attrs, env)
    if not got:
        return None
    now = role.current(got[2], attrs.role)
    if not now or now == attrs.role:
        return None
    provision.mark(cwd, got[0], {"role": now}, gitx)
    return now
