#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PreToolUse フック：トリガーの発火で新しいセッションを作る事故を止める。

実測 2026-12-09：persistent_session_id 付きのトリガーでも、fire_trigger は既存セッションへ
届かず、発火のたびに**新しいセッション**（origin force_run_trigger・題名「⚡ トリガー名」）を
作った。1回の一斉通知で8件発生した。「毎回新しいセッションを作るのは厳禁」
（2026-09-16 ユーザー指示）に反する。CLAUDE.md の「一斉通知」の手順は send_message を使う。

止めるもの：
  1. fire_trigger（すべて）——代わりに send_message（priority: later）で既存セッションへ送る。
  2. create_trigger のうち、通知用のもの（名前に notify を含む／本文に「更新通知」を含み、
     スケジュール cron_expression も run_once_at も無いもの）——作れば次に誰かが発火させる。

ユーザーが特定の発火を明示的に指示したときに限り、環境変数 CLAUDE_ALLOW_FIRE_TRIGGER=1 で通す。
**自分の判断で有効にしないこと。**
判定は保守的に行う（§2-9：誤って作業を止めること自体が違反）。対象は上の2つに限る。
"""
import json, os, re, sys


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason}}, ensure_ascii=False))
    sys.exit(0)


def main():
    try:
        data = json.loads(sys.stdin.read() or '{}')
    except Exception:
        return  # 壊れた入力では止めない
    tool = data.get('tool_name', '') or ''
    inp = data.get('tool_input', {}) or {}
    if os.environ.get('CLAUDE_ALLOW_FIRE_TRIGGER') == '1':
        return
    if tool.endswith('__fire_trigger'):
        deny("fire_trigger は使わない（実測 2026-12-09：persistent_session_id 付きでも既存セッションに"
             "届かず、発火のたびに新しいセッション「⚡ トリガー名」を作った。8件発生）。"
             "既存セッションへ知らせるときは send_message（priority: later）を使う（CLAUDE.md「一斉通知」）。"
             "ユーザーがこの発火を明示的に指示した場合に限り CLAUDE_ALLOW_FIRE_TRIGGER=1 を設定する。"
             "自分の判断で有効にしないこと。")
    if tool.endswith('__create_trigger'):
        name = str(inp.get('name', ''))
        prompt = str(inp.get('prompt', ''))
        scheduled = bool(str(inp.get('cron_expression', '')).strip() or str(inp.get('run_once_at', '')).strip())
        if not scheduled and (re.search(r'notify', name, re.I) or '更新通知' in prompt):
            deny("通知用のトリガーは作らない（発火させると新しいセッションができる。実測 2026-12-09）。"
                 "マニュアルの更新通知は send_message（priority: later）で既存セッションへ直接送る"
                 "（CLAUDE.md「一斉通知」）。")


if __name__ == '__main__':
    main()
