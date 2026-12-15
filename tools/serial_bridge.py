"""Serial port to TCP bridge, to use a real modem from another machine.

Useful when the modem is attached to WSL (or another Linux machine) and the gateway
runs elsewhere: the gateway opens it with SMSGW_MODEM=socket://<host>:<port>.
One connection at a time, no authentication: whoever reaches the port controls the
modem (sends SMS, reads the SIM). That is why it listens on 127.0.0.1 only; to use it
from another machine prefer an SSH tunnel, or --host with an address on a trusted network.
Requires only pyserial.

    python3 tools/serial_bridge.py /dev/ttyACM0 --port 7010
"""

from __future__ import annotations

import argparse
import select
import socket

import serial


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("device")
    parser.add_argument("--port", type=int, default=7010)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--baudrate", type=int, default=115200)
    args = parser.parse_args()

    ser = serial.Serial(args.device, args.baudrate, timeout=0)
    with socket.create_server((args.host, args.port)) as server:
        print(f"{args.device} on tcp://{args.host}:{args.port}", flush=True)
        while True:
            conn, peer = server.accept()
            print(f"connected {peer}", flush=True)
            with conn:
                while True:
                    ready, _, _ = select.select([conn, ser], [], [], 0.5)
                    if conn in ready:
                        data = conn.recv(4096)
                        if not data:
                            break
                        ser.write(data)
                    if ser in ready:
                        data = ser.read(4096)
                        if data:
                            conn.sendall(data)
            print("disconnected", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
