; Instalador do Ditado (Inno Setup 6). Montado por montar.ps1.
; Instala só para a pessoa que abriu, sem pedir senha de administrador.
#ifdef TESTE
  #define Nome "Ditado (teste)"
  #define Id "DitadoTeste"
#else
  #define Nome "Ditado"
  #define Id "Ditado"
#endif

[Setup]
AppId={#Id}
AppName={#Nome}
AppVersion={#Versao}
AppVerName={#Nome} {#Versao}
VersionInfoVersion={#Versao}
DefaultDirName={autopf}\{#Nome}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=saida
#ifdef TESTE
OutputBaseFilename=teste
#else
OutputBaseFilename=Instalar-Ditado-{#Versao}
AppMutex=DitadoAberto
#endif
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\ditado.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Messages]
pt.SetupAppRunningError=O %1 está aberto.%n%nClique com o botão direito no ícone dele, perto do relógio, e escolha Sair. Depois clique em OK.
pt.UninstallAppRunningError=O %1 está aberto.%n%nClique com o botão direito no ícone dele, perto do relógio, e escolha Sair. Depois clique em OK.
pt.FinishedLabel=O [name] foi instalado.%n%nNa primeira vez, abra "Voz e IA" e baixe um modelo de voz. A revisão por IA é opcional e usa a sua própria chave ou um servidor seu.

[Tasks]
Name: "mesa"; Description: "Criar um atalho na área de trabalho"

[Files]
Source: "{#Exe}"; DestDir: "{app}"; DestName: "ditado.exe"; Flags: ignoreversion
Source: "..\vendor\voz_cpu.dll"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\vendor\voz_gpu.dll"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\vendor\transcribe\*.dll"; DestDir: "{app}\transcribe"; Flags: ignoreversion
Source: "LICENCAS.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#Nome}"; Filename: "{app}\ditado.exe"
Name: "{autodesktop}\{#Nome}"; Filename: "{app}\ditado.exe"; Tasks: mesa

[Run]
Filename: "{app}\ditado.exe"; Description: "Abrir o Ditado agora"; Flags: nowait postinstall skipifsilent

[Code]
function IsProcessorFeaturePresent(F: Cardinal): Boolean;
  external 'IsProcessorFeaturePresent@kernel32.dll stdcall';

function InitializeSetup: Boolean;
begin
  Result := True;
  { 40 = AVX2, que o motor de voz usa; processadores desde 2013-2015 têm }
  if not IsProcessorFeaturePresent(40) then
    Result := SuppressibleMsgBox('O processador deste computador é antigo demais para transcrever a voz aqui mesmo. ' +
      'O Ditado só vai funcionar com um servidor de voz externo.' + #13#10#13#10 + 'Instalar mesmo assim?',
      mbConfirmation, MB_YESNO, IDYES) = IDYES;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  V, Dados: String;
begin
  if Step <> usPostUninstall then
    Exit;
  { o início com o Windows é ligado dentro do programa; apaga só se apontar para esta instalação }
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Ditado', V) then
    if Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(V)) > 0 then
      RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Ditado');
#ifndef TESTE
  Dados := ExpandConstant('{localappdata}\Ditado');
  if DirExists(Dados) and not UninstallSilent then
    if MsgBox('Apagar também o histórico, as configurações e os modelos de voz baixados?' + #13#10#13#10 +
      'Isso não tem volta.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Dados, True, True, True);
#endif
end;
