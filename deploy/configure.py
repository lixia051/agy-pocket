import json
import re
import subprocess
import sys
from pathlib import Path


NGINX_CONFIG = """
server {
    listen 127.0.0.1:18080;
    server_name localhost;
    access_log off;
    if ($http_tailscale_user_login != "@LOGIN@") { return 403; }

    location = /__agy_pocket/connect {
        absolute_redirect off;
        add_header Cache-Control "no-store" always;
        return 302 /pocket/;
    }

    location = / {
        absolute_redirect off;
        add_header Cache-Control "no-store" always;
        return 302 /pocket/;
    }

    location /pocket/ {
        proxy_pass http://unix:/run/agy-pocket/http.sock:;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header Origin $http_origin;
        proxy_set_header Tailscale-User-Login "";
        proxy_set_header Tailscale-User-Name "";
        proxy_set_header Tailscale-User-Profile-Pic "";
        client_max_body_size 144k;
        proxy_connect_timeout 3s;
        proxy_read_timeout 15s;
    }

    location / { return 404; }
}
"""


def main():
    status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
    if status.get("BackendState") != "Running":
        raise SystemExit("Sign in to Tailscale on this host before installing AGY Pocket.")
    node = status["Self"]
    name = node["DNSName"].rstrip(".").lower()
    if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.){2,}ts\.net", name):
        raise SystemExit("Enable MagicDNS before installing AGY Pocket.")
    owner = status.get("User", {}).get(str(node.get("UserID")), {}).get("LoginName", "")
    login = sys.argv[1] if len(sys.argv) == 2 else owner
    if not re.fullmatch(r"[a-zA-Z0-9._+@-]{1,254}", login):
        raise SystemExit("Pass the Tailscale user login as the second install.sh argument.")

    config = Path("/etc/nginx/conf.d/agy-pocket.conf")
    previous = config.read_bytes() if config.exists() else None
    config.write_text(NGINX_CONFIG.replace("@LOGIN@", login), encoding="utf-8")
    try:
        subprocess.run(["nginx", "-t"], check=True)
    except subprocess.CalledProcessError:
        if previous is None:
            config.unlink()
        else:
            config.write_bytes(previous)
        raise
    origin = f"https://{name}:18443"
    environment = Path("/etc/agy-pocket/environment")
    environment.write_text(f"AGY_POCKET_ORIGIN={origin}\n", encoding="utf-8")
    environment.chmod(0o600)
    print(f"AGY Pocket URL: {origin}")


if __name__ == "__main__":
    main()
