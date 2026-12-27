"""借りるか買うかのアルゴリズム（ski rental）。標準ライブラリだけを読み、外の事情を知らない。"""
from .core import Decision, InputError, decide
from .policies import register
from .record import append_record, check_key, check_outcome, read_records

__all__ = ["Decision", "InputError", "decide", "register", "append_record", "read_records", "check_outcome", "check_key"]
