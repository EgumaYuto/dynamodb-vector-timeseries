"""AWS CLI の呼び出し（load.py / search.py で共通）。

AWS_PROFILE などの環境変数は mise が .env から読み込む（mise.toml を参照）。
"""
import json
import os
import subprocess
import sys


def aws(*args):
    """aws dynamodb <args> を実行して JSON を返す。失敗したら CLI のエラーを表示して終了する。"""
    p = subprocess.run(["aws", "dynamodb", *args, "--output", "json"],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print(p.stderr.strip(), file=sys.stderr)
        if not os.environ.get("AWS_PROFILE"):
            print("\nAWS_PROFILE が未設定です。.env.example を .env にコピーして設定し、"
                  "mise trust を実行してください。", file=sys.stderr)
        sys.exit(p.returncode)
    return json.loads(p.stdout)
