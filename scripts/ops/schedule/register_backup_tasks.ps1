<#
.SYNOPSIS
  Windows Task Scheduler definitions for Selia's encrypted backups. Without -Install it only PRINTS them.
.DESCRIPTION
  Selia Backup Logical   daily 02:00       scheduled_backup.py logical
  Selia Backup Base      daily 02:30       scheduled_backup.py base      (only with -WithPitr)
  Selia Backup WAL       every minute      scheduled_backup.py wal-ship  (only with -WithPitr)
  Tasks run as the current user, without elevation, only while that user is logged on (Docker Desktop has the same
  limit). StartWhenAvailable catches up a run missed while the laptop was asleep.
  The encryption key is read from infra\selia-prod.env at run time; it is not stored in the task.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts/ops/schedule/register_backup_tasks.ps1 -WithPitr            # preview
  powershell -ExecutionPolicy Bypass -File scripts/ops/schedule/register_backup_tasks.ps1 -WithPitr -Install   # register
  powershell -ExecutionPolicy Bypass -File scripts/ops/schedule/register_backup_tasks.ps1 -Remove              # unregister
#>
param([switch]$Install, [switch]$Remove, [switch]$WithPitr, [string]$CopyTo = '')
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$Python = Join-Path $Root '.venv\Scripts\pythonw.exe'   # no console window every minute
$Folder = '\Selia\'

if ($Install -and $Remove) { throw 'Use -Install or -Remove, not both.' }
if ($Remove) {
    Get-ScheduledTask -TaskPath $Folder -ErrorAction SilentlyContinue | Where-Object TaskName -like 'Selia Backup *' |
        ForEach-Object { Unregister-ScheduledTask -TaskPath $Folder -TaskName $_.TaskName -Confirm:$false; "removed $($_.TaskName)" }
    return
}

$jobs = @(@{ Name = 'Selia Backup Logical'; Cmd = 'logical'; Limit = 60
             Trigger = New-ScheduledTaskTrigger -Daily -At '02:00' })
if ($WithPitr) {
    $jobs += @{ Name = 'Selia Backup Base'; Cmd = 'base'; Limit = 120
                Trigger = New-ScheduledTaskTrigger -Daily -At '02:30' }
    $jobs += @{ Name = 'Selia Backup WAL'; Cmd = 'wal-ship'; Limit = 30
                Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 1) }
}
foreach ($j in $jobs) {
    $arguments = "scripts\ops\scheduled_backup.py $($j.Cmd) --env-file infra\selia-prod.env"
    if ($CopyTo) { $arguments += " --copy-to `"$CopyTo`"" }
    if (-not $Install) {
        [pscustomobject]@{ Task = "$Folder$($j.Name)"; Runs = "$Python $arguments"; StartIn = $Root
                           Trigger = if ($j.Trigger.Repetition.Interval) { "every $($j.Trigger.Repetition.Interval)" } else { "daily $(([datetime]$j.Trigger.StartBoundary).ToString('HH:mm'))" } } | Format-List
        continue
    }
    if (-not (Test-Path $Python)) { throw "Not found: $Python" }
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes $j.Limit)
    $action = New-ScheduledTaskAction -Execute $Python -Argument $arguments -WorkingDirectory $Root
    Register-ScheduledTask -TaskPath $Folder -TaskName $j.Name -Action $action -Trigger $j.Trigger -Settings $settings `
        -Description 'Selia encrypted backup (scripts/ops/schedule/register_backup_tasks.ps1)' | Out-Null
    "registered $Folder$($j.Name)"
}
if (-not $Install) { 'PREVIEW ONLY: nothing was registered. Add -Install to register these tasks.' }
