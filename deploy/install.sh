#!/bin/sh
# Installs or updates the gateway as a systemd service (docs/installation.md).
# Run it with sudo from the root of the source tree on the target machine:
#
#   sudo SMSGW_MODEM=/dev/serial/by-id/...-if01 sh deploy/install.sh
#
# SMSGW_MODEM is only used on the first install, to write /etc/smsgw/smsgw.env:
# an existing file is left untouched. The database is never touched.
set -eu

[ "$(id -u)" -eq 0 ] || { echo "must be run with sudo" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd)
DEST=/opt/smsgw

echo "== packages"
apt-get install -y python3-venv usb-modeswitch sqlite3

echo "== smsgw user"
if ! id smsgw >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/smsgw --no-create-home \
            --shell /usr/sbin/nologin --groups dialout smsgw
fi

echo "== code in $DEST/src"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST/src" ]; then
    rm -rf "$DEST/src.new"
    mkdir "$DEST/src.new"
    # Solo il codice: niente segreti di prova (tests/.env), database (data/), .venv, .git
    (cd "$SRC" && tar -cf - --exclude=./.git --exclude=./.venv --exclude=./data \
        --exclude=./tests/.env --exclude='*.db' --exclude='__pycache__' --exclude='*.egg-info' .) \
        | tar -xf - -C "$DEST/src.new"
    rm -rf "$DEST/src"
    mv "$DEST/src.new" "$DEST/src"
fi

echo "== Python environment in $DEST/venv"
[ -x "$DEST/venv/bin/python" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q "$DEST/src"
# Stessa versione del pacchetto anche dopo un aggiornamento del codice: si reinstalla
"$DEST/venv/bin/pip" install -q --no-deps --force-reinstall "$DEST/src"

echo "== udev rules"
install -m 644 "$DEST/src/deploy/99-smsgw-modem.rules" /etc/udev/rules.d/
udevadm control --reload
udevadm trigger --subsystem-match=tty

echo "== configuration /etc/smsgw/smsgw.env"
mkdir -p /etc/smsgw
if [ ! -e /etc/smsgw/smsgw.env ]; then
    install -m 640 -o root -g smsgw "$DEST/src/deploy/smsgw.env.example" /etc/smsgw/smsgw.env
    if [ -n "${SMSGW_MODEM:-}" ]; then
        sed -i "s|^SMSGW_MODEM=.*|SMSGW_MODEM=$SMSGW_MODEM|" /etc/smsgw/smsgw.env
    else
        echo "WARNING: SMSGW_MODEM not given, set it in /etc/smsgw/smsgw.env" >&2
    fi
else
    echo "already present, left unchanged"
fi

echo "== service"
install -m 644 "$DEST/src/deploy/smsgw.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable smsgw
systemctl restart smsgw
sleep 5
systemctl --no-pager status smsgw | head -n 5
echo
echo "Logs: journalctl -u smsgw -f"
