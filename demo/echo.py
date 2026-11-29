"""Small TCP echo endpoint for the private Shadow network."""

import socketserver


class EchoHandler(socketserver.BaseRequestHandler):
    def handle(self):
        while True:
            data = self.request.recv(1)
            if not data or data == b"X":
                return
            self.request.sendall(data)


class EchoServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    with EchoServer(("0.0.0.0", 16667), EchoHandler) as server:
        server.serve_forever()
