# Monta o instalador em saida\Instalar-Ditado-<versão>.exe (a versão vem do Cargo.toml).
# Precisa: Rust, Python e Inno Setup 6. -Teste gera um instalador separado, que não mexe no Ditado já instalado.
param([string]$Inno = "C:\Program Files (x86)\Inno Setup 6", [string]$Whisper = "", [switch]$Teste)
$ErrorActionPreference = "Stop"
$app = Split-Path $PSScriptRoot
$casa = $env:USERPROFILE
# crt-static: funciona em computadores sem o pacote do Visual C++. remap: não leva o nome das pastas de quem montou.
$env:CARGO_ENCODED_RUSTFLAGS = @("-Ctarget-feature=+crt-static", "--remap-path-prefix=$casa=C:\r", "--remap-path-prefix=$app=C:\ditado") -join [char]0x1f
# o mesmo para as partes em C
$env:_CL_ = "/d1trimfile:$casa\"
Push-Location $app
try {
  $ErrorActionPreference = "Continue"
  cargo build --release --locked
  if ($LASTEXITCODE) { throw "a montagem falhou" }
  if ($Whisper) { python -I "$PSScriptRoot\licencas.py" $Whisper; if ($LASTEXITCODE) { throw "as licenças falharam" } }
  if (-not (Test-Path "$PSScriptRoot\LICENCAS.txt")) { throw "falta LICENCAS.txt: passe -Whisper <arquivo LICENSE do whisper.cpp>" }
  # não deixa sair um programa que conte o nome do usuário de quem montou
  $bytes = [IO.File]::ReadAllBytes("$app\target\release\ditado.exe")
  foreach ($e in [Text.Encoding]::GetEncoding(28591), [Text.Encoding]::Unicode) {
    if ($e.GetString($bytes) -match [regex]::Escape("\Users\$env:USERNAME")) { throw "o programa contém a pasta do usuário" }
    if ($e.GetString($bytes, 1, $bytes.Length - 1) -match [regex]::Escape("\Users\$env:USERNAME")) { throw "o programa contém a pasta do usuário" }
  }
  $v = (Select-String -Path Cargo.toml -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
  $a = @("/Q", "/DVersao=$v", "/DExe=$app\target\release\ditado.exe")
  if ($Teste) { $a += "/DTESTE" }
  & "$Inno\ISCC.exe" @a "$PSScriptRoot\ditado.iss"
  if ($LASTEXITCODE) { throw "o instalador falhou" }
} finally { Pop-Location }
Get-ChildItem "$PSScriptRoot\saida" | Select-Object Name, Length
