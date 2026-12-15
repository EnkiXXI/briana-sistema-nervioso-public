PHRASES={k:('Contacto detectado.', 'Sentí otro toque en el avatar.') for k in ['abdomen', 'back_left', 'back_right', 'buttock_left', 'buttock_right', 'cheek_left', 'cheek_right', 'chest_left', 'chest_right', 'elbow_left', 'elbow_right', 'foot_left', 'foot_right', 'forearm_left', 'forearm_right', 'hand_left', 'hand_right', 'head', 'inner_thigh_left', 'inner_thigh_right', 'knee_left', 'knee_right', 'multiple', 'neck_back', 'pelvis_front', 'shin_left', 'shin_right', 'shoulder_left', 'shoulder_right', 'tail', 'tail_middle', 'tail_tip', 'thigh_left', 'thigh_right', 'upper_arm_left', 'upper_arm_right', 'wrist_left', 'wrist_right']}
from .touch_reflex import INTIMATE
for zone in INTIMATE:
    PHRASES[zone]=('¡Alto! Respeta mi espacio.', '¡Espera! Necesito distancia.')
PHRASES['multiple']=('Varios contactos a la vez.',)
