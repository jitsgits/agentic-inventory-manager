import os

def get_chat_model():
    """
    Returns an initialized LangChain chat model based on the active LLM provider strategy.
    """
    provider_name = os.environ.get("LLM_PROVIDER", "ollama")
    from src.llm_provider import get_llm_provider
    provider = get_llm_provider(provider_name)
    return provider.get_model()

