#!/bin/bash
# 13번 서버 report_api 기동 스크립트 (재부팅 시 crontab @reboot 로 호출, 수동 실행도 가능)
# - NAS(nas3) 마운트가 올라올 때까지 최대 5분 대기
# - 이미 18081 포트가 떠 있으면 아무것도 하지 않음
PROJ=/home/kevin/multispectral
PY=/home/kevin/anaconda3/envs/multispec/bin/uvicorn
LOG=$PROJ/report_api.log
NAS=/mnt/nas3/Datasets_modified/vms/multispectral/spectral_result

for i in $(seq 1 30); do
  [ -d "$NAS" ] && break
  sleep 10
done
[ -d "$NAS" ] || echo "[$(date '+%F %T')] 경고: NAS 경로 없음, 그래도 기동 시도: $NAS" >> "$LOG"

if ss -ltn 2>/dev/null | grep -q ':18081 '; then
  echo "[$(date '+%F %T')] report_api 이미 실행 중 (18081), 건너뜀" >> "$LOG"
  exit 0
fi

cd "$PROJ/src" || exit 1
echo "[$(date '+%F %T')] report_api 기동 (start_report_api.sh)" >> "$LOG"
PYTHONUNBUFFERED=1 nohup "$PY" report_api:api --host 0.0.0.0 --port 18081 >> "$LOG" 2>&1 < /dev/null &
