#!/usr/bin/env python3
"""中継の確認：配布元の版が、外のセッションへ最後に通知した版より新しいかを調べる。

ユーザー指示 2026-12-25「全セッションに対応するマニュアルを日々改良したり…プロジェクトとして行いたい。
…現存する全てのセッションに対して、今と全く同じようにマニュアルの効果を維持させたい。全てが自動化され…」。

発行する場所（このセッション・プロジェクトのスレッド）がどこでも、外のセッションへの通知が抜けないようにする。
発行の作業の中で通知できなかった場合（プロジェクトの中から外へ届かない等）でも、外に残る中継役が
毎朝の巡回でこれを実行し、新しい版があれば通知する。

使い方：
  python3 tools/relay_check.py            # 新しい版があれば exit 10 と版を表示。無ければ exit 0
  python3 tools/relay_check.py --mark v73 # 通知を済ませた版を記録する
記録：metrics/relay_state.json（{"notified_version": "v73", "notified_at": "..."}）
配布元の版：手元の latest/latest.json（git pull 済みの main と同じ）を読む。--url を付けると配布URLを直接読む。
"""
import argparse, datetime, json, re, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / 'metrics' / 'relay_state.json'
LATEST = ROOT / 'latest' / 'latest.json'
URL = 'https://raw.githubusercontent.com/yixima/manual/main/latest/latest.json'


def vnum(v):
    m = re.fullmatch(r'v(\d+)', v or '')
    return int(m.group(1)) if m else -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mark')
    ap.add_argument('--url', action='store_true')
    ap.add_argument('--state', default=str(STATE))
    ap.add_argument('--latest', default=str(LATEST))
    a = ap.parse_args()
    st_path = Path(a.state)
    st = json.loads(st_path.read_text(encoding='utf-8')) if st_path.exists() else {}
    if a.mark:
        st = {'notified_version': a.mark,
              'notified_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}
        st_path.parent.mkdir(parents=True, exist_ok=True)
        st_path.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'通知済みの版を {a.mark} として記録した')
        return 0
    if a.url:
        t = int(datetime.datetime.now().timestamp())
        with urllib.request.urlopen(f'{URL}?t={t}', timeout=30) as r:
            latest = json.loads(r.read().decode('utf-8'))
    else:
        latest = json.loads(Path(a.latest).read_text(encoding='utf-8'))
    cur, done = latest.get('version'), st.get('notified_version')
    if vnum(cur) > vnum(done):
        print(f'未通知の版あり：配布元 {cur}（{latest.get("issued", "")}）／通知済み {done or "なし"}')
        return 10
    print(f'通知済み：配布元 {cur}／通知済み {done}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
