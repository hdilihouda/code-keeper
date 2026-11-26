import pika
import requests
from flask import Blueprint, jsonify, request

from app.auth import require_cognito_token, required_environment

gateway_bp = Blueprint('gateway', __name__)
gateway_bp.before_request(require_cognito_token)


@gateway_bp.get('/health')
def health():
    return jsonify({"status": "ok", "service": "api-gateway-app"}), 200


INVENTORY_SERVICE_URL = required_environment("INVENTORY_SERVICE_URL")
RABBITMQ_HOST = required_environment("RABBITMQ_HOST")
RABBITMQ_PORT = int(required_environment("RABBITMQ_PORT"))
RABBITMQ_USER = required_environment("RABBITMQ_USER")
RABBITMQ_PASSWORD = required_environment("RABBITMQ_PASSWORD")
RABBITMQ_QUEUE = required_environment("RABBITMQ_QUEUE")


def publish_to_rabbitmq(message_body):
    credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASSWORD)
    parameters = pika.ConnectionParameters(
        host=RABBITMQ_HOST,
        port=RABBITMQ_PORT,
        credentials=credentials
    )
    connection = None
    try:
        connection = pika.BlockingConnection(parameters)
        channel = connection.channel()
        channel.queue_declare(queue=RABBITMQ_QUEUE, durable=True)
        # With publisher confirms, basic_publish waits until RabbitMQ has
        # stored the message in the queue, and raises if it couldn't, so the
        # client only gets 200 for an order that is really queued.
        channel.confirm_delivery()
        channel.basic_publish(
            exchange='',
            routing_key=RABBITMQ_QUEUE,
            body=message_body,
            properties=pika.BasicProperties(delivery_mode=2),
            mandatory=True
        )
    finally:
        if connection and connection.is_open:
            connection.close()


@gateway_bp.route(
    '/api/movies',
    defaults={'path': ''},
    methods=['GET', 'POST', 'DELETE'],
    strict_slashes=False
)
@gateway_bp.route(
    '/api/movies/<path:path>',
    methods=['GET', 'PUT', 'DELETE'],
    strict_slashes=False
)
def proxy_to_inventory(path):
    target_url = f"{INVENTORY_SERVICE_URL}/api/movies"
    if path:
        # inventory-app only has /api/movies/<id>: anything but a movie id
        # never reaches it (no other path on the inventory host, SSRF).
        if not path.isdigit():
            return jsonify({"error": "Movie not found"}), 404
        target_url = f"{target_url}/{int(path)}"

    headers = {key: value for key, value in request.headers if key.lower() != 'host'}

    try:
        resp = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            params=request.args,
            data=request.get_data(),
            allow_redirects=False,
            timeout=10
        )
    except requests.exceptions.RequestException:
        return jsonify({"error": "Inventory service unavailable"}), 503

    # inventory-app always answers JSON: the body is re-serialized as JSON
    # (application/json), never passed through as is (XSS).
    try:
        body = resp.json()
    except ValueError:
        return jsonify({"error": "Invalid response from inventory service"}), 502

    response = jsonify(body)
    response.status_code = resp.status_code
    excluded_headers = ['content-encoding', 'content-length', 'transfer-encoding', 'connection', 'content-type']
    for name, value in resp.raw.headers.items():
        if name.lower() not in excluded_headers:
            response.headers[name] = value
    return response


@gateway_bp.route('/api/billing', methods=['POST'], strict_slashes=False)
def proxy_to_billing():
    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json"}), 400

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400

    required_fields = ["user_id", "number_of_items", "total_amount"]
    missing_fields = [field for field in required_fields if field not in data]
    
    if missing_fields:
        return jsonify({"error": f"Missing required fields: {', '.join(missing_fields)}"}), 400

    try:
        number_of_items = int(data["number_of_items"])
        total_amount = float(data["total_amount"])
        if number_of_items <= 0 or total_amount < 0:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({"error": "number_of_items must be positive and total_amount must be non-negative"}), 400

    try:
        publish_to_rabbitmq(request.get_data())
        return jsonify({"message": "Message posted"}), 200
    except (pika.exceptions.AMQPError, OSError):
        return jsonify({"error": "Billing queue unavailable"}), 503
