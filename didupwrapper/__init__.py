"""didupwrapper — wrapper Python (sync + async) per le API non documentate
del registro elettronico DiDUP / Argo Famiglia.

Uso rapido (async)::

    import asyncio
    from didupwrapper import DiDUPClient

    async def main():
        async with DiDUPClient("SC12345", "mario.rossi", "password") as didup:
            for voto in await didup.get_voti():
                print(voto.des_materia, voto.cod_codice)

    asyncio.run(main())

Uso rapido (sync)::

    from didupwrapper import DiDUPClientSync

    with DiDUPClientSync("SC12345", "mario.rossi", "password") as didup:
        print(didup.get_media_generale())
"""

from __future__ import annotations

from .auth import (
    ArgoConfig,
    Autenticatore,
    Credenziali,
    LoginLink,
    SessioneToken,
    recupera_versione_app,
)
from .calendario import crea_calendario
from .client import DiDUPClient, DiDUPClientSync, Profilo
from .exceptions import (
    AuthError,
    DiDUPError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    RequestTimeoutError,
)
from .models import (
    Allegato,
    AnagraficaAlunno,
    AnnoCurriculum,
    Compito,
    ComunicazioneBacheca,
    DashboardResponse,
    DatiScuola,
    DettaglioPrenotazione,
    DettaglioProfilo,
    Docente,
    EsitoAnno,
    EsitoScrutinio,
    EventoAppello,
    FileBachecaAlunno,
    FuoriClasse,
    Materia,
    MateriaScrutinio,
    MediaMateria,
    Medie,
    MediePeriodo,
    NotaDisciplinare,
    OraLezione,
    Periodo,
    PeriodoScrutinio,
    Prenotazione,
    PrenotazioneEffettuata,
    Promemoria,
    RegistroLezione,
    Ricevimenti,
    RicevimentoPrenotato,
    SlotRicevimento,
    StatoNovita,
    Tasse,
    Voto,
    VotoScrutinio,
)
from .workers import DashboardPoller, DashboardPollerSync, EventoPoller

__version__ = "0.5.1"

__all__ = [  # noqa: RUF022 - raggruppato per argomento
    "__version__",
    # client
    "DiDUPClient",
    "DiDUPClientSync",
    "Profilo",
    # auth
    "ArgoConfig",
    "Autenticatore",
    "Credenziali",
    "SessioneToken",
    "LoginLink",
    "recupera_versione_app",
    # eccezioni
    "DiDUPError",
    "AuthError",
    "RateLimitError",
    "NotFoundError",
    "NetworkError",
    "RequestTimeoutError",
    # modelli
    "DashboardResponse",
    "Voto",
    "EventoAppello",
    "RegistroLezione",
    "Compito",
    "NotaDisciplinare",
    "Promemoria",
    "ComunicazioneBacheca",
    "Allegato",
    "FileBachecaAlunno",
    "FuoriClasse",
    "Materia",
    "Docente",
    "Periodo",
    "Prenotazione",
    "DettaglioPrenotazione",
    "Ricevimenti",
    "SlotRicevimento",
    "RicevimentoPrenotato",
    "PrenotazioneEffettuata",
    "OraLezione",
    "PeriodoScrutinio",
    "MateriaScrutinio",
    "VotoScrutinio",
    "EsitoScrutinio",
    "AnnoCurriculum",
    "EsitoAnno",
    "DettaglioProfilo",
    "AnagraficaAlunno",
    "StatoNovita",
    "DatiScuola",
    "Tasse",
    "Medie",
    "crea_calendario",
    "MediaMateria",
    "MediePeriodo",
    # workers
    "DashboardPoller",
    "DashboardPollerSync",
    "EventoPoller",
]
