"""文書が、機械の側（コード・CI・設定）と食い違わないか。スキルとコマンドの頭と本文が、黙って切れない形か。"""
import pytest
from case_scripts import Row, check, rows
from gate_hook import REPO


# ---- 全部のプラグインを走査するケースの台本（見ることと出典は、それぞれの台本の頭） ----
SCANS = [
    *rows("tests/skill-descriptions-case.py",
          ("スキルの説明のチェック: 空白の後の # で切れる・引用符の後ろの注釈・値の中の ---・読めない YAML・1 行目でない頭・空の説明・SKILL.md の 1,025 字・スキルとコマンドの description と when_to_use の合わせて 1,537 字・置き場を変えたプラグイン・何も見つからないプラグインを落とし、引用符や畳む書き方の中の # と CRLF・BOM・フィールドと同じ深さの注釈の行・bin/ のコマンドだけのプラグインは通す",
           "arms", "SKILL_DESCRIPTION_ARMS_OK"),
          ("スキルの説明のチェック: 全部のプラグインのスキル・コマンド・役の説明が YAML で黙って切れず、公式の字数の上限（SKILL.md 1,024 字・一覧 1,536 字）に収まる",
           "tree", "SKILL_DESCRIPTIONS_OK")),
    *rows("tests/skill-body-case.py",
          ("スキルの本文のチェック: 500 行の本文・無いリンクの先・ルートの外を指すリンク・目次の無い 100 行超えの別ファイル・外す一覧に残った満たした物と無い物・置き場を変えたプラグイン・空の走査を落とし、頭の YAML・コードの中のリンクの形・URL と変数・スクリプトは見ない",
           "arms", "SKILL_BODY_ARMS_OK"),
          ("スキルの本文のチェック: 全部のプラグインのスキルとコマンドの本文が 500 行未満で、指したリンクの先がプラグインの中に在り、100 行を超える別ファイルに目次が有る（外す一覧の物を除く）",
           "tree", "SKILL_BODY_OK")),
    *rows("tests/python-launch-case.py",
          ("Python の起動の形のチェック: 素の python・python3・python3.N の起動と command -v・which・type -p で選ぶ形を落とし、run-python.sh を通す行・文の中の python・路の一部は通す。hooks.json・plugin.json に直に書いたフック・skills と commands の下の深い .md を見て、外した字の隣の起動・外す一覧の当たらなくなった字・置き場を変えたプラグイン・空の走査を落とす",
           "arms", "PYTHON_LAUNCH_ARMS_OK"),
          ("Python の起動の形のチェック: 全部のプラグインのフック（hooks/hooks.json）とスキル・コマンドの本文が、Python を素の名前か「在るか」で起動しない（外す一覧の物を除く）",
           "tree", "PYTHON_LAUNCH_OK")),
    *rows("scripts/doc-symbols.py", ("文書が名指しする機械の定数が実在する（改名で片方だけ動かない）", [str(REPO)], "DOC_SYMBOLS_OK")),
]


@pytest.mark.parametrize("row", SCANS)
def test_scans_of_every_plugin(row: Row) -> None:
    check(row)
