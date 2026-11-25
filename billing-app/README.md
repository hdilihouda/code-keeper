# billing-app

RabbitMQ consumer that stores orders in PostgreSQL, with a `/health` endpoint.

## Layout

- `src/` application code and `requirements.txt`
- `Dockerfile` multi-stage image (non-root user)
- `tests/unit/` unit tests (no external services)
- `tests/integration/` integration tests, run with `docker-compose.test.yml`
- `.env.example` required environment variables

## Run the tests

Unit tests:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r tests/requirements.txt
pytest tests/unit
```

Integration tests (PostgreSQL + RabbitMQ):

```bash
docker compose -f docker-compose.test.yml up --build \
    --abort-on-container-exit --exit-code-from integration-tests
docker compose -f docker-compose.test.yml down -v
```
