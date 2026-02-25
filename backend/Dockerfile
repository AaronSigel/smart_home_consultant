# syntax=docker/dockerfile:1
# Сборка с DOCKER_BUILDKIT=1 (по умолчанию в Docker 23+) для кэша pip
FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --upgrade pip

COPY requirements.txt /app/requirements.txt
# Кэш pip между сборками: при смене только кода зависимости не переустанавливаются
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r /app/requirements.txt

COPY . /app

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]

