FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.9.9
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY haggle ./haggle
COPY evals ./evals
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000 8001
CMD ["uvicorn", "haggle.tools.app:create_app_from_settings", "--factory", "--host", "0.0.0.0", "--port", "8000"]
