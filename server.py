import socket


class Server:
    def __init__(self, host="127.0.0.1", port=5000):
        self.address = (host, port)

    def serve_forever(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(self.address)
            listener.listen()
            print(f"Listening on {listener.getsockname()}", flush=True)

            while True:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(5)
                    try:
                        with connection.makefile("rb") as messages:
                            request = messages.readline(64)
                        if request == b"PING\n":
                            connection.sendall(b"PONG\n")
                        elif request:
                            connection.sendall(b"ERROR\n")
                    except OSError:
                        print("Client connection interrupted.", flush=True)


if __name__ == "__main__":
    try:
        Server().serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
