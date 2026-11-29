"""Audio transcription on the deployment-scoped Azure OpenAI API."""

from azure.identity.aio import DefaultAzureCredential, get_bearer_token_provider
from openai import AsyncAzureOpenAI

from app.config import Settings, settings


async def transcribe_audio(
    filename: str, content: bytes, config: Settings = settings
) -> str:
    """Transcribe an attachment using the audio resource's Entra identity."""
    endpoint = config.AZURE_OPENAI_AUDIO_ENDPOINT.strip().rstrip("/")
    if not endpoint:
        raise ValueError("AZURE_OPENAI_AUDIO_ENDPOINT is required")
    deployment = config.AZURE_OPENAI_AUDIO_DEPLOYMENT

    async with DefaultAzureCredential() as credential:
        token_provider = get_bearer_token_provider(
            credential, "https://cognitiveservices.azure.com/.default"
        )
        async with AsyncAzureOpenAI(
            azure_endpoint=endpoint,
            azure_deployment=deployment,
            azure_ad_token_provider=token_provider,
            api_version="2025-03-01-preview",
        ) as client:
            transcript = await client.audio.transcriptions.create(model=deployment, file=(filename, content))
        return transcript.text
