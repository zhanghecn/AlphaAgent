#!/usr/bin/env bash
# 非交互运行「龙头接力打板复盘」（pi agent + k3.2-flash + 8 个只读取数工具）
# 用法：
#   bash .pi/run-daban-fupan.sh [YYYY-MM-DD] [输出文件路径]
# 密钥只从 ~/.pi/agent/models.json 读取（权限 600），不写入本仓库。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

DATE_ARG="${1:-}"
OUT_FILE="${2:-/tmp/daban-fupan-$(date +%Y%m%d-%H%M%S).md}"

TOOLS="lianban_review,limit_pools,stock_bars,stock_quotes,stock_announcements,stock_lhb,stock_candidates,sector_fund_flow"
CMD_ARGS=(
  -a -p
  --model "sub2api/k3.2-flash"
  --tools "$TOOLS"
)

# 进度输出到 stderr，报告正文写入 $OUT_FILE（同时最后打印到终端）
echo "[daban-fupan] 开始复盘，报告将写入 $OUT_FILE ..." >&2
if [[ -n "$DATE_ARG" ]]; then
  timeout 1200 pi "${CMD_ARGS[@]}" "/daban-fupan $DATE_ARG" < /dev/null > "$OUT_FILE"
else
  timeout 1200 pi "${CMD_ARGS[@]}" "/daban-fupan" < /dev/null > "$OUT_FILE"
fi

echo "[daban-fupan] 完成，字数 $(wc -m < "$OUT_FILE")，文件：$OUT_FILE" >&2
cat "$OUT_FILE"
