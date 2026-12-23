; Установщик Shotter для Windows. Ставится для текущего пользователя, права администратора не нужны.
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6B0C2B0E-6F0B-4C0F-9E55-5B2B7C1D9A41}
AppName=Shotter
AppVersion={#Version}
AppPublisher=Creatorsucsess
AppPublisherURL=https://github.com/Creatorsucsess/shotter
DefaultDirName={autopf}\Shotter
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
AppMutex=ShotterApp
SetupIconFile=..\assets\Shotter.ico
UninstallDisplayIcon={app}\Shotter.exe
OutputDir=..\dist
OutputBaseFilename=Shotter-Windows-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[InstallDelete]
; файлы прежней версии, которых в новой может не быть
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Shotter\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Shotter"; Filename: "{app}\Shotter.exe"

[Registry]
; автозапуск включается в самом приложении; при удалении запись убираем
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Shotter"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Shotter.exe"; Description: "{cm:LaunchProgram,Shotter}"; Flags: nowait postinstall skipifsilent
