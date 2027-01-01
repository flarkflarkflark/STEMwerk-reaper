# STEMwerk Windows-Setup-Anleitung

Diese Anleitung gilt fuer den Windows-Installer von STEMwerk 2.4.0.0.

## Was der Installer versucht zu tun

Wenn das Setup ohne Fehler abgeschlossen wurde, hat der Windows-Installer:

- die STEMwerk REAPER-Skripte installiert
- die STEMwerk-Runtime unter `%LOCALAPPDATA%\STEMwerk` vorbereitet
- die von STEMwerk verwendete Python-Umgebung erstellt oder aktualisiert
- FFmpeg und die zentralen Runtime-Pakete geprueft
- gebuendelte Drum-Kit-Runtime- und Offline-Modell-Payloads installiert, wenn sie in diesem Installer enthalten sind

Wenn beim Setup ein Fehler aufgetreten ist, oder der Bildschirm von `STEMwerk: Setup` ein Problem meldet, ist moeglicherweise nicht jeder dieser Schritte tatsaechlich abgeschlossen worden. Pruefe `%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log`, bevor du davon ausgehst, dass alles oben Genannte erfolgreich war.

Der Windows-Installer bleibt der empfohlene Weg fuer Erstinstallation und Reparatur unter Windows.

Um eine aeltere Installation zu aktualisieren, fuehre den neuen Installer einfach darueber aus. Deinstalliere nicht zuerst: Der Installer aktualisiert Skripte und Runtime an Ort und Stelle und behaelt deine Modelle.

## Installer-Typen

- `Online-Installer`: kleinerer Installer; er kann bei Bedarf Runtime- oder Modell-Assets herunterladen
- `gebuendelter Installer`: enthaelt Python und FFmpeg. Er ist kein Offline-Installer: das Setup laedt die Python-Pakete und die Modelle weiterhin herunter und braucht dafuer eine Internetverbindung
- `offline-bundled ... allmodels Installer`: enthaelt die gebuendelten Runtime-Payloads, die fuer eine vollstaendig offline abschliessbare Installation fuer das Ziel-Backend noetig sind

## Offline-allmodels-Varianten

Wenn du einen Offline-allmodels-Installer heruntergeladen hast, zeigt der Dateiname das gebuendelte Backend an:

- `offline-bundled-cpu-allmodels`: CPU-Drum-Kit-Runtime und Offline-Modelle
- `offline-bundled-nvidia-gpu-allmodels`: NVIDIA/CUDA-Drum-Kit-Runtime und Offline-Modelle
- `offline-bundled-amd-gpu-allmodels`: DirectML-Drum-Kit-Runtime und Offline-Modelle

Diese Installer sollen die Einrichtung fuer ihre Ziel-Runtime vollstaendig offline nur aus den gebuendelten Wheels und Payloads abschliessen koennen.

## Naechste Schritte

1. Waehle auf der letzten Seite von Setup `REAPER öffnen`. STEMwerk fuegt seine Aktionen hinzu, fragt einmal nach einer Werkzeugleiste und prueft die Installation. Ist REAPER noch nicht installiert, heisst die Schaltflaeche `REAPER herunterladen`.
2. Wenn die `STEMwerk`-Aktionen bereits sichtbar sind, fuehre `STEMwerk: Setup` aus, wenn du die Runtime pruefen willst.
3. Der Komponentenbildschirm prueft die Installation beim Oeffnen; mit `Aktualisieren` pruefst du erneut.
4. Starte `Stemwerk: Main` aus dem Actions-Menue fuer die normale Nutzung.
5. Wenn `STEMwerk`-Aktionen fehlen, oeffne `Actions -> Show action list -> ReaScript: Add...`.
6. Bevorzugter Helfer fuer die einmalige Registrierung:
   `C:\Users\<Username>\AppData\Roaming\REAPER\Scripts\STEMwerk-reaper\STEMwerk_Setup_Toolbar.lua`
7. Dieser Helfer registriert die normalen STEMwerk-Aktionen in REAPER. Wenn du nur die Aktionen brauchst, waehle bei der Frage zur Werkzeugleiste `Nicht jetzt`.

## Komponenten

Der Installer richtet die ausgewaehlten Komponenten ein. Fuehre ihn jederzeit erneut aus, um eine hinzuzufuegen, zu reparieren oder zu entfernen.

| Komponente | Was du bekommst | Modelldateien |
| --- | --- | --- |
| Stem Split | Fast, Quality und 6-Stem | laedt der Installer herunter |
| Kit Split | Direct Kit und Kit Split | laedt der Installer herunter |
| Vocals HQ | Gesang und Instrumental, ViperX-Modell | laedt der Installer herunter |
| Vocals De-Reverb | trockener Gesang, Gesangshall und Instrumental | laedt der Installer herunter |

Der Installer laedt die Modelle fuer Vocals HQ und Vocals De-Reverb nur, wenn du diese Komponenten auswaehlst, und zeigt Quelle und Groesse vor der Bestaetigung. Sie stammen vom Projekt Ultimate Vocal Remover auf GitHub (`TRvlvr/model_repo` und `TRvlvr/application_data`): etwa 0,6 GB fuer Vocals HQ und 0,7 GB fuer beide, weil sie das ViperX-Modell teilen. Jede Datei wird vor der Verwendung auf Groesse und SHA-256 geprueft. STEMwerk laedt nie waehrend der Verarbeitung ein Modell. Die Modelle stammen von ViperX und FoxJoy; fuer die Modelldateien ist keine Lizenz angegeben.

Ist die Quelle nicht erreichbar oder moechtest du nicht herunterladen, lege die Dateien in einen Ordner und waehle ihn auf der Seite `Verarbeitung und Modellspeicher`; sie werden von dort kopiert. Verwende genau diese Namen. Beide Komponenten brauchen die ersten zwei Dateien, Vocals De-Reverb auch die dritte:

- `model_bs_roformer_ep_317_sdr_12.9755.ckpt` (639.331.213 bytes)
- `model_bs_roformer_ep_317_sdr_12.9755.yaml` (2.273 bytes)
- `Reverb_HQ_By_FoxJoy.onnx` (66.780.123 bytes)

### Grafikkarten fuer Vocals HQ und Vocals De-Reverb

- NVIDIA: Eine Karte mit mindestens 6 GB Grafikspeicher kann genutzt werden, wenn der Installer sie fuer diese Komponenten geprueft hat. Getestet auf einer GeForce RTX 3060 Laptop (6 GB); noch nicht auf einer Karte der RTX-50-Serie ausprobiert, und andere Modelle sind nicht einzeln getestet. Eine Karte mit weniger Speicher nutzt die CPU.
- AMD: Eine Radeon-RX-Karte mit mindestens 12 GB eigenem Grafikspeicher kann genutzt werden, weil diese Modelle dort etwa 10 GB brauchen. Nur auf einer Radeon RX 9070 getestet. STEMwerk vergleicht den ersten Block mit der CPU; weicht er ab, bricht es ab und importiert nichts. Waehle dann `CPU`.
- Jede andere Grafikkarte nutzt die CPU; das ist deutlich langsamer: bis zu einer Stunde fuer drei Minuten Musik.
- Auf einer Radeon 780M werden sie als nicht verfuegbar angezeigt, weil DirectML bei diesen Modellen abstuerzt. `Auto` nutzt dann die CPU. Die anderen Workflows koennen die 780M weiter verwenden.

## Setup und Reparatur

Unter Windows werden Installation, Update und Reparatur vom STEMwerk-Installer erledigt, nicht von `STEMwerk: Setup` innerhalb von REAPER. `STEMwerk: Setup` zeigt denselben Komponentenbildschirm wie unter Linux und macOS: welche Komponenten je Laufzeit installiert und geprueft sind. Er installiert nichts. Auf diesem Bildschirm:

- `Aktualisieren` prueft die Installation erneut
- `Support-Paket speichern` sammelt Diagnosedaten
- `Ändern oder reparieren…` oeffnet den STEMwerk-Installer, der unter `%LOCALAPPDATA%\STEMwerk\installer` aufbewahrt wird, sonst die Downloadseite

Meldet der Bildschirm ein Problem, fuehre denselben STEMwerk-Installer (online oder bundled) erneut aus, den du zuvor verwendet hast; er repariert die Runtime an Ort und Stelle. Fuehre den Installer auch dann erneut aus, wenn die installierte Skript-Payload fehlt oder beschaedigt ist, oder wenn du gebuendelte Payloads erneut installieren willst.

Die Deinstallation entfernt STEMwerk-Runtime-Daten und installierte STEMwerk-REAPER-Skripte. Sie fragt, ob auch die heruntergeladenen Modelle in `%LOCALAPPDATA%\STEMwerk\models` geloescht werden sollen; Vorgabe ist Nein. Projekte, REAPER-Einstellungen und ein eigener Modellordner bleiben erhalten.

## Wenn etwas fehlt

1. Pruefe zuerst, ob dieser Skript-Ordner existiert:
   `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`
2. Wenn der Ordner existiert, aber keine `STEMwerk`-Aktionen erscheinen, hat REAPER die Skripte noch nicht registriert.
3. Oeffne in REAPER `Actions -> Show action list -> ReaScript: Add...`.
4. Bevorzugter Helfer fuer die einmalige Registrierung:
   `STEMwerk_Setup_Toolbar.lua`
5. Wenn du den Helfer nicht verwenden willst, lade nur:
   `STEMwerk-SETUP.lua`, `STEMwerk.lua`, `STEMwerk_Drum_Kit_Split.lua`, `STEMwerk_Direct_Kit.lua`, `STEMwerk_Vocals_HQ.lua`, `STEMwerk_De-Reverb.lua`, `STEMwerk_Explode_Takes.lua`
6. Lade nicht einfach jede `.lua`-Datei in diesem Ordner.
7. Lade keine Dateien unter `_internal\`.
8. `STEMwerk_AI_Separate.lua` ist nur ein Kompatibilitaets-Wrapper fuer aeltere Installationen und wird bei einer frischen Installation nicht benoetigt.
9. Fuehre nach der Registrierung `STEMwerk: Setup` aus und sieh dir den Komponentenbildschirm an. Meldet er ein Problem, fuehre den STEMwerk-Installer erneut aus, um die Runtime zu reparieren.
10. Nutze `Support-Paket speichern`, wenn du Hilfe anforderst.

## Alte STEMwerk-Eintraege in der Aktionsliste

Fruehere Installationen und Testkopien koennen mehrere `STEMwerk`-Eintraege in der REAPER-Aktionsliste hinterlassen. Sie sehen gleich aus, starten aber andere Dateien. Die aktuellen Skripte liegen in `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`. Entferne die Eintraege, die woanders hinzeigen; der Installer aendert deine Aktionsliste nicht.

## Support Bundles

Support Bundles werden hier gespeichert:

`%APPDATA%\REAPER\STEMwerk-support-bundles\`

Jeder Speichervorgang erzeugt beides:

- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS\`
- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS.zip`

Fuege die `.zip`-Datei bei, wenn du Support kontaktierst.

Ein Support Bundle enthaelt, soweit verfuegbar:

- Bootstrap-/Runtime-Logs
- State-/Capabilities-Dateien
- aktuelle Run-Logs/Artefakte
- `support_bundle_timings.txt`
- `processing_summary.txt`

Support Bundles schliessen Audio-, Modell-, Wheel-, Binary- und Runtime-Payload-Dateien bewusst aus.

## Parallel vs Sequential (Multi-track)

STEMwerk kann Multi-Track-Jobs parallel verarbeiten, wenn Parallel aktiviert ist und das gewaehlte Backend/Job-Layout das unterstuetzt.

Zur Stabilitaet kann es auf Sequential zurueckfallen, je nach Backend, Geraetewahl, Job-Layout, Time Selection/Item-Isolation oder wenn nur ein Job in der Warteschlange steht.

Das Fortschrittsfenster zeigt den aktiven Modus und den Fallback-Grund an.

## Setup-Log oeffnen

Bootstrap-/Setup-Log:

`%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log`

Nutze die Setup-Aktionsknopfe, um Logs oder Runtime-Ordner direkt zu oeffnen.

## Welche Skripte du normal nutzt

Normale Nutzung:

- `STEMwerk: Setup`
- `Stemwerk: Main`
- `Stemwerk: Karaoke`
- `Stemwerk: Vocals Only`
- `Stemwerk: Drums Only`
- `Stemwerk: Bass Only`
- `Stemwerk: All Stems`
- `Stemwerk: Kit Split`
- `Stemwerk: Direct Kit`
- `Stemwerk: Vocals HQ`
- `Stemwerk: Vocals De-Reverb`
- `Stemwerk: Explode Takes (In Place)` fuer ausgewaehlte Multi-Take-Items

Support und Reparatur:

- `STEMwerk: Save Support Bundle`

Optionaler Komfort:

- `STEMwerk_Setup_Toolbar.lua`

Kompatibilitaets-Wrapper:

- `STEMwerk_AI_Separate.lua` bleibt erhalten, damit aeltere REAPER-Action-Bindings nicht brechen, aber neue Installationen sollten `STEMwerk.lua` verwenden.
