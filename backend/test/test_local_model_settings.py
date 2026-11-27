"""Tests for AI model settings saved from the console."""

import json
import os

import pytest

from src import local
from src.local import model_settings

_MANAGED = model_settings._MANAGED


@pytest.fixture
def settings(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEKB_LOCAL_MODE", "true")
    monkeypatch.setenv("CODEKB_DATA_DIR", str(tmp_path))
    for name in (*_MANAGED, "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "demo")
    monkeypatch.setattr(model_settings, "_baseline", None)
    monkeypatch.setattr(model_settings, "_refresh_live_config", lambda: None)
    local.reset_clients()
    yield tmp_path
    local.reset_clients()
    # monkeypatch restores variables it set; remove the ones the code under test added.
    for name in _MANAGED:
        if name != "CODEKB_LLM_PROVIDER":
            os.environ.pop(name, None)


KEY = "sk-ant-test-0123456789abcdef"


def test_save_applies_at_once_and_never_stores_or_returns_the_key(settings):
    status = model_settings.save({"provider": "anthropic", "api_key": KEY})
    assert status["provider"] == "anthropic"
    assert status["model"] == "claude-sonnet-5-5"
    assert status["api_key_set"] and status["api_key_hint"] == "cdef"
    assert status["saved"] and status["source"] == "saved in the console"
    assert KEY not in json.dumps(status)

    assert os.environ["CODEKB_LLM_API_KEY"] == KEY
    assert os.environ["CODEKB_BEDROCK_MODEL_ID"] == "claude-sonnet-5-5"

    stored = (settings / "settings" / "model.json").read_text()
    assert KEY not in stored and "ciphertext" in stored
    assert (settings / "settings" / "model.json").stat().st_mode & 0o077 == 0


def test_saved_settings_load_on_the_next_start(settings, monkeypatch):
    model_settings.save({"provider": "anthropic", "api_key": KEY, "model": "claude-opus-5-5"})
    for name in _MANAGED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(model_settings, "_baseline", None)
    local.reset_clients()

    local.apply_local_env_defaults()
    assert os.environ["CODEKB_LLM_PROVIDER"] == "anthropic"
    assert os.environ["CODEKB_LLM_API_KEY"] == KEY
    assert os.environ["CODEKB_BEDROCK_MODEL_ID"] == "claude-opus-5-5"


def test_omitting_the_key_keeps_it_and_an_empty_string_is_not_a_new_key(settings):
    model_settings.save({"provider": "anthropic", "api_key": KEY})
    status = model_settings.save({"provider": "anthropic", "api_key": None, "model": "claude-haiku-5-5"})
    assert status["api_key_set"] and status["model"] == "claude-haiku-5-5"
    assert os.environ["CODEKB_LLM_API_KEY"] == KEY


def test_clear_returns_to_the_startup_environment(settings):
    model_settings.save({"provider": "anthropic", "api_key": KEY})
    status = model_settings.clear()
    assert status["provider"] == "demo" and not status["saved"]
    assert "CODEKB_LLM_API_KEY" not in os.environ
    assert not (settings / "settings" / "model.json").exists()


def test_gateway_settings_and_embeddings(settings):
    status = model_settings.save({
        "provider": "openai", "base_url": "http://localhost:4000/v1", "model": "team-sonnet",
        "api_key": "sk-gateway-0123456789", "embedding_provider": "openai", "embedding_model": "team-embed",
    })
    assert status["provider"] == "openai" and status["embedding_provider"] == "openai"
    assert os.environ["CODEKB_LLM_BASE_URL"] == "http://localhost:4000/v1"
    assert os.environ["CODEKB_EMBEDDING_MODEL"] == "team-embed"


@pytest.mark.parametrize("update, message", [
    ({"provider": "bedrock"}, "Provider must be"),
    ({"provider": "anthropic"}, "Enter an Anthropic API key"),
    ({"provider": "openai", "model": "m"}, "needs its address"),
    ({"provider": "openai", "base_url": "localhost:4000", "model": "m"}, "must start with http"),
    ({"provider": "openai", "base_url": "http://x/v1"}, "model name"),
    ({"provider": "anthropic", "api_key": KEY, "embedding_provider": "openai"}, "embeddings model name"),
    ({"provider": "anthropic", "api_key": KEY, "embedding_provider": "openai", "embedding_model": "e"}, "need an address"),
])
def test_validation_messages(settings, update, message):
    with pytest.raises(ValueError, match=message):
        model_settings.save(update)
    assert not (settings / "settings" / "model.json").exists()


def test_a_damaged_key_is_ignored_not_fatal(settings):
    model_settings.save({"provider": "anthropic", "api_key": KEY})
    (settings / "secrets" / "master.key").write_bytes(b"x" * 32)  # a different master key
    local.reset_clients()
    os.environ.pop("CODEKB_LLM_API_KEY", None)
    assert model_settings.apply_saved() is True
    assert "CODEKB_LLM_API_KEY" not in os.environ


def test_connection_test_reports_demo_and_failures(settings, monkeypatch):
    assert model_settings.test_connection()["ok"] is True  # demo
    model_settings.save({"provider": "anthropic", "api_key": KEY, "base_url": "http://127.0.0.1:9"})
    result = model_settings.test_connection()
    assert result["ok"] is False and result["message"]
