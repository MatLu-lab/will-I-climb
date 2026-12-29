# Will I Climb? (raccolta dati)

Raccoglie la pioggia misurata dalle stazioni meteo pubbliche per [williclimb.com](https://williclimb.com/).

- `scripts/`: scaricano i dati delle reti nazionali (Spagna e Francia con chiave: secret `AEMET_API_KEY` e `METEOFRANCE_API_KEY`).
- `data/`: totali per stazione, aggiornati ogni ora, e archivio giornaliero in `data/archive/`.
- `index.html`: rimanda dal vecchio indirizzo a williclimb.com.

Il sito legge `data/` da GitHub Pages: non rendere privato questo repository e non disattivare Pages.
