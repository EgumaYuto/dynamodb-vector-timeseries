# DynamoDB Vector Search を時系列データで試したメモ

2026-12-07 に、このリポジトリのデモ（`sensor-timeseries`、ap-northeast-1）と計測用の一時テーブルで試した結果。

## 1. 基本の動き

- ベクトルは数値のリスト（`{"L":[{"N":"0.1"},...]}`）でそのまま書ける
- SearchSchema に使う属性（HASH・INLINE_FILTER）も `AttributeDefinitions` に書く必要がある。書かないと `ValidationException: One element in SearchSchema is not defined in attribute definitions`
- `SearchVectors` の Score は距離（EUCLIDEAN では小さいほど近い。自分自身は 0.0）
- 時系列の波形（32 分の窓）で検索すると、上位は同じ種類の異常（スパイクならスパイク）で埋まる。別の工場（`site`）に対しても同じ形を見つけられる

## 2. SearchSchema はいつからあるか

botocore の DynamoDB の API 定義の履歴を見ると、`SearchSchema`・`SearchVectors`・`VectorIndexes` は 2026-08-04 の版で同時に現れる（2026-03-20 の版にはない）。ベクトル検索の発表（2026-08-05）と同時に入った概念で、役割は `HASH`（インデックスを分けるキー。検索のたびに必須）と `INLINE_FILTER`（ストレージ層での絞り込み）の 2 つ。

## 3. 時間の範囲で絞る

- `epoch >= :a AND epoch < :b`、`BETWEEN` が動く
- ただし API の説明（CLI のヘルプ）は最新の版（2026-11-04）でも「HASH と INLINE_FILTER は `=` のみ」のまま。11 月の範囲条件の追加に説明が追いついていない

## 4. 件数（TopK）と取りこぼし

- 件数を決めるのは `TopK`（必須、1〜100）だけ。`Limit` も `LastEvaluatedKey` もなく、**1 回で最大 100 件、ページングできない**。101 は `ValidationException`
- 絞り込みは上位 k 件を選ぶ前にかかる。範囲内に k 件以上あれば、毎回ちょうど k 件が返る
- **範囲が狭い（対象が少ない）と、範囲内の全件は返らず、回ごとに件数が変わる**

同じ検索を 6 回ずつ（`site = tokyo-plant` + 時間の範囲、`TopK = 100`）。

| 範囲（範囲内の件数） | 返った件数 |
| --- | --- |
| 1 時間（9 件） | 9, 0, 4, 4, 9, 4 |
| 6 時間（39 件） | 35, 36, 36, 39, 39, 35 |
| 24 時間（147 件） | 100（毎回） |
| 範囲なし（1,008 件）、TopK = 10 | 10（毎回） |

近似最近傍探索（グラフをたどる）なので、強く絞るとたどった中に条件を満たすものが残らないのだと思われる。1 時間の件数が 0・4・9 の 3 通りに分かれたのは 3 つのレプリカの違いかもしれない（推測）。

使い分け：

- 「この期間のデータを全部」→ ふつうの `Query`（`device_id` + `ts` の範囲）。正確で、Limit もページングもある
- 「この期間で似ている上位 k 件」→ ベクトル検索。ただし絞り込みが強いと取りこぼす

### TopK の上限 100 を確かめる

`site = tokyo-plant`（1,008 件）で TopK を変えて実行。

| TopK | 結果 |
| --- | --- |
| 0 | CLI/SDK 側で拒否（`ParamValidation`: valid min value: 1） |
| 1 / 50 / 99 | 毎回ちょうどその件数 |
| 100 | 100 件（13 回中 12 回）。1 回だけ 0 件が返った（再現せず） |
| 101 / 200 / 1000 | `ValidationException: Provided TopK value '101' is out of valid range. The value must be between 1 and 100 inclusive` |

- 上限 100 は CLI/SDK のモデルには書かれておらず（`min: 1` だけ）、**サーバー側のチェック**。Quotas のページでは「Maximum TopK per SearchVectors request: 100、引き上げ不可」
- TopK の範囲チェックはベクトルの形式チェックより先に行われる（ベクトルが不正でも 101 なら TopK のエラーが返る）
- レスポンスは `SearchResults` と `ConsumedCapacity` だけ。続きを取るトークンはないので、**101 件目以降は取れない**。条件を変えて（時間の範囲を分けるなど）複数回検索するしかない
- 料金のもとになる `VectorSearchRequestBytes` は返す件数に比例して増える（`device_id` だけ射影して TopK 1: 1,448 / 50: 約 8,780 / 100: 約 16,280 バイト。最低 1 KB）
- `ProjectionType: ALL` のまま TopK 100 で全属性を返すと、レスポンスは約 77 KB（32 次元・小さいアイテム）。大きいアイテムだとレスポンスサイズの上限に近づくので、射影を絞る
- 範囲内が 100 件未満なら TopK 100 でも全件は返らない（`device_id` + `day` で 48 件 → 44〜46 件）

## 5. インデックスの書き込み負荷

### 単位

- インデックスへの書き込みは、テーブルの WCU とは別に **`VectorWriteRequestBytes`**（バイト単位）で計上される。`ReturnConsumedCapacity = INDEXES` で、インデックスごとに返る
- CloudWatch のメトリクスも `VectorWriteRequestBytes`（ディメンションは `TableName`, `VectorIndexName`）
- 最小 1 KB。32 次元のアイテムは 1,024 バイトだった

1 回の書き込みが、2 つのメーターに分かれて計上される。

```mermaid
flowchart LR
    W["PutItem / UpdateItem / DeleteItem"] --> T["テーブル<br/>WCU（1 KB 単位で切り上げ）<br/>アイテム全体<br/>$0.715 / 100 万 WRU"]
    W --> I["ベクトルインデックス<br/>VectorWriteRequestBytes（最小 1 KB）<br/>float32 × 次元数 + キー + 投影した属性<br/>$0.595 / GB"]
    W -.->|HASH の属性がない| N["インデックスには入らない（0）"]
```

### 実測（計測用の一時テーブル）

| 書き込み | テーブル WCU | インデックスのバイト数 |
| --- | --- | --- |
| 256 次元 | 2 | 1,033（KEYS_ONLY）／ 1,033（ALL） |
| 256 次元 + 3 KB の属性 | 4 | 1,033（KEYS_ONLY）／ **4,037（ALL）** |
| 1,024 次元 | 5 | 4,106 |
| 4,096 次元 | 17 | 16,394 |
| 3 つのベクトルを 1 アイテムに | 22 | 256 次元の ALL のインデックスが **29,079**（ほかのベクトルまで投影される） |
| インデックスの HASH 属性なし（4,096 次元） | 17 | **0**（インデックスに入らない） |

次元数ごとの 1 アイテムあたりの書き込み（KB）。棒がインデックス（KEYS_ONLY）、線がテーブルの WCU（1 WCU = 1 KB）。どちらも次元数にほぼ比例し、インデックスは 256 次元までは最小の 1 KB に張り付く。

```mermaid
xychart-beta
    x-axis "次元数" ["32", "256", "1,024", "4,096"]
    y-axis "KB / アイテム" 0 --> 18
    bar [1.0, 1.0, 4.0, 16.0]
    line [1, 2, 5, 17]
```

更新と削除（256 次元 + 3 KB の属性のアイテム）：

| 操作 | インデックスのバイト数 |
| --- | --- |
| ベクトル以外の属性を追加 | ALL のインデックスだけ 4,043（アイテム全体を書き直す）。KEYS_ONLY は 0 |
| 同じ値で上書き | 0 |
| ベクトルを更新 | KEYS_ONLY 1,033、ALL 4,043 |
| INLINE_FILTER の属性を追加 | ALL 4,046 |
| 削除 | **書き込みと同じだけかかる**（3 つのインデックスで計 50,612） |

ある書き込みでインデックスに何バイト書くかは、次のように決まる。

```mermaid
flowchart TD
    A["書き込み・更新・削除"] --> B{"インデックスの HASH の属性がある？"}
    B -- ない --> Z["0（インデックスに入らない）"]
    B -- ある --> C{"値が変わった？"}
    C -- "変わらない（同じ値で上書き）" --> Z2["0"]
    C -- "変わった・削除" --> D{"投影は？"}
    D -- ALL --> F["アイテム全体<br/>（投影したどの属性が変わっても）"]
    D -- KEYS_ONLY --> E{"ベクトルか SearchSchema の属性が変わった？"}
    E -- はい --> V["ベクトル分<br/>（4 B × 次元数 + キー、最小 1 KB）"]
    E -- いいえ --> Z3["0"]
```

わかったこと：

- ベクトル部分は **float32（1 次元 4 バイト）+ キー**。256 次元 = 1,024 + 9、4,096 次元 = 16,384 + 10。テーブル側はベクトルを数値のリストで持つので、テーブルの WCU のほうが大きい（4,096 次元で 17 WCU）
- **投影が ALL だと、投影される属性のどれかが変わるたびにアイテム全体がインデックスに書き直される**。KEYS_ONLY ならベクトル（と SearchSchema の属性）が変わったときだけ
- **削除にも書き込みと同じ料金がかかる**。TTL で消える場合にどうなるかは未確認
- HASH の属性がないアイテムはインデックスに入らず、無料（sparse index）。「異常の窓だけ `site` を付けてインデックスに入れる」といった設計で削れる
- 書いてから検索に出るまでは、CLI 1 回（約 0.5 秒）より短かった（5 回とも、書いた直後の 1 回目の検索で見つかった）

### 料金（東京、AWS Pricing API で取得）

| 項目 | 単価 |
| --- | --- |
| ベクトルの書き込み（`VectorWriteRequest`） | $0.59488 / GB |
| ベクトルの一括投入（`VectorStandardBulkPut`） | $0.3432 / GB |
| ベクトルの検索（`VectorSearch`） | $0.00228 / GB |
| テーブルの書き込み（オンデマンド） | $0.715 / 100 万 WRU |
| ストレージ | $0.285 / GB-月（テーブルと同じ。最初の 25 GB は無料） |

1 KB あたりで比べると、テーブルの書き込み（1 WRU = 1 KB）が約 $0.75/GB なので、ベクトルインデックスへの書き込みは **GSI を 1 つ足すのより少し安い程度**。

### 試算（1,000 台が 1 分ごとに 1 窓を書く = 月 4,320 万件、ストレージは除く）

| 設計 | ベクトルの書き込み | テーブルの書き込み | 合計/月 |
| --- | --- | --- | --- |
| このデモ（32 次元、1 KB 未満のアイテム） | 1 KB × 4,320 万 ≈ 41 GiB → 約 $25 | 1 WRU × 4,320 万 → 約 $31 | 約 $56 |
| 1,024 次元（テキストの埋め込みなど） | 4.1 KB × 4,320 万 ≈ 165 GiB → 約 $98 | 5 WRU × 4,320 万 → 約 $154 | 約 $252 |

月額（USD）の内訳。左の 2 本が 32 次元、右の 2 本が 1,024 次元で、それぞれインデックス・テーブルの順。どちらの次元でも、インデックスの書き込みはテーブルの書き込みより安い。

```mermaid
xychart-beta
    x-axis ["32 次元: インデックス", "32 次元: テーブル", "1,024 次元: インデックス", "1,024 次元: テーブル"]
    y-axis "USD / 月" 0 --> 160
    bar [25, 31, 98, 154]
```

### スループットの上限（ドキュメント）

- インデックスのパーティションキーの値ごとに、書き込み 10 MB/s、検索 1 GB/s
- このデモ（1 KB）なら `site` 1 つあたり約 1 万件/s。上限は値の数に比例して増える
- インデックスへの書き込みが詰まったときに、テーブルへの書き込みもスロットリングされるかは、ドキュメントに書かれていない

### オンデマンドでの注意点

ベクトルインデックスはオンデマンドのテーブルでしか使えない。オンデマンドであること自体は問題ではないが、運用で気をつける点がある。

**プロビジョンドには切り替えられない。** ベクトルインデックスのあるテーブルを切り替えようとすると拒否される（一時テーブルで確認）。キャパシティを先に買って単価を下げることはできない。

```
ValidationException: Vector indexes are only supported for PAY_PER_REQUEST tables
```

**`VectorWriteRequestBytes` そのものに上限は付けられない。** 上限を設定する仕組みは API にもドキュメントにもない。ただ、インデックスへの書き込みはテーブルへの書き込みから生まれるので、テーブルの `MaxWriteRequestUnits` が間接的に効く。上限を 10 WRU/秒にして書き込みを集中させると、次のように拒否された。拒否された書き込みはテーブルにもインデックスにも書かれない。

```
ThrottlingException: Throughput exceeds the maximum OnDemandThroughput configured on table or index
reason: TableWriteMaxOnDemandThroughputExceeded
```

ただし上限ちょうどでは止まらない。10 WRU/秒の上限でも、約 3,850 WCU（13 秒分）が通ってから拒否が始まった。使わなかった分を貯めておくバーストのためで、短時間の費用の歯止めとしては緩い。

```mermaid
flowchart LR
    A["書き込み"] --> B{"テーブルの MaxWriteRequestUnits<br/>（バーストあり）を超えた？"}
    B -- 超えた --> X["ThrottlingException<br/>テーブルにもインデックスにも書かれない"]
    B -- 超えない --> T["テーブルに書く（WCU）"]
    T -.->|非同期| I["インデックスに書く（VectorWriteRequestBytes）<br/>パーティションキーの値ごとに 10 MB/s"]
    I -.->|超えたとき| U["どうなるか未記載・未確認"]
```

テーブルの上限からインデックスの量を見積もる目安は「1 WRU あたり、インデックスの数 × 約 1 KB」。インデックスが 4 つのテーブルで、22 WCU の書き込みがインデックスに計 50,612 バイトを書いた（1 WCU あたり約 2.3 KB）。

**インデックスのスループットは固定で、徐々に伸びるとは書かれていない。**

- 上限は、インデックスのパーティションキーの値ごとに書き込み 10 MB/s。テーブルのオンデマンドのように負荷に合わせて伸びるとは書かれておらず、超える場合はサポートへの申請が必要
- 超えたときにどうなるか（エラーになるのか、反映が遅れるだけか、テーブルへの書き込みも止まるのか）は書かれていない。CLI では 10 MB/s まで負荷をかけられず、確認できていない
- インデックスへの反映は非同期で、書き込みが成功してから検索に出るまでに遅れがある。遅れを示すメトリクスは見当たらない。低い負荷では 0.5 秒未満だったが、高い負荷では未確認
- 書き込みが集中する時間帯があるなら、パーティションキーの値を分けて、値 1 つあたりの量を 10 MB/s より十分小さくしておく

**費用の見張りは自分で用意する。**

- CloudWatch の `VectorWriteRequestBytes`（`TableName`・`VectorIndexName` ごと）にアラームを付けるか、AWS Budgets を使う
- 削除にも書き込みと同じだけかかるので、TTL や一括の削除で急に増えて見えることがある

### 設計の指針

- 次元は精度が足りる範囲で小さく（書き込み・検索・ストレージのすべてに効く。作成後は変えられない）
- 投影は必要な属性だけ。特に、**よく更新される属性や、ほかのベクトルを ALL で投影しない**
- 検索結果に要らない属性は、`GetItem` / `BatchGetItem` でテーブルから取る
- インデックスに入れる必要がないアイテムには HASH の属性を付けない
- 大量の初期投入は Bulk PutItem のほうが単価が安い（Standard のティアのみ）

## 参考

- [Amazon DynamoDB Pricing](https://aws.amazon.com/dynamodb/pricing/)
- [Monitoring vector index capacity](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearchMonitoring.html)
- [Best practices for vector indexes](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearchBestPractices.html)
- [Using vector indexes in DynamoDB](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearch.html)
- [Vector index requirements](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearch.Requirements.html)
- [Vector index data sync](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearchDataSync.html)
- [Quotas in Amazon DynamoDB](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/ServiceQuotas.html)
- [SearchVectors API Reference](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_SearchVectors.html)
- [Troubleshooting vector search](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/VectorSearchTroubleshooting.html)
- [Understanding DynamoDB warm throughput](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/warm-throughput.html)
- [Build semantic search with native vector support in Amazon DynamoDB](https://aws.amazon.com/blogs/database/build-semantic-search-with-native-vector-support-in-amazon-dynamodb/)
- [hashicorp/terraform-provider-aws#49350](https://github.com/hashicorp/terraform-provider-aws/issues/49350)（hashicorp/aws provider がベクトルインデックスに未対応）
