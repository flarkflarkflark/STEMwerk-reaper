#define MyAppName "STEMwerk"
#define MyAppPublisher "flarkAUDIO <flarkaudio@pm.me>"
#define MyAppURL "https://github.com/flarkflarkflark/STEMwerk"
; Product tagline: a fixed product string (like the name itself), deliberately
; not routed through LText, so it reads identically in EN/NL/DE.
#define MyAppTagline "STEM separation for REAPER"

; Version comes from env in CI. Local builds fall back to the repo VERSION file.
#define MyAppVersion GetEnv('STEMWERK_VERSION')
#if MyAppVersion == ""
  #define VersionFile "..\..\VERSION"
  #if FileExists(VersionFile)
    #define VersionHandle FileOpen(VersionFile)
    #if VersionHandle
      #define MyAppVersion Trim(FileRead(VersionHandle))
      #expr FileClose(VersionHandle)
    #endif
  #endif
#endif
#if MyAppVersion == ""
  #error STEMWERK_VERSION is not set and VERSION could not be read.
#endif

; The installer build timestamp is authoritative when no release date is supplied.
#define MyBuildDate GetEnv('STEMWERK_BUILD_DATE')
#if MyBuildDate == ""
  #define MyBuildDate GetDateTimeString('yyyy-mm-dd', '-', ':')
#endif

#define BundleRuntime GetEnv('STEMWERK_BUNDLE_RUNTIME')
#define OutputSuffix GetEnv('STEMWERK_OUTPUT_SUFFIX')

#define ModelPayloadSubdir GetEnv('STEMWERK_MODEL_PAYLOAD_SUBDIR')
#define WheelPayloadSubdir GetEnv('STEMWERK_WHEEL_PAYLOAD_SUBDIR')
#define DrumsepWheelPayloadSubdir GetEnv('STEMWERK_DRUMSEP_WHEEL_PAYLOAD_SUBDIR')
#define DrumsepModelPayloadSubdir GetEnv('STEMWERK_DRUMSEP_MODEL_PAYLOAD_SUBDIR')
#include "STEMwerk_Bundled_Model_Files.iss"

; Both build flavors run the same post-copy bootstrap (venv creation, pip
; installs, DrumSep runtime setup) after file copy; ExtraDiskSpaceRequired
; is Inno's *additional* headroom for that on top of whatever it already
; counts from the copied files, so the bundled flavor (whose copied files
; already include the model/wheel payloads) must not need less of it than
; the non-bundled flavor needs for the same shared bootstrap work.
; Issue #120: a non-bundled/online install reported the actual runtime
; footprint reaching 4GB+ against the previously advertised 3GB, and later
; hit "No space left on device" mid-bootstrap.
#if BundleRuntime == "1"
  #define MinimumFreeSpaceMB "12288"
  #define ExtraDiskSpaceRequiredBytes "5368709120"
#else
  #define MinimumFreeSpaceMB "5120"
  #define ExtraDiskSpaceRequiredBytes "5368709120"
#endif

[Setup]
AppId={{9A6BDA0D-6A2A-4B36-9C3B-1D4C77E5D0A3}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
VersionInfoDescription={#MyAppName} {#MyAppVersion} build {#MyBuildDate}
#if FileExists('..\assets\stemwerk.ico')
SetupIconFile=..\assets\stemwerk.ico
#endif
; With WizardStyle "dynamic", the plain Wizard*ImageFile directives only cover
; the light case: under Windows dark mode Inno uses the *DynamicDark variants
; and falls back to its own built-in dark images if they are blank. The same
; STEMwerk images are used for both (the large one is already a dark design).
#if FileExists('..\assets\stemwerk-wizard.bmp')
WizardImageFile=..\assets\stemwerk-wizard.bmp
WizardImageFileDynamicDark=..\assets\stemwerk-wizard.bmp
#endif
; Header logo: the square 512x512 app logo, not the old 55x58 bmp. Inno's
; small-image area is square (58x58 at 100%, 77x77 at 125%), and the bmp had
; solid white rows baked in (1 above, 2 below) plus a non-square shape, which
; showed as white bands above and below the logo; upscaling 55px also blurred
; it. The square PNG shrinks cleanly at every DPI.
#if FileExists('..\assets\stemwerk.png')
WizardSmallImageFile=..\assets\stemwerk.png
WizardSmallImageFileDynamicDark=..\assets\stemwerk.png
#endif
DefaultDirName={userappdata}\REAPER\Scripts\STEMwerk-reaper
DefaultGroupName=STEMwerk
DisableProgramGroupPage=yes
; The target follows the REAPER resource folder page (see STEMwerk_Wizard_Components.iss).
DisableDirPage=yes
OutputDir=dist
OutputBaseFilename=STEMwerk-Setup-{#MyAppVersion}{#OutputSuffix}
Compression=lzma
SolidCompression=yes
; modern dynamic: Inno's own native look, light or dark following the Windows
; app theme (read once at Setup startup). No custom skin: [Code] only colours
; the brand letters and step bars, theme-aware via IsDarkInstallMode.
WizardStyle=modern dynamic
; Keep Inno's standard 120% size in both directions. The Finished page uses
; compact status rows and single-line path fields, so it does not need the
; earlier 150% width; long resolved paths remain selectable in their fields.
WizardSizePercent=120,120
PrivilegesRequired=lowest
; cleanup_runtime is destructive (removes .venv/logs/cache): it must be OFF
; whenever Setup starts unless chosen during that run. With the default
; UsePreviousTasks=yes, Inno restores the previous run's task choices and a
; once-chosen cleanup would come back pre-checked (and silently re-run on a
; /SILENT reinstall). It is currently the only task, so this changes nothing
; else.
UsePreviousTasks=no
RestartIfNeededByRun=no
DisableWelcomePage=no
LicenseFile=STEMwerk_License_Agreement.txt
ShowLanguageDialog=auto
LanguageDetectionMethod=uilanguage
UsePreviousLanguage=yes
ExtraDiskSpaceRequired={#ExtraDiskSpaceRequiredBytes}
; Up to 2.3.1.3 the uninstaller removed all of {localappdata}\STEMwerk, models
; included. Appending to the old uninstall log (the default) would keep that
; entry alive after an upgrade, so the log is replaced instead.
UninstallLogMode=overwrite

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "dutch"; MessagesFile: "compiler:Languages\Dutch.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[CustomMessages]
english.TaskCleanupRuntime=Before setup: clean previous runtime state/logs/.venv/cache
english.RunOpenGuide=Open Windows setup guide
english.RunOpenLog=Open setup log

dutch.TaskCleanupRuntime=Voor setup: verwijder vorige runtime-state/logs/.venv/cache
dutch.RunOpenGuide=Open Windows setup-handleiding
dutch.RunOpenLog=Open setup-log

german.TaskCleanupRuntime=Vor Setup: vorherigen Runtime-Status/Logs/.venv/Cache bereinigen
german.RunOpenGuide=Windows-Setup-Anleitung öffnen
german.RunOpenLog=Setup-Log öffnen

[Tasks]
Name: "cleanup_runtime"; Description: "{cm:TaskCleanupRuntime}"; Flags: unchecked

[InstallDelete]
; Replace STEMwerk-owned items only, so upgrades cannot retain files that are
; absent from the current payload, while unrelated files in a folder chosen
; with /DIR= are never touched. Runtime and models live outside {app}.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\_bundled"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\__pycache__"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\assets"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\constraints"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\i18n"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\vendor"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.lua"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.ps1"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.sh"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.py"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.md"; Check: IsOwnedAppDir
Type: files; Name: "{app}\STEMwerk*.txt"; Check: IsOwnedAppDir
Type: files; Name: "{app}\audio_separator_process.py"; Check: IsOwnedAppDir
Type: files; Name: "{app}\BUILD_INFO"; Check: IsOwnedAppDir

[Files]
; Platform-aware allowlist for the normal Windows payload.
#include "STEMwerk_Windows_Payload.iss"
#if FileExists('payload\BUILD_INFO')
Source: "payload\BUILD_INFO"; DestDir: "{app}"; Flags: ignoreversion
#else
#pragma warning "payload\BUILD_INFO is missing. Run tools/generate_build_info.py first."
#endif

#if BundleRuntime == "1"
  #if FileExists('payload\python\python-3.11.8-amd64.exe')
Source: "payload\python\python-3.11.8-amd64.exe"; DestDir: "{app}\_bundled\python"; Flags: ignoreversion
  #else
    #error STEMWERK_BUNDLE_RUNTIME=1 but payload\python\python-3.11.8-amd64.exe is missing.
  #endif
  #if FileExists('payload\ffmpeg\ffmpeg-release-essentials.zip')
Source: "payload\ffmpeg\ffmpeg-release-essentials.zip"; DestDir: "{app}\_bundled\ffmpeg"; Flags: ignoreversion
  #else
    #error STEMWERK_BUNDLE_RUNTIME=1 but payload\ffmpeg\ffmpeg-release-essentials.zip is missing.
  #endif
#if WheelPayloadSubdir != ""
Source: "payload\{#WheelPayloadSubdir}\*"; DestDir: "{app}\_bundled\wheels"; Flags: recursesubdirs createallsubdirs ignoreversion skipifsourcedoesntexist
#endif
#if DrumsepWheelPayloadSubdir != ""
Source: "payload\{#DrumsepWheelPayloadSubdir}\*"; DestDir: "{app}\_bundled\drumsep-wheels"; Flags: recursesubdirs createallsubdirs ignoreversion skipifsourcedoesntexist
#endif
#if DrumsepModelPayloadSubdir != ""
Source: "payload\{#DrumsepModelPayloadSubdir}\*"; DestDir: "{app}\_bundled\drumsep-models"; Flags: recursesubdirs createallsubdirs ignoreversion skipifsourcedoesntexist
#endif
#if ModelPayloadSubdir != ""
Source: "payload\{#ModelPayloadSubdir}\*"; DestDir: "{app}\_bundled\models"; Flags: recursesubdirs createallsubdirs ignoreversion skipifsourcedoesntexist
#endif
#endif

; Run by Setup before anything is installed; not part of the installation.
Source: "STEMwerk_Detect_Gpu.ps1"; Flags: dontcopy

; Helpful docs
Source: "STEMwerk_Windows_Setup_Guide.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "STEMwerk_Windows_Setup_Guide.nl.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "STEMwerk_Windows_Setup_Guide.de.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "STEMwerk_License_Agreement.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "STEMwerk_Installer_Windows.ps1"; DestDir: "{app}"; Flags: ignoreversion
; Also unpacked before the installation, for the Visual C++ check.
Source: "..\..\scripts\reaper\STEMwerk_Bootstrap_Windows.ps1"; Flags: dontcopy

[UninstallDelete]
; Only folders STEMwerk creates. Models are removed in [Code] on request and a
; custom model folder is never touched.
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv-gpu"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv-drumsep"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv-drumsep-cuda"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv-drumsep-directml"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\.venv-drumsep-rocm"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\python"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\bin"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\ffmpeg"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\wheelcache"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\cache"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\tmp"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\temp"
Type: filesandordirs; Name: "{localappdata}\STEMwerk\logs"
; Not the whole state folder: model_dir.txt records the user's model folder.
Type: filesandordirs; Name: "{localappdata}\STEMwerk\state\provisioning_attempts"
Type: files; Name: "{localappdata}\STEMwerk\state\*.env"
Type: files; Name: "{localappdata}\STEMwerk\state\*.json"
Type: files; Name: "{localappdata}\STEMwerk\state\bootstrap.guard"
Type: files; Name: "{localappdata}\STEMwerk\state\device_probe_cache.txt"
Type: files; Name: "{localappdata}\STEMwerk\state\main_runtime_ready_probe.txt"
Type: files; Name: "{localappdata}\STEMwerk\state\torch_audio_probe.txt"
Type: dirifempty; Name: "{localappdata}\STEMwerk\state"
Type: files; Name: "{localappdata}\STEMwerk\installer\STEMwerk-Setup.exe"
Type: dirifempty; Name: "{localappdata}\STEMwerk\installer"
Type: dirifempty; Name: "{localappdata}\STEMwerk"
Type: filesandordirs; Name: "{app}\_internal"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\_bundled"; Check: IsOwnedAppDir
Type: filesandordirs; Name: "{app}\vendor"; Check: IsOwnedAppDir
Type: dirifempty; Name: "{app}"
Type: files; Name: "{userappdata}\REAPER\Scripts\STEMwerk.lua"
Type: files; Name: "{userappdata}\REAPER\Scripts\STEMwerk_Drum_Kit_Split.lua"
Type: files; Name: "{userappdata}\REAPER\Scripts\STEMwerk_Save_Support_Bundle.lua"

[Icons]
Name: "{userprograms}\STEMwerk\Open install folder"; Filename: "{app}"
Name: "{userprograms}\STEMwerk\{cm:RunOpenGuide}"; Filename: "{code:GetLocalizedGuidePath}"
Name: "{userprograms}\STEMwerk\License agreement"; Filename: "{app}\STEMwerk_License_Agreement.txt"

[Run]
Filename: "{code:GetLocalizedGuidePath}"; Description: "{cm:RunOpenGuide}"; Flags: postinstall shellexec skipifsilent; Check: IsBootstrapSucceeded
Filename: "{sys}\notepad.exe"; Parameters: """{localappdata}\STEMwerk\logs\bootstrap.log"""; Description: "{cm:RunOpenLog}"; Flags: postinstall skipifsilent unchecked nowait; Check: IsBootstrapSucceeded
Filename: "{sys}\notepad.exe"; Parameters: """{localappdata}\STEMwerk\logs\bootstrap.log"""; Description: "{cm:RunOpenLog}"; Flags: postinstall skipifsilent nowait; Check: IsBootstrapFailed
Filename: "powershell.exe"; Parameters: "-ExecutionPolicy Bypass -NoProfile -File ""{app}\STEMwerk_Installer_Windows.ps1""{code:GetInstallerScriptArgs}"; StatusMsg: "Preparing STEMwerk runtime..."; Flags: runhidden waituntilterminated

[Code]
var
  WelcomeInfoLabel: TNewStaticText;
  TasksBrandLabel: TNewStaticText;
  TasksInfoLabel: TNewStaticText;
  TasksWelcomeLabel: TNewStaticText;
  TasksWelcomeSubLabel: TNewStaticText;
  LogMemo: TNewMemo;
  StatusPrefixLabel: TNewStaticText;
  StatusStemS: TNewStaticText;
  StatusStemT: TNewStaticText;
  StatusStemE: TNewStaticText;
  StatusStemM: TNewStaticText;
  StatusSuffixLabel: TNewStaticText;
  FinishedOutcomeLabel: TNewStaticText;
  FinishedComponentsHeading: TNewStaticText;
  FinishedSystemHeading: TNewStaticText;
  FinishedPathsHeading: TNewStaticText;
  FinishedStatusNames: array[0..4] of TNewStaticText;
  FinishedStatusValues: array[0..4] of TNewStaticText;
  FinishedComponentSizes: array[0..2] of TNewStaticText;
  FinishedTotalNameLabel: TNewStaticText;
  FinishedTotalSizeLabel: TNewStaticText;
  FinishedPathLabels: array[0..3] of TNewStaticText;
  FinishedPathEdits: array[0..3] of TNewEdit;
  FinishedOpenButtons: array[0..3] of TNewButton;
  FinishedContentTop: Integer;
  FinishedContentLeft: Integer;
  StatusDetailLabel: TNewStaticText;
  ProgressOverlayLabel: TNewStaticText;
  StepLabelS: TNewStaticText;
  StepLabelT: TNewStaticText;
  StepLabelE: TNewStaticText;
  StepLabelM: TNewStaticText;
  StepTrackS: TPanel;
  StepTrackT: TPanel;
  StepTrackE: TPanel;
  StepTrackM: TPanel;
  StepFillS: TPanel;
  StepFillT: TPanel;
  StepFillE: TPanel;
  StepFillM: TPanel;
  LogTimerId: LongInt;
  LogTimerProc: LongWord;
  LastLogText: string;
  LastProgress: Integer;
  LastStep: Integer;
  ProgressValues: string;
  CancelRequested: Boolean;
  CancelHooked: Boolean;
  CancelAsking: Boolean;
  UninstallCleanupRuntime: Boolean;
  UninstallCleanupModels: Boolean;
  BootstrapSucceeded: Boolean;

const
  WM_VSCROLL = $0115;
  SB_BOTTOM = 7;
  EM_GETLINECOUNT = $00BA;
  EM_GETFIRSTVISIBLELINE = $00CE;
  EM_LINESCROLL = $00B6;

function SendMessage(hWnd: LongInt; Msg: LongInt; wParam: LongInt; lParam: LongInt): LongInt;
  external 'SendMessageW@user32.dll stdcall';

function SetTimer(hWnd: LongInt; nIDEvent, uElapse: LongInt; lpTimerFunc: LongWord): LongInt;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(hWnd, nIDEvent: LongInt): LongInt;
  external 'KillTimer@user32.dll stdcall';

function EnableWindow(hWnd: HWND; bEnable: BOOL): BOOL;
  external 'EnableWindow@user32.dll stdcall';

function RGBColor(R, G, B: Byte): Integer;
begin
  Result := Integer(R) or (Integer(G) shl 8) or (Integer(B) shl 16);
end;

// The S-T-E-M brand palette was designed for a dark background (it matches
// the dark wizard bitmap): on the dark style every colour clears 3.7:1, but
// on the light style T, M and the orange step-5 colour fall to 1.3-1.9:1
// against white. Light mode therefore uses darker shades of the same hues
// (all >= 4.8:1 on white); dark mode keeps the original palette.
function BrandTextColor(DarkPaletteColor: Integer): Integer;
begin
  Result := DarkPaletteColor;
  if IsDarkInstallMode then Exit;
  if DarkPaletteColor = RGBColor(255, 100, 100) then Result := RGBColor(200, 50, 50)
  else if DarkPaletteColor = RGBColor(100, 200, 255) then Result := RGBColor(0, 115, 180)
  else if DarkPaletteColor = RGBColor(150, 100, 255) then Result := RGBColor(120, 70, 220)
  else if DarkPaletteColor = RGBColor(100, 255, 150) then Result := RGBColor(20, 130, 60)
  else if DarkPaletteColor = RGBColor(255, 180, 90) then Result := RGBColor(170, 95, 0);
end;

// Only brand-coloured text gets an explicit colour; everything else keeps the
// style's native text colour. The built-in dark style normally overrides
// script-assigned colours, so seFont is dropped from StyleElements for these
// labels only. Under a high-contrast theme no colour is forced at all.
procedure ApplyBrandTextColor(L: TNewStaticText; DarkPaletteColor: Integer);
begin
  if HighContrastActive then Exit;
  L.StyleElements := L.StyleElements - [seFont];
  L.Font.Color := BrandTextColor(DarkPaletteColor);
end;

function MemoVisibleLines(M: TNewMemo): Integer;
begin
  Result := 8;
  if M = nil then Exit;
  if M.Font.Size > 0 then
    Result := M.ClientHeight div (M.Font.Size + 2);
  if Result < 1 then Result := 1;
end;

function MemoIsAtBottom(M: TNewMemo): Boolean;
var
  FirstLine: Integer;
  LineCount: Integer;
  VisibleLines: Integer;
begin
  Result := True;
  if (M = nil) or (M.Handle = 0) then Exit;
  FirstLine := SendMessage(M.Handle, EM_GETFIRSTVISIBLELINE, 0, 0);
  LineCount := SendMessage(M.Handle, EM_GETLINECOUNT, 0, 0);
  VisibleLines := MemoVisibleLines(M);
  Result := (LineCount - FirstLine) <= (VisibleLines + 1);
end;

function GetLogPath: string;
begin
  Result := ExpandConstant('{localappdata}\STEMwerk\logs\bootstrap.log');
end;

function GetLocalizedGuidePath(Param: string): string;
var
  BasePath: string;
  CandidatePath: string;
begin
  BasePath := ExpandConstant('{app}');
  CandidatePath := BasePath + '\STEMwerk_Windows_Setup_Guide.md';

  if ActiveLanguage = 'dutch' then
    CandidatePath := BasePath + '\STEMwerk_Windows_Setup_Guide.nl.md'
  else if ActiveLanguage = 'german' then
    CandidatePath := BasePath + '\STEMwerk_Windows_Setup_Guide.de.md';

  if FileExists(CandidatePath) then
    Result := CandidatePath
  else
    Result := BasePath + '\STEMwerk_Windows_Setup_Guide.md';
end;

function GetRuntimeBasePath: string;
begin
  Result := ExpandConstant('{localappdata}\STEMwerk');
end;

function GetBootstrapStatePath: string;
begin
  Result := GetRuntimeBasePath + '\state\bootstrap.env';
end;

// The scripts write these files as UTF-8; anything that is not valid UTF-8 is read as it is.
function DecodeText(const Raw: AnsiString): string;
begin
  Result := Utf8Decode(Raw);
  if (Result = '') and (Raw <> '') then
    Result := String(Raw);
  if (Length(Result) > 0) and (Ord(Result[1]) = $FEFF) then
    Delete(Result, 1, 1);
end;

function ReadBootstrapStatus: string;
var
  RawContent: AnsiString;
  Text: string;
  Marker: string;
  P: Integer;
  Tail: string;
  EolPos: Integer;
begin
  Result := '';
  if not LoadStringFromFile(GetBootstrapStatePath, RawContent) then
    Exit;
  Text := DecodeText(RawContent);
  Marker := 'STATUS=';
  P := Pos(Marker, Text);
  if P = 0 then
    Exit;
  Tail := Copy(Text, P + Length(Marker), Length(Text));
  EolPos := Pos(#13, Tail);
  if EolPos = 0 then
    EolPos := Pos(#10, Tail);
  if EolPos > 0 then
    Tail := Copy(Tail, 1, EolPos - 1);
  Result := Trim(Tail);
end;

// Generic reader for bootstrap.env, separate from ReadBootstrapStatus above
// (left untouched: its exact shape is pinned by an existing regression test).
// Matches at the START of a line only, so e.g. "BACKEND=" can never match
// inside a later, unrelated "SOMETHING_BACKEND=" key.
function ReadBootstrapValue(const Key: string): string;
var
  RawContent: AnsiString;
  Lines: TStringList;
  Prefix: string;
  i: Integer;
begin
  Result := '';
  if not LoadStringFromFile(GetBootstrapStatePath, RawContent) then
    Exit;
  Lines := TStringList.Create;
  try
    Lines.Text := DecodeText(RawContent);
    Prefix := Key + '=';
    for i := 0 to Lines.Count - 1 do
    begin
      if Copy(Lines[i], 1, Length(Prefix)) = Prefix then
      begin
        Result := Trim(Copy(Lines[i], Length(Prefix) + 1, MaxInt));
        Exit;
      end;
    end;
  finally
    Lines.Free;
  end;
end;

procedure CleanupRuntimeArtifacts(RemoveModels: Boolean);
var
  RuntimeBase: string;
begin
  RuntimeBase := GetRuntimeBasePath;

  if DirExists(RuntimeBase + '\logs') then
    DelTree(RuntimeBase + '\logs', True, True, True);
  if DirExists(RuntimeBase + '\.venv') then
    DelTree(RuntimeBase + '\.venv', True, True, True);
  if DirExists(RuntimeBase + '\.venv-gpu') then
    DelTree(RuntimeBase + '\.venv-gpu', True, True, True);
  if DirExists(RuntimeBase + '\cache') then
    DelTree(RuntimeBase + '\cache', True, True, True);
  if DirExists(RuntimeBase + '\tmp') then
    DelTree(RuntimeBase + '\tmp', True, True, True);
  if DirExists(RuntimeBase + '\temp') then
    DelTree(RuntimeBase + '\temp', True, True, True);
  if DirExists(RuntimeBase + '\bin') then
    DelTree(RuntimeBase + '\bin', True, True, True);
  if DirExists(RuntimeBase + '\ffmpeg') then
    DelTree(RuntimeBase + '\ffmpeg', True, True, True);
  if DirExists(RuntimeBase + '\python') then
    DelTree(RuntimeBase + '\python', True, True, True);

  if RemoveModels and DirExists(RuntimeBase + '\models') then
    DelTree(RuntimeBase + '\models', True, True, True);
end;

function LText(const EnText, NlText, DeText: string): string;
begin
  if ActiveLanguage = 'dutch' then
    Result := NlText
  else if ActiveLanguage = 'german' then
    Result := DeText
  else
    Result := EnText;
end;

function FormatApproxInstalledSize(const Bytes: Int64): string;
var
  Hundredths: Int64;
  WholePart: Int64;
  FracPart: Int64;
  FracStr: string;
begin
  // The divisors are binary, so the displayed units must be IEC units too.
  // Keep small values readable as rounded KiB, normal components as rounded
  // MiB, and multi-GiB trees at two decimal places.
  if Bytes < 1048576 then
  begin
    if Bytes <= 0 then
      Result := LText('Approx. 0 KiB', 'Ong. 0 KiB', 'Ca. 0 KiB')
    else
      Result := LText('Approx. ', 'Ong. ', 'Ca. ') +
        IntToStr((Bytes + 512) div 1024) + ' KiB';
    Exit;
  end;
  if Bytes < 1073741824 then
  begin
    Result := LText('Approx. ', 'Ong. ', 'Ca. ') +
      IntToStr((Bytes + 524288) div 1048576) + ' MiB';
    Exit;
  end;

  Hundredths := ((Bytes * 100) + 536870912) div 1073741824;
  WholePart := Hundredths div 100;
  FracPart := Hundredths mod 100;
  FracStr := IntToStr(FracPart);
  if Length(FracStr) < 2 then
    FracStr := '0' + FracStr;
  Result := LText('Approx. ', 'Ong. ', 'Ca. ') +
    IntToStr(WholePart) + '.' + FracStr + ' GiB';
end;

function TryReadBootstrapBytes(const Key: string; var Bytes: Int64): Boolean;
var
  Value: string;
begin
  Result := False;
  Bytes := 0;
  Value := ReadBootstrapValue(Key);
  if Value = '' then
    Exit;
  try
    Bytes := StrToInt64(Value);
    Result := Bytes >= 0;
  except
    Bytes := 0;
  end;
end;

function FinishedMeasuredSizeText(const Key: string): string;
var
  Bytes: Int64;
begin
  Result := '';
  if TryReadBootstrapBytes(Key, Bytes) then
    Result := FormatApproxInstalledSize(Bytes);
end;

// Integer-only GB formatting (2 decimal places) so a MB figure from
// GetSpaceOnDisk/{#MinimumFreeSpaceMB} can be shown without pulling in
// float-to-string formatting semantics that vary across Pascal Script builds.
function FormatGB(const MB: Cardinal): string;
var
  WholePart: Cardinal;
  FracPart: Cardinal;
  FracStr: string;
begin
  WholePart := MB div 1024;
  FracPart := ((MB mod 1024) * 100) div 1024;
  FracStr := IntToStr(FracPart);
  if Length(FracStr) < 2 then
    FracStr := '0' + FracStr;
  Result := IntToStr(WholePart) + '.' + FracStr + ' GB';
end;

function VersionTag: string;
begin
  Result := 'v{#MyAppVersion}';
end;

#include "STEMwerk_Components_Generated.iss"
#include "STEMwerk_Wizard_Components.iss"

// {app} may be user-chosen with /DIR=; only clear a folder STEMwerk owns.
function IsOwnedAppDir: Boolean;
var
  App: string;
begin
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Result := (CompareText(ExtractFileName(App), 'STEMwerk-reaper') = 0) or
    (FileExists(App + '\STEMwerk.lua') and FileExists(App + '\_internal\STEMwerk_System.lua'));
end;

function ResolveBootstrapSucceeded: Boolean;
begin
  // Written by the installer script after Component Setup verified every
  // selected component; removed before each run.
  Result := ReadInstallerResult('STATUS') = 'ok';
end;

function GetInstallerScriptArgs(Param: string): string;
begin
  Result := '';
  if WizardIsTaskSelected('cleanup_runtime') then
    Result := Result + ' -CleanRuntime';
  #if BundleRuntime == "1"
  Result := Result + ' -BundledRuntime';
  #if DrumsepWheelPayloadSubdir != ""
  #if DrumsepModelPayloadSubdir != ""
  Result := Result + ' -OfflineBundledAllmodels';
  #endif
  #endif
  #endif
  Result := Result + ComponentScriptArgs;
end;

procedure ApplyUnifiedWizardBranding;
begin
  if WizardForm.WizardBitmapImage <> nil then
  begin
    WizardForm.WizardBitmapImage.Visible := True;
    WizardForm.WizardBitmapImage.SendToBack;
  end;
end;

// LicenseFile is a static file: Inno loads its raw bytes into LicenseMemo
// verbatim at wizard-open time with no ISPP substitution, so its checked-in
// "Version: X.Y.Z" header line is a second, separately-maintained version
// literal (tools/version_sync.py keeps it in sync with VERSION for anyone
// reading the file directly, but that only happens at a real release version
// bump, which is out of scope here). Rather than adding a THIRD place that
// needs to agree, overwrite whatever version line the loaded text has with
// the same {#MyAppVersion} every other version display in this wizard
// already uses, so the in-wizard display can never disagree with AppVersion
// regardless of whether the static file has been synced yet.
procedure FixLicenseVersionDisplay;
var
  i: Integer;
  Prefix: string;
begin
  if WizardForm.LicenseMemo = nil then Exit;
  Prefix := 'Version: ';
  for i := 0 to WizardForm.LicenseMemo.Lines.Count - 1 do
  begin
    if Copy(WizardForm.LicenseMemo.Lines[i], 1, Length(Prefix)) = Prefix then
    begin
      WizardForm.LicenseMemo.Lines[i] := Prefix + '{#MyAppVersion}';
      Break;
    end;
  end;
end;

// Finished-page data. The bootstrap measures the installed trees once during
// the installation phase and writes non-overlapping byte counts to its state
// file. The Finished page only reads those values; it never synchronously
// scans the multi-GB runtime tree.
function FinishedModelsDir: string;
begin
  Result := ChosenModelDir;
end;

function FinishedScriptsStatusText: string;
begin
  Result := LText('Installed', 'Geinstalleerd', 'Installiert');
end;

function FinishedModelsStatusText: string;
begin
  if DirExists(FinishedModelsDir) then
    Result := LText('Available', 'Beschikbaar', 'Vorhanden')
  else
    Result := LText('Not present', 'Niet aanwezig', 'Nicht vorhanden');
end;

function FinishedFfmpegStatusText: string;
var
  Source: string;
begin
  Source := ReadBootstrapValue('FFMPEG_SOURCE');
  if Source = 'bundled' then
    Result := LText('Bundled', 'Meegeleverd', 'Mitgeliefert')
  else if Source = 'download' then
    Result := LText('Downloaded', 'Gedownload', 'Heruntergeladen')
  else if Source = 'existing' then
    Result := LText('Reused', 'Hergebruikt', 'Wiederverwendet')
  else if Source <> '' then
    Result := LText('Not confirmed', 'Niet bevestigd', 'Nicht bestätigt')
  else
    Result := LText('Unknown', 'Onbekend', 'Unbekannt');
end;

function FinishedBackendStatusText: string;
var
  BackendValue: string;
begin
  BackendValue := ReadBootstrapValue('BACKEND');
  if BackendValue = 'directml' then
    Result := 'DirectML'
  else if BackendValue = 'cuda' then
    Result := 'CUDA'
  else if BackendValue = 'cpu' then
    Result := 'CPU'
  else if BackendValue <> '' then
    Result := BackendValue
  else
    Result := LText('Unknown', 'Onbekend', 'Unbekannt');
end;

// Success-path outcome text at the top of the Finished page. Components,
// system status and paths are separate structured rows below it (see
// LayoutFinishedPage), so this is only the outcome plus the one next step:
// only a successful install may point at Check only, and repair stays with
// this installer.
function BuildFinishedSuccessSummaryText: string;
begin
  Result :=
    LText('STEMwerk setup completed.', 'STEMwerk setup voltooid.', 'STEMwerk Setup abgeschlossen.') +
    ' (' + VersionTag + ')' + #13#10 +
    LText('- Use STEMwerk: Setup to check the runtime (Check only). If it reports a problem, re-run this STEMwerk installer to repair it.', '- Gebruik STEMwerk: Setup om de runtime te controleren (Check only). Meldt dat een probleem, voer deze STEMwerk-installer opnieuw uit om te herstellen.', '- Nutze STEMwerk: Setup, um die Runtime zu prüfen (Check only). Meldet das ein Problem, führe diesen STEMwerk-Installer erneut aus, um sie zu reparieren.');
end;

function FailedComponentsLine: string;
begin
  Result := FailedComponentsText;
  if Result <> '' then
    Result := LText('Not ready: ', 'Niet gereed: ', 'Nicht bereit: ') + Result + #13#10 + #13#10;
end;

function BuildFinishedFailureSummaryText: string;
begin
  if FailureCode = 'cancelled' then
  begin
    Result := LText('STEMwerk setup was stopped at your request.', 'STEMwerk setup is op jouw verzoek gestopt.', 'STEMwerk Setup wurde auf deinen Wunsch abgebrochen.') +
      ' (' + VersionTag + ')' + #13#10 + #13#10 +
      LText('Components that were already installed are unchanged.', 'Onderdelen die al geïnstalleerd waren zijn niet veranderd.', 'Bereits installierte Komponenten wurden nicht verändert.') + #13#10 +
      FailedComponentsLine +
      LText('Run this STEMwerk installer again to continue.', 'Start deze STEMwerk-installer opnieuw om verder te gaan.', 'Führe diesen STEMwerk-Installer erneut aus, um fortzufahren.');
    Exit;
  end;
  Result :=
    LText('STEMwerk setup did not complete successfully.', 'STEMwerk setup is niet succesvol voltooid.', 'STEMwerk Setup wurde nicht erfolgreich abgeschlossen.') +
    ' (' + VersionTag + ')' + #13#10 + #13#10 +
    FailureCauseText + #13#10 + #13#10 +
    FailedComponentsLine +
    LText('Run this STEMwerk installer again to try again. The setup log has the details.',
      'Voer deze STEMwerk-installer opnieuw uit om het nogmaals te proberen. Het setup-log heeft de details.',
      'Führe diesen STEMwerk-Installer erneut aus. Das Setup-Log enthält die Details.');
end;

function BuildFinishedSummaryText: string;
begin
  if BootstrapSucceeded then
    Result := BuildFinishedSuccessSummaryText
  else
    Result := BuildFinishedFailureSummaryText;
end;

function FindLastPos(const SubStr, S: string): Integer;
var
  i: Integer;
begin
  Result := 0;
  if (SubStr = '') or (S = '') then
    Exit;
  for i := Length(S) - Length(SubStr) + 1 downto 1 do
  begin
    if Copy(S, i, Length(SubStr)) = SubStr then
    begin
      Result := i;
      Exit;
    end;
  end;
end;

function DefaultStatusDetailText: string;
begin
  Result := LText(
    'First-time setup can take several minutes.',
    'De eerste setup kan enkele minuten duren.',
    'Die erste Einrichtung kann mehrere Minuten dauern.');
end;

function ExtractingStatusDetailText: string;
begin
  Result := LText(
    'Extracting installer components.',
    'Installercomponenten worden uitgepakt.',
    'Installer-Komponenten werden entpackt.') + #13#10 +
    LText(
      'This can take a few minutes on slower disks.',
      'Dit kan enkele minuten duren op tragere schijven.',
      'Dies kann auf langsameren Laufwerken einige Minuten dauern.');
end;

function ExtractStatusDetail(const Text: string): string;
var
  Marker: string;
  P: Integer;
  Tail: string;
  EolPos: Integer;
begin
  Result := '';
  Marker := 'STEMWERK_STATUS detail=';
  P := FindLastPos(Marker, Text);
  if P = 0 then
    Exit;
  Tail := Copy(Text, P + Length(Marker), Length(Text));
  EolPos := Pos(#13, Tail);
  if EolPos = 0 then
    EolPos := Pos(#10, Tail);
  if EolPos > 0 then
    Tail := Copy(Tail, 1, EolPos - 1);
  Result := Trim(Tail);
end;

function LocalizeSetupDetail(const Detail: string): string;
begin
  Result := Detail;
  if Detail = 'Detecting graphics adapters.' then
    Result := LText(Detail, 'Grafische kaarten detecteren.', 'Grafikkarten werden erkannt.');
  if Pos('Downloading models: ', Detail) = 1 then
    Result := LText('Downloading models: ', 'Modellen downloaden: ', 'Modelle werden heruntergeladen: ') + Copy(Detail, 21, MaxInt);
  if Pos('Importing local models: ', Detail) = 1 then
    Result := LText('Importing local models: ', 'Lokale modellen importeren: ', 'Lokale Modelle werden importiert: ') + Copy(Detail, 25, MaxInt);
  if Pos('Installing runtime: ', Detail) = 1 then
    Result := LText('Installing runtime: ', 'Runtime installeren: ', 'Runtime wird installiert: ') + Copy(Detail, 21, MaxInt);
  if Pos('Verifying: ', Detail) = 1 then
    Result := LText('Verifying: ', 'Controleren: ', 'Wird geprüft: ') + Copy(Detail, 12, MaxInt);
  if Pos('Ready: ', Detail) = 1 then
    Result := LText('Ready: ', 'Gereed: ', 'Bereit: ') + Copy(Detail, 8, MaxInt);
  if Pos('Selected processing backend: ', Detail) = 1 then
    Result := LText('Selected processing backend: ', 'Gekozen verwerkingsapparaat: ', 'Gewähltes Verarbeitungsgerät: ') + Copy(Detail, 30, MaxInt);
  if Pos('Failed: ', Detail) = 1 then
    Result := LText('Failed: ', 'Mislukt: ', 'Fehlgeschlagen: ') + Copy(Detail, 9, MaxInt);
end;

function LocalizeStatusDetail(const Detail: string): string;
var
  Prefix, Suffix, PolicyValue: string;
begin
  Result := Detail;
  if Detail = '' then
    Exit;

  if Detail = 'Applying requested pre-setup cleanup.' then
    Result := LText(
      'Applying requested pre-setup cleanup.',
      'Gevraagde opschoning voor de setup wordt toegepast.',
      'Angeforderte Vorab-Bereinigung wird angewendet.')
  else if Detail = 'Removed previous runtime state/logs/venv/cache folders.' then
    Result := LText(
      'Removed previous runtime state/logs/venv/cache folders.',
      'Vorige runtime state/logs/venv/cache-mappen verwijderd.',
      'Vorherige Runtime-Status/Logs/venv/Cache-Ordner entfernt.')
  else if Detail = 'Keeping existing runtime cache and model folders.' then
    Result := LText(
      'Keeping existing runtime cache and model folders.',
      'Bestaande runtime-cache en modelmappen blijven behouden.',
      'Bestehender Runtime-Cache und Modellordner werden beibehalten.')
  else if Detail = 'Installing audio-separator into the venv. This can take several minutes on slower systems or VMs.' then
    Result := LText(
      'Installing audio-separator into the venv. This can take several minutes on slower systems or VMs.',
      'Audio-separator wordt in de venv geinstalleerd. Dit kan enkele minuten duren op tragere systemen of VM''s.',
      'Audio-separator wird in die venv installiert. Das kann auf langsameren Systemen oder VMs einige Minuten dauern.')
  else if Detail = 'Installing audio-separator into the venv. Pip may still be resolving dependencies or unpacking wheels.' then
    Result := LText(
      'Installing audio-separator into the venv. Pip may still be resolving dependencies or unpacking wheels.',
      'Audio-separator wordt in de venv geinstalleerd. Pip kan nog afhankelijkheden oplossen of wheels uitpakken.',
      'Audio-separator wird in die venv installiert. Pip löst möglicherweise noch Abhängigkeiten auf oder entpackt Wheels.')
  else if Detail = 'Installing DirectML runtime packages (torch-directml and onnxruntime-directml).' then
    Result := LText(
      'Installing DirectML runtime packages (torch-directml and onnxruntime-directml).',
      'DirectML-runtimepakketten worden geinstalleerd (torch-directml en onnxruntime-directml).',
      'DirectML-Runtimepakete werden installiert (torch-directml und onnxruntime-directml).')
  else if Detail = 'Installing CUDA-enabled PyTorch packages into the venv.' then
    Result := LText(
      'Installing CUDA-enabled PyTorch packages into the venv.',
      'CUDA-geschikte PyTorch-pakketten worden in de venv geinstalleerd.',
      'CUDA-fähige PyTorch-Pakete werden in die venv installiert.')
  else if Detail = 'Installing the ONNX Runtime package required by the separator backend.' then
    Result := LText(
      'Installing the ONNX Runtime package required by the separator backend.',
      'Het ONNX Runtime-pakket dat nodig is voor de separator-backend wordt geinstalleerd.',
      'Das für das Separator-Backend benötigte ONNX-Runtime-Paket wird installiert.')
  else if Detail = 'Installing the bundled stemwerk-core package into the Python environment.' then
    Result := LText(
      'Installing the bundled stemwerk-core package into the Python environment.',
      'Het meegeleverde stemwerk-core-pakket wordt in de Python-omgeving geinstalleerd.',
      'Das gebündelte stemwerk-core-Paket wird in die Python-Umgebung installiert.')
  else if Detail = 'Creating the Python virtual environment used by STEMwerk.' then
    Result := LText(
      'Creating the Python virtual environment used by STEMwerk.',
      'De door STEMwerk gebruikte Python-virtualenv wordt aangemaakt.',
      'Die von STEMwerk verwendete Python-virtuelle Umgebung wird erstellt.')
  else if Detail = 'Installing Python for the STEMwerk runtime.' then
    Result := LText(
      'Installing Python for the STEMwerk runtime.',
      'Python voor de STEMwerk-runtime wordt geinstalleerd.',
      'Python für die STEMwerk-Runtime wird installiert.')
  else if Detail = 'Installing bundled FFmpeg...' then
    Result := LText(
      'Installing bundled FFmpeg...',
      'Meegeleverde FFmpeg wordt geinstalleerd...',
      'Gebündeltes FFmpeg wird installiert...')
  else if Detail = 'Extracting bundled FFmpeg...' then
    Result := LText(
      'Extracting bundled FFmpeg...',
      'Meegeleverde FFmpeg wordt uitgepakt...',
      'Gebündeltes FFmpeg wird entpackt...')
  else if Detail = 'Downloading FFmpeg...' then
    Result := LText(
      'Downloading FFmpeg...',
      'FFmpeg wordt gedownload...',
      'FFmpeg wird heruntergeladen...')
  else if Detail = 'Extracting FFmpeg...' then
    Result := LText(
      'Extracting FFmpeg...',
      'FFmpeg wordt uitgepakt...',
      'FFmpeg wird entpackt...')
  else if Detail = 'FFmpeg already installed' then
    Result := LText(
      'FFmpeg already installed',
      'FFmpeg is al geinstalleerd',
      'FFmpeg ist bereits installiert')
  else if Detail = 'Preparing Kit Split runtime and offline models. This can take several minutes...' then
    Result := LText(
      'Preparing Kit Split runtime and offline models. This can take several minutes...',
      'De Kit Split-runtime en offline modellen worden voorbereid. Dit kan enkele minuten duren...',
      'Drum-Kit-Separator-Runtime und Offline-Modelle werden vorbereitet. Das kann mehrere Minuten dauern...')
  else if Detail = 'Calculating installed size...' then
    Result := LText(
      'Calculating installed size...',
      'Installatiegrootte wordt berekend...',
      'Installierte Größe wird berechnet...')
  else if Detail = 'Installing separator runtime packages.' then
    Result := LText(
      'Installing separator runtime packages.',
      'Separator-runtimepakketten worden geinstalleerd.',
      'Separator-Runtimepakete werden installiert.')
  else if Detail = 'samplerate dependency is missing. Attempting automatic repair.' then
    Result := LText(
      'samplerate dependency is missing. Attempting automatic repair.',
      'De samplerate-afhankelijkheid ontbreekt. Automatisch herstel wordt geprobeerd.',
      'Die samplerate-Abhängigkeit fehlt. Automatische Reparatur wird versucht.')
  else if Detail = 'samplerate is still missing. Separation may fail for some models; check bootstrap.log for details.' then
    Result := LText(
      'samplerate is still missing. Separation may fail for some models; check bootstrap.log for details.',
      'samplerate ontbreekt nog steeds. Separatie kan voor sommige modellen mislukken; zie bootstrap.log voor details.',
      'samplerate fehlt weiterhin. Die Separation kann bei einigen Modellen fehlschlagen; siehe bootstrap.log für Details.')
  else
  begin
    Result := LocalizeSetupDetail(Detail);
    Prefix := 'PowerShell policy is restrictive (';
    Suffix := '). Manual script runs may need CurrentUser RemoteSigned.';
    if (Pos(Prefix, Detail) = 1) and
       (Length(Detail) > Length(Prefix) + Length(Suffix)) and
       (Copy(Detail, Length(Detail) - Length(Suffix) + 1, Length(Suffix)) = Suffix) then
    begin
      PolicyValue := Copy(Detail, Length(Prefix) + 1,
        Length(Detail) - Length(Prefix) - Length(Suffix));
      Result := LText(
        'PowerShell policy is restrictive (' + PolicyValue + '). Manual script runs may need CurrentUser RemoteSigned.',
        'PowerShell-beleid is restrictief (' + PolicyValue + '). Voor handmatige script-runs is mogelijk CurrentUser RemoteSigned nodig.',
        'PowerShell-Richtlinie ist restriktiv (' + PolicyValue + '). Für manuelle Skriptstarts kann CurrentUser RemoteSigned nötig sein.');
    end;
  end;
end;

function SanitizeStatusUiText(const S: string): string;
var
  i: Integer;
  Ch: Char;
begin
  Result := '';
  for i := 1 to Length(S) do
  begin
    Ch := S[i];
    if (Ch = #9) or (Ch = #10) or (Ch = #13) then
      Result := Result + Ch
    else if (Ord(Ch) >= 32) and (Ord(Ch) <> 127) then
      Result := Result + Ch;
  end;
  Result := Trim(Result);
  if (Result = '?') or (Result = '??') then
    Result := '';
end;

function FilterVisibleLogText(const Text: string): string;
var
  Remaining: string;
  Line: string;
  EolPos: Integer;
  Marker: string;
begin
  Result := '';
  Remaining := Text;
  Marker := 'STEMWERK_STATUS detail=';

  while Remaining <> '' do
  begin
    EolPos := Pos(#13#10, Remaining);
    if EolPos > 0 then
    begin
      Line := Copy(Remaining, 1, EolPos - 1);
      Delete(Remaining, 1, EolPos + 1);
    end
    else
    begin
      EolPos := Pos(#10, Remaining);
      if EolPos > 0 then
      begin
        Line := Copy(Remaining, 1, EolPos - 1);
        Delete(Remaining, 1, EolPos);
      end
      else
      begin
        Line := Remaining;
        Remaining := '';
      end;
    end;

    if Copy(Line, 1, Length(Marker)) <> Marker then
    begin
      if Result <> '' then
        Result := Result + #13#10;
      Result := Result + Line;
    end;
  end;
end;

// STEMwerk_Installer_Windows.ps1 writes one KEY=value file for this page. The
// bars, the text and the log lines all come from the same moment there.
function ProgressValue(const Key: string): string;
var
  P: Integer;
  Tail: string;
begin
  Result := '';
  P := Pos(#10 + Key + '=', ProgressValues);
  if P = 0 then
    Exit;
  Tail := Copy(ProgressValues, P + Length(Key) + 2, MaxInt);
  P := Pos(#10, Tail);
  if P > 0 then
    Tail := Copy(Tail, 1, P - 1);
  Result := Trim(Tail);
end;

procedure ReadProgressFile;
var
  Raw: AnsiString;
  Text: string;
begin
  if not LoadStringFromFile(GetRuntimeBasePath + '\logs\installer_progress.env', Raw) then
    Exit;
  Text := DecodeText(Raw);
  StringChangeEx(Text, #13, '', True);
  if Text <> '' then
    ProgressValues := #10 + Text;
end;

function ProgressStage: Integer;
begin
  Result := StrToIntDef(ProgressValue('STAGE'), 0);
end;

function WholeMiB(const Bytes: Int64): string;
begin
  Result := IntToStr((Bytes + 524288) div 1048576);
end;

function SetupActivityText: string;
var
  Activity: string;
  Total: Int64;
begin
  Activity := ProgressValue('ACTIVITY');
  Total := StrToInt64Def(ProgressValue('TOTAL_BYTES'), 0);
  if (Activity = 'download') and (Total > 0) then
    Result := LText('Downloading model files: ', 'Modelbestanden downloaden: ', 'Modelldateien werden geladen: ') +
      WholeMiB(StrToInt64Def(ProgressValue('DONE_BYTES'), 0)) + LText(' of ', ' van ', ' von ') + WholeMiB(Total) + ' MiB'
  else if Activity = 'download' then
    Result := LText('Downloading model files.', 'Modelbestanden downloaden.', 'Modelldateien werden geladen.')
  else if Activity = 'import' then
    Result := LText('Copying model files from your folder.', 'Modelbestanden uit jouw map kopiëren.', 'Modelldateien werden aus deinem Ordner kopiert.')
  else if Activity = 'runtime' then
    Result := LText('Installing the software. This can take several minutes.', 'Software installeren. Dit kan enkele minuten duren.', 'Software wird installiert. Das kann mehrere Minuten dauern.')
  else if Activity = 'verify' then
    Result := LText('Checking that it works.', 'Controleren of het werkt.', 'Die Funktion wird geprüft.')
  else if Activity = 'ready' then
    Result := LText('Ready.', 'Gereed.', 'Bereit.')
  else
    Result := LText('Checking what is needed.', 'Controleren wat nodig is.', 'Der Bedarf wird geprüft.');
end;

function SetupStatusText: string;
var
  Stage: Integer;
  Id, Detail: string;
begin
  if CancelRequested and (ProgressStage >= 4) then
  begin
    Result := LText('Skipping the graphics card check...', 'De videokaartcontrole overslaan...', 'Die Prüfung der Grafikkarte wird übersprungen...');
    Exit;
  end;
  if CancelRequested then
  begin
    Result := LText('Stopping after the current step...', 'Stoppen na de huidige stap...', 'Abbruch nach dem aktuellen Schritt...') + #13#10 +
      LText('Installed components stay as they are.', 'Geïnstalleerde onderdelen blijven zoals ze zijn.', 'Installierte Komponenten bleiben unverändert.');
    Exit;
  end;
  Detail := '';
  if ProgressValue('DETAIL') <> '' then
    Detail := SanitizeStatusUiText(LocalizeStatusDetail(ProgressValue('DETAIL')));
  Stage := ProgressStage;
  Id := ProgressValue('COMPONENT');
  if Stage = 1 then
    Result := LText('Preparing the folders.', 'Mappen voorbereiden.', 'Ordner werden vorbereitet.')
  else if Stage = 2 then
    Result := LText('Checking Python and FFmpeg.', 'Python en FFmpeg controleren.', 'Python und FFmpeg werden geprüft.') + #13#10 + Detail
  else if (Stage = 3) and (Id = '') then
    Result := LText('Checking the chosen components.', 'Gekozen onderdelen controleren.', 'Ausgewählte Komponenten werden geprüft.')
  else if Stage = 3 then
  begin
    Result := ComponentCopy(Id) + ' (' + ProgressValue('INDEX') + LText(' of ', ' van ', ' von ') + ProgressValue('COUNT') + ')' + #13#10 +
      SetupActivityText;
    if ProgressValue('ACTIVITY') = 'runtime' then
      Result := Result + #13#10 + Detail;
  end
  else if (Stage = 4) and (ProgressValue('ACTIVITY') = 'gpu_check') then
  begin
    Result := LText('Checking the graphics card with the processor.', 'De videokaart controleren met de processor.',
      'Die Grafikkarte wird mit dem Prozessor geprüft.') + #13#10;
    if Id <> '' then
      Result := Result + ComponentCopy(Id) + ' (' + ProgressValue('INDEX') + LText(' of ', ' van ', ' von ') + ProgressValue('COUNT') + ')' + #13#10;
    Result := Result + LText('Once per computer; the first processing then starts at once.',
      'Eenmalig; de eerste verwerking begint dan meteen.',
      'Nur einmal; die erste Verarbeitung beginnt dann sofort.');
  end
  else if Stage = 4 then
    Result := LText('Final check: measuring the installed size.', 'Eindcontrole: installatiegrootte bepalen.', 'Abschlussprüfung: installierte Größe wird ermittelt.')
  else
    Result := ExtractingStatusDetailText;
end;

procedure SetStepLabelState(L: TNewStaticText; Active: Boolean; BaseColor: Integer);
begin
  if L = nil then Exit;
  if Active then
  begin
    L.Font.Style := [fsBold];
    ApplyBrandTextColor(L, BaseColor);
  end
  else
  begin
    L.Font.Style := [];
    // Deliberately dimmed "not yet / done" state, so it needs a colour that
    // reads on both styles (>= 4.7:1), not the style's full text colour.
    if not HighContrastActive then
    begin
      L.StyleElements := L.StyleElements - [seFont];
      if IsDarkInstallMode then
        L.Font.Color := RGBColor(150, 150, 150)
      else
        L.Font.Color := RGBColor(110, 110, 110);
    end;
  end;
end;

procedure SetStepBarState(TrackPanel, FillPanel: TPanel; Step, ActiveStep, FillColor: Integer);
// The current step fills as far as it really is, with a sliver when it has just begun.
var
  TargetWidth: Integer;
begin
  if (TrackPanel = nil) or (FillPanel = nil) then Exit;
  // Painted bars, not text: seClient is dropped so the dark style keeps the
  // colours; the empty track follows the style's lightness, and every fill
  // stays >= 3.4:1 against its track on both styles.
  TrackPanel.StyleElements := TrackPanel.StyleElements - [seClient];
  FillPanel.StyleElements := FillPanel.StyleElements - [seClient];
  if IsDarkInstallMode then
    TrackPanel.Color := RGBColor(48, 48, 48)
  else
    TrackPanel.Color := RGBColor(232, 232, 232);
  FillPanel.Color := BrandTextColor(FillColor);
  if (ActiveStep > 0) and (Step < ActiveStep) then
    TargetWidth := TrackPanel.Width
  else if Step = ActiveStep then
  begin
    TargetWidth := (TrackPanel.Width * StrToIntDef(ProgressValue('STEP_PERCENT'), 0)) div 100;
    if TargetWidth < TrackPanel.Width div 10 then
      TargetWidth := TrackPanel.Width div 10;
  end
  else
    TargetWidth := 0;
  FillPanel.Width := TargetWidth;
  FillPanel.Visible := TargetWidth > 0;
end;

procedure UpdateStepLegend;
var
  Step: Integer;
begin
  Step := ProgressStage;
  if Step > 0 then
    LastStep := Step
  else
    Step := LastStep;
  SetStepLabelState(StepLabelS, Step = 1, RGBColor(255, 100, 100));
  SetStepLabelState(StepLabelT, Step = 2, RGBColor(100, 200, 255));
  SetStepLabelState(StepLabelE, Step = 3, RGBColor(150, 100, 255));
  SetStepLabelState(StepLabelM, Step = 4, RGBColor(100, 255, 150));
  SetStepBarState(StepTrackS, StepFillS, 1, Step, RGBColor(255, 100, 100));
  SetStepBarState(StepTrackT, StepFillT, 2, Step, RGBColor(100, 200, 255));
  SetStepBarState(StepTrackE, StepFillE, 3, Step, RGBColor(150, 100, 255));
  SetStepBarState(StepTrackM, StepFillM, 4, Step, RGBColor(100, 255, 150));
end;

procedure UpdateProgressGauge(const Text: string);
var
  P: Integer;
begin
  P := StrToIntDef(ProgressValue('PERCENT'), -1);
  if FindLastPos('BOOTSTRAP COMPLETE', Uppercase(Text)) > 0 then
    P := 100;
  if P < 0 then Exit;
  if P <> LastProgress then
  begin
    LastProgress := P;
    WizardForm.ProgressGauge.Max := 100;
    WizardForm.ProgressGauge.Position := P;
  end;
end;

// The last step only measures, except for the graphics card check, which may be skipped.
function CanCancelNow: Boolean;
begin
  Result := (ProgressStage < 4) or (ProgressValue('ACTIVITY') = 'gpu_check');
end;

procedure InstallCancelClick(Sender: TObject);
var
  Answer: Integer;
  Question: string;
begin
  if CancelAsking or CancelRequested or not CanCancelNow then
    Exit;
  // The page keeps updating behind the question. This stops a second click.
  CancelAsking := True;
  if ProgressStage >= 4 then
    Question := LText(
       'Skip the graphics card check?' + #13#10 + #13#10 + 'STEMwerk is installed. The first processing in REAPER then does this check.',
       'De videokaartcontrole overslaan?' + #13#10 + #13#10 + 'STEMwerk is geïnstalleerd. De eerste verwerking in REAPER doet de controle dan.',
       'Die Prüfung der Grafikkarte überspringen?' + #13#10 + #13#10 + 'STEMwerk ist installiert. Die erste Verarbeitung in REAPER führt die Prüfung dann aus.')
  else
    Question := LText(
       'Stop the installation?' + #13#10 + #13#10 + 'Components that are already installed stay as they are. Unfinished downloads are removed. A software installation that is running is finished first. Run Setup again to continue.',
       'De installatie stoppen?' + #13#10 + #13#10 + 'Onderdelen die al geïnstalleerd zijn blijven zoals ze zijn. Onvolledige downloads worden verwijderd. Een lopende software-installatie wordt eerst afgemaakt. Start Setup opnieuw om verder te gaan.',
       'Die Installation abbrechen?' + #13#10 + #13#10 + 'Bereits installierte Komponenten bleiben unverändert. Unvollständige Downloads werden entfernt. Eine laufende Software-Installation wird zuerst abgeschlossen. Starte Setup erneut, um fortzufahren.');
  Answer := SuppressibleMsgBox(Question, mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO);
  CancelAsking := False;
  if (Answer <> IDYES) or not CanCancelNow then
    Exit;
  CancelRequested := True;
  SaveStringToFile(GetRuntimeBasePath + '\state\installer_cancel.flag', 'cancel', False);
  WizardForm.CancelButton.Enabled := False;
  if StatusDetailLabel <> nil then
    StatusDetailLabel.Caption := SetupStatusText;
end;

// Setup disables Cancel, and the whole window, while its script runs. The
// script can stop safely, so both are offered again once it reports where it is.
procedure OfferCancel;
begin
  if WizardSilent or CancelAsking or (ProgressStage = 0) then
    Exit;
  if not CancelHooked then
  begin
    CancelHooked := True;
    WizardForm.CancelButton.OnClick := @InstallCancelClick;
  end;
  WizardForm.CancelButton.Visible := True;
  WizardForm.CancelButton.Enabled := (not CancelRequested) and CanCancelNow;
  // An enabled button in a disabled window still ignores the mouse.
  if WizardForm.CancelButton.Enabled then
    EnableWindow(WizardForm.Handle, True);
end;

procedure UpdateProgressOverlay(WaitingForBootstrap: Boolean);
var
  CaptionText: string;
begin
  if ProgressOverlayLabel = nil then Exit;
  if WaitingForBootstrap then
    CaptionText := LText(
      'Extracting installer components...',
      'Installercomponenten worden uitgepakt...',
      'Installer-Komponenten werden entpackt...')
  else
    CaptionText := '';

  if CaptionText = '' then
  begin
    ProgressOverlayLabel.Visible := False;
    Exit;
  end;

  ProgressOverlayLabel.Caption := CaptionText;
  ProgressOverlayLabel.Left := WizardForm.ProgressGauge.Left +
    (WizardForm.ProgressGauge.Width - ProgressOverlayLabel.Width) div 2;
  ProgressOverlayLabel.Top := WizardForm.ProgressGauge.Top + ScaleY(3);
  ProgressOverlayLabel.Visible := True;
  ProgressOverlayLabel.BringToFront;
end;

function ReadLogTail(const FileName: string; MaxChars: Integer): string;
var
  S: AnsiString;
  T: string;
begin
  Result := '';
  if LoadStringFromFile(FileName, S) then
  begin
    T := DecodeText(S);
    if (MaxChars > 0) and (Length(T) > MaxChars) then
      Result := Copy(T, Length(T) - MaxChars + 1, MaxChars)
    else
      Result := T;
  end;
end;

// The log file stays English for support. The page shows the same step and
// component names as the bars and the text above it.
function LocalizedSetupLog(const Text: string): string;
var
  I, N: Integer;
  Name: string;
begin
  Result := Text;
  if ActiveLanguage = 'english' then
    Exit;
  StringChangeEx(Result, '[1/4] Preparing', '[1/4] ' + LText('Preparing', 'Voorbereiden', 'Vorbereiten'), True);
  StringChangeEx(Result, '[2/4] Python and FFmpeg', '[2/4] ' + LText('Python and FFmpeg', 'Python en FFmpeg', 'Python und FFmpeg'), True);
  StringChangeEx(Result, '[3/4] Components', '[3/4] ' + LText('Components', 'Onderdelen', 'Komponenten'), True);
  StringChangeEx(Result, '[4/4] Final check', '[4/4] ' + LText('Final check', 'Eindcontrole', 'Abschlussprüfung'), True);
  for I := 0 to 3 do
  begin
    case ComponentId(I) of
      'normal_stems': Name := 'Stem Split';
      'drum_separation': Name := 'Kit Split';
      'vocals_hq': Name := 'Vocals HQ';
      'vocal_dereverb': Name := 'Vocals De-Reverb';
    else
      Continue;
    end;
    StringChangeEx(Result, '  ' + Name + ' (', '  ' + ComponentCopy(ComponentId(I)) + ' (', True);
  end;
  for N := 1 to 4 do
    for I := 1 to N do
      StringChangeEx(Result, '(' + IntToStr(I) + ' of ' + IntToStr(N) + '): ',
        '(' + IntToStr(I) + LText(' of ', ' van ', ' von ') + IntToStr(N) + '): ', True);
  StringChangeEx(Result, '): checking', '): ' + LText('checking', 'controleren', 'wird geprüft'), True);
  StringChangeEx(Result, '): verifying', '): ' + LText('verifying', 'controleren of het werkt', 'Funktion wird geprüft'), True);
  StringChangeEx(Result, '): downloading model files', '): ' + LText('downloading model files', 'modelbestanden downloaden', 'Modelldateien werden geladen'), True);
  StringChangeEx(Result, '): copying model files from your folder', '): ' + LText('copying model files from your folder', 'modelbestanden uit jouw map kopiëren', 'Modelldateien werden aus deinem Ordner kopiert'), True);
  StringChangeEx(Result, '): installing the software', '): ' + LText('installing the software', 'software installeren', 'Software wird installiert'), True);
  StringChangeEx(Result, '): ready', '): ' + LText('ready', 'gereed', 'bereit'), True);
end;

procedure UpdateLogMemo;
var
  Path, Text, VisibleText: string;
  WaitingForBootstrap: Boolean;
  WasAtBottom: Boolean;
  Keep: Boolean;
  FirstLine, SelectionStart, SelectionLength: Integer;
begin
  WasAtBottom := MemoIsAtBottom(LogMemo);
  Path := GetLogPath;
  // The whole log: with only its end, the lines somebody is reading would move.
  Text := ReadLogTail(Path, 0);
  WaitingForBootstrap := Text = '';
  if Text = '' then
    Text := LText(
              'Extracting installer components...',
              'Installercomponenten worden uitgepakt...',
              'Installer-Komponenten werden entpackt...') + #13#10 +
            LText(
              'Waiting for bootstrap log at:',
              'Wachten op bootstrap-log op:',
              'Warte auf Bootstrap-Log unter:') + #13#10 + Path + #13#10 +
            LText(
              'Installer will update this view automatically... after extraction.',
              'Installer werkt dit venster automatisch bij... na het uitpakken.',
              'Der Installer aktualisiert diese Ansicht automatisch... nach dem Entpacken.');
  VisibleText := LocalizedSetupLog(FilterVisibleLogText(Text));
  if VisibleText <> LastLogText then
  begin
    LastLogText := VisibleText;
    // Somebody who scrolled up or selected text keeps that place.
    Keep := (LogMemo.Lines.Count > 0) and ((not WasAtBottom) or (LogMemo.SelLength > 0));
    FirstLine := SendMessage(LogMemo.Handle, EM_GETFIRSTVISIBLELINE, 0, 0);
    SelectionStart := LogMemo.SelStart;
    SelectionLength := LogMemo.SelLength;
    LogMemo.Lines.Text := VisibleText;
    if Keep then
    begin
      LogMemo.SelStart := SelectionStart;
      LogMemo.SelLength := SelectionLength;
      SendMessage(LogMemo.Handle, EM_LINESCROLL, 0,
        FirstLine - SendMessage(LogMemo.Handle, EM_GETFIRSTVISIBLELINE, 0, 0));
    end
    else
      SendMessage(LogMemo.Handle, WM_VSCROLL, SB_BOTTOM, 0);
  end;
  ReadProgressFile;
  if StatusDetailLabel <> nil then
  begin
    if ProgressStage > 0 then
      StatusDetailLabel.Caption := SetupStatusText
    else if WaitingForBootstrap then
      StatusDetailLabel.Caption := ExtractingStatusDetailText
    else
      StatusDetailLabel.Caption := DefaultStatusDetailText;
  end;
  UpdateProgressOverlay(WaitingForBootstrap);
  UpdateProgressGauge(Text);
  UpdateStepLegend;
  OfferCancel;
end;

procedure LogTimerTick(Sender: TObject);
begin
  UpdateLogMemo;
end;

procedure LogTimerProcThunk(hWnd, uMsg, idEvent, dwTime: LongInt);
begin
  UpdateLogMemo;
end;

// Title hierarchy shared by the Welcome and Finished pages: the product name
// with the brand's coloured S-T-E-M letters (the same colours the wizard
// bitmap and the installing-page legend already use), returning the
// wordmark's bottom edge so callers can stack the tagline beneath it.
function CreateBrandWordmark(Parent: TWinControl; ALeft, ATop, AFontSize: Integer): Integer;
var
  Parts: array[0..4] of string;
  Colors: array[0..4] of Integer;
  L: TNewStaticText;
  i, x: Integer;
begin
  Parts[0] := 'S'; Colors[0] := RGBColor(255, 100, 100);
  Parts[1] := 'T'; Colors[1] := RGBColor(100, 200, 255);
  Parts[2] := 'E'; Colors[2] := RGBColor(150, 100, 255);
  Parts[3] := 'M'; Colors[3] := RGBColor(100, 255, 150);
  Parts[4] := 'werk'; Colors[4] := 0;
  x := ALeft;
  Result := ATop;
  for i := 0 to 4 do
  begin
    L := TNewStaticText.Create(WizardForm);
    L.Parent := Parent;
    L.AutoSize := True;
    L.Font.Size := AFontSize;
    L.Font.Style := [fsBold];
    // "werk" keeps the style's own text colour (black on light, light on dark).
    if i < 4 then
      ApplyBrandTextColor(L, Colors[i]);
    L.Caption := Parts[i];
    L.Left := x;
    L.Top := ATop;
    x := L.Left + L.Width;
    if L.Top + L.Height > Result then
      Result := L.Top + L.Height;
  end;
end;

function CreateTaglineLabel(Parent: TWinControl; ALeft, ATop: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := Parent;
  Result.AutoSize := True;
  Result.Font.Size := 10;
  Result.Caption := '{#MyAppTagline}';
  Result.Left := ALeft;
  Result.Top := ATop;
end;

// Finished-page text in the style's own colours (no fixed text colour).
function CreateFinishedText(const ACaption: string; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := WizardForm.FinishedPage;
  Result.AutoSize := True;
  Result.Caption := ACaption;
  if Bold then
    Result.Font.Style := [fsBold];
end;

procedure FinishedOpenClick(Sender: TObject);
var
  i: Integer;
  ErrorCode: Integer;
begin
  for i := 0 to 3 do
    if Sender = FinishedOpenButtons[i] then
      ShellExec('', FinishedPathEdits[i].Text, '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;

procedure InitializeWizard;
var
  PageW: Integer;
  ColumnGap: Integer;
  ColumnW: Integer;
  BarTop: Integer;
  x: Integer;
  y: Integer;
  StepTop: Integer;
  WelcomeX: Integer;
  WelcomeY: Integer;
  WelcomeTitleY: Integer;
  TasksX: Integer;
  TasksY: Integer;
  TasksWelcomeStemS: TNewStaticText;
  TasksWelcomeStemT: TNewStaticText;
  TasksWelcomeStemE: TNewStaticText;
  TasksWelcomeStemM: TNewStaticText;
  TasksWelcomeSuffixLabel: TNewStaticText;
  TitleBottom: Integer;
  Tagline: TNewStaticText;
  i: Integer;
begin
  WelcomeX := ScaleX(16);
  WelcomeTitleY := ScaleY(16);
  WizardForm.Caption := '{#MyAppName} Setup ' + VersionTag;
  ApplyUnifiedWizardBranding;
  CreateComponentPages;
  FixLicenseVersionDisplay;

  if WizardForm.WelcomeLabel1 <> nil then
  begin
    WelcomeX := WizardForm.WelcomeLabel1.Left;
    WelcomeTitleY := WizardForm.WelcomeLabel1.Top;
    WizardForm.WelcomeLabel1.Visible := False;

    TitleBottom := CreateBrandWordmark(WizardForm.WelcomePage, WelcomeX, WelcomeTitleY, 15);
    Tagline := CreateTaglineLabel(WizardForm.WelcomePage, WelcomeX, TitleBottom + ScaleY(2));
    WelcomeY := Tagline.Top + Tagline.Height + ScaleY(14);
  end
  else
    WelcomeY := WelcomeTitleY;

  if WizardForm.WelcomeLabel2 <> nil then
    WizardForm.WelcomeLabel2.Visible := False;

  WelcomeInfoLabel := TNewStaticText.Create(WizardForm);
  WelcomeInfoLabel.Parent := WizardForm.WelcomePage;
  WelcomeInfoLabel.AutoSize := False;
  WelcomeInfoLabel.WordWrap := True;
  WelcomeInfoLabel.Font.Size := 9;
  WelcomeInfoLabel.Left := WelcomeX;
  WelcomeInfoLabel.Top := WelcomeY;
  WelcomeInfoLabel.Width := WizardForm.WelcomePage.ClientWidth - WelcomeX - ScaleX(10);
  // Was a fixed ScaleY(120) box: at 9pt the EN copy alone needs ~14-15 wrapped
  // lines (more for NL/DE), so the last bullet and the Tip line were clipped
  // with no scrollbar to reveal them. Filling the actual remaining page height
  // (the same ClientHeight-minus-Top pattern already used for LogMemo below)
  // removes the fixed ceiling instead of just shrinking the symptom.
  WelcomeInfoLabel.Height := WizardForm.WelcomePage.ClientHeight - WelcomeY - ScaleY(12);
  WelcomeInfoLabel.Caption :=
    LText('Version: ', 'Versie: ', 'Version: ') + VersionTag + #13#10 +
    LText('Build date: ', 'Builddatum: ', 'Build-Datum: ') + '{#MyBuildDate}' + #13#10 + #13#10 +
    LText(
      'This installer will guide you through installing or repairing STEMwerk.',
      'Deze installer begeleidt je bij het installeren of herstellen van STEMwerk.',
      'Dieser Installer führt dich durch die Installation oder Reparatur von STEMwerk.') + #13#10 + #13#10 +
    LText(
      'In the next steps it will:',
      'In de volgende stappen zal het:',
      'In den nächsten Schritten wird:') + #13#10 +
    LText(
      '- Install or update the REAPER STEMwerk scripts.',
      '- De REAPER STEMwerk scripts installeren of bijwerken.',
      '- Die REAPER STEMwerk Skripte installieren oder aktualisieren.') + #13#10 +
    LText(
      '- Prepare or repair the STEMwerk runtime.',
      '- De STEMwerk-runtime voorbereiden of herstellen.',
      '- Die STEMwerk-Runtime vorbereiten oder reparieren.') + #13#10 +
    LText(
      '- Optionally clean previous runtime state and cache. Downloaded models are kept.',
      '- Optioneel de vorige runtime-status en cache opschonen. Gedownloade modellen blijven behouden.',
      '- Optional den vorherigen Runtime-Status und Cache bereinigen. Heruntergeladene Modelle bleiben erhalten.') + #13#10 + #13#10 +
    LText(
      'Tip: after setup, use "Open setup log" to review exactly what was done.',
      'Tip: gebruik na setup "Open setup-log" om precies te zien wat is gedaan.',
      'Tipp: Nach dem Setup "Setup-Log öffnen" nutzen, um genau zu sehen, was gemacht wurde.');

  if WizardForm.SelectTasksLabel <> nil then
  begin
    TasksWelcomeLabel := TNewStaticText.Create(WizardForm);
    TasksWelcomeLabel.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeLabel.AutoSize := True;
    TasksWelcomeLabel.Font.Size := 14;
    TasksWelcomeLabel.Font.Style := [fsBold];
    TasksWelcomeLabel.Caption := LText('Welcome to ', 'Welkom bij ', 'Willkommen beim ');
    TasksWelcomeLabel.Left := WizardForm.SelectTasksLabel.Left;
    TasksWelcomeLabel.Top := WizardForm.SelectTasksLabel.Top;
    x := TasksWelcomeLabel.Left + TasksWelcomeLabel.Width;

    TasksWelcomeStemS := TNewStaticText.Create(WizardForm);
    TasksWelcomeStemS.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeStemS.AutoSize := True;
    TasksWelcomeStemS.Font.Size := 14;
    TasksWelcomeStemS.Font.Style := [fsBold];
    ApplyBrandTextColor(TasksWelcomeStemS, RGBColor(255, 100, 100));
    TasksWelcomeStemS.Caption := 'S';
    TasksWelcomeStemS.Left := x;
    TasksWelcomeStemS.Top := TasksWelcomeLabel.Top;
    x := TasksWelcomeStemS.Left + TasksWelcomeStemS.Width;

    TasksWelcomeStemT := TNewStaticText.Create(WizardForm);
    TasksWelcomeStemT.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeStemT.AutoSize := True;
    TasksWelcomeStemT.Font.Size := 14;
    TasksWelcomeStemT.Font.Style := [fsBold];
    ApplyBrandTextColor(TasksWelcomeStemT, RGBColor(100, 200, 255));
    TasksWelcomeStemT.Caption := 'T';
    TasksWelcomeStemT.Left := x;
    TasksWelcomeStemT.Top := TasksWelcomeLabel.Top;
    x := TasksWelcomeStemT.Left + TasksWelcomeStemT.Width;

    TasksWelcomeStemE := TNewStaticText.Create(WizardForm);
    TasksWelcomeStemE.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeStemE.AutoSize := True;
    TasksWelcomeStemE.Font.Size := 14;
    TasksWelcomeStemE.Font.Style := [fsBold];
    ApplyBrandTextColor(TasksWelcomeStemE, RGBColor(150, 100, 255));
    TasksWelcomeStemE.Caption := 'E';
    TasksWelcomeStemE.Left := x;
    TasksWelcomeStemE.Top := TasksWelcomeLabel.Top;
    x := TasksWelcomeStemE.Left + TasksWelcomeStemE.Width;

    TasksWelcomeStemM := TNewStaticText.Create(WizardForm);
    TasksWelcomeStemM.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeStemM.AutoSize := True;
    TasksWelcomeStemM.Font.Size := 14;
    TasksWelcomeStemM.Font.Style := [fsBold];
    ApplyBrandTextColor(TasksWelcomeStemM, RGBColor(100, 255, 150));
    TasksWelcomeStemM.Caption := 'M';
    TasksWelcomeStemM.Left := x;
    TasksWelcomeStemM.Top := TasksWelcomeLabel.Top;
    x := TasksWelcomeStemM.Left + TasksWelcomeStemM.Width;

    TasksWelcomeSuffixLabel := TNewStaticText.Create(WizardForm);
    TasksWelcomeSuffixLabel.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeSuffixLabel.AutoSize := True;
    TasksWelcomeSuffixLabel.Font.Size := 14;
    TasksWelcomeSuffixLabel.Font.Style := [fsBold];
    TasksWelcomeSuffixLabel.Caption := 'werk SETUP';
    TasksWelcomeSuffixLabel.Left := x;
    TasksWelcomeSuffixLabel.Top := TasksWelcomeLabel.Top;

    TasksWelcomeSubLabel := TNewStaticText.Create(WizardForm);
    TasksWelcomeSubLabel.Parent := WizardForm.SelectTasksPage;
    TasksWelcomeSubLabel.AutoSize := True;
    TasksWelcomeSubLabel.Font.Size := 9;
    TasksWelcomeSubLabel.Caption := LText(
      'Choose cleanup options for old runtime files before continuing.',
      'Kies opschoonopties voor oude runtimebestanden voordat je doorgaat.',
      'Vor dem Fortfahren Bereinigungsoptionen für alte Runtime-Dateien wählen.');
    TasksWelcomeSubLabel.Left := TasksWelcomeLabel.Left;
    TasksWelcomeSubLabel.Top := TasksWelcomeLabel.Top + TasksWelcomeLabel.Height + ScaleY(4);

    WizardForm.SelectTasksLabel.Font.Size := 10;
    WizardForm.SelectTasksLabel.Font.Style := [fsBold];
    WizardForm.SelectTasksLabel.Caption := LText(
      'Cleanup options before setup. Select what should be removed from previous installs.',
      'Opschoonopties voor setup. Kies wat verwijderd moet worden van eerdere installaties.',
      'Bereinigungsoptionen vor dem Setup. Auswählen, was von früheren Installationen entfernt werden soll.');
    WizardForm.SelectTasksLabel.Top := TasksWelcomeSubLabel.Top + TasksWelcomeSubLabel.Height + ScaleY(10);
  end;

  TasksX := WizardForm.SelectTasksLabel.Left;
  TasksY := WizardForm.SelectTasksLabel.Top + WizardForm.SelectTasksLabel.Height + ScaleY(8);

  TasksBrandLabel := TNewStaticText.Create(WizardForm);
  TasksBrandLabel.Parent := WizardForm.SelectTasksPage;
  TasksBrandLabel.AutoSize := True;
  TasksBrandLabel.Font.Size := 13;
  TasksBrandLabel.Font.Style := [fsBold];
  TasksBrandLabel.Caption := LText('STEMwerk cleanup', 'STEMwerk opschonen', 'STEMwerk bereinigen');
  TasksBrandLabel.Left := TasksX;
  TasksBrandLabel.Top := TasksY;

  TasksInfoLabel := TNewStaticText.Create(WizardForm);
  TasksInfoLabel.Parent := WizardForm.SelectTasksPage;
  TasksInfoLabel.AutoSize := True;
  TasksInfoLabel.Font.Size := 8;
  TasksInfoLabel.Caption := LText(
    'Safe default: leave this unchecked. Downloaded models are always kept by this installer.',
    'Veilige standaard: laat dit uitgevinkt. Gedownloade modellen blijven altijd behouden door deze installer.',
    'Sichere Standardeinstellung: abgewählt lassen. Heruntergeladene Modelle bleiben durch diesen Installer immer erhalten.');
  TasksInfoLabel.Left := TasksX;
  TasksInfoLabel.Top := TasksY + ScaleY(20);

  if WizardForm.TasksList <> nil then
    WizardForm.TasksList.Top := TasksInfoLabel.Top + TasksInfoLabel.Height + ScaleY(10);

  WizardForm.StatusLabel.Visible := False;
  if WizardForm.FilenameLabel <> nil then
    WizardForm.FilenameLabel.Visible := False;
  y := WizardForm.StatusLabel.Top - ScaleY(18);
  PageW := WizardForm.InstallingPage.ClientWidth;
  ColumnGap := ScaleX(10);
  ColumnW := (PageW - (ColumnGap * 3)) div 4;

  StatusPrefixLabel := TNewStaticText.Create(WizardForm);
  StatusPrefixLabel.Parent := WizardForm.InstallingPage;
  StatusPrefixLabel.AutoSize := True;
  StatusPrefixLabel.Font.Size := 12;
  StatusPrefixLabel.Font.Style := [fsBold];
  StatusPrefixLabel.Caption := 'Preparing ';
  StatusPrefixLabel.Left := WizardForm.StatusLabel.Left;
  StatusPrefixLabel.Top := y;
  x := StatusPrefixLabel.Left + StatusPrefixLabel.Width;

  StatusStemS := TNewStaticText.Create(WizardForm);
  StatusStemS.Parent := WizardForm.InstallingPage;
  StatusStemS.AutoSize := True;
  StatusStemS.Font.Size := 12;
  StatusStemS.Font.Style := [fsBold];
  ApplyBrandTextColor(StatusStemS, RGBColor(255, 100, 100));
  StatusStemS.Caption := 'S';
  StatusStemS.Left := x;
  StatusStemS.Top := y;
  x := StatusStemS.Left + StatusStemS.Width;

  StatusStemT := TNewStaticText.Create(WizardForm);
  StatusStemT.Parent := WizardForm.InstallingPage;
  StatusStemT.AutoSize := True;
  StatusStemT.Font.Size := 12;
  StatusStemT.Font.Style := [fsBold];
  ApplyBrandTextColor(StatusStemT, RGBColor(100, 200, 255));
  StatusStemT.Caption := 'T';
  StatusStemT.Left := x;
  StatusStemT.Top := y;
  x := StatusStemT.Left + StatusStemT.Width;

  StatusStemE := TNewStaticText.Create(WizardForm);
  StatusStemE.Parent := WizardForm.InstallingPage;
  StatusStemE.AutoSize := True;
  StatusStemE.Font.Size := 12;
  StatusStemE.Font.Style := [fsBold];
  ApplyBrandTextColor(StatusStemE, RGBColor(150, 100, 255));
  StatusStemE.Caption := 'E';
  StatusStemE.Left := x;
  StatusStemE.Top := y;
  x := StatusStemE.Left + StatusStemE.Width;

  StatusStemM := TNewStaticText.Create(WizardForm);
  StatusStemM.Parent := WizardForm.InstallingPage;
  StatusStemM.AutoSize := True;
  StatusStemM.Font.Size := 12;
  StatusStemM.Font.Style := [fsBold];
  ApplyBrandTextColor(StatusStemM, RGBColor(100, 255, 150));
  StatusStemM.Caption := 'M';
  StatusStemM.Left := x;
  StatusStemM.Top := y;
  x := StatusStemM.Left + StatusStemM.Width;

  StatusSuffixLabel := TNewStaticText.Create(WizardForm);
  StatusSuffixLabel.Parent := WizardForm.InstallingPage;
  StatusSuffixLabel.AutoSize := True;
  StatusSuffixLabel.Font.Style := [fsBold];
  StatusSuffixLabel.Font.Size := 12;
  StatusSuffixLabel.Caption := 'werk runtime ' + VersionTag;
  StatusSuffixLabel.Left := x;
  StatusSuffixLabel.Top := y;

  StatusDetailLabel := TNewStaticText.Create(WizardForm);
  StatusDetailLabel.Parent := WizardForm.InstallingPage;
  StatusDetailLabel.AutoSize := False;
  StatusDetailLabel.WordWrap := True;
  StatusDetailLabel.Font.Size := 9;
  StatusDetailLabel.Caption := DefaultStatusDetailText;
  StatusDetailLabel.Left := WizardForm.StatusLabel.Left;
  StatusDetailLabel.Top := y + ScaleY(18);
  StatusDetailLabel.Width := PageW - StatusDetailLabel.Left - ScaleX(8);
  if StatusDetailLabel.Width < ScaleX(280) then
    StatusDetailLabel.Width := ScaleX(280);
  StatusDetailLabel.Height := ScaleY(72);

  StepTop := StatusDetailLabel.Top + StatusDetailLabel.Height + ScaleY(8);
  BarTop := StepTop + ScaleY(18);

  StepLabelS := TNewStaticText.Create(WizardForm);
  StepLabelS.Parent := WizardForm.InstallingPage;
  StepLabelS.AutoSize := False;
  StepLabelS.Width := ColumnW;
  StepLabelS.Height := ScaleY(16);
  StepLabelS.Font.Size := 9;
  StepLabelS.Caption := '1. ' + LText('Preparing', 'Voorbereiden', 'Vorbereiten');
  StepLabelS.Left := 0;
  StepLabelS.Top := StepTop;

  StepTrackS := TPanel.Create(WizardForm);
  StepTrackS.Parent := WizardForm.InstallingPage;
  StepTrackS.Left := 0;
  StepTrackS.Top := BarTop;
  StepTrackS.Width := ColumnW;
  StepTrackS.Height := ScaleY(12);
  StepTrackS.Caption := '';
  StepTrackS.ParentBackground := False;
  StepTrackS.BevelInner := bvNone;
  StepTrackS.BevelOuter := bvNone;

  StepFillS := TPanel.Create(WizardForm);
  StepFillS.Parent := StepTrackS;
  StepFillS.Left := 0;
  StepFillS.Top := 0;
  StepFillS.Width := 0;
  StepFillS.Height := StepTrackS.Height;
  StepFillS.Caption := '';
  StepFillS.ParentBackground := False;
  StepFillS.BevelInner := bvNone;
  StepFillS.BevelOuter := bvNone;
  StepFillS.Color := RGBColor(255, 100, 100);

  StepLabelT := TNewStaticText.Create(WizardForm);
  StepLabelT.Parent := WizardForm.InstallingPage;
  StepLabelT.AutoSize := False;
  StepLabelT.Width := ColumnW;
  StepLabelT.Height := ScaleY(16);
  StepLabelT.Font.Size := 9;
  StepLabelT.Caption := '2. ' + LText('Python and FFmpeg', 'Python en FFmpeg', 'Python und FFmpeg');
  StepLabelT.Left := ColumnW + ColumnGap;
  StepLabelT.Top := StepTop;

  StepTrackT := TPanel.Create(WizardForm);
  StepTrackT.Parent := WizardForm.InstallingPage;
  StepTrackT.Left := ColumnW + ColumnGap;
  StepTrackT.Top := BarTop;
  StepTrackT.Width := ColumnW;
  StepTrackT.Height := ScaleY(12);
  StepTrackT.Caption := '';
  StepTrackT.ParentBackground := False;
  StepTrackT.BevelInner := bvNone;
  StepTrackT.BevelOuter := bvNone;

  StepFillT := TPanel.Create(WizardForm);
  StepFillT.Parent := StepTrackT;
  StepFillT.Left := 0;
  StepFillT.Top := 0;
  StepFillT.Width := 0;
  StepFillT.Height := StepTrackT.Height;
  StepFillT.Caption := '';
  StepFillT.ParentBackground := False;
  StepFillT.BevelInner := bvNone;
  StepFillT.BevelOuter := bvNone;
  StepFillT.Color := RGBColor(100, 200, 255);

  StepLabelE := TNewStaticText.Create(WizardForm);
  StepLabelE.Parent := WizardForm.InstallingPage;
  StepLabelE.AutoSize := False;
  StepLabelE.Width := ColumnW;
  StepLabelE.Height := ScaleY(16);
  StepLabelE.Font.Size := 9;
  StepLabelE.Caption := '3. ' + LText('Components', 'Onderdelen', 'Komponenten');
  StepLabelE.Left := (ColumnW + ColumnGap) * 2;
  StepLabelE.Top := StepTop;

  StepTrackE := TPanel.Create(WizardForm);
  StepTrackE.Parent := WizardForm.InstallingPage;
  StepTrackE.Left := (ColumnW + ColumnGap) * 2;
  StepTrackE.Top := BarTop;
  StepTrackE.Width := ColumnW;
  StepTrackE.Height := ScaleY(12);
  StepTrackE.Caption := '';
  StepTrackE.ParentBackground := False;
  StepTrackE.BevelInner := bvNone;
  StepTrackE.BevelOuter := bvNone;

  StepFillE := TPanel.Create(WizardForm);
  StepFillE.Parent := StepTrackE;
  StepFillE.Left := 0;
  StepFillE.Top := 0;
  StepFillE.Width := 0;
  StepFillE.Height := StepTrackE.Height;
  StepFillE.Caption := '';
  StepFillE.ParentBackground := False;
  StepFillE.BevelInner := bvNone;
  StepFillE.BevelOuter := bvNone;
  StepFillE.Color := RGBColor(150, 100, 255);

  StepLabelM := TNewStaticText.Create(WizardForm);
  StepLabelM.Parent := WizardForm.InstallingPage;
  StepLabelM.AutoSize := False;
  StepLabelM.Width := ColumnW;
  StepLabelM.Height := ScaleY(16);
  StepLabelM.Font.Size := 9;
  StepLabelM.Caption := '4. ' + LText('Final check', 'Eindcontrole', 'Abschlussprüfung');
  StepLabelM.Left := (ColumnW + ColumnGap) * 3;
  StepLabelM.Top := StepTop;

  StepTrackM := TPanel.Create(WizardForm);
  StepTrackM.Parent := WizardForm.InstallingPage;
  StepTrackM.Left := (ColumnW + ColumnGap) * 3;
  StepTrackM.Top := BarTop;
  StepTrackM.Width := ColumnW;
  StepTrackM.Height := ScaleY(12);
  StepTrackM.Caption := '';
  StepTrackM.ParentBackground := False;
  StepTrackM.BevelInner := bvNone;
  StepTrackM.BevelOuter := bvNone;

  StepFillM := TPanel.Create(WizardForm);
  StepFillM.Parent := StepTrackM;
  StepFillM.Left := 0;
  StepFillM.Top := 0;
  StepFillM.Width := 0;
  StepFillM.Height := StepTrackM.Height;
  StepFillM.Caption := '';
  StepFillM.ParentBackground := False;
  StepFillM.BevelInner := bvNone;
  StepFillM.BevelOuter := bvNone;
  StepFillM.Color := RGBColor(100, 255, 150);

  StepTrackS.BringToFront;
  StepTrackT.BringToFront;
  StepTrackE.BringToFront;
  StepTrackM.BringToFront;
  StepLabelS.BringToFront;
  StepLabelT.BringToFront;
  StepLabelE.BringToFront;
  StepLabelM.BringToFront;

  WizardForm.ProgressGauge.Left := 0;
  WizardForm.ProgressGauge.Width := PageW;
  WizardForm.ProgressGauge.Top := BarTop + ScaleY(24);

  ProgressOverlayLabel := TNewStaticText.Create(WizardForm);
  ProgressOverlayLabel.Parent := WizardForm.InstallingPage;
  ProgressOverlayLabel.AutoSize := True;
  ProgressOverlayLabel.Font.Size := 9;
  ProgressOverlayLabel.Font.Style := [fsBold];
  ProgressOverlayLabel.Caption := LText(
    'Extracting installer components...',
    'Installercomponenten worden uitgepakt...',
    'Installer-Komponenten werden entpackt...');
  ProgressOverlayLabel.Left := WizardForm.ProgressGauge.Left +
    (WizardForm.ProgressGauge.Width - ProgressOverlayLabel.Width) div 2;
  ProgressOverlayLabel.Top := WizardForm.ProgressGauge.Top + ScaleY(3);
  ProgressOverlayLabel.Visible := False;

  UpdateStepLegend;

  LogMemo := TNewMemo.Create(WizardForm);
  LogMemo.Parent := WizardForm.InstallingPage;
  LogMemo.Left := 0;
  LogMemo.Top := WizardForm.ProgressGauge.Top + WizardForm.ProgressGauge.Height + ScaleY(18);
  LogMemo.Width := WizardForm.InstallingPage.ClientWidth;
  LogMemo.Height := WizardForm.InstallingPage.ClientHeight - LogMemo.Top;
  LogMemo.ScrollBars := ssNone;
  LogMemo.ReadOnly := True;
  LogMemo.WordWrap := True;
  LogMemo.TabStop := False;
  LogMemo.Enabled := True;
  LogMemo.Font.Name := 'Consolas';
  LogMemo.Font.Size := 9;
  LogMemo.Lines.Text := LText(
    'Extracting installer components...',
    'Installercomponenten worden uitgepakt...',
    'Installer-Komponenten werden entpackt...');

  LogTimerId := 0;
  LogTimerProc := 0;
  LastProgress := -1;
  LastStep := 0;

  // The summary's own first line ("setup completed"/failure text, with the
  // version) carries the outcome, so the heading is just the product
  // identity -- it can no longer imply success on a failed bootstrap.
  FinishedContentTop := WizardForm.FinishedLabel.Top;
  // Finished only: the large bitmap is hidden and its column handed to the
  // summary, since the wordmark + tagline already carry the branding and the
  // summary's long paths need the width. Content moves to the same inset
  // Inno uses for inner-page content. The Welcome bitmap stays.
  FinishedContentLeft := WizardForm.FinishedLabel.Left;
  if WizardForm.WizardBitmapImage2 <> nil then
  begin
    WizardForm.WizardBitmapImage2.Visible := False;
    FinishedContentLeft := WizardForm.InnerNotebook.Left;
  end;
  if WizardForm.FinishedHeadingLabel <> nil then
  begin
    WizardForm.FinishedHeadingLabel.Visible := False;
    TitleBottom := CreateBrandWordmark(WizardForm.FinishedPage,
      FinishedContentLeft, WizardForm.FinishedHeadingLabel.Top, 15);
    Tagline := CreateTaglineLabel(WizardForm.FinishedPage,
      FinishedContentLeft, TitleBottom + ScaleY(2));
    // Inno reserves heading space above FinishedLabel for its own default
    // heading; never let the summary start inside our (possibly taller)
    // wordmark + tagline stack.
    if Tagline.Top + Tagline.Height + ScaleY(12) > FinishedContentTop then
      FinishedContentTop := Tagline.Top + Tagline.Height + ScaleY(12);
  end;

  // Structured Finished page (outcome text, a two-column status block and one
  // single-line read-only field per path) instead of one long summary text:
  // live measurement showed a scrolling summary still overflowed by 5-7
  // lines at every width Inno allows. Controls are created once here;
  // captions/values and geometry are set on each visit (FillFinishedPage,
  // LayoutFinishedPage).
  FinishedOutcomeLabel := CreateFinishedText('', False);
  FinishedOutcomeLabel.AutoSize := False;
  FinishedOutcomeLabel.WordWrap := True;
  FinishedComponentsHeading := CreateFinishedText(LText('Installed components', 'Geinstalleerde onderdelen', 'Installierte Komponenten'), True);
  FinishedSystemHeading := CreateFinishedText(LText('System', 'Systeem', 'System'), True);
  FinishedPathsHeading := CreateFinishedText(LText('Paths', 'Paden', 'Pfade'), True);
  FinishedStatusNames[0] := CreateFinishedText(LText('REAPER scripts', 'REAPER-scripts', 'REAPER-Skripte'), False);
  FinishedStatusNames[1] := CreateFinishedText(LText('STEMwerk runtime', 'STEMwerk-runtime', 'STEMwerk-Runtime'), False);
  FinishedStatusNames[2] := CreateFinishedText(LText('Models/cache', 'Modellen/cache', 'Modelle/Cache'), False);
  FinishedStatusNames[3] := CreateFinishedText('FFmpeg', False);
  FinishedStatusNames[4] := CreateFinishedText(LText('Acceleration', 'Acceleratie', 'Beschleunigung'), False);
  FinishedTotalNameLabel := CreateFinishedText(LText('Total STEMwerk', 'Totaal STEMwerk', 'STEMwerk gesamt'), True);
  FinishedTotalSizeLabel := CreateFinishedText('', True);
  FinishedPathLabels[0] := CreateFinishedText(LText('REAPER scripts', 'REAPER-scripts', 'REAPER-Skripte'), False);
  FinishedPathLabels[1] := CreateFinishedText('Runtime', False);
  FinishedPathLabels[2] := CreateFinishedText(LText('Models/cache', 'Modellen/cache', 'Modelle/Cache'), False);
  FinishedPathLabels[3] := CreateFinishedText(LText('Setup log', 'Setup-log', 'Setup-Log'), False);
  for i := 0 to 4 do
  begin
    FinishedStatusValues[i] := CreateFinishedText('', False);
    FinishedStatusNames[i].AutoSize := False;
    FinishedStatusValues[i].AutoSize := False;
  end;
  for i := 0 to 2 do
  begin
    FinishedComponentSizes[i] := CreateFinishedText('', False);
    FinishedComponentSizes[i].AutoSize := False;
  end;
  FinishedTotalNameLabel.AutoSize := False;
  FinishedTotalSizeLabel.AutoSize := False;
  for i := 0 to 3 do
  begin
    FinishedPathLabels[i].AutoSize := False;

    FinishedPathEdits[i] := TNewEdit.Create(WizardForm);
    FinishedPathEdits[i].Parent := WizardForm.FinishedPage;
    FinishedPathEdits[i].ReadOnly := True;

    FinishedOpenButtons[i] := TNewButton.Create(WizardForm);
    FinishedOpenButtons[i].Parent := WizardForm.FinishedPage;
    FinishedOpenButtons[i].Caption := LText('Open', 'Open', 'Öffnen');
    FinishedOpenButtons[i].OnClick := @FinishedOpenClick;
  end;
end;

// REAPER's component screen reopens this copy to add, repair or remove components.
procedure KeepInstallerCopy;
var
  Target: string;
begin
  Target := GetRuntimeBasePath + '\installer\STEMwerk-Setup.exe';
  if CompareText(ExpandConstant('{srcexe}'), Target) = 0 then
    exit;
  if not ForceDirectories(ExtractFileDir(Target)) or
     not FileCopy(ExpandConstant('{srcexe}'), Target, False) then
    Log('Could not keep an installer copy at ' + Target);
end;

// Torch and ONNX Runtime cannot load without it, and only the log said so.
procedure ReportVisualCppRuntime;
var
  State: string;
begin
  State := ReadInstallerResult('VCPP_RUNTIME_STATUS');
  if (State <> 'missing') and (State <> 'stale') then
    exit;
  SuppressibleMsgBox(LText(
    'The Microsoft Visual C++ x64 Redistributable is missing or outdated. STEMwerk needs it.' + #13#10 + #13#10 +
    'Install it from https://aka.ms/vc14/vc_redist.x64.exe and then run this installer again.',
    'De Microsoft Visual C++ x64 Redistributable ontbreekt of is verouderd. STEMwerk heeft die nodig.' + #13#10 + #13#10 +
    'Installeer hem via https://aka.ms/vc14/vc_redist.x64.exe en voer daarna deze installer opnieuw uit.',
    'Das Microsoft Visual C++ x64 Redistributable fehlt oder ist veraltet. STEMwerk braucht es.' + #13#10 + #13#10 +
    'Installiere es von https://aka.ms/vc14/vc_redist.x64.exe und starte danach diesen Installer erneut.'),
    mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    DeleteFile(GetRuntimeBasePath + '\state\installer_result.env');
    DeleteFile(GetRuntimeBasePath + '\state\installer_cancel.flag');
    DeleteFile(GetRuntimeBasePath + '\logs\installer_progress.env');
    ProgressValues := '';
    CancelRequested := False;
  end;
  if CurStep = ssPostInstall then
  begin
    KeepInstallerCopy;
    BootstrapSucceeded := ResolveBootstrapSucceeded;
    if not BootstrapSucceeded then
      ReportVisualCppRuntime;
  end;
end;

function IsBootstrapSucceeded: Boolean;
begin
  Result := BootstrapSucceeded;
end;

function IsBootstrapFailed: Boolean;
begin
  Result := not BootstrapSucceeded;
end;

// The Finished page is a structured, non-scrolling layout: outcome text,
// a two-column status block (success only), one single-line read-only field
// per path with Open buttons, and the compact RunList at the bottom.
// Earlier versions used one summary text (first a static label, then a
// scrolling memo); live measurement showed that text overflowing the page by
// 5-7 lines even in a widened wizard, so the details are rows now and long
// paths live in their own fields.
//
// Pascal Script exposes no read-only "actual rendered row height" on
// TNewCheckListBox (only the settable MinItemHeight floor), so RunList's
// compact height is derived from its font metrics and item count -- live
// validation proved Inno's stock RunList.Height (318px for 2 items) is not.
function RunListRowHeight(List: TNewCheckListBox): Integer;
var
  FontHeight: Integer;
begin
  FontHeight := List.Font.Height;
  if FontHeight < 0 then
    FontHeight := -FontHeight;
  Result := FontHeight + ScaleY(8);
  if Result < List.MinItemHeight then
    Result := List.MinItemHeight;
end;

procedure FillFinishedPage;
begin
  FinishedOutcomeLabel.Caption := BuildFinishedSummaryText;
  FinishedStatusValues[0].Caption := FinishedScriptsStatusText;
  FinishedStatusValues[1].Caption := LText('Ready', 'Gereed', 'Bereit');
  FinishedStatusValues[2].Caption := FinishedModelsStatusText;
  FinishedStatusValues[3].Caption := FinishedFfmpegStatusText;
  FinishedStatusValues[4].Caption := FinishedBackendStatusText;
  FinishedComponentSizes[0].Caption := FinishedMeasuredSizeText('INSTALLED_SCRIPTS_BYTES');
  FinishedComponentSizes[1].Caption := FinishedMeasuredSizeText('INSTALLED_RUNTIME_BYTES');
  FinishedComponentSizes[2].Caption := FinishedMeasuredSizeText('INSTALLED_MODELS_BYTES');
  FinishedTotalSizeLabel.Caption := FinishedMeasuredSizeText('INSTALLED_TOTAL_BYTES');
  FinishedPathEdits[0].Text := ExpandConstant('{app}');
  FinishedPathEdits[1].Text := GetRuntimeBasePath;
  FinishedPathEdits[2].Text := FinishedModelsDir;
  FinishedPathEdits[3].Text := GetLogPath;
end;

procedure LayoutFinishedPage;
var
  L, CW, y, i, Row, x: Integer;
  ComponentW, SystemW, NameW, StatusW, SystemNameW: Integer;
  RowH, Gap, FieldH, BtnW, LabelW, EditX, EditW: Integer;
  RunListTop: Integer;
  Room: Integer;
  Shown: Boolean;
begin
  WizardForm.FinishedLabel.Visible := False;
  WizardForm.FinishedLabel.Caption := '';

  L := FinishedContentLeft;
  CW := WizardForm.FinishedPage.ClientWidth - (2 * L);
  Gap := ScaleX(4);
  RowH := ScaleY(17);
  y := FinishedContentTop;

  FinishedOutcomeLabel.Left := L;
  FinishedOutcomeLabel.Top := y;
  FinishedOutcomeLabel.Width := CW;
  // TNewStaticText.AdjustHeight is present in RTTI (and therefore compiles)
  // but raises "Could not call proc" in the live Inno 6.7.1 wizard. Reserve
  // the compact wrapped-line height explicitly instead: three lines for the
  // normal EN/NL/DE success outcome. The longer failure outcome gets all the
  // room that the path rows and the RunList below it leave free.
  if BootstrapSucceeded then
    FinishedOutcomeLabel.Height := ScaleY(54)
  else
  begin
    Room := WizardForm.FinishedPage.ClientHeight - y - FinishedPathsHeading.Height -
      (FinishedPathEdits[0].Height + ScaleY(1)) - ScaleY(16);
    if (WizardForm.RunList <> nil) and (WizardForm.RunList.Items.Count > 0) then
      Room := Room - (RunListRowHeight(WizardForm.RunList) * WizardForm.RunList.Items.Count) - ScaleY(14);
    FinishedOutcomeLabel.Height := ScaleY(84);
    if Room > FinishedOutcomeLabel.Height then
      FinishedOutcomeLabel.Height := Room;
  end;
  y := FinishedOutcomeLabel.Top + FinishedOutcomeLabel.Height + ScaleY(2);

  // Component/system status is only truthful after a successful bootstrap;
  // on failure the outcome text above already carries the failure details.
  FinishedComponentsHeading.Visible := BootstrapSucceeded;
  FinishedSystemHeading.Visible := BootstrapSucceeded;
  for i := 0 to 4 do
  begin
    FinishedStatusNames[i].Visible := BootstrapSucceeded;
    FinishedStatusValues[i].Visible := BootstrapSucceeded;
  end;
  for i := 0 to 2 do
    FinishedComponentSizes[i].Visible := BootstrapSucceeded and
      (FinishedComponentSizes[i].Caption <> '');
  FinishedTotalNameLabel.Visible := BootstrapSucceeded and
    (FinishedTotalSizeLabel.Caption <> '');
  FinishedTotalSizeLabel.Visible := FinishedTotalNameLabel.Visible;
  if BootstrapSucceeded then
  begin
    ComponentW := (CW * 55) div 100;
    SystemW := CW - ComponentW;
    NameW := (ComponentW * 39) div 100;
    StatusW := (ComponentW * 26) div 100;
    SystemNameW := (SystemW * 44) div 100;
    FinishedComponentsHeading.Left := L;
    FinishedComponentsHeading.Top := y;
    FinishedSystemHeading.Left := L + ComponentW;
    FinishedSystemHeading.Top := y;
    y := y + FinishedComponentsHeading.Height + ScaleY(2);
    for i := 0 to 2 do
    begin
      FinishedStatusNames[i].SetBounds(L, y + (i * RowH), NameW, RowH);
      FinishedStatusValues[i].SetBounds(L + NameW, y + (i * RowH), StatusW, RowH);
      FinishedComponentSizes[i].SetBounds(
        L + NameW + StatusW + Gap, y + (i * RowH),
        ComponentW - NameW - StatusW - (2 * Gap), RowH);
    end;
    for i := 3 to 4 do
    begin
      x := L + ComponentW;
      Row := i - 3;
      FinishedStatusNames[i].SetBounds(x, y + (Row * RowH), SystemNameW, RowH);
      FinishedStatusValues[i].SetBounds(
        x + SystemNameW, y + (Row * RowH), SystemW - SystemNameW - Gap, RowH);
    end;
    if FinishedTotalNameLabel.Visible then
    begin
      FinishedTotalNameLabel.SetBounds(L, y + (3 * RowH), NameW + StatusW, RowH);
      FinishedTotalSizeLabel.SetBounds(
        L + NameW + StatusW + Gap, y + (3 * RowH),
        ComponentW - NameW - StatusW - (2 * Gap), RowH);
      y := y + (4 * RowH) + ScaleY(4);
    end;
    if not FinishedTotalNameLabel.Visible then
      y := y + (3 * RowH) + ScaleY(4);
  end;

  FinishedPathsHeading.Left := L;
  FinishedPathsHeading.Top := y;
  y := y + FinishedPathsHeading.Height + ScaleY(2);
  FieldH := FinishedPathEdits[0].Height;
  BtnW := ScaleX(64);
  LabelW := ScaleX(96);
  EditX := L + LabelW + Gap;
  EditW := CW - LabelW - Gap - BtnW - Gap;
  for i := 0 to 3 do
  begin
    // After a failure only the setup log helps; the other folders make room.
    Shown := BootstrapSucceeded or (i = 3);
    FinishedPathLabels[i].Visible := Shown;
    FinishedPathEdits[i].Visible := Shown;
    FinishedOpenButtons[i].Visible := Shown;
    if Shown then
    begin
      FinishedPathLabels[i].SetBounds(L, y + ScaleY(3), LabelW, RowH);
      FinishedPathEdits[i].SetBounds(EditX, y, EditW, FieldH);
      FinishedOpenButtons[i].SetBounds(EditX + EditW + Gap, y, BtnW, FieldH);
      y := y + FieldH + ScaleY(1);
    end;
  end;

  if (WizardForm.RunList <> nil) and (WizardForm.RunList.Items.Count > 0) then
  begin
    WizardForm.RunList.Visible := True;
    WizardForm.RunList.Height := (RunListRowHeight(WizardForm.RunList) * WizardForm.RunList.Items.Count) + ScaleY(6);
    WizardForm.RunList.Left := L;
    WizardForm.RunList.Width := CW;
    RunListTop := WizardForm.FinishedPage.ClientHeight - WizardForm.RunList.Height - ScaleY(8);
    // Never above the last path row: the regions must not overlap even on
    // a degenerate (too short) page.
    if RunListTop < y + ScaleY(4) then
      RunListTop := y + ScaleY(4);
    WizardForm.RunList.Top := RunListTop;
  end
  else if WizardForm.RunList <> nil then
    WizardForm.RunList.Visible := False;
end;

procedure NameTheReadyButton;
var
  ButtonText: string;
begin
  ButtonText := WizardForm.NextButton.Caption;
  StringChangeEx(ButtonText, '&', '', True);
  WizardForm.ReadyLabel.Caption := Format(LText(
    'Click "%s" to continue, or click Back to change your choices.',
    'Klik op "%s" om door te gaan, of op Vorige om je keuzes te wijzigen.',
    'Klicke auf "%s", um fortzufahren, oder auf Zurück, um die Auswahl zu ändern.'), [ButtonText]);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  ApplyUnifiedWizardBranding;
  if (CurPageID = wpReady) and NothingToChange then
  begin
    // One primary button, focused so that Enter closes.
    WizardForm.PageNameLabel.Caption := LText('Nothing to change', 'Niets te wijzigen', 'Nichts zu ändern');
    WizardForm.PageDescriptionLabel.Caption := LText('STEMwerk is ready.', 'STEMwerk is klaar voor gebruik.', 'STEMwerk ist bereit.');
    WizardForm.ReadyLabel.Visible := False;
    WizardForm.NextButton.Caption := LText('Close', 'Sluiten', 'Schließen');
    WizardForm.ActiveControl := WizardForm.NextButton;
  end
  else if CurPageID = wpReady then
  begin
    WizardForm.ReadyLabel.Visible := True;
    if (InstalledComponents <> '') and SelectionChanged then
      // One word: the standard button cuts off anything longer.
      WizardForm.NextButton.Caption := LText('Apply', 'Toepassen', 'Anwenden')
    else if InstalledComponents <> '' then
      WizardForm.NextButton.Caption := LText('Repair', 'Herstellen', 'Reparieren');
    NameTheReadyButton;
  end;
  if CurPageID = wpInstalling then
  begin
    LastLogText := '';
    LastProgress := 0;
    LastStep := 0;
    WizardForm.ProgressGauge.Max := 100;
    WizardForm.ProgressGauge.Position := 0;
    UpdateLogMemo;
    if LogTimerId = 0 then
    begin
      if LogTimerProc = 0 then
        LogTimerProc := CreateCallback(@LogTimerProcThunk);
      LogTimerId := SetTimer(0, 0, 500, LogTimerProc);
    end;
  end
  else
  begin
    if LogTimerId <> 0 then
    begin
      KillTimer(0, LogTimerId);
      LogTimerId := 0;
    end;
    ComponentPageShown(CurPageID);
    if CurPageID = wpFinished then
    begin
      if (WizardForm.FinishedLabel <> nil) and (FinishedOutcomeLabel <> nil) then
      begin
        FillFinishedPage;
        LayoutFinishedPage;
      end;
    end;
  end;
end;

// Single source of truth for the runtime-volume space check: both
// PrepareToInstall (the real install-time gate) and the Ready page display
// below call this, so the two can never disagree about what "required" means.
// Scope: this checks only the STEMwerk RUNTIME destination
// ({localappdata}\STEMwerk, via GetRuntimeBasePath), which is where the
// post-install bootstrap does its multi-GB work (.venv, models). It does NOT
// cover {app} (the REAPER-scripts destination, user-selectable since this
// installer does not set DisableDirPage): that destination is small
// (kilobytes) but is still separately, natively gated by Inno itself via
// ExtraDiskSpaceRequired + the declared [Files] sizes -- enforced
// automatically on the destination-folder page before Ready is ever reached,
// with no custom code needed. {app} and the runtime path default to the same
// user-profile volume but are not guaranteed to be, since {app} is
// user-choosable; the two checks are intentionally independent for that
// reason, not merged into one figure.
function NearestExistingFolder(const Path: string): string;
var
  Parent: string;
begin
  Result := Path;
  while not DirExists(Result) do
  begin
    Parent := ExtractFileDir(Result);
    if (Parent = '') or (Parent = Result) then
      Exit;
    Result := Parent;
  end;
end;

function GetRuntimeDiskSpaceStatus(var RequiredMB: Cardinal; var FreeMB: Cardinal; var TotalMB: Cardinal): Boolean;
begin
  RequiredMB := {#MinimumFreeSpaceMB};
  RequiredMB := RequiredMB + AddedComponentsMB;
  // A first installation asks about a folder that does not exist yet.
  Result := GetSpaceOnDisk(NearestExistingFolder(GetRuntimeBasePath), True, FreeMB, TotalMB);
end;

// The Ready page previously showed no disk-space information at all. An
// earlier version of this function misread Inno's `Space` parameter as a
// disk-space figure; it is actually just the indentation string Inno uses
// when composing the memo, and was left rendering "...estimate): " with
// nothing after it. Fixed to instead reuse the SAME canonical
// required/available figures the real PrepareToInstall gate below computes
// (via GetRuntimeDiskSpaceStatus), so the displayed status can never disagree
// with the actual pass/fail decision the installer makes at install time.
function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  RequiredMB, FreeMB, TotalMB: Cardinal;
  DiskLine: string;
  StatusText: string;
begin
  if NothingToChange then
  begin
    Result := LText('All selected components are installed and verified.',
        'Alle gekozen onderdelen zijn geïnstalleerd en gecontroleerd.',
        'Alle ausgewählten Komponenten sind installiert und geprüft.') + NewLine + NewLine +
      ComponentReadyMemo(NewLine);
    Exit;
  end;
  Result := MemoDirInfo;
  if MemoGroupInfo <> '' then
    Result := Result + NewLine + NewLine + MemoGroupInfo;
  if MemoTasksInfo <> '' then
    Result := Result + NewLine + NewLine + MemoTasksInfo;
  // The folder page is hidden, so the sections above are usually all empty.
  Result := Trim(Result);

  if GetRuntimeDiskSpaceStatus(RequiredMB, FreeMB, TotalMB) then
  begin
    if FreeMB < RequiredMB then
      StatusText := LText('NOT ENOUGH SPACE', 'ONVOLDOENDE RUIMTE', 'NICHT GENUG SPEICHERPLATZ')
    else
      StatusText := LText('OK', 'OK', 'OK');
    DiskLine :=
      LText('Disk space (STEMwerk runtime): ', 'Schijfruimte (STEMwerk-runtime): ', 'Speicherplatz (STEMwerk-Runtime): ') +
      FormatGB(RequiredMB) + ' ' + LText('required', 'vereist', 'erforderlich') +
      ' / ' + FormatGB(FreeMB) + ' ' + LText('available', 'beschikbaar', 'verfügbar') +
      ' - ' + StatusText;
  end
  else
    DiskLine := LText(
      'Disk space (STEMwerk runtime): unable to determine.',
      'Schijfruimte (STEMwerk-runtime): kan niet worden bepaald.',
      'Speicherplatz (STEMwerk-Runtime): kann nicht ermittelt werden.');

  if Result <> '' then
    Result := Result + NewLine + NewLine;
  Result := Result + ComponentReadyMemo(NewLine) + NewLine + NewLine + DiskLine;
end;

// Visual C++ runtime. PyTorch cannot load without these files, and what it says then explains
// nothing. The bootstrap loads them in a 64-bit PowerShell; Setup itself is 32-bit.
var
  VcppCancelRequested: Boolean;

function VcppValue(const Lines: TArrayOfString; const Key: string): string;
var
  i: Integer;
begin
  Result := '';
  for i := 0 to GetArrayLength(Lines) - 1 do
    if Pos(Key + '=', Lines[i]) = 1 then
      Result := Copy(Lines[i], Length(Key) + 2, MaxInt);
end;

function VcppStepParameters(const Mode: string): string;
begin
  Result := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ExpandConstant('{tmp}\STEMwerk_Bootstrap_Windows.ps1') + '" -Mode ' + Mode +
    ' -RuntimeBase "' + GetRuntimeBasePath + '" -StateFile "' + ExpandConstant('{tmp}\vcpp.env') +
    '" -LogFile "' + GetRuntimeBasePath + '\logs\vcpp.log"';
end;

procedure VcppCancelClick(Sender: TObject);
begin
  VcppCancelRequested := True;
  SaveStringToFile(GetRuntimeBasePath + '\state\installer_cancel.flag', 'cancel', False);
  WizardForm.CancelButton.Enabled := False;
end;

// Runs the install step and shows what it is doing; the window stays usable so Cancel works.
procedure RunVcppInstall;
var
  Page: TOutputProgressWizardPage;
  Status: TArrayOfString;
  Name, Seen: string;
  Code, Waited, Bytes, Total: Integer;
  Lines: TArrayOfString;
begin
  Page := CreateOutputProgressPage(
    LText('Microsoft Visual C++', 'Microsoft Visual C++', 'Microsoft Visual C++'),
    LText('STEMwerk needs this package from Microsoft.', 'STEMwerk heeft dit pakket van Microsoft nodig.',
      'STEMwerk braucht dieses Paket von Microsoft.'));
  VcppCancelRequested := False;
  DeleteFile(GetRuntimeBasePath + '\state\installer_cancel.flag');
  DeleteFile(GetRuntimeBasePath + '\logs\download_status.env');
  Page.Show;
  try
    WizardForm.CancelButton.Visible := True;
    WizardForm.CancelButton.Enabled := True;
    WizardForm.CancelButton.OnClick := @VcppCancelClick;
    if not Exec(ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe'),
         VcppStepParameters('vcpp-install'), '', SW_HIDE, ewNoWait, Code) then
      Exit;
    Waited := 0;
    Seen := '';
    // The script writes its answer when it is done; it has its own time limits.
    while not FileExists(ExpandConstant('{tmp}\vcpp.env')) and (Waited < 3600000) do
    begin
      Name := '';
      Bytes := 0;
      Total := 0;
      if LoadStringsFromFile(GetRuntimeBasePath + '\logs\download_status.env', Status) then
      begin
        Name := VcppValue(Status, 'FILE');
        Bytes := StrToIntDef(VcppValue(Status, 'BYTES'), 0);
        Total := StrToIntDef(VcppValue(Status, 'TOTAL'), 0);
      end;
      if Name <> '' then
        Seen := Name;
      if Pos('/run', Seen) > 0 then
        Page.SetText(LText('Microsoft''s installer is running.', 'Het installatieprogramma van Microsoft is bezig.',
          'Das Installationsprogramm von Microsoft läuft.'),
          LText('Windows may ask for permission.', 'Windows kan om toestemming vragen.',
          'Windows fragt eventuell um Erlaubnis.'))
      else
        Page.SetText(LText('Downloading Microsoft Visual C++', 'Microsoft Visual C++ downloaden',
          'Microsoft Visual C++ wird heruntergeladen'), '');
      if Total > 0 then
        Page.SetProgress(Bytes div 1024, Total div 1024)
      else
        Page.SetProgress(0, 1);
      Sleep(200);
      Waited := Waited + 200;
    end;
  finally
    WizardForm.CancelButton.Enabled := False;
    Page.Hide;
  end;
  // Let the script finish writing the file it has just created.
  Sleep(300);
  if LoadStringsFromFile(ExpandConstant('{tmp}\vcpp.env'), Lines) then
    Log('Visual C++ install: ' + VcppValue(Lines, 'INSTALL') + ', files: ' + VcppValue(Lines, 'STATE'));
end;

// State: ok, old, damaged, missing or unknown.
function VcppState: string;
var
  Code: Integer;
  Lines: TArrayOfString;
begin
  Result := 'unknown';
  DeleteFile(ExpandConstant('{tmp}\vcpp.env'));
  if Exec(ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe'),
       VcppStepParameters('vcpp-check'), '', SW_HIDE, ewWaitUntilTerminated, Code) and
     LoadStringsFromFile(ExpandConstant('{tmp}\vcpp.env'), Lines) then
  begin
    Result := VcppValue(Lines, 'STATE');
    Log('Visual C++ check: ' + Result + ' version=' + VcppValue(Lines, 'VERSION') + ' files=' + VcppValue(Lines, 'FILES'));
  end;
end;

// Returns '' when Setup may go on, else why it stops.
function CheckVisualCppBeforeDownloads(var NeedsRestart: Boolean): string;
var
  State, Outcome, Question, Why: string;
  Lines: TArrayOfString;
begin
  Result := '';
  ExtractTemporaryFile('STEMwerk_Bootstrap_Windows.ps1');
  State := VcppState;
  if (State <> 'old') and (State <> 'damaged') and (State <> 'missing') then
    Exit;
  if State = 'old' then
    Question := LText(
      'The Microsoft Visual C++ runtime on this computer is older than STEMwerk expects.' + #13#10 + #13#10 + 'Update it now? Choose No to continue with the present version.',
      'De Microsoft Visual C++-runtime op deze computer is ouder dan STEMwerk verwacht.' + #13#10 + #13#10 + 'Nu bijwerken? Kies Nee om met de huidige versie verder te gaan.',
      'Die Microsoft-Visual-C++-Laufzeit auf diesem Computer ist älter, als STEMwerk erwartet.' + #13#10 + #13#10 + 'Jetzt aktualisieren? Mit Nein geht es mit der vorhandenen Version weiter.')
  else
    Question := LText(
      'Files of the Microsoft Visual C++ runtime are missing or damaged on this computer. STEMwerk cannot run without them.' + #13#10 + #13#10 + 'May Setup download and install Microsoft''s package? Windows asks for administrator rights.',
      'Op deze computer ontbreken bestanden van de Microsoft Visual C++-runtime of zijn ze beschadigd. STEMwerk kan niet zonder.' + #13#10 + #13#10 + 'Mag Setup het pakket van Microsoft downloaden en installeren? Windows vraagt om beheerdersrechten.',
      'Auf diesem Computer fehlen Dateien der Microsoft-Visual-C++-Laufzeit oder sie sind beschädigt. Ohne sie läuft STEMwerk nicht.' + #13#10 + #13#10 + 'Darf Setup das Paket von Microsoft herunterladen und installieren? Windows fragt nach Administratorrechten.');
  Why := LText(
    'Setup stopped before downloading anything: files of the Microsoft Visual C++ runtime are missing or damaged.' + #13#10 + #13#10 + 'Install or repair the package from https://aka.ms/vc14/vc_redist.x64.exe and run Setup again.',
    'Setup is gestopt vóór het downloaden: bestanden van de Microsoft Visual C++-runtime ontbreken of zijn beschadigd.' + #13#10 + #13#10 + 'Installeer of herstel het pakket van https://aka.ms/vc14/vc_redist.x64.exe en start Setup opnieuw.',
    'Setup wurde vor dem Herunterladen beendet: Dateien der Microsoft-Visual-C++-Laufzeit fehlen oder sind beschädigt.' + #13#10 + #13#10 + 'Installiere oder repariere das Paket von https://aka.ms/vc14/vc_redist.x64.exe und starte Setup erneut.');

  // A silent installation never asks and never installs a system package on its own.
  if WizardSilent then
  begin
    Log('Visual C++ runtime ' + State + '; silent installation does not install it.');
    if State <> 'old' then
      Result := Why;
    Exit;
  end;
  if MsgBox(Question, mbConfirmation, MB_YESNO) = IDNO then
  begin
    if State <> 'old' then
      Result := Why;
    Exit;
  end;

  DeleteFile(ExpandConstant('{tmp}\vcpp.env'));
  RunVcppInstall;
  Outcome := '';
  if LoadStringsFromFile(ExpandConstant('{tmp}\vcpp.env'), Lines) then
    Outcome := VcppValue(Lines, 'INSTALL');
  if VcppCancelRequested then
  begin
    Result := LText('Setup was canceled. Nothing was installed.', 'Setup is geannuleerd. Er is niets geïnstalleerd.',
      'Setup wurde abgebrochen. Es wurde nichts installiert.');
    Exit;
  end;
  // Only loading the files again decides.
  State := VcppState;
  if (State = 'ok') or (State = 'old') or (State = 'unknown') then
    Exit;
  if Outcome = 'restart' then
  begin
    NeedsRestart := True;
    Result := LText('Windows must restart to finish the Microsoft Visual C++ package. Run Setup again after the restart.',
      'Windows moet opnieuw opstarten om het Microsoft Visual C++-pakket af te ronden. Start Setup daarna opnieuw.',
      'Windows muss neu starten, um das Microsoft-Visual-C++-Paket abzuschließen. Starte Setup danach erneut.');
  end
  else if Outcome = 'refused' then
    Result := LText('The Microsoft package was not allowed to install.' + #13#10 + #13#10,
      'Het Microsoft-pakket mocht niet worden geïnstalleerd.' + #13#10 + #13#10,
      'Das Microsoft-Paket durfte nicht installiert werden.' + #13#10 + #13#10) + Why
  else if Outcome = 'download_failed' then
    Result := LText('The Microsoft package could not be downloaded.' + #13#10 + #13#10,
      'Het Microsoft-pakket kon niet worden gedownload.' + #13#10 + #13#10,
      'Das Microsoft-Paket konnte nicht heruntergeladen werden.' + #13#10 + #13#10) + Why
  else if Outcome = 'bad_signature' then
    Result := LText('The downloaded package was not signed by Microsoft and was not started.' + #13#10 + #13#10,
      'Het gedownloade pakket was niet door Microsoft ondertekend en is niet gestart.' + #13#10 + #13#10,
      'Das heruntergeladene Paket war nicht von Microsoft signiert und wurde nicht gestartet.' + #13#10 + #13#10) + Why
  else
    Result := LText('The Microsoft package did not repair the files.' + #13#10 + #13#10,
      'Het Microsoft-pakket heeft de bestanden niet hersteld.' + #13#10 + #13#10,
      'Das Microsoft-Paket hat die Dateien nicht repariert.' + #13#10 + #13#10) + Why;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  FreeMB: Cardinal;
  TotalMB: Cardinal;
  RequiredMB: Cardinal;
  RuntimePath: string;
  PromptText: string;
begin
  Result := '';
  RuntimePath := GetRuntimeBasePath;

  if GetRuntimeDiskSpaceStatus(RequiredMB, FreeMB, TotalMB) then
  begin
    if FreeMB < RequiredMB then
    begin
      PromptText := LText(
        'Low free disk space detected for STEMwerk runtime setup.' + #13#10 + #13#10 +
        'Runtime path: ' + RuntimePath + #13#10 +
        'Required (recommended): ' + IntToStr(RequiredMB) + ' MB' + #13#10 +
        'Currently free: ' + IntToStr(FreeMB) + ' MB' + #13#10 + #13#10 +
        'Continue anyway?',
        'Er is weinig vrije schijfruimte voor STEMwerk runtime setup.' + #13#10 + #13#10 +
        'Runtime-pad: ' + RuntimePath + #13#10 +
        'Vereist (aanbevolen): ' + IntToStr(RequiredMB) + ' MB' + #13#10 +
        'Nu vrij: ' + IntToStr(FreeMB) + ' MB' + #13#10 + #13#10 +
        'Toch doorgaan?',
        'Wenig freier Speicherplatz für das STEMwerk Runtime-Setup erkannt.' + #13#10 + #13#10 +
        'Runtime-Pfad: ' + RuntimePath + #13#10 +
        'Erforderlich (empfohlen): ' + IntToStr(RequiredMB) + ' MB' + #13#10 +
        'Aktuell frei: ' + IntToStr(FreeMB) + ' MB' + #13#10 + #13#10 +
        'Trotzdem fortfahren?');

      if SuppressibleMsgBox(PromptText, mbConfirmation, MB_YESNO, IDNO) = IDNO then
        Result := LText(
          'Installation canceled due to low free disk space.',
          'Installatie geannuleerd door te weinig vrije schijfruimte.',
          'Installation wegen zu wenig freiem Speicherplatz abgebrochen.');
    end;
  end;
  if Result = '' then
    Result := CheckVisualCppBeforeDownloads(NeedsRestart);
end;

procedure DeinitializeSetup;
begin
  if LogTimerId <> 0 then
  begin
    KillTimer(0, LogTimerId);
    LogTimerId := 0;
  end;
end;

function InitializeUninstall: Boolean;
begin
  Result := True;

  // Only the default model folder is offered; a custom folder may be shared.
  UninstallCleanupModels := False;
  UninstallCleanupModels := SuppressibleMsgBox(
    LText(
      'Uninstall removes the STEMwerk scripts and runtime. Your projects, REAPER settings and a custom model folder are kept.' + #13#10 + #13#10 +
      'Also delete the models in %LOCALAPPDATA%\STEMwerk\models? Choose No to keep them for a later installation.',
      'De-installatie verwijdert de STEMwerk-scripts en runtime. Je projecten, REAPER-instellingen en een eigen modelmap blijven behouden.' + #13#10 + #13#10 +
      'Ook de modellen in %LOCALAPPDATA%\STEMwerk\models verwijderen? Kies Nee om ze voor een latere installatie te bewaren.',
      'Die Deinstallation entfernt die STEMwerk-Skripte und die Runtime. Projekte, REAPER-Einstellungen und ein eigener Modellordner bleiben erhalten.' + #13#10 + #13#10 +
      'Auch die Modelle in %LOCALAPPDATA%\STEMwerk\models löschen? Mit Nein bleiben sie für eine spätere Installation erhalten.'),
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES;
  UninstallCleanupRuntime := UninstallCleanupModels;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if UninstallCleanupRuntime then
      CleanupRuntimeArtifacts(UninstallCleanupModels);
  end;
end;
