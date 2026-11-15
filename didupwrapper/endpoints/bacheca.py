"""Endpoint bacheca (comunicazioni e file per l'alunno)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from ..exceptions import DiDUPError
from ..models import Allegato, ComunicazioneBacheca, FileBachecaAlunno
from . import BaseEndpoint

__all__ = ["BachecaEndpoint", "SeEsiste"]

logger = logging.getLogger(__name__)

SeEsiste = Literal["salta", "sovrascrivi", "rinomina"]

# Caratteri che Windows non accetta nei nomi di file, più quelli di controllo.
_CARATTERI_VIETATI = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_NOMI_RISERVATI = {"CON", "PRN", "AUX", "NUL"} | {
    f"{base}{n}" for base in ("COM", "LPT") for n in range(1, 10)
}


def _nome_sicuro(allegato: Allegato) -> str:
    """Il nome con cui salvare l'allegato, senza cartelle né caratteri strani.

    ``nome_file`` arriva dal server: lo riduciamo all'ultimo pezzo del
    percorso, così un ``../`` o un percorso assoluto non possono far
    scrivere fuori dalla cartella scelta.
    """
    nome = allegato.nome_file.replace("\\", "/").rsplit("/", 1)[-1]
    nome = _CARATTERI_VIETATI.sub("_", nome).strip(" .")
    if not nome:
        nome = f"allegato-{_CARATTERI_VIETATI.sub('_', allegato.pk)}".rstrip("-")
    if nome.split(".", 1)[0].upper() in _NOMI_RISERVATI:
        nome = f"_{nome}"
    return nome


def _con_numero(percorso: Path, occupati: set[Path]) -> Path:
    """``circolare.pdf`` -> ``circolare (2).pdf``, il primo numero libero."""
    n = 2
    while True:
        candidato = percorso.with_name(f"{percorso.stem} ({n}){percorso.suffix}")
        if candidato not in occupati and not candidato.exists():
            return candidato
        n += 1


class BachecaEndpoint(BaseEndpoint):
    """Accesso alle comunicazioni di bacheca e ai file dedicati all'alunno."""

    async def lista(self, *, forza_refresh: bool = False) -> list[ComunicazioneBacheca]:
        """Tutte le comunicazioni di bacheca."""
        dashboard = await self._dashboard(forza_refresh=forza_refresh)
        return dashboard.bacheca

    async def da_leggere(self) -> list[ComunicazioneBacheca]:
        """Comunicazioni con presa visione richiesta e non ancora data."""
        return [c for c in await self.lista() if c.da_leggere]

    async def con_allegati(self) -> list[ComunicazioneBacheca]:
        """Comunicazioni che includono almeno un allegato."""
        return [c for c in await self.lista() if c.lista_allegati]

    async def per_categoria(self, categoria: str) -> list[ComunicazioneBacheca]:
        """Comunicazioni di una specifica categoria."""
        cat = categoria.casefold()
        return [c for c in await self.lista() if c.categoria.casefold() == cat]

    async def file_alunno(
        self, *, forza_refresh: bool = False
    ) -> list[FileBachecaAlunno]:
        """File pubblicati nella bacheca personale dell'alunno."""
        dashboard = await self._dashboard(forza_refresh=forza_refresh)
        return dashboard.bacheca_alunno

    async def scarica_allegato(
        self,
        allegato: Allegato,
        cartella: str | Path = ".",
        *,
        se_esiste: SeEsiste = "salta",
    ) -> Path:
        """Scarica un allegato in ``cartella`` e restituisce il percorso del file."""
        return (await self.scarica_allegati([allegato], cartella, se_esiste=se_esiste))[0]

    async def scarica_allegati(
        self,
        allegati: ComunicazioneBacheca | Iterable[Allegato],
        cartella: str | Path = ".",
        *,
        se_esiste: SeEsiste = "salta",
    ) -> list[Path]:
        """Scarica gli allegati di bacheca in ``cartella`` (creata se manca).

        ``allegati`` è una comunicazione oppure la sua ``lista_allegati``.
        Restituisce i percorsi dei file, nello stesso ordine degli allegati.

        ``se_esiste`` decide cosa fare quando il file c'è già:

        - ``"salta"`` (default): lo lascia com'è, senza riscaricarlo;
        - ``"sovrascrivi"``: lo riscarica e lo sostituisce;
        - ``"rinomina"``: salva accanto come ``nome (2).pdf``.

        Due allegati con lo stesso nome nella stessa chiamata non si
        sovrascrivono mai: il secondo viene rinominato.

        Se un allegato non si riesce a scaricare si va avanti con gli altri
        e alla fine arriva un :class:`~didupwrapper.exceptions.DiDUPError`
        (con un solo allegato, direttamente l'errore originale); nel suo
        ``payload`` ci sono i file ``"scaricati"`` e gli ``"errori"``.
        """
        if se_esiste not in ("salta", "sovrascrivi", "rinomina"):
            raise ValueError(f"se_esiste non valido: {se_esiste!r}")
        if isinstance(allegati, ComunicazioneBacheca):
            allegati = allegati.lista_allegati
        lista = list(allegati)
        destinazione = Path(cartella)
        if lista:
            await asyncio.to_thread(destinazione.mkdir, parents=True, exist_ok=True)

        scaricati: list[Path] = []
        scritti: set[Path] = set()  # i file di questa chiamata
        errori: dict[str, Exception] = {}
        for allegato in lista:
            percorso = destinazione / _nome_sicuro(allegato)
            if percorso in scritti or (se_esiste == "rinomina" and percorso.exists()):
                percorso = _con_numero(percorso, scritti)
            scritti.add(percorso)
            if se_esiste == "salta" and percorso.exists():
                logger.debug("Allegato già presente, non lo riscarico: %s", percorso)
                scaricati.append(percorso)
                continue
            try:
                if not allegato.pk:
                    raise DiDUPError(
                        f"L'allegato {percorso.name!r} non ha una pk: non è scaricabile"
                    )
                url = await self._client._url_allegato_bacheca(allegato.pk)
                await self._client._scarica_su_file(url, percorso)
            except DiDUPError as exc:
                if len(lista) == 1:
                    raise
                logger.warning("Allegato %s non scaricato: %s", percorso.name, exc)
                errori[percorso.name] = exc
            else:
                scaricati.append(percorso)

        if errori:
            raise DiDUPError(
                f"{len(errori)} allegati su {len(lista)} non scaricati: {', '.join(errori)}",
                payload={"scaricati": scaricati, "errori": errori},
            ) from next(iter(errori.values()))
        return scaricati
