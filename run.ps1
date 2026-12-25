# -*- mode: powershell -*-
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$port = if ($env:CCIS_PORT) { $env:CCIS_PORT } else { "8000" }
$env:CCIS_PORT = $port

Write-Host "置信铃盾 / CCIS" -ForegroundColor Cyan
Write-Host "技术名：置信协同拦截系统" -ForegroundColor DarkGray
Write-Host "启动本地原型：http://127.0.0.1:$port" -ForegroundColor Gray

python -u serve.py
