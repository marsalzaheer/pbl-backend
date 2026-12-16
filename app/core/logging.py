import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level, stream=sys.stdout,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S",
    )
    for noisy in ("apscheduler", "engineio", "socketio", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
