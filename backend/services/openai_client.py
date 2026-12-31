import openai
from config import DevelopmentConfig


def chat_completion(messages, **kwargs):
    """Send a chat completion using the model set in OPENAI_MODEL.
    Limit the output with max_completion_tokens; GPT-6 models reject max_tokens."""
    openai.api_key = DevelopmentConfig.OPENAI_API_KEY
    return openai.chat.completions.create(
        model=DevelopmentConfig.OPENAI_MODEL,
        messages=messages,
        # GPT-6 models only accept a custom temperature when reasoning is off
        reasoning_effort="none",
        timeout=30,  # seconds; the default is 10 minutes
        **kwargs
    )
