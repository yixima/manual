#!/usr/bin/env bash
# 配布の公開（作業ブランチと main の両方へ push する）。
#
# なぜ必要か：配布URLは main を指している。作業ブランチにだけ push すると、
# **手元は最新なのに配布URLは古いまま**という食い違いが起きる。
# 発行のたびに必ず本スクリプトを使い、片方だけ更新する事故を構造的に潰す。
set -euo pipefail
cd "$(dirname "$0")/.."
BR=$(git rev-parse --abbrev-ref HEAD)

echo "── 発行前の検査（1つでも落ちたら公開しない）──"
python3 tools/build_manual.py   > /dev/null
python3 tools/build_mini.py     > /dev/null
python3 tools/build_allinone.py > /dev/null
python3 tools/build_latest.py   > /dev/null
python3 tools/audit_activation.py dist/L1_manual_*.md --records dist/L2_records_*.md | grep -E "到達可能条項|失敗記録"
python3 tools/build_dist.py | tail -1
./tools/test_hooks.sh | tail -1
./tools/test_tools.sh | tail -1

if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "[中止] 未コミットの変更がある。コミットしてから実行すること。" >&2
  exit 1
fi

echo "── 公開 ──"
git push -u origin "$BR"
git push origin "HEAD:refs/heads/main"
echo "  [ok] $BR と main の両方へ公開した"

echo "── 配布URLの実測（?t= 付き。①主の反映→②鏡パージ→③鏡の反映、の順） ──"
# 順序が重要（実測 2026-09-14）：鏡（jsDelivr）は大元（raw＝GitHub）から取り直すため、
# **主が新版を返すようになる前にパージすると、旧版を再取得して固定してしまう**。
# 照合には必ず ?t=（毎回変わる値）を付ける——付けない照合は古いキャッシュ側に留まり、
# 反映済みなのに「まだ」と誤判定する（実測：?t= 無しは数分遅れて見えた）。
sleep 3
for f in latest.json L0_core_card.md manual_all_in_one.md; do
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 20 \
    "https://raw.githubusercontent.com/yixima/manual/main/latest/$f?t=$(date +%s%N)")
  echo "  $f → HTTP $code"
  [ "$code" = "200" ] || { echo "[中止] 配布URLが取得できない" >&2; exit 1; }
done
WANT=$(python3 -c "import json;print(json.load(open('latest/latest.json'))['version'])")
# 照合は版番号ではなく latest.json 全体の指紋で行う（実測 2026-12-15：版を上げない変更〔起動文 BL-14〕で、
# 配布URLが古い latest.json を返しているのに「v65 で一致」と合格させた。版番号の照合は、版を上げない発行を検出できない）。
WSHA=$(sha256sum latest/latest.json | cut -c1-64)
ok_main=""
for i in $(seq 1 30); do   # raw は max-age=300 のため、最大約7.5分待つ
  GOT=$(curl -s --max-time 20 "https://raw.githubusercontent.com/yixima/manual/main/latest/latest.json?t=$(date +%s%N)" | sha256sum | cut -c1-64)
  [ "$GOT" = "$WSHA" ] && { ok_main=$i; break; }
  echo "  主経路の latest.json はまだ古い（指紋不一致）。反映を待つ…"
  sleep 15
done
[ -n "$ok_main" ] || { echo "[中止] 主経路が $WANT を返さない。公開に失敗している可能性。" >&2; exit 1; }
echo "  主経路の版: $WANT（latest.json の指紋が手元と一致・${ok_main}回目）"

# 鏡は主が新版になったあとでパージする（パージAPI＝キャッシュの即時削除。放置すると最大12時間遅れる）。
# パージ自体の失敗は公開の失敗ではない（鏡は自然にも更新される）ため、確認失敗時のみ中止する。
for f in latest.json L0_core_card.md manual_all_in_one.md; do
  pst=$(curl -s --max-time 20 "https://purge.jsdelivr.net/gh/yixima/manual@main/latest/$f" \
    | python3 -c "import json,sys;print(json.load(sys.stdin).get('status','?'))" 2>/dev/null || echo failed)
  echo "  purge $f → $pst"
done
ok_mirror=""
for i in $(seq 1 10); do
  sleep 8
  GOTM=$(curl -s --max-time 20 "https://cdn.jsdelivr.net/gh/yixima/manual@main/latest/latest.json?t=$(date +%s%N)" | sha256sum | cut -c1-64)
  [ "$GOTM" = "$WSHA" ] && { ok_mirror=$i; break; }
  # パージの連打は jsDelivr の利用制限（throttled・約1時間）を招く（実測 2026-12-15：1日3回の発行で制限にかかった）。
  # 制限中なら待っても無駄なので、理由を明示して打ち切る。
  PR=$(curl -s --max-time 20 "https://purge.jsdelivr.net/gh/yixima/manual@main/latest/latest.json" || true)
  if echo "$PR" | grep -q '"throttled": *true'; then
    RS=$(echo "$PR" | python3 -c "import json,sys;d=json.load(sys.stdin);print(max(v.get('throttlingReset',0) for v in d.get('paths',{}).values()))" 2>/dev/null || echo '?')
    echo "[注意] 鏡のパージが利用制限中（あと約${RS}秒）。主経路は配信済み。鏡は制限解除後に再パージするか、自然更新を待つ。" >&2
    exit 3
  fi
  echo "  鏡の latest.json はまだ古い（指紋不一致）。再パージして待つ…"
done
[ -n "$ok_mirror" ] || { echo "[中止] 鏡が $WANT を返さない。パージの失敗か、鏡側の障害。主経路は $WANT を配信済み。" >&2; exit 1; }
echo "  配布の版: $WANT（latest.json の指紋が主=${ok_main}回目・鏡=パージ後${ok_mirror}回目で一致）"

# 本体（L0）も、両経路で「3回続けて」指紋が一致するまで確かめる。
# 実測 2026-12-15：①latest.json は新しいのに、主経路の L0 本体は数分間 旧版を返した（ファイルごとに保存期間が別）
# ②鏡は配信拠点ごとに更新がずれ、1回一致しても次の取得で旧版が返った。1回の一致は「配布できた」ことの証明にならない。
LSHA=$(sha256sum latest/L0_core_card.md | cut -c1-64)
for base in "https://raw.githubusercontent.com/yixima/manual/main/latest" "https://cdn.jsdelivr.net/gh/yixima/manual@main/latest"; do
  run=0; okl=""
  for i in $(seq 1 40); do
    G=$(curl -s --max-time 20 "$base/L0_core_card.md?t=$(date +%s%N)" | sha256sum | cut -c1-64)
    if [ "$G" = "$LSHA" ]; then run=$((run+1)); else run=0; fi
    [ $run -ge 3 ] && { okl=$i; break; }
    sleep 10
  done
  if [ -n "$okl" ]; then echo "  本体 L0: $base → 3回連続で一致（${okl}回目）"
  else echo "[注意] 本体 L0 が $base でまだ揃わない（約7分待った）。版情報は配信済み。時間をおいて再確認すること。" >&2; exit 4; fi
done
exit 0
