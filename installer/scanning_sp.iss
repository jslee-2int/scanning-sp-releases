; Inno Setup script — build with installer\build.ps1 (passes /DAppVersion=x.y.z)
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Scanning SP"
#define AppExe "ScanningSP.exe"
#define Publisher "Bright Quantum"

[Setup]
; keep this GUID forever: it identifies the app for upgrades/uninstall
AppId={{6F3B2C1E-8A4D-4E7B-9C2F-5D1A0B7E3C91}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#Publisher}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\ScanningSP
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=ScanningSP-Setup-{#AppVersion}
SetupIconFile=..\scanner\gui\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
CloseApplications=yes

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "build\dist\ScanningSP\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; drop files of the previous version (the onedir layout changes between builds)
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; GigE camera traffic: allow the exe through Windows Firewall (otherwise a prompt on first run)
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName}"" dir=in action=allow program=""{app}\{#AppExe}"" enable=yes profile=any"; Flags: runhidden
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; in-app updater runs the installer with /SILENT /RELAUNCH=1 -> start the program again
Filename: "{app}\{#AppExe}"; Flags: nowait skipifnotsilent runasoriginaluser; Check: RelaunchRequested

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; RunOnceId: "DelFirewallRule"

[Code]
function RelaunchRequested(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// Warn (don't block) when the vendor SDKs the app loads at runtime are missing.
function InitializeSetup(): Boolean;
var
  Missing: String;
begin
  Missing := '';
  if not FileExists(ExpandConstant('{commonpf64}\Thorlabs XA\SDK\Native (C, C++)\Libraries\x64\tlmc_xa_native.dll')) then
    Missing := Missing + #13#10 + '  - Thorlabs XA (스테이지)' + #13#10 +
               '      https://www.thorlabs.com/software-pages/XA';
  if not FileExists(ExpandConstant('{sys}\MVCAMSDK_X64.dll')) and
     (FileSearch('MVCAMSDK_X64.dll', GetEnv('PATH')) = '') then
    Missing := Missing + #13#10 + '  - HuaTeng Vision SDK for Windows (카메라)' + #13#10 +
               '      https://www.huatengvision.com/download/1/';
  // the spectrometer's libusb0 driver comes with ENLIGHTEN
  if not FileExists(ExpandConstant('{sys}\libusb0.dll')) then
    Missing := Missing + #13#10 + '  - Wasatch ENLIGHTEN (분광기 드라이버)' + #13#10 +
               '      https://wasatchphotonics.com/product-category/software/';
  if Missing <> '' then
    Result := MsgBox('다음 장비 소프트웨어를 찾지 못했습니다:' + Missing + #13#10#13#10 +
                     '설치 후 해당 장비를 사용하려면 제조사 소프트웨어를 먼저 설치해야 합니다.' + #13#10 +
                     '계속 설치할까요?', mbConfirmation, MB_YESNO) = IDYES
  else
    Result := True;
end;
