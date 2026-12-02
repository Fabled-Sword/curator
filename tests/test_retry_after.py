"""parse_retry_after: the wait a server's Retry-After header asks for."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from backend.app.utils.retry_after import parse_retry_after


@pytest.mark.parametrize(("value", "seconds"), [
    ("120", 120.0),
    (" 7 ", 7.0),
    ("1.5", 1.5),
    ("0", 0.0),
    ("-5", 0.0),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),  # a date already past: no wait
])
def test_a_readable_header_gives_its_wait(value, seconds):
    assert parse_retry_after(value) == seconds


@pytest.mark.parametrize("value", [None, "", "   ", "soon", "nan", "inf", "Wed, 99 Foo"])
def test_a_missing_or_unreadable_header_gives_none(value):
    assert parse_retry_after(value) is None


def test_a_future_http_date_gives_the_seconds_until_it():
    when = datetime.now(UTC) + timedelta(minutes=10)
    waited = parse_retry_after(format_datetime(when, usegmt=True))
    assert 590 <= waited <= 600
