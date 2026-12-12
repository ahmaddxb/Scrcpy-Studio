; Scrcpy Studio Windows Installer Script (Inno Setup 6)
; Overridable via ISCC.exe /D<Name>=<Value>

#ifndef MyAppVersion
  #define MyAppVersion "1.0.19"
#endif

#ifndef SourceExe
  #define SourceExe "..\dist\ScrcpyStudio.exe"
#endif

#ifndef ScrcpyDir
  #define ScrcpyDir "..\scrcpy"
#endif

#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

#ifndef OutputBaseFilename
  #define OutputBaseFilename "ScrcpyStudio-Setup-v1.0.19"
#endif

[Setup]
AppId={{8F4A9C2E-6B31-4E5D-9A7C-3E1F2D8B5C4A}
AppName=Scrcpy Studio
AppVersion={#MyAppVersion}
AppVerName=Scrcpy Studio {#MyAppVersion}
AppPublisher=Scrcpy Studio
AppPublisherURL=https://github.com/ahmaddxb/Scrcpy-Studio
AppSupportURL=https://github.com/ahmaddxb/Scrcpy-Studio/issues
AppUpdatesURL=https://github.com/ahmaddxb/Scrcpy-Studio/releases
DefaultDirName={autopf}\Scrcpy Studio
DefaultGroupName=Scrcpy Studio
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE.txt
PrivilegesRequired=admin
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBaseFilename}
SetupIconFile=..\ui\assets\icon.ico
UninstallDisplayIcon={app}\ScrcpyStudio.exe
UninstallDisplayName=Scrcpy Studio
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startupicon"; Description: "Start Scrcpy Studio with Windows (minimized to tray)"; GroupDescription: "Startup options:"; Flags: unchecked

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "ScrcpyStudio.exe"; Flags: ignoreversion
Source: "..\LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#ScrcpyDir}\*"; DestDir: "{app}\scrcpy"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{autoprograms}\Scrcpy Studio"; Filename: "{app}\ScrcpyStudio.exe"
Name: "{autodesktop}\Scrcpy Studio"; Filename: "{app}\ScrcpyStudio.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "ScrcpyStudio"; ValueData: """{app}\ScrcpyStudio.exe"" --minimized"; Flags: uninsdeletevalue; Tasks: startupicon

[Run]
Filename: "{app}\ScrcpyStudio.exe"; Description: "{cm:LaunchProgram,Scrcpy Studio}"; Flags: nowait postinstall skipifsilent

[Code]
procedure KillRunningProcesses();
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM ScrcpyStudio.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/F /IM scrcpy.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec('taskkill.exe', '/F /IM adb.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  KillRunningProcesses();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ConfigFile: String;
  DataDir: String;
  LocalDataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    KillRunningProcesses();
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'ScrcpyStudio');
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    if not UninstallSilent then
    begin
      ConfigFile := ExpandConstant('{app}\config.json');
      DataDir := ExpandConstant('{app}\data');
      LocalDataDir := ExpandConstant('{localappdata}\Scrcpy Studio');
      if FileExists(ConfigFile) or DirExists(DataDir) or DirExists(LocalDataDir) then
      begin
        if MsgBox('Do you also want to remove your saved Scrcpy Studio settings, cached app icons, and user-updated Scrcpy binaries?', mbConfirmation, MB_YESNO) = IDYES then
        begin
          if FileExists(ConfigFile) then
            DeleteFile(ConfigFile);
          if DirExists(DataDir) then
            DelTree(DataDir, True, True, True);
          if DirExists(LocalDataDir) then
            DelTree(LocalDataDir, True, True, True);
          RemoveDir(ExpandConstant('{app}'));
        end;
      end;
    end;
  end;
end;
