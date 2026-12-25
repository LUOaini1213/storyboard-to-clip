"""Start everything with one command, then open http://127.0.0.1:8100

    python run.py                 local image model if it is installed, else the stand-in
    python run.py --stand-in      plain cards in place of pictures: quick, needs no model
    python run.py --faults data/faults_ideas.json      with practice faults switched on

Ctrl+C stops both programs. Start again and the queue carries on.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stand-in", action="store_true")
    p.add_argument("--faults", default="")
    p.add_argument("--port", type=int, default=8100)
    p.add_argument("--work", default=str(ROOT / "work" / "app"))
    a = p.parse_args()
    has_model = (ROOT / "models" / "lcm-dreamshaper-v7-int8-ov" / "unet" / "openvino_model.bin").exists()
    backend = "stand-in" if a.stand_in or not has_model else "local-image-model"
    picture_port = a.port + 1
    env = dict(os.environ, S2C_WORK_DIR=a.work, S2C_PICTURE_URL=f"http://127.0.0.1:{picture_port}", S2C_FAULTS=a.faults)
    service = [sys.executable, "-m", "picture_service.main", "--backend", backend, "--port", str(picture_port),
               "--folder", str(Path(a.work) / "picture_service"), "--faults", a.faults]
    if backend == "stand-in":
        service += ["--stand-in-seconds", "2"]
    print(f"Pictures: {backend}. Money is simulated. Open http://127.0.0.1:{a.port}")
    programs = [subprocess.Popen(service, cwd=ROOT, env=env),
                subprocess.Popen([sys.executable, "-m", "app.main", "--port", str(a.port)], cwd=ROOT, env=env)]
    try:
        while all(x.poll() is None for x in programs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for x in programs:
            x.terminate()


if __name__ == "__main__":
    main()
