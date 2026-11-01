#!/usr/bin/env bash
# The host owns this asynchronous invocation and its deadline.
ROOT="${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}}}"
exec python3 "$ROOT/hooks/reingest.py"
