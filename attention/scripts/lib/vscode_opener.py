"""描いたページと、attention-open（bin/）が頼むファイルと行を、フォーカスを取らずに VS Code で開かせる部品。
attention/vscode-opener/ の拡張と、ファイルで話す。

〈なぜ〉code の CLI には、フォーカスを取らずに開く選択肢が無く、開くと持ち主が打っていた端末から入力が奪われる
（attention/docs/catchup-spec.md の 5.10）。拡張の API の vscode.openWith・vscode.open は preserveFocus を受けるので、
Remote-SSH の先で動く小さな拡張に開かせる（持ち主の言葉 2026-12-08「フォーカスが持っていかれないようにだけしてほしい」。
タスク e126e7）。

〈受け渡し〉置き場は ~/.cache/attention/opener/。
- alive/<pid>.json: 拡張の窓ごとの動いている印。拡張が 10 秒ごとに書き直すので、BEAT_STALE_SEC より古い印は死んだ窓。
  中の proto は拡張が受けられる頼みの版（無ければ 1）。1 は ~/.cache/attention の下の .html だけ、2 はホームの下の通常の
  ファイルと、頼みの任意の line（1 から数える行）・preview（プレビューのタブにするか）
- requests/<id>.json: 開いてほしいファイル。ここが書き、KEEP_SEC より古い物はここが消す
- acks/<id>.<pid>.json: 拡張の返事（{ok, error, window}）。ここが ACK_WAIT_SEC まで待つ

〈vsix〉拡張は marketplace に出さない（外への書き込みなので）。/catchup setup が元のファイル（package.json と
extension.js）を zip に詰めた vsix を作り、code --install-extension で入れる。版の番号は 0.1.0 のまま変えず、入っている
ファイルの中身が元と違えば入れ直す。
"""

from __future__ import annotations

import dataclasses
import glob
import json
import os
import pathlib
import time
from collections.abc import Callable
from typing import Any

from kit import atomic  # 書きかけを残さない書き方
import pagefile  # 同じ lib/ にある。~/.cache/attention/<名> の置き場

HERE = pathlib.Path(__file__).resolve().parent
SOURCE = HERE.parent.parent / "vscode-opener"  # 拡張の元（attention/vscode-opener/）
SOURCE_FILES = ("package.json", "extension.js")
BEAT_STALE_SEC = 30  # 拡張は 10 秒ごとに印を書き直す。3 回ぶん書かれなければ死んだ窓
ACK_WAIT_SEC = 5  # 拡張は 0.5 秒ごとに頼みを見る。開くのに掛かる時間を足しても足りる秒
POLL_SEC = 0.1
KEEP_SEC = 300  # これより古い頼みと返事は消す（拡張は 10 秒より古い頼みを開かない）


@dataclasses.dataclass(frozen=True)
class Manifest:
    """拡張の package.json のうち、vsix と拡張の id に使うフィールド。"""

    name: str
    publisher: str
    version: str
    display_name: str               # displayName
    description: str
    engine: str                     # engines.vscode
    extension_kind: tuple[str, ...]  # extensionKind


@dataclasses.dataclass(frozen=True)
class Ack:
    """拡張の返事 1 つ。"""

    ok: bool
    error: str  # 開けなかった訳。返事に無ければ ""


def manifest() -> Manifest:
    raw: Any = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))
    engines = raw.get("engines") if isinstance(raw, dict) else None
    kinds = raw.get("extensionKind") if isinstance(raw, dict) else None
    if not isinstance(kinds, list):
        raise ValueError("package.json の extensionKind が並びでない")
    return Manifest(name=_text(raw, "name"), publisher=_text(raw, "publisher"), version=_text(raw, "version"),
                    display_name=_text(raw, "displayName"), description=_text(raw, "description"),
                    engine=_text(engines, "vscode"), extension_kind=tuple(str(k) for k in kinds))


def _text(obj: object, key: str) -> str:
    """package.json の obj の key の文字列。無いか文字列でなければ ValueError。"""
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str):
        raise ValueError(f"package.json の {key} が文字列でない")
    return value


def extension_id() -> str:
    m = manifest()
    return f"{m.publisher}.{m.name}"


def root(home: str | os.PathLike[str] | None = None) -> pathlib.Path:
    return pagefile.cache_dir("opener", home)


def vscode_server(home: str | os.PathLike[str] | None = None) -> pathlib.Path:
    """Remote の VS Code の server が拡張と設定を置くフォルダ（~/.vscode-server）。vscode_view も読む。"""
    return pathlib.Path(home or pathlib.Path.home()) / ".vscode-server"


# ---- 入っているか ----------------------------------------------------------------


def installed_dirs(home: str | os.PathLike[str] | None = None) -> list[str]:
    return sorted(glob.glob(str(vscode_server(home) / "extensions" / f"{extension_id()}-*")))


def up_to_date(home: str | os.PathLike[str] | None = None) -> bool:
    """入っている拡張のどれかが、元のファイルと同じ中身なら真。"""
    want = {n: (SOURCE / n).read_bytes() for n in SOURCE_FILES}
    for d in installed_dirs(home):
        try:
            if all((pathlib.Path(d) / n).read_bytes() == b for n, b in want.items()):
                return True
        except OSError:  # noqa: S112
            continue  # 読めない（ファイルが欠けた）入れ物は、元と同じでない物と見る
    return False


def receivers(home: str | os.PathLike[str] | None = None, now: float | None = None, proto: int = 1) -> list[str]:
    """動いている印の新しい拡張（窓ごと）のうち、頼みの版 proto を受けられる物の pid の並び。置き場が無ければ空（何も作らない）。"""
    now = time.time() if now is None else now
    out: list[str] = []
    for p in glob.glob(str(root(home) / "alive" / "*.json")):
        try:
            if now - os.path.getmtime(p) <= BEAT_STALE_SEC and _proto(p) >= proto:
                out.append(pathlib.Path(p).stem)
        except OSError:  # noqa: S112
            continue  # 拡張が閉じるときに消した
    return sorted(out)


def _proto(beat: str) -> int:
    """印に書かれた頼みの版。版を書かない前の拡張と、書きかけで読めない印は 1。"""
    try:
        raw: Any = json.loads(pathlib.Path(beat).read_text(encoding="utf-8"))
    except ValueError:
        return 1
    got = raw.get("proto", 1) if isinstance(raw, dict) else 1
    return got if isinstance(got, int) else 1


# ---- 開かせる --------------------------------------------------------------------


def request_open(path: str | os.PathLike[str], view_type: str | None, home: str | os.PathLike[str] | None = None,
                 now: Callable[[], float] | None = None, sleep: Callable[[float], object] | None = None,
                 wait: float | None = None, line: int | None = None, preview: bool | None = None,
                 proto: int = 1) -> tuple[int, list[Ack]] | None:
    """動いている拡張のうち頼みの版 proto を受けられる物に path を開かせる。そういう拡張が無ければ None（何も書かない）。
    view_type は開くエディタ（None なら設定の紐付けに従う）。line（1 から数える行）と preview（真偽）は版 2 の拡張だけが
    読むので、渡すときは proto=2 にする。None の項目は頼みに書かない。
    戻り値は (待った拡張の数, 返事の Ack の並び)。待った拡張の返事が揃うか wait 秒（既定は ACK_WAIT_SEC）で返す。
    now・sleep・wait は試験が差し替える（既定は呼んだ時の time.time・time.sleep・ACK_WAIT_SEC）。"""
    now = now or time.time
    sleep = sleep or time.sleep
    wait = ACK_WAIT_SEC if wait is None else wait
    alive = receivers(home, now(), proto)
    if not alive:
        return None
    base = root(home)
    _sweep(base, now())
    import secrets  # 乱数の部品は読むのが重く、頼みを書く回だけ要る
    rid = f"{int(now() * 1000)}-{os.getpid()}-{secrets.token_hex(3)}"
    req: dict[str, object] = {"id": rid, "path": str(path), "view_type": view_type, "at": now()}
    req.update({k: v for k, v in (("line", line), ("preview", preview)) if v is not None})
    atomic.write_text(base / "requests" / f"{rid}.json", json.dumps(req, ensure_ascii=False))
    # 版の古い窓も同じ頼みを読んで返事を書くので、待つのは頼んだ窓の返事だけ
    want = [base / "acks" / f"{rid}.{pid}.json" for pid in alive]
    deadline = now() + wait
    while True:
        acks = [a for a in want if a.exists()]
        if len(acks) >= len(alive) or now() >= deadline:
            break
        sleep(POLL_SEC)
    return len(alive), [_read_ack(a) for a in acks]


def _read_ack(path: pathlib.Path) -> Ack:
    try:
        got: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Ack(False, "返事を読めない")
    if not isinstance(got, dict):
        return Ack(False, "返事の形が違う")
    error = got.get("error")
    return Ack(bool(got.get("ok")), str(error) if error else "")


def _sweep(base: pathlib.Path, now: float) -> None:
    """古い頼みと返事と、死んだ窓の印を消す。消せなくても開くのは止めない。"""
    for sub in ("requests", "acks", "alive"):
        for p in glob.glob(str(base / sub / "*.json")):
            try:
                if now - os.path.getmtime(p) > KEEP_SEC:
                    os.unlink(p)
            except OSError:  # noqa: S110
                pass  # 消せなくても開くのは止めない（次の回に消す）


# ---- vsix を作る（/catchup setup） ------------------------------------------------

CONTENT_TYPES = ('<?xml version="1.0" encoding="utf-8"?>\n'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension=".json" ContentType="application/json"/>'
                 '<Default Extension=".js" ContentType="application/javascript"/>'
                 '<Default Extension=".vsixmanifest" ContentType="text/xml"/></Types>\n')


def _vsixmanifest(m: Manifest) -> str:
    from xml.sax.saxutils import escape, quoteattr
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" '
            'xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">\n'
            '  <Metadata>\n'
            f'    <Identity Language="en-US" Id={quoteattr(m.name)} Version={quoteattr(m.version)} '
            f'Publisher={quoteattr(m.publisher)}/>\n'
            f'    <DisplayName>{escape(m.display_name)}</DisplayName>\n'
            f'    <Description xml:space="preserve">{escape(m.description)}</Description>\n'
            '    <Categories>Other</Categories>\n'
            '    <Properties>\n'
            f'      <Property Id="Microsoft.VisualStudio.Code.Engine" Value={quoteattr(m.engine)}/>\n'
            f'      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value={quoteattr(",".join(m.extension_kind))}/>\n'
            '    </Properties>\n'
            '  </Metadata>\n'
            '  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>\n'
            '  <Dependencies/>\n'
            '  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" '
            'Addressable="true"/></Assets>\n'
            '</PackageManifest>\n')


def build_vsix(out: str | os.PathLike[str]) -> pathlib.Path:
    """元のファイルを vsix（zip）に詰めて out に書き、out を返す。中の形は vsce が作る物と同じ
    （[Content_Types].xml・extension.vsixmanifest・extension/ の下に元のファイル）。"""
    import zipfile  # vsix を作る回（/catchup setup）だけ要る
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("extension.vsixmanifest", _vsixmanifest(manifest()))
        for n in SOURCE_FILES:
            z.write(SOURCE / n, f"extension/{n}")
    os.replace(tmp, out)
    return out
