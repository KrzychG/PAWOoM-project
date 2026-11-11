import os
from py_eureka_client.eureka_client import EurekaClient


def build_eureka_client(default_service_name: str, default_port: int) -> EurekaClient:
    """Create a EurekaClient configured from environment variables."""
    eureka_server = os.getenv("EUREKA_SERVER_URL", "http://127.0.0.1:8761").rstrip("/")
    return EurekaClient(
        eureka_server=eureka_server,
        eureka_context="/eureka",
        app_name=os.getenv("SERVICE_NAME", default_service_name),
        instance_ip=os.getenv("INSTANCE_IP", "127.0.0.1"),
        instance_host=os.getenv("INSTANCE_HOST", "localhost"),
        instance_port=int(os.getenv("SERVICE_PORT", str(default_port))),
        strict_service_error_policy=False,
    )
