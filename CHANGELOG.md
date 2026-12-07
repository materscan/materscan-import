# Versioni

## 0.6.6 – 07/12/2026
- Script Dynamo: porte e finestre agganciate al muro lo bucano da sole e il buco le segue quando le sposti; il foro fisso si aggiunge solo se Revit non le aggancia. Rilanciato su un progetto fatto con la 0.6.4, toglie i fori doppi.

## 0.6.5 – 07/12/2026
- Compatibilità con NumPy 2 (le versioni future di Blender): il calcolo dei muri per Revit non usa più `np.cross` su vettori 2D.
- Versioni pubblicate in automatico su GitHub (Releases) e sul sito.

## 0.6.4 – 07/12/2026
- Script Dynamo: dopo ogni porta o finestra controlla che il muro sia stato bucato (volume del muro); se la famiglia non lo buca aggiunge un foro rettangolare con le misure rilevate e lo scrive nel resoconto.

## 0.6.3 – 07/12/2026
- Pannello più chiaro: "Margine" diventa "Spazio attorno al modello"; il riquadro Sezioni verticali dice che A-A e B-B sono già fatte in automatico e che le tue le sostituiscono.

## 0.6.2 – 07/12/2026
- "Esporta pacchetto per Revit…" chiede la cartella dove salvare e ricorda l'ultima usata.

## 0.6.1 – 07/12/2026
- Pacchetto per Revit senza nuvola di punti (Revit la legge solo tramite ReCap); i DXF portano la fetta di nuvola sul layer MS_NUVOLA per il controllo.

## 0.6.0 – 07/12/2026
- Muri, porte, finestre, solai e locali **veri e modificabili in Revit**: nel pacchetto la cartella `Dynamo/` con il modello in JSON e lo script `MaterScan_in_Revit.dyn` (Dynamo Player, Revit 2022–2027, IronPython 2.7 / CPython3 / PythonNet3).
- Muri ripuliti per Revit: assi agganciati agli angoli e ai giunti a T, pezzi di raccordo tolti, pezzi spezzati da RoomPlan riuniti.

## 0.5.2 – 07/12/2026
- "Esporta pacchetto per Revit": una cartella `<rilievo>_Revit` con IFC, DXF, scheda del rilievo e LEGGIMI con le istruzioni, più lo zip da condividere.

## 0.5.1 – 07/12/2026
- Export IFC2x3 per Revit corretto ("Entity with name '' not found in schema 'IFC2X3'"): la geometria solo IFC4 di Bonsai viene convertita prima della migrazione.

## 0.5.0 – 07/12/2026
- **Sezioni verticali scelte da te**, dritte o spezzate, con empty nella vista 3D (Aggiungi sezione, Scalino, Punto, Inverti verso, Profondità). Nel DXF le spezzate sono complete e sviluppate lungo la traccia; in Bonsai il primo tratto. Senza sezioni restano A-A e B-B automatiche.

## 0.4.1 – 06/12/2026
- "Crea tavole": una tavola per vista con cartiglio, scala standard e disegno centrato.

## 0.4.0 – 06/12/2026
- DXF in m/cm/mm, file singoli e unito, tracce di sezione, linee nascoste rimosse, 4 prospetti.

## 0.3.0 – 06/12/2026
- "Esporta IFC per Revit" (IFC2x3 CV2.0 o IFC4, georeferenza leggibile da Revit).

## 0.2.0 – 06/12/2026
- Muri Bonsai con strati e giunti; pannello MaterScan con "Crea viste" ed "Esporta DXF".

## 0.1.1 – 06/12/2026
- Prima versione pubblica: import del pacchetto `.materscan` in un modello IFC con Bonsai.
