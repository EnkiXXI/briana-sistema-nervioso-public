"""Explicit process-scoped deployment mode, inherited by the isolated driver.

Default remains GFN. Steam-local is enabled only by its dedicated launcher.
Paths are pinned, never inferred from a window title or an arbitrary caller.
"""
import os
from pathlib import Path

GFN_PATH=Path(os.environ.get('LOCALAPPDATA',''))/'NVIDIA Corporation/GeForceNOW/CEF/GeForceNOW.exe'
VRCHAT_PATH=Path('C:/CONFIGURE/SteamLibrary/steamapps/common/VRChat/VRChat.exe')
VRCHAT_COMPANION_PATH=Path('C:/CONFIGURE/VRChatDesktop/VRChat.exe')
VRCHAT_EXECUTABLES=(VRCHAT_PATH,VRCHAT_COMPANION_PATH)
from .audio_profiles import load as _audio_profile
_saved_profile=_audio_profile()
from .window_target import remembered_mode
MODE=os.environ.get('BRIANA_GAME_TARGET') or remembered_mode(Path(__file__).resolve().parents[1]) or ((_saved_profile or {}).get('mode','gfn'))
if MODE not in ('gfn','vrchat-local'):raise RuntimeError('Modo corporal desconocido')
SOURCE_KIND='vrchat' if MODE=='vrchat-local' else 'gfn'
GAME_PATH=VRCHAT_PATH if MODE=='vrchat-local' else GFN_PATH
GAME_LABEL='VRChat local (Steam)' if MODE=='vrchat-local' else 'GFN'
if MODE=='vrchat-local':
    os.environ.setdefault('BRIANA_CAPTURE_BACKEND','wgc')

def live_source(source):
    return bool(isinstance(source,(tuple,list)) and len(source)==2 and source[0]==SOURCE_KIND)

def allowed_executable(path):
    allowed=VRCHAT_EXECUTABLES if MODE=='vrchat-local' else (GFN_PATH,)
    return bool(path and any(str(Path(path)).casefold()==str(p).casefold() for p in allowed))
