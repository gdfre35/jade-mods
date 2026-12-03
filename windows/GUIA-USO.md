# Guia de uso — Mod de som nas skills (Windows)

Pasta: `C:\Users\SeuUsuario\Downloads\jade-mod-som\windows`

Esta pasta é **autocontida**: tudo que o Windows precisa está aqui. A versão Linux está em `..\linux\`.

### Executável único (recomendado)

O `dist\jade-mod.exe` **já está pronto** nesta pasta, com a correção da detecção de morte de mobs. É só copiar a pasta (ou extrair `jade-mod-windows.zip`) e rodar:

```bat
dist\jade-mod.exe
```

Para regerar o executável: a `jade_sound.dll` já vem incluída, então **você não precisa de compilador**. Com Python 3 no PATH, rode `build-standalone.bat`. Se tiver MinGW/MSVC, o script recompila a DLL antes de gerar o exe.

O `dist\jade-mod.exe` já contém detector, daemon, painel, configurações e sons. Na primeira execução ele extrai tudo para `%LOCALAPPDATA%\jade-mod-som`; arquivos que você criar ou modificar ali nunca são sobrescritos. Ele inicia o jogo, injeta a DLL e reinjeta automaticamente se o jogo for fechado e reaberto. Opções: `jade-mod.exe --help`.

---


## 1. Preparar (uma vez)

1. Instale o Python 3 marcando **Add Python to PATH**.
2. Para usar `.mp3`, instale o [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) e coloque `ffmpeg.exe` no PATH ou nesta pasta. `.wav` não precisa.
3. DLL: a `jade_sound.dll` incluída já está pronta. Para recompilar (opcional):

```bat
cd /d C:\Users\SeuUsuario\Downloads\jade-mod-som\windows
build-windows.bat
```

Requer mingw-w64 (MSYS2: `pacman -S mingw-w64-x86_64-gcc`). Com Visual Studio, abra o **x64 Native Tools Command Prompt** e rode `build-windows-msvc.bat`.

---

## 2. Iniciar

```bat
iniciar-jade-com-som.bat
```

O launcher sobe o daemon e tenta injetar a DLL no jogo. A injeção acompanha o processo do jogo pelo nome, então continua funcionando após atualizações (ex.: v0.47). Se o jogo já estava aberto:

```bat
python injetar_windows.py --wait 120
```

Outras opções: `--list`, `--pid 1234`, `--dll caminho.dll`.

---

## 3. Configuração

```bat
configurar.bat
```

Abre `http://127.0.0.1:49778` no navegador, sem dependências externas.

- escolha o som de cada skill (`.wav`, `.mp3`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma`, `.opus`);
- ajuste volume e cooldown, teste com ▶, adicione/remova skills;
- ajuste o detector (repetição ao segurar, debounce, delay inicial, etc.).

Clique em **Salvar**. Os sons recarregam sem reiniciar o jogo; ajustes do detector valem no próximo início.

Alternativa por terminal:

```bat
python alterar-som-skill.py --list
python alterar-som-skill.py warden.fissure sons/minha_skill.mp3 --volume 0.8 --cooldown 250
```

### Auto ataque e mortes

O clique esquerdo (ataque básico) não tem ID de skill no jogo, por isso usa a chave `auto_attack` no JSON. O som repete enquanto os golpes são confirmados (`basicAttackPauseUntil`).

| Evento | Chave no JSON | Som padrão |
|---|---|---|
| Ataque básico / clique esquerdo | `auto_attack` | `sons/auto_attack.wav` |
| Morte do jogador | `player_death` | `sons/player_death.wav` |
| Morte de mob | `mob_death` | `sons/mob_death.wav` |

No painel elas aparecem como `auto_attack`, `player_death` e `mob_death`. Ajustes do detector: `enable_auto_attack`, `enable_deaths`, `auto_attack_cooldown_ms`, `death_cooldown_ms` e `mob_scan_ms`.

---

## 3.1 Bot de farm (programa separado)

O mod de som **não contém bot**. O bot é outro programa, na pasta `jade-bot/`,
e **funciona sozinho**: ele tem seu próprio detector, abre o jogo e publica
`bot_state.txt` sem precisar do mod de som. Envia teclado/mouse apenas para a
janela do jogo. Veja `jade-bot/GUIA-BOT.md` (uso permitido somente em jogo
single-player/privado).

---

## 4. Logs e problemas

| Detector | Áudio |
|---|---|
| `%TEMP%\jade_sound.log` | `%TEMP%\jade_sound_daemon.log` |

Linhas normais:

```
il2cpp: ... loaded=1
local SimpleMove resolvido: 0x...
FIRE skill=warden.fissure slot=1 source=mouseSkillStarted
tocando warden.fissure: fissure.wav vol=0.70
```

**Não toca?** Confirme `loaded=1` e `local SimpleMove resolvido`. Se parar em `localPlayer/SimpleMove ainda nao encontrado`, entre no jogo com o personagem. Se aparece `FIRE` mas não toca, verifique o `ffmpeg` (para MP3) e o log do daemon.

**Repetindo demais:** aumente **Cooldown por skill** ou **Som a cada N repetições** no painel.

---

## 5. Arquivos desta pasta

| Arquivo | Função |
|---|---|
| `jade_sound.c` | Detector (fonte única, compilada para DLL) |
| `jade_sound.dll` | Binário Windows (gerado pelo build) |
| `skill_sound_daemon.py` | Toca o áudio fora do jogo |
| `configurador.py` / `configurar.bat` | Painel no navegador |
| `skill-sounds.json` / `jade-settings.json` | Configurações |
| `sons/` | Arquivos de som |
| `iniciar-jade-com-som.bat` | Launcher Windows |
| `injetar_windows.py` | Injetor da DLL |
| `alterar-som-skill.py` / `emit_env.py` | Configuração e ajustes por terminal |
| `build-windows.bat` / `build-windows-msvc.bat` | Compilação da DLL |
