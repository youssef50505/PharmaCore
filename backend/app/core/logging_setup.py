"""Log format. Plain text by default; PHARMACORE_LOG_FORMAT=json gives one JSON object per line
(ts, level, logger, message, request_id, exception) for log shippers such as Loki, Datadog or CloudWatch."""
import json
import logging
import os
from datetime import datetime, timezone

from app.core.requestctx import current_request_id

TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        rid = current_request_id()
        if rid:
            data["request_id"] = rid
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


def log_format_name() -> str:
    return "json" if os.getenv("PHARMACORE_LOG_FORMAT", "text").strip().lower() == "json" else "text"


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if log_format_name() == "json" else logging.Formatter(TEXT_FORMAT))
    logging.basicConfig(level=os.getenv("PHARMACORE_LOG_LEVEL", "INFO").upper(), handlers=[handler])
