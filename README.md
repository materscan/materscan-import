# Importa MaterScan – add-on per Blender

Add-on per Blender 4.2+ che importa un rilievo **MaterScan** (pacchetto `.materscan` esportato dall'iPhone con RoomPlan attivo) e costruisce con **Bonsai** un modello IFC: muri, solai, porte, finestre, locali e arredi, riallineati sulla nuvola di punti LiDAR.

- Sito e guida: https://materscan.com/blender
- Download diretto dell'ultima versione: https://materscan.com/download/materscan_import.zip
- Repository e versioni: https://github.com/materscan/materscan-import (vedi [CHANGELOG.md](CHANGELOG.md) e Releases)
- Contatti: info@materscan.com

## Requisiti
- Blender 4.2 o successivo
- Bonsai (Edit › Preferences › Get Extensions › cerca "Bonsai" › Install)

## Installazione
Edit › Preferences › Get Extensions › ▾ in alto a destra › **Install from Disk…** e scegli `materscan_import.zip` (non scompattarlo).

## Uso
1. File › Import › MaterScan (.materscan)
2. Vista 3D › barra laterale (N) › scheda **MaterScan**: Crea viste, Crea tavole, Sezioni verticali, Esporta DXF, Esporta IFC per Revit, Muri da controllare.

### Sezioni verticali (dalla 0.5.0)
- **Aggiungi sezione**: un empty a freccia "Sezione A" al cursore 3D (al centro del modello se il cursore è nell'origine). La freccia è il verso di vista: G per spostarla, R Z per ruotarla, ⇄ per invertire il verso.
- **Scalino** / **Punto**: spezza la traccia con empty figli ("Sezione A.1", "A.2"…), da spostare con G. I tratti paralleli al verso di vista (entro 15°) sono gradini e non tagliano. Gli estremi arrivano sempre fino al bordo del modello.
- **Profondità**: quanto guarda oltre il taglio (0 = tutto il modello).
- Senza sezioni restano le A-A e B-B automatiche. Esporta DXF fa le sezioni spezzate complete (tratto per tratto, sviluppate lungo la traccia) e le tracce in pianta. Crea viste in Bonsai fa solo il primo tratto, perché Bonsai taglia con un solo piano.
- Test: `python3 -m unittest discover -s tests -v` (serve solo numpy).

## Struttura
- `materscan_import/` – sorgente dell'add-on (cartella dell'estensione: `blender_manifest.toml`, `__init__.py`, `panel.py`, `sections_ui.py`, `core/`, `dynamo/`)
- `tests/` – test (solo numpy): `python3 -m unittest discover -s tests -v`
- `tools/build_release.py` – crea in `dist/` lo zip, `index.json` per Blender e le note di versione

## Nuova versione (automatica)
1. Aggiorna `version` in `blender_manifest.toml` e `bl_info` in `__init__.py`, e aggiungi la voce in `CHANGELOG.md`.
2. Commit e push su `main`.
3. GitHub Actions fa girare i test e, se la versione è nuova, crea il tag `vX.Y.Z` e la release con `materscan_import-X.Y.Z.zip`, `materscan_import.zip` e `index.json`.
4. Il sito punta all'ultima release: download, `blender/index.json` (aggiornamenti dentro Blender) e numero di versione si aggiornano da soli.

### Pacchetto per Revit (dalla 0.6.0)
"Esporta pacchetto per Revit" crea `<rilievo>_Revit/` (IFC, Dynamo/, DXF/ con le fette di nuvola su MS_NUVOLA, scheda, LEGGIMI; niente nuvola completa: Revit vuole ReCap) e lo zip. In `Dynamo/` c'è `MaterScan_in_Revit.dyn`: da Gestisci › Dynamo Player ricrea muri, porte, finestre, solai e locali come elementi Revit veri e modificabili (Revit 2022–2027, non LT), leggendo `<rilievo>_modello_revit.json`. Lo script (`dynamo/materscan_revit.py`) gira su IronPython 2.7, CPython3 e PythonNet3; test con un'API Revit simulata: `python3 -m unittest tests/test_dynamo_script.py`.

## Limiti
Add-on sperimentale. RoomPlan non misura lo spessore dei muri (si imposta all'import, predefinito 30 cm); le scansioni unite non portano ancora i dati RoomPlan; l'export per Revit non è ancora stato provato in Revit.

## Licenza
GPL-3.0-or-later, come richiesto per le estensioni di Blender.

## Sito materscan.com
La cartella `site/` è il sito. A ogni modifica su `main` il workflow "Sito materscan.com" lo pubblica sul progetto Cloudflare Pages `materscan` (segreti del repository: `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`). Versione, peso e storico dell'add-on le pagine li leggono dall'ultima release di GitHub, e `site/_redirects` manda i download e `blender/index.json` all'ultima release: per una nuova versione dell'add-on il sito non va ripubblicato.
