<#
.SYNOPSIS
  Test stages only: preflight, isolated TEST stack, dependencies, migrations, the full
  regression suite and the PostgreSQL, Redis/MinIO, Ollama, RAG, voice, exploit-probe and
  acceptance stages. No image build, no deployment.
#>
. (Join-Path $PSScriptRoot '_common.ps1')
Invoke-Selia @('pipeline', '--only', '1,2,3,4,9,10,11,12,13,14,15,16')
