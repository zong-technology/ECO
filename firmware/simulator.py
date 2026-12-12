"""Local display bench. No device access, audio, images or external providers."""
import argparse
import json
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
LABELS = {
    "boot": "开机", "idle": "待机", "listening": "聆听", "thinking": "思考",
    "speaking": "回答", "happy": "开心", "puzzled": "疑惑", "vision": "视觉识别",
    "sleep": "休眠", "offline": "离线", "low_battery": "低电量", "fault": "异常",
    "mic_muted": "麦克风关闭", "camera_off": "摄像头关闭",
}


@contextmanager
def simulator():
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / "eyes.exe"
        subprocess.run(["g++", "-std=c++11", "-Wall", "-Wextra", "-Werror",
                        str(HERE / "simulator.cpp"), "-o", str(binary)], check=True)
        with subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="ascii") as process:
            def tick(now, record=None):
                if record is not None and "\n" in record:
                    raise ValueError("one record per tick")
                payload = "" if record is None else " " + record
                process.stdin.write(f"{now & 0xffffffff}{payload}\n")
                process.stdin.flush()
                accepted, state, *geometry = process.stdout.readline().split()
                return accepted == "1", state, [int(n) for n in geometry]

            yield tick


def runtime_state(client):
    try:
        response = client.get("/api/device/v1/display", headers={"X-ECO-Request": "1"})
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        return "offline"
    if (isinstance(data, dict) and type(data.get("version")) is int and data["version"] == 1
            and data.get("state") in ("idle", "thinking")):
        return data["state"]
    return "offline"


def live(tick, port):
    started = time.monotonic()
    previous = None
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                      timeout=0.8, follow_redirects=False) as client:
        for seq in range(1, 2**32):
            state = runtime_state(client)
            now = int((time.monotonic() - started) * 1000)
            ok, name, geometry = tick(now, f"E1 {seq} {state}")
            if not ok or name != state:
                raise RuntimeError("display state rejected")
            if name != previous:
                print("F1", name, *geometry, flush=True)
                previous = name
            time.sleep(0.5)


def preview(tick, output):
    samples = {}
    for seq, (state, label) in enumerate(LABELS.items(), start=1):
        frames = []
        for step in range(24):
            line = f"E1 {seq} {state}" if not step else None
            accepted, actual, geometry = tick((seq - 1) * 2400 + step * 100, line)
            if actual != state or accepted != (step == 0):
                raise RuntimeError(f"display state rejected: {state}")
            frames.append(geometry)
        samples[state] = [label, frames]
    template = (HERE / "preview.html").read_text(encoding="utf-8")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(template.replace("/*FRAMES*/", json.dumps(samples)), encoding="utf-8")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    mode = args.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=int, metavar="PORT", help="watch an ECO loopback instance")
    mode.add_argument("--preview", action="store_true", help="render standalone HTML samples")
    options = args.parse_args()
    if options.live is not None and not 1 <= options.live <= 65535:
        args.error("expected port 1..65535")
    with simulator() as display:
        if options.preview:
            destination = Path("artifacts/eco-eyes.html")
            preview(display, destination)
            print(destination.resolve())
        else:
            try:
                live(display, options.live)
            except KeyboardInterrupt:
                pass
