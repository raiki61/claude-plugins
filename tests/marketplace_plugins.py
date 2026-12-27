"""marketplace に載る、このリポジトリの中のプラグインをたどる試験の部品（skill-body-case.py・skill-descriptions-case.py・python-launch-case.py）。"""
import json
import pathlib
import typing

__all__ = ["Plugin", "local_plugins"]


class Plugin(typing.NamedTuple):
    name: str
    src: pathlib.Path        # プラグインのルート
    manifest: pathlib.Path   # plugin.json の置き場（無いこともある）
    declared: dict           # plugin.json の中身（無ければ {}）

    def moved(self, keys):
        """plugin.json が置き場 keys のどれかを変えていれば、その食い違いの文 1 つの list。変えた置き場は走査が見ないので、黙って
        チェックの外に出さずに落とす。hooks は路の文字列のときだけ置き場の変更（object なら直に書いたフック）"""
        custom = [k for k in keys if k in self.declared and not (k == "hooks" and isinstance(self.declared[k], dict))]
        return [f"{self.name}: plugin.json が置き場（{', '.join(custom)}）を変えている。このチェックの走査も合わせて直す"] if custom else []


def local_plugins(root):
    """root の marketplace.json の、source が相対パスのプラグインを順に返す。ほかのリポジトリを指す項目（arsenal）は、そのリポジトリが
    見る（docs/standards/plugin-manifest.md の決まり 6）"""
    market = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    for plugin in market["plugins"]:
        if isinstance(plugin["source"], str):
            src = root / plugin["source"]
            manifest = src / ".claude-plugin" / "plugin.json"
            yield Plugin(plugin["name"], src, manifest, json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {})
