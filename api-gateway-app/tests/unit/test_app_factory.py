def test_create_app_registers_gateway_blueprint(app):
    assert "gateway" in app.blueprints


def test_expected_routes_exist(app):
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert {"/health", "/api/billing", "/api/movies", "/api/movies/<path:path>"} <= rules


def test_health_needs_no_token(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok", "service": "api-gateway-app"}
