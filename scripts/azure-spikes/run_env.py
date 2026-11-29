"""Run spike_azure_openai.py with AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_API_KEY from backend/.env.

    python scripts/azure-spikes/run_env.py <deployment> <spike> [pdf_path]

The key is loaded into the process environment only; it is never printed.
Without AZURE_OPENAI_API_KEY in backend/.env the spike falls back to Entra (`az login`).
"""
import os
import runpy
import sys
from pathlib import Path

from dotenv import dotenv_values

root = Path(__file__).resolve().parents[2]
env = dotenv_values(root / "backend" / ".env")
if env.get("AZURE_OPENAI_API_KEY"):
    os.environ["AZURE_OPENAI_API_KEY"] = env["AZURE_OPENAI_API_KEY"].strip()
endpoint = (env.get("AZURE_OPENAI_ENDPOINT") or "").strip().rstrip("/")
if not endpoint:
    sys.exit("AZURE_OPENAI_ENDPOINT is not set in backend/.env")

script = Path(__file__).with_name("spike_azure_openai.py")
sys.argv = [str(script), endpoint] + sys.argv[1:]
runpy.run_path(str(script), run_name="__main__")
