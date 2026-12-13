"""Test di pagelle e bacheca degli anni passati, campi delle note ed esportazione .ics."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from didupwrapper import (
    AnnoCurriculum,
    ComunicazioneBacheca,
    DiDUPError,
    NotaDisciplinare,
    PeriodoScrutinio,
    Promemoria,
    RegistroLezione,
    crea_calendario,
)
from didupwrapper.cli import main as cli

from .test_client import BASE_URL, LOGIN_RESPONSE, _client
from .test_comodita import API, file_sessione_valido  # noqa: F401  (fixture)

CURRICULUM = {
    "success": True,
    "data": {
        "curriculum": [
            {"pkScheda": "scheda-2026", "anno": 2026, "classe": "3A"},
            {"pkScheda": "scheda-2025", "anno": 2025, "classe": "2A"},
        ]
    },
}

PAGELLA_2025 = {
    "success": True,
    "data": {
        "votiScrutinio": [
            {
                "pk": "x",
                "periodi": [
                    {
                        "desDescrizione": "PRIMO QUADRIMESTRE",
                        "esito": {"esito": ""},
                        "materie": [
                            {
                                "descrizione": "ITALIANO",
                                "voti": [{"descrizione": "Voto unico", "voto": "7"}],
                                "giudizioSintetico": "",
                                "assenze": 4,
                            }
                        ],
                    },
                    {
                        "desDescrizione": "SCRUTINIO FINALE",
                        "scrutinioFinale": True,
                        # Negli anni chiusi Argo manda l'esito come oggetto.
                        "esito": {
                            "esito": {
                                "codEsito": "AM",
                                "descrizione": "Ammesso alla classe successiva",
                                "flgPositivo": "S",
                                "positivo": "S",
                            },
                            "credito": 10,
                        },
                        "materie": [],
                    },
                ],
            }
        ]
    },
}


def _corpo(route: respx.Route) -> dict[str, Any]:
    return json.loads(route.calls.last.request.content)


def _mock_base() -> respx.Route:
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    return respx.get(f"{BASE_URL}famiglia/curriculum-alunno").mock(
        return_value=httpx.Response(200, json=CURRICULUM)
    )


# --------------------------------------------------------------------------- #
# Anni passati                                                                 #
# --------------------------------------------------------------------------- #
@respx.mock
async def test_pagella_di_un_anno_passato():
    curriculum = _mock_base()
    pagella = respx.post(f"{BASE_URL}famiglia/votiscrutinio").mock(
        return_value=httpx.Response(200, json=PAGELLA_2025)
    )
    async with _client() as didup:
        periodi = await didup.get_voti_scrutinio(2025)
        assert _corpo(pagella) == {"pkScheda": "scheda-2025"}

        assert [p.des_descrizione for p in periodi] == ["PRIMO QUADRIMESTRE", "SCRUTINIO FINALE"]
        finale = periodi[1].esito
        assert finale is not None
        assert finale.esito == "Ammesso alla classe successiva"
        assert finale.esito_anno is not None
        assert finale.esito_anno.positivo is True
        assert finale.credito == 10
        assert periodi[0].esito is not None and periodi[0].esito.esito_anno is None

        # Senza anno: l'anno in corso, corpo vuoto e nessuna lettura del curriculum.
        await didup.get_voti_scrutinio()
        assert _corpo(pagella) == {}
        # Con una voce del curriculum o il pk_scheda il curriculum non serve.
        chiamate = curriculum.call_count
        await didup.get_voti_scrutinio(AnnoCurriculum(pk_scheda="scheda-x"))
        assert _corpo(pagella) == {"pkScheda": "scheda-x"}
        await didup.get_voti_scrutinio("scheda-y")
        assert _corpo(pagella) == {"pkScheda": "scheda-y"}
        assert curriculum.call_count == chiamate


@respx.mock
async def test_storico_bacheca_di_un_anno_passato():
    _mock_base()
    storico = respx.post(f"{BASE_URL}famiglia/storicobacheca").mock(
        return_value=httpx.Response(
            200, json={"success": True, "data": {"bacheca": [{"pk": "c1", "messaggio": "Gita"}]}}
        )
    )
    async with _client() as didup:
        comunicazioni = await didup.get_storico_bacheca(2025)
    assert _corpo(storico) == {"pkScheda": "scheda-2025"}
    assert [c.pk for c in comunicazioni] == ["c1"]


@respx.mock
async def test_anno_non_nel_curriculum():
    _mock_base()
    async with _client() as didup:
        with pytest.raises(DiDUPError, match=r"Anno 1999 non trovato.*2025, 2026"):
            await didup.get_voti_scrutinio(1999)
        with pytest.raises(DiDUPError, match="pk_scheda"):
            await didup.get_storico_bacheca(AnnoCurriculum())


def test_esito_testo_resta_testo():
    periodo = PeriodoScrutinio.model_validate({"esito": {"esito": "Ammesso", "credito": 9}})
    assert periodo.esito is not None
    assert (periodo.esito.esito, periodo.esito.esito_anno) == ("Ammesso", None)


def test_campi_di_stato_della_nota():
    nota = NotaDisciplinare.model_validate(
        {"pk": "n1", "isVisualizzata": False, "isAnnullata": True, "pkDocente": "d1"}
    )
    assert (nota.is_visualizzata, nota.is_annullata, nota.is_visibile) == (False, True, True)
    assert nota.pk_docente == "d1"


def test_scadenza_e_scadenza_adesione():
    c = ComunicazioneBacheca.model_validate(
        {"dataScadenza": "2027-06-10", "dataScadAdesione": "2026-12-20", "adRichiesta": True}
    )
    assert c.scadenza == date(2027, 6, 10)
    assert c.scadenza_adesione == date(2026, 12, 20)
    # Senza richiesta di adesione la data non conta.
    assert ComunicazioneBacheca(data_scad_adesione="2026-12-20").scadenza_adesione is None


# --------------------------------------------------------------------------- #
# Calendario                                                                   #
# --------------------------------------------------------------------------- #
def _eventi(testo: str) -> list[dict[str, str]]:
    """Gli eventi di un .ics, con le righe di continuazione già riunite."""
    righe = testo.replace("\r\n ", "").split("\r\n")
    eventi: list[dict[str, str]] = []
    for riga in righe:
        if riga == "BEGIN:VEVENT":
            eventi.append({})
        elif eventi and ":" in riga and riga != "END:VEVENT":
            chiave, valore = riga.split(":", 1)
            eventi[-1][chiave] = valore
    return eventi


LEZIONE = RegistroLezione.model_validate(
    {
        "pk": "lez1",
        "materia": "MATEMATICA",
        "docente": "Rossi",
        "compiti": [
            {"compito": "Esercizi 1, 2; pag. 30", "dataConsegna": "2026-12-15"},
            {"compito": "", "dataConsegna": "2026-12-16"},  # vuoto: saltato
        ],
    }
)


DASHBOARD_CON_LEZIONE = {
    "success": True,
    "data": {"dati": [{"registro": [LEZIONE.model_dump(by_alias=True)]}]},
}


def test_calendario_compiti_promemoria_adesioni():
    testo = crea_calendario(
        compiti=[LEZIONE],
        promemoria=[
            Promemoria(pk="p1", dat_giorno="2026-12-18", des_annotazioni="Verifica\nCap. 3",
                       ora_inizio="08:00", ora_fine="10:00"),
            Promemoria(pk="p2", dat_giorno="2026-12-19", des_annotazioni="Uscita",
                       ora_inizio="00:00", ora_fine="00:00"),
        ],
        comunicazioni=[
            ComunicazioneBacheca(pk="c1", messaggio="Gita a Roma", ad_richiesta=True,
                                 data_scad_adesione="2026-12-20"),
            ComunicazioneBacheca(pk="c2", messaggio="Già confermata", ad_richiesta=True,
                                 is_presa_adesione_confermata=True,
                                 data_scad_adesione="2026-12-20"),
            ComunicazioneBacheca(pk="c3", messaggio="Circolare", data_scadenza="2027-06-10"),
        ],
    )
    assert testo.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert testo.endswith("END:VCALENDAR\r\n")
    assert "\n" not in testo.replace("\r\n", "")

    compito, verifica, uscita, gita = _eventi(testo)
    assert compito["UID"] == "compito-lez1-0@didupwrapper"
    assert compito["SUMMARY"] == "Compito di MATEMATICA"
    assert compito["DTSTART;VALUE=DATE"] == "20261215"
    assert compito["DTEND;VALUE=DATE"] == "20261216"
    assert compito["DESCRIPTION"] == "Esercizi 1\\, 2\\; pag. 30\\n\\nDocente: Rossi"

    assert verifica["SUMMARY"] == "Verifica"  # la prima riga
    assert (verifica["DTSTART"], verifica["DTEND"]) == ("20261218T080000", "20261218T100000")
    assert uscita["DTSTART;VALUE=DATE"] == "20261219"  # 00:00-00:00 = tutto il giorno

    assert gita["UID"] == "adesione-c1@didupwrapper"
    assert gita["SUMMARY"] == "Confermare adesione: Gita a Roma"


def test_calendario_dal_e_righe_lunghe():
    testo = crea_calendario(
        promemoria=[
            Promemoria(pk="vecchio", dat_giorno="2026-01-01", des_annotazioni="x"),
            Promemoria(pk="nuovo", dat_giorno="2026-12-20", des_annotazioni="è " * 80),
        ],
        dal=date(2026, 6, 1),
    )
    assert [e["UID"] for e in _eventi(testo)] == ["promemoria-nuovo@didupwrapper"]
    assert all(len(r.encode("utf-8")) <= 75 for r in testo.split("\r\n"))
    assert _eventi(testo)[0]["DESCRIPTION"] == ("è " * 80).strip()


@respx.mock
async def test_esporta_calendario_scrive_il_file(tmp_path: Path):
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.post(f"{BASE_URL}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json=DASHBOARD_CON_LEZIONE)
    )
    file = tmp_path / "registro.ics"
    async with _client() as didup:
        testo = await didup.esporta_calendario(file)
        senza_compiti = await didup.esporta_calendario(compiti=False)
    assert file.read_bytes() == testo.encode("utf-8")  # niente conversione degli a capo
    assert testo.count("BEGIN:VEVENT") == 1
    assert "BEGIN:VEVENT" not in senza_compiti


# --------------------------------------------------------------------------- #
# Comando da terminale                                                         #
# --------------------------------------------------------------------------- #
def _mock_api_vera() -> None:
    respx.post(f"{API}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.get(f"{API}famiglia/curriculum-alunno").mock(
        return_value=httpx.Response(200, json=CURRICULUM)
    )


@respx.mock
def test_cli_pagella_anno(file_sessione_valido: Path, capsys):  # noqa: F811
    _mock_api_vera()
    respx.post(f"{API}famiglia/votiscrutinio").mock(
        return_value=httpx.Response(200, json=PAGELLA_2025)
    )
    assert cli(["--file-sessione", str(file_sessione_valido), "pagella", "--anno", "2025"]) == 0
    uscita = capsys.readouterr().out
    assert "PRIMO QUADRIMESTRE" in uscita
    assert "ITALIANO" in uscita and "7" in uscita
    assert "SCRUTINIO FINALE - Ammesso alla classe successiva" in uscita


@respx.mock
def test_cli_calendario(file_sessione_valido: Path, tmp_path: Path, capsys):  # noqa: F811
    _mock_api_vera()
    respx.post(f"{API}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json=DASHBOARD_CON_LEZIONE)
    )
    file = tmp_path / "registro.ics"
    assert cli(["--file-sessione", str(file_sessione_valido), "calendario", str(file)]) == 0
    assert "Salvati 1 eventi" in capsys.readouterr().out
    assert file.read_text(encoding="utf-8").count("BEGIN:VEVENT") == 1
