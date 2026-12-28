// The last page: what happened in plain words. The technical summary of the
// Finished page (FillFinishedPage, LayoutFinishedPage) is behind "Show details".

const
  ReaperFound = 0;
  ReaperMissing = 1;
  ReaperOld = 2;

var
  RsTitle, RsText, RsSaved, RsDetailsLink, RsGuideLink: TNewStaticText;
  RsRetryButton, RsSupportButton, RsHelpButton, RsForumButton, RsCloseButton: TNewButton;
  RsDetailsOpen, RsJustClose: Boolean;
  RsReaperExe: string;
  RsReaperState: Integer;

function ResultCancelled: Boolean;
begin
  Result := (not BootstrapSucceeded) and (ReadInstallerResult('STATUS') = 'cancelled');
end;

function ResultFailed: Boolean;
begin
  Result := (not BootstrapSucceeded) and not ResultCancelled;
end;

// The [what] in "Something went wrong: [what]".
function FailureWhat(const Code: string): string;
begin
  if Code = 'model_download_offline' then
    Result := LText('downloading is switched off', 'downloaden staat uit', 'das Herunterladen ist ausgeschaltet')
  else if Code = 'model_source_unavailable' then
    Result := LText('a model could not be downloaded', 'een model kon niet worden gedownload',
      'ein Modell konnte nicht heruntergeladen werden')
  else if Code = 'model_certificate_invalid' then
    Result := LText('the download could not be trusted', 'de download kon niet worden vertrouwd',
      'dem Download konnte nicht vertraut werden')
  else if Code = 'model_download_invalid' then
    Result := LText('a downloaded file was damaged', 'een gedownload bestand was beschadigd',
      'eine geladene Datei war beschädigt')
  else if Code = 'local_source_invalid' then
    Result := LText('a file in your folder does not fit', 'een bestand in jouw map klopt niet',
      'eine Datei in deinem Ordner passt nicht')
  else if Code = 'insufficient_space' then
    Result := LText('not enough disk space', 'niet genoeg schijfruimte', 'nicht genug Speicherplatz')
  else if Code = 'io_error' then
    Result := LText('a file could not be written', 'een bestand kon niet worden geschreven',
      'eine Datei konnte nicht geschrieben werden')
  else if Code = 'operation_in_progress' then
    Result := LText('another setup is still running', 'er draait nog een andere setup', 'eine andere Einrichtung läuft noch')
  else if Code = 'vcpp_files' then
    Result := LText('Microsoft Visual C++ does not work', 'Microsoft Visual C++ werkt niet',
      'Microsoft Visual C++ funktioniert nicht')
  else if Code = 'python_missing' then
    Result := LText('Python is missing', 'Python ontbreekt', 'Python fehlt')
  else if Code = 'setup_interrupted' then
    Result := LText('Setup stopped too early', 'Setup is te vroeg gestopt', 'Setup wurde zu früh beendet')
  else if Code = 'process_start_failed' then
    Result := LText('a step could not be started', 'een stap kon niet worden gestart',
      'ein Schritt konnte nicht gestartet werden')
  else if (Code = 'missing_bootstrap') or (Code = 'missing_component_setup') then
    Result := LText('installer files are missing', 'er ontbreken installerbestanden', 'Installationsdateien fehlen')
  else if (Pos('component_', Code) = 1) or (Pos('runtime_', Code) = 1) or (Code = 'verify_failed') or (Code = 'verification_failed') then
    Result := LText('a component does not work', 'een onderdeel werkt niet', 'eine Komponente funktioniert nicht')
  else
    Result := LText('the installation did not finish', 'de installatie is niet afgerond',
      'die Installation wurde nicht abgeschlossen');
end;

// One sentence: what the user can do.
function FailureAdvice(const Code: string): string;
begin
  if Code = 'model_download_offline' then
    Result := LText('Allow downloading, or choose a folder that holds the model files, and try again.',
      'Sta downloaden toe, of kies een map met de modelbestanden, en probeer het opnieuw.',
      'Erlaube das Herunterladen oder wähle einen Ordner mit den Modelldateien und versuche es erneut.')
  else if (Code = 'model_source_unavailable') or (Code = 'python_missing') then
    Result := LText('Check your internet connection and try again.',
      'Controleer je internetverbinding en probeer het opnieuw.',
      'Prüfe deine Internetverbindung und versuche es erneut.')
  else if Code = 'model_certificate_invalid' then
    Result := LText('Check the date and time of this computer, let Windows Update finish, and try again.',
      'Controleer de datum en tijd van deze computer, laat Windows Update afronden en probeer het opnieuw.',
      'Prüfe Datum und Uhrzeit dieses Computers, lass Windows Update fertig werden und versuche es erneut.')
  else if Code = 'model_download_invalid' then
    Result := LText('Try again; the file is then downloaded once more.',
      'Probeer het opnieuw; het bestand wordt dan nog een keer gedownload.',
      'Versuche es erneut; die Datei wird dann noch einmal heruntergeladen.')
  else if Code = 'local_source_invalid' then
    Result := LText('Take the wrong file out of your folder and try again.',
      'Haal het verkeerde bestand uit jouw map en probeer het opnieuw.',
      'Nimm die falsche Datei aus deinem Ordner und versuche es erneut.')
  else if Code = 'insufficient_space' then
    Result := LText('Free up some disk space and try again.',
      'Maak schijfruimte vrij en probeer het opnieuw.',
      'Schaffe Speicherplatz und versuche es erneut.')
  else if Code = 'io_error' then
    Result := LText('Check the model folder and the free disk space, and try again.',
      'Controleer de modelmap en de vrije schijfruimte en probeer het opnieuw.',
      'Prüfe den Modellordner und den freien Speicherplatz und versuche es erneut.')
  else if Code = 'operation_in_progress' then
    Result := LText('Wait until the other STEMwerk setup is done and try again.',
      'Wacht tot de andere STEMwerk-setup klaar is en probeer het opnieuw.',
      'Warte, bis die andere STEMwerk-Einrichtung fertig ist, und versuche es erneut.')
  else if Code = 'setup_interrupted' then
    Result := LText('Try again and leave Setup open until it is done.',
      'Probeer het opnieuw en laat Setup open tot het klaar is.',
      'Versuche es erneut und lass Setup offen, bis es fertig ist.')
  else if Code = 'vcpp_files' then
    Result := LText('Check your internet connection and try again. If that does not help, install https://aka.ms/vc14/vc_redist.x64.exe first.',
      'Controleer je internetverbinding en probeer het opnieuw. Helpt dat niet, installeer dan eerst https://aka.ms/vc14/vc_redist.x64.exe.',
      'Prüfe deine Internetverbindung und versuche es erneut. Hilft das nicht, installiere zuerst https://aka.ms/vc14/vc_redist.x64.exe.')
  else if Code = 'process_start_failed' then
    Result := LText('Restart the computer and try again.',
      'Start de computer opnieuw op en probeer het opnieuw.',
      'Starte den Computer neu und versuche es erneut.')
  else if (Code = 'missing_bootstrap') or (Code = 'missing_component_setup') then
    Result := LText('Download the installer again and run it.',
      'Download de installer opnieuw en start hem.',
      'Lade den Installer erneut herunter und starte ihn.')
  else
    Result := LText('Try again; if it fails again, save the Support Bundle and send it along with your question.',
      'Probeer het opnieuw; mislukt het weer, sla dan de Support Bundle op en stuur die mee met je vraag.',
      'Versuche es erneut; schlägt es wieder fehl, speichere das Support-Bundle und sende es mit deiner Frage.');
end;

function ReadyComponentNames: string;
var
  Rest, Id: string;
  P: Integer;
begin
  Result := '';
  Rest := ReadInstallerResult('COMPONENTS_READY');
  while Rest <> '' do
  begin
    P := Pos(',', Rest);
    if P = 0 then
      P := Length(Rest) + 1;
    Id := Copy(Rest, 1, P - 1);
    Delete(Rest, 1, P);
    if Result <> '' then
      Result := Result + ', ';
    Result := Result + ComponentCopy(Id);
  end;
end;

procedure TryAgainClick(Sender: TObject);
var
  Params: string;
  i, ErrorCode: Integer;
begin
  Params := '/STEMCOMPONENTS=' + ChosenComponents + ' /BACKEND=' + ChosenBackend +
    ' /MODELDIR=' + AddQuotes(ChosenModelDir) + ' /REAPERDIR=' + AddQuotes(ReaperDirPage.Values[0]) +
    ' /DIR=' + AddQuotes(ExpandConstant('{app}')) + ' /LANG=' + ActiveLanguage;
  if ChosenImportDir <> '' then
    Params := Params + ' /IMPORTDIR=' + AddQuotes(ChosenImportDir);
  if not Exec(ExpandConstant('{srcexe}'), Params, '', SW_SHOWNORMAL, ewNoWait, ErrorCode) then
  begin
    SuppressibleMsgBox(SysErrorMessage(ErrorCode), mbError, MB_OK, IDOK);
    Exit;
  end;
  for i := 0 to WizardForm.RunList.Items.Count - 1 do
    WizardForm.RunList.Checked[i] := False;
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure HideFinishedDetails;
var
  i: Integer;
begin
  FinishedOutcomeLabel.Visible := False;
  FinishedComponentsHeading.Visible := False;
  FinishedSystemHeading.Visible := False;
  FinishedPathsHeading.Visible := False;
  FinishedTotalNameLabel.Visible := False;
  FinishedTotalSizeLabel.Visible := False;
  for i := 0 to 4 do
  begin
    FinishedStatusNames[i].Visible := False;
    FinishedStatusValues[i].Visible := False;
  end;
  for i := 0 to 2 do
    FinishedComponentSizes[i].Visible := False;
  for i := 0 to 3 do
  begin
    FinishedPathLabels[i].Visible := False;
    FinishedPathEdits[i].Visible := False;
    FinishedOpenButtons[i].Visible := False;
  end;
  WizardForm.RunList.Visible := False;
end;

procedure ApplyResultDetails;
begin
  if RsDetailsOpen then
  begin
    FinishedOutcomeLabel.Visible := True;
    FinishedPathsHeading.Visible := True;
    LayoutFinishedPage;
    RsDetailsLink.Caption := LText('Hide details', 'Verberg details', 'Details ausblenden');
  end
  else
  begin
    HideFinishedDetails;
    RsDetailsLink.Caption := LText('Show details', 'Toon details', 'Details anzeigen');
  end;
end;

// Without REAPER and without STEMwerk's Python: Windows PowerShell only.
procedure SaveSupportBundleClick(Sender: TObject);
var
  Params, ResultFile, Zip: string;
  Code: Integer;
  Saved: Boolean;
begin
  RsSupportButton.Enabled := False;
  RsSaved.Caption := LText('Saving the Support Bundle...', 'De Support Bundle wordt opgeslagen...',
    'Das Support-Bundle wird gespeichert...');
  RsSaved.Visible := True;
  FinishedContentTop := RsSaved.Top + RsSaved.Height + ScaleY(4);
  if RsDetailsOpen then
    ApplyResultDetails;
  WizardForm.Refresh;
  ResultFile := ExpandConstant('{tmp}\support.txt');
  DeleteFile(ResultFile);
  Saved := False;
  try
    ExtractTemporaryFile('STEMwerk_Setup_Support.ps1');
    ExtractTemporaryFile('STEMwerk_Bootstrap_Windows.ps1');
    Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
      ExpandConstant('{tmp}\STEMwerk_Setup_Support.ps1') + '" -RuntimeBase "' + GetRuntimeBasePath +
      '" -ResultFile "' + ResultFile + '" -SetupVersion "{#MyAppVersion}" -SetupLog "' + ExpandConstant('{log}') +
      '" -Bootstrap "' + ExpandConstant('{tmp}\STEMwerk_Bootstrap_Windows.ps1') + '"';
#ifdef StemwerkPreview
    Params := Params + ' -OutDir "' + GetRuntimeBasePath + '"';
#endif
    Saved := Exec(ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe'), Params, '',
      SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  except
    Log('Support Bundle: ' + GetExceptionMessage);
  end;
  Zip := Trim(ReadTextFile(ResultFile));
  RsSupportButton.Enabled := True;
  if Saved and FileExists(Zip) then
  begin
    RsSaved.Caption := LText('Saved: ', 'Opgeslagen: ', 'Gespeichert: ') + Zip;
#ifndef StemwerkPreview
    Exec(ExpandConstant('{win}\explorer.exe'), '/select,"' + Zip + '"', '', SW_SHOWNORMAL, ewNoWait, Code);
#endif
  end
  else
    RsSaved.Caption := LText('The Support Bundle could not be saved. The setup log is in: ',
      'De Support Bundle kon niet worden opgeslagen. Het setup-log staat in: ',
      'Das Support-Bundle konnte nicht gespeichert werden. Das Setup-Log liegt in: ') + GetLogPath;
end;

procedure ResultDetailsClick(Sender: TObject);
begin
  RsDetailsOpen := not RsDetailsOpen;
  ApplyResultDetails;
end;

procedure ResultHelpClick(Sender: TObject);
var
  Url: string;
  ErrorCode: Integer;
begin
  if Sender = RsForumButton then
    Url := 'https://forum.cockos.com/showthread.php?t=308112'
  else
    Url := 'https://github.com/flarkflarkflark/STEMwerk-reaper/issues';
  ShellExecAsOriginalUser('open', Url, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

procedure ResultGuideClick(Sender: TObject);
var
  ErrorCode: Integer;
begin
  ShellExec('', GetLocalizedGuidePath(''), '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

function CreateResultText(Size: Integer): TNewStaticText;
begin
  Result := CreateFinishedText('', False);
  Result.Font.Size := Size;
  Result.AutoSize := False;
  Result.WordWrap := True;
end;

function CreateResultLink(ALeft: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := WizardForm;
  Result.AutoSize := True;
  Result.Left := ALeft;
  Result.Top := WizardForm.NextButton.Top + ScaleY(4);
  Result.Cursor := crHand;
end;

procedure CreateResultPage;
begin
  RsTitle := CreateResultText(15);
  RsTitle.Font.Style := [fsBold];
  RsText := CreateResultText(10);
  RsSaved := CreateResultText(8);
  RsRetryButton := TNewButton.Create(WizardForm);
  RsRetryButton.Parent := WizardForm.FinishedPage;
  RsRetryButton.Caption := LText('Try again', 'Opnieuw proberen', 'Erneut versuchen');
  RsRetryButton.OnClick := @TryAgainClick;
  RsSupportButton := TNewButton.Create(WizardForm);
  RsSupportButton.Parent := WizardForm.FinishedPage;
  RsSupportButton.Caption := LText('Save Support Bundle', 'Support Bundle opslaan', 'Support-Bundle speichern');
  RsSupportButton.OnClick := @SaveSupportBundleClick;
  RsHelpButton := TNewButton.Create(WizardForm);
  RsHelpButton.Parent := WizardForm.FinishedPage;
  RsHelpButton.Caption := LText('Help on GitHub', 'Hulp op GitHub', 'Hilfe auf GitHub');
  RsHelpButton.OnClick := @ResultHelpClick;
  RsForumButton := TNewButton.Create(WizardForm);
  RsForumButton.Parent := WizardForm.FinishedPage;
  RsForumButton.Caption := LText('Help on the REAPER forum', 'Hulp op het REAPER-forum', 'Hilfe im REAPER-Forum');
  RsForumButton.OnClick := @ResultHelpClick;
  RsDetailsLink := CreateResultLink(ScaleX(28));
  RsDetailsLink.OnClick := @ResultDetailsClick;
  RsGuideLink := CreateResultLink(ScaleX(150));
  RsGuideLink.Caption := LText('Open the setup guide', 'Installatiegids openen', 'Installationsanleitung öffnen');
  RsGuideLink.OnClick := @ResultGuideClick;
end;

function ReaperExeIn(const Folder: string): string;
begin
  Result := '';
  if (Folder <> '') and FileExists(AddBackslash(Folder) + 'reaper.exe') then
    Result := AddBackslash(Folder) + 'reaper.exe';
end;

// REAPER records its own folder, also when it is not under Program Files.
function RegisteredReaper(const RootKey: Integer): string;
var
  Folder: string;
begin
  Result := '';
  if RegQueryStringValue(RootKey, 'SOFTWARE\REAPER', '', Folder) then
    Result := ReaperExeIn(Folder);
  if (Result = '') and RegQueryStringValue(RootKey,
     'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\REAPER', 'InstallLocation', Folder) then
    Result := ReaperExeIn(Folder);
end;

// A portable REAPER chosen on the folder page wins.
function FindReaperExe: string;
begin
  Result := ReaperExeIn(ReaperDirPage.Values[0]);
  if Result = '' then
    Result := RegisteredReaper(HKCU);
  if (Result = '') and IsWin64 then
    Result := RegisteredReaper(HKLM64);
  if Result = '' then
    Result := RegisteredReaper(HKLM32);
  if (Result = '') and IsWin64 then
    Result := ReaperExeIn(ExpandConstant('{commonpf64}\REAPER (x64)'));
  if (Result = '') and IsWin64 then
    Result := ReaperExeIn(ExpandConstant('{commonpf64}\REAPER'));
  if Result = '' then
    Result := ReaperExeIn(ExpandConstant('{commonpf32}\REAPER'));
end;

function ReaperTooOld(const Exe: string): Boolean;
var
  VersionMS, VersionLS: Cardinal;
begin
  Result := GetVersionNumbers(Exe, VersionMS, VersionLS) and ((VersionMS shr 16) < 7);
end;

procedure FindReaper;
begin
  RsReaperExe := FindReaperExe;
  if RsReaperExe = '' then
    RsReaperState := ReaperMissing
  else if ReaperTooOld(RsReaperExe) then
    RsReaperState := ReaperOld
  else
    RsReaperState := ReaperFound;
#ifdef StemwerkPreview
  if ExpandConstant('{param:PREVIEWREAPER|}') = 'missing' then
    RsReaperState := ReaperMissing
  else if ExpandConstant('{param:PREVIEWREAPER|}') = 'old' then
    RsReaperState := ReaperOld;
#endif
end;

// The main button of a successful installation (called from NextButtonClick).
procedure FinishedNextClick;
var
  ErrorCode: Integer;
  Script: string;
begin
  if not BootstrapSucceeded or RsJustClose or WizardSilent then
    Exit;
#ifndef StemwerkPreview
  if RsReaperState <> ReaperFound then
    ShellExecAsOriginalUser('open', 'https://www.reaper.fm/download.php', '', '',
      SW_SHOWNORMAL, ewNoWait, ErrorCode)
  else
  begin
    Script := ExpandConstant('{app}\STEMwerk_Setup_Toolbar.lua');
    // -nonewinst: an open REAPER runs the script itself. No second copy is
    // started and the open project stays as it is.
    if not ExecAsOriginalUser(RsReaperExe, '-nonewinst "' + Script + '"', ExtractFileDir(RsReaperExe),
       SW_SHOWNORMAL, ewNoWait, ErrorCode) then
      SuppressibleMsgBox(SysErrorMessage(ErrorCode), mbError, MB_OK, IDOK);
  end;
#endif
end;

// Leaves Setup without starting anything.
procedure CloseWithoutReaperClick(Sender: TObject);
begin
  RsJustClose := True;
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure ShowReaperButtons;
begin
  if RsReaperState = ReaperFound then
    WizardForm.NextButton.Caption := LText('Open REAPER', 'Open REAPER', 'REAPER öffnen')
  else
    WizardForm.NextButton.Caption := LText('Get REAPER', 'REAPER downloaden', 'REAPER herunterladen');
  // These captions are longer than the standard button holds.
  WizardForm.NextButton.SetBounds(WizardForm.NextButton.Left + WizardForm.NextButton.Width - ScaleX(150),
    WizardForm.NextButton.Top, ScaleX(150), WizardForm.NextButton.Height);
  if RsCloseButton = nil then
  begin
    RsCloseButton := TNewButton.Create(WizardForm);
    RsCloseButton.Parent := WizardForm;
    RsCloseButton.Caption := LText('Close', 'Sluiten', 'Schließen');
    RsCloseButton.OnClick := @CloseWithoutReaperClick;
  end;
  RsCloseButton.SetBounds(WizardForm.NextButton.Left - ScaleX(108), WizardForm.NextButton.Top,
    ScaleX(100), WizardForm.NextButton.Height);
end;

// The header above the summary. It also says where the summary may start.
procedure ShowResultPage;
var
  L, W, Y, Color: Integer;
  Logo: TBitmapImage;
begin
  if RsTitle = nil then
    CreateResultPage;
  L := FinishedContentLeft;
  W := WizardForm.FinishedPage.ClientWidth - (2 * L);

  Logo := WizardForm.WizardSmallBitmapImage;
  Logo.Parent := WizardForm.FinishedPage;
  PlaceLogo(WizardForm.FinishedPage.ClientWidth, ScaleX(56), ScaleY(56));

  if BootstrapSucceeded then
  begin
    RsTitle.Caption := LText('STEMwerk is ready', 'STEMwerk is klaar', 'STEMwerk ist bereit');
    FindReaper;
    if RsReaperState = ReaperFound then
      RsText.Caption := LText('Open REAPER to get started.', 'Open REAPER om te beginnen.', 'Öffne REAPER, um loszulegen.')
    else if RsReaperState = ReaperOld then
      RsText.Caption := LText('STEMwerk needs REAPER 7.0 or newer.', 'STEMwerk heeft REAPER 7.0 of nieuwer nodig.',
        'STEMwerk benötigt REAPER 7.0 oder neuer.')
    else
      RsText.Caption := LText('STEMwerk is installed and waits for REAPER.',
        'STEMwerk is geïnstalleerd en wacht op REAPER.', 'STEMwerk ist installiert und wartet auf REAPER.');
    Color := RGBColor(100, 255, 150);
  end
  else if ResultCancelled then
  begin
    RsTitle.Caption := LText('Setup was canceled', 'Setup is geannuleerd', 'Setup wurde abgebrochen');
    RsText.Caption := LText('What was already downloaded and checked is kept. Run Setup again to continue.',
      'Wat al gedownload en gecontroleerd is, blijft bewaard. Start Setup opnieuw om verder te gaan.',
      'Was bereits heruntergeladen und geprüft ist, bleibt erhalten. Starte Setup erneut, um fortzufahren.');
    if ReadyComponentNames <> '' then
      RsText.Caption := RsText.Caption + #13#10 +
        LText('Ready to use: ', 'Klaar voor gebruik: ', 'Einsatzbereit: ') + ReadyComponentNames;
    Color := RGBColor(100, 200, 255);
  end
  else
  begin
    RsTitle.Caption := LText('Something went wrong: ', 'Er ging iets mis: ', 'Etwas ist schiefgelaufen: ') +
      FailureWhat(FailureCode);
    RsText.Caption := FailureAdvice(FailureCode);
    Color := RGBColor(255, 100, 100);
  end;

  RsTitle.SetBounds(L, ScaleY(14), W - ScaleX(70), ScaleY(28));
  RsTitle.AutoSize := True;
  Y := RsTitle.Top + RsTitle.Height + ScaleY(6);
  RsText.SetBounds(L, Y, W - ScaleX(70), ScaleY(18));
  RsText.AutoSize := True;
  Y := RsText.Top + RsText.Height + ScaleY(12);

  RsRetryButton.Visible := ResultFailed;
  RsSupportButton.Visible := ResultFailed;
  RsHelpButton.Visible := ResultFailed;
  RsForumButton.Visible := ResultFailed;
  RsSaved.Visible := False;
  if ResultFailed then
  begin
    RsRetryButton.SetBounds(L, Y, ScaleX(140), ScaleY(26));
    RsSupportButton.SetBounds(L + ScaleX(148), Y, ScaleX(180), ScaleY(26));
    Y := Y + ScaleY(32);
    RsHelpButton.SetBounds(L, Y, ScaleX(140), ScaleY(26));
    RsForumButton.SetBounds(L + ScaleX(148), Y, ScaleX(180), ScaleY(26));
    Y := Y + ScaleY(32);
    // Room for this text is only taken once there is something to say.
    RsSaved.SetBounds(L, Y, W, ScaleY(30));
  end;
  // The link to the setup guide sits in the page: the button row has no room
  // for it next to the two buttons of a successful installation.
  RsGuideLink.Visible := BootstrapSucceeded;
  if BootstrapSucceeded then
  begin
    RsGuideLink.Parent := WizardForm.FinishedPage;
    RsGuideLink.Left := L;
    RsGuideLink.Top := Y;
    Y := Y + RsGuideLink.Height + ScaleY(12);
  end;
  FinishedContentTop := Y;

  RsDetailsLink.StyleElements := RsDetailsLink.StyleElements - [seFont];
  RsDetailsLink.Font.Color := BrandTextColor(Color);
  RsGuideLink.StyleElements := RsGuideLink.StyleElements - [seFont];
  RsGuideLink.Font.Color := BrandTextColor(Color);
  // This page has no Cancel button; without this its place stays empty.
  WizardForm.NextButton.Left := WizardForm.CancelButton.Left + WizardForm.CancelButton.Width - WizardForm.NextButton.Width;
  if BootstrapSucceeded then
    ShowReaperButtons
  else
    WizardForm.NextButton.Caption := LText('Close', 'Sluiten', 'Schließen');
end;
