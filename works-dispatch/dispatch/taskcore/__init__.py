"""タスク管理の芯（設計 docs/specs/2026-12-06-task-core-design.md）。ログの行からタスク・質問・目標・状態の射影を作る決まりだけを持つ。

芯は I/O を持たず、herdr・アカウント・git・GitHub を知らない。流れ（askflow.py・dispatch.py・フック）が芯を読み、芯は流れを読まない。
向きは works-dispatch/tach.toml で検査する（docs/standards/module-boundaries.md の 2〜4）。"""
