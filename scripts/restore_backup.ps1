# Restore an encrypted Potential-tools backup into a separate directory.
# The production database is copied only for schema, never written.
# Usage:
#   .\scripts\restore_backup.ps1 -Backup backups\backup_20261203_020000.json -Target D:\_pt_restore
param(
    [Parameter(Mandatory = $true)][string]$Backup,
    [Parameter(Mandatory = $true)][string]$Target,
    [string]$DbPath = ''
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root 'venv\Scripts\python.exe'
$Script = Join-Path $PSScriptRoot 'restore_backup.py'

if (-not (Test-Path $Python)) { throw "venv python not found: $Python" }
if (-not (Test-Path $Script)) { throw "restore script not found: $Script" }

$cmd = @($Script, '--backup', $Backup, '--target', $Target)
if ($DbPath) { $cmd += @('--db', $DbPath) }

& $Python @cmd
exit $LASTEXITCODE
