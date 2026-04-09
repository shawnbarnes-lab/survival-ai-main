; SurvivalAI PC Edition — Inno Setup Script
; Packages the electron-builder win-unpacked output into a proper Windows installer
; No size limit (unlike NSIS's 2 GB cap)

#define MyAppName "SurvivalAI"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Shawnderrick Barnes"
#define MyAppURL "https://github.com/shawnbarnes-lab/survival-ai-main"
#define MyAppExeName "SurvivalAI.exe"

[Setup]
AppId={{B8F3A2E1-7C4D-4E5F-9A1B-2D3E4F5A6B7C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=assets\LICENSE.txt
; Output settings
OutputDir=dist
OutputBaseFilename=SurvivalAI-Setup-{#MyAppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
; Compression — lzma2/normal to avoid OOM on 33 GB dataset
Compression=lzma2/normal
SolidCompression=no
LZMANumBlockThreads=2
; No disk spanning — light installer fits in single exe
DiskSpanning=no
; 64-bit only
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Minimum Windows 10
MinVersion=10.0
; Install size: ~4 GB app + ~30 GB downloaded on first run
ExtraDiskSpaceRequired=35433480192
; Privileges
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; UI
WizardStyle=modern
WizardSizePercent=120

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Package the entire win-unpacked directory
Source: "dist\win-unpacked\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
