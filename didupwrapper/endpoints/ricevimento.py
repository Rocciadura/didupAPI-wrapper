"""Ricevimenti (colloqui con i docenti): endpoint ``ricevimento/load``.

A differenza delle altre sezioni, i ricevimenti non arrivano con la dashboard:
servono una chiamata a parte. Questo endpoint fa **solo lettura** — carica gli
slot prenotabili e i colloqui già prenotati. Prenotare, modificare o annullare
un colloquio non è previsto qui: la libreria non scrive nulla sul registro.
"""

from __future__ import annotations

from ..models import Ricevimenti, RicevimentoPrenotato, SlotRicevimento
from . import BaseEndpoint

# Il path dell'API (relativo a ``api_base_url``), come ``dashboard/dashboard``.
_PATH = "ricevimento/load"


class RicevimentoEndpoint(BaseEndpoint):
    """Legge i ricevimenti del profilo selezionato (sola lettura)."""

    async def carica(self) -> Ricevimenti:
        """Scarica slot disponibili e prenotazioni da ``ricevimento/load``.

        Manda ``pkScheda`` (dalla dashboard) come fanno le altre chiamate.
        """
        dashboard = await self._client.get_dashboard()
        dati = await self._client._post(_PATH, json={"pkScheda": dashboard.pk})
        self._client._verifica_success(dati)
        contenuto = dati.get("data", {}) if isinstance(dati, dict) else {}
        return Ricevimenti.model_validate(contenuto)

    async def disponibili(self) -> list[SlotRicevimento]:
        """Gli slot ancora prenotabili: attivi e con almeno un posto libero."""
        ricevimenti = await self.carica()
        return [
            s
            for s in ricevimenti.slot
            if s.attivo and (s.posti_liberi is None or s.posti_liberi > 0)
        ]

    async def prenotati(self) -> list[RicevimentoPrenotato]:
        """I colloqui già prenotati dalla famiglia."""
        return (await self.carica()).prenotazioni
