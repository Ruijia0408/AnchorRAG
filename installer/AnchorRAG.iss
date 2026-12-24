[Setup]
AppId=AnchorRAG.Desktop
AppName=AnchorRAG
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\AnchorRAG
DisableDirPage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=AnchorRAG-{#Version}-win-x64-setup
Compression=lzma2/fast
SolidCompression=yes
SetupIconFile={#Source}\console\console.ico
UninstallDisplayIcon={app}\console\console.ico
CloseApplications=yes
#ifdef Sandbox
Uninstallable=yes
CreateUninstallRegKey=no
UsePreviousAppDir=no
#endif

[Languages]
#if FileExists(CompilerPath + "Languages\\ChineseSimplified.isl")
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif
Name: "en"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

#ifndef Sandbox
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"
[Icons]
Name: "{userprograms}\AnchorRAG"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-X utf8 ""{app}\control.py"""; WorkingDir: "{app}"; IconFilename: "{app}\console\console.ico"
Name: "{userdesktop}\AnchorRAG"; Filename: "{app}\runtime\pythonw.exe"; Parameters: "-X utf8 ""{app}\control.py"""; WorkingDir: "{app}"; IconFilename: "{app}\console\console.ico"; Tasks: desktopicon
[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: "-X utf8 ""{app}\control.py"""; WorkingDir: "{app}"; Description: "启动 AnchorRAG"; Flags: postinstall nowait skipifsilent
#endif

[Code]
var
  Paths: TInputDirWizardPage;
  LastDir: String;

procedure InitializeWizard;
begin
  Paths := CreateInputDirPage(wpSelectDir, '资料与模型', '可选择不同磁盘，卸载时保留。',
    '已有知识库请选包含 Documents 的上级目录。请先退出旧版及其后台索引。', False, '');
  Paths.Add('知识库根目录：');
  Paths.Add('模型目录：');
end;

procedure CurPageChanged(Page: Integer);
var
  Dir, Value: String;
  Old: TArrayOfString;
begin
  Dir := WizardDirValue;
  if (Page = Paths.ID) and (LastDir <> Dir) then begin
    LastDir := Dir;
    Value := ExpandConstant('{localappdata}\AnchorRAG\Data');
    if FileExists(Dir + '\knowledge.sqlite') then Value := Dir;
    if FileExists(Dir + '\data-root.txt') then
      if LoadStringsFromFile(Dir + '\data-root.txt', Old) then if GetArrayLength(Old) > 0 then Value := Old[0];
    Paths.Values[0] := ExpandConstant('{param:DATA|' + Trim(Value) + '}');
    Value := AddBackslash(Paths.Values[0]) + 'models';
    if FileExists(Dir + '\model-root.txt') then
      if LoadStringsFromFile(Dir + '\model-root.txt', Old) then if GetArrayLength(Old) > 0 then Value := Old[0];
    Paths.Values[1] := ExpandConstant('{param:MODELS|' + Trim(Value) + '}');
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Lines: TArrayOfString;
begin
  if Step = ssPostInstall then begin
    SetArrayLength(Lines, 1);
    Lines[0] := Paths.Values[0];
    if not ForceDirectories(Lines[0]) or not SaveStringsToUTF8File(ExpandConstant('{app}\data-root.txt'), Lines, False) then
      RaiseException('无法写入资料目录配置');
    Lines[0] := Paths.Values[1];
    if not ForceDirectories(Lines[0]) or not SaveStringsToUTF8File(ExpandConstant('{app}\model-root.txt'), Lines, False) then
      RaiseException('无法写入模型目录配置');
  end;
end;
