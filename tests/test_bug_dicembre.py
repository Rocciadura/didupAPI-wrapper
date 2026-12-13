"""Regressioni per i bug trovati controllando il codice sui dati reali."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from didupwrapper import DashboardResponse
from didupwrapper.exceptions import from_response
from didupwrapper.models import Voto

from .test_models import DASHBOARD_JSON

VOTO = DASHBOARD_JSON["voti"][0]


class _ClientDashboard:
    """Un client finto che restituisce sempre la stessa dashboard."""

    def __init__(self, dashboard: dict[str, Any]) -> None:
        self.dashboard = DashboardResponse.model_validate(dashboard)

    async def get_dashboard(self, *, forza_refresh: bool = False) -> DashboardResponse:
        return self.dashboard


async def test_media_per_materia_esclude_annotazioni():
    # Le annotazioni come "G" e "AM" arrivano con valore 0 e codTipo "N":
    # Argo non li conta nella media e non dobbiamo contarli neanche noi.
    from didupwrapper.endpoints.voti import VotiEndpoint

    voti = [
        {**VOTO, "pk": "a", "codCodice": "7", "valore": 7.0, "codTipo": "V"},
        {**VOTO, "pk": "b", "codCodice": "G", "valore": 0.0, "codTipo": "N"},
        {**VOTO, "pk": "c", "codCodice": "AM", "valore": 0.0, "codTipo": "N"},
        {**VOTO, "pk": "d", "codCodice": "8", "valore": 8.0, "codTipo": "V"},
    ]
    endpoint = VotiEndpoint(_ClientDashboard({**DASHBOARD_JSON, "voti": voti}))  # type: ignore[arg-type]
    assert await endpoint.media_per_materia(VOTO["pkMateria"]) == 7.5


def test_voto_conta_nella_media():
    assert Voto.model_validate({**VOTO, "codTipo": "V"}).conta_nella_media
    assert not Voto.model_validate({**VOTO, "codTipo": "N", "valore": 0.0}).conta_nella_media
    assert not Voto.model_validate({**VOTO, "faMenoMedia": "S"}).conta_nella_media
    assert not Voto.model_validate({**VOTO, "valore": None}).conta_nella_media


def test_pk_letto_in_tutte_le_sezioni():
    dashboard = DashboardResponse.model_validate(
        {
            "voti": [{**VOTO, "pk": "pk-voto"}],
            "appello": [{"pk": "pk-app"}],
            "registro": [{"pk": "pk-reg"}],
            "noteDisciplinari": [{"pk": "pk-nota"}],
            "promemoria": [{"pk": "pk-prom"}],
            "fuoriClasse": [{"pk": "pk-fc"}],
        }
    )
    assert dashboard.voti[0].pk == "pk-voto"
    assert dashboard.appello[0].pk == "pk-app"
    assert dashboard.registro[0].pk == "pk-reg"
    assert dashboard.note_disciplinari[0].pk == "pk-nota"
    assert dashboard.promemoria[0].pk == "pk-prom"
    assert dashboard.fuori_classe[0].pk == "pk-fc"


def _risposta(status: int, **kwargs: Any) -> httpx.Response:
    return httpx.Response(status, request=httpx.Request("POST", "https://x.test/api"), **kwargs)


def test_errore_con_pagina_html_non_mette_tutto_l_html_nel_messaggio():
    pagina = (
        "<html>\r\n<head><title>503 Service Temporarily Unavailable</title></head>\r\n"
        "<body>\r\n<center><h1>503 Service Temporarily Unavailable</h1></center>\r\n"
        "<hr><center>nginx</center>\r\n</body>\r\n</html>\r\n"
    )
    errore = from_response(_risposta(503, text=pagina, headers={"content-type": "text/html"}))
    assert "<html>" not in str(errore)
    assert "503 Service Temporarily Unavailable" in str(errore)
    assert errore.payload == pagina  # il testo completo resta nel payload


def test_errore_testo_lunghissimo_viene_accorciato():
    errore = from_response(_risposta(500, text="x" * 5000))
    assert len(str(errore)) < 400


def test_errore_spring_usa_detail():
    corpo = {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "No endpoint POST /famiglia/api/votiscrutinio.",
    }
    errore = from_response(_risposta(404, json=corpo))
    assert "No endpoint POST /famiglia/api/votiscrutinio." in str(errore)


@pytest.mark.parametrize("payload", [{"msg": "Credenziali errate"}, {"message": "Errore"}])
def test_errore_messaggi_json_classici_invariati(payload: dict[str, str]):
    errore = from_response(_risposta(400, json=payload))
    assert next(iter(payload.values())) in str(errore)
