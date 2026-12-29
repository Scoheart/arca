"""Run the isolated Freehand benchmark as a temporary user launchd job.

The job is bootstrapped from a temporary plist and booted out after each run.
Use --process-type background or standard to compare launchd scheduling.
"""

import argparse
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid


def run_job(source, process_type, timeout):
    with tempfile.TemporaryDirectory(prefix="freehand-launchd-") as directory:
        root = Path(directory).resolve()
        label = "local.freehand-bench." + uuid.uuid4().hex
        domain = f"gui/{os.getuid()}"
        target = f"{domain}/{label}"
        status = root / "status"
        output = root / "output"
        plist = root / "job.plist"
        benchmark = Path(__file__).with_name("bench_freehand.py").resolve()
        # Write the exit status even if the benchmark raises. Never emit
        # exception text, which could contain local paths.
        runner = (
            "import runpy,sys,pathlib\n"
            "status=pathlib.Path(sys.argv[1]); script=sys.argv[2]\n"
            "sys.argv=[script,'--source',sys.argv[3],'--rounds','1','--priority','normal','--freehand',sys.argv[4]]\n"
            "try:\n runpy.run_path(script,run_name='__main__')\n"
            "except BaseException as e:\n status.write_text(type(e).__name__); sys.exit(1)\n"
            "else:\n status.write_text('ok')\n"
        )
        job = {
            "Label": label,
            "ProgramArguments": [
                "/usr/bin/env",
                "-i",
                f"HOME={root}",
                f"TMPDIR={root}",
                f"AGW_HOME={root / 'gateway'}",
                f"CODEX_HOME={root}",
                "PATH=/usr/bin:/bin:/opt/homebrew/bin:/usr/sbin:/sbin",
                "LANG=en_US.UTF-8",
                "PYTHONDONTWRITEBYTECODE=1",
                sys.executable,
                "-I",
                "-B",
                "-c",
                runner,
                str(status),
                str(benchmark),
                str(source),
                shutil.which("freehand") or "",
            ],
            "RunAtLoad": True,
            "ExitTimeOut": 15,
            "WorkingDirectory": str(root),
            "StandardOutPath": str(output),
            "StandardErrorPath": str(root / "error"),
        }
        if process_type == "background":
            job["ProcessType"] = "Background"
        plist.write_bytes(plistlib.dumps(job))
        start = time.monotonic()
        registered = False
        try:
            subprocess.run(
                ["/bin/launchctl", "bootstrap", domain, str(plist)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            registered = True
            while not status.exists():
                if time.monotonic() - start >= timeout:
                    return {"status": "timeout", "process_type": process_type}
                time.sleep(0.2)
            result = status.read_text()
            rows = []
            if result == "ok" and output.exists():
                for line in output.read_text().splitlines():
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
            return {
                "status": result,
                "process_type": process_type,
                "elapsed_s": round(time.monotonic() - start, 2),
                "rows": rows,
            }
        finally:
            # The unique label is created only for this invocation.
            cleanup = subprocess.run(
                ["/bin/launchctl", "bootout", target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            if registered and cleanup.returncode:
                raise RuntimeError("Could not remove the temporary launchd job")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument(
        "--process-type", choices=("background", "standard"), required=True
    )
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=210)
    args = parser.parse_args()
    if args.rounds < 1 or not 1 <= args.timeout <= 210:
        parser.error("rounds must be positive and timeout must be 1–210 seconds")

    def stop_on_term(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_term)
    for number in range(args.rounds):
        result = run_job(args.source.resolve(), args.process_type, args.timeout)
        print(json.dumps({"round": number + 1, **result}), flush=True)
        if result["status"] != "ok" or result.get("elapsed_s", 0) > 60:
            break


if __name__ == "__main__":
    main()
