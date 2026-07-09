#!/bin/bash
# Start the AI readiness scanner API
# Run from anywhere; adjust PORT if needed.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
VENV="$HOME/.venv"

source "$VENV/bin/activate"
cd "$PROJECT_DIR"

PORT="${PORT:-5050}"
echo "Starting AI Readiness Scanner API on port $PORT"
python api/app.py
