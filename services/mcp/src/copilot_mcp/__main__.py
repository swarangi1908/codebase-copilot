"""python -m copilot_mcp for Claude Desktop (stdio), or with --http for IDEs."""

import sys

from mcp.server.transport_security import TransportSecuritySettings

from copilot_mcp.server import server

LOCAL = ["localhost", "127.0.0.1"]


def main() -> None:
    if "--http" not in sys.argv:
        server.run("stdio")
        return
    # It listens on every interface because it runs in a container, whose port is only published
    # on this computer. Checking the Host header stops websites from reaching it through DNS.
    server.run(
        "streamable-http",
        host="0.0.0.0",
        port=8001,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[f"{host}:*" for host in LOCAL],
            allowed_origins=[f"http://{host}:*" for host in LOCAL],
        ),
    )


if __name__ == "__main__":
    main()
