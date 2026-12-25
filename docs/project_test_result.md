# プロジェクト運用テストの結果（T1〜T3）

- 実施：2026-12-25 20:38〜20:40 JST ／ テスト用プロジェクト「manual-test」
- 手順：`docs/06_project_operation.md` の「テストの手順」
- 実施者：「会話」＝プロジェクトの会話、「スレッド」＝テスト用に1本立てたスレッド。会話側の結果は、会話からの報告をそのまま載せた（スレッドでは再確認していない）。

## 結論

| テスト | 結果 |
|---|---|
| T1 起動文と CLAUDE.md | 起動文（BL-14）は会話・スレッドの両方に開始時から届く。CLAUDE.md（v73）が自動で届くのは**スレッドだけ** |
| T2 外のセッションとの連絡 | 一覧と記録の読み取りは**できる**。`send_message` は**届かない** → 外への通知には中継役が引き続き要る |
| T3 定期実行 | **スレッドからは作成・無効化できる**。会話には作成の道具が無かった |

## T1：起動文と CLAUDE.md

| | 会話 | スレッド |
|---|---|---|
| ① 設定欄の起動文 | 開始時から見えていた（BL-14） | 開始時から見えていた（BL-14） |
| ② CLAUDE.md | 開始時の文脈に無く、手元にファイルも無かった。コアカード v73 は、起動文に従い配布URL（主）から取得した | 開始時に自動で読み込まれていた（v73。自分でファイルを開く前から全文が見えていた） |
| 鏡 cdn.jsdelivr.net | HTTP 403 で拒否 | HTTP 403 で拒否（主 raw.githubusercontent.com は取得できた） |

スレッドでの鏡のエラー原文：

```
curl: (56) CONNECT tunnel failed, response 403
cdn.jsdelivr.net:443 — connect_rejected, HTTP 403 (this session's network settings don't allow this host)
```

## T2：外の普通のセッションとの連絡（会話で実施）

| 操作 | 結果 |
|---|---|
| `list_sessions`（mine:true・limit 10） | 成功。10件返った |
| `list_events`（マニュアル 02・kinds:["user"]・limit 3） | エラーは無いが中身は0件。絞り込みは3件を読んだ後にかかるため。追加で limit 100 にすると、user の記録が14件読めた |
| `send_message`（マニュアル 02・priority: later） | 失敗。1回だけ試し、再送していない |

`send_message` のエラー原文：

```
message not sent: that session does not take messages from this one. For example, Claude Code sessions the user started themselves do not, unless your tools' descriptions say otherwise. Do not retry send_message for this target; give the user the message's text, ready to copy, so they can paste it into that session themselves, where they usually open it.
```

## T3：定期実行

| 操作 | 会話 | スレッド |
|---|---|---|
| `list_triggers` | 成功 | 成功（既定では、このプロジェクトの定期実行だけが出る） |
| `create_trigger` | 道具が見つからず試せなかった（道具の検索の応答は「No matching deferred tools found」） | 成功 |
| `update_trigger`（enabled: false） | 試していない | 成功（作成の約2秒後）。`get_trigger` と `list_triggers` の両方で `enabled: false` を確認 |

作った定期実行（無効のまま残してある。一度も起動していない）：

- id：`trig_01PEJWxdiCmihLVXC5k6uQBs`
- 名前：巡回のテスト（T3・作成後すぐ無効化）
- 予定：毎日 14:43 JST ／ 中身：「巡回のテスト：該当なし」／ 起動先：テスト用スレッド

## 結果の残し方

1. `send_message`（マニュアル 02）：失敗（上のエラー）
2. このファイル：本記録
3. Google ドライブ `claude_manual_feedback_inbox`：`feedback_2026-12-25_project_test.md` を平文で置いた（会話で実施・成功）

## まだ分からないこと

- 外のセッションをプロジェクトへ移したとき、付いている定期実行が写しへ付け替わるか（「まだ確かめていないこと」の T3 の本来の問い。「テストの手順」に含まれず、今回は試していない）。
- プロジェクトの定期実行が、実際に予定の時刻に起動したときの動き（すぐ無効にしたため）。
- リポジトリのフックがスレッドで動いているか（動いた形跡が文脈に見えず、判定できなかった）。
