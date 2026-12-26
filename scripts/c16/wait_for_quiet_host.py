"""Returns once this laptop has been calm for --calm seconds (CPU below --limit %, enough free memory), or exits 1.
Usage: python scripts/c16/wait_for_quiet_host.py [--limit 30] [--free-mb 2000] [--calm 20] [--patience 2400]"""
import argparse
import sys
import time

import psutil

ap = argparse.ArgumentParser()
for name, value in (("limit", 30), ("free-mb", 2000), ("calm", 20), ("patience", 2400)):
    ap.add_argument(f"--{name}", type=float, default=value)
a = ap.parse_args()
start = calm_since = time.monotonic()
while time.monotonic() - start < a.patience:
    load, free = psutil.cpu_percent(4), psutil.virtual_memory().available / 2**20
    if load > a.limit or free < a.free_mb:
        calm_since = time.monotonic()
    elif time.monotonic() - calm_since >= a.calm:
        print(f"quiet after {time.monotonic() - start:.0f} s: CPU {load:.0f} %, {free:.0f} MB free", flush=True)
        sys.exit(0)
sys.exit("the host never became quiet")
