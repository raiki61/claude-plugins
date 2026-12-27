"""入れ方のコマンドと、初めての人が自分で準備するための案内の文。何も起動せず、点検もしない（点検は tiers_check.py）。
入れ方のコマンドは、各ツールの公式の README の「install」のセクションから写した（2026-10-16 に読んだ）。
"""

from __future__ import annotations

import typing

Tool = typing.Literal["claude", "gh", "herdr", "archon"]   # 入れ方を持つツール

# 入れ方。キーは sys.platform の頭（darwin・win32・それ以外は linux の扱い）
INSTALL: dict[Tool, dict[str, list[str]]] = {
    "claude": {
        "darwin": ["curl -fsSL https://claude.ai/install.sh | bash"],
        "linux": ["curl -fsSL https://claude.ai/install.sh | bash"],
        "win32": ["irm https://claude.ai/install.ps1 | iex   （PowerShell）"],
    },
    "gh": {
        "darwin": ["brew install gh"],
        "linux": ["sudo apt install gh   （Debian・Ubuntu。ほかは https://github.com/cli/cli#installation ）"],
        "win32": ["winget install --id GitHub.cli"],
    },
    "herdr": {
        "darwin": ["curl -fsSL https://herdr.dev/install.sh | sh   （か brew install herdr）"],
        "linux": ["curl -fsSL https://herdr.dev/install.sh | sh"],
        "win32": ['powershell -ExecutionPolicy Bypass -c "irm https://herdr.dev/install.ps1 | iex"'],
    },
    "archon": {
        "darwin": ["curl -fsSL https://archon.diy/install | bash   （か brew install coleam00/archon/archon）"],
        "linux": ["curl -fsSL https://archon.diy/install | bash"],
        "win32": ["irm https://archon.diy/install.ps1 | iex   （PowerShell）"],
    },
}


def herdr_link_guide(os_key: str) -> list[str]:
    """Claude Code の連携（herdr integration install claude）の案内。herdr が無いときも動いていないときも出す。"""
    if os_key == "win32":
        per_dir = ('$env:CLAUDE_CONFIG_DIR = "$HOME\\.claude-p2"; herdr integration install claude; '
                   "Remove-Item Env:CLAUDE_CONFIG_DIR   （PowerShell）")
    else:
        per_dir = 'CLAUDE_CONFIG_DIR="$HOME/.claude-p2" herdr integration install claude'
    return [
        "Claude Code の連携: herdr integration install claude を打つ。Claude Code の会話が始まると、その会話の識別子を herdr に"
        "知らせるフックを、Claude Code の設定のフォルダ（環境変数 CLAUDE_CONFIG_DIR、無ければ ~/.claude）に足す。"
        "同じ物が既に在れば何も書き換えない。入っているかは herdr integration status で見る",
        "アカウントごとに設定のフォルダを分けているなら、フォルダごとに入れる（~/.claude-p2 は例）: " + per_dir,
    ]


def herdr_install_guide(os_key: str) -> list[str]:
    """herdr が無い（版を出せない）ときの案内。入れ方のコマンド（fix）の前後に要ること。"""
    if os_key == "win32":
        out = [
            "Windows は WSL を通さずにネイティブで動く（一般提供。Linux・macOS と違う所は herdr の文書の Windows support に在る）。"
            "Windows の ARM64 は x86_64 の版をエミュレーションで動かす",
            "エンドポイントのセキュリティが PowerShell のインストーラを止めるときは、コマンドプロンプトで: "
            "curl.exe -fsSLo install.cmd https://herdr.dev/install.cmd && install.cmd && del install.cmd",
            "インストーラは版ごとのフォルダを %USERPROFILE%\\.herdr\\packages\\standalone\\releases の下に置き、今の版のフォルダを PATH に入れる。"
            "シェルが herdr を見つけないときは端末を開き直す",
            "手で落とすなら GitHub の releases の herdr-windows-x86_64.zip。中の herdr.exe だけを写さず、展開したフォルダごと置く"
            "（同じフォルダの ConPTY の実行時のファイルが要る）",
        ]
    else:
        out = [
            "インストーラは herdr を ~/.local/bin に置く（環境変数 HERDR_INSTALL_DIR で替えられる）。"
            "シェルが herdr を見つけないときは、端末を開き直すか、そのフォルダが PATH に在るかを見る",
            "ほかの入れ方: Homebrew（brew install herdr）・mise（mise use -g herdr）・Nix。"
            "更新は、インストーラで入れた物は herdr update、パッケージマネージャで入れた物はそのパッケージマネージャで",
        ]
    return out + ["入ったかは herdr --version で確かめる"] + herdr_link_guide(os_key)


def herdr_start_guide(os_key: str) -> list[str]:
    """herdr が動いていないときの案内。"""
    return ["初めて起動すると初回の案内が出る。進めると設定の integrations のタブが開き、PATH に在るエージェントの連携を入れられる"] \
        + herdr_link_guide(os_key)


# アカウントの起動コマンドの案内。名前（claude-p2）とフォルダ（~/.claude-p2）は例で、点検は決め打ちしない
LAUNCHER_GUIDE = [
    "アカウントが 1 つなら、このコマンドは作らなくてよい。--launcher を省けば claude をそのまま見る"
    "（呼んだプラグインの設定でも、アカウントを 1 つにして起動するコマンドを claude にすれば動く）",
    "アカウントを分けるなら、アカウントごとに Claude Code の設定のフォルダを分け、そのフォルダを環境変数 CLAUDE_CONFIG_DIR に"
    "入れて claude を起動するコマンド（シェルの関数か別名）を作る。下の claude-p2 と ~/.claude-p2 は例で、名前とフォルダは自由。"
    "作った名前を --launcher で渡す",
    'bash: ~/.bashrc に claude-p2() { CLAUDE_CONFIG_DIR="$HOME/.claude-p2" claude "$@"; } を書く。'
    "点検はログインのシェルで探すので、~/.bash_profile が ~/.bashrc を読まないなら、~/.bash_profile に "
    "[ -f ~/.bashrc ] && . ~/.bashrc も足す",
    'zsh: ~/.zshrc に同じ関数 claude-p2() { CLAUDE_CONFIG_DIR="$HOME/.claude-p2" claude "$@"; } を書く',
    "bash・zsh で別名にするなら: alias claude-p2='CLAUDE_CONFIG_DIR=\"$HOME/.claude-p2\" claude'",
    "PowerShell: $PROFILE のファイル（無ければ New-Item -ItemType File -Force $PROFILE で作る）に "
    'function claude-p2 { $old = $env:CLAUDE_CONFIG_DIR; $env:CLAUDE_CONFIG_DIR = Join-Path $HOME .claude-p2; '
    "try { claude @args } finally { $env:CLAUDE_CONFIG_DIR = $old } } を書く。"
    "PowerShell の別名（Set-Alias）は引数や環境変数を持てないので、関数にする",
    "新しい設定のフォルダで初めて起動すると、ログインを求められる。そのアカウントでログインする",
    "書いたら端末を開き直してから点検し直す",
]
