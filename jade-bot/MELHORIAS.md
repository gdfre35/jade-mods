# Revisão do jade-bot — achados e melhorias

Revisão feita nos arquivos ativos (`bot_app.py`, `jade_bot.py`, `bot_probe.c`,
`injetar_windows.py`, `injetar_linux.py`, scripts de build). O `bot_overlay.py`
foi removido a pedido.

## O que foi corrigido/alterado nesta revisão

1. **Overlay removido**
   - `bot_overlay.py` apagado e todas as referências retiradas de `bot_app.py`.
   - Chaves `overlay` e `font_scale` removidas do `bot-settings.json` e do guia;
     se aparecerem em JSONs antigos, são descartadas ao salvar.
   - `jade-bot.spec` e scripts de build não importam mais `bot_overlay`.

2. **Interface gráfica de configuração (GTK3)**
   - `jade_bot_ui.py` + `run-ui.sh`: edita o mesmo `bot-settings.json`, valida
     faixas/atalho/caminhos, grava de forma atômica e mostra o estado do detector
     (vida, mobs, XP, idade do arquivo) em tempo quase real.

3. **Configuração centralizada**
   - `bot_config.py` concentra padrões, faixas, validação, gravação atômica e
     leitura do estado — evita divergência entre bot e UI.

4. **Correções de robustez no loop**
   - `attack_start` e `last_reclick` agora são inicializados no construtor
     (antes dependiam de `getattr`, podendo quebrar no primeiro ataque).
   - `max_hp` passa a usar o `maxhp` publicado pelo detector, então o `Q` e a
     detecção de morte funcionam mesmo antes de observar a vida cheia.
   - Detecção de morte agora considera o `maxhp` do detector.
   - Encerrar o bot (Ctrl+C ou fechar o terminal) libera teclas e botão do
     mouse antes de sair, evitando o personagem continuar andando/atacando.

5. **Consistência de caminho de estado no Windows**
   - Quando o detector é **injetado** num jogo já aberto, ele usa
     `%TEMP%\jade-bot-state.txt` (não herda o ambiente do bot). O padrão do bot
     foi alinhado a esse caminho para não ler um arquivo que ninguém escreve.

6. **Suporte a Steam/Proton (Linux)** — implementado e testado
   - `injetar_linux.py` injeta o detector num jogo já aberto com `gdb`
     (`dlopen` + `jade_bot_start`). Funciona dentro do container do Proton,
     onde o `LD_PRELOAD` do host não chega ao processo.
   - O detector prefere o `ntdll.so` **já carregado** (Wine nativo ou Proton)
     ao criar a thread interna, em vez de usar um caminho fixo do Wine do host.
   - O bot mantém um observador: quando o jogo aparece, injeta sozinho e passa a
     ler o estado. O modo padrão no Linux é `"launch": "attach"` (não abre uma
     segunda instância); `"launch": "wine"` mantém o comportamento antigo.
   - Requer o pacote `gdb` instalado no sistema.

7. **Raio de atuação, coleta, prioridade por dano, clique esquerdo e retorno após morte**
   - **Raio de atuação**: ao ligar o bot, a posição atual do jogador vira o
     centro (`home`) e o bot não persegue alvos nem caminha além de
     `farm_radius` (padrão 30 m; `0` desativa). Se sair do raio, volta ao centro.
   - **Coleta de itens**: o detector publica drops vivos (`JadeLootDrop`) com
     netId/nome e estima a posição pelo local de morte do mob. O bot caminha até
     o drop e envia `pickup <netId>` pelo arquivo `.cmd`; o detector invoca
     `SimpleMove.CmdPickupLoot`. `collect_items` filtra por nome; vazio coleta
     todos.
   - **Ataque com botão esquerdo**: `attack_button` aceita `right`/`left`; o
     `Input.mouse()` envia o botão correto no Windows e no XTest.
   - **Prioridade por dano recebido**: o detector publica, por mob, se ele está
     mirando/atacando o jogador (`target`/`attackTarget`). O bot acumula a perda
     de HP do jogador no agressor mais provável e prioriza o mob com maior dano
     acumulado; sem agressor claro, usa o mais próximo dentro do raio.
   - **Retorno após morte**: com `return_on_death` ativo, a morte não desliga o
     bot; ele aguarda respawn, caminha de volta ao ponto de ativação e retoma o
     farm. `return_timeout_s` limita essa tentativa.

8. **Otimizações e melhorias de funcionamento**
   - **Hot-reload**: o bot recarrega `bot-settings.json` a cada ~2s para
     combate/coleta/raio/ataque/retorno; `hotkey`, `state_path`, `game_exe` e
     `launch` ainda exigem reinício.
   - **Estado atômico**: detector grava `bot_state.txt.tmp` e faz `rename()`.
   - **maxhp correto**: detector usa `get_MaximumHealth()` (fallback para campos),
     corrigindo `maxhp=0`.
   - **Defesa durante coleta**: se houver agressor mirando o jogador dentro do
     raio, a coleta é interrompida.
   - **Loot mais robusto**: pruning de `pickup_tries`, backoff por tentativa,
     timeout de spot sem posição, e priorização por distância + viés ao centro.
   - **Cache no probe**: cache de classe de behaviour (monster/loot/outro) reduz
     lookups de nome em varreduras densas.
   - **Métricas**: grava `~/.jade-bot/metrics.csv` com XP/h, mortes/h, itens
     enviados, falhas de coleta e tempo fora do raio.
   - **Pânico**: segurar `Esc` ou `F12` por 1s desliga o bot e libera inputs.
   - **Janela X11/XWayland**: busca usa `_NET_CLIENT_LIST` e varredura recursiva
     de árvore, com refind se a janela for reparentada.

## Melhorias recomendadas (não implementadas — maior escopo/risco)

1. **Hot-reload completo** — combate/coleta/raio já recarregam; faltam `hotkey`,
   `state_path`, `game_exe` e `launch`, que exigem cuidado para não quebrar o
   watcher/injetor.
2. **Seleção de alvo por vida baixa** — além de aggro/prioridade por dano,
   finalizar mobs com pouca vida pode reduzir troca de alvo e tempo ocioso.
3. **Anti-travamento** — se o jogador não se aproxima do alvo por alguns
   segundos, tentar strafe (`A`/`D`), recuar e reposicionar; hoje só recalibra.
4. **Skills configuráveis** — `E`/`Q` são fixos. Expor slots de skill (tecla,
   intervalo, gatilho de vida) tornaria o bot reutilizável.
5. **Métricas mais ricas** — o CSV já existe; faltam itens coletados confirmados
   (via log/estado), tempo por alvo e motivo de parada.
6. **Empacotar a UI** — PyInstaller + PyGObject é frágil. Para Windows, uma UI
   web local (stdlib `http.server`) empacotaria sem dependências nativas.
7. **Permissões no injetor (Windows)** — `PROCESS_ALL_ACCESS` pode exigir admin;
   usar o mínimo necessário e tratar falha com mensagem clara.
8. **Busca do executável Steam** — `find_game_exe` não procura bibliotecas Steam;
   adicionar `~/.steam/steamapps` e `libraryfolders.vdf` ajuda instalações
   Steam.

## Observação de uso
Mantenha o uso em **single-player/privado**. O bot envia teclado/mouse apenas
para a janela do jogo e não acessa rede.
