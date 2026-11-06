# syntax=docker/dockerfile:1.7
# The benchmark image, built from the repository root:   docker build -f docker/Dockerfile -t mdb .
#
# Two targets in one file (so the docker/ recipes do not duplicate each other):
#   service  (default, the last stage)  the single benchmark image of spec "Packaging": pinned JDK 17 runtime, the v160.7
#            engine jar + assets, the worker jar (screenshot renderer included), the game API service and MCP adapter, the
#            public scenario pack and game reference. The private pack is mounted at run time (MDB_PRIVATE_SCENARIOS).
#   harness  the generic harness base of docker/compose.generic.yaml (`--target harness`).
#
# The engine comes from one of two stages, chosen with --build-arg ENGINE_FROM=:
#   engine-built (default)  fetch Mindustry at the pinned commit, apply engine/patches, build the server jar (needs network,
#                           ~5-10 min cold, ~2 GB RAM for Gradle). Arc is built from source (MDB_LOCAL_ARC=1), so
#                           the jar bytes differ from a local build that resolved Arc from jitpack; the game content hash is
#                           identical (docker/smoke_test.py checks it against the pin). engine-info.properties records both.
#   engine-local            copy the engine/dist/ you built locally with engine/scripts/build-engine.sh (fast; no network).
# Every base image is pinned by tag and digest; bump them together with the engine, never silently.
ARG JDK_IMAGE=eclipse-temurin:17.0.21_9-jdk-jammy@sha256:057a0daec60e87c96571bf5c9c7792065bcb19e804d584cd37d4144038a35717
ARG JRE_IMAGE=eclipse-temurin:17.0.21_9-jre-jammy@sha256:2a9eb226abb654c9d1f91b53cf638d20cb3abb726d1b18a67909c29515545469
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ARG ENGINE_FROM=engine-built

# ------------------------------------------------------------------------------------------------ harness base (generic recipe)
# Generic container recipe for any other harness (spec: "Running other harnesses"). The container needs three things:
#   MDB_MCP_URL     the MCP endpoint as seen from the container
#   MDB_SLOT_TOKEN  the slot's bearer token (the only credential the harness gets)
#   /task/prompt.txt  the fixed task prompt (written by the entrypoint)
# plus whatever the harness needs for ITS model provider (API key env vars), which is why egress is limited to the MCP
# endpoint and the provider API (docker/compose.generic.yaml). Build on top of this image with your harness installed, or
# mount it:  docker build -f docker/Dockerfile --target harness -t mdb-harness-base .
FROM ${PYTHON_IMAGE} AS harness
RUN useradd -m -u 1000 agent && mkdir -p /task /workspace && chown agent /workspace
COPY docker/entrypoint.sh /usr/local/bin/mdb-entrypoint
COPY harness/prompt.py /opt/mdb/prompt.py
RUN chmod +x /usr/local/bin/mdb-entrypoint
USER agent
WORKDIR /workspace
ENTRYPOINT ["mdb-entrypoint"]
CMD ["sh", "-c", "echo 'set CMD to your harness; see /task/mcp.json and /task/prompt.txt'; cat /task/mcp.json"]

# ------------------------------------------------------------------------------------------------ engine
FROM ${JDK_IMAGE} AS engine-built
RUN apt-get update && apt-get install -y --no-install-recommends git python3 ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
# only the bootstrap scripts and patches: editing the worker or the Python never invalidates the engine build
COPY engine/scripts engine/scripts
COPY engine/patches engine/patches
# engine/scripts/env.sh expects the JDK at .tools/jdk-17
RUN mkdir -p .tools && ln -s "$JAVA_HOME" .tools/jdk-17
RUN --mount=type=cache,target=/src/third_party,id=mdb-engine-src \
    --mount=type=cache,target=/src/.tools/gradle-home,id=mdb-gradle-home \
    engine/scripts/fetch-engine.sh \
    && MDB_LOCAL_ARC=1 engine/scripts/build-engine.sh \
    && cat engine/dist/assets/engine-info.properties

FROM scratch AS engine-local
COPY engine/dist /src/engine/dist

FROM ${ENGINE_FROM} AS engine

# ------------------------------------------------------------------------------------------------ worker jar
FROM ${JDK_IMAGE} AS worker-build
WORKDIR /src/worker
COPY --from=engine /src/engine/dist/mindustry-server.jar /src/engine/dist/mindustry-server.jar
COPY worker/gradlew worker/build.gradle worker/settings.gradle worker/gradle.properties ./
COPY worker/gradle gradle
COPY worker/src src
RUN --mount=type=cache,target=/root/.gradle,id=mdb-worker-gradle \
    ./gradlew --no-daemon --max-workers=2 jar && cp build/libs/mdb-worker.jar /mdb-worker.jar

# ------------------------------------------------------------------------------------------------ python deps
FROM ${PYTHON_IMAGE} AS pydeps
RUN pip install --no-cache-dir uv
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

FROM ${JRE_IMAGE} AS jre

# ------------------------------------------------------------------------------------------------ the benchmark image
FROM ${PYTHON_IMAGE} AS service
# JDK 17 runtime (Temurin JRE, the same release as the .tools/ JDK); the worker runs one JVM per episode
COPY --from=jre /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk PATH=/opt/venv/bin:/opt/java/openjdk/bin:$PATH
COPY --from=pydeps /opt/venv /opt/venv
RUN useradd -m -u 1000 mdb && mkdir -p /app/runs /app/results && chown mdb /app/runs /app/results
WORKDIR /app
# Layout mirrors the repository, so every default path (engine/dist, worker/build/libs, reference/, scenarios/) just works.
COPY --from=engine /src/engine/dist engine/dist
COPY --from=worker-build /mdb-worker.jar worker/build/libs/mdb-worker.jar
COPY engine/patches/*.patch engine/patches/
COPY worker/src/main/java/mdb/worker worker/src/main/java/mdb/worker
COPY reference reference
COPY scenarios scenarios
COPY harness harness
COPY mdb mdb
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    MDB_MAX_EPISODES=auto \
    MDB_WORKER_JVM_ARGS="-XX:+UseSerialGC -Xmx1024m -Xss4m"
# worker pool = CPU cores in the container (`docker run --cpus` is honoured); override with MDB_MAX_EPISODES=<n>
# MDB_PRIVATE_SCENARIOS=/private with `-v /host/pack:/private:ro` adds the private pack; MDB_OPERATOR_TOKEN fixes the operator token.
USER mdb
VOLUME ["/app/runs", "/app/results"]
EXPOSE 8750 8751 6567
ENTRYPOINT ["python", "-m", "mdb"]
CMD ["serve", "--host", "0.0.0.0"]
