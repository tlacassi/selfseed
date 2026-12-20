"""Starts qBittorrent and the panel, and stops both cleanly."""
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
os.wait()  # if either one stops, stop everything and let Docker restart
stop()
for child in children:
    child.wait()
