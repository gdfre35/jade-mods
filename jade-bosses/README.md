# Jade Bosses — localizador de Boss e Elite

Overlay de radar para **Project Jade MMO** que mostra, dentro da janela do
jogo, onde estão os **Boss** e **Elite** que o cliente já conhece — com
posição no mapa, nome, nível, vida e distância.

O mod é passivo: lê apenas campos que o próprio jogo mantém na memória
(`JadeMonster`, `EnemyData`, `NetworkTransformReliable`) e desenha um painel
X11 por cima da janela. Não altera arquivos do jogo, não envia nada ao
servidor e não automatiza combate.

```
+------------------------------+
| BOSS / ELITE        ativos 3 |
|            N                 |
|      ▲   (Boss 11m)          |
|        ·                     |
|   ◆        ●      ◇          |
|            S                 |
|------------------------------|
| B Lv200 Unknown Boss   N 11m |
| E Lv45  Chief Gorghel  W 22m |
| E Lv31  Scavenger      S 200m|
+------------------------------+
```

- **▲ vermelho** — Boss
- **◆ dourado** — Elite
- **● verde** — você (centro do radar)
- **contorno apagado** — última posição vista (memória de 150 s)
- **na borda** — alvo fora do alcance do radar (a direção continua correta)

O radar é centrado no jogador, com alcance padrão de **140 m** (ajustável).
O topo do radar é **+Z** (norte do mundo), a direita é **+X**.

## Como usar (recomendado)

A sonda precisa entrar no processo **no momento em que o jogo inicia**. Feche o
jogo atual e abra por este script:

```bash
cd /home/pc/Downloads/jade-mod-som/jade-bosses
./jogar-com-bosses.sh
```

Ele compila a sonda se necessário, liga o radar e abre o Project Jade com
`JADE_LD_PRELOAD`. Aceita os mesmos argumentos do launcher:

```bash
./jogar-com-bosses.sh --borderless
./jogar-com-bosses.sh --fullscreen
```

Se preferir comando por comando:

```bash
python3 jade_bosses.py play      # abre o jogo + radar
python3 jade_bosses.py status    # estado da sonda e do radar
python3 jade_bosses.py stop      # desliga o radar
```

## Injetar no jogo já aberto (opcional)

Se não quiser fechar o jogo, o injetor usa `gdb`:

```bash
python3 jade_bosses.py inject
```

O kernel normalmente bloqueia anexar a processos que não são filhos
(`kernel.yama.ptrace_scope=1`). Nesse caso o injetor explica as opções; a mais
simples é liberar temporariamente:

```bash
sudo sysctl kernel.yama.ptrace_scope=0
python3 jade_bosses.py inject
```

## Ajustes

Variáveis de ambiente lidas pelo radar:

| Variável | Padrão | Efeito |
|---|---|---|
| `JADE_BOSS_RANGE` | `140` | alcance do radar em metros |
| `JADE_BOSS_MEMORY` | `150` | segundos que a última posição vista fica no mapa |
| `JADE_BOSS_STATE` | `~/.jade-bosses/state.txt` | arquivo de estado da sonda |
| `JADE_BOSS_LOG` | `~/.jade-bosses/probe.log` | log da sonda |

Exemplo:

```bash
JADE_BOSS_RANGE=250 ./jogar-com-bosses.sh
```

A sonda também aceita `JADE_BOSS_SCAN_MS` (padrão 10000) e
`JADE_BOSS_PUBLISH_MS` (padrão 180).

## Arquivos

| Arquivo | Papel |
|---|---|
| `jade_boss_probe.c` | sonda IL2CPP passiva; publica o estado em texto |
| `jade_boss_probe.so` | sonda compilada para Linux/Wine |
| `jade_boss_probe.dll` | versão Windows (opcional) |
| `injetar_linux.py` | injeção via `gdb`/`dlopen` no jogo aberto |
| `jade_boss_radar.py` | overlay X11 (radar + lista) |
| `jade_bosses.py` | gerenciador (play/start/inject/status/stop) |
| `jogar-com-bosses.sh` | atalho para abrir o jogo com tudo ligado |

## Limitações

- O cliente só recebe os monstros que o servidor replica para a área dele
  (`JadeSceneInterestManagement`). O radar mostra o que já chegou ao cliente;
  posições de alvos muito distantes só aparecem depois de vistos (e ficam na
  memória do radar por `JADE_BOSS_MEMORY` segundos).
- O overlay depende de X11/XWayland. Em sessão Wayland nativa, rode o jogo
  pelo XWayland (é o caso do launcher atual).
- O radar é um painel opaco no canto superior direito; ele não desenha sobre
  o modelo 3D de cada mob (não temos a matriz da câmera isométrica).
- Nada aqui foi testado contra o servidor além de leitura de memória; use por
  sua conta e risco.

## Solução de problemas

- **“sonda parada” no radar** — o jogo não foi aberto com a sonda. Feche e use
  `./jogar-com-bosses.sh`.
- **“sonda carregada: nao” no status** — o `LD_PRELOAD` não chegou ao Wine.
  Confira se abriu pelo script/launcher e veja `~/.jade-bosses/probe.log`.
- **Radar não aparece** — confirme que a janela do jogo está no X11/XWayland
  (`DISPLAY=:0`), que `python3 -c "import ctypes"` funciona e veja
  `~/.jade-bosses/radar.log`.
- **Overlay some ao minimizar** — é filho da janela do jogo, então acompanha
  minimizar/mover/fechar, de propósito.
