import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings


def test_defaults_work_locally() -> None:
    assert Settings().flow_policy.primary == "tg_push"


def test_dev_secret_rejected_in_production() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="production")


def test_short_secret_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(auth_channel_secret=SecretStr("short"))


def test_production_accepts_explicit_secrets() -> None:
    settings = Settings(
        environment="production",
        auth_channel_secret=SecretStr("a" * 40),
        session_secret=SecretStr("b" * 40),
    )
    assert settings.cookie_secure


def test_equal_secrets_are_rejected() -> None:
    with pytest.raises(ValueError, match="differ"):
        Settings(
            environment="test",
            auth_channel_secret=SecretStr("x" * 40),
            session_secret=SecretStr("x" * 40),
        )


def test_docs_default_only_in_local_and_test() -> None:
    assert Settings(environment="local").docs_visible
    assert Settings(environment="test").docs_visible
    assert not Settings(
        environment="production",
        auth_channel_secret=SecretStr("a" * 40),
        session_secret=SecretStr("b" * 40),
    ).docs_visible
