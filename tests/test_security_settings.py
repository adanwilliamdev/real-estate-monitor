"""Configuração insegura: avisos em dev, erro fatal em produção."""
import types

import pytest

from config.settings import DEFAULT_SECRET_KEY, validate_security


def _cfg(secret, env="development", cors=("*",)):
    return types.SimpleNamespace(SECRET_KEY=secret, APP_ENV=env, CORS_ORIGINS=list(cors))


def test_default_key_only_warns_in_development():
    problems = validate_security(_cfg(DEFAULT_SECRET_KEY))
    assert any("padrão" in p for p in problems)


def test_default_or_short_key_is_fatal_in_production():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_security(_cfg(DEFAULT_SECRET_KEY, env="production", cors=("https://x",)))
    with pytest.raises(RuntimeError):
        validate_security(_cfg("curta", env="production", cors=("https://x",)))


def test_strong_key_in_production_passes():
    assert validate_security(_cfg("a" * 64, env="production", cors=("https://x",))) == []


def test_wildcard_cors_in_production_is_reported_but_not_fatal():
    problems = validate_security(_cfg("a" * 64, env="production"))
    assert problems == ["CORS_ORIGINS=* em produção."]
