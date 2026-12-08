"""Logging setup with secret redaction."""

import base64
import logging
import sys
from urllib.parse import quote

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_MASK = "***"
_QUIET_LOGGERS = ("httpx", "httpcore")
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


class RedactingFormatter(logging.Formatter):
    """Mask registered secrets in the final log text, tracebacks included.

    Redacting at format time (not in a Filter) leaves the shared LogRecord
    untouched, so other handlers still see the original message and args.
    Encoded forms (URL-encoded, base64) of each secret are masked too.
    format() never raises: a record that cannot be formatted is replaced by a
    fixed line that carries no record content, so nothing can leak through it.
    """

    def __init__(self, fmt: str | None = None, datefmt: str | None = None) -> None:
        super().__init__(fmt, datefmt)
        self._secrets: set[str] = set()

    def add_secret(self, secret: str) -> None:
        stripped = secret.strip() if secret else ""
        if not stripped:
            return
        raw = stripped.encode()
        self._secrets.update(
            {
                stripped,
                quote(stripped, safe=""),
                base64.b64encode(raw).decode(),
                base64.urlsafe_b64encode(raw).decode(),
            }
        )
        # Padding is often stripped when a token is embedded in a header or URL.
        self._secrets.update(s.rstrip("=") for s in tuple(self._secrets))
        self._secrets.discard("")

    def _redact(self, text: str) -> str:
        # Longest first so a secret containing another is fully masked.
        for secret in sorted(self._secrets, key=len, reverse=True):
            text = text.replace(secret, _MASK)
        return text

    def format(self, record: logging.LogRecord) -> str:
        try:
            text = super().format(record)
        except Exception:  # noqa: BLE001  # logging here would recurse; fail safe instead
            text = (
                f"<unformattable log record: logger={record.name} "
                f"level={record.levelname}>"
            )
        return self._redact(text)


def configure_logging(level: str) -> RedactingFormatter:
    """Install a single redacting stderr handler on the root logger."""
    redactor = RedactingFormatter(LOG_FORMAT)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(redactor)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    for name in _UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    # httpx/httpcore log full URLs (with query strings) at INFO/DEBUG.
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    return redactor
