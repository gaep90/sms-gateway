#!/bin/sh
# Installa o aggiorna il gateway come servizio systemd (docs/installazione-raspberry-pi.md).
# Si lancia con sudo dalla cartella del codice copiata sul Raspberry:
#
#   sudo SMSGW_MODEM=/dev/serial/by-id/...-if01 sh deploy/install.sh
#
# SMSGW_MODEM serve solo alla prima installazione, per scrivere /etc/smsgw/smsgw.env:
# se il file c'è già non viene toccato. Il database non viene mai toccato.
set -eu

[ "$(id -u)" -eq 0 ] || { echo "va lanciato con sudo" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")/.." && pwd)
DEST=/opt/smsgw

echo "== pacchetti"
apt-get install -y python3-venv usb-modeswitch sqlite3

echo "== utente smsgw"
if ! id smsgw >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/smsgw --no-create-home \
            --shell /usr/sbin/nologin --groups dialout smsgw
fi

echo "== codice in $DEST/src"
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

echo "== ambiente Python in $DEST/venv"
[ -x "$DEST/venv/bin/python" ] || python3 -m venv "$DEST/venv"
"$DEST/venv/bin/pip" install -q "$DEST/src"
# Stessa versione del pacchetto anche dopo un aggiornamento del codice: si reinstalla
"$DEST/venv/bin/pip" install -q --no-deps --force-reinstall "$DEST/src"

echo "== regole udev"
install -m 644 "$DEST/src/deploy/99-smsgw-modem.rules" /etc/udev/rules.d/
udevadm control --reload
udevadm trigger --subsystem-match=tty

echo "== configurazione /etc/smsgw/smsgw.env"
mkdir -p /etc/smsgw
if [ ! -e /etc/smsgw/smsgw.env ]; then
    install -m 640 -o root -g smsgw "$DEST/src/deploy/smsgw.env.example" /etc/smsgw/smsgw.env
    if [ -n "${SMSGW_MODEM:-}" ]; then
        sed -i "s|^SMSGW_MODEM=.*|SMSGW_MODEM=$SMSGW_MODEM|" /etc/smsgw/smsgw.env
    else
        echo "ATTENZIONE: SMSGW_MODEM non indicato, da impostare in /etc/smsgw/smsgw.env" >&2
    fi
else
    echo "già presente, non modificato"
fi

echo "== servizio"
install -m 644 "$DEST/src/deploy/smsgw.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable smsgw
systemctl restart smsgw
sleep 5
systemctl --no-pager status smsgw | head -n 5
echo
echo "Registro: journalctl -u smsgw -f"
