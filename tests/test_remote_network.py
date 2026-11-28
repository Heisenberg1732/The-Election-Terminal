import json
import subprocess
from types import SimpleNamespace

import pytest

from app.services import remote_network as network


@pytest.fixture(autouse=True)
def reset_discovery(monkeypatch):
    monkeypatch.setattr(network, '_CACHE', {'at': float('-inf'), 'value': None})
    monkeypatch.setattr(network, '_tailscale_executable', lambda: 'tailscale')


def test_discovers_only_actual_vpn_address_and_caches_success(monkeypatch):
    calls=[]
    def run(args, **kwargs):
        calls.append(args)
        assert kwargs['timeout'] == 2 and 'shell' not in kwargs
        return SimpleNamespace(stdout=json.dumps(dict(BackendState='Running',TailscaleIPs=['100.95.240.12','fd7a::1'],
            Peer={'device': dict(Online=True,HostName='private name',UserID=123)})))
    monkeypatch.setattr(network.subprocess,'run',run)
    assert network.tailscale_address()=={'host':'100.95.240.12','online_peer':True}
    assert network.tailscale_address()=={'host':'100.95.240.12','online_peer':True}
    assert len(calls)==1 and calls[0]==['tailscale','status','--json']


@pytest.mark.parametrize('data',[
    {'BackendState':'NeedsLogin','TailscaleIPs':['100.95.240.12']},
    {'BackendState':'Running','TailscaleIPs':['192.168.1.5']},
    {'BackendState':'Running','TailscaleIPs':['not an address']},
    [],
])
def test_unavailable_or_invalid_vpn_never_replaces_lan(monkeypatch,data):
    monkeypatch.setattr(network.subprocess,'run',lambda *a,**k:SimpleNamespace(stdout=json.dumps(data)))
    assert network.tailscale_address() is None


def test_missing_cli_and_timeout_are_nonfatal_and_negative_cached(monkeypatch):
    monkeypatch.setattr(network,'_tailscale_executable',lambda:None)
    assert network.tailscale_address() is None
    monkeypatch.setattr(network,'_CACHE',{'at':float('-inf'),'value':None})
    monkeypatch.setattr(network,'_tailscale_executable',lambda:'tailscale')
    calls=[]
    def timeout(*args,**kwargs):
        calls.append(1)
        raise subprocess.TimeoutExpired('tailscale',2)
    monkeypatch.setattr(network.subprocess,'run',timeout)
    assert network.tailscale_address() is None
    assert network.tailscale_address() is None and len(calls)==1
