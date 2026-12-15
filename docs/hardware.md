# Hardware

**English** · [Italiano](it/hardware.md)

smsgw talks to a USB modem through its serial AT command port. This page covers the hardware you need, the modems that have been tested, how to prepare the host and how to diagnose problems with the modem or the SIM.

## What you need

| Item | Requirements |
|---|---|
| USB modem | A 3G/4G USB modem that exposes a serial AT command port and supports SMS in PDU mode (`AT+CMGF=0`). For incoming SMS and delivery reports it should also support `AT+CNMI` notifications. |
| SIM card | SMS service active (and credit, if prepaid). PIN request disabled (see below). |
| Host | Linux (including Raspberry Pi) or Windows, with a free USB port. On a Raspberry Pi, a good power supply or a powered USB hub. |

smsgw drives **one modem at a time**: `SMSGW_MODEM` holds a single port. See [Configuration](configuration.md).

### SIM PIN

smsgw does not enter a PIN. At start-up it sends `AT+CPIN?` and continues only if the answer is `+CPIN: READY`. If the SIM asks for a PIN or PUK, the modem is reported as unavailable and smsgw retries periodically (see [Troubleshooting](#troubleshooting)).

Disable the PIN request before using the SIM: put it in a phone and turn off the SIM lock in the phone's security settings. Alternatively, from a terminal on the modem's AT port (see [Test the port](#test-the-port)), with `<pin>` replaced by the current PIN:

```text
AT+CLCK="SC",0,"<pin>"
```

### SMS already on the SIM

smsgw stores incoming SMS on the SIM and, once each one is saved in its database, deletes it from the SIM. When it opens the modem it also imports any received SMS already present on the SIM or in the modem's own memory, and then deletes them. Do not use a SIM whose stored messages you want to keep. See [Receiving SMS](receiving.md).

### SIM number

Many SIMs do not store their own phone number (`AT+CNUM` returns nothing). In that case set it with `smsgw sim number`, as described in [Configuration](configuration.md).

## Tested modems

| | ZTE K3806-Z | Huawei K3806 |
|---|---|---|
| Branding | Vodafone | Vodafone |
| USB ID in CD-ROM mode | `19d2:1013` | `12d1:14ad` |
| USB ID in modem mode | `19d2:1015` | `12d1:14ae` |
| Linux ports | `ttyACM0`, `ttyACM1` | `ttyUSB0`, `ttyUSB1` |
| Kernel driver | `cdc_acm` | `option` |
| Firmware | `EAGLE_R1.5.3.8_C` | `31.116.30.00.11` |
| Sending with smsgw | Works: single-part and multi-part messages, GSM-7 and UCS-2 (including emoji) | Not verified (sending verified with other software) |
| Delivery reports | Work (`DELIVERED` a few seconds after sending) | Not verified |
| Receiving with smsgw | Works, including multi-part messages and alphanumeric senders | Not verified |
| OTP | Works | Not verified |

Notes:

- Both modems show up as a CD-ROM when plugged in and must be switched to modem mode with `usb_modeswitch` (see below).
- Both answer AT commands on both of their ports.
- Both registered on the network in 3G. With some SIMs the ZTE registers in 2G (GSM).
- The ZTE accepts text and PDU mode and `AT+CNMI` notifications.
- The ZTE does not return the ICCID to `AT+CCID`, so `smsgw sim list` shows `ICCID -` for its SIM.
- By default the ZTE stores incoming SMS in its own memory (`ME`). smsgw switches it to the SIM (`AT+CPMS="SM","SM","SM"`) and imports anything left in the modem memory.

Other modems that meet the requirements above should work, but have not been tested. If yours is not in the table, add its modem-mode USB ID to the udev rule described below.

## Preparing the host on Linux

These steps apply both to a native installation and to Docker: the modem is always prepared on the host. The installer `deploy/install.sh` (see [Installation](installation.md#linux-with-systemd)) installs `usb-modeswitch`, the udev rule and the `smsgw` service user for you; the commands below show what it does and how to check it.

### 1. Switch the modem to modem mode

Most USB modems first appear as a virtual CD-ROM holding the vendor's Windows software. The `usb-modeswitch` package switches them to modem mode automatically when they are plugged in:

```sh
sudo apt install usb-modeswitch
```

Plug in the modem with the SIM inserted, wait about ten seconds and check its USB ID:

```sh
lsusb | grep -i -e 19d2 -e 12d1
```

For the tested modems you should see the modem-mode ID (`19d2:1015` or `12d1:14ae`). If you still see the CD-ROM ID (`19d2:1013` or `12d1:14ad`), unplug the modem, make sure `usb-modeswitch` is installed and plug it in again.

### 2. Keep ModemManager away from the modem

ModemManager, installed by default on many desktop and some server distributions, opens the ports of any modem it finds and sends its own AT commands. These mix with smsgw's commands and cause timeouts and wrong answers.

The rule `deploy/99-smsgw-modem.rules` sets `ID_MM_DEVICE_IGNORE=1` on the tested modems in modem mode (`19d2:1015` and `12d1:14ae`), which tells ModemManager to leave them alone. It does not affect any other device. Install it with:

```sh
sudo cp deploy/99-smsgw-modem.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger
```

Then unplug and plug in the modem again. For a different modem, add a line with its modem-mode vendor and product ID (from `lsusb`):

```text
ATTRS{idVendor}=="xxxx", ATTRS{idProduct}=="yyyy", ENV{ID_MM_DEVICE_IGNORE}="1"
```

To check whether ModemManager is running and whether it still sees the modem:

```sh
systemctl is-active ModemManager   # "inactive" or "unknown": nothing to do
mmcli -L                           # the modem must not be listed
```

If the host does not need ModemManager for anything else, you can also turn it off:

```sh
sudo systemctl disable --now ModemManager
```

### 3. Give smsgw access to the port

Modem ports (`/dev/ttyACM*`, `/dev/ttyUSB*`) belong to the `dialout` group. The user that runs smsgw must be a member:

| How you run smsgw | What to do |
|---|---|
| systemd service from `deploy/` | Nothing: the `smsgw` user is created in `dialout` and the unit sets `SupplementaryGroups=dialout`. |
| Docker (`compose.yaml`) | Nothing: the container is started with `group_add: dialout`. |
| Your own user | `sudo usermod -aG dialout $USER`, then log out and back in. |

### 4. Find the AT port

Port names such as `/dev/ttyACM0` can change when the modem is replugged or resets. Use the stable name under `/dev/serial/by-id/` instead:

```sh
ls -l /dev/serial/by-id/
```

```text
usb-ZTE_..._...-if00-port0 -> ../../ttyACM0
usb-ZTE_..._...-if01-port0 -> ../../ttyACM1
```

A modem usually exposes several interfaces, identified by `-ifNN` in the name. Only some of them accept AT commands; others may carry diagnostics or the data connection. Test each one as shown below and use one that answers `OK`. Both tested modems answer on both of their ports; on the ZTE K3806-Z use the one whose name ends in `-if01-port0`.

Put the full `/dev/serial/by-id/...` path in `SMSGW_MODEM` (native installation) or `SMSGW_DEVICE` (Docker). See [Configuration](configuration.md).

### Test the port

Stop smsgw first, if it is running (`sudo systemctl stop smsgw` or `docker compose stop`): two programs on the same port mix their commands and answers.

With the Python environment of a native installation (it includes `pyserial`), running as the `smsgw` user also checks the permissions:

```sh
sudo -u smsgw /opt/smsgw/venv/bin/python - /dev/serial/by-id/<port-name> <<'EOF'
import serial, sys, time
s = serial.Serial(sys.argv[1], 115200, timeout=1)
for cmd in (b"AT", b"AT+CPIN?", b"AT+CREG?", b"AT+CSQ"):
    s.write(cmd + b"\r")
    time.sleep(0.5)
    print(s.read(500))
EOF
```

Alternatively, use a terminal program such as `picocom` (exit with Ctrl-A Ctrl-X):

```sh
sudo apt install picocom
picocom -b 115200 /dev/serial/by-id/<port-name>
```

What to expect:

| Command | Good answer | Meaning |
|---|---|---|
| `AT` | `OK` | The port accepts AT commands. No answer: try another interface. |
| `AT+CPIN?` | `+CPIN: READY` | The SIM is ready. `SIM PIN` or `SIM PUK`: disable the PIN. An error: the SIM is missing or unreadable. |
| `AT+CREG?` | `+CREG: 0,1` or `+CREG: 0,5` | Registered on the home network (`1`) or roaming (`5`). |
| `AT+CSQ` | `+CSQ: <rssi>,<ber>` | Signal strength `rssi` from 0 to 31; `99` means unknown or no signal. |

## Windows

On Windows the modem appears as one or more COM ports.

1. Install the modem's driver. Many USB modems carry it on their built-in virtual CD-ROM; otherwise get it from the manufacturer. Windows needs a driver that exposes the AT interface as a COM port.
2. Open Device Manager and expand **Ports (COM & LPT)**. Note the COM ports that appear when you plug in the modem.
3. Close the vendor's connection manager software, if installed: a COM port can be opened by only one program at a time.
4. Test each port and set `SMSGW_MODEM` to the one that answers `OK`, for example `COM3`.

To test a port, from the Python environment where smsgw is installed:

```powershell
python -c "import serial, sys, time; s = serial.Serial(sys.argv[1], 115200, timeout=1); s.write(b'AT\r'); time.sleep(0.5); print(s.read(200))" COM3
```

COM port numbers can change if you plug the modem into a different USB port. If smsgw logs that the port cannot be opened, check Device Manager again.

## Modem on another machine

`SMSGW_MODEM` also accepts a `socket://<host>:<port>` address. The helper `tools/serial_bridge.py` (requires only `pyserial`) exposes a serial port over TCP, so smsgw can use a modem attached to another machine:

```sh
python3 tools/serial_bridge.py /dev/serial/by-id/<port-name> --port 7010
```

The bridge has no authentication: anyone who can reach its port controls the modem, including sending SMS and reading the SIM. It listens on `127.0.0.1` by default; reach it through an SSH tunnel, or use `--host` only with an address on a trusted network.

## Raspberry Pi

smsgw has been tested on a Raspberry Pi 2 Model B (32-bit, 1 GB RAM) running Raspberry Pi OS Lite based on Debian 13 "trixie", with Python 3.13 and the ZTE K3806-Z plugged directly into the Pi. Installation steps are in [Installation](installation.md).

### Power

A USB modem draws its highest current while transmitting, and more on 2G (GSM) than on 3G. If the supply cannot keep up, the modem can drop off the USB bus in the middle of a send.

- Use a good power supply for the Pi, of the rating recommended for your model.
- The USB ports of a Raspberry Pi provide limited current. On a Pi 2 the four ports together provide 600 mA by default, or 1.2 A with `max_usb_current=1` in `/boot/firmware/config.txt` and a supply of at least 2 A.
- If in doubt, connect the modem through a powered USB hub.

Check for under-voltage after sending a few messages:

```sh
vcgencmd get_throttled
```

`throttled=0x0` means no problem. Any other value means the supply voltage dropped or the Pi throttled; bit 0 (`0x1`) means under-voltage right now, bit 16 (`0x10000`) that it has happened since boot.

## Troubleshooting

### Where to read the logs

| How you run smsgw | Command |
|---|---|
| systemd service | `journalctl -u smsgw -f` |
| Docker | `docker compose logs -f smsgw` |
| `smsgw serve` in a terminal | Standard error of the process |

smsgw writes its log messages in Italian. Modem and worker lines come from the `smsgw.modem` and `smsgw.worker` loggers. The table lists the messages you are most likely to look for.

| Log message | Meaning |
|---|---|
| `porta aperta: <port>` | The serial port was opened. |
| `chiavetta pronta: <manufacturer> <model> rev <firmware>, IMEI ..., IMSI ...` | The modem answered and the SIM is ready. |
| `memoria degli SMS: SIM (prima: ...)` | SMS storage switched to the SIM. |
| `chiavetta registrata in rete (+CREG stat 1)` | Registered on the network: sending is enabled. |
| `chiavetta non registrata in rete (+CREG stat N): invii sospesi` | Not registered: messages stay queued. |
| `chiavetta non disponibile: <reason>; nuovo tentativo tra N s` | The modem cannot be used; smsgw closes the port and retries after N seconds. |
| `messaggio <id> inviato in N parti` | All parts of the message were accepted by the network. |
| `messaggio <id> parte N: rapporto TP-ST 0x00 (DELIVERED)` | Delivery report received for a part. |
| `messaggio <id>: <error>; resta in coda, invii sospesi per 30 s` | Temporary error: the message stays queued and sending pauses for 30 seconds. |
| `rapporti di consegna non disponibili: i messaggi resteranno PENDING fino alla scadenza` | Delivery reports are enabled but the modem refused them. |

### How smsgw recovers

- **Reconnection.** If the port disappears, cannot be opened or stops answering, smsgw closes it and tries again after 1 second, doubling the wait after each failure up to 30 seconds. After a successful connection the wait goes back to 1 second. Queued messages stay queued meanwhile.
- **Start-up checks.** On each connection smsgw sends `AT` up to 3 times, then `AT+CPIN?`. If the SIM answers "busy" (common just after power-on), it retries up to 5 times, one second apart.
- **Network registration.** smsgw checks `AT+CREG?` every 10 seconds and sends only while the modem is registered (home network or roaming).
- **Interrupted sends.** A part handed to the modem without a confirmation (for example because the modem disconnected) may have been sent. smsgw sends it again on the next attempt, but counts each interrupted attempt: after 3, the message becomes `UNDELIVERABLE` instead of being sent over and over. The recipient may therefore receive the same text more than once.
- **Expiry.** Messages still `NEW` or `PENDING` 48 hours after they were accepted become `EXPIRED`. With `SMSGW_MODEM` set, this check keeps running while the modem is disconnected.

### Modem not detected

| Symptom | Cause and fix |
|---|---|
| No `porta aperta` or `chiavetta` lines at all; messages stay `NEW` | `SMSGW_MODEM` is empty. Without it smsgw accepts and queues messages but never sends them. Set it (see [Configuration](configuration.md)). |
| `chiavetta non disponibile: ... could not open port ... No such file or directory` | Wrong path, or the modem is still in CD-ROM mode. Check `lsusb` and `ls -l /dev/serial/by-id/`. |
| `chiavetta non disponibile: ... Permission denied` | The smsgw user is not in the `dialout` group. |
| `chiavetta non disponibile: ... Access is denied` (Windows) | Another program, often the vendor's connection manager, holds the COM port. |
| `chiavetta non disponibile: la chiavetta non risponde ad AT` | The port is not the AT port, or another program is using it. Try the other interfaces and check ModemManager. |
| With Docker, the container does not start | `SMSGW_DEVICE` is not set in `.env`, or the device does not exist when the container starts. |

### Port busy because of ModemManager

On Linux two programs can open the same serial port at the same time without an error. If ModemManager also uses the modem, smsgw receives answers meant for ModemManager and misses its own. Typical signs are repeated `nessuna risposta in tempo` (no answer in time) or `la chiavetta non risponde ad AT` errors, followed by reconnections, on a modem that answers fine when tested alone.

Check with `mmcli -L`. If the modem is listed, install or extend the udev rule (see [Keep ModemManager away from the modem](#2-keep-modemmanager-away-from-the-modem)), replug the modem, or disable ModemManager. Also make sure no terminal program (`picocom`, `minicom`, the test script) is still connected to the port.

### SIM not ready or not registered

| Log message | Cause and fix |
|---|---|
| `SIM non pronta: SIM PIN` or `SIM PUK` | The SIM asks for a PIN. Disable it (see [SIM PIN](#sim-pin)). |
| `SIM assente o non leggibile (...)` | No SIM, SIM inserted the wrong way, or faulty SIM. |
| `IMSI non leggibile` | The modem does not return the SIM identity. Reseat the SIM and restart. |
| `chiavetta non registrata in rete (+CREG stat N)` | The modem is not on the network. `0`: not searching; `2`: searching; `3`: registration denied (SIM not active or barred); `4`: unknown. |

If registration fails, check the signal with `AT+CSQ`, move the modem (a short USB extension cable helps), make sure the SIM is active, and check that your operator offers, at that location, a radio technology the modem supports (2G, 3G or 4G).

### SMS not received

- smsgw reads the SIM memory when it opens the modem, whenever the modem signals a new SMS (`+CMTI`), and in any case every 60 seconds. If the modem refuses notifications, the log shows `la chiavetta rifiuta +CNMI: niente rapporti di consegna, SMS in arrivo letti a intervalli` and SMS are picked up only by the 60-second reading.
- Received SMS are deleted from the SIM after they are saved: look for them with `GET /received-messages`, not on the SIM.
- A message in several parts appears when all its parts have arrived. If some parts are still missing after 24 hours, it appears with the parts received so far and the log shows `messaggio ricevuto ... incompleto: mancano le parti ...`.
- `lettura degli SMS ricevuti non riuscita: ...` means the modem refused to list its memory. `la chiavetta rifiuta la memoria della SIM` means it refused to store SMS on the SIM; smsgw keeps the modem's current memory and tries again at each reading.
- `SMS ricevuto illeggibile (...), messo in quarantena` means a message could not be decoded. It is kept apart and removed from the SIM the second time it is read unchanged.
- `+CMGL: PDU dell'SMS N di lunghezza diversa da quella attesa` means the listing was garbled, usually by a notification arriving in the middle. The SMS is left on the SIM and read again later.
- If messages are saved but your application is not notified, check the callback settings in [Receiving SMS](receiving.md).

### Delivery reports missing

Without a delivery report a message stays `PENDING` and becomes `EXPIRED` after 48 hours.

- `SMSGW_DELIVERY_REPORTS=0` turns delivery reports off: smsgw does not request them.
- `rapporti di consegna non disponibili: i messaggi resteranno PENDING fino alla scadenza` or `la chiavetta rifiuta i rapporti di consegna in +CNMI`: the modem does not forward reports. Try another modem.
- `rapporto senza parte corrispondente: ...`: a report arrived but matches no message sent from this SIM, for example one sent before the database was reset.
- A report with a status from `0x00` to `0x02` marks the part as delivered. A status between `0x20` and `0x3F` is temporary: the network is still trying and the message stays `PENDING`. Any other status makes it `UNDELIVERABLE`.
- Some operators or recipient networks do not return reports. In that case nothing on the modem side can fix it.

### Modem disconnects

If the log shows `chiavetta non disponibile` right after a send, often followed by `invio precedente interrotto, la parte può essere già partita (tentativo N di 3)` (previous send interrupted, the part may already have been sent), the modem dropped off USB during transmission.

- **Power.** The most likely cause on a Raspberry Pi or a laptop. Use a powered USB hub and check `vcgencmd get_throttled` (see [Power](#power)).
- **USB passthrough.** Disconnections have been seen with the modem attached to WSL through `usbipd`, and not with the same modem and SIM plugged directly into a Raspberry Pi. Prefer a direct connection.
- **Cable and port.** Avoid long or unpowered extension cables and loose ports.
- **Docker.** The device is mapped when the container starts. If the modem is unplugged and plugged in again, run `docker compose restart` once it is back.

smsgw reconnects by itself (see [How smsgw recovers](#how-smsgw-recovers)) and resumes sending from the first part that was not confirmed.

## See also

- [Installation](installation.md)
- [Configuration](configuration.md)
- [Receiving SMS](receiving.md)
- [API reference](api.md)
- [Compatibility with openapi.com](compatibility.md)
