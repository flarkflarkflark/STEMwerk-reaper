import json
from pathlib import Path
import runpy
import sys


def main():
    print(f"python_optimize={sys.flags.optimize}", file=sys.stderr)
    if len(sys.argv) < 2:
        return 2
    helper = str(Path(sys.argv[1]).resolve())
    args = sys.argv[2:]
    if sys.flags.optimize:
        result_path = None
        if "--result-json" in args:
            index = args.index("--result-json")
            if index + 1 < len(args):
                result_path = Path(args[index + 1])
        payload = {
            "ok": False,
            "error_reason": "drumsep_python_optimized",
            "error_stage": "stage2_runtime",
            "message": "DrumSep requires an unoptimized Python runtime. Run Setup/Repair.",
            "python_optimize": sys.flags.optimize,
        }
        if result_path is not None:
            result_path.parent.mkdir(parents=True, exist_ok=True)
            result_path.write_text(json.dumps(payload), encoding="utf-8")
        return 1
    sys.argv = [helper, *args]
    runpy.run_path(helper, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
