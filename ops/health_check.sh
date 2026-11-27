#!/bin/bash
# yGPT health check: alerts the phone (at most once a day per problem).
STATE=~/.cache/ygpt-health; mkdir -p "$STATE"
alert() {  # alert <key> <message>
    local f="$STATE/$1"
    if [ ! -f "$f" ] || [ "$(find "$f" -mmin +1440)" ]; then
        ~/.local/bin/notify "$2" "⚠️ yGPT needs attention" "" 4 "warning"
        touch "$f"
    fi
}
clear_alert() { rm -f "$STATE/$1"; }

disk=$(df --output=pcent / | tail -1 | tr -dc 0-9)
[ "$disk" -ge 90 ] && alert disk "Disk is ${disk}% full." || clear_alert disk

gpu=$(nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader 2>/dev/null)
if [ -z "$gpu" ]; then alert gpu "NVIDIA driver not responding (nvidia-smi failed)."
elif [ "$gpu" -ge 85 ]; then alert gpu "GPU is hot: ${gpu}°C."
else clear_alert gpu; fi

systemctl is-active -q ollama && clear_alert ollama || alert ollama "Ollama (local AI) is not running."
systemctl --user is-active -q claude-rc && clear_alert rc || alert rc "Claude Remote Control is not running."

n=$(apt list --upgradable 2>/dev/null | grep -c security)
[ "$n" -ge 20 ] && alert updates "$n security updates waiting (auto-updates may be stuck)." || clear_alert updates
exit 0
