# Jade Model (GTA SA models)

Integração do método **Project Jade San Andreas** para trocar modelos 3D no Project Jade.

Permite escolha livre de modelo 3D para:
- **Player**
- **NPC**
- **Mob**

## Como funciona (método original)

- Plugin BepInEx: `dados/JadeSkinMod.dll`
- Modelos no formato do mod (`.dat`): `dados/GtaWorld/`
- Catálogo de modelos: `dados/GtaWorld/catalog.txt`

O mod carrega os modelos do GTA SA (convertidos para `.dat`) e aplica no jogo.

## Uso

1. Instale BepInEx IL2CPP no jogo.
2. Copie `dados/JadeSkinMod.dll` para `BepInEx/plugins/`.
3. Copie a pasta `dados/GtaWorld/` para `BepInEx/plugins/GtaWorld/` (ou para a pasta de dados do mod, conforme sua instalação).
4. Edite `model-config.json` para escolher o modelo de **player / npc / mob**.
5. Inicie o jogo.

> Observação: o `Iniciar.exe` original do pacote automatiza a instalação no Windows.

## Configuração (escolha livre)

Edite `model-config.json`:

```json
{
  "enabled": true,
  "player": { "model": "cj", "enabled": true },
  "npc": { "enabled": true, "defaultModel": "", "byId": {}, "byName": {} },
  "mob": { "enabled": true, "defaultModel": "", "byId": {}, "byName": {} }
}
```

- `player.model`: modelo do player (ex.: `cj`).
- `npc.defaultModel` / `mob.defaultModel`: modelo padrão para todos.
- `byName` / `byId`: mapeamento específico por nome/ID (escolha livre por entidade).

## Modelos disponíveis

Veja `dados/GtaWorld/catalog.txt` e os arquivos `.dat` em `dados/GtaWorld/`.

Exemplos (catálogo): `ballas1..3`, `fam1..3`, `lsv1..3`, `vla1..3`, `ryder`, `smoke`, `sweet`, `cj` (player), etc.

## Créditos / Licença

Veja `CREDITOS.txt`, `LEIA-ME.txt` e `BEPINEX-LICENSE.txt`. Modelos/recursos GTA pertencem aos seus respectivos titulares.
