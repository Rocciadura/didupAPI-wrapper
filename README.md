# DidupWrapper

[![PyPI](https://img.shields.io/pypi/v/didupwrapper.svg)](https://pypi.org/project/didupwrapper/)
[![Python](https://img.shields.io/pypi/pyversions/didupwrapper.svg)](https://pypi.org/project/didupwrapper/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Libreria Python, sincrona e asincrona, per leggere i dati del registro
elettronico **DiDUP / Argo Famiglia**: voti, assenze, registro di classe,
bacheca, promemoria, orario, pagella e altro. I dati arrivano come modelli
Pydantic v2 tipizzati.

> [!IMPORTANT]
> Progetto **non ufficiale**, sviluppato in modo indipendente e **non
> affiliato, approvato o supportato da Argo Software S.r.l.** Le API usate non
> sono pubbliche né documentate: sono state ricostruite dal traffico dell'app
> e del sito ufficiali e possono cambiare in qualsiasi momento, senza
> preavviso. Prima di usarla leggi le [Note legali](#note-legali).

> [!TIP]
> **Cerco tester!** Ogni scuola usa DiDUP in modo un po' diverso e io posso
> provare la libreria su un solo account. Se la usi, il tuo aiuto conta: vedi
> [Cerco tester](#cerco-tester).

## Indice

- [Caratteristiche](#caratteristiche)
- [Installazione](#installazione)
- [Guida rapida](#guida-rapida)
- [Da terminale](#da-terminale)
- [Cosa puoi leggere](#cosa-puoi-leggere)
- [Filtri pronti](#filtri-pronti)
- [Allegati della bacheca](#allegati-della-bacheca)
- [Esportare in un calendario](#esportare-in-un-calendario)
- [Account con più figli](#account-con-più-figli)
- [Non rifare il login a ogni avvio](#non-rifare-il-login-a-ogni-avvio)
- [Notifiche sulle novità](#notifiche-sulle-novità)
- [Timeout e server lenti](#timeout-e-server-lenti)
- [Gestione degli errori](#gestione-degli-errori)
- [Configurazione avanzata](#configurazione-avanzata)
- [Cerco tester](#cerco-tester)
- [Sviluppo](#sviluppo)
- [Note legali](#note-legali)
- [Contatti e richieste di rimozione](#contatti-e-richieste-di-rimozione)
- [Licenza](#licenza)

## Caratteristiche

- Un client **asincrono** (`DiDUPClient`) e uno **sincrono**
  (`DiDUPClientSync`), con gli stessi metodi.
- Il login OAuth2/PKCE fatto come lo fa l'app ufficiale: bastano codice scuola,
  username e password.
- Risposte validate con **Pydantic v2**, che non si rompono se il server
  manda campi mancanti, `null` o campi nuovi.
- La dashboard viene messa in cache: più chiamate di fila fanno una sola
  richiesta.
- Endpoint dedicati per orario del giorno, pagella, storico della bacheca,
  curriculum, dati anagrafici e colloqui, più un controllo leggero delle novità.
- Download degli allegati della bacheca.
- Le medie calcolate da Argo (per materia, scritto e orale, periodo e mese) e
  date come `datetime.date`.
- Sessione salvabile e rinnovo automatico del token: niente login completo a
  ogni avvio.
- Pagelle e bacheca anche degli anni passati.
- Esportazione di compiti e promemoria in un calendario `.ics`.
- Un comando da terminale (`didupwrapper voti`, `medie`, `compiti`...).
- Supporto agli account genitore con più figli.
- `DashboardPoller`, che ti avvisa solo quando arrivano dati nuovi, anche per
  tutti i figli e con il client sincrono.
- Nuovi tentativi automatici quando il server è lento o irraggiungibile.
- Pacchetto interamente tipizzato (`py.typed`).

## Installazione

Serve Python **3.10** o successivo.

```bash
pip install didupwrapper
```

## Guida rapida

Servono il **codice scuola** (es. `SC12345`), lo **username** e la
**password**: gli stessi che usi nell'app didUP Famiglia.

### Client asincrono

```python
import asyncio
import os

from didupwrapper import DiDUPClient

async def main() -> None:
    async with DiDUPClient(
        os.environ["DIDUP_SCUOLA"],
        os.environ["DIDUP_USERNAME"],
        os.environ["DIDUP_PASSWORD"],
    ) as didup:
        print("Media generale:", await didup.get_media_generale())
        for voto in await didup.get_voti():
            print(voto.des_materia, voto.cod_codice)

asyncio.run(main())
```

Puoi anche fare più richieste insieme con `asyncio.gather`: se il login non
è ancora stato fatto, o il token è scaduto, il client lo rifà una volta sola e
le altre chiamate aspettano quella sessione.

```python
orario, pagella, scuola = await asyncio.gather(
    didup.get_orario_giorno(),
    didup.get_voti_scrutinio(),
    didup.get_dati_scuola(),
)
```

### Client sincrono

```python
import os

from didupwrapper import DiDUPClientSync

with DiDUPClientSync(
    os.environ["DIDUP_SCUOLA"],
    os.environ["DIDUP_USERNAME"],
    os.environ["DIDUP_PASSWORD"],
) as didup:
    for voto in didup.get_voti():
        print(voto.des_materia, voto.cod_codice)
```

Il login avviene all'ingresso nel blocco `with`; all'uscita la connessione
viene chiusa.

> [!TIP]
> Non scrivere mai le credenziali nel codice: usa variabili d'ambiente o un
> gestore di segreti, come negli esempi.

## Da terminale

Installando il pacchetto arriva anche il comando `didupwrapper` (oppure
`python -m didupwrapper`), per vedere i dati senza scrivere codice:

```bash
didupwrapper voti
didupwrapper medie --periodo 1Q
didupwrapper compiti
didupwrapper orario 2026-12-14
didupwrapper pagella --anno 2024 # la pagella del 2024/25
didupwrapper calendario registro.ics
didupwrapper --json assenze      # in JSON, per altri programmi
```

I comandi sono `voti`, `medie`, `assenze`, `orario`, `compiti`, `promemoria`,
`bacheca`, `note`, `pagella`, `calendario` e `scuola`;
`didupwrapper COMANDO --help` mostra le opzioni.
Le credenziali si leggono da `DIDUP_SCUOLA`, `DIDUP_USERNAME` e
`DIDUP_PASSWORD`; se mancano vengono chieste, la password senza mostrarla.
Con `--file-sessione sessione.json` dal secondo avvio non serve più la
password (vedi [Non rifare il login a ogni avvio](#non-rifare-il-login-a-ogni-avvio)).
Per gli account con più figli c'è `--profilo NOME`.

## Cosa puoi leggere

Tutti i metodi esistono sia su `DiDUPClient` (con `await`) sia su
`DiDUPClientSync` (senza).

### Dalla dashboard

Argo manda quasi tutto in un'unica risposta, la dashboard. La libreria la
scarica una volta e le chiamate successive usano la copia in cache.

| Metodo | Restituisce |
|---|---|
| `get_dashboard(forza_refresh=False)` | Tutti i dati insieme (`DashboardResponse`) |
| `get_voti()` | Voti (`list[Voto]`) |
| `get_media_generale()` | Media complessiva (`float \| None`) |
| `get_medie()` | Le medie di Argo: per materia, scritto e orale, periodo e mese (`Medie`) |
| `get_assenze()` | Assenze, ritardi e uscite (`list[EventoAppello]`) |
| `get_registro()` | Registro delle lezioni, con i compiti (`list[RegistroLezione]`) |
| `get_note_disciplinari()` | Note disciplinari (`list[NotaDisciplinare]`, il testo è in `nota.testo`) |
| `get_bacheca()` | Comunicazioni in bacheca (`list[ComunicazioneBacheca]`) |
| `get_bacheca_alunno()` | File della bacheca dell'alunno (`list[FileBachecaAlunno]`) |
| `get_promemoria()` | Promemoria dei docenti (`list[Promemoria]`) |
| `get_fuori_classe()` | Attività fuori classe (`list[FuoriClasse]`) |
| `get_materie()` | Materie (`list[Materia]`) |
| `get_docenti()` | Docenti della classe (`list[Docente]`) |
| `get_periodi()` | Periodi: quadrimestri o trimestri (`list[Periodo]`) |
| `get_prenotazioni()` | Colloqui prenotati, versione ridotta: solo pk, data e numero (`list[Prenotazione]`) |
| `invalida_cache()` | Svuota la cache: la prossima chiamata riscarica la dashboard |

Per avere dati aggiornati usa `get_dashboard(forza_refresh=True)` oppure
`invalida_cache()`.

### Medie

`get_medie()` restituisce le medie calcolate da Argo, le stesse che vedi sul
registro. Arrivano con la dashboard, quindi non costano richieste in più.

```python
medie = await didup.get_medie()
print("Media generale:", medie.media_generale)

for m in medie.materie:
    print(m.materia, m.media, "scritto:", m.media_scritta, "orale:", m.media_orale)

italiano = medie.materia("italiano")            # per nome o pk
primo_q = medie.periodo("1Q")                   # le medie di un periodo
print(primo_q.media_generale, primo_q.materia("matematica").media)
print(medie.per_mese)                           # {9: 6.1, 10: 6.4, ...}
```

`media_scritta` e `media_orale` sono `None` se non ci sono voti di quel tipo
(Argo in quel caso manda 0). La media semplice calcolata sui voti resta
disponibile con `didup.voti.media_per_materia(pk)`.

### Date

Le date arrivano da Argo come stringhe (`voto.dat_giorno == "2026-12-11"`).
Ogni modello ha anche una proprietà che restituisce un `datetime.date`, comoda
per ordinare e filtrare:

```python
from datetime import date, timedelta

settimana_scorsa = date.today() - timedelta(days=7)
recenti = [v for v in await didup.get_voti() if v.giorno and v.giorno >= settimana_scorsa]
```

| Modello | Proprietà |
|---|---|
| `Voto`, `EventoAppello`, `RegistroLezione`, `NotaDisciplinare`, `Promemoria`, `ComunicazioneBacheca`, `FileBachecaAlunno`, `FuoriClasse`, `SlotRicevimento` | `giorno` |
| `EventoAppello` | `giorno_giustificazione` |
| `Compito` | `giorno_consegna` |
| `ComunicazioneBacheca` | `scadenza` (fino a quando resta in bacheca), `scadenza_adesione` |
| `Periodo` | `inizio`, `fine` |
| `AnagraficaAlunno` | `data_di_nascita` |

Se il campo è vuoto o non è una data valida, la proprietà vale `None`.

### Endpoint dedicati

Questi dati non sono nella dashboard: ogni chiamata fa una richiesta a sé e
non usa la cache.

| Metodo | Restituisce |
|---|---|
| `get_orario_giorno(giorno=None, anche_ore_vuote=False)` | Orario di un giorno, oggi se non lo indichi (`list[OraLezione]`, in ordine di ora) |
| `get_voti_scrutinio(anno=None)` | Pagella: voti di scrutinio ed esito, per periodo (`list[PeriodoScrutinio]`) |
| `get_storico_bacheca(anno=None)` | Tutte le comunicazioni di bacheca, anche quelle vecchie (`list[ComunicazioneBacheca]`) |
| `get_curriculum()` | Classe, esito e credito di ogni anno (`list[AnnoCurriculum]`) |
| `get_dettaglio_profilo()` | Dati anagrafici dell'alunno (`DettaglioProfilo`) |
| `get_dati_scuola()` | Recapiti della scuola: nome, email, PEC, telefono, dirigente (`DatiScuola`) |
| `get_tasse()` | Tasse e contributi dell'alunno, e se il pagamento online è attivo (`Tasse`) |
| `get_ricevimenti()` | Colloqui: slot prenotabili e colloqui prenotati, con docente, giorno, ora e luogo (`Ricevimenti`) |
| `get_ricevimenti_prenotati()` | Solo i colloqui prenotati, con il dettaglio (`list[RicevimentoPrenotato]`) |
| `controlla_novita(dal)` | Se ci sono dati nuovi dopo `dal`, senza scaricare la dashboard (`StatoNovita`) |

```python
from datetime import date

for ora in await didup.get_orario_giorno(date(2026, 12, 14)):
    print(ora.num_ora, ora.materia, ora.docente)

for periodo in await didup.get_voti_scrutinio():
    for materia in periodo.materie:
        print(periodo.des_descrizione, materia.descrizione, [v.voto for v in materia.voti])

for anno in await didup.get_curriculum():
    print(anno.anno, anno.classe, anno.esito.descrizione if anno.esito else "in corso")

# Gli anni passati: l'anno di inizio, una voce del curriculum o il suo pk_scheda
pagella_2024 = await didup.get_voti_scrutinio(2024)
bacheca_2024 = await didup.get_storico_bacheca(2024)

scuola = await didup.get_dati_scuola()
print(scuola.descrizione, scuola.email, scuola.pec, scuola.dirigente)
```

Alcune cose da sapere:

- `get_orario_giorno()` accetta una `date` o una stringa `YYYY-MM-DD`. Se in
  un'ora ci sono più docenti (compresenza) arriva una voce per ciascuno, con
  lo stesso `num_ora`. Le ore senza lezione vengono tolte, a meno di passare
  `anche_ore_vuote=True`.
- In `get_curriculum()` l'`esito` c'è solo per gli anni già chiusi; per gli
  altri è `None`.
- `get_voti_scrutinio()` e `get_storico_bacheca()` senza `anno` leggono
  l'anno in corso. Con un anno (es. `2024` per il 2024/25) leggono quello
  passato; se l'anno non è nel curriculum arriva un `DiDUPError` con gli anni
  disponibili. Nello scrutinio finale degli anni chiusi `esito.esito` è il
  testo dell'esito e il dettaglio completo è in `esito.esito_anno`.
- `get_storico_bacheca()` restituisce le comunicazioni senza allegati: per
  scaricarli usa quelle di `get_bacheca()`.
- In `get_tasse()` ogni tassa di `tasse` è il dizionario mandato da Argo, senza
  un modello: finora non abbiamo visto una risposta con tasse dentro. Se ne hai
  una, apri una issue (togliendo i dati personali).
- I colloqui e le tasse sono **sola lettura**: la libreria non prenota, non
  paga, non modifica e non annulla nulla.

### Controllare se ci sono novità

`controlla_novita()` è la chiamata leggera che usa l'app per sapere se vale la
pena riscaricare tutta la dashboard:

```python
from datetime import datetime

await didup.get_dashboard()
ultimo_controllo = datetime.now()

# ... più tardi ...
if (await didup.controlla_novita(ultimo_controllo)).is_modificato:
    await didup.get_dashboard(forza_refresh=True)
    ultimo_controllo = datetime.now()
```

Funziona solo dopo aver scaricato la dashboard almeno una volta con il login
in corso: prima il server risponde sempre `is_modificato=True`.

### Chiavi primarie

Le chiavi restituite da Argo (`pk`, `pk_materia`, `pk_periodo`, ...) sono
**stringhe**, non numeri.

## Filtri pronti

Disponibili solo sul client asincrono, come attributi del client:

| Attributo | Metodi |
|---|---|
| `didup.voti` | `lista()`, `per_materia(pk_materia)`, `per_periodo(pk_periodo)`, `scritti()`, `orali()`, `media_per_materia(pk_materia)` |
| `didup.assenze` | `lista()`, `assenze()`, `ritardi()`, `uscite()`, `da_giustificare()` |
| `didup.registro` | `lista()`, `del_giorno(dat_giorno)`, `per_materia(pk_materia)`, `compiti()` |
| `didup.bacheca` | `lista()`, `da_leggere()`, `con_allegati()`, `per_categoria(categoria)`, `file_alunno()`, `scarica_allegato(...)`, `scarica_allegati(...)` |
| `didup.promemoria` | `lista()`, `visibili_famiglia()`, `del_giorno(dat_giorno)` |
| `didup.fuori_classe` | `lista()`, `online()`, `del_giorno(dat_evento)` |
| `didup.ricevimento` | `carica()`, `disponibili()` (slot attivi con posti liberi), `prenotati()` |

```python
voto = (await didup.get_voti())[0]
print(await didup.voti.media_per_materia(voto.pk_materia))
print(len(await didup.assenze.da_giustificare()), "assenze da giustificare")
print(len(await didup.bacheca.da_leggere()), "comunicazioni da leggere")
```

`media_per_materia()` la calcola come Argo: restano fuori le annotazioni senza
voto, come "G" o "AM" (Argo le manda con valore 0 e `codTipo` "N"), e i voti
segnati "fa meno media". Per sapere se un voto conta usa `voto.conta_nella_media`.

I filtri lavorano sulla dashboard in cache, quindi non fanno richieste in più.
Fa eccezione `didup.ricevimento`, che ogni volta chiama `ricevimento/load`.
Le date (`del_giorno`) vanno passate nello stesso formato dei campi del
modello, per esempio `lezione.dat_giorno`.

## Allegati della bacheca

```python
for comunicazione in await didup.bacheca.con_allegati():
    file = await didup.scarica_allegati(comunicazione, "allegati")
    print(comunicazione.messaggio, "->", [f.name for f in file])
```

`scarica_allegati()` accetta una comunicazione oppure la sua
`lista_allegati`, crea la cartella se manca e restituisce i percorsi dei file
(`pathlib.Path`), nello stesso ordine degli allegati. Con `DiDUPClientSync` è
uguale, senza `await`.

`se_esiste` decide cosa fare quando il file c'è già:

| Valore | Cosa succede |
|---|---|
| `"salta"` (default) | Il file resta com'è e non viene riscaricato |
| `"sovrascrivi"` | Viene riscaricato e sostituito |
| `"rinomina"` | Viene salvato accanto come `nome (2).pdf` |

Il nome del file arriva dal server: la libreria toglie cartelle e caratteri
non validi, così il file finisce sempre nella cartella che hai indicato. Se un
allegato non si scarica, gli altri vengono scaricati lo stesso e alla fine
arriva un `DiDUPError`. Nel suo `payload` trovi i file `"scaricati"` e gli
`"errori"`.

## Esportare in un calendario

`esporta_calendario()` mette compiti, promemoria e adesioni da confermare in
un file `.ics`, da importare in Google Calendar, Outlook, Calendario di Apple
o sul telefono:

```python
from datetime import date

await didup.esporta_calendario("registro.ics", dal=date.today())
```

- I **compiti** sono eventi di tutto il giorno alla data di consegna.
- I **promemoria** hanno l'orario se il docente l'ha indicato, altrimenti
  sono di tutto il giorno.
- Le **adesioni** compaiono alla data entro cui confermarle, solo se non le
  hai già confermate. La `data_scadenza` delle comunicazioni non viene usata:
  è solo la data fino a cui restano in bacheca, di solito la fine dell'anno.

Ogni evento ha un identificativo fisso: reimportando il file aggiornato gli
eventi già presenti vengono aggiornati, non duplicati. Con `compiti=False`,
`promemoria=False` o `adesioni=False` si escludono i tipi che non ti servono;
`crea_calendario()` fa lo stesso partendo da liste tue. Da terminale:
`didupwrapper calendario registro.ics --da-oggi`.

## Account con più figli

Con un account genitore collegato a più figli, Argo restituisce un profilo per
ciascuno. Il client usa il primo; per passare agli altri:

```python
with DiDUPClientSync("SC12345", "mario.rossi", "password") as didup:
    for profilo in didup.get_profili():
        print(profilo.indice, profilo.nome_completo)

    didup.seleziona_profilo("Beatrice")  # oppure l'indice, o un Profilo
    print(didup.get_voti())
```

`seleziona_profilo()` accetta il nome, nome e cognome in qualsiasi ordine o una
parola del nominativo. Se il nome non corrisponde a nessun profilo, o
corrisponde a più di uno, solleva `DiDUPError`. Cambiando profilo la cache
della dashboard si svuota. Il profilo scelto resta attivo anche quando il
client rifà il login perché la sessione è scaduta.

## Non rifare il login a ogni avvio

Il login completo richiede diversi passaggi. Per uno script che gira spesso
(ogni ora, o a ogni avvio del PC) conviene salvare la sessione:

```python
async with DiDUPClient(
    os.environ["DIDUP_SCUOLA"],
    os.environ["DIDUP_USERNAME"],
    os.environ["DIDUP_PASSWORD"],
    file_sessione="sessione.json",
) as didup:
    ...
```

Al primo avvio il client fa il login e salva il token in `sessione.json`; agli
avvii successivi lo riusa. Quando scade (dopo qualche ora) lo **rinnova con il
refresh token**, senza password, e risalva il file. Solo se anche il rinnovo
non va (per esempio dopo molti giorni) rifà il login completo, se gli hai
passato le credenziali; altrimenti solleva `AuthError`.

Se preferisci gestire tu il salvataggio, usa `didup.esporta_sessione()` (un
dizionario JSON) e il parametro `sessione=`. In quel caso risalva la sessione
dopo l'uso: il refresh token cambia a ogni rinnovo.

> [!WARNING]
> Il file di sessione dà accesso al registro come la password: non metterlo
> in un repository e non condividerlo. Argo dà un refresh token nuovo a ogni
> rinnovo e invalida quello vecchio: **non usare lo stesso file da due
> programmi contemporaneamente**, o uno dei due rinnoverà il token
> dell'altro e la sessione verrà chiusa (si riparte con il login completo).

## Notifiche sulle novità

`DashboardPoller` controlla il registro a intervalli regolari e chiama le tue
callback (funzioni normali o coroutine) solo con gli elementi nuovi. Al primo
giro registra lo stato iniziale senza avvisare, a meno di passare
`emetti_al_primo_giro=True`.

```python
from didupwrapper import DashboardPoller

async def on_nuovi_voti(nuovi):
    for voto in nuovi:
        print("Nuovo voto:", voto.des_materia, voto.cod_codice)

poller = DashboardPoller(didup, intervallo=600, on_nuovi_voti=on_nuovi_voti)
await poller.start()  # continua finché qualcuno non chiama poller.stop()
```

Le callback disponibili sono:

| Callback | Riceve |
|---|---|
| `on_nuovi_voti` | `list[Voto]` |
| `on_nuove_assenze` | `list[EventoAppello]` |
| `on_nuove_comunicazioni` | `list[ComunicazioneBacheca]` |
| `on_nuove_note` | `list[NotaDisciplinare]` |
| `on_nuovi_promemoria` | `list[Promemoria]` |
| `on_nuovi_compiti` | `list[RegistroLezione]`: le lezioni con compiti nuovi, che sono in `lezione.compiti` |
| `on_evento` | un `EventoPoller` con tutte le novità del giro |

Per un solo giro, senza ciclo, usa `await poller.tick()`.

Come funziona:

- **Controllo leggero.** A ogni giro il poller chiede prima al server se c'è
  qualcosa di nuovo (`controlla_novita()`) e riscarica la dashboard solo se
  serve. Per sicurezza la riscarica comunque almeno una volta ogni
  `refresh_completo_ogni` secondi (default un'ora). Si disattiva con
  `controllo_leggero=False`.
- **Elementi riconosciuti dalla `pk`.** Ogni elemento di Argo ha un
  identificativo univoco: due voti uguali nello stesso giorno sono due
  notifiche, e un elemento visto non viene segnalato di nuovo.
- **Callback indipendenti.** Se una callback va in errore l'errore viene
  registrato nel log e le altre partono lo stesso. Gli elementi restano
  comunque "visti", per non ripetere all'infinito la stessa notifica.
- **Errori.** Se un giro fallisce il poller va avanti; dopo errori
  consecutivi l'attesa raddoppia, fino a `attesa_max_errori` secondi (default
  un'ora). Con un `429` rispetta il `retry_after` del server. Così una
  password sbagliata non diventa un tentativo di login ogni pochi minuti.

### Tutti i figli

Con `tutti_i_profili=True` il poller controlla a ogni giro tutti i figli
dell'account, ognuno con il suo stato, e alla fine rimette attivo il profilo
che c'era prima. Per sapere di chi sono le novità usa
`poller.profilo_corrente` dentro le callback, oppure `evento.profilo` in
`on_evento`:

```python
async def on_evento(evento):
    print(evento.profilo.nome_completo, "-", len(evento.nuovi_voti), "voti nuovi")

poller = DashboardPoller(didup, tutti_i_profili=True, on_evento=on_evento)
```

### Con il client sincrono

`DashboardPollerSync` accetta gli stessi parametri. `start()` blocca finché
non chiami `stop()` (da una callback o da un altro thread) o premi Ctrl+C:

```python
from didupwrapper import DashboardPollerSync, DiDUPClientSync

with DiDUPClientSync(scuola, utente, password) as didup:
    poller = DashboardPollerSync(
        didup, intervallo=600, on_nuovi_voti=lambda nuovi: print(len(nuovi), "voti nuovi")
    )
    poller.start()
```

### Non perdere le novità tra un avvio e l'altro

Salva lo stato quando il programma si ferma e ripassalo alla prossima
partenza: il poller saprà cosa avevi già visto e ti segnalerà subito quello
che è arrivato nel frattempo.

```python
import json
from pathlib import Path

file_stato = Path("stato_poller.json")
stato = json.loads(file_stato.read_text()) if file_stato.exists() else None

poller = DashboardPoller(didup, on_nuovi_voti=on_nuovi_voti, stato=stato)
try:
    await poller.start()
finally:
    file_stato.write_text(json.dumps(poller.esporta_stato()))
```

L'intervallo predefinito è di 300 secondi. Non scendere sotto qualche minuto:
il servizio è fatto per famiglie e studenti, non per interrogazioni continue.

## Timeout e server lenti

I server Argo a volte rispondono con molta lentezza. Il client aspetta fino a
**60 secondi** per ogni richiesta, login compreso. Se il server non risponde
in tempo, non è raggiungibile o risponde `502`, `503` o `504`, il client
riprova da solo fino a **2 volte**, aspettando prima 1 e poi 2 secondi.
Entrambi i valori si possono cambiare:

```python
DiDUPClient("SC12345", "user", "pwd", timeout=90, tentativi=4)

# Timeout diversi per connessione e lettura
import httpx
DiDUPClient("SC12345", "user", "pwd", timeout=httpx.Timeout(90, connect=10))

# Nessun nuovo tentativo
DiDUPClient("SC12345", "user", "pwd", tentativi=0)
```

Se fallisce anche l'ultimo tentativo arriva un `RequestTimeoutError`, oppure
un `NetworkError` per gli altri problemi di rete.

## Gestione degli errori

Tutte le eccezioni derivano da `DiDUPError`, che espone `status_code`,
`payload` e `request_url`.

| Eccezione | Quando |
|---|---|
| `AuthError` | Credenziali errate o sessione scaduta (HTTP 401/403) |
| `RateLimitError` | Troppe richieste (HTTP 429); l'attesa consigliata è in `retry_after` |
| `NotFoundError` | Risorsa inesistente (HTTP 404) |
| `RequestTimeoutError` | Il server non ha risposto entro il `timeout`, anche dopo i nuovi tentativi |
| `NetworkError` | Server irraggiungibile o connessione interrotta (comprende `RequestTimeoutError`) |
| `DiDUPError` | Ogni altro errore, comprese le risposte con `success: false` |

```python
from didupwrapper import AuthError, DiDUPClient, DiDUPError, NetworkError

try:
    async with DiDUPClient(scuola, username, password) as didup:
        voti = await didup.get_voti()
except AuthError:
    print("Credenziali non valide")
except NetworkError:
    print("Argo non risponde, riprova più tardi")
except DiDUPError as errore:
    print("Errore:", errore)
```

## Configurazione avanzata

### Server usato

Dal 17 novembre 2026 l'API dell'app (`www.portaleargo.it/appfamiglia/api/rest/`)
risponde `503`. La libreria usa quindi quella di **didUP Famiglia Web**
(`didattica.portaleargo.it/famiglia/api/`), che restituisce gli stessi dati.
Gli indirizzi stanno in `ArgoConfig` e si possono cambiare:

```python
from didupwrapper import ArgoConfig, DiDUPClient

config = ArgoConfig(api_base_url="https://didattica.portaleargo.it/famiglia/api/")
DiDUPClient("SC12345", "user", "pwd", config=config)
```

### Versione del client

Ogni richiesta dichiara la versione del client nell'header
`argo-client-version`. Il valore predefinito è **4.1.0**, quello di didUP
Famiglia Web. Al momento il server non controlla questo valore. Se un giorno
dovesse rifiutare una versione vecchia (Argo risponde `410`), la libreria
solleva un `DiDUPError` che lo spiega; in quel caso puoi:

```python
# Fissare la versione a mano
DiDUPClient("SC12345", "user", "pwd", version="4.2.0")

# Usare l'ultima versione dell'app pubblicata sull'App Store, letta al login
DiDUPClient("SC12345", "user", "pwd", auto_versione=True)
```

Per leggere solo l'ultima versione pubblicata:

```python
from didupwrapper import recupera_versione_app

print(await recupera_versione_app())  # None se l'App Store non risponde
```

## Cerco tester

La libreria è provata su un solo account, di una sola scuola. Molte sezioni lì
sono vuote, quindi non so com'è fatta una risposta piena. Mi servono genitori
o studenti di **altre scuole** disposti a provarla e a dirmi cosa succede.

Mi interessano soprattutto:

- **tasse e contributi** (`get_tasse()`): com'è fatta una tassa vera, per
  poterne scrivere il modello;
- **giudizi, corsi di recupero, PCTO e bacheca dell'alunno**: sezioni che sul
  mio account sono vuote;
- **account con più figli** e **account studente**;
- scuole **primarie e medie**: io l'ho provata solo alle superiori;
- qualsiasi metodo che dia errore o dati strani.

Per partecipare apri una
[issue](https://github.com/Rocciadura/didupAPI-wrapper/issues) e scrivi cosa
hai provato e cosa è successo. Prima di incollare una risposta di Argo
**togli i dati personali**: nomi, codici fiscali, email, voti e testi delle
comunicazioni. Mi bastano la forma della risposta, cioè i nomi dei campi, e
il tipo dei valori. **Non mandare mai le tue credenziali**, nemmeno in
privato.

## Sviluppo

```bash
git clone https://github.com/Rocciadura/didupAPI-wrapper.git
cd didupAPI-wrapper
pip install -e ".[dev]"

pytest            # test (HTTP simulato con respx, nessuna richiesta reale)
ruff check .      # lint
mypy didupwrapper # controllo dei tipi
```

Gli stessi controlli girano su GitHub Actions, con Python 3.10, 3.11, 3.12 e
3.13, a ogni push su `main` e a ogni pull request.

### Pubblicare una nuova versione

1. Aggiorna `version` in `pyproject.toml` e `__version__` in
   `didupwrapper/__init__.py`. Un test controlla che siano uguali.
2. Fai il commit e crea un tag con lo stesso numero, es. `git tag v0.4.0`.
3. `git push --tags`: il workflow `publish.yml` fa la build e la carica su
   PyPI con il Trusted Publishing. Va configurato una volta sola su PyPI,
   indicando questo repository, il workflow `publish.yml` e l'environment
   `pypi`.

Segnalazioni e contributi sono benvenuti, con una
[issue](https://github.com/Rocciadura/didupAPI-wrapper/issues) o una pull
request.

## Note legali

- **Nessuna affiliazione.** Questo progetto non è affiliato, approvato né
  sostenuto da Argo Software S.r.l. "Argo", "DiDUP" e "Argo Famiglia" sono
  marchi dei rispettivi titolari e sono citati solo per indicare il servizio
  con cui la libreria è compatibile.
- **Uso consentito.** La libreria serve ad accedere solo ai **propri** dati (o
  a quelli dei propri figli), con le **proprie** credenziali. Non usarla per
  entrare in account altrui, raccogliere dati di terzi o sovraccaricare i
  server.
- **Termini del servizio.** Chi la usa è responsabile del rispetto dei termini
  d'uso di Argo e della normativa sulla protezione dei dati personali (GDPR).
- **Nessuna garanzia.** Il software è fornito "così com'è", senza garanzie di
  alcun tipo, come previsto dalla [licenza MIT](LICENSE).

## Contatti e richieste di rimozione

Se rappresenti **Argo Software** e ritieni che questo progetto non debba
essere pubblico, o vuoi che venga modificato, contattami: **il repository e il
pacchetto su PyPI verranno rimossi o modificati subito**, senza bisogno di
altre formalità.

Puoi scrivermi:

- in privato, con una
  [segnalazione riservata su GitHub](https://github.com/Rocciadura/didupAPI-wrapper/security/advisories/new);
- in pubblico, aprendo una
  [issue](https://github.com/Rocciadura/didupAPI-wrapper/issues).

Lo stesso vale per i problemi di sicurezza: segnalali in privato con il primo
canale, non con una issue pubblica.

## Licenza

Distribuito con licenza MIT. Vedi [LICENSE](LICENSE).
