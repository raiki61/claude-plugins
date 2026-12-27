"""役の渡し方の試験が共に使う定数（SHAPE・OTHER）。試験を持たない。"""

import installed
import role_hook


SHAPE = '''
name = "試しの会社"
gh_user = "gh-co"

[[roles]]
name = "調べ役"
instructions = "結論と原典の一句を返す。"
model = "haiku"
effort = "low"
deliver = ["結論", "差分", "試験"]
settings = { enabledPlugins = { "pr-review-toolkit@m" = false }, permissions = { deny = ["Artifact", "Workflow"] }, worktree = { bgIsolation = "auto" } }

[[roles]]
name = "出荷役"
'''


# 役の文の末尾に必ず付く、ほかの会社のリポジトリに直に書かない 1 文（タスク 9ba857）
OTHER = "\n\n" + role_hook.OTHER_REPO.format(run=installed.RUN)
