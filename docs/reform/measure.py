"""業務改革の測りのスクリプト（docs/reform/*.py）が共有する部品。

どのスクリプトも、出力を UTF-8 にする・会話の選び方と単価を持つ dispatch-overhead.py を読み込む・期間（--since・--until）を
手元の時刻で読む、を同じ形で持っていたので、ここに 1 か所に寄せた（タスク f5f74c。scripts/code-dirt.py の重なり）。
スクリプトとして打つと、そのスクリプトのフォルダが import の先に入るので、`import measure` で読める。
"""
import datetime
import functools
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def utf8_output():
    """Windows の既定のコーデックでも日本語を出せるように、標準出力と標準エラーを UTF-8 にする。"""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")


@functools.cache
def overhead():
    """dispatch-overhead.py（名前に - が在り import では読めない）を読み込んで返す。"""
    spec = importlib.util.spec_from_file_location("dispatch_overhead", os.path.join(HERE, "dispatch-overhead.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ledger_rows(company):
    """会社（claude-plugins・my_notes）の受信箱の台帳の行を、代表の clone の今と前の場所の在る方から全部読む。

    台帳の場所と壊れたバイトの行の扱い（json で読めずに飛ばす）は dispatch-overhead.py の LOGS と read_jsonl に揃える。
    """
    oh = overhead()
    for path in oh.LOGS[company]:
        if os.path.isfile(path):
            yield from oh.read_jsonl(path)


def local_time(text):
    """2026-10-20 や 2026-10-20T12:00 の形の時刻を、今の手元の時刻帯の時刻にする。"""
    return datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)


def period(ap, argv, since, until):
    """ap に --since・--until（既定は since・until）を足して argv[1:] を読み、(引数, 始まり, 終わり) を返す。"""
    ap.add_argument("--since", default=since)
    ap.add_argument("--until", default=until)
    a = ap.parse_args(argv[1:])
    return a, local_time(a.since), local_time(a.until)
