<#
.SYNOPSIS
  Checks Docker, GPU, Ollama models, speech models, virtualenv, config, disk and ports.
.NOTES
  Exit 0 = ready, 2 = BLOCKED (the output says exactly what is missing).
#>
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('preflight')
