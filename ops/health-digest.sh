#!/usr/bin/env bash
# One quiet morning note about yGPT's last 24 hours (instead of a push per spike).
[ -f "$HOME/.config/health-monitor.conf" ] && . "$HOME/.config/health-monitor.conf"
HIST="$HOME/.local/state/health-temps.csv"
BLIPS="$HOME/.local/state/health-blips.log"
since=$(date -d '-24 hours' +%FT%T)
stats=$(awk -F, -v s="$since" 'NR>1 && $1>=s {
  n++; if($2>mc){mc=$2; tc=$1}; if($3>mg){mg=$3; tg=$1}
  if($2>85)hc++; if($3>85)hg++
  if($9!="" && (mm=="" || $9<mm)){mm=$9; tm=$1}
} END {
  printf "cpu_max=%s;cpu_at=%s;gpu_max=%s;gpu_at=%s;cpu_hot_min=%d;gpu_hot_min=%d;mem_min=%s;mem_at=%s",
         mc, tc, mg, tg, hc*2, hg*2, (mm==""?"?":mm), tm }' "$HIST")
eval "$stats"
blips=$(awk -F'|' -v s="$since" '$1>=s{c[$2]++} END{for(k in c) printf "%s ×%d, ", k, c[k]}' "$BLIPS" 2>/dev/null | sed 's/, $//')
alerts=$(journalctl --user -u health-monitor --since "-24 hours" --no-pager -o cat 2>/dev/null | grep -c "^⚠️")
alerts=${alerts:-0}
to_jst() { [ -n "$1" ] && TZ=Asia/Tokyo date -d "${1/T/ } $(date +%z)" +%H:%M 2>/dev/null; }  # history is in local time
body="CPU peak ${cpu_max}°C ($(to_jst "$cpu_at") JST), above 85°C for ${cpu_hot_min} min
GPU peak ${gpu_max}°C ($(to_jst "$gpu_at") JST), above 85°C for ${gpu_hot_min} min
Lowest free memory ${mem_min}%
Short spikes that settled by themselves: ${blips:-none}"
if [ "$alerts" -gt 0 ]; then title="yGPT: $alerts alert(s) in the last day"; tag=warning
else title="yGPT: all fine overnight"; tag=white_check_mark; fi
[ -n "$NTFY_TOPIC" ] && curl -s -m 10 -H "Title: $title" -H "Priority: low" -H "Tags: $tag" \
  -d "$body" "https://ntfy.sh/$NTFY_TOPIC" >/dev/null 2>&1
echo "$title"; echo "$body"
