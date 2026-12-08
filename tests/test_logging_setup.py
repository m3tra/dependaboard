import logging

import pytest

from dependaboard.logging_setup import RedactingFilter, configure_logging

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    saved = {
        n: (
            logging.getLogger(n).handlers[:],
            logging.getLogger(n).propagate,
            logging.getLogger(n).level,
        )
        for n in UVICORN_LOGGERS
    }
    yield
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)
    for n, (handlers, propagate, level) in saved.items():
        lg = logging.getLogger(n)
        lg.handlers[:] = handlers
        lg.propagate = propagate
        lg.setLevel(level)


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
            raise ValueError("tok123")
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


@pytest.mark.usefixtures("restore_logging")
def test_configure_logging_sets_level_and_single_handler():
    flt = configure_logging("DEBUG")
    root = logging.getLogger()
    assert isinstance(flt, RedactingFilter)
    assert len(root.handlers) == 1
    assert root.level == logging.DEBUG
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        assert lg.handlers == []
        assert lg.propagate is True
