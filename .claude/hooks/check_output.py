#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stop フック：出力契約（L1 §0-15）の充足を機械的に検査し、記録する。

役割は2つある。
  ① 測定：全ターンの充足状況を metrics/compliance.jsonl へ追記する。
          これが「発動率」を測る唯一の一次データである（L1 §0-12 の外部指標①）。
  ② 強制：明白な違反は exit 2 で差し戻し、同じ応答内で修正させる。

設計上の注意：
  - 誤検知はユーザーの作業を妨げるため、判定は「明白なものだけ」に絞る。
  - 無限ループを避けるため、同一ターンでの差し戻しは1回までとする。
  - 設定は .claude/manual-hooks.json で上書きできる（enforce を false にすると記録のみ）。
"""
import json, sys, os, re, hashlib, datetime, pathlib

def _candidates(cwd, name):
    """設定・用語集を、プロジェクト内 → ユーザー共通（~/.claude）の順に探す。
    全プロジェクト共通で導入した場合、設定はホーム側に置かれるため。"""
    return [pathlib.Path(cwd) / '.claude' / name,
            pathlib.Path.home() / '.claude' / name]

def metrics_dir(cwd):
    """記録の置き場。環境変数 CLAUDE_MANUAL_METRICS で上書きできる。
    プロジェクト内に設定があればプロジェクトの metrics/、無ければ
    ~/.claude/manual-metrics/ に置く（共通導入時に各プロジェクトを汚さないため）。"""
    env = os.environ.get('CLAUDE_MANUAL_METRICS')
    if env:
        return pathlib.Path(env).expanduser()
    if (pathlib.Path(cwd) / '.claude' / 'manual-hooks.json').exists():
        return pathlib.Path(cwd) / 'metrics'
    return pathlib.Path.home() / '.claude' / 'manual-metrics'

def load_cfg(cwd):
    cfg = {"enforce": True, "rules": {"declaration_without_action": True,
                                      "missing_state_line": True,
                                      "unsourced_verified_label": True,
                                      "unexplained_incomplete": True,
                                      "undefined_jargon": True,
                                      "undated_time_reference": True,
                                      "unverified_before_irreversible": True,
                                      "file_without_artifact": True}}
    for cand in _candidates(cwd, 'manual-hooks.json'):
        try:
            cfg.update(json.loads(cand.read_text(encoding='utf-8')))
            break
        except Exception:
            continue
    return cfg

# ── 判定ルール ──────────────────────────────────────────────
# R1【型H】実行を伴わない着手宣言で応答を終えている（L1 §2-17）
RE_DECL = re.compile(
    r'(これから|続けて|次に|引き続き|この後)[^。\n]{0,40}?'
    r'(します|着手します|実行します|進めます|作成します|開始します)[。．]?\s*$')

# R1b【型H】本文で先の作業を宣言しながら、状態行は「完了」と言っている（L1 §2-17／§2-15）
# ユーザーの指摘（2026-09-03）：「作業が残っているのに、理由も書かずにターンを終える。
# こういう時も多い」。R1 は**末尾**の着手宣言しか見ないため、
# 本文の途中で「次に〇〇します」と書き、末尾は「状態：完了」で締める形をすり抜けていた。
# **宣言した作業があるのに「完了」と言うのは、状態の誤報である。**
# 誤検知を避けるため、**引用・鉤括弧・コードを除いた本文**だけを見る（§原文は対象外）。
RE_DECL_ANY = re.compile(
    r'(これから|続けて|次に|引き続き|この後|あとで|後ほど)[^。\n]{0,40}?'
    r'(します|着手します|実行します|進めます|作成します|開始します|反映します|発行します)')

# R2【型B】作業を報告しているのに状態行がない（L1 §2-15／§0-15）
RE_WORK = re.compile(r'(完了|実行|作成|修正|追加|削除|コミット|生成|更新)し(た|ました)')
RE_STATE = re.compile(r'(—\s*状態[:：])|(【この応答で完了したこと】)|(状態[:：]\s*(完了|実行中|入力待ち|停止中))')

# R3【型A】【確認済】と書きながら出典がない（L1 §3-1「出典URLを併記する」）
RE_VERIFIED = re.compile(r'【確認済】')
RE_SOURCE = re.compile(r'(https?://)|(出典[:：＝=])|(一次資料)|(`[^`]+\.(md|py|sh|json|ya?ml)`)')

# R4【型I】未完了で終わるのに中断の理由が書かれていない（L1 §2-9 完遂義務）
# 「未完了」という語が**一覧や説明の中に現れただけ**では発火させない。
# （2026-09-01 の誤検知：必須項目の一覧に『⑤未完了』と書いただけで差し戻された。
#  誤検知で作業を止めることは、それ自体がマニュアル違反である。§2-9・L2 記録参照）
# 実際に未完了が**残っていると述べている**場合だけを拾う。
RE_INCOMPLETE = re.compile(
    r'(【未完了】|未完了(?:が|は|の作業が)?(?:残|あり)|残りの作業|次に最初に行うこと|'
    r'途中まで|一旦ここまで|未完了のまま|やり切れ(?:て|なかっ))')
# 否定表現（「未完了はありません」等）は未完了ではない。**打ち消しを拾わない。**
RE_NEGATED = re.compile(r'(ませ|ない|無い|なし|ゼロ|0件|存在しな)')

# 引用・原文・コードは、**この応答が報告している作業ではない**。検査対象から外す。
# 同じ教訓を、このリポジトリはすでに2回学んでいる——
#   make_handover.fillable()      原文に何が書いてあっても、それは記入欄ではない
#   guard_delivery.strip_heredocs() ヒアドキュメントの中身は、実行されるコマンドではない
# **3回目である。規則を説明する文が、その規則に引っかかっていた。**（L2 記録参照）
RE_FENCE = re.compile(r'```.*?```', re.S)
RE_TICK = re.compile(r'`[^`\n]*`')
RE_QUOTE = re.compile(r'[「『][^」』]*[」』]')
RE_BLOCKQUOTE = re.compile(r'^\s*>.*$', re.M)

def plain(msg):
    """引用・コード・鉤括弧の中身を取り除いた本文を返す。"""
    t = RE_FENCE.sub(' ', msg)
    t = RE_BLOCKQUOTE.sub(' ', t)
    t = RE_TICK.sub(' ', t)
    t = RE_QUOTE.sub(' ', t)
    return t

# 状態行は、**この応答が自分で宣言した状態**である。宣言より推測を優先しない。
# ただし「完了」以外の状態を**未完了の証拠として使うことはしない**——
# 「入力待ち」は、それ自体が中断の理由（質問・承認待ち）の宣言だからである。
# ここで拾うと、正しく書かれた応答（§0-15 の状態行の書式そのもの）を差し戻す。
RE_STATE_DONE = re.compile(r'状態[:：]\s*完了')

def has_incomplete(msg):
    """実際に未完了が残っていると述べているかを判定する。

    判定の順序（**強い証拠から順に見る**）：
      ① `【未完了】` の見出しがある → 未完了である（本人が明示した）
      ② 状態行が「完了」           → 未完了ではない（本人が明示した）
      ③ どちらも無い               → 本文の言い回しから推定する

    ①②は本人の宣言であり、推定より優先する。③の推定は、
    **引用・コード・鉤括弧を取り除いた本文**に対してのみ行う——
    規則を説明したり、他人の発言を引いたりした文は、この応答の作業状況ではない。
    （2026-09-01 の誤検知2件：必須項目の一覧に『未完了』と書いただけ／
      判定規則そのものを説明した文が発火した。誤検知で作業を止めることは、
      それ自体がマニュアル違反である。§2-9・L2 記録参照）
    """
    body = plain(msg)
    if '【未完了】' in body:
        return True                       # ① 本人が明示した
    if RE_STATE_DONE.search(msg):
        return False                      # ② 本人が「完了」と宣言している
    for m in RE_INCOMPLETE.finditer(body):
        tail = body[m.end():m.end() + 10]
        if RE_NEGATED.search(tail):
            continue                      # 打ち消されている＝未完了ではない
        return True
    return False

RE_REASON = re.compile(r'(質問|お伺い|ご判断|判断が必要|承認|許可|エラー|失敗しました|進めません|進められません|'
                       r'危険|不可逆|確認が必要|確認させて|どちらに|ますか[？?]|でしょうか[？?])')

# R5【型J】専門用語を初出で説明していない（L1 §2-13）
def jargon_terms(cwd):
    for cand in _candidates(cwd, 'glossary.json'):
        try:
            g = json.loads(cand.read_text(encoding='utf-8'))
            return [t for t in g.get('terms', []) if t]
        except Exception:
            continue
    return []

def term_context(msg, term, width=24):
    """用語が最初に出た「文」を、1行の引用として返す（型J の指摘で「どこで使ったか」を示す）。
    文（。！？・改行で区切る）が長ければ、用語の前後 width 字に詰める。"""
    i = msg.find(term)
    if i < 0:
        return term
    a = max(msg.rfind(c, 0, i) for c in '。！？\n') + 1
    ends = [j for j in (msg.find(c, i) for c in '。！？\n') if j >= 0]
    b = min(ends) + 1 if ends else len(msg)
    pre, post = '', ''
    if i - a > width:
        a, pre = i - width, '…'
    if b - (i + len(term)) > width:
        b, post = i + len(term) + width, '…'
    seg = re.sub(r'\s+', ' ', msg[a:b]).replace('『', '「').replace('』', '」').strip()
    return pre + seg + post

def unexplained(msg, term):
    """その用語が、この応答の中で一度も説明されずに使われていれば True。"""
    for m in re.finditer(re.escape(term), msg):
        seg = msg[m.end():m.end() + 25]
        if seg.startswith('（') or seg.startswith('(') or seg.startswith('＝') or seg.startswith('とは'):
            return False
    return True

# R7【型M】未確認の印を残したまま、不可逆・外向き操作の承認を求めている（L1 §3-2／§12-1）
#   **確信度ラベルは「確かめた」ことの証明ではなく、「まだ確かめていない」ことの申告である。**
#   申告した本人がそれを握りつぶし、「発行してよいですか」と尋ねてしまう事故を止める。
#   （2026-09-01 の事案：Cowork での動作を【未確認・推測】と書き「要裏取り」まで添えたうえで、
#     裏取りをせずに発行の承認を求めた。ユーザーの指摘で止まった。L2 記録参照）
RE_UNVERIFIED = re.compile(r'(要裏取り|【未確認・推測】|【不明】)')
RE_IRREVERSIBLE = re.compile(r'(発行|公開|リリース|本番|送信|配信|削除|上書き|デプロイ|マージ|push)')
RE_ASKING = re.compile(r'(してよろしい|して良い|してもよ|進めてよ|進めますか|よろしいでしょうか|よろしいですか|'
                       r'ご承認|承認をお願い|許可をお願い|判断をお願い|指示をお願い)')
# 未確認が本件と無関係だと判断したときは、その旨を明記すれば通す。
# **黙って通さない。理由を書かせる**ことが目的である。
ESCAPE_PHRASE = '本件の可否には影響しない'

def unverified_before_irreversible(msg):
    """同じ行に「不可逆・外向きの操作」と「承認を求める言い回し」が並んでいるかで判定する。
    離れた位置の語をつなげて判定すると誤検知が増えるため、行単位に限る。"""
    if not RE_UNVERIFIED.search(plain(msg)) or ESCAPE_PHRASE in msg:
        return False
    for ln in plain(msg).splitlines():
        if RE_IRREVERSIBLE.search(ln) and RE_ASKING.search(ln):
            return True
    return False

# R8【型U・v64新設】ファイルを渡す応答に、右側表示の閲覧ページ（Artifact）の URL が無い（L1 §7-12／§0-15）
#   実測3回（2026-10-30 consulting・2026-11-11 Wakayama×2）：§5.5 に「①添付②右側表示」の条文が
#   あるのに、納品作業からは一度も引かれなかった。**条文の置き場所を変えても読み飛ばしは残る**ため、
#   機械検査を併設する（JNTO 報告書の限界指摘「関門の読み飛ばしでは防げない」への回答）。
#   引き金は plain(msg)（地の文）から、免罪の証拠（URL・対象外宣言）は本文全体から探す（v55 の原則）。
RE_DELIVER = re.compile(r'(添付しました|添付します|お渡ししました|ダウンロードできる形で添付)')
RE_ARTIFACT_URL = re.compile(r'claude\.ai/(artifact|public/artifacts)/')
ESCAPE_PHRASE_U = '右側表示の対象外'

# R10【型V】画面操作の案内が「設定のどこか」で止まっている（L1 §2-13／§2-14／L0 §5.5「相手がその場で実行できるか」）
#   実測 2026-12-15：起動文の貼り替えを「claude.ai の『設定』にある個人設定の欄」とだけ案内し、
#   ユーザーから「設定のどこですか？」「横着な案内の仕方をしないように」と差し戻された。
#   条文（§5.5「案内は相手がその場で実行できるかで判定する」）はあったが、画面の経路を確かめずに書いた。
#   判定：地の文に画面上の場所（設定・メニュー・画面 …の欄・項目・タブ）を指す語があるのに、
#   押す順の経路（「→」2つ以上、または「押す」2回以上）か出典（公式ヘルプURL・「出典」）のどちらかが欠けている。
RE_UI_PLACE = re.compile(r'(設定|メニュー)(の|にある|から|内の)?[^。\n]{0,40}(欄|項目|タブ|ページ)')
ESCAPE_PHRASE_V = '画面案内の対象外'
RE_UI_ACT = re.compile(r'(貼|押|開|選|入力|クリック|探)')
RE_UI_NOACT = re.compile(r'(必要は?ありません|必要はない|不要|しなくて(よい|いい|大丈夫))')

def vague_ui_navigation(msg):
    if ESCAPE_PHRASE_V in msg:
        return False
    # 操作を求める文（貼る・押す・開く・選ぶ・入力・クリック・探す）の中で場所を指したときだけ数える。
    # 実測 2026-12-15 誤検知：「お客様の設定欄の中身は、このセッションからは見えません」（説明文）で発火した。
    sents = re.split(r'[。！？\n]', plain(msg))
    # 実測 2026-12-15 誤検知②：「設定欄の起動文を貼り直す必要はありません」（操作が不要という報告）で発火した。
    if not any(RE_UI_PLACE.search(t) and RE_UI_ACT.search(t) and not RE_UI_NOACT.search(t) for t in sents):
        return False
    has_path = msg.count('→') >= 2 or len(re.findall(r'押', msg)) >= 2
    has_source = bool(re.search(r'(https?://\S+|出典)', msg))
    return not (has_path and has_source)

# R6【型K】日時に依存する記述に基準日が無い（L1 §3-7）
RE_TIMEREF = re.compile(r'(今日|本日|現在|最新|今月|今週|来週|来月|昨日|明日|締切|期限)')
RE_DATE = re.compile(r'(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}月\d{1,2}日|基準[:：]|JST|UTC)')

# R9【型L・v65新設】ユーザー向け本文が英語で書かれている（L1 §2-15／§0-1／関門4。既定の応答言語＝日本語）
#   実測：v64 で §2-15（応答言語・要約再開直後の照合）と関門項4を条文化したのに、要約再開後などに
#   英語の本文が再発した（#212 JNTO ほか、複数セッション）。規範（モデルの判断に依存する層）は
#   確率的に取りこぼすため、§5 の機械強制5項と同格の機械検査を併設する
#   （ユーザー指示 2026-12-04「二度とこのセッションでも他セッションでも繰り返されないよう完全な改修を」）。
#   判定：引用・コード（plain で除去）とURLを除いた地の文で、ASCII英字が十分多い（>=200）のに、
#   かな（ひらがな・カタカナ）がその1/10未満＝英語で書かれている。**かなを多く含む日本語本文は
#   AND 条件により決して落ちない**（コード・ツール出力・引用・URL・固有名詞の英語は除外済み。
#   英語本文に日本語の状態行を1行足しただけでは、比率判定で救われない）。
RE_URL = re.compile(r'https?://\S+')

def is_english_body(msg):
    body = RE_URL.sub(' ', plain(msg))
    ascii_letters = sum(1 for c in body if ('a' <= c <= 'z') or ('A' <= c <= 'Z'))
    kana = sum(1 for c in body if '぀' <= c <= 'ヿ')
    return ascii_letters >= 200 and kana * 10 < ascii_letters

# R9b【型L・v72で強化】作業途中の短い英語の行（ユーザーの注意 2026-12-22「またチャット欄に英語でコメントしてきています。
#   何度も何度も同じ問題が起こる根本的な原因を徹底的に検証してください」。list セッションの実測：長い英語返答40件中39件が
#   ツール結果の直後＝作業途中に出ていた。管理セッション自身の記録でも、返答58件中30件が作業途中の英語の1行だった）。
#   R9 は「最後の返答」かつ「英字200以上」しか見ず、作業途中の短い英語（"Published. Now Drive copy." 等）を素通りした。
#   判定（list セッションが返答1,008件で誤検知0件を確かめた比率）：引用・コード・URL・ID を除いた地の文で、
#   英字が20以上あり、日本語の文字（かな・漢字）が英字の0.2倍未満（0.8倍では、英語の部品名を含む日本語の文を誤って落とした＝回帰テストで実測）。
RE_IDS = re.compile(r'\b(?:session|trig|msg|env|toolu|cse)_[A-Za-z0-9]+')

def is_english_line(text):
    body = RE_IDS.sub(' ', RE_URL.sub(' ', plain(text)))
    lat = sum(1 for c in body if ('a' <= c <= 'z') or ('A' <= c <= 'Z'))
    ja = sum(1 for c in body if '\u3040' <= c <= '\u30ff' or '\u4e00' <= c <= '\u9fff')
    return lat >= 20 and ja < 0.2 * lat

def turn_texts(path):
    """会話記録から、このターン（最後の人の発言以降）の返答の文を順に返す。読めなければ空。"""
    out = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                m = o.get('message') or {}
                if o.get('type') == 'user':
                    c = m.get('content')
                    human = isinstance(c, str) or (isinstance(c, list) and any(
                        isinstance(b, dict) and b.get('type') == 'text' for b in c))
                    if human and not o.get('isMeta'):
                        out = []
                elif o.get('type') == 'assistant':
                    for b in m.get('content') or []:
                        if isinstance(b, dict) and b.get('type') == 'text' and b.get('text', '').strip():
                            out.append(b['text'])
    except Exception:
        return []
    return out

def evaluate(msg, cfg, cwd='.', session='x'):
    """違反の一覧と、契約の充足状況を返す。"""
    r = cfg.get("rules", {})
    tail = msg.rstrip()[-200:]
    viol = []
    if r.get("declaration_without_action", True) and RE_DECL.search(tail):
        viol.append(("型H", "着手宣言で応答が終わっている。宣言した作業を同じ応答内で実行するか、"
                            "実行できないなら【この応答で完了したこと】／【未完了】／【次に最初に行うこと】を書く（§2-17／§2-18）。"))
    if r.get("declaration_without_action", True) and RE_STATE_DONE.search(plain(msg)) \
            and RE_DECL_ANY.search(plain(msg)):
        viol.append(("型H", "本文で先の作業を宣言しているのに、状態行が「完了」になっている。"
                            "**宣言した作業を同じ応答内で実行する**か、状態を「実行中／入力待ち」に改め、"
                            "【未完了】と中断の理由を書く（§2-17／§2-9／§2-15）。"
                            "離れている間も進めたいなら、長い処理は `run_in_background` で走らせる。"))
    if r.get("missing_state_line", True) and len(msg) > 400 and RE_WORK.search(plain(msg)) and not RE_STATE.search(msg):
        viol.append(("型B", "作業を報告しているが状態行がない。末尾に1行「— 状態：… 次：…」を付ける"
                            "（すべきことがなければ『次：不要』と明記する）（§2-15／§0-15）。"))
    # 原則（v55）：**違反の引き金となる語は plain(msg)（地の文）から探し、免罪の証拠（出典・状態行）は
    # 本文全体から探す**。引用・コードの中の語で違反を疑うのは誤検知（実測：型K 2026-09-09 2回、型A 同日1回。
    # v49 の教訓「共通対策を全項目が使っているか数える」を型Kにしか適用していなかった——今回全項目を揃えた）。
    if r.get("unsourced_verified_label", True) and RE_VERIFIED.search(plain(msg)) and not RE_SOURCE.search(msg):
        viol.append(("型A", "【確認済】と書いているが出典が併記されていない。出典を書けないなら"
                            "【未確認・推測】へ落とす（§3-1）。"))
    if r.get("unexplained_incomplete", True) and has_incomplete(msg) and not RE_REASON.search(msg):
        viol.append(("型I", "作業に未完了が残っているのに、中断の理由が書かれていない。"
                            "続行を妨げる要因（①質問が必要 ②承認待ち ③エラーで進めない ④危険で確認が要る）が"
                            "無いなら、応答を終えずに最後までやり切る。あるなら、①〜④のどれかを明示する（§2-9）。"))
    if r.get("undefined_jargon", True) and len(msg) > 300:
        seen = seen_terms(cwd, session)
        new = [t for t in jargon_terms(cwd) if t in msg and t not in seen and unexplained(msg, t)]
        if new:
            add_seen(cwd, session, [t for t in jargon_terms(cwd) if t in msg])
            viol.append(("型J", "このセッションで初めて使う専門用語に、意味の説明が無い："
                                + "／".join(f"{t}（使った箇所：『{term_context(msg, t)}』）" for t in new[:5])
                                + "。初出時に1行で意味を書く。例「フック（＝条件が満たされたら自動で動く"
                                  "小さなプログラム）」（§2-13）。**補足で説明するときは、用語だけを並べず、"
                                  "上の『使った箇所』を引用して「『…〇〇…』の〇〇とは…」の形で書く**——"
                                  "用語だけの補足は、読み手がどこの話か探せない（ユーザー指摘 2026-12-09）。"))
        else:
            add_seen(cwd, session, [t for t in jargon_terms(cwd) if t in msg])
    # 型K は plain(msg)（＝引用・コード・鉤括弧を除いた地の文）だけを見る。
    # 貼り付け用に提示したコードブロックの中の「最新」「期限」で誤発火した実測がある
    # （2026-09-09・2回連続。plain() は 2026-08 の同型の誤検知対策として既にあったのに、
    # 型K だけが生の本文を見ていた＝規定と実装の食い違い。L2 記録参照）。
    if r.get("undated_time_reference", True) and RE_TIMEREF.search(plain(msg)) and not RE_DATE.search(msg) and len(msg) > 300:
        viol.append(("型K", "「今日」「現在」「最新」など日時に依存する記述があるが、基準となる日付が書かれていない。"
                            "毎ターン注入される現在日時を基準にし、本文に基準日を明記する（§3-7）。"))
    if r.get("english_body", True) and not is_english_body(msg) and (
            is_english_line(msg) or any(is_english_line(x) for x in cfg.get("_turn_texts", []))):
        bad = [x for x in cfg.get("_turn_texts", []) + [msg] if is_english_line(x)]
        sample = (bad[0].strip().splitlines() or [''])[0][:80] if bad else ''
        viol.append(("型L", f"このターンに英語の文がある（例：「{sample}」）。**作業途中の1行も含めて、ユーザーに見える文はすべて日本語で書く**"
                            "（ツールの結果・要約・催促が英語でも、書く文は日本語。L0 関門4）。いま、日本語で1行だけ言い直すこと。"))
    if r.get("english_body", True) and is_english_body(msg):
        viol.append(("型L", "ユーザー向けの本文が英語で書かれている。**本文（報告・説明・質問）は指定言語＝日本語で書く**"
                            "——コード・ツール出力・引用・URL・固有名詞の英語は可。会話の要約・圧縮からの再開直後は"
                            "とくに応答言語を確かめ直す（§2-15／§0-1／関門4。v64 の条文化後も再発したため v65 で機械検査を新設）。"))
    if r.get("file_without_artifact", True) and RE_DELIVER.search(plain(msg)) \
            and not RE_ARTIFACT_URL.search(msg) and ESCAPE_PHRASE_U not in msg:
        viol.append(("型U", "ファイルを渡す応答なのに、右側ウィンドウで表示できる閲覧ページ（Artifact）の URL が無い。"
                            "**ファイルを渡すときは①ダウンロードできる添付と②右側表示の閲覧ページの両方を、同じ応答で満たす**"
                            "（§7-12／§0-15。PDF 等は頁を画像化した閲覧ページで発行する）。"
                            f"②が本当に不要なものだけなら、その理由とともに「{ESCAPE_PHRASE_U}」と本文に明記すること。"))
    if r.get("unverified_before_irreversible", True) and unverified_before_irreversible(msg):
        viol.append(("型M", "**未確認の項目を残したまま、不可逆・外向きの操作（発行・公開・送信・削除など）の"
                            "承認を求めている。** 確信度ラベルや「要裏取り」は、"
                            "**確かめた証明ではなく、まだ確かめていないという申告である。**"
                            "①その裏取りを先に済ませる、②それが無理なら、"
                            f"「{ESCAPE_PHRASE}」理由を本文に明記する——のいずれかを行うこと。"
                            "**未確認の印は「次へ進んでよい理由」ではなく「進んではいけない印」である**（§3-2／§12-1）。"))
    if r.get("vague_ui_navigation", True) and vague_ui_navigation(msg):
        viol.append(("型V", "画面の場所を案内しているが、押す順の経路か出典が無い。"
                            "**画面操作の案内は、①公式ヘルプ等で経路を確かめ、②押す順にボタン名を1つずつ並べ"
                            "（例：左下の頭文字 → 設定 → Your Claude）、③目印（いま欄に入っている文章の冒頭など）を添え、"
                            "④出典URLを付ける。**「設定にある〜の欄」で止めない（§2-13／§2-14／L0 §5.5。実測 2026-12-15）。"
                            f"画面操作ではない語の一致なら「{ESCAPE_PHRASE_V}」と本文に明記すること。"))
    contract = {
        "has_label": bool(re.search(r'【(確認済|未確認・推測|不明)】', msg)),
        "has_state_line": bool(RE_STATE.search(msg)),
        "has_backcheck": bool(re.search(r'(要裏取り|要・裏取り)', msg)),
        "length": len(msg),
    }
    return viol, contract

def seen_terms(cwd, session):
    """このセッションで既に説明済みの用語（初出判定のため）。"""
    p = metrics_dir(cwd) / f'.terms-{session}'
    try:
        return set(p.read_text(encoding='utf-8').split())
    except Exception:
        return set()

def add_seen(cwd, session, terms):
    if not terms:
        return
    try:
        d = metrics_dir(cwd)
        d.mkdir(parents=True, exist_ok=True)
        p = d / f'.terms-{session}'
        cur = seen_terms(cwd, session) | set(terms)
        p.write_text(" ".join(sorted(cur)), encoding='utf-8')
    except Exception:
        pass

def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # 入力が読めないときは黙って通す（作業を止めない）
    msg = data.get("last_assistant_message") or ""
    cwd = data.get("cwd") or os.getcwd()
    sid = data.get("session_id") or "unknown"
    if not msg.strip():
        sys.exit(0)

    cfg = load_cfg(cwd)
    tp = data.get("transcript_path")
    if tp:
        # 一度差し戻した英語の行は、二度と問わない（v72 の実地で、言い直したあとも同じ行で
        # 差し戻しが続いた＝作業を止める誤作動。§2-9・CLAUDE.md「フックが誤検知で作業を止めたら」）。
        seen_f = metrics_dir(cwd) / f'.langseen-{sid}'
        try:
            seen = set(seen_f.read_text().split()) if seen_f.exists() else set()
        except Exception:
            seen = set()
        tt = turn_texts(tp)
        cfg["_turn_texts"] = [x for x in tt
                              if hashlib.sha256(x.encode('utf-8')).hexdigest()[:16] not in seen]
        try:
            new_seen = {hashlib.sha256(x.encode('utf-8')).hexdigest()[:16]
                        for x in cfg["_turn_texts"] if is_english_line(x)}
            if new_seen:
                metrics_dir(cwd).mkdir(parents=True, exist_ok=True)
                seen_f.write_text("\n".join(sorted(seen | new_seen)))
        except Exception:
            pass
    viol, contract = evaluate(msg, cfg, cwd, sid)

    # ① 測定：常に記録する
    try:
        mdir = metrics_dir(cwd)
        mdir.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.datetime.now().isoformat(timespec='seconds'),
               "session": sid, "contract": contract,
               "violations": [v[0] for v in viol]}
        with open(mdir / 'compliance.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

    if not viol or not cfg.get("enforce", True):
        sys.exit(0)

    # ② 強制：同一応答での差し戻しは1回まで（無限ループの防止）
    guard = metrics_dir(cwd) / f'.stopguard-{sid}'
    digest = hashlib.sha256(msg.encode('utf-8')).hexdigest()[:16]
    try:
        if guard.exists() and guard.read_text().strip() == digest:
            sys.exit(0)
        guard.write_text(digest)
    except Exception:
        pass

    lines = ["[出力契約の未充足を検出しました（マニュアル §0-15）]",
             "直前の応答に、次の不足があります。"]
    lines += [f"  ・【{t}】{m}" for t, m in viol]
    # **全文の再送を求めない。** 直前の応答は、この差し戻しの時点ですでに
    # ユーザーの画面に出ている。同じ内容をもう一度書くと、**ユーザーには
    # 同じ答えが2回届く**（2026-09-02 の指摘。同じ回答が3回続けて届いた）。
    # 不足を埋めるのに必要なのは、**不足した部分だけ**である（§2-2 簡潔＝表現）。
    lines.append(
        "**直前の応答は、すでにユーザーの画面に表示されている。** "
        "同じ内容を書き直すと、ユーザーには同じ答えが2回届く。**全文の再送はしない。** "
        "上の不足を埋める部分だけを、短く（原則3行以内）書き足すこと。"
        "ただし**内容そのものが誤っていた場合は、その限りではない**——"
        "何がどう違っていたかを明示して訂正する（§1-9）。")
    print("\n".join(lines), file=sys.stderr)
    sys.exit(2)

if __name__ == '__main__':
    main()
