import os
from abc import ABC, abstractmethod
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI
from langchain_ollama import ChatOllama

class LLMProvider(ABC):
    """
    Abstract base class defining the LLM provider strategy.
    """
    @abstractmethod
    def get_model(self) -> BaseChatModel:
        """
        Returns a configured LangChain Chat Model.
        """
        pass

class GitHubModelsProvider(LLMProvider):
    """
    LLM provider using GitHub Models (Azure Inference endpoint).
    """
    def _get_token(self) -> str:
        secret_path = "/run/secrets/github_pat"
        fallback_path = ".github_models_pat"
        
        if os.path.exists(secret_path):
            try:
                with open(secret_path, "r", encoding="utf-8") as f:
                    token = f.read().strip()
                    if token:
                        return token
            except Exception as e:
                raise RuntimeError(f"Failed to read Docker secret from {secret_path}: {e}")
                
        if os.path.exists(fallback_path):
            try:
                with open(fallback_path, "r", encoding="utf-8") as f:
                    token = f.read().strip()
                    if token:
                        return token
            except Exception as e:
                raise RuntimeError(f"Failed to read fallback token from {fallback_path}: {e}")
                
        raise FileNotFoundError(
            f"GitHub Models Personal Access Token not found! "
            f"Expected either a Docker secret at '{secret_path}' or a local file at '{fallback_path}'."
        )

    def get_model(self) -> BaseChatModel:
        token = self._get_token()
        return ChatOpenAI(
            model="gpt-4o-mini",
            openai_api_key=token,
            openai_api_base="https://models.inference.ai.azure.com",
            temperature=0
        )

class CerebrasProvider(LLMProvider):
    """
    LLM provider using Cerebras.
    """
    def _get_api_key(self) -> str:
        secret_path = "/run/secrets/cerebras_key"
        fallback_path = ".cerebras_key"
        
        if os.path.exists(secret_path):
            try:
                with open(secret_path, "r", encoding="utf-8") as f:
                    key = f.read().strip()
                    if key:
                        return key
            except Exception as e:
                raise RuntimeError(f"Failed to read Docker secret from {secret_path}: {e}")
                
        if os.path.exists(fallback_path):
            try:
                with open(fallback_path, "r", encoding="utf-8") as f:
                    key = f.read().strip()
                    if key:
                        return key
            except Exception as e:
                raise RuntimeError(f"Failed to read fallback key from {fallback_path}: {e}")
                
        raise FileNotFoundError(
            f"Cerebras API key not found! "
            f"Expected either a Docker secret at '{secret_path}' or a local file at '{fallback_path}'."
        )

    def get_model(self) -> BaseChatModel:
        key = self._get_api_key()
        return ChatOpenAI(
            model="zai-glm-4.7",
            openai_api_key=key,
            openai_api_base="https://api.cerebras.ai/v1",
            temperature=0,
            reasoning_effort="low"
        )

class OllamaProvider(LLMProvider):
    """
    LLM provider using local Ollama.
    """
    def get_model(self) -> BaseChatModel:
        base_url = os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
        model_name = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
        return ChatOllama(
            base_url=base_url,
            model=model_name,
            temperature=0
        )

def get_llm_provider(provider_name: str) -> LLMProvider:
    """
    Factory function to retrieve the configured LLM provider strategy.
    """
    name = provider_name.strip().lower()
    if name == "github":
        return GitHubModelsProvider()
    elif name == "cerebras":
        return CerebrasProvider()
    elif name == "ollama":
        return OllamaProvider()
    else:
        raise ValueError(f"Unknown LLM provider strategy: '{provider_name}'")
