<#
.SYNOPSIS
    Diagnóstico de Ambiente para o Receptor de Áudio Sonivelt (Windows).
.DESCRIPTION
    Verifica a presença e status do serviço Bonjour/mDNS, dnssd.dll, winget,
    Python e pacotes necessários, áudio WASAPI/DirectSound, ferramentas de build,
    e regras de firewall.
#>

[CmdletBinding()]
param()

$ErrorActionPreference = "SilentlyContinue"
$allReady = $true
$warnings = [System.Collections.Generic.List[string]]::new()
$errors = [System.Collections.Generic.List[string]]::new()

function Write-Section {
    param([string]$Title)
    Write-Host ""
    Write-Host ("=" * 76) -ForegroundColor DarkGray
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host ("=" * 76) -ForegroundColor DarkGray
}

function Write-Status {
    param(
        [ValidateSet("OK", "WARN", "FAIL", "INFO")]
        [string]$Level,
        [string]$Message,
        [string]$Detail = ""
    )
    switch ($Level) {
        "OK"   { Write-Host "  [OK]   " -ForegroundColor Green -NoNewline }
        "WARN" { Write-Host "  [WARN] " -ForegroundColor Yellow -NoNewline }
        "FAIL" { Write-Host "  [FAIL] " -ForegroundColor Red -NoNewline }
        "INFO" { Write-Host "  [INFO] " -ForegroundColor Cyan -NoNewline }
    }
    Write-Host $Message
    if ($Detail) {
        Write-Host "         $Detail" -ForegroundColor DarkGray
    }
}

Write-Section "Sonivelt Windows Audio Receiver - Diagnóstico de Ambiente"
Write-Host "Sistema Operacional: $([System.Environment]::OSVersion.VersionString)" -ForegroundColor Gray
Write-Host "PowerShell Versão  : $($PSVersionTable.PSVersion)" -ForegroundColor Gray

# ------------------------------------------------------------------------------
# 1. Bonjour / mDNS Service (R1)
# ------------------------------------------------------------------------------
Write-Section "[1] Serviço Bonjour / mDNS (Requisito R1)"

$bonjourSvc = Get-Service -Name "Bonjour Service" -ErrorAction SilentlyContinue
if ($bonjourSvc) {
    if ($bonjourSvc.Status -eq "Running") {
        Write-Status "OK" "Serviço Bonjour encontrado e EM EXECUÇÃO" "Status: $($bonjourSvc.Status), Tipo: $($bonjourSvc.StartType)"
    } else {
        Write-Status "WARN" "Serviço Bonjour está instalado, mas PARADO" "Status: $($bonjourSvc.Status) -> Execute: Start-Service 'Bonjour Service'"
        $warnings.Add("Serviço Bonjour está parado. É recomendável iniciá-lo ou usar o fallback Python zeroconf.")
    }
} else {
    Write-Status "WARN" "Serviço Bonjour da Apple NÃO encontrado no sistema" "O fallback Python zeroconf será utilizado automaticamente."
    $warnings.Add("Bonjour não instalado. O aplicativo usará zeroconf em Python para anúncio mDNS.")
}

$mdnsProc = Get-Process -Name "mDNSResponder" -ErrorAction SilentlyContinue
if ($mdnsProc) {
    Write-Status "OK" "Processo mDNSResponder.exe ativo" "PID: $($mdnsProc.Id), CPU: $($mdnsProc.CPU)s"
} else {
    Write-Status "INFO" "Processo mDNSResponder.exe não está em execução"
}

$dllSys32 = Test-Path "$env:SystemRoot\System32\dnssd.dll"
$dllSysWOW = Test-Path "$env:SystemRoot\SysWOW64\dnssd.dll"
if ($dllSys32 -or $dllSysWOW) {
    $dllPaths = @()
    if ($dllSys32) { $dllPaths += "$env:SystemRoot\System32\dnssd.dll" }
    if ($dllSysWOW) { $dllPaths += "$env:SystemRoot\SysWOW64\dnssd.dll" }
    Write-Status "OK" "Biblioteca dnssd.dll localizada" ($dllPaths -join ", ")
} else {
    Write-Status "WARN" "dnssd.dll não encontrada em System32 / SysWOW64"
}

$bonjourReg = Get-ItemProperty -Path "HKLM:\SOFTWARE\Apple Inc.\Bonjour" -ErrorAction SilentlyContinue
if ($bonjourReg) {
    Write-Status "OK" "Registro Apple Bonjour localizado" "Versão: $($bonjourReg.Version), Diretório: $($bonjourReg.InstallDir)"
}

# ------------------------------------------------------------------------------
# 2. Gerenciador de Pacotes Windows (winget)
# ------------------------------------------------------------------------------
Write-Section "[2] Gerenciador de Pacotes (winget)"

$wingetCmd = Get-Command "winget" -ErrorAction SilentlyContinue
if ($wingetCmd) {
    $wingetVer = & winget --version
    Write-Status "OK" "winget disponível no PATH" "Versão: $wingetVer"
    Write-Status "INFO" "Comando para instalação do Bonjour via winget:" "winget install Apple.Bonjour"
} else {
    Write-Status "WARN" "winget não encontrado no PATH"
}

# ------------------------------------------------------------------------------
# 3. Python, Pip, uv e Dependências
# ------------------------------------------------------------------------------
Write-Section "[3] Python, Pip, uv e Dependências"

$pyCmd = Get-Command "python" -ErrorAction SilentlyContinue
if ($pyCmd) {
    $pyVer = & python --version
    Write-Status "OK" "Python instalado" "$pyVer ($($pyCmd.Source))"

    # Verificar pacotes críticos via Python
    $checkScript = "import sys; pkgs = ['pystray', 'PIL', 'zeroconf', 'sounddevice', 'cryptography', 'pytest']; " +
                   "found = []; missing = []; " +
                   "[found.append(p) if __import__(p, None, None, [], 0) else None for p in pkgs if True]; " +
                   "print('FOUND:' + ','.join(found))"
    
    $pyCheck = & python -c "
pkgs = {'pystray': 'pystray', 'Pillow': 'PIL', 'zeroconf': 'zeroconf', 'sounddevice': 'sounddevice', 'cryptography': 'cryptography', 'pytest': 'pytest'}
for name, mod in pkgs.items():
    try:
        __import__(mod)
        print(f'PKG_OK:{name}')
    except ImportError:
        print(f'PKG_MISSING:{name}')
"
    foreach ($line in ($pyCheck -split "`r?`n")) {
        if ($line -like "PKG_OK:*") {
            $pName = $line.Substring(7)
            Write-Status "OK" "Pacote Python: $pName instalado"
        } elseif ($line -like "PKG_MISSING:*") {
            $pName = $line.Substring(12)
            Write-Status "WARN" "Pacote Python: $pName NÃO instalado" "Execute: pip install $pName"
            $warnings.Add("Pacote Python $pName ausente.")
        }
    }
} else {
    Write-Status "FAIL" "Python não encontrado no PATH do sistema"
    $errors.Add("Python ausente no PATH.")
    $allReady = $false
}

$uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
if ($uvCmd) {
    $uvVer = & uv --version
    Write-Status "OK" "uv package manager disponível" "$uvVer"
} else {
    Write-Status "INFO" "uv não encontrado (pip padrão ativo)"
}

# ------------------------------------------------------------------------------
# 4. Dispositivos de Áudio (WASAPI / DirectSound)
# ------------------------------------------------------------------------------
Write-Section "[4] Dispositivos de Áudio (WASAPI / DirectSound)"

$soundDevices = Get-CimInstance Win32_SoundDevice -ErrorAction SilentlyContinue
if ($soundDevices) {
    $count = ($soundDevices | Measure-Object).Count
    Write-Status "OK" "Dispositivos de áudio do Windows detectados" "Total: $count dispositivos"
    foreach ($dev in $soundDevices) {
        Write-Status "INFO" "  - $($dev.Name)" "Status: $($dev.Status), Fabricante: $($dev.Manufacturer)"
    }
} else {
    Write-Status "FAIL" "Nenhum dispositivo de áudio detectado pelo WMI"
    $errors.Add("Nenhum dispositivo de áudio detectado.")
    $allReady = $false
}

# ------------------------------------------------------------------------------
# 5. Runtimes e Ferramentas de Compilação
# ------------------------------------------------------------------------------
Write-Section "[5] Runtimes (.NET, Git, Compiladores)"

$dotnetCmd = Get-Command "dotnet" -ErrorAction SilentlyContinue
if ($dotnetCmd) {
    $runtimes = & dotnet --list-runtimes 2>$null
    $sdks = & dotnet --list-sdks 2>$null
    $hasDesktop = ($runtimes | Where-Object { $_ -like "*Microsoft.WindowsDesktop.App*" })
    if ($hasDesktop) {
        Write-Status "OK" ".NET Desktop Runtime instalado" "$($hasDesktop[0])"
    } else {
        Write-Status "INFO" ".NET Runtime presente (sem WindowsDesktop.App)"
    }
    if ($sdks) {
        Write-Status "OK" ".NET SDKs instalados" "$($sdks -join '; ')"
    } else {
        Write-Status "INFO" "Nenhum .NET SDK instalado (Stack Python selecionada)"
    }
} else {
    Write-Status "INFO" ".NET dotnet.exe não encontrado"
}

$gitCmd = Get-Command "git" -ErrorAction SilentlyContinue
if ($gitCmd) {
    $gitVer = & git --version
    Write-Status "OK" "Git disponível" "$gitVer"
}

# Compiladores C/C++
$clCmd = Get-Command "cl" -ErrorAction SilentlyContinue
if ($clCmd) {
    Write-Status "OK" "MSVC Compiler (cl.exe) disponível no PATH"
} else {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
        if ($vsPath) {
            Write-Status "OK" "MSVC Build Tools localizado via Visual Studio" "$vsPath"
        } else {
            Write-Status "INFO" "MSVC não configurado no PATH (Stack Python pura não requer compilador C)"
        }
    } else {
        Write-Status "INFO" "Visual Studio não detectado"
    }
}

$cmakeCmd = Get-Command "cmake" -ErrorAction SilentlyContinue
if ($cmakeCmd) {
    $cmakeVer = (& cmake --version)[0]
    Write-Status "OK" "CMake disponível" "$cmakeVer"
}

# ------------------------------------------------------------------------------
# 6. Regras de Firewall do Windows (R4)
# ------------------------------------------------------------------------------
Write-Section "[6] Regras de Firewall do Windows (Sonivelt)"

$rules = Get-NetFirewallRule -Name "Sonivelt-*" -ErrorAction SilentlyContinue
if ($rules) {
    Write-Status "OK" "Regras de Firewall do Sonivelt encontradas:" "Total: $($rules.Count) regra(s)"
    foreach ($r in $rules) {
        $portFilter = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $r -ErrorAction SilentlyContinue
        Write-Status "INFO" "  * $($r.Name) ($($r.DisplayName))" "Habilitada: $($r.Enabled), Protocolo: $($portFilter.Protocol), Portas: $($portFilter.LocalPort)"
    }
} else {
    Write-Status "WARN" "Regras de Firewall 'Sonivelt-*' ainda não foram configuradas"
    Write-Status "INFO" "Execute o script de automação: powershell -File scripts/configure_firewall.ps1"
    $warnings.Add("Regras de firewall ainda não provisionadas. Execute scripts/configure_firewall.ps1.")
}

# ------------------------------------------------------------------------------
# Resumo Final
# ------------------------------------------------------------------------------
Write-Section "Resumo do Diagnóstico"

if ($allReady -and ($errors.Count -eq 0)) {
    Write-Host "  STATUS GERAL: [ PRONTO PARA EXECUÇÃO ]" -ForegroundColor Green
    Write-Host "  O ambiente atende aos requisitos para inicializar o receptor de áudio AirPlay." -ForegroundColor Green
} else {
    Write-Host "  STATUS GERAL: [ ATENÇÃO NECESSÁRIA ]" -ForegroundColor Red
}

if ($warnings.Count -gt 0) {
    Write-Host "`n  Avisos:" -ForegroundColor Yellow
    foreach ($w in $warnings) {
        Write-Host "    - $w" -ForegroundColor Yellow
    }
}

if ($errors.Count -gt 0) {
    Write-Host "`n  Erros Críticos:" -ForegroundColor Red
    foreach ($e in $errors) {
        Write-Host "    - $e" -ForegroundColor Red
    }
}

Write-Host ""
Write-Host ("=" * 76) -ForegroundColor DarkGray
Write-Host ""

if ($allReady) { exit 0 } else { exit 1 }
