"""Comando `smsgw`.

    smsgw db init                 crea o aggiorna il database
    smsgw token add NOME          crea un token e lo stampa (una sola volta)
    smsgw token list              elenca i token
    smsgw token revoke NOME       revoca un token
    smsgw sim list                elenca le SIM viste dalle chiavette
    smsgw sim name SIM NOME       dà alla SIM un nome usabile in `sender` (3-11 caratteri)
    smsgw sim number SIM NUMERO   imposta il numero della SIM, scritto senza +39
    smsgw serve                   avvia il servizio HTTP (e il lavoratore se SMSGW_MODEM è impostato)
    smsgw simulator [--port N]    avvia una chiavetta simulata su TCP (socket://127.0.0.1:N)

Il database si sceglie con SMSGW_DB (predefinito data/smsgw.db). Una SIM si indica con
il suo id, l'IMSI o l'ICCID, come li stampa `smsgw sim list`. Una SIM compare dopo che
il servizio l'ha vista in una chiavetta.
"""

from __future__ import annotations

import argparse
import sys

from . import db, sims, tokens
from .config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smsgw", description="Gateway SMS su chiavette USB")
    sub = parser.add_subparsers(dest="command", required=True)

    p_db = sub.add_parser("db", help="database")
    p_db_sub = p_db.add_subparsers(dest="action", required=True)
    p_db_sub.add_parser("init", help="crea o aggiorna il database")

    p_tok = sub.add_parser("token", help="token di accesso")
    p_tok_sub = p_tok.add_subparsers(dest="action", required=True)
    p_add = p_tok_sub.add_parser("add", help="crea un token")
    p_add.add_argument("name")
    p_tok_sub.add_parser("list", help="elenca i token")
    p_rev = p_tok_sub.add_parser("revoke", help="revoca un token")
    p_rev.add_argument("name")

    p_sims = sub.add_parser("sim", help="SIM delle chiavette")
    p_sims_sub = p_sims.add_subparsers(dest="action", required=True)
    p_sims_sub.add_parser("list", help="elenca le SIM")
    p_name = p_sims_sub.add_parser("name", help="nome della SIM, usabile in sender")
    p_name.add_argument("sim", help="id, IMSI o ICCID")
    p_name.add_argument("name", help="da 3 a 11 caratteri")
    p_num = p_sims_sub.add_parser("number", help="numero della SIM, senza +39")
    p_num.add_argument("sim", help="id, IMSI o ICCID")
    p_num.add_argument("number", help="es. 3331234567")

    sub.add_parser("serve", help="avvia il servizio HTTP")

    p_sim = sub.add_parser("simulator", help="avvia una chiavetta simulata su TCP")
    p_sim.add_argument("--host", default="127.0.0.1")
    p_sim.add_argument("--port", type=int, default=7001)

    args = parser.parse_args(argv)
    settings = Settings.from_env()

    if args.command == "db":
        conn = db.connect(settings.db_path)
        print(f"Database {settings.db_path} alla versione {db.SCHEMA_VERSION}.")
        conn.close()
        return 0

    if args.command == "token":
        conn = db.connect(settings.db_path)
        try:
            if args.action == "add":
                token = tokens.create(conn, args.name)
                print(token)
                print(f"Token '{args.name}' creato. Copialo ora: non sarà più mostrato.", file=sys.stderr)
            elif args.action == "list":
                for info in tokens.list_all(conn):
                    status = f"revocato {info.revoked_at}" if info.revoked_at else "attivo"
                    print(f"{info.name}\tcreato {info.created_at}\t{status}")
            elif args.action == "revoke":
                tokens.revoke(conn, args.name)
                print(f"Token '{args.name}' revocato.")
        except tokens.TokenError as exc:
            print(f"Errore: {exc}", file=sys.stderr)
            return 1
        finally:
            conn.close()
        return 0

    if args.command == "sim":
        conn = db.connect(settings.db_path)
        try:
            if args.action == "list":
                found = sims.list_all(conn)
                if not found:
                    print("Nessuna SIM: compaiono quando il servizio le vede in una chiavetta.",
                          file=sys.stderr)
                for info in found:
                    number = f"+{info.msisdn}" if info.msisdn else "-"
                    print(f"{info.id}	nome {info.name or '-'}	numero {number}	IMSI {info.imsi}"
                          f"	ICCID {info.iccid or '-'}	IMEI {info.imei or '-'}	vista {info.updated_at}")
            elif args.action == "name":
                info = sims.set_name(conn, args.sim, args.name)
                print(f"SIM {info.id}: nome '{info.name}'.")
            elif args.action == "number":
                info = sims.set_number(conn, args.sim, args.number)
                print(f"SIM {info.id}: numero +{info.msisdn}.")
        except sims.SimError as exc:
            print(f"Errore: {exc}", file=sys.stderr)
            return 1
        finally:
            conn.close()
        return 0

    if args.command == "serve":
        import logging

        import uvicorn

        from .app import create_app

        # Righe del lavoratore e della chiavetta (smsgw.*) sullo stesso stderr di uvicorn
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
        return 0

    if args.command == "simulator":
        from .modem.simulator import serve_tcp

        print(f"Chiavetta simulata su socket://{args.host}:{args.port}", file=sys.stderr)
        serve_tcp(args.host, args.port)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
