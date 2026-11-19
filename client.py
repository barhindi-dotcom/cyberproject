import socket


class Client:
    def __init__(self, host="127.0.0.1", port=5000):
        self.address = (host, port)

    def ping(self):
        with socket.create_connection(self.address, timeout=5) as connection:
            connection.sendall(b"PING\n")
            with connection.makefile("rb") as messages:
                if messages.readline(64) != b"PONG\n":
                    raise ValueError("Server did not return PONG.")
        return "PONG"


if __name__ == "__main__":
    try:
        print(Client().ping())
    except (OSError, ValueError) as error:
        raise SystemExit(f"Ping failed: {error}") from None
