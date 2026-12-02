FROM nousresearch/hermes-agent:v0.23.4

# The Parro client has its own virtual environment, so the Hermes environment stays as shipped. It uses
# the uv and the Python that Hermes bundles. Wheels only: nothing is compiled during the build.
COPY parro-requirements.txt /tmp/parro-requirements.txt
RUN uv="$(ls /opt/hermes/tools/uv-*/uv)" \
    && "$uv" venv --python /opt/hermes/.venv/bin/python /opt/parro \
    && "$uv" pip install --python /opt/parro/bin/python --only-binary :all: --no-cache -r /tmp/parro-requirements.txt \
    && rm /tmp/parro-requirements.txt

# Created explicitly: letting COPY create it would give it the 0644 mode of the first file, and the
# agent user could not enter it.
RUN mkdir -p /opt/household && chmod 0755 /opt/household

COPY --chmod=0755 run.sh /usr/local/bin/addon-run.sh
COPY --chmod=0644 render_config.py /opt/household/render_config.py
COPY --chmod=0644 sync_jobs.py /opt/household/sync_jobs.py
COPY --chmod=0755 agent/ /opt/household/agent/

# Agent state lives in the add-on's config folder, which Home Assistant backs up.
ENV HERMES_HOME=/config/hermes \
    HERMES_WRITE_SAFE_ROOT=/config/hermes

# Keep the upstream init chain (s6-overlay as PID 1); run.sh renders the config first.
# --no-supervise keeps the gateway in the foreground, so a crash ends the container
# and Home Assistant's watchdog restarts the add-on.
ENTRYPOINT ["/usr/local/bin/addon-run.sh"]
CMD ["gateway", "run", "--no-supervise"]
