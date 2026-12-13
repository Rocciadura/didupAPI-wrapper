"""Test degli endpoint che non passano dalla dashboard (HTTP mockato con respx).

Le risposte finte ricalcano la forma di quelle vere di
``didattica.portaleargo.it``, con dati inventati.
"""

from __future__ import annotations

import json
from datetime import date, datetime

import httpx
import pytest
import respx

from didupwrapper import DiDUPClientSync, DiDUPError

from .test_client import BASE_URL, CONFIG, LOGIN_RESPONSE, _client


def _ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": data, "value": 0})


def _ora(num: int, materia: str = "", docente: str = "", mostra: bool = True) -> dict:
    return {
        "scuAnagrafePK": f"pk-doc-{num}" if mostra else "",
        "desNome": "Mario" if mostra else "",
        "desCognome": "Rossi" if mostra else "",
        "desEmail": "",
        "docente": docente,
        "desDenominazione": "3",
        "desSezione": "A",
        "materia": materia,
        "numOra": num,
        "mostra": mostra,
    }


ORARIO_RESPONSE = {
    "dati": {
        "2": [_ora(2, "Italiano", "Rossi Mario")],
        "1": [_ora(1, "Matematica", "Bianchi Anna")],
        "3": [_ora(3, mostra=False)],
        "4": [_ora(4, "Inglese", "Verdi Luca"), _ora(4, "Sostegno", "Neri Sara")],
    }
}

SCRUTINIO_RESPONSE = {
    "votiScrutinio": [
        {
            "pk": "pk-scheda",
            "periodi": [
                {
                    "desDescrizione": "Primo quadrimestre",
                    "scrutinioFinale": False,
                    "giudizioSospeso": False,
                    "votiGiudizi": True,
                    "esito": {
                        "esito": "",
                        "mostraCredito": True,
                        "credito": 0,
                        "notaValutazione": "",
                        "media": 0,
                        "ordineScuola": "SS",
                        "mostraInfo": True,
                    },
                    "materie": [
                        {
                            "pkMateria": "pk-mat",
                            "descrizione": "MATEMATICA",
                            "giudizioSintetico": "",
                            "codSuddivisione": "O",
                            "assenze": 4,
                            "voti": [
                                {"descrizione": "Voto unico", "voto": "7", "sufficiente": True}
                            ],
                        }
                    ],
                },
                # Un periodo senza esito: deve restare None, non far fallire il parsing.
                {"desDescrizione": "Scrutinio finale", "scrutinioFinale": True, "materie": []},
            ],
        }
    ]
}

CURRICULUM_RESPONSE = {
    "curriculum": [
        {
            "pkScheda": "pk-1",
            "classe": "3A",
            "anno": 2026,
            "esito": None,
            "mostraCredito": False,
            "credito": 0,
            "isSuperiore": True,
            "isInterruzioneFR": False,
            "ordineScuola": "SS",
            "mostraInfo": True,
            "cvabilitato": True,
        },
        {
            "pkScheda": "pk-0",
            "classe": "2A",
            "anno": 2025,
            # Per gli anni chiusi l'esito è un oggetto, non una stringa.
            "esito": {
                "codMin": "SC1",
                "codEsito": "A.",
                "desDescrizione": "Ammesso alla classe successiva",
                "flgPositivo": "S",
                "tipoEsito": "A",
                "descrizione": "Ammesso",
                "positivo": "S",
            },
            "credito": 9,
            "isInterruzioneFR": True,
        },
    ]
}

DETTAGLIO_RESPONSE = {
    "utente": {"flgUtente": "A"},
    "alunno": {
        "pk": "pk-alunno",
        "nome": "Giulia",
        "cognome": "Esempio",
        "maggiorenne": False,
        "datNascita": "2010-01-01",
        "desCf": "XXXXXX00X00X000X",
        "desComuneResidenza": "Ragusa",
        "ultimaClasse": False,
    },
}

BACHECA_RESPONSE = {
    "bacheca": [
        {
            "pk": "pk-com",
            "datEvento": "2025-09-15 10:00:00.000",
            "data": "2025-09-15",
            "messaggio": "Circolare vecchia",
            "autore": "Dirigente",
            "categoria": "Circolari",
            "pvRichiesta": True,
            "isPresaVisione": False,
            "listaAllegati": [{"pk": "pk-all", "nomeFile": "circolare.pdf"}],
            "operazione": "I",
        }
    ]
}


def _mock_login() -> None:
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))


@respx.mock
async def test_orario_giorno_ordinato_e_senza_ore_vuote():
    _mock_login()
    route = respx.post(f"{BASE_URL}famiglia/orario-giorno").mock(
        return_value=_ok(ORARIO_RESPONSE)
    )

    async with _client() as didup:
        ore = await didup.get_orario_giorno(date(2026, 12, 11))
        tutte = await didup.get_orario_giorno("2026-12-11", anche_ore_vuote=True)

    assert [o.num_ora for o in ore] == [1, 2, 4, 4]
    assert ore[0].materia == "Matematica"
    assert ore[0].pk_docente == "pk-doc-1"
    assert {o.materia for o in ore if o.num_ora == 4} == {"Inglese", "Sostegno"}
    assert [o.num_ora for o in tutte] == [1, 2, 3, 4, 4]
    assert json.loads(route.calls.last.request.content) == {"datGiorno": "2026-12-11"}
    assert route.calls.last.request.headers["x-auth-token"] == "xauth-123"


@respx.mock
async def test_orario_giorno_default_oggi():
    _mock_login()
    route = respx.post(f"{BASE_URL}famiglia/orario-giorno").mock(
        return_value=_ok({"dati": {}})
    )
    async with _client() as didup:
        assert await didup.get_orario_giorno() == []
    assert json.loads(route.calls.last.request.content) == {"datGiorno": date.today().isoformat()}


@respx.mock
async def test_voti_scrutinio():
    _mock_login()
    respx.post(f"{BASE_URL}famiglia/votiscrutinio").mock(return_value=_ok(SCRUTINIO_RESPONSE))

    async with _client() as didup:
        periodi = await didup.get_voti_scrutinio()

    assert [p.des_descrizione for p in periodi] == ["Primo quadrimestre", "Scrutinio finale"]
    primo, finale = periodi
    assert primo.esito is not None and primo.esito.mostra_credito
    materia = primo.materie[0]
    assert materia.descrizione == "MATEMATICA"
    assert materia.assenze == 4
    assert materia.voti[0].voto == "7"
    assert materia.voti[0].sufficiente
    assert finale.scrutinio_finale
    assert finale.esito is None


@respx.mock
async def test_storico_bacheca():
    _mock_login()
    respx.post(f"{BASE_URL}famiglia/storicobacheca").mock(return_value=_ok(BACHECA_RESPONSE))

    async with _client() as didup:
        comunicazioni = await didup.get_storico_bacheca()

    assert len(comunicazioni) == 1
    assert comunicazioni[0].da_leggere
    assert comunicazioni[0].lista_allegati[0].pk == "pk-all"


@respx.mock
async def test_curriculum_usa_get():
    _mock_login()
    route = respx.get(f"{BASE_URL}famiglia/curriculum-alunno").mock(
        return_value=_ok(CURRICULUM_RESPONSE)
    )

    async with _client() as didup:
        anni = await didup.get_curriculum()

    assert route.called
    assert [a.classe for a in anni] == ["3A", "2A"]
    assert anni[0].esito is None
    assert anni[0].is_superiore
    assert anni[1].esito is not None
    assert anni[1].esito.descrizione == "Ammesso"
    assert anni[1].esito.cod_esito == "A."
    assert anni[1].esito.positivo is True
    assert anni[1].credito == 9
    assert anni[1].is_interruzione_fr


@respx.mock
async def test_dettaglio_profilo():
    _mock_login()
    respx.post(f"{BASE_URL}dettaglioprofilo").mock(return_value=_ok(DETTAGLIO_RESPONSE))

    async with _client() as didup:
        dettaglio = await didup.get_dettaglio_profilo()

    assert dettaglio.alunno.nome == "Giulia"
    assert dettaglio.alunno.des_cf == "XXXXXX00X00X000X"
    assert dettaglio.utente == {"flgUtente": "A"}


@respx.mock
async def test_controlla_novita():
    _mock_login()
    route = respx.post(f"{BASE_URL}dashboard/what").mock(
        return_value=_ok(
            {"dati": [{"isModificato": False, "forceLogin": False, "mostraPallino": True,
                       "pk": "pk-scheda"}]}
        )
    )

    async with _client() as didup:
        stato = await didup.controlla_novita(datetime(2026, 12, 11, 18, 30, 0, 20000))

    assert not stato.is_modificato
    assert stato.mostra_pallino
    body = json.loads(route.calls.last.request.content)
    assert body == {"dataultimoaggiornamento": "2026-12-11 18:30:00.020", "opzioni": "{}"}


@respx.mock
async def test_controlla_novita_risposta_vuota_solleva_errore():
    _mock_login()
    respx.post(f"{BASE_URL}dashboard/what").mock(return_value=_ok({"dati": []}))
    async with _client() as didup:
        with pytest.raises(DiDUPError):
            await didup.controlla_novita("2026-12-11 00:00:00.000")


@respx.mock
async def test_endpoint_dedicato_success_false_solleva_errore():
    _mock_login()
    respx.post(f"{BASE_URL}famiglia/votiscrutinio").mock(
        return_value=httpx.Response(200, json={"success": False, "msg": "Non disponibile"})
    )
    async with _client() as didup:
        with pytest.raises(DiDUPError, match="Non disponibile"):
            await didup.get_voti_scrutinio()


DATI_SCUOLA_RESPONSE = {
    "codMin": "XXIS000000",
    "cf": "00000000000",
    "mail": "scuola@example.it",
    "phone": "000000000",
    "descrzione": "ISTITUTO DI PROVA",
    "pec": "scuola@pec.example.it",
    "ds": "Rossi Mario",
}

PROFILO_RESPONSE = {"alunno": {"nome": "Giulia"}, "scheda": {"pk": "pk-scheda", "classe": {}}}


@respx.mock
async def test_dati_scuola():
    _mock_login()
    respx.get(f"{BASE_URL}datiscuola").mock(return_value=_ok(DATI_SCUOLA_RESPONSE))

    async with _client() as didup:
        scuola = await didup.get_dati_scuola()

    # "descrzione" (sic) è il nome del campo nella risposta vera.
    assert scuola.descrizione == "ISTITUTO DI PROVA"
    assert scuola.cod_min == "XXIS000000"
    assert scuola.codice_fiscale == "00000000000"
    assert scuola.email == "scuola@example.it"
    assert scuola.pec == "scuola@pec.example.it"
    assert scuola.telefono == "000000000"
    assert scuola.dirigente == "Rossi Mario"


@respx.mock
async def test_tasse_manda_la_pk_della_scheda():
    _mock_login()
    respx.get(f"{BASE_URL}profilo").mock(return_value=_ok(PROFILO_RESPONSE))
    tassa = {"pk": "pk-tassa", "desTassa": "Contributo volontario", "importo": 50.0}
    route = respx.post(f"{BASE_URL}pagamenti/listatassealunni").mock(
        return_value=httpx.Response(
            200, json={"isPagOnlineAttivo": True, "data": [tassa], "success": True}
        )
    )

    async with _client() as didup:
        tasse = await didup.get_tasse()

    assert json.loads(route.calls.last.request.content) == {"pkScheda": "pk-scheda"}
    assert tasse.pagamento_online_attivo
    assert tasse.tasse == [tassa]


@respx.mock
async def test_tasse_vuote():
    _mock_login()
    respx.get(f"{BASE_URL}profilo").mock(return_value=_ok(PROFILO_RESPONSE))
    respx.post(f"{BASE_URL}pagamenti/listatassealunni").mock(
        return_value=httpx.Response(200, json={"isPagOnlineAttivo": False, "data": [],
                                               "success": True})
    )
    async with _client() as didup:
        tasse = await didup.get_tasse()
    assert not tasse.pagamento_online_attivo
    assert tasse.tasse == []


@respx.mock
async def test_tasse_senza_scheda_solleva_errore():
    _mock_login()
    respx.get(f"{BASE_URL}profilo").mock(return_value=_ok({"alunno": {}}))
    route = respx.post(f"{BASE_URL}pagamenti/listatassealunni")
    async with _client() as didup:
        with pytest.raises(DiDUPError, match="scheda"):
            await didup.get_tasse()
    assert not route.called


@respx.mock
def test_client_sync_endpoint_dedicati():
    _mock_login()
    respx.get(f"{BASE_URL}famiglia/curriculum-alunno").mock(return_value=_ok(CURRICULUM_RESPONSE))
    respx.post(f"{BASE_URL}famiglia/orario-giorno").mock(return_value=_ok(ORARIO_RESPONSE))
    respx.get(f"{BASE_URL}datiscuola").mock(return_value=_ok(DATI_SCUOLA_RESPONSE))

    with DiDUPClientSync(config=CONFIG, access_token="fake-oauth-token") as didup:
        assert len(didup.get_curriculum()) == 2
        assert len(didup.get_orario_giorno("2026-12-11")) == 4
        assert didup.get_dati_scuola().dirigente == "Rossi Mario"
