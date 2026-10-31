# Lint, format check, type check and offline tests
check:
    uv run ruff check .
    uv run ruff format --check .
    uv run pyright
    uv run pytest

# Apply lint fixes and formatting
fix:
    uv run ruff check --fix .
    uv run ruff format .

# Tests that call the real API; needs ANTHROPIC_API_KEY and costs money
live:
    uv run pytest -m live
