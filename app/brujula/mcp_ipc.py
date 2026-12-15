"""Windows same-user named pipe. No TCP listener, credentials or shell execution."""
import getpass,hashlib,json,os
from PySide6.QtCore import QObject,QTimer
from PySide6.QtNetwork import QLocalServer,QLocalSocket

LIMIT=2_000_000
def server_name():
    user=os.environ.get('USERDOMAIN','')+'\\'+getpass.getuser()
    return 'sna-portable-mcp-'+hashlib.sha256(user.encode()).hexdigest()[:16]

class Server(QObject):
    def __init__(self,dispatch,parent=None):
        super().__init__(parent);self.dispatch=dispatch;self.sockets=set();self.server=QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        self.active=self.server.listen(server_name())
    def accept(self):
        while self.server.hasPendingConnections():
            sock=self.server.nextPendingConnection();self.sockets.add(sock);sock.buffer=bytearray()
            timer=QTimer(sock);timer.setSingleShot(True);timer.timeout.connect(sock.abort);timer.start(15000)
            sock.readyRead.connect(lambda s=sock:self.read(s))
            sock.disconnected.connect(lambda s=sock:self.remove(s))
            if sock.bytesAvailable():self.read(sock)
    def remove(self,sock):
        self.sockets.discard(sock);sock.deleteLater()
    def read(self,sock):
        sock.buffer.extend(bytes(sock.readAll()))
        if len(sock.buffer)>LIMIT:sock.abort();return
        if b'\n' not in sock.buffer:return
        try:
            req=json.loads(bytes(sock.buffer).split(b'\n',1)[0]);sock.buffer.clear()
            result=self.dispatch(req['name'],req.get('arguments',{}))
            response={'result':result}
        except ValueError as exc:response={'error':str(exc)}
        except Exception:response={'error':'La operación no pudo completarse; revisa el estado de Brújula'}
        sock.write((json.dumps(response,ensure_ascii=False)+'\n').encode());sock.flush();sock.disconnectFromServer()
    def close(self):
        self.server.close()
        for sock in list(self.sockets):sock.abort()

def call(name,arguments):
    sock=QLocalSocket();sock.connectToServer(server_name())
    if not sock.waitForConnected(2000):raise ValueError('Abre Briana Brújula y habilita la conexión en Codex / MCP')
    sock.write((json.dumps({'name':name,'arguments':arguments})+'\n').encode());sock.flush()
    if sock.bytesToWrite() and not sock.waitForBytesWritten(2000):raise ValueError('No se pudo enviar la petición a Brújula')
    data=bytearray()
    while b'\n' not in data:
        if not sock.bytesAvailable() and not sock.waitForReadyRead(10000):raise ValueError('Brújula no respondió a tiempo; consulta estado antes de repetir una acción')
        data.extend(bytes(sock.readAll()))
        if len(data)>LIMIT:raise ValueError('Respuesta demasiado grande')
    sock.abort();result=json.loads(data.split(b'\n')[0])
    if 'error' in result:raise ValueError(result['error'])
    return result['result']
