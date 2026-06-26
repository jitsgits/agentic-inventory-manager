import os
import pytest
from unittest.mock import patch, mock_open
from src.llm_provider import get_llm_provider, GitHubModelsProvider, CerebrasProvider, OllamaProvider

def test_get_llm_provider_factory():
    """Verify that the factory returns the correct strategy or raises ValueError."""
    provider = get_llm_provider("github")
    assert isinstance(provider, GitHubModelsProvider)
    
    provider = get_llm_provider("cerebras")
    assert isinstance(provider, CerebrasProvider)
    
    provider = get_llm_provider("ollama")
    assert isinstance(provider, OllamaProvider)
    
    with pytest.raises(ValueError):
        get_llm_provider("unknown_provider")

def test_ollama_provider():
    """Verify that OllamaProvider constructs the model correctly."""
    provider = OllamaProvider()
    with patch.dict(os.environ, {"OLLAMA_BASE_URL": "http://test-ollama:11434", "OLLAMA_MODEL": "test-model"}):
        model = provider.get_model()
        assert model.base_url == "http://test-ollama:11434"
        assert model.model == "test-model"


@patch("os.path.exists")
def test_github_provider_missing_tokens(mock_exists):
    """Verify that GitHubModelsProvider raises FileNotFoundError if no token files exist."""
    mock_exists.return_value = False
    provider = GitHubModelsProvider()
    with pytest.raises(FileNotFoundError):
        provider.get_model()

@patch("os.path.exists")
def test_github_provider_docker_secret(mock_exists):
    """Verify that GitHubModelsProvider reads from the Docker secret if it exists."""
    def exists_side_effect(path):
        return path == "/run/secrets/github_pat"
    
    mock_exists.side_effect = exists_side_effect
    
    provider = GitHubModelsProvider()
    
    with patch("builtins.open", mock_open(read_data="secret_pat_token")):
        model = provider.get_model()
        assert model.openai_api_key.get_secret_value() == "secret_pat_token"

@patch("os.path.exists")
def test_github_provider_fallback(mock_exists):
    """Verify that GitHubModelsProvider falls back to local file if no Docker secret exists."""
    def exists_side_effect(path):
        return path == ".github_models_pat"
    
    mock_exists.side_effect = exists_side_effect
    
    provider = GitHubModelsProvider()
    
    with patch("builtins.open", mock_open(read_data="fallback_pat_token")):
        model = provider.get_model()
        assert model.openai_api_key.get_secret_value() == "fallback_pat_token"

@patch("os.path.exists")
def test_cerebras_provider_missing_tokens(mock_exists):
    """Verify that CerebrasProvider raises FileNotFoundError if no token files exist."""
    mock_exists.return_value = False
    provider = CerebrasProvider()
    with pytest.raises(FileNotFoundError):
        provider.get_model()

@patch("os.path.exists")
def test_cerebras_provider_docker_secret(mock_exists):
    """Verify that CerebrasProvider reads from the Docker secret."""
    def exists_side_effect(path):
        return path == "/run/secrets/cerebras_key"
    
    mock_exists.side_effect = exists_side_effect
    
    provider = CerebrasProvider()
    
    with patch("builtins.open", mock_open(read_data="secret_cerebras_key")):
        model = provider.get_model()
        assert model.openai_api_key.get_secret_value() == "secret_cerebras_key"
        assert model.openai_api_base == "https://api.cerebras.ai/v1"
        assert model.model_name == "zai-glm-4.7"

@patch("os.path.exists")
def test_cerebras_provider_fallback(mock_exists):
    """Verify that CerebrasProvider falls back to local file if no Docker secret exists."""
    def exists_side_effect(path):
        return path == ".cerebras_key"
    
    mock_exists.side_effect = exists_side_effect
    
    provider = CerebrasProvider()
    
    with patch("builtins.open", mock_open(read_data="fallback_cerebras_key")):
        model = provider.get_model()
        assert model.openai_api_key.get_secret_value() == "fallback_cerebras_key"
        assert model.openai_api_base == "https://api.cerebras.ai/v1"
        assert model.model_name == "zai-glm-4.7"
