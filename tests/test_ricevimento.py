"""Test dell'endpoint ricevimenti (``ricevimento/load``), HTTP mockato con respx.

La risposta è una copia anonimizzata della struttura reale dell'API: nomi,
orari e luoghi sono inventati.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from didupwrapper import DiDUPClient, DiDUPClientSync
from didupwrapper.auth import ArgoConfig

from .test_models import DASHBOARD_JSON

BASE_URL = "https://test.local/api/rest/"
CONFIG = ArgoConfig(api_base_url=BASE_URL, version="1.24.0")

LOGIN_RESPONSE = {"success": True, "data": [{"token": "x", "codMin": "SC1", "opzioni": []}]}
DASHBOARD_RESPONSE = {"success": True, "data": {"dati": [DASHBOARD_JSON]}}

RICEVIMENTO_RESPONSE = {
    "success": True,
    "value": 0,
    "data": {
        "tipoAccesso": "F",
        "genitoreOAlunno": [{"nominativo": "Genitore Uno", "pk": "G1"}],
        "listaDisponibilita": [],
        "disponibilita": {
            "2026-12-14": [
                {
                    "pk": "SLOT1",
                    "flgAttivo": "S",
                    "datDisponibilita": "2026-12-14",
                    "oraInizio": "15:00",
                    "oraFine": "17:00",
                    "oraInizioPrenotazione": "15:00",
                    "datInizioPrenotazione": "2026-12-01",
                    "datScadenza": "2026-12-13",
                    "desLuogoRicevimento": "Sede",
                    "desUrl": "",
                    "desNota": "",
                    "numMax": 15,
                    "numPrenotazioni": 11,
                    "docente": {"pk": "D1", "desNome": "Anna", "desCognome": "Rossi",
                                "desEmail": "anna.rossi@example.it"},
                },
                {
                    "pk": "SLOT2",
                    "flgAttivo": "S",
                    "datDisponibilita": "2026-12-14",
                    "oraInizio": "12:00",
                    "oraFine": "13:00",
                    "desLuogoRicevimento": "Succursale",
                    "numMax": 5,
                    "numPrenotazioni": 5,
                    "docente": {"pk": "D2", "desNome": "Luca", "desCognome": "Bianchi"},
                },
            ]
        },
        "prenotazioni": [
            {
                "operazione": "I",
                "datEvento": "2026-12-07",
                "prenotazione": {
                    "pk": "PREN1",
                    "datPrenotazione": "2026-12-07",
                    "orarioPrenotazione": "11:54",
                    "numPrenotazione": 11,
                    "numMax": 15,
                    "genitore": "Genitore Uno",
                    "desEMailGenitore": "genitore@example.it",
                },
                "disponibilita": {
                    "pk": "SLOT1",
                    "flgAttivo": "S",
                    "datDisponibilita": "2026-12-14",
                    "ora_Inizio": "15:00",
                    "ora_Fine": "17:00",
                    "desLuogoRicevimento": "Sede",
                },
                "docente": {"pk": "D1", "desNome": "Anna", "desCognome": "Rossi"},
            }
        ],
    },
}


def _client() -> DiDUPClient:
    return DiDUPClient(config=CONFIG, access_token="fake-oauth-token")


def _mock_common() -> None:
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.post(f"{BASE_URL}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json=DASHBOARD_RESPONSE)
    )
    respx.post(f"{BASE_URL}ricevimento/load").mock(
        return_value=httpx.Response(200, json=RICEVIMENTO_RESPONSE)
    )


@respx.mock
@pytest.mark.asyncio
async def test_carica_ricevimenti():
    _mock_common()
    async with _client() as didup:
        ric = await didup.get_ricevimenti()
        assert set(ric.disponibilita) == {"2026-12-14"}
        assert len(ric.slot) == 2
        s = ric.slot[0]
        assert s.ora_inizio == "15:00" and s.ora_fine == "17:00"
        assert s.docente.des_cognome == "Rossi"
        assert s.posti_liberi == 4
        assert not s.online


@respx.mock
@pytest.mark.asyncio
async def test_pkscheda_inviato():
    _mock_common()
    route = respx.post(f"{BASE_URL}ricevimento/load")
    async with _client() as didup:
        await didup.get_ricevimenti()
    import json

    body = json.loads(route.calls.last.request.content)
    assert set(body) == {"pkScheda"}  # manda solo pkScheda, dalla dashboard


@respx.mock
@pytest.mark.asyncio
async def test_disponibili_esclude_slot_pieni():
    _mock_common()
    async with _client() as didup:
        liberi = await didup.ricevimento.disponibili()
        assert [s.pk for s in liberi] == ["SLOT1"]  # SLOT2 è pieno (5/5)


@respx.mock
@pytest.mark.asyncio
async def test_prenotati_con_ora_underscore():
    _mock_common()
    async with _client() as didup:
        pren = await didup.get_ricevimenti_prenotati()
        assert len(pren) == 1
        p = pren[0]
        assert p.disponibilita.ora_inizio == "15:00"  # da ``ora_Inizio``
        assert p.disponibilita.ora_fine == "17:00"
        assert p.prenotazione.num_prenotazione == 11
        assert p.docente.nome_completo == "Anna Rossi"


@respx.mock
def test_sync_get_ricevimenti():
    _mock_common()
    with DiDUPClientSync(config=CONFIG, access_token="fake-oauth-token") as didup:
        ric = didup.get_ricevimenti()
        assert len(ric.prenotazioni) == 1
