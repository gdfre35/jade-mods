# Bot de farm — Project Jade (programa independente)

Este bot **não precisa do mod de som**. Ele é um programa separado que:

- traz seu próprio detector passivo (`jade_bot_probe.so` / `.dll`) — sem áudio,
  sem painel e sem daemon de som;
- abre o jogo com esse detector (Linux/Wine) ou injeta o detector (Windows);
- lê apenas o estado publicado por ele e envia teclado/mouse somente para a
  janela do jogo;
- não envia nada para servidores externos.

> Use somente em jogo **single-player/privado**.

## Como usar

### Linux (Steam/Proton ou Wine)

O modo padrão é **anexar**: abra o jogo normalmente (pela Steam, com Proton, ou
por Wine) e rode o bot. Ele encontra o processo do jogo e injeta o detector
automaticamente — inclusive dentro do container do Proton.

```bash
cd jade-bot
./dist/jade-bot          # espera o jogo e injeta o detector
```

Se o jogo já estiver aberto:

```bash
./dist/jade-bot --no-game
```

Para injetar no Steam/Proton é preciso ter o **gdb** instalado
(`sudo pacman -S gdb` no Arch, `sudo apt install gdb` no Debian/Ubuntu). O bot
não abre uma segunda instância nesse modo; ele espera você abrir o jogo.

Se preferir o comportamento antigo (o bot abre o jogo com Wine nativo +
`LD_PRELOAD`), use `"launch": "wine"` no `bot-settings.json` e defina
`game_exe`. Nesse caso o bot inicia o jogo sozinho.

### Windows

```cmd
cd jade-bot
dist\jade-bot.exe
```

O bot abre o jogo, injeta `jade_bot_probe.dll` e reinjeta automaticamente se o
jogo for fechado e reaberto. Também detecta uma instância já aberta e injeta
nela. Para não abrir o jogo: `dist\jade-bot.exe --no-game`.

### Controles

- **F9** liga/desliga o bot (atalho configurável).
- **Segurar Esc ou F12 por 1s**: pânico — desliga o bot e libera teclas/botões
  do mouse imediatamente.
- Por padrão o bot **não rouba o foco**: se você sair da janela do jogo, ele
  pausa os comandos e libera teclas/botões até o jogo voltar ao foco. Opcional:
  `auto_focus` (UI) para forçar foco no jogo.
- Ao desligar, todas as teclas e os botões do mouse são liberados.
- O bot salva a posição onde foi ligado e usa esse ponto como centro do raio de
  atuação. Ele não persegue alvos nem caminha além desse raio.
- Prioridade de alvo: mobs que estão atacando o jogador e que causaram mais
  dano acumulado viram prioridade; se não houver agressor claro, escolhe o mob
  vivo mais próximo dentro do raio. Durante coleta, agressor dentro do raio tem
  prioridade.
- Ataque: segura o botão configurado (direito por padrão; pode ser esquerdo).
  Usa `E` a cada 5 s apenas enquanto caminha e `Q` com vida abaixo do limite.
- Coleta: quando não há alvo no raio, o bot caminha até drops próximos (posição
  estimada pela morte do mob) e pede a coleta ao detector. A lista de itens é
  configurável; vazia = coleta todos. Há backoff/timeout para evitar loop em
  drops impossíveis.
- Morte: se o jogador morrer e `return_on_death` estiver ativo, o bot aguarda o
  respawn, volta ao ponto de ativação e retoma o farm. Se desativado, ele
  desliga ao morrer.

O bot **não** desenha overlay sobre o jogo. Para acompanhar o estado publicado
pelo detector (vida, mobs, XP), use a interface gráfica descrita abaixo.

## Interface gráfica (configurações)

```bash
cd jade-bot
./run-ui.sh          # ou: python3 jade_bot_ui.py
```

A janela lê/grava o mesmo `bot-settings.json` que o bot usa, valida os valores
e mostra o estado atual publicado pelo detector. A maioria das configurações de
combate/coleta/raio é recarregada automaticamente pelo bot a cada ~2s; mudanças
como `hotkey`, `state_path`, `game_exe` e `launch` exigem reiniciar o bot.

Requisitos: Python 3 com **GTK3** (PyGObject), já presente na maioria das
distribuições Linux. No Windows, rode o bot com `bot-settings.json` editado à
mão ou use o GTK para Windows.

## Configuração

Edite `bot-settings.json`:

| Chave | Significado | Padrão |
|---|---|---|
| `hotkey` | Tecla de ligar/desligar | `F9` |
| `state_path` | Arquivo de estado; vazio usa o padrão abaixo | `""` |
| `e_interval_s` | Intervalo da tecla `E` | `5.0` |
| `q_hp_percent` | Usa `Q` com vida até este percentual | `50` |
| `q_cooldown_s` | Cooldown da tecla `Q` | `3.0` |
| `approach_range` | Distância para parar de caminhar/atacar | `3.2` |
| `calibrate_seconds` | Calibração de WASD | `1.2` |
| `reclick` | Reclicar no alvo periodicamente | `true` |
| `sweep` | Varrer a mira ao atacar | `true` |
| `farm_radius` | Raio de atuação (m) em torno do ponto de ativação; `0` desativa o limite | `30.0` |
| `collect` | Coletar itens dropados no chão | `true` |
| `collect_items` | Nomes/trechos para coletar (separados por vírgula); vazio = todos | `""` |
| `attack_button` | Botão de ataque: `right` ou `left` | `right` |
| `return_on_death` | Ao morrer, voltar ao ponto de ativação e retomar | `true` |
| `return_timeout_s` | Tempo máximo tentando voltar após morrer (s) | `180.0` |
| `auto_focus` | Roubar foco para a janela do jogo (desligado não atrapalha o PC) | `false` |
| `unstuck` | Tentar destravar quando sem progresso de movimento | `true` |
| `unstuck_seconds` | Segundos sem progresso para acionar destravamento | `3.0` |
| `game_exe` | Caminho do jogo (usado só no modo `wine`) | `""` |
| `launch` | `attach` espera o jogo aberto e injeta; `wine` abre com Wine nativo | `attach` |

Padrão de `state_path`:

- Linux: `~/.jade-bot/bot_state.txt`
- Windows: `%TEMP%\jade-bot-state.txt` (mesmo caminho usado pelo detector
  injetado quando o jogo já estava aberto)

Métricas da sessão são gravadas em `~/.jade-bot/metrics.csv` (XP/h, mortes/h,
itens enviados, falhas de coleta, tempo fora do raio).

Se quiser ouvir os sons do mod ao mesmo tempo, rode o mod de som à parte — mas
isso é **opcional** e não é necessário para o bot funcionar.

## Builds

- Linux: `./build-standalone.sh` → `dist/jade-bot`
- Windows: gere `jade_bot_probe.dll` com `./build-probe-windows.sh`, depois
  rode `build-standalone.bat` → `dist\jade-bot.exe`

O zip `jade-bot-windows.zip` contém o executável, as configurações e este guia.
