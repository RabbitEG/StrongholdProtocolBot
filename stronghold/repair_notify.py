"""Best-effort local wakeup. The committed database remains the only source of work."""

from pathlib import Path
import socket


def socket_path(database: Path) -> str:
    return str(database.resolve()) + "-repair.sock"


def notify(database: Path) -> None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.setblocking(False)
            client.sendto(b"!", socket_path(database))
    except (OSError, AttributeError):
        # Optional service offline, or a wakeup already queued. Never delay a QQ request.
        pass
