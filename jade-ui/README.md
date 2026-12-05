# Jade UI

Plugin BepInEx (IL2CPP) separado para reformulação de UI do Project Jade.

## O que faz

- Move a barra de vida para o canto superior esquerdo (topo).
- Move a barra de foco para o canto superior esquerdo (abaixo da vida).
- Oculta a barra de vida em cima do player (nameplate/world-space).
- Move o mapa grande (tecla M) para o canto superior direito.

Pode ser usado junto com `jade-camera` e `jade-camera/sky-plugin`.

## Build

```bash
dotnet build -c Release -p:JadeGameDir="C:\caminho\do\jogo"
```

Copie `bin/Release/net6.0/JadeUI.dll` para `BepInEx/plugins/`.

## Nota

Os nomes dos objetos de UI variam por versão do jogo. O plugin faz scan e aplica heurísticas (health/focus/map/nameplate). Se algum elemento não for pego, veja o log `BepInEx/LogOutput.log` (linhas `UI-CAND`) e ajuste os nomes.
