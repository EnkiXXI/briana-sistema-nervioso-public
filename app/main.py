import sys,os,json,time,multiprocessing as mp,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)

def main():
    if '--adapted' not in sys.argv:
        raise SystemExit('Referencia para adaptar. Lee README.md y PORTAR.md antes de habilitar la cabina.')
    from PySide6.QtWidgets import QApplication
    from brujula.native import Mutex
    app=QApplication(sys.argv)
    app.setApplicationName('Briana · Sistema Nervioso')
    try:lock=Mutex('Local\\SNAPortableApp')
    except RuntimeError:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(None,'Briana · Sistema Nervioso','Brújula ya está abierta. Busca su ventana en la barra de tareas.');return
    from brujula.ui import Window
    w=Window();w.show()
    if '--selected-window' in sys.argv:
        from PySide6.QtCore import QTimer
        from brujula.window_target import selected
        target=selected()
        if target:QTimer.singleShot(800,lambda:w.accept_window_target(target,preserve_audio_request=True))
    if '--conversation' in sys.argv:w.tabs.setCurrentWidget(w.conversation)
    if '--touch' in sys.argv:w.tabs.setCurrentWidget(w.touch_panel)
    if '--mcp' in sys.argv:w.tabs.setCurrentWidget(w.mcp_panel)
    if '--screenshot' in sys.argv:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(5000,lambda:w.grab().save(str(ROOT/'data/interface.png')))
    from PySide6.QtCore import QTimer
    # Schedule after Window construction and the explicit source-selection
    # callback. A timer created inside a slow constructor can fire first and
    # have its listening request cancelled by the later source selection.
    QTimer.singleShot(3000,w.conversation.resume_local_listening)
    if '--recover-communication' in sys.argv:
        # Same public button/serialized flow as an operator click, no second
        # recovery implementation or background application is launched.
        def recover_communication():
            w.tabs.setCurrentWidget(w.conversation)
            w.conversation.repair_button.click()
        QTimer.singleShot(5000,recover_communication)
    if '--apply-audio-profile' in sys.argv:
        QTimer.singleShot(1200,lambda:w.conversation.apply_startup_profile('--listen-after-profile' in sys.argv))
    if '--profile-error' in sys.argv:
        try:
            detail=json.loads((ROOT/'data/audio-profile-switch-error.json').read_text(encoding='utf8'))['detail']
            w.conversation.repair_status.setText('No se completó el cambio: '+detail)
        except Exception:pass
    code=app.exec();lock.close()
    request=getattr(w,'profile_restart_request',None)
    window_request=getattr(w,'window_restart_request',None)
    if window_request:
        from brujula.window_restart import launch_after_exit
        launch_after_exit(window_request)
    elif request:
        from brujula.profile_restart import launch_after_exit
        launch_after_exit(request)
    sys.exit(code)

if __name__=='__main__':
    mp.freeze_support()
    try:main()
    except Exception:
        (ROOT/'data').mkdir(exist_ok=True)
        (ROOT/'data/startup-error.txt').write_text(traceback.format_exc(),encoding='utf8')
        raise
