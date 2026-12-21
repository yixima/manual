#!/usr/bin/env python3
"""一斉通知・巡回の対象を、休眠セッションを除いて選ぶ。

ユーザー指示 2026-12-21：
  「２週間以上動きのないセッションは、動きがあった際に読み取りと更新を行う」

判定に使うのは「最後に人が発言した日時」（metrics/session_activity.json の last_human_at）。
セッション一覧の updated_at は使わない——管理セッション自身の send_message が
updated_at を押し上げるため、通知するたびに「動きがあった」ことになってしまう。

使い方：
  python3 tools/notify_targets.py --sessions <list_sessions の結果を保存したJSON> [--now 2026-12-21T06:00:00Z] [--days 14]
出力：1行目から「通知・巡回の対象」のID、空行のあと「# 休眠（通知しない）」の一覧。
  --ids-only を付けると対象のIDだけを出す。

判定：
  - 最後の人の発言が days 日以内 → 対象
  - 記録が無いが、セッション自体が days 日以内に作られた → 対象（新しいセッション）
  - 記録が無く、作成日時も分からない → 対象（取りこぼさない側に倒す）
  - それ以外 → 休眠（通知も巡回の読み取りもしない）
休眠セッションが再び使われると、①起動文の「日付が変わったら照合」で自分から最新版を取りに行き、
②巡回が「updated_at が前回より進んだ」ことで読み取り、人の発言を見つけたら last_human_at を更新する。
"""
import argparse, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACT = ROOT / 'metrics' / 'session_activity.json'


def ts(s):
    if not s:
        return None
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sessions', required=True, help='list_sessions の結果（data 配列を持つJSON、または配列）')
    ap.add_argument('--activity', default=str(ACT))
    ap.add_argument('--now')
    ap.add_argument('--days', type=int, default=14)
    ap.add_argument('--ids-only', action='store_true')
    a = ap.parse_args()

    now = ts(a.now) if a.now else datetime.now(timezone.utc)
    limit = now - timedelta(days=a.days)
    raw = json.loads(Path(a.sessions).read_text(encoding='utf-8'))
    sessions = raw.get('data', raw) if isinstance(raw, dict) else raw
    act = json.loads(Path(a.activity).read_text(encoding='utf-8')) if Path(a.activity).exists() else {}
    act = act.get('sessions', act)

    active, dormant, bridge = [], [], []
    for s in sessions:
        sid = s.get('id') or s.get('session_id')
        if not sid or 'ARCHIVED' in str(s.get('session_status', '')).upper() or s.get('status') == 'archived':
            continue
        title = s.get('title', '')
        if s.get('environment_kind') == 'bridge':
            bridge.append((sid, title, '利用者の端末で動くため send_message が届かない'))
            continue
        last = ts((act.get(sid) or {}).get('last_human_at'))
        created = ts(s.get('created_at'))
        if last:
            ok, why = last >= limit, f'最後の人の発言 {last:%Y-%m-%d}'
        elif created:
            ok, why = created >= limit, f'発言記録なし・作成 {created:%Y-%m-%d}'
        else:
            ok, why = True, '発言記録も作成日時も無し（取りこぼさない側）'
        (active if ok else dormant).append((sid, title, why))

    for sid, title, why in active:
        print(sid if a.ids_only else f'{sid}\t{title}\t{why}')
    if not a.ids_only:
        print()
        print(f'# 休眠（{a.days}日以上 人の発言なし・通知も巡回の読み取りもしない）：{len(dormant)}件')
        for sid, title, why in dormant:
            print(f'# {sid}\t{title}\t{why}')
        if bridge:
            print(f'# 端末（届かないので送らない。ユーザーに「マニュアル更新」の入力を案内する）：{len(bridge)}件')
            for sid, title, why in bridge:
                print(f'# {sid}\t{title}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
