"""Run checks in isolated temporary workspaces. Add --browser for both Chromium modes."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def run(browser):
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as tmp:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("PAYOUT_", "RENDER", "AWS_", "QBO_", "STRIPE_"))
        }
        env.update(
            PAYOUT_DB=str(Path(tmp) / "checks.db"),
            AWS_EC2_METADATA_DISABLED="true",
            AWS_DEFAULT_REGION="us-east-1",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            PAYOUT_DEMO_ONLY="0",
        )
        if os.getenv("PAYOUT_BROWSER"):
            env["PAYOUT_BROWSER"] = os.getenv("PAYOUT_BROWSER")

        def check(*args):
            subprocess.run([sys.executable, *args], check=True, env=env, cwd=root)

        check("-m", "pip", "check")
        check("-m", "unittest", "discover", "-s", "tests")
        check("evaluate.py")
        check("check_mcp.py")
        if browser:
            for mode in ("0", "1"):
                env["PAYOUT_DEMO_ONLY"] = mode
                check("browser_check.py")
    print("PayoutLens verification passed.")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--browser", action="store_true")
    run(args.parse_args().browser)
