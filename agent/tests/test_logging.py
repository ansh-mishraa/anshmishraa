from __future__ import annotations

import logging
from io import StringIO

from app.logging_config import SecretRedactingFilter, configure_logging
from app.paths import get_path_layout
from app.settings import get_settings


def test_secrets_redacted_in_log_output() -> None:
    settings = get_settings()
    configure_logging(settings)
    secret = settings.anthropic_api_key.get_secret_value()
    token = settings.api_token.get_secret_value()
    assert secret, "expected test anthropic key"
    assert token, "expected test api token"

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SecretRedactingFilter(settings.secret_values()))
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("app.redact_test")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.info("key=%s token=%s", secret, token)

    text = stream.getvalue()
    assert secret not in text
    assert token not in text
    assert "***" in text


def test_configure_logging_writes_redacted_file() -> None:
    settings = get_settings()
    configure_logging(settings)
    secret = settings.api_token.get_secret_value()
    assert secret, "expected test api token"
    logging.getLogger("app").info("token-in-file %s", secret)
    for handler in logging.getLogger().handlers:
        handler.flush()

    content = (get_path_layout(settings).logs / "app.log").read_text(encoding="utf-8")
    assert secret not in content
    assert "***" in content


def test_redactor_filter_direct() -> None:
    filt = SecretRedactingFilter(["super-secret-value"])
    record = logging.LogRecord(
        name="t",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="super-secret-value leaked",
        args=(),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert "super-secret-value" not in record.getMessage()
    assert "***" in record.getMessage()
