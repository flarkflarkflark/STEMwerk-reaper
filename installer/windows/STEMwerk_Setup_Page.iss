// The installation page inside the normal wizard window. Everything it shows
// comes from installer_progress.env, which STEMwerk_Installer_Windows.ps1
// writes; only the movement is its own.

const
  SpPartMax = 6;
  SpSampleMax = 15;
  SpAnimationMs = 100;

var
  SpControls: array of TControl;
  SpStepText, SpTitle, SpInfo: TNewStaticText;
  SpStepIcons, SpStepNames, SpStepStates: array[0..3] of TNewStaticText;
  SpPartNames, SpPartStates: array[0..6] of TNewStaticText;
  SpPartTracks, SpPartFills: array[0..6] of TPanel;
  SpPercentText, SpElapsedText, SpDetailsLink: TNewStaticText;
  SpSegmentTracks, SpSegmentFills: array[0..3] of TPanel;
  SpShown, SpDetailsOpen: Boolean;
  SpLogoHome: TWinControl;
  SpLogoLeft, SpLogoTop, SpLogoWidth, SpLogoHeight: Integer;
  SpStartTick, SpAnimationTick: LongWord;
  SpTitleBase: string;
  SpPercent, SpStep, SpRowsTop: Integer;
  // What each component still had to fetch when the installation began.
  SpNeeded: array[0..3] of Int64;
  SpPulseOn: Boolean;
  // A moving bar for the active part without a known size.
  SpMovingPart: Integer;
  // The furthest each component bar has been: a bar never goes back.
  SpPartPeaks: array[0..6] of Integer;
  SpPartPeakIds: array[0..6] of string;
  SpSampleTicks: array[0..15] of LongWord;
  SpSampleBytes: array[0..15] of Int64;
  SpSampleCount: Integer;
  SpSampleFile: string;
  SpAnimationTimerId: LongInt;
  SpAnimationProc: LongWord;

function GetTickCount: LongWord;
  external 'GetTickCount@kernel32.dll stdcall';

// The logo sits near the top right corner of every page, as far from the top as from the side.
procedure PlaceLogo(PageWidth, Width, Height: Integer);
begin
  WizardForm.WizardSmallBitmapImage.Stretch := True;
  WizardForm.WizardSmallBitmapImage.SetBounds(PageWidth - Width - ScaleX(8), ScaleY(8), Width, Height);
end;

function SpStepColor(Index: Integer): Integer;
begin
  case Index of
    0: Result := RGBColor(255, 100, 100);
    1: Result := RGBColor(100, 200, 255);
    2: Result := RGBColor(168, 132, 255);
  else
    Result := RGBColor(100, 255, 150);
  end;
end;

function SpStepTitle(Index: Integer): string;
begin
  case Index of
    0: Result := LText('Preparing', 'Voorbereiden', 'Vorbereiten');
    1: Result := LText('Python and FFmpeg', 'Python en FFmpeg', 'Python und FFmpeg');
    2: Result := LText('Components', 'Onderdelen', 'Komponenten');
  else
    Result := LText('Finishing up', 'Afronden', 'Abschließen');
  end;
end;

function SpGrayColor: Integer;
begin
  if IsDarkInstallMode then
    Result := RGBColor(150, 150, 150)
  else
    Result := RGBColor(96, 96, 96);
end;

// Halfway between the step colour and the page: the low point of the pulse.
function SpDimColor(Color: Integer): Integer;
var
  Page: Integer;
begin
  if IsDarkInstallMode then
    Page := 43
  else
    Page := 255;
  Result := RGBColor(((Color and 255) + Page) div 2, (((Color shr 8) and 255) + Page) div 2,
    (((Color shr 16) and 255) + Page) div 2);
end;

procedure SpSetGray(L: TNewStaticText);
begin
  if HighContrastActive then
    Exit;
  L.StyleElements := L.StyleElements - [seFont];
  L.Font.Color := SpGrayColor;
end;

// The style's own text colour, after the text was gray or coloured.
procedure SpSetPlain(L: TNewStaticText);
begin
  if HighContrastActive then
    Exit;
  L.StyleElements := L.StyleElements + [seFont];
  L.Font.Color := clWindowText;
end;

// Only a change is drawn again: that keeps the page free of flicker.
procedure SpSetCaption(L: TNewStaticText; const Value: string);
begin
  if L.Caption <> Value then
    L.Caption := Value;
end;

procedure SpSetRight(L: TNewStaticText; const Value: string; Right: Integer);
begin
  SpSetCaption(L, Value);
  L.Left := Right - L.Width;
end;

procedure SpKeep(Control: TControl);
var
  Count: Integer;
begin
  Count := GetArrayLength(SpControls);
  SetArrayLength(SpControls, Count + 1);
  SpControls[Count] := Control;
  Control.Visible := False;
end;

function SpCreateText(Parent: TWinControl; ALeft, ATop, Size: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := Parent;
  Result.AutoSize := True;
  Result.Font.Size := Size;
  Result.Left := ALeft;
  Result.Top := ATop;
  SpKeep(Result);
end;

function SpCreatePanel(Parent: TWinControl; ALeft, ATop, AWidth, AHeight: Integer): TPanel;
begin
  Result := TPanel.Create(WizardForm);
  Result.Parent := Parent;
  Result.BevelOuter := bvNone;
  Result.ParentBackground := False;
  // Painted bars, not text: the dark style must keep the colours.
  Result.StyleElements := Result.StyleElements - [seClient];
  Result.SetBounds(ALeft, ATop, AWidth, AHeight);
  SpKeep(Result);
end;

function SpTrackColor: Integer;
begin
  if IsDarkInstallMode then
    Result := RGBColor(68, 68, 68)
  else
    Result := RGBColor(218, 218, 218);
end;

function SpMargin: Integer;
begin
  Result := ScaleX(28);
end;

function SpRightEdge: Integer;
begin
  Result := WizardForm.InnerPage.ClientWidth - SpMargin;
end;

// ---- data ------------------------------------------------------------------

function SpBytes(const Key: string): Int64;
begin
  Result := StrToInt64Def(ProgressValue(Key), 0);
end;

function SpWholeMB(const Bytes: Int64): string;
begin
  Result := IntToStr((Bytes + 524288) div 1048576);
end;

function SpOfTotal(const Bytes, Total: Int64): string;
begin
  Result := Format(LText('%s of %s MB', '%s van %s MB', '%s von %s MB'), [SpWholeMB(Bytes), SpWholeMB(Total)]);
end;

procedure SpAddSample(const FileName: string; const Bytes: Int64);
var
  i: Integer;
begin
  if (FileName <> SpSampleFile) or ((SpSampleCount > 0) and (Bytes < SpSampleBytes[SpSampleCount - 1])) then
  begin
    SpSampleFile := FileName;
    SpSampleCount := 0;
  end;
  if FileName = '' then
    Exit;
  if SpSampleCount > SpSampleMax then
  begin
    for i := 1 to SpSampleMax do
    begin
      SpSampleTicks[i - 1] := SpSampleTicks[i];
      SpSampleBytes[i - 1] := SpSampleBytes[i];
    end;
    SpSampleCount := SpSampleMax;
  end;
  SpSampleTicks[SpSampleCount] := GetTickCount;
  SpSampleBytes[SpSampleCount] := Bytes;
  SpSampleCount := SpSampleCount + 1;
end;

// Bytes a second over the samples of the last Milliseconds; 0 when there is too little to say.
function SpSpeed(Milliseconds: LongWord; var Span: LongWord): Int64;
var
  i, Last: Integer;
begin
  Result := 0;
  Span := 0;
  Last := SpSampleCount - 1;
  if Last < 1 then
    Exit;
  i := Last;
  while (i > 0) and (SpSampleTicks[Last] - SpSampleTicks[i - 1] <= Milliseconds) do
    i := i - 1;
  Span := SpSampleTicks[Last] - SpSampleTicks[i];
  if Span >= 500 then
    Result := ((SpSampleBytes[Last] - SpSampleBytes[i]) * 1000) div Span;
end;

function SpSpeedText(const Speed: Int64): string;
var
  Tenths: Int64;
begin
  Tenths := (Speed * 10 + 524288) div 1048576;
  Result := IntToStr(Tenths div 10) + LText('.', ',', ',') + IntToStr(Tenths mod 10) + ' MB/s';
end;

// "42 of 101 MB · 10.9 MB/s · about 6 seconds left". Time left only when the
// speed has held for a few seconds; nothing about it when the size is unknown.
function SpDownloadLine: string;
var
  Bytes, Total, Speed, Recent, Left: Int64;
  Span, RecentSpan: LongWord;
begin
  Bytes := SpBytes('FILE_BYTES');
  Total := SpBytes('FILE_TOTAL');
  if Total > 0 then
    Result := SpOfTotal(Bytes, Total)
  else
    Result := SpWholeMB(Bytes) + ' MB';
  Speed := SpSpeed(5000, Span);
  if Speed <= 0 then
    Exit;
  Result := Result + ' · ' + SpSpeedText(Speed);
  Recent := SpSpeed(1500, RecentSpan);
  if (Total <= 0) or (Span < 3000) or (Recent * 4 < Speed * 3) or (Recent * 4 > Speed * 5) then
    Exit;
  Left := (Total - Bytes) div Speed + 1;
  if Left >= 90 then
    Result := Result + ' · ' + Format(LText('about %s minutes left', 'nog ongeveer %s minuten', 'noch etwa %s Minuten'), [
      IntToStr((Left + 30) div 60)])
  else
  begin
    if Left > 10 then
      Left := ((Left + 4) div 5) * 5;
    Result := Result + ' · ' + Format(LText('about %s seconds left', 'nog ongeveer %s seconden', 'noch etwa %s Sekunden'), [
      IntToStr(Left)]);
  end;
end;

function SpPartLabel(const Id: string): string;
begin
  if Id = 'python' then
    Result := 'Python'
  else if Id = 'ffmpeg' then
    Result := 'FFmpeg'
  else if Id = 'engine' then
    Result := LText('Audio engine', 'Audio-engine', 'Audio-Engine')
  else if Id = 'install' then
    Result := LText('Installation', 'Installatie', 'Installation')
  else if Id = 'gpu' then
    Result := LText('Graphics card', 'Videokaart', 'Grafikkarte')
  else
    Result := ComponentCopy(Id);
end;

function SpPartState(const Id: string): string;
begin
  Result := ProgressValue('PART_' + Id);
  if Result = '' then
    Result := 'waiting';
end;

function SpIsActive(const State: string): Boolean;
begin
  Result := (State = 'installing') or (State = 'testing') or (State = 'checking');
end;

function SpStateText(const State: string): string;
begin
  if State = 'ready' then
    Result := LText('Ready', 'Klaar', 'Bereit')
  else if State = 'installing' then
    Result := LText('Installing', 'Installeren', 'Wird installiert')
  else if State = 'testing' then
    Result := LText('Testing', 'Testen', 'Wird getestet')
  else if State = 'checking' then
    Result := LText('Checking', 'Controleren', 'Wird geprüft')
  else if State = 'failed' then
    Result := LText('Failed', 'Mislukt', 'Fehlgeschlagen')
  else
    Result := '';
end;

// The parts below a step, in the order they are shown. Components are the chosen ones.
function SpPartsOfStep(Step: Integer; var Ids: TArrayOfString): Integer;
var
  Rest: string;
  P: Integer;
begin
  Result := 0;
  SetArrayLength(Ids, SpPartMax + 1);
  if Step = 2 then
  begin
    Ids[0] := 'python';
    Ids[1] := 'ffmpeg';
    Result := 2;
  end
  else if Step = 3 then
  begin
    Ids[0] := 'engine';
    Result := 1;
    Rest := ProgressValue('PARTS');
    while (Rest <> '') and (Result <= SpPartMax) do
    begin
      P := Pos(',', Rest);
      if P = 0 then
        P := Length(Rest) + 1;
      Ids[Result] := Copy(Rest, 1, P - 1);
      Delete(Rest, 1, P);
      Result := Result + 1;
    end;
  end
  else if Step = 4 then
  begin
    Ids[0] := 'install';
    Result := 1;
    // Left out when there is nothing to test.
    if (ProgressValue('PART_gpu') <> '') and (ProgressValue('PART_gpu') <> 'none') then
    begin
      Ids[1] := 'gpu';
      Result := 2;
    end;
  end;
end;

// What happens now: a large title and one line below it.
procedure SpNowTexts(var Title, Info: string);
var
  Activity, Id, FileName, Name: string;
  Stage: Integer;
  Downloading: Boolean;
begin
  Stage := ProgressStage;
  Activity := ProgressValue('ACTIVITY');
  Id := ProgressValue('COMPONENT');
  FileName := ProgressValue('CURRENT_FILE');
  Downloading := FileName <> '';
  Name := '';
  if Id <> '' then
    Name := ComponentCopy(Id);
  Title := LText('Preparing', 'Voorbereiden', 'Vorbereiten');
  Info := LText('Checking what is already on this computer', 'Kijken wat er al op deze computer staat',
    'Prüfen, was schon auf diesem Computer ist');
  if CancelRequested then
  begin
    Title := LText('Stopping', 'Stoppen', 'Wird abgebrochen');
    if Stage >= 4 then
      Info := LText('Skipping the graphics card check.', 'De videokaartcontrole overslaan.', 'Die Prüfung der Grafikkarte wird übersprungen.')
    else
      Info := LText('The current step is finished first. What is installed stays as it is.',
        'De huidige stap wordt eerst afgemaakt. Wat geïnstalleerd is, blijft zoals het is.',
        'Der aktuelle Schritt wird zuerst beendet. Installiertes bleibt unverändert.');
  end
  else if Stage = 0 then
    Info := LText('Extracting installer components', 'Installercomponenten uitpakken', 'Installer-Komponenten werden entpackt')
  else if Stage = 2 then
  begin
    if SpPartState('ffmpeg') <> 'waiting' then
      Name := 'FFmpeg'
    else
      Name := 'Python';
    if Downloading then
    begin
      Title := Format(LText('Downloading %s', '%s downloaden', '%s wird heruntergeladen'), [Name]);
      Info := SpDownloadLine;
    end
    else if SpPartState(Lowercase(Name)) = 'installing' then
    begin
      if Name = 'FFmpeg' then
        Title := LText('Unpacking FFmpeg', 'FFmpeg uitpakken', 'FFmpeg wird entpackt')
      else
        Title := LText('Installing Python', 'Python installeren', 'Python wird installiert');
      Info := LText('This can take a minute.', 'Dit kan een minuut duren.', 'Das kann eine Minute dauern.');
    end
    else
    begin
      Title := LText('Checking Python and FFmpeg', 'Python en FFmpeg controleren', 'Python und FFmpeg werden geprüft');
      Info := '';
    end;
  end
  else if Stage = 3 then
  begin
    if Activity = 'download' then
    begin
      Title := Format(LText('Downloading the %s model', 'Het model van %s downloaden', 'Das Modell für %s wird heruntergeladen'), [Name]);
      if Downloading then
        Info := SpDownloadLine
      else
        Info := '';
    end
    else if Activity = 'import' then
    begin
      Title := Format(LText('Copying the %s model', 'Het model van %s kopiëren', 'Das Modell für %s wird kopiert'), [Name]);
      Info := LText('From your own folder.', 'Uit jouw eigen map.', 'Aus deinem eigenen Ordner.');
    end
    else if Activity = 'runtime' then
    begin
      // Only Stem Split installs the audio engine; what the others install is their own.
      if SpPartState('engine') = 'installing' then
      begin
        Title := LText('Installing the audio engine', 'De audio-engine installeren', 'Die Audio-Engine wird installiert');
        Info := LText('This is the longest step and can take several minutes.',
          'Dit duurt het langst, soms een paar minuten.',
          'Das ist der längste Schritt und kann einige Minuten dauern.');
      end
      else
      begin
        Title := Format(LText('Installing %s', '%s installeren', '%s wird installiert'), [Name]);
        Info := LText('This can take several minutes.', 'Dit kan een paar minuten duren.', 'Das kann einige Minuten dauern.');
      end;
    end
    else if Activity = 'verify' then
    begin
      Title := Format(LText('Testing %s', '%s testen', '%s wird getestet'), [Name]);
      Info := LText('Checking that it works.', 'Controleren of het werkt.', 'Die Funktion wird geprüft.');
    end
    else if Name <> '' then
    begin
      Title := Format(LText('Checking %s', '%s controleren', '%s wird geprüft'), [Name]);
      Info := '';
    end
    else
    begin
      Title := LText('Checking the components', 'De onderdelen controleren', 'Die Komponenten werden geprüft');
      Info := '';
    end;
  end
  else if (Stage = 4) and (Activity = 'gpu_check') then
  begin
    Title := LText('Testing your graphics card', 'Je videokaart testen', 'Deine Grafikkarte wird getestet');
    Info := LText('One short test, so STEMwerk is ready to go.',
      'Eén korte test, dan is STEMwerk klaar om te gaan.',
      'Ein kurzer Test, dann ist STEMwerk startklar.');
  end
  else if Stage = 4 then
  begin
    Title := LText('Finishing up', 'Afronden', 'Abschließen');
    Info := LText('Checking the installation.', 'De installatie controleren.', 'Die Installation wird geprüft.');
  end;
end;

// ---- drawing ---------------------------------------------------------------

procedure SpSetBar(Fill: TPanel; ALeft, AWidth: Integer);
begin
  if (Fill.Left <> ALeft) or (Fill.Width <> AWidth) then
    Fill.SetBounds(ALeft, 0, AWidth, Fill.Height);
  Fill.Visible := AWidth > 0;
end;

procedure SpRenderPart(Row, Step, Top: Integer; const Id: string);
var
  State, Text: string;
  Color, Fraction: Integer;
  Total, Bytes, Needed: Int64;
  Known: Boolean;
  i: Integer;
begin
  State := SpPartState(Id);
  Color := BrandTextColor(SpStepColor(Step - 1));
  SpSetCaption(SpPartNames[Row], SpPartLabel(Id));
  SpPartNames[Row].Top := Top;
  SpPartNames[Row].Visible := True;
  if State = 'waiting' then
    SpSetGray(SpPartNames[Row])
  else
    SpSetPlain(SpPartNames[Row]);

  Text := SpStateText(State);
  Known := False;
  Fraction := 0;
  Total := SpBytes('FILE_TOTAL');
  Bytes := SpBytes('FILE_BYTES');
  if SpIsActive(State) and (State = 'installing') and (Total > 0) and ((Id = 'python') or (Id = 'ffmpeg')) then
  begin
    Known := True;
    Fraction := (Bytes * 1000) div Total;
    Text := SpOfTotal(Bytes, Total);
  end
  else if SpIsActive(State) and (ProgressValue('ACTIVITY') = 'download') and (ProgressValue('COMPONENT') = Id) then
  begin
    // The bytes of this component against what it still had to fetch.
    Needed := 0;
    for i := 0 to 3 do
      if ComponentId(i) = Id then
        Needed := SpNeeded[i];
    if Needed > 0 then
    begin
      Known := True;
      Fraction := (SpBytes('PART_BYTES') * 1000) div Needed;
      Text := SpOfTotal(SpBytes('PART_BYTES'), Needed);
    end;
  end;
  if SpPartPeakIds[Row] <> Id then
  begin
    SpPartPeakIds[Row] := Id;
    SpPartPeaks[Row] := 0;
  end;
  if Known then
  begin
    if Fraction > 1000 then
      Fraction := 1000;
    if Fraction < SpPartPeaks[Row] then
      Fraction := SpPartPeaks[Row];
    SpPartPeaks[Row] := Fraction;
  end;

  SpSetRight(SpPartStates[Row], Text, SpRightEdge);
  SpPartStates[Row].Top := Top;
  SpPartStates[Row].Visible := True;
  if State = 'ready' then
    SpSetGray(SpPartStates[Row])
  else
    SpSetPlain(SpPartStates[Row]);

  SpPartTracks[Row].Top := Top + ScaleY(6);
  SpPartTracks[Row].Color := SpTrackColor;
  SpPartTracks[Row].Visible := SpIsActive(State);
  SpPartFills[Row].Color := Color;
  if not SpIsActive(State) then
    SpPartFills[Row].Visible := False
  else if Known then
    SpSetBar(SpPartFills[Row], 0, (SpPartTracks[Row].Width * Fraction) div 1000)
  else
    // No size to measure against: the animation moves it.
    SpMovingPart := Row;
end;

// Where each step starts and ends in the overall percentage.
function SpStepFraction(Step: Integer): Integer;
var
  First, Last: Integer;
begin
  case Step of
    0: begin First := 0; Last := 3; end;
    1: begin First := 3; Last := 15; end;
    2: begin First := 15; Last := 92; end;
  else
    begin First := 92; Last := 100; end;
  end;
  if SpPercent <= First then
    Result := 0
  else if SpPercent >= Last then
    Result := 1000
  else
    Result := ((SpPercent - First) * 1000) div (Last - First);
end;

procedure SpRender;
var
  i, j, Count, Top, Row, Stage, Percent: Integer;
  Ids: TArrayOfString;
  Title, Info: string;
  Color: Integer;
  Elapsed: LongWord;
begin
  if not SpShown then
    Exit;
  Stage := ProgressStage;
  if Stage > SpStep then
    SpStep := Stage;
  if SpStep < 1 then
    SpStep := 1;
  Percent := StrToIntDef(ProgressValue('PERCENT'), 0);
  if Percent > SpPercent then
    SpPercent := Percent;
  SpAddSample(ProgressValue('CURRENT_FILE'), SpBytes('FILE_BYTES'));

  SpSetCaption(SpStepText, Format(LText('Step %s of 4', 'Stap %s van 4', 'Schritt %s von 4'), [IntToStr(SpStep)]));
  SpSetGray(SpStepText);
  SpNowTexts(Title, Info);
  if Title <> SpTitleBase then
  begin
    SpTitleBase := Title;
    SpTitle.Caption := Title;
  end;
  SpSetCaption(SpInfo, Info);

  SpMovingPart := -1;
  Top := SpRowsTop;
  Row := 0;
  for i := 1 to 4 do
  begin
    Color := BrandTextColor(SpStepColor(i - 1));
    SpStepIcons[i - 1].StyleElements := SpStepIcons[i - 1].StyleElements - [seFont];
    SpSetCaption(SpStepNames[i - 1], SpStepTitle(i - 1));
    SpStepNames[i - 1].Top := Top;
    SpStepIcons[i - 1].Top := Top - ScaleY(2);
    SpStepStates[i - 1].Top := Top + ScaleY(1);
    if i < SpStep then
    begin
      SpSetCaption(SpStepIcons[i - 1], #$2713);
      SpStepIcons[i - 1].Font.Color := Color;
      SpStepNames[i - 1].Font.Style := [];
      SpSetPlain(SpStepNames[i - 1]);
      SpSetRight(SpStepStates[i - 1], LText('Done', 'Klaar', 'Fertig'), SpRightEdge);
    end
    else if i = SpStep then
    begin
      SpSetCaption(SpStepIcons[i - 1], #$25CF);
      // The pulse keeps its own colour between two reads.
      if SpPulseOn then
        SpStepIcons[i - 1].Font.Color := Color
      else
        SpStepIcons[i - 1].Font.Color := SpDimColor(Color);
      SpStepNames[i - 1].Font.Style := [fsBold];
      SpSetPlain(SpStepNames[i - 1]);
      SpSetRight(SpStepStates[i - 1], '', SpRightEdge);
    end
    else
    begin
      SpSetCaption(SpStepIcons[i - 1], #$25CB);
      SpStepIcons[i - 1].Font.Color := SpGrayColor;
      SpStepNames[i - 1].Font.Style := [];
      SpSetGray(SpStepNames[i - 1]);
      SpSetRight(SpStepStates[i - 1], LText('Waiting', 'Wacht', 'Wartet'), SpRightEdge);
    end;
    SpSetGray(SpStepStates[i - 1]);
    SpStepIcons[i - 1].Visible := not SpDetailsOpen;
    SpStepNames[i - 1].Visible := not SpDetailsOpen;
    SpStepStates[i - 1].Visible := not SpDetailsOpen;
    Top := Top + ScaleY(26);
    if (i = SpStep) and not SpDetailsOpen then
    begin
      Count := SpPartsOfStep(i, Ids);
      for j := 0 to Count - 1 do
      begin
        SpRenderPart(Row, i, Top, Ids[j]);
        Row := Row + 1;
        Top := Top + ScaleY(18);
      end;
      if Count > 0 then
        Top := Top + ScaleY(6);
    end;
  end;
  for i := Row to SpPartMax do
  begin
    SpPartNames[i].Visible := False;
    SpPartStates[i].Visible := False;
    SpPartTracks[i].Visible := False;
  end;

  SpSetCaption(SpPercentText, Format(LText('%s%% of the installation', '%s%% van de installatie', '%s %% der Installation'), [
    IntToStr(SpPercent)]));
  Elapsed := (GetTickCount - SpStartTick) div 1000;
  SpSetRight(SpElapsedText, Format(LText('%s elapsed', '%s bezig', '%s vergangen'), [
    Format('%d:%.2d', [Integer(Elapsed div 60), Integer(Elapsed mod 60)])]), SpRightEdge);
  for i := 0 to 3 do
  begin
    SpSegmentTracks[i].Color := SpTrackColor;
    SpSegmentFills[i].Color := BrandTextColor(SpStepColor(i));
    SpSetBar(SpSegmentFills[i], 0, (SpSegmentTracks[i].Width * SpStepFraction(i)) div 1000);
  end;

  if SpDetailsOpen then
    SpSetCaption(SpDetailsLink, LText('Hide details', 'Verberg details', 'Details ausblenden'))
  else
    SpSetCaption(SpDetailsLink, LText('Show details', 'Toon details', 'Details anzeigen'));
  SpDetailsLink.StyleElements := SpDetailsLink.StyleElements - [seFont];
  SpDetailsLink.Font.Color := BrandTextColor(SpStepColor(SpStep - 1));
  LogMemo.Visible := SpDetailsOpen;
end;

procedure SpToggleDetails(Sender: TObject);
begin
  SpDetailsOpen := not SpDetailsOpen;
  SpRender;
end;

procedure CreateSetupPage;
var
  i, SegmentLeft, SegmentWidth, Total, BarTop: Integer;
  Page: TWinControl;
begin
  Page := WizardForm.InnerPage;
  SpStepText := SpCreateText(Page, SpMargin, ScaleY(16), 9);
  SpTitle := SpCreateText(Page, SpMargin, ScaleY(34), 17);
  SpTitle.Font.Style := [fsBold];
  SpInfo := SpCreateText(Page, SpMargin, ScaleY(68), 9);
  SpInfo.AutoSize := False;
  SpInfo.WordWrap := True;
  SpInfo.Width := SpRightEdge - SpMargin - ScaleX(70);
  SpInfo.Height := ScaleY(34);
  SpRowsTop := ScaleY(108);
  for i := 0 to 3 do
  begin
    SpStepIcons[i] := SpCreateText(Page, SpMargin, 0, 11);
    SpStepIcons[i].Font.Name := 'Segoe UI Symbol';
    SpStepNames[i] := SpCreateText(Page, SpMargin + ScaleX(24), 0, 10);
    SpStepStates[i] := SpCreateText(Page, SpMargin, 0, 9);
  end;
  for i := 0 to SpPartMax do
  begin
    SpPartNames[i] := SpCreateText(Page, SpMargin + ScaleX(24), 0, 9);
    SpPartStates[i] := SpCreateText(Page, SpMargin, 0, 9);
    SpPartTracks[i] := SpCreatePanel(Page, SpMargin + ScaleX(160), 0, ScaleX(200), ScaleY(5));
    SpPartFills[i] := SpCreatePanel(SpPartTracks[i], 0, 0, 0, ScaleY(5));
  end;

  BarTop := Page.ClientHeight - ScaleY(20);
  SpPercentText := SpCreateText(Page, SpMargin, BarTop - ScaleY(24), 9);
  SpElapsedText := SpCreateText(Page, SpMargin, BarTop - ScaleY(24), 9);
  // Four parts as wide as their share of the time, roughly.
  Total := SpRightEdge - SpMargin - 3 * ScaleX(4);
  SegmentLeft := SpMargin;
  for i := 0 to 3 do
  begin
    case i of
      0: SegmentWidth := (Total * 7) div 100;
      1: SegmentWidth := (Total * 25) div 100;
      2: SegmentWidth := (Total * 50) div 100;
    else
      SegmentWidth := SpRightEdge - SegmentLeft;
    end;
    SpSegmentTracks[i] := SpCreatePanel(Page, SegmentLeft, BarTop, SegmentWidth, ScaleY(7));
    SpSegmentFills[i] := SpCreatePanel(SpSegmentTracks[i], 0, 0, 0, ScaleY(7));
    SegmentLeft := SegmentLeft + SegmentWidth + ScaleX(4);
  end;

  LogMemo.Parent := Page;
  LogMemo.SetBounds(SpMargin, SpRowsTop, SpRightEdge - SpMargin, BarTop - ScaleY(32) - SpRowsTop);
  SpKeep(LogMemo);

  SpDetailsLink := SpCreateText(WizardForm, SpMargin,
    WizardForm.CancelButton.Top + ScaleY(4), 9);
  SpDetailsLink.Cursor := crHand;
  SpDetailsLink.OnClick := @SpToggleDetails;
end;

// Movement between the reads: dots, a pulsing step and the bar without a size.
procedure SpAnimate;
var
  Dots, Track, Segment, Position: Integer;
  Pulse: Boolean;
begin
  if not SpShown then
    Exit;
  SpAnimationTick := SpAnimationTick + 1;
  Dots := (SpAnimationTick div 4) mod 4;
  SpSetCaption(SpTitle, SpTitleBase + Copy('...', 1, Dots));
  Pulse := ((SpAnimationTick div 6) mod 2) = 0;
  if (Pulse <> SpPulseOn) and (SpStep >= 1) and not SpDetailsOpen then
  begin
    SpPulseOn := Pulse;
    if Pulse then
      SpStepIcons[SpStep - 1].Font.Color := BrandTextColor(SpStepColor(SpStep - 1))
    else
      SpStepIcons[SpStep - 1].Font.Color := SpDimColor(BrandTextColor(SpStepColor(SpStep - 1)));
  end;
  if (SpMovingPart >= 0) and not SpDetailsOpen then
  begin
    Track := SpPartTracks[SpMovingPart].Width;
    Segment := Track * 3 div 10;
    Position := (Integer(SpAnimationTick mod 20) * (Track + Segment)) div 20 - Segment;
    if Position < 0 then
      SpSetBar(SpPartFills[SpMovingPart], 0, Segment + Position)
    else if Position + Segment > Track then
      SpSetBar(SpPartFills[SpMovingPart], Position, Track - Position)
    else
      SpSetBar(SpPartFills[SpMovingPart], Position, Segment);
  end;
end;

procedure SpAnimationThunk(hWnd, uMsg, idEvent, dwTime: LongInt);
begin
  SpAnimate;
end;

// The page covers the header and the page body; the buttons stay.
procedure ShowSetupPage(Show: Boolean);
var
  i: Integer;
  Logo: TBitmapImage;
begin
  if (Show = SpShown) or WizardSilent then
    Exit;
  SpShown := Show;
  WizardForm.MainPanel.Visible := not Show;
  WizardForm.InnerNotebook.Visible := not Show;
  WizardForm.Bevel1.Visible := not Show;
  for i := 0 to GetArrayLength(SpControls) - 1 do
    SpControls[i].Visible := Show;
  LogMemo.Visible := Show and SpDetailsOpen;

  Logo := WizardForm.WizardSmallBitmapImage;
  if Show then
  begin
    SpLogoHome := Logo.Parent;
    SpLogoLeft := Logo.Left;
    SpLogoTop := Logo.Top;
    SpLogoWidth := Logo.Width;
    SpLogoHeight := Logo.Height;
    Logo.Parent := WizardForm.InnerPage;
    PlaceLogo(WizardForm.InnerPage.ClientWidth, ScaleX(64), ScaleY(64));
    for i := 0 to 3 do
      SpNeeded[i] := RemainingDownloadBytes(ComponentId(i));
    // What an earlier run left behind would otherwise be shown as this one.
    DeleteFile(GetRuntimeBasePath + '\logs\installer_progress.env');
    ProgressValues := '';
    SpStartTick := GetTickCount;
    SpStep := 1;
    SpPercent := 0;
    SpTitleBase := '';
    SpMovingPart := -1;
    SpSampleCount := 0;
    if SpAnimationProc = 0 then
      SpAnimationProc := CreateCallback(@SpAnimationThunk);
    SpAnimationTimerId := SetTimer(0, 0, SpAnimationMs, SpAnimationProc);
  end
  else
  begin
    Logo.Parent := SpLogoHome;
    Logo.SetBounds(SpLogoLeft, SpLogoTop, SpLogoWidth, SpLogoHeight);
    if SpAnimationTimerId <> 0 then
      KillTimer(0, SpAnimationTimerId);
    SpAnimationTimerId := 0;
  end;
end;
