[Setup]
AppId={{59A5BA7B-F670-43B9-85A0-76D59D68C3DF}
AppName=ECO
AppVersion={#EcoVersion}
AppPublisher=ECO Project
AppPublisherURL=https://github.com/zong-technology/ECO
AppSupportURL=https://github.com/zong-technology/ECO/issues
VersionInfoVersion={#WindowsVersion}
VersionInfoTextVersion={#EcoVersion}
VersionInfoProductVersion={#WindowsVersion}
VersionInfoProductTextVersion={#EcoVersion}
DefaultDirName={localappdata}\Programs\ECO
DisableDirPage=no
DisableProgramGroupPage=yes
DefaultGroupName=ECO
AllowNoIcons=yes
UninstallDisplayIcon={app}\ECO.exe
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir={#ReleaseDir}
OutputBaseFilename=ECO-{#EcoVersion}-windows-x64-setup

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "zhcn"; MessagesFile: "{#ChineseMessages}"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ECO"; Filename: "{app}\ECO.exe"; WorkingDir: "{app}"; Check: not WizardNoIcons

[Run]
Filename: "{app}\ECO.exe"; Description: "{cm:LaunchProgram,ECO}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent unchecked
