# Jade Key Remap

Remapeia setas para WASD no **Project Jade** (Linux/X11, 100% local).

## O que faz

- Lê o estado das setas com `XQueryKeymap` e sintetiza `W/A/S/D` com `XTest` somente enquanto a janela do jogo estiver ativa.
- Nenhum arquivo do jogo é alterado.

## Arquivo

- `key_remap.py` — remapeamento setas -> WASD via X11/XTest.
