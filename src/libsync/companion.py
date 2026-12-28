"""One login session, one foreground SSH child. Keep offline playback alive across sleep."""

import os
import re
import signal
import subprocess
import tempfile
import threading
from pathlib import Path

from libsync.client import Client
from libsync.viewer import desktop


def supervise(server, host, stop):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.-]*", host):
        raise ValueError("Expected an SSH host alias")
    forward = f"127.0.0.1:{server.client.port}:127.0.0.1:8787"
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="libsync-") as temp:
        control = str(Path(temp) / "control")
        while not stop.is_set():
            cmd = [
                "ssh",
                "-NTM",
                "-S",
                control,
                "-o",
                "BatchMode=yes",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "ConnectTimeout=7",
                "-o",
                "ServerAliveInterval=10",
                "-o",
                "ServerAliveCountMax=2",
                "-o",
                "ControlPersist=no",
                "-L",
                forward,
                host,
            ]
            with subprocess.Popen(cmd, stdin=subprocess.DEVNULL) as child:
                try:
                    # Wait until our master has authenticated and bound the forward.
                    while child.poll() is None and not stop.is_set():
                        if not server.connected.is_set() and Path(control).is_socket():
                            result = subprocess.run(
                                ["ssh", "-S", control, "-O", "check", host],
                                capture_output=True,
                                timeout=4,
                                check=False,
                            )
                            if result.returncode == 0 and child.poll() is None:
                                server.connected.set()
                        stop.wait(1 if server.connected.is_set() else 0.15)
                except subprocess.TimeoutExpired:
                    pass
                finally:
                    server.connected.clear()
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
            # A network drop or force-quit may leave our private socket behind.
            Path(control).unlink(missing_ok=True)
            stop.wait(8)


def main():
    os.umask(0o077)
    client = Client(Path("workspace"), Path("token").read_text().strip())
    origin = Path("web-origin").read_text().strip()
    host = Path("host").read_text().strip()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    with desktop(client, origin, 8788) as server:
        server.connected.clear()
        server.timeout = 0.5
        thread = threading.Thread(target=supervise, args=(server, host, stop), daemon=True)
        thread.start()
        try:
            while not stop.is_set() and thread.is_alive():
                server.handle_request()
        finally:
            stop.set()
            thread.join(timeout=6)


if __name__ == "__main__":
    main()
