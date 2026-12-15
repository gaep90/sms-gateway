"""Ponte porta seriale → TCP, per provare una chiavetta vera da un'altra macchina.

Serve quando la chiavetta è collegata a WSL (o a un'altra macchina Linux) e il gateway
gira altrove: il gateway la apre con SMSGW_MODEM=socket://<host>:<porta>.
Una connessione alla volta, senza autenticazione: chi raggiunge la porta comanda la
chiavetta (invia SMS, legge la SIM). Per questo ascolta solo su 127.0.0.1; per usarlo da
un'altra macchina meglio un tunnel SSH, oppure --host con un indirizzo di una rete fidata.
Richiede solo pyserial.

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
        print(f"{args.device} su tcp://{args.host}:{args.port}", flush=True)
        while True:
            conn, peer = server.accept()
            print(f"connesso {peer}", flush=True)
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
            print("disconnesso", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
