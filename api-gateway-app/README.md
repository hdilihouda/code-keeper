# api-gateway-app

Public gateway: validates Cognito JWTs, proxies `/api/movies` to inventory-app and publishes `/api/billing` orders to RabbitMQ.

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

Integration tests (RabbitMQ, with fake Cognito JWKS and fake inventory served by the test runner):

```bash
docker compose -f docker-compose.test.yml up --build \
    --abort-on-container-exit --exit-code-from integration-tests
docker compose -f docker-compose.test.yml down -v
```
