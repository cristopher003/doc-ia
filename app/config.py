from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # AI provider: "anthropic", "openai", "google"
    ai_provider: str = "anthropic"

    # Anthropic (Claude)
    anthropic_api_key: str = ""
    anthropic_base_url: str = ""
    claude_model: str = "claude-sonnet-4-20250514"

    # OpenAI / Compatible (GPT-4o, OpenRouter, Ollama, vLLM, etc.)
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_model: str = "gpt-4o"

    # Google (Gemini)
    google_api_key: str = ""
    google_model: str = "gemini-2.0-flash"

    output_dir: str = "output"
    host: str = "0.0.0.0"
    port: int = 8000

    model_config = {"env_file": ".env"}


settings = Settings()
