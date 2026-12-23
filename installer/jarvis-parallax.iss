; Inno Setup 6 script for Jarvis Parallax (per-user, zero-UAC Windows installer)
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

#define MyAppName "Jarvis Parallax"
#define MyAppPublisher "Supradeep Danturti"
#define MyAppURL "https://supradeep.dev"
#define MyAppExeName "JarvisParallax.exe"
#define MyDistDir "..\dist\JarvisParallax"

[Setup]
AppId={{8E9B3C42-7A41-4F6B-9E38-2C41F9A71B20}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\JarvisParallax
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist\installer
OutputBaseFilename=JarvisParallaxSetup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start {#MyAppName} when signing into Windows"; GroupDescription: "Windows Startup:"; Flags: checkedonce

[Files]
Source: "{#MyDistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JarvisParallax"; ValueData: """{app}\{#MyAppExeName}"" --no-browser"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  StateDir: String;
  Answer: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    StateDir := ExpandConstant('{app}\.state');
    if DirExists(StateDir) then
    begin
      if not UninstallSilent then
      begin
        Answer := MsgBox(
          'Do you also want to delete your saved Jarvis Parallax settings, paired devices, logs, and local HTTPS certificates in:' + #13#10 +
          StateDir + #13#10#13#10 +
          'Choose No to preserve your local data for future reinstalls or upgrades.',
          mbConfirmation,
          MB_YESNO or MB_DEFBUTTON2
        );
        if Answer = IDYES then
        begin
          DelTree(StateDir, True, True, True);
        end;
      end;
    end;
  end;
end;
