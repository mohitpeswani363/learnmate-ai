# LearnMate AI: lightweight single-container image for the mini-PS.
# The base image is configurable, e.g. --build-arg PYTHON_IMAGE=mirror.gcr.io/library/python:3.12-slim
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    LEARNMATE_DB_PATH=/app/var/learnmate.sqlite3

WORKDIR /app
COPY requirements.txt .
# Behind a TLS-inspecting proxy, pass its CA without baking it into the image:
#   docker build --secret id=pip_ca,src=/path/to/ca.crt .
RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install -r requirements.txt

COPY pyproject.toml ./
COPY src ./src
COPY app ./app
COPY config ./config
COPY data ./data
COPY scripts ./scripts
COPY examples ./examples
COPY .streamlit ./.streamlit

# Run as a non-root user; the database lives in a mounted volume.
RUN useradd --create-home learnmate && mkdir -p /app/var && chown -R learnmate /app/var
USER learnmate

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')" || exit 1
CMD ["streamlit", "run", "app/buddy_app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
