# Generic container recipe for any other harness (spec: "Running other harnesses"). The container needs three things:
#   MDB_MCP_URL     the MCP endpoint as seen from the container
#   MDB_SLOT_TOKEN  the slot's bearer token (the only credential the harness gets)
#   /task/prompt.txt  the fixed task prompt (written by the entrypoint)
# plus whatever the harness needs for ITS model provider (API key env vars), which is why egress is limited to the MCP
# endpoint and the provider API (docker/compose.generic.yaml). Build on top of this image with your harness installed, or
# mount it:  docker build -f docker/Dockerfile -t mdb-harness-base .
ARG BASE=python:3.12-slim
FROM ${BASE}
RUN useradd -m -u 1000 agent && mkdir -p /task /workspace && chown agent /workspace
COPY docker/entrypoint.sh /usr/local/bin/mdb-entrypoint
COPY harness/prompt.py /opt/mdb/prompt.py
RUN chmod +x /usr/local/bin/mdb-entrypoint
USER agent
WORKDIR /workspace
ENTRYPOINT ["mdb-entrypoint"]
CMD ["sh", "-c", "echo 'set CMD to your harness; see /task/mcp.json and /task/prompt.txt'; cat /task/mcp.json"]
