# Jade Camera

Câmera em primeira pessoa para **Project Jade** (Linux/Wine, somente cliente/local).

## O que faz

- Aplica câmera em perspectiva na altura da cabeça nas cenas Unity.
- Faz patch no `GameAssembly.dll` (code cave curto) para aplicar o yaw do mouse no rig/player.
- `mouse_look.py` lê deltas brutos do mouse (XInput2 RawMotion) e escreve `jade_mouse_yaw.bin` (sen/cos do meio-ângulo do yaw) para o code cave consumir a cada frame.

Nada é enviado pela rede; nenhum servidor é alterado.

## Arquivos

- `jade_camera.py` — aplica/restaura/status da câmera em 1ª pessoa.
- `mouse_look.py` — mouse look horizontal local (X11/XInput2 -> arquivo compartilhado).

## Uso

```bash
python3 jade_camera.py apply
python3 jade_camera.py restore --force-close
python3 jade_camera.py status
```

> Os comandos antigos de seta foram removidos de `jade_camera.py`. Use o projeto `jade-arrow`.
