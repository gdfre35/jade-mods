# Jade FPS

Contador de FPS sempre ativo para **Project Jade** (Linux/X11), separado da seta.

## O que faz

- Lê `UnityEngine.Time.frameCount` publicado pelo detector do `jade-bot` no state.
- Calcula FPS pela diferença de frames / diferença de tempo e desenha `NN FPS` no canto superior direito da janela do jogo.
- Janela X11 própria, filha da janela do jogo, sem fundo e com shape vazio de input (cliques passam através).
- Não há hook extra no jogo; daemon procura a janela do jogo 2x/s.

## Uso

```bash
python3 jade_fps.py start               # inicia o contador
python3 jade_fps.py stop                # encerra
python3 jade_fps.py status              # estado
python3 jade_fps.py enable-autostart    # inicia sempre que o jogo abrir
python3 jade_fps.py disable-autostart
```

Arquivos de runtime: `~/.jade-camera/jade_fps.pid`, `~/.jade-camera/jade_fps.log`. Autostart: `~/.config/autostart/jade-fps.desktop`.

## Dependência

Requer o detector do `jade-bot` publicando `frameCount` no state.
