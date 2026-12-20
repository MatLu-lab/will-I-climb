#!/usr/bin/env bash
# Dati delle stazioni sul branch "dati", senza storia: ogni salvataggio sostituisce l'unico commit del branch,
# così il repository non cresce a ogni aggiornamento orario.
#
#   scripts/dati.sh prendi                         copia in data/ i dati attuali del branch (se esiste)
#   scripts/dati.sh salva "messaggio" PERCORSI...  pubblica sul branch i PERCORSI indicati (file, cartelle o glob),
#                                                  lasciando com'è tutto il resto del branch
#
# Più workflow possono salvare insieme: ognuno parte dall'ultima versione del branch e aggiunge solo i propri
# file; se un altro ha salvato nel frattempo, il push viene rifiutato (--force-with-lease) e si riprova.
set -euo pipefail
BR=dati

# sha dell'ultima versione del branch (vuoto se il branch non esiste ancora); i dati restano in FETCH_HEAD
remote_sha() {
  if [ -z "$(git ls-remote origin "refs/heads/$BR")" ]; then return 0; fi
  git fetch -q --depth=1 origin "refs/heads/$BR"
  git rev-parse FETCH_HEAD
}

case "${1:-}" in
prendi)
  sha=$(remote_sha)
  if [ -z "$sha" ]; then
    echo "Branch $BR non ancora creato: uso i dati presenti in data/"
    exit 0
  fi
  git archive "$sha" data | tar -x
  echo "Dati presi da $BR ($sha)"
  ;;
salva)
  msg=$2
  shift 2
  git config user.name "github-actions[bot]"
  git config user.email "41898599+github-actions[bot]@users.noreply.github.com"
  export GIT_INDEX_FILE
  GIT_INDEX_FILE=$(mktemp -u)
  for i in 1 2 3 4 5 6; do
    sha=$(remote_sha)
    rm -f "$GIT_INDEX_FILE"
    if [ -n "$sha" ]; then
      git read-tree "$sha"
      # :(glob) = "*" non attraversa le cartelle (data/ar*.json non prende data/archive/...)
      git add -f -A -- "${@/#/:(glob)}"
    else
      git read-tree --empty
      git add -f -A -- data  # primo salvataggio: tutti i dati presenti
    fi
    tree=$(git write-tree)
    if [ -n "$sha" ] && [ "$tree" = "$(git rev-parse "$sha^{tree}")" ]; then
      echo "Nessun dato cambiato"
      exit 0
    fi
    commit=$(git commit-tree "$tree" -m "$msg")
    if git push -q --force-with-lease="refs/heads/$BR:$sha" origin "$commit:refs/heads/$BR"; then
      echo "Dati salvati su $BR ($commit)"
      exit 0
    fi
    sleep $((5 * i))
  done
  echo "Salvataggio non riuscito" >&2
  exit 1
  ;;
*)
  echo "uso: $0 prendi | salva MESSAGGIO PERCORSI..." >&2
  exit 2
  ;;
esac
