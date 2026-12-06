[Setup]
AppId=MyVideoApp.AntivirusHelper
AppName=My Video App Antivirus Helper
AppVersion={#AppVersion}
AppPublisher=My Video App
DefaultDirName={localappdata}\MyVideoApp\Antivirus Helper
UninstallDisplayName=My Video App 백신 도우미
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableDirPage=yes
DisableProgramGroupPage=yes
OutputBaseFilename=my-video-app-antivirus-setup-windows-x64
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#StageDir}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\*.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StageDir}\MyVideoAppAntivirusHost.exe"; DestDir: "{app}"; Flags: ignoreversion

[Code]
var
  ExtensionIDPage: TInputQueryWizardPage;
  ExtensionIDs: String;

procedure InitializeWizard;
var
  PreviousIDs: String;
begin
  PreviousIDs := GetPreviousData('ExtensionIds', '');
  ExtensionIDPage := CreateInputQueryPage(wpWelcome, 'Chrome 확장 연결',
    '등록할 My Video App 확장의 ID를 입력하세요.',
    'chrome://extensions에서 확장 ID를 복사하세요. 여러 ID는 공백으로 구분하세요.');
  ExtensionIDPage.Add('확장 ID', False);
  ExtensionIDPage.Values[0] := ExpandConstant('{param:ExtensionId|' + PreviousIDs + '}');
end;

function ValidExtensionIDs(IDs: String): Boolean;
var
  I, Letters: Integer;
begin
  Result := False;
  if Length(IDs) > 1024 then Exit;
  Letters := 0;
  for I := 1 to Length(IDs) do
    if IDs[I] = ' ' then
    begin
      if (Letters <> 0) and (Letters <> 32) then Exit;
      Letters := 0;
    end
    else
    begin
      if (IDs[I] < 'a') or (IDs[I] > 'p') then Exit;
      Letters := Letters + 1;
    end;
  Result := Letters = 32;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  ExtensionIDs := Trim(ExtensionIDPage.Values[0]);
  Result := '';
  if not ValidExtensionIDs(ExtensionIDs) then
    Result := 'Chrome 확장 ID는 a부터 p까지의 소문자 32자리입니다.';
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'ExtensionIds', ExtensionIDs);
end;

procedure RunRegistration(Arguments, ErrorMessage: String);
var
  ExitCode: Integer;
begin
  if not Exec(ExpandConstant('{app}\runtime\python.exe'),
    '-I -B "' + ExpandConstant('{app}\setup_windows.py') + '" ' + Arguments,
    ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ExitCode) then
    RaiseException(ErrorMessage);
  if ExitCode <> 0 then RaiseException(ErrorMessage);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    RunRegistration('--extension-ids "' + ExtensionIDs + '"', 'Chrome 백신 도우미를 등록하지 못했습니다.');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RunRegistration('--uninstall', 'Chrome 백신 도우미 등록을 제거하지 못했습니다.');
end;
