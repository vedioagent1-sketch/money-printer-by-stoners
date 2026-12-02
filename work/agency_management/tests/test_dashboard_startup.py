import subprocess
import sys
from pathlib import Path


def test_request_modules_loaded_before_dashboard_serves():
    agency = Path(__file__).resolve().parents[1]
    check = """import sys
import dashboard
for name in ('channel_rules', 'onboarding.web', 'onboarding.service', 'studio.config'):
    assert name in sys.modules, name
"""
    subprocess.run([sys.executable, '-B', '-c', check], cwd=agency, check=True, timeout=20)
