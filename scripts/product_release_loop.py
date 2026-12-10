"""Best-effort local scheduler: runs the product-release monitor every 90 minutes (on this VM only)."""
import subprocess, sys, time, datetime, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
LOG = ROOT / "state" / "loop.log"
while True:
    ts = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(LOG, "a") as fh:
        fh.write(f"\n=== run {ts} ===\n"); fh.flush()
        subprocess.run([sys.executable, "product_release_monitor.py", "--lane", "product_release", "--max-releases-per-run", "2"],
                       cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env={**__import__('os').environ, "PYTHONPATH": str(ROOT)})
    time.sleep(90 * 60)
