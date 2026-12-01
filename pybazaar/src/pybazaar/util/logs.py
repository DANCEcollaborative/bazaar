"""Logging setup.

The Java ``Logger`` writes ``logs/<name>_<timestamp>-log.xml``. For now the
Python port uses the standard library and writes plain-text
``logs/<name>_<timestamp>.log`` plus stderr. The Java log levels map to
``logging`` levels via ``LEVELS``.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

# Java Logger level names -> logging levels
LEVELS = {
    "LOW": logging.DEBUG,
    "NORMAL": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "FATAL": logging.CRITICAL,
}

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(name: str, log_dir: Optional[str] = "logs", level: int = logging.INFO) -> Optional[Path]:
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(stream)
    path = None
    if log_dir:
        d = Path(log_dir)
        d.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name)
        path = d / f"{safe}_{time.strftime('%Y-%m-%d-%H-%M-%S')}.log"
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(fh)
    # socketio/engineio are chatty at INFO
    logging.getLogger("socketio").setLevel(logging.WARNING)
    logging.getLogger("engineio").setLevel(logging.WARNING)
    return path
