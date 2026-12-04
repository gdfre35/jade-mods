# Jade Camera (1 script)

Projeto único para câmera do Project Jade (Linux/Wine e Windows).

## Uso rápido

```bash
python jade_camera.py run
```

O comando `run`:
- detecta o jogo
- instala/copia o plugin BepInEx de órbita (quando possível)
- inicia o mouse look (segurar **botão do meio** para girar)
- abre o jogo

## Comandos

```bash
python jade_camera.py run            # faz tudo e abre o jogo
python jade_camera.py status          # mostra estado
python jade_camera.py mouse start     # só mouse look
python jade_camera.py mouse stop      # para mouse look
python jade_camera.py install-plugin  # instala plugin BepInEx
```

## Requisitos

- Python 3
- Linux: `python-xlib` (`pip install python-xlib`), Wine
- Windows: Python instalado
- Para órbita 3ª pessoa: BepInEx IL2CPP instalado no jogo (o plugin fica em `plugin/`)

## Notas

- Segure o botão do meio do mouse e mova o mouse para girar.
- O plugin de órbita segue o `Player(Clone)` (transform real do Unity).
