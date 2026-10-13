# LangGraph エージェント

## 概要

Shoppie の中核は `fastapi/backend/infrastructure/gateways/langgraph/langgraph_agent.py` にある **LangGraph ステートマシン**です。

ユーザーの発言を受け取り、AWS Bedrock 上の Claude Haiku 4.5 がツール（商品検索）を選び実行し、自然な日本語で応答を返します。

実装ファイル:

| ファイル | 役割 |
|---------|------|
| `langgraph_agent.py` | グラフ定義・実行・メモリ管理 |
| `*_tool_wrappers.py` | LangChain `@tool` 定義（Yahoo / 楽天 / Amazon） |
| `infrastructure/gateways/langgraph/agent_response.py` | LLM 応答文の抽出・短文化 |
| `infrastructure/gateways/langgraph/tool_result_summary.py` | LLM 向けツール結果の全件・比較用フィールドへの圧縮 |
| `usecase/request_assistance.py` | エージェント呼び出し〜 API レスポンス整形 |
| `domain/services/product_curation.py` | 表示用商品の正規化（件数制限なし） |

---

## エンドツーエンドの処理フロー

1回の `POST /request-assistance` が通るときの全体像です。

```mermaid
sequenceDiagram
    participant FE as フロントエンド
    participant UC as RequestAssistanceUseCase
    participant RA as run_agent
    participant G as LangGraph
    participant LLM as Bedrock Claude
    participant T as 商品検索ツール
    participant M as Checkpointer

    FE->>UC: text + context_id
    UC->>RA: run_agent(text, thread_id=context_id)
    RA->>M: conversation_store.touch（TTL更新）
    RA->>G: stream(HumanMessage, thread_id)

    loop グラフ実行（1〜数回）
        G->>M: 過去 messages 読み込み
        G->>G: llm_agent（messages_for_llm で ToolMessage を圧縮）
        G->>LLM: Bedrock へ送信（圧縮済み履歴 + 新規入力）
        alt tool_calls あり
            LLM-->>G: AIMessage（tool_calls + 任意の本文）
            G->>T: tool ノード（並列実行可）
            T-->>G: ToolMessage（フル JSON 商品リスト → Checkpointer）
            G->>G: llm_agent へ戻る（LLM には全件・比較用フィールド版を渡す）
            G->>LLM: 圧縮済み ToolMessage を含む履歴
            LLM-->>G: AIMessage（最終応答文、tool_calls なし）
        else 雑談・確認のみ
            LLM-->>G: AIMessage（本文のみ）
        end
        G->>M: チェックポイント保存
    end

    RA->>RA: stream イベントから商品リストを merge
    RA-->>UC: complete_raw_events + parsed_tool_content
    UC->>UC: extract_assistant_message（最終 AIMessage）
    UC->>UC: compact_assistant_message（短文化）
    UC->>UC: curate_products（件数を維持して正規化）
    UC-->>FE: message + products
```

**ポイント:** チェックポイントには **ツールのフル JSON** が履歴として残ります。LLM には **直近1回のツール実行結果だけ**（全件・比較用フィールド）を渡します。画面の商品カードは `parsed_tool_content`（フルデータ）経由 — 後述の「3つのデータ経路」を参照。

---

## グラフ構造

```mermaid
flowchart TD
    START([START]) --> LLM[llm_agent]
    LLM -->|route_after_llm: 検索ツール| TOOL[tool]
    LLM -->|route_after_llm: tool_calls なし| END_NODE([END])
    LLM -->|route_after_llm: 質問ツール| HEARING[hearing]
    LLM -->|route_after_llm: 品目と条件がそろった質問| INSTEAD[search_instead]
    HEARING --> END_NODE
    INSTEAD -->|検索を必須にして戻る| LLM
    TOOL --> ROUTE{route_after_tool}
    ROUTE -->|通常| LLM
    ROUTE -->|連続空結果 ≥ 2| END_NODE

    subgraph LLM内部["llm_agent 内部"]
        COMPACT[messages_for_llm<br/>直近ツール結果のみ・比較用フィールドに圧縮]
        BEDROCK[ChatBedrock.invoke]
        COMPACT --> BEDROCK
    end
```

### ノード一覧

| ノード | 関数 / クラス | 入力 | 出力 |
|--------|--------------|------|------|
| `llm_agent` | `llm_node` | `State.messages`（履歴全体） | 新しい `AIMessage` を `messages` に追加 |
| `tool` | `ToolNode(SHOPPING_TOOLS)` | 直前 `AIMessage` の `tool_calls` | 各ツールの `ToolMessage`（**フル JSON**）を `messages` に追加 |
| `hearing` | `hearing_node`（`hearing.py`） | 質問ツール `ask_shopper_preference` を呼んだ `AIMessage` | 同じ id の質問文の `AIMessage` に置き換え、`hearing_count` を 1 増やして往復を終える |
| `search_instead` | `search_instead_node`（`hearing.py`） | 品目（`item`）と分かっていること（`known`）がそろった質問 | 質問を `RemoveMessage` で消し、`force_search=True` で `llm_agent` に戻す |

`llm_agent` は Bedrock を呼ぶ直前に `messages_for_llm()` で **直近1回分の** `ToolMessage` だけを比較用フィールドに圧縮して渡します。それより古いツール結果と対応する古い `tool_calls` は LLM から除外します（チェックポイント上は残ります）。

### ステート定義

```python
class State(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    hearing_count: int   # 検索せずに続けて聞き返した回数。検索したら 0
    force_search: bool   # 早すぎる質問を取り消したとき、次の llm_agent で検索を必須にする
    searched: bool       # この会話で一度でも検索したか
```

`add_messages` により、各ノードが返したメッセージは **追記マージ** されます（上書きではない。同じ id は置き換え、`RemoveMessage` は削除）。

### 聞き返し（ヒアリング）

`llm_node` は呼び出しごとに `binding_for_turn()` で渡すツールと `tool_choice` を決めます（[ADR-0020](adr/0020-hearing-tool-graph-gate.md)）。

| 状態 | 渡すツール | `tool_choice` |
|------|-----------|---------------|
| 続けて 2 回聞いた、または早すぎる質問を取り消した | 検索ツールだけ（入力の最後の発話に「質問せず検索して」を足す） | `any` |
| まだ一度も検索していない会話の、往復の最初の呼び出し | 検索ツール + 質問ツール | `any`（文章での聞き返しは数えられないため） |
| それ以外（検索結果を受けた返答、商品を見せた後の会話） | 検索ツール + 質問ツール | 指定なし |

質問ツールの引数は `item`（品目）・`known`（用途・使う人・予算・こだわり・対応機種のうち、ユーザーがすでに伝えたこと）・`question`。`item` と `known` がそろっていれば、質問を取り消して検索させます。細かい条件は商品を見せた後の返答で聞きます。測定は[実験レポート](reports/20261013_agent-hearing.md)。

### 分岐条件

#### `llm_agent` の後 — `route_after_llm`（`hearing.py`）

| 直近 AIMessage | 次のノード |
|---------------|-----------|
| 検索ツールの `tool_calls` がある（質問ツールと同時なら質問を取り除く） | `tool` |
| 質問ツールだけ。`item` と `known` がそろい、まだ取り消していない | `search_instead` |
| 質問ツールだけ（上の条件以外） | `hearing` |
| `tool_calls` がない | `END` |

#### `tool` の後 — `route_after_tool`（カスタム）

末尾から遡り、連続する「空のツール結果」の数を数えます。

**空とみなす `ToolMessage`:**

- 商品リスト `[]`
- `{"error": "..."}`
- `{"message": "商品が見つかりませんでした。"}` など

| 条件 | 次のノード |
|------|-----------|
| 連続空結果 **2 件以上** | `END`（LLM に戻らず打ち切り） |
| それ以外 | `llm_agent`（ツール結果を踏まえて再推論） |

---

## 1 ターンのメッセージの流れ（商品検索の典型例）

ユーザーが「黒いスニーカー探して」と言った場合の、**チェックポイントに蓄積される messages** のイメージです。

```
[0] HumanMessage      "黒いスニーカー探して"          ← 今回の入力
[1] AIMessage         tool_calls=[yahoo, rakuten, amazon]  content="探してみるね！"
[2] ToolMessage       name=yahoo   content=[{title, price, url, image, description, ...}, ...]  ← フルデータ（チェックポイント）
[3] ToolMessage       name=rakuten content=[{...}, ...]
[4] ToolMessage       name=amazon  content=[{...}]
[5] AIMessage         content="いいの見つけたよ！..."   tool_calls=[]  ← 最終応答
```

### llm_agent がツール結果をどう処理するか

2回目以降の `llm_node` では、Bedrock へ送る直前に `messages_for_llm()` が **直近のツール実行結果だけ**を残し、各商品の共有フィールドを絞ります。

| 保存先 | ToolMessage の中身 |
|--------|-------------------|
| チェックポイント | ツール API のフル JSON（url, image, description 等すべて） |
| Bedrock への入力（その場だけ） | 全件と順序を維持。`title` / `price_yen` / `marketplace` と、元データにある `review_rate` / `review_count` / `shipping` / `condition`。Amazon検索リンクのマーカーも保持 |

LLM に渡る圧縮例（Yahoo 2 件の場合）:

```json
{
  "marketplace": "Yahoo",
  "count": 2,
  "products": [
    {"title": "黒スニーカー A", "price_yen": 5980, "marketplace": "Yahoo", "review_rate": 4.3, "review_count": 25, "shipping": "送料無料", "condition": "新品"},
    {"title": "黒スニーカー B", "price_yen": 7200, "marketplace": "Yahoo", "review_rate": 0, "review_count": 0, "shipping": null, "condition": "新品"}
  ],
  "note": "詳細URL・画像はユーザーの画面カードに表示済み"
}
```

件数は **ツールが返した全件**（例: Yahoo 最大 50、楽天 10、Amazon 30）。3 件サンプルなどには切りません。

`title` は80文字までに短縮し、正の既知価格を `price_yen` に数値化します。数値化できない非空の価格表現は `price` に残す場合があります。追加する4フィールドは元データにキーがある場合だけコピーし、`null`・空文字・0も保持します。ツールが返していない値は補いません。URL・画像・説明文は画面の商品カードに渡します。

この構成は、4構成の比較で入力トークン69.0%削減・最安選択23/38回だった `enriched` を暫定標準にしたものです。タイトル延長や説明文の選択的な共有はまだ測っていません。測定条件と限界は[実験レポート](reports/20261006_tool-payload.md)、採用理由は[ADR-0011](adr/0011-three-path-data.md)にあります。

```python
def llm_node(state: State):
    prompt = ChatPromptTemplate.from_messages([
        MessagesPlaceholder(variable_name="messages"),
    ])
    agent = prompt | llm.bind_tools(SHOPPING_TOOLS)
    llm_input = {"messages": messages_for_llm(state.get("messages", []))}
    result = agent.invoke(llm_input)
    return {"messages": result}
```

つまり LLM は:

1. ユーザーの発言
2. 自分が以前出した `tool_calls`（どのツールを呼んだか）
3. 各 `ToolMessage` の **全件・比較用フィールド JSON**

を文脈として読んだうえで、最終的な日本語応答を生成します。

システムプロンプト（`SHOPPING_SYSTEM_PROMPT`）は `model_kwargs.system` として常時付与され、口調・検索ルール・「商品は画面カードで見せるので本文は短く」などの制約を与えます。

### ツール呼び出し（tool ノード）

`ToolNode` が `AIMessage.tool_calls` を解釈し、対応する Python 関数を実行します。

```python
@tool(args_schema=YahooSearchProductInput)
def search_yahoo_products_with_filters_tool(keyword: str, filters: ...) -> dict:
    result_json = yahoo_api.search_products_with_filters(keyword, filters_dict)
    return json.loads(result_json)  # list[dict] または {"error": ...}
```

| 戻り値の形 | 意味 | チェックポイント | LLM への入力 |
|-----------|------|-------------|-------------|
| `[{title, url, price, image, ...}, ...]` | 検索成功 | フル JSON を保存 | 全件・商品名/価格/モールとレビュー/送料/商品状態 |
| `{"error": "..."}` | API 失敗 | そのまま保存 | `error` + `marketplace` のみ |
| `{"message": "商品が見つかりませんでした。"}` | 0 件 | そのまま保存 | `count: 0` + `message` |

Claude は 1 回の `AIMessage` で **複数 `tool_calls` を並列発行** できます（Yahoo + 楽天 + Amazon を同時に呼ぶ）。

---

## run_agent の役割（グラフ外の処理）

`graph_app.stream()` はイベントを逐次返します。`run_agent` はこのストリームを監視し、**API レスポンス用のデータ** を組み立てます。

```python
for event in graph_app.stream(
    {"messages": [HumanMessage(content=user_input)]},
    {"configurable": {"thread_id": thread_id}},
):
    # event 例: {"llm_agent": {"messages": [...]}}
    # event 例: {"tool": {"messages": [ToolMessage, ...]}}
```

### イベントごとの処理

| イベント | run_agent の動き |
|---------|-----------------|
| `llm_agent` | ログ出力（`tool_calls` 数、本文プレビュー） |
| `tool` | 各 `ToolMessage.content` を JSON パースし、商品リストを `merge_tool_content` |

### 商品リストのマージ（LLM 履歴とは別）

```python
parsed_tool_content = None

# tool イベントのたびに:
if isinstance(content, dict) and content.get("error"):
    continue  # エラーは商品リストに含めない

parsed_tool_content = merge_tool_content(parsed_tool_content, content)
# list + list → 連結（Yahoo 20 + 楽天 10 + ...）
```

この `parsed_tool_content` が `RequestAssistanceUseCase` に渡り、`ProductCurationService` で件数を維持して正規化したあとフロントに返ります。

**3 つのデータ経路:**

| 経路 | 内容 | 用途 |
|------|------|------|
| チェックポイント `ToolMessage` | フル JSON | 会話履歴・再検索の文脈 |
| Bedrock への入力（`messages_for_llm`） | 直近ツール結果・全件・比較用フィールド | 応答文生成 |
| `parsed_tool_content` | フル JSON マージ | 画面の商品カード |

---

## 応答文の抽出と短文化

### 抽出 — `extract_assistant_message`

`complete_raw_events` を **後ろから** 走査し、最後の `llm_agent` または `hearing` イベント内 `AIMessage.content` を採用します。聞き返した往復では `hearing` の質問文が返答になります。

```python
for event in reversed(response.get("complete_raw_events", [])):
    node = next((name for name in REPLY_NODES if name in event), None)  # llm_agent / hearing
    if node is None:
        continue
    last = messages[-1]
    if last.content:
        return last.content
```

ツール呼び出し直後の AIMessage（`content` が空または短い前置きのみ）ではなく、**グラフ終了直前の最終 AIMessage** が選ばれます。

### 短文化 — `compact_assistant_message`

商品がある場合、LLM の長文を抑えます。

| 条件 | 処理 |
|------|------|
| 価格・番号リストっぽい長文 | 固定文「いいの見つけたよ！下のカードで見てみてね♪」に置換 |
| それ以外 | 最大 2 文 / 150 字にクリップ |

商品の詳細はフロントのカードに任せる設計です。

---

## 登録ツール

| ツール名 | モール | 実装 | API 返却上限 |
|---------|--------|------|-------------|
| `search_yahoo_products_with_filters_tool` | Yahoo!ショッピング | `yahoo_tool_wrappers.py` | 50 件 |
| `search_rakuten_products_with_filters_tool` | 楽天市場 | `rakuten_tool_wrappers.py` | 10 件 |
| `search_amazon_products_with_filters_tool` | Amazon.co.jp | `amazon_tool_wrappers.py` | 30 件（または検索リンク 1 件） |

環境変数が未設定のモールは、プロンプト上で利用不可として扱われます（`marketplace_config.py`）。

### 検索ポリシー（システムプロンプト）

| ユーザーの言い方 | エージェントの動き |
|----------------|------------------|
| 「黒いシューズ探して」（モール指定なし） | **利用可能な全モール**のツールを並列実行 |
| 「楽天で探して」 | 楽天ツールのみ |
| 「Amazonで」 | Amazon ツールのみ |
| 「他でも探して」「どこが安い」 | 利用可能な全モール |

- モールを聞き返すことは禁止
- 欲しいものが曖昧なら、検索の前に質問ツールで 1 点だけ選択肢つきで聞く。商品名・型番が具体的、または品目と用途・使う人・予算などが分かっていれば聞かずに検索する。検索後の返答には絞り込みの質問を 1 つ添える
- 返答文は短く（1〜3 文、120 字以内）
- レビューの条件は `review_rate` と `review_count` の双方で確認する
- 条件付き送料無料を通常の送料無料と区別し、共有データで確認できない属性を推定しない
- Amazon が検索リンク 1 件のみ返した場合も失敗扱いにしない。`amazon_search_link` で識別し、実商品の0円として比較しない

---

## 会話チェックポイント

`conversation_store.py` が保存先、会話単位のロック、最終アクセスと削除を管理する。
`DATABASE_URL` または `DATABASE_SECRET_ARN` を設定した場合は PostgresSaver、未設定の場合は MemorySaver を使う。
FastAPI の lifespan 起動時に保存先を初期化して、グラフをその checkpointer で構築する。

| 項目 | 内容 |
|---|---|
| キー | `thread_id`（フロントの `context_id`） |
| 保存内容 | HumanMessage / AIMessage / ToolMessage と商品 JSON |
| 共有 | PostgreSQL 設定時は複数 API プロセスから利用できる |
| 実行 | `asyncio.to_thread` の中で会話のロックを取得してグラフを実行する |
| TTL | 最終アクセスから180秒が既定。開始・終了時に更新する |
| 掃除 | 60秒ごと。実行中の会話を除外し、ロック取得後に期限を再確認する |
| リセット | 同じロックを取ってチェックポイントと最終アクセスの記録を削除する |

MemorySaver の場合だけ、再起動で履歴が消え、単一プロセスが前提となる。
PostgreSQL でも保持期間を過ぎた会話は削除するため、長期のチャット履歴機能にはならない。
詳しくは [セッション・デプロイ・開発](./operations.md)を参照。

---

## LLM 設定

| 項目 | 値 |
|------|-----|
| モデル | `anthropic.claude-haiku-4-5-20251001-v1:0` |
| プロバイダ | `langchain_aws.ChatBedrock` |
| temperature | 0.7 |
| max_tokens | 256 |
| 環境変数 | `BEDROCK_AWS_ACCESS_KEY_ID`, `BEDROCK_AWS_SECRET_ACCESS_KEY`, `BEDROCK_AWS_REGION` |
| リトライ | Bedrock スロットリング時、最大 5 回指数バックオフ |

レガシーモデル ID が環境変数に残っている場合は Haiku 4.5 にフォールバックします（`resolve_bedrock_model_id`）。

---

## Shoppie キャラクター口調

システムプロンプトで指定:

- 一人称: 「わたし」または「Shoppie」
- 語尾: 「〜だよ」「〜ね」「〜かな？」
- 堅い敬語・店員口調は避ける
- 絵文字は最大 1 つ

---

## ログの読み方

Render ログで 1 リクエストを追うときの例:

```
agent start thread_id=... history_messages=8 input='...'
graph event thread_id=... node=llm_agent
llm context thread_id=... message_count=12 payload=[{"role":"human",...},{"role":"tool","name":"search_yahoo_products_with_filters_tool","payload":{"count":15,"products":[{"title":"...","price_yen":16800},...]},...}]
llm response thread_id=... tool_calls=3 content='...'
graph event thread_id=... node=tool
tool result thread_id=... products=20 total=20
tool result thread_id=... products=10 total=30
tool result thread_id=... products=1 total=31
graph event thread_id=... node=llm_agent
llm response thread_id=... tool_calls=0 content='いいの見つけたよ！...'
agent done thread_id=... duration_ms=... events=3 products=31
product curation input=31 output=31 by_marketplace={...}
request-assistance done thread_id=... products=31
```

| ログ | 意味 |
|------|------|
| `llm context thread_id=... payload=...` | **Bedrock に渡した直前の履歴**（圧縮済み ToolMessage・`price_yen` 付き） |
| `history_messages=N` | チェックポイントに N 件のメッセージが既にある |
| `tool_calls=3` | LLM が 3 つのツールを同時に呼んだ |
| `products=31` | マージ後の商品数 |
| `product curation output=31` | 正規化後に画面に返す件数 |
