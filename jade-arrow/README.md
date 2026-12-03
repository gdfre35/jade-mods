# Jade Arrow

Seta/overlay para o mob mais próximo no **Project Jade** (Linux/X11).

## O que faz

- `arrow_overlay.py` lê o estado publicado pelo detector do `jade-bot` (posição do player, mob mais próximo e `found`) e desenha uma seta amarela dentro da janela do jogo.
- `jade_arrow.py` controla o overlay e registra tecla global para ligar/desligar.
- Não patcha DLL/cenas, não usa mouse look e não mexe no servidor.

A janela é filha da janela X11 do jogo (Shape ativo: só a seta aparece, cliques passam através). A seta some quando não há alvo ou quando o estado do bot fica com mais de 2,5 s.

## Uso

```bash
python3 jade_arrow.py start     # inicia ferramenta + seta
python3 jade_arrow.py stop      # encerra ferramenta e seta
python3 jade_arrow.py status    # mostra estado
python3 jade_arrow.py toggle    # alterna sem usar tecla
```

Tecla padrão: **F9**. Para trocar:

```bash
JADE_ARROW_TOGGLE=F10 python3 jade_arrow.py start
```

## Dependência

Requer o detector do `jade-bot` publicando estado (`~/.jade-bot/bot_state.txt`, `/tmp/jade-bot-state.txt` ou `JADE_SOUND_BOT_STATE`).
