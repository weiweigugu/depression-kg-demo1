# 转调项目根目录主流水线（便于在 scripts 目录下双击/运行习惯）
$ErrorActionPreference = "Stop"
& (Join-Path $PSScriptRoot "..\run_pipeline.ps1") @args
