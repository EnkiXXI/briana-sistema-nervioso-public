"""Explicit opt-in for local listening recovery, never a motor permission."""
import json,time
from pathlib import Path
from .native_voice import atomic

def policy_path(root=None):
    return Path(root)/'local-listening-recovery.json' if root else Path(__file__).resolve().parents[1]/'data/conversation/standalone/local-listening-recovery.json'

def policy(root=None):
    try:value=json.loads(policy_path(root).read_text(encoding='utf8'))
    except (OSError,ValueError):return {}
    return value if isinstance(value,dict) else {}

def permitted(config,root=None):
    from .local_audio import INPUT_KEY
    from .game_target import MODE
    return MODE=='vrchat-local' and config.input_device==INPUT_KEY and config.auto_gfn_audio and policy(root).get('enabled') is True

def remember(config,resume,root):
    value=policy(root)
    if value.get('enabled') is not True:return
    value.update(resume=bool(resume and permitted(config,root)),updated=time.time())
    atomic(policy_path(root),value)

def should_resume(config,root):
    return permitted(config,root) and policy(root).get('resume') is True

def recover_binding(inspector):
    """Fresh unique desktop + profile + authenticated account; no ENV/motor edit."""
    from . import native
    from .native_voice import select_source
    from .native_voice_windows import source_identity
    from .local_audio_windows import binding
    value=policy()
    if value.get('enabled') is not True:raise ValueError('Recuperación local no autorizada')
    spec={k:value[k] for k in ('source_exe','profile','local_name')}
    source=select_source(native.windows(all_targets=True),spec)
    native.verify_target(source);source_identity(source,spec)
    return binding(inspector,source)
