"""Discover pairing addresses without changing network or firewall settings.

An ordinary Wi-Fi route does not prove another device can reach it (campus
and guest Wi-Fi can isolate clients). Offer the actual running Tailscale
interface as well, rather than sending every tablet to the internet route.
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

_LOCK = threading.Lock()
_CACHE = {'at': float('-inf'), 'value': None}
CACHE_SECONDS = 30


def _tailscale_executable():
    executable = shutil.which('tailscale')
    if executable:
        return executable
    if os.name == 'nt':
        candidate = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Tailscale/tailscale.exe'
        if candidate.is_file():
            return str(candidate)
    return None


def _read_tailscale():
    executable = _tailscale_executable()
    if not executable:
        return None
    try:
        result = subprocess.run([executable, 'status', '--json'], capture_output=True,
            text=True, encoding='utf-8', timeout=2, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        data = json.loads(result.stdout)
        if not isinstance(data, dict) or data.get('BackendState') != 'Running':
            return None
        addresses = data.get('TailscaleIPs') or []
        host = next((str(ipaddress.ip_address(ip)) for ip in addresses
                     if ipaddress.ip_address(ip).version == 4
                     and ipaddress.ip_address(ip) in ipaddress.ip_network('100.64.0.0/10')), None)
        if not host:
            return None
        # Only expose route availability, never peer identities or account data.
        online = any(isinstance(peer, dict) and peer.get('Online') is True
                     for peer in (data.get('Peer') or {}).values())
        return {'host': host, 'online_peer': online}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return None


def tailscale_address():
    with _LOCK:
        if time.monotonic() - _CACHE['at'] >= CACHE_SECONDS:
            _CACHE.update(at=time.monotonic(), value=_read_tailscale())
        return _CACHE['value']
