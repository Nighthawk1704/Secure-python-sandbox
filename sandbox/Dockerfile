# =============================================================================
# Sandbox image: the disposable box that untrusted user code runs inside.
# Intentionally minimal. Carries NO secrets and the fewest tools possible.
# =============================================================================
FROM python:3.12-slim

# Non-root user. Untrusted code must NEVER run as root, even in a container.
RUN groupadd --gid 1000 sandbox \
    && useradd --uid 1000 --gid 1000 --create-home sandbox

# Remove package managers so user code can't install anything at runtime.
RUN pip uninstall -y pip setuptools wheel 2>/dev/null || true

USER 1000:1000
# No ENTRYPOINT/CMD with secrets. The runner passes the exact command at launch.
