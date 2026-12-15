"""Device selection and bounded orchestration for the explicit restore button."""
def gfn_devices(devices):
    chosen = {}
    for field, direction, name in [('input', 'inputs', 'Voicemeeter Out B2 ('),
                                    ('output', 'outputs', 'CABLE Input (')]:
        matches = [d['key'] for d in devices if d[direction] and
                   d['key'].startswith('Windows WASAPI | '+name)]
        if len(matches) != 1:
            raise ValueError('No aparece un dispositivo único '+name.rstrip(' (')+
                             '. Comprueba que Voicemeeter y VB-CABLE estén disponibles.')
        chosen[field] = matches[0]
    return chosen


def restore(devices, world, input_key, output_key, process=None):
    result = {'devices': devices}
    if not world:
        return result  # Private-PC mode never changes its selected endpoints.
    selected = gfn_devices(devices)
    result['selected'] = selected
    if process is None:
        from .world_audio_repair import process
    result['world'] = process(selected['input'], selected['output'])
    return result
