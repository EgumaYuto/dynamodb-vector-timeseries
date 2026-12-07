resource "awscc_dynamodb_table" "sensor_timeseries" {
  table_name   = var.table_name
  billing_mode = "PAY_PER_REQUEST" # ベクトルインデックスはオンデマンドのテーブルのみ

  # awscc では key_schema が JSON 文字列の型
  key_schema = jsonencode([
    { AttributeName = "device_id", KeyType = "HASH" },
    { AttributeName = "ts", KeyType = "RANGE" },
  ])

  # SearchSchema に使う属性（site, day, epoch）もここで定義する必要がある
  attribute_definitions = [ # AWS が返す順（名前順）に合わせないと並び順の差分が出る
    { attribute_name = "day", attribute_type = "S" },
    { attribute_name = "device_id", attribute_type = "S" },
    { attribute_name = "epoch", attribute_type = "N" },
    { attribute_name = "site", attribute_type = "S" },
    { attribute_name = "ts", attribute_type = "S" },
  ]

  vector_indexes = [
    {
      index_name        = "pattern-idx"
      vector_attribute  = { attribute_name = "pattern" }
      dimensions        = 32
      distance_function = "EUCLIDEAN"
      search_schema = [
        { attribute_name = "site", search_schema_element_type = "HASH" },
        { attribute_name = "day", search_schema_element_type = "INLINE_FILTER" },
        { attribute_name = "epoch", search_schema_element_type = "INLINE_FILTER" },
        { attribute_name = "device_id", search_schema_element_type = "INLINE_FILTER" },
      ]
      projection = { projection_type = "ALL" }
    },
  ]
}
