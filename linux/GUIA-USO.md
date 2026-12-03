# Guia de uso — Mod de som nas skills (Linux/Wine)

Pasta: `/home/pc/Downloads/jade-mod-som/linux`

Esta pasta é **autocontida**: tudo que o Linux precisa está aqui. A versão Windows está em `../windows/`.

### Executável único (recomendado)

Se preferir **um único arquivo**, gere e rode:

```bash
./build-standalone.sh
./dist/jade-mod
```

O `dist/jade-mod` (~12 MB) já contém detector, daemon, painel, configurações e sons. Na primeira execução ele extrai tudo para `~/.jade-mod-som`; arquivos que você criar ou modificar ali nunca são sobrescritos nas execuções seguintes. O painel abre sozinho — use `--no-panel` para não abrir ou `--config` para abrir somente ele. Veja todas as opções com `./dist/jade-mod --help`.

---


## 1. Iniciar

```bash
cd /home/pc/Downloads/jade-mod-som/linux
./iniciar-jade-com-som.sh
```

O launcher compila `jade_sound.so` se faltar, aplica `jade-settings.json`, sobe o daemon e abre o jogo. Após atualizações do jogo, a **versão mais recente** (ex.: v0.47) é selecionada automaticamente — não é preciso ajustar caminhos. Para forçar outro executável, use `JADE_GAME_EXE`.

- Jogo em outro local:

```bash
JADE_GAME_EXE="/caminho/Project Jade MMO.exe" ./iniciar-jade-com-som.sh
```

---

## 2. Configuração

```bash
./configurar.sh
```

Abre `http://127.0.0.1:49778` no navegador, sem dependências externas.

- escolha o som de cada skill (`.wav`, `.mp3`, `.ogg`, `.flac`, `.m4a`, `.aac`, `.wma`, `.opus`);
- ajuste volume e cooldown, teste com ▶, adicione/remova skills;
- ajuste o detector (repetição ao segurar, debounce, delay inicial, etc.).

Clique em **Salvar**. Os sons recarregam sem reiniciar o jogo; ajustes do detector valem no próximo início.

Alternativa por terminal:

```bash
python3 alterar-som-skill.py --list
python3 alterar-som-skill.py warden.fissure sons/minha_skill.mp3 --volume 0.8 --cooldown 250
```

### MP3

`.wav` toca direto. `.mp3` e outros formatos são convertidos uma vez para WAV com `ffmpeg` (ou `mpg123` para MP3). Se o daemon avisar que o decodificador não foi encontrado, instale o `ffmpeg` e reinicie o launcher.

### Auto ataque e mortes

O clique esquerdo (ataque básico) não tem ID de skill no jogo, por isso usa a chave `auto_attack` no JSON. O som repete enquanto os golpes são confirmados (`basicAttackPauseUntil`).

| Evento | Chave no JSON | Som padrão |
|---|---|---|
| Ataque básico / clique esquerdo | `auto_attack` | `sons/auto_attack.wav` |
| Morte do jogador | `player_death` | `sons/player_death.wav` |
| Morte de mob | `mob_death` | `sons/mob_death.wav` |

No painel elas aparecem como `auto_attack`, `player_death` e `mob_death`. Ajustes do detector: `enable_auto_attack`, `enable_deaths`, `auto_attack_cooldown_ms`, `death_cooldown_ms` e `mob_scan_ms`.

---

## 3. Logs e problemas

| Detector | Áudio |
|---|---|
| `/tmp/opencode/jade_sound.log` | `/tmp/opencode/jade_sound_daemon.log` |

Linhas normais:

```
il2cpp: ... loaded=1
local SimpleMove resolvido: 0x...
FIRE skill=warden.fissure slot=1 source=mouseSkillStarted
tocando warden.fissure: fissure.wav vol=0.70
```

**Não toca?** Confirme `loaded=1` e `local SimpleMove resolvido`. Se parar em `localPlayer/SimpleMove ainda nao encontrado`, entre no jogo com o personagem. Se aparece `FIRE` mas não toca, o problema é o áudio (`paplay`/`ffmpeg`).

**Repetindo demais:** aumente **Cooldown por skill** ou **Som a cada N repetições** no painel.

---

## 3.1 Bot de farm (programa separado)

O mod de som **não contém bot**. O bot é outro programa, na pasta `jade-bot/`,
e **funciona sozinho**: ele tem seu próprio detector, abre o jogo e publica
`bot_state.txt` sem precisar do mod de som. Envia teclado/mouse apenas para a
janela do jogo. Veja `jade-bot/GUIA-BOT.md` (uso permitido somente em jogo
single-player/privado).

---

## 4. Arquivos desta pasta

| Arquivo | Função |
|---|---|
| `jade_sound.c` / `jade_sound.so` | Detector (fonte + binário Linux) |
| `skill_sound_daemon.py` | Toca o áudio fora do jogo |
| `configurador.py` / `configurar.sh` | Painel no navegador |
| `skill-sounds.json` / `jade-settings.json` | Configurações |
| `sons/` | Arquivos de som |
| `iniciar-jade-com-som.sh` | Launcher Linux |
| `alterar-som-skill.py` / `emit_env.py` | Configuração e ajustes por terminal |
| `build-linux.sh` | Compilação do `.so` |
