# Importa MaterScan – add-on per Blender

Add-on per Blender 4.2+ che importa un rilievo **MaterScan** (pacchetto `.materscan` esportato dall'iPhone con RoomPlan attivo) e costruisce con **Bonsai** un modello IFC: muri, solai, porte, finestre, locali e arredi, riallineati sulla nuvola di punti LiDAR.

- Sito e guida: https://materscan.com/blender
- Download diretto dell'ultima versione: https://materscan.com/download/materscan_import.zip
- Repository: https://github.com/materscan/materscan-import
- Contatti: info@materscan.com

## Requisiti
- Blender 4.2 o successivo
- Bonsai (Edit › Preferences › Get Extensions › cerca "Bonsai" › Install)

## Installazione
Edit › Preferences › Get Extensions › ▾ in alto a destra › **Install from Disk…** e scegli `materscan_import.zip` (non scompattarlo).

## Uso
1. File › Import › MaterScan (.materscan)
2. Vista 3D › barra laterale (N) › scheda **MaterScan**: Crea viste, Crea tavole, Esporta DXF, Esporta IFC per Revit, Muri da controllare.

## Struttura
- `materscan_import/` – sorgente dell'add-on (cartella dell'estensione: `blender_manifest.toml`, `__init__.py`, `panel.py`, `core/`)
- `dist/materscan_import-<versione>.zip` – pacchetto pronto da installare

Per una nuova versione: aggiorna `version` in `blender_manifest.toml` e in `bl_info`, crea lo zip con il contenuto della cartella `materscan_import/` alla radice, caricalo sul sito come `materscan_import.zip` e aggiorna `blender/index.json`.

## Limiti
Add-on sperimentale. RoomPlan non misura lo spessore dei muri (si imposta all'import, predefinito 30 cm); le scansioni unite non portano ancora i dati RoomPlan; l'export per Revit non è ancora stato provato in Revit.

## Licenza
GPL-3.0-or-later, come richiesto per le estensioni di Blender.
