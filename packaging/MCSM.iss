; MCSM のインストーラー(Inno Setup 6)。GitHub Actions で dist\MCSM を固めて作る。
; 使い方: iscc /DMyVersion=1.0.0 packaging\MCSM.iss  → dist\MCSM-Setup-1.0.0.exe

#ifndef MyVersion
  #define MyVersion "0.0.0"
#endif

[Setup]
AppId={{6F1C2B7E-4D3A-4E1B-9C55-2B7D8E3A9F10}
AppName=MCSM
AppVersion={#MyVersion}
AppVerName=MCSM {#MyVersion}
AppPublisher=sunaneko1223
AppPublisherURL=https://github.com/sunaneko1223/MCSM
AppSupportURL=https://github.com/sunaneko1223/MCSM/issues
AppUpdatesURL=https://github.com/sunaneko1223/MCSM/releases
; 「自分だけ」(管理者の確認なし)が普通。最初の画面で「すべてのユーザー」も選べる
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\MCSM
DefaultGroupName=MCSM
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\MCSM.exe
UninstallDisplayName=MCSM
OutputDir=..\dist
OutputBaseFilename=MCSM-Setup-{#MyVersion}
SetupIconFile=..\mcsm\ui\assets\icon.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
; 動いている MCSM(画面・コア)は [Code] で確かめる(アプリの中からのアップデートでは、終わるのを待つ)
CloseApplications=no
; 動いている間、AI アプリが mcsm-mcp.exe を起動し直してもすぐ終わる(mcsm/frozen.py の setup_running)
SetupMutex=MCSM-Setup

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにショートカットを作る"; GroupDescription: "ショートカット:"
Name: "startup"; Description: "Windows の起動時に MCSM を開く(タスクトレイにしまって起動)"; GroupDescription: "起動:"; Flags: unchecked

[Files]
; 途中で失敗しても前の exe が残るよう、大きい _internal を先に入れる
Source: "..\dist\MCSM\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\MCSM\*.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\MCSM"; Filename: "{app}\MCSM.exe"
Name: "{autodesktop}\MCSM"; Filename: "{app}\MCSM.exe"; Tasks: desktopicon

[Registry]
; アプリ設定の「Windows の起動時に開く」と同じ場所(HKCU\...\Run の MCSM)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MCSM"; ValueData: """{app}\MCSM.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\MCSM.exe"; Description: "MCSM を起動する"; Flags: nowait postinstall skipifsilent
; アプリの中からのアップデート(/SILENT)のあとは、そのまま起動し直す
Filename: "{app}\MCSM.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\_internal.old"

[Code]
const
  RunningMutex = 'MCSM-Running';

var
  OldMoved: Boolean;  { 前の _internal を _internal.old によけてある }

function RunningMsg(): String;
begin
  Result := 'MCSM が動いています。' + #13#10 + #13#10 +
    'タスクトレイの MCSM を右クリックして「コアごと終了…」で終了してから、「OK」を押してください(サーバーも止まります)。';
end;

{ MCSM(画面・コア)が終わるのを待つ。静かに動いているとき(アプリの中からのアップデート)は最大60秒待つ }
function WaitMcsmClosed(Silent: Boolean): Boolean;
var
  i: Integer;
begin
  i := 0;
  while CheckForMutexes(RunningMutex) and (i < 120) and Silent do
  begin
    Sleep(500);
    i := i + 1;
  end;
  Result := True;
  while CheckForMutexes(RunningMutex) do
  begin
    if Silent then
    begin
      Log('MCSM が終わらないので、やめました');
      Result := False;
      exit;
    end;
    if MsgBox(RunningMsg, mbError, MB_OKCANCEL) = IDCANCEL then
    begin
      Result := False;
      exit;
    end;
  end;
end;

{ AI アプリ(Claude など)が動かしている mcsm-mcp.exe を止める。
  _internal を MCSM.exe と共有しているので、動いたままだとファイルを置き換えられず、更新が元に戻ってしまう。
  AI アプリは次に MCSM の道具を使うときに起動し直す }
procedure StopMcpHelpers();
var
  Code: Integer;
begin
  if Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM mcsm-mcp.exe', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Log(Format('mcsm-mcp.exe を止めました(taskkill の終了コード %d)', [Code]))
  else
    Log('taskkill を起動できませんでした');
  Sleep(500);  { 止まったプロセスがファイルを手放すのを待つ }
end;

function InitializeSetup(): Boolean;
begin
  Result := WaitMcsmClosed(WizardSilent);
end;

{ 入れ始める直前(画面で「インストール」を押したあと)に止める }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopMcpHelpers();
  Result := '';
  { 最初の確認のあとで、AI アプリが mcsm-mcp 経由でコアを起動していることがある。もう一度待つ }
  if not WaitMcsmClosed(WizardSilent) then
    Result := RunningMsg;
end;

{ 前のバージョンの部品が残らないよう、_internal をよけてから入れる。
  消すのは入れ終わってから。途中でやめたら、よけておいたものを戻す }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Dir: String;
  i: Integer;
begin
  Dir := ExpandConstant('{app}\_internal');
  if (CurStep = ssInstall) and DirExists(Dir) and FileExists(ExpandConstant('{app}\MCSM.exe')) then
  begin
    DelTree(Dir + '.old', True, True, True);
    i := 0;
    OldMoved := RenameFile(Dir, Dir + '.old');
    while not OldMoved and (i < 10) do
    begin
      Sleep(500);
      OldMoved := RenameFile(Dir, Dir + '.old');
      i := i + 1;
    end;
    if not OldMoved then
      Log('_internal をよけられないので、上書きで入れます');
  end;
  if CurStep = ssPostInstall then
  begin
    OldMoved := False;
    DelTree(Dir + '.old', True, True, True);
  end;
end;

procedure DeinitializeSetup();
var
  Dir: String;
begin
  if not OldMoved then
    exit;
  Dir := ExpandConstant('{app}\_internal');
  DelTree(Dir, True, True, True);
  if not RenameFile(Dir + '.old', Dir) then
    Log('_internal を元に戻せませんでした');
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitMcsmClosed(UninstallSilent);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usUninstall then
    StopMcpHelpers();  { 消すと決まってから止める(確認でやめたときは止めない) }
  if CurUninstallStep = usPostUninstall then
  begin
    { アプリ設定の「起動時に開く」でオンにした分も消す }
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'MCSM');
    Data := ExpandConstant('{userappdata}\MCSM');
    if DirExists(Data) and not UninstallSilent then
      if MsgBox('MCSM の設定・ログ・Web版のアカウントなども消しますか?' + #13#10 + #13#10 +
                '「いいえ」なら残します(入れ直すと元どおりになります)。' + #13#10 +
                'サーバーのフォルダ(ワールド)とバックアップは、どちらでも消しません。',
                mbConfirmation, MB_YESNO) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
