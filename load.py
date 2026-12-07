#!/usr/bin/env python3
"""温度センサーの時系列を 32 分の窓に切り、波形をベクトルにして DynamoDB に入れる。

- 2 工場 x 3 台 x 7 日 x 30 分ごと = 2,016 アイテム
- pattern: 窓内の 32 点（1 分ごと）から平均を引いて 5 で割った値（形だけを比べるため）
- ところどころに異常（spike / ramp / oscillation / drop）を混ぜ、正解ラベル label を付ける
"""
import json
import os
import math
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone

# 認証情報とリージョンは AWS CLI の環境変数（AWS_PROFILE, AWS_REGION など）から読む
TABLE = os.environ.get("TABLE_NAME", "sensor-timeseries")
JST = timezone(timedelta(hours=9))
DIM = 32
SITES = {"tokyo-plant": ["tk-01", "tk-02", "tk-03"], "osaka-plant": ["os-01", "os-02", "os-03"]}
START = datetime(2026, 11, 30, 0, 0, tzinfo=JST)
DAYS = 7
ANOMALIES = ["spike", "ramp", "oscillation", "drop"]

rng = random.Random(419)


def shape(kind):
    """異常の形。始まる位置と大きさを少しずつ変える。"""
    s = [0.0] * DIM
    at = rng.randint(6, 18)
    amp = rng.uniform(8, 14)
    for i in range(DIM):
        t = i - at
        if kind == "spike" and 0 <= t < 4:
            s[i] = amp * (1 - abs(t - 1.5) / 2.5)
        elif kind == "ramp" and t >= 0:
            s[i] = amp * min(t / 12, 1.0)
        elif kind == "oscillation" and t >= 0:
            s[i] = 0.6 * amp * math.sin(t * math.pi / 3)
        elif kind == "drop" and t >= 0:
            s[i] = -amp * (1 - math.exp(-t / 2))
    return s


def window(base, kind):
    raw = [base + rng.gauss(0, 0.4) for _ in range(DIM)]
    if kind != "normal":
        raw = [r + d for r, d in zip(raw, shape(kind))]
    mean = sum(raw) / DIM
    pattern = [round((r - mean) / 5.0, 4) for r in raw]
    return raw, pattern


def items():
    for site, devices in SITES.items():
        for dev in devices:
            for n in range(DAYS * 48):
                t = START + timedelta(minutes=30 * n)
                base = 60 + 4 * math.sin((t.hour + t.minute / 60) / 24 * 2 * math.pi)
                kind = rng.choice(ANOMALIES) if rng.random() < 0.06 else "normal"
                raw, pattern = window(base, kind)
                yield {
                    "device_id": {"S": dev},
                    "ts": {"S": t.isoformat()},
                    "site": {"S": site},
                    "day": {"S": t.strftime("%Y-%m-%d")},
                    "epoch": {"N": str(int(t.timestamp()))},
                    "label": {"S": kind},
                    "max_temp": {"N": f"{max(raw):.2f}"},
                    "min_temp": {"N": f"{min(raw):.2f}"},
                    "pattern": {"L": [{"N": str(v)} for v in pattern]},
                }


def write(batch):
    req = json.dumps({TABLE: [{"PutRequest": {"Item": it}} for it in batch]})
    while True:
        out = subprocess.run(
            ["aws", "dynamodb", "batch-write-item",
             "--request-items", req, "--output", "json"],
            check=True, capture_output=True, text=True).stdout
        left = json.loads(out).get("UnprocessedItems", {})
        if not left:
            return
        req = json.dumps(left)


def main():
    all_items = list(items())
    counts = {}
    for it in all_items:
        counts[it["label"]["S"]] = counts.get(it["label"]["S"], 0) + 1
    print(f"{len(all_items)} items: {counts}")
    for i in range(0, len(all_items), 25):
        write(all_items[i:i + 25])
        print(f"\r{min(i + 25, len(all_items))}/{len(all_items)}", end="", file=sys.stderr)
    print(file=sys.stderr)


if __name__ == "__main__":
    main()
