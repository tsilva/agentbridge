"""
Unit tests for model mapping functionality.

These tests verify OpenRouter slug resolution and error handling.

Usage:
- pytest tests/test_model_mapping.py -v
"""

import pytest

from agentbridge.models import (
    AVAILABLE_MODELS,
    CODEX_DEFAULT_REASONING_EFFORT_BY_MODEL,
    CODEX_MODEL_SLUGS,
    CODEX_MODELS,
    SIMPLE_NAMES,
    UnsupportedModelError,
    resolve_model,
    resolve_model_request,
)


class TestSimpleNames:
    """Tests for Claude Code model name resolution."""

    def test_resolve_opus(self):
        """Resolve claudecode/opus to opus."""
        assert resolve_model("claudecode/opus") == "opus"

    def test_resolve_sonnet(self):
        """Resolve claudecode/sonnet to sonnet."""
        assert resolve_model("claudecode/sonnet") == "sonnet"

    def test_resolve_haiku(self):
        """Resolve claudecode/haiku to haiku."""
        assert resolve_model("claudecode/haiku") == "haiku"

    def test_resolve_case_insensitive_upper(self):
        """Simple names are case insensitive (uppercase)."""
        assert resolve_model("CLAUDECODE/OPUS") == "opus"
        assert resolve_model("CLAUDECODE/SONNET") == "sonnet"
        assert resolve_model("CLAUDECODE/HAIKU") == "haiku"

    def test_resolve_case_insensitive_mixed(self):
        """Simple names are case insensitive (mixed case)."""
        assert resolve_model("ClaudeCode/Opus") == "opus"
        assert resolve_model("ClaudeCode/SoNnEt") == "sonnet"
        assert resolve_model("ClaudeCode/HaIkU") == "haiku"


class TestOpenRouterSlugs:
    """Tests for Claude Code slug resolution."""

    def test_resolve_claude_opus_45(self):
        """Resolve Claude Opus 4.5 slug."""
        assert resolve_model("claudecode/anthropic/claude-opus-4.5") == "opus"

    def test_resolve_claude_sonnet_45(self):
        """Resolve Claude Sonnet 4.5 slug."""
        assert resolve_model("claudecode/anthropic/claude-sonnet-4.5") == "sonnet"

    def test_resolve_claude_haiku_45(self):
        """Resolve Claude Haiku 4.5 slug."""
        assert resolve_model("claudecode/anthropic/claude-haiku-4.5") == "haiku"

    def test_resolve_claude_opus_41(self):
        """Resolve Claude Opus 4.1 slug."""
        assert resolve_model("claudecode/anthropic/claude-opus-4.1") == "opus"

    def test_resolve_claude_opus_4(self):
        """Resolve Claude Opus 4 slug."""
        assert resolve_model("claudecode/anthropic/claude-opus-4") == "opus"

    def test_resolve_claude_sonnet_4(self):
        """Resolve Claude Sonnet 4 slug."""
        assert resolve_model("claudecode/anthropic/claude-sonnet-4") == "sonnet"

    def test_resolve_claude_37_sonnet(self):
        """Resolve Claude 3.7 Sonnet slug."""
        assert resolve_model("claudecode/anthropic/claude-3.7-sonnet") == "sonnet"

    def test_resolve_claude_35_haiku(self):
        """Resolve Claude 3.5 Haiku slug."""
        assert resolve_model("claudecode/anthropic/claude-3.5-haiku") == "haiku"

    def test_resolve_claude_35_haiku_dated(self):
        """Resolve Claude 3.5 Haiku with date slug."""
        assert resolve_model("claudecode/anthropic/claude-3.5-haiku-20241022") == "haiku"

    def test_resolve_claude_35_sonnet(self):
        """Resolve Claude 3.5 Sonnet slug."""
        assert resolve_model("claudecode/anthropic/claude-3.5-sonnet") == "sonnet"

    def test_resolve_claude_35_sonnet_dated(self):
        """Resolve Claude 3.5 Sonnet with date slug."""
        assert resolve_model("claudecode/anthropic/claude-3.5-sonnet-20240620") == "sonnet"

    def test_resolve_claude_3_series(self):
        """Resolve Claude 3 series slugs."""
        assert resolve_model("claudecode/anthropic/claude-3-haiku") == "haiku"
        assert resolve_model("claudecode/anthropic/claude-3-sonnet") == "sonnet"
        assert resolve_model("claudecode/anthropic/claude-3-opus") == "opus"

    def test_resolve_case_insensitive_slug(self):
        """OpenRouter slugs are case insensitive."""
        assert resolve_model("CLAUDECODE/ANTHROPIC/CLAUDE-SONNET-4") == "sonnet"
        assert resolve_model("ClaudeCode/Anthropic/Claude-Opus-4.5") == "opus"


class TestCodexModels:
    """Tests for Codex model routing."""

    def test_codex_alias_is_not_a_model_default(self):
        """Bare codex is not accepted because requests must specify a model."""
        with pytest.raises(UnsupportedModelError):
            resolve_model_request("codex")

    def test_resolve_codex_slug(self):
        """Namespaced Codex slug resolves to Codex provider."""
        result = resolve_model_request("codex/gpt-5.3-codex")
        assert result.provider == "codex"
        assert result.model == "gpt-5.3-codex"

    def test_resolve_gpt55_slug(self):
        """Codex gpt-5.5 slug resolves to Codex provider."""
        result = resolve_model_request("codex/gpt-5.5")
        assert result.provider == "codex"
        assert result.model == "gpt-5.5"

    def test_resolve_gpt56_sol_slug(self):
        """Codex gpt-5.6-sol slug resolves to Codex provider."""
        result = resolve_model_request("codex/gpt-5.6-sol")
        assert result.provider == "codex"
        assert result.model == "gpt-5.6-sol"

    def test_resolve_codex_provider_prefix(self):
        """codex/<model> prefix routes to Codex."""
        result = resolve_model_request("codex/gpt-5.5")
        assert result.provider == "codex"
        assert result.model == "gpt-5.5"


class TestOpenRouterModels:
    """Tests for OpenRouter model routing."""

    def test_openrouter_default_is_deepseek_flash(self, monkeypatch):
        monkeypatch.delenv("OPENROUTER_DEFAULT_MODEL", raising=False)
        result = resolve_model_request("openrouter/default")
        assert result.provider == "openrouter"
        assert result.model == "deepseek/deepseek-v4.1-flash-1017"

    def test_openrouter_default_respects_user_setting(self, monkeypatch):
        monkeypatch.setenv("OPENROUTER_DEFAULT_MODEL", "openai/gpt-4o-mini")
        assert resolve_model_request("openrouter/default").model == "openai/gpt-4o-mini"
        assert resolve_model_request("openrouter/deepseek/deepseek-v4.1-flash-1017").model == (
            "deepseek/deepseek-v4.1-flash-1017"
        )
        assert resolve_model_request("codex/gpt-6.1-sol").provider == "codex"

    @pytest.mark.parametrize("model", ["gpt-4o-mini", "openai/", "/gpt-4o-mini", ""])
    def test_invalid_openrouter_default_is_rejected(self, monkeypatch, model):
        monkeypatch.setenv("OPENROUTER_DEFAULT_MODEL", model)
        with pytest.raises(UnsupportedModelError):
            resolve_model_request("openrouter/default")

    def test_resolve_openrouter_model(self):
        """openrouter/<provider>/<model> passes the provider model through."""
        result = resolve_model_request("openrouter/anthropic/claude-sonnet-4")
        assert result.provider == "openrouter"
        assert result.model == "anthropic/claude-sonnet-4"

    def test_openrouter_requires_provider_model(self):
        """OpenRouter model IDs must include the upstream provider segment."""
        with pytest.raises(UnsupportedModelError):
            resolve_model_request("openrouter/claude-sonnet-4")


class TestUnsupportedModels:
    """Tests for unsupported model error handling."""

    def test_unknown_model_raises_error(self):
        """Unknown model raises UnsupportedModelError."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("gpt-4")

    def test_unprefixed_openrouter_format(self):
        """Provider-native slugs require an AgentBridge namespace."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("anthropic/gpt-4")

    def test_openai_prefix_no_longer_routes_codex(self):
        """OpenAI is an upstream namespace, not an AgentBridge provider."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("openai/gpt-5.5")

    def test_empty_string_raises_error(self):
        """Empty string raises error."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("")

    def test_random_string_raises_error(self):
        """Random string raises error."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("not-a-model")

    def test_codex_word_boundary_does_not_route_to_default(self):
        """Strings containing codex are not accepted without an explicit model."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("some-codex-alias")

    def test_partial_slug_raises_error(self):
        """Partial slug raises error."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("anthropic/claude")

    def test_error_message_content(self):
        """Error message contains useful information."""
        with pytest.raises(UnsupportedModelError) as exc_info:
            resolve_model("invalid-model")

        error = exc_info.value
        assert "invalid-model" in str(error)
        assert "opus" in str(error).lower() or "sonnet" in str(error).lower()
        assert error.model == "invalid-model"


class TestMappingConsistency:
    """Tests for mapping configuration consistency."""

    def test_simple_names_set_complete(self):
        """Simple names set contains all expected values."""
        assert "opus" in SIMPLE_NAMES
        assert "sonnet" in SIMPLE_NAMES
        assert "haiku" in SIMPLE_NAMES
        assert SIMPLE_NAMES == {"fable", "opus", "sonnet", "haiku"}

    def test_available_models_have_slugs(self):
        """Available models list contains Claude and Codex entries."""
        slugs = {m["slug"] for m in AVAILABLE_MODELS}
        for name in SIMPLE_NAMES:
            assert f"claudecode/{name}" in slugs
        for name in CODEX_MODEL_SLUGS:
            assert f"codex/{name}" in slugs

    def test_codex_catalog_derives_public_views(self):
        """Codex discovery and reasoning defaults come from one catalog."""
        assert CODEX_MODEL_SLUGS == set(CODEX_MODELS)
        assert CODEX_DEFAULT_REASONING_EFFORT_BY_MODEL == {
            model: effort
            for model, effort in CODEX_MODELS.items()
            if effort is not None
        }

    def test_available_models_format(self):
        """Available models have expected format and are resolvable."""
        for model in AVAILABLE_MODELS:
            assert model["slug"]
            assert model["name"]
            assert resolve_model_request(model["slug"]).provider in {
                "claudecode",
                "codex",
                "openrouter",
            }


class TestEdgeCases:
    """Edge cases and boundary conditions."""

    def test_whitespace_handling(self):
        """Leading/trailing whitespace is stripped."""
        assert resolve_model(" claudecode/opus ") == "opus"

    def test_special_characters_after_name(self):
        """Non-alpha characters after name act as word boundary."""
        assert resolve_model("claudecode/opus!") == "opus"
        assert resolve_model("claudecode/sonnet@") == "sonnet"

    def test_unicode_characters(self):
        """Unicode non-alpha characters act as word boundary."""
        assert resolve_model("claudecode/opus™") == "opus"

    @pytest.mark.parametrize("model", list(SIMPLE_NAMES))
    def test_all_simple_names_resolvable(self, model):
        """Every simple name is resolvable."""
        result = resolve_model(f"claudecode/{model}")
        assert result == model


class TestWordBoundaryMatching:
    """Tests for word-boundary aware model matching."""

    def test_segmented_slug_matches(self):
        """Model name as a segment in a slug resolves correctly."""
        assert resolve_model("claudecode/anthropic/claude-opus-4.5") == "opus"
        assert resolve_model("claudecode/anthropic/claude-sonnet-4") == "sonnet"
        assert resolve_model("claudecode/anthropic/claude-3.5-haiku-20241022") == "haiku"

    def test_model_name_with_version_suffix(self):
        """Model name followed by version numbers resolves."""
        assert resolve_model("claudecode/claude-opus-4") == "opus"
        assert resolve_model("claudecode/claude-sonnet-4.5") == "sonnet"
        assert resolve_model("claudecode/claude-haiku-3.5") == "haiku"

    def test_model_name_with_underscores(self):
        """Model name separated by underscores resolves."""
        assert resolve_model("claudecode/claude_opus_latest") == "opus"
        assert resolve_model("claudecode/test_sonnet_model") == "sonnet"

    def test_model_name_with_dots(self):
        """Model name separated by dots resolves."""
        assert resolve_model("claudecode/claude.opus.4") == "opus"

    def test_embedded_in_longer_word_rejected(self):
        """Model name embedded in a longer word does not match."""
        # 'sonnet' embedded in 'sonnetary' — the 'ary' suffix is alpha, so no boundary
        with pytest.raises(UnsupportedModelError):
            resolve_model("claudecode/sonnetary")

    def test_prefix_alpha_rejected(self):
        """Model name preceded by alpha characters does not match."""
        with pytest.raises(UnsupportedModelError):
            resolve_model("claudecode/myopus")


@pytest.mark.parametrize("family", ["fable", "opus", "sonnet", "haiku"])
def test_claude_latest_uses_native_family_alias(family):
    assert resolve_model(f"claudecode/latest-{family}") == family


@pytest.mark.parametrize("model", ["latest-terra", "codex/latest-opus", "claudecode/latest-sol"])
def test_latest_alias_never_crosses_provider(model):
    with pytest.raises(UnsupportedModelError):
        resolve_model_request(model)
