"""Accept forwarded HTTPS only through the optional permissioned Unix socket."""

import os

bind = ["0.0.0.0:8000"]
if os.environ.get("SHIFT_MANAGER_USE_PROXY_SOCKET") == "1":
    bind.append("unix:/run/shift-manager-proxy/app.sock")

# Gunicorn accepts forwarding natively on Unix sockets. Trust no TCP peer.
forwarded_allow_ips = ""
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
forwarder_headers = ""
umask = 0o007
