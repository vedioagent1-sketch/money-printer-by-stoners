"""Host-independent readings for small contained integration renders, never production policy overrides."""
import pytest


@pytest.fixture
def render_host(monkeypatch):
    from studio.scene91 import hma, parallel, supervisor
    monkeypatch.setattr(supervisor, 'package_temp', lambda: 50.0)
    monkeypatch.setattr(supervisor, 'fresh_package_temp', lambda: 50.0)
    monkeypatch.setattr(hma, 'fresh_package_temp', lambda: 50.0)
    monkeypatch.setattr(parallel, '_host_available', lambda: 64 * 1024**3)
