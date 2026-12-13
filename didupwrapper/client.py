"""Il client vero e proprio: :class:`DiDUPClient` (async) e
:class:`DiDUPClientSync` (la stessa cosa, ma sincrona).

Per arrivare ai dati servono tre passaggi, gli stessi che fa l'app:

1. login OAuth2/PKCE sul portale Argo, che ci dà un access token
   (se ne occupa :class:`~didupwrapper.auth.Autenticatore`);
2. ``POST login`` sull'API dell'app, che restituisce ``x-auth-token``,
   ``codMin`` e le ``opzioni`` del profilo;
3. ``POST dashboard/dashboard``, che manda praticamente tutti i dati in una
   volta sola. Gli endpoint poi prendono da lì la parte che serve.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar
from urllib.parse import urljoin, urlparse

import httpx

from .auth import (
    ArgoConfig,
    Autenticatore,
    Credenziali,
    SessioneToken,
    _random_string,
    _senza_query,
    formatta_data,
    recupera_versione_app,
)
from .calendario import crea_calendario
from .endpoints import (
    AssenzeEndpoint,
    BachecaEndpoint,
    FuoriClasseEndpoint,
    PromemoriaEndpoint,
    RegistroEndpoint,
    RicevimentoEndpoint,
    VotiEndpoint,
)
from .exceptions import DiDUPError, NetworkError, from_response, from_transport_error
from .models import (
    Allegato,
    AnnoCurriculum,
    ComunicazioneBacheca,
    DashboardResponse,
    DatiScuola,
    DettaglioProfilo,
    Docente,
    EventoAppello,
    FuoriClasse,
    Materia,
    Medie,
    NotaDisciplinare,
    OraLezione,
    Periodo,
    PeriodoScrutinio,
    Prenotazione,
    Promemoria,
    RegistroLezione,
    Ricevimenti,
    RicevimentoPrenotato,
    StatoNovita,
    Tasse,
    Voto,
)

if TYPE_CHECKING:
    from .endpoints.bacheca import SeEsiste
    from .models import FileBachecaAlunno

__all__ = ["DiDUPClient", "DiDUPClientSync", "Profilo"]

T = TypeVar("T")

logger = logging.getLogger("didupwrapper.client")

# I server Argo a volte sono lenti (la dashboard "dal 2000" è grossa): meglio
# un timeout largo che un errore a vuoto.
_TIMEOUT_DEFAULT = 60.0
# Errori del server per cui ha senso riprovare: il gateway davanti all'API
# risponde così quando il backend è sovraccarico o si sta riavviando.
_STATUS_RITENTABILI = frozenset({502, 503, 504})
# Attesa prima del primo nuovo tentativo; raddoppia a ogni giro (1s, 2s, 4s...).
_ATTESA_RITENTATIVO = 1.0

# Gli allegati si scrivono su disco a blocchi, senza tenerli tutti in memoria.
_BLOCCO_DOWNLOAD = 64 * 1024
_MAX_REDIRECT_DOWNLOAD = 5

_LOGIN_PATH = "login"
_PROFILO_PATH = "profilo"
_DASHBOARD_PATH = "dashboard/dashboard"
_NOVITA_PATH = "dashboard/what"
_DETTAGLIO_PROFILO_PATH = "dettaglioprofilo"
# Questi stanno sotto "famiglia/" (come downloadallegatobacheca): alla radice
# dell'API il server risponde 404 "No endpoint".
_ORARIO_GIORNO_PATH = "famiglia/orario-giorno"
_VOTI_SCRUTINIO_PATH = "famiglia/votiscrutinio"
_STORICO_BACHECA_PATH = "famiglia/storicobacheca"
_CURRICULUM_PATH = "famiglia/curriculum-alunno"
_DATI_SCUOLA_PATH = "datiscuola"
_TASSE_PATH = "pagamenti/listatassealunni"

# Un anno scolastico: l'anno di inizio (2024 = 2024/25), una voce del
# curriculum o il suo pk_scheda.
Anno = int | str | AnnoCurriculum
# Chiedendo i dati "aggiornati dal 2000" il server ci manda tutto.
_DATA_INIZIO_DEFAULT = "2000-01-01 00:00:00.000"


def _leggi_file_sessione(percorso: Path) -> SessioneToken | None:
    """La sessione salvata in ``percorso``, o ``None`` se non c'è o non si legge."""
    try:
        return SessioneToken.importa(json.loads(percorso.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("File di sessione %s non leggibile (%s): lo ignoro", percorso, exc)
        return None


def _scrivi_file_sessione(percorso: Path, sessione: SessioneToken) -> None:
    """Salva la sessione in modo atomico, leggibile solo dall'utente (dove si può)."""
    percorso.parent.mkdir(parents=True, exist_ok=True)
    temporaneo = percorso.with_name(percorso.name + ".tmp")
    descrittore = os.open(temporaneo, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descrittore, "w", encoding="utf-8") as f:
        json.dump(sessione.esporta(), f)
    os.replace(temporaneo, percorso)


@dataclass(frozen=True)
class Profilo:
    """Un profilo dell'account: con un account genitore ce n'è uno per figlio.

    ``indice`` è la posizione nella risposta di ``POST login`` e si può passare
    a :meth:`DiDUPClient.seleziona_profilo`. Nome e cognome arrivano da
    ``GET profilo``; per i profili disabilitati restano vuoti.
    """

    indice: int
    token: str | None = field(repr=False)
    cod_min: str | None
    nome: str = ""
    cognome: str = ""
    nominativo: str = ""
    disabilitato: bool = False
    dati_login: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def nome_completo(self) -> str:
        return self.nominativo or f"{self.cognome} {self.nome}".strip()

    def corrisponde(self, cercato: str) -> bool:
        """Vero se ``cercato`` è il nome, nome e cognome (in qualsiasi ordine)
        o una parola del nominativo. Non distingue maiuscole e spazi doppi."""
        cercato = " ".join(cercato.split()).casefold()
        if not cercato:
            return False
        nome = " ".join(self.nome.split()).casefold()
        cognome = " ".join(self.cognome.split()).casefold()
        nominativo = " ".join(self.nome_completo.split()).casefold()
        return cercato in (nome, nominativo, f"{nome} {cognome}", f"{cognome} {nome}") or (
            cercato in nominativo.split()
        )


class DiDUPClient:
    """Client asincrono per DiDUP.

    Il modo più comodo di usarlo è come context manager: all'ingresso fa il
    login, all'uscita chiude la connessione::

        async with DiDUPClient("SC12345", "mario.rossi", "password") as didup:
            voti = await didup.get_voti()

    ``timeout`` (secondi, o un ``httpx.Timeout``) vale per ogni richiesta,
    login compreso. Se il server non risponde in tempo, non è raggiungibile o
    risponde 502/503/504, la richiesta viene ripetuta fino a ``tentativi``
    volte, aspettando un po' di più ogni volta; se fallisce anche l'ultima
    arriva un :class:`~didupwrapper.exceptions.NetworkError` (o un
    :class:`~didupwrapper.exceptions.RequestTimeoutError`). Con
    ``tentativi=0`` non si riprova mai.

    Per non rifare il login a ogni avvio passa ``file_sessione``: il token
    viene letto da lì all'avvio e risalvato ogni volta che cambia. Quando
    scade viene rinnovato con il refresh token, senza password. In
    alternativa usa :meth:`esporta_sessione` e il parametro ``sessione``.
    """

    def __init__(
        self,
        codice_scuola: str | None = None,
        username: str | None = None,
        password: str | None = None,
        *,
        config: ArgoConfig | None = None,
        timeout: float | httpx.Timeout = _TIMEOUT_DEFAULT,
        tentativi: int = 2,
        http_client: httpx.AsyncClient | None = None,
        access_token: str | None = None,
        version: str | None = None,
        auto_versione: bool = False,
        sessione: dict[str, Any] | None = None,
        file_sessione: str | os.PathLike[str] | None = None,
    ) -> None:
        if tentativi < 0:
            raise ValueError("tentativi deve essere >= 0")
        self._tentativi = tentativi
        self._config = config or ArgoConfig()
        if version is not None:
            self._config = replace(self._config, version=version)
        self._auto_versione = auto_versione
        self._versione_risolta = False

        credenziali = (
            Credenziali(codice_scuola, username, password)
            if codice_scuola is not None and username is not None and password is not None
            else None
        )
        self._file_sessione = Path(file_sessione) if file_sessione is not None else None
        token: SessioneToken | None = None
        if sessione is not None:
            token = SessioneToken.importa(sessione)
        elif self._file_sessione is not None:
            token = _leggi_file_sessione(self._file_sessione)
        if token is None and access_token:
            token = SessioneToken(access_token=access_token)
        self._auth = Autenticatore(
            credenziali,
            self._config,
            sessione=token,
            timeout=timeout,
            on_sessione=self._salva_sessione if self._file_sessione is not None else None,
        )

        self._proprio_http = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=self._config.api_base_url, timeout=timeout
        )

        self._login_data: dict[str, Any] | None = None
        # Tutti i profili restituiti da ``POST login`` (uno per figlio negli
        # account genitore) e quello scelto, ricordato per indice e token così
        # da ritrovarlo quando il login va rifatto.
        self._profili_login: list[dict[str, Any]] = []
        self._indice_profilo = 0
        self._token_profilo: str | None = None
        self._dashboard_cache: DashboardResponse | None = None
        # Più chiamate in parallelo (es. asyncio.gather) senza una sessione
        # valida farebbero ognuna il proprio login: il lock ne lascia passare
        # uno solo, le altre aspettano e usano la stessa sessione.
        self._lock_login = asyncio.Lock()
        self.voti = VotiEndpoint(self)
        self.assenze = AssenzeEndpoint(self)
        self.registro = RegistroEndpoint(self)
        self.bacheca = BachecaEndpoint(self)
        self.promemoria = PromemoriaEndpoint(self)
        self.fuori_classe = FuoriClasseEndpoint(self)
        self.ricevimento = RicevimentoEndpoint(self)

    # ------------------------------------------------------------------ #
    # Ciclo di vita / context manager                                    #
    # ------------------------------------------------------------------ #
    async def __aenter__(self) -> DiDUPClient:
        try:
            await self.login()
        except BaseException:
            # Se il login fallisce __aexit__ non viene chiamato: chiudiamo noi.
            await self.aclose()
            raise
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._proprio_http:
            await self._http.aclose()

    # ------------------------------------------------------------------ #
    # Autenticazione                                                     #
    # ------------------------------------------------------------------ #
    async def login(self) -> None:
        """Fa il login completo (OAuth + login dell'app). Se sei già dentro non fa nulla."""
        async with self._lock_login:
            await self._assicura_versione()
            await self._con_ritentativi(lambda: self._auth.assicura_sessione(self._http))
            if self._login_data is None:
                await self._login_applicativo()

    async def _assicura_versione(self) -> None:
        """Con ``auto_versione=True`` chiede allo store qual è l'ultima versione dell'app."""
        if not self._auto_versione or self._versione_risolta:
            return
        versione = await recupera_versione_app()
        if versione:
            self._config = replace(self._config, version=versione)
            self._auth.config = self._config
        self._versione_risolta = True

    @property
    def versione(self) -> str:
        """La versione (``argo-client-version``) attualmente in uso."""
        return self._config.version

    async def _login_applicativo(self) -> dict[str, Any] | None:
        """Il ``login`` dell'app: ci restituisce x-auth-token, codMin e opzioni."""
        dati = await self._post(
            _LOGIN_PATH,
            json={
                "lista-opzioni-notifiche": "{}",
                "lista-x-auth-token": "[]",
                "clientID": _random_string(163),
            },
        )
        self._verifica_success(dati)
        lista = (dati or {}).get("data") or []
        if not lista:
            raise DiDUPError("Login applicativo: nessun profilo restituito", payload=dati)
        self._profili_login = list(lista)
        self._login_data = lista[self._ritrova_profilo(lista)]
        return self._login_data

    def _ritrova_profilo(self, lista: list[dict[str, Any]]) -> int:
        """L'indice del profilo scelto nella nuova risposta di login.

        Se il login va rifatto (sessione scaduta) non vogliamo tornare di
        nascosto al primo figlio: cerchiamo lo stesso token, altrimenti lo
        stesso indice; se nessuno dei due regge è meglio un errore.
        """
        if self._token_profilo is not None:
            for indice, voce in enumerate(lista):
                if voce.get("token") == self._token_profilo:
                    self._indice_profilo = indice
                    return indice
        if self._indice_profilo >= len(lista):
            raise DiDUPError(
                f"Il profilo selezionato (indice {self._indice_profilo}) non è più "
                f"tra quelli dell'account ({len(lista)} profili)",
                payload=lista,
            )
        self._token_profilo = lista[self._indice_profilo].get("token")
        return self._indice_profilo

    # ------------------------------------------------------------------ #
    # Profili (account genitore con più figli)                           #
    # ------------------------------------------------------------------ #
    async def get_profili(self) -> list[Profilo]:
        """Tutti i profili dell'account, con nome e cognome dell'alunno.

        Per ogni profilo attivo fa una ``GET profilo`` con il suo token.
        """
        if self._login_data is None:
            await self.login()
        profili = []
        for indice, voce in enumerate(self._profili_login):
            disabilitato = bool(voce.get("profiloDisabilitato"))
            alunno: dict[str, Any] = {}
            if not disabilitato:
                headers: dict[str, str] = {}
                if voce.get("token"):
                    headers["x-auth-token"] = voce["token"]
                if voce.get("codMin"):
                    headers["x-cod-min"] = voce["codMin"]
                dati = await self._get(_PROFILO_PATH, headers=headers)
                self._verifica_success(dati)
                alunno = ((dati or {}).get("data") or {}).get("alunno") or {}
            profili.append(
                Profilo(
                    indice=indice,
                    token=voce.get("token"),
                    cod_min=voce.get("codMin"),
                    nome=alunno.get("nome") or "",
                    cognome=alunno.get("cognome") or "",
                    nominativo=alunno.get("nominativo") or "",
                    disabilitato=disabilitato,
                    dati_login=voce,
                )
            )
        return profili

    async def seleziona_profilo(self, profilo: Profilo | int | str) -> Profilo:
        """Rende attivo un profilo e svuota la cache della dashboard.

        ``profilo`` può essere un :class:`Profilo` di :meth:`get_profili`,
        il suo indice oppure il nome dell'alunno (vedi :meth:`Profilo.corrisponde`).
        """
        profili = await self.get_profili()
        if isinstance(profilo, Profilo):
            scelti = [p for p in profili if p.indice == profilo.indice]
        elif isinstance(profilo, int):
            scelti = [p for p in profili if p.indice == profilo]
        else:
            scelti = [p for p in profili if p.corrisponde(profilo)]
        if len(scelti) != 1:
            nomi = ", ".join(p.nome_completo or f"#{p.indice}" for p in profili)
            motivo = "Nessun profilo" if not scelti else "Più profili"
            raise DiDUPError(f"{motivo} corrisponde a {profilo!r} (profili dell'account: {nomi})")
        scelto = scelti[0]
        if scelto.disabilitato:
            raise DiDUPError(f"Il profilo #{scelto.indice} è disabilitato")
        self._attiva_profilo(scelto)
        return scelto

    def _attiva_profilo(self, profilo: Profilo) -> None:
        """Rende attivo ``profilo`` (già letto con :meth:`get_profili`), senza richieste."""
        if self._indice_profilo == profilo.indice and self._login_data is not None:
            return
        self._indice_profilo = profilo.indice
        self._token_profilo = profilo.token
        self._login_data = self._profili_login[profilo.indice]
        self.invalida_cache()

    @property
    def indice_profilo(self) -> int:
        """L'indice del profilo attivo (0 se non ne hai scelto uno)."""
        return self._indice_profilo

    def esporta_sessione(self) -> dict[str, Any]:
        """Il token attuale come dizionario salvabile in JSON.

        Ripassalo come ``sessione=`` a un nuovo client per ripartire senza
        login. Contiene i token di accesso: tienilo al sicuro come una
        password. Il refresh token cambia a ogni rinnovo, quindi va risalvato
        dopo l'uso (con ``file_sessione`` succede da solo).
        """
        if self._auth.sessione is None:
            raise DiDUPError("Nessuna sessione da esportare: fai prima il login")
        return self._auth.sessione.esporta()

    def _salva_sessione(self, sessione: SessioneToken) -> None:
        assert self._file_sessione is not None
        _scrivi_file_sessione(self._file_sessione, sessione)

    @property
    def autenticato(self) -> bool:
        return self._auth.autenticato and self._login_data is not None

    # ------------------------------------------------------------------ #
    # Richieste HTTP di basso livello                                    #
    # ------------------------------------------------------------------ #
    def _headers(self) -> dict[str, str]:
        sessione = self._auth.sessione
        headers = self._config.headers_base()
        if sessione is not None:
            headers["authorization"] = f"Bearer {sessione.access_token}"
            if sessione.expires_at is not None:
                headers["x-date-exp-auth"] = formatta_data(sessione.expire_datetime)
        if self._login_data is not None:
            if self._login_data.get("token"):
                headers["x-auth-token"] = self._login_data["token"]
            if self._login_data.get("codMin"):
                headers["x-cod-min"] = self._login_data["codMin"]
        return headers

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if not self._auth.autenticato:
            async with self._lock_login:
                # Mentre aspettavamo il lock un'altra chiamata può aver già
                # rifatto il login: in quel caso non serve rifarlo.
                if not self._auth.autenticato:
                    # Il token OAuth è scaduto (o non c'è ancora): ne prendiamo
                    # uno nuovo. Il vecchio x-auth-token era legato alla sessione
                    # precedente, quindi rifacciamo anche il login dell'app.
                    await self._con_ritentativi(lambda: self._auth.assicura_sessione(self._http))
                    if self._login_data is not None and path != _LOGIN_PATH:
                        self._login_data = None
                        await self._login_applicativo()
        extra_headers = kwargs.pop("headers", {})
        return await self._con_ritentativi(
            lambda: self._invia(method, path, extra_headers, kwargs)
        )

    async def _con_ritentativi(self, operazione: Callable[[], Awaitable[T]]) -> T:
        """Esegue ``operazione`` e la ripete se fallisce per un problema passeggero.

        Si riprova solo per errori di rete, timeout e 502/503/504. Le POST che
        facciamo (login e dashboard) leggono soltanto, quindi ripeterle è sicuro.
        """
        tentativo = 0
        while True:
            try:
                return await operazione()
            except DiDUPError as exc:
                ritentabile = (
                    isinstance(exc, NetworkError) or exc.status_code in _STATUS_RITENTABILI
                )
                if not ritentabile or tentativo >= self._tentativi:
                    raise
                attesa = _ATTESA_RITENTATIVO * 2**tentativo
                tentativo += 1
                logger.warning(
                    "%s: nuovo tentativo %d di %d tra %.0fs",
                    exc,
                    tentativo,
                    self._tentativi,
                    attesa,
                )
                await asyncio.sleep(attesa)

    async def _invia(
        self, method: str, path: str, extra_headers: dict[str, str], kwargs: dict[str, Any]
    ) -> Any:
        """Una singola richiesta all'API, senza nuovi tentativi."""
        headers = {**self._headers(), **extra_headers}
        try:
            risposta = await self._http.request(method, path, headers=headers, **kwargs)
        except httpx.TransportError as exc:
            raise from_transport_error(exc) from exc
        if risposta.is_error:
            raise from_response(risposta)
        if not risposta.content:
            return None
        try:
            return risposta.json()
        except ValueError as exc:
            # Capita per esempio con le pagine HTML di manutenzione.
            raise DiDUPError(
                "Il server ha risposto con qualcosa che non è JSON",
                status_code=risposta.status_code,
                payload=risposta.text,
                request_url=str(risposta.request.url),
            ) from exc

    async def _post(self, path: str, **kwargs: Any) -> Any:
        return await self._request("POST", path, **kwargs)

    async def _get(self, path: str, **kwargs: Any) -> Any:
        return await self._request("GET", path, **kwargs)

    @staticmethod
    def _verifica_success(dati: Any) -> None:
        if isinstance(dati, dict) and dati.get("success") is False:
            raise DiDUPError(dati.get("msg") or "Richiesta DiDUP non riuscita", payload=dati)

    # ------------------------------------------------------------------ #
    # Download degli allegati                                            #
    # ------------------------------------------------------------------ #
    async def _url_allegato_bacheca(self, uid: str) -> str:
        """Chiede ad Argo l'URL temporaneo da cui scaricare un allegato di bacheca."""
        dashboard = await self.get_dashboard()
        endpoint = self._config.download_allegato_bacheca_url
        dati = await self._post(endpoint, json={"uid": uid, "pkScheda": dashboard.pk})
        self._verifica_success(dati)
        url = dati.get("url") if isinstance(dati, dict) else None
        if not isinstance(url, str) or not url.strip():
            raise DiDUPError(
                "Argo non ha restituito l'URL dell'allegato", payload=dati, request_url=endpoint
            )
        return urljoin(endpoint, url.strip())

    def _headers_download(self, url: str) -> dict[str, str]:
        """Gli header per scaricare un file: i token vanno solo agli host di Argo.

        L'URL lo decide il server e può puntare a uno storage esterno: lì i
        token non devono arrivare (e un URL già firmato li rifiuterebbe).
        """
        host_argo = {
            urlparse(self._config.api_base_url).hostname,
            urlparse(self._config.download_allegato_bacheca_url).hostname,
        }
        if urlparse(url).hostname not in host_argo:
            return {}
        headers = self._headers()
        headers.pop("content-type", None)
        headers["accept"] = "*/*"
        return headers

    async def _scarica_su_file(self, url: str, destinazione: Path) -> None:
        """Scarica ``url`` in ``destinazione``, che compare solo a download finito."""
        await self._con_ritentativi(lambda: self._scarica_una_volta(url, destinazione))

    async def _scarica_una_volta(self, url: str, destinazione: Path) -> None:
        parziale = destinazione.with_name(destinazione.name + ".parziale")
        try:
            for _ in range(_MAX_REDIRECT_DOWNLOAD + 1):
                if urlparse(url).scheme != "https":
                    raise DiDUPError(
                        "Download rifiutato: l'allegato non è su HTTPS",
                        request_url=_senza_query(url),
                    )
                async with self._http.stream(
                    "GET", url, headers=self._headers_download(url)
                ) as risposta:
                    # I redirect li seguiamo a mano, per ricalcolare gli header
                    # a ogni salto invece di portarci dietro i token.
                    if risposta.is_redirect and risposta.headers.get("location"):
                        url = urljoin(url, risposta.headers["location"])
                        continue
                    if risposta.is_error:
                        await risposta.aread()
                        # L'URL di download può essere firmato: niente query negli errori.
                        raise from_response(risposta, url=_senza_query(url))
                    file = await asyncio.to_thread(parziale.open, "wb")
                    try:
                        async for blocco in risposta.aiter_bytes(_BLOCCO_DOWNLOAD):
                            await asyncio.to_thread(file.write, blocco)
                    finally:
                        await asyncio.to_thread(file.close)
                await asyncio.to_thread(parziale.replace, destinazione)
                return
            raise DiDUPError(
                "Troppi redirect scaricando l'allegato", request_url=_senza_query(url)
            )
        except httpx.TransportError as exc:
            raise from_transport_error(exc, url=_senza_query(url)) from exc
        finally:
            parziale.unlink(missing_ok=True)

    # ------------------------------------------------------------------ #
    # Dashboard                                                          #
    # ------------------------------------------------------------------ #
    async def get_dashboard(self, *, forza_refresh: bool = False) -> DashboardResponse:
        """Scarica la dashboard e la tiene in cache.

        Le chiamate successive usano la copia in cache; passa
        ``forza_refresh=True`` se vuoi i dati freschi dal server.
        """
        if self._dashboard_cache is not None and not forza_refresh:
            return self._dashboard_cache

        if self._login_data is None:
            await self.login()

        dati = await self._post(
            _DASHBOARD_PATH,
            json={
                "dataultimoaggiornamento": _DATA_INIZIO_DEFAULT,
                "opzioni": self._opzioni_serializzate(),
            },
        )
        self._verifica_success(dati)
        contenuto = _estrai_dashboard(dati)
        if not isinstance(contenuto, dict):
            raise DiDUPError("La dashboard è arrivata vuota o in un formato inatteso", payload=dati)
        dashboard = DashboardResponse.model_validate(contenuto)
        self._dashboard_cache = dashboard
        return dashboard

    def _opzioni_serializzate(self) -> str:
        """Le ``opzioni`` del profilo, nel formato stringa JSON che vuole l'API."""
        opzioni = (self._login_data or {}).get("opzioni") or []
        mappa = {o["chiave"]: o["valore"] for o in opzioni if "chiave" in o}
        return json.dumps(mappa, separators=(",", ":"))

    def invalida_cache(self) -> None:
        """Butta la dashboard in cache: la prossima richiesta la riscarica."""
        self._dashboard_cache = None

    # ------------------------------------------------------------------ #
    # Scorciatoie                                                        #
    # ------------------------------------------------------------------ #
    async def get_voti(self) -> list[Voto]:
        return await self.voti.lista()

    async def get_assenze(self) -> list[EventoAppello]:
        return await self.assenze.lista()

    async def get_registro(self) -> list[RegistroLezione]:
        return await self.registro.lista()

    async def get_bacheca(self) -> list[ComunicazioneBacheca]:
        return await self.bacheca.lista()

    async def get_bacheca_alunno(self) -> list[FileBachecaAlunno]:
        return await self.bacheca.file_alunno()

    async def scarica_allegati(
        self,
        allegati: ComunicazioneBacheca | Iterable[Allegato],
        cartella: str | Path = ".",
        *,
        se_esiste: SeEsiste = "salta",
    ) -> list[Path]:
        """Scarica gli allegati di bacheca: vedi :meth:`BachecaEndpoint.scarica_allegati`."""
        return await self.bacheca.scarica_allegati(allegati, cartella, se_esiste=se_esiste)

    async def get_promemoria(self) -> list[Promemoria]:
        return await self.promemoria.lista()

    async def get_fuori_classe(self) -> list[FuoriClasse]:
        return await self.fuori_classe.lista()

    async def get_note_disciplinari(self) -> list[NotaDisciplinare]:
        return (await self.get_dashboard()).note_disciplinari

    async def get_materie(self) -> list[Materia]:
        return (await self.get_dashboard()).lista_materie

    async def get_docenti(self) -> list[Docente]:
        return (await self.get_dashboard()).lista_docenti_classe

    async def get_periodi(self) -> list[Periodo]:
        return (await self.get_dashboard()).lista_periodi

    async def get_prenotazioni(self) -> list[Prenotazione]:
        return (await self.get_dashboard()).prenotazioni_alunni

    async def get_ricevimenti(self) -> Ricevimenti:
        return await self.ricevimento.carica()

    async def get_ricevimenti_prenotati(self) -> list[RicevimentoPrenotato]:
        return await self.ricevimento.prenotati()

    async def get_media_generale(self) -> float | None:
        return (await self.get_dashboard()).media_generale

    async def get_medie(self) -> Medie:
        """Le medie calcolate da Argo: generale, per materia, per periodo e per mese."""
        return await self.voti.medie()

    async def esporta_calendario(
        self,
        percorso: str | os.PathLike[str] | None = None,
        *,
        compiti: bool = True,
        promemoria: bool = True,
        adesioni: bool = True,
        dal: date | None = None,
    ) -> str:
        """Compiti, promemoria e adesioni da confermare, in formato ``.ics``.

        Restituisce il testo del calendario e, se passi ``percorso``, lo
        scrive anche nel file, pronto da importare in Google Calendar,
        Outlook o sul telefono. Con ``dal`` salta gli eventi precedenti.
        """
        dashboard = await self.get_dashboard()
        testo = crea_calendario(
            compiti=dashboard.registro if compiti else (),
            promemoria=dashboard.promemoria if promemoria else (),
            comunicazioni=dashboard.bacheca if adesioni else (),
            dal=dal,
        )
        if percorso is not None:
            # newline="" perché il formato vuole già le righe chiuse da \r\n.
            with open(percorso, "w", encoding="utf-8", newline="") as f:
                f.write(testo)
        return testo

    # ------------------------------------------------------------------ #
    # Endpoint dedicati (non passano dalla dashboard e non usano la cache) #
    # ------------------------------------------------------------------ #
    async def _dati(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        """Chiama ``path`` e restituisce il blocco ``data`` della risposta."""
        if self._login_data is None:
            await self.login()
        dati = await self._request(method, path, **kwargs)
        self._verifica_success(dati)
        contenuto = dati.get("data") if isinstance(dati, dict) else None
        if not isinstance(contenuto, dict):
            raise DiDUPError(f"Risposta di {path} in un formato inatteso", payload=dati)
        return contenuto

    async def get_orario_giorno(
        self, giorno: date | str | None = None, *, anche_ore_vuote: bool = False
    ) -> list[OraLezione]:
        """L'orario delle lezioni di un giorno (default: oggi), ordinato per ora.

        ``giorno`` è una :class:`~datetime.date` o una stringa ``YYYY-MM-DD``.
        Argo manda anche le ore senza lezione (``mostra=False``, tutto vuoto):
        di default le togliamo, con ``anche_ore_vuote=True`` restano.
        """
        if giorno is None:
            giorno = date.today()
        if isinstance(giorno, date):
            giorno = giorno.isoformat()
        dati = await self._dati("POST", _ORARIO_GIORNO_PATH, json={"datGiorno": giorno})
        per_ora = dati.get("dati") or {}
        ore = [
            OraLezione.model_validate(voce)
            for voci in (per_ora.values() if isinstance(per_ora, dict) else [])
            for voce in (voci or [])
            if isinstance(voce, dict)
        ]
        if not anche_ore_vuote:
            ore = [o for o in ore if o.mostra]
        return sorted(ore, key=lambda o: o.num_ora if o.num_ora is not None else 0)

    async def get_voti_scrutinio(self, anno: Anno | None = None) -> list[PeriodoScrutinio]:
        """La pagella: voti di scrutinio ed esito, un elemento per periodo.

        Senza ``anno`` è quella dell'anno in corso. Per un anno passato passa
        l'anno di inizio (es. ``2024`` per il 2024/25), una voce di
        :meth:`get_curriculum` o il suo ``pk_scheda``.
        """
        dati = await self._dati("POST", _VOTI_SCRUTINIO_PATH, json=await self._corpo_scheda(anno))
        return [
            PeriodoScrutinio.model_validate(periodo)
            for scheda in dati.get("votiScrutinio") or []
            for periodo in (scheda or {}).get("periodi") or []
        ]

    async def get_storico_bacheca(self, anno: Anno | None = None) -> list[ComunicazioneBacheca]:
        """Tutte le comunicazioni di bacheca, anche quelle che la dashboard non manda più.

        Senza ``anno`` sono quelle dell'anno in corso; ``anno`` funziona come
        in :meth:`get_voti_scrutinio`.

        Nelle risposte viste finora ``lista_allegati`` qui arriva vuota: per
        gli allegati usa le comunicazioni di :meth:`get_bacheca`.
        """
        dati = await self._dati("POST", _STORICO_BACHECA_PATH, json=await self._corpo_scheda(anno))
        comunicazioni = dati.get("bacheca") or []
        return [ComunicazioneBacheca.model_validate(c) for c in comunicazioni]

    async def get_curriculum(self) -> list[AnnoCurriculum]:
        """Il curriculum dell'alunno: classe, esito e credito di ogni anno."""
        dati = await self._dati("GET", _CURRICULUM_PATH)
        return [AnnoCurriculum.model_validate(a) for a in dati.get("curriculum") or []]

    async def _corpo_scheda(self, anno: Anno | None) -> dict[str, Any]:
        """Il corpo della richiesta per un anno scolastico: ``{}`` è l'anno in corso."""
        if anno is None:
            return {}
        if isinstance(anno, AnnoCurriculum):
            pk = anno.pk_scheda
        elif isinstance(anno, str):
            pk = anno
        else:
            curriculum = await self.get_curriculum()
            trovati = [a.pk_scheda for a in curriculum if a.anno == anno and a.pk_scheda]
            if not trovati:
                disponibili = sorted({a.anno for a in curriculum if a.anno is not None})
                raise DiDUPError(
                    f"Anno {anno} non trovato nel curriculum. Anni disponibili: "
                    + (", ".join(map(str, disponibili)) or "nessuno")
                )
            pk = trovati[0]
        if not pk:
            raise DiDUPError("Questo anno del curriculum non ha un pk_scheda")
        return {"pkScheda": pk}

    async def get_dettaglio_profilo(self) -> DettaglioProfilo:
        """I dati anagrafici dell'alunno del profilo attivo."""
        return DettaglioProfilo.model_validate(
            await self._dati("POST", _DETTAGLIO_PROFILO_PATH, json={})
        )

    async def get_dati_scuola(self) -> DatiScuola:
        """I recapiti della scuola: nome, email, PEC, telefono e dirigente."""
        return DatiScuola.model_validate(await self._dati("GET", _DATI_SCUOLA_PATH))

    async def get_tasse(self) -> Tasse:
        """Le tasse e i contributi da pagare (o pagati) dell'alunno del profilo attivo."""
        # Il server vuole la pk della scheda dell'alunno, che arriva da "profilo":
        # senza risponde 500.
        profilo = await self._dati("GET", _PROFILO_PATH)
        pk_scheda = (profilo.get("scheda") or {}).get("pk")
        if not pk_scheda:
            raise DiDUPError("Il profilo non ha una scheda alunno", payload=profilo)
        dati = await self._request("POST", _TASSE_PATH, json={"pkScheda": pk_scheda})
        self._verifica_success(dati)
        if not isinstance(dati, dict) or not isinstance(dati.get("data", []), list):
            raise DiDUPError(f"Risposta di {_TASSE_PATH} in un formato inatteso", payload=dati)
        return Tasse.model_validate(dati)

    async def controlla_novita(self, dal: datetime | str) -> StatoNovita:
        """Chiede al server se ci sono dati nuovi dopo ``dal``, senza scaricare la dashboard.

        È la chiamata leggera che usa l'app prima di riscaricare tutto: se
        ``is_modificato`` è ``False`` la dashboard in cache è ancora buona.
        ``dal`` è un :class:`~datetime.datetime` o una stringa nel formato
        dell'API (``YYYY-MM-DD HH:MM:SS.mmm``).

        Il server tiene conto anche della dashboard scaricata con il login in
        corso: finché non la scarichi almeno una volta risponde sempre
        ``is_modificato=True``, qualunque sia ``dal``.
        """
        if isinstance(dal, datetime):
            dal = formatta_data(dal)
        dati = await self._dati(
            "POST",
            _NOVITA_PATH,
            json={"dataultimoaggiornamento": dal, "opzioni": self._opzioni_serializzate()},
        )
        lista = dati.get("dati") or []
        if not lista or not isinstance(lista[0], dict):
            raise DiDUPError("dashboard/what non ha restituito dati", payload=dati)
        return StatoNovita.model_validate(lista[0])


def _estrai_dashboard(dati: Any) -> Any:
    """Tira fuori la dashboard dall'involucro ``{"data": {"dati": [{...}]}}`` di Argo."""
    if not isinstance(dati, dict):
        return dati
    contenuto = dati.get("data", dati)
    if isinstance(contenuto, dict) and "dati" in contenuto:
        dati_list = contenuto["dati"]
        if isinstance(dati_list, list) and dati_list:
            return dati_list[0]
        return dati_list
    return contenuto


class DiDUPClientSync:
    """La versione sincrona di :class:`DiDUPClient`, per chi non usa asyncio.

    Sotto il cofano gira il client async su un event loop tutto suo, sempre
    lo stesso, così la connessione httpx resta valida tra una chiamata e l'altra.

    Esempio::

        with DiDUPClientSync("SC12345", "mario.rossi", "password") as didup:
            print(didup.get_media_generale())
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._loop = asyncio.new_event_loop()
        try:
            self._async = DiDUPClient(*args, **kwargs)
        except BaseException:
            self._loop.close()
            raise

    def _run(self, coro: Coroutine[Any, Any, T]) -> T:
        return self._loop.run_until_complete(coro)

    def __enter__(self) -> DiDUPClientSync:
        try:
            self.login()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._loop.is_closed():
            return
        try:
            self._run(self._async.aclose())
        finally:
            self._loop.close()

    def login(self) -> None:
        self._run(self._async.login())

    @property
    def autenticato(self) -> bool:
        return self._async.autenticato

    @property
    def versione(self) -> str:
        return self._async.versione

    def invalida_cache(self) -> None:
        self._async.invalida_cache()

    def get_profili(self) -> list[Profilo]:
        return self._run(self._async.get_profili())

    def seleziona_profilo(self, profilo: Profilo | int | str) -> Profilo:
        return self._run(self._async.seleziona_profilo(profilo))

    @property
    def indice_profilo(self) -> int:
        return self._async.indice_profilo

    def get_dashboard(self, *, forza_refresh: bool = False) -> DashboardResponse:
        return self._run(self._async.get_dashboard(forza_refresh=forza_refresh))

    def get_voti(self) -> list[Voto]:
        return self._run(self._async.get_voti())

    def get_assenze(self) -> list[EventoAppello]:
        return self._run(self._async.get_assenze())

    def get_registro(self) -> list[RegistroLezione]:
        return self._run(self._async.get_registro())

    def get_bacheca(self) -> list[ComunicazioneBacheca]:
        return self._run(self._async.get_bacheca())

    def get_bacheca_alunno(self) -> list[FileBachecaAlunno]:
        return self._run(self._async.get_bacheca_alunno())

    def scarica_allegati(
        self,
        allegati: ComunicazioneBacheca | Iterable[Allegato],
        cartella: str | Path = ".",
        *,
        se_esiste: SeEsiste = "salta",
    ) -> list[Path]:
        return self._run(self._async.scarica_allegati(allegati, cartella, se_esiste=se_esiste))

    def get_promemoria(self) -> list[Promemoria]:
        return self._run(self._async.get_promemoria())

    def get_fuori_classe(self) -> list[FuoriClasse]:
        return self._run(self._async.get_fuori_classe())

    def get_note_disciplinari(self) -> list[NotaDisciplinare]:
        return self._run(self._async.get_note_disciplinari())

    def get_materie(self) -> list[Materia]:
        return self._run(self._async.get_materie())

    def get_docenti(self) -> list[Docente]:
        return self._run(self._async.get_docenti())

    def get_periodi(self) -> list[Periodo]:
        return self._run(self._async.get_periodi())

    def get_prenotazioni(self) -> list[Prenotazione]:
        return self._run(self._async.get_prenotazioni())

    def get_ricevimenti(self) -> Ricevimenti:
        return self._run(self._async.get_ricevimenti())

    def get_ricevimenti_prenotati(self) -> list[RicevimentoPrenotato]:
        return self._run(self._async.get_ricevimenti_prenotati())

    def esporta_sessione(self) -> dict[str, Any]:
        return self._async.esporta_sessione()

    def get_media_generale(self) -> float | None:
        return self._run(self._async.get_media_generale())

    def get_medie(self) -> Medie:
        return self._run(self._async.get_medie())

    def esporta_calendario(
        self,
        percorso: str | os.PathLike[str] | None = None,
        *,
        compiti: bool = True,
        promemoria: bool = True,
        adesioni: bool = True,
        dal: date | None = None,
    ) -> str:
        return self._run(
            self._async.esporta_calendario(
                percorso, compiti=compiti, promemoria=promemoria, adesioni=adesioni, dal=dal
            )
        )

    def get_orario_giorno(
        self, giorno: date | str | None = None, *, anche_ore_vuote: bool = False
    ) -> list[OraLezione]:
        return self._run(self._async.get_orario_giorno(giorno, anche_ore_vuote=anche_ore_vuote))

    def get_voti_scrutinio(self, anno: Anno | None = None) -> list[PeriodoScrutinio]:
        return self._run(self._async.get_voti_scrutinio(anno))

    def get_storico_bacheca(self, anno: Anno | None = None) -> list[ComunicazioneBacheca]:
        return self._run(self._async.get_storico_bacheca(anno))

    def get_curriculum(self) -> list[AnnoCurriculum]:
        return self._run(self._async.get_curriculum())

    def get_dettaglio_profilo(self) -> DettaglioProfilo:
        return self._run(self._async.get_dettaglio_profilo())

    def get_dati_scuola(self) -> DatiScuola:
        return self._run(self._async.get_dati_scuola())

    def get_tasse(self) -> Tasse:
        return self._run(self._async.get_tasse())

    def controlla_novita(self, dal: datetime | str) -> StatoNovita:
        return self._run(self._async.controlla_novita(dal))
