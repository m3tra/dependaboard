import logging
import sys

import pytest

from dependaboard.logging_setup import LOG_FORMAT, RedactingFilter, configure_logging

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
QUIET_LOGGERS = ("httpx", "httpcore")


@pytest.fixture
def restore_logging(monkeypatch):
    root = logging.getLogger()
    levels = {
        name: logging.getLogger(name).level
        for name in ("", *UVICORN_LOGGERS, *QUIET_LOGGERS)
    }
    monkeypatch.setattr(root, "handlers", list(root.handlers))
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        monkeypatch.setattr(lg, "handlers", list(lg.handlers))
        monkeypatch.setattr(lg, "propagate", lg.propagate)
    yield
    # setLevel (not raw attribute) so the isEnabledFor cache is cleared.
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


def test_secret_redacted_in_message_and_args(caplog):
    flt = RedactingFilter()
    flt.add_secret("tok123")
    caplog.handler.addFilter(flt)
    try:
        logging.getLogger("t").warning("value %s", "tok123")
    finally:
        caplog.handler.removeFilter(flt)
    assert "***" in caplog.text
    assert "tok123" not in caplog.text


def test_secret_redacted_in_exception_text(caplog):
    flt = RedactingFilter()
    flt.add_secret("tok123")
    caplog.handler.addFilter(flt)
    try:
        try:
            raise ValueError("tok123")  # noqa: TRY301  # need a live exception context
        except ValueError:
            logging.getLogger("t").exception("boom")
    finally:
        caplog.handler.removeFilter(flt)
    assert "boom" in caplog.text
    assert "tok123" not in caplog.text
    assert "tok123" not in caplog.handler.format(caplog.records[-1])


def test_blank_secret_ignored(caplog):
    flt = RedactingFilter()
    flt.add_secret("  ")
    caplog.handler.addFilter(flt)
    try:
        logging.getLogger("t").warning("a  b")
    finally:
        caplog.handler.removeFilter(flt)
    assert "a  b" in caplog.text


def test_bad_format_args_do_not_raise(caplog):
    flt = RedactingFilter()
    caplog.handler.addFilter(flt)
    try:
        logging.getLogger("t").info("%d", "x")
    finally:
        caplog.handler.removeFilter(flt)


def test_secret_is_stripped_before_storing(caplog):
    flt = RedactingFilter()
    flt.add_secret(" tok ")
    caplog.handler.addFilter(flt)
    try:
        logging.getLogger("t").warning("value tok end")
    finally:
        caplog.handler.removeFilter(flt)
    assert "value *** end" in caplog.text


@pytest.mark.usefixtures("restore_logging")
def test_configure_logging_sets_level_and_single_handler():
    flt = configure_logging("DEBUG")
    root = logging.getLogger()
    assert isinstance(flt, RedactingFilter)
    assert len(root.handlers) == 1
    assert root.level == logging.DEBUG
    handler = root.handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stderr
    assert flt in handler.filters
    assert handler.formatter is not None
    assert handler.formatter._fmt == LOG_FORMAT
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        assert lg.handlers == []
        assert lg.propagate is True
    for name in QUIET_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING
