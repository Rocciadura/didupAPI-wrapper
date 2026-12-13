"""Comando da terminale: ``python -m didupwrapper voti`` (o ``didupwrapper voti``).

Le credenziali si leggono dalle variabili d'ambiente ``DIDUP_SCUOLA``,
``DIDUP_USERNAME`` e ``DIDUP_PASSWORD``; quelle che mancano vengono chieste
(la password senza mostrarla). Con ``--file-sessione`` il token viene salvato
e riusato, così dal secondo avvio non serve più la password.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import shutil
import sys
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import __version__
from .client import DiDUPClient
from .exceptions import DiDUPError

__all__ = ["main"]

_TIPI_EVENTO = {"A": "Assenza", "I": "Ritardo", "U": "Uscita"}


# --------------------------------------------------------------------------- #
# Stampa                                                                       #
# --------------------------------------------------------------------------- #
def _tabella(intestazioni: Sequence[str], righe: list[list[Any]]) -> None:
    """Stampa una tabella allineata; l'ultima colonna viene tagliata a misura."""
    if not righe:
        print("Niente da mostrare.")
        return
    testo = [[("" if c is None else str(c)).replace("\n", " ") for c in r] for r in righe]
    larghezze = [
        max(len(intestazioni[i]), *(len(r[i]) for r in testo)) for i in range(len(intestazioni))
    ]
    colonne = shutil.get_terminal_size((120, 20)).columns
    occupato = sum(larghezze[:-1]) + 2 * (len(larghezze) - 1)
    larghezze[-1] = max(20, min(larghezze[-1], colonne - occupato - 1))

    def riga(celle: Sequence[str]) -> str:
        pezzi = []
        for i, cella in enumerate(celle):
            if len(cella) > larghezze[i]:
                cella = cella[: larghezze[i] - 1] + "…"
            pezzi.append(cella.ljust(larghezze[i]))
        return "  ".join(pezzi).rstrip()

    print(riga(intestazioni))
    print(riga(["-" * w for w in larghezze]))
    for r in testo:
        print(riga(r))


def _data(valore: date | None) -> str:
    return valore.strftime("%d/%m/%Y") if valore else ""


def _media(valore: float | None) -> str:
    return f"{valore:.2f}" if valore is not None else "-"


def _json(dati: Any) -> None:
    def converti(x: Any) -> Any:
        if isinstance(x, BaseModel):
            return x.model_dump(mode="json")
        if isinstance(x, list):
            return [converti(v) for v in x]
        return x

    print(json.dumps(converti(dati), ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------- #
# Comandi                                                                      #
# --------------------------------------------------------------------------- #
async def _voti(didup: DiDUPClient, args: argparse.Namespace) -> None:
    voti = await didup.get_voti()
    if args.materia:
        cercata = args.materia.casefold()
        voti = [v for v in voti if cercata in v.des_materia.casefold()]
    voti.sort(key=lambda v: v.giorno or date.min, reverse=True)
    if args.json:
        return _json(voti)
    _tabella(
        ["Data", "Materia", "Voto", "Tipo", "Descrizione"],
        [
            [
                _data(v.giorno),
                v.des_materia,
                v.cod_codice,
                "Scritto" if v.is_scritto else "Orale" if v.is_orale else "",
                v.descrizione_prova or v.des_commento,
            ]
            for v in voti
        ],
    )


async def _medie(didup: DiDUPClient, args: argparse.Namespace) -> None:
    medie = await didup.get_medie()
    materie, generale = medie.materie, medie.media_generale
    if args.periodo:
        periodo = medie.periodo(args.periodo.upper())
        if periodo is None:
            codici = ", ".join(p.cod_periodo for p in medie.periodi) or "nessuno"
            raise DiDUPError(f"Periodo {args.periodo!r} non trovato (periodi: {codici})")
        materie, generale = periodo.materie, periodo.media_generale
    if args.json:
        return _json({"media_generale": generale, "materie": [m.model_dump() for m in materie]})
    _tabella(
        ["Materia", "Media", "Scritto", "Orale", "Voti"],
        [
            [m.materia, _media(m.media), _media(m.media_scritta), _media(m.media_orale), m.num_voti]
            for m in materie
        ],
    )
    print(f"\nMedia generale: {_media(generale)}")


async def _assenze(didup: DiDUPClient, args: argparse.Namespace) -> None:
    if args.da_giustificare:
        eventi = await didup.assenze.da_giustificare()
    else:
        eventi = await didup.get_assenze()
    eventi.sort(key=lambda e: e.giorno or date.min, reverse=True)
    if args.json:
        return _json(eventi)
    _tabella(
        ["Data", "Tipo", "Giustificata", "Note"],
        [
            [
                _data(e.giorno),
                _TIPI_EVENTO.get(e.cod_evento, e.cod_evento),
                "Sì" if e.is_giustificata else "No",
                e.nota or e.descrizione,
            ]
            for e in eventi
        ],
    )


async def _orario(didup: DiDUPClient, args: argparse.Namespace) -> None:
    ore = await didup.get_orario_giorno(args.giorno)
    if args.json:
        return _json(ore)
    _tabella(["Ora", "Materia", "Docente"], [[o.num_ora, o.materia, o.docente] for o in ore])


async def _compiti(didup: DiDUPClient, args: argparse.Namespace) -> None:
    oggi = date.today()
    righe = [
        (compito.giorno_consegna, lezione.materia, compito.compito)
        for lezione in await didup.get_registro()
        for compito in lezione.compiti
        if args.tutti or (compito.giorno_consegna or date.min) >= oggi
    ]
    righe.sort(key=lambda r: r[0] or date.min, reverse=args.tutti)
    if args.json:
        return _json([{"consegna": str(g or ""), "materia": m, "compito": c} for g, m, c in righe])
    _tabella(["Consegna", "Materia", "Compito"], [[_data(g), m, c] for g, m, c in righe])


async def _promemoria(didup: DiDUPClient, args: argparse.Namespace) -> None:
    oggi = date.today()
    lista = [
        p
        for p in await didup.get_promemoria()
        if args.tutti or (p.giorno or date.min) >= oggi
    ]
    lista.sort(key=lambda p: p.giorno or date.min, reverse=args.tutti)
    if args.json:
        return _json(lista)
    _tabella(
        ["Data", "Ora", "Docente", "Promemoria"],
        [
            [
                _data(p.giorno),
                f"{p.ora_inizio}-{p.ora_fine}" if p.ora_inizio else "",
                p.docente,
                p.des_annotazioni,
            ]
            for p in lista
        ],
    )


async def _bacheca(didup: DiDUPClient, args: argparse.Namespace) -> None:
    comunicazioni = await didup.get_bacheca()
    if args.da_leggere:
        comunicazioni = [c for c in comunicazioni if c.da_leggere]
    comunicazioni.sort(key=lambda c: c.giorno or date.min, reverse=True)
    comunicazioni = comunicazioni[: args.ultime]
    if args.json:
        return _json(comunicazioni)
    _tabella(
        ["Data", "Autore", "Comunicazione"],
        [[_data(c.giorno), c.autore, c.messaggio] for c in comunicazioni],
    )


async def _note(didup: DiDUPClient, args: argparse.Namespace) -> None:
    note = await didup.get_note_disciplinari()
    note.sort(key=lambda n: n.giorno or date.min, reverse=True)
    if args.json:
        return _json(note)
    _tabella(
        ["Data", "Docente", "Nota"],
        [[_data(n.giorno), n.docente, n.testo] for n in note],
    )


async def _scuola(didup: DiDUPClient, args: argparse.Namespace) -> None:
    scuola = await didup.get_dati_scuola()
    if args.json:
        return _json(scuola)
    for etichetta, valore in [
        ("Scuola", scuola.descrizione),
        ("Codice", scuola.cod_min),
        ("Dirigente", scuola.dirigente),
        ("Email", scuola.email),
        ("PEC", scuola.pec),
        ("Telefono", scuola.telefono),
    ]:
        print(f"{etichetta + ':':11} {valore}")


async def _pagella(didup: DiDUPClient, args: argparse.Namespace) -> None:
    periodi = await didup.get_voti_scrutinio(args.anno)
    if args.json:
        return _json(periodi)
    stampati = 0
    for periodo in periodi:
        esito = periodo.esito.esito if periodo.esito else ""
        if not periodo.materie and not esito:
            continue
        if stampati:
            print()
        print(periodo.des_descrizione + (f" - {esito}" if esito else ""))
        if periodo.materie:
            _tabella(
                ["Materia", "Voto", "Giudizio", "Assenze"],
                [
                    [
                        m.descrizione,
                        ", ".join(
                            f"{v.descrizione}: {v.voto}" if len(m.voti) > 1 else v.voto
                            for v in m.voti
                        ),
                        m.giudizio_sintetico,
                        "" if m.assenze is None else m.assenze,
                    ]
                    for m in periodo.materie
                ],
            )
        stampati += 1
    if not stampati:
        print("Nessuna pagella pubblicata per questo anno.")


async def _calendario(didup: DiDUPClient, args: argparse.Namespace) -> None:
    dal = date.today() if args.da_oggi else None
    testo = await didup.esporta_calendario(args.file, dal=dal)
    print(f"Salvati {testo.count('BEGIN:VEVENT')} eventi in {args.file}")


Comando = Callable[[DiDUPClient, argparse.Namespace], Awaitable[None]]


# --------------------------------------------------------------------------- #
# Argomenti e avvio                                                            #
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="didupwrapper",
        description="Legge i dati del registro elettronico DiDUP / Argo Famiglia.",
        epilog=(
            "Credenziali: variabili d'ambiente DIDUP_SCUOLA, DIDUP_USERNAME e "
            "DIDUP_PASSWORD, altrimenti vengono chieste."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--file-sessione",
        metavar="FILE",
        default=os.environ.get("DIDUP_FILE_SESSIONE"),
        help=(
            "salva il token in FILE e lo riusa ai prossimi avvii, senza password "
            "(contiene i token: tienilo al sicuro). Anche con DIDUP_FILE_SESSIONE"
        ),
    )
    parser.add_argument("--profilo", help="nome del figlio, per gli account con più figli")
    parser.add_argument("--json", action="store_true", help="output in JSON")
    sotto = parser.add_subparsers(dest="comando", required=True, metavar="COMANDO")

    def comando(nome: str, funzione: Comando, aiuto: str) -> argparse.ArgumentParser:
        p = sotto.add_parser(nome, help=aiuto, description=aiuto)
        p.set_defaults(funzione=funzione)
        return p

    comando("voti", _voti, "i voti, dal più recente").add_argument(
        "--materia", help="solo le materie che contengono questo testo"
    )
    comando("medie", _medie, "le medie calcolate da Argo").add_argument(
        "--periodo", help="codice del periodo, es. 1Q"
    )
    comando("assenze", _assenze, "assenze, ritardi e uscite").add_argument(
        "--da-giustificare", action="store_true", help="solo quelle da giustificare"
    )
    comando("orario", _orario, "l'orario di un giorno (default: oggi)").add_argument(
        "giorno", nargs="?", help="data nel formato AAAA-MM-GG"
    )
    comando("compiti", _compiti, "i compiti da consegnare").add_argument(
        "--tutti", action="store_true", help="anche quelli già scaduti"
    )
    comando("promemoria", _promemoria, "i promemoria da oggi in poi").add_argument(
        "--tutti", action="store_true", help="anche quelli passati"
    )
    bacheca = comando("bacheca", _bacheca, "le comunicazioni della bacheca")
    bacheca.add_argument("--da-leggere", action="store_true", help="solo quelle da leggere")
    bacheca.add_argument("--ultime", type=int, default=20, metavar="N", help="quante (default 20)")
    comando("note", _note, "le note disciplinari")
    comando("pagella", _pagella, "la pagella (voti di scrutinio)").add_argument(
        "--anno", type=int, help="anno di inizio di un anno passato, es. 2024 per il 2024/25"
    )
    calendario = comando(
        "calendario", _calendario, "salva compiti, promemoria e adesioni in un file .ics"
    )
    calendario.add_argument("file", help="il file da creare, es. registro.ics")
    calendario.add_argument(
        "--da-oggi", action="store_true", help="solo gli eventi da oggi in poi"
    )
    comando("scuola", _scuola, "i recapiti della scuola")
    return parser


def _chiedi(variabile: str, domanda: str, *, segreta: bool = False) -> str:
    valore = os.environ.get(variabile)
    if valore:
        return valore
    mancante = DiDUPError(f"Manca {domanda.lower()}: imposta la variabile d'ambiente {variabile}")
    if sys.stdin is None or not sys.stdin.isatty():
        raise mancante
    try:
        valore = (getpass.getpass if segreta else input)(f"{domanda}: ").strip()
    except EOFError:
        # Su Windows anche NUL risulta un terminale: lo scopriamo solo leggendo.
        raise mancante from None
    if not valore:
        raise mancante
    return valore


def _crea_client(args: argparse.Namespace) -> DiDUPClient:
    file_sessione = Path(args.file_sessione).expanduser() if args.file_sessione else None
    # Con un file di sessione già salvato la password non serve (se il token
    # non si rinnova più, la libreria lo dice con un AuthError).
    if file_sessione is not None and file_sessione.exists() and not os.environ.get(
        "DIDUP_PASSWORD"
    ):
        return DiDUPClient(file_sessione=file_sessione)
    return DiDUPClient(
        _chiedi("DIDUP_SCUOLA", "Codice scuola"),
        _chiedi("DIDUP_USERNAME", "Nome utente"),
        _chiedi("DIDUP_PASSWORD", "Password", segreta=True),
        file_sessione=file_sessione,
    )


async def _esegui(args: argparse.Namespace) -> None:
    async with _crea_client(args) as didup:
        if args.profilo:
            await didup.seleziona_profilo(args.profilo)
        await args.funzione(didup, args)


def main(argv: Sequence[str] | None = None) -> int:
    """Punto di ingresso del comando. Restituisce il codice di uscita."""
    if hasattr(sys.stdout, "reconfigure"):
        # Su console che non sanno mostrare un carattere, meglio un "?" che un errore.
        sys.stdout.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        asyncio.run(_esegui(args))
    except DiDUPError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
