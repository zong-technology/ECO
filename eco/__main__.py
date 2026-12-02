import argparse
import errno
import logging
import os
import sys
import threading
import webbrowser
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler

import uvicorn
from dotenv import load_dotenv

from .api import create_app
from .store import data_directory


class InstanceInUse(Exception):
    pass


@contextmanager
def instance_lock(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Keep the file in place so all launchers always lock the same file.
    descriptor = os.open(directory / "eco.instance.lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            raise InstanceInUse from error
        yield


class DesktopServer(uvicorn.Server):
    """Open ECO only after its own loopback listener is ready."""

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if self.started and not self.should_exit:
            port = self.servers[0].sockets[0].getsockname()[1]
            address = f"http://127.0.0.1:{port}/"
            print(f"ECO: {address}  |  Ctrl+C to stop.", flush=True)
            threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()


def run_server(directory, background, open_browser=False):
    options = {}
    if background:
        logging.basicConfig(
            handlers=[RotatingFileHandler(
                directory / "eco-background.log", maxBytes=512 * 1024,
                backupCount=2, encoding="utf-8",
            )],
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        )
        logging.getLogger("httpx").setLevel(logging.WARNING)
        options["log_config"] = None

    try:
        port = int(os.getenv("ECO_PORT", "8000"))
        if not 0 <= port <= 65535:
            raise ValueError
    except ValueError:
        message = "ECO_PORT must be an integer from 0 to 65535."
        if background:
            logging.error(message)
        elif sys.stderr is not None:
            print(message, file=sys.stderr)
        return 1

    try:
        config = uvicorn.Config(
            create_app(directory), host="127.0.0.1", port=port,
            loop="asyncio", http="h11", ws="none", lifespan="on",
            access_log=False, proxy_headers=False, timeout_graceful_shutdown=5,
            **options,
        )
        server = DesktopServer(config) if open_browser else uvicorn.Server(config)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        if not server.started:
            return 1
    except Exception as error:
        if not background:
            raise
        logging.error("ECO startup failed (%s)", type(error).__name__)
        return 1
    return 0


def main(*, open_browser=False):
    parser = argparse.ArgumentParser(prog="ECO" if open_browser else "python -m eco")
    parser.add_argument("--background", action="store_true", help="Write status to a local rotating log")
    parser.add_argument("--no-browser", action="store_true", help="Run without opening a browser window")
    args = parser.parse_args()
    load_dotenv(".env")
    directory = data_directory()
    try:
        with instance_lock(directory):
            return run_server(directory, args.background, open_browser and not args.no_browser and not args.background)
    except InstanceInUse:
        if sys.stderr is not None:
            print("ECO is already running for this data directory.", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
