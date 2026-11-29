# VC Portfolio Manager

VC Portfolio Manager is a web application for managing portfolio companies as canonical entities, with durable ingestion via a parking-lot workflow.

## What It Does

- Manage portfolio entities (create, edit, archive).
- Ingest files, text, and URLs without data loss.
- Resolve inbound content to existing/new entities.
- Browse entity files in a hierarchical **workspace tree** (folders, file versioning, trash/restore, agent annotations).
- **Entity workspace:** Chat sends selected files and conversation history to Azure OpenAI Responses. Agent mode adds workspace and reference tools. Both modes accept a turn as a background job, so the browser can poll for the result and resume after a reload.
- **File viewer:** Preview workspace files (Markdown, JSON, PDF, images, Office docs) with version history and diff.
- Support light/dark themes and adaptive layout for desktop/laptop/mobile.
- **Academic Tracking:** Track scholars and research labs with Google Scholar, Semantic Scholar, and Azure OpenAI-powered analysis. Includes scholar profile cards with h-index/i10-index/citations, sortable publications table, and report history.

## Tech Stack

- Backend: FastAPI and SQLAlchemy, with SQLite for local development and PostgreSQL for Azure
- Frontend: React + TypeScript + Vite + SWR
- Storage: Local filesystem via `StorageAdapter`, backed by Azure Files in cloud deployments
- Models: Azure OpenAI Responses and separate managed-identity audio transcription

## Quick Start

### Prerequisites

- Python 3.11+ (3.13 supported; use the pinned backend requirements as written)
- Node.js 20.19+ on the 20.x line, or Node.js 22.12+

### Setup

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
.\venv\Scripts\pip.exe install -U pip
.\venv\Scripts\pip.exe install -r "backend/requirements.txt"
```

**macOS/Linux (zsh/bash):**
```zsh
python3 -m venv venv
source venv/bin/activate
pip install -U pip
pip install -r "backend/requirements.txt"
```

**Frontend:**
```bash
cd frontend
npm ci
cd ..
```

### Backend dependencies and Python 3.13

The versions in `backend/requirements.txt` are chosen so a clean install works on **Python 3.13** (especially Windows) without extra toolchains:

| Symptom | Cause | Fix (already in `requirements.txt`) |
|--------|--------|-------------------------------------|
| `pydantic-core` metadata / build error; “requires Rust and Cargo” | Older Pydantic pins pull `pydantic-core` with no **cp313** wheel; pip builds from source | **Pydantic 2.12+** (and matching **pydantic-settings**) so `pydantic-core` installs as a wheel |
| `AssertionError: ... SQLCoreOperations ... TypingOnly ... __static_attributes__` when starting the app | **SQLAlchemy** before ~2.0.31 is incompatible with Python 3.13’s class layout | **SQLAlchemy 2.0.48** (async extra unchanged) |

If you change Python major versions, reinstall:  
`.\venv\Scripts\pip.exe install -r "backend/requirements.txt"` (Windows) or `pip install -r "backend/requirements.txt"` (macOS/Linux) from repo root after activating the venv.

### Run

**Backend (Windows):**
```powershell
cd backend
..\venv\Scripts\python.exe run.py
```

**Backend (macOS/Linux):**
```zsh
cd backend
../venv/bin/python run.py
```

**Frontend (All):**
```bash
cd frontend
npm run dev
```

- Frontend: http://localhost:3000
- Backend: http://localhost:8000

## Project Structure

```text
vc-agent/
├── backend/
├── frontend/
├── data/                 # runtime data (gitignored)
└── docs/                 # technical documentation + design rationale
```

## Documentation

Use `docs/README.md` as the documentation index.

- `docs/ARCHITECTURE.md`
- `docs/DEVELOPER_GUIDE.md`
- `docs/TRACING.md`
- `docs/API_REFERENCE.md`
- `docs/design/MVP-prd.md`

## Core Architecture Principles

1. No loss: persist inbound content to parking lot first.
2. Canonical downstream: portfolio/resource APIs operate on canonical records.
3. Resolver isolation: matching logic stays in `EntityResolver`.
4. Storage abstraction: business logic depends on `StorageAdapter`.

## Current Status

Production runs on Azure. The temporary Azure staging stack was retired after acceptance. See the [Azure deployment guide](docs/DEPLOYMENT_AZURE.md) for operations and the [migration record](docs/AZURE_MIGRATION.md#cutover-record) for acceptance evidence and the current recovery and GCP decommission status.
