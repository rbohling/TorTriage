"""Ting-style relay-pair RTT estimates using a dedicated Tor client."""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import socks
from stem import ControllerError
from stem.connection import AuthenticationFailure
from stem.control import Controller, EventType, Listener

from .models import CircuitInfo, LinkDelay


_FINGERPRINT = re.compile(r"^[0-9A-Fa-f]{40}$")


def _fingerprint(value: str) -> str:
    fingerprint = value.removeprefix("$").split("~", 1)[0].upper()
    if not _FINGERPRINT.fullmatch(fingerprint):
        raise ValueError(f"Invalid relay fingerprint: {value}")
    return fingerprint


@dataclass(frozen=True)
class TingConfig:
    control_port: int
    proxy: str
    w: str
    z: str
    echo_host: str
    echo_port: int
    samples: int = 20
    timeout: float = 30.0

    def __post_init__(self) -> None:
        _fingerprint(self.w)
        _fingerprint(self.z)
        proxy = urlparse(self.proxy)
        if (proxy.scheme != "socks5h" or proxy.hostname != "127.0.0.1"
                or proxy.port is None or proxy.username or proxy.password):
            raise ValueError("Ting requires a dedicated loopback socks5h proxy without credentials.")
        if not (1 <= self.control_port <= 65535 and 1 <= self.echo_port <= 65535):
            raise ValueError("Ting control and echo ports must be between 1 and 65535.")
        if self.samples < 1 or self.timeout <= 0 or not self.echo_host:
            raise ValueError("Ting requires a host, positive sample count, and positive timeout.")
        if _fingerprint(self.w) == _fingerprint(self.z):
            raise ValueError("Ting W and Z must be different relays.")


class TingProbe:
    """Attach only our authenticated probe streams to explicitly built circuits."""

    def __init__(self, config: TingConfig):
        self.config = config
        self.controller: Controller | None = None
        self._previous_unattached: str | None = None
        self._lock = threading.Lock()
        self._streams: dict[str, str] = {}
        self._errors: dict[str, str] = {}

    def __enter__(self) -> TingProbe:
        controller = Controller.from_port("127.0.0.1", self.config.control_port)
        try:
            controller.authenticate()
            port = urlparse(self.config.proxy).port
            if ("127.0.0.1", port) not in controller.get_listeners(Listener.SOCKS):
                raise ValueError("Ting control port does not own the specified SOCKS listener.")
            self._previous_unattached = controller.get_conf("__LeaveStreamsUnattached")
            controller.add_event_listener(self._on_stream, EventType.STREAM)
            controller.set_conf("__LeaveStreamsUnattached", "1")
        except (ControllerError, AuthenticationFailure, OSError, ValueError):
            controller.close()
            raise
        self.controller = controller
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        controller, self.controller = self.controller, None
        if controller is not None:
            try:
                if self._previous_unattached is None:
                    controller.reset_conf("__LeaveStreamsUnattached")
                else:
                    controller.set_conf("__LeaveStreamsUnattached", self._previous_unattached)
            finally:
                controller.close()

    def _on_stream(self, event) -> None:
        if event.status != "NEW":
            return
        username = (getattr(event, "keyword_args", None) or {}).get("SOCKS_USERNAME")
        with self._lock:
            circuit_id = self._streams.get(username)
        controller = self.controller
        if circuit_id is None or controller is None:
            return
        try:
            controller.attach_stream(event.id, circuit_id)
        except (ControllerError, OSError) as exc:
            with self._lock:
                self._errors[username] = str(exc)
            try:
                controller.close_stream(event.id)
            except ControllerError as close_error:
                with self._lock:
                    self._errors[username] += f"; close failed: {close_error}"

    def _circuit_minimum(self, path: list[str]) -> float:
        controller = self.controller
        if controller is None:
            raise RuntimeError("Ting probe is not connected.")
        circuit_id = controller.new_circuit(path, await_build=True, timeout=self.config.timeout)
        username = f"tortriage-ting-{secrets.token_hex(8)}"
        with self._lock:
            self._streams[username] = circuit_id
        try:
            proxy = urlparse(self.config.proxy)
            with socks.socksocket() as sock:
                sock.set_proxy(socks.SOCKS5, proxy.hostname, proxy.port, rdns=True,
                               username=username, password=secrets.token_hex(8))
                sock.settimeout(self.config.timeout)
                try:
                    sock.connect((self.config.echo_host, self.config.echo_port))
                    timings = []
                    for _ in range(self.config.samples):
                        start = time.perf_counter()
                        sock.sendall(b"!")
                        if sock.recv(1) != b"!":
                            raise OSError("Echo server returned an invalid response or closed the stream.")
                        timings.append((time.perf_counter() - start) * 1000)
                    sock.sendall(b"X")
                    return min(timings)
                except OSError as exc:
                    with self._lock:
                        reason = self._errors.get(username)
                    if reason:
                        raise OSError(f"Could not attach probe stream: {reason}") from exc
                    raise
        finally:
            with self._lock:
                self._streams.pop(username, None)
                self._errors.pop(username, None)
            controller.close_circuit(circuit_id)

    def measure_pair(self, source: str, destination: str) -> LinkDelay:
        try:
            w, x, y, z = map(_fingerprint, (self.config.w, source, destination, self.config.z))
            if len({w, x, y, z}) != 4:
                raise ValueError("W, Z, and the two measured relays must be distinct.")
            xy = self._circuit_minimum([w, x, y, z])
            x_only = self._circuit_minimum([w, x, z])
            y_only = self._circuit_minimum([w, y, z])
            return LinkDelay(source, destination, round(xy - x_only / 2 - y_only / 2, 2))
        except (ControllerError, OSError, ValueError) as exc:
            return LinkDelay(source, destination, reason=f"{type(exc).__name__}: {exc}")

    def measure(self, circuit: CircuitInfo) -> list[LinkDelay]:
        if circuit.attribution != "verified" or not all((circuit.entry, circuit.middle, circuit.exit)):
            return []
        assert circuit.entry is not None and circuit.middle is not None and circuit.exit is not None
        return [
            self.measure_pair(circuit.entry, circuit.middle),
            self.measure_pair(circuit.middle, circuit.exit),
        ]
