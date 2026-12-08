import base64
import logging
import sys
from urllib.parse import quote

import pytest

from dependaboard.logging_setup import LOG_FORMAT, RedactingFormatter, configure_logging

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
QUIET_LOGGERS = ("httpx", "httpcore")


def make_record(
    msg: object = "m",
    args: tuple[object, ...] | None = None,
    exc: BaseException | None = None,
    sinfo: str = "",
) -> logging.LogRecord:
    exc_info = (type(exc), exc, exc.__traceback__) if exc else None
    return logging.LogRecord(
        "t", logging.WARNING, __file__, 1, msg, args, exc_info, sinfo=sinfo or None
    )


def formatter(*secrets: str) -> RedactingFormatter:
    fmt = RedactingFormatter("%(message)s")
    for secret in secrets:
        fmt.add_secret(secret)
    return fmt


def test_secret_redacted_in_message_and_args():
    out = formatter("tok123").format(make_record("value %s", ("tok123",)))
    assert out == "value ***"


def test_secret_redacted_in_exception_text():
    try:
        raise ValueError("tok123")  # noqa: TRY301  # need a live exception context
    except ValueError as err:
        record = make_record("boom", exc=err)
    out = formatter("tok123").format(record)
    assert "boom" in out
    assert "ValueError" in out
    assert "tok123" not in out


def test_secret_redacted_in_stack_info():
    record = make_record("m", sinfo="frame with tok123")
    assert "tok123" not in formatter("tok123").format(record)


def test_record_is_not_mutated():
    record = make_record("value %s", ("tok123",))
    formatter("tok123").format(record)
    assert record.msg == "value %s"
    assert record.args == ("tok123",)
    assert record.exc_text is None


def test_other_handlers_still_see_original_args():
    record = make_record("value %s", ("tok123",))
    formatter("tok123").format(record)
    assert logging.Formatter("%(message)s").format(record) == "value tok123"


def test_blank_secret_ignored():
    assert formatter("  ", "").format(make_record("a  b")) == "a  b"


def test_secret_is_stripped_before_storing():
    assert formatter(" tok ").format(make_record("value tok end")) == "value *** end"


def test_longest_secret_masked_first():
    assert formatter("abc", "abcdef").format(make_record("x abcdef y")) == "x *** y"


SECRET = "ghp_Ab12/+Cd34 ef"


@pytest.mark.parametrize(
    "encoded",
    [
        quote(SECRET, safe=""),
        base64.b64encode(SECRET.encode()).decode(),
        base64.b64encode(SECRET.encode()).decode().rstrip("="),
        base64.urlsafe_b64encode(SECRET.encode()).decode(),
        base64.urlsafe_b64encode(SECRET.encode()).decode().rstrip("="),
    ],
)
def test_encoded_forms_are_redacted(encoded):
    assert encoded != SECRET
    out = formatter(SECRET).format(make_record(f"header {encoded} end"))
    assert encoded not in out
    assert out == "header *** end"


def test_bad_format_args_do_not_raise_or_leak():
    out = formatter("tok123").format(make_record("%d tok123", ("x",)))
    assert "tok123" not in out
    assert "logger=t" in out  # the line stays useful


def test_unprintable_message_does_not_raise():
    class Bad:
        def __str__(self) -> str:
            raise RuntimeError

    out = formatter("tok123").format(make_record(Bad()))
    assert "tok123" not in out


def test_unformattable_exception_does_not_raise_or_leak():
    class BadExc(Exception):
        def __str__(self) -> str:
            raise RuntimeError

    try:
        raise BadExc  # noqa: TRY301
    except BadExc as err:
        record = make_record("boom tok123", exc=err)
    out = formatter("tok123").format(record)
    assert "tok123" not in out


def test_works_through_a_real_handler(caplog):
    caplog.handler.setFormatter(formatter("tok123"))
    logging.getLogger("t").warning("value %s", "tok123")
    assert "value ***" in caplog.text
    assert "tok123" not in caplog.text


def test_configure_logging_sets_level_and_single_handler():
    fmt = configure_logging("DEBUG")
    root = logging.getLogger()
    assert isinstance(fmt, RedactingFormatter)
    assert len(root.handlers) == 1
    assert root.level == logging.DEBUG
    handler = root.handlers[0]
    assert isinstance(handler, logging.StreamHandler)
    assert handler.stream is sys.stderr
    assert handler.formatter is fmt
    assert fmt._fmt == LOG_FORMAT
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        assert lg.handlers == []
        assert lg.propagate is True
    for name in QUIET_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING
