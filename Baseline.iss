#define MyAppName "Baseline"
#define MyAppVersion "1.0"
#define MyAppPublisher "Flower COCO"
#define MyAppExeName "Baseline.exe"

; ✅ PyInstaller onedir 输出目录（必须是 dist\Baseline 这一层）
#define MySourceDir "D:\xiangmu\Baseline\dist\Baseline"

; ✅ 安装包图标（你项目根目录的 ico）
#define MyIconPath "D:\xiangmu\Baseline\Baseline.ico"

; ✅ 编译后的安装包输出目录
#define MyOutputDir "D:\xiangmu\安装好的exe\Baseline\Baseline 1.0"

[Setup]
; ✅ AppId 固定即可（别每次改），我给你写死一个
AppId={{8D2C7E34-5F6A-4D3F-9F11-BASELINE10FCOCO}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}

; ✅ 默认安装路径
DefaultDirName={autopf}\{#MyAppName} {#MyAppVersion}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes

; ✅ 安装包输出位置与文件名
OutputDir={#MyOutputDir}
OutputBaseFilename={#MyAppName}_Setup_{#MyAppVersion}

Compression=lzma2
SolidCompression=yes

; ✅ 你爸电脑是64位：这里让它在64位模式安装更稳
ArchitecturesInstallIn64BitMode=x64
ArchitecturesAllowed=x86 x64

; ✅ 图标
SetupIconFile={#MyIconPath}
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面图标"; GroupDescription: "附加任务"; Flags: unchecked

[Files]
; ✅✅✅ 最关键：把 dist\Baseline 整个目录“原样递归”复制到安装目录
; 这会保证 _internal 完整且层级不乱（不会再出现 python311.dll 找不到）
Source: "{#MySourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{commondesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; WorkingDir: "{app}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent; WorkingDir: "{app}"
