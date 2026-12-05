# Jade UI

Plugin BepInEx (IL2CPP) separado para reformulação de UI do Project Jade.

## O que faz

- Move a barra de vida para o canto superior esquerdo (topo).
- Move a barra de foco para o canto superior esquerdo (abaixo da vida).
- Move ícones de buff/status para o canto superior esquerdo.
- Oculta a barra de vida em cima do player (nameplate/world-space).
- Move o mapa grande (tecla M) para o canto superior direito.
- Suporta também barra de XP/exp, botões de menu, poção/slots e botões de ataque (heurística por nome) + qualquer elemento arrastado no modo edição.
- **F2**: ativa/desativa modo de edição para arrastar a UI com o mouse (ao soltar/sair, salva posições).

Pode ser usado junto com `jade-camera` e `jade-camera/sky-plugin`.

## Build

```bash
dotnet build -c Release -p:JadeGameDir="C:\caminho\do\jogo"
```

Copie `bin/Release/net6.0/JadeUI.dll` para `BepInEx/plugins/`.

## Config (posição das barras)

O plugin cria/usa `BepInEx/config/JadeUI.json` (recarrega a cada 2s, sem reiniciar):

```json
{
  "healthX": 10,
  "healthY": -10,
  "focusX": 10,
  "focusY": -38,
  "buffX": 10,
  "buffY": -70,
  "expX": 10,
  "expY": -100,
  "mapX": -20,
  "mapY": -20,
  "hideOverheadHealth": true
}
```

- `healthX/healthY`: posição da barra de vida (canto superior esquerdo).
- `focusX/focusY`: posição da barra de foco (canto superior esquerdo).
- `buffX/buffY`: posição dos ícones de buff/status (canto superior esquerdo).
- `mapX/mapY`: posição do mapa grande (M) (canto superior direito).
- `hideOverheadHealth`: oculta barra de vida sobre o player.

Posições de elementos extras (menu/botões/poção/ataque/XP etc.) movidos no modo F2 são salvas em `BepInEx/config/JadeUI.custom.txt`.

## Nota

Os nomes dos objetos de UI variam por versão do jogo. O plugin faz scan e aplica heurísticas (health/focus/map/nameplate). Se algum elemento não for pego, veja o log `BepInEx/LogOutput.log` (linhas `UI-CAND`) e ajuste os nomes.
