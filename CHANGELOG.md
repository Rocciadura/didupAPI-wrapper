# Changelog

Le novità di ogni versione. Il formato segue
[Keep a Changelog](https://keepachangelog.com/it-IT/1.1.0/) e i numeri di
versione seguono il [Semantic Versioning](https://semver.org/lang/it/).

## [Non ancora pubblicato]

### Aggiunto
- `get_medie()`: le medie calcolate da Argo, cioè generale, per materia (con
  scritto e orale separati), per periodo e per mese. Sono le stesse del
  registro e arrivano con la dashboard, senza richieste in più.
- Date vere sui modelli: `voto.giorno`, `assenza.giorno`, `promemoria.giorno`,
  `compito.giorno_consegna`, `comunicazione.scadenza_adesione`,
  `periodo.inizio` e altre restituiscono un `datetime.date`. I campi stringa
  restano.
- Pagelle e bacheca degli anni passati: `get_voti_scrutinio(2024)` e
  `get_storico_bacheca(2024)` (anche con una voce di `get_curriculum()`).
- `esporta_calendario()`: compiti, promemoria e adesioni da confermare in un
  file `.ics` per Google Calendar, Outlook o il telefono.
- Note disciplinari: `is_visualizzata`, `is_annullata`, `is_visibile` e
  `pk_docente`.
- Sessione salvabile: con `file_sessione="sessione.json"` il token viene
  salvato e riusato agli avvii successivi, senza password. In alternativa
  `esporta_sessione()` e il parametro `sessione=`.
- Rinnovo del token con il refresh token: quando scade non serve più il
  login completo con la password.
- Comando da terminale: `didupwrapper voti`, `medie`, `assenze`, `orario`,
  `compiti`, `promemoria`, `bacheca`, `note`, `pagella`, `calendario`,
  `scuola`, anche con `--json`.
- Poller per tutti i figli (`tutti_i_profili=True`, con
  `EventoPoller.profilo`) e per il client sincrono (`DashboardPollerSync`).

### Corretto
- Più chiamate in parallelo (es. `asyncio.gather`) fatte prima del login o
  con il token scaduto rifacevano il login ognuna per conto suo. Ora ne
  parte uno solo.
- Pagella degli anni chiusi: lo scrutinio finale manda l'esito come oggetto
  e non come testo, e la lettura falliva. Ora `esito` è il testo e il
  dettaglio è in `esito_anno`.

### Manutenzione
- Test anche su Python 3.14, Dependabot per le dipendenze, `.gitattributes`
  per i fine riga.

## [0.5.1] - 2026-12-13

### Aggiunto
- `get_dati_scuola()`: nome, codice meccanografico, email, PEC, telefono e
  dirigente della scuola.
- `get_tasse()`: tasse e contributi dell'alunno.
- Sezione «Cerco tester» nel README.

## [0.5.0] - 2026-12-13

### Corretto
- `media_per_materia()` contava come zero le annotazioni senza voto ("G",
  "AM"): ora le esclude come fa Argo.
- Il poller poteva perdere voti uguali nello stesso giorno: ora riconosce
  ogni elemento dalla sua `pk`.
- Una callback del poller in errore bloccava le altre.
- Messaggi d'errore leggibili anche quando il server risponde con una
  pagina HTML.

### Aggiunto
- Poller: controllo leggero delle novità prima di riscaricare la dashboard,
  `on_nuovi_compiti`, stato esportabile con `esporta_stato()`, attesa
  crescente dopo errori consecutivi.

## [0.4.0] - 2026-12-11

### Aggiunto
- Orario del giorno, pagella (voti di scrutinio), storico della bacheca,
  curriculum, anagrafica e `controlla_novita()`.
- Colloqui con i docenti in sola lettura (`get_ricevimenti()`), grazie alla
  pull request #7.

## [0.3.0] - 2026-11-29

### Cambiato
- Il login usa l'API di didUP Famiglia Web (issue #6).

### Aggiunto
- Download degli allegati della bacheca (issue #5).

### Corretto
- Timeout ed errori di connessione non mandano più in crash.

## [0.2.1] - 2026-11-10

### Corretto
- Login: cookie gestiti come un browser e pagina di consenso OAuth che
  risponde 200 (issue #3).
- Note disciplinari: aggiunto il testo della nota (issue #4).

## [0.2.0] - 2026-10-27

### Aggiunto
- Account genitore con più figli (`get_profili()`, `seleziona_profilo()`).
- CI con GitHub Actions e pubblicazione automatica su PyPI.
- Test per il login OAuth/PKCE, il poller e la versione.

[Non ancora pubblicato]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.5.1...HEAD
[0.5.1]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/Rocciadura/didupAPI-wrapper/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Rocciadura/didupAPI-wrapper/releases/tag/v0.2.0
