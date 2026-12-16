"""結果報告（--deliver）を送った後の閉じ方（結果報告済みの印・依頼元が自分自身のときの閉じ方・代表の clone のメインブランチのそろえ）と、
ログの status の値。段の並びと送り方は delivers.py、返すタスクの引き当ては deliver_find.py が持つ。流れから呼ばれる部品。
"""

import json
import os

import config
import deliver_front
import endings
import gitx
import landafter
from nodes import deliver, land, provision, tree


POSTED = "posted"   # 結果報告のログの status: 依頼元の窓が無いので、依頼元の名前に宛てた知らせをログに置いた（結果報告済みにする）
OUTSIDE = "outside"   # 結果報告のログの status: 依頼元が外の依頼元（inboxio.is_outside。会話を持たない）なので、知らせを置かず、結果報告の行だけで返した
                      # （結果報告済みにする。依頼元は --todo <タスク番号> --json か API で、行と要約のファイルを読む）
SELF = "self"   # 結果報告のログの status: 依頼元がこの部署自身（引き継ぎで依頼元の受け持ちを継いだ）なので、知らせずに閉じた


def to_self(mine, attrs, own_inbox):
    """依頼元（attrs の boss 一式。引き継ぎで読み替えた後の物）がこの部署自身か: 依頼元の受信箱がこの部署の会社の物で、依頼元の名前が
    この部署の今の名前か --handover で継いだ名前か、依頼元の会話の id がこの部署の会話の id。--reorg --name で替える前の名前は見ない
    （替えた後にその名前を名乗ったほかの部署への結果報告を、自分宛てと見て閉じない）。"""
    inbox = attrs.get("boss-inbox")
    if not inbox or os.path.realpath(inbox) != os.path.realpath(own_inbox):
        return False
    names = [mine.get("name")] + gitx.inherited_names(mine)
    return bool(attrs.get("boss") and attrs["boss"] in names
                or attrs.get("boss-session") and attrs["boss-session"] == mine.get("session"))


def for_fields(for_ask, shelved):
    """結果報告の行に足す鍵。保留のタスクへの返しは、そのタスクを閉じる結果報告なので for を書かない（parked を書く）。"""
    if shelved:
        return {"parked": True}
    return {"for": for_ask} if for_ask else {}


def sent_to(cwd, common, mine, inbox, ports):
    """結果報告の行を書いた受信箱 inbox を、作業場の属性 company.delivered-to（deliver.DELIVERED_TO）に足す。タスクの有無・届き方に
    よらず、行を書いたら控える（その作業場の結果報告を、どの会社の受信箱からも引けるように。deliver.place_inboxes が読む）。
    部署でない場所（common が無い・役が無い）には書かない。出す行の並び。"""
    if not common or not mine.get("role"):
        return []
    try:
        had = deliver.delivered_to(mine, strict=True)
        if inbox in had:
            return []
        provision.mark(cwd, gitx.root_of(common), {deliver.DELIVERED_TO: json.dumps(had + [inbox], ensure_ascii=False)}, ports.git)
    except (gitx.GitError, OSError) as e:
        return [f"結果報告を書いた受信箱を company.{deliver.DELIVERED_TO} に控えられなかった（{e}）。この部署の会話に開いた持ち主の問いが添えられないことがある"]
    return []


def closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports):
    """結果報告が届いた（か、知らせを置いた・自分宛てで閉じた）後の印: 今のタスク（mine の ask）なら結果報告済み、保留のタスクなら保留から外す。
    --for で回して閉じたタスクや、前に結果報告したタスクの続き（今のタスクでない番号）へ返したなら印は変えない。出す行の並び。"""
    if shelved:
        rest = [p for p in endings.parked_of(mine) if p["id"] != shelved["id"]]
        marks = {endings.PARKED: json.dumps(rest, ensure_ascii=False) if rest else None}
    elif ask_id and not for_ask and ask_id == mine.get("ask"):
        marks = {"delivered": ask_id, endings.WAITING: None, endings.WAITING_WHY: None}
    else:
        return []
    try:
        provision.mark(cwd, gitx.root_of(common), marks, ports.git)
    except (gitx.GitError, OSError) as e:
        what = f"保留のタスク {ask_id} を company.{endings.PARKED} から外せなかった" if shelved else "結果報告済みの印（company.delivered）を書けなかった"
        return [f"{what}（{e}）。Stop フックが差し戻し続ける（上限まで）"]
    return []


def deliver_self(a, ports, cwd, mine, attrs, for_ask, shelved, branch, items, required, questions, review, notes):
    """依頼元がこの部署自身の結果報告: 知らせずに、要約を受信箱に置き、ログに status self で書いて閉じる。終了の値。引き継ぎ（--handover）で
    依頼元の受け持ちを継いだとき、継ぐ前に依頼元の部署から受けたタスク（と、その部署が回したタスクの --for の返し）がこれになる。
    自分の窓に打ち込むと、自分の入力に割り込む。"""
    inbox = attrs["boss-inbox"]
    common = ports.git.common_dir(cwd)
    ask_id = attrs.get("ask")
    file_id = deliver.new_id(ports.now())
    target = os.path.join(inbox, f"{file_id}-deliver.md")
    how = f"依頼元 {attrs.get('boss') or '-'} はこの部署自身（引き継ぎで継いだ受け持ち）。知らせずに閉じる"
    if a.dry_run:
        print("\n".join(notes + [f"送り先: {attrs.get('boss') or '-'}  {how}", f"受信箱: {target}"]))
        return 0
    path = deliver.put(inbox, os.path.basename(target), deliver.summary_text(items, required))
    deliver.log(inbox, {"id": file_id, "kind": "deliver", "ask": ask_id, "at": ports.now(), "status": SELF, "detail": how,
                        "from": {"name": mine.get("name"), "account": mine.get("account"), "session": mine.get("session"),
                                 "branch": branch, "place": cwd},
                        "to": {"name": attrs.get("boss"), "account": attrs.get("boss-account"), "session": attrs.get("boss-session"),
                               "pane": None, "wake": None},
                        "file": path, "holders": deliver_front.holders_of(questions), "review": review, **for_fields(for_ask, shelved)})
    notes += sent_to(cwd, common, mine, inbox, ports)
    notes += closed_marks(cwd, common, mine, ask_id, for_ask, shelved, ports)
    if common:
        notes += follow_main(gitx.root_of(common), os.path.dirname(config.path_of(a.config, os.environ)), attrs.get("role"), ports.git)
    print("\n".join(notes + [f"結果報告 {file_id} → {attrs.get('boss') or '依頼元'}  {SELF}（{how}）", f"- 要約: {path}"]))
    return 0


def follow_main(source, settings, role_name, g):
    """結果報告の後に、部署の会社の代表の clone のメインブランチを origin のメインブランチにそろえる（そろえられなければ窓口に知らせる。landafter.catch_up）。
    --land（取り込み方 ff-after-ci）を使う会社だけ。部署が --land を通さずに手で push しても、成果が代表の clone に届く。出す行の並び。"""
    info = tree.read_info(source, settings, g)
    rules = land.read_rules(info.get("path"), role_name, info.get("text"))
    if rules["mode"] != "ff-after-ci":
        return []
    try:
        main = rules["main"] or g.default_branch(source)
    except gitx.GitError as e:
        return [f"注記: メインブランチの名前を読めないので、代表の clone をそろえていない（{e}）"]
    return landafter.catch_up(source, info, main, g) if main else []
