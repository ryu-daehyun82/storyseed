import logging
import sys
import json
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    """Structured JSON formatter for stdout logging."""

    # Standard logging attributes to exclude from extra fields
    _STANDARD_ATTRIBUTES = {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
    }

    def format(self, record: logging.LogRecord) -> str:
        """Format log record as JSON.

        Args:
            record: LogRecord instance.

        Returns:
            JSON string with time, level, logger, message, and extra fields.
        """
        # Base fields
        log_dict = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        # Add exception info if present
        if record.exc_info:
            log_dict["exc_info"] = self.formatException(record.exc_info)

        # Extract extra fields from record.__dict__
        for key, value in record.__dict__.items():
            if key not in self._STANDARD_ATTRIBUTES:
                log_dict[key] = value

        return json.dumps(log_dict, ensure_ascii=False)


def setup_logging(level: int = logging.INFO) -> None:
    """Set up structured JSON logging to stdout.

    Idempotent: guards against duplicate handlers on repeated calls.
    Does not modify uvicorn or uvicorn.access loggers.

    Args:
        level: Logging level (default: logging.INFO).
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Check if JsonFormatter handler already attached
    for handler in root_logger.handlers:
        if isinstance(handler.formatter, JsonFormatter):
            # Already configured, skip
            return

    # Add new handler with JsonFormatter
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root_logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Get a logger instance by name.

    Args:
        name: Logger name (typically __name__).

    Returns:
        Logger instance.
    """
    return logging.getLogger(name)
