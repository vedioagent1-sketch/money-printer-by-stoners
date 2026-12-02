"""Process resource measurements where the operating system exposes them."""
import sys
import time

try:
    import resource
except ImportError:  # Windows
    resource = None


def usage() -> dict[str, float | None]:
    """Use process and child totals on Unix, process CPU alone on Windows."""
    if resource is None:
        return {'cpu_seconds': round(time.process_time(), 1), 'peak_rss_mb': None}
    own = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    units_per_mb = 1024 ** 2 if sys.platform == 'darwin' else 1024
    return {
        'cpu_seconds': round(own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime, 1),
        'peak_rss_mb': round(max(own.ru_maxrss, children.ru_maxrss) / units_per_mb, 1),
    }
