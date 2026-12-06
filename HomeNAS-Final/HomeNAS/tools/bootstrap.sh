#!/usr/bin/env bash
# HomeNAS launcher - one click, zero setup.
set -u
cd "$(dirname "$0")"

PY="$(command -v python3 || true)"
if [ -z "$PY" ]; then
    echo "HomeNAS needs python3. Install it with:  sudo apt install python3" >&2
    read -r -p "Press Enter to close..." _
    exit 1
fi

mkdir -p data

# First-run provisioning + config (idempotent)
"$PY" hub/hub.py --init >/dev/null

# Open the LAN ports when a firewall is active (best effort, never blocks).
if command -v ufw >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    if ufw status 2>/dev/null | grep -q "Status: active"; then
        sudo -n ufw allow 8080/tcp >/dev/null 2>&1 || true
        sudo -n ufw allow 8090/tcp >/dev/null 2>&1 || true
    fi
elif command -v firewall-cmd >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo -n firewall-cmd --permanent --add-port=8080/tcp >/dev/null 2>&1 || true
    sudo -n firewall-cmd --permanent --add-port=8090/tcp >/dev/null 2>&1 || true
    sudo -n firewall-cmd --reload >/dev/null 2>&1 || true
fi

# Engine
"$PY" hub/hub.py --ensure-engine >/dev/null 2>&1 || true

# Hub
hub_up() {
    "$PY" - <<'EOF' >/dev/null 2>&1
import socket
s = socket.socket()
s.settimeout(0.3)
raise SystemExit(0 if s.connect_ex(("127.0.0.1", 8090)) == 0 else 1)
EOF
}

if ! hub_up; then
    nohup "$PY" hub/hub.py --no-open >> data/hub.log 2>&1 &
    for _ in $(seq 1 40); do
        hub_up && break
        sleep 0.25
    done
fi

if ! hub_up; then
    echo "The HomeNAS hub did not start. See data/hub.log" >&2
    read -r -p "Press Enter to close..." _
    exit 1
fi

echo "HomeNAS is running."
echo "  Dashboard:    http://localhost:8090"
for ip in $(hostname -I 2>/dev/null); do
    echo "  From devices: http://${ip}:8090"
done

if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://localhost:8090/" >/dev/null 2>&1 &
    disown 2>/dev/null || true
fi
exit 0
