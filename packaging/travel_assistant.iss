#ifndef AppName
  #define AppName "差1点"
#endif
#ifndef AppVersion
  #define AppVersion "V1.3.10"
#endif
#ifndef AppDisplayVersion
  #define AppDisplayVersion "V1.3.10"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\windows\差一点"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif
#ifndef IconFile
  #define IconFile "..\app\assets\travel_assistant_v12.ico"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "1.3.10.0"
#endif

[Setup]
AppId={{8A53F709-71FA-4E6A-914E-5487A19742D9}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppDisplayVersion}
AppPublisher=Firenze Crane Studio
DefaultDirName={localappdata}\Programs\差一点
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
UsePreviousAppDir=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename={#AppName}_{#AppVersion}_Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\差一点.exe
; Avoid opaque ultra/solid packing.  The slightly larger standard archive is
; easier for endpoint-security products to inspect and reduces heuristic hits.
Compression=lzma2/normal
SolidCompression=no
WizardStyle=modern
WizardSizePercent=110
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductName={#AppName}
VersionInfoDescription=国内差旅报销材料整理工具
VersionInfoCompany=Firenze Crane Studio
VersionInfoCopyright=Firenze Crane Studio
#ifdef UseCodeSign
SignTool=byparam $f
SignedUninstaller=yes
#endif

[Languages]
Name: "chinesesimp"; MessagesFile: "{#SourcePath}\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建“{#AppName}”快捷方式"; GroupDescription: "安装完成后："; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\差1点_使用说明与安全承诺.pdf"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\差一点.exe"; WorkingDir: "{app}"
Name: "{autoprograms}\{#AppName}使用说明与安全承诺"; Filename: "{app}\差1点_使用说明与安全承诺.pdf"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\差一点.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[InstallDelete]
Type: files; Name: "{autoprograms}\差一点.lnk"; Check: IsLegacyShortcut(ExpandConstant('{autoprograms}\差一点.lnk'))
Type: files; Name: "{autodesktop}\差一点.lnk"; Check: IsLegacyShortcut(ExpandConstant('{autodesktop}\差一点.lnk'))

[Run]
Filename: "{app}\差一点.exe"; Description: "启动{#AppName}"; Flags: nowait postinstall skipifsilent; Check: not IsUpgrade
Filename: "{app}\差一点.exe"; Parameters: "--updated"; Description: "启动{#AppName}"; Flags: nowait postinstall skipifsilent; Check: IsUpgrade

[Code]
var
  UpgradeDetected: Boolean;

function ReadVersionPart(var Version: String): Integer;
var
  DotPosition: Integer;
  Part: String;
begin
  DotPosition := Pos('.', Version);
  if DotPosition = 0 then
  begin
    Part := Version;
    Version := '';
  end
  else
  begin
    Part := Copy(Version, 1, DotPosition - 1);
    Delete(Version, 1, DotPosition);
  end;
  if (Length(Part) > 0) and ((Part[1] = 'V') or (Part[1] = 'v')) then
    Delete(Part, 1, 1);
  Result := StrToIntDef(Part, 0);
end;

function CompareApplicationVersions(LeftVersion, RightVersion: String): Integer;
var
  Index: Integer;
  LeftPart: Integer;
  RightPart: Integer;
begin
  Result := 0;
  for Index := 1 to 4 do
  begin
    LeftPart := ReadVersionPart(LeftVersion);
    RightPart := ReadVersionPart(RightVersion);
    if LeftPart < RightPart then
    begin
      Result := -1;
      Exit;
    end;
    if LeftPart > RightPart then
    begin
      Result := 1;
      Exit;
    end;
  end;
end;

function GetInstalledVersion(var InstalledVersion: String): Boolean;
var
  UninstallKey: String;
begin
  UninstallKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{8A53F709-71FA-4E6A-914E-5487A19742D9}_is1';
  Result := RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', InstalledVersion);
end;

function IsUpgrade(): Boolean;
begin
  Result := UpgradeDetected;
end;

function IsLegacyShortcut(ShortcutPath: String): Boolean;
var
  Shell, Shortcut: Variant;
begin
  Result := False;
  if not UpgradeDetected or not FileExists(ShortcutPath) then
    Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(ShortcutPath);
    Result := CompareText(Shortcut.TargetPath, ExpandConstant('{app}\差一点.exe')) = 0;
  except
    Log('Could not verify shortcut target: ' + ShortcutPath);
  end;
end;

function HasWebView2Runtime(): Boolean;
var
  RuntimeVersion: String;
  RuntimeKey: String;
begin
  RuntimeKey := 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := RegQueryStringValue(HKLM32, RuntimeKey, 'pv', RuntimeVersion);
  if not Result then
    Result := RegQueryStringValue(HKCU, RuntimeKey, 'pv', RuntimeVersion);
  Result := Result and (RuntimeVersion <> '') and (RuntimeVersion <> '0.0.0.0');
end;

function InitializeSetup(): Boolean;
var
  InstalledVersion: String;
begin
  Result := True;
  if not HasWebView2Runtime() then
  begin
    MsgBox('{#AppName}需要 Microsoft Edge WebView2 Runtime。请先从微软官网安装 Evergreen Runtime，再重新运行安装程序。' + #13#10 + #13#10 + 'https://developer.microsoft.com/microsoft-edge/webview2/' + #13#10 + #13#10 + '离线电脑可使用微软提供的独立离线安装程序。', mbError, MB_OK);
    Result := False;
    Exit;
  end;
  UpgradeDetected := GetInstalledVersion(InstalledVersion);
  if UpgradeDetected and
     (CompareApplicationVersions('{#AppVersionNumeric}', InstalledVersion) < 0) then
  begin
    MsgBox(
      '当前电脑已经安装较新的{#AppName} ' + InstalledVersion +
      '，不能安装较旧的 {#AppVersion}。',
      mbError,
      MB_OK
    );
    Result := False;
  end;
end;
