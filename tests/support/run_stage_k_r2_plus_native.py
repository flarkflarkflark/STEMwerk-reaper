"""Run the K-R2 queue in an isolated Linux REAPER with deterministic mock workers."""

from contextlib import contextmanager
import json
import os
import fcntl
from pathlib import Path
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import wave

HERE = Path(__file__).resolve()
SOURCE = Path(os.environ.get("STEMWERK_NATIVE_TEST_SOURCE", HERE.parents[2] / "scripts/reaper"))


def worker(input_path, job_dir, mode, run_id, job_id, run_dir_name):
    import soundfile

    input_path, root = Path(input_path).resolve(), Path(job_dir)
    audio, rate = soundfile.read(input_path)
    assert rate == 44100 and audio.shape[1] == 2
    run = root / (mode + "_fixture")
    out = run / "outputs"
    out.mkdir(parents=True)
    keys = ("vocals", "instrumental") if mode == "vocals_hq" else ("dry_vocal", "vocal_reverb", "instrumental")
    outputs = {key: str(out / (key + ".wav")) for key in keys}
    for path in outputs.values():
        soundfile.write(path, audio / len(keys), rate, subtype="FLOAT")
    (run / (mode + "_source_metadata.json")).write_text(json.dumps({
        "schema": 1, "run_id": run_id, "job_id": job_id,
        "source": {"path": str(input_path), "frames": len(audio), "samplerate": rate, "channels": 2},
        "engine_output": {"format": "WAV", "subtype": "FLOAT", "frames": len(audio), "samplerate": rate, "channels": 2},
    }))
    (root / "worker_context.json").write_text(json.dumps({
        "schema": 1, "run_id": run_id, "job_id": job_id, "run_dir_name": run_dir_name,
    }))
    (root / "stdout.txt").write_text(json.dumps(outputs) + "\n")
    stage_lines = ""
    if mode == "vocal_dereverb":
        stage_lines = "vocal_dereverb_stage1_runtime=cpu\nvocal_dereverb_stage2_runtime=cpu\n"
    (root / "separation_log.txt").write_text("backend_runtime=cpu\nselected_device=cpu\n" + stage_lines)


@contextmanager
def isolated_display(log):
    lock_dir = Path(tempfile.gettempdir()) / f"stemwerk-k-r2-xvfb-{os.getuid()}"
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    for number in range(240, 290):
        with (lock_dir / str(number)).open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            socket = Path(f"/tmp/.X11-unix/X{number}")
            server_lock = Path(f"/tmp/.X{number}-lock")
            if socket.exists() or server_lock.exists():
                continue
            process = subprocess.Popen(
                ["Xvfb", f":{number}", "-screen", "0", "1280x900x24",
                 "-nolisten", "tcp", "-extension", "GLX"], stdout=log, stderr=log,
            )
            try:
                for _ in range(100):
                    if socket.exists() and server_lock.exists() and server_lock.read_text().strip() == str(process.pid):
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError("Xvfb did not start")
                yield f":{number}"
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=5)
            return
    raise RuntimeError("No unused private Xvfb display")


def native():
    with tempfile.TemporaryDirectory(prefix="stemwerk-k-r2-native-") as temp:
        root = Path(temp)
        for name in ("home", "config", "cache", "data", "state", "run", "tmp", "profile", "plugins"):
            (root / name).mkdir(mode=0o700)
        profile = root / "profile"
        src = profile / "Scripts" / "STEMwerk-reaper"
        shutil.copytree(SOURCE, src, ignore=shutil.ignore_patterns("__pycache__"))
        validator = src / "_internal/stemwerk_wav_validation.py"
        validator.write_text(validator.read_text().replace(
            'if __name__ == "__main__":',
            """if __name__ == "__main__" and __import__("sys").argv[1] == "--plus-preimport":
    import sys
    import time
    delay = Path(sys.argv[3]) / "test_validator_delay"
    if delay.is_file():
        (delay.parent / "test_validator_started").touch()
        time.sleep(float(delay.read_text()))
        (delay.parent / "test_validator_finished").touch()

if __name__ == "__main__":""",
        ))
        for number in (1, 2):
            with wave.open(str(root / f"fixture{number}.wav"), "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
                out.writeframes(struct.pack("<hh", 1234, -1234) * (4410 * number))
        shutil.copy2(HERE.with_name("stage_k_r2_plus_native.lua"), root / "probe.lua")
        config = profile / "reaper.ini"
        config.write_text("[REAPER]\nnewprojdo=0\nverchk=0\naudioconfig=6\n")
        env = {
            "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(root / "home"),
            "PULSE_SERVER": "unix:/nonexistent", "TMPDIR": str(root / "tmp"),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            "KR2_TEST_ROOT": str(root), "KR2_SOURCE": str(src), "KR2_PYTHON": sys.executable,
            "KR2_MOCK": str(HERE),
        }
        for key, name in (("CONFIG", "config"), ("CACHE", "cache"), ("DATA", "data"), ("STATE", "state")):
            env[f"XDG_{key}_HOME"] = str(root / name)
        env["XDG_RUNTIME_DIR"] = str(root / "run")
        for key in ("CLAP_PATH", "LV2_PATH", "LADSPA_PATH", "VST_PATH", "VST3_PATH"):
            env[key] = str(root / "plugins")
        executable = Path(shutil.which("reaper")).resolve()
        shutil.copytree(executable.parent, root / "host")
        cmd = [
            "unshare", "-rn", "-m", "sh", "-c",
            'mount --bind /var/empty /dev/snd && { [ ! -d /usr/lib/lv2 ] || mount --bind /var/empty /usr/lib/lv2; } && exec "$@"',
            "sh", str(root / "host" / executable.name), "-newinst", "-nosplash", "-cfgfile",
            str(config), "-splashlog", str(root / "splash.log"), "-new", str(root / "probe.lua"),
        ]
        with (root / "host.log").open("w") as log, isolated_display(log) as display:
            env["DISPLAY"] = display
            proc = subprocess.Popen(cmd, env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True)
            try:
                receipt = root / "result.txt"
                deadline = time.monotonic() + 70
                result = ""
                while time.monotonic() < deadline and proc.poll() is None:
                    result = receipt.read_text() if receipt.exists() else ""
                    if result.endswith(("PASS native REAPER\n", "FAIL native REAPER\n")):
                        break
                    time.sleep(0.05)
                print(result, end="")
                if not result.endswith("PASS native REAPER\n"):
                    print((root / "host.log").read_text(), end="")
                    print("exit", proc.poll())
                    for path in (root / "splash.log", Path(f"/proc/{proc.pid}/wchan")):
                        if path.exists():
                            print(path.name, path.read_text(errors="replace")[-1600:])
                    windows = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "."],
                                             env=env, capture_output=True, text=True)
                    for window in windows.stdout.splitlines():
                        title = subprocess.run(["xdotool", "getwindowname", window],
                                               env=env, capture_output=True, text=True).stdout.strip()
                        print("visible window", title.split(" - Registered to", 1)[0])
                    raise SystemExit(1)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=4)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(*sys.argv[1:])
    else:
        native()
