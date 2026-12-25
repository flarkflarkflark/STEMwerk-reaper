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
    Result := Utf8Decode(Raw);
  if (Length(Result) > 0) and (Ord(Result[1]) = $FEFF) then
    Delete(Result, 1, 1);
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
  Rest, Entry, Id, Reason: string;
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
      Reason := Copy(Entry, P + 1, MaxInt);
      if Result <> '' then
        Result := Result + ', ';
      Result := Result + ComponentCopy(Id) + ' (' + Reason + ')';
    end;
  end;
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

function MissingLocalFiles: string;
var
  i, P: Integer;
  Rest, Name, Listed: string;
begin
  Result := '';
  Listed := '|';
  for i := 0 to 3 do
    if ComponentList.Checked[i] then
    begin
      Rest := ComponentLocalFiles(ComponentId(i));
      while Rest <> '' do
      begin
        P := Pos('|', Rest);
        if P = 0 then
          P := Length(Rest) + 1;
        Name := Copy(Rest, 1, P - 1);
        Delete(Rest, 1, P);
        if (Pos('|' + Name + '|', Listed) = 0) and
           not FileExists(AddBackslash(ChosenModelDir) + Name) and
           ((ChosenImportDir = '') or not FileExists(AddBackslash(ChosenImportDir) + Name)) then
        begin
          Listed := Listed + Name + '|';
          Result := Result + '  ' + Name + #13#10;
        end;
      end;
    end;
end;

function ComponentSizeText(const Id: string): string;
begin
  Result := '';
  if ComponentDownloadBytes(Id) > 0 then
    Result := FormatApproxInstalledSize(ComponentDownloadBytes(Id)) + ' ' +
      LText('download', 'download', 'Download');
  if ComponentLocalBytes(Id) > 0 then
    Result := FormatApproxInstalledSize(ComponentLocalBytes(Id)) + ' ' +
      LText('local files', 'lokale bestanden', 'lokale Dateien');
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
  if ComponentLocalFiles(Id) <> '' then
    ComponentInfo.Caption := ComponentInfo.Caption + #13#10 + #13#10 +
      LText('Uses model files you already have; STEMwerk does not download them. You can choose their folder on the next page.',
        'Gebruikt modelbestanden die je al hebt; STEMwerk downloadt ze niet. Op de volgende pagina kies je de map.',
        'Verwendet vorhandene Modelldateien; STEMwerk lädt sie nicht herunter. Den Ordner wählst du auf der nächsten Seite.');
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
    LText('Folder with your own model files (only needed for Vocals HQ and Vocal De-Reverb)',
      'Map met je eigen modelbestanden (alleen nodig voor Vocals HQ en Vocal De-Reverb)',
      'Ordner mit eigenen Modelldateien (nur für Vocals HQ und Vocal De-Reverb)'), ScaleY(120), ScaleY(32));
  Value := ExpandConstant('{param:IMPORTDIR|}');
  if Value = '' then
    Value := GetPreviousData('StemImportDir', '');
  ImportDirEdit := CreateFolderEdit(OptionsPage, Value, ScaleY(154));
  ImportDirButton := CreateBrowseButton(OptionsPage, ImportDirEdit);
  ImportDirButton.OnClick := @BrowseImportDirClick;

  ReverifyCheck := TNewCheckBox.Create(OptionsPage);
  ReverifyCheck.Parent := OptionsPage.Surface;
  ReverifyCheck.SetBounds(0, ScaleY(190), OptionsPage.SurfaceWidth, ScaleY(17));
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
  Dir, Missing: string;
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
    Missing := MissingLocalFiles;
    if ExtractFileDrive(ChosenModelDir) = '' then
    begin
      SuppressibleMsgBox(LText('Enter a full path for the model folder.', 'Geef een volledig pad voor de modelmap.', 'Gib einen vollständigen Pfad für den Modellordner an.'), mbError, MB_OK, IDOK);
      Result := False;
    end
    else if Missing <> '' then
    begin
      SuppressibleMsgBox(
        LText('These model files were not found:', 'Deze modelbestanden zijn niet gevonden:', 'Diese Modelldateien wurden nicht gefunden:') + #13#10 + #13#10 +
        Missing + #13#10 +
        LText('Choose the folder that contains them, or go back and clear Vocals HQ and Vocal De-Reverb.',
          'Kies de map waarin ze staan, of ga terug en vink Vocals HQ en Vocal De-Reverb uit.',
          'Wähle den Ordner, der sie enthält, oder gehe zurück und wähle Vocals HQ und Vocal De-Reverb ab.'),
        mbError, MB_OK, IDOK);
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

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if CloseWithoutConfirm then
    Confirm := False;
end;

function ComponentReadyMemo(const NewLine: string): string;
var
  i: Integer;
  Installed: Boolean;
  Line: string;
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
  Result := Result + NewLine + NewLine +
    LText('Processing device: ', 'Verwerkingsapparaat: ', 'Verarbeitungsgerät: ') + ChosenBackend + NewLine +
    LText('Model folder: ', 'Modelmap: ', 'Modellordner: ') + ChosenModelDir;
  if ChosenImportDir <> '' then
    Result := Result + NewLine +
      LText('Model files imported from: ', 'Modelbestanden importeren uit: ', 'Modelldateien importieren aus: ') + ChosenImportDir;
end;
