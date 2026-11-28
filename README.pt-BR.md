# Sonivelt — Receptor de Áudio AirPlay para Windows 10/11

> **English Version**: [README.md](README.md)  
> Documentação oficial em Português do Brasil.

[![Python Version](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6.svg)](https://microsoft.com/windows)
[![Tests](https://img.shields.io/badge/tests-155%20passed%20(100%25)-brightgreen.svg)](run_tests.py)
[![Audio Pipeline](https://img.shields.io/badge/audio-WASAPI%20%7C%2044.1kHz%2016--bit-orange.svg)]()
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

O **Sonivelt** é um aplicativo leve, rápido e de código aberto que transforma seu computador com Windows 10 ou 11 em um receptor de áudio AirPlay/RAOP de alta fidelidade. Focado **estritamente em áudio** (sem carregamento de janelas de vídeo ou sobrecarga de espelhamento de tela), ele permite transmitir músicas e podcasts do seu **iPhone**, **iPad** ou **Mac** (incluindo **Apple Music**, Spotify e YouTube Music) diretamente para as caixas de som ou fones do computador com **baixa latência**, alta qualidade sonora e controle intuitivo pela bandeja do sistema (*System Tray*).

Além da recepção de áudio, o projeto conta com controle reverso de mídia via **DACP / MediaRemote** e um moderno **Mini Player Híbrido Estilo Apple Music / macOS Dynamic Island**, permitindo pausar, pular faixas, visualizar a capa oficial em tempo real e ajustar o volume independente diretamente pelo Windows.

> **Download Rápido (Windows 10/11):** Baixe o `Sonivelt.exe` ou o pacote completo `Sonivelt-win64.zip` em [GitHub Releases](https://github.com/undsdk-rgb/sonivelt/releases), ou gere localmente com `.\scripts\build_exe.ps1`.

---

## Índice

1. [Visão Geral e Arquitetura](#1-visão-geral-e-arquitetura)
2. [Requisitos do Sistema](#2-requisitos-do-sistema)
3. [Configuração do Firewall do Windows](#3-configuração-do-firewall-do-windows)
4. [Instalação e Preparação do Ambiente](#4-instalação-e-preparação-do-ambiente)
5. [Como Executar o Aplicativo](#5-como-executar-o-aplicativo)
   - [Modo Bandeja do Sistema (System Tray)](#51-modo-bandeja-do-sistema-system-tray)
   - [Modo Headless / Serviço em Segundo Plano](#52-modo-headless--serviço-em-segundo-plano)
   - [Modo CLI Standalone (Motor de Áudio)](#53-modo-cli-standalone-motor-de-áudio)
6. [Mini Player Flutuante e Controle Reverso (DACP / MediaRemote)](#6-mini-player-flutuante-e-controle-reverso-dacp--mediaremote)
7. [Como Transmitir Áudio do iPhone / iPad](#7-como-transmitir-áudio-do-iphone--ipad)
8. [Recursos da Interface na Bandeja (System Tray)](#8-recursos-da-interface-na-bandeja-system-tray)
9. [Arquivo de Configuração (`config.json`)](#9-arquivo-de-configuração-configjson)
10. [Diagnóstico e Resolução de Problemas (Troubleshooting)](#10-diagnóstico-e-resolução-de-problemas-troubleshooting)
11. [Testes Automatizados](#11-testes-automatizados)
12. [Estratégia de Distribuição dos Motores](#12-estratégia-de-distribuição-dos-motores)
13. [Licença e Contribuição](#13-licença-e-contribuição)

---

## 1. Visão Geral e Arquitetura

O Sonivelt foi projetado para ser discreto, eficiente e consumir o mínimo de recursos da máquina. Ele roda silenciosamente ao lado do relógio do Windows e utiliza o pipeline de áudio nativo de baixa latência do Windows (**WASAPI**).

### Diagrama de Comunicação e Fluxo de Dados

```text
+-------------------------------------------------------------------------+
|                           iOS / iPadOS Client                           |
|       (Apple Music / Central de Controle / Áudio do Sistema)            |
+-------------------------------------------------------------------------+
       | (Descoberta mDNS: UDP 5353)         ^ (Comandos Reversos DACP/RTSP)
       | _raop._tcp.local.                   | Play, Pause, Next, Prev, Vol
       v                                     |
+-----------------------+          +---------------------------------------+
|  Serviço mDNS         |          |  Motor Receptor AirPlay / RAOP        |
|  (Bonjour da Apple    |          |  (UxPlay com -vs 0 -as wasapisink ou  |
|   ou Zeroconf Python) |          |   Motor RAOP Puro em Python)          |
+-----------------------+          +---------------------------------------+
                                                     | (Stream RTP: UDP 6000-6010)
                                                     v
                                   +---------------------------------------+
                                   |  Subsistema de Áudio Windows (WASAPI) |
                                   |  Saída Padrão: 44.1 kHz, 16-bit PCM   |
                                   +---------------------------------------+
                                                     ^
                                                     | Supervisão e Eventos
+----------------------------------------------------+--------------------+
|                                                                         |
|  [Bandeja do Sistema (pystray)]     [Mini Player Híbrido Apple Music]   |
|  - Status Dinâmico por Cores        - Cápsula (540x64) e Card (540x240) |
|  - Iniciar / Parar / Reiniciar      - Capa Real & Cantos Arredondados   |
|  - Renomear Dispositivo mDNS        - Scrubber e Tempo Regressivo (-M:SS|
|  - "Abrir Mini Player" no Menu      - Volume Independente (run/volume)  |
|  - Inicialização Automática (HKCU)  - Controles Vetoriais (DACP / Teclas|
+-------------------------------------------------------------------------+
```

### Principais Características
- **Áudio Estrito (Sem Vídeo)**: Não abre janelas de vídeo nem consome memória da GPU com espelhamento de tela.
- **Arquitetura Dual-Engine com Fallback Automático**:
  - **UxPlay Nativo**: Suporte ao executável `uxplay` configurado em modo áudio estrito (`-vs 0 -as wasapisink -nh`).
  - **Motor Python Puro (`PythonReceiverEngine`)**: Implementação completa dos protocolos RTSP, RTP e mDNS que não exige compiladores C++ ou ferramentas externas.
  - No modo padrão (`"engine": "auto"`), o sistema detecta se o UxPlay está disponível; se não estiver, utiliza automaticamente o motor Python sem qualquer interrupção para o usuário.
- **Saída de Áudio WASAPI**: Decodificação e streaming de áudio sem perdas (PCM 44.1 kHz, 16-bit estéreo) diretamente para o dispositivo padrão de som do Windows com baixa latência.
- **Controle Reverso DACP / MediaRemote**: Envie comandos de Play, Pause, Próxima Faixa e Faixa Anterior diretamente do PC de volta para o iPhone.
- **Detecção Automática de Conexão**: Acompanha em tempo real o ciclo de vida da transmissão (*Aguardando*, *Conectado*, *Reproduzindo*, *Parado*).

---

## 2. Requisitos do Sistema

- **Sistema Operacional**: Windows 10 ou Windows 11 (64-bit recomendado).
- **Python**: Versão 3.10 ou superior (testado e homologado até Python 3.14).
- **Serviço de Rede / mDNS**:
  - *Recomendado*: Serviço **Bonjour da Apple** (`mDNSResponder.exe` e `dnssd.dll`).
  - *Fallback*: Módulo Python `zeroconf` embutido (já incluído no `requirements.txt`).
- **Dispositivo de Saída de Áudio**: Fone de ouvido, alto-falante ou placa de som conectada e funcionando no Windows.
- **Firewall**: Portas de rede locais liberadas para tráfego mDNS, RTSP e áudio RTP.

---

## 3. Configuração do Firewall do Windows

Para que o iPhone ou iPad consiga descobrir o computador na rede e enviar o fluxo de áudio, o Firewall do Windows precisa permitir a entrada de conexões locais nas portas utilizadas pelo protocolo AirPlay.

### 3.1 Configuração Automatizada via PowerShell (Recomendado)

O projeto inclui o script auto-elevatório `scripts/configure_firewall.ps1`. Ele detecta permissões e solicita a elevação do **Controle de Conta de Usuário (UAC)** se necessário, criando as regras idempotentemente nos perfis **Privado** e **Domínio** (o perfil Público permanece protegido por segurança).

Abra o terminal do PowerShell e execute:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1
```

#### Parâmetros Úteis do Script:
- **Verificar regras existentes sem alterar nada**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1 -CheckOnly
  ```
- **Remover todas as regras criadas pelo Sonivelt**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1 -Remove
  ```

### 3.2 Portas e Protocolos Utilizados (Configuração Manual)

Caso prefira configurar as regras manualmente pelo Firewall do Windows com Segurança Avançada (`wf.msc`), libere as seguintes portas para conexão de entrada (*Inbound*):

| Nome da Regra | Protocolo | Portas Locais | Finalidade | Perfis Recomendados |
|---|---|---|---|---|
| `Sonivelt-mDNS` | **UDP** | `5353` | Descoberta de serviço mDNS (`_raop._tcp`) | Privado, Domínio |
| `Sonivelt-RTSP` | **TCP** | `5000, 7000` | Controle RTSP e negociação de sessão AirPlay | Privado, Domínio |
| `Sonivelt-Audio` | **UDP** | `6000-6010` | Recepção de pacotes de áudio RTP em tempo real | Privado, Domínio |

> [!NOTE]
> Nunca habilite essas regras no perfil de rede **Público** (redes Wi-Fi de cafeterias, aeroportos ou locais públicos).

---

## 4. Instalação e Preparação do Ambiente

Siga os passos abaixo para configurar o ambiente de execução no Windows:

### Passo 1: Clonar o repositório ou abrir o terminal no diretório
```powershell
git clone https://github.com/your-username/sonivelt.git
cd sonivelt
```

### Passo 2: Criar e ativar o ambiente virtual (venv)
```powershell
# Criação do ambiente virtual
python -m venv .venv

# Ativação no PowerShell:
.\.venv\Scripts\Activate.ps1

# Ou ativação no Prompt de Comando (CMD):
.\.venv\Scripts\activate.bat
```

### Passo 3: Instalar as dependências do projeto
```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

As principais bibliotecas instaladas são:
- `pystray`: Integração com a bandeja do sistema do Windows.
- `Pillow`: Renderização dos ícones dinâmicos de alta resolução em memória.
- `zeroconf`: Descoberta e anúncio mDNS na rede local.
- `sounddevice`: Pipeline de áudio nativo WASAPI/DirectSound.
- `cryptography`: Criptografia e decodificação do fluxo de áudio.
- `pytest`: Suíte completa de testes automatizados.

### Passo 4: Executar o diagnóstico de ambiente
Valide se todos os componentes (Bonjour, áudio, runtimes) estão prontos:
```powershell
python -m sonivelt.diagnostics
```
Se preferir a saída em JSON estruturado para integrações:
```powershell
python -m sonivelt.diagnostics --json
```

---

## 5. Como Executar o Aplicativo

O Sonivelt suporta três modos de inicialização:

### 5.1 Modo Bandeja do Sistema (System Tray) — Recomendado

Este é o modo padrão para uso diário. O aplicativo roda discretamente na área de notificações ao lado do relógio do Windows, sem manter janelas de console abertas.

- **Via Inicializador Rápido Batch (`run_app.bat`)**:
  Basta dar um duplo clique no arquivo `run_app.bat` no Windows Explorer ou executá-lo no terminal:
  ```cmd
  run_app.bat
  ```
  *(O inicializador detecta automaticamente o ambiente `.venv` e utiliza `pythonw.exe` para execução silenciosa sem console).*

- **Via Script PowerShell (`run_app.ps1`)**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File run_app.ps1
  ```

- **Via Comando Python Direto**:
  ```powershell
  python -m sonivelt.main
  # ou
  python main.py
  ```

### 5.2 Modo Headless / Serviço em Segundo Plano

Ideal para servidores domésticos, ambientes virtuais ou execuções via script:

```powershell
python -m sonivelt.main --headless
```

#### Parâmetros Disponíveis na Linha de Comando:
| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `--name <nome>` | Texto | `"Sonivelt"` | Nome anunciado via AirPlay na rede (sobrescreve o `config.json`). |
| `--port <porta>` | Inteiro | `5000` | Porta TCP do servidor RTSP (faixa 1024 a 65535). |
| `--engine <tipo>` | Escolha | `auto` | Mecanismo receptor (`auto`, `python` ou `uxplay`). |
| `--config <caminho>` | Arquivo | `config.json` | Caminho para um arquivo de configuração JSON customizado. |
| `--headless` | Flag | `False` | Executa em modo console puro, sem criar ícone na bandeja. |
| `--no-tray` | Flag | `False` | Alias equivalente a `--headless`. |
| `--autostart` | Flag | `False` | Registra a inicialização automática no Windows ao iniciar. |

*Para encerrar em modo headless*: Digite `quit` e pressione Enter no terminal, ou pressione `Ctrl+C`.

### 5.3 Modo CLI Standalone (Motor de Áudio)

Para testar ou depurar exclusivamente o motor receptor de áudio sem a camada de interface:

```powershell
python -m sonivelt.receiver --name "Sonivelt" --port 5000 --engine auto
```

O receptor emite eventos de estado padronizados no console:
- `STATUS:WAITING` — Aguardando conexão mDNS/RTSP.
- `STATUS:CONNECTED` — Dispositivo Apple conectado.
- `STATUS:PLAYING` — Fluxo de áudio ativo sendo reproduzido no WASAPI.
- `STATUS:STOPPED` — Sessão encerrada.

---

## 6. Mini Player Flutuante e Controle Reverso (DACP / MediaRemote)

O Sonivelt inclui um moderno **Mini Player Híbrido Estilo Apple Music / macOS Dynamic Island**, projetado em CustomTkinter e Pillow, que transforma o controle de mídia no Windows em uma experiência bidirecional e visualmente sofisticada:

Para abrir o Mini Player Flutuante:
```powershell
python scripts/media_controller.py
```
*(Você também pode abri-lo a qualquer momento clicando com o botão direito no ícone da bandeja e selecionando **"Abrir Mini Player"**).*

### Principais Recursos e Arquitetura:
- **Interface Híbrida em Dois Modos**:
  - **Modo Cápsula Flutuante (`660x64 px`)**: Barra compacta com miniatura da capa (`40x40 px`) com cantos arredondados, nome da faixa e artista sem rótulos redundantes, controles de transporte vetoriais no padrão Apple SF Symbols, slider de volume compacto, botões de fixar no topo (`📌`), expandir/retrair (`⌄`), minimizar (`—`) e fechar (`✕`).
  - **Modo Cartão Expandido (`660x240 px`)**: Destaque para a arte oficial do álbum em alta resolução (`130x130 px`) com cantos suavizados, tipografia em destaque (15px negrito), barra de progresso (*Scrubber*) com tempo decorrido e contagem regressiva (`-M:SS`), além de um controle de volume horizontal largo com indicador percentual em tempo real (ex.: `70%`).
- **Zero Redundância Visual**:
  - No modo expandido, a miniatura de 40x40 px, o título pequeno e o slider compacto do topo são **automaticamente ocultados**. A tela exibe estritamente **1 capa, 1 título e 1 slider de volume** ativos por vez.
- **Extração da Capa Real do Álbum**:
  - Integração nativa com o parâmetro `-ca run/cover.jpg` do UxPlay, exibindo a arte real transmitida pelo Apple Music ou Spotify (com fallback para gradiente vetorial degradê em espera).
- **Controle de Volume Independente via Software (`run/volume.txt`)**:
  - Opera como um atenuador local (`0.000` a `1.000`). Alterar o volume no Mini Player reduz apenas o som do AirPlay, **sem alterar o volume geral do Windows** (seus jogos, chamadas e navegadores continuam no volume normal).
- **Sincronização em Tempo Real com o Tema do Windows**:
  - Detecta automaticamente se o Windows está em **Modo Escuro** (*Dark Mode*) ou **Modo Claro** (*Light Mode*) através do `darkdetect`, adaptando fundos, bordas e ícones vetoriais dinamicamente.
- **Controle de Teclas de Mídia do Teclado e DACP**:
  - Suporte a botões de hardware do teclado (Play/Pause, Próxima Faixa, Faixa Anterior) despachando comandos HTTP/DACP de volta para o iPhone.
- **Janela Limpa sem Bordas, Arrasto Fluido entre Telas e Barra de Tarefas**:
  - Card contínuo sem bordas externas, com cantos arredondados nativos do Windows 11 (`DWMWA_WINDOW_CORNER_PREFERENCE`), arrasto nativo via GPU sem piscadas entre monitores (`WM_NCLBUTTONDOWN`), persistência de coordenadas em `run/player_geometry.json` e presença contínua na Barra de Tarefas do Windows com ícone sólido `#FA243C`.

> [!NOTE]
> **Fila de Espera ("Seguintes")**: Devido ao sandbox de segurança do AirPlay da Apple, o iOS transmite exclusivamente os metadados e a capa da **música atualmente em reprodução**; a lista de próximas músicas não é enviada para receptores de áudio na rede local. No entanto, ao clicar em **Próxima Faixa (⏭)**, o comando DACP avança a fila interna do iPhone, atualizando a nova faixa e capa instantaneamente no PC.

---

## 7. Como Transmitir Áudio do iPhone / iPad

1. **Conecte os dispositivos na mesma rede Wi-Fi**: Certifique-se de que o seu iPhone ou iPad está conectado à mesma rede local (mesmo roteador/Wi-Fi) que o computador com Windows.
2. **Inicie o Sonivelt**: Certifique-se de que o ícone do aplicativo esteja visível na bandeja do sistema (ao lado do relógio do Windows) com a cor **Azul** (*Aguardando conexão*).
3. **Abra a Central de Controle no iOS / iPadOS**:
   - Em iPhones com Face ID: deslize para baixo a partir do canto superior direito da tela.
   - Em iPhones com botão Home: deslize para cima a partir da borda inferior da tela.
4. **Toque no ícone do AirPlay**:
   - No cartão de reprodução de mídia, toque no ícone do AirPlay (círculos concêntricos com um triângulo na parte inferior).
5. **Selecione o seu computador**:
   - Na lista "Alto-falantes e TVs", toque em **"Sonivelt"** (ou no nome personalizado que você configurou).
6. **Inicie a reprodução**:
   - Abra o **Apple Music**, Spotify, YouTube Music, Podcasts ou qualquer outro aplicativo de áudio e dê Play.
   - O som sairá diretamente nas caixas ou fones do Windows.
   - O ícone na bandeja mudará automaticamente para a cor **Verde** (*Reproduzindo*).

---

## 8. Recursos da Interface na Bandeja (System Tray)

Ao clicar com o **botão direito** no ícone do Sonivelt ao lado do relógio do Windows, o seguinte menu é exibido:

```text
+------------------------------------------+
|  Status: Aguardando conexão              |  <- Indicador visual em tempo real
+------------------------------------------+
|  Parar Receptor                          |  <- Alterna entre Iniciar/Parar
|  Reiniciar Receptor                      |  <- Reinicia o motor e renova o mDNS
|  Alterar Nome do Dispositivo...          |  <- Abre diálogo para renomear
|  Abrir Mini Player                       |  <- Abre o Mini Player Híbrido flutuante
|  [X] Iniciar com o Windows               |  <- Persistência no Registro HKCU
|------------------------------------------|
|  Sair                                    |  <- Encerra o aplicativo graciosamente
+------------------------------------------+
```

### 8.1 Significado das Cores dos Ícones

O ícone do aplicativo na barra de tarefas muda dinamicamente de forma e cor para indicar o status da transmissão:

| Cor do Ícone | Código Hex | Estado | Descrição Visual | Significado |
|---|---|---|---|---|
| **Cinza** | `#64748B` | **Parado** | Círculo cinza com quadrado de stop | O receptor está desativado. |
| **Azul** | `#0A84FF` | **Aguardando conexão** | Círculo azul com ponto e ondas de rádio | O receptor está ativo e visível na rede local, pronto para receber conexões. |
| **Laranja** | `#F59E0B` | **Conectado** | Círculo âmbar com símbolo de confirmação (*check*) | Um iPhone/iPad conectou-se e concluiu o handshake RTSP. |
| **Verde** | `#22C55E` | **Reproduzindo** | Círculo verde com triângulo de play | O áudio está sendo ativamente decodificado e reproduzido via WASAPI. |

### 8.2 Alteração do Nome do Dispositivo
Ao selecionar **"Alterar Nome do Dispositivo..."**, uma janela modal moderna se abre:
- Permite alterar o nome de exibição (ex: de *"Sonivelt"* para *"Som da Sala"* ou *"Home Studio"*).
- O nome é validado de acordo com a norma RFC 1035 para conformidade mDNS (máximo de 50 bytes úteis em UTF-8).
- A alteração é salva imediatamente no arquivo `config.json` e o anúncio de rede mDNS é renovado em tempo real, sem necessidade de reiniciar.

### 8.3 Iniciar com o Windows (Autostart)
Ao marcar a opção **"Iniciar com o Windows"**:
- O aplicativo grava uma entrada na chave de Registro `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
- **Não requer privilégios de Administrador** (UAC).
- Na inicialização do Windows, o aplicativo é disparado em segundo plano via `pythonw.exe`, posicionando-se diretamente na bandeja do sistema sem abrir telas de terminal.

---

## 9. Arquivo de Configuração (`config.json`)

As configurações do aplicativo ficam armazenadas no arquivo `config.json` no diretório raiz do projeto. Caso o arquivo não exista ou seja apagado, valores padrão seguros são gerados automaticamente.

### Exemplo de `config.json`:
```json
{
  "device_name": "Sonivelt",
  "port": 5000,
  "engine": "auto",
  "autostart": false,
  "audio_sink": "wasapisink",
  "low_latency": true
}
```

### Descrição dos Campos:
| Campo | Tipo | Padrão | Descrição |
|---|---|---|---|
| `device_name` | string | `"Sonivelt"` | Nome com o qual o computador será exibido no iPhone/iPad via mDNS. |
| `port` | inteiro | `5000` | Porta TCP para escuta de conexões RTSP (1024 a 65535). |
| `engine` | string | `"auto"` | Mecanismo receptor de áudio: `"auto"`, `"python"` ou `"uxplay"`. |
| `autostart` | booleano | `false` | Se o aplicativo deve ser iniciado automaticamente no logon do Windows. |
| `audio_sink` | string | `"wasapisink"` | Backend de saída de áudio para o UxPlay (WASAPI nativo). |
| `low_latency` | booleano | `true` | Ativa o buffer de áudio reduzido para baixa latência. |

> **Garantia de Integridade**: As gravações no `config.json` são feitas de forma **atômica** (usando arquivos temporários e substituição atômica via `os.replace`), prevenindo qualquer corrupção em caso de desligamento inesperado da máquina.

---

## 10. Diagnóstico e Resolução de Problemas (Troubleshooting)

### 10.1 Matriz de Problemas e Soluções

| Sintoma / Problema | Causa Mais Provável | Solução Passo a Passo |
|---|---|---|
| **O computador não aparece no iPhone/iPad** | O Firewall do Windows está bloqueando as portas mDNS ou RTSP. | Execute `powershell -ExecutionPolicy Bypass -File scripts\configure_firewall.ps1`. Certifique-se de que a rede do Windows está configurada como **Privada** (não Pública). |
| **O computador não aparece no iPhone/iPad** | Dispositivos conectados em sub-redes ou bandas Wi-Fi com isolamento. | Verifique se o iPhone e o PC estão na mesma rede Wi-Fi. Desative a opção "Isolamento de AP" (*AP Isolation*) ou "Rede de Convidados" (*Guest Network*) no roteador Wi-Fi. |
| **Erro: Porta 5000 já está em uso (*Port already bound*)** | Outro programa ou serviço do Windows está ocupando a porta 5000. | Altere o campo `"port": 5005` no `config.json` ou inicie o aplicativo via terminal com `--port 5005`. |
| **Aviso: Serviço Bonjour não encontrado** | O serviço Bonjour da Apple não está instalado. | O Sonivelt utiliza automaticamente o fallback Python `zeroconf` e continuará funcionando normalmente. Se desejar o serviço nativo da Apple, instale via winget: `winget install Apple.Bonjour`. |
| **Sem som nos alto-falantes durante a reprodução** | Volume mudo ou dispositivo de saída padrão incorreto no Windows. | 1. Verifique o volume no iPhone e no Windows.<br>2. Verifique se o dispositivo de áudio correto está selecionado como "Dispositivo Padrão" no Painel de Controle de Som do Windows.<br>3. Execute `python -m sonivelt.diagnostics` para validar os endpoints WASAPI. |
| **Ícone da bandeja não abre (Ambiente Headless)** | Tentativa de execução em sessão SSH ou terminal sem display interativo. | O aplicativo detecta a ausência de interface gráfica e faz fallback automático para o modo headless no console. Para forçar esse modo intencionalmente, use `--headless`. |

### 10.2 Como Executar o Diagnóstico Completo

Para emitir um relatório detalhado do estado do seu ambiente:

```powershell
python -m sonivelt.diagnostics
```

Ou execute o script em PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\diagnose_env.ps1
```

---

## 11. Testes Automatizados

O projeto conta com uma suíte rigorosa de **155 testes automatizados** divididos em quatro níveis (*Tiers*), garantindo a robustez de cada módulo do sistema.

### Como Executar os Testes
Para rodar todos os testes com relatório detalhado:

```powershell
python run_tests.py
```

Ou diretamente via pytest:
```powershell
python -m pytest tests/ -v
```

### Estrutura dos Níveis de Teste (Tiers)
- **Tier 1 (Feature Coverage)**: Validação do fluxo feliz isolado de cada componente (mDNS, RTSP, áudio WASAPI, ícones, diálogos, configuração).
- **Tier 2 (Boundary & Corner Cases)**: Testes de robustez com portas inválidas, nomes com caracteres Unicode especiais, limites de 50 bytes UTF-8, arquivos JSON corrompidos e ausência de dispositivos.
- **Tier 3 (Cross-Feature Combinations)**: Testes de concorrência com múltiplos clientes RTSP, alternâncias rápidas de estado Iniciar/Parar e ciclos de autostart no Registro.
- **Tier 4 (Real-World E2E Workloads)**: Simulação completa do ciclo de vida ponta a ponta (descoberta mDNS -> handshake RTSP sintético -> transmissão de áudio -> renomeação dinâmica -> encerramento).

---

## 12. Estratégia de Distribuição dos Motores

O Sonivelt foi desenvolvido segundo uma filosofia **híbrida e modular**:

1. **Motor Python Puro (`PythonReceiverEngine`)**:
   - **Zero dependências binárias externas**: Funciona imediatamente apenas clonando o repositório e instalando o `requirements.txt`.
   - Utiliza sockets TCP/UDP nativos do Python e a biblioteca `sounddevice` para alimentar a saída WASAPI do Windows.
   - Ideal para quem quer rodar o projeto rapidamente sem baixar arquivos binários pesados.

2. **Motor Nativo UxPlay (`UxPlayEngine`)**:
   - Fornece aceleração de baixo nível e renderização de áudio via pipeline C/C++.
   - Para evitar sobrecarregar o repositório Git com centenas de megabytes de DLLs, os binários pré-compilados do UxPlay para Windows ficam disponíveis como pacote opcional nos **Releases do GitHub**.
   - Para utilizá-lo, basta extrair o conteúdo do release na pasta `bin/uxplay/` do projeto. O aplicativo detectará a presença automaticamente no modo `"engine": "auto"`.

---

## 13. Licença e Contribuição

Este projeto é software livre e de código aberto, distribuído sob os termos da licença **MIT**. Consulte o arquivo [LICENSE](LICENSE) para mais detalhes.

Para contribuir com o projeto, relatar bugs ou sugerir melhorias, consulte nosso guia de contribuição em [CONTRIBUTING.md](CONTRIBUTING.md).
