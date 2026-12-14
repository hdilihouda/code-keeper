# Test runner image used by docker-compose.test.yml.
# The tests are COPYed in (not bind-mounted) so it also works on CI runners
# that use Docker-in-Docker, where the job's files are not on the daemon's disk.
# Build context: the repository root.
FROM python:3.12-slim-trixie
WORKDIR /workspace
ENV PYTHONDONTWRITEBYTECODE=1 PIP_ROOT_USER_ACTION=ignore
# Only what the integration tests import (tests/requirements.txt also pulls in
# ../src and ../ci, which are not in this image).
RUN pip install --no-cache-dir -q pytest==8.3.3 requests==2.32.3 SQLAlchemy==2.0.36 psycopg2-binary==2.9.13
COPY pytest.ini .
COPY tests tests
CMD ["pytest", "tests/integration", "-v", "-p", "no:cacheprovider"]
