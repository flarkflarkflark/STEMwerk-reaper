// Interactive component management. The wizard only collects choices; Component
// Setup (run by STEMwerk_Installer_Windows.ps1) performs and verifies every
// change, so model lists, sizes and readiness rules are not repeated here.
// Silent installs: /REAPERDIR= /STEMCOMPONENTS= /BACKEND= /MODELDIR= /IMPORTDIR=

// Identifies this Setup build. Only the installer script of the same build is
// asked whether anything would change: an older one would ignore -PlanOnly and
// run a full installation.
#define SetupBuildStamp GetDateTimeString('yyyymmddhhnnss', '', '')

var
  ReaperDirPage: TInputDirWizardPage;
  ComponentPage: TWizardPage;
  ComponentList: TNewCheckListBox;
  ComponentInfo: TNewStaticText;
  OptionsPage: TWizardPage;
  BackendAutoRadio: TNewRadioButton;
  BackendCpuRadio: TNewRadioButton;
  ModelDirEdit: TNewEdit;
  ImportDirEdit: TNewEdit;
  ModelDirButton: TNewButton;
  ImportDirButton: TNewButton;
  ReverifyCheck: TNewCheckBox;
  CheckingPage: TOutputProgressWizardPage;
  // Set when a repeat run would not change anything; Ready then offers Close.
  NothingToChange: Boolean;
  CloseWithoutConfirm: Boolean;
  // Comma-delimited with leading and trailing commas; empty for a new installation.
  InstalledComponents: string;

function ComponentId(Index: Integer): string;
begin
  case Index of
    0: Result := 'normal_stems';
    1: Result := 'drum_separation';
    2: Result := 'vocals_hq';
  else
    Result := 'vocal_dereverb';
  end;
end;

function ReadTextFile(const Path: string): string;
var
  Raw: AnsiString;
begin
  Result := '';
  if LoadStringFromFile(Path, Raw) then
    Result := DecodeText(Raw);
  Result := Trim(Result);
end;

function ReadInstallerResult(const Key: string): string;
var
  Lines: TStringList;
  Prefix: string;
  i: Integer;
begin
  Result := '';
  Lines := TStringList.Create;
  try
    Lines.Text := ReadTextFile(GetRuntimeBasePath + '\state\installer_result.env');
    Prefix := Key + '=';
    for i := 0 to Lines.Count - 1 do
      if Copy(Lines[i], 1, Length(Prefix)) = Prefix then
        Result := Trim(Copy(Lines[i], Length(Prefix) + 1, MaxInt));
  finally
    Lines.Free;
  end;
end;

function FailedComponentsText: string;
var
  Rest, Entry, Id: string;
  P: Integer;
begin
  Result := '';
  Rest := ReadInstallerResult('COMPONENTS_FAILED');
  while Rest <> '' do
  begin
    P := Pos(',', Rest);
    if P = 0 then
      P := Length(Rest) + 1;
    Entry := Copy(Rest, 1, P - 1);
    Delete(Rest, 1, P);
    P := Pos(':', Entry);
    if P > 0 then
    begin
      Id := Copy(Entry, 1, P - 1);
      if Result <> '' then
        Result := Result + ', ';
      // The cause has its own sentence; the reason codes stay in the log.
      Result := Result + ComponentCopy(Id);
    end;
  end;
end;

function FailedImportNames: string;
var
  Entry: string;
  P, i: Integer;
begin
  Result := '';
  Entry := ReadInstallerResult('COMPONENTS_FAILED');
  P := Pos(':', Entry);
  if P = 0 then
    Exit;
  Entry := Copy(Entry, 1, P - 1);
  for i := 0 to 3 do
    if ComponentId(i) = Entry then
      Result := ComponentImportFiles(Entry);
  while (Result <> '') and (Result[Length(Result)] = '|') do
    Delete(Result, Length(Result), 1);
  if Result = '' then
    Exit;
  StringChangeEx(Result, '|', ', ', True);
  Result := #13#10 + LText('Files you can place in a folder of your own: ',
    'Bestanden die je zelf in een eigen map kunt zetten: ',
    'Dateien, die du selbst in einen Ordner legen kannst: ') + Result;
end;

// The first failed component decides; otherwise the reason of the whole setup.
function FailureCode: string;
var
  P: Integer;
begin
  Result := ReadInstallerResult('COMPONENTS_FAILED');
  P := Pos(',', Result);
  if P > 0 then
    Result := Copy(Result, 1, P - 1);
  P := Pos(':', Result);
  if P > 0 then
    Result := Copy(Result, P + 1, MaxInt)
  else
    Result := ReadInstallerResult('STATUS_REASON');
end;

function FailureCauseText: string;
var
  Code: string;
begin
  Code := FailureCode;
  if Code = 'model_download_offline' then
    Result := LText('The model files are not here yet and downloading is switched off.',
      'De modelbestanden ontbreken nog en downloaden staat uit.',
      'Die Modelldateien fehlen noch und das Herunterladen ist ausgeschaltet.')
  else if Code = 'model_source_unavailable' then
    Result := LText('The download source of a model could not be reached; check your internet connection and run Setup again.',
      'De downloadbron van een model was niet bereikbaar; controleer je internetverbinding en start Setup opnieuw.',
      'Die Downloadquelle eines Modells war nicht erreichbar; prüfe die Internetverbindung und starte Setup erneut.')
  else if Code = 'model_certificate_invalid' then
    Result := LText('A model could not be downloaded because the security certificate of the download server could not be checked. Check the date and time of this computer and let Windows Update finish, or ask your network administrator. Then run Setup again.',
      'Een model kon niet worden gedownload omdat het beveiligingscertificaat van de downloadserver niet kon worden gecontroleerd. Controleer de datum en tijd van deze computer en laat Windows Update afronden, of vraag je netwerkbeheerder. Start daarna Setup opnieuw.',
      'Ein Modell konnte nicht heruntergeladen werden, weil das Sicherheitszertifikat des Download-Servers nicht geprüft werden konnte. Prüfe Datum und Uhrzeit dieses Computers und lass Windows Update fertig werden, oder frage deinen Netzwerkadministrator. Starte danach Setup erneut.')
  else if Code = 'model_download_invalid' then
    Result := LText('A downloaded model file did not have the expected size and checksum, so it was not used.',
      'Een gedownload modelbestand had niet de verwachte grootte en controlesom en is daarom niet gebruikt.',
      'Eine geladene Modelldatei hatte nicht die erwartete Größe und Prüfsumme und wurde nicht verwendet.')
  else if Code = 'local_source_invalid' then
    Result := LText('A model file in your folder is not the expected file.',
      'Een modelbestand in jouw map is niet het verwachte bestand.',
      'Eine Modelldatei in deinem Ordner ist nicht die erwartete Datei.')
  else if Code = 'insufficient_space' then
    Result := LText('There is not enough free disk space for the selected components.',
      'Er is niet genoeg vrije schijfruimte voor de gekozen onderdelen.',
      'Für die gewählten Komponenten ist nicht genug Speicherplatz frei.')
  else if Code = 'io_error' then
    Result := LText('A model file could not be written; check the model folder and the free disk space.',
      'Een modelbestand kon niet worden geschreven; controleer de modelmap en de vrije schijfruimte.',
      'Eine Modelldatei konnte nicht geschrieben werden; prüfe den Modellordner und den freien Speicherplatz.')
  else if (Code = 'operation_in_progress') then
    Result := LText('Another STEMwerk setup is still running.',
      'Er draait nog een andere STEMwerk-setup.',
      'Eine andere STEMwerk-Einrichtung läuft noch.')
  else if Code = 'python_missing' then
    Result := LText('Python could not be found or installed.',
      'Python kon niet worden gevonden of geïnstalleerd.',
      'Python konnte weder gefunden noch installiert werden.')
  else if Code = 'setup_interrupted' then
    Result := LText('Setup stopped before it had finished.',
      'Setup is gestopt voordat die klaar was.',
      'Setup wurde beendet, bevor es fertig war.')
  else if Code = 'process_start_failed' then
    Result := LText('Windows could not start one of the setup steps; see the log.',
      'Windows kon een van de installatiestappen niet starten; zie het logbestand.',
      'Windows konnte einen der Installationsschritte nicht starten; siehe die Protokolldatei.')
  else if (Code = 'missing_bootstrap') or (Code = 'missing_component_setup') then
    Result := LText('Installer files are missing; download the installer again.',
      'Er ontbreken installerbestanden; download de installer opnieuw.',
      'Installationsdateien fehlen; lade den Installer erneut herunter.')
  else if (Pos('component_', Code) = 1) or (Pos('runtime_', Code) = 1) or (Code = 'verify_failed') then
    Result := LText('The installed Python packages did not pass verification.',
      'De geïnstalleerde Python-pakketten kwamen niet door de controle.',
      'Die installierten Python-Pakete haben die Prüfung nicht bestanden.')
  else
    Result := LText('The setup log names the cause.',
      'Het setup-log noemt de oorzaak.',
      'Das Setup-Log nennt die Ursache.');
  if (Code = 'model_source_unavailable') or (Code = 'model_certificate_invalid') or (Code = 'model_download_offline') or (Code = 'local_source_invalid') then
    Result := Result + FailedImportNames;
end;

function ReadInstalledComponents: string;
var
  Text, Block: string;
  P, i: Integer;
begin
  Result := '';
  Text := ReadTextFile(GetRuntimeBasePath + '\state\components.json');
  P := Pos('"selected"', Text);
  if P > 0 then
  begin
    Block := Copy(Text, P, Length(Text));
    Block := Copy(Block, 1, Pos(']', Block));
    for i := 0 to 3 do
      if Pos('"' + ComponentId(i) + '"', Block) > 0 then
        Result := Result + ',' + ComponentId(i);
  end
  // A 2.3.x installation has no component state; keep what it can already run.
  else if FileExists(GetRuntimeBasePath + '\.venv\Scripts\python.exe') then
  begin
    Result := ',normal_stems';
    if FileExists(GetRuntimeBasePath + '\.venv-drumsep-directml\Scripts\python.exe') or
       FileExists(GetRuntimeBasePath + '\.venv-drumsep-cuda\Scripts\python.exe') or
       FileExists(GetRuntimeBasePath + '\.venv-drumsep\Scripts\python.exe') then
      Result := Result + ',drum_separation';
  end;
  // The component state names normal_stems from the start. It is not installed while the
  // runtime is missing, or when the last run could not finish it.
  if (not FileExists(GetRuntimeBasePath + '\.venv\Scripts\python.exe')) or
     (Pos('normal_stems:', ReadTextFile(GetRuntimeBasePath + '\state\installer_result.env')) > 0) then
    StringChangeEx(Result, ',normal_stems', '', True);
  if Result <> '' then
    Result := Result + ',';
end;

function IsReaperResourceDir(const Dir: string): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + 'reaper.ini') or FileExists(AddBackslash(Dir) + 'reaper.exe');
end;

function DefaultReaperDir: string;
var
  AppDir: string;
begin
  Result := ExpandConstant('{param:REAPERDIR|}');
  if Result <> '' then
    Exit;
  // A previous installation inside <resource>\Scripts wins over the default profile.
  AppDir := RemoveBackslashUnlessRoot(WizardDirValue);
  if (CompareText(ExtractFileName(ExtractFileDir(AppDir)), 'Scripts') = 0) and
     IsReaperResourceDir(ExtractFileDir(ExtractFileDir(AppDir))) then
    Result := ExtractFileDir(ExtractFileDir(AppDir))
  else
    Result := ExpandConstant('{userappdata}\REAPER');
end;

function ChosenComponents: string;
var
  i: Integer;
begin
  Result := '';
  for i := 0 to 3 do
    if ComponentList.Checked[i] then
    begin
      if Result <> '' then
        Result := Result + ',';
      Result := Result + ComponentId(i);
    end;
end;

function ChosenBackend: string;
begin
  if BackendCpuRadio.Checked then
    Result := 'cpu'
  else
    Result := 'auto';
end;

function ChosenModelDir: string;
begin
  Result := RemoveBackslashUnlessRoot(Trim(ModelDirEdit.Text));
  if Result = '' then
    Result := GetRuntimeBasePath + '\models';
end;

function ChosenImportDir: string;
begin
  Result := RemoveBackslashUnlessRoot(Trim(ImportDirEdit.Text));
end;

function SelectionChanged: Boolean;
var
  i: Integer;
begin
  Result := InstalledComponents = '';
  for i := 0 to 3 do
    if ComponentList.Checked[i] <> (Pos(',' + ComponentId(i) + ',', InstalledComponents) > 0) then
      Result := True;
end;

// Extra room on the runtime drive for optional components that are not installed
// yet, on top of MinimumFreeSpaceMB (which covers Normal Stem Separation). The
// figures are measured installed sizes: the DrumSep environment and model, and
// the vocal models that Vocals HQ and Vocal De-Reverb share.
function AddedComponentsMB: Cardinal;
begin
  Result := 0;
  if ComponentList.Checked[1] and (Pos(',' + ComponentId(1) + ',', InstalledComponents) = 0) then
    Result := Result + 2560;
  if (ComponentList.Checked[2] or ComponentList.Checked[3]) and
     (Pos(',' + ComponentId(2) + ',', InstalledComponents) = 0) and
     (Pos(',' + ComponentId(3) + ',', InstalledComponents) = 0) then
    Result := Result + 768;
end;

// Takes the next "a|b|c|" entry off Rest.
function NextEntry(var Rest: string; const Separator: string): string;
var
  P: Integer;
begin
  P := Pos(Separator, Rest);
  if P = 0 then
    P := Length(Rest) + 1;
  Result := Copy(Rest, 1, P - 1);
  Delete(Rest, 1, P);
end;

function FileHasSize(const Path: string; Size: Int64): Boolean;
var
  Actual: Integer;
begin
  Result := FileSize(Path, Actual) and (Actual = Size);
end;

// Some builds carry model files inside the installer itself.
function FileIsBundled(const Name: string): Boolean;
begin
  Result := Pos('|' + Name + '|', '{#BundledModelFiles}') > 0;
end;

// What Setup still has to fetch, and what it can copy from the user's folder. A file that
// two components share counts once, and a file already in the model folder is reused.
// Setup itself checks every file in full; this is the figure shown before confirming.
procedure PlannedModelTransfers(var Download, Imported: Int64; var Sources: string);
var
  i: Integer;
  Rest, Entry, Name, Source, Listed: string;
  Size: Int64;
begin
  Download := 0;
  Imported := 0;
  Sources := '';
  Listed := '|';
  for i := 0 to 3 do
    if ComponentList.Checked[i] then
    begin
      Rest := ComponentFiles(ComponentId(i));
      while Rest <> '' do
      begin
        Entry := NextEntry(Rest, '|');
        Name := NextEntry(Entry, '/');
        Size := StrToInt64Def(NextEntry(Entry, '/'), 0);
        Source := Entry;
        if (Pos('|' + Name + '|', Listed) = 0) and
           not FileHasSize(AddBackslash(ChosenModelDir) + Name, Size) then
        begin
          Listed := Listed + Name + '|';
          if (ChosenImportDir <> '') and (Pos(Name + '|', ComponentImportFiles(ComponentId(i))) > 0) and
             FileExists(AddBackslash(ChosenImportDir) + Name) then
            Imported := Imported + Size
          else if not FileIsBundled(Name) then
          begin
            Download := Download + Size;
            if Pos(Source, Sources) = 0 then
            begin
              if Sources <> '' then
                Sources := Sources + ', ';
              Sources := Sources + Source;
            end;
          end;
        end;
      end;
    end;
end;

// Vocals HQ and De-Reverb share the ViperX model; what is installed is on disk.
function RemainingDownloadBytes(const Id: string): Int64;
begin
  Result := ComponentDownloadBytes(Id);
  if (Id = 'vocal_dereverb') and (Pos(',vocals_hq,', InstalledComponents) > 0) then
    Result := Result - ComponentDownloadBytes('vocals_hq')
  else if (Id = 'vocals_hq') and (Pos(',vocal_dereverb,', InstalledComponents) > 0) then
    Result := 0;
end;

function ComponentSizeText(const Id: string): string;
begin
  Result := '';
  if RemainingDownloadBytes(Id) > 0 then
    Result := FormatApproxInstalledSize(RemainingDownloadBytes(Id)) + ' ' +
      LText('download', 'download', 'Download');
  if Pos(',' + Id + ',', InstalledComponents) > 0 then
    Result := LText('installed', 'geïnstalleerd', 'installiert');
end;

procedure ComponentListClick(Sender: TObject);
var
  Id: string;
begin
  if ComponentList.ItemIndex < 0 then
    Exit;
  Id := ComponentId(ComponentList.ItemIndex);
  ComponentInfo.Caption := ComponentCopy(Id + '_description');
  if ComponentImportFiles(Id) <> '' then
  begin
    ComponentInfo.Caption := ComponentInfo.Caption + #13#10 + #13#10 +
      LText('Model files are downloaded from github.com/TRvlvr, or copied from a folder you choose on the next page.',
        'Modelbestanden worden gedownload van github.com/TRvlvr, of gekopieerd uit een map die je op de volgende pagina kiest.',
        'Modelldateien werden von github.com/TRvlvr geladen oder aus einem Ordner kopiert, den du auf der nächsten Seite wählst.') + #13#10;
    if Id = 'vocals_hq' then
      ComponentInfo.Caption := ComponentInfo.Caption +
        LText('Model by ViperX (Ultimate Vocal Remover project); no licence stated.',
          'Model van ViperX (project Ultimate Vocal Remover); geen licentie opgegeven.',
          'Modell von ViperX (Projekt Ultimate Vocal Remover); keine Lizenz angegeben.')
    else
      ComponentInfo.Caption := ComponentInfo.Caption +
        LText('Models by ViperX and FoxJoy (Ultimate Vocal Remover project); no licence stated. The ViperX model is shared with Vocals HQ.',
          'Modellen van ViperX en FoxJoy (project Ultimate Vocal Remover); geen licentie opgegeven. Het ViperX-model wordt gedeeld met Vocals HQ.',
          'Modelle von ViperX und FoxJoy (Projekt Ultimate Vocal Remover); keine Lizenz angegeben. Das ViperX-Modell wird mit Vocals HQ geteilt.');
  end;
end;

procedure BrowseModelDirClick(Sender: TObject);
var
  Dir: string;
begin
  Dir := ModelDirEdit.Text;
  if BrowseForFolder(LText('Select the model folder', 'Kies de modelmap', 'Modellordner auswählen'), Dir, True) then
    ModelDirEdit.Text := Dir;
end;

procedure BrowseImportDirClick(Sender: TObject);
var
  Dir: string;
begin
  Dir := ImportDirEdit.Text;
  if BrowseForFolder(LText('Select the folder with the model files', 'Kies de map met modelbestanden', 'Ordner mit den Modelldateien auswählen'), Dir, False) then
    ImportDirEdit.Text := Dir;
end;

function CreatePageText(Page: TWizardPage; const ACaption: string; ATop, AHeight: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.SetBounds(0, ATop, Page.SurfaceWidth, AHeight);
  Result.Caption := ACaption;
end;

function CreateFolderEdit(Page: TWizardPage; const AValue: string; ATop: Integer): TNewEdit;
begin
  Result := TNewEdit.Create(Page);
  Result.Parent := Page.Surface;
  Result.SetBounds(0, ATop, Page.SurfaceWidth - ScaleX(88), Result.Height);
  Result.Text := AValue;
end;

function CreateBrowseButton(Page: TWizardPage; Edit: TNewEdit): TNewButton;
begin
  Result := TNewButton.Create(Page);
  Result.Parent := Page.Surface;
  Result.SetBounds(Page.SurfaceWidth - ScaleX(80), Edit.Top, ScaleX(80), Edit.Height);
  Result.Caption := LText('Browse...', 'Bladeren...', 'Durchsuchen...');
end;

procedure CreateComponentPages;
var
  i: Integer;
  Requested, Retry, Value: string;
  Checked: Boolean;
begin
  InstalledComponents := ReadInstalledComponents;

  ReaperDirPage := CreateInputDirPage(wpLicense,
    LText('REAPER resource folder', 'REAPER-resourcemap', 'REAPER-Ressourcenordner'),
    LText('Where should the STEMwerk scripts be installed?', 'Waar moeten de STEMwerk-scripts komen?', 'Wohin sollen die STEMwerk-Skripte installiert werden?'),
    LText('Select the folder that contains reaper.ini. For a portable REAPER this is the folder with reaper.exe. In REAPER: Options > Show REAPER resource path.',
      'Kies de map met reaper.ini. Bij een portable REAPER is dat de map met reaper.exe. In REAPER: Options > Show REAPER resource path.',
      'Wähle den Ordner mit reaper.ini. Bei portablem REAPER ist das der Ordner mit reaper.exe. In REAPER: Options > Show REAPER resource path.'),
    False, '');
  ReaperDirPage.Add('');
  ReaperDirPage.Values[0] := DefaultReaperDir;

  ComponentPage := CreateCustomPage(wpSelectTasks, ComponentCopy('title'),
    LText('Choose what to install. Run Setup again at any time to add or remove components.',
      'Kies wat je wilt installeren. Voer Setup opnieuw uit om onderdelen toe te voegen of te verwijderen.',
      'Wähle die Komponenten. Setup kann jederzeit erneut ausgeführt werden.'));
  ComponentList := TNewCheckListBox.Create(ComponentPage);
  ComponentList.Parent := ComponentPage.Surface;
  ComponentList.SetBounds(0, 0, ComponentPage.SurfaceWidth, ScaleY(100));
  ComponentList.MinItemHeight := ScaleY(22);

  // Preselect the installed components, plus any that failed on the last run.
  Requested := Lowercase(ExpandConstant('{param:STEMCOMPONENTS|}'));
  if Requested <> '' then
    Requested := ',' + Requested + ',';
  Retry := ReadInstallerResult('COMPONENTS_FAILED');
  for i := 0 to 3 do
  begin
    if Requested <> '' then
      Checked := Pos(',' + ComponentId(i) + ',', Requested) > 0
    else
      Checked := (Pos(',' + ComponentId(i) + ',', InstalledComponents) > 0) or
        (Pos(ComponentId(i) + ':', Retry) > 0);
    ComponentList.AddCheckBox(ComponentCopy(ComponentId(i)), ComponentSizeText(ComponentId(i)), 0,
      Checked or (i = 0), i > 0, False, False, nil);
  end;

  ComponentInfo := CreatePageText(ComponentPage, '', ScaleY(108), ComponentPage.SurfaceHeight - ScaleY(108));
  ComponentList.OnClick := @ComponentListClick;
  ComponentList.ItemIndex := 0;
  ComponentListClick(ComponentList);

  OptionsPage := CreateCustomPage(ComponentPage.ID,
    LText('Processing and model storage', 'Verwerking en modelopslag', 'Verarbeitung und Modellspeicher'), '');
  CreatePageText(OptionsPage, LText('Processing device', 'Verwerkingsapparaat', 'Verarbeitungsgerät'), 0, ScaleY(17));

  BackendAutoRadio := TNewRadioButton.Create(OptionsPage);
  BackendAutoRadio.Parent := OptionsPage.Surface;
  BackendAutoRadio.SetBounds(0, ScaleY(18), OptionsPage.SurfaceWidth, ScaleY(17));
  BackendAutoRadio.Caption := LText('Automatic (recommended): use the supported graphics card',
    'Automatisch (aanbevolen): gebruik de ondersteunde grafische kaart',
    'Automatisch (empfohlen): unterstützte Grafikkarte verwenden');
  BackendCpuRadio := TNewRadioButton.Create(OptionsPage);
  BackendCpuRadio.Parent := OptionsPage.Surface;
  BackendCpuRadio.SetBounds(0, ScaleY(37), OptionsPage.SurfaceWidth, ScaleY(17));
  BackendCpuRadio.Caption := LText('CPU only', 'Alleen CPU', 'Nur CPU');
  Value := Lowercase(ExpandConstant('{param:BACKEND|}'));
  if Value = '' then
    Value := GetPreviousData('StemBackend', 'auto');
  BackendCpuRadio.Checked := Value = 'cpu';
  BackendAutoRadio.Checked := Value <> 'cpu';

  CreatePageText(OptionsPage, LText('Model folder', 'Modelmap', 'Modellordner'), ScaleY(66), ScaleY(17));
  Value := ExpandConstant('{param:MODELDIR|}');
  if Value = '' then
    Value := ReadTextFile(GetRuntimeBasePath + '\state\model_dir.txt');
  if Value = '' then
    Value := GetRuntimeBasePath + '\models';
  ModelDirEdit := CreateFolderEdit(OptionsPage, Value, ScaleY(84));
  ModelDirButton := CreateBrowseButton(OptionsPage, ModelDirEdit);
  ModelDirButton.OnClick := @BrowseModelDirClick;

  CreatePageText(OptionsPage,
    LText('Optional: a folder with Vocals HQ or De-Reverb files you already downloaded. Leave empty to download them.',
      'Optioneel: een map met bestanden voor Vocals HQ of Zanggalm verwijderen die je al hebt. Leeg laten om ze te downloaden.',
      'Optional: Ordner mit bereits geladenen Dateien für Vocals HQ oder Gesangsenthallung. Leer lassen, um sie zu laden.'), ScaleY(120), ScaleY(32));
  Value := ExpandConstant('{param:IMPORTDIR|}');
  if Value = '' then
    Value := GetPreviousData('StemImportDir', '');
  ImportDirEdit := CreateFolderEdit(OptionsPage, Value, ScaleY(154));
  ImportDirButton := CreateBrowseButton(OptionsPage, ImportDirEdit);
  ImportDirButton.OnClick := @BrowseImportDirClick;
  // The exact names a folder of one's own must use.
  CreatePageText(OptionsPage, 'model_bs_roformer_ep_317_sdr_12.9755.ckpt, model_bs_roformer_ep_317_sdr_12.9755.yaml, Reverb_HQ_By_FoxJoy.onnx',
    ScaleY(176), ScaleY(28)).Font.Size := 7;

  ReverifyCheck := TNewCheckBox.Create(OptionsPage);
  ReverifyCheck.Parent := OptionsPage.Surface;
  ReverifyCheck.SetBounds(0, ScaleY(208), OptionsPage.SurfaceWidth, ScaleY(17));
  ReverifyCheck.Caption := LText('Reinstall and verify even if nothing has changed',
    'Ook zonder wijzigingen opnieuw installeren en controleren',
    'Auch ohne Änderungen neu installieren und prüfen');
  ReverifyCheck.Visible := InstalledComponents <> '';

  CheckingPage := CreateOutputProgressPage(
    LText('Checking the installation', 'Installatie controleren', 'Installation wird geprüft'),
    LText('Nothing is changed by this check.', 'Deze controle wijzigt niets.', 'Diese Prüfung ändert nichts.'));
end;

// A trailing backslash would otherwise escape the closing quote.
function QuotedPathArgument(const Path: string): string;
begin
  Result := Path;
  if (Result <> '') and (Result[Length(Result)] = '\') then
    Result := Result + '\';
  Result := '"' + Result + '"';
end;

function ComponentScriptArgs: string;
begin
  Result := ' -Components "' + ChosenComponents + '" -Backend ' + ChosenBackend +
    ' -ModelDir ' + QuotedPathArgument(ChosenModelDir);
  if ChosenImportDir <> '' then
    Result := Result + ' -ImportDir ' + QuotedPathArgument(ChosenImportDir);
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'StemBackend', ChosenBackend);
  SetPreviousData(PreviousDataKey, 'StemImportDir', ChosenImportDir);
  SetPreviousData(PreviousDataKey, 'StemBuild', '{#SetupBuildStamp}');
end;

// This build is installed and every choice equals what it was installed with.
function ChoicesUnchanged: Boolean;
var
  App, ModelDir: string;
begin
  Result := False;
  if WizardSilent or ReverifyCheck.Checked or WizardIsTaskSelected('cleanup_runtime') then
    Exit;
  if (InstalledComponents = '') or SelectionChanged then
    Exit;
  if GetPreviousData('StemBuild', '') <> '{#SetupBuildStamp}' then
    Exit;
  if (ChosenBackend <> GetPreviousData('StemBackend', '')) or
     (CompareText(ChosenImportDir, GetPreviousData('StemImportDir', '')) <> 0) then
    Exit;
  ModelDir := ReadTextFile(GetRuntimeBasePath + '\state\model_dir.txt');
  if ModelDir = '' then
    ModelDir := GetRuntimeBasePath + '\models';
  if CompareText(ChosenModelDir, RemoveBackslashUnlessRoot(ModelDir)) <> 0 then
    Exit;
  App := ExpandConstant('{app}');
  Result := FileExists(App + '\STEMwerk.lua') and FileExists(App + '\VERSION') and
    FileExists(App + '\STEMwerk_Installer_Windows.ps1') and
    FileExists(App + '\_internal\stemwerk_component_setup.py');
end;

function InstalledPlanIsEmpty: Boolean;
var
  Code: Integer;
  Params: string;
begin
  Params := '-ExecutionPolicy Bypass -NoProfile -File ' +
    QuotedPathArgument(ExpandConstant('{app}\STEMwerk_Installer_Windows.ps1')) +
    ' -PlanOnly -PlanOutput ' + QuotedPathArgument(ExpandConstant('{tmp}\plan_check.jsonl')) +
    ComponentScriptArgs;
  CheckingPage.SetText(LText('Verifying models and runtime...', 'Modellen en runtime controleren...',
    'Modelle und Runtime werden geprüft...'), '');
  CheckingPage.SetProgress(0, 0);
  CheckingPage.Show;
  try
    Result := Exec('powershell.exe', Params, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  finally
    CheckingPage.Hide;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir: string;
begin
  Result := True;
  if CurPageID = ReaperDirPage.ID then
  begin
    Dir := RemoveBackslashUnlessRoot(Trim(ReaperDirPage.Values[0]));
    if ExtractFileDrive(Dir) = '' then
      Result := False
    else if not IsReaperResourceDir(Dir) then
      Result := SuppressibleMsgBox(
        LText('No reaper.ini or reaper.exe was found in this folder. Install the STEMwerk scripts there anyway?',
          'In deze map staat geen reaper.ini of reaper.exe. De STEMwerk-scripts daar toch installeren?',
          'In diesem Ordner liegt weder reaper.ini noch reaper.exe. Die STEMwerk-Skripte trotzdem dort installieren?'),
        mbConfirmation, MB_YESNO, IDYES) = IDYES;
    // An explicit /DIR= stays authoritative.
    if Result and (ExpandConstant('{param:DIR|}') = '') then
      WizardForm.DirEdit.Text := AddBackslash(Dir) + 'Scripts\STEMwerk-reaper';
  end
  else if CurPageID = OptionsPage.ID then
  begin
    if ExtractFileDrive(ChosenModelDir) = '' then
    begin
      SuppressibleMsgBox(LText('Enter a full path for the model folder.', 'Geef een volledig pad voor de modelmap.', 'Gib einen vollständigen Pfad für den Modellordner an.'), mbError, MB_OK, IDOK);
      Result := False;
    end;
    NothingToChange := Result and ChoicesUnchanged;
    if NothingToChange then
      NothingToChange := InstalledPlanIsEmpty;
  end
  else if (CurPageID = wpReady) and NothingToChange then
  begin
    // Leave without running the installation: nothing on this computer changes.
    CloseWithoutConfirm := True;
    Result := False;
    WizardForm.Close;
  end;
end;

procedure InstallCancelClick(Sender: TObject); forward;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if CloseWithoutConfirm then
    Confirm := False;
  // While the installation script runs, the title bar's X asks the same
  // question as Cancel. Setup's own "Exit Setup?" would stop halfway.
  if (CurPageID = wpInstalling) and CancelHooked then
  begin
    Cancel := False;
    InstallCancelClick(WizardForm.CancelButton);
  end;
end;

function ComponentReadyMemo(const NewLine: string): string;
var
  i: Integer;
  Installed: Boolean;
  Line, Sources: string;
  Download, Imported: Int64;
begin
  Result := ComponentCopy('title') + ':';
  for i := 0 to 3 do
  begin
    Installed := Pos(',' + ComponentId(i) + ',', InstalledComponents) > 0;
    Line := '';
    if ComponentList.Checked[i] and Installed and NothingToChange then
      Line := LText('installed', 'geïnstalleerd', 'installiert')
    else if ComponentList.Checked[i] and Installed then
      Line := LText('keep and verify', 'behouden en controleren', 'behalten und prüfen')
    else if ComponentList.Checked[i] then
      Line := LText('install', 'installeren', 'installieren')
    else if Installed then
      Line := LText('remove', 'verwijderen', 'entfernen');
    if Line <> '' then
      Result := Result + NewLine + '    ' + ComponentCopy(ComponentId(i)) + ': ' + Line;
  end;
  Line := ChosenBackend;
  if Line = 'auto' then
    Line := LText('automatic', 'automatisch', 'automatisch')
  else if Line = 'cpu' then
    Line := 'CPU';
  Result := Result + NewLine + NewLine +
    LText('Processing device: ', 'Verwerkingsapparaat: ', 'Verarbeitungsgerät: ') + Line + NewLine +
    LText('Model folder: ', 'Modelmap: ', 'Modellordner: ') + ChosenModelDir;
  if ChosenImportDir <> '' then
    Result := Result + NewLine +
      LText('Your model folder: ', 'Jouw modelmap: ', 'Dein Modellordner: ') + ChosenImportDir;
  if not NothingToChange then
  begin
    PlannedModelTransfers(Download, Imported, Sources);
    if Download > 0 then
      Result := Result + NewLine + NewLine +
        LText('Model download: ', 'Modellen downloaden: ', 'Modell-Download: ') + FormatApproxInstalledSize(Download) +
        LText(' from ', ' van ', ' von ') + Sources;
    if Imported > 0 then
      Result := Result + NewLine +
        LText('Copied from your folder: ', 'Gekopieerd uit je map: ', 'Aus deinem Ordner kopiert: ') + FormatApproxInstalledSize(Imported);
    // Only worth saying while the shared model is part of this download.
    if (Download >= ComponentDownloadBytes('vocal_dereverb')) and
       ComponentList.Checked[2] and ComponentList.Checked[3] and
       (Pos(',vocals_hq,', InstalledComponents) = 0) and (Pos(',vocal_dereverb,', InstalledComponents) = 0) then
      Result := Result + NewLine +
        Format(LText('The ViperX model shared by %s and %s is counted once.',
          'Het ViperX-model dat %s en %s delen, telt één keer.',
          'Das gemeinsame ViperX-Modell von %s und %s zählt einmal.'), [
          ComponentCopy('vocals_hq'), ComponentCopy('vocal_dereverb')]);
  end;
end;
