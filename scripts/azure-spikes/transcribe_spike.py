"""Audio transcription spike. Transcription works ONLY through the deployment-scoped
endpoint (AzureOpenAI client with an api_version); the /openai/v1/ path returns
DeploymentNotFound for audio on both the openai.azure.com and services.ai.azure.com hosts.

    python scripts/azure-spikes/transcribe_spike.py <endpoint> <deployment> <audio.wav>

Example: endpoint https://taihill-agent-resource.cognitiveservices.azure.com, deployment gpt-4o-transcribe.
Auth is Entra (`az login`, role Cognitive Services OpenAI User on the resource).
Make a test file silently on macOS:
    say -o speech.aiff "The quarterly revenue grew twelve percent."
    afconvert -f WAVE -d LEI16 speech.aiff speech.wav
"""
import sys

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from openai import AzureOpenAI

endpoint, deployment, wav = sys.argv[1], sys.argv[2], sys.argv[3]
client = AzureOpenAI(
    azure_endpoint=endpoint,
    azure_ad_token_provider=get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
    ),
    api_version="2025-03-01-preview",
)
with open(wav, "rb") as f:
    print(client.audio.transcriptions.create(model=deployment, file=f).text)
