Camera em 3a pessoa + mouse look - Project Jade v0.48 (Linux/Wine)
===================================================================

Seta para o mob mais proximo (ferramenta separada)
--------------------------------------------------
`jade_arrow.py` e a ferramenta separada da seta: ela controla o overlay e
registra uma tecla global que liga/desliga a seta. O desenho fica em
`arrow_overlay.py`, que continua funcionando sozinho se quiser usar sem atalho.

    python3 jade_arrow.py start     # inicia ferramenta + seta
    python3 jade_arrow.py status    # estado da ferramenta, tecla, alvo e distancia
    python3 jade_arrow.py toggle    # alterna a seta sem usar a tecla
    python3 jade_arrow.py stop      # encerra a ferramenta e a seta

Tecla padrao: **F9** (pressione uma vez liga, outra desliga). Para trocar:

    JADE_ARROW_TOGGLE=F10 python3 jade_arrow.py start

A seta nao patcha DLL/cenas, nao usa mouse look, nao depende do modo camera
1a pessoa e so le o estado publicado pelo detector do jade-bot.

O comando antigo `jade_camera.py arrow ...` foi removido para manter os dois
recursos separados. `jade_camera.py` agora cuida apenas de apply/restore/status
da camera 1a pessoa.

A janela da seta e filha da janela X11 do jogo: ela aparece somente dentro do
jogo, acompanha a janela e desaparece se o jogo for minimizado ou fechado.
Nao desenha fundo: com XShape ativo, apenas a seta amarela e visivel e os
cliques passam atraves dela. A seta segue a imagem de referencia: cabeca
triangula grande e aberta (so a borda) com haste fina e vazada. Ela some
quando nao ha alvo ou quando o estado do bot fica com mais de 2,5 segundos.
O contador de FPS e um programa separado; ver `jade_fps.py`.

De onde vem o alvo
------------------
A seta nao inventa posicoes: ela le o estado ja publicado pelo detector do
jade-bot (arquivo ~/.jade-bot/bot_state.txt, ou o caminho em
JADE_SOUND_BOT_STATE). Portanto, para a seta funcionar, o jogo precisa estar
rodando com o detector do jade-bot ativo (o bot em si nao precisa estar
ligado -- basta o detector publicando posicao).

No Linux, o detector recompilado ja cria a thread corretamente dentro do Wine.
Para abrir o jogo com o modo camera desligado, o detector ativo e a seta:

    cd "/home/pc/.wine/drive_c/Project Jade/Game/game-4a8d6ff3e49f4383a32087abfbf418a8/v0.48"
    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_camera.py restore --force-close
    LD_PRELOAD=/home/pc/Downloads/jade-mod-som/jade-bot/jade_bot_probe.so \
        WINEDEBUG=-all wine "Project Jade MMO.exe" &

    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_arrow.py start

    # contador de FPS separado da seta, sempre ativo quando o jogo abrir:
    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py enable-autostart

O estado padrao do detector fica em /tmp/jade-bot-state.txt; a seta tambem
le ~/.jade-bot/bot_state.txt e o caminho em JADE_SOUND_BOT_STATE.

Sem camera 1a pessoa, a direcao "a frente" usada e a da camera isometrica
original. Se a seta apontar para o lado errado, ajuste no topo de
arrow_overlay.py:

    BASE_FORWARD_DEG = 45.0   # use 0.0 se voltar a ativar a camera 1a pessoa

Desempenho
----------
O overlay foi otimizado para nao trabalhar a toa:
  - a janela do jogo e procurada 2x por segundo (nao 20x);
  - o state do bot so e reinterpretado quando o arquivo muda (~7x/s);
  - a seta so e redesenhada quando o alvo muda;
  - a janela e 128x128 (antes 160x160) e a seta usa poligonos Convex.
Mesmo assim a seta some em ate 2,5s se o detector parar.

FPS sem custo extra (programa separado da seta)
------------------------------------------------
`jade_fps.py` e um programa separado da seta. Ele desenha `NN FPS` no canto
superior direito da janela do jogo, numa janela X11 propria filha da janela do
jogo, sem fundo e com shape vazio de input (cliques passam atraves). Nao usa
F9; a seta (`jade_arrow.py`) nao desenha nem controla o contador de FPS.

O numero vem de `UnityEngine.Time.frameCount`, lido pelo proprio detector do
jade-bot na mesma varredura que ja publica a posicao (~7x/s). O programa
calcula a diferenca de frames entre duas amostras e espelha o resultado em
`/tmp/jade-game-fps.txt`. Nao ha LD_PRELOAD extra, hook de OpenGL/EGL, thread
nova nem leitura de GPU: o consumo medido ficou em ~1,1-1,7 nucleos de CPU,
praticamente o mesmo do detector sozinho.

Fica sempre ativo quando o jogo abre: um daemon procura a janela do jogo
2x/s e cria/esconde a janela de FPS conforme o jogo aparece. Iniciar sempre
que o jogo abrir (XDG autostart):

    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py enable-autostart

Comandos:

    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py start
    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py status
    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py stop
    python3 /home/pc/Downloads/jade-mod-som/jade-camera/jade_fps.py disable-autostart

Autostart instala `~/.config/autostart/jade-fps.desktop`. PID/log:
`~/.jade-camera/jade_fps.pid`, `~/.jade-camera/jade_fps.log`.

GOverlay/MangoHUD
-----------------
Nao habilitar MangoHUD neste jogo. O jogo roda via Wine/wined3d (OpenGL) e a
injecao OpenGL/EGL do MangoHud eleva o consumo de ~1,2 para ~16 nucleos de CPU
(~13x), derrubando o FPS. Esconder o HUD com F12 nao ajuda: o custo esta nos
hooks de injecao, nao no desenho do overlay. A alternativa adotada foi ler o
contador de frames do proprio Unity, descrita acima.

O atalho usa XQueryKeymap (como `key_remap.py`), entao funciona mesmo quando o
jogo esta com o foco. O consumo extra e desprezivel.

Arquivos do processo:
    ~/.jade-camera/jade_arrow.pid
    ~/.jade-camera/jade_arrow.log
    ~/.jade-camera/arrow.pid
    ~/.jade-camera/arrow.log
    ~/.jade-camera/jade_fps.pid
    ~/.jade-camera/jade_fps.log

Sem tocar no Windows
--------------------
Esta pasta e somente a versao Linux. A versao Windows
(jade-camera-win) nao foi alterada por este recurso.
