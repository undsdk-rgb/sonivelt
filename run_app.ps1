<#
.SYNOPSIS
    Launcher para o Receptor de Áudio Sonivelt no Windows (PowerShell).
.DESCRIPTION
    Inicializa o Sonivelt no Windows 10/11 com suporte a modo bandeja
    (segundo plano com pythonw.exe) ou modo console (headless/depuração).
.PARAMETER Headless
    Executa o receptor em modo console headless, sem interface gráfica na bandeja do sistema.
.PARAMETER DeviceName
    Nome do dispositivo anunciado via AirPlay/mDNS (ex: 'Sonivelt', 'Sala de Estar').
.PARAMETER Port
    Porta TCP do servidor RTSP (intervalo válido: 1024 a 65535, padrão: 5000).
.PARAMETER Engine
    Motor receptor de áudio ('auto', 'python' ou 'uxplay').
.PARAMETER Console
    Executa em modo console com logs em tempo real na janela atual do PowerShell.
.PARAMETER CheckOnly
    Verifica o ambiente e dependências sem iniciar o receptor de áudio.
.PARAMETER Diagnose
    Executa o diagnóstico completo do ambiente (scripts/diagnose_env.ps1).
.PARAMETER Autostart
    Ativa a inicialização automática com o Windows no Registro (HKCU).
.PARAMETER Config
    Caminho para arquivo de configuração JSON customizado.
.PARAMETER Help
    Exibe este manual de ajuda e encerra.
.EXAMPLE
    .\run_app.ps1
    Inicia o Sonivelt na bandeja do sistema em segundo plano.
.EXAMPLE
    .\run_app.ps1 -Console -DeviceName "Meu PC"
    Inicia com a interface de bandeja e mantém o console visível para logs.
.EXAMPLE
    .\run_app.ps1 -Headless -Port 5002 -Engine python
    Executa em modo console headless na porta 5002 usando motor Python.
.EXAMPLE
    .\run_app.ps1 -CheckOnly
    Verifica status do Python, ambiente virtual, firewall e dependências.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false, HelpMessage = "Executa em modo console sem bandeja")]
    [switch]$Headless,

    [Parameter(Mandatory = $false, HelpMessage = "Nome do dispositivo anunciado no AirPlay")]
    [string]$DeviceName,

    [Parameter(Mandatory = $false, HelpMessage = "Porta TCP do RTSP (1024 a 65535)")]
    [ValidateRange(1024, 65535)]
    [int]$Port = 0,

    [Parameter(Mandatory = $false, HelpMessage = "Motor receptor de áudio (auto, python, uxplay)")]
    [ValidateSet("auto", "python", "uxplay", IgnoreCase = $true)]
    [string]$Engine,

    [Parameter(Mandatory = $false, HelpMessage = "Força execução com console visível")]
    [switch]$Console,

    [Parameter(Mandatory = $false, HelpMessage = "Verifica dependências sem iniciar o receptor")]
    [switch]$CheckOnly,

    [Parameter(Mandatory = $false, HelpMessage = "Executa o diagnóstico completo do sistema")]
    [switch]$Diagnose,

    [Parameter(Mandatory = $false, HelpMessage = "Ativa inicialização automática com o Windows")]
    [switch]$Autostart,

    [Parameter(Mandatory = $false, HelpMessage = "Caminho para arquivo de configuração customizado")]
    [string]$Config,

    [Parameter(Mandatory = $false, HelpMessage = "Exibe este menu de ajuda")]
    [switch]$Help
)

$ErrorActionPreference = "Continue"

# 1. Determina diretório base do projeto e ajusta o diretório de trabalho
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ScriptDir -or -not (Test-Path (Join-Path $ScriptDir "sonivelt"))) {
    $ScriptDir = $PSScriptRoot
}
if (-not $ScriptDir -or -not (Test-Path (Join-Path $ScriptDir "sonivelt"))) {
    $ScriptDir = (Get-Location).Path
}
Set-Location $ScriptDir

# 2. Exibição de Ajuda
if ($Help) {
    Write-Host ""
    Write-Host "==============================================================================" -ForegroundColor Cyan
    Write-Host "  Sonivelt Windows Audio Receiver - Launcher PowerShell (run_app.ps1)" -ForegroundColor White
    Write-Host "==============================================================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "USO:" -ForegroundColor Yellow
    Write-Host "  .\run_app.ps1 [-Headless] [-DeviceName <string>] [-Port <int>]" -ForegroundColor White
    Write-Host "                [-Engine <auto|python|uxplay>] [-Console] [-CheckOnly]" -ForegroundColor White
    Write-Host "                [-Diagnose] [-Autostart] [-Config <path>] [-Help]" -ForegroundColor White
    Write-Host ""
    Write-Host "PARÂMETROS:" -ForegroundColor Yellow
    Write-Host "  -Headless           Executa em modo console sem bandeja do sistema" -ForegroundColor Gray
    Write-Host "  -DeviceName <str>   Nome anunciado via AirPlay/mDNS (sobrescreve config.json)" -ForegroundColor Gray
    Write-Host "  -Port <int>         Porta TCP do servidor RTSP (1024 a 65535)" -ForegroundColor Gray
    Write-Host "  -Engine <tipo>      Motor receptor: 'auto', 'python' ou 'uxplay'" -ForegroundColor Gray
    Write-Host "  -Console            Força exibição do console para visualização de logs" -ForegroundColor Gray
    Write-Host "  -CheckOnly          Apenas verifica o ambiente e dependências sem iniciar" -ForegroundColor Gray
    Write-Host "  -Diagnose           Executa o diagnóstico completo (scripts/diagnose_env.ps1)" -ForegroundColor Gray
    Write-Host "  -Autostart          Habilita inicialização automática com o Windows no HKCU" -ForegroundColor Gray
    Write-Host "  -Config <caminho>   Caminho para arquivo de configuração JSON customizado" -ForegroundColor Gray
    Write-Host "  -Help               Exibe esta mensagem de ajuda" -ForegroundColor Gray
    Write-Host ""
    Write-Host "EXEMPLOS:" -ForegroundColor Yellow
    Write-Host "  .\run_app.ps1" -ForegroundColor Cyan
    Write-Host "      Inicia o aplicativo em segundo plano na bandeja do sistema (padrão)." -ForegroundColor Gray
    Write-Host "  .\run_app.ps1 -Console -DeviceName `"Sala de Estar`"" -ForegroundColor Cyan
    Write-Host "      Inicia com console visível e nome 'Sala de Estar'." -ForegroundColor Gray
    Write-Host "  .\run_app.ps1 -Headless -Port 5002 -Engine python" -ForegroundColor Cyan
    Write-Host "      Inicia em modo headless no terminal na porta 5002 usando motor Python." -ForegroundColor Gray
    Write-Host "  .\run_app.ps1 -CheckOnly" -ForegroundColor Cyan
    Write-Host "      Verifica status do Python, ambiente virtual e pacotes necessários." -ForegroundColor Gray
    Write-Host ""
    exit 0
}

# 3. Execução de Diagnóstico (-Diagnose)
if ($Diagnose) {
    $diagScript = Join-Path $ScriptDir "scripts\diagnose_env.ps1"
    if (Test-Path $diagScript) {
        Write-Host "[*] Executando diagnóstico completo do ambiente..." -ForegroundColor Cyan
        & $diagScript
        exit $LASTEXITCODE
    } else {
        Write-Host "[ERRO] Script scripts/diagnose_env.ps1 não encontrado em: $diagScript" -ForegroundColor Red
        exit 1
    }
}

# 4. Detecção do Interpretador Python
function Find-PythonRuntime {
    param([string]$BaseDir)

    # Prioridade 1: .venv local
    $dotVenvPy = Join-Path $BaseDir ".venv\Scripts\python.exe"
    $dotVenvPyw = Join-Path $BaseDir ".venv\Scripts\pythonw.exe"
    if (Test-Path $dotVenvPy) {
        return [PSCustomObject]@{
            Type    = ".venv"
            Python  = $dotVenvPy
            PythonW = if (Test-Path $dotVenvPyw) { $dotVenvPyw } else { $dotVenvPy }
        }
    }

    # Prioridade 2: venv local
    $venvPy = Join-Path $BaseDir "venv\Scripts\python.exe"
    $venvPyw = Join-Path $BaseDir "venv\Scripts\pythonw.exe"
    if (Test-Path $venvPy) {
        return [PSCustomObject]@{
            Type    = "venv"
            Python  = $venvPy
            PythonW = if (Test-Path $venvPyw) { $venvPyw } else { $venvPy }
        }
    }

    # Prioridade 3: Ambiente virtual ativo no ambiente
    if ($env:VIRTUAL_ENV) {
        $actPy = Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"
        $actPyw = Join-Path $env:VIRTUAL_ENV "Scripts\pythonw.exe"
        if (Test-Path $actPy) {
            return [PSCustomObject]@{
                Type    = "active_env"
                Python  = $actPy
                PythonW = if (Test-Path $actPyw) { $actPyw } else { $actPy }
            }
        }
    }

    # Prioridade 4: Python do sistema no PATH
    $sysPy = Get-Command "python.exe" -ErrorAction SilentlyContinue
    $sysPyw = Get-Command "pythonw.exe" -ErrorAction SilentlyContinue
    if ($sysPy) {
        $pyPath = $sysPy.Source
        $pywPath = if ($sysPyw) { $sysPyw.Source } else { $pyPath }
        return [PSCustomObject]@{
            Type    = "system"
            Python  = $pyPath
            PythonW = $pywPath
        }
    }

    # Prioridade 5: uv Python runtime (se uv estiver instalado)
    $uvCmd = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($uvCmd) {
        $uvPy = & $uvCmd.Source python find 2>$null
        if ($uvPy -and (Test-Path $uvPy)) {
            $uvPyw = Join-Path (Split-Path $uvPy) "pythonw.exe"
            return [PSCustomObject]@{
                Type    = "uv"
                Python  = $uvPy
                PythonW = if (Test-Path $uvPyw) { $uvPyw } else { $uvPy }
            }
        }
    }

    # Prioridade 6: Windows Python Launcher (py.exe)
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    $pywLauncher = Get-Command "pyw.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        return [PSCustomObject]@{
            Type    = "py_launcher"
            Python  = $pyLauncher.Source
            PythonW = if ($pywLauncher) { $pywLauncher.Source } else { $pyLauncher.Source }
        }
    }

    return $null
}

$runtime = Find-PythonRuntime -BaseDir $ScriptDir

if (-not $runtime) {
    Write-Host ""
    Write-Host "==============================================================================" -ForegroundColor Red
    Write-Host "  [ERRO] Python 3 não foi encontrado no sistema ou PATH!" -ForegroundColor White
    Write-Host "==============================================================================" -ForegroundColor Red
    Write-Host "  O Sonivelt requer Python 3.10 ou superior." -ForegroundColor Yellow
    Write-Host "  Para instalar o Python, execute:" -ForegroundColor White
    Write-Host "      winget install Python.Python.3.12" -ForegroundColor Cyan
    Write-Host "  Ou baixe em: https://www.python.org/downloads/" -ForegroundColor White
    Write-Host "==============================================================================" -ForegroundColor Red
    Write-Host ""
    exit 1
}

# 5. Verificação de Versão e Dependências
$versionCheckScript = 'import sys; exit(0 if sys.version_info >= (3, 10) else 1)'
& $runtime.Python -c $versionCheckScript
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "  [ERRO] A versão do Python detectada ($($runtime.Python)) é inferior a 3.10." -ForegroundColor Red
    Write-Host "  Por favor, atualize o Python: winget install Python.Python.3.12" -ForegroundColor Yellow
    Write-Host ""
    exit 1
}

$depCheckScript = 'import sys, sonivelt, pystray, PIL, zeroconf, sounddevice, cryptography; sys.exit(0)'
$null = & $runtime.Python -c $depCheckScript 2>&1
$depsReady = ($LASTEXITCODE -eq 0)

if (-not $depsReady) {
    Write-Host ""
    Write-Host "==============================================================================" -ForegroundColor Yellow
    Write-Host "  [AVISO] Dependências do Sonivelt não encontradas!" -ForegroundColor DarkYellow
    Write-Host "==============================================================================" -ForegroundColor Yellow
    Write-Host "  Ambiente detectado: $($runtime.Type) ($($runtime.Python))" -ForegroundColor Gray
    Write-Host "  Faltam dependências essenciais (pystray, Pillow, zeroconf, sounddevice, cryptography)." -ForegroundColor Yellow
    Write-Host ""
    Write-Host "  Para instalar as dependências, execute no terminal:" -ForegroundColor White
    Write-Host "      python -m venv .venv" -ForegroundColor Cyan
    Write-Host "      .venv\Scripts\pip install -r requirements.txt" -ForegroundColor Cyan
    Write-Host ""
    Write-Host "  Ou com uv:" -ForegroundColor White
    Write-Host "      uv venv" -ForegroundColor Cyan
    Write-Host "      uv pip install -r requirements.txt" -ForegroundColor Cyan
    Write-Host "==============================================================================" -ForegroundColor Yellow
    Write-Host ""
    if (-not $CheckOnly) {
        exit 1
    }
}

# 6. Modo de Verificação Apenas (-CheckOnly)
if ($CheckOnly) {
    Write-Host ""
    Write-Host "=== Verificação de Ambiente e Dependências (Sonivelt) ===" -ForegroundColor Cyan
    Write-Host "  [OK] Interpretador Python : $($runtime.Python) ($($runtime.Type))" -ForegroundColor Green
    Write-Host "  [OK] Interpretador Silencioso : $($runtime.PythonW)" -ForegroundColor Green
    if ($depsReady) {
        Write-Host "  [OK] Módulos Necessários  : pystray, Pillow, zeroconf, sounddevice, cryptography" -ForegroundColor Green
    } else {
        Write-Host "  [FAIL] Módulos Necessários: Ausentes no ambiente atual" -ForegroundColor Red
    }

    # Verificar Bonjour
    $bonjourSvc = Get-Service -Name "Bonjour Service" -ErrorAction SilentlyContinue
    if ($bonjourSvc -and $bonjourSvc.Status -eq "Running") {
        Write-Host "  [OK] Serviço Bonjour      : Em execução" -ForegroundColor Green
    } else {
        Write-Host "  [INFO] Serviço Bonjour    : Não ativo (Receptor usará fallback Zeroconf Python)" -ForegroundColor Cyan
    }

    # Verificar Firewall rapidamente via netsh
    netsh advfirewall firewall show rule name="Sonivelt-mDNS" >$null 2>&1
    if ($LASTEXITCODE -eq 0) {
        Write-Host "  [OK] Regras de Firewall   : Configuradas no Firewall do Windows" -ForegroundColor Green
    } else {
        Write-Host "  [WARN] Regras de Firewall : Não encontradas (Execute scripts/configure_firewall.ps1)" -ForegroundColor Yellow
    }

    Write-Host ""
    if ($depsReady) {
        Write-Host "  Tudo pronto para execução!" -ForegroundColor Green
        exit 0
    } else {
        Write-Host "  Instale as dependências para continuar." -ForegroundColor Red
        exit 1
    }
}

# 7. Construção dos Argumentos para sonivelt.main
$pythonArgs = [System.Collections.Generic.List[string]]::new()
$pythonArgs.Add("-m")
$pythonArgs.Add("sonivelt.main")

if ($DeviceName) {
    $pythonArgs.Add("--name")
    $pythonArgs.Add($DeviceName)
}

if ($Port -gt 0) {
    $pythonArgs.Add("--port")
    $pythonArgs.Add($Port.ToString())
}

if ($Engine) {
    $pythonArgs.Add("--engine")
    $pythonArgs.Add($Engine.ToLower())
}

if ($Config) {
    $pythonArgs.Add("--config")
    $pythonArgs.Add($Config)
}

if ($Autostart) {
    $pythonArgs.Add("--autostart")
}

if ($Headless) {
    $pythonArgs.Add("--headless")
}

# 8. Execução: Console / Headless vs Segundo Plano (Bandeja)
$isConsoleMode = $Headless -or $Console -or ($env:AIRPLAY_HEADLESS -eq "1") -or ($env:AIRPLAY_CONSOLE -eq "1")

if ($isConsoleMode) {
    Write-Host ""
    Write-Host "[Sonivelt] Iniciando em modo console..." -ForegroundColor Cyan
    Write-Host "  Comando: $($runtime.Python) $($pythonArgs -join ' ')" -ForegroundColor Gray
    Write-Host "  Pressione Ctrl+C ou digite 'quit' para encerrar.`n" -ForegroundColor DarkGray

    & $runtime.Python $pythonArgs
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        Write-Host "`n[ERRO] O processo encerrou com código de erro: $exitCode" -ForegroundColor Red
    }
    exit $exitCode
} else {
    # Formatação de argumentos para Start-Process
    $escapedArgs = foreach ($arg in $pythonArgs) {
        if ($arg -match '\s|"') {
            '"{0}"' -f ($arg -replace '"', '\"')
        } else {
            $arg
        }
    }
    $argString = $escapedArgs -join " "

    try {
        $proc = Start-Process -FilePath $runtime.PythonW -ArgumentList $argString -WorkingDirectory $ScriptDir -PassThru
        $ctrlScript = Join-Path $ScriptDir "scripts\media_controller.py"
        if (Test-Path $ctrlScript) {
            Start-Process -FilePath $runtime.PythonW -ArgumentList "`"$ctrlScript`"" -WorkingDirectory $ScriptDir
        }
        Write-Host ""
        Write-Host "  ================================================================" -ForegroundColor Cyan
        Write-Host "  [OK] Sonivelt iniciado com sucesso na bandeja do sistema!" -ForegroundColor Green
        Write-Host "  ================================================================" -ForegroundColor Cyan
        Write-Host "  Processo PID : $($proc.Id)" -ForegroundColor White
        Write-Host "  Ambiente     : $($runtime.Type) ($($runtime.PythonW))" -ForegroundColor Gray
        Write-Host "  Mini Player  : Janela flutuante de controle aberta na tela." -ForegroundColor Green
        Write-Host "  Ícone ativo  : Verifique a área de notificação ao lado do relógio." -ForegroundColor Cyan
        Write-Host ""
        exit 0
    } catch {
        Write-Host "`n[ERRO] Falha ao iniciar processo em segundo plano: $_" -ForegroundColor Red
        exit 1
    }
}
