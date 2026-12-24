; Script de Inno Setup 6 para Mixcoara Desktop (Windows)
; Compilar vía desktop-app\build_exe.ps1 o:
;   ISCC.exe /DAppVersion=3.1.0 desktop-app\installer\Mixcoara.iss

#ifndef AppVersion
  #define AppVersion "3.1.0"
#endif

#define AppName "Mixcoara"
#define AppPublisher "Mixcoara"
#define AppExeName "Mixcoara.exe"

[Setup]
AppId={{8F4A2C7E-3B19-4D62-9A5E-7C1D0E4B2F91}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\assets\mixcoara.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
OutputDir=..\dist\installer
OutputBaseFilename=Mixcoara-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\Mixcoara\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

; Nota: No se eliminan %LOCALAPPDATA%\Mixcoara ni Descargas\Mixcoara al desinstalar
; para preservar siempre las bóvedas, configuración, reportes y archivos del usuario.
