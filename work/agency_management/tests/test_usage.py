from studio import usage


def test_usage_without_unix_resource_module(monkeypatch):
    monkeypatch.setattr(usage, 'resource', None)
    monkeypatch.setattr(usage.time, 'process_time', lambda: 12.34)
    assert usage.usage() == {'cpu_seconds': 12.3, 'peak_rss_mb': None}
