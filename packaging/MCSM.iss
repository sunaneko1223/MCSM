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
; 動いている MCSM(画面・コア)があれば、終了してもらう
AppMutex=MCSM-Running
CloseApplications=no

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにショートカットを作る"; GroupDescription: "ショートカット:"
Name: "startup"; Description: "Windows の起動時に MCSM を開く(タスクトレイにしまって起動)"; GroupDescription: "起動:"; Flags: unchecked

[Files]
Source: "..\dist\MCSM\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\MCSM"; Filename: "{app}\MCSM.exe"
Name: "{autodesktop}\MCSM"; Filename: "{app}\MCSM.exe"; Tasks: desktopicon

[Registry]
; アプリ設定の「Windows の起動時に開く」と同じ場所(HKCU\...\Run の MCSM)
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MCSM"; ValueData: """{app}\MCSM.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{app}\MCSM.exe"; Description: "MCSM を起動する"; Flags: nowait postinstall skipifsilent
; アプリの中からのアップデート(/SILENT)のあとは、そのまま起動し直す
Filename: "{app}\MCSM.exe"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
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

[Messages]
SetupAppRunningError=MCSM が動いています。%n%nタスクトレイの MCSM を右クリックして「コアごと終了…」で終了してから、「OK」を押してください(サーバーも止まります)。
UninstallAppRunningError=MCSM が動いています。%n%nタスクトレイの MCSM を右クリックして「コアごと終了…」で終了してから、「OK」を押してください(サーバーも止まります)。
