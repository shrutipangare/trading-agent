FROM python:3.12-slim

WORKDIR /app
ENV HF_HOME=/opt/huggingface DATA_DIR=/data

RUN pip install --no-cache-dir uv

# Dependencies first, so this layer is reused until they change
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Put the FinBERT model in the image, so the first visitor does not wait for a download
RUN .venv/bin/python -c "from transformers import pipeline; pipeline('text-classification', 'ProsusAI/finbert')"

COPY . .

EXPOSE 8000

# Needs ANTHROPIC_API_KEY and DEMO_CODE. Visitor data goes to /data, so mount a volume there
CMD [".venv/bin/python", "-m", "src.webapp", "--mock"]
