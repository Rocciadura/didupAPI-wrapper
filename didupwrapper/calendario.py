"""Esportazione in formato iCalendar (``.ics``) di compiti, promemoria e adesioni.

Il file si importa in Google Calendar, Outlook, Calendario di Apple e nelle
app del telefono. Ogni evento ha un UID fisso, quindi reimportando il file
aggiornato gli eventi già presenti vengono aggiornati e non duplicati.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone

from .models import ComunicazioneBacheca, Promemoria, RegistroLezione

__all__ = ["crea_calendario"]

_PRODID = "-//didupwrapper//Registro elettronico//IT"
_DOMINIO = "didupwrapper"
_MAX_TITOLO = 70


def crea_calendario(
    *,
    compiti: Iterable[RegistroLezione] = (),
    promemoria: Iterable[Promemoria] = (),
    comunicazioni: Iterable[ComunicazioneBacheca] = (),
    nome: str = "Registro elettronico",
    dal: date | None = None,
) -> str:
    """Il testo di un file ``.ics`` con gli eventi indicati.

    - ``compiti``: le lezioni del registro; ogni compito diventa un evento di
      tutto il giorno alla data di consegna;
    - ``promemoria``: con l'orario se il docente l'ha indicato, altrimenti
      di tutto il giorno;
    - ``comunicazioni``: solo quelle che chiedono un'adesione non ancora
      confermata, alla data entro cui confermarla (``data_scadenza`` no: è
      solo la data fino a cui restano in bacheca);
    - ``dal``: se indicato, salta gli eventi precedenti a questa data.
    """
    adesso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    eventi: list[list[str]] = []

    for lezione in compiti:
        for i, compito in enumerate(lezione.compiti):
            giorno = compito.giorno_consegna
            if giorno is None or (dal and giorno < dal) or not compito.compito.strip():
                continue
            eventi.append(
                _evento(
                    uid=f"compito-{lezione.pk}-{i}",
                    adesso=adesso,
                    titolo=f"Compito di {lezione.materia}" if lezione.materia else "Compito",
                    descrizione=_unisci(compito.compito, _docente(lezione.docente)),
                    giorno=giorno,
                )
            )

    for p in promemoria:
        giorno = p.giorno
        if giorno is None or (dal and giorno < dal):
            continue
        inizio, fine = _orario(giorno, p.ora_inizio, p.ora_fine)
        eventi.append(
            _evento(
                uid=f"promemoria-{p.pk}",
                adesso=adesso,
                titolo=_titolo(p.des_annotazioni, "Promemoria"),
                descrizione=_unisci(p.des_annotazioni, _docente(p.docente)),
                giorno=giorno,
                inizio=inizio,
                fine=fine,
            )
        )

    for c in comunicazioni:
        giorno = c.scadenza_adesione
        if giorno is None or c.is_presa_adesione_confermata or (dal and giorno < dal):
            continue
        eventi.append(
            _evento(
                uid=f"adesione-{c.pk}",
                adesso=adesso,
                titolo="Confermare adesione: " + _titolo(c.messaggio, "comunicazione"),
                descrizione=_unisci(c.messaggio, c.url or ""),
                giorno=giorno,
            )
        )

    righe = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{_PRODID}",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_testo(nome)}",
    ]
    for evento in eventi:
        righe.extend(evento)
    righe.append("END:VCALENDAR")
    return "".join(_piega(r) + "\r\n" for r in righe)


def _evento(
    *,
    uid: str,
    adesso: str,
    titolo: str,
    descrizione: str,
    giorno: date,
    inizio: datetime | None = None,
    fine: datetime | None = None,
) -> list[str]:
    righe = ["BEGIN:VEVENT", f"UID:{uid}@{_DOMINIO}", f"DTSTAMP:{adesso}"]
    if inizio and fine:
        # Ora locale senza fuso ("floating"): il calendario la mostra così com'è.
        righe += [f"DTSTART:{inizio:%Y%m%dT%H%M%S}", f"DTEND:{fine:%Y%m%dT%H%M%S}"]
    else:
        righe += [
            f"DTSTART;VALUE=DATE:{giorno:%Y%m%d}",
            f"DTEND;VALUE=DATE:{giorno + timedelta(days=1):%Y%m%d}",
        ]
    righe.append(f"SUMMARY:{_testo(titolo)}")
    if descrizione:
        righe.append(f"DESCRIPTION:{_testo(descrizione)}")
    righe.append("END:VEVENT")
    return righe


def _orario(
    giorno: date, ora_inizio: str, ora_fine: str
) -> tuple[datetime | None, datetime | None]:
    """Inizio e fine del promemoria, o ``(None, None)`` se non ha un orario vero."""
    try:
        inizio = datetime.combine(giorno, datetime.strptime(ora_inizio.strip(), "%H:%M").time())
        fine = datetime.combine(giorno, datetime.strptime(ora_fine.strip(), "%H:%M").time())
    except ValueError:
        return None, None
    # Argo scrive "00:00"-"00:00" quando l'orario non c'è.
    if fine <= inizio:
        return None, None
    return inizio, fine


def _titolo(testo: str, predefinito: str) -> str:
    riga = next((r.strip() for r in testo.splitlines() if r.strip()), "")
    if not riga:
        return predefinito
    return riga if len(riga) <= _MAX_TITOLO else riga[: _MAX_TITOLO - 1].rstrip() + "…"


def _docente(nome: str) -> str:
    return f"Docente: {nome}" if nome.strip() else ""


def _unisci(*parti: str) -> str:
    return "\n\n".join(p.strip() for p in parti if p and p.strip())


def _testo(valore: str) -> str:
    """Un valore di testo con i caratteri speciali di iCalendar protetti."""
    return (
        valore.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
    )


def _piega(riga: str) -> str:
    """Spezza le righe oltre i 75 byte, come chiede lo standard (RFC 5545)."""
    if len(riga.encode("utf-8")) <= 75:
        return riga
    pezzi: list[str] = []
    attuale = ""
    limite = 75
    for carattere in riga:
        if len((attuale + carattere).encode("utf-8")) > limite:
            pezzi.append(attuale)
            attuale = carattere
            limite = 74  # le righe di continuazione iniziano con uno spazio
        else:
            attuale += carattere
    pezzi.append(attuale)
    return "\r\n ".join(pezzi)
