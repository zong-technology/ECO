import argparse
import errno
import logging
import os
import sys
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


def run_server(directory, background):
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
        uvicorn.run(
            create_app(directory), host="127.0.0.1", port=port,
            access_log=False, proxy_headers=False, timeout_graceful_shutdown=5,
            **options,
        )
    except Exception as error:
        if not background:
            raise
        logging.error("ECO startup failed (%s)", type(error).__name__)
        return 1
    return 0


def main():
    parser = argparse.ArgumentParser(prog="python -m eco")
    parser.add_argument("--background", action="store_true", help="Write status to a local rotating log")
    args = parser.parse_args()
    load_dotenv(".env")
    directory = data_directory()
    try:
        with instance_lock(directory):
            return run_server(directory, args.background)
    except InstanceInUse:
        if sys.stderr is not None:
            print("ECO is already running for this data directory.", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
