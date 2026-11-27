#!/usr/bin/env bash
# Simple system health monitor. Runs from a systemd user timer every 2 minutes.
# Alerts (desktop + phone) only when a problem LASTS, not for momentary spikes:
#   - heat / low memory must persist for several checks in a row
#   - hysteresis: "OK" only once clearly back under the limit
#   - while yGPT is busy on purpose (comic, reel, AI jobs) only dangerous levels alert
#   - short blips are logged for the morning digest (health-digest.sh) instead of pushed
# Thresholds can be overridden in ~/.config/health-monitor.conf

CPU_TEMP_MAX=85      # °C (AMD Tctl; throttles ~95)
GPU_TEMP_MAX=85      # °C (RTX 3090 slows down ~90)
NVME_TEMP_MAX=70     # °C (drive warns at ~80)
DISK_USE_MAX=90      # % used on /
MEM_AVAIL_MIN=10     # % of RAM available
HYST=5               # °C below the limit before it counts as OK again
SUSTAIN=3            # checks in a row (x2 min) before a heat / memory alert
# while busy on purpose: only these
BUSY_CPU_MAX=95; BUSY_GPU_MAX=90; BUSY_MEM_MIN=2; BUSY_SUSTAIN=3
[ -f "$HOME/.config/health-monitor.conf" ] && . "$HOME/.config/health-monitor.conf"

STATE_DIR="$HOME/.local/state/health-monitor"      # one file per active alert
PEND="$HOME/.local/state/health-monitor-pending"    # consecutive-bad counters
BLIPS="$HOME/.local/state/health-blips.log"         # spikes that didn't last (for the digest)
mkdir -p "$STATE_DIR" "$PEND"

notify() { # $1=urgency(0-2) $2=title $3=body
  gdbus call --session --dest org.freedesktop.Notifications \
    --object-path /org/freedesktop/Notifications \
    --method org.freedesktop.Notifications.Notify \
    "Health Monitor" 0 "dialog-warning" "$2" "$3" '[]' "{'urgency': <byte $1>}" 5000 >/dev/null 2>&1
  if [ -n "$NTFY_TOPIC" ]; then   # phone push via ntfy.sh
    if [ "$1" = 2 ]; then tag=warning; prio=high; else tag=white_check_mark; prio=low; fi
    curl -s -m 10 -H "Title: yGPT: ${2#* }" -H "Priority: $prio" -H "Tags: $tag" \
      -d "$3" "https://ntfy.sh/$NTFY_TOPIC" >/dev/null 2>&1
  fi
  echo "$2: $3"
}

# check NAME IS_BAD MESSAGE [NEED]
#   alerts once IS_BAD has held for NEED checks in a row (default 1); "OK" only if an alert was sent
check() {
  local f="$STATE_DIR/$1" p="$PEND/$1" need="${4:-1}" n
  if [ "$2" = 1 ]; then
    n=$(( $(cat "$p" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$p"
    if [ "$n" -ge "$need" ] && [ ! -f "$f" ]; then notify 2 "⚠️ $1" "$3"; touch "$f"; fi
  else
    n=$(cat "$p" 2>/dev/null || echo 0)
    if [ ! -f "$f" ] && [ "$n" -gt 0 ]; then   # it went away by itself: note it, don't push
      echo "$(date +%FT%T)|$1|$n|$3" >> "$BLIPS"
    fi
    rm -f "$p"
    [ -f "$f" ] && { notify 1 "✅ $1 OK" "$3"; rm -f "$f"; }
  fi
}

# over VALUE LIMIT NAME -> 1 if bad, with hysteresis once an alert is active
over() {
  local lim="$2"
  [ -f "$STATE_DIR/$3" ] && lim=$(( lim - HYST ))
  awk -v v="$1" -v m="$lim" 'BEGIN{print (v>m)}'
}

# Is yGPT busy on purpose? (the comic/reel job, the AI models, image/video/music generation)
busy=0
if systemctl --user -q is-active day-comic.service \
   || pgrep -f "day-comic/.venv/bin/python" >/dev/null \
   || [ "$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -dc 0-9)" -ge 60 ] 2>/dev/null; then
  busy=1
fi
if [ "$busy" = 1 ]; then
  CPU_LIM=$BUSY_CPU_MAX; GPU_LIM=$BUSY_GPU_MAX; MEM_LIM=$BUSY_MEM_MIN; NEED=$BUSY_SUSTAIN; why=" while busy"
else
  CPU_LIM=$CPU_TEMP_MAX; GPU_LIM=$GPU_TEMP_MAX; MEM_LIM=$MEM_AVAIL_MIN; NEED=$SUSTAIN; why=""
fi

J=$(sensors -j 2>/dev/null)
cpu=$(jq -r 'to_entries[]|select(.key|startswith("k10temp"))|.value.Tctl.temp1_input' <<<"$J" | head -1)
nvme=$(jq -r 'to_entries[]|select(.key|startswith("nvme"))|.value.Composite.temp1_input' <<<"$J" | head -1)
disk=$(df --output=pcent / | tail -1 | tr -dc 0-9)
mem=$(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{printf "%d", a*100/t}' /proc/meminfo)
gpu=$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -dc 0-9)

[ -n "$cpu" ]  && check "CPU temperature" "$(over "$cpu" "$CPU_LIM" "CPU temperature")" \
  "CPU at ${cpu%.*}°C for $((NEED*2))+ min (limit ${CPU_LIM}°C$why)" "$NEED"
[ -n "$gpu" ]  && check "GPU temperature" "$(over "$gpu" "$GPU_LIM" "GPU temperature")" \
  "GPU at ${gpu}°C for $((NEED*2))+ min (limit ${GPU_LIM}°C$why)" "$NEED"
[ -n "$nvme" ] && check "SSD temperature" "$(over "$nvme" "$NVME_TEMP_MAX" "SSD temperature")" \
  "SSD at ${nvme%.*}°C (limit ${NVME_TEMP_MAX}°C)" "$SUSTAIN"
check "Memory" "$(( mem < MEM_LIM ))" "${mem}% RAM available for $((NEED*2))+ min (minimum ${MEM_LIM}%$why)" "$NEED"
check "Disk space" "$(( disk > DISK_USE_MAX ))" "/ is ${disk}% full (limit ${DISK_USE_MAX}%)"

# --- history: one row per run (every 2 min), ~30 days kept ---
HIST="$HOME/.local/state/health-temps.csv"
[ -f "$HIST" ] || echo "time,cpu_c,gpu_c,ssd_c,gpu_util_pct,load1,top_process,top_cpu_pct,mem_avail_pct,busy" > "$HIST"
head -1 "$HIST" | grep -q mem_avail_pct || sed -i '1s/$/,mem_avail_pct,busy/' "$HIST"
gutil=$(nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -dc 0-9)
top1=$(top -bn1 -o %CPU | awk 'NR==8{print $12","$9}')
echo "$(date +%FT%T),${cpu%.*},$gpu,${nvme%.*},$gutil,$(cut -d' ' -f1 /proc/loadavg),$top1,$mem,$busy" >> "$HIST"
[ "$(wc -l < "$HIST")" -gt 22000 ] && { head -1 "$HIST"; tail -21600 "$HIST"; } > "$HIST.tmp" && mv "$HIST.tmp" "$HIST"

# Desktop helpers fail harmlessly when an app asks for a window and no desktop session is active
IGNORE_UNITS='^xdg-desktop-portal|^com.system76.FirmwareManager.Notify'
failed=$( { systemctl --failed --no-legend --plain; systemctl --user --failed --no-legend --plain; } | awk '{print $1}' | grep -Ev "$IGNORE_UNITS" | sort | tr '\n' ' ')
check "Failed services" "$([ -n "$failed" ] && echo 1 || echo 0)" "${failed:-none}" 2

# --- merged in from ygpt-health (2026-11-21) ---
check "GPU driver" "$(nvidia-smi >/dev/null 2>&1 && echo 0 || echo 1)" "nvidia-smi is not responding" 2
check "Ollama" "$(systemctl is-active -q ollama && echo 0 || echo 1)" "Ollama (local AI, used by the comic and Food Map) is not running" 2
check "Claude Remote Control" "$(systemctl --user is-active -q claude-rc && echo 0 || echo 1)" "claude-rc is not running" 2
UPD="$PEND/.security-updates"   # apt is slow: count at most once an hour
if [ ! -f "$UPD" ] || [ -n "$(find "$UPD" -mmin +60)" ]; then
  apt list --upgradable 2>/dev/null | grep -c security > "$UPD"
fi
sec=$(cat "$UPD" 2>/dev/null || echo 0)
check "Security updates" "$(( sec >= 20 ))" "$sec security updates waiting (auto-updates may be stuck)"

# --- RGB lights ---
#   all good   -> green
#   warm       -> yellow
#   problem    -> red flashing (only real, lasting alerts)
WARM_TEMP=75   # °C, CPU or GPU
if command -v openrgb >/dev/null && ! systemctl --user -q is-active ygpt-party.service; then
  if [ -n "$(ls "$STATE_DIR")" ]; then fx="flashing FF0000"
  elif awk -v c="${cpu:-0}" -v g="${gpu:-0}" -v w="$WARM_TEMP" 'BEGIN{exit !(c>w || g>w)}'; then fx="static FFC800"
  else fx="static 00FF00"; fi
  last_file="$HOME/.local/state/health-monitor-rgb"
  if [ "$fx" != "$(cat "$last_file" 2>/dev/null)" ]; then
    set -- $fx
    timeout 60 openrgb --noautoconnect -d 0 -m "$1" ${2:+-c "$2"} >/dev/null 2>&1 \
      && echo "$fx" > "$last_file" && echo "RGB set to: $fx"
  fi
fi
exit 0
