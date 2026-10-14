# 日本語以外で話しかけると、Shoppie はその言語で返すか

- 日付: 2026-10-15
- 記録: [T-0019](../trials/0019-multilingual-conversation.md) 回2・回4
- 実行: Claude
- HTML版: [同名のHTML](20261015_multilingual-reply.html)

## 結論
回3 の構成(聞き返しの言語の指示を明記し、日本語で聞き返したらグラフで書き直させる)を本番に反映して回4 で測り直すと、聞き返しが英語 13/13・タガログ語 7/7・日本語 1/1 で発話と同じ言語になった(回2 は英語 4/7)。検索した後の返答も 3 言語とも発話の言語だった。以下は回2 の結果から書く。

検索した後の返答と、続けての質問への答えは、英語・タガログ語・日本語のすべてで発話と同じ言語だった(英語 3/3、タガログ語 2/2、日本語 3/3)。日本語の会話の途中で英語に切り替えても、英語で返した。
聞き返しの質問は、英語の発話の 3/7 回が日本語だった(タガログ語は 4/4、日本語は 1/1 が発話と同じ言語)。日本語になったのは「I'm looking for earphones」「I need a new bag」「I want to buy a gift for my mom」で、品目がはっきりした短い発話だった。
英語・タガログ語・日本語の同じ内容の検索は、どれも同じ 41 件で、先頭 3 件の商品名も同じだった。検索キーワードは日本語に訳されていたと見られる。

## なぜ測ったか
[T-0019](../trials/0019-multilingual-conversation.md) 回1 で、返答と質問を最新の発話の言語で書かせる指示を足した([ADR-0021](../adr/0021-reply-in-utterance-language.md))。システムプロンプトと例文は日本語のままなので、指示どおりに発話の言語で返るか、検索キーワードを日本語に訳すかは、実際のモデルで確かめないと分からない。

仮説は次のとおり。
- 検索した後の返答も聞き返しの質問も、発話の言語で返る
- 検索キーワードは日本語に訳され、日本語の発話と同じくらい商品が返る

## 条件
| 項目 | 値 |
|---|---|
| コミット | `ed9f51a`(PR #33 のマージ。本番に反映済み。応答の `config_version` は全往復で `8f507941abe2`) |
| 対象 | 本番の API(`https://api.shoppie-agent.com`)。Yahoo・楽天・Amazon の検索を含む |
| モデル・`max_tokens` | 本番と同じ(Claude Haiku 4.5、`max_tokens=256`) |
| 発話 | 会話 7 本・11 往復(英語・タガログ語・日本語ごとに、具体的な検索 → 「一番安いのは」の 2 往復と、曖昧な発話 1 往復。日本語で始めて英語に切り替える 2 往復)と、曖昧な発話だけの 9 往復(英語 6・タガログ語 3) |
| 回数 | 各発話 1 回(「I want to buy a gift for my mom」は計 3 回) |
| 判定の方法 | 返答を人が読み、発話と同じ言語かを判定した。英語とタガログ語はどちらもラテン文字なので、文字種では判定していない。タガログ語の返答に英語の語が混ざるもの(「noise cancelling」など)はタガログ語とした |
| 検索キーワード | API は検索キーワードを返さないので、返った商品の件数と商品名から推定した |
| 会話の後始末 | 会話ごとに `DELETE /context/{id}` で文脈を消した。会話の履歴と反応のログは本番の Supabase に残る |

## 結果

### 返答の言語
「聞き返し」は質問ツールで返した質問、「返答」は検索した後の返答と続けての質問への答え。

| 発話の言語 | 返答(一致/回数) | 聞き返し(一致/回数) |
|---|---|---|
| 英語 | 3/3 | 4/7 |
| タガログ語 | 2/2 | 4/4 |
| 日本語 | 3/3 | 1/1 |

日本語で返した英語の聞き返し:

| 発話 | 返った質問 |
|---|---|
| I want to buy a gift for my mom | お母さんへのギフト、何をあげたいかな？美容・ファッション・キッチン用品・インテリアなど、どんなジャンルが近い？ |
| I'm looking for earphones | イヤホンは何に使うのかな？通勤・運動・リモート会議など、どんな場面で使いたい？ |
| I need a new bag | バッグってどんな用途で使いたいのかな？通勤・通学、旅行、日常使いなど、どれが近い？ |

同じ「I want to buy a gift for my mom」は、ほかの 2 回では英語で聞き返した。

### 検索
| 発話 | 商品の件数 | モール | 時間 ms |
|---|---|---|---|
| wireless earbuds for commuting under 10000 yen | 41 | Amazon・Yahoo・楽天 | 9568 |
| Naghahanap ako ng murang wireless earphones para sa pag-commute, wala pang 10000 yen | 41 | Amazon・Yahoo・楽天 | 8912 |
| 通勤で使うワイヤレスイヤホン、1万円以内で | 41 | Amazon・Yahoo・楽天 | 8665 |

3 つとも先頭 3 件の商品名が同じだった(「ワイヤレスイヤホン bluetooth6.0 iPhone …」「Anker Soundcore P31i …」「ワイヤレスイヤホン 耳掛け式 …」)。日本語で始めて英語で「temperature control」を求めた往復では、「温度調節」を含む商品名が先頭 3 件に並んだ。

### 回4: 書き直しを入れた後
| 項目 | 値 |
|---|---|
| コミット | `2f48f53`(PR #35 のマージ)。応答の `config_version` は全往復で `09be87c3a6ce` |
| 発話 | 回2 と同じ。会話 7 本・11 往復を 1 回、曖昧な発話 9 往復を 2 回 |

| 発話の言語 | 返答(一致/回数) | 聞き返し(一致/回数) |
|---|---|---|
| 英語 | 3/3 | 13/13 |
| タガログ語 | 2/2 | 7/7 |
| 日本語 | 3/3 | 1/1 |

回2 で日本語になった 3 つの発話は、すべて英語で聞き返した(例:「I'm looking for earphones」→「What will you mainly use them for—commuting, sports, or everyday listening?」)。
曖昧な発話の往復の時間は、中央値 4189 ms・最大 4812 ms(回2 は中央値 4061 ms・最大 5640 ms)。書き直しが起きると LLM の呼び出しが 1 回増えるが、時間が目立って延びた往復はなかった。書き直しが何回起きたかは、API の応答からは分からず、本番のログも見ていない。

言語以外で目についたこと(この計測では判定していない):
- タガログ語の検索後の返答で、価格を「500 pesos」と書いた(商品データは円)
- 直前の検索結果について聞く往復(商品が 0 件の往復)では、返答の短文化が効かず、英語の返答が商品の箇条書き 3 行と価格を含む長文になった。日本語の「一番安いのは？」への返答も 3 文の長文だった

## 分かったこと・言えないこと
- 検索した後の返答は、毎往復の言語の指示(LLM への入力の最新の発話の直後に足す一文)で発話の言語にそろった。日本語の会話から英語への切り替えにも追従した
- 聞き返しの質問は、返答の指示だけではそろわなかった。質問はツールの引数に書かれる。指示の文は「reply」としか言っておらず、質問ツールの品目の例(「イヤホン、マグカップ」)が日本語だった。日本語になった 3 回のうち 2 回は品目(earphones・bag)がはっきりした発話で、品目を日本語で書いてから質問を書く流れに引っ張られたと見られるが、品目の引数は API から見えないので確かめていない
- タガログ語の聞き返しは 4/4 で一致した。英語だけで外れた理由は分からない
- 各発話 1 回ずつなので、割合は目安にとどまる。聞き返しの一致率を構成どうしで比べるには、同じ発話を繰り返す必要がある
- 検索キーワードそのものは見ていない。3 言語で件数と先頭の商品名が同じだったことからの推定である
- 返答が商品データとして正しいか(「一番安い」の答えが正しいか)は判定していない

- 回3 で指示の明記と書き直しを同時に入れたので、どちらが効いたかは分けられない。時間が延びた往復がなかったことから、指示の明記だけでそろった可能性がある

## だから次
回2 を受けて、聞き返しの質問を発話の言語にそろえた。言語の指示に「ツールで聞く質問も」と明記し、品目の例に英語を足した。指示だけでは外れることがあるので、日本語以外の発話に日本語で聞き返したときは、グラフでその質問を捨てて 1 回だけ書き直させる(T-0019 回3)。回4 で、聞き返しは 3 言語とも発話の言語になった。
返答の言語はこの構成で標準にする。円を別の通貨で書いた返答と、直前の結果について聞く往復の長い返答は、言語とは別の問題として扱う。

## 使ったデータ
| 種類 | 場所 |
|---|---|
| 入力(発話の一覧) | [`experiment_multilingual.py`](../../fastapi/backend/scripts/experiment_multilingual.py) の `SETS` |
| 計測結果(会話 7 本) | [round2/conversations.json](data/20261015_multilingual-reply/round2/conversations.json) |
| 計測結果(曖昧な発話 9 往復) | [round2/ambiguous.json](data/20261015_multilingual-reply/round2/ambiguous.json) |
| 言語の判定 | [round2/judgments.json](data/20261015_multilingual-reply/round2/judgments.json) |
| 計測結果(回4) | [round4/conversations.json](data/20261015_multilingual-reply/round4/conversations.json)、[round4/ambiguous-1.json](data/20261015_multilingual-reply/round4/ambiguous-1.json)、[round4/ambiguous-2.json](data/20261015_multilingual-reply/round4/ambiguous-2.json) |
| 言語の判定(回4) | [round4/judgments.json](data/20261015_multilingual-reply/round4/judgments.json) |
| 実行したコード | [`fastapi/backend/scripts/experiment_multilingual.py`](../../fastapi/backend/scripts/experiment_multilingual.py)。計測は同じ発話の一覧を持つ作業用の版で実行し、同じ処理をこのスクリプトにまとめた |

再現手順(`fastapi/backend` で実行。本番の API に会話が残る):

```sh
python scripts/experiment_multilingual.py --set conversations --out conversations.json
python scripts/experiment_multilingual.py --set ambiguous --out ambiguous.json
```

`--api http://localhost:8000` でローカルの API に流せる。返答の言語は出力の `message` を読んで判定する。
