from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import threading

from backend.app.core.config import Settings

_RECENT_LOGS: deque[str] = deque(maxlen=500)
_LOG_LOCK = threading.Lock()


class _ColorConsoleFormatter(logging.Formatter):
    """Clean, readable console formatter with ANSI colors when attached to a TTY."""

    _COLORS = {
        logging.DEBUG: "\033[36m",
        logging.INFO: "\033[32m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[35m",
    }
    _RESET = "\033[0m"
    _DIM = "\033[90m"

    def __init__(self, use_color: bool):
        super().__init__(datefmt="%H:%M:%S")
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        ts = self.formatTime(record, self.datefmt)
        level = f"{record.levelname:<7}"
        logger_name = record.name.removeprefix("nexora.")
        msg = record.getMessage()
        if record.exc_info:
            msg = f"{msg}\n{self.formatException(record.exc_info)}"
        if self.use_color:
            color = self._COLORS.get(record.levelno, "")
            return f"{self._DIM}{ts}{self._RESET} {color}{level}{self._RESET} {self._DIM}{logger_name:<22}{self._RESET} | {msg}"
        return f"{ts} {level} {logger_name:<22} | {msg}"


class _RingBufferHandler(logging.Handler):
    """Stores recent formatted log lines in memory for the in-app Settings log viewer."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            formatted = self.format(record)
            with _LOG_LOCK:
                _RECENT_LOGS.append(formatted)
        except Exception:
            pass


def get_recent_logs(limit: int = 200) -> list[str]:
    """Return the most recent in-memory log lines safely across concurrent loggers."""
    if limit <= 0:
        return []
    with _LOG_LOCK:
        items = list(_RECENT_LOGS)
    return items[-limit:]


def setup_logging(settings: Settings) -> logging.Logger:
    """Configure structured logging with colorized console, ring-buffer, and rotating file sinks."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    file_format = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d) - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level)

    has_console = any(getattr(h, "_nexora_console", False) for h in root_logger.handlers)
    if not has_console:
        for existing in list(root_logger.handlers):
            if isinstance(existing, logging.StreamHandler) and not isinstance(existing, RotatingFileHandler):
                root_logger.removeHandler(existing)

        use_color = bool(
            getattr(sys.stdout, "isatty", lambda: False)()
            and (os.environ.get("WT_SESSION") or os.environ.get("ANSICON") or os.environ.get("TERM_PROGRAM"))
        )
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(log_level)
        console_handler.setFormatter(_ColorConsoleFormatter(use_color=use_color))
        console_handler._nexora_console = True  # type: ignore[attr-defined]
        root_logger.addHandler(console_handler)

    if not any(isinstance(h, _RingBufferHandler) for h in root_logger.handlers):
        ring_handler = _RingBufferHandler()
        ring_handler.setLevel(log_level)
        ring_handler.setFormatter(file_format)
        root_logger.addHandler(ring_handler)

    if not any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
        log_file = settings.get_log_file_path()
        try:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                filename=str(log_file),
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
            file_handler.setLevel(log_level)
            file_handler.setFormatter(file_format)
            root_logger.addHandler(file_handler)
        except OSError as e:
            root_logger.warning("Could not initialize file log handler at %s: %s", log_file, e)

    access_logger = logging.getLogger("uvicorn.access")
    access_logger.setLevel(logging.WARNING)
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True
    logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
    logging.getLogger("watchfiles").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    return logging.getLogger("nexora")
