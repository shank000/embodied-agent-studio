"""Only fixed Squid and its private Unix listener run in this network namespace."""
from pathlib import Path
import subprocess
import time

Path('/workspace/private/egress').mkdir(exist_ok=True)
Path('/workspace/private/egress/proxy.sock').unlink(missing_ok=True)
dns = subprocess.Popen(['/usr/sbin/dnscrypt-proxy', '-config', '/etc/tieract/dnscrypt-proxy.toml'])
squid = subprocess.Popen(['/usr/sbin/squid', '-N', '-f', '/etc/squid/tieract.conf'])
relay = subprocess.Popen(['/usr/bin/socat', 'UNIX-LISTEN:/workspace/private/egress/proxy.sock,fork,mode=0666',
                          'TCP4:127.0.0.1:3128'])
backend = subprocess.Popen(['/usr/bin/socat', 'TCP4-LISTEN:8080,reuseaddr,fork',
                            'UNIX-CONNECT:/workspace/private/run/backend.sock'])
try:
    while dns.poll() is None and squid.poll() is None and relay.poll() is None and backend.poll() is None:
        time.sleep(.5)
    raise SystemExit(dns.returncode or squid.returncode or relay.returncode or backend.returncode or 1)
finally:
    for child in (dns, squid, relay, backend):
        if child.poll() is None: child.terminate()
    for child in (dns, squid, relay, backend): child.wait(timeout=5)
