<#
.SYNOPSIS
    Configuração Automatizada do Firewall do Windows para o Sonivelt (R4).
.DESCRIPTION
    Script auto-elevatório que detecta permissões de Administrador e, se necessário,
    solicita elevação UAC. Idempotentemente cria ou atualiza as regras de firewall
    inbound para mDNS (UDP 5353), RTSP (TCP 5000, 7000) e Áudio RTP (UDP 6000-6010)
    nos perfis de rede Privado e Domínio.
.PARAMETER Remove
    Remove todas as regras criadas pelo Sonivelt.
.PARAMETER CheckOnly
    Verifica o estado atual das regras sem realizar modificações ou solicitar elevação.
#>

[CmdletBinding()]
param(
    [switch]$Remove,
    [switch]$CheckOnly
)

# ------------------------------------------------------------------------------
# 1. Verificação / Exibição em Modo Somente Leitura (-CheckOnly)
# ------------------------------------------------------------------------------
if ($CheckOnly) {
    Write-Host "`n=== Verificando Regras de Firewall para Sonivelt ===" -ForegroundColor Cyan
    $rules = Get-NetFirewallRule -Name "Sonivelt-*" -ErrorAction SilentlyContinue
    if ($rules) {
        foreach ($r in $rules) {
            $pf = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $r -ErrorAction SilentlyContinue
            Write-Host "  [OK] Regra: $($r.DisplayName) ($($r.Name))" -ForegroundColor Green
            Write-Host "       Protocolo: $($pf.Protocol), Portas: $($pf.LocalPort), Habilitada: $($r.Enabled), Perfis: $($r.Profile)" -ForegroundColor Gray
        }
        exit 0
    } else {
        Write-Host "  [!] Nenhuma regra 'Sonivelt-*' encontrada." -ForegroundColor Yellow
        exit 1
    }
}

# ------------------------------------------------------------------------------
# 2. Detecção e Auto-Elevação UAC (Requisito R4)
# ------------------------------------------------------------------------------
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "[!] Permissões de administrador necessárias para configurar o Firewall do Windows." -ForegroundColor Yellow
    Write-Host "[*] Solicitando elevação UAC..." -ForegroundColor Cyan

    $scriptPath = $MyInvocation.MyCommand.Path
    if (-not $scriptPath -or -not (Test-Path $scriptPath)) {
        # Fallback se executado via bloco de código
        $scriptPath = Join-Path $PSScriptRoot "configure_firewall.ps1"
    }

    $psExe = (Get-Process -Id $PID).Path
    $extraArgs = ""
    if ($Remove) { $extraArgs += " -Remove" }

    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$scriptPath`"$extraArgs"

    try {
        Start-Process -FilePath $psExe -ArgumentList $argList -Verb RunAs
        Write-Host "[V] Processo elevado iniciado com sucesso." -ForegroundColor Green
    } catch {
        Write-Host "[X] Falha ao solicitar elevação UAC: $_" -ForegroundColor Red
        exit 1
    }
    exit 0
}

# ------------------------------------------------------------------------------
# 3. Execução Elevada: Remoção ou Criação/Atualização Idempotente
# ------------------------------------------------------------------------------
Write-Host "`n============================================================================" -ForegroundColor Cyan
Write-Host "  Sonivelt - Automação do Firewall do Windows" -ForegroundColor Cyan
Write-Host "============================================================================" -ForegroundColor Cyan

if ($Remove) {
    Write-Host "`n[*] Removendo regras existentes do Sonivelt..." -ForegroundColor Yellow
    $existingRules = Get-NetFirewallRule -Name "Sonivelt-*" -ErrorAction SilentlyContinue
    if ($existingRules) {
        foreach ($rule in $existingRules) {
            Remove-NetFirewallRule -Name $rule.Name -ErrorAction SilentlyContinue
            Write-Host "  [-] Regra removida: $($rule.DisplayName) ($($rule.Name))" -ForegroundColor Red
        }
        Write-Host "`n[V] Todas as regras do Sonivelt foram removidas com sucesso." -ForegroundColor Green
    } else {
        Write-Host "  [i] Nenhuma regra do Sonivelt para remover." -ForegroundColor Gray
    }
    exit 0
}

function Set-AirPlayFirewallRule {
    param(
        [Parameter(Mandatory=$true)][string]$Name,
        [Parameter(Mandatory=$true)][string]$DisplayName,
        [Parameter(Mandatory=$true)][string]$Protocol,
        [Parameter(Mandatory=$true)]$LocalPort,
        [Parameter(Mandatory=$true)][string]$Description
    )

    # Normalizar LocalPort: se for string com vírgula (ex: "5000, 7000"), converter para array de portas
    if ($LocalPort -is [string] -and $LocalPort -match ',') {
        $parsedPort = @($LocalPort -split ',' | ForEach-Object { $_.Trim() })
    } else {
        $parsedPort = $LocalPort
    }

    $ruleParams = @{
        Name          = $Name
        DisplayName   = $DisplayName
        Description   = $Description
        Direction     = 'Inbound'
        Action        = 'Allow'
        Profile       = @('Private', 'Domain')
        RemoteAddress = 'LocalSubnet'
        Enabled       = 'True'
        Protocol      = $Protocol
        LocalPort     = $parsedPort
    }

    $existing = Get-NetFirewallRule -Name $Name -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "  [*] Atualizando regra existente: $DisplayName" -ForegroundColor Yellow
        Set-NetFirewallRule @ruleParams
        Write-Host "      Porta(s): $Protocol $LocalPort (Perfis: Private, Domain)" -ForegroundColor DarkGray
    } else {
        Write-Host "  [+] Criando nova regra: $DisplayName" -ForegroundColor Green
        New-NetFirewallRule @ruleParams | Out-Null
        Write-Host "      Porta(s): $Protocol $LocalPort (Perfis: Private, Domain)" -ForegroundColor DarkGray
    }
}

Write-Host "`nConfigurando regras de entrada (Inbound) para perfis Privado e Domínio..." -ForegroundColor Gray

# Regra 1: mDNS Discovery (UDP 5353)
Set-AirPlayFirewallRule `
    -Name "Sonivelt-mDNS" `
    -DisplayName "AirPlay Receiver - mDNS (UDP 5353)" `
    -Protocol "UDP" `
    -LocalPort "5353" `
    -Description "Permite descoberta mDNS (_raop._tcp / _airplay._tcp) via iPhone/iPad"

# Regra 2: RTSP Control Ports (TCP 5000 & 7000)
Set-AirPlayFirewallRule `
    -Name "Sonivelt-RTSP" `
    -DisplayName "AirPlay Receiver - RTSP Controle (TCP 5000, 7000)" `
    -Protocol "TCP" `
    -LocalPort "5000, 7000" `
    -Description "Permite conexões de controle RTSP e handshake AirPlay / MediaRemote"

# Regra 3: RTP Audio Stream Ports (UDP 6000-6010)
Set-AirPlayFirewallRule `
    -Name "Sonivelt-Audio" `
    -DisplayName "AirPlay Receiver - Áudio RTP (UDP 6000-6010)" `
    -Protocol "UDP" `
    -LocalPort "6000-6010" `
    -Description "Permite recepção de pacotes de áudio RTP/UDP em tempo real"

# Limpar regras automáticas de bloqueio do Windows Defender para Sonivelt.exe e liberar executável
$repoRoot = Split-Path -Parent $PSScriptRoot
$exeCandidates = @(
    (Join-Path $repoRoot "Sonivelt.exe"),
    (Join-Path $repoRoot "dist\Sonivelt.exe")
) | Where-Object { Test-Path $_ }

$appFilters = Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | Where-Object { $_.Program -like "*sonivelt.exe" }
foreach ($af in $appFilters) {
    $rule = Get-NetFirewallRule -AssociatedNetFirewallApplicationFilter $af -ErrorAction SilentlyContinue
    if ($rule -and $rule.Action -eq 'Block') {
        Remove-NetFirewallRule -Name $rule.Name -ErrorAction SilentlyContinue
        Write-Host "  [-] Regra de bloqueio removida para: $($af.Program)" -ForegroundColor Yellow
    }
}

$exeIdx = 0
foreach ($exePath in $exeCandidates) {
    $exeIdx++
    $ruleName = "Sonivelt-Exe-$exeIdx"
    $exeRuleParams = @{
        Name          = $ruleName
        DisplayName   = "Sonivelt Receiver Executable ($exeIdx)"
        Description   = "Permite descoberta mDNS e comunicação DACP para Sonivelt.exe"
        Direction     = 'Inbound'
        Action        = 'Allow'
        Profile       = @('Private', 'Domain')
        RemoteAddress = 'LocalSubnet'
        Enabled       = 'True'
        Program       = $exePath
    }
    if (Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule @exeRuleParams
    } else {
        New-NetFirewallRule @exeRuleParams | Out-Null
    }
    Write-Host "  [+] Executável liberado no firewall: $exePath" -ForegroundColor Green
}

Write-Host "`n============================================================================" -ForegroundColor DarkGray
Write-Host "[V] Configuração de Firewall concluída com sucesso!" -ForegroundColor Green
Write-Host "    - mDNS : UDP 5353" -ForegroundColor Gray
Write-Host "    - RTSP : TCP 5000, 7000" -ForegroundColor Gray
Write-Host "    - Áudio: UDP 6000-6010" -ForegroundColor Gray
Write-Host "    - Perfis: Private, Domain" -ForegroundColor Gray
Write-Host "============================================================================`n" -ForegroundColor DarkGray

exit 0
