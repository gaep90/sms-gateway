# Installation

**English** · [Italiano](it/installazione.md)

smsgw runs as a single process: an HTTP API plus a worker that drives one USB modem. Pick the method that fits your host.

| Method | Best for | Needs |
|---|---|---|
| [Demo with a simulated modem](#try-it-without-hardware) | Evaluating the API, developing an integration | Docker with Compose |
| [Docker with a real modem](#docker-with-a-real-modem) | Linux hosts that already run containers | Linux, Docker with Compose, `usb-modeswitch` on the host |
| [Linux with systemd](#linux-with-systemd) | A dedicated Debian, Ubuntu or Raspberry Pi OS machine | `apt`, Python 3.11+, `sudo` |
| [Manual install with pip](#manual-install-with-pip) | Other distributions, Windows, custom setups | Python 3.11+ |
| [Modem on another machine](#modem-on-another-machine) | The modem is plugged into a different machine than the gateway | Python 3 and `pyserial` on the modem's Linux machine, SSH |

## Requirements

- **A supported USB modem** with an AT command port that can send SMS in PDU mode. See [Hardware](hardware.md) for tested models. smsgw uses one modem at a time.
- **A SIM card with the PIN disabled.** smsgw does not enter PIN codes: if the SIM does not report `READY`, the modem is not used and messages stay queued until they expire after 48 hours. Disable the PIN by putting the SIM in a phone first.
- **Python 3.11 or later**, or **Docker** with the Compose plugin.
- Recipients must be Italian mobile numbers (`+39`).

Get the code:

```sh
git clone https://github.com/gaep90/sms-gateway.git
cd sms-gateway
```

## Try it without hardware

`compose.demo.yaml` starts two containers: a simulated modem that answers AT commands like a real one, and the gateway connected to it over TCP. Nothing is actually transmitted.

Start it (the first run builds the image):

```sh
docker compose -f compose.demo.yaml up -d
```

Create an access token. It is printed once, so copy it:

```sh
docker compose -f compose.demo.yaml exec smsgw smsgw token add myapp
```

Send a test SMS:

```sh
TOKEN=<your-token>
curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"recipient": "+393331234567", "message": "Hello from smsgw"}' \
     http://127.0.0.1:8080/IT-messages
```

The response contains the message id in `data.id`. Check its state, which moves to `DELIVERED` within a few seconds:

```sh
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/messages/<id>
```

Open <http://127.0.0.1:8080/docs> for the interactive API reference. Click **Authorize** and paste the token to try the endpoints from the browser.

Stop the demo with `docker compose -f compose.demo.yaml down`. Add `-v` to delete its data volume as well.

## Docker with a real modem

`compose.yaml` runs the gateway with the modem passed into the container as `/dev/modem`. This requires a Linux host: Docker Desktop on Windows and macOS cannot pass a USB serial device to a container.

### 1. Prepare the host

Most USB modems first appear as a CD-ROM drive. `usb-modeswitch` switches them to modem mode automatically, and it must run on the host:

```sh
sudo apt install usb-modeswitch
```

ModemManager, if installed, opens modem ports and sends its own AT commands, which interfere with the gateway. Install the udev rule that tells it to ignore the supported modems:

```sh
sudo cp deploy/99-smsgw-modem.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger
```

The rule lists the tested modems by USB ID. For another modem, add a line with its vendor and product ID in modem mode (from `lsusb`). If the host does not need ModemManager at all, you can disable it instead: `sudo systemctl disable --now ModemManager`.

### 2. Find the AT port

Plug in the modem with the SIM and wait about ten seconds for the mode switch. Then list the ports by their stable names:

```sh
ls -l /dev/serial/by-id/
```

A modem usually exposes more than one port. On the ZTE K3806-Z the AT port is the one whose name contains `-if01`. Always use the `/dev/serial/by-id/...` name rather than `/dev/ttyACM0`: if the modem resets it can come back as `ttyACM2`, while the `by-id` name stays the same.

To confirm which port answers, build the image and send `AT` to a candidate port:

```sh
docker build -t smsgw:latest .
docker run --rm --entrypoint python \
  --device /dev/serial/by-id/<port-name>:/dev/modem smsgw:latest -c "
import serial, time
s = serial.Serial('/dev/modem', 115200, timeout=1)
s.write(b'AT\r'); time.sleep(0.5); print(s.read(200))"
```

The AT port prints `b'AT\r\r\nOK\r\n'` or `b'\r\nOK\r\n'`.

### 3. Configure and start

Create a `.env` file next to `compose.yaml`:

```sh
SMSGW_DEVICE=/dev/serial/by-id/<port-name>
```

`compose.yaml` also passes `SMSGW_DELIVERY_REPORTS`, `SMSGW_RECEIVE_URL`, `SMSGW_RECEIVE_HEADERS` and `SMSGW_RECEIVE_RETRY` from the same file. See [Configuration](configuration.md).

Start the gateway and create a token:

```sh
docker compose up -d
docker compose exec smsgw smsgw token add myapp
docker compose logs -f
```

How the container is set up:

| Item | Value |
|---|---|
| API address | `127.0.0.1:8080` on the host |
| Data | Named volume `smsgw-data`, mounted at `/data` (database `/data/smsgw.db`) |
| Process user | `smsgw` (UID 10001), member of `dialout` |
| Restart policy | `unless-stopped` |
| Health check | The HTTP service answers on port 8080 (`docker compose ps` shows `healthy`) |

The container joins the group that owns the serial port on the host, so it can open it. The default is GID 20, `dialout` on Debian, Ubuntu and Raspberry Pi OS. If your distribution uses another group (Fedora: `dialout` is 18; Arch: `uucp`), set its number in `.env`: `SMSGW_DEVICE_GID=$(stat -c %g /dev/serial/by-id/<port-name>)`.

Docker resolves the `by-id` link when it creates the container. If the modem reappears under a different device node, for example after being unplugged, recreate the container:

```sh
docker compose up -d --force-recreate
```

Other `smsgw` commands run the same way, for example `docker compose exec smsgw smsgw sim list`.

### Update

```sh
git pull
docker compose up -d --build
```

The database stays in the volume and its schema is upgraded automatically at startup.

### Back up the database

The image has no `sqlite3` command-line tool; use Python's online backup, which is safe while the gateway runs:

```sh
docker compose exec smsgw python -c "
import sqlite3
sqlite3.connect('/data/smsgw.db').backup(sqlite3.connect('/data/backup.db'))"
docker compose cp smsgw:/data/backup.db ./smsgw-backup.db
```

## Linux with systemd

`deploy/install.sh` installs or updates smsgw as a systemd service on Debian, Ubuntu and Raspberry Pi OS. The distribution must provide Python 3.11 or later (`python3 --version`).

### 1. Find the AT port

Plug in the modem with the SIM, wait about ten seconds, and follow [Find the AT port](#2-find-the-at-port) above to identify it under `/dev/serial/by-id/`. To test a port without Docker, run the Python lines of that snippet with any Python that has `pyserial` installed, as a user in the `dialout` group, replacing `/dev/modem` with the `by-id` path.

### 2. Run the installer

From the cloned repository:

```sh
sudo apt update
sudo SMSGW_MODEM=/dev/serial/by-id/<port-name> sh deploy/install.sh
```

The script:

1. installs `python3-venv`, `usb-modeswitch` and `sqlite3`;
2. creates the system user `smsgw`, member of `dialout`;
3. copies the code to `/opt/smsgw/src` and installs it in a virtual environment at `/opt/smsgw/venv`;
4. installs the udev rule that keeps ModemManager away from the modem;
5. creates `/etc/smsgw/smsgw.env` from `deploy/smsgw.env.example`, with `SMSGW_MODEM` set to the port you passed (only if the file does not exist yet);
6. installs, enables and restarts the `smsgw` service, and prints its status.

If you omit `SMSGW_MODEM`, set it later in `/etc/smsgw/smsgw.env` and run `sudo systemctl restart smsgw`.

| Item | Path |
|---|---|
| Code | `/opt/smsgw/src` |
| Python environment | `/opt/smsgw/venv` |
| Configuration | `/etc/smsgw/smsgw.env` (owner `root`, group `smsgw`, mode 640) |
| Database | `/var/lib/smsgw/smsgw.db` |
| Service unit | `/etc/systemd/system/smsgw.service` |
| Udev rule | `/etc/udev/rules.d/99-smsgw-modem.rules` |

The service listens on `127.0.0.1:8080` by default. The gateway does not provide HTTPS: to reach it from other machines, publish it through a reverse proxy with TLS or a VPN rather than binding it to a public address. See [Configuration](configuration.md).

### 3. Create a token

`smsgw` commands must run as the `smsgw` user and against the service's database. A convenient alias:

```sh
alias smsgw='sudo -u smsgw SMSGW_DB=/var/lib/smsgw/smsgw.db /opt/smsgw/venv/bin/smsgw'
smsgw token add myapp       # printed once: copy it now
smsgw sim list
```

### 4. Check the service

```sh
systemctl status smsgw
journalctl -u smsgw -f
```

After startup the log reports the SIM it found and that the modem is registered on the network.

Validate a request without sending anything, using `dryRun`:

```sh
TOKEN=<your-token>
curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"recipient": "+393331234567", "message": "Test", "options": {"dryRun": true}}' \
     http://127.0.0.1:8080/IT-messages
```

The response has `"state": "NEW"` and nothing is transmitted. Remove the `options` field and use your own number to send a real SMS, while watching the log.

### Update

Get the new code and run the installer again from the repository folder:

```sh
git pull
sudo sh deploy/install.sh
```

The script never touches the database, and leaves `/etc/smsgw/smsgw.env` unchanged if it exists. The service runs `smsgw db init` before every start, so the database schema is upgraded automatically.

### Back up the database

You can copy the database while the service is running:

```sh
sudo -u smsgw sqlite3 /var/lib/smsgw/smsgw.db ".backup /var/lib/smsgw/backup.db"
```

## Raspberry Pi notes

smsgw has been installed with `deploy/install.sh` on a Raspberry Pi 2 Model B (32-bit, 1 GB RAM) running Raspberry Pi OS Lite based on Debian 13, with a ZTE K3806-Z. The 32-bit OS works; the dependencies install from piwheels without compiling.

Power is the main concern. USB modems draw current peaks while transmitting, and the Pi's USB ports supply little current:

- On the Pi 2 the four USB ports together supply 600 mA, or 1.2 A with `max_usb_current=1` in `/boot/firmware/config.txt` and a power supply of 2 A or more.
- A **powered USB hub** is the safest option.
- `vcgencmd get_throttled` should print `throttled=0x0`. Any other value means the supply voltage dropped.
- If the modem drops off the USB bus right after a send, suspect the power supply. The log shows the modem becoming unavailable, and the gateway retries the message (at most 3 interrupted attempts, after which the message is marked `UNDELIVERABLE`).

Send a real test SMS right after installation to check that the modem stays connected while transmitting.

## Manual install with pip

Use this method on any OS where no other method fits, including Windows.

### Linux

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install .
export SMSGW_DB=$PWD/data/smsgw.db
export SMSGW_MODEM=/dev/serial/by-id/<port-name>
smsgw db init
smsgw token add myapp
smsgw serve
```

On Linux, your user needs access to the serial port: `sudo usermod -aG dialout $USER`, then log out and back in. The ModemManager notes in [Prepare the host](#1-prepare-the-host) apply here too.

### Windows

In PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install .
$env:SMSGW_MODEM = "COM3"
smsgw db init
smsgw token add myapp
smsgw serve
```

Set `SMSGW_MODEM` to the COM port of the modem's AT interface, as shown in Device Manager. Windows needs a driver that exposes that interface as a COM port.

### Notes

- `SMSGW_DB` defaults to `data/smsgw.db`, relative to the current directory. Set an absolute path if you start smsgw from different folders.
- The service listens on `127.0.0.1:8080` by default (`SMSGW_HOST`, `SMSGW_PORT`).
- Without `SMSGW_MODEM` the API runs and accepts messages, which stay queued until a modem is configured.
- To run with the simulated modem, start it in one terminal and point the gateway at it from another:

  ```sh
  smsgw simulator --port 7001
  SMSGW_MODEM=socket://127.0.0.1:7001 smsgw serve
  ```

All variables are listed in [Configuration](configuration.md).

## Modem on another machine

`tools/serial_bridge.py` exposes a serial port over TCP, so the gateway can use a modem plugged into another Linux machine (or WSL). It needs only Python 3 and `pyserial` on the machine with the modem:

```sh
python3 tools/serial_bridge.py /dev/serial/by-id/<port-name> --port 7010
```

| Option | Default | Meaning |
|---|---|---|
| `device` | (required) | Serial port of the modem |
| `--port` | `7010` | TCP port to listen on |
| `--host` | `127.0.0.1` | Address to listen on |
| `--baudrate` | `115200` | Serial speed |

The bridge accepts one connection at a time and has no authentication: anyone who reaches the port controls the modem, can send SMS and read the SIM. For this reason it listens on `127.0.0.1` only. To use it from the gateway machine, open an SSH tunnel:

```sh
ssh -N -L 7010:127.0.0.1:7010 <user>@<modem-host>
```

Then point the gateway at the tunnel:

```sh
SMSGW_MODEM=socket://127.0.0.1:7010 smsgw serve
```

With the systemd service, set the same value in `/etc/smsgw/smsgw.env` and restart it.

Use `--host` with another address only on a network you fully trust.

### WSL

On Windows you can attach the modem to WSL with [usbipd-win](https://github.com/dorssel/usbipd-win). From an administrator PowerShell:

```powershell
usbipd list
usbipd bind --busid <busid>
usbipd attach --wsl --busid <busid>
```

The modem then appears in WSL under `/dev/serial/by-id/`. Run smsgw inside WSL, or run the bridge there and connect to it from the gateway. Modems attached through usbipd have been seen to disconnect while transmitting, so prefer a native Linux host for production.

## Next steps

1. Set delivery reports, the received-SMS callback and other options in [Configuration](configuration.md).
2. Send messages and read their state with the [API](api.md). A Postman collection is available in `tools/postman/`.
3. Collect incoming SMS: [Receiving SMS](receiving.md).

## See also

- [Configuration](configuration.md)
- [API reference](api.md)
- [Receiving SMS](receiving.md)
- [Hardware](hardware.md)
- [Compatibility with openapi.com](compatibility.md)
