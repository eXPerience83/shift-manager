"""Trust a single approved HTTP proxy peer for HTTPS scheme detection."""

import os
from ipaddress import ip_address

proxy_peer = os.environ.get("SHIFT_MANAGER_TRUSTED_PROXY", "")
forwarded_allow_ips = str(ip_address(proxy_peer)) if proxy_peer else ""
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
forwarder_headers = ""
