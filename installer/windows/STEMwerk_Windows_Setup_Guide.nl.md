# STEMwerk Windows Setup-handleiding

Deze handleiding hoort bij de Windows-installer van STEMwerk 2.4.0.0.

## Wat de installer probeert te doen

Als de setup zonder fouten is voltooid, heeft de Windows-installer:

- de STEMwerk REAPER-scripts geinstalleerd
- de STEMwerk-runtime voorbereid onder `%LOCALAPPDATA%\STEMwerk`
- de Python-omgeving van STEMwerk aangemaakt of bijgewerkt
- FFmpeg en de kernpakketten van de runtime gecontroleerd
- meegeleverde Kit Split-runtime en offline modelpayloads geinstalleerd wanneer die in deze installer zitten

Als er tijdens de setup een fout is opgetreden, of als STEMwerk Setup in REAPER een probleem meldt, is het mogelijk dat niet elk van deze stappen daadwerkelijk is voltooid. Controleer `%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log` voordat je ervan uitgaat dat het bovenstaande gelukt is.

De Windows-installer blijft de aanbevolen route voor een eerste installatie en voor herstel op Windows.

Werk je een oudere installatie bij, voer dan de nieuwe installer er gewoon overheen uit. De-installeer niet eerst: de installer werkt de scripts en de runtime ter plekke bij en houdt je modellen.

## Installertypen

- `online installer`: kleinere installer; die kan runtime- of modelassets downloaden wanneer dat nodig is
- `bundled installer`: bevat Python en FFmpeg. Dit is geen offline installer: de setup downloadt de Python-pakketten en de modellen nog steeds, dus er is een internetverbinding nodig
- `offline-bundled ... allmodels installer`: bevat de meegeleverde runtimepayloads die nodig zijn voor een volledig offline installatie voor de doel-backend

## Offline allmodels-varianten

Als je een offline allmodels-installer hebt gedownload, geeft de bestandsnaam de meegeleverde backend aan:

- `offline-bundled-cpu-allmodels`: CPU Kit Split-runtime en offline modellen
- `offline-bundled-nvidia-gpu-allmodels`: NVIDIA/CUDA Kit Split-runtime en offline modellen
- `offline-bundled-amd-gpu-allmodels`: DirectML Kit Split-runtime en offline modellen

Deze installers zijn bedoeld om volledig offline te kunnen afronden met alleen de meegeleverde wheels en payloads voor hun doel-runtime.

## Wat je nu doet

1. Kies `Open REAPER` op de laatste pagina van Setup. STEMwerk voegt zijn acties toe, vraagt één keer of je een werkbalk wilt en controleert de installatie. Staat REAPER er nog niet, dan heet de knop `REAPER downloaden`.
2. Als de `STEMwerk`-acties al zichtbaar zijn, voer dan `STEMwerk: Setup` uit als je de runtime wilt controleren.
3. Het onderdelenscherm controleert de installatie bij het openen; met `Vernieuwen` controleer je opnieuw.
4. Start `Stemwerk: Main` vanuit het Actions-menu voor normaal gebruik.
5. Als `STEMwerk`-acties ontbreken, open dan `Actions -> Show action list -> ReaScript: Add...`.
6. Voorkeurshelper voor eenmalige registratie:
   `C:\Users\<Username>\AppData\Roaming\REAPER\Scripts\STEMwerk-reaper\STEMwerk_Setup_Toolbar.lua`
7. Die helper registreert de normale STEMwerk-acties in REAPER. Als je alleen de acties nodig hebt, kies dan `Nu niet` bij de vraag over de werkbalk.

## Onderdelen

De installer richt de onderdelen in die je selecteert. Voer hem op elk moment opnieuw uit om er een toe te voegen, te herstellen of te verwijderen.

| Onderdeel | Wat je krijgt | Modelbestanden |
| --- | --- | --- |
| Stem Split | Fast, Quality en 6-Stem | de installer downloadt ze |
| Kit Split | Direct Kit en Kit Split | de installer downloadt ze |
| Vocals HQ | zang en instrumentaal, ViperX-model | de installer downloadt ze |
| Vocals De-Reverb | droge zang, zanggalm en instrumentaal | de installer downloadt ze |

De installer downloadt de modellen voor Vocals HQ en Vocals De-Reverb alleen als je die onderdelen kiest, en toont bron en grootte voordat je bevestigt. Ze komen van het project Ultimate Vocal Remover op GitHub (`TRvlvr/model_repo` en `TRvlvr/application_data`): ongeveer 0,6 GB voor Vocals HQ en 0,7 GB voor beide, omdat ze het ViperX-model delen. Elk bestand wordt op grootte en SHA-256 gecontroleerd voordat het wordt gebruikt. STEMwerk downloadt nooit een model tijdens het verwerken. De modellen zijn van ViperX en FoxJoy; voor de modelbestanden is geen licentie opgegeven.

Is de bron niet bereikbaar, of download je liever niet, zet de bestanden dan in een map en kies die op de pagina `Verwerking en modelopslag`; ze worden vanuit die map gekopieerd. Gebruik precies deze namen. Beide onderdelen hebben de eerste twee bestanden nodig, Vocals De-Reverb ook het derde:

- `model_bs_roformer_ep_317_sdr_12.9755.ckpt` (639.331.213 bytes)
- `model_bs_roformer_ep_317_sdr_12.9755.yaml` (2.273 bytes)
- `Reverb_HQ_By_FoxJoy.onnx` (66.780.123 bytes)

### Grafische kaarten voor Vocals HQ en Vocals De-Reverb

- NVIDIA: een kaart met 6 GB videogeheugen of meer kan worden gebruikt, als de installer die voor deze onderdelen heeft geverifieerd. Getest op een GeForce RTX 3060 Laptop (6 GB); nog niet geprobeerd op een kaart uit de RTX 50-serie, en andere modellen zijn niet afzonderlijk getest. Een kaart met minder geheugen gebruikt de CPU.
- AMD: een Radeon RX-kaart met 12 GB eigen videogeheugen of meer kan worden gebruikt, omdat deze modellen daar ongeveer 10 GB nodig hebben. Alleen getest op een Radeon RX 9070. STEMwerk vergelijkt het eerste blok met de CPU; verschilt dat, dan stopt het en wordt er niets geimporteerd. Kies dan `CPU`.
- Elke andere grafische kaart gebruikt de CPU; dat is veel trager: tot een uur voor drie minuten muziek.
- Op een Radeon 780M staan ze als niet beschikbaar, omdat DirectML bij deze modellen crasht. `Auto` gebruikt dan de CPU. De andere workflows kunnen de 780M wel gebruiken.

## Setup en herstel

Op Windows worden installatie, update en herstel afgehandeld door de STEMwerk-installer, niet door `STEMwerk: Setup` binnen REAPER. `STEMwerk: Setup` toont hetzelfde onderdelenscherm als op Linux en macOS: welke onderdelen geinstalleerd en geverifieerd zijn, per runtime. Het installeert niets. Op dat scherm:

- `Vernieuwen` controleert de installatie opnieuw
- `Supportbundel opslaan` verzamelt diagnosegegevens
- `Wijzigen of repareren…` opent de STEMwerk-installer die bewaard is in `%LOCALAPPDATA%\STEMwerk\installer`, of anders de downloadpagina

Als het scherm een probleem meldt, voer dan dezelfde STEMwerk-installer (online of bundled) opnieuw uit die je eerder gebruikte; die herstelt de runtime ter plekke. Voer de installer ook opnieuw uit als de geinstalleerde scriptpayload ontbreekt of beschadigd is, of als je meegeleverde payloads opnieuw wilt installeren.

De-installeren verwijdert STEMwerk-runtime-data en geinstalleerde STEMwerk REAPER-scripts. Er wordt gevraagd of ook de gedownloade modellen in `%LOCALAPPDATA%\STEMwerk\models` weg mogen; standaard is Nee. Je projecten, REAPER-instellingen en een eigen modelmap blijven behouden.

## Wanneer er iets ontbreekt

1. Controleer eerst of deze scriptmap bestaat:
   `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`
2. Als die map bestaat maar er geen `STEMwerk`-acties zichtbaar zijn, heeft REAPER de scripts nog niet geregistreerd.
3. Open in REAPER `Actions -> Show action list -> ReaScript: Add...`.
4. Voorkeurshelper voor eenmalige registratie:
   `STEMwerk_Setup_Toolbar.lua`
5. Als je de helper niet wilt gebruiken, laad dan alleen:
   `STEMwerk-SETUP.lua`, `STEMwerk.lua`, `STEMwerk_Drum_Kit_Split.lua`, `STEMwerk_Direct_Kit.lua`, `STEMwerk_Vocals_HQ.lua`, `STEMwerk_De-Reverb.lua`, `STEMwerk_Explode_Takes.lua`
6. Laad niet zomaar elk `.lua`-bestand in deze map.
7. Laad geen bestanden uit `_internal\`.
8. `STEMwerk_AI_Separate.lua` is alleen een compatibiliteitswrapper voor oudere installs en is niet nodig bij een verse installatie.
9. Voer na registratie `STEMwerk: Setup` uit en bekijk het onderdelenscherm. Meldt dat een probleem, voer dan de STEMwerk-installer opnieuw uit om de runtime te herstellen.
10. Gebruik `Supportbundel opslaan` als je hulp vraagt.

## Oude STEMwerk-vermeldingen in de actielijst

Eerdere installaties en testkopieen kunnen meerdere `STEMwerk`-vermeldingen in de actielijst van REAPER achterlaten. Ze lijken op elkaar maar starten andere bestanden. De huidige scripts staan in `%APPDATA%\REAPER\Scripts\STEMwerk-reaper`. Verwijder de vermeldingen die ergens anders naar wijzen; de installer past je actielijst niet aan.

## Support bundles

Support bundles worden opgeslagen in:

`%APPDATA%\REAPER\STEMwerk-support-bundles\`

Elke save maakt allebei aan:

- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS\`
- `STEMwerk-support-bundle-YYYYMMDD-HHMMSS.zip`

Voeg het `.zip`-bestand toe wanneer je support vraagt.

Een support bundle bevat waar beschikbaar:

- bootstrap/runtime-logs
- state/capabilities-bestanden
- recente run-logs/artifacts
- `support_bundle_timings.txt`
- `processing_summary.txt`

Support bundles sluiten audio-, model-, wheel-, binary- en runtimepayloadbestanden bewust uit.

## Parallel vs Sequential (Multi-track)

STEMwerk kan multi-track-jobs parallel verwerken wanneer Parallel aan staat en de gekozen backend/jobindeling dat ondersteunt.

Voor stabiliteit kan het terugvallen op Sequential, afhankelijk van backend, apparaatkeuze, jobindeling, tijdselectie/item-isolatie, of wanneer er maar een job in de wachtrij staat.

Het voortgangsvenster toont de actieve modus en de fallbackreden wanneer zo'n fallback gebeurt.

## Open de setup-log

Bootstrap/setup-log:

`%LOCALAPPDATA%\STEMwerk\logs\bootstrap.log`

Gebruik de Setup-knoppen om logs of runtime-mappen direct te openen.

## Welke scripts je normaal gebruikt

Normaal gebruik:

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
- `Stemwerk: Explode Takes (In Place)` voor geselecteerde multi-take-items

Support en herstel:

- `STEMwerk: Save Support Bundle`

Optioneel gemak:

- `STEMwerk_Setup_Toolbar.lua`

Compatibiliteitswrapper:

- `STEMwerk_AI_Separate.lua` blijft bestaan zodat oudere REAPER-action bindings niet breken, maar nieuwe installs moeten `STEMwerk.lua` gebruiken.
