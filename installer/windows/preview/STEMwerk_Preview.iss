// Preview build only (ISCC /DStemwerkPreview): the real wizard and page code,
// without an installation. A recorded installer_progress.env sequence is played
// into the folder given with /PREVIEWBASE=; nothing outside it is written.
//
//   /PREVIEWBASE=<empty folder>   required
//   /PREVIEWPAGE=components|device stops the walk through the wizard there
//   /PREVIEWHOLD=<frame name>     the sequence waits there for <base>\preview.stop
//   /PREVIEWOUTCOME=ok|failed|cancelled
//   /PREVIEWDETAILS=1             opens "Show details"
//   /PREVIEWGPU=name|bytes;...    graphics cards to report instead of the real ones
//   /PREVIEWREAPER=missing|old    the last page as without (a new enough) REAPER

var
  PreviewPageId, PreviewTimerId: Integer;
  PreviewBusy, PreviewOpened: Boolean;

function PreviewBase: string;
begin
  Result := RemoveBackslashUnlessRoot(ExpandConstant('{param:PREVIEWBASE|}'));
end;

function InitializeSetup: Boolean;
begin
  Result := (PreviewBase <> '') and DirExists(PreviewBase) and
    (Pos(Lowercase(ExpandConstant('{localappdata}\STEMwerk')), Lowercase(PreviewBase)) <> 1);
  if not Result then
    MsgBox('This is a preview build. Start it with /PREVIEWBASE=<empty test folder>.', mbError, MB_OK);
end;

procedure PreviewAdvance(hWnd, uMsg, idEvent, dwTime: LongInt);
var
  Target: string;
begin
  // The installation itself runs inside the click on Next, so this comes first.
  if (PreviewPageId = wpInstalling) or (PreviewPageId = wpFinished) then
  begin
    if not PreviewOpened and (ExpandConstant('{param:PREVIEWDETAILS|0}') = '1') then
    begin
      PreviewOpened := True;
      if PreviewPageId = wpInstalling then
        SpToggleDetails(nil)
      else
        ResultDetailsClick(nil);
    end;
    Exit;
  end;
  if PreviewBusy then
    Exit;
  Target := Lowercase(ExpandConstant('{param:PREVIEWPAGE|}'));
  if ((Target = 'components') and (PreviewPageId = ComponentPage.ID)) or
     ((Target = 'device') and (PreviewPageId = DevicePage.ID)) then
    Exit;
  if PreviewPageId = wpLicense then
    WizardForm.LicenseAcceptedRadio.Checked := True;
  if WizardForm.NextButton.Enabled and WizardForm.NextButton.Visible then
  begin
    PreviewBusy := True;
    try
      WizardForm.NextButton.OnClick(WizardForm.NextButton);
    finally
      PreviewBusy := False;
    end;
  end;
end;

procedure PreviewPageChanged(CurPageID: Integer);
begin
  if PreviewPageId <> CurPageID then
    PreviewOpened := False;
  PreviewPageId := CurPageID;
  if PreviewTimerId = 0 then
    PreviewTimerId := SetTimer(0, 0, 500, CreateCallback(@PreviewAdvance));
end;
