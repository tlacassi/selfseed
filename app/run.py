"""Lance qBittorrent et le panneau, et arrête proprement les deux."""
import os
import signal
import subprocess
import sys

children = [
    subprocess.Popen(["qbittorrent-nox", "--profile=" + os.environ["QBIT_PROFILE"]]),
    subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "app.py")]),
]


def stop(*_):
    for child in children:
        child.terminate()


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
os.wait()  # si l'un des deux s'arrête, on arrête tout et Docker relance
stop()
for child in children:
    child.wait()
