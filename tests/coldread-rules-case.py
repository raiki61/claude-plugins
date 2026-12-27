#!/usr/bin/env python3
"""投稿の前のゲート(gates/hooks/coldread-gate.py)が bash のコマンドを読む決まりの試験。tests/coldread-table-case.py から呼ぶ。

読む物は、投稿の本文(引用・置換・ヒアドキュメント・graphql・gist)、本文ファイルの書き手と書き込み先、前置のコマンドの後ろの gh、
gh の走る場所(cd・サブシェル・繰り返し・関数)。決まりは役目ごとの部品(tests/coldread_rules_*.py)に 1 件ずつ、決まりを言う名前の
関数で書き、ここは部品を読んで載せた順に回す入口。材料と作業場は coldread_rules_fixtures に在る。
読むゲートは引数(無ければ gates/hooks/coldread-gate.py)。前の版の写しを渡すと、その版が守らない決まりが赤になる。本体を役目ごとの
部品に分けた後の版の写しを渡すときは、入口の隣に同じ版の部品(gates/hooks/ の .py の全部と vendor/)も置く(入口は隣の部品を読む。分ける前の版は
1 本で足りる)。
全部が通れば RULES_OK を出し、1 件でも落ちれば落ちた決まりの名前と訳を出して 1 で終わる。
"""
import importlib
import sys

from coldread_rules_fixtures import _WORK_DIR, FAILED, guarded, RULES
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8")

PARTS = ("coldread_rules_bodies", "coldread_rules_comments", "coldread_rules_words", "coldread_rules_places")   # 読むと決まりを RULES に載せる
for _name in PARTS:
    importlib.import_module(_name)
for fn in RULES:   # 載せた順に回す(前の決まりが作業場に置いたファイルに頼る決まりが在る。coldread_rules_fixtures の頭)
    guarded(fn)

_WORK_DIR.cleanup()
if FAILED:
    print("RULES_FAILED")
    for line in FAILED:
        print(line)
    sys.exit(1)
print("RULES_OK")
