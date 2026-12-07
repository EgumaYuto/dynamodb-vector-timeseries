#!/usr/bin/env python3
"""ある時点の波形をクエリにして、似た波形を時間範囲などで絞り込んで探す。

例:
  python3 search.py tk-01 2026-12-06T05:00                         # 同じ工場の全期間
  python3 search.py tk-01 2026-12-06T05:00 --since 2026-12-03       # 12/3 以降だけ（範囲フィルタ）
  python3 search.py tk-01 2026-12-06T05:00 --day 2026-12-05         # その日だけ（完全一致）
  python3 search.py tk-01 2026-12-06T05:00 --device tk-02           # 別の 1 台だけ
  python3 search.py tk-01 2026-12-06T05:00 --site osaka-plant       # 別の工場で探す
"""
import argparse
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

# 認証情報とリージョンは AWS CLI の環境変数（AWS_PROFILE, AWS_REGION など）から読む
TABLE = os.environ.get("TABLE_NAME", "sensor-timeseries")
INDEX = "pattern-idx"
JST = timezone(timedelta(hours=9))
SITE_OF = {"tk": "tokyo-plant", "os": "osaka-plant"}


def aws(*args):
    out = subprocess.run(["aws", "dynamodb", *args, "--output", "json"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def to_epoch(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=JST).timestamp())


def spark(pattern):
    bars = "▁▂▃▄▅▆▇█"
    lo, hi = min(pattern), max(pattern)
    return "".join(bars[int((v - lo) / (hi - lo + 1e-9) * 7.999)] for v in pattern)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("device")
    p.add_argument("ts", help="JST, 例 2026-12-06T05:00")
    p.add_argument("--site", help="探す工場（既定: クエリと同じ工場）")
    p.add_argument("--since", help="この時刻以降（JST）")
    p.add_argument("--until", help="この時刻より前（JST）")
    p.add_argument("--day", help="この日だけ（YYYY-MM-DD）")
    p.add_argument("--device-filter", "--device", dest="device_filter")
    p.add_argument("-k", type=int, default=5)
    a = p.parse_args()

    ts = datetime.fromisoformat(a.ts).replace(tzinfo=JST).isoformat()
    item = aws("get-item", "--table-name", TABLE,
               "--key", json.dumps({"device_id": {"S": a.device}, "ts": {"S": ts}}))["Item"]
    query = item["pattern"]["L"]
    qvals = [float(v["N"]) for v in query]
    print(f"query  {a.device} {ts}  label={item['label']['S']:<11} {spark(qvals)}\n")

    site = a.site or SITE_OF[a.device[:2]]
    cond, vals = ["site = :site"], {":site": {"S": site}}
    if a.since:
        cond.append("epoch >= :since"); vals[":since"] = {"N": str(to_epoch(a.since))}
    if a.until:
        cond.append("epoch < :until"); vals[":until"] = {"N": str(to_epoch(a.until))}
    if a.day:
        cond.append("#day = :day"); vals[":day"] = {"S": a.day}
    if a.device_filter:
        cond.append("device_id = :dev"); vals[":dev"] = {"S": a.device_filter}
    expr = " AND ".join(cond)
    print(f"SearchConditionExpression: {expr}\n")

    res = aws("search-vectors", "--table-name", TABLE, "--index-name", INDEX,
              "--search-vector", json.dumps(query), "--top-k", str(a.k),
              "--search-condition-expression", expr,
              "--expression-attribute-values", json.dumps(vals),
              "--expression-attribute-names", json.dumps({"#l": "label", "#day": "day"} if a.day else {"#l": "label"}),
              "--projection-expression", "device_id, ts, #l, max_temp, min_temp, pattern",
              "--return-consumed-capacity", "TOTAL")
    for r in res["SearchResults"]:
        it = r["Item"]
        pv = [float(v["N"]) for v in it["pattern"]["L"]]
        print(f"{r['Score']:7.3f}  {it['device_id']['S']} {it['ts']['S']}  "
              f"label={it['label']['S']:<11} {spark(pv)}  {it['min_temp']['N']}–{it['max_temp']['N']}℃")
    if not res["SearchResults"]:
        print("(no results)")
    print(f"\nconsumed: {res.get('ConsumedCapacity')}")


if __name__ == "__main__":
    main()
