; Zerknij for Windows 11, installed per user (no administrator). Compiled by build.py:
;   ISCC.exe /DAppVersion=<version> /DStage=<stage directory> /O<output directory> zerknij.iss
; Inno only copies files; the install logic is in the daemon's commands `service-stop`,
; `bundle-install` and `bundle-uninstall`. Saved as UTF-8 with BOM (Polish texts).

#ifndef AppVersion
  #error Pass the version: /DAppVersion=<version>
#endif
#ifndef Stage
  #error Pass the stage directory: /DStage=<directory>
#endif

[Setup]
AppId={{951C9B36-8EA1-48C2-96D5-B768F7F70A27}
AppName=Zerknij
AppVersion={#AppVersion}
AppPublisher=Zerknij
PrivilegesRequired=lowest
DefaultDirName={autopf}\Zerknij
; Always %LOCALAPPDATA%\Programs\Zerknij: [InstallDelete] and [UninstallDelete] never reach a
; folder the user picked.
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
OutputBaseFilename=zerknij-setup-{#AppVersion}
UninstallDisplayIcon={app}\runtime\pythonw.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
UninstallLogging=yes

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[InstallDelete]
; An upgrade replaces the runtime and the resources as a whole: no files of the older version
; (packages, firmware images) stay behind. Runs after PrepareToInstall stopped the daemon.
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\share"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Zerknij – ustawienia"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-s -X utf8 -m zerknij settings"; WorkingDir: "{app}\runtime"
Name: "{userprograms}\Zerknij – ekran"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-s -X utf8 -m zerknij ui"; WorkingDir: "{app}\runtime"

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-s -X utf8 -m zerknij settings"; Description: "Otwórz ustawienia"; Flags: postinstall nowait skipifsilent; Check: BundleInstalled

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
const
  StopFailed = 'Nie udało się zatrzymać daemona Zerknij. Zamknij go i uruchom instalator ponownie.';
  StartFailed = 'Nie udało się uruchomić daemona Zerknij.';
  UninstallStopFailed = 'Daemon Zerknij dalej działa (może uruchomiony ręcznie), więc nic nie zostało usunięte. Zamknij go i uruchom odinstalowanie ponownie.';
  RemoveExtensions = 'Rozszerzenie w Chrome/Edge i dodatek w Thunderbirdzie usuń ręcznie w ustawieniach przeglądarki i Thunderbirda.';
  Stopping = 'Zatrzymywanie daemona Zerknij…';
  Starting = 'Uruchamianie daemona Zerknij…';
  { bundle-uninstall's exit code when the daemon still runs and it removed nothing
    (bundle_commands.DAEMON_RUNNING_EXIT). }
  DaemonRunningExit = 3;

var
  BundleInstallFailed: Boolean;

{ Runs `python.exe -s -X utf8 -m zerknij <Args>` of the installation, hidden, and waits.
  The exit code, or -1 when it could not be started. }
function RunZerknij(const Args: String): Integer;
var
  ResultCode: Integer;
begin
  if Exec(ExpandConstant('{app}\runtime\python.exe'), '-s -X utf8 -m zerknij ' + Args, '',
          SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := ResultCode
  else
    Result := -1;
  Log(Format('zerknij %s: %d', [Args, Result]));
end;

{ An upgrade: the running daemon holds the runtime's files, so stop it first; if it does not
  stop, abort before anything is overwritten. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\runtime\python.exe')) then
  begin
    WizardForm.StatusLabel.Caption := Stopping;
    if RunZerknij('service-stop') <> 0 then
      Result := StopFailed;
  end;
end;

{ The first config, the autostart task and the daemon's start; the files stay on failure. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Report: String;
  Text: AnsiString;
  Message: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  Report := ExpandConstant('{tmp}\bundle-install.txt');
  WizardForm.StatusLabel.Caption := Starting;
  if RunZerknij('bundle-install --report "' + Report + '"') <> 0 then
  begin
    BundleInstallFailed := True;
    { The report is UTF-8 without BOM; LoadStringFromFile gives its raw bytes. }
    if LoadStringFromFile(Report, Text) then
      Message := Trim(UTF8Decode(Text))
    else
      Message := StartFailed;
    SuppressibleMsgBox(Message, mbError, MB_OK, IDOK);
  end;
end;

{ "Otwórz ustawienia" only when the daemon runs. }
function BundleInstalled: Boolean;
begin
  Result := not BundleInstallFailed;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  case CurUninstallStep of
    usUninstall:
      { The daemon, the autostart task and the hooks. A daemon that does not stop holds the
        program's files, so the uninstall ends here, before anything (the uninstall entry
        included) is removed: Abort in usUninstall exits the uninstaller. Other failures are
        best effort, only logged. }
      if RunZerknij('bundle-uninstall') = DaemonRunningExit then
      begin
        if not UninstallSilent then
          MsgBox(UninstallStopFailed, mbError, MB_OK);
        Abort;
      end;
    usPostUninstall:
      begin
        DelTree(ExpandConstant('{userappdata}\zerknij'), True, True, True);
        DelTree(ExpandConstant('{localappdata}\zerknij'), True, True, True);
        if not UninstallSilent then
          MsgBox(RemoveExtensions, mbInformation, MB_OK);
      end;
  end;
end;
