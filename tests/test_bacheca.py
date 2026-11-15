"""Test del download degli allegati di bacheca, con HTTP mockato (respx)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from didupwrapper import (
    Allegato,
    AuthError,
    ComunicazioneBacheca,
    DiDUPClient,
    DiDUPClientSync,
    DiDUPError,
)
from didupwrapper.auth import ArgoConfig

BASE_URL = "https://test.local/api/rest/"
DOWNLOAD_URL = "https://didattica.test.local/famiglia/downloadallegatobacheca"
CONFIG = ArgoConfig(
    api_base_url=BASE_URL, download_allegato_bacheca_url=DOWNLOAD_URL, version="1.24.0"
)
# Lo storage da cui si scarica davvero: un host che non è di Argo.
URL_FILE = "https://storage.esterno.example/f/"

LOGIN_RESPONSE = {
    "success": True,
    "data": [{"token": "xauth-123", "codMin": "SC1", "opzioni": []}],
}
DASHBOARD_RESPONSE = {"success": True, "data": {"dati": [{"pk": "scheda-9"}]}}

PDF_1 = b"%PDF-uno" * 20_000  # più di un blocco, così passa dallo streaming
PDF_2 = b"%PDF-due"


def _client() -> DiDUPClient:
    return DiDUPClient(config=CONFIG, access_token="fake-oauth-token")


def _mock_base() -> None:
    respx.post(f"{BASE_URL}login").mock(return_value=httpx.Response(200, json=LOGIN_RESPONSE))
    respx.post(f"{BASE_URL}dashboard/dashboard").mock(
        return_value=httpx.Response(200, json=DASHBOARD_RESPONSE)
    )


def _mock_download(file: dict[str, bytes]) -> respx.Route:
    """``downloadallegatobacheca`` risponde con un URL per ogni uid conosciuto."""

    def risposta(request: httpx.Request) -> httpx.Response:
        uid = json.loads(request.content)["uid"]
        if uid not in file:
            return httpx.Response(200, json={"success": False, "msg": "Allegato non trovato"})
        return httpx.Response(200, json={"success": True, "url": f"{URL_FILE}{uid}"})

    for uid, contenuto in file.items():
        respx.get(f"{URL_FILE}{uid}").mock(return_value=httpx.Response(200, content=contenuto))
    return respx.post(DOWNLOAD_URL).mock(side_effect=risposta)


def _allegato(nome: str, pk: str) -> Allegato:
    return Allegato(nome_file=nome, pk=pk)


def test_comunicazione_ha_la_pk():
    com = ComunicazioneBacheca.model_validate(
        {"pk": "com-1", "listaAllegati": [{"nomeFile": "a.pdf", "pk": "u1"}]}
    )
    assert com.pk == "com-1"
    assert com.lista_allegati[0].pk == "u1"


@respx.mock
async def test_scarica_tutti_gli_allegati(tmp_path):
    _mock_base()
    rotta = _mock_download({"u1": PDF_1, "u2": PDF_2})
    cartella = tmp_path / "nuova" / "cartella"

    async with _client() as didup:
        percorsi = await didup.bacheca.scarica_allegati(
            [_allegato("circolare.pdf", "u1"), _allegato("modulo.pdf", "u2")], cartella
        )

    assert percorsi == [cartella / "circolare.pdf", cartella / "modulo.pdf"]
    assert percorsi[0].read_bytes() == PDF_1
    assert percorsi[1].read_bytes() == PDF_2
    assert sorted(p.name for p in cartella.iterdir()) == ["circolare.pdf", "modulo.pdf"]

    # La richiesta dell'URL porta uid, pkScheda della dashboard e i token.
    assert [json.loads(c.request.content) for c in rotta.calls] == [
        {"uid": "u1", "pkScheda": "scheda-9"},
        {"uid": "u2", "pkScheda": "scheda-9"},
    ]
    richiesta = rotta.calls.last.request
    assert richiesta.headers["authorization"] == "Bearer fake-oauth-token"
    assert richiesta.headers["x-auth-token"] == "xauth-123"


@respx.mock
async def test_i_token_non_vanno_a_host_esterni(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})

    async with _client() as didup:
        await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    headers = respx.calls.last.request.headers
    assert respx.calls.last.request.url.host == "storage.esterno.example"
    assert "authorization" not in headers
    assert "x-auth-token" not in headers


@respx.mock
async def test_i_token_vanno_agli_host_di_argo_e_url_relativo(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(
        return_value=httpx.Response(200, json={"success": True, "url": "file/u1"})
    )
    file = respx.get("https://didattica.test.local/famiglia/file/u1").mock(
        return_value=httpx.Response(200, content=PDF_2)
    )

    async with _client() as didup:
        await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    headers = file.calls.last.request.headers
    assert headers["authorization"] == "Bearer fake-oauth-token"
    assert headers["x-auth-token"] == "xauth-123"
    assert "content-type" not in headers


@respx.mock
async def test_redirect_seguito_senza_portarsi_dietro_i_token(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(
        return_value=httpx.Response(200, json={"success": True, "url": "file/u1"})
    )
    respx.get("https://didattica.test.local/famiglia/file/u1").mock(
        return_value=httpx.Response(302, headers={"location": f"{URL_FILE}u1"})
    )
    finale = respx.get(f"{URL_FILE}u1").mock(return_value=httpx.Response(200, content=PDF_2))

    async with _client() as didup:
        (percorso,) = await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert percorso.read_bytes() == PDF_2
    assert "authorization" not in finale.calls.last.request.headers
    assert "x-auth-token" not in finale.calls.last.request.headers


@respx.mock
@pytest.mark.parametrize(
    "nome",
    ["../../fuori.pdf", "..\\..\\fuori.pdf", "/etc/fuori.pdf", "C:\\Windows\\fuori.pdf"],
)
async def test_il_nome_del_server_non_esce_dalla_cartella(tmp_path, nome):
    _mock_base()
    _mock_download({"u1": PDF_2})
    cartella = tmp_path / "dentro"

    async with _client() as didup:
        (percorso,) = await didup.scarica_allegati([_allegato(nome, "u1")], cartella)

    assert percorso == cartella / "fuori.pdf"
    assert [p.name for p in tmp_path.iterdir()] == ["dentro"]


@respx.mock
async def test_nome_vuoto_usa_la_pk(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})

    async with _client() as didup:
        (percorso,) = await didup.scarica_allegati([_allegato("", "u1")], tmp_path)

    assert percorso.name == "allegato-u1"


@respx.mock
async def test_se_esiste_salta_non_tocca_la_rete(tmp_path):
    _mock_base()
    rotta = _mock_download({"u1": PDF_2})
    (tmp_path / "a.pdf").write_bytes(b"vecchio")

    async with _client() as didup:
        percorsi = await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert percorsi == [tmp_path / "a.pdf"]
    assert (tmp_path / "a.pdf").read_bytes() == b"vecchio"
    assert not rotta.called


@respx.mock
async def test_se_esiste_sovrascrivi(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})
    (tmp_path / "a.pdf").write_bytes(b"vecchio")

    async with _client() as didup:
        await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path, se_esiste="sovrascrivi")

    assert (tmp_path / "a.pdf").read_bytes() == PDF_2


@respx.mock
async def test_se_esiste_rinomina(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})
    (tmp_path / "a.pdf").write_bytes(b"vecchio")
    (tmp_path / "a (2).pdf").write_bytes(b"vecchio 2")

    async with _client() as didup:
        (percorso,) = await didup.scarica_allegati(
            [_allegato("a.pdf", "u1")], tmp_path, se_esiste="rinomina"
        )

    assert percorso == tmp_path / "a (3).pdf"
    assert percorso.read_bytes() == PDF_2
    assert (tmp_path / "a.pdf").read_bytes() == b"vecchio"


@respx.mock
@pytest.mark.parametrize("se_esiste", ["salta", "sovrascrivi", "rinomina"])
async def test_omonimi_nella_stessa_chiamata_non_si_sovrascrivono(tmp_path, se_esiste):
    _mock_base()
    _mock_download({"u1": PDF_1, "u2": PDF_2})

    async with _client() as didup:
        percorsi = await didup.scarica_allegati(
            [_allegato("a.pdf", "u1"), _allegato("a.pdf", "u2")], tmp_path, se_esiste=se_esiste
        )

    assert percorsi == [tmp_path / "a.pdf", tmp_path / "a (2).pdf"]
    assert percorsi[0].read_bytes() == PDF_1
    assert percorsi[1].read_bytes() == PDF_2


@respx.mock
async def test_accetta_una_comunicazione(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})
    com = ComunicazioneBacheca(lista_allegati=[_allegato("a.pdf", "u1")])

    async with _client() as didup:
        percorsi = await didup.bacheca.scarica_allegati(com, tmp_path)
        singolo = await didup.bacheca.scarica_allegato(com.lista_allegati[0], tmp_path / "x")

    assert percorsi == [tmp_path / "a.pdf"]
    assert singolo == tmp_path / "x" / "a.pdf"


@respx.mock
async def test_lista_vuota_non_fa_nulla(tmp_path):
    _mock_base()
    cartella = tmp_path / "mai-creata"

    async with _client() as didup:
        assert await didup.scarica_allegati([], cartella) == []

    assert not cartella.exists()


@respx.mock
async def test_errore_su_un_solo_allegato_resta_quello_originale(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(return_value=httpx.Response(401, json={"msg": "scaduto"}))

    async with _client() as didup:
        with pytest.raises(AuthError):
            await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert list(tmp_path.iterdir()) == []


@respx.mock
async def test_download_fallito_non_lascia_file_a_meta(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(
        return_value=httpx.Response(200, json={"success": True, "url": f"{URL_FILE}u1"})
    )
    respx.get(f"{URL_FILE}u1").mock(return_value=httpx.Response(500, text="boom"))

    async with _client() as didup:
        with pytest.raises(DiDUPError) as info:
            await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert info.value.status_code == 500
    assert list(tmp_path.iterdir()) == []


@respx.mock
async def test_errore_parziale_scarica_gli_altri_e_poi_segnala(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_1, "u3": PDF_2})

    async with _client() as didup:
        with pytest.raises(DiDUPError) as info:
            await didup.scarica_allegati(
                [
                    _allegato("a.pdf", "u1"),
                    _allegato("rotto.pdf", "sconosciuto"),
                    _allegato("senza-pk.pdf", ""),
                    _allegato("c.pdf", "u3"),
                ],
                tmp_path,
            )

    errore = info.value
    assert "2 allegati su 4" in errore.message
    assert errore.payload["scaricati"] == [tmp_path / "a.pdf", tmp_path / "c.pdf"]
    assert sorted(errore.payload["errori"]) == ["rotto.pdf", "senza-pk.pdf"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf", "c.pdf"]


@respx.mock
async def test_risposta_senza_url(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(return_value=httpx.Response(200, json={"success": True}))

    async with _client() as didup:
        with pytest.raises(DiDUPError, match="URL dell'allegato"):
            await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)


async def test_se_esiste_non_valido(tmp_path):
    didup = _client()
    try:
        with pytest.raises(ValueError, match="se_esiste"):
            await didup.scarica_allegati([], tmp_path, se_esiste="boh")  # type: ignore[arg-type]
    finally:
        await didup.aclose()


@respx.mock
def test_client_sincrono(tmp_path):
    _mock_base()
    _mock_download({"u1": PDF_2})

    with DiDUPClientSync(config=CONFIG, access_token="fake-oauth-token") as didup:
        percorsi = didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert percorsi == [tmp_path / "a.pdf"]
    assert percorsi[0].read_bytes() == PDF_2


@respx.mock
async def test_url_non_https_rifiutato(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(
        return_value=httpx.Response(
            200,
            json={"success": True, "url": "http://storage.esterno.example/f/u1?firma=segreta"},
        )
    )
    insicuro = respx.get(url__startswith="http://storage.esterno.example/").mock(
        return_value=httpx.Response(200, content=PDF_2)
    )

    async with _client() as didup:
        with pytest.raises(DiDUPError, match="HTTPS") as info:
            await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert not insicuro.called
    assert "segreta" not in str(info.value)
    assert list(tmp_path.iterdir()) == []


@respx.mock
async def test_url_firmato_non_finisce_negli_errori(tmp_path):
    _mock_base()
    respx.post(DOWNLOAD_URL).mock(
        return_value=httpx.Response(
            200, json={"success": True, "url": f"{URL_FILE}u1?firma=segreta"}
        )
    )
    respx.get(f"{URL_FILE}u1", params={"firma": "segreta"}).mock(
        return_value=httpx.Response(403, text="scaduto")
    )

    async with _client() as didup:
        with pytest.raises(DiDUPError) as info:
            await didup.scarica_allegati([_allegato("a.pdf", "u1")], tmp_path)

    assert info.value.request_url == f"{URL_FILE}u1"
    assert "segreta" not in str(info.value)
