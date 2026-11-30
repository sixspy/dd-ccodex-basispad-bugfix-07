#!/usr/bin/env bash
# 〈撤单修锚〉测试器：basispad-bugfix-07 撤单后再撮互斥三红/三绿连跑。
# 修链文件名互异强制，顺序固定，见红未齐拒收。
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pytest -v -m cancel_anchor \
  tests/bug_cancel_match_red.py \
  tests/bug_cancel_fill_fake.py \
  tests/bug_cancel_race.py "$@"
