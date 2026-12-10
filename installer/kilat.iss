; Pemasang Kilat — dibina oleh GitHub Actions (Inno Setup 6)
#define AppName "Kilat"
#define AppVersion "2.1"

[Setup]
AppId={{6F2B7C1E-4E1B-4A8E-9C55-4B494C415401}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Ricky Azwan
DefaultDirName={localappdata}\Programs\Kilat
DefaultGroupName=Kilat
PrivilegesRequired=lowest
OutputBaseFilename=Kilat-Setup
SetupIconFile=..\kilat.ico
UninstallDisplayIcon={app}\Kilat.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "default"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Cipta pintasan di Desktop"; GroupDescription: "Pintasan:"
Name: "startup"; Description: "Mulakan Kilat bila Windows dibuka (dalam dulang sistem)"; GroupDescription: "Pilihan:"; Flags: unchecked
Name: "magnet"; Description: "Jadikan Kilat pembuka pautan magnet dan fail .torrent"; GroupDescription: "Pilihan:"

[Files]
Source: "..\dist\Kilat\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Kilat"; Filename: "{app}\Kilat.exe"
Name: "{group}\Pasang extension pelayar (panduan)"; Filename: "{app}\extension\PANDUAN.html"
Name: "{group}\Folder extension pelayar"; Filename: "{app}\extension"
Name: "{group}\Nyahpasang Kilat"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Kilat"; Filename: "{app}\Kilat.exe"; Tasks: desktopicon
Name: "{userstartup}\Kilat"; Filename: "{app}\Kilat.exe"; Tasks: startup

[Registry]
Root: HKCU; Subkey: "Software\Classes\magnet"; ValueType: string; ValueName: ""; ValueData: "URL:Magnet Link"; Tasks: magnet; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\magnet"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""; Tasks: magnet
Root: HKCU; Subkey: "Software\Classes\magnet\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Kilat.exe"; Tasks: magnet
Root: HKCU; Subkey: "Software\Classes\magnet\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Kilat.exe"" ""%1"""; Tasks: magnet
Root: HKCU; Subkey: "Software\Classes\.torrent"; ValueType: string; ValueName: ""; ValueData: "Kilat.Torrent"; Tasks: magnet; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\Kilat.Torrent"; ValueType: string; ValueName: ""; ValueData: "Fail Torrent (Kilat)"; Tasks: magnet; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Kilat.Torrent\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Kilat.exe"; Tasks: magnet
Root: HKCU; Subkey: "Software\Classes\Kilat.Torrent\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Kilat.exe"" ""%1"""; Tasks: magnet

[Run]
Filename: "{app}\Kilat.exe"; Description: "Buka Kilat sekarang"; Flags: nowait postinstall skipifsilent
Filename: "{app}\extension\PANDUAN.html"; Description: "Buka panduan pasang extension Chrome / Edge (1 minit)"; Flags: shellexec nowait postinstall skipifsilent
Filename: "{app}\extension"; Description: "Buka folder extension"; Flags: shellexec nowait postinstall skipifsilent unchecked

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal\__pycache__"
