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
  ComponentChecks: array[0..3] of TNewCheckBox;
  ComponentSizes: array[0..3] of TNewStaticText;
  ComponentTotal: TNewStaticText;
  ComponentInfo: TNewStaticText;
  // What the graphics card page shows; an empty name means the processor.
  DevicePage: TWizardPage;
  DeviceIntro, DeviceHint: TNewStaticText;
  DeviceNames, DeviceValues, DeviceNotes: array[0..3] of TNewStaticText;
  GpuKnown: Boolean;
  GpuStem, GpuKit, GpuVocals: string;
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
  // Nothing works without these files, so they are the cause and not the component.
  if (Pos('component_', Result) = 1) or (Pos('runtime_', Result) = 1) or (Result = 'verify_failed') or (Result = 'verification_failed') then
  begin
    if ReadInstallerResult('VCPP_RUNTIME_STATUS') <> '' then
      Result := 'vcpp_files';
  end;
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
  else if Code = 'vcpp_files' then
    Result := LText('Files of the Microsoft Visual C++ runtime are missing, damaged or too old on this computer, and STEMwerk could not get its own.',
      'Op deze computer ontbreken bestanden van de Microsoft Visual C++-runtime, of ze zijn beschadigd of te oud, en STEMwerk kon geen eigen exemplaren ophalen.',
      'Auf diesem Computer fehlen Dateien der Microsoft-Visual-C++-Laufzeit, oder sie sind beschädigt oder zu alt, und STEMwerk konnte keine eigenen laden.')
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
  else if (Pos('component_', Code) = 1) or (Pos('runtime_', Code) = 1) or (Code = 'verify_failed') or (Code = 'verification_failed') then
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
    if ComponentChecks[i].Checked then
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
    if ComponentChecks[i].Checked <> (Pos(',' + ComponentId(i) + ',', InstalledComponents) > 0) then
      Result := True;
end;

// Extra room on the runtime drive for optional components that are not installed
// yet, on top of MinimumFreeSpaceMB (which covers Stem Split). The
// figures are measured installed sizes: the DrumSep environment and model, and
// the vocal models that Vocals HQ and Vocals De-Reverb share.
// With NVIDIA each environment holds its own CUDA files: 7.0 GB for Stem Split and
// about the same for Kit Split, plus the packages while they are being unpacked
// (measured on 28 December 2026).
function AddedComponentsMB: Cardinal;
var
  Nvidia: Boolean;
begin
  Result := 0;
  Nvidia := (ChosenBackend <> 'cpu') and (Pos('nvidia', Lowercase(GpuStem)) > 0);
  if Nvidia and not FileExists(GetRuntimeBasePath + '\.venv\Scripts\python.exe') then
    Result := Result + 6144;
  if Nvidia and ComponentChecks[1].Checked then
  begin
    if not FileExists(GetRuntimeBasePath + '\.venv-drumsep-cuda\Scripts\python.exe') then
      Result := Result + 7680;
  end
  else if ComponentChecks[1].Checked and (Pos(',' + ComponentId(1) + ',', InstalledComponents) = 0) then
    Result := Result + 2560;
  if (ComponentChecks[2].Checked or ComponentChecks[3].Checked) and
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
    if ComponentChecks[i].Checked then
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
// Model files that need no download: already in the model folder, carried by this
// installer, or present in the user's own folder.
function PresentBytes(const Id: string): Int64;
var
  Rest, Entry, Name: string;
  Size: Int64;
begin
  Result := 0;
  Rest := ComponentFiles(Id);
  while Rest <> '' do
  begin
    Entry := NextEntry(Rest, '|');
    Name := NextEntry(Entry, '/');
    Size := StrToInt64Def(NextEntry(Entry, '/'), 0);
    if FileIsBundled(Name) or FileHasSize(AddBackslash(ChosenModelDir) + Name, Size) or
       ((ChosenImportDir <> '') and (Pos(Name + '|', ComponentImportFiles(Id)) > 0) and
        FileExists(AddBackslash(ChosenImportDir) + Name)) then
      Result := Result + Size;
  end;
end;

// Vocals HQ and De-Reverb share the ViperX model: it counts once, on the Vocals HQ row.
function RemainingDownloadBytes(const Id: string): Int64;
begin
  Result := ComponentDownloadBytes(Id) - PresentBytes(Id);
  if (Id = 'vocal_dereverb') and
     (ComponentChecks[2].Checked or (Pos(',vocals_hq,', InstalledComponents) > 0)) then
    Result := Result - ComponentDownloadBytes('vocals_hq') + PresentBytes('vocals_hq')
  else if (Id = 'vocals_hq') and (Pos(',vocal_dereverb,', InstalledComponents) > 0) then
    Result := 0;
end;

function ModelMB(const Bytes: Int64): string;
begin
  Result := IntToStr((Bytes + 524288) div 1048576) + ' MB';
end;

function ComponentSizeText(const Id: string): string;
var
  i: Integer;
  Checked: Boolean;
begin
  Checked := False;
  for i := 0 to 3 do
    if ComponentId(i) = Id then
      Checked := ComponentChecks[i].Checked;
  if Pos(',' + Id + ',', InstalledComponents) = 0 then
    Result := ModelMB(RemainingDownloadBytes(Id))
  else if Checked then
    Result := LText('installed', 'geïnstalleerd', 'installiert')
  else
    Result := LText('remove', 'verwijderen', 'entfernen');
end;

procedure UpdateComponentSizes;
var
  i: Integer;
  Download, Imported: Int64;
  Sources, Credit: string;
begin
  for i := 0 to 3 do
  begin
    ComponentSizes[i].Caption := ComponentSizeText(ComponentId(i));
    ComponentSizes[i].Left := ComponentPage.SurfaceWidth - ComponentSizes[i].Width;
  end;
  PlannedModelTransfers(Download, Imported, Sources);
  ComponentTotal.Caption := ModelMB(Download);
  ComponentTotal.Left := ComponentPage.SurfaceWidth - ComponentTotal.Width;

  Credit := '';
  if ComponentChecks[3].Checked then
    Credit := LText('Models by ViperX and FoxJoy (Ultimate Vocal Remover project); no licence stated. The ViperX model is shared with Vocals HQ.',
      'Modellen van ViperX en FoxJoy (project Ultimate Vocal Remover); geen licentie opgegeven. Het ViperX-model wordt gedeeld met Vocals HQ.',
      'Modelle von ViperX und FoxJoy (Projekt Ultimate Vocal Remover); keine Lizenz angegeben. Das ViperX-Modell wird mit Vocals HQ geteilt.')
  else if ComponentChecks[2].Checked then
    Credit := LText('Model by ViperX (Ultimate Vocal Remover project); no licence stated.',
      'Model van ViperX (project Ultimate Vocal Remover); geen licentie opgegeven.',
      'Modell von ViperX (Projekt Ultimate Vocal Remover); keine Lizenz angegeben.');
  if Credit <> '' then
    Credit := Credit + ' ' +
      LText('Model files are downloaded from github.com/TRvlvr, or copied from a folder you choose on the next page.',
        'Modelbestanden worden gedownload van github.com/TRvlvr, of gekopieerd uit een map die je op de volgende pagina kiest.',
        'Modelldateien werden von github.com/TRvlvr geladen oder aus einem Ordner kopiert, den du auf der nächsten Seite wählst.');
  ComponentInfo.Caption := Credit;
end;

procedure ComponentCheckClick(Sender: TObject);
begin
  UpdateComponentSizes;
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

procedure CreateLine(Page: TWizardPage; ATop: Integer);
var
  Line: TBevel;
begin
  Line := TBevel.Create(Page);
  Line.Parent := Page.Surface;
  Line.Shape := bsTopLine;
  Line.SetBounds(0, ATop, Page.SurfaceWidth, ScaleY(2));
end;

procedure CreateComponentRows;
var
  i, RowTop: Integer;
  Requested, Retry: string;
  Checked: Boolean;
  Explanation, TotalLabel: TNewStaticText;
begin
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
    RowTop := ScaleY(44) * i;
    CreateLine(ComponentPage, RowTop);
    ComponentChecks[i] := TNewCheckBox.Create(ComponentPage);
    ComponentChecks[i].Parent := ComponentPage.Surface;
    ComponentChecks[i].SetBounds(0, RowTop + ScaleY(5), ComponentPage.SurfaceWidth - ScaleX(90), ScaleY(18));
    ComponentChecks[i].Font.Style := [fsBold];
    ComponentChecks[i].Caption := ComponentCopy(ComponentId(i));
    ComponentChecks[i].Checked := Checked or (i = 0);
    // Stem Split is the core component and is always included.
    ComponentChecks[i].Enabled := i > 0;
    ComponentSizes[i] := TNewStaticText.Create(ComponentPage);
    ComponentSizes[i].Parent := ComponentPage.Surface;
    ComponentSizes[i].Top := RowTop + ScaleY(7);
    Explanation := CreatePageText(ComponentPage, ComponentCopy(ComponentId(i) + '_description'),
      RowTop + ScaleY(24), ScaleY(17));
    Explanation.Left := ScaleX(20);
    Explanation.Width := ComponentPage.SurfaceWidth - ScaleX(20);
  end;
  CreateLine(ComponentPage, ScaleY(176));
  TotalLabel := CreatePageText(ComponentPage,
    LText('Models to download', 'Te downloaden modellen', 'Modelle zum Herunterladen'), ScaleY(182), ScaleY(17));
  TotalLabel.Width := ComponentPage.SurfaceWidth - ScaleX(90);
  ComponentTotal := TNewStaticText.Create(ComponentPage);
  ComponentTotal.Parent := ComponentPage.Surface;
  ComponentTotal.Top := ScaleY(182);
  ComponentTotal.Font.Style := [fsBold];
  ComponentInfo := CreatePageText(ComponentPage, '', ScaleY(204), ComponentPage.SurfaceHeight - ScaleY(204));
  ComponentInfo.Font.Size := 7;
  // Only now: a click handler during creation would see half a page.
  for i := 0 to 3 do
    ComponentChecks[i].OnClick := @ComponentCheckClick;
end;

procedure CreateDevicePage;
var
  i: Integer;
begin
  DevicePage := CreateCustomPage(OptionsPage.ID,
    LText('Processing device', 'Verwerkingsapparaat', 'Verarbeitungsgerät'), '');
  DeviceIntro := CreatePageText(DevicePage, '', 0, ScaleY(34));
  for i := 0 to 3 do
  begin
    DeviceNames[i] := CreatePageText(DevicePage, '', 0, ScaleY(17));
    DeviceNames[i].Width := ScaleX(125);
    DeviceValues[i] := CreatePageText(DevicePage, '', 0, ScaleY(32));
    DeviceValues[i].Left := ScaleX(130);
    DeviceNotes[i] := CreatePageText(DevicePage, '', 0, ScaleY(32));
    DeviceNotes[i].Left := ScaleX(175);
    DeviceNotes[i].Width := DevicePage.SurfaceWidth - ScaleX(175);
  end;
  DeviceHint := CreatePageText(DevicePage, '', 0, ScaleY(48));
end;

// The rules live in STEMwerk_Detect_Gpu.ps1. It runs as a 64-bit process: a
// 32-bit one cannot read video memory sizes above 4 GB.
procedure DetectGraphicsCard;
var
  Output, Params: string;
  Lines: TStringList;
  Code, i: Integer;
begin
  GpuKnown := False;
  GpuStem := '';
  GpuKit := '';
  GpuVocals := '';
  Output := ExpandConstant('{tmp}\gpu.txt');
  DeleteFile(Output);
  ExtractTemporaryFile('STEMwerk_Detect_Gpu.ps1');
  Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{tmp}\STEMwerk_Detect_Gpu.ps1') + '" -OutFile "' + Output + '"';
#ifdef StemwerkPreview
  if ExpandConstant('{param:PREVIEWGPU|}') <> '' then
    Params := Params + ' -TestAdapters "' + ExpandConstant('{param:PREVIEWGPU|}') + '"';
#endif
  if not Exec(ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe'), Params, '',
    SW_HIDE, ewWaitUntilTerminated, Code) then
    Exit;
  Lines := TStringList.Create;
  try
    Lines.Text := ReadTextFile(Output);
    for i := 0 to Lines.Count - 1 do
    begin
      if Lines[i] = 'OK=1' then
        GpuKnown := True
      else if Pos('STEM=', Lines[i]) = 1 then
        GpuStem := Copy(Lines[i], 6, MaxInt)
      else if Pos('KIT=', Lines[i]) = 1 then
        GpuKit := Copy(Lines[i], 5, MaxInt)
      else if Pos('VOCALS=', Lines[i]) = 1 then
        GpuVocals := Copy(Lines[i], 8, MaxInt);
    end;
  finally
    Lines.Free;
  end;
end;

procedure ShowDevicePage;
var
  i, RowTop, VocalCount: Integer;
  CpuChosen, OnCpu, VocalsOnCpu: Boolean;
  Card, Names: string;
  Saved: Int64;
begin
  CpuChosen := ChosenBackend = 'cpu';
  DevicePage.Caption := LText('Processing device', 'Verwerkingsapparaat', 'Verarbeitungsgerät');
  DeviceIntro.Caption := '';
  if not CpuChosen and not GpuKnown then
    DeviceIntro.Caption := LText('Setup will find out during the installation.',
      'Setup stelt dit vast tijdens de installatie.', 'Setup findet das während der Installation heraus.')
  else if not CpuChosen and (GpuStem = '') then
  begin
    DevicePage.Caption := LText('No suitable graphics card found', 'Geen geschikte videokaart gevonden',
      'Keine geeignete Grafikkarte gefunden');
    DeviceIntro.Caption := LText('STEMwerk will use the processor (CPU). Everything works, but some parts are slow.',
      'STEMwerk gebruikt de processor (CPU). Alles werkt, maar sommige onderdelen zijn traag.',
      'STEMwerk nutzt den Prozessor (CPU). Alles funktioniert, aber einige Teile sind langsam.');
  end;
  WizardForm.PageNameLabel.Caption := DevicePage.Caption;

  RowTop := 0;
  if DeviceIntro.Caption <> '' then
    RowTop := ScaleY(40);
  VocalCount := 0;
  VocalsOnCpu := False;
  Saved := 0;
  Names := '';
  for i := 0 to 3 do
  begin
    DeviceNames[i].Visible := ComponentChecks[i].Checked and (CpuChosen or GpuKnown);
    DeviceValues[i].Visible := DeviceNames[i].Visible;
    DeviceNotes[i].Visible := False;
    if not DeviceNames[i].Visible then
      Continue;
    if i = 0 then
      Card := GpuStem
    else if i = 1 then
      Card := GpuKit
    else
      Card := GpuVocals;
    OnCpu := CpuChosen or (Card = '');
    DeviceNames[i].Caption := ComponentCopy(ComponentId(i));
    DeviceNames[i].Top := RowTop;
    DeviceValues[i].Top := RowTop;
    DeviceNotes[i].Top := RowTop;
    if OnCpu then
    begin
      DeviceValues[i].Width := ScaleX(40);
      DeviceValues[i].Caption := 'CPU';
      DeviceNotes[i].Visible := True;
      if i >= 2 then
      begin
        DeviceNotes[i].Caption := LText('Very slow: up to an hour for 3 minutes',
          'Erg traag: tot een uur voor 3 minuten', 'Sehr langsam: bis zu einer Stunde für 3 Minuten');
        ApplyBrandTextColor(DeviceNotes[i], RGBColor($FF, $B0, $50));
        VocalsOnCpu := True;
        if Pos(',' + ComponentId(i) + ',', InstalledComponents) = 0 then
        begin
          VocalCount := VocalCount + 1;
          Saved := Saved + RemainingDownloadBytes(ComponentId(i));
          if Names <> '' then
            Names := Names + LText(' and ', ' en ', ' und ');
          Names := Names + ComponentCopy(ComponentId(i));
        end;
      end
      else
        DeviceNotes[i].Caption := LText('Slower than on a graphics card', 'Trager dan op een videokaart',
          'Langsamer als auf einer Grafikkarte');
    end
    else
    begin
      DeviceValues[i].Width := DevicePage.SurfaceWidth - DeviceValues[i].Left;
      DeviceValues[i].Caption := Card;
    end;
    RowTop := RowTop + ScaleY(34);
  end;

  DeviceHint.Caption := '';
  if VocalsOnCpu and (Saved > 0) then
  begin
    if VocalCount > 1 then
      DeviceHint.Caption := Format(LText('You can go back to leave out %s. That saves a download of %s, and you can add them later.',
        'Je kunt teruggaan om %s weg te laten. Dat scheelt een download van %s, en je kunt ze later toevoegen.',
        'Du kannst zurückgehen und %s weglassen. Das spart einen Download von %s, und du kannst sie später hinzufügen.'), [Names, ModelMB(Saved)])
    else
      DeviceHint.Caption := Format(LText('You can go back to leave out %s. That saves a download of %s, and you can add it later.',
        'Je kunt teruggaan om %s weg te laten. Dat scheelt een download van %s, en je kunt het later toevoegen.',
        'Du kannst zurückgehen und %s weglassen. Das spart einen Download von %s, und du kannst es später hinzufügen.'), [Names, ModelMB(Saved)]);
  end;
  DeviceHint.Top := RowTop + ScaleY(4);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = DevicePage.ID) and (NothingToChange or WizardSilent);
end;

procedure ComponentPageShown(CurPageID: Integer);
begin
  if CurPageID = ComponentPage.ID then
    UpdateComponentSizes
  else if CurPageID = DevicePage.ID then
    ShowDevicePage;
end;

procedure CreateComponentPages;
var
  Value: string;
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

  ComponentPage := CreateCustomPage(wpSelectTasks,
    LText('What would you like to use?', 'Wat wil je gebruiken?', 'Was möchtest du nutzen?'),
    LText('You can add or remove components later by running Setup again.',
      'Je kunt later onderdelen toevoegen of verwijderen door Setup opnieuw te starten.',
      'Du kannst später Komponenten hinzufügen oder entfernen, indem du Setup erneut startest.'));
  CreateComponentRows;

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
      'Optioneel: een map met bestanden voor Vocals HQ of Vocals De-Reverb die je al hebt. Leeg laten om ze te downloaden.',
      'Optional: Ordner mit bereits geladenen Dateien für Vocals HQ oder Vocals De-Reverb. Leer lassen, um sie zu laden.'), ScaleY(120), ScaleY(32));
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
  CreateDevicePage;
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

procedure FinishedNextClick; forward;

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
    // Say which device will be used before anything is downloaded.
    if Result and not NothingToChange and not WizardSilent and (ChosenBackend <> 'cpu') then
    begin
      CheckingPage.SetText(LText('Looking for your graphics card...', 'Je videokaart zoeken...',
        'Deine Grafikkarte wird gesucht...'), '');
      CheckingPage.SetProgress(0, 0);
      CheckingPage.Show;
      try
        DetectGraphicsCard;
      finally
        CheckingPage.Hide;
      end;
    end;
  end
  else if CurPageID = wpFinished then
    FinishedNextClick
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
    if ComponentChecks[i].Checked and Installed and NothingToChange then
      Line := LText('installed', 'geïnstalleerd', 'installiert')
    else if ComponentChecks[i].Checked and Installed then
      Line := LText('keep and verify', 'behouden en controleren', 'behalten und prüfen')
    else if ComponentChecks[i].Checked then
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
       ComponentChecks[2].Checked and ComponentChecks[3].Checked and
       (Pos(',vocals_hq,', InstalledComponents) = 0) and (Pos(',vocal_dereverb,', InstalledComponents) = 0) then
      Result := Result + NewLine +
        Format(LText('The ViperX model shared by %s and %s is counted once.',
          'Het ViperX-model dat %s en %s delen, telt één keer.',
          'Das gemeinsame ViperX-Modell von %s und %s zählt einmal.'), [
          ComponentCopy('vocals_hq'), ComponentCopy('vocal_dereverb')]);
  end;
end;
