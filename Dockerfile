FROM python:3.12-slim

WORKDIR /app

# Install uv for fast dependency resolution
RUN pip install uv

# Install dependencies first (layer cached unless pyproject.toml changes)
COPY pyproject.toml .
RUN uv sync --no-dev

# Copy source after deps to maximise layer cache hits
COPY . .

# Web UI listens on 8000
EXPOSE 8000

# Default: web UI in mock mode
# Override with: docker run ... python -m agent.cli_agent --mock  (CLI)
#                docker run ... python -m src.webapp               (live paper trading)
CMD ["uv", "run", "python", "-m", "src.webapp", "--mock"]
