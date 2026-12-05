# Jade Model v2 — troca de modelos de player e mobs

Ferramenta **independente** do mod de som e do bot. Não usa arquivos, detector
nem configurações dos outros programas. Uso restrito a **single-player/servidor
privado**; nada é enviado a servidores externos.

## Como ela funciona

A v2 usa a **abordagem estática**: com o jogo fechado, ela edita os arquivos
Unity (`sharedassets0.assets`, `level*`) da instalação local.

1. lê `EnemyData`/`JadeMonster` dos assets e descobre cada mob como um alvo
   separado;
2. converte a pasta escolhida (GLB/FBX/OBJ/DAE + textura, ou AssetBundle) em
   `model.bundle` com o Unity Editor local. A redução de polígonos usa o
   [`pyfqmr`](https://github.com/Kramer84/pyfqmr-Fast-Quadric-Mesh-Reduction)
   (MIT, incluído em `vendor/`), com fallback para reamostragem própria;
3. escolhe a maior malha e a textura correta:
   - a referenciada por `_MainTex`/`_BaseMap` no material do bundle;
   - se o material não referenciar nenhuma, prioriza nomes de albedo/cor/`mat0`;
   - ORM, normal, roughness e máscaras são descartadas;
4. aplica a malha ao alvo:
   - alvo estático → remove bindposes da malha de origem;
   - alvo animado + malha com esqueleto → mantém o esqueleto do bundle;
   - alvo animado + malha estática → copia bindposes, hashes e AABBs por osso
     **e transfere `BlendIndices`/`BlendWeight`** da malha original para os
     vértices da nova malha (vizinho mais próximo), para a animação deformar;
5. ajusta posição, orientação e escala pelos **limites reais dos vértices** do
   backup original (nunca pelo `m_LocalAABB` declarado, que é sobrescrito em
   reaplicações). GLB/OBJ são Y-up e o player do jogo é Z-up: são testadas
   permutações de eixos com sinal e **determinante +1**, escolhendo a que melhor
   alinha amostras de vértices ao backup. A escala é uniforme/limitada (sem
   esticar um eixo sozinho) e normais/tangentes são transformados junto. Não
   há espelhamento, que causava backface culling/modelo invisível;
6. grava mesh/textura/material dedicados, cria o backup e **relê os assets**
   para verificar o que foi gravado;
7. fecha jogo e `UnityCrashHandler64.exe` automaticamente antes de qualquer
   escrita.

Qualquer combinação é aceita: Eve no player, Juri no Skeleton, Lara no Bat,
outro modelo no player, etc. Em alvo animado, os pesos do esqueleto original são
transferidos por proximidade de vértice, então a malha deforma com os ossos do
jogo; a qualidade depende da semelhança entre a topologia do modelo novo e a do
original. Para animação idêntica, use um bundle com os mesmos ossos/bindposes.

## Velocidade e verificação

A aplicação foi acelerada sem mudar o formato dos assets:

- o Unity recebe **uma única textura de cor** (albedo/`mat0`); normais, ORM,
  máscaras e canais auxiliares são descartados antes da conversão;
- o bundle é gravado com compressão em blocos;
- a transferência de pesos usa `scipy.spatial.cKDTree` em vez de busca em Python
  puro, e os canais 12/13 são gravados com um buffer estruturado;
- o resultado é conferido por limites reais, soma/intervalo de pesos, hashes de
  ossos e assinatura da textura escolhida (`textura=confere`).

No teste com Juri (195.000 triângulos) o player passou a levar ~14 s para ser
aplicado (antes ~4 min) e o `mob:enemy_bat` ~9 s, ambos com `warnings: []`.
Não foi usado “aplicar a todos os mobs”: apenas o alvo escolhido foi alterado.
A abertura para debug usa Wine sem `MANGOHUD`, `LD_PRELOAD` ou variáveis do
detector.

## Por que não é injeção em tempo real

No cliente `v0.48` testado via Wine, `il2cpp_runtime_invoke`,
`il2cpp_class_get_methods`, `il2cpp_class_get_method_from_name` e
`il2cpp_field_get_type` derrubam o processo (`c0000005`). A troca de malha em
runtime não é segura nesse ambiente; a edição dos assets com o jogo fechado é a
forma estável encontrada.

## Executar

### Linux/Wine

```bash
cd jade-model
./dist/jade-model --gui
```

Sem interface:

```bash
./dist/jade-model --list-models
./dist/jade-model --model-folder ~/modelos/meu-modelo --model-target mob:enemy_bat
./dist/jade-model --restore-model mob:enemy_bat
./dist/jade-model --start-game
```

O launcher Linux usa Wine **limpo**, sem `MangoHud`, `LD_PRELOAD` ou variáveis
do detector. Isso evita a tela cinza sob Wine.

### Windows

```cmd
cd jade-model
dist\jade-model.exe --gui
```

A ferramenta escolhe automaticamente a versão mais recente do jogo
(`v0.48` de preferência).

## Interface v2

A janela única tem:

- lista filtrável de alvos (`player`, `crow`, `dummy` e todos os mobs);
- campo de pasta + botão **Procurar...**;
- campo de **textura (opcional)** para forçar o albedo quando a escolha
  automática errar;
- opção **Ajustar escala/posicao pelo AABB original** e campo **Triangulos alvo**
  (`0` = perfil Eve padrão, ~195 mil triângulos; número específico = reduzir com
  `pyfqmr` até essa contagem);
- **Aplicar modelo**, **Restaurar original**, **Abrir jogo** e **Fechar**;
- botões de diagnóstico/correção: **Verificar tamanho/poligonos/ossos/textura**,
  **Corrigir tamanho**, **Corrigir textura**, **Corrigir ossos/animacao**;
- log na própria janela e em `~/.jade-model/model-tool-v2.log`.

Fluxo correto:

1. selecione o alvo na lista (use o campo de busca, por exemplo `bat`);
2. escolha a pasta do modelo;
3. clique em **Aplicar modelo**.

A conversão/conferência do bundle acontece **dentro do botão Aplicar**, não ao
escolher a pasta. Assim o clique nunca é ignorado por uma preparação em
andamento. Ao terminar, aparece um resumo com mesh, vértices, triângulos, bones,
material e textura gravados. Use **Abrir jogo** para conferir visualmente.

Se você substituir o GLB/OBJ/textura de uma pasta que já tem
`jade-model-bundle/model.bundle`, o bundle antigo é reconvertido. O mesmo vale
quando o alvo de triângulos muda (ele fica registrado em
`model.bundle.jade-triangles`).

## Diagnóstico e correção

Selecione o alvo e use os botões da linha inferior:

- **Verificar tamanho/poligonos/ossos/textura**: mostra mesh, vértices,
  triângulos, **limites reais dos vértices** (largura/altura/profundidade) vs.
  original, textura/média de cor, bones, bindposes e hashes de ossos. Avisa
  quando qualquer eixo sai mais de 15% do original, quando o centro está
  deslocado, quando bindposes/hashes/AABBs por osso divergem **por valor**
  (não só por contagem), quando a malha não tem canais de peso, quando a soma
  dos pesos ou os índices de osso são inválidos e quando a
  textura não confere com a assinatura da imagem escolhida ou parece
  normal map/ORM;
- **Corrigir tamanho**: realinha a malha aplicada aos limites reais do backup
  `.premodel-<alvo>` (rotação sem espelhar + escala uniforme limitada);
- **Corrigir textura**: troca apenas `_MainTex`/`_BaseMap` do material, sem
  mexer na malha. Use o campo de textura manual para escolher o albedo. O campo
  é limpo automaticamente quando você troca a pasta do modelo (botão **Limpar**
  também está disponível), para a textura manual de um modelo não sobrescrever
  a do próximo;
- **Corrigir ossos/animacao**: restaura bindposes, lista de bones, hashes de
  ossos e AABBs por osso e reconstrói `BlendIndices`/`BlendWeight` a partir do
  backup original. Modelos GLB/OBJ convertidos para estático não têm pele
  própria; a animação vem dos pesos transferidos do esqueleto original.

Todas as correções fecham o jogo e o `UnityCrashHandler64.exe` antes de gravar
e criam um backup `.precheck-<alvo>` adicional antes da primeira escrita.

## Opções da linha de comando

| Opção | Uso |
|---|---|
| `--gui` | Abre a interface v2 |
| `--list-models` | Lista todos os alvos |
| `--model-folder PASTA` | Pasta do modelo a aplicar |
| `--model-target ALVO` | ID mostrado por `--list-models` |
| `--texture-file IMAGEM` | Força a textura de cor (albedo) |
| `--triangles N` | Alvo de triângulos na conversão (`0` = padrão Eve) |
| `--inspect ALVO` | Verifica tamanho/polígonos/ossos/textura |
| `--fix-size ALVO` | Reajusta a malha ao AABB original |
| `--fix-texture ALVO` | Tenta corrigir a textura (use `--texture-file`) |
| `--fix-bones ALVO` | Restaura bindposes/ossos/hashes |
| `--no-fit` | Não ajusta orientação/escala/posição pelo AABB |
| `--restore-model ALVO` | Restaura o backup `.premodel-<alvo>` |
| `--start-game` | Abre o jogo sem injeção |
| `--no-game` | Não abre o jogo |
| `--status` | Mostra config/estado e caminho do log |
| `--body-color N` / `--cape-style N` | Grava preferência de aparência (`-1` = não alterar) |
| `--enable` / `--disable` | Ativa/desativa a preferência salva |

## Arquivos do usuário

- Linux: `~/.jade-model/`
- Windows: `%LOCALAPPDATA%\.jade-model\`

Dentro da pasta:

- `model-settings-v2.txt` — preferências;
- `model_state_v2.txt` — estado salvo;
- `model-tool-v2.log` — log da ferramenta v2;
- `game-v2.log` — saída do jogo iniciado pela ferramenta.

## Regras do patch

- Backups: `sharedassets0.assets.premodel-<alvo>` (e `level4.premodel-<alvo>`
  quando há instâncias em cena), criados antes de qualquer escrita. `:` vira `_`
  no nome do arquivo. Nunca sobrescrevem `.preasset`, `.premesh`, `.pretex`,
  `.precolor` ou `.prearmor`.
- Texturas de fonte (path IDs `36`, `49`, `60`, `63`, `64`) são protegidas e não
  são usadas como template nem substituídas. `.resS` não é modificado.
- Malhas estáticas vindas de GLB/OBJ passam pelo **perfil Eve**: cerca de 148 mil
  vértices e 195 mil triângulos, um UV/normal por vértice. Com `--triangles N`,
  o `pyfqmr` reduz até `N` triângulos (ex.: `40000` → exatamente `40000`).
  Bundle existente é reprocessado se o modelo/textura de origem for mais novo
  ou se o alvo de triângulos mudou.
- Um único material/textura por modelo. Modelos com vários materiais devem vir
  em um atlas.
- Formatos de textura suportados: `RGBA32`, `RGB24`, `BGR24`, `BGRA32`,
  `ARGB32`, `Alpha8` e `DXT1/3/5`.
- IDs reais conhecidos: player mesh `69`, Crow mesh `66`, material `7`;
  Skeleton `1200`/`1124`; Bat `1218`/`1142`.

## Compilar

Linux:

```bash
bash build-standalone.sh
```

Windows (no Windows):

```cmd
build-standalone.bat
```

Os dois scripts empacotam `jade_model_tool.py` + `model_patcher.py` com
UnityPy, Pillow, numpy e pyfqmr. O Linux usa `.tk-runtime/` quando o sistema
não tem `libtk8.6.so` no loader.

## Projetos de terceiros usados

- [UnityPy](https://github.com/K0lb3/UnityPy) — leitura/escrita dos assets Unity;
- [pyfqmr](https://github.com/Kramer84/pyfqmr-Fast-Quadric-Mesh-Reduction)
  (MIT) — redução de triângulos por quadrics, em `vendor/`;
- [Fast-Quadric-Mesh-Simplification](https://github.com/sp4cerat/Fast-Quadric-Mesh-Simplification)
  — algoritmo usado pelo pyfqmr.

## Notas da investigação (v0.48)

Classes/campos confirmados por nome (nunca por índice):

| Classe | Campo | Offset |
|---|---|---|
| `SimpleMove` | `playerAnimator` | 2872 |
| `SimpleMove` | `rankCapeStyle` | 2305 |
| `JadePlayerAnimator` | `bodyRenderer` | 96 |
| `JadePlayerAnimator` | `skinMaterial` | 104 |
| `PlayerNameplate` | `bodyColorId` | 168 |
| `PlayerNameplate` | `player` | 232 |
| `JadeCharacterAppearancePalette` | `ColorCount` | estático = 7 |
