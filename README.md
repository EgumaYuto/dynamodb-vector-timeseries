# DynamoDB Vector Search × 時系列デモ

温度センサーの 32 分間の波形をベクトルにして入れ、「この異常に似た波形は、いつ・どの装置で起きたか」を時間範囲で絞って探す。

- テーブル: `sensor-timeseries`（オンデマンド。`TABLE_NAME` で変更可）。PK `device_id` / SK `ts`
- ベクトルインデックス: `pattern-idx`（32 次元、EUCLIDEAN）
  - HASH: `site`（検索時に必須）
  - INLINE_FILTER: `day`（S）、`epoch`（N）、`device_id`（S）

## 準備

アカウントやリージョンはコードに書かず、環境変数で渡す（AWS CLI の標準の変数をそのまま使う）。

```sh
cp .env.example .env   # 自分のプロファイルとリージョンを書く（.env は commit しない）
set -a; source .env; set +a   # Terraform と aws コマンド用
```

`load.py` と `search.py` は `.env` を自動で読む（すでに設定されている環境変数が優先）。

| 変数 | 内容 |
| --- | --- |
| `AWS_PROFILE` | 使う AWS CLI のプロファイル |
| `AWS_REGION` | リージョン |
| `TABLE_NAME` | テーブル名（省略時 `sensor-timeseries`） |

AWS CLI v2 の `search-vectors` に対応したバージョンと Python 3.9 以上（標準ライブラリのみ）が要る。

## 作り方

テーブルは Terraform（`terraform/`）で作る。

```sh
cd terraform
terraform init
terraform apply
cd ..
python3 load.py   # 2 工場 x 3 台 x 7 日 x 30 分 = 2,016 件
```

- hashicorp/aws の `aws_dynamodb_table` はまだベクトルインデックスに対応していない（[issue #49350](https://github.com/hashicorp/terraform-provider-aws/issues/49350)）。そのため CloudFormation のスキーマから生成される **awscc** provider の `awscc_dynamodb_table`（`vector_indexes`）を使っている
- awscc では `key_schema` が JSON 文字列の型なので `jsonencode` で渡す
- `attribute_definitions` は AWS が返す順（名前順）に並べないと、毎回並び順の差分が出る
- SearchSchema に使う属性（`site`・`day`・`epoch`）も `attribute_definitions` に書く必要がある（書かないと ValidationException）
- ベクトルは数値のリスト（`{"L":[{"N":"0.1"},...]}`）で入れる

AWS CLI で作るなら `vector-index.json` を使って次のようにする（Terraform を使う場合は不要）。

```sh
aws dynamodb create-table \
  --table-name "${TABLE_NAME:-sensor-timeseries}" \
  --attribute-definitions AttributeName=device_id,AttributeType=S AttributeName=ts,AttributeType=S \
    AttributeName=site,AttributeType=S AttributeName=day,AttributeType=S AttributeName=epoch,AttributeType=N \
  --key-schema AttributeName=device_id,KeyType=HASH AttributeName=ts,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST \
  --vector-indexes file://vector-index.json
```

## 検索

```sh
python3 search.py tk-01 2026-12-06T05:00                                      # 同じ工場の全期間
python3 search.py tk-01 2026-12-06T05:00 --since 2026-12-03 --until 2026-12-05T12:00   # 範囲フィルタ
python3 search.py tk-01 2026-12-06T05:00 --day 2026-12-02                     # 日付の完全一致
python3 search.py tk-01 2026-12-06T05:00 --device tk-02                       # 装置で絞る
python3 search.py tk-01 2026-12-06T05:00 --site osaka-plant                   # 別の工場で探す
```

Score は距離（小さいほど似ている）。

## 後片付け

```sh
cd terraform && terraform destroy
```
