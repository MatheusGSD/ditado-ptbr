# Recompila os motores de voz em vendor\ (só é preciso para trocar a versão do whisper.cpp).
# Precisa: Visual Studio Build Tools, fontes do whisper.cpp, Vulkan-Headers, SPIRV-Headers e glslc.
param([string]$Deps = "C:\wfb\dl\x", [string]$Work = "C:\wfb\b")
$ErrorActionPreference = "Continue"
$env:PATH = "C:\Program Files (x86)\Microsoft Visual Studio\Installer;$env:PATH"
$vs = "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools"
$cm = "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake"
cmd /c "`"$vs\VC\Auxiliary\Build\vcvars64.bat`" >nul && set" | ForEach-Object {
  if ($_ -match "^([^=]+)=(.*)$") { Set-Item "env:$($matches[1])" $matches[2] } }
$env:PATH = "$cm\CMake\bin;$cm\Ninja;$Deps\glslc\Library\bin;$env:PATH"
$W = (Get-ChildItem $Deps -Filter "whisper.cpp-*")[0].FullName -replace "\\","/"
$VH = (Get-ChildItem $Deps -Filter "Vulkan-Headers-*")[0].FullName -replace "\\","/"
$SH = (Get-ChildItem $Deps -Filter "SPIRV-Headers-*")[0].FullName -replace "\\","/"
New-Item -ItemType Directory -Force $Work, "$PSScriptRoot\..\vendor" | Out-Null
# biblioteca de importação do vulkan-1.dll, gerada do próprio driver do Windows
if (-not (Test-Path "$Work\vulkan-1.lib")) {
  $ex = dumpbin /exports C:\Windows\System32\vulkan-1.dll | Select-String "\s(vk\w+)" | ForEach-Object { $_.Matches[0].Groups[1].Value }
  "LIBRARY vulkan-1.dll`nEXPORTS`n" + (($ex | Sort-Object -Unique) -join "`n") | Out-File "$Work\vulkan-1.def" -Encoding ascii
  lib /nologo "/def:$Work\vulkan-1.def" /machine:x64 "/out:$Work\vulkan-1.lib"
}
$wk = $Work -replace "\\","/"
if (-not (Test-Path "$Work\spirv")) {
  cmake -G Ninja -S $SH -B "$Work\spirv-b" "-DCMAKE_INSTALL_PREFIX=$wk/spirv" -DSPIRV_HEADERS_ENABLE_TESTS=OFF
  cmake --install "$Work\spirv-b"
}
Copy-Item "$PSScriptRoot\voz.cpp","$PSScriptRoot\CMakeLists.txt" $Work -Force
cmake -G Ninja -S $Work -B "$Work\cpu" -DCMAKE_BUILD_TYPE=Release "-DWHISPER_SRC=$W" -DVOZ_NAME=voz_cpu
cmake --build "$Work\cpu"
cmake -G Ninja -S $Work -B "$Work\gpu" -DCMAKE_BUILD_TYPE=Release "-DWHISPER_SRC=$W" -DVOZ_NAME=voz_gpu -DGGML_VULKAN=ON "-DVulkan_INCLUDE_DIR=$VH/include" "-DVulkan_LIBRARY=$wk/vulkan-1.lib" "-DVulkan_GLSLC_EXECUTABLE=$($Deps -replace '\\','/')/glslc/Library/bin/glslc.exe" "-DCMAKE_PREFIX_PATH=$wk/spirv" "-DCMAKE_CXX_FLAGS=/I$wk/spirv/include /EHsc"
cmake --build "$Work\gpu"
Copy-Item "$Work\cpu\voz_cpu.dll","$Work\gpu\voz_gpu.dll" "$PSScriptRoot\..\vendor" -Force
Get-ChildItem "$PSScriptRoot\..\vendor"
