"""I modelli Pydantic con cui rappresentiamo le risposte di DiDUP.

Sono costruiti guardando le risposte vere di ``dashboard/dashboard`` (e gli
schemi del progetto ``portaleargo-api``). Qualche cosa da sapere prima di
usarli:

* le chiavi primarie (``pk*``) sono **stringhe** — hash esadecimali — non numeri;
* flag come ``faMenoMedia`` o ``flgVisibileFamiglia`` arrivano come ``"S"``/``"N"``
  e li trasformiamo in ``bool``;
* Argo manda spesso ``null`` al posto di stringhe vuote o liste vuote: in quei
  casi teniamo semplicemente il valore di default del campo.

Tutti i modelli ereditano da :class:`DiDUPModel`, che accetta i nomi camelCase
dell'API e ignora i campi che non conosciamo, così un campo nuovo lato server
non ci fa saltare il parsing.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

__all__ = [
    "Allegato",
    "AnagraficaAlunno",
    "AnnoCurriculum",
    "Compito",
    "ComunicazioneBacheca",
    "DashboardResponse",
    "DettaglioPrenotazione",
    "DettaglioProfilo",
    "DiDUPModel",
    "Docente",
    "EsitoAnno",
    "EsitoScrutinio",
    "EventoAppello",
    "FileBachecaAlunno",
    "FuoriClasse",
    "Materia",
    "MateriaScrutinio",
    "NotaDisciplinare",
    "OraLezione",
    "Periodo",
    "PeriodoScrutinio",
    "Prenotazione",
    "PrenotazioneEffettuata",
    "Promemoria",
    "RegistroLezione",
    "Ricevimenti",
    "RicevimentoPrenotato",
    "SlotRicevimento",
    "StatoNovita",
    "Voto",
    "VotoScrutinio",
]


def _si_no_to_bool(v: Any) -> Any:
    """Trasforma i flag ``"S"``/``"N"`` di Argo in ``True``/``False``.

    Se arriva già un bool (o ``None``) lo lasciamo com'è.
    """
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, str):
        return v.strip().upper() in ("S", "SI", "TRUE", "1")
    return bool(v)


def _a_stringa(v: Any) -> Any:
    """Accetta anche numeri dove ci aspettiamo testo (es. un'ora mandata come ``3``)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return v


class DiDUPModel(BaseModel):
    """Base di tutti i modelli: nomi camelCase, campi extra ignorati, ``null`` tollerati."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
        str_strip_whitespace=True,
    )

    @model_validator(mode="before")
    @classmethod
    def _ignora_null(cls, dati: Any) -> Any:
        # Un campo a null equivale a "non c'è": così vale il default del modello
        # invece di far fallire la validazione su un campo tipo `str = ""`.
        if isinstance(dati, dict):
            return {k: v for k, v in dati.items() if v is not None}
        return dati


def _a_data(*valori: str | None) -> date | None:
    """La prima data leggibile tra ``valori``.

    Argo manda quasi sempre ``YYYY-MM-DD`` (a volte con l'ora dopo), ma in
    qualche campo ``GG/MM/AAAA``: accettiamo entrambi. Se nessun valore è una
    data valida restituisce ``None``.
    """
    for valore in valori:
        if not valore:
            continue
        valore = valore.strip()
        for formato, lunghezza in (("%Y-%m-%d", 10), ("%d/%m/%Y", 10)):
            try:
                return datetime.strptime(valore[:lunghezza], formato).date()
            except ValueError:
                continue
    return None


# --------------------------------------------------------------------------- #
# Sotto-modelli                                                                #
# --------------------------------------------------------------------------- #
class Compito(DiDUPModel):
    compito: str = ""
    data_consegna: str = ""

    @property
    def giorno_consegna(self) -> date | None:
        """La data di consegna come :class:`~datetime.date`."""
        return _a_data(self.data_consegna)



class Allegato(DiDUPModel):
    nome_file: str = ""
    url: str = ""
    path: str = ""
    descrizione_file: str | None = None
    pk: str = ""


# --------------------------------------------------------------------------- #
# Modelli principali                                                           #
# --------------------------------------------------------------------------- #
class Voto(DiDUPModel):
    pk: str = ""
    dat_evento: str = ""
    dat_giorno: str = ""
    valore: float | None = None
    cod_codice: str = ""          # es. "8--"
    cod_voto_pratico: str = ""    # "S" = Scritto, "N" = Orale
    docente: str = ""
    pk_materia: str = ""
    pk_docente: str = ""
    des_materia: str = ""
    materia_light: dict[str, Any] = Field(default_factory=dict)
    descrizione_prova: str = ""
    descrizione_voto: str = ""
    des_commento: str = ""
    mese: int | None = None
    num_media: float | None = None
    prg_voto: int | None = None
    pk_periodo: str = ""
    tipo_valutazione: str | None = None
    fa_meno_media: bool = False
    cod_tipo: str = ""            # "V" = voto, "N" = annotazione (es. "G", "AM")

    _v_fa_meno_media = field_validator("fa_meno_media", mode="before")(_si_no_to_bool)

    @property
    def conta_nella_media(self) -> bool:
        """True se il voto entra nella media, come la calcola Argo.

        Restano fuori i voti senza valore, quelli segnati "fa meno media" e le
        annotazioni (``codTipo == "N"``, come "G" o "AM"), che Argo manda con
        valore 0.
        """
        return (
            self.valore is not None
            and not self.fa_meno_media
            and self.cod_tipo.upper() != "N"
        )

    @property
    def is_scritto(self) -> bool:
        return self.cod_voto_pratico.upper() == "S"

    @property
    def is_orale(self) -> bool:
        return self.cod_voto_pratico.upper() == "N"

    @property
    def giorno(self) -> date | None:
        """Il giorno del voto come :class:`~datetime.date`."""
        return _a_data(self.dat_giorno, self.dat_evento)



class EventoAppello(DiDUPModel):
    pk: str = ""
    cod_evento: str = ""          # "A" = Assenza, "I" = Ritardo, "U" = Uscita
    data: str = ""
    dat_evento: str = ""
    giustificata: str = ""        # "S" o "N"
    da_giustificare: bool = False
    data_giustificazione: str | None = None
    commento_giustificazione: str | None = None
    docente: str = ""
    descrizione: str = ""
    nota: str | None = None

    @property
    def is_assenza(self) -> bool:
        return self.cod_evento.upper() == "A"

    @property
    def is_ritardo(self) -> bool:
        return self.cod_evento.upper() == "I"

    @property
    def is_uscita(self) -> bool:
        return self.cod_evento.upper() == "U"

    @property
    def is_giustificata(self) -> bool:
        return self.giustificata.upper() == "S"

    @property
    def giorno(self) -> date | None:
        """Il giorno dell'evento come :class:`~datetime.date`."""
        return _a_data(self.data, self.dat_evento)

    @property
    def giorno_giustificazione(self) -> date | None:
        """Il giorno della giustificazione, se c'è."""
        return _a_data(self.data_giustificazione)



class RegistroLezione(DiDUPModel):
    pk: str = ""
    dat_giorno: str = ""
    dat_evento: str = ""
    docente: str = ""
    materia: str = ""
    pk_materia: str = ""
    pk_docente: str = ""
    ora: int | None = None
    is_firmato: bool = False
    attivita: str | None = None
    des_url: str | None = None
    compiti: list[Compito] = Field(default_factory=list)

    @property
    def giorno(self) -> date | None:
        """Il giorno della lezione come :class:`~datetime.date`."""
        return _a_data(self.dat_giorno, self.dat_evento)



class NotaDisciplinare(DiDUPModel):
    """Una nota disciplinare.

    Argo mette il testo della nota in ``desDescrizione``: per leggerlo usa
    :attr:`testo`, che ripiega sugli altri campi se quello manca.
    """

    pk: str = ""
    data: str = ""
    dat_giorno: str = ""
    dat_evento: str = ""
    dat_nota: str = ""
    ora_nota: str = ""
    docente: str = ""
    descrizione: str = ""
    des_descrizione: str = ""
    des_nota: str = ""
    flg_tipo: str = ""
    pk_docente: str = ""
    # Se la famiglia ha già preso visione della nota (dal sito o dall'app).
    is_visualizzata: bool = False
    is_visibile: bool = True
    is_annullata: bool = False

    _v_str = field_validator("ora_nota", "flg_tipo", mode="before")(_a_stringa)

    @property
    def testo(self) -> str:
        """Il testo della nota."""
        return self.des_descrizione or self.des_nota or self.descrizione

    @property
    def data_nota(self) -> str:
        """La data della nota, dal campo più specifico disponibile."""
        return self.dat_nota or self.dat_giorno or self.data or self.dat_evento

    @property
    def giorno(self) -> date | None:
        """Il giorno della nota come :class:`~datetime.date`."""
        return _a_data(self.dat_nota, self.dat_giorno, self.data, self.dat_evento)



class Promemoria(DiDUPModel):
    pk: str = ""
    dat_evento: str = ""
    dat_giorno: str = ""
    des_annotazioni: str = ""
    docente: str = ""
    pk_docente: str = ""
    ora_inizio: str = ""
    ora_fine: str = ""
    flg_visibile_famiglia: bool = True

    _v_flg = field_validator("flg_visibile_famiglia", mode="before")(_si_no_to_bool)

    @property
    def giorno(self) -> date | None:
        """Il giorno del promemoria come :class:`~datetime.date`."""
        return _a_data(self.dat_giorno, self.dat_evento)



class ComunicazioneBacheca(DiDUPModel):
    pk: str = ""
    dat_evento: str = ""
    data: str = ""
    messaggio: str = ""
    autore: str = ""
    categoria: str = ""
    pv_richiesta: bool = False
    is_presa_visione: bool = False
    data_conferma_presa_visione: str | None = None
    ad_richiesta: bool = False
    is_presa_adesione_confermata: bool = False
    data_conferma_adesione: str | None = None
    data_scadenza: str | None = None
    data_scad_adesione: str | None = None
    url: str | None = None
    lista_allegati: list[Allegato] = Field(default_factory=list)

    @property
    def da_leggere(self) -> bool:
        """True se è richiesta la presa visione e non è ancora stata data."""
        return self.pv_richiesta and not self.is_presa_visione

    @property
    def giorno(self) -> date | None:
        """Il giorno della comunicazione come :class:`~datetime.date`."""
        return _a_data(self.data, self.dat_evento)

    @property
    def scadenza(self) -> date | None:
        """Fino a quando la comunicazione resta in bacheca (``data_scadenza``).

        Non è una scadenza da rispettare: di solito è la fine dell'anno
        scolastico. Per la data entro cui confermare un'adesione usa
        :attr:`scadenza_adesione`.
        """
        return _a_data(self.data_scadenza)

    @property
    def scadenza_adesione(self) -> date | None:
        """Entro quando confermare l'adesione, se la comunicazione la richiede."""
        return _a_data(self.data_scad_adesione) if self.ad_richiesta else None



class FileBachecaAlunno(DiDUPModel):
    dat_evento: str = ""
    data: str = ""
    nome_file: str = ""
    messaggio: str = ""
    flg_download_genitore: bool = False
    is_presa_visione: bool = False

    _v_flg = field_validator("flg_download_genitore", mode="before")(_si_no_to_bool)

    @property
    def giorno(self) -> date | None:
        """Il giorno del file come :class:`~datetime.date`."""
        return _a_data(self.data, self.dat_evento)



class FuoriClasse(DiDUPModel):
    pk: str = ""
    dat_evento: str = ""
    data: str = ""
    descrizione: str = ""
    docente: str = ""
    nota: str | None = None
    frequenza_on_line: bool = False

    @property
    def giorno(self) -> date | None:
        """Il giorno dell'attività come :class:`~datetime.date`."""
        return _a_data(self.data, self.dat_evento)



class Materia(DiDUPModel):
    pk: str = ""
    materia: str = ""
    abbreviazione: str = ""
    fa_media: bool = False
    scrut: bool = False
    cod_tipo: str = ""


class Docente(DiDUPModel):
    pk: str = ""
    des_nome: str = ""
    des_cognome: str = ""
    des_email: str = ""
    materie: list[str] = Field(default_factory=list)

    @property
    def nome_completo(self) -> str:
        return f"{self.des_nome} {self.des_cognome}".strip()


class Periodo(DiDUPModel):
    pk_periodo: str = ""
    cod_periodo: str = ""         # "1Q", "2Q", "SF", "*"
    descrizione: str = ""
    dat_inizio: str | None = None
    data_inizio: str = ""
    dat_fine: str | None = None
    data_fine: str = ""
    voto_unico: bool = False
    media_scrutinio: float | None = None
    is_media_scrutinio: bool = False
    is_scrutinio_finale: bool = False

    @property
    def inizio(self) -> date | None:
        """Il primo giorno del periodo."""
        return _a_data(self.dat_inizio, self.data_inizio)

    @property
    def fine(self) -> date | None:
        """L'ultimo giorno del periodo."""
        return _a_data(self.dat_fine, self.data_fine)



class DettaglioPrenotazione(DiDUPModel):
    pk: str = ""
    prg_scuola: int | None = None
    dat_prenotazione: str = ""
    num_prenotazione: int | None = None
    prg_alunno: int | None = None


class Prenotazione(DiDUPModel):
    dat_evento: str = ""
    prenotazione: DettaglioPrenotazione | None = None


# --------------------------------------------------------------------------- #
# Ricevimenti (colloqui): endpoint ``ricevimento/load`` (sola lettura)         #
# --------------------------------------------------------------------------- #
class SlotRicevimento(DiDUPModel):
    """Una disponibilità di ricevimento di un docente (uno slot prenotabile).

    L'API usa sia ``oraInizio``/``oraFine`` (nelle disponibilità) sia
    ``ora_Inizio``/``ora_Fine`` (dentro una prenotazione): accettiamo entrambi.
    """

    pk: str = ""
    dat_disponibilita: str = ""
    ora_inizio: str = Field(
        default="", validation_alias=AliasChoices("oraInizio", "ora_Inizio", "ora_inizio")
    )
    ora_fine: str = Field(
        default="", validation_alias=AliasChoices("oraFine", "ora_Fine", "ora_fine")
    )
    ora_inizio_prenotazione: str = ""
    dat_inizio_prenotazione: str = ""
    dat_scadenza: str = ""
    des_luogo_ricevimento: str = ""
    des_url: str = ""
    des_nota: str = ""
    num_max: int | None = None
    num_prenotazioni: int | None = None
    flg_attivo: str = ""
    docente: Docente | None = None

    @property
    def attivo(self) -> bool:
        return self.flg_attivo.upper() == "S"

    @property
    def posti_liberi(self) -> int | None:
        if self.num_max is None or self.num_prenotazioni is None:
            return None
        return max(self.num_max - self.num_prenotazioni, 0)

    @property
    def online(self) -> bool:
        return bool(self.des_url.strip())

    @property
    def giorno(self) -> date | None:
        """Il giorno del ricevimento come :class:`~datetime.date`."""
        return _a_data(self.dat_disponibilita)



class PrenotazioneEffettuata(DiDUPModel):
    """I dati della prenotazione già fatta dalla famiglia per uno slot."""

    pk: str = ""
    dat_prenotazione: str = ""
    orario_prenotazione: str = ""
    num_prenotazione: int | None = None
    num_max: int | None = None
    genitore: str = ""
    des_email_genitore: str = Field(
        default="", validation_alias=AliasChoices("desEMailGenitore", "desEmailGenitore")
    )
    des_telefono_genitore: str = ""


class RicevimentoPrenotato(DiDUPModel):
    """Un colloquio prenotato: la prenotazione, il suo slot e il docente."""

    operazione: str = ""
    dat_evento: str = ""
    prenotazione: PrenotazioneEffettuata | None = None
    disponibilita: SlotRicevimento | None = None
    docente: Docente | None = None


class Ricevimenti(DiDUPModel):
    """La risposta di ``ricevimento/load``: slot prenotabili e colloqui prenotati."""

    disponibilita: dict[str, list[SlotRicevimento]] = Field(default_factory=dict)
    prenotazioni: list[RicevimentoPrenotato] = Field(default_factory=list)
    tipo_accesso: str = ""

    @property
    def slot(self) -> list[SlotRicevimento]:
        """Tutti gli slot di ogni giorno, in un'unica lista."""
        return [s for giorno in self.disponibilita.values() for s in giorno]


# --------------------------------------------------------------------------- #
# Risposta principale della dashboard                                          #
# --------------------------------------------------------------------------- #
class MediaMateria(DiDUPModel):
    """La media di una materia calcolata da Argo (``mediaMaterie`` della dashboard).

    Le medie scritta e orale sono ``None`` se non ci sono voti di quel tipo:
    Argo in quel caso manda 0.
    """

    pk_materia: str = Field(default="", alias="pk")
    materia: str = ""   # il nome, preso da listaMaterie
    media: float | None = Field(default=None, alias="mediaMateria")
    media_scritta: float | None = None
    media_orale: float | None = None
    num_voti: int = 0
    # Ci sono solo nelle medie per periodo. Sono pesi, non conteggi: un voto
    # che vale metà conta 0.5.
    num_valutazioni_scritto: float | None = None
    num_valutazioni_orale: float | None = None

    @model_validator(mode="after")
    def _zero_vuol_dire_nessun_voto(self) -> MediaMateria:
        if not self.num_voti:
            self.media = None
        if not self.media_scritta and not self.num_valutazioni_scritto:
            self.media_scritta = None
        if not self.media_orale and not self.num_valutazioni_orale:
            self.media_orale = None
        return self


class MediePeriodo(DiDUPModel):
    """Le medie di un periodo (``mediaPerPeriodo``): es. primo quadrimestre."""

    cod_periodo: str = ""   # "1Q", "2Q", "SF"...
    descrizione: str = ""   # preso da listaPeriodi
    media_generale: float | None = None
    materie: list[MediaMateria] = Field(default_factory=list)

    def materia(self, cercata: str) -> MediaMateria | None:
        """La media della materia ``cercata`` (nome o pk, maiuscole indifferenti)."""
        return _trova_materia(self.materie, cercata)


class Medie(DiDUPModel):
    """Tutte le medie calcolate da Argo, le stesse che mostra il registro."""

    media_generale: float | None = None
    materie: list[MediaMateria] = Field(default_factory=list)
    periodi: list[MediePeriodo] = Field(default_factory=list)
    per_mese: dict[int, float] = Field(default_factory=dict)  # mese (1-12) -> media

    def materia(self, cercata: str) -> MediaMateria | None:
        """La media della materia ``cercata`` (nome o pk, maiuscole indifferenti)."""
        return _trova_materia(self.materie, cercata)

    def periodo(self, codice: str) -> MediePeriodo | None:
        """Le medie del periodo con quel codice (es. ``"1Q"``)."""
        return next((p for p in self.periodi if p.cod_periodo == codice), None)


def _trova_materia(materie: list[MediaMateria], cercata: str) -> MediaMateria | None:
    cercata = cercata.strip().casefold()
    return next(
        (m for m in materie if cercata in (m.pk_materia.casefold(), m.materia.casefold())),
        None,
    )


class DashboardResponse(DiDUPModel):
    """Tutto quello che restituisce ``dashboard/dashboard`` (il blocco ``dati[0]``).

    Argo manda quasi tutto in questa unica risposta; gli endpoint poi pescano
    e filtrano la parte che gli interessa.
    """

    media_generale: float | None = None
    msg: str = ""
    pk: str = ""
    ricarica_dati: bool = False
    profilo_disabilitato: bool = False
    rimuovi_dati_locali: bool = False
    classi_extra: bool = False
    data_aggiornamento: str = ""

    voti: list[Voto] = Field(default_factory=list)
    appello: list[EventoAppello] = Field(default_factory=list)
    registro: list[RegistroLezione] = Field(default_factory=list)
    note_disciplinari: list[NotaDisciplinare] = Field(default_factory=list)
    promemoria: list[Promemoria] = Field(default_factory=list)
    bacheca: list[ComunicazioneBacheca] = Field(default_factory=list)
    bacheca_alunno: list[FileBachecaAlunno] = Field(default_factory=list)
    fuori_classe: list[FuoriClasse] = Field(default_factory=list)
    lista_materie: list[Materia] = Field(default_factory=list)
    lista_docenti_classe: list[Docente] = Field(default_factory=list)
    lista_periodi: list[Periodo] = Field(default_factory=list)
    prenotazioni_alunni: list[Prenotazione] = Field(default_factory=list)
    # Le medie arrivano come dizionari indicizzati per pk: le trasforma medie().
    media_materie: dict[str, dict[str, Any]] = Field(default_factory=dict)
    media_per_periodo: dict[str, dict[str, Any]] = Field(default_factory=dict)
    media_per_mese: dict[str, float | None] = Field(default_factory=dict)

    def medie(self) -> Medie:
        """Le medie calcolate da Argo, con i nomi di materie e periodi."""
        nomi = {m.pk: m.materia for m in self.lista_materie}
        ordine = {m.pk: i for i, m in enumerate(self.lista_materie)}

        def materie(dati: dict[str, Any]) -> list[MediaMateria]:
            lista = [
                MediaMateria.model_validate({**(v or {}), "pk": pk, "materia": nomi.get(pk, "")})
                for pk, v in dati.items()
                if isinstance(v, dict)
            ]
            return sorted(lista, key=lambda m: ordine.get(m.pk_materia, len(ordine)))

        descrizioni = {p.cod_periodo: p.descrizione for p in self.lista_periodi}
        periodi = [
            MediePeriodo(
                cod_periodo=codice,
                descrizione=descrizioni.get(codice, ""),
                media_generale=(v or {}).get("mediaGenerale"),
                materie=materie((v or {}).get("listaMaterie") or {}),
            )
            for codice, v in self.media_per_periodo.items()
        ]
        per_mese = {
            int(mese): media
            for mese, media in self.media_per_mese.items()
            if str(mese).isdigit() and media is not None
        }
        return Medie(
            media_generale=self.media_generale,
            materie=materie(self.media_materie),
            periodi=periodi,
            per_mese=dict(sorted(per_mese.items(), key=lambda kv: (kv[0] < 9, kv[0]))),
        )


# --------------------------------------------------------------------------- #
# Endpoint dedicati (fuori dalla dashboard)                                    #
# --------------------------------------------------------------------------- #
class OraLezione(DiDUPModel):
    """Un'ora dell'orario di un giorno (``famiglia/orario-giorno``).

    Con più docenti nella stessa ora (compresenza) arriva un'``OraLezione``
    per ciascuno, con lo stesso ``num_ora``.
    """

    num_ora: int | None = None
    materia: str = ""
    docente: str = ""
    des_nome: str = ""
    des_cognome: str = ""
    des_email: str = ""
    # Argo scrive "PK" maiuscolo: l'alias automatico sarebbe "scuAnagrafePk".
    pk_docente: str = Field(default="", alias="scuAnagrafePK")
    des_denominazione: str = ""   # classe, es. "3"
    des_sezione: str = ""         # sezione, es. "A"
    mostra: bool = False          # False = ora vuota (nessuna lezione)


class VotoScrutinio(DiDUPModel):
    descrizione: str = ""         # es. "Voto unico", "Scritto", "Orale"
    voto: str = ""                # così come lo scrive la scuola, es. "7" o "B"
    sufficiente: bool = False


class MateriaScrutinio(DiDUPModel):
    pk_materia: str = ""
    descrizione: str = ""
    giudizio_sintetico: str = ""
    cod_suddivisione: str = ""
    assenze: int | None = None
    voti: list[VotoScrutinio] = Field(default_factory=list)


class EsitoAnno(DiDUPModel):
    """L'esito di fine anno nel curriculum (es. ammesso / non ammesso)."""

    cod_esito: str = ""
    descrizione: str = ""
    des_descrizione: str = ""
    tipo_esito: str = ""
    positivo: bool | None = None
    cod_min: str = ""

    _v_positivo = field_validator("positivo", mode="before")(_si_no_to_bool)


class EsitoScrutinio(DiDUPModel):
    """L'esito di un periodo della pagella.

    Di solito Argo manda ``esito`` come testo. Nello scrutinio finale degli
    anni chiusi manda invece un oggetto: in quel caso ``esito`` contiene la
    sua descrizione e l'oggetto completo è in ``esito_anno``.
    """

    esito: str = ""
    esito_anno: EsitoAnno | None = None
    nota_valutazione: str = ""
    media: float | None = None
    mostra_credito: bool = False
    credito: int | None = None
    ordine_scuola: str = ""
    mostra_info: bool = False

    @model_validator(mode="before")
    @classmethod
    def _esito_oggetto(cls, dati: Any) -> Any:
        if isinstance(dati, dict) and isinstance(dati.get("esito"), dict):
            oggetto = dati["esito"]
            testo = (
                oggetto.get("descrizione")
                or oggetto.get("desDescrizione")
                or oggetto.get("codEsito")
                or ""
            )
            dati = {**dati, "esito": str(testo), "esitoAnno": oggetto}
        return dati


class PeriodoScrutinio(DiDUPModel):
    """La pagella di un periodo (``famiglia/votiscrutinio``)."""

    des_descrizione: str = ""     # es. "Primo quadrimestre"
    scrutinio_finale: bool = False
    giudizio_sospeso: bool = False
    voti_giudizi: bool = False
    esito: EsitoScrutinio | None = None
    materie: list[MateriaScrutinio] = Field(default_factory=list)


class AnnoCurriculum(DiDUPModel):
    """Un anno del curriculum scolastico (``famiglia/curriculum-alunno``).

    ``esito`` arriva solo per gli anni già chiusi: per gli altri è ``None``.
    """

    pk_scheda: str = ""
    classe: str = ""
    anno: int | None = None
    esito: EsitoAnno | None = None
    credito: int | None = None
    mostra_credito: bool = False
    is_superiore: bool = False
    # Argo scrive "FR" maiuscolo: l'alias automatico sarebbe "isInterruzioneFr".
    is_interruzione_fr: bool = Field(default=False, alias="isInterruzioneFR")
    ordine_scuola: str = ""
    mostra_info: bool = False
    cvabilitato: bool = False


class AnagraficaAlunno(DiDUPModel):
    pk: str = ""
    nome: str = ""
    cognome: str = ""
    sesso: str = ""
    dat_nascita: str = ""
    des_comune_nascita: str = ""
    cittadinanza: str = ""
    des_cf: str = ""
    des_email: str = ""
    des_telefono: str = ""
    des_cellulare: str = ""
    des_via: str = ""
    des_cap: str = ""
    des_cap_residenza: str = ""
    des_comune_residenza: str = ""
    des_comune_recapito: str = ""
    maggiorenne: bool = False
    ultima_classe: bool = False

    @property
    def data_di_nascita(self) -> date | None:
        """La data di nascita come :class:`~datetime.date`."""
        return _a_data(self.dat_nascita)



class DettaglioProfilo(DiDUPModel):
    """I dati anagrafici del profilo (``dettaglioprofilo``)."""

    alunno: AnagraficaAlunno = Field(default_factory=AnagraficaAlunno)
    utente: dict[str, Any] = Field(default_factory=dict)


class DatiScuola(DiDUPModel):
    """I recapiti della scuola (``datiscuola``)."""

    cod_min: str = ""                                   # codice meccanografico
    descrizione: str = Field(                           # il nome della scuola
        default="", validation_alias=AliasChoices("descrzione", "descrizione")
    )
    codice_fiscale: str = Field(default="", alias="cf")
    email: str = Field(default="", alias="mail")
    pec: str = ""
    telefono: str = Field(default="", alias="phone")
    dirigente: str = Field(default="", alias="ds")      # il dirigente scolastico


class Tasse(DiDUPModel):
    """Le tasse e i contributi dell'alunno (``pagamenti/listatassealunni``).

    Finora le abbiamo viste solo vuote: ogni tassa resta il dizionario
    mandato da Argo, così non perdiamo campi che non conosciamo ancora.
    """

    pagamento_online_attivo: bool = Field(default=False, alias="isPagOnlineAttivo")
    tasse: list[dict[str, Any]] = Field(default_factory=list, alias="data")


class StatoNovita(DiDUPModel):
    """La risposta di ``dashboard/what``: ci sono dati nuovi da una certa data?"""

    is_modificato: bool = False   # True = conviene riscaricare la dashboard
    force_login: bool = False     # True = il server chiede di rifare il login
    mostra_pallino: bool = False
    pk: str = ""
