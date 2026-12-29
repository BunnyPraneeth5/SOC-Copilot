; SOC Copilot Windows Installer Script
; =====================================
; Uses Inno Setup to create a professional Windows installer
; 
; Requirements:
;   - Inno Setup 6.x (https://jrsoftware.org/isinfo.php)
;   - Pre-built distribution in dist/SOC Copilot/
;
; Usage:
;   iscc installer/installer.iss
;
; Output:
;   dist/SOC_Copilot_Setup_1.0.0-beta.1.exe

#define MyAppName "SOC Copilot"
#define MyAppVersion "1.0.0-beta.1"
#define MyAppPublisher "SOC Copilot Team"
#define MyAppURL "https://github.com/BunnyPraneeth5/SOC-Copilot"
#define MyAppExeName "SOC Copilot.exe"

[Setup]
; Application metadata
AppId={{8B3F4A2E-5C1D-4E7F-9A2B-3D4E5F6A7B8C}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}

; Installation settings
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=SOC_Copilot_Setup_{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

; Privileges (install to user folder by default, no admin required)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog

; Appearance
SetupIconFile=..\assets\icon.ico
WizardImageFile=compiler:WizModernImage.bmp
WizardSmallImageFile=compiler:WizModernSmallImage.bmp

; Architecture
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "startmenuicon"; Description: "Create Start Menu shortcut"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
; Main application files from PyInstaller output
Source: "..\dist\SOC Copilot\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; The app writes nothing here: alerts, logs, settings and the investigation
; cache go to %LOCALAPPDATA%\SOC Copilot (core.paths.data_root), so the
; program folder can stay read-only, also under C:\Program Files.

[Icons]
; Start menu shortcut
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: startmenuicon
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"

; Desktop shortcut (optional)
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; Option to launch after install
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
// Custom code for installation validation

function InitializeSetup(): Boolean;
begin
  Result := True;
  
  // Check for minimum Windows version (Windows 10)
  if not IsWin64 then
  begin
    MsgBox('SOC Copilot requires a 64-bit version of Windows.', mbError, MB_OK);
    Result := False;
  end;
end;

[UninstallDelete]
; User data in %LOCALAPPDATA%\SOC Copilot and saved API keys (Windows
; Credential Manager, "SOC Copilot") are kept on uninstall, so a reinstall
; finds them. Delete that folder and the credentials to remove them.

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%nSOC Copilot is an offline Security Operations Center analysis tool with hybrid ML detection.%n%n⚠ This is a BETA release. Features may change in future versions.%n%nNo administrator privileges required for default installation.
