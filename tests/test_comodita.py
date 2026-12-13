"""Test di medie, date, sessione salvabile, comando da terminale e poller multi-profilo."""

from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from didupwrapper import (
    ArgoConfig,
    AuthError,
    DashboardPoller,
    DashboardPollerSync,
    DashboardResponse,
    DiDUPClient,
    DiDUPClientSync,
    EventoPoller,
    NetworkError,
    Periodo,
    Voto,
)
from didupwrapper.cli import main as cli
from didupwrapper.models import _a_data

from .test_client import (
    BASE_URL,
    CONFIG,
    DASHBOARD_RESPONSE,
    LOGIN_RESPONSE,
    _client,
    _mock_profili,
)
from .test_models import DASHBOARD_JSON

TOKEN_URL = CONFIG.oauth_token_url


# --------------------------------------------------------------------------- #
# Medie                                                                        #
# --------------------------------------------------------------------------- #
MEDIE_JSON: dict[str, Any] = {
    "mediaGenerale": 6.5,
    "listaMaterie": [
        {"pk": "m-ita", "materia": "ITALIANO"},
        {"pk": "m-mat", "materia": "MATEMATICA"},
    ],
    "listaPeriodi": [
        {"codPeriodo": "1Q", "descrizione": "Primo quadrimestre"},
        {"codPeriodo": "SF", "descrizione": "Scrutinio finale"},
    ],
    # Volutamente in ordine diverso da listaMaterie.
    "mediaMaterie": {
        "m-mat": {"mediaMateria": 5.0, "mediaScritta": 5.0, "mediaOrale": 0.0, "numVoti": 2},
        "m-ita": {"mediaMateria": 8.0, "mediaScritta": 7.5, "mediaOrale": 8.5, "numVoti": 3},
    },
    "mediaPerPeriodo": {
        "1Q": {
            "mediaGenerale": 6.5,
            "listaMaterie": {
                "m-ita": {
                    "mediaMateria": 8.0,
                    "mediaScritta": 0.0,
                    "mediaOrale": 8.0,
                    "numVoti": 1,
                    "numValutazioniScritto": 0.0,
                    "numValutazioniOrale": 0.5,
                }
            },
        }
    },
    "mediaPerMese": {"1": 7.0, "9": 6.0, "12": 6.5, "10": None},
}


def test_medie_dalla_dashboard():
    medie = DashboardResponse.model_validate(MEDIE_JSON).medie()

    assert medie.media_generale == 6.5
    # Stesso ordine di listaMaterie, con i nomi.
    assert [m.materia for m in medie.materie] == ["ITALIANO", "MATEMATICA"]
    ita, mat = medie.materie
    assert (ita.media, ita.media_scritta, ita.media_orale, ita.num_voti) == (8.0, 7.5, 8.5, 3)
    # Media orale 0 senza voti orali = nessun voto, non zero.
    assert mat.media_orale is None
    assert mat.media_scritta == 5.0

    primo = medie.periodo("1Q")
    assert primo is not None
    assert primo.descrizione == "Primo quadrimestre"
    assert primo.media_generale == 6.5
    m = primo.materia("italiano")
    assert m is not None
    assert m.media_scritta is None  # 0 con peso 0
    assert m.num_valutazioni_orale == 0.5  # i pesi possono essere frazionari
    assert medie.periodo("2Q") is None

    # Mesi in ordine di anno scolastico (da settembre), senza i valori nulli.
    assert list(medie.per_mese) == [9, 12, 1]
    assert medie.materia("m-mat") is mat
    assert medie.materia("inesistente") is None


def test_media_materia_senza_voti_e_none():
    medie = DashboardResponse.model_validate(
        {"mediaMaterie": {"x": {"mediaMateria": 0.0, "numVoti": 0}}}
    ).medie()
    assert medie.materie[0].media is None
    assert medie.materie[0].materia == ""  # materia non presente in listaMaterie


@respx.mock
async def test_get_medie_usa_la_dashboard():
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    dash = respx.post(f"{BASE_URL}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json={"success": True, "data": {"dati": [MEDIE_JSON]}})
    )
    async with _client() as didup:
        medie = await didup.get_medie()
        await didup.voti.medie()  # dalla cache, nessuna richiesta in più
    assert len(medie.materie) == 2
    assert dash.call_count == 1


# --------------------------------------------------------------------------- #
# Date                                                                         #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("valori", "atteso"),
    [
        (("2026-12-11",), date(2026, 12, 11)),
        (("2026-12-11 08:30:00.000",), date(2026, 12, 11)),
        (("11/12/2026",), date(2026, 12, 11)),
        (("", None, "2026-01-02"), date(2026, 1, 2)),  # il primo valore pieno
        (("non è una data",), None),
        (("2026-02-30",), None),
        ((), None),
    ],
)
def test_a_data(valori: tuple[str | None, ...], atteso: date | None):
    assert _a_data(*valori) == atteso


def test_proprieta_data_sui_modelli():
    voto = Voto.model_validate({"datGiorno": "", "datEvento": "2026-05-20"})
    assert voto.giorno == date(2026, 5, 20)
    periodo = Periodo.model_validate({"dataInizio": "14/09/2026", "datFine": "2027-01-31"})
    assert periodo.inizio == date(2026, 9, 14)
    assert periodo.fine == date(2027, 1, 31)
    dashboard = DashboardResponse.model_validate(DASHBOARD_JSON)
    assert all(isinstance(v.giorno, date) for v in dashboard.voti)


# --------------------------------------------------------------------------- #
# Sessione salvabile e rinnovo del token                                       #
# --------------------------------------------------------------------------- #
def _sessione(*, scaduta: bool, refresh: str | None = "refresh-1") -> dict[str, Any]:
    return {
        "access_token": "token-vecchio",
        "refresh_token": refresh,
        "expires_at": time.time() + (-100 if scaduta else 3600),
        "scope": "openid offline",
        "token_type": "bearer",
    }


def _risposta_token(access: str = "token-nuovo", refresh: str = "refresh-2") -> httpx.Response:
    return httpx.Response(
        200, json={"access_token": access, "refresh_token": refresh, "expires_in": 3600}
    )


@respx.mock
async def test_sessione_valida_non_rifa_il_login_oauth():
    token = respx.post(TOKEN_URL)
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    async with DiDUPClient(config=CONFIG, sessione=_sessione(scaduta=False)) as didup:
        assert didup.autenticato
    assert not token.called


@respx.mock
async def test_token_scaduto_rinnovato_con_refresh_token(tmp_path: Path):
    file = tmp_path / "sessione.json"
    file.write_text(json.dumps(_sessione(scaduta=True)), encoding="utf-8")
    token = respx.post(TOKEN_URL).mock(return_value=_risposta_token())
    login = respx.post(f"{BASE_URL}login").mock(
        return_value=httpx.Response(200, json=LOGIN_RESPONSE)
    )

    async with DiDUPClient(config=CONFIG, file_sessione=file) as didup:
        assert didup.esporta_sessione()["refresh_token"] == "refresh-2"

    corpo = parse_qs(token.calls.last.request.content.decode())
    assert corpo["grant_type"] == ["refresh_token"]
    assert corpo["refresh_token"] == ["refresh-1"]
    assert login.calls.last.request.headers["authorization"] == "Bearer token-nuovo"
    # Il file è stato risalvato con il nuovo refresh token.
    salvata = json.loads(file.read_text(encoding="utf-8"))
    assert salvata["access_token"] == "token-nuovo"
    assert salvata["refresh_token"] == "refresh-2"


@respx.mock
async def test_refresh_token_rifiutato_senza_credenziali_solleva_auth_error():
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(401, json={"error": "token_inactive"})
    )
    with pytest.raises(AuthError, match="servono codice scuola"):
        async with DiDUPClient(config=CONFIG, sessione=_sessione(scaduta=True)):
            pass


@respx.mock
async def test_refresh_token_rifiutato_con_credenziali_rifa_il_login():
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(401, json={"error": "token_inactive"})
    )
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    didup = DiDUPClient(
        "SC1", "utente", "password", config=CONFIG, sessione=_sessione(scaduta=True)
    )
    login_completi = 0

    async def login_completo(http: httpx.AsyncClient) -> Any:
        nonlocal login_completi
        login_completi += 1
        didup._auth.sessione = didup._auth.sessione.__class__(access_token="token-da-login")
        return didup._auth.sessione

    didup._auth.login = login_completo  # type: ignore[method-assign]
    try:
        await didup.login()
    finally:
        await didup.aclose()
    assert login_completi == 1


@respx.mock
async def test_rinnovo_senza_rete_non_ripiega_sul_login():
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("giù"))
    didup = DiDUPClient(
        "SC1", "utente", "password", config=CONFIG, sessione=_sessione(scaduta=True), tentativi=0
    )
    chiamato = False

    async def login_completo(http: httpx.AsyncClient) -> Any:
        nonlocal chiamato
        chiamato = True
        raise AssertionError("non doveva rifare il login")

    didup._auth.login = login_completo  # type: ignore[method-assign]
    try:
        with pytest.raises(NetworkError):
            await didup.login()
    finally:
        await didup.aclose()
    assert not chiamato


def test_file_sessione_illeggibile_viene_ignorato(tmp_path: Path, caplog):
    file = tmp_path / "sessione.json"
    file.write_text("{ non è json", encoding="utf-8")
    didup = DiDUPClient(config=CONFIG, file_sessione=file)
    assert didup._auth.sessione is None
    assert "non leggibile" in caplog.text


def test_esporta_sessione_senza_login_solleva_errore():
    with pytest.raises(Exception, match="Nessuna sessione"):
        DiDUPClient(config=CONFIG).esporta_sessione()


# --------------------------------------------------------------------------- #
# Comando da terminale                                                         #
# --------------------------------------------------------------------------- #
API = ArgoConfig().api_base_url


@pytest.fixture
def file_sessione_valido(tmp_path: Path, monkeypatch) -> Path:
    for variabile in ("DIDUP_SCUOLA", "DIDUP_USERNAME", "DIDUP_PASSWORD", "DIDUP_FILE_SESSIONE"):
        monkeypatch.delenv(variabile, raising=False)
    file = tmp_path / "sessione.json"
    file.write_text(json.dumps(_sessione(scaduta=False)), encoding="utf-8")
    return file


def _mock_api_vera(dashboard: dict[str, Any]) -> None:
    respx.post(f"{API}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.post(f"{API}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json={"success": True, "data": {"dati": [dashboard]}})
    )


@respx.mock
def test_cli_medie_json(file_sessione_valido: Path, capsys):
    _mock_api_vera(MEDIE_JSON)
    codice = cli(["--file-sessione", str(file_sessione_valido), "--json", "medie"])
    assert codice == 0
    dati = json.loads(capsys.readouterr().out)
    assert dati["media_generale"] == 6.5
    assert [m["materia"] for m in dati["materie"]] == ["ITALIANO", "MATEMATICA"]


@respx.mock
def test_cli_voti_tabella(file_sessione_valido: Path, capsys):
    _mock_api_vera(DASHBOARD_JSON)
    assert cli(["--file-sessione", str(file_sessione_valido), "voti"]) == 0
    righe = capsys.readouterr().out.splitlines()
    assert righe[0].split()[:3] == ["Data", "Materia", "Voto"]
    assert any("20/05/2026" in r for r in righe[2:])


@respx.mock
def test_cli_periodo_inesistente(file_sessione_valido: Path, capsys):
    _mock_api_vera(MEDIE_JSON)
    assert cli(["--file-sessione", str(file_sessione_valido), "medie", "--periodo", "XX"]) == 1
    assert "Periodo 'XX' non trovato" in capsys.readouterr().err


def test_cli_senza_credenziali_ne_terminale(monkeypatch, capsys):
    for variabile in ("DIDUP_SCUOLA", "DIDUP_USERNAME", "DIDUP_PASSWORD", "DIDUP_FILE_SESSIONE"):
        monkeypatch.delenv(variabile, raising=False)

    class StdinFinto:
        def isatty(self) -> bool:
            return False

    monkeypatch.setattr("sys.stdin", StdinFinto())
    assert cli(["voti"]) == 1
    assert "DIDUP_SCUOLA" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Poller: tutti i figli e client sincrono                                      #
# --------------------------------------------------------------------------- #
def _dashboard_con_voti(*pk: str) -> dict[str, Any]:
    base = DASHBOARD_JSON["voti"][0]
    return {**DASHBOARD_JSON, "voti": [{**base, "pk": p} for p in pk]}


VOTI_PER_FIGLIO: dict[str, list[str]] = {}


def _mock_dashboard_per_figlio() -> respx.Route:
    def risposta(request: httpx.Request) -> httpx.Response:
        voti = VOTI_PER_FIGLIO[request.headers["x-auth-token"]]
        return httpx.Response(
            200, json={"success": True, "data": {"dati": [_dashboard_con_voti(*voti)]}}
        )

    return respx.post(f"{BASE_URL}dashboard/dashboard").mock(side_effect=risposta)


@respx.mock
async def test_poller_tutti_i_profili():
    _mock_profili()
    _mock_dashboard_per_figlio()
    VOTI_PER_FIGLIO.update({"tok-anna": ["a1"], "tok-bea": ["b1", "b2"]})
    eventi: list[EventoPoller] = []
    di_chi: list[str] = []

    async with _client() as didup:
        await didup.seleziona_profilo("Beatrice")
        poller = DashboardPoller(
            didup,
            tutti_i_profili=True,
            emetti_al_primo_giro=True,
            controllo_leggero=False,
            on_evento=eventi.append,
            on_nuovi_voti=lambda _: di_chi.append(poller.profilo_corrente.nome),  # type: ignore[union-attr]
        )
        unito = await poller.tick()

        assert [e.profilo.nome for e in eventi] == ["Anna", "Beatrice"]  # type: ignore[union-attr]
        assert [len(e.nuovi_voti) for e in eventi] == [1, 2]
        assert di_chi == ["Anna", "Beatrice"]
        assert len(unito.nuovi_voti) == 3
        assert didup.indice_profilo == 1  # il profilo attivo è tornato Beatrice

        stato = poller.esporta_stato()
        assert set(stato["profili"]) == {"Rossi Anna", "Rossi Beatrice"}
        assert stato["profili"]["Rossi Beatrice"]["voti"]

        # Ripartendo dallo stato salvato, solo il voto nuovo di Anna è una novità.
        VOTI_PER_FIGLIO["tok-anna"] = ["a1", "a2"]
        eventi.clear()
        di_chi.clear()
        ripreso = DashboardPoller(
            didup,
            tutti_i_profili=True,
            controllo_leggero=False,
            stato=json.loads(json.dumps(stato)),
            on_evento=eventi.append,
        )
        await ripreso.tick()
        assert [(e.profilo.nome, len(e.nuovi_voti)) for e in eventi] == [("Anna", 1)]  # type: ignore[union-attr]


@respx.mock
async def test_poller_un_profilo_stato_nel_formato_di_prima():
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.post(f"{BASE_URL}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json=DASHBOARD_RESPONSE)
    )
    async with _client() as didup:
        poller = DashboardPoller(didup, controllo_leggero=False)
        await poller.tick()
        stato = poller.esporta_stato()
    # Senza tutti_i_profili lo stato resta {sezione: [chiavi]}, come nelle versioni precedenti.
    assert "profili" not in stato
    assert set(stato) >= {"voti", "assenze", "comunicazioni"}


def test_poller_sync_tick_e_stop_da_callback():
    with respx.mock:
        respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
        respx.post(f"{BASE_URL}dashboard/dashboard").mock(
            return_value=httpx.Response(200, json=DASHBOARD_RESPONSE)
        )
        with DiDUPClientSync(config=CONFIG, access_token="fake-oauth-token") as didup:
            evento = DashboardPollerSync(didup, controllo_leggero=False).tick()
            assert not evento.ha_novita  # primo giro: prende solo nota

            ricevuti: list[EventoPoller] = []

            def ferma(e: EventoPoller) -> None:
                ricevuti.append(e)
                poller.stop()

            poller = DashboardPollerSync(
                didup, intervallo=60, emetti_al_primo_giro=True, on_evento=ferma
            )
            poller.start()  # si ferma da solo dopo il primo giro con novità
            assert len(ricevuti) == 1
            assert not poller.in_esecuzione
            assert didup.get_voti()  # il client resta usabile
