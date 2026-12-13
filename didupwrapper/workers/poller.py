"""Un poller che ti avvisa quando sul registro compare qualcosa di nuovo.

:class:`DashboardPoller` controlla il registro a intervalli regolari e chiama
le tue callback solo per gli elementi nuovi: un voto, una comunicazione,
un'assenza, un compito e così via.

Esempio::

    async def on_voti(nuovi):
        for v in nuovi:
            print("Nuovo voto:", v.des_materia, v.cod_codice)

    poller = DashboardPoller(client, intervallo=600, on_nuovi_voti=on_voti)
    await poller.start()  # gira finché non chiami poller.stop()

Per non riscaricare ogni volta tutta la dashboard (è grossa), a ogni giro il
poller chiede prima al server se c'è qualcosa di nuovo
(:meth:`~didupwrapper.client.DiDUPClient.controlla_novita`) e la scarica
solo se serve. Per sicurezza la riscarica comunque almeno una volta ogni
``refresh_completo_ogni`` secondi.

Con ``tutti_i_profili=True`` controlla tutti i figli di un account genitore;
:attr:`EventoPoller.profilo` dice di chi è ogni novità. Con il client
sincrono usa :class:`DashboardPollerSync`.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, TypeVar

from ..exceptions import DiDUPError, NetworkError, RateLimitError
from ..models import (
    ComunicazioneBacheca,
    EventoAppello,
    NotaDisciplinare,
    Promemoria,
    RegistroLezione,
    Voto,
)

if TYPE_CHECKING:
    from ..client import DiDUPClient, DiDUPClientSync, Profilo

__all__ = ["DashboardPoller", "DashboardPollerSync", "EventoPoller"]

logger = logging.getLogger("didupwrapper.poller")

T = TypeVar("T")
# Le callback possono essere normali funzioni o coroutine; ricevono la lista
# degli elementi nuovi.
Callback = Callable[[list[T]], Awaitable[None] | None]

_SEZIONI = ("voti", "assenze", "comunicazioni", "note", "promemoria", "compiti")
# Margine con cui chiediamo le novità: copre la differenza fra il nostro
# orologio e quello del server. Un elemento visto due volte non è un problema
# (lo riconosciamo), uno perso sì.
_MARGINE_NOVITA = timedelta(minutes=10)


@dataclass
class EventoPoller:
    """Cosa è cambiato in un giro di polling."""

    nuovi_voti: list[Voto] = field(default_factory=list)
    nuove_assenze: list[EventoAppello] = field(default_factory=list)
    nuove_comunicazioni: list[ComunicazioneBacheca] = field(default_factory=list)
    nuove_note: list[NotaDisciplinare] = field(default_factory=list)
    nuovi_promemoria: list[Promemoria] = field(default_factory=list)
    # Le lezioni del registro con compiti nuovi (i compiti sono in ``lezione.compiti``).
    nuovi_compiti: list[RegistroLezione] = field(default_factory=list)
    # False se in questo giro la dashboard non è stata riscaricata, perché il
    # server ha detto che non c'era niente di nuovo.
    dashboard_scaricata: bool = True
    # Il figlio a cui si riferiscono le novità (solo con tutti_i_profili=True).
    profilo: Profilo | None = None

    @property
    def ha_novita(self) -> bool:
        return any(
            (
                self.nuovi_voti,
                self.nuove_assenze,
                self.nuove_comunicazioni,
                self.nuove_note,
                self.nuovi_promemoria,
                self.nuovi_compiti,
            )
        )


@dataclass
class _StatoProfilo:
    """Cosa sappiamo di un profilo: elementi già visti e ultimo download."""

    visti: dict[str, set[str]] = field(
        default_factory=lambda: {sezione: set() for sezione in _SEZIONI}
    )
    primo_giro: bool = True
    ultimo_download: datetime | None = None


def _unisci(eventi: list[EventoPoller]) -> EventoPoller:
    """Un solo evento con le novità di tutti i profili."""
    unito = EventoPoller(dashboard_scaricata=any(e.dashboard_scaricata for e in eventi))
    for e in eventi:
        unito.nuovi_voti += e.nuovi_voti
        unito.nuove_assenze += e.nuove_assenze
        unito.nuove_comunicazioni += e.nuove_comunicazioni
        unito.nuove_note += e.nuove_note
        unito.nuovi_promemoria += e.nuovi_promemoria
        unito.nuovi_compiti += e.nuovi_compiti
    return unito


class DashboardPoller:
    """Controlla il registro ogni ``intervallo`` secondi e ti segnala le novità.

    Al primo giro, di default, si limita a prendere nota di cosa c'è già,
    così non ricevi una valanga di "novità" appena lo avvii. Se invece vuoi
    ricevere anche quelle, passa ``emetti_al_primo_giro=True``.

    Per non perdere le novità arrivate mentre il programma era spento, salva
    :meth:`esporta_stato` (è JSON) e ripassalo come ``stato`` alla prossima
    partenza: il poller saprà cosa avevi già visto e ti segnalerà il resto.

    Parametri principali:

    - ``controllo_leggero`` (default ``True``): prima di riscaricare la
      dashboard chiede al server se c'è qualcosa di nuovo;
    - ``refresh_completo_ogni``: ogni quanti secondi riscaricarla comunque;
    - ``attesa_max_errori``: dopo errori consecutivi l'attesa fra un giro e
      l'altro raddoppia, fino a questo massimo (così una password sbagliata
      non diventa un tentativo di login ogni pochi minuti);
    - ``tutti_i_profili``: controlla tutti i figli dell'account invece che
      solo il profilo attivo. Le callback partono una volta per figlio:
      :attr:`profilo_corrente` (o :attr:`EventoPoller.profilo` in
      ``on_evento``) dice di chi sono le novità.
    """

    def __init__(
        self,
        client: DiDUPClient,
        *,
        intervallo: float = 300.0,
        on_nuovi_voti: Callback[Voto] | None = None,
        on_nuove_assenze: Callback[EventoAppello] | None = None,
        on_nuove_comunicazioni: Callback[ComunicazioneBacheca] | None = None,
        on_nuove_note: Callback[NotaDisciplinare] | None = None,
        on_nuovi_promemoria: Callback[Promemoria] | None = None,
        on_nuovi_compiti: Callback[RegistroLezione] | None = None,
        on_evento: Callable[[EventoPoller], Awaitable[None] | None] | None = None,
        emetti_al_primo_giro: bool = False,
        controllo_leggero: bool = True,
        refresh_completo_ogni: float = 3600.0,
        attesa_max_errori: float = 3600.0,
        stato: Mapping[str, Any] | None = None,
        tutti_i_profili: bool = False,
    ) -> None:
        if intervallo <= 0:
            raise ValueError("intervallo deve essere > 0")
        if refresh_completo_ogni <= 0:
            raise ValueError("refresh_completo_ogni deve essere > 0")
        self._client = client
        self._intervallo = intervallo
        self._on_nuovi_voti = on_nuovi_voti
        self._on_nuove_assenze = on_nuove_assenze
        self._on_nuove_comunicazioni = on_nuove_comunicazioni
        self._on_nuove_note = on_nuove_note
        self._on_nuovi_promemoria = on_nuovi_promemoria
        self._on_nuovi_compiti = on_nuovi_compiti
        self._on_evento = on_evento
        self._emetti_al_primo_giro = emetti_al_primo_giro
        self._controllo_leggero = controllo_leggero
        self._refresh_completo = timedelta(seconds=refresh_completo_ogni)
        self._attesa_max_errori = max(attesa_max_errori, intervallo)

        self._tutti_i_profili = tutti_i_profili
        # Lo stato di ogni profilo, per nome; "" è il profilo attivo quando
        # non si controllano tutti i figli.
        self._stati: dict[str, _StatoProfilo] = {}
        if stato is not None:
            per_profilo = stato.get("profili") if isinstance(stato.get("profili"), dict) else None
            for nome, sezioni in (per_profilo or {"": stato}).items():
                self._stati[str(nome)] = _stato_da_json(sezioni)
        self._profili: list[Profilo] = []
        self._profili_letti: datetime | None = None
        self.profilo_corrente: Profilo | None = None

        self._errori_consecutivi = 0
        self._in_esecuzione = False
        self._stop = asyncio.Event()

    # ------------------------------------------------------------------ #
    # Controllo del ciclo                                                #
    # ------------------------------------------------------------------ #
    async def start(self) -> None:
        """Fa partire il polling. Continua finché qualcuno non chiama :meth:`stop`."""
        if self._in_esecuzione:
            raise RuntimeError("Il poller è già in esecuzione")
        self._in_esecuzione = True
        self._stop.clear()
        logger.info("Poller avviato (intervallo=%ss)", self._intervallo)
        try:
            while not self._stop.is_set():
                attesa = self._intervallo
                try:
                    await self.tick()
                except Exception as exc:  # nessun errore deve fermare tutto
                    attesa = self._attesa_dopo_errore(exc)
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=attesa)
        finally:
            self._in_esecuzione = False
            logger.info("Poller fermato")

    def stop(self) -> None:
        """Ferma il polling (al termine del giro in corso, senza aspettare l'intervallo)."""
        self._stop.set()

    @property
    def in_esecuzione(self) -> bool:
        return self._in_esecuzione

    async def tick(self) -> EventoPoller:
        """Un singolo giro: controlla il registro e restituisce le novità trovate.

        Con ``tutti_i_profili=True`` controlla ogni figlio e restituisce le
        novità di tutti insieme (per sapere di chi sono usa ``on_evento``).
        """
        if not self._tutti_i_profili:
            return await self._tick_profilo(self._stato(""), None)

        profili = await self._profili_attivi()
        client = self._client
        precedente = next((p for p in profili if p.indice == client.indice_profilo), None)
        eventi = []
        try:
            for profilo in profili:
                client._attiva_profilo(profilo)
                eventi.append(await self._tick_profilo(self._stato(_nome(profilo)), profilo))
        finally:
            # Rimettiamo il profilo che era attivo prima del giro.
            if precedente is not None:
                client._attiva_profilo(precedente)
        return _unisci(eventi)

    def esporta_stato(self) -> dict[str, Any]:
        """Cosa il poller ha già visto, in un formato JSON da passare come ``stato``."""
        if not self._tutti_i_profili:
            return _stato_in_json(self._stato(""))
        return {"profili": {nome: _stato_in_json(st) for nome, st in self._stati.items() if nome}}

    # ------------------------------------------------------------------ #
    # Interni                                                            #
    # ------------------------------------------------------------------ #
    def _stato(self, nome: str) -> _StatoProfilo:
        if nome not in self._stati:
            self._stati[nome] = _StatoProfilo()
        return self._stati[nome]

    async def _profili_attivi(self) -> list[Profilo]:
        """I profili non disabilitati, riletti al massimo una volta ogni refresh completo."""
        adesso = datetime.now()
        if (
            not self._profili
            or self._profili_letti is None
            or adesso - self._profili_letti >= self._refresh_completo
        ):
            self._profili = [p for p in await self._client.get_profili() if not p.disabilitato]
            self._profili_letti = adesso
        return self._profili

    async def _tick_profilo(self, stato: _StatoProfilo, profilo: Profilo | None) -> EventoPoller:
        """Un giro sul profilo attivo del client."""
        if await self._nessuna_novita(stato):
            logger.debug("Nessuna novità dal server: dashboard non riscaricata")
            return EventoPoller(dashboard_scaricata=False, profilo=profilo)

        inizio = datetime.now()
        dashboard = await self._client.get_dashboard(forza_refresh=True)
        stato.ultimo_download = inizio
        self._errori_consecutivi = 0

        emetti = self._emetti_al_primo_giro or not stato.primo_giro
        visti = stato.visti
        evento = EventoPoller(
            nuovi_voti=_novita(visti["voti"], dashboard.voti, _chiave_voto, emetti),
            nuove_assenze=_novita(visti["assenze"], dashboard.appello, _chiave_assenza, emetti),
            nuove_comunicazioni=_novita(
                visti["comunicazioni"], dashboard.bacheca, _chiave_comunicazione, emetti
            ),
            nuove_note=_novita(visti["note"], dashboard.note_disciplinari, _chiave_nota, emetti),
            nuovi_promemoria=_novita(
                visti["promemoria"], dashboard.promemoria, _chiave_promemoria, emetti
            ),
            nuovi_compiti=_novita(
                visti["compiti"],
                [r for r in dashboard.registro if r.compiti],
                _chiave_compiti,
                emetti,
            ),
            profilo=profilo,
        )
        stato.primo_giro = False

        if evento.ha_novita:
            self.profilo_corrente = profilo
            try:
                await self._notifica(evento)
            finally:
                self.profilo_corrente = None
        return evento

    async def _nessuna_novita(self, stato: _StatoProfilo) -> bool:
        """True se il server dice che dall'ultimo download non è cambiato niente.

        Se il controllo leggero non è possibile (primo giro, refresh completo
        dovuto, endpoint che non risponde) restituisce False: si scarica tutto.
        """
        ultimo = stato.ultimo_download
        if not self._controllo_leggero or ultimo is None:
            return False
        if datetime.now() - ultimo >= self._refresh_completo:
            return False
        try:
            novita = await self._client.controlla_novita(ultimo - _MARGINE_NOVITA)
        except NetworkError:
            raise
        except DiDUPError as exc:
            # L'endpoint non c'è o risponde male: torniamo al vecchio metodo.
            logger.warning("Controllo leggero non disponibile, lo disattivo: %s", exc)
            self._controllo_leggero = False
            return False
        self._errori_consecutivi = 0
        return not novita.is_modificato and not novita.force_login

    def _attesa_dopo_errore(self, exc: Exception) -> float:
        """Registra l'errore e dice quanto aspettare prima del prossimo giro."""
        self._errori_consecutivi += 1
        # 2.0 e non 2: con un esponente intero mypy non sa se il risultato è int o float.
        attesa: float = min(
            self._intervallo * 2.0 ** (self._errori_consecutivi - 1), self._attesa_max_errori
        )
        if isinstance(exc, RateLimitError) and exc.retry_after:
            attesa = max(attesa, float(exc.retry_after))
        if isinstance(exc, NetworkError):
            # Server lento o irraggiungibile: capita, si riprova più avanti.
            logger.warning("Giro di polling saltato: %s (riprovo tra %.0fs)", exc, attesa)
        else:
            logger.error(
                "Errore durante il ciclo di polling (riprovo tra %.0fs)", attesa, exc_info=exc
            )
        return attesa

    async def _notifica(self, evento: EventoPoller) -> None:
        # Ogni callback è indipendente: se una va in errore le altre partono
        # lo stesso. Gli elementi restano comunque "visti", per non ripetere
        # all'infinito la stessa notifica a una callback che fallisce sempre.
        await self._chiama(self._on_nuovi_voti, evento.nuovi_voti)
        await self._chiama(self._on_nuove_assenze, evento.nuove_assenze)
        await self._chiama(self._on_nuove_comunicazioni, evento.nuove_comunicazioni)
        await self._chiama(self._on_nuove_note, evento.nuove_note)
        await self._chiama(self._on_nuovi_promemoria, evento.nuovi_promemoria)
        await self._chiama(self._on_nuovi_compiti, evento.nuovi_compiti)
        if self._on_evento is not None:
            await _chiama_protetto(self._on_evento, evento)

    @staticmethod
    async def _chiama(callback: Callback[T] | None, elementi: list[T]) -> None:
        if callback is not None and elementi:
            await _chiama_protetto(callback, elementi)


def _novita(
    visti: set[str],
    elementi: Sequence[T],
    chiave: Callable[[T], str],
    emetti: bool,
) -> list[T]:
    """Segna come visti gli elementi e restituisce quelli mai visti prima.

    Con ``emetti=False`` (il primo giro) aggiorna solo lo stato e
    restituisce una lista vuota.
    """
    nuovi: list[T] = []
    for elemento in elementi:
        k = chiave(elemento)
        if k not in visti:
            visti.add(k)
            nuovi.append(elemento)
    return nuovi if emetti else []


def _nome(profilo: Profilo) -> str:
    """La chiave di un profilo nello stato: il nome, che non cambia tra un login e l'altro."""
    return profilo.nome_completo or f"#{profilo.indice}"


def _stato_da_json(sezioni: Any) -> _StatoProfilo:
    stato = _StatoProfilo()
    if isinstance(sezioni, Mapping):
        for sezione, chiavi in sezioni.items():
            if sezione in stato.visti and isinstance(chiavi, Iterable):
                stato.visti[sezione].update(str(k) for k in chiavi)
    # Sappiamo già cosa era stato visto: dal primo giro si segnala il nuovo.
    stato.primo_giro = False
    return stato


def _stato_in_json(stato: _StatoProfilo) -> dict[str, list[str]]:
    return {sezione: sorted(chiavi) for sezione, chiavi in stato.visti.items()}


async def _chiama_protetto(callback: Callable[[Any], Awaitable[None] | None], arg: Any) -> None:
    nome = getattr(callback, "__qualname__", repr(callback))
    try:
        risultato = callback(arg)
        # isawaitable copre anche Task e Future, non solo le coroutine.
        if inspect.isawaitable(risultato):
            await risultato
    except Exception:
        logger.exception("La callback %s ha sollevato un errore", nome)


# --------------------------------------------------------------------------- #
# Come riconosciamo un elemento già visto                                      #
# --------------------------------------------------------------------------- #
# Argo dà a ogni elemento una ``pk`` univoca: è la chiave migliore. Se manca
# (risposte vecchie o incomplete) ripieghiamo su una combinazione di campi.
def _chiave(pk: str, *campi: object) -> str:
    if pk:
        return pk
    return json.dumps([str(c) for c in campi], ensure_ascii=False)


def _chiave_voto(v: Voto) -> str:
    return _chiave(v.pk, v.dat_evento, v.pk_materia, v.cod_codice, v.cod_voto_pratico, v.valore)


def _chiave_assenza(e: EventoAppello) -> str:
    return _chiave(e.pk, e.dat_evento, e.cod_evento, e.descrizione)


def _chiave_comunicazione(c: ComunicazioneBacheca) -> str:
    return _chiave(c.pk, c.dat_evento, c.autore, c.messaggio)


def _chiave_nota(n: NotaDisciplinare) -> str:
    return _chiave(n.pk, n.data_nota, n.ora_nota, n.docente, n.testo)


def _chiave_promemoria(p: Promemoria) -> str:
    return _chiave(p.pk, p.dat_evento, p.des_annotazioni, p.ora_inizio)


def _chiave_compiti(r: RegistroLezione) -> str:
    # Contano anche i compiti, non solo la lezione: se il docente aggiunge o
    # cambia un compito su una lezione già vista, è una novità.
    compiti = [(c.compito, c.data_consegna) for c in r.compiti]
    return json.dumps(
        [_chiave(r.pk, r.dat_giorno, r.pk_materia, r.ora), compiti], ensure_ascii=False
    )


class DashboardPollerSync:
    """Il :class:`DashboardPoller` per il client sincrono.

    Accetta gli stessi parametri; :meth:`start` blocca finché qualcuno non
    chiama :meth:`stop` (da una callback o da un altro thread) o finché non
    premi Ctrl+C::

        with DiDUPClientSync("SC12345", "mario.rossi", "password") as didup:
            poller = DashboardPollerSync(didup, intervallo=600, on_nuovi_voti=print)
            poller.start()
    """

    def __init__(self, client: DiDUPClientSync, **opzioni: Any) -> None:
        self._client = client
        self._poller = DashboardPoller(client._async, **opzioni)

    def start(self) -> None:
        """Fa partire il polling e blocca finché non viene fermato."""
        loop = self._client._loop
        compito = loop.create_task(self._poller.start())
        try:
            loop.run_until_complete(compito)
        except KeyboardInterrupt:
            # Chiudiamo in ordine (finisce il giro in corso) e rilanciamo.
            self._poller.stop()
            loop.run_until_complete(compito)
            raise

    def stop(self) -> None:
        """Ferma il polling. Si può chiamare anche da un altro thread."""
        loop = self._client._loop
        if loop.is_running():
            loop.call_soon_threadsafe(self._poller.stop)
        else:
            self._poller.stop()

    def tick(self) -> EventoPoller:
        """Un singolo giro, come :meth:`DashboardPoller.tick`."""
        return self._client._run(self._poller.tick())

    def esporta_stato(self) -> dict[str, Any]:
        return self._poller.esporta_stato()

    @property
    def in_esecuzione(self) -> bool:
        return self._poller.in_esecuzione

    @property
    def profilo_corrente(self) -> Profilo | None:
        return self._poller.profilo_corrente
