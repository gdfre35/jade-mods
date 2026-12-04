# Jade Camera Orbit (BepInEx IL2CPP)

Plugin BepInEx para câmera em 3ª pessoa/orbita no Project Jade.

- Segure o **botão do meio do mouse** e mova para girar a câmera ao redor do player.
- A câmera segue o `Player(Clone)` (transform real do Unity) para evitar flick/jitter.
- Requer `mouse_look.py` (jade-camera) rodando para gravar o yaw em `jade_mouse_yaw.bin`.

## Build

```bash
dotnet build -c Release
```

Ajuste os `HintPath` do `.csproj` para o seu jogo/BepInEx.

Copie `bin/Release/net6.0/JadeCameraOrbit.dll` para `BepInEx/plugins/`.
