"""Test del DashboardPoller con un client finto (niente HTTP)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import pytest

from didupwrapper import DashboardPoller, DashboardResponse, EventoPoller, StatoNovita

from .test_models import DASHBOARD_JSON


class ClientFinto:
    """Restituisce le dashboard di ``risposte`` una dopo l'altra (l'ultima si ripete).

    ``controlla_novita`` risponde ``is_modificato=modificato``, o solleva
    ``modificato`` se è un'eccezione.
    """

    def __init__(self, *risposte: dict[str, Any] | Exception) -> None:
        self.risposte = list(risposte)
        self.chiamate = 0
        self.modificato: bool | Exception = True
        self.controlli: list[datetime] = []

    async def controlla_novita(self, dal: datetime) -> StatoNovita:
        self.controlli.append(dal)
        if isinstance(self.modificato, Exception):
            raise self.modificato
        return StatoNovita(is_modificato=self.modificato)

    async def get_dashboard(self, *, forza_refresh: bool = False) -> DashboardResponse:
        assert forza_refresh
        risposta = self.risposte[min(self.chiamate, len(self.risposte) - 1)]
        self.chiamate += 1
        if isinstance(risposta, Exception):
            raise risposta
        return DashboardResponse.model_validate(risposta)


def _con_voto_in_piu(codice: str) -> dict[str, Any]:
    voto = {**DASHBOARD_JSON["voti"][0], "datEvento": "2026-05-25", "codCodice": codice}
    return {**DASHBOARD_JSON, "voti": [*DASHBOARD_JSON["voti"], voto]}


def test_intervallo_non_valido():
    with pytest.raises(ValueError):
        DashboardPoller(ClientFinto(DASHBOARD_JSON), intervallo=0)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_emetti_al_primo_giro():
    ricevuti: list[Any] = []
    poller = DashboardPoller(
        ClientFinto(DASHBOARD_JSON),  # type: ignore[arg-type]
        on_nuovi_voti=ricevuti.extend,
        emetti_al_primo_giro=True,
    )
    evento = await poller.tick()
    assert evento.ha_novita
    assert len(ricevuti) == len(DASHBOARD_JSON["voti"])

    # Al secondo giro, con la stessa dashboard, non c'è niente di nuovo.
    ricevuti.clear()
    assert not (await poller.tick()).ha_novita
    assert ricevuti == []


@pytest.mark.asyncio
async def test_on_evento_coroutine_chiamata_solo_con_novita():
    eventi: list[EventoPoller] = []

    async def on_evento(evento: EventoPoller) -> None:
        eventi.append(evento)

    client = ClientFinto(DASHBOARD_JSON, DASHBOARD_JSON, _con_voto_in_piu("7"))
    poller = DashboardPoller(client, on_evento=on_evento)  # type: ignore[arg-type]

    await poller.tick()  # primo giro: solo presa nota
    await poller.tick()  # niente di nuovo
    assert eventi == []

    await poller.tick()
    assert len(eventi) == 1
    assert [v.cod_codice for v in eventi[0].nuovi_voti] == ["7"]
    assert eventi[0].nuove_assenze == []


@pytest.mark.asyncio
async def test_start_sopravvive_agli_errori_e_si_ferma():
    client = ClientFinto(DASHBOARD_JSON, RuntimeError("rete giù"), _con_voto_in_piu("6"))
    ricevuti: list[Any] = []
    poller = DashboardPoller(
        client,  # type: ignore[arg-type]
        intervallo=0.01,
        on_nuovi_voti=ricevuti.extend,
    )

    task = asyncio.create_task(poller.start())
    for _ in range(200):
        if ricevuti:
            break
        await asyncio.sleep(0.01)
    poller.stop()
    await asyncio.wait_for(task, timeout=1)

    # L'errore del secondo giro è stato loggato e il polling è andato avanti.
    assert client.chiamate >= 3
    assert [v.cod_codice for v in ricevuti] == ["6"]


# --------------------------------------------------------------------------- #
# Chiavi, callback, controllo leggero, stato, errori                           #
# --------------------------------------------------------------------------- #
def _voti(*voti: dict[str, Any]) -> dict[str, Any]:
    return {**DASHBOARD_JSON, "voti": list(voti)}


VOTO = DASHBOARD_JSON["voti"][0]


@pytest.mark.asyncio
async def test_due_voti_uguali_con_pk_diverse_sono_entrambi_nuovi():
    # Stesso giorno, materia, codice e tipo: prima la chiave li confondeva.
    client = ClientFinto(_voti(), _voti({**VOTO, "pk": "a"}, {**VOTO, "pk": "b"}))
    ricevuti: list[Any] = []
    poller = DashboardPoller(client, on_nuovi_voti=ricevuti.extend)  # type: ignore[arg-type]
    await poller.tick()
    await poller.tick()
    assert [v.pk for v in ricevuti] == ["a", "b"]


@pytest.mark.asyncio
async def test_callback_in_errore_non_blocca_le_altre(caplog: pytest.LogCaptureFixture):
    assenza = {**DASHBOARD_JSON["appello"][0], "pk": "ass-1"}
    client = ClientFinto(
        {**DASHBOARD_JSON, "voti": [], "appello": []},
        {**DASHBOARD_JSON, "voti": [{**VOTO, "pk": "v-1"}], "appello": [assenza]},
    )
    assenze: list[Any] = []
    eventi: list[EventoPoller] = []

    def voti_rotti(nuovi: list[Any]) -> None:
        raise RuntimeError("callback rotta")

    poller = DashboardPoller(
        client,  # type: ignore[arg-type]
        on_nuovi_voti=voti_rotti,
        on_nuove_assenze=assenze.extend,
        on_evento=eventi.append,
    )
    await poller.tick()
    evento = await poller.tick()  # non deve sollevare

    assert [a.pk for a in assenze] == ["ass-1"]
    assert eventi == [evento]
    assert "callback rotta" in caplog.text


@pytest.mark.asyncio
async def test_compiti_nuovi_e_aggiunti_a_una_lezione_gia_vista():
    lezione = {**DASHBOARD_JSON["registro"][0], "pk": "lez-1", "compiti": []}
    compito = {"compito": "Esercizi pag. 12", "dataConsegna": "2026-05-22"}
    altro = {"compito": "Leggere cap. 3", "dataConsegna": "2026-05-25"}
    client = ClientFinto(
        {**DASHBOARD_JSON, "registro": [lezione]},
        {**DASHBOARD_JSON, "registro": [{**lezione, "compiti": [compito]}]},
        {**DASHBOARD_JSON, "registro": [{**lezione, "compiti": [compito, altro]}]},
    )
    ricevuti: list[Any] = []
    poller = DashboardPoller(client, on_nuovi_compiti=ricevuti.append)  # type: ignore[arg-type]

    await poller.tick()  # primo giro: lezione senza compiti, niente da segnalare
    await poller.tick()
    await poller.tick()
    assert [[c.compito for c in lezioni[0].compiti] for lezioni in ricevuti] == [
        ["Esercizi pag. 12"],
        ["Esercizi pag. 12", "Leggere cap. 3"],
    ]


@pytest.mark.asyncio
async def test_controllo_leggero_salta_il_download_se_non_ci_sono_novita():
    client = ClientFinto(DASHBOARD_JSON)
    poller = DashboardPoller(client)  # type: ignore[arg-type]

    await poller.tick()
    assert client.chiamate == 1 and client.controlli == []  # primo giro: download

    client.modificato = False
    evento = await poller.tick()
    assert not evento.dashboard_scaricata
    assert client.chiamate == 1
    assert len(client.controlli) == 1
    # Chiediamo le novità con un margine rispetto all'ultimo download.
    assert client.controlli[0] < datetime.now()

    client.modificato = True
    assert (await poller.tick()).dashboard_scaricata
    assert client.chiamate == 2


@pytest.mark.asyncio
async def test_refresh_completo_anche_senza_novita():
    client = ClientFinto(DASHBOARD_JSON)
    client.modificato = False
    poller = DashboardPoller(client, refresh_completo_ogni=0.01)  # type: ignore[arg-type]
    await poller.tick()
    await asyncio.sleep(0.02)
    await poller.tick()
    assert client.chiamate == 2
    assert client.controlli == []


@pytest.mark.asyncio
async def test_controllo_leggero_disattivato_se_l_endpoint_non_va():
    from didupwrapper import DiDUPError

    client = ClientFinto(DASHBOARD_JSON)
    client.modificato = DiDUPError("No endpoint", status_code=404)
    poller = DashboardPoller(client)  # type: ignore[arg-type]
    await poller.tick()
    await poller.tick()
    await poller.tick()
    assert client.chiamate == 3
    assert len(client.controlli) == 1  # provato una volta sola


@pytest.mark.asyncio
async def test_controllo_leggero_disattivabile():
    client = ClientFinto(DASHBOARD_JSON)
    client.modificato = False
    poller = DashboardPoller(client, controllo_leggero=False)  # type: ignore[arg-type]
    await poller.tick()
    await poller.tick()
    assert client.chiamate == 2 and client.controlli == []


@pytest.mark.asyncio
async def test_stato_esportato_e_ripreso_segnala_le_novita_al_primo_giro():
    client = ClientFinto(_voti({**VOTO, "pk": "a"}))
    primo = DashboardPoller(client)  # type: ignore[arg-type]
    await primo.tick()
    stato = primo.esporta_stato()
    assert stato["voti"] == ["a"]

    # Riavvio: nel frattempo è arrivato un voto.
    ricevuti: list[Any] = []
    client2 = ClientFinto(_voti({**VOTO, "pk": "a"}, {**VOTO, "pk": "b"}))
    secondo = DashboardPoller(client2, stato=stato, on_nuovi_voti=ricevuti.extend)  # type: ignore[arg-type]
    await secondo.tick()
    assert [v.pk for v in ricevuti] == ["b"]


def test_attesa_raddoppia_con_gli_errori_e_ha_un_massimo():
    from didupwrapper import AuthError, NetworkError, RateLimitError

    poller = DashboardPoller(
        ClientFinto(DASHBOARD_JSON), intervallo=10, attesa_max_errori=35  # type: ignore[arg-type]
    )
    attese = [poller._attesa_dopo_errore(NetworkError("giù")) for _ in range(4)]
    assert attese == [10, 20, 35, 35]
    assert poller._attesa_dopo_errore(AuthError("password")) == 35
    assert poller._attesa_dopo_errore(RateLimitError("piano", retry_after=120)) == 120


@pytest.mark.asyncio
async def test_start_due_volte_solleva_errore():
    poller = DashboardPoller(ClientFinto(DASHBOARD_JSON), intervallo=0.01)  # type: ignore[arg-type]
    task = asyncio.create_task(poller.start())
    await asyncio.sleep(0)
    assert poller.in_esecuzione
    with pytest.raises(RuntimeError):
        await poller.start()
    poller.stop()
    await asyncio.wait_for(task, timeout=1)
    assert not poller.in_esecuzione
