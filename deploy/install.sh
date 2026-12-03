#!/usr/bin/env bash
set -euo pipefail

if (( EUID != 0 || $# < 1 || $# > 2 )) || [[ "$1" != /* || ! -f "$1" || ! -x "$1" ]]; then
    echo 'Usage: sudo bash deploy/install.sh /absolute/path/to/agy [tailscale-login]' >&2
    exit 1
fi

for program in python3 nginx tailscale systemctl; do
    command -v "$program" >/dev/null
done

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
app_dir=/opt/agy-pocket
state_dir=/var/lib/agy-pocket

if ! id agy-pocket >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$state_dir/profile" --shell /usr/sbin/nologin agy-pocket
fi

install -d -m 0755 "$app_dir/bin" "$app_dir/server/www"
install -d -m 0750 -o root -g agy-pocket "$state_dir"
install -d -m 0700 -o agy-pocket -g agy-pocket "$state_dir/profile" "$state_dir/workspace" "$state_dir/data"
install -d -m 0700 /etc/agy-pocket
if [[ ! "$1" -ef "$app_dir/bin/agy" ]]; then
    install -m 0755 -- "$1" "$app_dir/bin/agy"
fi
install -m 0644 -- "$source_dir/server/server.py" "$app_dir/server/server.py"
for asset in index.html chat.css chat.js hero.webp; do
    install -m 0644 -- "$source_dir/server/www/$asset" "$app_dir/server/www/$asset"
done
python3 "$source_dir/deploy/configure.py" "${@:2}"
install -m 0644 -- "$source_dir/deploy/agy-pocket.service" /etc/systemd/system/agy-pocket.service
systemctl daemon-reload
systemctl enable --now nginx
systemctl reload nginx
systemctl enable agy-pocket.service
systemctl restart agy-pocket.service
